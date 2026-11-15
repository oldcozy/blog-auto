"""insta_brand(인스타 카드 브랜드 설정 한 줄), collections.issue(회차), collection_items.extra_photo_ids(메뉴 사진).

컬럼 추가는 SQLite도 ALTER TABLE ADD COLUMN으로 된다. 기존 행은 server_default로 채운다
(issue는 비워 둔다: 이미 만든 모음에는 회차를 붙이지 않는다).

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, Sequence[str], None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "insta_brand",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("handle", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("accent", sa.String(length=7), nullable=False, server_default="#F5BA28"),
        sa.Column("default_style", sa.String(length=40), nullable=False, server_default="magazine"),
        sa.Column("next_issue", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("fixed_hashtags", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("caption_footer", sa.Text(), nullable=False, server_default=""),
        sa.PrimaryKeyConstraint("id"),
    )
    op.add_column("collections", sa.Column("issue", sa.Integer(), nullable=True))
    op.add_column(
        "collection_items", sa.Column("extra_photo_ids", sa.JSON(), nullable=False, server_default="[]")
    )


def downgrade() -> None:
    # SQLite의 DROP COLUMN은 버전에 따라 안 되므로 테이블 재작성 방식으로 지운다.
    with op.batch_alter_table("collection_items") as batch_op:
        batch_op.drop_column("extra_photo_ids")
    with op.batch_alter_table("collections") as batch_op:
        batch_op.drop_column("issue")
    op.drop_table("insta_brand")
