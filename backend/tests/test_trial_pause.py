"""체험단 잠시 멈춤(2026-12-03 사용자 결정, app/trials/pause.py, TRIALS_PAUSED).

멈춘 동안 무신사에 닿는 작업(고르기·결과 확인·로그인 확인·신청)을 새로 만들지 않고, 연결기 claim이 대기 작업을 내주지 않는다.
대기 작업은 그대로 남았다가 풀면 이어 간다. 사람이 하는 기록·설정·화면 보기는 그대로다. 실제 메일은 보내지 않는다(reset_logins).
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app import models
from app.config import get_settings
from app.db import SessionLocal
from app.trials import checks, daily, pause
from tests.test_trial_challenge import (  # noqa: F401  (픽스처 재사용)
    add_check, add_due, block_mails, claim_check, report_ok, same_clock,
)
from tests.test_trial_daily import AUTH, claim, client, clock, kst, local_id, settings  # noqa: F401


def set_paused(monkeypatch, value: bool):
    monkeypatch.setattr(get_settings(), "trials_paused", value)


def count(model) -> int:
    with SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def add_candidate(event: int) -> int:
    with SessionLocal() as session:
        trial = models.Trial(owner_id=local_id(), source="musinsa", source_key=str(event), title=f"티셔츠 {event}",
                             url=f"https://www.musinsa.com/preuser/events/{event}", options="사이즈 M")
        session.add(trial)
        session.commit()
        return trial.id


def exec_claim(client):
    return client.post("/api/trials/agent/claim", headers=AUTH).json()["execution"]


def test_default_is_paused():
    """코드 기본값은 켬(서버 .env를 고치지 않고 push만으로 운영이 멈춘다). 테스트는 conftest가 꺼 둔다."""
    assert type(get_settings()).model_fields["trials_paused"].default is True


def test_paused_refuses_user_requests_with_one_message(client, clock, trials_paused_on, web_apply_on):
    add_due(clock)
    ids = [add_candidate(1)]
    status = client.get("/api/trials/executions").json()
    assert status["paused"] is True
    requests = [
        client.post("/api/trials/picks", json={"prompt": "니트"}),
        client.post("/api/trials/checks"),
        client.post("/api/trials/checks", json={"mode": "full"}),
        client.post("/api/trials/checks/login"),  # [다시 로그인했어요]·[체크 통과했어요]
        client.post("/api/trials/executions", json={"ids": ids, "request_id": uuid4().hex, "pilot_confirmed": True}),
    ]
    for response in requests:
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == pause.PAUSED_MESSAGE
    assert count(models.TrialPick) == count(models.TrialCheck) == count(models.TrialExecution) == 0
    # 관리 명령(python -m app.trials.checks start)도 같은 이유로 거절한다
    username = "_local"
    with SessionLocal() as session:
        username = session.get(models.User, local_id()).username
    assert checks.main(["start", "--username", username]) == 1
    assert count(models.TrialCheck) == 0


def test_unpaused_status_says_not_paused(client):
    assert client.get("/api/trials/executions").json()["paused"] is False


def test_queued_jobs_wait_while_paused_and_continue_after(client, clock, monkeypatch, web_apply_on):
    add_due(clock)
    report_ok()
    # 멈추기 전에 만든 대기 작업: 고르기 → 결과 확인 → 신청 순서로(신청이 대기 중이면 새 고르기를 받지 않는다)
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    assert client.post("/api/trials/checks").status_code == 201
    ids = [add_candidate(1)]
    request_id = uuid4().hex
    assert client.post("/api/trials/executions",
                       json={"ids": ids, "request_id": request_id, "pilot_confirmed": True}).status_code == 201

    set_paused(monkeypatch, True)
    for _ in range(3):
        assert exec_claim(client) is None
        assert claim(client)[0] is None
        assert claim_check(client)[0] is None
    # 닫지 않고 그대로 기다린다(웹 신청 꺼짐 정리처럼 preflight_failed로 바꾸지 않음)
    assert client.get("/api/trials/executions").json()["execution"]["status"] == "queued"
    assert client.get("/api/trials/picks/current").json()["pick"]["status"] == "queued"
    assert client.get("/api/trials/checks/current").json()["check"]["status"] == "queued"
    # 연결 상태(heartbeat)는 그대로
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
    assert client.get("/api/trials/executions").json()["connected"] is True

    set_paused(monkeypatch, False)
    job = exec_claim(client)
    assert job is not None and job["id"] == request_id


def test_paused_makes_no_auto_jobs_and_sends_no_block_mail(client, clock, monkeypatch, reset_logins, trials_paused_on):
    settings(client, auto_pick_prompt="블랙 니트")
    add_due(clock)
    report_ok()
    # 연결기 재시작으로 닫힌 자동 확인(평소엔 바로 다시 만든다)과 30시간 전 확인: 매일·재시작 뒤 다시 만들기 둘 다 대상
    add_check(clock, "failed", {"mode": "incremental", "restarted": True}, minutes_ago=60 * 30)
    clock["at"] = kst(18, 9, 30)  # 자동 고르기 시각(09시) 지남
    for _ in range(3):
        assert claim(client)[0] is None
        assert claim_check(client)[0] is None
        assert exec_claim(client) is None
        clock["at"] += timedelta(hours=1)
    with SessionLocal() as session:
        assert checks.ensure_daily(session) == 0
        assert daily.ensure_daily_pick(session) == 0
        user = session.get(models.User, local_id())
        assert checks.catchup_jobs(session, user.id) == []
    assert count(models.TrialPick) == 0
    assert count(models.TrialCheck) == 1  # 넣어 둔 것 하나뿐
    # 화면의 '다음 자동' 시각도 없다(멈춤 문구로 바꿔 보인다)
    assert client.get("/api/trials/daily").json()["next_daily_at"] is None
    assert client.get("/api/trials/checks/current").json()["next_daily_at"] is None
    # 새 작업이 없으니 보안 확인 막힘 메일도 없다
    assert block_mails(reset_logins) == []

    # 풀면 다음 claim에 바로 만든다
    monkeypatch.setattr(get_settings(), "trials_paused", False)
    pick, _ = claim(client)
    assert pick is not None and pick["prompt"] == "블랙 니트"


def test_manual_records_settings_and_home_work_while_paused(client, clock, trials_paused_on):
    add_due(clock)
    with SessionLocal() as session:
        trial_id = session.scalar(select(models.Trial.id).where(models.Trial.owner_id == local_id()))
    # 체험단 설정 저장, [선정됐어요], 받은 날, 목록 보기
    assert settings(client, auto_check=True, option_criteria="M")["option_criteria"] == "M"
    assert client.patch(f"/api/trials/{trial_id}", json={"status": "selected"}).status_code == 200
    assert client.patch(f"/api/trials/{trial_id}", json={"status": "received"}).json()["received_at"]
    assert client.get("/api/trials").status_code == 200
    # 홈: 발표 지난 신청은 결과 확인 대신 당첨 알림 → [선정됐어요] 안내
    with SessionLocal() as session:
        session.add(models.Trial(owner_id=local_id(), source="musinsa", source_key="902", title="셔츠", status="applied",
                                 url="https://www.musinsa.com/preuser/events/902",
                                 announce_at=clock["at"] - timedelta(days=1)))
        session.commit()
    home = client.get("/api/home/trials").json()
    todo = next(t for t in home["todos"] if t["key"] == "trials-announced")
    assert "잠시 멈췄어요" in todo["detail"] and todo["action"] == "보기"
    new_today = next(s for s in home["stats"] if s["key"] == "new_today")
    assert new_today["value"] is None and new_today["note"] == "잠시 멈춤"


@pytest.mark.parametrize("route", ["/api/trials/agent/picks/claim", "/api/trials/agent/checks/claim"])
def test_paused_claim_still_needs_connected_agent(client, trials_paused_on, route):
    """멈춤이어도 claim의 인증·연결 확인 순서는 그대로다(연결기는 평소처럼 쉬며 기다린다)."""
    assert client.post(route).status_code in (401, 403)
    assert client.post(route, headers=AUTH).status_code == 200
