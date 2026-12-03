"""체험단 발표일·결과 확인·선정 이후(docs/tasks/trials-after.md). 대상 사이트·실제 Aside에 접근하지 않는다."""

import io
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, func, select

from app import models, users
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app
from app.trials import check_schedule, checks, dedupe
from app.trials.schemas import KST, parse_announce
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용: alice 프로필 있음, bob 없음)
from tests.test_trial_agent_bridge import aside_out, bridge, fake_aside, ClientApi

TOKEN = "t" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}
TABLES = (models.TrialCheck, models.TrialExecution, models.TrialAgentConnection, models.Trial, models.TrialPick,
          models.TrialSettings)


def _wipe():
    with SessionLocal() as session:
        for model in TABLES:
            session.execute(delete(model))
        session.commit()


@pytest.fixture(autouse=True)
def no_daily_pick(monkeypatch):
    """하루 한 번 자동 고르기는 test_trial_daily.py에서 본다. 여기서는 시계(09시 이후)에 따라 결과가 바뀌지 않게 끈다."""
    from app.trials import daily
    monkeypatch.setattr(daily, "ensure_daily_pick", lambda session: 0)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_token", TOKEN)
    init_db()
    _wipe()
    with TestClient(app) as client:
        yield client
    _wipe()


def _me() -> int:
    with SessionLocal() as session:
        return users.local_user(session).id


def online(client):
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200


def add_trial(event, status="applied", owner_id=None, **values):
    with SessionLocal() as session:
        trial = models.Trial(owner_id=owner_id if owner_id is not None else _me(), source="musinsa",
                             source_key=str(event), url=f"https://www.musinsa.com/preuser/events/{event}",
                             title=values.pop("title", f"상품 {event}"), status=status, **values)
        session.add(trial)
        session.commit()
        return trial.id


def trial_row(trial_id):
    with SessionLocal() as session:
        return session.get(models.Trial, trial_id)


def _jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), "plum").save(buffer, "JPEG")
    return buffer.getvalue()


def claim_check(client):
    response = client.post("/api/trials/agent/checks/claim", headers=AUTH)
    assert response.status_code == 200, response.text
    data = response.json()
    return data["check"], {"claim_token": data.get("claim_token", "")}, data


# ---------------------------------------------------------------- 발표일

def test_parse_announce_dates_and_year_inference():
    ref = datetime(2026, 11, 16, 3, tzinfo=timezone.utc)  # 한국 11/16
    noon = lambda y, m, d: datetime(y, m, d, 12, tzinfo=KST).astimezone(timezone.utc)  # noqa: E731
    assert parse_announce("2026-11-24", ref) == noon(2026, 11, 24)
    assert parse_announce("2027.01.05 발표", ref) == noon(2027, 1, 5)
    assert parse_announce("11-24", ref) == noon(2026, 11, 24)
    assert parse_announce("11/16", ref) == noon(2026, 11, 16)  # 오늘은 올해
    assert parse_announce("11월 10일", ref) == noon(2027, 11, 10)  # 지난 날짜는 다음 해
    assert parse_announce("01-05", ref) == noon(2027, 1, 5)
    assert parse_announce("02-29", ref) == noon(2028, 2, 29)
    for bad in ("", None, "모름", "13-40", "2026-02-30", 5):
        assert parse_announce(bad, ref) is None
    # 한국 날짜 기준: UTC로는 11/15 밤이지만 한국은 11/16
    late = datetime(2026, 11, 15, 20, tzinfo=timezone.utc)
    assert parse_announce("11-16", late) == noon(2026, 11, 16)


@pytest.mark.usefixtures("web_apply_on")
def test_report_and_pick_save_announce_date(client):
    online(client)
    trial_id = add_trial(1, status="new", options="M")
    body = {"ids": [trial_id], "request_id": uuid4().hex, "pilot_confirmed": True,
            "delay_min_seconds": 1, "delay_max_seconds": 1}
    assert client.post("/api/trials/executions", json=body).status_code == 201
    claimed = client.post("/api/trials/agent/claim", headers=AUTH).json()
    job_id, owner = claimed["execution"]["id"], {"claim_token": claimed["claim_token"]}
    assert client.post(f"/api/trials/agent/{job_id}/next", headers=AUTH, json=owner).json()["item"]
    report = client.post(f"/api/trials/agent/{job_id}/report", headers=AUTH, json={
        **owner, "trial_id": trial_id, "status": "applied", "evidence": "완료", "announce_at": "2030-01-05"})
    assert report.status_code == 200, report.text
    out = next(t for t in client.get("/api/trials").json() if t["id"] == trial_id)
    assert out["announce_at"] == "2030-01-05T03:00:00+00:00" and out["announce_days_left"] > 0

    # 고르기 결과: 새 후보는 발표일 저장, 이미 있는 것은 빈 값으로 덮지 않는다
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    pick = client.post("/api/trials/agent/picks/claim", headers=AUTH).json()
    candidates = [{"event_id": "1", "title": "상품 1", "announce_at": ""},
                  {"event_id": "2", "title": "니트 2", "announce_at": "2030-02-01"}]
    result = client.post(f"/api/trials/agent/picks/{pick['pick']['id']}/result", headers=AUTH,
                         json={"claim_token": pick["claim_token"], "candidates": candidates})
    assert result.status_code == 200, result.text
    with SessionLocal() as session:
        rows = {t.source_key: t for t in session.scalars(select(models.Trial))}
    assert rows["1"].announce_at is not None and rows["1"].announce_at.year == 2030 and rows["1"].announce_at.month == 1
    assert rows["2"].announce_at.month == 2


# ---------------------------------------------------------------- 결과 확인: 화면용

def test_create_check_rules(client):
    assert client.post("/api/trials/checks").status_code == 409  # 신청함이 비었다
    add_trial(1)
    assert client.post("/api/trials/checks").status_code == 503  # 연결기 꺼짐
    online(client)
    created = client.post("/api/trials/checks")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "queued" and body["trigger"] == "manual" and "claim_token" not in body
    assert {body["selected"], body["not_selected"], body["unmatched"]} == {0}
    assert client.post("/api/trials/checks").status_code == 409  # 계정마다 하나
    current = client.get("/api/trials/checks/current").json()
    assert current["check"]["id"] == body["id"] and current["has_aside_profile"] and current["connected"]
    cancelled = client.post(f"/api/trials/checks/{body['id']}/cancel").json()
    assert cancelled["status"] == "cancelled" and cancelled["finished_at"]
    assert client.post("/api/trials/checks").status_code == 201


def test_create_check_without_profile_and_other_owner(accounts, monkeypatch):  # noqa: F811
    a, b, (alice_id, bob_id) = accounts
    add_trial(5, owner_id=bob_id)
    response = b.post("/api/trials/checks")
    assert response.status_code == 409 and "Aside 프로필" in response.json()["detail"]
    assert b.get("/api/trials/checks/current").json()["has_aside_profile"] is False
    assert b.get("/api/trials/checks/current").json()["next_daily_at"] is None
    a.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2})
    add_trial(6, owner_id=alice_id)
    check = a.post("/api/trials/checks").json()
    assert b.post(f"/api/trials/checks/{check['id']}/cancel").status_code == 404
    # 연결기에는 그 주인의 신청함만 간다
    claimed = a.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    assert claimed["aside_profile"] == "profile-a" == claimed["check"]["aside_profile"]
    assert [t["source_key"] for t in claimed["check"]["trials"]] == ["6"]
    # bob의 체험단은 맞추지 않는다
    result = a.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH, json={
        "claim_token": claimed["claim_token"], "items": [{"event_id": "5", "result": "selected"}]})
    assert result.json()["check"]["unmatched"] == 1
    with SessionLocal() as session:
        assert session.scalars(select(models.Trial).where(models.Trial.owner_id == bob_id)).one().status == "applied"


def test_claim_without_profile_closes_check(client):
    add_trial(1)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    with SessionLocal() as session:
        users.local_user(session).aside_profile = None
        session.commit()
    try:
        check, _, _ = claim_check(client)
        assert check is None
        current = client.get("/api/trials/checks/current").json()["check"]
        assert current["id"] == check_id and current["status"] == "failed" and "Aside 프로필" in current["message"]
    finally:
        with SessionLocal() as session:
            users.local_user(session).aside_profile = "test-profile"
            session.commit()


# ---------------------------------------------------------------- 결과 확인: 연결기 순서

@pytest.mark.usefixtures("web_apply_on")
def test_claim_order_apply_and_pick_first_then_check(client):
    add_trial(1)
    new_id = add_trial(2, status="new", options="M")
    online(client)
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    check_id = client.post("/api/trials/checks").json()["id"]
    assert claim_check(client)[0] is None  # 고르기 작업이 기다린다
    pick = client.post("/api/trials/agent/picks/claim", headers=AUTH).json()
    assert claim_check(client)[0] is None  # 고르기 실행 중
    client.post(f"/api/trials/agent/picks/{pick['pick']['id']}/fail", headers=AUTH,
                json={"claim_token": pick["claim_token"], "detail": "x"})
    body = {"ids": [new_id], "request_id": uuid4().hex, "pilot_confirmed": True,
            "delay_min_seconds": 1, "delay_max_seconds": 1}
    assert client.post("/api/trials/executions", json=body).status_code == 201
    assert claim_check(client)[0] is None  # 신청 작업이 기다린다
    claimed = client.post("/api/trials/agent/claim", headers=AUTH).json()
    client.post(f"/api/trials/agent/{claimed['execution']['id']}/preflight-failed", headers=AUTH,
                json={"claim_token": claimed["claim_token"], "detail": "x"})
    check, owner, _ = claim_check(client)
    assert check["id"] == check_id
    # 확인 작업이 Aside를 쓰는 동안 다른 작업은 받지 않는다
    assert client.post("/api/trials/picks", json={"prompt": "셔츠"}).status_code == 201
    assert client.post("/api/trials/agent/picks/claim", headers=AUTH).json()["pick"] is None
    assert client.post(f"/api/trials/agent/checks/{check_id}/check", headers=AUTH, json=owner).json()["cancelled"] is False


