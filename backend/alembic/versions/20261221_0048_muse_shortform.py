"""muse_shortform

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-21 15:00:00

숏폼 목소리를 뮤즈에게 맡기기(이슈 #95, docs/tasks/muse-feed.md "12-21"): 뮤즈 요청에 숏폼(shortform_id, 숏폼을 지우면
함께 지움)을 더하고, 숏폼 요청은 글이 없으므로 post_id를 비울 수 있게 한다. 그 밖의 요청·결과는 그대로다.
되돌리면 숏폼 요청(post_id가 빈 것)과 그 결과 행을 지운 뒤 칸을 뺀다(결과 파일 muse/<id>/는 디스크에 남는다).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0048'
down_revision: Union[str, Sequence[str], None] = '0047'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('muse_requests', schema=None) as batch_op:
        batch_op.alter_column('post_id', existing_type=sa.Integer(), nullable=True)
        batch_op.add_column(sa.Column('shortform_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_muse_requests_shortform_id'), ['shortform_id'], unique=False)
        batch_op.create_foreign_key('fk_muse_requests_shortform_id', 'shortforms', ['shortform_id'], ['id'],
                                    ondelete='CASCADE')


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM muse_results WHERE request_id IN (SELECT id FROM muse_requests WHERE post_id IS NULL)")
    op.execute("DELETE FROM muse_requests WHERE post_id IS NULL")
    with op.batch_alter_table('muse_requests', schema=None) as batch_op:
        batch_op.drop_constraint('fk_muse_requests_shortform_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_muse_requests_shortform_id'))
        batch_op.drop_column('shortform_id')
        batch_op.alter_column('post_id', existing_type=sa.Integer(), nullable=False)
