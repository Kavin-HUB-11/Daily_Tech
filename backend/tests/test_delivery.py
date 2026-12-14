"""Telegram delivery: alerts sent once, retried after failure, briefing once per day,
retention, and the admin guard on /collect. Telegram is mocked at the HTTP layer."""
import dataclasses
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api import main as api_main
from app.db.models import Article, Briefing, CollectionAttempt, Source, Story
from app.notifications.telegram import DeliveryError, TelegramSender, split_message
from app.services.delivery import (
    briefing_text,
    prune,
    send_breaking_alerts,
    send_briefing_if_due,
)
from tests.builders import add_article, add_source

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)  # 17:30 in Asia/Kolkata


class FakeSender:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, text):
        if self.fail:
            raise DeliveryError("telegram down")
        self.sent.append(text)


def make_story(session, source, *, headline="Critical zero-day in Kubernetes ingress",
               level="CRITICAL", verification="confirmed", hours_ago=2, url=None):
    url = url or f"https://pub.example/{abs(hash(headline))}"
    article = add_article(session, source, title=headline, url=url, publisher="Pub A",
                          published_at=NOW - timedelta(hours=hours_ago))
    story = Story(headline=headline, primary_category="Cybersecurity", importance_level=level,
                  importance_score=80.0 if level == "CRITICAL" else 30.0,
                  verification_status=verification, publisher_count=2,
                  latest_published_at=NOW - timedelta(hours=hours_ago),
                  lead_article_id=article.id)
    session.add(story)
    session.flush()
    article.story_id = story.id
    session.commit()
    return story


def test_split_message_keeps_lines_whole_and_respects_limit():
    text = "\n".join(f"line {i} " + "x" * 90 for i in range(100))
    chunks = split_message(text, limit=1000)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)
    assert "\n".join(chunks).count("line ") == 100


def test_telegram_sender_posts_to_bot_api_and_fails_loudly():
    calls = []

    def handler(request):
        calls.append((str(request.url), request.read()))
        return httpx.Response(200, json={"ok": True, "result": {}})

    sender = TelegramSender("123:SECRET", "555", client=httpx.Client(transport=httpx.MockTransport(handler)))
    sender.send("hello")
    assert calls[0][0] == "https://api.telegram.org/bot123:SECRET/sendMessage"
    assert b'"chat_id":"555"' in calls[0][1] or b'"chat_id": "555"' in calls[0][1]

    bad = TelegramSender("1:x", "555", client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(401, json={"ok": False, "description": "Unauthorized"}))))
    try:
        bad.send("hello")
    except DeliveryError as exc:
        assert "401" in str(exc)
    else:
        raise AssertionError("expected DeliveryError")


def test_critical_alert_is_sent_once_and_never_resent(session):
    src = add_source(session, "sec", categories="Cybersecurity")
    make_story(session, src)
    sender = FakeSender()
    assert send_breaking_alerts(session, sender, NOW) == 1
    assert send_breaking_alerts(session, sender, NOW + timedelta(minutes=30)) == 0
    assert len(sender.sent) == 1
    assert "BREAKING (CRITICAL)" in sender.sent[0]
    assert "https://pub.example/" in sender.sent[0]  # original link is included


def test_failed_alert_is_retried_not_lost(session):
    src = add_source(session, "sec", categories="Cybersecurity")
    story = make_story(session, src)
    assert send_breaking_alerts(session, FakeSender(fail=True), NOW) == 0
    session.expire_all()
    assert session.get(Story, story.id).alerted_at is None
    assert send_breaking_alerts(session, FakeSender(), NOW + timedelta(minutes=30)) == 1


def test_only_critical_confirmed_or_reported_recent_stories_alert(session):
    src = add_source(session, "sec", categories="Cybersecurity")
    make_story(session, src, headline="Rumoured zero-day in router firmware", verification="rumour")
    make_story(session, src, headline="Important patch for database engine", level="IMPORTANT")
    make_story(session, src, headline="Old critical bulletin about a 2019 flaw", hours_ago=72)
    sender = FakeSender()
    assert send_breaking_alerts(session, sender, NOW) == 0
    assert sender.sent == []


