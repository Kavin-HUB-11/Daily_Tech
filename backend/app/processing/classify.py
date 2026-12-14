"""Category classification.

Classifier is a Protocol so an optional local-AI classifier (for example Ollama) can be
added later without changing the processing pipeline. Only the rule-based version
exists today; it is the fallback and is always available.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol, Sequence

from app.processing.taxonomy import CATEGORIES, CATEGORY_KEYWORDS, COMPANIES, keyword_weight

MAX_KEYWORDS = 12


@dataclass(frozen=True)
class Classification:
    primary: str
    categories: tuple[str, ...]
    keywords: tuple[str, ...]
    scores: dict[str, int] = field(default_factory=dict)
    method: str = "keyword_rules"
    strength: float = 0.0  # 0..1, how well the text supported the primary category
    companies: tuple[str, ...] = ()


class Classifier(Protocol):
    name: str

    def classify(self, title: str, summary: str | None,
                 source_categories: Sequence[str]) -> Classification: ...


@lru_cache(maxsize=None)
def _pattern(keyword: str) -> re.Pattern[str]:
    # Not preceded or followed by a letter/digit. Hyphen-friendly so "meta-analysis" does not count as Meta.
    return re.compile(rf"(?<![a-z0-9]){re.escape(keyword.lower())}(?![a-z0-9])")


def detect_companies(text: str) -> tuple[str, ...]:
    found = []
    for name in COMPANIES:
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9-])", text, re.IGNORECASE):
            if name.lower() not in {f.lower() for f in found}:
                found.append(name)
    return tuple(found)


class RuleBasedClassifier:
    name = "keyword_rules_v1"

    def classify(self, title: str, summary: str | None,
                 source_categories: Sequence[str]) -> Classification:
        text = f"{title}. {summary or ''}".lower()
        scores: dict[str, int] = {}
        keywords: list[str] = []
        for category, words in CATEGORY_KEYWORDS.items():
            hits = [w for w in words if _pattern(w).search(text)]
            if hits:
                scores[category] = sum(keyword_weight(w) for w in hits)
                keywords.extend(hits)

        companies = detect_companies(f"{title}. {summary or ''}")
        if not scores:
            # No rule fired. Use the source's first declared category, and say so.
            fallback = next((c for c in source_categories if c in CATEGORIES), CATEGORIES[10])
            return Classification(
                primary=fallback,
                categories=(fallback,),
                keywords=(),
                scores={},
                method="source_hint" if source_categories else "default",
                strength=0.0,
                companies=companies,
            )

        ordered = sorted(scores, key=lambda c: (-scores[c], CATEGORIES.index(c)))
        primary = ordered[0]
        unique_keywords = tuple(dict.fromkeys(keywords))[:MAX_KEYWORDS]
        strength = min(1.0, scores[primary] / 3)
        return Classification(
            primary=primary,
            categories=tuple(ordered),
            keywords=unique_keywords,
            scores=scores,
            method=self.name,
            strength=strength,
            companies=companies,
        )
