"""cards_signature

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-18 09:10:00

카드뉴스 카드가 예전 문구로 만든 것인지 서버가 알게 한다(BACKLOG C1·C2, docs/audit/cards.md).
지금은 기기의 localStorage로만 판단해 다른 기기에서 예전 카드가 '준비됨'으로 보이고 올림 완료까지 됐다.
- collections.cards_signature: 카드를 만들 때의 내용(문구·순서·사진·마무리 켜짐·스타일)으로 만든 값. 비어 있으면 아직 안 만듦.
- collections.cards_rendered_at: 카드를 만든 때. 렌더는 updated_at을 바꾸지 않는다(덮어쓰기 방지 409와 섞이지 않게).
- collections.cards_count: 만든 카드 장수(화면이 짐작하지 않게).
되돌리면 세 칸이 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0030'
down_revision: Union[str, Sequence[str], None] = '0029'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('collections', schema=None) as batch_op:
        batch_op.add_column(sa.Column('cards_signature', sa.String(length=64), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('cards_rendered_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('cards_count', sa.Integer(), nullable=False, server_default='0'))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('collections', schema=None) as batch_op:
        batch_op.drop_column('cards_count')
        batch_op.drop_column('cards_rendered_at')
        batch_op.drop_column('cards_signature')
