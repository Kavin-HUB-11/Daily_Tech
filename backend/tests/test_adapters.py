import httpx
import pytest

from app.collectors.arxiv import ArxivAdapter
from app.collectors.base import CollectorError, http_get
from app.collectors.google_news import GoogleNewsAdapter
from app.collectors.hackernews import HackerNewsAdapter
from tests.conftest import load_fixture


def mock_client(routes: dict[str, httpx.Response | list[httpx.Response]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        value = routes.get(str(request.url))
        if value is None:
            return httpx.Response(404)
        if isinstance(value, list):
            return value.pop(0)
        return value

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_hackernews_parses_and_skips_bad_items():
    base = "https://hacker-news.firebaseio.com/v0"
    client = mock_client({
        f"{base}/topstories.json": httpx.Response(200, content=load_fixture("hn_topstories.json")),
        f"{base}/item/101.json": httpx.Response(200, content=load_fixture("hn_item_101.json")),
        f"{base}/item/102.json": httpx.Response(200, content=load_fixture("hn_item_102.json")),
        f"{base}/item/103.json": httpx.Response(200, content=load_fixture("hn_item_103.json")),
        f"{base}/item/104.json": httpx.Response(500),
    })
    adapter = HackerNewsAdapter(base, backoff_seconds=0, retries=0)
    articles = adapter.fetch(client)

    # 101 is a link story; 102 (Ask HN, no url) falls back to the discussion page;
    # 103 is deleted; 104 fails and is skipped without failing the source.
    assert [a.external_id for a in articles] == ["101", "102"]
    assert articles[0].title == "OpenAI & partners release new agent SDK"
    assert articles[0].publisher == "example-ai.com"
    assert articles[1].url == "https://news.ycombinator.com/item?id=102"
    assert articles[0].published_at.tzinfo is not None


def test_hackernews_fails_when_topstories_unusable():
    base = "https://hacker-news.firebaseio.com/v0"
    client = mock_client({f"{base}/topstories.json": httpx.Response(200, json={"oops": 1})})
    with pytest.raises(CollectorError):
        HackerNewsAdapter(base, backoff_seconds=0).fetch(client)


def test_google_news_parses_titles_publishers_and_skips_linkless_items():
    url = "https://news.google.com/rss/search?q=ai"
    client = mock_client({url: httpx.Response(200, content=load_fixture("google_news_ai.xml"))})
    articles = GoogleNewsAdapter(url, backoff_seconds=0).fetch(client)

    assert len(articles) == 2
    assert articles[0].title == "Anthropic publishes new agent evaluation results"
    assert articles[0].publisher == "The Economic Times"
    assert articles[1].publisher == "Mint"
    assert articles[0].published_at.isoformat() == "2026-12-05T08:30:00+00:00"


def test_arxiv_parses_atom_entries():
    url = "https://export.arxiv.org/api/query?search_query=cat:cs.AI"
    client = mock_client({url: httpx.Response(200, content=load_fixture("arxiv_ai.xml"))})
    articles = ArxivAdapter(url, backoff_seconds=0).fetch(client)

    assert len(articles) == 1
    assert articles[0].title == "Tool-Using Agents Under Distribution Shift"
    assert articles[0].url == "http://arxiv.org/abs/2612.01234v1"
    assert articles[0].publisher == "arXiv"
    assert articles[0].summary.startswith("We study how tool-using")


def test_http_get_retries_transient_then_succeeds():
    url = "https://example.test/feed"
    client = mock_client({url: [httpx.Response(503), httpx.Response(200, text="ok")]})
    response = http_get(client, url, retries=2, backoff_seconds=0)
    assert response.text == "ok"


def test_http_get_does_not_retry_permanent_errors():
    url = "https://example.test/missing"
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(CollectorError):
        http_get(client, url, retries=3, backoff_seconds=0)
    assert calls["n"] == 1
