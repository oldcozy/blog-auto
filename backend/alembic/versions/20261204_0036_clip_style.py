"""clip_style

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-04 08:06:19

clips.style: 영상 스타일(basic 기본 / shorts 숏폼 자막형 / info 정보형, docs/tasks/clips.md '스타일').
예전 클립은 server_default로 basic이 되어 영상이 바뀌지 않는다. clips.headline: 정보형 위 제목 띠 문구.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0036'
down_revision: Union[str, Sequence[str], None] = '0035'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.add_column(sa.Column('style', sa.String(length=20), server_default='basic', nullable=False))
        batch_op.add_column(sa.Column('headline', sa.String(length=100), server_default='', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.drop_column('headline')
        batch_op.drop_column('style')