# ---------------------------------------------------------------- 결과 반영

def test_result_matching_and_user_status_kept(client):
    me = _me()
    by_id = add_trial(1)
    by_event = add_trial(2)
    by_title = add_trial(3, title="  린넨 셔츠  ".strip())
    user_changed = add_trial(4, status="received")
    pending = add_trial(5)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    check, owner, _ = claim_check(client)
    assert {t["id"] for t in check["trials"]} == {by_id, by_event, by_title, pending}
    items = [
        {"trial_id": by_id, "event_id": "999", "result": "selected", "note": "당첨되었습니다"},
        {"event_id": "2", "title": "다른 이름", "result": "not_selected"},
        {"title": "린넨   셔츠", "result": "selected"},
        {"event_id": "4", "result": "not_selected", "note": "미당첨"},
        {"event_id": "5", "result": "pending"},
        {"title": "모르는 상품", "result": "unknown"},  # 결과를 모르는 앱 밖 줄은 가져오지 않음
        {"event_id": "6", "result": "maybe"},
        "줄 아님",
    ]
    response = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                           json={**owner, "items": items, "message": "1쪽만 읽음", "session_id": "s-1"})
    assert response.status_code == 200, response.text
    out = response.json()["check"]
    assert out["status"] == "done" and out["found"] == 6 and out["updated"] == 3
    assert (out["selected"], out["not_selected"], out["unmatched"]) == (2, 1, 1)
    assert "당첨 2" in out["message"] and "못 맞춘 줄 1" in out["message"] and "Aside 메모: 1쪽만 읽음" in out["message"]
    assert trial_row(by_id).status == "selected" and trial_row(by_id).result_note == "당첨되었습니다"
    assert trial_row(by_event).status == "not_selected" and trial_row(by_event).result_note == "미당첨"
    assert trial_row(by_title).status == "selected"
    kept = trial_row(user_changed)
    assert kept.status == "received" and kept.result_note == "미당첨" and kept.result_checked_at is not None
    assert trial_row(pending).status == "applied" and trial_row(pending).result_note == "발표 전"
    assert trial_row(pending).result_checked_at is not None
    listed = {t["id"]: t for t in client.get("/api/trials").json()}
    assert listed[by_id]["result_checked_at"] and listed[by_id]["result_note"] == "당첨되었습니다"
    # 다시 보낸 결과는 그대로 받아 주고 다시 반영하지 않는다
    again = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json={**owner, "items": items})
    assert again.json()["accepted"] is True and again.json()["check"]["updated"] == 3
    assert me


def test_cancelled_check_result_is_not_applied_and_fail(client):
    trial_id = add_trial(1)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    check, owner, _ = claim_check(client)
    client.post(f"/api/trials/checks/{check_id}/cancel")
    response = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                           json={**owner, "items": [{"trial_id": trial_id, "result": "selected"}]})
    assert response.json()["accepted"] is False and trial_row(trial_id).status == "applied"
    assert client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                       json={"claim_token": "x" * 64, "items": []}).status_code == 409
    second = client.post("/api/trials/checks").json()["id"]
    _, owner2, _ = claim_check(client)
    failed = client.post(f"/api/trials/agent/checks/{second}/fail", headers=AUTH,
                         json={**owner2, "message": "로그인 화면"}).json()["check"]
    assert failed["status"] == "failed" and "로그인 화면" in failed["message"]


def test_stale_running_check_expires(client):
    add_trial(1)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    claim_check(client)
    with SessionLocal() as session:
        session.get(models.TrialCheck, check_id).started_at = datetime.now(timezone.utc) - timedelta(hours=1)
        session.commit()
    current = client.get("/api/trials/checks/current").json()["check"]
    assert current["status"] == "failed"


# ---------------------------------------------------------------- 하루 한 번

def _daily_count():
    with SessionLocal() as session:
        return len(session.scalars(select(models.TrialCheck).where(models.TrialCheck.trigger == "daily")).all())


def test_daily_check_conditions(client):
    online(client)
    assert claim_check(client)[0] is None and _daily_count() == 0  # 신청함이 비었다
    future = datetime.now(timezone.utc) + timedelta(days=3)
    add_trial(1, announce_at=future)
    assert claim_check(client)[0] is None and _daily_count() == 0  # 발표일이 전부 미래
    nxt = client.get("/api/trials/checks/current").json()["next_daily_at"]
    # 가장 이른 발표일(한국 날짜) 0시부터: 발표 당일도 대상이다
    kst = timezone(timedelta(hours=9))
    assert nxt and datetime.fromisoformat(nxt) == datetime.combine(future.astimezone(kst).date(), datetime.min.time(), tzinfo=kst)
    # 자동 확인 끔
    assert client.put("/api/trials/settings", json={"auto_check": False}).json()["auto_check"] is False
    add_trial(2)  # 발표일 모름
    assert claim_check(client)[0] is None and _daily_count() == 0
    assert client.get("/api/trials/checks/current").json()["next_daily_at"] is None
    client.put("/api/trials/settings", json={"auto_check": True})
    check, owner, _ = claim_check(client)
    assert check is not None and check["trigger"] == "daily" and _daily_count() == 1
    client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH, json={**owner, "items": []})
    assert claim_check(client)[0] is None and _daily_count() == 1  # 24시간 안에는 다시 만들지 않는다
    nxt = datetime.fromisoformat(client.get("/api/trials/checks/current").json()["next_daily_at"])
    assert timedelta(hours=23) < nxt - datetime.now(timezone.utc) <= timedelta(hours=24)
    with SessionLocal() as session:
        for row in session.scalars(select(models.TrialCheck)):
            row.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
        session.commit()
    assert claim_check(client)[0] is not None and _daily_count() == 2


def test_daily_check_skips_users_without_profile(accounts):  # noqa: F811
    a, b, (alice_id, bob_id) = accounts
    with SessionLocal() as session:
        session.execute(delete(models.TrialCheck))
        session.commit()
    add_trial(1, owner_id=bob_id)
    a.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2})
    assert a.post("/api/trials/agent/checks/claim", headers=AUTH).json()["check"] is None
    with SessionLocal() as session:
        assert session.scalars(select(models.TrialCheck).where(models.TrialCheck.owner_id == bob_id)).first() is None


# ---------------------------------------------------------------- 선정 이후

def test_received_at_and_review_due(client):
    trial_id = add_trial(1, status="selected")
    out = client.patch(f"/api/trials/{trial_id}", json={"status": "received"}).json()
    assert out["received_at"] and out["review_days_left"] == 10
    today = datetime.now(timezone.utc).astimezone(KST).date()
    assert out["review_due"] == (today + timedelta(days=10)).isoformat()
    first = out["received_at"]
    assert client.patch(f"/api/trials/{trial_id}", json={"status": "selected"}).json()["received_at"] == first
    assert client.patch(f"/api/trials/{trial_id}", json={"status": "received"}).json()["received_at"] == first
    day = (today - timedelta(days=12)).isoformat()
    out = client.patch(f"/api/trials/{trial_id}", json={"received_at": day}).json()
    assert out["received_at"].startswith(day) and out["review_days_left"] == -2
    assert out["review_due"] == (today - timedelta(days=2)).isoformat()
    assert client.patch(f"/api/trials/{trial_id}", json={"received_at": "11월 3일"}).status_code == 422
    assert client.patch(f"/api/trials/{trial_id}", json={"received_at": None}).json()["review_due"] is None
    assert client.get(f"/api/trials/{trial_id}").json()["id"] == trial_id
    assert client.get("/api/trials/999999").status_code == 404


def test_post_with_trial_link_and_published_marks_posted(client):
    trial_id = add_trial(1, status="received")
    with SessionLocal() as session:
        other = models.User(username=f"other{uuid4().hex[:6]}", display_name="남", password_hash="")
        session.add(other)
        session.commit()
        other_id = other.id
    others = add_trial(2, owner_id=other_id)
    files = [("photos", ("a.jpg", _jpeg(), "image/jpeg"))]
    assert client.post("/api/posts", files=files, data={"trial_id": str(others)}).status_code == 404
    assert client.post("/api/posts", files=files, data={"trial_id": "abc"}).status_code == 422
    created = client.post("/api/posts", files=files, data={"place": "가게", "trial_id": str(trial_id)})
    assert created.status_code == 201, created.text
    post_id = created.json()["id"]
    out = client.get(f"/api/trials/{trial_id}").json()
    assert out["post_id"] == post_id and out["post"]["id"] == post_id and out["post"]["status"] == "queued"
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.status, post.title = models.APPROVED, "글 제목"
        session.commit()
    assert client.post(f"/api/posts/{post_id}/published").status_code == 200
    out = client.get(f"/api/trials/{trial_id}").json()
    assert out["status"] == "posted" and out["post"] == {"id": post_id, "title": "글 제목", "status": "published"}
    # PATCH로 떼고 붙이기(내 글만)
    assert client.patch(f"/api/trials/{trial_id}", json={"post_id": None}).json()["post"] is None
    assert client.patch(f"/api/trials/{trial_id}", json={"post_id": 999999}).status_code == 404
    assert client.patch(f"/api/trials/{trial_id}", json={"post_id": post_id}).json()["post"]["id"] == post_id
    # 글을 지우면 연결도 비운다
    with SessionLocal() as session:
        session.get(models.Post, post_id).status = models.DRAFT
        session.commit()
    assert client.delete(f"/api/posts/{post_id}").status_code == 204
    assert client.get(f"/api/trials/{trial_id}").json()["post_id"] is None
    with SessionLocal() as session:
        session.execute(delete(models.Trial).where(models.Trial.owner_id == other_id))
        session.execute(delete(models.User).where(models.User.id == other_id))
        session.commit()


