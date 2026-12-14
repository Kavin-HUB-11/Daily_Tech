"""Test helpers: build redirect tokens, sources and articles without any network access."""
from __future__ import annotations

import base64
from datetime import datetime

import httpx
from sqlalchemy.orm import Session

from app.db.models import Article, Source
from app.processing.normalize import normalize_url


def make_token(url: str) -> str:
    """Opaque token shaped like a Google News article token: bytes with the URL embedded,
    followed by non-printable protobuf-style bytes."""
    raw = b"\x08\x13\x22" + url.encode() + b"\x98\x01\x00"
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def gnews_link(url: str) -> str:
    return f"https://news.google.com/rss/articles/{make_token(url)}"


def add_source(session: Session, key: str = "test-source", *, categories: str = "Artificial Intelligence and Generative AI",
               credibility: float = 0.7, adapter: str = "arxiv") -> Source:
    source = Source(key=key, name=key.title(), adapter=adapter, endpoint="https://example.test/feed",
                    source_type="test", categories=categories, credibility=credibility, enabled=True)
    session.add(source)
    session.commit()
    return source


def add_article(session: Session, source: Source, *, title: str, url: str, publisher: str | None,
                published_at: datetime | None, summary: str | None = None,
                canonical_url: str | None = None, processing_status: str = "pending") -> Article:
    article = Article(
        source_id=source.id,
        title=title,
        url=url,
        normalized_url=normalize_url(canonical_url or url),
        canonical_url=normalize_url(canonical_url) if canonical_url else None,
        resolution_status="resolved" if canonical_url else "not_applicable",
        summary=summary,
        publisher=publisher,
        published_at=published_at,
        collected_at=published_at or datetime(2026, 12, 6, tzinfo=published_at.tzinfo if published_at else None),
        processing_status=processing_status,
    )
    session.add(article)
    session.commit()
    return article


def mock_http(handler, *, robots_default: bool = True) -> httpx.Client:
    """Mock client. By default robots.txt is answered with 404 (no rules, so access is
    allowed) and every other request goes to the test's handler. Pass robots_default=False
    when the test answers robots.txt itself."""
    import httpx as _httpx

    def routed(request: _httpx.Request) -> _httpx.Response:
        if robots_default and request.url.path == "/robots.txt":
            return _httpx.Response(404)
        return handler(request)

    return _httpx.Client(transport=_httpx.MockTransport(routed), follow_redirects=False)


def logical_url(request: httpx.Request) -> str:
    """The URL the code meant to fetch. Pinned requests go to an IP address and carry the
    original hostname in the Host header; this recovers that hostname-based URL."""
    host = request.headers.get("host") or request.url.host
    return f"{request.url.scheme}://{host}{request.url.raw_path.decode('ascii')}"
