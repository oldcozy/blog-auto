"""posts.reference_title: 참고 블로그 컨셉으로 쓸 때 실제로 고른 참고 글 제목.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("reference_title", sa.String(200), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("posts") as batch_op:
        batch_op.drop_column("reference_title")
