from datetime import timedelta

from fastapi.testclient import TestClient
from app.api.main import app
from app.core.time import utcnow
from app.db.session import SessionLocal
from app.services.stories import process_pending_articles
from tests.builders import add_article, add_source


def _seed():
    session = SessionLocal()
    try:
        now = utcnow()
        src = add_source(session, "ai-news", credibility=0.7)
        cyber = add_source(session, "sec-news", categories="Cybersecurity", credibility=0.9)
        add_article(session, src, title="Anthropic releases Claude agent SDK for developers",
                    url="https://a.example/1", publisher="The Economic Times",
                    published_at=now - timedelta(hours=5))
        add_article(session, src, title="Anthropic releases Claude Agent SDK for developers worldwide",
                    url="https://b.example/2", publisher="Mint",
                    published_at=now - timedelta(hours=4))
        add_article(session, src, title="Anthropic releases Claude agent SDK for developers",
                    url="https://a.example/1?from=feed", publisher="The Economic Times",
                    published_at=now - timedelta(hours=3))
        add_article(session, cyber, title="Critical zero-day flaw found in Kubernetes ingress",
                    url="https://c.example/9", publisher="Security Weekly",
                    published_at=now - timedelta(hours=2),
                    summary="Security researchers report remote code execution.")
        process_pending_articles(session)
    finally:
        session.close()


def test_stories_list_detail_and_source_articles():
    _seed()
    with TestClient(app) as client:
        body = client.get("/stories").json()
        assert body["total"] == 2
        headlines = {s["headline"] for s in body["items"]}
        assert "Anthropic releases Claude agent SDK for developers" in headlines

        sdk = next(s for s in body["items"] if "SDK" in s["headline"])
        assert sdk["publisher_count"] == 2
        assert sdk["article_count"] == 2
        assert sdk["importance_level"] in {"CRITICAL", "IMPORTANT", "INTERESTING"}
        assert sdk["importance_explanation"]["components"]

        detail = client.get(f"/stories/{sdk['id']}").json()
        assert detail["id"] == sdk["id"]
        assert detail["latest_published_at_local"].endswith("+05:30")

        articles = client.get(f"/stories/{sdk['id']}/articles").json()
        assert len(articles) == 3  # two originals and one duplicate, all linked
        assert sum(a["is_duplicate"] for a in articles) == 1
        assert {a["url"] for a in articles} == {
            "https://a.example/1", "https://b.example/2", "https://a.example/1?from=feed"}

        assert client.get("/stories/999999").status_code == 404
        assert client.get("/stories/999999/articles").status_code == 404


def test_stories_filters_and_validation():
    _seed()
    with TestClient(app) as client:
        cyber = client.get("/stories", params={"category": "Cybersecurity"}).json()
        assert cyber["total"] == 1
        assert cyber["items"][0]["primary_category"] == "Cybersecurity"

        assert client.get("/stories", params={"importance": "BOGUS"}).status_code == 422
        assert client.get("/stories", params={"sort": "nonsense"}).status_code == 422

        by_score = client.get("/stories", params={"sort": "importance"}).json()["items"]
        scores = [s["importance_score"] for s in by_score]
        assert scores == sorted(scores, reverse=True)


def test_categories_cover_all_fifteen_with_counts():
    _seed()
    with TestClient(app) as client:
        cats = client.get("/categories").json()
        assert len(cats) == 15
        cyber = next(c for c in cats if c["name"] == "Cybersecurity")
        assert cyber["story_count"] == 1
        assert sum(c["story_count"] for c in cats) == 2


def test_importance_levels_endpoint_lists_all_three():
    _seed()
    with TestClient(app) as client:
        levels = client.get("/importance-levels").json()
        assert [l["level"] for l in levels] == ["CRITICAL", "IMPORTANT", "INTERESTING"]
        assert sum(l["story_count"] for l in levels) == 2


def test_trending_candidates_need_several_independent_publishers():
    _seed()
    with TestClient(app) as client:
        trending = client.get("/trending-candidates").json()
        headlines = [t["headline"] for t in trending]
        # The SDK story has two publishers in 24h; the cyber story has one, so it is excluded.
        assert any("SDK" in h for h in headlines)
        assert not any("zero-day" in h for h in headlines)
        sdk = next(t for t in trending if "SDK" in t["headline"])
        assert sdk["publishers_in_window"] == 2
        assert "independent publishers in the last 24h" in sdk["reason"]


def test_articles_endpoint_keeps_old_fields_and_adds_new_ones():
    _seed()
    with TestClient(app) as client:
        everything = client.get("/articles", params={"limit": 50}).json()
        assert everything["total"] == 4
        item = everything["items"][0]
        for old_field in ["id", "title", "url", "summary", "publisher", "published_at",
                          "collected_at", "source_key", "source_name"]:
            assert old_field in item
        for new_field in ["story_id", "is_duplicate", "canonical_url", "primary_category"]:
            assert new_field in item

        without_dups = client.get("/articles", params={"limit": 50, "include_duplicates": "false"}).json()
        assert without_dups["total"] == 3
        assert all(not a["is_duplicate"] for a in without_dups["items"])
