"""robots.txt compliance: RFC 9309 status semantics, caching, per-origin rules and redirects."""
import httpx

from app.processing.fetch import PageFetcher, RobotsPolicy
from tests.builders import logical_url


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def build(routes, clock=None):
    requested = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = logical_url(request)
        requested.append(url)
        return routes.get(url, lambda: httpx.Response(404))()

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    clock = clock or Clock()
    from app.processing.fetch import OriginThrottle
    throttle = OriginThrottle(0, clock=clock, sleep=lambda s: clock.advance(s))
    fetcher = PageFetcher(client, resolver=lambda h: ["93.184.216.34"], throttle=throttle,
                          robots=RobotsPolicy(client, resolver=lambda h: ["93.184.216.34"], clock=clock,
                                              throttle=throttle))
    return fetcher, requested, clock


ROBOTS = "User-agent: *\nDisallow: /private/\nDisallow: /articles/\n"
ROBOTS_OPEN_TO_US = "User-agent: TechRadar\nAllow: /\n\nUser-agent: *\nDisallow: /\n"


def test_disallowed_path_is_never_requested():
    fetcher, requested, _ = build({
        "https://news.example.com/robots.txt": lambda: httpx.Response(200, text=ROBOTS),
        "https://news.example.com/private/story": lambda: httpx.Response(200, text="secret"),
    })
    result = fetcher.fetch("https://news.example.com/private/story")
    assert result.status == "blocked_robots"
    assert "https://news.example.com/private/story" not in requested


def test_allowed_path_is_fetched():
    fetcher, requested, _ = build({
        "https://news.example.com/robots.txt": lambda: httpx.Response(200, text=ROBOTS),
        "https://news.example.com/story/1": lambda: httpx.Response(200, text="ok",
                                                                  headers={"content-type": "text/html"}),
    })
    assert fetcher.fetch("https://news.example.com/story/1").status == "ok"


def test_rules_for_our_agent_take_precedence_over_wildcard():
    fetcher, _, _ = build({
        "https://news.example.com/robots.txt": lambda: httpx.Response(200, text=ROBOTS_OPEN_TO_US),
        "https://news.example.com/story/1": lambda: httpx.Response(200, text="ok",
                                                                  headers={"content-type": "text/html"}),
    })
    assert fetcher.fetch("https://news.example.com/story/1").status == "ok"


def test_robots_404_means_no_restrictions():
    fetcher, _, _ = build({
        "https://news.example.com/story/1": lambda: httpx.Response(200, text="ok",
                                                                  headers={"content-type": "text/html"}),
    })
    assert fetcher.fetch("https://news.example.com/story/1").status == "ok"


def test_robots_403_is_treated_as_unavailable_under_rfc_9309():
    fetcher, _, _ = build({
        "https://news.example.com/robots.txt": lambda: httpx.Response(403),
        "https://news.example.com/story/1": lambda: httpx.Response(200, text="ok",
                                                                  headers={"content-type": "text/html"}),
    })
    assert fetcher.fetch("https://news.example.com/story/1").status == "ok"


def test_robots_server_error_denies_access_until_retry_window():
    clock = Clock()
    robots_calls = {"n": 0}
    state = {"fail": True}

    def robots():
        robots_calls["n"] += 1
        return httpx.Response(503) if state["fail"] else httpx.Response(200, text="User-agent: *\nAllow: /\n")

    fetcher, requested, _ = build({
        "https://news.example.com/robots.txt": robots,
        "https://news.example.com/story/1": lambda: httpx.Response(200, text="ok",
                                                                  headers={"content-type": "text/html"}),
    }, clock=clock)
    assert fetcher.fetch("https://news.example.com/story/1").status == "blocked_robots"

    clock.now += 60  # still inside the one-hour error window: no new robots request
    assert fetcher.fetch("https://news.example.com/story/1").status == "blocked_robots"
    assert robots_calls["n"] == 1

    state["fail"] = False
    clock.now += 3601  # error window over: robots is re-read and access resumes
    assert fetcher.fetch("https://news.example.com/story/1").status == "ok"


