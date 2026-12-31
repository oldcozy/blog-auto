"""social_uploads

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-31 10:00:00

유튜브 올리기(이슈 #226, docs/tasks/shortform-upload.md): social_apps(구글 앱 값), social_accounts(사용자별 연결),
shortform_uploads(편마다 올릴 곳마다 하나인 올린 기록). 새 표 셋만 만들고 기존 표는 건드리지 않는다. 비밀값 칸(_enc)은 암호화한 값이다.
되돌리기: 코드를 되돌리기 **전에** 이 코드에서 `alembic downgrade 0051`(순서를 바꾸면 예전 코드가 0052를 몰라 시작할 때 멈춘다).
되돌리면 연결과 올린 기록이 사라진다(유튜브에 올라간 영상은 그대로). 구글 쪽 권한은 먼저 앱에서 [연결 끊기]로 거둔다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0052'
down_revision: Union[str, Sequence[str], None] = '0051'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('social_apps',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('platform', sa.String(length=20), nullable=False),
    sa.Column('client_id', sa.String(length=300), nullable=False),
    sa.Column('client_secret_enc', sa.Text(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('platform')
    )
    op.create_table('social_accounts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('platform', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('channel_id', sa.String(length=100), nullable=False),
    sa.Column('channel_title', sa.String(length=200), nullable=False),
    sa.Column('token_enc', sa.Text(), nullable=False),
    sa.Column('scopes', sa.Text(), nullable=False),
    sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('state_hash', sa.String(length=64), nullable=False),
    sa.Column('verifier_enc', sa.Text(), nullable=False),
    sa.Column('state_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_social_accounts_user_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'platform', name='uq_social_accounts_user_platform')
    )
    op.create_table('shortform_uploads',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('shortform_id', sa.Integer(), nullable=False),
    sa.Column('platform', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('hashtags', sa.Text(), nullable=False),
    sa.Column('synthetic', sa.Boolean(), server_default=sa.true(), nullable=False),
    sa.Column('video_path', sa.String(length=300), nullable=False),
    sa.Column('video_size', sa.Integer(), nullable=False),
    sa.Column('channel_id', sa.String(length=100), nullable=False),
    sa.Column('channel_title', sa.String(length=200), nullable=False),
    sa.Column('session_enc', sa.Text(), nullable=False),
    sa.Column('sent_bytes', sa.Integer(), nullable=False),
    sa.Column('final_sent', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('remote_id', sa.String(length=100), nullable=False),
    sa.Column('url', sa.String(length=300), nullable=False),
    sa.Column('visibility', sa.String(length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('action', sa.String(length=20), nullable=False),
    sa.Column('checks', sa.Integer(), nullable=False),
    sa.Column('checking_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_check_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('queued_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('beat_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('uploaded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['shortform_id'], ['shortforms.id'], name='fk_shortform_uploads_shortform_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shortform_id', 'platform', name='uq_shortform_uploads_shortform_platform')
    )
    with op.batch_alter_table('shortform_uploads', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shortform_uploads_status'), ['status'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('shortform_uploads', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shortform_uploads_status'))

    op.drop_table('shortform_uploads')
    op.drop_table('social_accounts')
    op.drop_table('social_apps')
