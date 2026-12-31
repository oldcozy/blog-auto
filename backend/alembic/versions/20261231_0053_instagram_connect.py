"""instagram_connect

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-31 15:00:00

인스타 연결(이슈 #262, docs/tasks/instagram-upload.md): 있던 표에 칸 둘만 더한다(새 표 없음).
- social_apps.config_id: 메타 로그인의 구성 ID(비밀 아님). 유튜브 줄은 빈 값
- social_accounts.token_expires_at: 연결이 끝나는 날. 없으면 null
되돌리기: 코드를 되돌리기 **전에** 이 코드에서 `alembic downgrade 0052`. 유튜브 연결과 올린 기록은 그대로다. 인스타 연결 줄은 남지만
예전 코드는 읽지 않는다. 메타 쪽 권한은 먼저 앱에서 [연결 끊기]로 거둔다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0053'
down_revision: Union[str, Sequence[str], None] = '0052'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('social_apps', schema=None) as batch_op:
        batch_op.add_column(sa.Column('config_id', sa.String(length=100), server_default='', nullable=False))

    with op.batch_alter_table('social_accounts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('token_expires_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('social_accounts', schema=None) as batch_op:
        batch_op.drop_column('token_expires_at')

    with op.batch_alter_table('social_apps', schema=None) as batch_op:
        batch_op.drop_column('config_id')
