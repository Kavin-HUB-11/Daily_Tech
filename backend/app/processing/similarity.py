"""Headline similarity for duplicate detection and same-event grouping.

Design choice: matching is deliberately conservative. Sharing a company or a
technology name is NOT enough to group two stories. Grouping requires:
  - both publication dates present and within 48 hours of each other,
  - substantial overlap of content words (Jaccard >= 0.5, at least 4 shared),
  - at least two shared proper nouns (names of companies, products, places),
  - no conflicting figures when both headlines contain numbers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.time import ensure_utc

GROUP_WINDOW = timedelta(hours=48)
MIN_JACCARD = 0.5
MIN_SHARED_TOKENS = 4
MIN_SHARED_PROPER = 2
DUPLICATE_JACCARD = 0.9

# Stopwords include generic headline openers so that "Breaking:" or "Report:"
# does not count as a shared proper noun.
STOPWORDS = frozenset("""
a an and are as at be been being by for from how in into is it its of on or over
that the their this to vs via why with after amid while will can has have had was
were not no new now just first latest says said could may might should would get
gets set using use make breaking exclusive report reports update updates watch live
opinion review what when who where here more most than also about out up down
""".split())

_WORD = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True)
class ArticleFacts:
    """Everything the matcher needs about one article. Pure data, no ORM objects."""

    article_id: int
    title: str
    publisher: str | None
    published_at: datetime | None
    tokens: frozenset[str]
    proper: frozenset[str]
    numbers: frozenset[str]
    title_key: str


@dataclass(frozen=True)
class EventMatch:
    matched: bool
    jaccard: float
    shared_tokens: int
    shared_proper: int
    reason: str


def build_facts(article_id: int, title: str, publisher: str | None,
                published_at: datetime | None) -> ArticleFacts:
    words = _WORD.findall(title)
    tokens = {w.lower() for w in words if len(w) > 1 and w.lower() not in STOPWORDS and not _has_digit(w)}
    proper = {w.lower() for w in words if w[0].isupper() and len(w) > 1
              and w.lower() not in STOPWORDS and not _has_digit(w)}
    numbers = {w.lower() for w in words if _has_digit(w)}
    title_key = " ".join(w.lower() for w in words)
    return ArticleFacts(
        article_id=article_id,
        title=title,
        publisher=publisher,
        published_at=ensure_utc(published_at),
        tokens=frozenset(tokens),
        proper=frozenset(proper),
        numbers=frozenset(numbers),
        title_key=title_key,
    )


def _has_digit(word: str) -> bool:
    return any(ch.isdigit() for ch in word)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def within_window(a: ArticleFacts, b: ArticleFacts, window: timedelta = GROUP_WINDOW) -> bool:
    if a.published_at is None or b.published_at is None:
        return False
    return abs(a.published_at - b.published_at) <= window


def same_event(a: ArticleFacts, b: ArticleFacts) -> EventMatch:
    """Decide whether two articles report the same underlying event. Errs toward 'no'."""
    shared = len(a.tokens & b.tokens)
    shared_proper = len(a.proper & b.proper)
    score = jaccard(a.tokens, b.tokens)

    def no(reason: str) -> EventMatch:
        return EventMatch(False, round(score, 3), shared, shared_proper, reason)

    if a.published_at is None or b.published_at is None:
        return no("missing publication date")
    if not within_window(a, b):
        return no("outside 48 hour window")
    if score < MIN_JACCARD:
        return no("low headline overlap")
    if shared < MIN_SHARED_TOKENS:
        return no("too few shared content words")
    if shared_proper < MIN_SHARED_PROPER:
        return no("fewer than two shared proper nouns")
    if a.numbers and b.numbers and not (a.numbers & b.numbers):
        return no("conflicting figures")
    return EventMatch(True, round(score, 3), shared, shared_proper, "same event")


def is_duplicate(a: ArticleFacts, b: ArticleFacts) -> bool:
    """Same publisher reporting the same headline: a re-post, not a new report.

    Different publishers with identical headlines are NOT duplicates. They are
    syndicated copies, handled later by collapsing headline counts in scoring.
    """
    if not a.publisher or a.publisher != b.publisher:
        return False
    if a.title_key == b.title_key:
        return True
    if not within_window(a, b):
        return False
    return (
        jaccard(a.tokens, b.tokens) >= DUPLICATE_JACCARD
        and a.numbers == b.numbers
    )
