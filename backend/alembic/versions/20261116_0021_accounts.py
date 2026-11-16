"""accounts

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-16 23:00:00

계정(2026-11-16 사용자 결정, docs/tasks/accounts.md): users 테이블을 만들고 계정별 데이터 테이블에 주인(owner_id)을 붙인다.
기존 행의 owner_id는 비워 두고, 첫 관리자를 만들 때(python -m app.users create ... --admin) 그 관리자 것으로 옮긴다.
유일 제약을 계정 단위로 바꾼다: trials (source, source_key) → (owner_id, source, source_key),
reference_styles url → (owner_id, url), trial_executions·trial_picks active_slot → (owner_id, active_slot),
insta_brand·trial_settings는 owner_id 유일(계정당 1행). 체험단에 마지막 신청 결과(last_result_*)를 둔다.
옵션 고르는 기준(trial_settings.option_criteria, 작업 스냅숏 trial_executions.option_criteria, 기본 빈 문자열)을 더한다.

되돌리면 users와 owner_id, 마지막 신청 결과가 지워지고 예전 유일 제약을 되살린다.
두 계정이 같은 체험단·참고 글을 갖고 있거나 둘 다 진행 중인 작업이 있으면 예전 제약을 만들 수 없어 되돌리기가 실패한다
(먼저 한쪽을 지워야 한다). insta_brand·trial_settings는 예전 코드가 id=1 행만 읽는다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0021'
down_revision: Union[str, Sequence[str], None] = '0020'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OWNED_TABLES = (
    'posts', 'style_samples', 'reference_styles', 'collections', 'insta_brand',
    'trials', 'trial_settings', 'trial_picks', 'trial_executions',
)
# 이름 없이 만든 예전 유일 제약(0006 url unique=True, 0015·0020 UniqueConstraint('active_slot')).
# SQLite는 이름이 없어 batch의 naming_convention으로 이름을 붙여 지우고, Postgres는 자동으로 붙은 이름을 쓴다.
OLD_UNIQUE = (('reference_styles', 'url'), ('trial_executions', 'active_slot'), ('trial_picks', 'active_slot'))
SQLITE_UQ = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def _old_unique_name(table: str, column: str) -> str:
    if op.get_bind().dialect.name == 'sqlite':
        return f'uq_{table}_{column}'
    return f'{table}_{column}_key'


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('username', sa.String(length=30), nullable=False),
        sa.Column('display_name', sa.String(length=50), nullable=False),
        sa.Column('password_hash', sa.String(length=300), nullable=False),
        sa.Column('is_admin', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('aside_profile', sa.String(length=100), nullable=True),
        sa.Column('disabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('username'),
    )
    for table in OWNED_TABLES:
        with op.batch_alter_table(table, schema=None, naming_convention=SQLITE_UQ) as batch_op:
            batch_op.add_column(sa.Column('owner_id', sa.Integer(), nullable=True))
            batch_op.create_foreign_key(f'fk_{table}_owner_id', 'users', ['owner_id'], ['id'])
            batch_op.create_index(f'ix_{table}_owner_id', ['owner_id'], unique=False)
            for old_table, column in OLD_UNIQUE:
                if old_table == table:
                    batch_op.drop_constraint(_old_unique_name(table, column), type_='unique')
            if table == 'trials':
                batch_op.drop_constraint('uq_trials_source_key', type_='unique')
                batch_op.create_unique_constraint(
                    'uq_trials_owner_source_key', ['owner_id', 'source', 'source_key'])
                batch_op.add_column(sa.Column('last_result_status', sa.String(length=16), nullable=False,
                                              server_default=''))
                batch_op.add_column(sa.Column('last_result_detail', sa.Text(), nullable=False, server_default=''))
                batch_op.add_column(sa.Column('last_result_session', sa.String(length=80), nullable=False,
                                              server_default=''))
                batch_op.add_column(sa.Column('last_result_at', sa.DateTime(timezone=True), nullable=True))
            elif table == 'reference_styles':
                batch_op.create_unique_constraint('uq_reference_styles_owner_url', ['owner_id', 'url'])
            elif table in ('trial_executions', 'trial_picks'):
                batch_op.create_unique_constraint(f'uq_{table}_owner_slot', ['owner_id', 'active_slot'])
            elif table in ('insta_brand', 'trial_settings'):
                batch_op.create_unique_constraint(f'uq_{table}_owner_id', ['owner_id'])
            if table in ('trial_settings', 'trial_executions'):
                batch_op.add_column(sa.Column('option_criteria', sa.Text(), nullable=False, server_default=''))


def downgrade() -> None:
    """Downgrade schema."""
    for table in reversed(OWNED_TABLES):
        with op.batch_alter_table(table, schema=None) as batch_op:
            if table in ('trial_settings', 'trial_executions'):
                batch_op.drop_column('option_criteria')
            if table == 'trials':
                batch_op.drop_column('last_result_at')
                batch_op.drop_column('last_result_session')
                batch_op.drop_column('last_result_detail')
                batch_op.drop_column('last_result_status')
                batch_op.drop_constraint('uq_trials_owner_source_key', type_='unique')
                batch_op.create_unique_constraint('uq_trials_source_key', ['source', 'source_key'])
            elif table == 'reference_styles':
                batch_op.drop_constraint('uq_reference_styles_owner_url', type_='unique')
            elif table in ('trial_executions', 'trial_picks'):
                batch_op.drop_constraint(f'uq_{table}_owner_slot', type_='unique')
            elif table in ('insta_brand', 'trial_settings'):
                batch_op.drop_constraint(f'uq_{table}_owner_id', type_='unique')
            for old_table, column in OLD_UNIQUE:
                if old_table == table:
                    batch_op.create_unique_constraint(_old_unique_name(table, column), [column])
            batch_op.drop_index(f'ix_{table}_owner_id')
            batch_op.drop_constraint(f'fk_{table}_owner_id', type_='foreignkey')
            batch_op.drop_column('owner_id')
    op.drop_table('users')
