"""체험단 무신사 로그인 상태(docs/tasks/login-state.md 체험단 1~5): 상태 보고, 멈춤, [다시 로그인했어요], 배너 기준, 자동 고르기 알림.

실제 메일은 보내지 않는다(conftest의 reset_logins가 logins.dispatch를 바꿔 끼우고 보낸 것을 모은다).
"""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app import logins, models
from app.db import SessionLocal
from app.trials import checks
from tests.test_trial_agent_bridge import ClientApi, aside_out, bridge, fake_aside
from tests.test_trial_daily import (  # noqa: F401  (픽스처 재사용)
    AUTH, cand, claim, client, clock, kst, local_id, settings, submit,
)


@pytest.fixture(autouse=True)
def no_checks():
    """test_trial_daily의 client는 결과 확인 작업을 비우지 않는다. 앞 테스트의 확인 작업이 남아 막지 않게."""
    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.TrialCheck))
            session.commit()
    wipe()
    yield
    wipe()


def musinsa(client):
    return next(i for i in client.get("/api/logins").json()["items"] if i["service"] == "musinsa")


def report(ok, detail="테스트"):
    with SessionLocal() as session:
        logins.report(session, local_id(), logins.MUSINSA, ok, detail)
        session.commit()


def subjects(sent):
    return [subject for subject, _, _ in sent]


def add_applied():
    with SessionLocal() as session:
        trial = models.Trial(owner_id=local_id(), source="musinsa", source_key="701",
                             url="https://www.musinsa.com/preuser/events/701", title="니트", status="applied")
        session.add(trial)
        session.commit()
        return trial.id


# ---------------------------------------------------------------- 1. 상태 보고

def test_pick_answer_reports_login_and_daily_pick_mails_once(client, clock, reset_logins):
    sent = reset_logins
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    done = submit(client, pick["id"], token, [cand(1)], scanned_ids=["1", "2"], logged_in=False)
    assert "무신사 로그인이 풀려 있었어요" in done["message"] and done["result"]["logged_in"] is False
    assert musinsa(client)["state"] == "lost"
    assert "무신사 로그인이 풀렸어요" in subjects(sent)[0]
    daily_mails = [s for s in subjects(sent) if s.startswith("체험단 자동 고르기")]
    assert daily_mails == ["체험단 자동 고르기 · 처음 기록이라 새로 올라온 수는 내일부터 나와요 · 열려 있는 전체 2건 중 1건 골랐어요"]

    # 수동 고르기(로그인 풀림에도 할 수 있음)로 다시 확인되면 풀림이 풀린다. 수동 고르기는 알림 메일을 보내지 않는다
    client.post("/api/trials/picks", json={"prompt": "셔츠"})
    manual, token = claim(client)
    submit(client, manual["id"], token, [cand(3)], logged_in=True)
    assert musinsa(client)["state"] == "ok"
    assert any("다시 확인됨" in s for s in subjects(sent))
    assert len([s for s in subjects(sent) if s.startswith("체험단 자동 고르기")]) == 1


def test_daily_pick_failure_mails_reason_and_keeps_login_state(client, clock, reset_logins):
    sent = reset_logins
    report(True)
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    client.post(f"/api/trials/agent/picks/{pick['id']}/fail", headers=AUTH,
                json={"claim_token": token, "detail": "Aside 실행 실패: 시간 초과"})
    assert musinsa(client)["state"] == "ok"  # 실행 실패는 로그인 판단 못 함(None)
    mail = [(s, t) for s, t, _ in sent if s == "체험단 자동 고르기 실패"]
    assert len(mail) == 1 and "시간 초과" in mail[0][1]


def _start_job(client):
    with SessionLocal() as session:
        trial = models.Trial(owner_id=local_id(), source="musinsa", source_key="801", title="니트",
                             url="https://www.musinsa.com/preuser/events/801", options="M")
        session.add(trial)
        session.commit()
        trial_id = trial.id
    body = {"ids": [trial_id], "request_id": uuid4().hex, "pilot_confirmed": True,
            "delay_min_seconds": 1, "delay_max_seconds": 1}
    return client.post("/api/trials/executions", json=body)


@pytest.mark.usefixtures("web_apply_on")
def test_apply_reports_login_ok_on_first_item_and_lost_on_login_block(client):
    assert _start_job(client).status_code == 201
    claimed = client.post("/api/trials/agent/claim", headers=AUTH).json()
    job, owner = claimed["execution"], {"claim_token": claimed["claim_token"]}
    item = client.post(f"/api/trials/agent/{job['id']}/next", headers=AUTH, json=owner).json()["item"]
    assert musinsa(client)["state"] == "ok"  # 시작 전 점검을 통과해야 첫 상품을 받으러 온다
    client.post(f"/api/trials/agent/{job['id']}/report", headers=AUTH,
                json={**owner, "trial_id": item["trial_id"], "status": "blocked", "detail": "로그인 화면이 나와 멈췄어요"})
    assert musinsa(client)["state"] == "lost"


