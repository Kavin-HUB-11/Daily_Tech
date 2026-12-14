"""Attach one article to an existing story, or start a new one.

Order of checks:
1. Duplicate: same publisher re-running the same headline. The article is kept and
   linked to the original via duplicate_of_article_id, and it adds no publisher count.
2. Same event: a conservative match against recent original articles (see similarity.py).
   If several match, the highest-overlap story wins.
3. Otherwise a new story is created.

Grouping only looks at original (non-duplicate) articles, so duplicates cannot
pull unrelated stories together.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.db.models import Article, Story
from app.processing.similarity import ArticleFacts, build_facts, is_duplicate, same_event

CANDIDATE_LOOKBACK = timedelta(hours=72)
MAX_CANDIDATES = 2000


@dataclass(frozen=True)
class Placement:
    story_id: int
    duplicate_of_article_id: int | None
    created_story: bool
    reason: str


def facts_for(article: Article) -> ArticleFacts:
    return build_facts(article.id, article.title, article.publisher_normalized, article.published_at)


def _recent_processed(session: Session, article: Article) -> list[Article]:
    anchor = article.published_at or article.collected_at or utcnow()
    cutoff = anchor - CANDIDATE_LOOKBACK
    stmt = (
        select(Article)
        .where(
            Article.processing_status == "done",
            Article.story_id.is_not(None),
            Article.id != article.id,
            func.coalesce(Article.published_at, Article.collected_at) >= cutoff,
        )
        .order_by(Article.id.desc())
        .limit(MAX_CANDIDATES)
    )
    return list(session.scalars(stmt).all())


def place_article(session: Session, article: Article, *, default_headline_category: str,
                  now=None) -> Placement:
    facts = facts_for(article)
    candidates = _recent_processed(session, article)

    for other in candidates:
        if other.publisher_normalized and other.publisher_normalized == article.publisher_normalized:
            if is_duplicate(facts, facts_for(other)):
                root_id = other.duplicate_of_article_id or other.id
                return Placement(other.story_id, root_id, False, "same publisher, same headline")

    best: tuple[float, Article, str] | None = None
    for other in candidates:
        if other.duplicate_of_article_id is not None:
            continue  # only originals can pull a story together
        match = same_event(facts, facts_for(other))
        if match.matched and (best is None or match.jaccard > best[0]):
            best = (match.jaccard, other, match.reason)
    if best is not None:
        return Placement(best[1].story_id, None, False, f"same event as article {best[1].id}")

    story = Story(
        headline=article.title,
        primary_category=default_headline_category,
        importance_level="INTERESTING",
        importance_score=0.0,
        verification_status="unverified",
        importance_explanation_json="{}",
        created_at=now or utcnow(),
        updated_at=now or utcnow(),
    )
    session.add(story)
    session.flush()
    return Placement(story.id, None, True, "new story")
