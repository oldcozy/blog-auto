"""clip_plan

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-04 10:44:26

clips.plan: 대본 기획(이해·기획안 3개·고른 번호·이유·본 기획 이름, docs/tasks/clips.md '기획').
예전 클립은 NULL로 두고 API는 빈 값({})으로 내보낸다(화면은 기획 칸을 숨김).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0037'
down_revision: Union[str, Sequence[str], None] = '0036'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.add_column(sa.Column('plan', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.drop_column('plan')
