"""post_memo_visit

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-27 12:00:00

블로그 글 메모 칸(이슈 #157): posts.visit(방문 시간·인원)·downside(아쉬운 점)·parking(주차)·payment(결제). 예전 글은 빈 값.
되돌리기: 코드를 되돌리기 **전에** 이 코드에서 `alembic downgrade 0050`(순서를 바꾸면 예전 코드가 0051을 몰라 시작할 때 멈춘다).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0051'
down_revision: Union[str, Sequence[str], None] = '0050'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('visit', sa.String(length=200), server_default='', nullable=False))
        batch_op.add_column(sa.Column('downside', sa.Text(), server_default='', nullable=False))
        batch_op.add_column(sa.Column('parking', sa.String(length=300), server_default='', nullable=False))
        batch_op.add_column(sa.Column('payment', sa.String(length=20), server_default='', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.drop_column('payment')
        batch_op.drop_column('parking')
        batch_op.drop_column('downside')
        batch_op.drop_column('visit')
