"""trial_settings_cleanup

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-16 18:00:00

체험단 정리(2026-11-16): 자동 갱신(auto_refresh, refresh_minutes, last_refreshed_at, last_refresh_error)과
기본 옵션(default_options, 규칙으로 대체)을 지운다. 규칙·동의 대행·배송 요청사항과 체험단 목록·실행 기록은 그대로 둔다.
되돌리면 지운 칸을 기본값(빈 값, 꺼짐, 60분)으로 되살린다. 지운 값 자체는 복구하지 않는다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0019'
down_revision: Union[str, Sequence[str], None] = '0018'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.drop_column('last_refresh_error')
        batch_op.drop_column('last_refreshed_at')
        batch_op.drop_column('refresh_minutes')
        batch_op.drop_column('auto_refresh')
        batch_op.drop_column('default_options')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('default_options', sa.Text(), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('auto_refresh', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('refresh_minutes', sa.Integer(), nullable=False, server_default='60'))
        batch_op.add_column(sa.Column('last_refreshed_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('last_refresh_error', sa.Text(), nullable=False, server_default=''))
