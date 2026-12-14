"""URL policy, redirect, and size protections. Every rejection test also asserts that no
request was sent to the rejected destination."""
import httpx
import pytest

from app.collectors.base import CollectorError, http_get
from app.processing.dates import sanitize_published_at
from tests.builders import logical_url
from app.processing.fetch import (
    MAX_REDIRECTS,
    PageFetcher,
    UnsafeURLError,
    is_public_address,
    validate_url,
)
from datetime import datetime, timedelta, timezone

PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731


def private_resolver(address):
    return lambda host: [address]


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "javascript:alert(1)",
    "ftp://files.example.com/a",
    "gopher://example.com/",
    "http://user:secret@example.com/",
    "http://localhost/admin",
    "http://service.localhost/",
    "http://127.0.0.1/",
    "http://10.1.2.3/",
    "http://172.16.0.9/",
    "http://192.168.1.1/router",
    "http://169.254.169.254/latest/meta-data/",   # cloud metadata
    "http://100.64.0.1/",                          # carrier-grade NAT
    "http://0.0.0.0/",
    "http://224.0.0.1/",                           # multicast
    "http://[::1]/",
    "http://[::ffff:10.0.0.5]/",                   # IPv4-mapped private
    "http://[fe80::1]/",
    "http://example.com:8080/",                    # non-standard port
    "http://example.com:22/",
])
def test_unsafe_urls_are_rejected_without_dns(url):
    calls = []

    def resolver(host):
        calls.append(host)
        return ["93.184.216.34"]

    with pytest.raises(UnsafeURLError):
        validate_url(url, resolver)
    # Scheme, credential, port, localhost and literal-IP checks all run before any DNS lookup.
    assert calls == []


def test_hostname_resolving_to_private_address_is_rejected():
    with pytest.raises(UnsafeURLError, match="non-public"):
        validate_url("https://intranet.example.com/x", private_resolver("10.0.0.7"))


def test_hostname_with_one_private_record_among_public_is_rejected():
    mixed = lambda host: ["93.184.216.34", "192.168.0.10"]  # noqa: E731
    with pytest.raises(UnsafeURLError):
        validate_url("https://split.example.com/x", mixed)


def test_public_urls_are_accepted():
    validate_url("https://news.example.com/story", PUBLIC)
    validate_url("http://93.184.216.34/", PUBLIC)
    validate_url("https://[2606:2800:220:1:248:1893:25c8:1946]/", PUBLIC)


def test_address_classifier_edge_cases():
    assert is_public_address("8.8.8.8")
    assert not is_public_address("0.0.0.0")
    assert not is_public_address("::ffff:127.0.0.1")
    assert not is_public_address("fc00::1")


def _recording_client(routes):
    """Returns (client, requested_urls). routes maps URL -> httpx.Response factory."""
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = logical_url(request)
        requested.append(url)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return routes.get(url, lambda: httpx.Response(404))()

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False), requested


def test_redirect_to_metadata_address_is_refused_and_never_requested():
    client, requested = _recording_client({
        "https://news.example.com/a": lambda: httpx.Response(
            302, headers={"location": "http://169.254.169.254/latest/meta-data/"}),
    })
    fetcher = PageFetcher(client, resolver=lambda h: ["93.184.216.34"] if h == "news.example.com" else ["169.254.169.254"])
    result = fetcher.fetch("https://news.example.com/a")
    assert result.status == "unsafe_url"
    assert not any("169.254.169.254" in u for u in requested)


def test_redirect_loop_is_stopped_at_the_limit():
    loop = {f"https://news.example.com/{i}": (lambda i=i: httpx.Response(
        302, headers={"location": f"https://news.example.com/{i + 1}"})) for i in range(20)}
    client, requested = _recording_client(loop)
    result = PageFetcher(client, resolver=PUBLIC).fetch("https://news.example.com/0")
    assert result.status == "failed"
    assert "redirects" in result.error
    page_requests = [u for u in requested if not u.endswith("robots.txt")]
    assert len(page_requests) == MAX_REDIRECTS + 1


def test_redirect_without_location_is_a_failure():
    client, _ = _recording_client({"https://news.example.com/a": lambda: httpx.Response(302)})
    result = PageFetcher(client, resolver=PUBLIC).fetch("https://news.example.com/a")
    assert result.status == "failed"
    assert "Location" in result.error


def test_declared_oversized_response_is_rejected():
    big = lambda: httpx.Response(200, content=b"x" * 10, headers={"content-type": "text/html",  # noqa: E731
                                                                 "content-length": "10"})
    client, _ = _recording_client({"https://news.example.com/a": big})
    result = PageFetcher(client, resolver=PUBLIC, max_bytes=5).fetch("https://news.example.com/a")
    assert result.status == "failed"
    assert "declares" in result.error


def test_streamed_oversized_response_is_rejected_without_content_length():
    def chunked():
        return httpx.Response(200, stream=httpx.ByteStream(b"y" * 4000),
                              headers={"content-type": "text/html"})

    client, _ = _recording_client({"https://news.example.com/a": chunked})
    result = PageFetcher(client, resolver=PUBLIC, max_bytes=1000).fetch("https://news.example.com/a")
    assert result.status == "failed"
    assert "limit" in result.error
    assert result.body == b""


