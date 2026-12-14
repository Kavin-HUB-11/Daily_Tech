import base64

import httpx

from app.processing.resolve import (
    decode_token_url,
    extract_canonical_link,
    is_google_news_redirect,
    resolve_article_url,
)
from tests.builders import gnews_link, logical_url, mock_http


def client_with(handler) -> httpx.Client:
    return mock_http(handler)


def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected network request to {request.url}")


def test_token_decoding_resolves_without_any_request():
    url = gnews_link("https://www.livemint.com/technology/ai/story-1?utm_source=google")
    res = resolve_article_url(client_with(no_network), url)
    assert res.status == "resolved"
    assert res.method == "token_decode"
    assert res.canonical_url == "https://www.livemint.com/technology/ai/story-1?utm_source=google"


def test_non_google_urls_are_left_alone():
    res = resolve_article_url(client_with(no_network), "https://example.com/a?b=1")
    assert res.status == "not_applicable"
    assert res.canonical_url == "https://example.com/a?b=1"
    assert not is_google_news_redirect("https://example.com/news/articles/x")


def test_token_without_embedded_url_falls_back_to_http_redirect():
    token = base64.urlsafe_b64encode(b"\x08\x13\x22\x00\x01\x02").decode().rstrip("=")
    url = f"https://news.google.com/rss/articles/{token}"

    def handler(request: httpx.Request) -> httpx.Response:
        if logical_url(request).startswith("https://news.google.com/"):
            return httpx.Response(302, headers={"location": "https://publisher.example.in/story/1"})
        return httpx.Response(200, text="<html><body>Story</body></html>",
                              headers={"content-type": "text/html"})

    res = resolve_article_url(client_with(handler), url)
    assert res.status == "resolved"
    assert res.method == "http_redirect"
    assert res.canonical_url == "https://publisher.example.in/story/1"


def test_same_host_canonical_link_is_preferred_over_final_url():
    token = base64.urlsafe_b64encode(b"\x00\x01").decode().rstrip("=")
    url = f"https://news.google.com/rss/articles/{token}"
    page = ('<html><head><link rel="canonical" href="/story/clean"></head>'
            "<body>x</body></html>")

    def handler(request: httpx.Request) -> httpx.Response:
        if logical_url(request).startswith("https://news.google.com/"):
            return httpx.Response(302, headers={"location": "https://publisher.example.in/story/1?utm_source=x"})
        return httpx.Response(200, text=page, headers={"content-type": "text/html; charset=utf-8"})

    res = resolve_article_url(client_with(handler), url)
    assert res.method == "http_canonical"
    assert res.canonical_url == "https://publisher.example.in/story/clean"


def test_cross_host_canonical_is_ignored():
    assert extract_canonical_link(
        '<link rel="canonical" href="https://other-site.example.org/x">',
        "https://publisher.example.in/story/1",
    ) is None


def test_failed_redirect_is_recorded_not_raised():
    token = base64.urlsafe_b64encode(b"\x00").decode().rstrip("=")
    url = f"https://news.google.com/rss/articles/{token}"

    def handler(request):
        raise httpx.ConnectError("connection refused")

    res = resolve_article_url(client_with(handler), url)
    assert res.status == "failed"
    assert res.canonical_url is None
    assert "ConnectError" in res.error


def test_http_error_status_is_failed_and_keeps_no_canonical():
    token = base64.urlsafe_b64encode(b"\x00").decode().rstrip("=")
    url = f"https://news.google.com/rss/articles/{token}"
    res = resolve_article_url(client_with(lambda r: httpx.Response(404)), url)
    assert res.status == "failed"
    assert res.error == "HTTP 404"


def test_redirect_that_stays_on_google_is_unresolved():
    token = base64.urlsafe_b64encode(b"\x00").decode().rstrip("=")
    url = f"https://news.google.com/rss/articles/{token}"
    res = resolve_article_url(client_with(lambda r: httpx.Response(200, text="consent page",
                              headers={"content-type": "text/html"})), url)
    assert res.status == "unresolved"
    assert res.canonical_url is None


def test_decode_rejects_google_and_non_http_urls():
    token = base64.urlsafe_b64encode(b"https://news.google.com/x and ftp://files.example.com/a").decode().rstrip("=")
    assert decode_token_url(f"https://news.google.com/rss/articles/{token}") is None


def test_malformed_html_does_not_raise():
    assert extract_canonical_link("<link rel=canonical href=<<<>>>", "https://a.example.com/x") in (None,)