# ---------------------------------------------------------------- 연결기(가짜 aside)

def test_bridge_check_job_reads_only_and_reports(client, monkeypatch):
    trial_id = add_trial(7, title="린넨 셔츠")
    online(client)
    client.post("/api/trials/checks")
    api = ClientApi(client)
    answer = {"status": "ok", "items": [{"trial_id": trial_id, "event_id": "7", "title": "린넨 셔츠",
                                         "result": "selected", "note": "당첨 010-1234-5678"}], "note": "1쪽"}
    calls = fake_aside(monkeypatch, [aside_out(answer, session="c-1")])
    assert bridge.serve_check(api, "aside.exe") is True
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("--profile") + 1] == "test-profile" and argv[argv.index("--timeout") + 1] == "25m"
    prompt = argv[-1]
    assert "읽기만" in prompt and "어떤 버튼도 누르지 마세요" in prompt and "[데이터 시작]" in prompt
    assert "응모 내역 주소: https://www.musinsa.com/preuser/history" in prompt  # 주소 상수가 비어 있을 때
    assert trial_row(trial_id).status == "selected"
    assert "010-1234-5678" not in trial_row(trial_id).result_note
    current = client.get("/api/trials/checks/current").json()["check"]
    assert current["status"] == "done" and current["aside_session"] == "c-1"
    assert bridge.serve_check(api, "aside.exe") is False  # 남은 작업 없음


def test_bridge_check_job_blocked_and_url_constant(client, monkeypatch):
    add_trial(7)
    online(client)
    client.post("/api/trials/checks")
    calls = fake_aside(monkeypatch, [aside_out({"status": "blocked", "items": [], "note": "로그인 화면"})])
    monkeypatch.setattr(bridge.trial_prompts, "MUSINSA_APPLIED_URL", "https://www.musinsa.com/mypage/preuser")
    assert bridge.serve_check(ClientApi(client), "aside.exe") is True
    assert "응모 내역 주소: https://www.musinsa.com/mypage/preuser" in calls[0][-1]
    current = client.get("/api/trials/checks/current").json()["check"]
    assert current["status"] == "failed" and "로그인 화면" in current["message"]


def test_bridge_check_without_profile_does_not_run(client, monkeypatch):
    add_trial(7)
    online(client)
    client.post("/api/trials/checks")
    real = ClientApi(client)

    class NoProfileApi(ClientApi):
        def post(self, path, data=None):
            result = real.post(path, data)
            if path == "checks/claim" and isinstance(result, dict):
                result.pop("aside_profile", None)
            return result
    calls = fake_aside(monkeypatch, [])
    assert bridge.serve_check(NoProfileApi(client), "aside.exe") is True
    assert calls == []
    assert client.get("/api/trials/checks/current").json()["check"]["status"] == "failed"


def test_bridge_sends_announce_from_apply_and_pick():
    run = {"ok": True, "session": "", "error": "", "answer": '{"status":"applied","evidence":"완료","announce_at":"11-24"}'}
    assert bridge.announce_from_answer(run) == "11-24"
    assert bridge.announce_from_answer({**run, "ok": False}) is None
    assert "announce_at" in bridge.item_prompt({"title": "t", "url": "https://www.musinsa.com/preuser/events/1"}, {})
    assert bridge.pick_candidate({"event_id": "1", "announce_at": "2026-11-24"})["announce_at"] == "2026-11-24"
    assert "announce_at" in bridge.pick_prompt({"prompt": "니트"})
    assert checks.MAX_TRIALS == 200


def test_check_result_fills_missing_announce_date_only(client):
    empty = add_trial(11)
    known = add_trial(12)
    with SessionLocal() as session:
        row = session.get(models.Trial, known)
        row.announce_at = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
        session.commit()
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    _, owner, _ = claim_check(client)
    items = [{"trial_id": empty, "result": "pending", "announce_at": "2026-11-24"},
             {"trial_id": known, "result": "pending", "announce_at": "2026-11-25"}]
    assert client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                       json={**owner, "items": items}).status_code == 200
    assert trial_row(empty).announce_at.strftime("%Y-%m-%d") == "2026-11-24"
    assert trial_row(known).announce_at.strftime("%Y-%m-%d") == "2026-12-01"


def test_check_prompt_uses_history_list_and_keeps_announce():
    prompt = bridge.check_prompt({"trials": [{"id": 1, "title": "상품"}]})
    assert "https://www.musinsa.com/preuser/history" in prompt and "상세는 열지 말고" in prompt
    assert bridge.check_item({"result": "pending", "announce_at": "2026-11-24"})["announce_at"] == "2026-11-24"


def test_trial_post_draft_gets_notice_once(client):
    from app import worker

    while worker.process_one():  # 남은 대기 작업 비우기
        pass
    trial_id = add_trial(21, status="received")
    files = [("photos", ("a.jpg", _jpeg(), "image/jpeg"))]
    linked = client.post("/api/posts", files=files, data={"place": "가게", "trial_id": str(trial_id)}).json()["id"]
    plain = client.post("/api/posts", files=files, data={"place": "가게"}).json()["id"]
    while worker.process_one():
        pass
    with SessionLocal() as session:
        body = session.get(models.Post, linked).body
        assert body.count(worker.TRIAL_NOTICE_KEY) == 1 and "무신사 체험단" in body
        assert worker.TRIAL_NOTICE_KEY not in session.get(models.Post, plain).body
    # 다시 쓰기에서도 한 번만
    with SessionLocal() as session:
        session.get(models.Post, linked).status = models.QUEUED
        session.commit()
    while worker.process_one():
        pass
    with SessionLocal() as session:
        assert session.get(models.Post, linked).body.count(worker.TRIAL_NOTICE_KEY) == 1


def test_check_imports_history_rows_and_compares_counts(client):
    mine = add_trial(31)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    _, owner, _ = claim_check(client)
    items = [
        {"trial_id": mine, "result": "pending", "tab": "신청"},
        {"history_id": "900001", "title": "예전 셔츠", "option": "XL", "applied_date": "2026-10-01",
         "result": "not_selected", "tab": "종료", "announce_at": "2026-10-10"},
        {"history_id": "900002", "title": "예전 신발", "applied_date": "2026-11-10", "result": "pending", "tab": "신청"},
        {"history_id": "900003", "title": "모르는 줄", "result": "unknown"},
    ]
    body = {**owner, "items": items, "tab_counts": {"전체": 3, "신청": 2, "당첨": 0, "종료": 1}}
    out = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json=body).json()["check"]
    assert "앱에 없던 2개 가져옴" in out["message"] and out["unmatched"] == 1
    assert "무신사/앱 개수: 전체 3/3 · 신청 2/2 · 당첨 0/0 · 종료 1/1 (일치)" in out["message"]
    with SessionLocal() as session:
        rows = {t.source_key: t for t in session.scalars(select(models.Trial).where(
            models.Trial.source_key.like("history-9%"))).all()}
        assert rows["history-900001"].status == "not_selected" and rows["history-900001"].options == "XL"
        assert rows["history-900001"].applied_at.strftime("%Y-%m-%d") == "2026-10-01"
        assert rows["history-900002"].status == "applied" and "history-900003" not in rows
    # 다음 확인 때는 가져온 줄과 맞춰 다시 만들지 않는다
    check_id = client.post("/api/trials/checks").json()["id"]
    _, owner, _ = claim_check(client)
    again = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                        json={**owner, "items": items[1:3]}).json()["check"]
    assert "가져옴" not in again["message"] and again["unmatched"] == 0


def test_check_title_match_uses_applied_day(client):
    """T8: 같은 상품명이 다시 열린 체험단. 신청일이 다른 응모 줄을 예전 회차 카드에 붙이지 않고, 앱에 없는 회차는 가져온다."""
    kst = timezone(timedelta(hours=9))
    old = add_trial(41, status="not_selected", title="리버시블 패딩", applied_at=datetime(2026, 10, 1, 12, tzinfo=kst))
    new = add_trial(42, title="리버시블 패딩", applied_at=datetime(2026, 11, 10, 12, tzinfo=kst))
    online(client)
    check_id = client.post("/api/trials/checks", json={"mode": "full"}).json()["id"]
    _, owner, _ = claim_check(client)
    items = [
        {"title": "리버시블 패딩", "applied_date": "2026-11-10", "result": "selected", "tab": "당첨"},
        {"title": "리버시블 패딩", "applied_date": "2026-11-15", "result": "pending", "tab": "신청"},  # 앱 밖의 셋째 회차
        {"title": "리버시블 패딩", "applied_date": "2026-10-01", "result": "not_selected", "tab": "종료"},
    ]
    out = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                      json={**owner, "items": items}).json()["check"]
    assert "앱에 없던 1개 가져옴" in out["message"] and out["unmatched"] == 0
    assert trial_row(new).status == "selected"
    assert trial_row(old).status == "not_selected" and trial_row(old).result_checked_at is not None
    with SessionLocal() as session:
        third = session.scalars(select(models.Trial).where(models.Trial.title == "리버시블 패딩",
                                                           models.Trial.id.not_in([old, new]))).one()
        assert third.status == "applied" and third.applied_at.strftime("%Y-%m-%d") == "2026-11-15"


