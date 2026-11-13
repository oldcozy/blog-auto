"""posts: 맛집 리뷰형 컨셉에 쓰는 가게 정보(찾아가는 길, 주차)와 별점.

별점은 0(매기지 않음) 또는 1~5. 사용자가 매긴 값만 별점 블록에 쓴다.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = [
    ("store_transit", sa.String(300), ""),
    ("store_parking", sa.String(300), ""),
    ("rating_taste", sa.Integer(), "0"),
    ("rating_value", sa.Integer(), "0"),
    ("rating_mood", sa.Integer(), "0"),
    ("rating_access", sa.Integer(), "0"),
]


def upgrade() -> None:
    for name, type_, default in COLUMNS:
        op.add_column("posts", sa.Column(name, type_, nullable=False, server_default=default))


def downgrade() -> None:
    with op.batch_alter_table("posts") as batch_op:
        for name, _, _ in reversed(COLUMNS):
            batch_op.drop_column(name)
