"""trial_daily_pick

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-17 10:30:00

매일 체험단 소식(2026-11-17 사용자 결정, docs/tasks/trials-daily.md).
- trial_settings.auto_pick(하루 한 번 자동 고르기, 기본 켜짐), auto_pick_prompt(자동 고르기 취향 문구, 비면 최근 문구).
- trial_picks.trigger(manual: 버튼 / daily: 하루 한 번 자동).
- trial_seen: 계정마다 Aside가 무신사 목록에서 본 체험단 번호와 처음 본 때. "새로 올라온 체험단 수"를 셀 때 쓴다.
되돌리면 세 칸과 trial_seen 표가 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0024'
down_revision: Union[str, Sequence[str], None] = '0023'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auto_pick', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column('auto_pick_prompt', sa.Text(), nullable=False, server_default=''))
    with op.batch_alter_table('trial_picks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('trigger', sa.String(length=10), nullable=False, server_default='manual'))
    op.create_table(
        'trial_seen',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('source', sa.String(length=30), nullable=False),
        sa.Column('source_key', sa.String(length=200), nullable=False),
        sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_trial_seen_owner_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'source', 'source_key', name='uq_trial_seen_owner_source_key'),
    )
    with op.batch_alter_table('trial_seen', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_trial_seen_owner_id'), ['owner_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trial_seen', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_trial_seen_owner_id'))
    op.drop_table('trial_seen')
    with op.batch_alter_table('trial_picks', schema=None) as batch_op:
        batch_op.drop_column('trigger')
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.drop_column('auto_pick_prompt')
        batch_op.drop_column('auto_pick')
