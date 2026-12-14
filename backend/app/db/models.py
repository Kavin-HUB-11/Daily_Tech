from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.time import utcnow
from app.db.base import Base, UTCDateTime


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    adapter: Mapped[str] = mapped_column(String(64))
    endpoint: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(32))
    categories: Mapped[str] = mapped_column(Text, default="")  # comma-separated
    credibility: Mapped[float] = mapped_column(Float, default=0.5)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    collection_frequency_minutes: Mapped[int] = mapped_column(Integer, default=30)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    articles: Mapped[list["Article"]] = relationship(back_populates="source")


class Story(Base):
    """One consolidated story: one or more original articles about the same event.

    Original articles are never altered; the story holds the aggregated view.
    """

    __tablename__ = "stories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    headline: Mapped[str] = mapped_column(Text)
    lead_article_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    primary_category: Mapped[str] = mapped_column(String(120), index=True)
    categories_json: Mapped[str] = mapped_column(Text, default="[]")
    keywords_json: Mapped[str] = mapped_column(Text, default="[]")
    companies_json: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_method: Mapped[str] = mapped_column(String(48), default="headline_only")
    summary_grounded: Mapped[bool] = mapped_column(Boolean, default=False)
    why_it_matters: Mapped[str | None] = mapped_column(Text, nullable=True)
    importance_level: Mapped[str] = mapped_column(String(16), index=True)
    importance_score: Mapped[float] = mapped_column(Float, index=True)
    importance_explanation_json: Mapped[str] = mapped_column(Text, default="{}")
    alerted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(16), index=True)
    publisher_count: Mapped[int] = mapped_column(Integer, default=0)
    distinct_headline_count: Mapped[int] = mapped_column(Integer, default=0)
    article_count: Mapped[int] = mapped_column(Integer, default=0)
    credibility_max: Mapped[float] = mapped_column(Float, default=0.0)
    first_published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    latest_published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    event_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    event_date_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    classification_method: Mapped[str] = mapped_column(String(48), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    articles: Mapped[list["Article"]] = relationship(
        back_populates="story", foreign_keys="Article.story_id"
    )


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)  # original link as published (may be a redirect)
    normalized_url: Mapped[str] = mapped_column(String(2048), unique=True, index=True)
    canonical_url: Mapped[str | None] = mapped_column(String(2048), nullable=True, index=True)
    resolution_status: Mapped[str] = mapped_column(
        String(24), default="not_applicable", server_default=text("'not_applicable'")
    )
    resolution_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolution_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200), nullable=True)
    publisher_normalized: Mapped[str | None] = mapped_column(String(200), nullable=True)
    title_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    collected_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    event_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    event_date_source: Mapped[str | None] = mapped_column(String(32), nullable=True)

    primary_category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    categories_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    companies_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    classification_strength: Mapped[float] = mapped_column(Float, default=0.0,
                                                           server_default=text("0"))
    verification_signal: Mapped[str | None] = mapped_column(String(16), nullable=True)

    story_id: Mapped[int | None] = mapped_column(ForeignKey("stories.id"), nullable=True, index=True)
    duplicate_of_article_id: Mapped[int | None] = mapped_column(
        ForeignKey("articles.id"), nullable=True
    )
    processing_status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default=text("'pending'"), index=True
    )

    source: Mapped[Source] = relationship(back_populates="articles")
    story: Mapped[Story | None] = relationship(back_populates="articles", foreign_keys=[story_id])


class CollectionAttempt(Base):
    __tablename__ = "collection_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_key: Mapped[str] = mapped_column(String(64), index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16))  # success | failed
    items_fetched: Mapped[int] = mapped_column(Integer, default=0)
    items_new: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Briefing(Base):
    """One row per daily briefing actually delivered. Prevents duplicate sends after restarts."""

    __tablename__ = "briefings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    local_date: Mapped[str] = mapped_column(String(10), unique=True, index=True)  # YYYY-MM-DD in display zone
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    story_count: Mapped[int] = mapped_column(Integer, default=0)
