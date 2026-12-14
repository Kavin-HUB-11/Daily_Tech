"""Trending candidates: stories with fresh coverage from several independent publishers.

A story is a candidate only when at least `min_publishers` independent publishers
reported it inside the current window. A single viral article never qualifies.
Each candidate carries a plain-language reason with the current and previous window counts.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.time import ensure_utc, utcnow
from app.db.models import Article, Story


def trending_candidates(session: Session, *, now: datetime | None = None, window_hours: int = 24,
                        min_publishers: int = 2, limit: int = 20) -> list[dict]:
    now = ensure_utc(now or utcnow())
    window = timedelta(hours=window_hours)
    start = now - window
    previous_start = start - window

    stories = session.scalars(
        select(Story).where(Story.latest_published_at >= previous_start,
                            Story.publisher_count >= min_publishers)
    ).all()

    candidates = []
    for story in stories:
        originals = session.scalars(
            select(Article).options(selectinload(Article.source))
            .where(Article.story_id == story.id, Article.duplicate_of_article_id.is_(None))
        ).all()
        recent = {a.publisher_normalized for a in originals
                  if a.published_at and start <= ensure_utc(a.published_at) <= now and a.publisher_normalized}
        previous = {a.publisher_normalized for a in originals
                    if a.published_at and previous_start <= ensure_utc(a.published_at) < start
                    and a.publisher_normalized}
        if len(recent) < min_publishers:
            continue
        candidates.append({
            "story_id": story.id,
            "headline": story.headline,
            "primary_category": story.primary_category,
            "importance_level": story.importance_level,
            "importance_score": story.importance_score,
            "publishers_in_window": len(recent),
            "publishers_previous_window": len(previous),
            "window_hours": window_hours,
            "reason": (f"{len(recent)} independent publishers in the last {window_hours}h "
                       f"(previous {window_hours}h: {len(previous)})"),
        })

    candidates.sort(key=lambda c: (-c["publishers_in_window"], -c["importance_score"], c["story_id"]))
    return candidates[:limit]
