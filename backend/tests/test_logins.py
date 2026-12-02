"""로그인 상태(공통): 바뀔 때만 알리고, 하루 뒤 한 번 더, 다시 확인되면 알림, 계정별 받는 주소, API, 계정 칸."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete
from fastapi.testclient import TestClient

from app import logins, models, users
from app.db import SessionLocal, init_db
from app.main import app

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def sent(monkeypatch):
    box = []
    monkeypatch.setattr(logins, "dispatch", lambda text, *, subject, to: box.append({"subject": subject, "to": to, "text": text}))
    init_db()
    with SessionLocal() as session:
        session.execute(delete(models.ServiceLogin))
        session.commit()
    yield box
    with SessionLocal() as session:
        session.execute(delete(models.ServiceLogin))
        session.commit()


def _user(session, notify_email=""):
    user = users.local_user(session)
    user.notify_email = notify_email
    session.commit()
    return user


def test_state_changes_alert_once_then_reminder_then_recovered(sent):
    with SessionLocal() as session:
        user = _user(session, "me@x.com")
        assert logins.report(session, user.id, logins.MUSINSA, None, at=T0) == models.LOGIN_UNKNOWN
        assert logins.report(session, user.id, logins.MUSINSA, True, at=T0) == models.LOGIN_OK
        assert sent == []  # 모름 → 정상은 알리지 않는다
        assert logins.report(session, user.id, logins.MUSINSA, False, "로그인 화면이 보임", at=T0) == models.LOGIN_LOST
        session.commit()
        assert len(sent) == 1 and "무신사 로그인이 풀렸어요" in sent[0]["subject"] and sent[0]["to"] == "me@x.com"
        assert "로그인 화면이 보임" in sent[0]["text"] and logins.is_lost(session, user.id, logins.MUSINSA)
        # 같은 상태를 또 보고해도 다시 알리지 않는다
        logins.report(session, user.id, logins.MUSINSA, False, at=T0 + timedelta(hours=1))
        session.commit()
        assert len(sent) == 1
        # 하루 안에는 다시 알리지 않고, 하루 뒤 한 번만 더
        assert logins.send_reminders(session, at=T0 + timedelta(hours=23)) == 0
        assert logins.send_reminders(session, at=T0 + timedelta(hours=25)) == 1
        assert "아직 그대로" in sent[1]["subject"]
        assert logins.send_reminders(session, at=T0 + timedelta(days=3)) == 0
        # 다시 로그인되면 한 번 알리고 멈춘 작업을 이어 간다고 말한다
        assert logins.report(session, user.id, logins.MUSINSA, True, at=T0 + timedelta(days=3)) == models.LOGIN_OK
        assert len(sent) == 2  # 알림은 commit 뒤에 나간다
        session.commit()
        assert len(sent) == 3 and "다시 확인됨" in sent[2]["subject"]
        assert not logins.is_lost(session, user.id, logins.MUSINSA)


def test_codex_is_app_wide_and_goes_to_common_address(sent):
    with SessionLocal() as session:
        user = _user(session, "me@x.com")
        logins.report(session, user.id, logins.CODEX, False, "로그인 만료", at=T0)
        session.commit()
        row = logins.get(session, None, logins.CODEX)
        assert row is not None and row.owner_id is None and row.state == models.LOGIN_LOST
        assert sent[0]["to"] is None  # 공용 NOTIFY_EMAIL_TO
        assert logins.is_lost(session, 12345, logins.CODEX)  # 어느 계정에서 봐도 같다


def test_no_personal_address_uses_common(sent):
    with SessionLocal() as session:
        user = _user(session, "")
        logins.report(session, user.id, logins.COUPANG, False, at=T0)
        session.commit()
        assert sent[0]["to"] is None


def test_unknown_service_is_rejected(sent):
    with SessionLocal() as session:
        with pytest.raises(ValueError):
            logins.report(session, None, "naver", False)


def test_api_lists_my_states_and_notify_email_field(sent):
    with TestClient(app) as client:
        with SessionLocal() as session:
            user = _user(session, "")
            logins.report(session, user.id, logins.COUPANG, False, "로그인 필요", at=T0)
            session.commit()
        data = client.get("/api/logins").json()
        by = {item["service"]: item for item in data["items"]}
        assert set(by) == {"musinsa", "coupang", "codex"}
        assert by["coupang"]["state"] == "lost" and by["coupang"]["detail"] == "로그인 필요"
        assert by["musinsa"]["state"] == "unknown" and data["lost"] == ["coupang"]
        assert client.patch("/api/me", json={"notify_email": "not-an-email"}).status_code == 422
        saved = client.patch("/api/me", json={"notify_email": " seul@example.com "})
        assert saved.status_code == 200 and saved.json()["notify_email"] == "seul@example.com"
        assert client.get("/api/session").json()["user"]["notify_email"] == "seul@example.com"
        assert client.patch("/api/me", json={"notify_email": ""}).json()["notify_email"] == ""


def test_alert_waits_for_commit_and_is_dropped_on_rollback(sent):
    """상태 알림은 commit 뒤에 나가고, 부르는 쪽이 롤백하면 나가지 않는다(리팩토링 점검 1절 12번)."""
    with SessionLocal() as session:
        user = _user(session, "me@x.com")
        logins.report(session, user.id, logins.MUSINSA, True, at=T0)
        session.commit()
        logins.report(session, user.id, logins.MUSINSA, False, "로그인 화면", at=T0)
        assert sent == []  # 아직 저장 전
        session.rollback()  # 부르는 쪽의 뒤 처리가 실패한 경우
        session.commit()
        assert sent == [] and not logins.is_lost(session, user.id, logins.MUSINSA)
        # 다음 작업에서 다시 보고되면 그때 한 번만 나간다
        logins.report(session, user.id, logins.MUSINSA, False, "로그인 화면", at=T0)
        session.commit()
        assert len(sent) == 1