def test_unreachable_robots_is_denied_not_ignored():
    def handler(request):
        raise httpx.ConnectError("no route")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = PageFetcher(client, resolver=lambda h: ["93.184.216.34"])
    assert fetcher.fetch("https://news.example.com/story/1").status == "blocked_robots"


def test_robots_is_cached_per_origin_for_a_day():
    fetcher, _, clock = build({
        "https://news.example.com/robots.txt": lambda: httpx.Response(200, text=ROBOTS),
        "https://news.example.com/story/1": lambda: httpx.Response(200, text="a", headers={"content-type": "text/html"}),
        "https://news.example.com/story/2": lambda: httpx.Response(200, text="b", headers={"content-type": "text/html"}),
    })
    fetcher.fetch("https://news.example.com/story/1")
    fetcher.fetch("https://news.example.com/story/2")
    assert fetcher.robots.stats["robots_rules"] == 1


def test_each_origin_has_its_own_robots_file():
    fetcher, _, _ = build({
        "https://a.example.com/robots.txt": lambda: httpx.Response(200, text="User-agent: *\nDisallow: /\n"),
        "https://b.example.com/robots.txt": lambda: httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://b.example.com/story": lambda: httpx.Response(200, text="ok", headers={"content-type": "text/html"}),
        "https://a.example.com/story": lambda: httpx.Response(200, text="no", headers={"content-type": "text/html"}),
    })
    assert fetcher.fetch("https://a.example.com/story").status == "blocked_robots"
    assert fetcher.fetch("https://b.example.com/story").status == "ok"


def test_robots_is_applied_to_every_redirect_hop():
    fetcher, requested, _ = build({
        "https://open.example.com/robots.txt": lambda: httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://closed.example.com/robots.txt": lambda: httpx.Response(200, text="User-agent: *\nDisallow: /\n"),
        "https://open.example.com/go": lambda: httpx.Response(
            302, headers={"location": "https://closed.example.com/story"}),
        "https://closed.example.com/story": lambda: httpx.Response(200, text="x"),
    })
    result = fetcher.fetch("https://open.example.com/go")
    assert result.status == "blocked_robots"
    assert "https://closed.example.com/story" not in requested


def test_google_news_hop_is_subject_to_its_robots_rules_too():
    fetcher, _, _ = build({
        "https://news.google.com/robots.txt": lambda: httpx.Response(200, text="User-agent: *\nDisallow: /rss/articles/\n"),
        "https://news.google.com/rss/articles/TOKEN": lambda: httpx.Response(200, text="x"),
    })
    assert fetcher.fetch("https://news.google.com/rss/articles/TOKEN").status == "blocked_robots"


def test_crawl_delay_from_robots_is_honoured_between_requests_to_the_same_origin():
    from app.processing.fetch import OriginThrottle
    clock = Clock()
    sleeps = []
    throttle = OriginThrottle(1.0, clock=clock, sleep=lambda s: (sleeps.append(s), clock.advance(s)))
    client = httpx.Client(transport=httpx.MockTransport(lambda r: (
        httpx.Response(200, text="User-agent: *\nCrawl-delay: 7\n") if r.url.path == "/robots.txt"
        else httpx.Response(200, text="ok", headers={"content-type": "text/html"}))))
    fetcher = PageFetcher(client, resolver=lambda h: ["93.184.216.34"], throttle=throttle,
                          robots=RobotsPolicy(client, resolver=lambda h: ["93.184.216.34"], clock=clock,
                                              throttle=throttle))
    fetcher.fetch("https://slow.example.com/a")
    fetcher.fetch("https://slow.example.com/b")
    assert sleeps and max(sleeps) >= 6.9  # Crawl-delay: 7 applies after robots.txt is read


def test_throttle_is_per_origin_not_global():
    from app.processing.fetch import OriginThrottle
    clock = Clock()
    sleeps = []
    throttle = OriginThrottle(5.0, clock=clock, sleep=lambda s: sleeps.append(s))
    throttle.wait("https://a.example.com/1")
    throttle.wait("https://b.example.com/1")  # different origin: no wait
    assert sleeps == []
    throttle.wait("https://a.example.com/2")  # same origin, no time passed: must wait
    assert sleeps and sleeps[0] == 5.0
