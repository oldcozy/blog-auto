"""trial_settings.rules(체험단 분류·옵션 규칙 JSON) 추가.

형식은 docs/tasks/trials-2.md의 "규칙 저장". 기존 행은 server_default로 {}(규칙 없음)가 된다.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, Sequence[str], None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("trial_settings", sa.Column("rules", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    # SQLite의 DROP COLUMN은 버전에 따라 안 되므로 테이블 재작성 방식으로 지운다.
    with op.batch_alter_table("trial_settings") as batch_op:
        batch_op.drop_column("rules")
