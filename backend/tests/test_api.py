from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.main import app
from app.db.models import Article, Source
from app.db.session import SessionLocal
from app.services.sources import seed_default_sources


def _insert_articles():
    s = SessionLocal()
    try:
        seed_default_sources(s)
        src = s.scalar(select(Source).where(Source.key == "arxiv-ai"))
        from datetime import datetime, timezone
        for i, day in enumerate([1, 3, 2]):
            s.add(Article(
                source_id=src.id, title=f"Paper {i}", url=f"https://arxiv.org/abs/{i}",
                normalized_url=f"https://arxiv.org/abs/{i}", publisher="arXiv",
                published_at=datetime(2026, 12, day, 9, tzinfo=timezone.utc),
                collected_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
            ))
        s.commit()
    finally:
        s.close()


def test_health_and_sources():
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        keys = [s["key"] for s in client.get("/sources").json()]
        assert "arxiv-ai" in keys


def test_articles_newest_first_with_pagination_and_filter():
    _insert_articles()
    with TestClient(app) as client:
        body = client.get("/articles", params={"limit": 2}).json()
        assert body["total"] == 3
        titles = [a["title"] for a in body["items"]]
        assert titles == ["Paper 1", "Paper 2"]  # Dec 3, then Dec 2
        assert body["items"][0]["published_at"].endswith("+00:00") or body["items"][0]["published_at"].endswith("Z")

        page2 = client.get("/articles", params={"limit": 2, "offset": 2}).json()
        assert [a["title"] for a in page2["items"]] == ["Paper 0"]

        none = client.get("/articles", params={"source": "hackernews-top"}).json()
        assert none["total"] == 0


def test_article_detail_and_404():
    _insert_articles()
    with TestClient(app) as client:
        first = client.get("/articles", params={"limit": 1}).json()["items"][0]
        assert client.get(f"/articles/{first['id']}").json()["title"] == first["title"]
        assert client.get("/articles/999999").status_code == 404