def test_check_title_match_without_day_prefers_open_trial(client):
    old = add_trial(43, status="not_selected", title="울 비니")
    new = add_trial(44, title="울 비니")
    online(client)
    check_id = client.post("/api/trials/checks", json={"mode": "full"}).json()["id"]
    _, owner, _ = claim_check(client)
    client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                json={**owner, "items": [{"title": "울 비니", "result": "selected", "tab": "당첨"}]})
    assert trial_row(new).status == "selected" and trial_row(old).result_checked_at is None


def test_check_item_keeps_history_fields():
    item = bridge.check_item({"result": "pending", "history_id": "215367744", "option": "XL", "applied_date": "2026-11-16",
                              "tab": "신청", "title": "상품"})
    assert item["history_id"] == "215367744" and item["option"] == "XL" and item["applied_date"] == "2026-11-16"
    assert "history_id" not in bridge.check_item({"result": "pending", "history_id": "../x"})


# ---------------------------------------------------------------- 증분 확인(발표 지난 것만)

def test_incremental_targets_only_announced_or_unknown_and_known_list(client):
    online(client)
    now_ = datetime.now(timezone.utc)
    past = add_trial(1, announce_at=now_ - timedelta(days=2))
    today = add_trial(2, announce_at=now_)
    unknown = add_trial(3)
    add_trial(4, announce_at=now_ + timedelta(days=5))  # 발표 전: 빼기
    add_trial("history-215367744", status="not_selected", title="지난 미선정")  # 이미 반영: known으로
    add_trial(6, status="selected", applied_at=now_ - timedelta(days=9))
    created = client.post("/api/trials/checks")
    assert created.status_code == 201, created.text
    check, owner, _ = claim_check(client)
    assert check["mode"] == "incremental"
    assert {t["id"] for t in check["trials"]} == {past, today, unknown}
    known = {k["title"]: k for k in check["known"]}
    assert known["지난 미선정"]["history_id"] == "215367744" and "상품 6" in known
    assert known["상품 6"]["applied_date"]
    # 대상 3개 중 하나는 당첨, 하나는 미당첨, 하나는 그대로(아직 발표 전으로 셈)
    items = [{"trial_id": past, "title": "상품 1", "result": "selected"},
             {"trial_id": today, "title": "상품 2", "result": "not_selected"}]
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                       json={**owner, "items": items, "tab_counts": {"전체": 6, "신청": 4, "당첨": 2, "종료": 1}}).json()["check"]
    assert done["result"]["mode"] == "incremental" and done["result"]["targets"] == 3
    assert done["message"].startswith("발표 완료 3개 확인 · 당첨 1 · 미당첨 1 · 발표 대기 1")
    assert "무신사/앱 개수" in done["message"]


def test_incremental_with_no_targets_does_not_run(client):
    online(client)
    soon = datetime(2099, 11, 24, 3, tzinfo=timezone.utc)
    add_trial(1, announce_at=soon)
    add_trial(2, announce_at=soon + timedelta(days=3))
    response = client.post("/api/trials/checks")
    assert response.status_code == 409 and "발표 완료된 신청이 없어요(가장 빠른 발표 11/24)" in response.json()["detail"]
    assert claim_check(client)[0] is None and _daily_count() == 0  # 자동 확인도 만들지 않는다
    # 전체 다시 맞추기는 대상과 상관없이 세 탭을 끝까지(신청함 전부를 넘김)
    full = client.post("/api/trials/checks", json={"mode": "full"})
    assert full.status_code == 201, full.text
    check, owner, _ = claim_check(client)
    assert check["mode"] == "full" and len(check["trials"]) == 2 and check["known"] == []
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                       json={**owner, "items": [], "tab_counts": {"전체": 0}}).json()  # 줄도 탭 숫자도 없으면 실패(2026-12-02)
    assert done["check"]["message"].startswith("응모 내역 0줄 확인")
    assert client.post("/api/trials/checks", json={"mode": "weird"}).status_code == 422


def test_check_prompt_incremental_skips_applied_tab_and_stops_on_known():
    check = {"id": 1, "mode": "incremental", "trials": [{"id": 3, "source_key": "50113", "title": "니트",
                                                            "applied_at": "2026-11-16T00:00:00+00:00"}],
             "known": [{"history_id": "215367744", "title": "지난 미선정", "applied_date": "2026-11-10"}]}
    text = bridge.check_prompt(check)
    for required in ('"신청" 탭은 열지도 읽지도 마세요', '"당첨" 탭', '"종료" 탭', "연달아 3장", "이미 반영된 것", "215367744",
                     "tab_counts"):
        assert required in text, required
    full = bridge.check_prompt({**check, "mode": "full"})
    assert "맨 아래까지 스크롤해 모든 카드" in full and "연달아 3장" not in full and '"신청" 탭 → "당첨" 탭 → "종료" 탭' in full
    old = bridge.check_prompt({k: v for k, v in check.items() if k != "mode"})
    assert "맨 아래까지 스크롤해 모든 카드" in old  # 예전 서버(mode 없음)는 예전 방식


def test_check_prompt_incremental_keeps_reading_until_targets_found():
    """재현(2026-11-19 check-7): 종료 탭 위쪽에 이미 반영된 카드 3장이 연달아 있고 대상(#1612·#1611)은 그 아래.
    지시문은 '연달아 3장'을 대상을 다 찾은 뒤에만 쓰게 하고, 대상의 발표일을 넘겨 무엇을 찾아야 하는지 알게 한다."""
    check = {"id": 7, "mode": "incremental",
             "trials": [{"id": 1612, "source_key": "history-1", "title": "울 코트", "applied_at": "2026-11-10T03:00:00+00:00",
                         "announce_at": "2026-11-18T03:00:00+00:00"},
                        {"id": 1611, "source_key": "history-2", "title": "니트 베스트", "applied_at": "2026-11-10T03:00:00+00:00",
                         "announce_at": "2026-11-18T03:00:00+00:00"},
                        {"id": 1700, "source_key": "", "title": "발표일 모름", "applied_at": None, "announce_at": None}],
             "known": [{"history_id": str(h), "title": f"반영됨 {h}", "applied_date": "2026-11-09"} for h in (1, 2, 3)]}
    text = bridge.check_prompt(check)
    block = text.split("[데이터 시작]")[1].split("[데이터 끝]")[0]
    assert "[확인할 신청(발표일이 지났거나 모름)] 3개 · 한 줄에 하나: trial_id | 신청일 | 발표일 | 상품명" in block
    rows = {line.split(" | ")[0]: line.split(" | ") for line in block.splitlines() if " | " in line and line[0].isdigit()}
    assert rows["1612"][2] == "2026-11-18" and rows["1700"][2] == ""
    for required in ("발표일이 아니라 신청일 최신순", "가장 이른 신청일보다 더 오래된", "모두 찾을 때까지", "멈추지 마세요", "모두 찾은 뒤에는", "연달아 3장",
                     f"최대 {bridge.trial_prompts.CHECK_MAX_ENDED}장", "목록 끝"):
        assert required in text, required
    # 예전 문구(대상과 상관없이 '연달아 3장이면 멈춤')는 없어야 한다
    assert "연달아 3장 만나면 그 탭은 거기서 멈추세요" not in text
    assert text.index("모두 찾을 때까지") < text.index("연달아 3장")


def test_incremental_result_reports_targets_not_found_below_known_cards(client):
    """재현(2026-11-19 check-7): Aside가 이미 반영된 카드 3장에서 멈춰 대상 일부를 읽지 못한 결과.
    읽은 대상만 반영하고, 못 읽은 대상은 신청함에 그대로 두며 '못 찾음 N개(#…)'로 남긴다. 다음 확인 대상에도 다시 들어간다."""
    online(client)
    now_ = datetime.now(timezone.utc)
    read = [add_trial(10 + i, announce_at=now_ - timedelta(days=1)) for i in range(3)]
    below = [add_trial(20 + i, announce_at=now_ - timedelta(days=1)) for i in range(2)]  # 이미 반영된 카드들 아래에 있던 것
    unknown = add_trial(30)
    for h in (1, 2, 3):
        add_trial(f"history-{h}", status="not_selected", title=f"반영됨 {h}")
    assert client.post("/api/trials/checks").status_code == 201
    check, owner, _ = claim_check(client)
    assert {t["id"] for t in check["trials"]} == {*read, *below, unknown}
    items = [{"trial_id": t, "title": f"상품 {t}", "result": "not_selected", "tab": "종료"} for t in read]
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH, json={
        **owner, "items": items, "tab_counts": {"전체": 9, "신청": 1, "당첨": 0, "종료": 8},
        "message": "종료 탭 10장 읽음"}).json()["check"]
    missing = sorted(below, reverse=True)
    assert done["result"]["missing_ids"] == missing and done["result"]["still_pending"] == 1
    assert f"미당첨 3 · 발표 대기 1 · 못 찾음 2개(#{missing[0]}, #{missing[1]}, 다음 확인에서 다시 찾아요)" in done["message"]
    assert "(다름)" in done["message"]  # 신청 1/3 · 종료 8/6
    assert all(trial_row(t).status == "applied" for t in below)
    # 다음 확인에서 다시 찾는다
    assert client.post("/api/trials/checks").status_code == 201
    again, _, _ = claim_check(client)
    assert set(below) <= {t["id"] for t in again["trials"]}


# ---------------------------------------------------------------- T-full · 개수 다름 메일(2026-11-19)

