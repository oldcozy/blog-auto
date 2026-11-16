"""trial_exclude_criteria

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-16 23:50:00

체험단 제외 조건(2026-11-16 사용자 결정, docs/tasks/trials-exclude.md).
trial_settings에 exclude_criteria(자유 글, 기본 빈 값)를 더한다. AI 고르기 지시문에 넣고,
쉼표·줄바꿈으로 나눈 낱말은 앱이 결과를 받을 때 상품명·브랜드로 한 번 더 거른다.
되돌리면 이 칸이 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0023'
down_revision: Union[str, Sequence[str], None] = '0022'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('exclude_criteria', sa.Text(), nullable=False, server_default=''))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.drop_column('exclude_criteria')
