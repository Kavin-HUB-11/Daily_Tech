from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.registry import DEFAULT_SOURCES
from app.db.models import Source


def seed_default_sources(session: Session) -> int:
    """Insert default sources that do not exist yet. Existing rows are never overwritten,
    so edits made later (disable, change endpoint) survive restarts."""
    existing = set(session.scalars(select(Source.key)).all())
    added = 0
    for cfg in DEFAULT_SOURCES:
        if cfg["key"] in existing:
            continue
        session.add(
            Source(
                key=cfg["key"],
                name=cfg["name"],
                adapter=cfg["adapter"],
                endpoint=cfg["endpoint"],
                source_type=cfg["source_type"],
                categories=cfg["categories"],
                credibility=cfg["credibility"],
                enabled=True,
            )
        )
        added += 1
    session.commit()
    return added
