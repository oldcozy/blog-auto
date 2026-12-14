"""store_lookups

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-14 12:00:00

가게 정보 AI 찾기(이슈 #34): store_lookups 표를 새로 만든다. 되돌리면 표를 지운다(찾아 둔 후보만 사라지고 글은 그대로).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0046'
down_revision: Union[str, Sequence[str], None] = '0045'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'store_lookups',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('post_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('address', sa.String(length=200), nullable=False),
        sa.Column('result', sa.JSON(), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_store_lookups_owner_id', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['post_id'], ['posts.id'], name='fk_store_lookups_post_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('store_lookups', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_store_lookups_owner_id'), ['owner_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_store_lookups_post_id'), ['post_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_store_lookups_status'), ['status'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('store_lookups')
