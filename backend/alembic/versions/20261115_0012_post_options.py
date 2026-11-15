"""posts.extra_request(기타 추가 요청), photos.blur_faces/faces_found(얼굴 모자이크),
posts.decor_style 길이 20 → 60(참고 글 여러 개 "ref:a,b,..." 형식).

기존 행은 server_default로 채운다(추가 요청 "", 모자이크 꺼짐). faces_found는 비워 둔다(아직 안 만듦).

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("extra_request", sa.Text(), nullable=False, server_default=""))
    with op.batch_alter_table("posts") as batch_op:
        batch_op.alter_column(
            "decor_style",
            existing_type=sa.String(length=20),
            type_=sa.String(length=60),
            existing_nullable=False,
            existing_server_default="naver",
        )
    op.add_column("photos", sa.Column("blur_faces", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("photos", sa.Column("faces_found", sa.Integer(), nullable=True))


def downgrade() -> None:
    # 되돌리기 전에 여러 참고 글 컨셉("ref:3,7")은 첫 번째 참고 글 하나("ref:3")로 줄인다(길이 20에 맞추기)
    position = "strpos(decor_style, ',')" if op.get_bind().dialect.name == "postgresql" else "instr(decor_style, ',')"
    op.execute(
        f"UPDATE posts SET decor_style = substr(decor_style, 1, {position} - 1) WHERE decor_style LIKE 'ref:%,%'"
    )
    # SQLite의 DROP COLUMN은 버전에 따라 안 되므로 테이블 재작성 방식으로 지운다.
    with op.batch_alter_table("photos") as batch_op:
        batch_op.drop_column("faces_found")
        batch_op.drop_column("blur_faces")
    with op.batch_alter_table("posts") as batch_op:
        batch_op.alter_column(
            "decor_style",
            existing_type=sa.String(length=60),
            type_=sa.String(length=20),
            existing_nullable=False,
            existing_server_default="naver",
        )
        batch_op.drop_column("extra_request")
