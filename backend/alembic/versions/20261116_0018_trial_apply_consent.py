"""trial_apply_consent

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-16 15:00:00

신청 시 필수 동의 대행(기본 꺼짐)과 배송 요청사항. 작업에는 생성 시점의 값을 스냅숏한다.
기존 작업 행은 동의 대행 꺼짐, 배송 요청사항 빈 값으로 둔다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0018'
down_revision: Union[str, Sequence[str], None] = '0017'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_DELIVERY_REQUEST = "문앞에 놔주세요"


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('apply_consent', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('delivery_request', sa.String(length=100),
                                      server_default=DEFAULT_DELIVERY_REQUEST, nullable=False))

    with op.batch_alter_table('trial_executions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('apply_consent', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('delivery_request', sa.String(length=100), server_default='', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trial_executions', schema=None) as batch_op:
        batch_op.drop_column('delivery_request')
        batch_op.drop_column('apply_consent')

    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.drop_column('delivery_request')
        batch_op.drop_column('apply_consent')
