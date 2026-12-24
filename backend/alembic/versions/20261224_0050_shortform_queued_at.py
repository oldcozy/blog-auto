"""shortform_queued_at

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-24 06:00:00

숏폼 대기 줄을 먼저 누른 순서로(이슈 #154): shortforms.queued_at. 예전 줄은 updated_at으로 채운다.
되돌리기: 코드를 되돌리기 **전에** 이 코드에서 `alembic downgrade 0049`(순서를 바꾸면 예전 코드가 0050을 몰라 시작할 때 멈춘다).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0050'
down_revision: Union[str, Sequence[str], None] = '0049'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('shortforms', schema=None) as batch_op:
        batch_op.add_column(sa.Column('queued_at', sa.DateTime(timezone=True), nullable=True))
    op.execute('UPDATE shortforms SET queued_at = updated_at')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('shortforms', schema=None) as batch_op:
        batch_op.drop_column('queued_at')
