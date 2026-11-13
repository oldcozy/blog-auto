"""posts: 꾸미기 스타일(decor_style)과 가게 정보(store_*).

기존 글은 꾸미기 없이 만들어졌지만, 다시 쓰기를 하면 새 기본값(네이버 감성)을 따르도록 server_default를 naver로 둔다.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = [
    ("decor_style", sa.String(20), "naver"),
    ("store_name", sa.String(200), ""),
    ("store_address", sa.String(300), ""),
    ("store_phone", sa.String(50), ""),
    ("store_hours", sa.Text(), ""),
]


def upgrade() -> None:
    for name, type_, default in COLUMNS:
        op.add_column("posts", sa.Column(name, type_, nullable=False, server_default=default))


def downgrade() -> None:
    with op.batch_alter_table("posts") as batch_op:
        for name, _, _ in reversed(COLUMNS):
            batch_op.drop_column(name)
