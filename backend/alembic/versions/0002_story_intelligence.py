"""News intelligence: resolution fields, duplicate links, stories, classification and scores

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("headline", sa.Text(), nullable=False),
        sa.Column("lead_article_id", sa.Integer(), nullable=True),
        sa.Column("primary_category", sa.String(120), nullable=False),
        sa.Column("categories_json", sa.Text(), nullable=False),
        sa.Column("keywords_json", sa.Text(), nullable=False),
        sa.Column("companies_json", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("summary_method", sa.String(48), nullable=False),
        sa.Column("summary_grounded", sa.Boolean(), nullable=False),
        sa.Column("why_it_matters", sa.Text(), nullable=True),
        sa.Column("importance_level", sa.String(16), nullable=False),
        sa.Column("importance_score", sa.Float(), nullable=False),
        sa.Column("importance_explanation_json", sa.Text(), nullable=False),
        sa.Column("verification_status", sa.String(16), nullable=False),
        sa.Column("publisher_count", sa.Integer(), nullable=False),
        sa.Column("distinct_headline_count", sa.Integer(), nullable=False),
        sa.Column("article_count", sa.Integer(), nullable=False),
        sa.Column("credibility_max", sa.Float(), nullable=False),
        sa.Column("first_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latest_published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_date_source", sa.String(32), nullable=True),
        sa.Column("classification_method", sa.String(48), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_stories_primary_category", "stories", ["primary_category"])
    op.create_index("ix_stories_importance_level", "stories", ["importance_level"])
    op.create_index("ix_stories_importance_score", "stories", ["importance_score"])
    op.create_index("ix_stories_verification_status", "stories", ["verification_status"])
    op.create_index("ix_stories_latest_published_at", "stories", ["latest_published_at"])

    with op.batch_alter_table("articles") as batch:
        batch.add_column(sa.Column("canonical_url", sa.String(2048), nullable=True))
        batch.add_column(sa.Column("resolution_status", sa.String(24), nullable=False,
                                   server_default=sa.text("'not_applicable'")))
        batch.add_column(sa.Column("resolution_method", sa.String(32), nullable=True))
        batch.add_column(sa.Column("resolution_error", sa.Text(), nullable=True))
        batch.add_column(sa.Column("host", sa.String(255), nullable=True))
        batch.add_column(sa.Column("publisher_normalized", sa.String(200), nullable=True))
        batch.add_column(sa.Column("title_normalized", sa.Text(), nullable=True))
        batch.add_column(sa.Column("event_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("event_date_source", sa.String(32), nullable=True))
        batch.add_column(sa.Column("primary_category", sa.String(120), nullable=True))
        batch.add_column(sa.Column("categories_json", sa.Text(), nullable=True))
        batch.add_column(sa.Column("keywords_json", sa.Text(), nullable=True))
        batch.add_column(sa.Column("companies_json", sa.Text(), nullable=True))
        batch.add_column(sa.Column("classification_strength", sa.Float(), nullable=False,
                                   server_default=sa.text("0")))
        batch.add_column(sa.Column("verification_signal", sa.String(16), nullable=True))
        batch.add_column(sa.Column("story_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("duplicate_of_article_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("processing_status", sa.String(16), nullable=False,
                                   server_default=sa.text("'pending'")))
        batch.create_foreign_key("fk_articles_story_id", "stories", ["story_id"], ["id"])
        batch.create_foreign_key("fk_articles_duplicate_of", "articles",
                                 ["duplicate_of_article_id"], ["id"])
        batch.create_index("ix_articles_canonical_url", ["canonical_url"])
        batch.create_index("ix_articles_story_id", ["story_id"])
        batch.create_index("ix_articles_processing_status", ["processing_status"])


def downgrade() -> None:
    with op.batch_alter_table("articles") as batch:
        batch.drop_index("ix_articles_processing_status")
        batch.drop_index("ix_articles_story_id")
        batch.drop_index("ix_articles_canonical_url")
        batch.drop_constraint("fk_articles_duplicate_of", type_="foreignkey")
        batch.drop_constraint("fk_articles_story_id", type_="foreignkey")
        for col in ["processing_status", "duplicate_of_article_id", "story_id",
                    "verification_signal", "classification_strength", "companies_json",
                    "keywords_json", "categories_json", "primary_category", "event_date_source",
                    "event_at", "title_normalized", "publisher_normalized", "host",
                    "resolution_error", "resolution_method", "resolution_status", "canonical_url"]:
            batch.drop_column(col)
    op.drop_index("ix_stories_latest_published_at", table_name="stories")
    op.drop_index("ix_stories_verification_status", table_name="stories")
    op.drop_index("ix_stories_importance_score", table_name="stories")
    op.drop_index("ix_stories_importance_level", table_name="stories")
    op.drop_index("ix_stories_primary_category", table_name="stories")
    op.drop_table("stories")
