"""muse_spec

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-12 10:00:00

뮤즈로 영상 만들기 3단계(docs/tasks/muse-feed.md "3단계"): 클립의 만들 곳(clips.maker, sseobom|muse),
뮤즈 요청에 클립(clip_id, 클립을 지우면 비움)·굳힌 장면표·디자인(spec JSON)·뮤즈가 알려 준 바꾼 점(notes).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0044'
down_revision: Union[str, Sequence[str], None] = '0043'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.add_column(sa.Column('maker', sa.String(length=10), server_default='sseobom', nullable=False))
    with op.batch_alter_table('muse_requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('clip_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('spec', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('notes', sa.Text(), server_default='', nullable=False))
        batch_op.create_index(batch_op.f('ix_muse_requests_clip_id'), ['clip_id'], unique=False)
        batch_op.create_foreign_key('fk_muse_requests_clip_id', 'clips', ['clip_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('muse_requests', schema=None) as batch_op:
        batch_op.drop_constraint('fk_muse_requests_clip_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_muse_requests_clip_id'))
        batch_op.drop_column('notes')
        batch_op.drop_column('spec')
        batch_op.drop_column('clip_id')
    with op.batch_alter_table('clips', schema=None) as batch_op:
        batch_op.drop_column('maker')
