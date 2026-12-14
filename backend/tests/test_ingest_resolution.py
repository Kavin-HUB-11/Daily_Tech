import httpx
from sqlalchemy import func, select

from app.db.models import Article
from app.services.ingest import _store_new
from app.collectors.base import RawArticle
from tests.builders import add_source, gnews_link, mock_http


def test_redirect_links_are_stored_under_their_canonical_url(session):
    src = add_source(session, "gnews", adapter="google_news_rss")
    raw = [RawArticle(title="Story", url=gnews_link("https://www.livemint.com/tech/story-9?utm_source=google"),
                      publisher="Mint")]
    client = mock_http(lambda r: httpx.Response(500))
    new_ids = _store_new(session, src, raw, client)
    article = session.get(Article, new_ids[0])
    assert article.resolution_status == "resolved"
    assert article.canonical_url == "https://livemint.com/tech/story-9"
    assert article.normalized_url == article.canonical_url
    assert article.url.startswith("https://news.google.com/rss/articles/")  # original link preserved


def test_two_redirects_to_the_same_canonical_url_store_one_article(session):
    src = add_source(session, "gnews", adapter="google_news_rss")
    raw = [
        RawArticle(title="Story A", url=gnews_link("https://www.livemint.com/tech/story-9?utm_source=a")),
        RawArticle(title="Story B", url=gnews_link("https://livemint.com/tech/story-9/?utm_source=b")),
    ]
    client = mock_http(lambda r: httpx.Response(500))
    new_ids = _store_new(session, src, raw, client)
    assert len(new_ids) == 1
    assert session.scalar(select(func.count(Article.id))) == 1


def test_failed_resolution_keeps_the_article_with_its_original_link(session):
    src = add_source(session, "gnews", adapter="google_news_rss")
    link = "https://news.google.com/rss/articles/Zm9vYmFy"  # decodes to no publisher URL
    raw = [RawArticle(title="Unresolvable", url=link)]

    def handler(request):
        raise httpx.ConnectError("offline")

    new_ids = _store_new(session, src, raw, mock_http(handler))
    article = session.get(Article, new_ids[0])
    assert article.resolution_status == "failed"
    assert article.canonical_url is None
    assert article.normalized_url.startswith("https://news.google.com/rss/articles/")
    assert "ConnectError" in article.resolution_error


def test_known_link_is_not_resolved_again(session):
    src = add_source(session, "gnews", adapter="google_news_rss")
    link = gnews_link("https://www.livemint.com/tech/story-9")
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(500)

    client = mock_http(handler)
    _store_new(session, src, [RawArticle(title="Story", url=link)], client)
    _store_new(session, src, [RawArticle(title="Story", url=link)], client)
    assert calls["n"] == 0  # token decoding needs no request, and the second run skips known links entirely


def test_robots_blocked_google_link_is_kept_with_blocked_status(session):
    src = add_source(session, "gnews", adapter="google_news_rss")
    token = "Zm9vYmFy"  # no embedded URL, so resolution has to fetch the redirect
    raw = [RawArticle(title="Blocked by robots", url=f"https://news.google.com/rss/articles/{token}")]

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /rss/articles/\n")
        raise AssertionError("page must not be requested when robots disallows it")

    new_ids = _store_new(session, src, raw, mock_http(handler, robots_default=False))
    article = session.get(Article, new_ids[0])
    assert article.resolution_status == "blocked_robots"
    assert article.canonical_url is None


def test_unsafe_google_redirect_target_is_not_followed(session):
    src = add_source(session, "gnews", adapter="google_news_rss")
    raw = [RawArticle(title="Redirects inward", url="https://news.google.com/rss/articles/Zm9vYmFy")]
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})

    import app.processing.fetch as fetch_module
    original = fetch_module.system_resolver
    fetch_module.system_resolver = lambda host: ["169.254.169.254"] if host == "169.254.169.254" else ["93.184.216.34"]
    try:
        new_ids = _store_new(session, src, raw, mock_http(handler))
    finally:
        fetch_module.system_resolver = original
    article = session.get(Article, new_ids[0])
    assert article.resolution_status == "unsafe_url"
    assert not any("169.254" in u for u in requested)


def test_article_with_future_date_is_stored_without_a_date(session):
    from datetime import datetime, timedelta, timezone
    src = add_source(session, "ai-news", adapter="arxiv")
    raw = [RawArticle(title="Impossible timestamp", url="https://example.org/paper/1",
                      published_at=datetime.now(timezone.utc) + timedelta(days=900))]
    new_ids = _store_new(session, src, raw, mock_http(lambda r: httpx.Response(500)))
    assert session.get(Article, new_ids[0]).published_at is None
