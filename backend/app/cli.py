"""Command line entry points.

  python -m app.cli seed                 # insert default sources
  python -m app.cli collect              # run collection once
  python -m app.cli collect --source arxiv-ai
  python -m app.cli process              # classify, group and score pending articles
  python -m app.cli rescore              # refresh every story (freshness decays over time)
"""
from __future__ import annotations

import argparse
import json
import sys

from app.core.logging import configure_logging
from app.db.session import SessionLocal
from app.services.ingest import run_collection
from app.services.sources import seed_default_sources


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = argparse.ArgumentParser(prog="tech-radar")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed")
    sub.add_parser("process")
    sub.add_parser("rescore")
    sub.add_parser("run", help="collect every interval, send alerts and the daily briefing")
    sub.add_parser("cycle", help="one collect, alert, briefing and prune pass (for cron / GitHub Actions)")
    sub.add_parser("test-telegram", help="check the bot token and send a test message")
    sub.add_parser("briefing", help="send the briefing now (for testing; recorded as sent)")
    sub.add_parser("prune", help="delete old articles and attempts now")
    collect = sub.add_parser("collect")
    collect.add_argument("--source", action="append", dest="sources")
    args = parser.parse_args(argv)

    if args.command == "run":
        from app.scheduling.runner import run_forever
        run_forever()
        return 0
    if args.command == "cycle":
        import json as _json
        from app.scheduling.runner import build_sender, run_cycle
        report = run_cycle(build_sender())
        print(_json.dumps(report))
        # Non-zero only when every source failed, so a broken network shows up as a failed job.
        return 1 if report["sources_ok"] == 0 and report["sources_failed"] > 0 else 0
    if args.command == "test-telegram":
        from app.core.config import settings
        from app.notifications.telegram import DeliveryError, TelegramSender
        if not settings.telegram_bot_token or not settings.telegram_chat_id:
            print("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID first.")
            return 1
        sender = TelegramSender(settings.telegram_bot_token, settings.telegram_chat_id)
        try:
            username = sender.get_me()
            sender.send("Tech Radar is connected. Breaking alerts and the daily briefing will arrive here.")
        except DeliveryError as exc:
            print(f"FAILED: {exc}")
            return 1
        print(f"OK: bot @{username} sent a test message to chat {settings.telegram_chat_id}")
        return 0

    session = SessionLocal()
    try:
        if args.command == "seed":
            print(json.dumps({"seeded": seed_default_sources(session)}))
            return 0
        if args.command == "process":
            from app.services.stories import process_pending_articles
            print(json.dumps(process_pending_articles(session).as_log_fields()))
            return 0
        if args.command == "briefing":
            from app.core.config import settings
            from app.notifications.telegram import DeliveryError, TelegramSender
            from app.services.delivery import briefing_text
            from app.core.time import utcnow
            sender = TelegramSender(settings.telegram_bot_token or "", settings.telegram_chat_id or "")
            text, count = briefing_text(session, utcnow())
            try:
                sender.send(text)
            except DeliveryError as exc:
                print(f"FAILED: {exc}")
                return 1
            print(json.dumps({"sent_stories": count}))
            return 0
        if args.command == "prune":
            from app.core.config import settings
            from app.core.time import utcnow
            from app.services.delivery import prune
            print(json.dumps(prune(session, utcnow(), settings.retention_article_days,
                                   settings.retention_attempt_days)))
            return 0
        if args.command == "rescore":
            from app.services.stories import rescore_all_stories
            print(json.dumps({"rescored": rescore_all_stories(session)}))
            return 0
        seed_default_sources(session)  # idempotent: makes a fresh database usable
        results = run_collection(session, source_keys=args.sources)
        summary = [r.__dict__ | {"new_article_ids": len(r.new_article_ids)} for r in results]
        print(json.dumps(summary, indent=2, default=str))
        return 1 if results and all(r.status == "failed" for r in results) else 0
    finally:
        session.close()


if __name__ == "__main__":
    sys.exit(main())
