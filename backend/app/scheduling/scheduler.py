"""Periodic collection. APScheduler is added when the scheduler is enabled; the
pipeline itself is callable on its own (see POST /collect and the CLI)."""
from __future__ import annotations

import logging

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.ingest import run_collection

log = logging.getLogger(__name__)


def collection_job() -> None:
    session = SessionLocal()
    try:
        results = run_collection(session)
        log.info("collection_run_done", extra={"sources": len(results),
                 "failed": sum(r.status == "failed" for r in results)})
    finally:
        session.close()


def interval_seconds() -> int:
    return settings.collection_interval_minutes * 60
