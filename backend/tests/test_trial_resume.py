"""멈춘 체험단 신청 작업 이어서 하기(docs/tasks/trials-resume.md). 대상 사이트에 접속하지 않는다."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app import models
from app.db import SessionLocal
from test_trial_executions import add_trial, agent, claim, client, ready  # noqa: F401  (client는 fixture)

pytestmark = pytest.mark.usefixtures("web_apply_on")  # 이 파일은 전부 웹 신청 흐름을 시험한다(conftest 기본값은 꺼짐)


def resume(client, job_id, retry_ids=(), confirmed=True, request_id=None):
    return client.post(f"/api/trials/executions/{job_id}/resume", json={
        "request_id": request_id or uuid4().hex, "retry_ids": list(retry_ids), "pilot_confirmed": confirmed})


def stopped_job(client, count=3):
    """첫 상품은 신청 완료, 둘째는 결과 불명(unknown)으로 확인 필요가 된 작업. 나머지는 pending."""
    body = ready(client, count)
    assert client.post("/api/trials/executions", json=body).status_code == 201
    job, owner = claim(client)
    first = agent(client, job, "next", owner).json()["item"]
    agent(client, job, "report", {**owner, "trial_id": first["trial_id"], "status": "applied", "evidence": "완료 표시"})
    assert resume(client, job).status_code == 409  # 실행 중
    second = agent(client, job, "next", owner).json()["item"]
    result = agent(client, job, "report", {**owner, "trial_id": second["trial_id"], "status": "unknown",
                                           "detail": "Aside 402 크레딧 부족"})
    assert result.json()["status"] == "needs_review"
    return job, body["ids"], result.json()


def test_output_has_remaining_and_retryable(client):
    job, ids, data = stopped_job(client)
    assert data["remaining"] == 1
    assert data["retryable"] == [{"trial_id": ids[1], "title": "티셔츠", "status": "unknown",
                                  "detail": "Aside 402 크레딧 부족"}]


def test_resume_needs_review_takes_only_pending_and_closes_old(client):
    job, ids, _ = stopped_job(client)
    response = resume(client, job)
    assert response.status_code == 201, response.text
    new = response.json()
    assert new["status"] == "queued" and new["id"] != job
    assert [i["trial_id"] for i in new["items"]] == [ids[2]]
    assert new["remaining"] == 1 and new["retryable"] == [] and new["message"] == ""
    with SessionLocal() as session:
        old = session.get(models.TrialExecution, job)
        assert old.status == "cancelled" and old.active_slot is None
        assert [i["status"] for i in old.items] == ["applied", "unknown", "pending"]
        assert session.get(models.Trial, ids[1]).status == "applying"  # 다시 시도를 고르지 않으면 그대로
    # 새 작업이 진행 중이면 예전 작업도 다시 이어서 할 수 없다(진행 작업 하나)
    assert resume(client, job).status_code == 409
    assert resume(client, new["id"]).status_code == 409
    # 새 작업을 연결기가 받아 실행할 수 있다
    new_job, owner = claim(client)
    assert new_job == new["id"]
    assert agent(client, new_job, "next", owner).json()["item"]["trial_id"] == ids[2]


def test_needs_review_with_running_item_becomes_unknown(client):
    body = ready(client, 2)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    agent(client, job, "next", owner)
    agent(client, job, "pause", {**owner, "detail": "동의 대행이 꺼져 있어요"})
    response = resume(client, job, retry_ids=[body["ids"][0]])
    assert response.status_code == 201, response.text
    assert [i["trial_id"] for i in response.json()["items"]] == body["ids"]
    with SessionLocal() as session:
        assert [i["status"] for i in session.get(models.TrialExecution, job).items] == ["unknown", "pending"]
        assert session.get(models.Trial, body["ids"][0]).status == "new"


def test_retry_ids_reinsert_unknown_and_revert_applying(client):
    job, ids, _ = stopped_job(client)
    assert resume(client, job, retry_ids=[ids[0]]).status_code == 422  # applied 항목은 다시 시도 불가
    assert resume(client, job, retry_ids=[999999]).status_code == 422
    response = resume(client, job, retry_ids=[ids[1]])
    assert response.status_code == 201, response.text
    items = response.json()["items"]
    assert [i["trial_id"] for i in items] == [ids[1], ids[2]]  # 예전 작업 순서대로
    assert items[0]["previous_status"] == "new" and items[0]["status"] == "pending"
    with SessionLocal() as session:
        assert session.get(models.Trial, ids[1]).status == "new"


def test_retry_failed_and_blocked_items(client):
    body = ready(client, 3)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    first = agent(client, job, "next", owner).json()["item"]
    agent(client, job, "report", {**owner, "trial_id": first["trial_id"], "status": "failed", "detail": "품절"})
    second = agent(client, job, "next", owner).json()["item"]
    agent(client, job, "report", {**owner, "trial_id": second["trial_id"], "status": "blocked", "detail": "필수 동의"})
    retryable = client.get("/api/trials/executions").json()["execution"]["retryable"]
    assert [(r["trial_id"], r["status"]) for r in retryable] == [(body["ids"][0], "failed"), (body["ids"][1], "blocked")]
    response = resume(client, job, retry_ids=[body["ids"][0], body["ids"][1]])
    assert response.status_code == 201, response.text
    items = response.json()["items"]
    assert [i["trial_id"] for i in items] == body["ids"]
    assert [i["previous_status"] for i in items] == ["failed", "new", "new"]


def test_applied_and_expired_trials_are_dropped(client):
    body = ready(client, 3)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    agent(client, job, "preflight-failed", {**owner, "detail": "Aside 꺼짐"})
    with SessionLocal() as session:
        session.get(models.Trial, body["ids"][0]).status = "applied"
        session.get(models.Trial, body["ids"][1]).apply_end = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    response = resume(client, job)
    assert response.status_code == 201, response.text
    assert [i["trial_id"] for i in response.json()["items"]] == [body["ids"][2]]
    assert response.json()["message"] == "마감이 지난 1개는 빼고 신청해요 · 1개는 이미 신청했거나 신청할 수 없어 뺐어요"


def test_all_expired_resume_is_422(client):
    body = ready(client, 2)
    client.post("/api/trials/executions", json=body)
    job, owner = claim(client)
    agent(client, job, "preflight-failed", {**owner, "detail": "Aside 꺼짐"})
    with SessionLocal() as session:
        for trial_id in body["ids"]:
            session.get(models.Trial, trial_id).apply_end = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    response = resume(client, job)
    assert response.status_code == 422 and "마감" in response.json()["detail"]


def test_nothing_left_is_422_and_old_job_untouched(client):
    job, ids, _ = stopped_job(client, count=2)
    response = resume(client, job)
    assert response.status_code == 422 and response.json()["detail"] == "이어서 할 상품이 없어요"
    with SessionLocal() as session:
        assert session.get(models.TrialExecution, job).status == "needs_review"


def test_confirmation_idempotency_and_other_account(client):
    job, ids, _ = stopped_job(client)
    assert resume(client, job, confirmed=False).status_code == 422
    request_id = uuid4().hex
    first = resume(client, job, request_id=request_id)
    assert first.status_code == 201
    again = resume(client, job, request_id=request_id)  # 응답 유실 후 같은 요청
    assert again.status_code == 201 and again.json()["id"] == request_id
    with SessionLocal() as session:
        other = models.User(username="resume_other", display_name="다른 사람", password_hash="")  # 잠금 해제 모드 유지
        session.add(other)
        session.commit()
        other_job = models.TrialExecution(id=uuid4().hex, owner_id=other.id, items=[], status="needs_review",
                                          active_slot=1)
        session.add(other_job)
        session.commit()
        other_id, other_job_id = other.id, other_job.id
    try:
        assert resume(client, other_job_id).status_code == 404
        assert resume(client, "0" * 32).status_code == 404
    finally:
        with SessionLocal() as session:
            session.execute(delete(models.TrialExecution).where(models.TrialExecution.owner_id == other_id))
            session.execute(delete(models.User).where(models.User.id == other_id))
            session.commit()


def test_resume_reads_current_settings_and_keeps_old_delays(client):
    body = ready(client, 2)
    created = client.post("/api/trials/executions", json={**body, "delay_min_seconds": 3, "delay_max_seconds": 7})
    assert created.json()["apply_consent"] is False
    client.post(f"/api/trials/executions/{body['request_id']}/cancel")  # 대기 중 취소: 전부 pending
    saved = client.put("/api/trials/settings", json={"apply_consent": True, "delivery_request": "경비실에 맡겨 주세요",
                                                      "option_criteria": "상의 M"})
    assert saved.status_code == 200, saved.text
    response = resume(client, body["request_id"])
    assert response.status_code == 201, response.text
    new = response.json()
    assert new["apply_consent"] is True and new["delivery_request"] == "경비실에 맡겨 주세요"
    assert new["option_criteria"] == "상의 M"
    assert (new["delay_min_seconds"], new["delay_max_seconds"]) == (3, 7)
    job, owner = claim(client)
    assert agent(client, job, "next", owner).json()["policy"]["apply_consent"] is True


def test_resume_requires_profile_and_connection(client):
    job, ids, _ = stopped_job(client)
    with SessionLocal() as session:
        session.get(models.TrialAgentConnection, 1).last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.commit()
    assert resume(client, job).status_code == 503
    with SessionLocal() as session:
        assert session.get(models.TrialExecution, job).status == "needs_review"
