"""Aside 줄 나누기(docs/tasks/aside-lanes.md)의 체험단 쪽: 후기 줄 작업은 체험단 claim을 막지 않고,
체험단 줄 안에서는 여전히 하나씩만 준다. 후기 줄 쪽(app/review_agent.py)은 후기 담당 테스트에서 본다."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app import models
from app.db import SessionLocal
from tests.test_trial_after import (  # noqa: F401  (픽스처 재사용)
    AUTH, _me, add_trial, claim_check, client, no_daily_pick, online,
)


def _review_lane_busy():
    """후기 줄이 바쁜 상태: 후기 등록 중(posting) + 후기 가져오기 실행 중(running) + 등록 대기 후기(approved)."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        session.add(models.ProductReview(owner_id=_me(), platform="coupang", status="posting", claimed_at=now))
        session.add(models.ProductReview(owner_id=_me(), platform="coupang", status="approved"))
        session.add(models.ReviewSync(owner_id=_me(), platform="coupang", status="running", active_slot=1, started_at=now))
        session.commit()


def _clear_reviews():
    with SessionLocal() as session:
        for model in (models.ProductReviewPhoto, models.ProductReview, models.ReviewSync):
            session.execute(delete(model))
        session.commit()


def _queue_execution(client, trial_id):
    body = {"ids": [trial_id], "request_id": uuid4().hex, "pilot_confirmed": True,
            "delay_min_seconds": 1, "delay_max_seconds": 1}
    assert client.post("/api/trials/executions", json=body).status_code == 201


@pytest.mark.usefixtures("web_apply_on")
def test_review_lane_work_does_not_block_trial_claims(client):
    _clear_reviews()
    try:
        add_trial(1)  # 결과 확인 대상(신청함)
        new_id = add_trial(2, status="new", options="M")
        online(client)
        _review_lane_busy()
        # 고르기
        assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
        pick = client.post("/api/trials/agent/picks/claim", headers=AUTH).json()
        assert pick["pick"] is not None
        client.post(f"/api/trials/agent/picks/{pick['pick']['id']}/fail", headers=AUTH,
                    json={"claim_token": pick["claim_token"], "detail": "x"})
        # 신청
        _queue_execution(client, new_id)
        claimed = client.post("/api/trials/agent/claim", headers=AUTH).json()
        assert claimed["execution"] is not None
        client.post(f"/api/trials/agent/{claimed['execution']['id']}/preflight-failed", headers=AUTH,
                    json={"claim_token": claimed["claim_token"], "detail": "x"})
        # 결과 확인(등록 대기 후기가 있어도 양보하지 않는다)
        check_id = client.post("/api/trials/checks").json()["id"]
        check, _, _ = claim_check(client)
        assert check is not None and check["id"] == check_id
        with SessionLocal() as session:  # 후기 줄 작업은 그대로
            assert session.query(models.ProductReview).filter_by(status="posting").count() == 1
            assert session.query(models.ReviewSync).filter_by(status="running").count() == 1
    finally:
        _clear_reviews()


@pytest.mark.usefixtures("web_apply_on")
def test_trial_lane_still_runs_one_at_a_time(client):
    _clear_reviews()
    add_trial(1)
    new_id = add_trial(2, status="new", options="M")
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    check, _, _ = claim_check(client)
    assert check["id"] == check_id
    # 결과 확인이 체험단 줄을 쓰는 동안 신청·고르기는 기다린다
    # (신청 작업이 대기 중이면 새 고르기는 409라 고르기를 먼저 만든다)
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    _queue_execution(client, new_id)
    assert client.post("/api/trials/agent/claim", headers=AUTH).json()["execution"] is None
    assert client.post("/api/trials/agent/picks/claim", headers=AUTH).json()["pick"] is None
