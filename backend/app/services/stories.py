"""Processing orchestrator: enrich pending articles, group them, and refresh stories.

Flow for each pending article:
  classify -> detect publisher/title keys -> extract explicit event date ->
  place in a story (duplicate, same event, or new) -> mark done.
Then every story that gained a member is recomputed once: publisher counts, lead
headline, verification, importance score and explanation, summary.

Each article is committed on its own, so one bad article is marked 'failed' and
the rest continue.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.time import utcnow
from app.db.models import Article, Story
from app.processing.classify import Classifier, RuleBasedClassifier
from app.processing.dates import extract_explicit_event_date
from app.processing.normalize import normalize_publisher
from app.processing.scoring import StoryScoreInput, find_terms, score_story, IMPACT_TERMS
from app.processing.similarity import build_facts
from app.processing.summary import (
    Evidence,
    FeedDescriptionSummarizer,
    Summarizer,
    SummarizerUnavailable,
)
from app.processing.taxonomy import CATEGORIES
from app.processing.verification import article_signal, story_verification
from app.services.grouping import place_article

log = logging.getLogger(__name__)
_FAR_FUTURE = datetime.max.replace(tzinfo=timezone.utc)


@dataclass
class ProcessingReport:
    articles_seen: int = 0
    articles_done: int = 0
    articles_failed: int = 0
    duplicates: int = 0
    joined_existing_stories: int = 0
    new_stories: int = 0
    stories_recomputed: int = 0
    failed_article_ids: list[int] = field(default_factory=list)

    def as_log_fields(self) -> dict:
        return {
            "articles_seen": self.articles_seen, "articles_done": self.articles_done,
            "articles_failed": self.articles_failed, "duplicates": self.duplicates,
            "new_stories": self.new_stories, "joined_existing_stories": self.joined_existing_stories,
            "stories_recomputed": self.stories_recomputed,
        }


def process_pending_articles(session: Session, *, classifier: Classifier | None = None,
                             summarizer: Summarizer | None = None,
                             now: datetime | None = None) -> ProcessingReport:
    classifier = classifier or RuleBasedClassifier()
    summarizer = summarizer or FeedDescriptionSummarizer()
    now = now or utcnow()
    report = ProcessingReport()

    pending_ids = list(session.scalars(
        select(Article.id).where(Article.processing_status == "pending").order_by(Article.id)
    ).all())
    report.articles_seen = len(pending_ids)

    touched: set[int] = set()
    for article_id in pending_ids:
        try:
            article = session.get(Article, article_id, options=[selectinload(Article.source)])
            story_id, is_dup = _process_one(session, article, classifier, now, report)
            touched.add(story_id)
            session.commit()
            report.articles_done += 1
            report.duplicates += int(is_dup)
        except Exception:  # noqa: BLE001 - isolate one article's failure
            session.rollback()
            article = session.get(Article, article_id)
            if article is not None:
                article.processing_status = "failed"
                session.commit()
            report.articles_failed += 1
            report.failed_article_ids.append(article_id)
            log.exception("article_processing_failed", extra={"article_id": article_id})

    for story_id in touched:
        story = session.get(Story, story_id)
        if story is None:
            continue
        recompute_story(session, story, summarizer=summarizer, now=now)
        session.commit()
        report.stories_recomputed += 1
    return report


def _process_one(session: Session, article: Article, classifier: Classifier, now: datetime,
                 report: ProcessingReport) -> tuple[int, bool]:
    source_categories = [c for c in (article.source.categories or "").split(",") if c]
    cls = classifier.classify(article.title, article.summary, source_categories)

    article.primary_category = cls.primary
    article.categories_json = json.dumps(list(cls.categories))
    article.keywords_json = json.dumps(list(cls.keywords))
    article.companies_json = json.dumps(list(cls.companies))
    article.classification_strength = cls.strength
    article.publisher_normalized = normalize_publisher(article.publisher or article.host)
    article.title_normalized = build_facts(article.id, article.title, None, None).title_key
    article.verification_signal = article_signal(article.title, article.summary)

    event = extract_explicit_event_date(f"{article.title}. {article.summary or ''}")
    if event is not None:
        article.event_at = event
        article.event_date_source = "explicit_text"

    placement = place_article(session, article, default_headline_category=cls.primary, now=now)
    article.story_id = placement.story_id
    article.duplicate_of_article_id = placement.duplicate_of_article_id
    article.processing_status = "done"
    if placement.created_story:
        report.new_stories += 1
    elif placement.duplicate_of_article_id is None:
        report.joined_existing_stories += 1
    return placement.story_id, placement.duplicate_of_article_id is not None


def recompute_story(session: Session, story: Story, *, summarizer: Summarizer | None = None,
                    now: datetime | None = None) -> None:
    now = now or utcnow()
    summarizer = summarizer or FeedDescriptionSummarizer()
    members = list(session.scalars(
        select(Article).options(selectinload(Article.source)).where(Article.story_id == story.id)
    ).all())
    originals = [a for a in members if a.duplicate_of_article_id is None] or members

    publishers = {a.publisher_normalized for a in originals if a.publisher_normalized}
    distinct_headlines = {a.title_normalized or a.title.lower() for a in originals}
    dated = [a.published_at for a in originals if a.published_at is not None]
    credibility_max = max((a.source.credibility for a in originals), default=0.0)

    lead = min(originals, key=lambda a: (
        -(a.source.credibility), a.published_at is None,
        a.published_at or _FAR_FUTURE, a.id,
    ))

    category_votes = Counter(a.primary_category for a in originals if a.primary_category)
    primary = _pick_primary(category_votes, lead.primary_category)
    categories = _ranked(a.categories_json for a in originals)
    keywords = _ranked(a.keywords_json for a in originals)[:10]
    companies = _ranked(a.companies_json for a in originals)

    signals = [(a.verification_signal or "neutral", a.source.credibility) for a in originals]
    verification = story_verification(signals, len(publishers))

    impact_text = " ".join(f"{a.title}. {a.summary or ''}" for a in originals)
    strength = max((a.classification_strength or 0.0) for a in originals)
    latest = max(dated) if dated else None
    result = score_story(
        StoryScoreInput(
            latest_published_at=latest,
            credibility_max=credibility_max,
            impact_text=impact_text,
            publisher_count=len(publishers),
            distinct_headlines=len(distinct_headlines),
            classification_strength=strength,
            verification_status=verification,
        ),
        now=now,
    )

    evidence = [Evidence(a.title, a.publisher, a.summary) for a in originals]
    summary = _summarize(summarizer, lead.title, evidence)

    event_candidates = [a for a in originals if a.event_at is not None]
    event = min(event_candidates, key=lambda a: a.event_at) if event_candidates else None

    impact_terms = sorted(find_terms(impact_text, IMPACT_TERMS))
    story.headline = lead.title
    story.lead_article_id = lead.id
    story.primary_category = primary
    story.categories_json = json.dumps(categories)
    story.keywords_json = json.dumps(keywords)
    story.companies_json = json.dumps(companies)
    story.summary = summary.text
    story.summary_method = summary.method
    story.summary_grounded = summary.grounded
    story.why_it_matters = _why_it_matters(primary, len(publishers), impact_terms, verification)
    story.importance_level = result.level
    story.importance_score = result.score
    story.importance_explanation_json = json.dumps(result.explanation)
    story.verification_status = verification
    story.publisher_count = len(publishers)
    story.distinct_headline_count = len(distinct_headlines)
    story.article_count = len(originals)
    story.credibility_max = credibility_max
    story.first_published_at = min(dated) if dated else None
    story.latest_published_at = latest
    story.event_at = event.event_at if event else None
    story.event_date_source = event.event_date_source if event else None
    story.classification_method = "keyword_rules_v1" if strength > 0 else "source_hint"
    story.updated_at = now


def _summarize(summarizer: Summarizer, headline: str, evidence: list[Evidence]):
    try:
        return summarizer.summarize(headline, evidence)
    except SummarizerUnavailable:
        return FeedDescriptionSummarizer().summarize(headline, evidence)


def _pick_primary(votes: Counter, lead_category: str | None) -> str:
    if not votes:
        return lead_category or CATEGORIES[10]
    best = max(votes.values())
    tied = [c for c, n in votes.items() if n == best]
    if lead_category in tied:
        return lead_category
    return min(tied, key=lambda c: CATEGORIES.index(c) if c in CATEGORIES else 99)


def _ranked(json_lists) -> list[str]:
    counts: Counter = Counter()
    for raw in json_lists:
        if raw:
            counts.update(json.loads(raw))
    return [item for item, _ in counts.most_common()]


def _why_it_matters(category: str, publishers: int, impact_terms: list[str], verification: str) -> str:
    parts = [f"Category: {category}.",
             f"Reported by {publishers} independent publisher{'s' if publishers != 1 else ''}."]
    if impact_terms:
        parts.append(f"Impact signals in the reporting: {', '.join(impact_terms[:5])}.")
    parts.append(f"Verification status: {verification}.")
    return " ".join(parts)


def rescore_all_stories(session: Session, *, summarizer: Summarizer | None = None,
                        now: datetime | None = None) -> int:
    """Recompute every story. Freshness decays with time, so stored levels go stale
    unless they are periodically refreshed. Safe to run repeatedly."""
    now = now or utcnow()
    stories = session.scalars(select(Story).order_by(Story.id)).all()
    for story in stories:
        recompute_story(session, story, summarizer=summarizer, now=now)
    session.commit()
    return len(stories)
