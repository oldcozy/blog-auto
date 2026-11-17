"""review_sync

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-17 16:20:00

쇼핑몰 '리뷰 쓸 수 있는 상품' 가져오기(2026-11-17 사용자 결정, docs/tasks/product-reviews.md).
- product_reviews: source_key(쇼핑몰 안 고유값, 쿠팡은 completedOrderVendorItemId), review_url(리뷰 작성 화면 주소),
  image_url, delivered_at. (owner_id, platform, source_key) 유일 — 같은 상품은 한 번만 가져온다(직접 만든 후기는 source_key가 비어 있음).
- review_syncs: 가져오기 작업(Aside가 목록을 읽기만 함).
되돌리면 새 칸과 표가 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0026'
down_revision: Union[str, Sequence[str], None] = '0025'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source_key', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('review_url', sa.String(length=1000), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('image_url', sa.String(length=1000), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_unique_constraint('uq_product_reviews_owner_source', ['owner_id', 'platform', 'source_key'])
    op.create_table(
        'review_syncs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('platform', sa.String(length=20), nullable=False, server_default='coupang'),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='queued'),
        sa.Column('active_slot', sa.Integer(), nullable=True),
        sa.Column('message', sa.Text(), nullable=False, server_default=''),
        sa.Column('found', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('added', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('aside_session', sa.String(length=80), nullable=False, server_default=''),
        sa.Column('claim_token', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_review_syncs_owner_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'active_slot', name='uq_review_syncs_owner_slot'),
    )
    with op.batch_alter_table('review_syncs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_review_syncs_owner_id'), ['owner_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('review_syncs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_review_syncs_owner_id'))
    op.drop_table('review_syncs')
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.drop_constraint('uq_product_reviews_owner_source', type_='unique')
        batch_op.drop_column('delivered_at')
        batch_op.drop_column('image_url')
        batch_op.drop_column('review_url')
        batch_op.drop_column('source_key')