@pytest.mark.usefixtures("web_apply_on")
def test_preflight_and_check_failures_report_by_login_flag(client):
    assert _start_job(client).status_code == 201
    claimed = client.post("/api/trials/agent/claim", headers=AUTH).json()
    owner = {"claim_token": claimed["claim_token"]}
    client.post(f"/api/trials/agent/{claimed['execution']['id']}/preflight-failed", headers=AUTH,
                json={**owner, "detail": "시작 전 점검 실패(Aside 실행 실패): 시간 초과"})
    assert musinsa(client)["state"] == "unknown"  # 실행 실패는 판단 못 함
    # 결과 확인이 로그인 화면에서 멈춤(연결기가 login=false)
    add_applied()
    check_id = client.post("/api/trials/checks").json()["id"]
    data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    client.post(f"/api/trials/agent/checks/{check_id}/fail", headers=AUTH,
                json={"claim_token": data["claim_token"], "message": "응모 내역을 읽지 못함(로그인·인증 확인 필요)",
                      "login": False})
    assert musinsa(client)["state"] == "lost"


# ---------------------------------------------------------------- 2. 멈춤

@pytest.mark.usefixtures("web_apply_on")
def test_lost_pauses_auto_pick_and_apply_but_manual_pick_is_allowed(client, clock):
    report(False, "로그인 화면")
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 30)
    assert claim(client)[0] is None  # 자동 고르기를 만들지 않는다
    news = client.get("/api/trials/daily").json()
    assert news["login_lost"] is True and news["next_daily_at"] is None
    response = _start_job(client)
    assert response.status_code == 409 and "무신사 로그인이 풀렸어요" in response.json()["detail"]
    assert client.post("/api/trials/picks", json={"prompt": "셔츠"}).status_code == 201


def test_lost_pauses_daily_check_and_recovery_runs_it_right_away(client):
    """T3: 로그인 때문에 실패한 자동 확인 뒤 다시 로그인이 확인되면 24시간을 기다리지 않는다."""
    add_applied()
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    with SessionLocal() as session:
        session.add(models.TrialCheck(owner_id=local_id(), status="failed", trigger="daily", result={"mode": "incremental"},
                                      message="확인하지 못했어요: 로그인", created_at=past, updated_at=past, finished_at=past))
        session.commit()
    report(False)
    with SessionLocal() as session:
        assert checks.ensure_daily(session) == 0  # 풀린 동안 만들지 않음
    report(True)
    with SessionLocal() as session:
        assert checks.ensure_daily(session) == 1  # 다시 확인되자 바로


# ---------------------------------------------------------------- 3. [다시 로그인했어요]

def test_login_check_job_recovers_and_daily_pick_resumes(client, clock, reset_logins):
    sent = reset_logins
    settings(client, auto_pick_prompt="블랙 니트")
    report(False, "로그인 화면")
    clock["at"] = kst(17, 9, 30)
    assert claim(client)[0] is None

    created = client.post("/api/trials/checks/login")
    assert created.status_code == 201 and created.json()["trigger"] == "login"
    assert client.post("/api/trials/checks/login").json()["id"] == created.json()["id"]  # 이미 확인 중
    assert client.get("/api/trials/checks/current").json()["check"] is None  # 결과 확인 패널에는 안 보임
    data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    assert data["check"]["mode"] == "login" and data["check"]["trials"] == []
    out = client.post(f"/api/trials/agent/checks/{data['check']['id']}/result", headers=AUTH,
                      json={"claim_token": data["claim_token"], "items": [], "logged_in": True, "message": "응모 내역 보임"})
    assert out.json()["check"]["status"] == "done" and "확인됐어요" in out.json()["check"]["message"]
    status = client.get("/api/trials/checks/login").json()
    assert status["state"] == "ok" and status["check"]["status"] == "done"
    assert any("다시 확인됨" in s for s in subjects(sent))
    pick, _ = claim(client)  # 미뤄진 자동 고르기를 바로 만든다
    assert pick is not None


def test_login_check_still_logged_out_or_unclear(client):
    report(False)
    for body, state, status in (({"items": [], "logged_in": False}, "lost", "failed"),):
        check_id = client.post("/api/trials/checks/login").json()["id"]
        data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
        out = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH,
                          json={"claim_token": data["claim_token"], **body}).json()["check"]
        assert out["status"] == status and "아직 로그인 화면" in out["message"]
        assert musinsa(client)["state"] == state
    # Aside 실행 실패(판단 못 함)는 상태를 바꾸지 않는다
    check_id = client.post("/api/trials/checks/login").json()["id"]
    data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    out = client.post(f"/api/trials/agent/checks/{check_id}/fail", headers=AUTH,
                      json={"claim_token": data["claim_token"], "message": "Aside 응답 시간 초과"}).json()["check"]
    assert out["message"].startswith("로그인 확인 실패") and musinsa(client)["state"] == "lost"


def test_connector_login_check_reads_only_and_posts_answer(client, monkeypatch):
    report(False)
    check_id = client.post("/api/trials/checks/login").json()["id"]
    data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    calls = fake_aside(monkeypatch, [aside_out(json.dumps({"logged_in": True, "detail": "응모 내역 보임"}))])
    result = bridge.run_check_job(ClientApi(client), data["check"], data["claim_token"], "aside.exe", "test-profile")
    assert result == "done" and len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("--timeout") + 1] == "2m" and argv[argv.index("--profile") + 1] == "test-profile"
    prompt = argv[-1]
    assert "로그인 시도, 아이디·비밀번호 입력" in prompt and bridge.trial_prompts.MUSINSA_APPLIED_URL in prompt
    assert musinsa(client)["state"] == "ok"
    assert client.get("/api/trials/checks/login").json()["check"]["id"] == check_id


def test_pick_prompt_asks_login_state_without_logging_in():
    text = bridge.pick_prompt({"id": 1, "prompt": "니트", "max_count": 10})
    assert '"logged_in":true' in text and "로그인하지 말고" in text
