"""drop_post_ratings

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-14 09:00:00

블로그 글 별점 없애기(2026-12-14 사용자 결정, 이슈 #29): posts의 rating_taste·rating_value·rating_mood·rating_access 칸을 지운다.
되돌리면 칸을 0(매기지 않음)으로 되살린다(지운 점수는 돌아오지 않는다). 상품 후기(product_reviews.rating)는 그대로.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0045'
down_revision: Union[str, Sequence[str], None] = '0044'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RATING_COLUMNS = ('rating_taste', 'rating_value', 'rating_mood', 'rating_access')


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('posts', schema=None) as batch_op:
        for name in RATING_COLUMNS:
            batch_op.drop_column(name)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('posts', schema=None) as batch_op:
        for name in RATING_COLUMNS:
            batch_op.add_column(sa.Column(name, sa.Integer(), server_default='0', nullable=False))
