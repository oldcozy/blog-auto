"""peer_reviews

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-17 17:00:00

상품 후기 첨삭이 참고할 다른 구매자 리뷰(2026-11-17 사용자 결정, docs/tasks/product-reviews.md).
- product_reviews.peer_reviews: 그 상품 페이지에서 Aside가 읽기만 한 다른 구매자 리뷰 목록
  [{"rating": 5, "text": "...", "option": "..."}]. 말투·분량·자주 나오는 항목만 참고하고 문장·경험은 옮기지 않는다.
- product_reviews.peer_reviews_at: 마지막으로 읽은 때(비어 있으면 아직 안 읽음).
되돌리면 두 칸이 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0027'
down_revision: Union[str, Sequence[str], None] = '0026'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.add_column(sa.Column('peer_reviews', sa.JSON(), nullable=False, server_default='[]'))
        batch_op.add_column(sa.Column('peer_reviews_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('product_reviews', schema=None) as batch_op:
        batch_op.drop_column('peer_reviews_at')
        batch_op.drop_column('peer_reviews')
