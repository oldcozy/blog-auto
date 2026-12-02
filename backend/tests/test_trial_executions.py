"""대상 사이트에 접속하지 않고 실제 신청 작업의 인증·중복·중단·결과 저장 계약을 확인한다."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app

pytestmark = pytest.mark.usefixtures("web_apply_on")  # 이 파일은 전부 웹 신청 흐름을 시험한다(conftest 기본값은 꺼짐)

AUTH = {"Authorization": "Bearer " + "t" * 40}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)
    init_db()
    with SessionLocal() as session:
        for model in (models.TrialExecution, models.TrialAgentConnection, models.Trial, models.TrialPick, models.TrialSettings):
            session.execute(delete(model))
        session.commit()
    with TestClient(app) as client:
        yield client
    with SessionLocal() as session:
        for model in (models.TrialExecution, models.TrialAgentConnection, models.Trial, models.TrialPick, models.TrialSettings):
            session.execute(delete(model))
        session.commit()


def add_trial(event, options="사이즈 M / 색상 블랙", url=None, **values):
    """후보 하나를 DB에 바로 넣는다(AI 고르기로 들어온 것과 같은 모양)."""
    with SessionLocal() as session:
        trial = models.Trial(source="musinsa", source_key=str(event), title=values.pop("title", "티셔츠"),
                             url=url or f"https://www.musinsa.com/preuser/events/{event}", options=options, **values)
        session.add(trial)
        session.commit()
        return trial.id


def ready(client, count=2):
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
    ids = [add_trial(i + 1) for i in range(count)]
    return {"ids": ids, "request_id": uuid4().hex, "pilot_confirmed": True}


def claim(client):
    response = client.post("/api/trials/agent/claim", headers=AUTH)
    assert response.status_code == 200, response.text
    data = response.json()
    return data["execution"]["id"], {"claim_token": data["claim_token"]}


def agent(client, job_id, action, body):
    return client.post(f"/api/trials/agent/{job_id}/{action}", headers=AUTH, json=body)


def test_routes_and_agent_auth_separate_from_app_session(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_password", "test")
    monkeypatch.setattr(settings, "session_secret", "s" * 40)
    assert client.get("/api/trials/executions").status_code == 401
    assert client.post("/api/trials/agent/heartbeat").status_code == 401
    assert client.post("/api/trials/agent/heartbeat", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
    monkeypatch.setattr(settings, "trial_agent_token", "")
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH).status_code == 401


def test_start_offline_duplicate_and_single_active_job(client):
    assert client.post("/api/trials/executions", json={"ids": [1], "request_id": uuid4().hex, "pilot_confirmed": True}).status_code == 503
    body = ready(client)
    result = client.post("/api/trials/executions", json=body)
    assert result.status_code == 201, result.text
    assert "claim_token" not in result.json()
    assert client.post("/api/trials/executions", json=body).json()["id"] == body["request_id"]
    assert client.post("/api/trials/executions", json={**body, "request_id": uuid4().hex}).status_code == 409
    assert client.get("/api/trials/executions").json()["connected"]
    assert client.post(f"/api/trials/executions/{body['request_id']}/cancel").json()["status"] == "cancelled"
    assert client.post("/api/trials/agent/claim", headers=AUTH).json()["execution"] is None


def test_claim_once_and_require_evidence_before_marking_success(client):
    body = ready(client)
    assert client.post("/api/trials/executions", json=body).status_code == 201
    job, owner = claim(client)
    assert client.post("/api/trials/agent/claim", headers=AUTH).json()["execution"] is None
    assert agent(client, job, "next", {"claim_token": "x" * 64}).status_code == 409
    current = agent(client, job, "next", owner).json()["item"]
    assert current["trial_id"] == body["ids"][0]
    assert agent(client, job, "next", owner).status_code == 409  # 결과 유실 때 다시 클릭하지 않음
    report = {**owner, "trial_id": current["trial_id"], "status": "applied"}
    assert agent(client, job, "report", report).status_code == 422
    report.update(evidence="화면에 신청 완료 표시", detail="M / 블랙")
    assert agent(client, job, "report", report).status_code == 200
    assert agent(client, job, "report", report).status_code == 200  # 동일 보고 재전송 허용
    assert agent(client, job, "report", {**report, "status": "failed"}).status_code == 409
    second = agent(client, job, "next", owner).json()["item"]
    finished = agent(client, job, "report", {**owner, "trial_id": second["trial_id"], "status": "skipped"})
    assert finished.json()["status"] == "completed"
    with SessionLocal() as session:
        assert session.get(models.Trial, current["trial_id"]).status == "applied"
        assert session.get(models.Trial, second["trial_id"]).status == "new"


def test_ambiguous_result_pauses_entire_batch_and_does_not_retry(client):
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    first = agent(client, job, "next", owner).json()["item"]
    result = agent(client, job, "report", {**owner, "trial_id": first["trial_id"], "status": "unknown", "detail": "응답 유실"})
    assert result.json()["status"] == "needs_review"
    assert agent(client, job, "next", owner).json()["item"] is None
    assert client.post("/api/trials/executions", json={**body, "request_id": uuid4().hex}).status_code == 409
    client.post(f"/api/trials/executions/{job}/cancel")
    with SessionLocal() as session:
        assert session.get(models.Trial, first["trial_id"]).status == "applying"
    assert client.post("/api/trials/executions", json={**body, "request_id": uuid4().hex}).status_code == 422


def test_cancel_keeps_inflight_result_and_stops_remaining(client):
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    first = agent(client, job, "next", owner).json()["item"]
    result = client.post(f"/api/trials/executions/{job}/cancel")
    assert result.json()["cancel_requested"]
    assert agent(client, job, "check", owner).json()["cancel_requested"]
    result = agent(client, job, "report", {**owner, "trial_id": first["trial_id"], "status": "applied", "evidence": "신청 완료 표시"})
    assert result.json()["status"] == "cancelled"
    assert agent(client, job, "next", owner).json()["item"] is None


def test_changed_options_unsupported_urls_and_intervals_rejected(client):
    body = ready(client)
    assert client.post("/api/trials/executions", json={**body, "delay_min_seconds": 10, "delay_max_seconds": 5}).status_code == 422
    assert client.post("/api/trials/executions", json=body).status_code == 201
    client.patch(f"/api/trials/{body['ids'][0]}", json={"options": "사이즈 L"})
    job, owner = claim(client)
    result = agent(client, job, "next", owner).json()
    assert result["item"] is None and result["execution"]["status"] == "needs_review"
    client.post(f"/api/trials/executions/{job}/cancel")
    other = add_trial("kakao-1", options="단일 옵션", url="https://gift.kakao.com/product/1")
    assert client.post("/api/trials/executions", json={"ids": [other], "request_id": uuid4().hex}).status_code == 422
    with SessionLocal() as session:
        trial = session.get(models.Trial, body["ids"][0])
        trial.apply_end = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    # 마감이 지난 상품은 빼고 나머지로 만든다(전체를 막지 않음)
    result = client.post("/api/trials/executions", json={**body, "request_id": uuid4().hex})
    assert result.status_code == 201, result.text
    assert [i["trial_id"] for i in result.json()["items"]] == [body["ids"][1]]


def test_starting_is_not_running_and_late_agent_cannot_start(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_start_timeout_seconds", 60)
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    assert agent(client, job, "check", owner).json()["status"] == "starting"
    with SessionLocal() as session:
        row = session.get(models.TrialExecution, job)
        row.claimed_at = datetime.now(timezone.utc) - timedelta(seconds=61)
        session.commit()
    status = client.get("/api/trials/executions").json()["execution"]
    assert status["status"] == "needs_review" and "에이전트가 시작하지 않음" in status["message"]
    assert agent(client, job, "next", owner).json()["item"] is None
    assert {i["status"] for i in status["items"]} == {"pending"}
    assert client.post(f"/api/trials/executions/{job}/cancel").json()["status"] == "cancelled"
    fresh = client.post("/api/trials/executions", json={**body, "request_id": uuid4().hex})
    assert fresh.status_code == 201  # 사용자가 종료한 뒤 새 요청만 허용


def test_heartbeat_detects_legacy_unstarted_job_without_replaying_it(client):
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    with SessionLocal() as session:
        row = session.get(models.TrialExecution, job)
        row.status, row.claimed_at = "running", None
        row.updated_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.commit()
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
    assert agent(client, job, "check", owner).json()["status"] == "needs_review"
    assert client.post("/api/trials/agent/claim", headers=AUTH).json()["execution"] is None


def test_started_job_does_not_expire_as_unstarted(client):
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    assert agent(client, job, "next", owner).json()["execution"]["started_at"]
    with SessionLocal() as session:
        row = session.get(models.TrialExecution, job)
        row.claimed_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.commit()
    assert client.get("/api/trials/executions").json()["execution"]["status"] == "running"


def test_first_live_run_accepts_more_than_two_and_requires_confirmation(client):
    body = ready(client, count=3)
    assert client.post("/api/trials/executions", json={**body, "pilot_confirmed": False}).status_code == 422
    assert client.post("/api/trials/executions", json=body).status_code == 201
    assert client.get("/api/trials/executions").json()["max_items"] == 100
    assert client.post("/api/trials/executions", json={**body, "request_id": uuid4().hex}).status_code == 409


def test_execution_limit_accepts_100_and_rejects_101(client):
    body = ready(client, count=100)
    assert client.post("/api/trials/executions", json={**body, "ids": body["ids"] + [999999]}).status_code == 422
    response = client.post("/api/trials/executions", json=body)
    assert response.status_code == 201, response.text
    assert len(response.json()["items"]) == 100


def test_removed_first_run_setting_is_ignored(monkeypatch):
    from app.config import Settings
    monkeypatch.setenv("TRIAL_AGENT_MAX_ITEMS", "2")
    assert not hasattr(Settings(), "trial_agent_max_items")


def test_old_mailbox_bridge_does_not_show_as_connected(client):
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH).status_code == 422
    with SessionLocal() as session:
        session.add(models.TrialAgentConnection(id=1, protocol_version=1, last_seen_at=datetime.now(timezone.utc)))
        session.commit()
    assert not client.get("/api/trials/executions").json()["connected"]
    assert client.post("/api/trials/agent/claim", headers=AUTH).status_code == 409


def test_preflight_failure_keeps_all_items_pending_and_releases_batch(client):
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    result = agent(client, job, "preflight-failed", {**owner, "detail": 'monitor=[2560,0,5120,1440], scale=100, hwnd=123, point=3100'})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "preflight_failed"
    assert {item["status"] for item in result.json()["items"]} == {"pending"}
    assert "시작 전 점검 실패" in result.json()["message"]
    assert agent(client, job, "next", owner).json()["item"] is None
    with SessionLocal() as session:
        assert session.get(models.TrialExecution, job).active_slot is None
        assert {session.get(models.Trial, i).status for i in body["ids"]} == {"new"}


def test_preflight_failure_cannot_hide_an_inflight_item(client):
    body = ready(client)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    agent(client, job, "next", owner)
    assert agent(client, job, "preflight-failed", {**owner, "detail": "좌표 확인 실패"}).status_code == 409


def test_settings_consent_defaults_validation_and_snapshot_in_policy(client):
    current = client.get("/api/trials/settings").json()
    assert current["apply_consent"] is False and current["delivery_request"] == "문 앞에 놔주세요"
    assert client.put("/api/trials/settings", json={"delivery_request": "   "}).status_code == 422
    assert client.put("/api/trials/settings", json={"delivery_request": "가" * 101}).status_code == 422
    saved = client.put("/api/trials/settings", json={"apply_consent": True, "delivery_request": " 경비실에 맡겨 주세요 "})
    assert saved.status_code == 200, saved.text
    assert saved.json()["apply_consent"] is True and saved.json()["delivery_request"] == "경비실에 맡겨 주세요"
    body = ready(client, 1)
    created = client.post("/api/trials/executions", json=body).json()
    assert created["apply_consent"] is True and created["delivery_request"] == "경비실에 맡겨 주세요"
    # 작업 생성 뒤 설정을 바꿔도 이미 만든 작업의 값은 그대로다.
    client.put("/api/trials/settings", json={"apply_consent": False, "delivery_request": "문 앞에 놔주세요"})
    job, owner = claim(client)
    result = agent(client, job, "next", owner).json()
    assert result["item"]["trial_id"] == body["ids"][0]
    assert result["policy"] == {"apply_consent": True, "delivery_request": "경비실에 맡겨 주세요", "option_criteria": ""}
    assert "claim_token" not in result["policy"]


def test_policy_defaults_to_consent_off(client):
    body = ready(client, 1)
    assert client.post("/api/trials/executions", json=body).status_code == 201
    job, owner = claim(client)
    result = agent(client, job, "next", owner).json()
    assert result["policy"] == {"apply_consent": False, "delivery_request": "문 앞에 놔주세요", "option_criteria": ""}


def test_option_comes_from_stored_candidate_option_and_empty_is_rejected(client):
    """규칙 분류 대신 후보에 저장된 옵션(AI 제안, 사용자가 고칠 수 있음)으로 신청한다. 옵션이 비면 거절한다."""
    body = ready(client, 1)
    empty = add_trial(77, options="   ")
    response = client.post("/api/trials/executions", json={**body, "ids": [body["ids"][0], empty]})
    assert response.status_code == 422 and "옵션" in response.json()["detail"]
    client.patch(f"/api/trials/{body['ids'][0]}", json={"options": "  사이즈 L,  없으면 XL "})
    created = client.post("/api/trials/executions", json=body)
    assert created.status_code == 201, created.text
    assert created.json()["items"][0]["option"] == "사이즈 L, 없으면 XL"
    job, owner = claim(client)
    assert agent(client, job, "next", owner).json()["item"]["option"] == "사이즈 L, 없으면 XL"


@pytest.mark.parametrize("status", ["applied", "applying", "selected", "skipped"])
def test_only_unapplied_candidates_can_run(client, status):
    body = ready(client, 1)
    other = add_trial(88, status=status)
    assert client.post("/api/trials/executions", json={**body, "ids": [other]}).status_code == 422


def expire(*ids):
    with SessionLocal() as session:
        for trial_id in ids:
            session.get(models.Trial, trial_id).apply_end = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()


def test_expired_trials_are_left_out_and_reported(client):
    body = ready(client, 3)
    expire(body["ids"][0], body["ids"][2])
    result = client.post("/api/trials/executions", json=body)
    assert result.status_code == 201, result.text
    data = result.json()
    assert [i["trial_id"] for i in data["items"]] == [body["ids"][1]]
    assert data["message"] == "마감이 지난 2개는 빼고 신청해요"
    # 응답이 유실되어 같은 요청 번호로 다시 보내면 같은 작업을 돌려준다
    again = client.post("/api/trials/executions", json=body)
    assert again.status_code == 201
    assert again.json()["id"] == body["request_id"] and again.json()["items"] == data["items"]
    # 같은 요청 번호에 다른 상품(마감 안 된 것)을 섞으면 거절
    other = add_trial(99)
    assert client.post("/api/trials/executions", json={**body, "ids": body["ids"] + [other]}).status_code == 409
    # 작업에 들어간 상품을 빼고 보내도 거절
    assert client.post("/api/trials/executions", json={**body, "ids": [body["ids"][0]]}).status_code == 409


def test_all_expired_is_422(client):
    body = ready(client, 2)
    expire(*body["ids"])
    result = client.post("/api/trials/executions", json=body)
    assert result.status_code == 422 and "마감" in result.json()["detail"]
    with SessionLocal() as session:
        assert session.get(models.TrialExecution, body["request_id"]) is None


def test_other_reasons_still_reject_whole_request(client):
    body = ready(client, 2)
    expire(body["ids"][0])
    with SessionLocal() as session:
        session.get(models.Trial, body["ids"][1]).status = "applied"
        session.commit()
    assert client.post("/api/trials/executions", json=body).status_code == 422
    kakao = add_trial("kakao-2", url="https://gift.kakao.com/product/2")
    fresh = add_trial(77)
    response = client.post("/api/trials/executions", json={**body, "ids": [fresh, kakao], "request_id": uuid4().hex})
    assert response.status_code == 422
    # 신청 전이 아닌 상품은 마감이 지났어도 '마감'으로 빼지 않고 거절한다
    expire(body["ids"][1])
    response = client.post("/api/trials/executions", json={**body, "ids": [fresh, body["ids"][1]], "request_id": uuid4().hex})
    assert response.status_code == 422


def test_web_apply_off_rejects_new_jobs_but_old_jobs_can_close(client, monkeypatch):
    """무신사 체험단 신청이 앱 전용이 돼(2026-11-25) TRIAL_WEB_APPLY가 꺼져 있으면 새 신청·이어서 신청을 거절하고,
    끄기 전에 만든 대기 묶음은 연결기에 주지 않고 닫는다. 확인 필요 작업 닫기([작업 종료])는 계속 된다."""
    settings = get_settings()
    body = ready(client, count=3)
    # 켜져 있을 때 만든 작업: 첫 상품 결과가 불명확해 확인 필요
    assert client.post("/api/trials/executions", json={**body, "ids": body["ids"][:2]}).status_code == 201
    job, owner = claim(client)
    first = agent(client, job, "next", owner).json()["item"]
    agent(client, job, "report", {**owner, "trial_id": first["trial_id"], "status": "unknown", "detail": "응답 유실"})
    monkeypatch.setattr(settings, "trial_web_apply", False)
    status = client.get("/api/trials/executions").json()
    assert status["web_apply"] is False and status["execution"]["status"] == "needs_review"
    refused = client.post("/api/trials/executions", json={**body, "ids": body["ids"][2:], "request_id": uuid4().hex})
    assert refused.status_code == 409 and "무신사 앱" in refused.json()["detail"]
    resumed = client.post(f"/api/trials/executions/{job}/resume", json={"request_id": uuid4().hex, "pilot_confirmed": True})
    assert resumed.status_code == 409 and "앱에서 신청함" in resumed.json()["detail"]
    closed = client.post(f"/api/trials/executions/{job}/cancel")
    assert closed.status_code == 200 and closed.json()["status"] == "cancelled"
    # 끄기 전에 만든 대기 묶음은 실행하지 않고 닫는다(상품은 그대로)
    monkeypatch.setattr(settings, "trial_web_apply", True)
    queued = {**body, "ids": body["ids"][2:], "request_id": uuid4().hex}
    assert client.post("/api/trials/executions", json=queued).status_code == 201
    monkeypatch.setattr(settings, "trial_web_apply", False)
    assert client.post("/api/trials/agent/claim", headers=AUTH).json()["execution"] is None
    job = client.get("/api/trials/executions").json()["execution"]
    assert job["id"] == queued["request_id"] and job["status"] == "preflight_failed" and "무신사 앱" in job["message"]
    with SessionLocal() as session:
        assert session.get(models.Trial, body["ids"][2]).status == "new"
