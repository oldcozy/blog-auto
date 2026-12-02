"""자동 고르기·자동 결과 확인: '화면에 보일 다음 시각'과 '실제로 만들기'가 같은 조건으로 판단하는지.

조건(프로필·사용 중지·자동 켬·취향 문구·로그인 풀림·보안 막힘)마다 두 쪽이 같이 멈추고, 조건이 다 맞으면
보이는 시각이 지난 그때 실제로 만들어진다. 조건은 daily.auto_pick_allowed, check_schedule.auto_check_allowed 한 곳에 있다.
"""

import pytest
from sqlalchemy import delete, select

from app import logins, models, users
from app.db import SessionLocal
from app.trials import blocked, check_schedule, daily, settings as trial_settings
from tests.test_trial_daily import client, clock, settings  # noqa: F401  (픽스처 재사용: 09시 이후 시계, 프로필 있는 기본 사용자)


def _set_user(**values):
    with SessionLocal() as session:
        user = users.local_user(session)
        for key, value in values.items():
            setattr(user, key, value)
        session.commit()


@pytest.fixture
def ready(client, monkeypatch):  # noqa: F811
    """두 자동 작업이 모두 지금 만들어질 상태: 취향 문구 있음 + 발표일 모르는 신청 1개."""
    settings(client, auto_pick_prompt="블랙 니트")
    with SessionLocal() as session:
        session.execute(delete(models.TrialCheck))
        session.add(models.Trial(owner_id=users.local_user(session).id, source="musinsa", source_key="901", title="상품 901",
                                 url="https://www.musinsa.com/preuser/events/901", status=models.TRIAL_APPLIED))
        session.commit()
    yield client
    with SessionLocal() as session:
        session.execute(delete(models.TrialCheck))
        users.local_user(session).disabled = False
        session.commit()


def _pick_sides(session):
    """(화면에 보일 다음 자동 고르기 시각, 실제로 만든 수)."""
    user = users.local_user(session)
    shown = daily.next_daily_pick_at(session, user, trial_settings.get_row(session, user.id))
    return shown, daily.ensure_daily_pick(session)


def _check_sides(session):
    shown = check_schedule.next_daily_at(session, users.local_user(session))
    return shown, check_schedule.ensure_daily(session)


def test_both_sides_run_when_every_condition_holds(ready):
    with SessionLocal() as session:
        shown, made = _pick_sides(session)
        assert shown is not None and shown <= daily.now() and made == 1
        shown, made = _check_sides(session)
        assert shown is not None and shown <= check_schedule.check_common.now() and made == 1
        # 만든 뒤에는 둘 다 다음 날로 넘어가고 또 만들지 않는다
        shown, made = _pick_sides(session)
        assert shown > daily.now() and made == 0
        shown, made = _check_sides(session)
        assert shown > check_schedule.check_common.now() and made == 0


def _no_profile(client, monkeypatch):
    _set_user(aside_profile="")


def _disabled(client, monkeypatch):
    _set_user(disabled=True)


def _switched_off(client, monkeypatch):
    settings(client, auto_pick=False, auto_check=False)


def _login_lost(client, monkeypatch):
    monkeypatch.setattr(logins, "is_lost", lambda session, owner_id, service: service == logins.MUSINSA)


def _challenge_blocked(client, monkeypatch):
    monkeypatch.setattr(blocked, "is_blocked", lambda session, owner_id: True)


@pytest.mark.parametrize("stop", [_no_profile, _disabled, _switched_off, _login_lost, _challenge_blocked])
def test_each_condition_stops_both_sides_together(ready, monkeypatch, stop):
    stop(ready, monkeypatch)
    with SessionLocal() as session:
        assert _pick_sides(session) == (None, 0)
        assert _check_sides(session) == (None, 0)
        assert session.scalar(select(models.TrialPick.id)) is None and session.scalar(select(models.TrialCheck.id)) is None


def test_pick_without_prompt_stops_both_sides(client):  # noqa: F811
    """취향 문구(설정·최근 문구)가 없으면 자동 고르기는 화면에도 없고 만들지도 않는다. 설정 행이 아예 없어도 같다."""
    with SessionLocal() as session:
        assert _pick_sides(session) == (None, 0)
        session.execute(delete(models.TrialSettings))
        session.commit()
        user = users.local_user(session)
        assert daily.daily_plan(session, user, None) == (None, False) and daily.ensure_daily_pick(session) == 0
