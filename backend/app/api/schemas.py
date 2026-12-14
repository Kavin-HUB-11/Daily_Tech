from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str
    adapter: str
    source_type: str
    categories: list[str]
    credibility: float
    enabled: bool
    last_success_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None


class ArticleOut(BaseModel):
    """Existing fields are unchanged; the fields after `source_name` are additive."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    url: str
    summary: str | None
    publisher: str | None
    published_at: datetime | None
    collected_at: datetime
    source_key: str
    source_name: str
    canonical_url: str | None = None
    resolution_status: str | None = None
    story_id: int | None = None
    is_duplicate: bool = False
    duplicate_of_article_id: int | None = None
    primary_category: str | None = None
    published_at_local: datetime | None = None
    event_at: datetime | None = None
    event_date_source: str | None = None


class ArticleListOut(BaseModel):
    items: list[ArticleOut]
    limit: int
    offset: int
    total: int


class StoryOut(BaseModel):
    id: int
    headline: str
    summary: str | None
    summary_method: str
    summary_grounded: bool
    why_it_matters: str | None
    primary_category: str
    categories: list[str]
    keywords: list[str]
    companies: list[str]
    importance_level: str
    importance_score: float
    importance_explanation: dict[str, Any]
    verification_status: str
    publisher_count: int
    distinct_headline_count: int
    article_count: int
    credibility_max: float
    lead_article_id: int | None
    first_published_at: datetime | None
    first_published_at_local: datetime | None
    latest_published_at: datetime | None
    latest_published_at_local: datetime | None
    event_at: datetime | None
    event_at_local: datetime | None
    event_date_source: str | None
    classification_method: str
    created_at: datetime
    updated_at: datetime


class StoryListOut(BaseModel):
    items: list[StoryOut]
    limit: int
    offset: int
    total: int


class CategoryOut(BaseModel):
    name: str
    story_count: int
    article_count: int


class ImportanceLevelOut(BaseModel):
    level: str
    story_count: int
    rule: str


class TrendingCandidateOut(BaseModel):
    story_id: int
    headline: str
    primary_category: str
    importance_level: str
    importance_score: float
    publishers_in_window: int
    publishers_previous_window: int
    window_hours: int
    reason: str


class CollectionAttemptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_key: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    items_fetched: int
    items_new: int
    error: str | None


class SourceRunOut(BaseModel):
    source_key: str
    status: str
    items_fetched: int
    items_new: int
    error: str | None


class CollectResponse(BaseModel):
    results: list[SourceRunOut]
    total_new: int
    failed_sources: int
