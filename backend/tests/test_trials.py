"""체험단 API(docs/tasks/trials.md, trials-agent.md): 목록 정렬, 상태·옵션 고치기, 결과 기록, 설정, 후보 비우기, 지운 API."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.db import SessionLocal, init_db
from app.main import app
from app.trials.schemas import days_left
from tests.trial_logins import reset_logins  # noqa: F401,E402  (무신사 로그인 상태 비우기·메일 막기)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _clean():
    """테스트마다 체험단과 설정을 비운다(다른 테스트 파일에 영향 없음)."""
    init_db()  # TestClient를 쓰지 않는 테스트도 테이블이 있어야 한다

    def wipe():
        with SessionLocal() as session:
            for model in (models.TrialExecution, models.Trial, models.TrialPick, models.TrialSettings):
                session.execute(delete(model))
            session.commit()

    wipe()
    yield
    wipe()


def _add(event: int | str = 1, **values) -> dict:
    """후보 하나를 DB에 바로 넣는다(링크로 추가 API는 2026-11-16에 지웠다)."""
    with SessionLocal() as session:
        trial = models.Trial(source="musinsa", source_key=str(event), url=f"https://www.musinsa.com/preuser/events/{event}",
                             title=values.pop("title", f"상품 {event}"), **values)
        session.add(trial)
        session.commit()
        return {"id": trial.id}


def _set(trial_id: int, **values) -> None:
    with SessionLocal() as session:
        trial = session.get(models.Trial, trial_id)
        for key, value in values.items():
            setattr(trial, key, value)
        session.commit()


# ---- 목록 ----

def test_list_shape_sort_and_status_filter(client):
    now = datetime.now(timezone.utc)
    a = _add(1)
    b = _add(2)
    c = _add(3)
    d = _add(4)
    skipped = _add(5)
    _set(a["id"], apply_end=now + timedelta(days=5))
    _set(b["id"], apply_end=now + timedelta(days=1))
    _set(skipped["id"], status="skipped")
    _set(d["id"], status="planned")

    listed = client.get("/api/trials").json()
    ids = [t["id"] for t in listed]
    # 마감 빠른 순, 마감 모름은 뒤(같으면 id 역순), skipped는 빠짐
    assert ids == [b["id"], a["id"], d["id"], c["id"]]
    first = listed[0]
    assert first["pick_id"] is None and first["pick_reason"] == ""
    # 규칙 분류 계산 칸은 없어졌다
    assert not {"category", "planned_option", "verdict", "verdict_reason"} & set(first)

    only = client.get("/api/trials", params={"status": "planned,skipped"}).json()
    assert {t["id"] for t in only} == {d["id"], skipped["id"]}
    assert client.get("/api/trials", params={"status": "nope"}).status_code == 422


def test_days_left_counts_korean_dates():
    now = datetime(2026, 11, 16, 3, 0, tzinfo=timezone.utc)  # 한국 12:00
    assert days_left(None, now) is None
    assert days_left(datetime(2026, 11, 16, 14, 59, tzinfo=timezone.utc), now) == 0  # 한국 23:59 오늘 마감
    assert days_left(datetime(2026, 11, 16, 15, 0, tzinfo=timezone.utc), now) == 1  # 한국 다음 날 0시
    assert days_left(datetime(2026, 11, 14, 0, 0, tzinfo=timezone.utc), now) == -2
    assert days_left(datetime(2026, 11, 19, 3, 0), now) == 3  # 시간대 없는 값(SQLite)은 UTC로 본다


# ---- 수정·삭제 ----

def test_patch_and_delete(client):
    trial = _add()
    response = client.patch(
        f"/api/trials/{trial['id']}", json={"title": "새 제목", "options": " 색상 블랙 ", "note": "메모", "status": "planned"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["title"], body["options"], body["note"], body["status"]) == ("새 제목", "색상 블랙", "메모", "planned")

    assert client.patch(f"/api/trials/{trial['id']}", json={"status": "won"}).status_code == 422
    assert client.patch(f"/api/trials/{trial['id']}", json={"title": "  "}).status_code == 422
    assert client.patch("/api/trials/999999", json={"note": "x"}).status_code == 404

    for status in models.TRIAL_STATUSES:
        assert client.patch(f"/api/trials/{trial['id']}", json={"status": status}).json()["status"] == status

    assert client.delete(f"/api/trials/{trial['id']}").status_code == 204
    assert client.delete(f"/api/trials/{trial['id']}").status_code == 404


# ---- 결과(결과 확인 전 상품을 카드에서 손으로 기록) ----

def test_manual_result(client):
    trial = _add(status="applying")
    failed = client.post(f"/api/trials/{trial['id']}/result", json={"ok": False, "error": "본인 인증"}).json()
    assert (failed["status"], failed["last_error"]) == ("failed", "본인 인증")
    applied = client.post(f"/api/trials/{trial['id']}/result", json={"ok": True}).json()
    assert (applied["status"], applied["last_error"]) == ("applied", "")
    assert applied["applied_at"] is not None
    assert client.post("/api/trials/999999/result", json={"ok": True}).status_code == 404


# ---- 설정 ----

def test_settings_defaults_and_update(client):
    data = client.get("/api/trials/settings").json()
    assert data == {"apply_consent": False, "delivery_request": "문 앞에 놔주세요", "option_criteria": "", "exclude_criteria": "", "auto_check": True,
                    "auto_pick": True, "auto_pick_prompt": ""}
    # 지운 설정(규칙·자동 갱신·기본 옵션)을 보내도 무시하고 저장하지 않는다
    data = client.put("/api/trials/settings", json={"rules": {"colors": ["블랙"]}, "auto_refresh": True,
                                                     "default_options": "M", "apply_consent": True}).json()
    assert data == {"apply_consent": True, "delivery_request": "문 앞에 놔주세요", "option_criteria": "", "exclude_criteria": "", "auto_check": True,
                    "auto_pick": True, "auto_pick_prompt": ""}


# ---- 후보 비우기 ----

def test_clear_removes_only_candidates(client):
    """후보 목록 비우기: 신청 전 후보(new, planned)만 지운다. 관심 없음(다음 고르기 제외용)과 신청 기록은 남긴다."""
    ids = {status: _add(n, status=status)["id"] for n, status in enumerate(("new", "planned", "skipped", "applied", "failed"), 1)}
    cleared = client.post("/api/trials/clear")
    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {"deleted": 2, "kept": 3}
    with SessionLocal() as session:
        assert {s for s, i in ids.items() if session.get(models.Trial, i)} == {"skipped", "applied", "failed"}


def test_clear_keeps_items_in_active_execution(client):
    trial = _add(status="new")
    with SessionLocal() as session:
        session.add(models.TrialExecution(id="f" * 32, active_slot=1, status="queued",
                                          items=[{"trial_id": trial["id"], "status": "pending"}]))
        session.commit()
    assert client.post("/api/trials/clear").json()["deleted"] == 0


# ---- 지운 기능 ----

def test_fixed_paths_match_before_trial_id():
    from app.trials.routes import router

    paths = [route.path for route in router.routes]
    first_dynamic = min(i for i, path in enumerate(paths) if "{trial_id}" in path)
    for fixed in ("/api/trials/settings", "/api/trials/clear"):
        assert paths.index(fixed) < first_dynamic


def test_removed_endpoints_are_gone(client):
    """지운 API: Aside 지시문 복사(/apply)·결과 붙여넣기(/results)·자동 갱신(/refresh)·북마크 가져오기(/import)·
    일괄 상태(/bulk)는 없고, 링크로 추가(POST /api/trials)는 405다(docs/tasks/trials-removed.md)."""
    for path in ("/api/trials/apply", "/api/trials/results", "/api/trials/refresh", "/api/trials/import", "/api/trials/bulk"):
        assert client.post(path, json={}).status_code in (404, 405), path
    assert client.post("/api/trials", json={"url": "https://www.musinsa.com/preuser/events/1"}).status_code == 405


def test_trials_api_is_locked(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "app_password", "pw")
    monkeypatch.setattr(get_settings(), "session_secret", "s" * 32)
    for method, path in (("get", "/api/trials"), ("get", "/api/trials/settings"), ("post", "/api/trials/clear"),
                         ("get", "/api/trials/picks/current"), ("post", "/api/trials/picks")):
        assert getattr(client, method)(path).status_code == 401
