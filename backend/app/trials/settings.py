"""체험단 설정(trial_settings 한 줄, id=1). 행이 없으면 기본값으로 만든다."""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models

SETTINGS_ID = 1


def get_row(session: Session, lock: bool = False) -> models.TrialSettings:
    """설정 행. 없으면 기본값으로 만든다(동시에 만들면 한쪽은 저장점으로 되돌리고 다시 읽는다). 커밋은 부르는 쪽이."""
    row = session.get(models.TrialSettings, SETTINGS_ID, with_for_update=lock)
    if row is not None:
        return row
    try:
        with session.begin_nested():
            session.add(
                models.TrialSettings(
                    id=SETTINGS_ID,
                    default_options="",
                    rules={},
                    auto_refresh=False,
                    refresh_minutes=models.DEFAULT_TRIAL_REFRESH_MINUTES,
                    last_refresh_error="",
                )
            )
    except IntegrityError:
        pass
    row = session.get(models.TrialSettings, SETTINGS_ID, with_for_update=lock, populate_existing=True)
    assert row is not None
    return row
