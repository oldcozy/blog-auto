"""review_daily_sync

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-17 22:20:00

Coupang review daily sync (docs/tasks/review-daily-sync.md):
- review_syncs.trigger: manual | daily
- review_settings.auto_sync: once-a-day automatic import (default on)
- product_reviews.missing_since: when an item disappeared from the "can write review" list
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0029'
down_revision: Union[str, Sequence[str], None] = '0028'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('review_syncs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('trigger', sa.String(length=16), nullable=False, server_default='manual'))
    with op.batch_alter_table('review_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auto_sync', sa.Boolean(), nullable=False, server_default=sa.true()))
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.add_column(sa.Column('missing_since', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.drop_column('missing_since')
    with op.batch_alter_table('review_settings', schema=None) as batch_op:
        batch_op.drop_column('auto_sync')
    with op.batch_alter_table('review_syncs', schema=None) as batch_op:
        batch_op.drop_column('trigger')
