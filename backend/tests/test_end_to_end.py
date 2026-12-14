"""Full path: recorded Google News feed -> redirect resolution -> storage -> processing -> stories."""
import httpx
from sqlalchemy import func, select

from app.db.models import Article, Source, Story
from app.services.ingest import run_collection
from app.services.stories import process_pending_articles
from tests.builders import add_source
from tests.conftest import load_fixture

FEED_URL = "https://news.google.com/rss/search?q=anthropic+nvidia+amd"


def _point_source_at_feed(session):
    source = session.scalars(select(Source).where(Source.key == "gnews-events")).one()
    source.endpoint = FEED_URL
    session.commit()


def _client():
    def handler(request):
        if str(request.url) == FEED_URL:
            return httpx.Response(200, content=load_fixture("google_news_same_event.xml"))
        # Redirect links here are token-decodable, so no request should reach this handler.
        raise AssertionError(f"unexpected request: {request.url}")
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_recorded_feed_becomes_grouped_stories_with_original_links(session):
    add_source(session, "gnews-events", adapter="google_news_rss")
    _point_source_at_feed(session)

    results = run_collection(session, source_keys=["gnews-events"], client=_client(), backoff_seconds=0)
    assert results[0].status == "success"
    assert results[0].items_new == 7

    stories = session.scalars(select(Story).order_by(Story.id)).all()
    by_headline = {s.headline: s for s in stories}

    sdk = by_headline["Anthropic releases Claude agent SDK for developers"]
    assert sdk.publisher_count == 3                 # ET, Mint, Analytics India Magazine
    assert sdk.article_count == 3                   # the ET re-post is a duplicate, not an original
    assert sdk.distinct_headline_count == 2         # ET and AIM share one headline
    assert sdk.importance_explanation_json.count('"component"') == 6

    # Every original link is kept, including the Google redirect.
    member_urls = {a.url for a in session.scalars(select(Article).where(Article.story_id == sdk.id))}
    assert len(member_urls) == 4                    # 3 originals + 1 duplicate
    assert all(u.startswith("https://news.google.com/rss/articles/") for u in member_urls)

    # Unrelated same-company and rival-company stories are not merged into the SDK story.
    assert "Anthropic hires former Google executive as CFO" in by_headline
    assert by_headline["Anthropic hires former Google executive as CFO"].id != sdk.id
    assert len(stories) == 4


def test_resolved_redirects_are_stored_with_canonical_urls(session):
    add_source(session, "gnews-events", adapter="google_news_rss")
    _point_source_at_feed(session)
    run_collection(session, source_keys=["gnews-events"], client=_client(), backoff_seconds=0)

    resolved = session.scalars(select(Article).where(Article.resolution_status == "resolved")).all()
    assert len(resolved) == 7
    mint = next(a for a in resolved if a.publisher == "Mint")
    assert mint.canonical_url == "https://livemint.com/technology/anthropic-claude-agent-sdk"
    assert mint.normalized_url == mint.canonical_url


def test_rerunning_collection_does_not_create_duplicate_stories(session):
    add_source(session, "gnews-events", adapter="google_news_rss")
    _point_source_at_feed(session)
    run_collection(session, source_keys=["gnews-events"], client=_client(), backoff_seconds=0)
    first = session.scalar(select(func.count(Story.id)))
    second = run_collection(session, source_keys=["gnews-events"], client=_client(), backoff_seconds=0)
    assert second[0].items_new == 0
    assert session.scalar(select(func.count(Story.id))) == first
    assert process_pending_articles(session).articles_seen == 0