def test_full_passes_known_cards_and_loose_title_match_avoids_duplicates(client):
    """T-full 재현(seul 26개 중복): 앱으로 신청해 이미 미당첨인 카드를 full 결과 확인이 못 맞추고 history 키로 다시 만들었다.
    이제 full에도 결과 난 카드(trial_id 포함)를 넘기고, 서버는 신청일이 같고 괄호 문구만 다른 제목도 맞춘다."""
    online(client)
    applied = datetime(2026, 11, 16, 3, tzinfo=timezone.utc)  # 한국 11/16 정오
    old = add_trial(77, status="not_selected", title="[단독] 울 니트 (블랙)", applied_at=applied, options="M")
    open_ = add_trial(78, title="코튼 셔츠", applied_at=applied)
    assert client.post("/api/trials/checks", json={"mode": "full"}).status_code == 201
    check, owner, _ = claim_check(client)
    known = {k["trial_id"]: k for k in check["known"]}
    assert old in known and known[old]["option"] == "M" and known[old]["applied_date"] == "2026-11-16"
    text = bridge.check_prompt(check)
    assert "앱이 결과를 아는 카드" in text and f"\n{old} | " in text
    items = [{"title": "울 니트", "applied_date": "2026-11-16", "result": "not_selected", "tab": "종료",
              "history_id": "215360001"},  # trial_id 없이, 괄호 문구가 빠진 제목
             {"trial_id": open_, "title": "코튼 셔츠", "result": "pending", "tab": "신청"}]
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                       json={**owner, "items": items}).json()["check"]
    assert "가져옴" not in done["message"] and done["unmatched"] == 0
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.Trial).where(
            models.Trial.source_key.like("history-%"))) == 0


def test_loose_title_match_is_ambiguous_without_option(client):
    """같은 날 느슨한 제목이 같은 카드가 둘이면 옵션이 같은 하나에만 붙이고, 그래도 애매하면 맞추지 않는다."""
    online(client)
    applied = datetime(2026, 11, 16, 3, tzinfo=timezone.utc)
    a = add_trial(81, status="not_selected", title="[A] 비니", applied_at=applied, options="BLACK")
    add_trial(82, status="not_selected", title="[B] 비니", applied_at=applied, options="GRAY")
    add_trial(83, title="다른 상품")  # full은 신청함이 있어야 만든다
    assert client.post("/api/trials/checks", json={"mode": "full"}).status_code == 201
    check, owner, _ = claim_check(client)
    items = [{"title": "비니", "option": "black", "applied_date": "2026-11-16", "result": "not_selected", "tab": "종료"},
             {"title": "비니", "applied_date": "2026-11-16", "result": "selected", "tab": "당첨"}]
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                       json={**owner, "items": items}).json()["check"]
    assert trial_row(a).result_checked_at is not None
    assert "앱에 없던 1개 가져옴" in done["message"]  # 옵션 없는 둘째 줄은 애매해 붙이지 않음


def test_count_mismatch_mails_once_per_day_per_difference(client, reset_logins, monkeypatch):
    sent = reset_logins
    online(client)
    t = add_trial(91, announce_at=datetime.now(timezone.utc) - timedelta(days=1))

    def run(counts):
        assert client.post("/api/trials/checks").status_code == 201
        check, owner, _ = claim_check(client)
        return client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                           json={**owner, "items": [], "tab_counts": counts}).json()["check"]

    mails = lambda: [m for m in sent if m[0].startswith("체험단 결과 확인 · 무신사와 앱의 개수가 달라요")]
    first = run({"전체": 3, "신청": 2, "당첨": 0, "종료": 1})
    assert len(mails()) == 1 and first["result"]["mismatch_mailed"]
    body = mails()[0][1]
    assert "(다름)" in body and f"#{t}" in body and "[전체 다시 맞추기]" in body
    run({"전체": 3, "신청": 2, "당첨": 0, "종료": 1})  # 같은 날 같은 차이: 안 보냄
    assert len(mails()) == 1
    run({"전체": 4, "신청": 2, "당첨": 0, "종료": 2})  # 차이가 바뀜: 한 번 더
    assert len(mails()) == 2
    run({"전체": 1, "신청": 1, "당첨": 0, "종료": 0})  # 같으면 안 보냄
    assert len(mails()) == 2



def test_check_guide_follows_screen_survey():
    """2026-11-19 화면 조사: 탭 주소, 모든 탭 신청일 최신순, 종료 카드 '미 당첨'·발표일 없음, 응모 내역에 체험단 번호 없음."""
    text = bridge.check_prompt({"id": 1, "mode": "full", "trials": []})
    for required in ("?tab=request", "?tab=win", "?tab=end", "모든 탭이 신청일 최신순", "\"미 당첨\"", "종료 카드에는 발표일이 없습니다",
                     "체험단 번호(/preuser/events/<번호>)는 없습니다"):
        assert required in text, required


def test_parse_announce_two_digit_year():
    assert parse_announce("당첨자 발표 26.11.27 (금) 예정  (발표 후 영업일 4일 내 알림 발송)").strftime("%Y-%m-%d") == "2026-11-27"
    assert parse_announce("26.11.25 (수)").strftime("%Y-%m-%d") == "2026-11-25"
    assert parse_announce("26.13.40") is None


# ---------------------------------------------------------------- 빈 계정 처음 가져오기(2026-11-19 서버 이전)

def test_empty_account_full_imports_history_without_duplicates(client):
    """서버 이전으로 체험단 기록이 0건인 계정: incremental은 그대로 409, full은 시작해 세 탭을 모두 가져온다.
    신청 탭 카드는 발표일까지 들어가 다음 날부터 자동 확인 대상이 되고, 다시 full을 돌려도 중복이 생기지 않는다.
    가져온 신청 중 카드의 상품명은 다음 고르기의 T-history 거르기에 잡힌다."""
    from app.trials import picks
    from app.trials.schemas import loose_title
    online(client)
    assert client.get("/api/trials/checks/current").json()["trial_count"] == 0
    incremental = client.post("/api/trials/checks")
    assert incremental.status_code == 409 and "신청완료 탭" in incremental.json()["detail"]
    items = [{"title": "[브랜드] 울 니트", "option": "M", "applied_date": "2026-11-18", "announce_at": "2026-11-27",
              "history_id": "216640791", "result": "pending", "tab": "신청"},
             {"title": "코튼 셔츠", "option": "L", "applied_date": "2026-11-18", "announce_at": "2026-11-27",
              "history_id": "216640792", "result": "pending", "tab": "신청"},
             {"title": "비니", "option": "FREE", "applied_date": "2026-11-10",
              "history_id": "216600001", "result": "not_selected", "tab": "종료"}]
    counts = {"전체": 3, "신청": 2, "당첨": 0, "종료": 1}

    def run_full(empty):
        full = client.post("/api/trials/checks", json={"mode": "full"})
        assert full.status_code == 201, full.text
        check, owner, _ = claim_check(client)
        assert check["mode"] == "full" and (check["trials"] == []) == empty
        assert "앱의 신청 목록\"이 비어 있어도" in bridge.check_prompt(check)
        return client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                           json={**owner, "items": items, "tab_counts": counts}).json()["check"]

    first = run_full(True)
    assert "앱에 없던 3개 가져옴" in first["message"] and "(일치)" in first["message"]
    assert first["result"]["app_counts"] == counts
    with SessionLocal() as session:
        rows = {t.title: t for t in session.scalars(select(models.Trial))}
        assert rows["[브랜드] 울 니트"].status == "applied" and rows["비니"].status == "not_selected"
        announce = rows["[브랜드] 울 니트"].announce_at
        assert announce is not None and checks._kst_day(announce).isoformat() == "2026-11-27"
        outside = picks._outside_titles(session, _me())
    assert loose_title("울 니트 체험단 30명 모집") in outside and loose_title("비니") not in outside
    assert client.get("/api/trials/checks/current").json()["trial_count"] == 3
    # 다시 full: 응모 내역 번호(history-…)로 맞춰 새로 만들지 않는다
    second = run_full(False)
    assert "가져옴" not in second["message"] and "(일치)" in second["message"]
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.Trial)) == 3


def test_full_check_timeout_is_longer_than_incremental():
    assert bridge.CHECK_FULL_TIMEOUT[1] >= 40 * 60 and bridge.CHECK_TIMEOUT[1] < bridge.CHECK_FULL_TIMEOUT[1]
    assert checks.STALE_SECONDS > bridge.CHECK_FULL_TIMEOUT[1]


def test_full_keeps_same_day_same_product_rows_apart(client):
    """신청 번호가 없는 응모 내역 줄 두 개가 같은 날·같은 상품이면 카드도 둘(11-19 admin 210줄 → 209개).
    첫 줄은 예전 키(history-<날짜>-<digest>) 그대로라 이미 만든 카드와 맞고, 다시 돌려도 늘지 않는다."""
    online(client)
    row = {"title": "울 니트", "option": "M", "applied_date": "2026-11-18", "announce_at": "2026-11-27",
           "result": "pending", "tab": "신청"}
    old_key = checks._history_key(row)
    # 예전 코드가 두 줄을 합쳐 만든 카드 하나(운영 admin과 같은 상태)
    add_trial(old_key, status="applied", title="울 니트", options="M")
    items = [row, {**row, "option": "L"}, {"title": "비니", "applied_date": "2026-11-10", "result": "not_selected",
                                          "tab": "종료"}]
    counts = {"전체": 3, "신청": 2, "당첨": 0, "종료": 1}

    def run_full():
        assert client.post("/api/trials/checks", json={"mode": "full"}).status_code == 201
        check, owner, _ = claim_check(client)
        return client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                           json={**owner, "items": items, "tab_counts": counts}).json()["check"]

    first = run_full()
    assert "앱에 없던 2개 가져옴" in first["message"] and "(일치)" in first["message"], first["message"]
    with SessionLocal() as session:
        keys = sorted(t.source_key for t in session.scalars(select(models.Trial).where(models.Trial.title == "울 니트")))
    assert keys == sorted([old_key, old_key + "-2"])
    second = run_full()
    assert "가져옴" not in second["message"] and "(일치)" in second["message"], second["message"]
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.Trial)) == 3


