"""FastAPI application. Collection and processing live in app/services; this module only
exposes them over HTTP. Existing endpoints keep their response fields; new fields are additive."""
from __future__ import annotations

import hmac
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from app.core.config import settings
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.schemas import (
    ArticleListOut,
    ArticleOut,
    CategoryOut,
    CollectionAttemptOut,
    CollectResponse,
    ImportanceLevelOut,
    SourceOut,
    SourceRunOut,
    StoryListOut,
    StoryOut,
    TrendingCandidateOut,
)
from app.core.logging import configure_logging
from app.db.models import Article, CollectionAttempt, Source, Story
from app.db.session import SessionLocal, get_session
from app.processing.dates import to_display_zone
from app.processing.scoring import LEVEL_CRITICAL, LEVEL_IMPORTANT, LEVEL_INTERESTING
from app.processing.taxonomy import CATEGORIES
from app.services.ingest import run_collection
from app.services.sources import seed_default_sources
from app.services.trends import trending_candidates

log = logging.getLogger(__name__)
IMPORTANCE_LEVELS = (LEVEL_CRITICAL, LEVEL_IMPORTANT, LEVEL_INTERESTING)
LEVEL_RULES = {
    LEVEL_CRITICAL: "score >= 70, at least 2 independent publishers, verification not rumour/unverified",
    LEVEL_IMPORTANT: "score >= 45, or a CRITICAL score capped by verification or single-publisher rules",
    LEVEL_INTERESTING: "score < 45",
}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    session = SessionLocal()
    try:
        added = seed_default_sources(session)
        log.info("startup", extra={"seeded_sources": added})
    finally:
        session.close()
    yield


app = FastAPI(title="Tech Radar API", version="0.2.0", lifespan=lifespan)


def _local(value: datetime | None) -> datetime | None:
    return to_display_zone(value)


def _article_out(article: Article) -> ArticleOut:
    return ArticleOut(
        id=article.id,
        title=article.title,
        url=article.url,
        summary=article.summary,
        publisher=article.publisher,
        published_at=article.published_at,
        collected_at=article.collected_at,
        source_key=article.source.key,
        source_name=article.source.name,
        canonical_url=article.canonical_url,
        resolution_status=article.resolution_status,
        story_id=article.story_id,
        is_duplicate=article.duplicate_of_article_id is not None,
        duplicate_of_article_id=article.duplicate_of_article_id,
        primary_category=article.primary_category,
        published_at_local=_local(article.published_at),
        event_at=article.event_at,
        event_date_source=article.event_date_source,
    )


def _story_out(story: Story) -> StoryOut:
    return StoryOut(
        id=story.id,
        headline=story.headline,
        summary=story.summary,
        summary_method=story.summary_method,
        summary_grounded=story.summary_grounded,
        why_it_matters=story.why_it_matters,
        primary_category=story.primary_category,
        categories=json.loads(story.categories_json or "[]"),
        keywords=json.loads(story.keywords_json or "[]"),
        companies=json.loads(story.companies_json or "[]"),
        importance_level=story.importance_level,
        importance_score=story.importance_score,
        importance_explanation=json.loads(story.importance_explanation_json or "{}"),
        verification_status=story.verification_status,
        publisher_count=story.publisher_count,
        distinct_headline_count=story.distinct_headline_count,
        article_count=story.article_count,
        credibility_max=story.credibility_max,
        lead_article_id=story.lead_article_id,
        first_published_at=story.first_published_at,
        first_published_at_local=_local(story.first_published_at),
        latest_published_at=story.latest_published_at,
        latest_published_at_local=_local(story.latest_published_at),
        event_at=story.event_at,
        event_at_local=_local(story.event_at),
        event_date_source=story.event_date_source,
        classification_method=story.classification_method,
        created_at=story.created_at,
        updated_at=story.updated_at,
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/sources", response_model=list[SourceOut])
def list_sources(session: Session = Depends(get_session)) -> list[SourceOut]:
    rows = session.scalars(select(Source).order_by(Source.id)).all()
    return [
        SourceOut(
            key=s.key,
            name=s.name,
            adapter=s.adapter,
            source_type=s.source_type,
            categories=[c for c in s.categories.split(",") if c],
            credibility=s.credibility,
            enabled=s.enabled,
            last_success_at=s.last_success_at,
            last_error=s.last_error,
            last_error_at=s.last_error_at,
        )
        for s in rows
    ]


@app.get("/articles", response_model=ArticleListOut)
def list_articles(
    limit: int = Query(25, ge=1, le=200),
    offset: int = Query(0, ge=0),
    source: str | None = Query(None, description="Filter by source key"),
    include_duplicates: bool = Query(True, description="Set false to hide duplicate re-posts"),
    session: Session = Depends(get_session),
) -> ArticleListOut:
    query = select(Article).join(Source).options(selectinload(Article.source))
    count_query = select(func.count(Article.id)).join(Source)
    if source:
        query = query.where(Source.key == source)
        count_query = count_query.where(Source.key == source)
    if not include_duplicates:
        query = query.where(Article.duplicate_of_article_id.is_(None))
        count_query = count_query.where(Article.duplicate_of_article_id.is_(None))

    order = (func.coalesce(Article.published_at, Article.collected_at).desc(), Article.id.desc())
    rows = session.scalars(query.order_by(*order).limit(limit).offset(offset)).all()
    total = session.scalar(count_query) or 0
    return ArticleListOut(
        items=[_article_out(a) for a in rows],
        limit=limit,
        offset=offset,
        total=total,
    )


@app.get("/articles/{article_id}", response_model=ArticleOut)
def get_article(article_id: int, session: Session = Depends(get_session)) -> ArticleOut:
    article = session.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="article not found")
    return _article_out(article)