def test_briefing_waits_for_the_configured_time_and_sends_once_per_day(session):
    src = add_source(session, "ai", categories="Artificial Intelligence and Generative AI")
    make_story(session, src, headline="Anthropic releases Claude agent SDK", level="IMPORTANT",
               verification="reported")
    early = datetime(2026, 12, 6, 1, 0, tzinfo=timezone.utc)   # 06:30 IST, before 07:00
    sender = FakeSender()
    assert send_briefing_if_due(session, sender, early, 7, 0) is False
    on_time = datetime(2026, 12, 6, 2, 0, tzinfo=timezone.utc)  # 07:30 IST
    assert send_briefing_if_due(session, sender, on_time, 7, 0) is True
    assert send_briefing_if_due(session, sender, on_time + timedelta(hours=3), 7, 0) is False
    assert len(sender.sent) == 1
    assert "Tech Radar briefing" in sender.sent[0]
    assert session.scalar(select(func.count(Briefing.id))) == 1


def test_briefing_is_not_recorded_when_delivery_fails(session):
    on_time = datetime(2026, 12, 6, 2, 0, tzinfo=timezone.utc)
    assert send_briefing_if_due(session, FakeSender(fail=True), on_time, 7, 0) is False
    assert session.scalar(select(func.count(Briefing.id))) == 0
    assert send_briefing_if_due(session, FakeSender(), on_time, 7, 0) is True


def test_briefing_with_no_recent_stories_still_says_so(session):
    text, count = briefing_text(session, NOW)
    assert count == 0
    assert "No stories collected" in text


def test_prune_removes_old_articles_and_orphaned_stories_but_keeps_recent(session):
    src = add_source(session, "ai")
    old = add_article(session, src, title="Old item", url="https://old.example/1", publisher="P",
                      published_at=NOW - timedelta(days=200))
    old.collected_at = NOW - timedelta(days=200)
    new = add_article(session, src, title="New item", url="https://new.example/1", publisher="P",
                      published_at=NOW)
    old_story = Story(headline="Old item", primary_category="Cybersecurity", importance_level="INTERESTING",
                      importance_score=1, verification_status="reported")
    session.add(old_story)
    session.flush()
    old.story_id = old_story.id
    session.add(CollectionAttempt(source_key="ai", started_at=NOW - timedelta(days=90), status="success"))
    session.commit()

    report = prune(session, NOW, article_days=60, attempt_days=30)
    assert report == {"articles_deleted": 1, "stories_deleted": 1, "attempts_deleted": 1}
    assert session.scalar(select(func.count(Article.id))) == 1
    assert session.get(Article, new.id) is not None


def test_collect_endpoint_refuses_without_the_admin_token(monkeypatch):
    monkeypatch.setattr(api_main, "settings", dataclasses.replace(api_main.settings, admin_token=None))
    with TestClient(api_main.app) as client:
        assert client.post("/collect").status_code == 403


def test_collect_endpoint_requires_the_correct_token(monkeypatch):
    monkeypatch.setattr(api_main, "settings", dataclasses.replace(api_main.settings, admin_token="s3cret"))
    with TestClient(api_main.app) as client:
        assert client.post("/collect").status_code == 401
        assert client.post("/collect", headers={"x-admin-token": "wrong"}).status_code == 401


def test_scheduler_cycle_seeds_sources_on_a_fresh_database(monkeypatch):
    """Regression: a fresh database used to run a cycle that collected nothing."""
    import app.scheduling.runner as runner
    from app.db.session import SessionLocal

    monkeypatch.setattr(runner, "run_collection", lambda session, **kw: [])
    runner.run_cycle(None)
    session = SessionLocal()
    try:
        assert session.scalar(select(func.count(Source.id))) >= 4
    finally:
        session.close()
