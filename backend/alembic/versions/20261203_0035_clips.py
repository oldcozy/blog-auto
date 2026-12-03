"""clips

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-03 15:41:48

clips: 블로그 글로 만드는 세로 영상(docs/tasks/clips.md). 장면 표(scenes JSON), 설명글·해시태그, 고른 음악,
마지막 영상 파일 경로. clip_music: 계정별 배경 음악 목록. 글·음악을 지우면 클립의 칸만 비운다. 되돌리면 두 표가 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0035'
down_revision: Union[str, Sequence[str], None] = '0034'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('clip_music',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('filename', sa.String(length=300), nullable=False),
    sa.Column('original_name', sa.String(length=300), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_clip_music_owner_id'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('clip_music', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clip_music_owner_id'), ['owner_id'], unique=False)

    op.create_table('clips',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('post_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('scenes', sa.JSON(), nullable=False),
    sa.Column('caption', sa.Text(), nullable=False),
    sa.Column('hashtags', sa.JSON(), nullable=False),
    sa.Column('music_id', sa.Integer(), nullable=True),
    sa.Column('video_path', sa.String(length=300), nullable=False),
    sa.Column('video_seconds', sa.Double(), nullable=False),
    sa.Column('video_bytes', sa.Integer(), nullable=False),
    sa.Column('rendered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['music_id'], ['clip_music.id'], name='fk_clips_music_id', ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_clips_owner_id'),
    sa.ForeignKeyConstraint(['post_id'], ['posts.id'], name='fk_clips_post_id', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clips_owner_id'), ['owner_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_clips_post_id'), ['post_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_clips_status'), ['status'], unique=False)



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clips_status'))
        batch_op.drop_index(batch_op.f('ix_clips_post_id'))
        batch_op.drop_index(batch_op.f('ix_clips_owner_id'))

    op.drop_table('clips')
    with op.batch_alter_table('clip_music', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clip_music_owner_id'))

    op.drop_table('clip_music')
