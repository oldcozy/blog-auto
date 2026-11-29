"""post_proofreads

Revision ID: 0034
Revises: 0033
Create Date: 2026-11-29 22:30:00

post_proofreads: 블로그 초안 맞춤법·표현 검토(docs/tasks/proofread.md). 워커가 queued를 처리하고
제안 목록(suggestions JSON)을 남긴다. 글을 지우면 같이 지워진다. 되돌리면 표가 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0034'
down_revision: Union[str, Sequence[str], None] = '0033'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'post_proofreads',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('post_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('title', sa.String(length=300), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('suggestions', sa.JSON(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['post_id'], ['posts.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('post_proofreads', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_post_proofreads_post_id'), ['post_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_post_proofreads_status'), ['status'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('post_proofreads', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_post_proofreads_status'))
        batch_op.drop_index(batch_op.f('ix_post_proofreads_post_id'))
    op.drop_table('post_proofreads')