def test_check_item_limit_covers_long_history():
    """응모 내역이 300줄을 넘어도(admin 316·seul 357, 2026-11-25) 서버와 연결기가 모두 받는다. 둘의 상한은 같아야 한다."""
    assert checks.MAX_ITEMS_IN == bridge.MAX_CHECK_ITEMS >= 1000
    rows = [{"title": f"상품 {i}", "result": "not_selected", "history_id": str(i)} for i in range(400)]
    assert len(checks.ResultInput(claim_token="x" * 64, items=rows).items) == 400
    assert bridge.trial_prompts.CHECK_MAX_ENDED >= 400


def test_check_fuzzy_title_match_does_not_import_duplicates(client):
    """응모 내역 제목이 앱 카드와 글자가 달라도(브랜드 빠짐·[꾸밈]·영어 색) 같은 신청일에 닮은 카드가 하나면 그 카드에 맞춘다.
    2026-11-25 admin 실제 제목. 이번 확인에서 정확히 맞춘 카드는 가로채지 않고, 닮은 카드가 없는 줄만 가져온다(인계 기록 17-6)."""
    day = datetime(2026, 11, 20, 3, tzinfo=timezone.utc)  # 한국 11-20 12:00
    shirring = add_trial(50144, title="디카페인에그 셔링 하프 터틀넥 롱슬리브 블랙", applied_at=day)
    velvet = add_trial(50078, title="아크무어 글램 벨벳 7부 티셔츠 그레이", applied_at=day)
    knit = add_trial(50309, title="디미트리블랙 보더 스트라이프 니트 후드 집업", applied_at=day)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    _, owner, _ = claim_check(client)
    items = [
        {"history_id": "217369324", "title": "셔링 하프 터틀넥 롱슬리브 블랙", "applied_date": "2026-11-20", "result": "not_selected"},
        {"history_id": "217368034", "title": "글램 벨벳 7부 티셔츠 [Grey]", "applied_date": "2026-11-20", "result": "not_selected"},
        # 영어 이름이라 닮음이 낮다 → 가져온다(엉뚱한 카드에 붙이지 않음)
        {"history_id": "217366587", "title": "Small logo Ribbon Zip-up Gray", "applied_date": "2026-11-20", "result": "not_selected"},
        # Aside가 짝을 알려 준 줄. 아래 닮은 줄이 이 카드를 가로채면 안 된다
        {"trial_id": knit, "history_id": "217360001", "title": "보더 스트라이프 니트 후드 집업", "applied_date": "2026-11-20",
         "result": "pending"},
        {"history_id": "217360002", "title": "보더 스트라이프 니트 후드 집업", "applied_date": "2026-11-20", "result": "pending"},
    ]
    body = {**owner, "items": items, "tab_counts": {"전체": 5, "신청": 2, "당첨": 0, "종료": 3}}
    out = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json=body).json()["check"]
    assert "제목이 닮아 앱 카드에 맞춤 2개" in out["message"], out["message"]
    assert "앱에 없던 2개 가져옴" in out["message"], out["message"]
    assert trial_row(shirring).status == "not_selected" and trial_row(velvet).status == "not_selected"
    assert trial_row(knit).status == "applied"
    with SessionLocal() as session:
        keys = {t.source_key for t in session.scalars(select(models.Trial).where(models.Trial.source_key.like("history-21736%")))}
    assert keys == {"history-217366587", "history-217360002"}


def test_fuzzy_matches_skips_ambiguous_and_other_days():
    """닮은 카드가 둘이면(2등과 차이가 MARGIN 미만) 맞추지 않고, 신청일이 다른 카드는 후보가 아니다."""
    day = datetime(2026, 11, 17, 3, tzinfo=timezone.utc)
    owner = _me()
    a = add_trial(70001, title="엘엑스티 기모선택 투톤 배색 하이넥 크롭 후드 집업 브라운", applied_at=day)
    add_trial(70002, title="엘엑스티 기모선택 투톤 배색 하이넥 크롭 후드 집업 그레이", applied_at=day)
    add_trial(70003, title="엔비에이 어센틱 배색 후드 다운", applied_at=day + timedelta(days=1))
    rows = [{"title": "(기모선택) 투톤 배색 하이넥 크롭 후드 집업", "applied_date": "2026-11-17", "result": "not_selected"},
            {"title": "어센틱 배색 후드 RDS 다운 블랙", "applied_date": "2026-11-17", "result": "not_selected"}]
    with SessionLocal() as session:
        assert checks._fuzzy_matches(session, owner, rows, set()) == {}
        assert checks._fuzzy_matches(session, owner, rows[:1], {a}) != {}  # 하나가 이미 맞춰졌으면 남은 하나에 맞춘다


def test_app_applied_card_gets_today_and_check_matches_it(client):
    """무신사 신청이 앱 전용이 돼(2026-11-25) 후보 카드에서 [앱에서 신청함]을 누르면 신청일이 오늘이 되고(예전 실패 시도 날짜가
    남아 있어도), 다음 결과 확인이 응모 내역의 그날 줄을 이 카드에 맞춘다(가져오기로 중복 카드를 만들지 않음, 인계 기록 17-6)."""
    old = datetime(2026, 11, 1, 3, tzinfo=timezone.utc)
    failed = add_trial(50601, status="failed", title="디카페인에그 셔링 하프 터틀넥 롱슬리브 블랙", applied_at=old)
    fresh = add_trial(50602, status="new", title="아크무어 글램 벨벳 7부 티셔츠 그레이")
    for trial_id in (failed, fresh):
        body = client.patch(f"/api/trials/{trial_id}", json={"status": "applied"}).json()
        assert body["status"] == "applied"
        assert checks._kst_day(trial_row(trial_id).applied_at) == datetime.now(KST).date()
    # 결과 표시 취소(미선정 → 신청함)는 신청일을 그대로 둔다
    applied_at = trial_row(fresh).applied_at
    client.patch(f"/api/trials/{fresh}", json={"status": "not_selected"})
    client.patch(f"/api/trials/{fresh}", json={"status": "applied"})
    assert trial_row(fresh).applied_at == applied_at
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    _, owner, _ = claim_check(client)
    today = datetime.now(KST).date().isoformat()
    items = [
        {"history_id": "218000001", "title": "셔링 하프 터틀넥 롱슬리브 블랙", "applied_date": today, "result": "pending"},
        {"history_id": "218000002", "title": "글램 벨벳 7부 티셔츠 [Grey]", "applied_date": today, "result": "not_selected"},
    ]
    body = {**owner, "items": items, "tab_counts": {"전체": 2, "신청": 1, "당첨": 0, "종료": 1}}
    out = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json=body).json()["check"]
    assert "가져옴" not in out["message"], out["message"]
    assert trial_row(failed).status == "applied" and trial_row(fresh).status == "not_selected"


def test_check_adopts_candidate_left_unmarked(client):
    """무신사 앱에서 신청하고 [앱에서 신청함]을 깜빡한 후보(new·planned·failed)는 결과 확인이 제목 닮음으로 찾아
    새 history- 카드를 만들지 않고 그 후보를 신청함(신청일·결과는 응모 내역 값)으로 바꾼다(2026-11-25 A안).
    애매하거나(닮은 후보 둘), 응모 내역 신청일 뒤에 만든 후보(다시 열린 회차), 신청일 전에 마감된 후보에는 붙이지 않는다."""
    made = datetime(2026, 11, 15, 3, tzinfo=timezone.utc)
    shirring = add_trial(50701, status="new", title="디카페인에그 셔링 하프 터틀넥 롱슬리브 블랙", created_at=made)
    velvet = add_trial(50702, status="failed", title="아크무어 글램 벨벳 7부 티셔츠 그레이", created_at=made,
                       applied_at=datetime(2026, 11, 2, 3, tzinfo=timezone.utc))
    # 애매: 색만 다른 후보 둘
    add_trial(50703, status="new", title="엘엑스티 기모선택 투톤 배색 하이넥 크롭 후드 집업 브라운", created_at=made)
    add_trial(50704, status="new", title="엘엑스티 기모선택 투톤 배색 하이넥 크롭 후드 집업 그레이", created_at=made)
    # 응모 내역 신청일(11-20) 뒤에 만든 후보: 같은 상품이 다시 열린 회차
    reopened = add_trial(50705, status="new", title="엔비에이 어센틱 배색 후드 다운", created_at=datetime(2026, 11, 22, 3, tzinfo=timezone.utc))
    # 신청일 전에 마감된 후보
    closed = add_trial(50706, status="planned", title="기호 레이븐 윈터 폴더블 버클 부츠 브라운", created_at=made,
                       apply_end=datetime(2026, 11, 18, 14, 59, tzinfo=timezone.utc))
    online(client)
    check_id = client.post("/api/trials/checks", json={"mode": "full"}).json()["id"]
    _, owner, _ = claim_check(client)
    items = [
        {"history_id": "219000001", "title": "셔링 하프 터틀넥 롱슬리브 블랙", "applied_date": "2026-11-20", "result": "pending"},
        {"history_id": "219000002", "title": "글램 벨벳 7부 티셔츠 [Grey]", "applied_date": "2026-11-19", "result": "not_selected"},
        {"history_id": "219000003", "title": "(기모선택) 투톤 배색 하이넥 크롭 후드 집업", "applied_date": "2026-11-20", "result": "not_selected"},
        {"history_id": "219000004", "title": "어센틱 배색 후드 다운", "applied_date": "2026-11-20", "result": "not_selected"},
        {"history_id": "219000005", "title": "레이븐 윈터 폴더블 버클 부츠 브라운", "applied_date": "2026-11-20", "result": "not_selected"},
    ]
    body = {**owner, "items": items, "tab_counts": {"전체": 5, "신청": 1, "당첨": 0, "종료": 4}}
    response = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json=body)
    assert response.status_code == 200, response.text
    message = response.json()["check"]["message"]
    assert "후보 2개를 신청함으로 맞춤" in message and "앱에 없던 3개 가져옴" in message, message
    first, second = trial_row(shirring), trial_row(velvet)
    assert first.status == "applied" and checks._kst_day(first.applied_at).isoformat() == "2026-11-20"
    assert second.status == "not_selected" and checks._kst_day(second.applied_at).isoformat() == "2026-11-19"
    assert "무신사 앱에서 신청" in first.note
    assert trial_row(reopened).status == "new" and trial_row(closed).status == "planned"
    with SessionLocal() as session:
        keys = {t.source_key for t in session.scalars(select(models.Trial).where(models.Trial.source_key.like("history-219%")))}
    assert keys == {"history-219000003", "history-219000004", "history-219000005"}


