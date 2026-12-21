"""shortforms

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-21 09:00:00

숏폼 1단계 뼈대(이슈 #71, docs/tasks/shortform-design.md 3-3): shortforms(영상 한 편), shortform_assets(장면 그림, 한 줄이
곧 대기열), ai_usage(돈 드는 바깥 AI 호출 기록, 월 상한 계산)를 새로 만든다. 다른 표는 건드리지 않는다(클립 표 그대로).
되돌리면 세 표를 지운다(숏폼과 비용 기록만 사라진다).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0047'
down_revision: Union[str, Sequence[str], None] = '0046'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('ai_usage',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('feature', sa.String(length=20), nullable=False),
    sa.Column('ref_id', sa.Integer(), nullable=True),
    sa.Column('provider', sa.String(length=20), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('unit', sa.String(length=20), nullable=False),
    sa.Column('quantity', sa.Double(), nullable=False),
    sa.Column('cost_usd', sa.Double(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_ai_usage_owner_id'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('ai_usage', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_ai_usage_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_ai_usage_owner_id'), ['owner_id'], unique=False)

    op.create_table('shortforms',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('seed', sa.String(length=200), nullable=False),
    sa.Column('candidates', sa.JSON(), nullable=True),
    sa.Column('topic', sa.String(length=200), nullable=False),
    sa.Column('title', sa.String(length=100), nullable=False),
    sa.Column('angle', sa.String(length=20), nullable=False),
    sa.Column('target_seconds', sa.Integer(), nullable=False),
    sa.Column('research', sa.JSON(), nullable=True),
    sa.Column('scenes', sa.JSON(), nullable=True),
    sa.Column('options', sa.JSON(), nullable=True),
    sa.Column('voice_path', sa.String(length=300), nullable=False),
    sa.Column('voice_seconds', sa.Double(), nullable=False),
    sa.Column('voice_words', sa.JSON(), nullable=True),
    sa.Column('video_path', sa.String(length=300), nullable=False),
    sa.Column('video_seconds', sa.Double(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('topic_approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('script_approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('final_approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cost_estimate_krw', sa.Integer(), nullable=False),
    sa.Column('cost_usd', sa.Double(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name='fk_shortforms_owner_id'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('shortforms', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shortforms_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortforms_owner_id'), ['owner_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortforms_status'), ['status'], unique=False)

    op.create_table('shortform_assets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('shortform_id', sa.Integer(), nullable=False),
    sa.Column('scene_no', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('provider', sa.String(length=20), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('prompt', sa.Text(), nullable=False),
    sa.Column('path', sa.String(length=300), nullable=False),
    sa.Column('seconds', sa.Double(), nullable=False),
    sa.Column('op_id', sa.String(length=200), nullable=False),
    sa.Column('cost_usd', sa.Double(), nullable=False),
    sa.Column('ai_generated', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('license', sa.String(length=100), nullable=False),
    sa.Column('attribution', sa.String(length=300), nullable=False),
    sa.Column('source_url', sa.String(length=1000), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['shortform_id'], ['shortforms.id'], name='fk_shortform_assets_shortform_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('shortform_assets', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_shortform_assets_shortform_id'), ['shortform_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_shortform_assets_status'), ['status'], unique=False)



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('shortform_assets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shortform_assets_status'))
        batch_op.drop_index(batch_op.f('ix_shortform_assets_shortform_id'))

    op.drop_table('shortform_assets')
    with op.batch_alter_table('shortforms', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_shortforms_status'))
        batch_op.drop_index(batch_op.f('ix_shortforms_owner_id'))
        batch_op.drop_index(batch_op.f('ix_shortforms_created_at'))

    op.drop_table('shortforms')
    with op.batch_alter_table('ai_usage', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_ai_usage_owner_id'))
        batch_op.drop_index(batch_op.f('ix_ai_usage_created_at'))

    op.drop_table('ai_usage')
