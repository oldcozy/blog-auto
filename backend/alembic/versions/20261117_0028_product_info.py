"""product_info

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-17 17:10:00

상품 후기 첨삭 순서: 상품 정보를 먼저 읽고 → 사용자가 입력한 내용을 읽고 → 쓴다(2026-11-17 사용자 결정).
- product_reviews.product_info: 상품 페이지에서 Aside가 읽기만 한 상품 정보 요약(주요 특징·소재·크기·구성·사용법 등,
  판매자 설명). 다른 구매자 리뷰와 같은 때 읽고 peer_reviews_at이 '상품 페이지를 읽은 때'를 뜻한다.
  첨삭은 상품을 바르게 부르고 사용자 경험을 이어 주는 데만 쓰고, 사용자가 겪지 않은 효과를 경험처럼 쓰지 않는다.
되돌리면 칸이 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0028'
down_revision: Union[str, Sequence[str], None] = '0027'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.add_column(sa.Column('product_info', sa.Text(), nullable=False, server_default=''))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.drop_column('product_info')
