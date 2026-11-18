"""service_logins

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-18 13:30:00

로그인 상태 묶음(docs/INFRA.md 14절, docs/tasks/login-state.md).
- service_logins: 서비스별(무신사·쿠팡은 계정별, Codex는 앱 전체 owner_id NULL) 로그인 상태(ok/lost/unknown),
  마지막 확인·바뀐 때, 알림 보낸 때·횟수. 화면 배너·홈·메일 알림·작업 멈춤이 모두 이 값을 본다.
- users.notify_email: 그 계정의 알림 받을 메일(비면 공용 NOTIFY_EMAIL_TO).
되돌리면 표와 칸이 지워진다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0031'
down_revision: Union[str, Sequence[str], None] = '0030'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'service_logins',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('service', sa.String(length=20), nullable=False),
        sa.Column('state', sa.String(length=12), nullable=False, server_default='unknown'),
        sa.Column('detail', sa.Text(), nullable=False, server_default=''),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('changed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('notified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('notify_count', sa.Integer(), nullable=False, server_default='0'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_service_logins_owner_id', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'service', name='uq_service_logins_owner_service'),
    )
    with op.batch_alter_table('service_logins', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_service_logins_owner_id'), ['owner_id'], unique=False)
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('notify_email', sa.String(length=254), nullable=False, server_default=''))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('notify_email')
    with op.batch_alter_table('service_logins', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_service_logins_owner_id'))
    op.drop_table('service_logins')
