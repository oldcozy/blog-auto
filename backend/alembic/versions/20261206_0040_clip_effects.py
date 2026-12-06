"""clip_effects

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-06 18:00:00

클립 6단계 편집 효과(docs/tasks/clips.md '편집 효과'): 강도 묶음(담백·보통·강하게)과 효과별 켜고 끄기, 색감.
예전 클립은 비어 있다(해설형은 '보통', 다른 스타일은 효과 없이 예전과 같은 영상).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0040'
down_revision: Union[str, Sequence[str], None] = '0039'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.add_column(sa.Column('effects', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.drop_column('effects')
