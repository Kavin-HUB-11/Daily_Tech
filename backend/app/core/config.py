"""Runtime configuration, read from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _clean(value: str | None) -> str | None:
    """Secrets pasted into GitHub or .env often carry a trailing newline or spaces.
    Strip them so they never end up inside a URL."""
    cleaned = (value or "").strip()
    return cleaned or None


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    database_url: str
    http_timeout_seconds: float
    http_max_retries: int
    user_agent: str
    log_level: str
    collection_interval_minutes: int
    timezone: str
    page_min_interval_seconds: float
    telegram_bot_token: str | None
    telegram_chat_id: str | None
    briefing_hour: int
    briefing_minute: int
    retention_article_days: int
    retention_attempt_days: int
    admin_token: str | None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.getenv("TECH_RADAR_DATABASE_URL", "sqlite:///./tech_radar.db"),
            http_timeout_seconds=_env_float("TECH_RADAR_HTTP_TIMEOUT", 15.0),
            http_max_retries=_env_int("TECH_RADAR_HTTP_RETRIES", 2),
            user_agent=os.getenv(
                "TECH_RADAR_USER_AGENT",
                "TechRadar/0.1 (personal news aggregator; contact: set-your-email@example.com)",
            ),
            log_level=os.getenv("TECH_RADAR_LOG_LEVEL", "INFO").upper(),
            collection_interval_minutes=_env_int("TECH_RADAR_COLLECTION_INTERVAL", 30),
            timezone=os.getenv("TECH_RADAR_TIMEZONE", "Asia/Kolkata"),
            page_min_interval_seconds=_env_float("TECH_RADAR_PAGE_MIN_INTERVAL", 1.0),
            telegram_bot_token=_clean(os.getenv("TELEGRAM_BOT_TOKEN")),
            telegram_chat_id=_clean(os.getenv("TELEGRAM_CHAT_ID")),
            briefing_hour=_env_int("TECH_RADAR_BRIEFING_HOUR", 7),
            briefing_minute=_env_int("TECH_RADAR_BRIEFING_MINUTE", 0),
            retention_article_days=_env_int("TECH_RADAR_RETENTION_ARTICLE_DAYS", 60),
            retention_attempt_days=_env_int("TECH_RADAR_RETENTION_ATTEMPT_DAYS", 30),
            admin_token=os.getenv("TECH_RADAR_ADMIN_TOKEN") or None,
        )


settings = Settings.from_env()