def test_check_remembers_history_number_and_matches_without_list(client):
    """결과 확인이 한 번 맞춘 카드에 응모 내역 신청 번호를 남기고, 다음 확인에서는 Aside가 trial_id를 못 주고(목록 한도로
    빠짐) 이름이 영어여도 번호로 맞춘다(2026-11-25 admin 12장 중복, 인계 기록 18). 번호가 이어진 카드는 다른 줄의 닮음
    후보가 아니다."""
    day = datetime(2026, 11, 19, 14, tzinfo=timezone.utc)  # 한국 11-19 23:00
    black = add_trial(50263, title="레트로 오버핏 맨투맨 블랙", applied_at=day)
    brown = add_trial(50264, title="레트로 오버핏 맨투맨 딥브라운", applied_at=day)
    online(client)

    def run(items):
        check_id = client.post("/api/trials/checks").json()["id"]
        _, owner, _ = claim_check(client)
        body = {**owner, "items": items, "tab_counts": {"전체": 2, "신청": 2, "당첨": 0, "종료": 0}}
        return client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json=body).json()["check"]

    first = run([
        {"trial_id": black, "history_id": "216869926", "title": "RETRO OVERSIZED SWEATSHIRT -[BLACK]", "applied_date": "2026-11-19", "result": "pending"},
        {"trial_id": brown, "history_id": "216869268", "title": "RETRO OVERSIZED SWEATSHIRT -[DEEP BROWN]", "applied_date": "2026-11-19", "result": "pending"},
    ])
    assert "가져옴" not in first["message"], first["message"]
    assert (trial_row(black).history_id, trial_row(brown).history_id) == ("216869926", "216869268")
    second = run([  # trial_id 없음
        {"history_id": "216869268", "title": "RETRO OVERSIZED SWEATSHIRT -[DEEP BROWN]", "applied_date": "2026-11-19", "result": "not_selected"},
        {"history_id": "216869926", "title": "RETRO OVERSIZED SWEATSHIRT -[BLACK]", "applied_date": "2026-11-19", "result": "pending"},
    ])
    assert "가져옴" not in second["message"], second["message"]
    assert trial_row(brown).status == "not_selected" and trial_row(black).status == "applied"
    # Aside가 번호가 이미 다른 카드의 trial_id를 잘못 줘도 그 카드에 붙이지 않는다(번호 맞춤이 먼저, 새 번호는 가져옴)
    third = run([{"trial_id": black, "history_id": "216869999", "title": "레트로 오버핏 맨투맨 블랙", "applied_date": "2026-11-19",
                  "result": "pending"}])
    assert "앱에 없던 1개 가져옴" in third["message"], third["message"]
    assert trial_row(black).history_id == "216869926"


def test_applied_trials_lists_unlinked_cards_first():
    """Aside에 넘기는 신청함 목록: 신청 번호를 모르는 카드가 먼저(오래됐어도), 아는 카드는 뒤(목록 한도에 걸려도 번호로 맞음)."""
    owner = _me()
    old = add_trial(60001, applied_at=datetime(2026, 11, 1, tzinfo=timezone.utc))
    new_linked = add_trial(60002, applied_at=datetime(2026, 11, 20, tzinfo=timezone.utc), history_id="300")
    new = add_trial(60003, applied_at=datetime(2026, 11, 21, tzinfo=timezone.utc))
    with SessionLocal() as session:
        assert [t.id for t in checks.applied_trials(session, owner)] == [new, old, new_linked]


def test_due_trials_not_cut_by_list_limit(client, monkeypatch):
    """신청함이 MAX_TRIALS보다 많아도 오늘 발표 카드가 incremental 대상에서 빠지지 않는다(2026-11-26 admin 234장 중
    번호를 아는 오늘 발표 7장이 '번호 모르는 카드 먼저' 정렬로 200장 밖에 밀려 '발표 완료된 신청이 없어요')."""
    monkeypatch.setattr(check_schedule, "MAX_TRIALS", 2)
    owner = _me()
    today = datetime.now(KST).replace(hour=12, minute=0, second=0, microsecond=0)
    for event in (61001, 61002, 61003):
        add_trial(event, applied_at=today - timedelta(days=1), announce_at=today + timedelta(days=5))
    due = add_trial(61004, applied_at=today - timedelta(days=8), announce_at=today, history_id="400")
    with SessionLocal() as session:
        ids = [t.id for t in checks.due_trials(session, owner)]
    assert ids == [due], ids  # 발표일이 남은 신청 3장에 밀려 잘리지 않음


def test_incremental_does_not_import_rows_of_cards_aside_did_not_see(client, monkeypatch):
    """incremental은 최근 결과 60장만 Aside에게 넘기는데 종료 탭은 더 많이 읽는다. 목록에 없던 예전 카드(신청 번호 모름)의
    줄을 영어 이름이라 못 맞춰 새 카드로 가져오면 중복이 된다(2026-11-26 seul 59장). 같은 날 안 보여 준 카드가 있으면
    가져오지 않고 미루고, full이 그 카드를 목록에 넣어 Aside가 맞추면 번호를 남긴다. 그날 앱 카드가 없는 줄은 가져온다."""
    day = datetime(2026, 11, 18, 3, tzinfo=timezone.utc)  # 한국 11-18 12:00
    trench = add_trial(49705, status="not_selected", title="스루우 래치 트렌치 코트 베이지", applied_at=day)
    online(client)
    real = checks.known_rows
    monkeypatch.setattr(checks, "known_rows", lambda session, owner_id, *a, **k: [] if not a else real(session, owner_id, *a, **k))
    add_trial(49706, applied_at=day)  # incremental 대상(발표일 모름)이 있어야 시작된다
    row = {"history_id": "216533004", "title": "Throat Latch Trench Coat _ Beige", "applied_date": "2026-11-18",
           "result": "not_selected"}
    other = {"history_id": "216000001", "title": "Other day cap", "applied_date": "2026-11-10", "result": "not_selected"}

    def run(mode, items):
        assert client.post("/api/trials/checks", json={"mode": mode}).status_code == 201
        check, owner, _ = claim_check(client)
        return client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                           json={**owner, "items": items}).json()["check"]

    first = run("incremental", [row, other])
    assert "새로 만들지 않은 줄 1개" in first["message"], first["message"]
    assert "앱에 없던 1개 가져옴" in first["message"], first["message"]  # 11-10 줄은 그날 앱 카드가 없어 가져옴
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.Trial).where(
            models.Trial.history_id == "216533004")) == 0
    full = run("full", [{**row, "trial_id": trench}])
    assert "가져옴" not in full["message"] and "만들지 않은" not in full["message"], full["message"]
    assert trial_row(trench).history_id == "216533004"


def test_full_pairs_leftovers_of_a_day_and_holds_when_counts_differ(client):
    """full에서 Aside가 짝을 못 준 줄(2026-11-26 seul 59장·admin 2장 중복의 재발 방지):
    - 그날 남은 줄 수와 남은 카드 수가 같으면 남은 것끼리 잇는다(영어 이름이어도, 여럿이면 제목 닮은 순).
    - 다르면 새 카드를 만들지 않고 미룬다(중복 방지).
    - 그날 남은 카드가 없을 때만 앱 밖에서 신청한 것으로 보고 가져온다."""
    d18 = datetime(2026, 11, 18, 3, tzinfo=timezone.utc)
    d17 = datetime(2026, 11, 17, 3, tzinfo=timezone.utc)
    d16 = datetime(2026, 11, 16, 3, tzinfo=timezone.utc)
    trench = add_trial(49705, status="not_selected", title="스루우 래치 트렌치 코트 베이지", applied_at=d18)
    olive = add_trial(50071, status="not_selected", title="아나에 스크립트 캡 올리브 카키", applied_at=d17)
    blue = add_trial(50072, title="아나에 스크립트 캡 블루골드", applied_at=d17)
    knit1 = add_trial(49970, status="not_selected", title="페플리 텐셀 레이어드 탑", applied_at=d16)
    knit2 = add_trial(49968, status="not_selected", title="페플리 오픈 카라 롱슬리브", applied_at=d16)
    online(client)
    assert client.post("/api/trials/checks", json={"mode": "full"}).status_code == 201
    check, owner, _ = claim_check(client)
    items = [
        {"history_id": "216533004", "title": "Throat Latch Trench Coat _ Beige", "applied_date": "2026-11-18", "result": "not_selected"},
        {"history_id": "216097228", "title": "스크립트 캡 블루골드 BLUEGOLD", "applied_date": "2026-11-17", "result": "selected"},
        {"history_id": "216096840", "title": "스크립트 캡 올리브 카키 OLIVE", "applied_date": "2026-11-17", "result": "not_selected"},
        {"history_id": "215538045", "title": "[Set] Tencel Layered Top (Black)", "applied_date": "2026-11-16", "result": "not_selected"},
        {"history_id": "216000001", "title": "Outside app beanie", "applied_date": "2026-11-10", "result": "not_selected"},
    ]
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                       json={**owner, "items": items}).json()["check"]
    assert "제목이 닮아 앱 카드에 맞춤 1개" in done["message"] and "남은 줄과 카드를 이어 맞춤 2개" in done["message"], done["message"]
    assert "새로 만들지 않은 줄 1개" in done["message"], done["message"]
    assert "앱에 없던 1개 가져옴" in done["message"], done["message"]
    assert trial_row(trench).history_id == "216533004"
    assert (trial_row(olive).history_id, trial_row(blue).history_id) == ("216096840", "216097228")
    assert trial_row(blue).status == "selected"
    assert trial_row(knit1).history_id == "" and trial_row(knit2).history_id == ""
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.Trial).where(
            models.Trial.history_id == "215538045")) == 0


