"""Date handling.

Rules:
- Stored datetimes are UTC. Display conversion uses the configured zone (Asia/Kolkata).
- Publication dates come from feeds. Naive timestamps without an offset are rejected
  rather than guessed.
- Event dates are only set when the text explicitly says "on <date> <year>".
  Nothing is inferred from the publication date.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.time import ensure_utc

DISPLAY_ZONE = ZoneInfo(settings.timezone)

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
_MONTH_PATTERN = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_EXPLICIT_EVENT = re.compile(
    rf"\bon\s+{_MONTH_PATTERN}\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.IGNORECASE
)


def parse_feed_date(value: str | None) -> datetime | None:
    """Parse RFC 2822 or ISO 8601 feed dates into aware UTC. Returns None when unsure."""
    if not value or not str(value).strip():
        return None
    text = str(value).strip()
    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def to_display_zone(value: datetime | None) -> datetime | None:
    aware = ensure_utc(value)
    return aware.astimezone(DISPLAY_ZONE) if aware else None


def extract_explicit_event_date(text: str | None) -> datetime | None:
    """Find 'on December 3, 2026' style dates. Returns midnight in Asia/Kolkata, as UTC."""
    if not text:
        return None
    match = _EXPLICIT_EVENT.search(text)
    if not match:
        return None
    month = _MONTHS.get(_month_key(match.group(1)))
    if month is None:
        return None
    try:
        local = datetime(int(match.group(3)), month, int(match.group(2)), tzinfo=DISPLAY_ZONE)
    except ValueError:
        return None
    return local.astimezone(timezone.utc)


def _month_key(name: str) -> str:
    return name.lower()[:3]


MAX_FUTURE_SKEW = timedelta(days=1)
MIN_PLAUSIBLE_PUBLISH = datetime(1995, 1, 1, tzinfo=timezone.utc)


def sanitize_published_at(value: datetime | None, now: datetime) -> datetime | None:
    """Drop publication dates that cannot be right: more than a day in the future, or
    before the web existed. A bad feed date must not make an old story look new."""
    if value is None:
        return None
    aware = ensure_utc(value)
    if aware is None or aware > now + MAX_FUTURE_SKEW or aware < MIN_PLAUSIBLE_PUBLISH:
        return None
    return aware
