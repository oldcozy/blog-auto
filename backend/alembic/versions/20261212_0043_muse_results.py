"""muse_results

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-12 08:00:00

뮤즈로 영상 만들기 2단계(docs/tasks/muse-feed.md): 뮤즈가 돌려준 영상(muse_results).
요청마다 variant(with_subs|no_subs)별 하나. 요청을 지우면 같이 지운다.
상태 주소(muse_status): 계정당 한 행, status_id는 sha256 hex만, 요청 버전 숫자.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0043'
down_revision: Union[str, Sequence[str], None] = '0042'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'muse_results',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('request_id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('variant', sa.String(length=12), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('seconds', sa.Double(), nullable=False),
        sa.Column('width', sa.Integer(), nullable=False),
        sa.Column('height', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_muse_results_owner_id', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['request_id'], ['muse_requests.id'], name='fk_muse_results_request_id',
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('request_id', 'variant', name='uq_muse_results_request_variant'),
    )
    with op.batch_alter_table('muse_results', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_muse_results_owner_id'), ['owner_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_muse_results_request_id'), ['request_id'], unique=False)
    op.create_table(
        'muse_status',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('status_hash', sa.String(length=64), nullable=True),
        sa.Column('version', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_muse_status_user_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('status_hash'),
        sa.UniqueConstraint('user_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('muse_status')
    with op.batch_alter_table('muse_results', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_muse_results_request_id'))
        batch_op.drop_index(batch_op.f('ix_muse_results_owner_id'))
    op.drop_table('muse_results')
