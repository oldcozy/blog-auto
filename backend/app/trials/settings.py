"""체험단 설정(trial_settings, 계정마다 한 줄). 행이 없으면 기본값으로 만든다."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models


def _find(session: Session, owner_id: int, lock: bool) -> models.TrialSettings | None:
    query = select(models.TrialSettings).where(models.TrialSettings.owner_id == owner_id)
    if lock:
        query = query.with_for_update()
    return session.scalars(query.execution_options(populate_existing=True)).first()


def get_row(session: Session, owner_id: int, lock: bool = False) -> models.TrialSettings:
    """그 계정의 설정 행. 없으면 기본값으로 만든다(동시에 만들면 한쪽은 저장점으로 되돌리고 다시 읽는다).
    커밋은 부르는 쪽이."""
    row = _find(session, owner_id, lock)
    if row is not None:
        return row
    try:
        with session.begin_nested():
            session.add(models.TrialSettings(owner_id=owner_id, recent_prompts=[]))
    except IntegrityError:
        pass
    row = _find(session, owner_id, lock)
    assert row is not None
    return row


def remember_prompt(row: models.TrialSettings, prompt: str) -> None:
    """최근 취향 문구 맨 앞에 넣는다(같은 문구는 앞으로 옮김, 최대 MAX_RECENT_PROMPTS개)."""
    current = [p for p in (row.recent_prompts or []) if isinstance(p, str) and p != prompt]
    row.recent_prompts = [prompt, *current][: models.MAX_RECENT_PROMPTS]
