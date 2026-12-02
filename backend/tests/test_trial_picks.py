"""AI 고르기 API: 대상 사이트에 접속하지 않고 작업 큐·제외 번호·결과 거르기·후보 저장 계약을 확인한다."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app

AUTH = {"Authorization": "Bearer " + "t" * 40}
TABLES = (models.TrialExecution, models.TrialAgentConnection, models.Trial, models.TrialPick, models.TrialSettings)


@pytest.fixture(autouse=True)
def no_daily_pick(monkeypatch):
    """하루 한 번 자동 고르기는 test_trial_daily.py에서 본다. 여기서는 시계(09시 이후)에 따라 결과가 바뀌지 않게 끈다."""
    from app.trials import daily
    monkeypatch.setattr(daily, "ensure_daily_pick", lambda session: 0)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)
    init_db()

    def wipe():
        with SessionLocal() as session:
            for model in TABLES:
                session.execute(delete(model))
            session.commit()

    wipe()
    with TestClient(app) as client:
        yield client
    wipe()


def online(client):
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200


def add_trial(event, status="new", **values):
    with SessionLocal() as session:
        trial = models.Trial(source="musinsa", source_key=str(event), url=f"https://www.musinsa.com/preuser/events/{event}",
                             title=values.pop("title", f"상품 {event}"), status=status, **values)
        session.add(trial)
        session.commit()
        return trial.id


def start(client, prompt="블랙 니트, 사이즈 M", max_count=30):
    response = client.post("/api/trials/picks", json={"prompt": prompt, "max_count": max_count})
    assert response.status_code == 201, response.text
    return response.json()


def claim(client):
    response = client.post("/api/trials/agent/picks/claim", headers=AUTH)
    assert response.status_code == 200, response.text
    data = response.json()
    return data["pick"], {"claim_token": data.get("claim_token", "")}


def submit(client, pick_id, owner, candidates, **extra):
    return client.post(f"/api/trials/agent/picks/{pick_id}/result", headers=AUTH,
                       json={**owner, "candidates": candidates, **extra})


def cand(event, **values):
    return {"event_id": str(event), "title": f"니트 {event}", "brand": "브랜드", "reason": "블랙 니트",
            "option": "사이즈 M, 없으면 L / 블랙", **values}


# ---------------------------------------------------------------- 화면용

def test_create_validates_requires_connection_and_allows_one_at_a_time(client):
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 503
    online(client)
    assert client.post("/api/trials/picks", json={"prompt": "   "}).status_code == 422
    assert client.post("/api/trials/picks", json={"prompt": "가" * 2001}).status_code == 422
    for bad in (0, 151):
        assert client.post("/api/trials/picks", json={"prompt": "니트", "max_count": bad}).status_code == 422
    created = client.post("/api/trials/picks", json={"prompt": "  니트  "})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "queued" and body["max_count"] == 150 and body["prompt"] == "니트"
    assert "claim_token" not in body
    assert client.post("/api/trials/picks", json={"prompt": "다른 취향"}).status_code == 409
    current = client.get("/api/trials/picks/current").json()
    assert current["pick"]["id"] == body["id"] and current["connected"] and current["enabled"]
    assert current["recent_prompts"] == ["니트"] and current["max_count"] == 150


def test_recent_prompts_are_unique_newest_first_and_capped(client):
    online(client)
    for n in range(10):
        pick = start(client, f"취향 {n % 9}")
        assert client.post(f"/api/trials/picks/{pick['id']}/cancel").json()["status"] == "cancelled"
    recent = client.get("/api/trials/picks/current").json()["recent_prompts"]
    assert recent == ["취향 0", "취향 8", "취향 7", "취향 6", "취향 5", "취향 4", "취향 3", "취향 2"]


def test_cancel_queued_and_running(client):
    online(client)
    pick = start(client)
    cancelled = client.post(f"/api/trials/picks/{pick['id']}/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert claim(client)[0] is None  # 중단한 작업은 연결기에 주지 않는다
    assert client.post("/api/trials/picks/999999/cancel").status_code == 404

    pick = start(client)
    job, owner = claim(client)
    assert job["id"] == pick["id"]
    cancelled = client.post(f"/api/trials/picks/{pick['id']}/cancel").json()
    assert cancelled["status"] == "cancelled" and "저장하지 않아요" in cancelled["message"]
    check = client.post(f"/api/trials/agent/picks/{pick['id']}/check", headers=AUTH, json=owner).json()
    assert check == {"status": "cancelled", "cancelled": True}
    # 중단 뒤 도착한 결과는 저장하지 않는다
    late = submit(client, pick["id"], owner, [cand(1)])
    assert late.status_code == 200 and late.json()["accepted"] is False
    with SessionLocal() as session:
        assert session.scalars(select(models.Trial)).first() is None
    start(client)  # 중단하면 바로 새로 고를 수 있다


# ---------------------------------------------------------------- 연결기용

def test_agent_routes_require_token(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_password", "test")
    monkeypatch.setattr(settings, "session_secret", "s" * 40)
    assert client.post("/api/trials/agent/picks/claim").status_code == 401
    assert client.post("/api/trials/agent/picks/claim", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/trials/agent/picks/1/result", json={}).status_code == 401


def test_claim_once_with_exclude_event_ids(client):
    online(client)
    for event, status in ((10, "applied"), (11, "skipped"), (12, "selected"), (13, "new"), (14, "failed"),
                          (15, "applying"), (16, "posted")):
        add_trial(event, status)
    with SessionLocal() as session:  # 무신사가 아닌 예전 항목은 넘기지 않는다
        session.add(models.Trial(source="manual", source_key="https://a.com/1", url="https://a.com/1", title="x"))
        session.commit()
    pick = start(client, max_count=5)
    job, owner = claim(client)
    assert job["id"] == pick["id"] and job["prompt"] == "블랙 니트, 사이즈 M" and job["max_count"] == 5
    assert job["list_url"] == "https://www.musinsa.com/preuser/main"
    assert set(job["exclude_event_ids"]) == {"10", "11", "12", "13", "14", "15", "16"}
    # 제외 상태(신청 진행·신청함·선정 이후·관심 없음)가 먼저
    assert set(job["exclude_event_ids"][:5]) == {"10", "11", "12", "15", "16"}
    assert len(owner["claim_token"]) == 64
    assert claim(client)[0] is None
    assert client.get("/api/trials/picks/current").json()["pick"]["status"] == "running"
    other = {"claim_token": "x" * 64}
    assert submit(client, pick["id"], other, []).status_code == 409


def test_result_filters_excluded_duplicates_invalid_and_over_limit(client):
    online(client)
    applied = add_trial(100, "applied")
    skipped = add_trial(101, "skipped")
    existing = add_trial(102, "new", options="사이즈 XL", note="내 메모", pick_reason="")
    pick = start(client, max_count=2)
    job, owner = claim(client)
    candidates = [
        cand(100), cand(101),  # 이미 신청·관심 없음
        cand(102, option="사이즈 S", reason="다시 고름", image_url="https://image.msscdn.net/a.jpg"),  # 이미 후보
        cand(200, image_url="//image.msscdn.net/b.jpg", deadline="2099-12-31"),
        cand(200),  # 같은 요청 중복
        {"event_id": "abc", "title": "번호 틀림"}, {"event_id": "201", "title": "  "}, "문자열", None,
        {"event_id": "202", "url": "https://www.musinsa.com/preuser/events/999", "title": "번호와 주소가 다름"},
        {"url": "https://m.musinsa.com/preuser/events/0203?x=1", "title": "주소만 있음", "reason": "주소로 번호",
         "image_url": "javascript:alert(1)"},
        cand(204),  # 최대 개수 초과
    ]
    response = submit(client, pick["id"], owner, candidates, session_id="sess-9", note="상의만 훑음")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["accepted"] is True
    done = result["pick"]
    assert done["status"] == "done" and done["aside_session"] == "sess-9"
    assert done["result"] == {"added": 2, "excluded": 2, "duplicates": 2, "invalid": 5, "over": 1}
    for part in ("후보 2개를 추가했어요", "관심 없음이라 뺀 것 2개", "이미 목록에 있던 것 2개", "형식이 틀려 버린 것 5개",
                 "최대 개수를 넘어 버린 것 1개", "Aside 메모: 상의만 훑음"):
        assert part in done["message"], part

    with SessionLocal() as session:
        assert session.get(models.Trial, applied).status == "applied"
        assert session.get(models.Trial, skipped).status == "skipped"
        kept = session.get(models.Trial, existing)
        # 사용자 값(옵션·메모·상태)은 그대로, 비어 있던 이유·이미지만 채운다
        assert (kept.options, kept.note, kept.status, kept.pick_id) == ("사이즈 XL", "내 메모", "new", None)
        assert kept.pick_reason == "다시 고름" and kept.image_url == "https://image.msscdn.net/a.jpg"
        new = {t.source_key: t for t in session.scalars(select(models.Trial).where(models.Trial.pick_id == pick["id"]))}
        assert set(new) == {"200", "203"}
        first = new["200"]
        assert (first.source, first.url, first.status) == ("musinsa", "https://www.musinsa.com/preuser/events/200", "new")
        assert (first.title, first.brand, first.pick_reason, first.options) == ("니트 200", "브랜드", "블랙 니트", "사이즈 M, 없으면 L / 블랙")
        assert first.image_url == "https://image.msscdn.net/b.jpg"
        assert first.apply_end is not None
        assert new["203"].url == "https://www.musinsa.com/preuser/events/203" and new["203"].image_url == ""
        assert new["203"].options == ""  # 옵션을 모르면 비워 두고 화면에서 적게 한다

    # 응답이 유실되어 같은 결과를 다시 보내도 두 번 넣지 않는다
    again = submit(client, pick["id"], owner, candidates)
    assert again.status_code == 200 and again.json()["pick"]["result"]["added"] == 2
    listed = client.get("/api/trials").json()
    assert {t["source_key"] for t in listed if t["pick_id"] == pick["id"]} == {"200", "203"}
    assert next(t for t in listed if t["source_key"] == "200")["pick_reason"] == "블랙 니트"
    # 작업이 끝나면 다음 고르기를 만들 수 있다
    start(client)


def test_fail_records_message_and_releases_slot(client):
    online(client)
    pick = start(client)
    job, owner = claim(client)
    failed = client.post(f"/api/trials/agent/picks/{job['id']}/fail", headers=AUTH,
                         json={**owner, "detail": "Aside 응답 시간 초과", "session_id": "s-1"}).json()["pick"]
    assert failed["status"] == "failed" and "Aside 응답 시간 초과" in failed["message"]
    assert submit(client, pick["id"], owner, [cand(1)]).status_code == 409
    start(client)


def test_stale_running_pick_fails_so_next_pick_can_start(client):
    online(client)
    pick = start(client)
    claim(client)
    with SessionLocal() as session:
        row = session.get(models.TrialPick, pick["id"])
        row.claimed_at = datetime.now(timezone.utc) - timedelta(hours=2)
        session.commit()
    current = client.get("/api/trials/picks/current").json()["pick"]
    assert current["status"] == "failed" and "결과를 보내지 않아" in current["message"]
    start(client)


@pytest.mark.usefixtures("web_apply_on")
def test_candidates_are_not_applied_and_execution_needs_option(client):
    """고른 후보는 신청 상태가 아니다(new). 옵션이 있으면 기존 '에이전트가 신청'으로 신청할 수 있다."""
    from uuid import uuid4

    online(client)
    pick = start(client)
    _, owner = claim(client)
    submit(client, pick["id"], owner, [cand(300), cand(301, option="")])
    with SessionLocal() as session:
        trials = {t.source_key: t.id for t in session.scalars(select(models.Trial))}
        assert {t.status for t in session.scalars(select(models.Trial))} == {"new"}
    body = {"request_id": uuid4().hex, "pilot_confirmed": True}
    assert client.post("/api/trials/executions", json={**body, "ids": [trials["301"]]}).status_code == 422
    created = client.post("/api/trials/executions", json={**body, "ids": [trials["300"]]})
    assert created.status_code == 201, created.text
    assert created.json()["items"][0]["option"] == "사이즈 M, 없으면 L / 블랙"


@pytest.mark.usefixtures("web_apply_on")
def test_new_pick_blocked_while_my_apply_job_waits_or_runs(client):
    """신청 작업이 대기·진행 중이면 새로 고르기는 409. 끝나거나 확인 필요(needs_review)면 다시 고를 수 있다."""
    from uuid import uuid4

    online(client)
    ids = [add_trial(9101, options="사이즈 M"), add_trial(9102, options="사이즈 M")]
    body = {"ids": ids, "request_id": uuid4().hex, "pilot_confirmed": True}
    assert client.post("/api/trials/executions", json=body).status_code == 201

    for status in ("queued", "starting", "running"):
        with SessionLocal() as session:
            job = session.get(models.TrialExecution, body["request_id"])
            job.status = status
            session.commit()
        blocked = client.post("/api/trials/picks", json={"prompt": "니트"})
        assert blocked.status_code == 409, status
        assert "신청이 진행 중" in blocked.json()["detail"]

    # 확인 필요는 사람이 결과를 보는 동안이라 고르기는 막지 않는다
    with SessionLocal() as session:
        job = session.get(models.TrialExecution, body["request_id"])
        job.status = "needs_review"
        session.commit()
    first = start(client, "니트")
    assert client.post(f"/api/trials/picks/{first['id']}/cancel").status_code == 200

    # 끝난 신청(완료·중단)이면 다시 고를 수 있다
    with SessionLocal() as session:
        job = session.get(models.TrialExecution, body["request_id"])
        job.status, job.active_slot = "completed", None
        session.commit()
    start(client, "니트")
