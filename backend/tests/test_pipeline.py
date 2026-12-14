import httpx
from sqlalchemy import func, select

from app.db.models import Article, CollectionAttempt, Source
from app.services.ingest import run_collection
from app.services.sources import seed_default_sources
from tests.conftest import load_fixture


def _routes_for_all_sources() -> dict:
    base = "https://hacker-news.firebaseio.com/v0"
    return {
        f"{base}/topstories.json": httpx.Response(200, content=load_fixture("hn_topstories.json")),
        f"{base}/item/101.json": httpx.Response(200, content=load_fixture("hn_item_101.json")),
        f"{base}/item/102.json": httpx.Response(200, content=load_fixture("hn_item_102.json")),
        f"{base}/item/103.json": httpx.Response(200, content=load_fixture("hn_item_103.json")),
        f"{base}/item/104.json": httpx.Response(404),
    }


def _client(routes_factory):
    def handler(request):
        routes = routes_factory()
        resp = routes.get(str(request.url))
        if resp is None:
            # Any other URL (google news, arxiv) is served from fixtures unless overridden.
            return httpx.Response(404)
        return resp
    return httpx.Client(transport=httpx.MockTransport(handler))


def _all_ok_routes():
    routes = _routes_for_all_sources()
    routes["https://news.google.com/rss/search?q=artificial+intelligence&hl=en-IN&gl=IN&ceid=IN:en"] = (
        httpx.Response(200, content=load_fixture("google_news_ai.xml"))
    )
    routes["https://news.google.com/rss/search?q=cybersecurity+vulnerability+OR+CVE&hl=en-IN&gl=IN&ceid=IN:en"] = (
        httpx.Response(503)
    )
    routes["https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:cs.LG+OR+cat:cs.CL&sortBy=submittedDate&sortOrder=descending&max_results=25"] = (
        httpx.Response(200, content=load_fixture("arxiv_ai.xml"))
    )
    return routes


def test_pipeline_stores_articles_and_isolates_failures(session):
    seed_default_sources(session)
    client = _client(_all_ok_routes)
    results = run_collection(session, client=client, backoff_seconds=0)
    by_key = {r.source_key: r for r in results}

    assert by_key["hackernews-top"].status == "success"
    assert by_key["google-news-ai"].status == "success"
    assert by_key["arxiv-ai"].status == "success"
    # Cybersecurity feed returns 503 every time: it fails, the others still ran.
    assert by_key["google-news-cybersecurity"].status == "failed"

    total = session.scalar(select(func.count(Article.id)))
    assert total == 2 + 2 + 1  # HN (2), Google AI (2), arXiv (1)

    failed = session.scalar(select(Source).where(Source.key == "google-news-cybersecurity"))
    assert failed.last_error and "503" in failed.last_error
    assert session.scalar(select(func.count(CollectionAttempt.id))) == 4


def test_rerun_does_not_duplicate_articles(session):
    seed_default_sources(session)
    run_collection(session, client=_client(_all_ok_routes), backoff_seconds=0)
    first_total = session.scalar(select(func.count(Article.id)))

    second = run_collection(session, client=_client(_all_ok_routes), backoff_seconds=0)
    assert session.scalar(select(func.count(Article.id))) == first_total
    assert sum(r.items_new for r in second) == 0


def test_disabled_sources_are_skipped(session):
    seed_default_sources(session)
    session.query(Source).filter(Source.key == "arxiv-ai").update({"enabled": False})
    session.commit()
    results = run_collection(session, client=_client(_all_ok_routes), backoff_seconds=0)
    assert "arxiv-ai" not in {r.source_key for r in results}


def test_notifier_failure_does_not_break_collection(session):
    class Boom:
        def on_new_articles(self, session, ids):
            raise RuntimeError("telegram down")

    seed_default_sources(session)
    results = run_collection(session, source_keys=["google-news-ai"],
                             client=_client(_all_ok_routes), notifier=Boom(), backoff_seconds=0)
    assert results[0].status == "success"
    assert session.scalar(select(func.count(Article.id))) == 2
