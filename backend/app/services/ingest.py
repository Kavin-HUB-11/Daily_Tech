"""Collection pipeline: fetch every enabled source, normalise, store new articles.

Isolation guarantees:
- Each source runs in its own try block and its own transaction.
- A failing source is recorded (last_error, CollectionAttempt) and the loop moves on.
- Duplicates are skipped by normalized URL, so re-running is safe.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.base import RawArticle
from app.collectors.registry import ADAPTERS
from app.core.config import settings
from app.core.time import utcnow
from app.db.models import Article, CollectionAttempt, Source
from urllib.parse import urlsplit

from app.notifications.base import Notifier, NullNotifier
from app.processing.normalize import normalize_url
from app.processing.dates import sanitize_published_at
from app.processing.fetch import PageFetcher
from app.processing.resolve import Resolution, resolve_article_url

log = logging.getLogger(__name__)


@dataclass
class SourceRunResult:
    source_key: str
    status: str  # success | failed | skipped
    items_fetched: int = 0
    items_new: int = 0
    error: str | None = None
    new_article_ids: list[int] = field(default_factory=list)


def build_http_client() -> httpx.Client:
    return httpx.Client(
        timeout=settings.http_timeout_seconds,
        headers={"User-Agent": settings.user_agent, "Accept": "*/*"},
        follow_redirects=True,
        max_redirects=5,
    )


def run_collection(
    session: Session,
    *,
    source_keys: list[str] | None = None,
    client: httpx.Client | None = None,
    notifier: Notifier | None = None,
    backoff_seconds: float = 1.0,
    fetcher: PageFetcher | None = None,
) -> list[SourceRunResult]:
    own_client = client is None
    client = client or build_http_client()
    notifier = notifier or NullNotifier()
    fetcher = fetcher or PageFetcher(client)  # one robots.txt cache for the whole run
    try:
        query = select(Source.id).where(Source.enabled.is_(True)).order_by(Source.id)
        if source_keys:
            query = query.where(Source.key.in_(source_keys))
        source_ids = list(session.scalars(query).all())
        results = [
            _run_one(session, source_id, client, notifier, backoff_seconds, fetcher)
            for source_id in source_ids
        ]
    finally:
        if own_client:
            client.close()
    _process_safely(session)
    return results


def _process_safely(session: Session) -> None:
    # Imported here so the collection layer has no hard dependency on processing at import time.
    from app.services.stories import process_pending_articles

    try:
        report = process_pending_articles(session)
        log.info("processing_done", extra=report.as_log_fields())
    except Exception:  # noqa: BLE001 - processing problems must not undo or hide collection results
        session.rollback()
        log.exception("processing_failed")


def _run_one(
    session: Session,
    source_id: int,
    client: httpx.Client,
    notifier: Notifier,
    backoff_seconds: float,
    fetcher: PageFetcher,
) -> SourceRunResult:
    source = session.get(Source, source_id)
    attempt = CollectionAttempt(source_key=source.key, started_at=utcnow(), status="failed")
    session.add(attempt)
    session.commit()

    try:
        adapter_cls = ADAPTERS.get(source.adapter)
        if adapter_cls is None:
            raise RuntimeError(f"no adapter registered for '{source.adapter}'")
        adapter = adapter_cls(source.endpoint, retries=settings.http_max_retries,
                              backoff_seconds=backoff_seconds)
        raw_items = adapter.fetch(client)
        new_ids = _store_new(session, source, raw_items, client, fetcher)

        source.last_success_at = utcnow()
        source.last_error = None
        source.last_error_at = None
        attempt.status = "success"
        attempt.items_fetched = len(raw_items)
        attempt.items_new = len(new_ids)
        attempt.finished_at = utcnow()
        session.commit()

        log.info("source_ok", extra={"source": source.key, "fetched": len(raw_items), "new": len(new_ids)})
        result = SourceRunResult(source.key, "success", len(raw_items), len(new_ids), None, new_ids)
    except Exception as exc:  # noqa: BLE001 - one source must never stop the run
        session.rollback()
        source = session.get(Source, source_id)
        attempt = session.get(CollectionAttempt, attempt.id)
        message = f"{type(exc).__name__}: {exc}"[:1000]
        source.last_error = message
        source.last_error_at = utcnow()
        attempt.status = "failed"
        attempt.error = message
        attempt.finished_at = utcnow()
        session.commit()
        log.error("source_failed", extra={"source": source.key, "error": message})
        result = SourceRunResult(source.key, "failed", error=message)

    if result.new_article_ids:
        try:
            notifier.on_new_articles(session, result.new_article_ids)
        except Exception:  # noqa: BLE001 - notifications must never break collection
            log.exception("notifier_failed", extra={"source": source.key})
    return result


def _store_new(session: Session, source: Source, raw_items: list[RawArticle],
               client: httpx.Client, fetcher: PageFetcher | None = None) -> list[int]:
    """Store articles that are not already known, keyed by canonical URL.

    Google News redirect links are resolved to publisher URLs first, so the same
    article reached through two routes is stored once. Resolution failures keep the
    original link and are recorded on the row; they never drop the article.
    """
    raw_by_key: dict[str, RawArticle] = {}
    for raw in raw_items:
        if not raw.title or not raw.url:
            continue
        raw_by_key.setdefault(normalize_url(raw.url), raw)
    if not raw_by_key:
        return []

    already_stored = set(
        session.scalars(select(Article.normalized_url).where(Article.normalized_url.in_(list(raw_by_key)))).all()
    )

    final: dict[str, tuple[RawArticle, Resolution]] = {}
    for raw_key, raw in raw_by_key.items():
        if raw_key in already_stored:
            continue  # known link: no resolution request needed
        resolution = resolve_article_url(client, raw.url, fetcher)
        key = normalize_url(resolution.canonical_url) if resolution.canonical_url else raw_key
        final.setdefault(key, (raw, resolution))
    if not final:
        return []

    taken = set(
        session.scalars(select(Article.normalized_url).where(Article.normalized_url.in_(list(final)))).all()
    )
    new_ids: list[int] = []
    for key, (raw, resolution) in final.items():
        if key in taken:
            continue  # canonical URL already stored under another route
        resolved = resolution.status == "resolved" and resolution.canonical_url is not None
        article = Article(
            source_id=source.id,
            external_id=raw.external_id,
            title=raw.title,
            url=raw.url,
            normalized_url=key,
            canonical_url=key if resolved else None,
            resolution_status=resolution.status,
            resolution_method=resolution.method,
            resolution_error=(resolution.error or None) and resolution.error[:500],
            host=(urlsplit(key).hostname or None),
            summary=raw.summary,
            publisher=raw.publisher,
            published_at=sanitize_published_at(raw.published_at, utcnow()),
            collected_at=utcnow(),
            processing_status="pending",
        )
        session.add(article)
        session.flush()
        new_ids.append(article.id)
    return new_ids
