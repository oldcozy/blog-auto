"""trial_review_due_at

Revision ID: 0033
Revises: 0032
Create Date: 2026-11-27 15:00:00

trials.review_due_at: 무신사 응모 내역 당첨 카드의 후기 마감('26.12.07까지 후기 등록 필수').
결과 확인이 읽어 채운다. 비어 있으면 지금처럼 받은 날 + 10일로 계산한다(docs/tasks/musinsa-trial-review.md).
되돌리면 칸이 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0033'
down_revision: Union[str, Sequence[str], None] = '0032'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.add_column(sa.Column('review_due_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.drop_column('review_due_at')
