"""worker_state: 워커의 마지막 활동 기록(한 줄, id=1).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "worker_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(20), nullable=False, server_default="idle"),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("post_id", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("worker_state")
