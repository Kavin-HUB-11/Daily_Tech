"""Explainable importance scoring.

Every story gets a 0-100 score built from six weighted components. Each component
records its value and a human-readable reason, and the full breakdown is stored
with the story, so the level can always be explained.

Design rules:
- Coverage counts distinct publishers AND distinct headlines, so one press release
  copied by ten sites scores as one piece of coverage.
- Publication volume has a low weight and is capped.
- Rumour and unverified stories cannot reach CRITICAL.
- A story with only one independent publisher cannot reach CRITICAL.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.time import ensure_utc

LEVEL_CRITICAL = "CRITICAL"
LEVEL_IMPORTANT = "IMPORTANT"
LEVEL_INTERESTING = "INTERESTING"
LEVEL_ORDER = {LEVEL_INTERESTING: 0, LEVEL_IMPORTANT: 1, LEVEL_CRITICAL: 2}

CRITICAL_THRESHOLD = 70.0
IMPORTANT_THRESHOLD = 45.0

WEIGHTS = {
    "freshness": 25,
    "credibility": 15,
    "industry_impact": 20,
    "independent_coverage": 20,
    "event_significance": 10,
    "technology_relevance": 10,
}

# Term -> weight. Weights are summed over distinct matched terms and capped.
IMPACT_TERMS: dict[str, int] = {
    "launch": 1, "launches": 1, "launched": 1, "release": 1, "released": 1, "releases": 1,
    "acquire": 2, "acquires": 2, "acquired": 2, "acquisition": 2, "merger": 2,
    "billion": 2, "million users": 2, "outage": 2, "breach": 2, "layoffs": 2,
    "regulation": 2, "antitrust": 2, "lawsuit": 1, "ipo": 2, "open-source": 1,
    "open source": 1, "standard": 1, "sdk": 1, "platform": 1,
}
SIGNIFICANCE_TERMS: dict[str, int] = {
    "critical": 2, "zero-day": 2, "zero day": 2, "actively exploited": 3, "remote code execution": 2,
    "cve-": 2, "first-ever": 2, "first ever": 2, "unprecedented": 2, "record": 1,
    "breach": 1, "outage": 1, "industry-changing": 2, "major": 1,
}


@dataclass(frozen=True)
class StoryScoreInput:
    latest_published_at: datetime | None
    credibility_max: float
    impact_text: str
    publisher_count: int
    distinct_headlines: int
    classification_strength: float
    verification_status: str


@dataclass(frozen=True)
class ImportanceResult:
    level: str
    score: float
    explanation: dict


def find_terms(text: str, lexicon: dict[str, int]) -> dict[str, int]:
    lowered = text.lower()
    hits = {}
    for term, weight in lexicon.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", lowered):
            hits[term] = weight
    return hits


def _freshness(latest: datetime | None, now: datetime) -> tuple[float, str]:
    if latest is None:
        return 0.0, "no publication date, so freshness cannot be judged"
    hours = (ensure_utc(now) - ensure_utc(latest)).total_seconds() / 3600
    if hours < 0:
        hours = 0.0
    if hours <= 6:
        return 1.0, f"latest report {hours:.1f}h old"
    if hours <= 24:
        return 0.8, f"latest report {hours:.1f}h old"
    if hours <= 48:
        return 0.5, f"latest report {hours:.1f}h old"
    if hours <= 168:
        return 0.2, f"latest report {hours / 24:.1f} days old"
    return 0.0, f"latest report {hours / 24:.0f} days old"


def score_story(inp: StoryScoreInput, now: datetime | None = None) -> ImportanceResult:
    now = now or datetime.now(timezone.utc)
    components = []

    fresh_value, fresh_reason = _freshness(inp.latest_published_at, now)
    components.append(("freshness", fresh_value, fresh_reason))

    components.append((
        "credibility", max(0.0, min(1.0, inp.credibility_max)),
        f"highest source credibility {inp.credibility_max:.2f}",
    ))

    impact = find_terms(inp.impact_text, IMPACT_TERMS)
    impact_value = min(sum(impact.values()), 4) / 4
    components.append((
        "industry_impact", impact_value,
        f"impact terms: {', '.join(sorted(impact)) or 'none'}",
    ))

    coverage_units = min(inp.publisher_count, inp.distinct_headlines, 4)
    components.append((
        "independent_coverage", coverage_units / 4,
        f"{inp.publisher_count} publisher(s), {inp.distinct_headlines} distinct headline(s); "
        f"syndicated identical headlines count once",
    ))

    significance = find_terms(inp.impact_text, SIGNIFICANCE_TERMS)
    significance_value = min(sum(significance.values()), 4) / 4
    components.append((
        "event_significance", significance_value,
        f"significance terms: {', '.join(sorted(significance)) or 'none'}",
    ))

    components.append((
        "technology_relevance", max(0.0, min(1.0, inp.classification_strength)),
        "category keywords matched" if inp.classification_strength > 0 else "no category keywords; category from source",
    ))

    breakdown = []
    total = 0.0
    for name, value, reason in components:
        points = round(WEIGHTS[name] * value, 2)
        total += points
        breakdown.append({
            "component": name, "weight": WEIGHTS[name], "value": round(value, 3),
            "points": points, "reason": reason,
        })
    total = round(total, 1)

    level = _level_for(total)
    caps = []
    if level == LEVEL_CRITICAL:
        if inp.verification_status in {"rumour", "unverified"}:
            caps.append({"rule": "verification", "from": LEVEL_CRITICAL, "to": LEVEL_IMPORTANT,
                         "reason": f"story is {inp.verification_status}; rumours and unverified "
                                   "reports cannot be critical"})
            level = LEVEL_IMPORTANT
        if inp.publisher_count < 2:
            caps.append({"rule": "single_publisher", "from": LEVEL_CRITICAL, "to": LEVEL_IMPORTANT,
                         "reason": "only one independent publisher covers this event"})
            level = LEVEL_IMPORTANT

    explanation = {
        "score": total,
        "level": level,
        "thresholds": {"critical": CRITICAL_THRESHOLD, "important": IMPORTANT_THRESHOLD},
        "components": breakdown,
        "caps": caps,
        "verification_status": inp.verification_status,
        "publisher_count": inp.publisher_count,
    }
    return ImportanceResult(level=level, score=total, explanation=explanation)


def _level_for(score: float) -> str:
    if score >= CRITICAL_THRESHOLD:
        return LEVEL_CRITICAL
    if score >= IMPORTANT_THRESHOLD:
        return LEVEL_IMPORTANT
    return LEVEL_INTERESTING
