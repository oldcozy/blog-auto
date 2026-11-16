"""trials(체험단), trial_settings(체험단 설정 한 줄) 테이블 추가.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: Union[str, Sequence[str], None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trials",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("source_key", sa.String(length=200), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("brand", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("image_url", sa.String(length=1000), nullable=False, server_default=""),
        sa.Column("option_hint", sa.Text(), nullable=False, server_default=""),
        sa.Column("apply_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("apply_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("announce_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="new"),
        sa.Column("options", sa.Text(), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("post_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "source_key", name="uq_trials_source_key"),
    )
    op.create_index("ix_trials_status", "trials", ["status"])
    op.create_table(
        "trial_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("default_options", sa.Text(), nullable=False, server_default=""),
        sa.Column("auto_refresh", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("refresh_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_refresh_error", sa.Text(), nullable=False, server_default=""),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("trial_settings")
    op.drop_index("ix_trials_status", table_name="trials")
    op.drop_table("trials")
