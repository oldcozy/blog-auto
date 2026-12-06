"""clip_voice

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-06 15:00:00

클립 6단계(docs/tasks/clips.md '목소리'): 사용자가 CapCut·녹음으로 만든 해설 소리를 클립에 하나 올린다.
워커가 소리를 뽑고 낱말 시간을 찾아 voice_words에 남긴다(인식 글자는 시간만 쓰고 자막은 대본 글자). 예전 클립은 목소리 없음('').
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0039'
down_revision: Union[str, Sequence[str], None] = '0038'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.add_column(sa.Column('voice_status', sa.String(length=12), server_default='', nullable=False))
        batch_op.add_column(sa.Column('voice_source', sa.String(length=300), server_default='', nullable=False))
        batch_op.add_column(sa.Column('voice_file', sa.String(length=300), server_default='', nullable=False))
        batch_op.add_column(sa.Column('voice_name', sa.String(length=300), server_default='', nullable=False))
        batch_op.add_column(sa.Column('voice_seconds', sa.Double(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('voice_words', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('voice_error', sa.Text(), server_default='', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        for column in ('voice_error', 'voice_words', 'voice_seconds', 'voice_name', 'voice_file', 'voice_source',
                       'voice_status'):
            batch_op.drop_column(column)
