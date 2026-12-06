"""clip_media

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-06 10:00:00

클립 5단계(docs/tasks/clips.md '직접 찍은 영상'): clip_media는 클립에 직접 올린 영상·세로 원본 사진(클립을 지우면 함께 지움).
clips.sound는 소리 고르기(music: 음악만, mix: 현장 소리 + 음악, live: 현장 소리만). 예전 클립은 music(지금과 같음).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0038'
down_revision: Union[str, Sequence[str], None] = '0037'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('clip_media',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('clip_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('original_name', sa.String(length=300), nullable=False),
    sa.Column('source', sa.String(length=300), nullable=False),
    sa.Column('filename', sa.String(length=300), nullable=False),
    sa.Column('thumb', sa.String(length=300), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('seconds', sa.Double(), nullable=False),
    sa.Column('width', sa.Integer(), nullable=False),
    sa.Column('height', sa.Integer(), nullable=False),
    sa.Column('has_audio', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['clip_id'], ['clips.id'], name='fk_clip_media_clip_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('clip_media', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clip_media_clip_id'), ['clip_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_clip_media_status'), ['status'], unique=False)

    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sound', sa.String(length=10), server_default='music', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.drop_column('sound')

    with op.batch_alter_table('clip_media', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clip_media_status'))
        batch_op.drop_index(batch_op.f('ix_clip_media_clip_id'))

    op.drop_table('clip_media')
