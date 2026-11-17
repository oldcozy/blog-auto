"""product_reviews

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-17 15:30:00

상품 후기(쿠팡·무신사, 2026-11-17 사용자 결정, docs/tasks/product-reviews.md).
사용자가 초안·사진을 올리면 앱이 첨삭하고, 사용자가 확인하면 PC의 Aside가 그 계정으로 등록한다.
- product_reviews: 후기와 등록 작업 상태(claim_* 칸).
- product_review_photos: 후기 사진(업로드와 같은 전처리).
- review_settings: 계정마다 체형 정보(선택).
되돌리면 세 표가 지워진다(저장된 후기도 함께).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0025'
down_revision: Union[str, Sequence[str], None] = '0024'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'product_reviews',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('platform', sa.String(length=20), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False, server_default='purchase'),
        sa.Column('trial_id', sa.Integer(), nullable=True),
        sa.Column('product_url', sa.String(length=1000), nullable=False, server_default=''),
        sa.Column('product_name', sa.String(length=300), nullable=False, server_default=''),
        sa.Column('option_text', sa.String(length=300), nullable=False, server_default=''),
        sa.Column('purchased_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('rating', sa.Integer(), nullable=True),
        sa.Column('answers', sa.JSON(), nullable=False, server_default='{}'),
        sa.Column('draft', sa.Text(), nullable=False, server_default=''),
        sa.Column('polished', sa.Text(), nullable=False, server_default=''),
        sa.Column('final_text', sa.Text(), nullable=False, server_default=''),
        sa.Column('title', sa.String(length=200), nullable=False, server_default=''),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='draft'),
        sa.Column('error', sa.Text(), nullable=False, server_default=''),
        sa.Column('claim_token', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('aside_session', sa.String(length=80), nullable=False, server_default=''),
        sa.Column('post_detail', sa.Text(), nullable=False, server_default=''),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_product_reviews_owner_id'),
        sa.ForeignKeyConstraint(['trial_id'], ['trials.id'], name='fk_product_reviews_trial_id', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_product_reviews_owner_id'), ['owner_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_product_reviews_status'), ['status'], unique=False)
    op.create_table(
        'product_review_photos',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('review_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('filename', sa.String(length=300), nullable=False),
        sa.Column('original_name', sa.String(length=300), nullable=False, server_default=''),
        sa.Column('width', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('height', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('blur_faces', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(['review_id'], ['product_reviews.id'], name='fk_product_review_photos_review_id',
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('product_review_photos', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_product_review_photos_review_id'), ['review_id'], unique=False)
    op.create_table(
        'review_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('height_cm', sa.Integer(), nullable=True),
        sa.Column('weight_kg', sa.Integer(), nullable=True),
        sa.Column('usual_size', sa.String(length=200), nullable=False, server_default=''),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_review_settings_owner_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', name='uq_review_settings_owner_id'),
    )
    with op.batch_alter_table('review_settings', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_review_settings_owner_id'), ['owner_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('review_settings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_review_settings_owner_id'))
    op.drop_table('review_settings')
    with op.batch_alter_table('product_review_photos', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_product_review_photos_review_id'))
    op.drop_table('product_review_photos')
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_product_reviews_status'))
        batch_op.drop_index(batch_op.f('ix_product_reviews_owner_id'))
    op.drop_table('product_reviews')
