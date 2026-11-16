"""trial_ai_pick

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-16 21:00:00

AI 고르기(2026-11-16 사용자 결정): Aside가 취향 문구로 무신사 체험단 후보를 고르는 작업(trial_picks)을 추가하고,
체험단에 고른 작업(pick_id)과 고른 이유(pick_reason)를 붙인다. 규칙 분류를 없애므로 trial_settings.rules를 지우고
최근 취향 문구(recent_prompts)를 둔다. 체험단 목록·신청 기록·동의 설정은 그대로 둔다.
되돌리면 rules는 빈 규칙({})으로 되살린다(지운 규칙 값은 복구하지 않는다). 고르기 기록과 고른 이유는 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0020'
down_revision: Union[str, Sequence[str], None] = '0019'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'trial_picks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('prompt', sa.Text(), nullable=False),
        sa.Column('max_count', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('active_slot', sa.Integer(), nullable=True),
        sa.Column('message', sa.Text(), nullable=False, server_default=''),
        sa.Column('result', sa.JSON(), nullable=False, server_default='{}'),
        sa.Column('aside_session', sa.String(length=80), nullable=False, server_default=''),
        sa.Column('claim_token', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('active_slot'),
    )
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.add_column(sa.Column('pick_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('pick_reason', sa.Text(), nullable=False, server_default=''))
        batch_op.create_foreign_key('fk_trials_pick_id', 'trial_picks', ['pick_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('recent_prompts', sa.JSON(), nullable=False, server_default='[]'))
        batch_op.drop_column('rules')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trial_settings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rules', sa.JSON(), nullable=False, server_default='{}'))
        batch_op.drop_column('recent_prompts')
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.drop_constraint('fk_trials_pick_id', type_='foreignkey')
        batch_op.drop_column('pick_reason')
        batch_op.drop_column('pick_id')
    op.drop_table('trial_picks')
