"""shortform_motion

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-23 12:16:00

숏폼 움직임(이슈 #128, docs/tasks/shortform-motion.md): 걸음 한 번(shortform_motion_runs), 장면마다 한 줄(shortform_motions),
레시피 견본(shortform_motion_samples), 노트북 프로그램 연결 기록(motion_agent_connection). 새 표뿐이라 예전 표는 그대로다.
되돌리기: 코드를 되돌리기 **전에** 이 코드에서 `alembic downgrade 0048`(네 표를 지운다). 순서를 바꾸면 예전 코드가 0049를 몰라 시작할 때
멈춘다. 장면 영상 파일(shortforms/<id>/motion/)은 디스크에 남고, 움직임을 준비하던 편(render_queued)은 예전 코드가 그대로 집어 지금의
확대 방식으로 만든다.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0049'
down_revision: Union[str, Sequence[str], None] = '0048'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('motion_agent_connection',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('waiting_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.String(length=40), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('shortform_motion_samples',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('recipe_hash', sa.String(length=40), nullable=False),
    sa.Column('picture', sa.Text(), nullable=False),
    sa.Column('effects', sa.String(length=200), nullable=False),
    sa.Column('recipe', sa.JSON(), nullable=False),
    sa.Column('good', sa.Boolean(), server_default=sa.true(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('shortform_motion_samples', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shortform_motion_samples_recipe_hash'), ['recipe_hash'], unique=False)

    op.create_table('shortform_motion_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('shortform_id', sa.Integer(), nullable=False),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('faults', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['shortform_id'], ['shortforms.id'], name='fk_shortform_motion_runs_shortform_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('shortform_motion_runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shortform_motion_runs_finished_at'), ['finished_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortform_motion_runs_shortform_id'), ['shortform_id'], unique=False)

    op.create_table('shortform_motions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('shortform_id', sa.Integer(), nullable=False),
    sa.Column('scene_no', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('level', sa.String(length=10), nullable=False),
    sa.Column('source_path', sa.String(length=300), nullable=False),
    sa.Column('card', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('seconds', sa.Double(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('picture', sa.Text(), nullable=False),
    sa.Column('recipe', sa.JSON(), nullable=True),
    sa.Column('recipe_hash', sa.String(length=40), nullable=False),
    sa.Column('best', sa.JSON(), nullable=True),
    sa.Column('history', sa.JSON(), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('asks', sa.Integer(), nullable=False),
    sa.Column('tries', sa.Integer(), nullable=False),
    sa.Column('preview_path', sa.String(length=300), nullable=False),
    sa.Column('path', sa.String(length=300), nullable=False),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('claim_token', sa.String(length=64), nullable=False),
    sa.Column('done_token', sa.String(length=64), nullable=False),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('preview_seconds', sa.Double(), nullable=False),
    sa.Column('final_seconds', sa.Double(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['shortform_motion_runs.id'], name='fk_shortform_motions_run_id', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['shortform_id'], ['shortforms.id'], name='fk_shortform_motions_shortform_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('shortform_motions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shortform_motions_claim_token'), ['claim_token'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortform_motions_run_id'), ['run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortform_motions_shortform_id'), ['shortform_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortform_motions_status'), ['status'], unique=False)



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('shortform_motions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shortform_motions_status'))
        batch_op.drop_index(batch_op.f('ix_shortform_motions_shortform_id'))
        batch_op.drop_index(batch_op.f('ix_shortform_motions_run_id'))
        batch_op.drop_index(batch_op.f('ix_shortform_motions_claim_token'))

    op.drop_table('shortform_motions')
    with op.batch_alter_table('shortform_motion_runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shortform_motion_runs_shortform_id'))
        batch_op.drop_index(batch_op.f('ix_shortform_motion_runs_finished_at'))

    op.drop_table('shortform_motion_runs')
    with op.batch_alter_table('shortform_motion_samples', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shortform_motion_samples_recipe_hash'))

    op.drop_table('shortform_motion_samples')
    op.drop_table('motion_agent_connection')
