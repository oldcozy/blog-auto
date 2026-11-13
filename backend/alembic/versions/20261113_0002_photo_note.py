"""photos.note: 사진별 한 줄 메모.

기존 행도 채워지도록 서버 기본값("")을 둔다. 컬럼 추가는 SQLite도 ALTER TABLE ADD COLUMN으로
되므로 batch_alter_table이 필요 없다(테스트 test_init_db_stamps_existing_create_all_db에서 확인).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-13
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("photos", sa.Column("note", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    # SQLite의 DROP COLUMN은 버전에 따라 안 되므로 테이블 재작성 방식으로 지운다.
    with op.batch_alter_table("photos") as batch_op:
        batch_op.drop_column("note")
