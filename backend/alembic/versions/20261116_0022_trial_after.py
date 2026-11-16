"""trial_after

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-16 23:30:00

체험단 발표일·결과 확인·선정 이후 관리(2026-11-16 사용자 결정, docs/tasks/trials-after.md).
trials에 받은 날(received_at), 마지막 결과 확인 시각(result_checked_at), 그때 본 문구 요약(result_note)을 더하고,
trial_settings에 하루 한 번 자동 확인(auto_check, 기본 켜짐)을 더한다. 결과 확인 작업 테이블(trial_checks)을 만든다.
되돌리면 이 칸들과 결과 확인 기록이 지워진다(체험단 상태는 그대로).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0022'
down_revision: Union[str, Sequence[str], None] = '0021'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'trial_checks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('trigger', sa.String(length=10), nullable=False),
        sa.Column('active_slot', sa.Integer(), nullable=True),
        sa.Column('message', sa.Text(), nullable=False, server_default=''),
        sa.Column('found', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('updated', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('result', sa.JSON(), nullable=False, server_default='{}'),
        sa.Column('aside_session', sa.String(length=80), nullable=False, server_default=''),
        sa.Column('claim_token', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_trial_checks_owner_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'active_slot', name='uq_trial_checks_owner_slot'),
    )
    op.create_index('ix_trial_checks_owner_id', 'trial_checks', ['owner_id'], unique=False)
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.add_column(sa.Column('received_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('result_checked_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('result_note', sa.Text(), nullable=False, server_default=''))
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auto_check', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.drop_column('auto_check')
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.drop_column('result_note')
        batch_op.drop_column('result_checked_at')
        batch_op.drop_column('received_at')
    op.drop_index('ix_trial_checks_owner_id', table_name='trial_checks')
    op.drop_table('trial_checks')
