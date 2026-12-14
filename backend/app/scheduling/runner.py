"""The unattended loop: collect, process, send alerts, send the briefing when due, prune.

One cycle never stops the loop. Any exception is logged and the next cycle runs.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime

from app.core.config import settings
from app.core.time import utcnow
from app.db.session import SessionLocal
from app.notifications.telegram import TelegramSender
from app.services.delivery import prune, send_breaking_alerts, send_briefing_if_due
from app.services.ingest import run_collection
from app.services.sources import seed_default_sources

log = logging.getLogger(__name__)


def build_sender() -> TelegramSender | None:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        log.warning("telegram_not_configured: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
        return None
    return TelegramSender(settings.telegram_bot_token, settings.telegram_chat_id)


def run_cycle(sender: TelegramSender | None, now: datetime | None = None) -> dict:
    now = now or utcnow()
    session = SessionLocal()
    try:
        seed_default_sources(session)  # idempotent; a fresh database would otherwise collect nothing
        results = run_collection(session)
        report = {
            "sources_ok": sum(r.status == "success" for r in results),
            "sources_failed": sum(r.status == "failed" for r in results),
            "new_articles": sum(r.items_new for r in results),
        }
        if sender is not None:
            report["alerts_sent"] = send_breaking_alerts(session, sender, now)
            report["briefing_sent"] = send_briefing_if_due(
                session, sender, now, settings.briefing_hour, settings.briefing_minute)
        report.update(prune(session, now, settings.retention_article_days, settings.retention_attempt_days))
        log.info("cycle_done", extra=report)
        return report
    finally:
        session.close()


def run_forever(interval_minutes: int | None = None) -> None:
    sender = build_sender()
    interval = (interval_minutes or settings.collection_interval_minutes) * 60
    log.info("runner_started", extra={"interval_minutes": interval // 60,
                                      "telegram": sender is not None})
    while True:
        try:
            run_cycle(sender)
        except Exception:  # noqa: BLE001 - the loop must survive any single failure
            log.exception("cycle_failed")
        time.sleep(interval)
