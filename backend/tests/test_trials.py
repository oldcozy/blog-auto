"""체험단 API(docs/tasks/trials.md): 등록·중복, 목록 정렬, 상태 변경, 결과 기록, 설정."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models
from app.db import SessionLocal, init_db
from app.main import app
from app.trials.schemas import days_left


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
            session.execute(delete(models.Trial))
            session.execute(delete(models.TrialSettings))
            session.commit()

    wipe()
    yield
    wipe()


def _add(client: TestClient, url: str = "https://gift.kakao.com/product/1", **data) -> dict:
    response = client.post("/api/trials", json={"url": url, **data})
    assert response.status_code == 201, response.text
    return response.json()


def _set(trial_id: int, **values) -> None:
    with SessionLocal() as session:
        trial = session.get(models.Trial, trial_id)
        for key, value in values.items():
            setattr(trial, key, value)
        session.commit()


# ---- 등록 ----

def test_create_manual_trial(client):
    trial = _add(client, "HTTPS://Gift.Kakao.com/product/123?tab=1#review", options="사이즈 M")
    assert trial["source"] == "manual"
    assert trial["url"] == "https://gift.kakao.com/product/123?tab=1"  # 호스트 소문자, # 뒤 버림
    assert trial["source_key"] == trial["url"]
    assert trial["title"] == "gift.kakao.com/product/123"  # 제목이 비면 호스트+경로
    assert trial["status"] == "new"
    assert trial["options"] == "사이즈 M"
    assert trial["days_left"] is None and trial["apply_end"] is None
    for key in ("brand", "image_url", "option_hint", "note", "last_error"):
        assert trial[key] == ""
    assert trial["post_id"] is None and trial["applied_at"] is None

    titled = _add(client, "https://gift.kakao.com/product/2", title="  보습 크림  ")
    assert titled["title"] == "보습 크림"


def test_create_duplicate_url_is_409(client):
    _add(client, "https://gift.kakao.com/product/1")
    response = client.post("/api/trials", json={"url": "https://GIFT.kakao.com/product/1#x"})
    assert response.status_code == 409


@pytest.mark.parametrize("url", ["ftp://a.com/x", "gift.kakao.com/product/1", "javascript:alert(1)", "https://", "https://a.com/a b"])
def test_create_rejects_bad_url(client, url):
    assert client.post("/api/trials", json={"url": url}).status_code == 422


def test_create_rejects_too_long_url(client):
    assert client.post("/api/trials", json={"url": "https://a.com/" + "x" * 1000}).status_code == 422


def test_long_url_key_is_hashed(client):
    url = "https://a.com/" + "x" * 300
    trial = _add(client, url)
    assert trial["url"] == url
    assert trial["source_key"].startswith("sha256:") and len(trial["source_key"]) <= 200


# ---- 목록 ----

def test_list_sort_and_status_filter(client):
    now = datetime.now(timezone.utc)
    a = _add(client, "https://a.com/1")
    b = _add(client, "https://a.com/2")
    c = _add(client, "https://a.com/3")
    d = _add(client, "https://a.com/4")
    skipped = _add(client, "https://a.com/5")
    _set(a["id"], apply_end=now + timedelta(days=5))
    _set(b["id"], apply_end=now + timedelta(days=1))
    _set(skipped["id"], status="skipped")
    _set(d["id"], status="planned")

    ids = [t["id"] for t in client.get("/api/trials").json()]
    # 마감 빠른 순, 마감 모름은 뒤(같으면 id 역순), skipped는 빠짐
    assert ids == [b["id"], a["id"], d["id"], c["id"]]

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
    trial = _add(client)
    response = client.patch(
        f"/api/trials/{trial['id']}", json={"title": "새 제목", "options": "색상 블랙", "note": "메모", "status": "planned"}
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


# ---- 결과(차례로 신청에서 손으로 기록) ----

def test_manual_result(client):
    trial = _add(client)
    failed = client.post(f"/api/trials/{trial['id']}/result", json={"ok": False, "error": "본인 인증"}).json()
    assert (failed["status"], failed["last_error"]) == ("failed", "본인 인증")
    applied = client.post(f"/api/trials/{trial['id']}/result", json={"ok": True}).json()
    assert (applied["status"], applied["last_error"]) == ("applied", "")
    assert applied["applied_at"] is not None
    assert client.post("/api/trials/999999/result", json={"ok": True}).status_code == 404


# ---- 설정 ----

def test_settings_defaults_and_update(client):
    data = client.get("/api/trials/settings").json()
    assert data == {
        "apply_consent": False, "delivery_request": "문앞에 놔주세요",
        "rules": {
            "sizes": {"top": [], "bottom": [], "shoes": []}, "colors": [], "include_keywords": [],
            "exclude_keywords": [], "like_brands": [], "exclude_brands": [], "exclude_categories": [],
        },
    }
    # 지운 설정(자동 갱신·기본 옵션)을 보내도 무시하고 저장하지 않는다
    data = client.put("/api/trials/settings", json={"auto_refresh": True, "default_options": "M"}).json()
    assert "auto_refresh" not in data and "default_options" not in data


def test_removed_endpoints_are_gone(client):
    """2026-11-16 정리: Aside 지시문 복사(/apply)·결과 붙여넣기(/results)·자동 갱신(/refresh)은 없다."""
    for path in ("/api/trials/apply", "/api/trials/results", "/api/trials/refresh"):
        assert client.post(path, json={}).status_code in (404, 405)


def test_trials_api_is_locked(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "app_password", "pw")
    monkeypatch.setattr(get_settings(), "session_secret", "s" * 32)
    for method, path in (("get", "/api/trials"), ("get", "/api/trials/settings"), ("post", "/api/trials/clear")):
        assert getattr(client, method)(path).status_code == 401