@app.get("/stories", response_model=StoryListOut)
def list_stories(
    limit: int = Query(25, ge=1, le=200),
    offset: int = Query(0, ge=0),
    category: str | None = Query(None, description="Primary category name"),
    importance: str | None = Query(None, description="CRITICAL, IMPORTANT or INTERESTING"),
    verification: str | None = Query(None, description="confirmed, reported, rumour or unverified"),
    sort: str = Query("latest", pattern="^(latest|importance)$"),
    session: Session = Depends(get_session),
) -> StoryListOut:
    query = select(Story)
    count_query = select(func.count(Story.id))
    if category:
        query = query.where(Story.primary_category == category)
        count_query = count_query.where(Story.primary_category == category)
    if importance:
        if importance not in IMPORTANCE_LEVELS:
            raise HTTPException(status_code=422, detail="importance must be CRITICAL, IMPORTANT or INTERESTING")
        query = query.where(Story.importance_level == importance)
        count_query = count_query.where(Story.importance_level == importance)
    if verification:
        query = query.where(Story.verification_status == verification)
        count_query = count_query.where(Story.verification_status == verification)

    if sort == "importance":
        order = (Story.importance_score.desc(), Story.id.desc())
    else:
        order = (func.coalesce(Story.latest_published_at, Story.created_at).desc(), Story.id.desc())
    rows = session.scalars(query.order_by(*order).limit(limit).offset(offset)).all()
    total = session.scalar(count_query) or 0
    return StoryListOut(items=[_story_out(s) for s in rows], limit=limit, offset=offset, total=total)


@app.get("/stories/{story_id}", response_model=StoryOut)
def get_story(story_id: int, session: Session = Depends(get_session)) -> StoryOut:
    story = session.get(Story, story_id)
    if story is None:
        raise HTTPException(status_code=404, detail="story not found")
    return _story_out(story)


@app.get("/stories/{story_id}/articles", response_model=list[ArticleOut])
def get_story_articles(story_id: int, session: Session = Depends(get_session)) -> list[ArticleOut]:
    """Every original article linked to the story, including duplicates (flagged)."""
    if session.get(Story, story_id) is None:
        raise HTTPException(status_code=404, detail="story not found")
    rows = session.scalars(
        select(Article).options(selectinload(Article.source))
        .where(Article.story_id == story_id)
        .order_by(func.coalesce(Article.published_at, Article.collected_at).desc(), Article.id.desc())
    ).all()
    return [_article_out(a) for a in rows]


@app.get("/categories", response_model=list[CategoryOut])
def list_categories(session: Session = Depends(get_session)) -> list[CategoryOut]:
    story_counts = dict(session.execute(
        select(Story.primary_category, func.count(Story.id)).group_by(Story.primary_category)
    ).all())
    article_counts = dict(session.execute(
        select(Article.primary_category, func.count(Article.id)).group_by(Article.primary_category)
    ).all())
    return [
        CategoryOut(name=name, story_count=story_counts.get(name, 0),
                    article_count=article_counts.get(name, 0))
        for name in CATEGORIES
    ]


@app.get("/importance-levels", response_model=list[ImportanceLevelOut])
def list_importance_levels(session: Session = Depends(get_session)) -> list[ImportanceLevelOut]:
    counts = dict(session.execute(
        select(Story.importance_level, func.count(Story.id)).group_by(Story.importance_level)
    ).all())
    return [
        ImportanceLevelOut(level=level, story_count=counts.get(level, 0), rule=LEVEL_RULES[level])
        for level in IMPORTANCE_LEVELS
    ]


@app.get("/trending-candidates", response_model=list[TrendingCandidateOut])
def list_trending(
    window_hours: int = Query(24, ge=1, le=168),
    min_publishers: int = Query(2, ge=2, le=20),
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> list[TrendingCandidateOut]:
    return [TrendingCandidateOut(**c) for c in trending_candidates(
        session, window_hours=window_hours, min_publishers=min_publishers, limit=limit)]


@app.get("/collection-attempts", response_model=list[CollectionAttemptOut])
def list_attempts(
    limit: int = Query(50, ge=1, le=500),
    session: Session = Depends(get_session),
) -> list[CollectionAttemptOut]:
    rows = session.scalars(
        select(CollectionAttempt).order_by(CollectionAttempt.started_at.desc()).limit(limit)
    ).all()
    return [CollectionAttemptOut.model_validate(r, from_attributes=True) for r in rows]


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if not settings.admin_token:
        raise HTTPException(status_code=403, detail="collection API disabled: set TECH_RADAR_ADMIN_TOKEN")
    if not x_admin_token or not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status_code=401, detail="invalid admin token")


@app.post("/collect", response_model=CollectResponse, dependencies=[Depends(require_admin)])
def trigger_collection(
    source: list[str] | None = Query(None, description="Limit to these source keys"),
    session: Session = Depends(get_session),
) -> CollectResponse:
    """Run collection and processing now. Keep the server on localhost until auth exists."""
    results = run_collection(session, source_keys=source)
    return CollectResponse(
        results=[
            SourceRunOut(
                source_key=r.source_key,
                status=r.status,
                items_fetched=r.items_fetched,
                items_new=r.items_new,
                error=r.error,
            )
            for r in results
        ],
        total_new=sum(r.items_new for r in results),
        failed_sources=sum(r.status == "failed" for r in results),
    )
