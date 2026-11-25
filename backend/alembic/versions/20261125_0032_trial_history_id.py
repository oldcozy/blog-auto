"""trial_history_id

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-25 17:00:00

trials.history_id: 무신사 응모 내역 신청 번호. 결과 확인이 한 번 맞춘 카드는 다음부터 이 번호로 바로 맞춘다(인계 기록 18).
이미 아는 번호를 채운다: 응모 내역에서 가져온 카드(source_key history-<번호>, 주소 /preuser/history/<번호>),
중복 정리로 합친 앱 카드(메모의 '무신사 응모 내역: …/preuser/history/<번호>'). 같은 주인에 같은 번호가 둘이면 채우지 않는다.
되돌리면 칸이 지워진다.
"""
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0032'
down_revision: Union[str, Sequence[str], None] = '0031'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

URL = re.compile(r"/preuser/history/(\d{1,18})(?!\d)")


def _number(source_key: str, url: str, note: str) -> str:
    match = re.fullmatch(r"history-(\d{1,18})", source_key or "")
    if match:
        return match.group(1)
    match = URL.search(url or "")
    if match:
        return match.group(1)
    found = set(URL.findall(note or ""))
    return found.pop() if len(found) == 1 else ""


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.add_column(sa.Column('history_id', sa.String(length=20), nullable=False, server_default=''))
        batch_op.create_index(batch_op.f('ix_trials_history_id'), ['history_id'], unique=False)
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, owner_id, source_key, url, note FROM trials WHERE source = 'musinsa'")).all()
    seen: dict[tuple, list[int]] = {}
    for row in rows:
        number = _number(row.source_key, row.url, row.note)
        if number:
            seen.setdefault((row.owner_id, number), []).append(row.id)
    for (_, number), ids in seen.items():
        if len(ids) == 1:
            bind.execute(sa.text("UPDATE trials SET history_id = :n WHERE id = :i"), {"n": number, "i": ids[0]})


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('trials', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_trials_history_id'))
        batch_op.drop_column('history_id')
