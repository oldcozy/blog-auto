"""muse_feed

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-12 06:30:00

뮤즈로 영상 만들기 1단계(docs/tasks/muse-feed.md): 뮤즈 요청(muse_requests)과 계정당 피드 열쇠(muse_feed_tokens).
열쇠는 sha256 hex만 저장한다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0042'
down_revision: Union[str, Sequence[str], None] = '0041'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'muse_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('post_id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('note', sa.String(length=200), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('taken_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_muse_requests_owner_id', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['post_id'], ['posts.id'], name='fk_muse_requests_post_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('muse_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_muse_requests_owner_id'), ['owner_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_muse_requests_post_id'), ['post_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_muse_requests_status'), ['status'], unique=False)

    op.create_table(
        'muse_feed_tokens',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('enabled', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_read_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_muse_feed_tokens_user_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
        sa.UniqueConstraint('user_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('muse_feed_tokens')
    with op.batch_alter_table('muse_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_muse_requests_status'))
        batch_op.drop_index(batch_op.f('ix_muse_requests_post_id'))
        batch_op.drop_index(batch_op.f('ix_muse_requests_owner_id'))
    op.drop_table('muse_requests')