def test_score_ignores_counts_and_notes_but_keeps_product_numbers():
    """닮음 점수의 숫자 규칙: 괄호 설명·개수·색 수는 무시하고(2026-11-26 admin '세라 바디로션 600ml (6종향)'이 0점이라 중복),
    상품을 가르는 숫자(리쥬 2000/10000)는 그대로 본다."""
    assert dedupe.score("세라 바디로션 600ml (6종향)", "밀크바오밥 세라 바디로션") >= dedupe.MIN_SCORE
    assert dedupe.score("PDRN 리쥬 10000 크림 2개 SET", "닥터엘시아 피디알엔 리쥬 10000 크림 세트") >= dedupe.MIN_SCORE
    assert dedupe.score("여성 레귤러 이지웨어 반팔 티셔츠 (3colors)", "아웃도어 프로덕츠 여성 레귤러 이지웨어 반팔 티셔츠") >= dedupe.MIN_SCORE
    assert dedupe.score("PDRN 리쥬 2000 크림", "닥터엘시아 피디알엔 리쥬 10000 크림 세트") == 0


# ---------------------------------------------------------------- 당첨 카드 정보 채우기·보안 확인(인계 기록 18-6)

WIN_IMG = "https://image.msscdn.net/images/goods_img/20261109/7742885/7742885_17942101869957_500.png"


def test_win_card_gap_starts_incremental_that_reads_only_win_tab(client):
    online(client)
    win = add_trial(1, "selected", title="기모 발열 니트")  # 후기 마감·사진 주소가 빔
    add_trial(2, announce_at=datetime.now(timezone.utc) + timedelta(days=3))  # 발표 전
    created = client.post("/api/trials/checks")
    assert created.status_code == 201, created.text  # '발표 완료된 신청이 없어요' 대신 당첨 탭을 읽으러
    check, owner, _ = claim_check(client)
    assert check["mode"] == "incremental" and check["win_only"] is True and check["trials"] == []
    prompt = bridge.check_prompt(check)
    assert "당첨 카드 정보 확인" in prompt and '"신청" 탭과 "종료" 탭은 열지도 읽지도 마세요' in prompt
    assert '"종료" 탭을 열어 위에서부터' not in prompt and "tab_counts" in prompt
    done = client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH, json={**owner, "items": [
        {"trial_id": win, "tab": "당첨", "title": "기모 발열 니트", "result": "selected", "option": "110",
         "review_due": "2099-12-07", "image_url": WIN_IMG}], "tab_counts": {"전체": 2, "신청": 1, "당첨": 1, "종료": 0}}).json()
    message = done["check"]["message"]
    assert message.startswith("당첨 카드 정보 확인: 당첨 1장 읽음 · 후기 마감 채움 1 · 사진 주소 채움 1"), message
    row = trial_row(win)
    assert row.review_due_at is not None and row.image_url == WIN_IMG and row.options == "110"
    # 다 채워졌으면 예전처럼 거절
    again = client.post("/api/trials/checks")
    assert again.status_code == 409 and "발표 완료된 신청이 없어요" in again.json()["detail"]


def test_win_card_gap_makes_daily_check_even_without_applied(client):
    online(client)
    win = add_trial(1, "received", title="니트", image_url=WIN_IMG)  # 사진은 있고 후기 마감만 빔
    nxt = client.get("/api/trials/checks/current").json()["next_daily_at"]
    assert nxt is not None
    check, owner, _ = claim_check(client)
    assert check is not None and check["trigger"] == "daily" and check["win_only"] is True
    client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH, json={**owner, "items": [
        {"trial_id": win, "tab": "당첨", "title": "니트", "result": "selected", "review_due": "2099-12-07",
         "image_url": WIN_IMG}]})
    assert trial_row(win).review_due_at is not None
    with SessionLocal() as session:
        for row in session.scalars(select(models.TrialCheck)):
            row.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
        session.commit()
    # 다 채워지고 신청함도 비었으면 하루가 지나도 만들지 않는다
    assert claim_check(client)[0] is None and _daily_count() == 1
    assert client.get("/api/trials/checks/current").json()["next_daily_at"] is None


def test_challenge_failure_guides_user_and_keeps_login(client, reset_logins):
    """보안 확인 실패: 로그인 상태는 그대로, 메일은 막힘이 시작될 때 한 번만(같은 날·다음 날 또 막혀도 없음, 풀렸다 다시 막히면 한 번 더)."""
    from app import logins
    from app.trials import blocked

    sent = reset_logins
    online(client)
    add_trial(1, announce_at=datetime.now(timezone.utc) - timedelta(days=1))
    with SessionLocal() as session:
        logins.report(session, _me(), logins.MUSINSA, True, "응모 내역을 읽음")
        session.commit()

    def start():
        assert client.post("/api/trials/checks").status_code == 201
        check, owner, _ = claim_check(client)
        return check, owner

    def fail(body):
        check, owner = start()
        return client.post(f"/api/trials/agent/checks/{check['id']}/fail", headers=AUTH, json={**owner, **body}).json()["check"]

    def mails():
        return [m for m in sent if m[0] == blocked.MAIL_SUBJECT]

    assert client.get("/api/trials/checks/login").json()["challenge_blocked"] is False
    # 예전 연결기: 보안 확인도 login=False로 보낸다 → 문구로 알아보고 로그인 풀림으로 처리하지 않는다
    first = fail({"message": "응모 내역을 읽지 못함(로그인·인증 확인 필요): Cloudflare '사람인지 확인' 체크박스", "login": False})
    assert first["status"] == "failed" and checks.CHALLENGE_MESSAGE in first["message"]
    with SessionLocal() as session:
        assert logins.get(session, _me(), logins.MUSINSA).state == models.LOGIN_OK
    assert len(mails()) == 1 and "[체크 통과했어요]" in mails()[0][1] and "[선정됐어요]" in mails()[0][1]
    status = client.get("/api/trials/checks/login").json()
    assert status["challenge_blocked"] is True and status["challenge_since"]
    second = fail({"message": "보안 확인 수행 중", "challenge": True})  # 같은 날: 메일 없음(수동 확인은 막힌 동안에도 된다)
    assert checks.CHALLENGE_MESSAGE in second["message"] and len(mails()) == 1
    with SessionLocal() as session:  # 다음 날 또 막혀도 메일 없음
        for row in session.scalars(select(models.TrialCheck)):
            row.finished_at = row.finished_at - timedelta(days=1)
        session.commit()
    fail({"message": "사람인지 확인", "challenge": True})
    assert len(mails()) == 1
    # 결과 확인이 한 번 성공하면 풀리고, 다시 막히면 한 번 더
    check, owner = start()
    client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                json={**owner, "items": [], "tab_counts": {"전체": 1, "신청": 1}})  # 탭 숫자는 읽음(아무것도 없으면 성공이 아님)
    assert client.get("/api/trials/checks/login").json()["challenge_blocked"] is False
    fail({"message": "사람인지 확인", "challenge": True})
    assert len(mails()) == 2
    # 진짜 로그인 화면은 예전처럼 풀림
    fail({"message": "응모 내역을 읽지 못함(로그인·인증 확인 필요): 로그인 화면", "login": False})
    with SessionLocal() as session:
        assert logins.get(session, _me(), logins.MUSINSA).state == models.LOGIN_LOST


def test_bridge_check_challenge_is_not_login_lost(client, reset_logins, monkeypatch):
    from app import logins

    online(client)
    add_trial(7, announce_at=datetime.now(timezone.utc) - timedelta(days=1))
    client.post("/api/trials/checks")
    calls = fake_aside(monkeypatch, [aside_out({"status": "blocked", "blocked_reason": "challenge", "items": [],
                                                "note": "체크박스에서 멈춤"})])
    assert bridge.serve_check(ClientApi(client), "aside.exe") is True
    prompt = calls[0][-1]
    assert '"blocked_reason":"challenge"' in prompt and "아무것도 누르지 말고" in prompt
    current = client.get("/api/trials/checks/current").json()["check"]
    assert current["status"] == "failed" and checks.CHALLENGE_MESSAGE in current["message"]
    with SessionLocal() as session:
        row = logins.get(session, _me(), logins.MUSINSA)
        assert row is None or row.state != models.LOGIN_LOST
