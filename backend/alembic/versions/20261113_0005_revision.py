"""posts: 수정 요청(revision_*)과 되돌리기용 바로 앞 버전(prev_*).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = [
    ("revision_instruction", sa.Text(), ""),
    ("revision_target", sa.Text(), ""),
    ("prev_title", sa.String(300), ""),
    ("prev_body", sa.Text(), ""),
    ("prev_tags", sa.JSON(), "[]"),
]


def upgrade() -> None:
    for name, type_, default in COLUMNS:
        op.add_column("posts", sa.Column(name, type_, nullable=False, server_default=default))


def downgrade() -> None:
    with op.batch_alter_table("posts") as batch_op:
        for name, _, _ in reversed(COLUMNS):
            batch_op.drop_column(name)