def test_http_error_status_is_a_failure_not_content():
    client, _ = _recording_client({"https://news.example.com/a": lambda: httpx.Response(503)})
    result = PageFetcher(client, resolver=PUBLIC).fetch("https://news.example.com/a")
    assert result.status == "failed"
    assert result.error == "HTTP 503"


def test_normal_page_is_returned_with_final_url_after_safe_redirect():
    client, _ = _recording_client({
        "https://news.example.com/a": lambda: httpx.Response(301, headers={"location": "/b"}),
        "https://news.example.com/b": lambda: httpx.Response(
            200, text="<html>ok</html>", headers={"content-type": "text/html"}),
    })
    result = PageFetcher(client, resolver=PUBLIC).fetch("https://news.example.com/a")
    assert result.status == "ok"
    assert result.final_url == "https://news.example.com/b"
    assert result.body == b"<html>ok</html>"


def test_feed_collector_refuses_internal_endpoint_before_any_request():
    sent = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: (sent.append(r), httpx.Response(200))[1]))
    import app.processing.fetch as fetch_module
    original = fetch_module.system_resolver
    fetch_module.system_resolver = lambda host: ["10.0.0.9"]
    try:
        with pytest.raises(CollectorError, match="refused by URL policy"):
            http_get(client, "https://feeds.internal.example/rss", retries=0, backoff_seconds=0)
    finally:
        fetch_module.system_resolver = original
    assert sent == []


def test_future_and_ancient_publication_dates_are_dropped():
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    assert sanitize_published_at(now + timedelta(days=400), now) is None
    assert sanitize_published_at(datetime(1970, 1, 1, tzinfo=timezone.utc), now) is None
    assert sanitize_published_at(now - timedelta(hours=3), now) == now - timedelta(hours=3)
    assert sanitize_published_at(now + timedelta(hours=5), now) == now + timedelta(hours=5)  # clock skew allowed
    assert sanitize_published_at(None, now) is None


def test_dns_failure_is_reported_as_a_network_failure_not_a_policy_refusal():
    import app.processing.fetch as fetch_module

    def dns_down(host):
        raise fetch_module.FetchError(f"DNS lookup failed for {host}")

    original = fetch_module.system_resolver
    fetch_module.system_resolver = dns_down
    try:
        with pytest.raises(CollectorError) as info:
            http_get(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
                     "https://feeds.example.com/rss", retries=0, backoff_seconds=0)
    finally:
        fetch_module.system_resolver = original
    assert "failed" in str(info.value)
    assert "refused by URL policy" not in str(info.value)


def test_dns_rebinding_is_closed_the_connection_uses_the_checked_address():
    """The attack: the name returns public addresses for the checks, then private ones for
    any later lookup. Lookups 1 (page check) and 2 (robots check) are public. Every later
    lookup is private. The page must be fetched from the address that was checked, so no
    third lookup happens and the private address is never connected to."""
    answers = iter([["93.184.216.34"], ["93.184.216.34"]])
    lookups = []

    def rebinding(host):
        lookups.append(host)
        return next(answers, ["10.0.0.5"])

    connected = []

    def handler(request):
        connected.append(request.url.host)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="<html>story</html>", headers={"content-type": "text/html"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    result = PageFetcher(client, resolver=rebinding).fetch("https://rebind.example.com/story")

    assert result.status == "ok"
    assert "10.0.0.5" not in connected
    assert connected == ["93.184.216.34", "93.184.216.34"]  # robots.txt, then the page, same address
    assert len(lookups) == 2                                # the page was never looked up again


def test_rebinding_at_check_time_is_refused_before_connecting():
    """If the very first answer is private, nothing is connected to at all."""
    connected = []

    def handler(request):
        connected.append(request.url.host)
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    result = PageFetcher(client, resolver=lambda h: ["10.0.0.5"]).fetch("https://rebind.example.com/story")
    assert result.status == "unsafe_url"
    assert connected == []


def test_request_carries_original_host_and_sni_while_connecting_to_the_checked_ip():
    seen = {}

    def handler(request):
        seen.update(ip=request.url.host, host=request.headers.get("host"),
                    sni=request.extensions.get("sni_hostname"))
        return httpx.Response(200, text="ok", headers={"content-type": "text/html"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    PageFetcher(client, resolver=lambda h: ["93.184.216.34"], robots=None).fetch("https://news.example.com/a")
    assert seen == {"ip": "93.184.216.34", "host": "news.example.com", "sni": "news.example.com"}


def test_redirect_to_a_name_that_resolves_private_is_refused_before_connecting():
    connected = []

    def resolver(host):
        return ["10.9.8.7"] if host == "internal.example.net" else ["93.184.216.34"]

    def handler(request):
        connected.append(request.url.host)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "https://internal.example.net/admin"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    result = PageFetcher(client, resolver=resolver).fetch("https://open.example.com/go")
    assert result.status == "unsafe_url"
    assert "10.9.8.7" not in connected


def test_literal_public_ip_is_used_directly_without_pinning_rewrites():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, text="ok", headers={"content-type": "text/html"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    PageFetcher(client, robots=None, resolver=lambda h: []).fetch("https://93.184.216.34/a")
    assert seen["url"] == "https://93.184.216.34/a"
