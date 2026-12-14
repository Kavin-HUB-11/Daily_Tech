"""What gets sent to Telegram, and what is recorded so nothing is sent twice.

- Breaking alerts: CRITICAL stories, published in the last 48 hours, not yet alerted.
  A story is marked alerted only after Telegram confirms delivery, so a failed send is retried.
- Daily briefing: once per local calendar day, at the configured time in Asia/Kolkata.
- Retention: old articles and collection attempts are deleted so the database does not grow forever.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, select, update
from sqlalchemy.orm import Session

from app.core.time import ensure_utc
from app.db.models import Article, Briefing, CollectionAttempt, Story
from app.notifications.telegram import DeliveryError, TelegramSender
from app.processing.dates import to_display_zone

log = logging.getLogger(__name__)
ALERT_WINDOW = timedelta(hours=48)
BRIEFING_WINDOW = timedelta(hours=24)
BRIEFING_SIZE = 12
ALERTABLE_VERIFICATION = ("confirmed", "reported")


def lead_url(session: Session, story: Story) -> str:
    article = session.get(Article, story.lead_article_id) if story.lead_article_id else None
    if article is None:
        article = session.scalars(select(Article).where(Article.story_id == story.id).limit(1)).first()
    return article.url if article else ""


def format_alert(session: Session, story: Story) -> str:
    return "\n".join([
        f"BREAKING ({story.importance_level}) - {story.primary_category}",
        story.headline,
        f"{story.publisher_count} independent publisher(s) - {story.verification_status}",
        lead_url(session, story),
    ])


def send_breaking_alerts(session: Session, sender: TelegramSender, now: datetime) -> int:
    cutoff = ensure_utc(now) - ALERT_WINDOW
    stories = session.scalars(
        select(Story).where(
            Story.importance_level == "CRITICAL",
            Story.alerted_at.is_(None),
            Story.verification_status.in_(ALERTABLE_VERIFICATION),
            Story.latest_published_at >= cutoff,
        ).order_by(Story.importance_score.desc())
    ).all()
    sent = 0
    for story in stories:
        try:
            sender.send(format_alert(session, story))
        except DeliveryError as exc:
            log.error("alert_failed", extra={"story_id": story.id, "error": str(exc)})
            break  # Telegram is unhappy; stop and retry the rest next cycle
        story.alerted_at = ensure_utc(now)
        session.commit()
        sent += 1
    return sent


def briefing_text(session: Session, now: datetime) -> tuple[str, int]:
    cutoff = ensure_utc(now) - BRIEFING_WINDOW
    stories = session.scalars(
        select(Story).where(Story.latest_published_at >= cutoff)
        .order_by(Story.importance_score.desc()).limit(BRIEFING_SIZE)
    ).all()
    local = to_display_zone(now)
    lines = [f"Tech Radar briefing - {local:%d %b %Y}", ""]
    if not stories:
        lines.append("No stories collected in the last 24 hours.")
        return "\n".join(lines), 0
    for i, story in enumerate(stories, start=1):
        lines.append(f"{i}. [{story.importance_level}] {story.headline}")
        lines.append(f"   {story.primary_category} - {story.publisher_count} publisher(s) - {story.verification_status}")
        url = lead_url(session, story)
        if url:
            lines.append(f"   {url}")
        lines.append("")
    return "\n".join(lines).rstrip(), len(stories)


def send_briefing_if_due(session: Session, sender: TelegramSender, now: datetime,
                         hour: int, minute: int) -> bool:
    local = to_display_zone(now)
    if (local.hour, local.minute) < (hour, minute):
        return False
    local_date = local.date().isoformat()
    if session.scalar(select(exists().where(Briefing.local_date == local_date))):
        return False
    text, count = briefing_text(session, now)
    try:
        sender.send(text)
    except DeliveryError as exc:
        session.rollback()
        log.error("briefing_failed", extra={"local_date": local_date, "error": str(exc)})
        return False
    session.add(Briefing(local_date=local_date, sent_at=ensure_utc(now), story_count=count))
    session.commit()
    return True


def prune(session: Session, now: datetime, article_days: int, attempt_days: int) -> dict:
    now = ensure_utc(now)
    article_cutoff = now - timedelta(days=article_days)
    attempt_cutoff = now - timedelta(days=attempt_days)

    old_ids = select(Article.id).where(Article.collected_at < article_cutoff)
    # Keep references valid: a re-post pointing at a deleted original is detached, not dropped.
    session.execute(update(Article).where(Article.duplicate_of_article_id.in_(old_ids))
                    .values(duplicate_of_article_id=None))
    articles = session.execute(delete(Article).where(Article.collected_at < article_cutoff)).rowcount
    stories = session.execute(delete(Story).where(
        ~exists().where(Article.story_id == Story.id))).rowcount
    attempts = session.execute(delete(CollectionAttempt).where(
        CollectionAttempt.started_at < attempt_cutoff)).rowcount
    session.commit()
    return {"articles_deleted": articles, "stories_deleted": stories, "attempts_deleted": attempts}
