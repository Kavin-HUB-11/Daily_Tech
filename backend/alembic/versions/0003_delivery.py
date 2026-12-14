"""Delivery: alert marker on stories, daily briefing log

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-06
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("stories") as batch:
        batch.add_column(sa.Column("alerted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "briefings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("local_date", sa.String(10), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("story_count", sa.Integer(), nullable=False),
    )
    op.create_index("ix_briefings_local_date", "briefings", ["local_date"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_briefings_local_date", table_name="briefings")
    op.drop_table("briefings")
    with op.batch_alter_table("stories") as batch:
        batch.drop_column("alerted_at")
