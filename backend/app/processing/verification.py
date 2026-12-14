"""Verification status from reporting language.

This is a heuristic about how a story is worded, not a fact check. It exists so
that rumours are never presented as confirmed announcements.
"""
from __future__ import annotations

import re

RUMOUR_PATTERNS = (
    r"\breportedly\b", r"\brumou?rs?\b", r"\bsources? say\b", r"\bpeople familiar\b",
    r"\bunconfirmed\b", r"\bleaked?\b", r"\ballegedly\b", r"\bis said to\b", r"\bmay launch\b",
    r"\bcould launch\b", r"\bin talks\b", r"\baccording to (?:sources|reports)\b", r"\bspeculat",
)
CONFIRMED_PATTERNS = (
    r"\bannounces?\b", r"\bannounced\b", r"\breleases?\b", r"\breleased\b", r"\blaunch(?:es|ed)?\b",
    r"\bconfirms?\b", r"\bconfirmed\b", r"\bunveils?\b", r"\bunveiled\b", r"\bacquires?\b",
    r"\bacquired\b", r"\bofficially\b", r"\brolls? out\b", r"\bpublished\b",
)

_RUMOUR = [re.compile(p, re.IGNORECASE) for p in RUMOUR_PATTERNS]
_CONFIRMED = [re.compile(p, re.IGNORECASE) for p in CONFIRMED_PATTERNS]


def article_signal(title: str, summary: str | None) -> str:
    """'rumour', 'confirmed' or 'neutral' for one article's wording."""
    text = f"{title}. {summary or ''}"
    if any(p.search(text) for p in _RUMOUR):
        return "rumour"
    if any(p.search(text) for p in _CONFIRMED):
        return "confirmed"
    return "neutral"


def story_verification(signals: list[tuple[str, float]], publisher_count: int) -> str:
    """Combine article signals into one status.

    signals: (article_signal, source_credibility) for each original article.
    Rules: any rumour wording makes the story a rumour, even when other reports
    use confirming language. Confirmed needs confirming wording plus either a
    credible source (>= 0.8) or two independent publishers.
    """
    if not signals:
        return "unverified"
    statuses = [s for s, _ in signals]
    credibility_max = max(c for _, c in signals)
    if "rumour" in statuses:
        return "rumour"
    if "confirmed" in statuses and (credibility_max >= 0.8 or publisher_count >= 2):
        return "confirmed"
    if credibility_max < 0.6:
        return "unverified"
    return "reported"
