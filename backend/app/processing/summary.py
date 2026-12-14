"""Summaries that never go beyond the source text.

Summarizer is a Protocol. FeedDescriptionSummarizer is the default: it selects
sentences that already exist in feed descriptions. It does not paraphrase or
combine facts. If no description exists, the summary says so instead of
expanding a headline into claims.

OllamaSummarizer is a placeholder for the optional local-AI integration. It reports
itself unavailable until it is configured, and processing falls back automatically.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Protocol, Sequence

from app.processing.normalize import clean_text

MAX_SENTENCES = 3
MIN_SENTENCE_CHARS = 25
HEADLINE_ONLY_TEXT = (
    "Only a headline is available. No article text has been extracted, so no details are summarised."
)
_BOILERPLATE = re.compile(r"read more|continue reading|view full coverage|google news|comprehensive coverage", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


@dataclass(frozen=True)
class Evidence:
    title: str
    publisher: str | None
    description: str | None


@dataclass(frozen=True)
class Summary:
    text: str
    method: str
    sentence_count: int
    grounded: bool  # True only when every sentence is taken from source text


class SummarizerUnavailable(Exception):
    pass


class Summarizer(Protocol):
    name: str

    def summarize(self, headline: str, evidence: Sequence[Evidence]) -> Summary: ...


def _usable_sentences(description: str, headline: str, publisher: str | None) -> list[str]:
    cleaned = clean_text(description) or ""
    if publisher:
        cleaned = cleaned.replace(publisher, " ")
    sentences = []
    for part in _SENTENCE_SPLIT.split(cleaned):
        sentence = re.sub(r"\s+", " ", part).strip()
        if len(sentence) < MIN_SENTENCE_CHARS or _BOILERPLATE.search(sentence):
            continue
        if sentence.lower().rstrip(".") == headline.lower().rstrip("."):
            continue  # a description that just repeats the headline adds no evidence
        sentences.append(sentence)
    return sentences


class FeedDescriptionSummarizer:
    name = "feed_description_v1"

    def summarize(self, headline: str, evidence: Sequence[Evidence]) -> Summary:
        chosen: list[str] = []
        seen: set[str] = set()
        for item in sorted(evidence, key=lambda e: -len(e.description or "")):
            for sentence in _usable_sentences(item.description or "", headline, item.publisher):
                key = sentence.lower()
                if key in seen:
                    continue
                seen.add(key)
                chosen.append(sentence)
                if len(chosen) == MAX_SENTENCES:
                    break
            if len(chosen) == MAX_SENTENCES:
                break

        if not chosen:
            return Summary(HEADLINE_ONLY_TEXT, "headline_only", 0, grounded=False)
        return Summary(" ".join(chosen), self.name, len(chosen), grounded=True)


class OllamaSummarizer:
    """Optional local summariser. Inactive unless TECH_RADAR_OLLAMA_URL is set.

    Not implemented yet: calling it raises SummarizerUnavailable so the pipeline
    uses FeedDescriptionSummarizer instead. When implemented, its output must
    still be checked against the source text before it is stored.
    """

    name = "ollama_v0_placeholder"

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = base_url or os.getenv("TECH_RADAR_OLLAMA_URL")

    def available(self) -> bool:
        return bool(self.base_url)

    def summarize(self, headline: str, evidence: Sequence[Evidence]) -> Summary:
        raise SummarizerUnavailable("Ollama summarisation is not implemented in this milestone")
