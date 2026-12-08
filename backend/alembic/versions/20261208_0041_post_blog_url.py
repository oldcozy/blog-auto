"""post_blog_url

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-08 15:20:00

네이버에 올린 글 주소(posts.blog_url). 클립 설명란에 블로그 링크로 붙여 블로그 조회수로 이어지게 한다(2026-12-08 사용자 결정).
예전 글은 빈 값.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0041'
down_revision: Union[str, Sequence[str], None] = '0040'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('blog_url', sa.String(length=500), server_default='', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('posts', schema=None) as batch_op:
        batch_op.drop_column('blog_url')
