"""무신사 보안 확인 막힘(2026-11-27 사용자 결정, app/trials/blocked.py): 조르지 않기와 [체크 통과했어요]로 몰아 하기.

시계는 daily.now(고르기)와 check_common.now(결과 확인: checks와 거기서 나눈 모듈이 모두 이 시계를 본다)를 같은 가짜 시계로 바꾼다. 실제 메일은 보내지 않는다(reset_logins).
"""

import json
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app import logins, models
from app.db import SessionLocal
from app.trials import blocked, check_common, checks, daily, picks
from tests.test_trial_agent_bridge import ClientApi, aside_out, bridge, fake_aside
from tests.test_trial_daily import (  # noqa: F401  (픽스처 재사용)
    AUTH, cand, claim, client, clock, kst, local_id, settings, submit,
)


@pytest.fixture(autouse=True)
def same_clock(monkeypatch, clock):
    monkeypatch.setattr(check_common, "now", lambda: clock["at"])

    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.TrialCheck))
            session.commit()
    wipe()
    yield
    wipe()


def tick(clock, minutes=1):
    clock["at"] = clock["at"] + timedelta(minutes=minutes)


def state():
    with SessionLocal() as session:
        row = logins.get(session, local_id(), logins.MUSINSA)
        return row.state if row else models.LOGIN_UNKNOWN


def is_blocked():
    with SessionLocal() as session:
        return blocked.is_blocked(session, local_id())


def block_mails(sent):
    return [m for m in sent if m[0] == blocked.MAIL_SUBJECT]


def report_ok():
    with SessionLocal() as session:
        logins.report(session, local_id(), logins.MUSINSA, True, "테스트")
        session.commit()


def add_due(clock):
    with SessionLocal() as session:
        trial = models.Trial(owner_id=local_id(), source="musinsa", source_key="901", title="니트", status="applied",
                             url="https://www.musinsa.com/preuser/events/901", announce_at=clock["at"] - timedelta(days=1))
        session.add(trial)
        session.commit()


def add_check(clock, status, result, minutes_ago=60, trigger="daily"):
    at = clock["at"] - timedelta(minutes=minutes_ago)
    with SessionLocal() as session:
        session.add(models.TrialCheck(owner_id=local_id(), status=status, trigger=trigger, result=result,
                                      message="", created_at=at, updated_at=at, finished_at=at))
        session.commit()


def fail_pick(client, pick_id, token, challenge=True):
    return client.post(f"/api/trials/agent/picks/{pick_id}/fail", headers=AUTH, json={
        "claim_token": token, "detail": "무신사 보안 확인(사람인지 확인)에서 멈춤: 체크박스", "challenge": challenge,
    }).json()["pick"]


def claim_check(client):
    data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    return data["check"], {"claim_token": data.get("claim_token", "")}


def login_check(client, clock, body):
    """[체크 통과했어요]: 로그인 확인 작업을 만들고 연결기 답을 보낸다."""
    assert client.post("/api/trials/checks/login").status_code == 201
    check, owner = claim_check(client)
    assert check["mode"] == "login"
    tick(clock)
    path = "fail" if body.pop("_fail", False) else "result"
    return client.post(f"/api/trials/agent/checks/{check['id']}/{path}", headers=AUTH,
                       json={**owner, "items": [], **body}).json()["check"]


# ---------------------------------------------------------------- 막힘 판정

def test_blocked_starts_on_challenge_and_each_success_clears_it(client, clock, reset_logins):
    add_due(clock)
    assert not is_blocked()
    add_check(clock, "failed", {"mode": "incremental", "challenge": True}, minutes_ago=30)
    assert is_blocked()
    status = client.get("/api/trials/checks/login").json()
    assert status["challenge_blocked"] is True and status["challenge_since"]
    # 보안 확인이 아닌 실패는 막힘을 시작하지도 풀지도 않는다
    add_check(clock, "failed", {"mode": "incremental"}, minutes_ago=20)
    assert is_blocked()
    # 결과 확인 done이 풀어 준다
    add_check(clock, "done", {"mode": "incremental"}, minutes_ago=10)
    assert not is_blocked()
    # 고르기 보안 확인 실패로 다시 막히고, 고르기 done이 풀어 준다
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    fail_pick(client, pick["id"], token)
    assert is_blocked()
    tick(clock)
    client.post("/api/trials/picks", json={"prompt": "셔츠"})
    pick, token = claim(client)
    submit(client, pick["id"], token, [cand(1)])
    assert not is_blocked()
    # 로그인 확인이 보안 확인을 보면 막히고(메일은 없음), 로그인됨이면 풀린다
    tick(clock)
    out = login_check(client, clock, {"_fail": True, "challenge": True, "message": "보안 확인 화면에서 멈춤"})
    assert out["status"] == "failed" and checks.LOGIN_CHALLENGE_MESSAGE in out["message"]
    assert is_blocked() and block_mails(reset_logins) == [block_mails(reset_logins)[0]]
    tick(clock)
    login_check(client, clock, {"logged_in": True, "message": "응모 내역 보임"})
    assert not is_blocked()


# ---------------------------------------------------------------- 조르지 않기

def test_blocked_pauses_daily_check_and_daily_pick_but_manual_still_works(client, clock, reset_logins):
    settings(client, auto_pick_prompt="블랙 니트")
    add_due(clock)
    report_ok()
    add_check(clock, "failed", {"mode": "incremental", "challenge": True}, minutes_ago=60 * 30)  # 30시간 전
    with SessionLocal() as session:
        assert checks.ensure_daily(session) == 0
    assert claim(client)[0] is None  # 자동 고르기도 만들지 않는다
    news = client.get("/api/trials/daily").json()
    assert news["challenge_blocked"] is True and news["next_daily_at"] is None
    assert client.get("/api/trials/checks/current").json()["next_daily_at"] is None
    # 수동 [고르기]·[결과 확인]은 누를 수 있다. 실패해도 메일은 없다(이미 막힌 동안)
    assert client.post("/api/trials/picks", json={"prompt": "셔츠"}).status_code == 201
    pick, token = claim(client)
    assert pick["prompt"] == "셔츠"
    tick(clock)
    fail_pick(client, pick["id"], token)
    assert client.post("/api/trials/checks").status_code == 201
    assert reset_logins == []
    assert state() == models.LOGIN_OK


def test_daily_pick_challenge_keeps_login_no_retry_and_mails_once(client, clock, reset_logins):
    sent = reset_logins
    report_ok()
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    out = fail_pick(client, pick["id"], token)
    assert out["status"] == "failed" and "[체크 통과했어요]" in out["message"] and out["result"]["challenge"] is True
    assert state() == models.LOGIN_OK
    assert len(block_mails(sent)) == 1
    assert not [m for m in sent if m[0] == "체험단 자동 고르기 실패"]  # 고르기 실패 알림 대신 막힘 메일 한 통
    with SessionLocal() as session:
        user = session.get(models.User, local_id())
        from app.trials import daily, settings as trial_settings
        assert daily.next_daily_pick_at(session, user, trial_settings.get_row(session, user.id)) is None
    tick(clock, 120)  # 1시간 뒤 다시 하기 없음
    assert claim(client)[0] is None
    clock["at"] = kst(18, 9, 30)  # 다음 날도 막힌 동안은 만들지 않고 메일도 없다
    assert claim(client)[0] is None
    assert len(block_mails(sent)) == 1


# ---------------------------------------------------------------- [체크 통과했어요]

def test_login_check_challenge_answer_keeps_login_and_block(client, clock, reset_logins, monkeypatch):
    add_due(clock)
    report_ok()
    add_check(clock, "failed", {"mode": "incremental", "challenge": True})
    # 새 연결기: 지시문이 보안 확인을 구분해 challenge로 답한다 → fail(challenge)
    assert client.post("/api/trials/checks/login").status_code == 201
    check, owner = claim_check(client)
    tick(clock)
    calls = fake_aside(monkeypatch, [aside_out(json.dumps({"logged_in": None, "challenge": True, "detail": "체크박스"}))])
    assert bridge.run_check_job(ClientApi(client), check, owner["claim_token"], "aside.exe", "test-profile") == "failed"
    prompt = calls[0][-1]
    assert '"challenge": true' in prompt and "아무것도 누르지 말고" in prompt
    status = client.get("/api/trials/checks/login").json()
    assert status["check"]["status"] == "failed" and checks.LOGIN_CHALLENGE_MESSAGE in status["check"]["message"]
    assert status["challenge_blocked"] is True and state() == models.LOGIN_OK
    # 예전 연결기: 보안 확인 화면을 logged_in=false로 답해도 로그인 풀림으로 처리하지 않는다
    tick(clock)
    out = login_check(client, clock, {"logged_in": False, "message": "Cloudflare 사람인지 확인 화면"})
    assert out["status"] == "failed" and checks.LOGIN_CHALLENGE_MESSAGE in out["message"]
    assert state() == models.LOGIN_OK and is_blocked()
    assert block_mails(reset_logins) == []  # 로그인 확인의 보안 확인 답은 메일을 보내지 않는다


def test_login_check_pass_runs_backlog_right_away_in_order(client, clock, reset_logins):
    sent = reset_logins
    settings(client, auto_pick_prompt="블랙 니트")
    add_due(clock)
    report_ok()
    clock["at"] = kst(17, 10, 0)
    # 1시간 전 자동 결과 확인이 보안 확인에 막힘(24시간이 안 지남) → 그 뒤 자동 고르기·결과 확인을 쉰다
    add_check(clock, "failed", {"mode": "incremental", "challenge": True}, minutes_ago=60)
    assert claim(client)[0] is None and claim_check(client)[0] is None
    tick(clock, 5)
    out = login_check(client, clock, {"logged_in": True, "message": "응모 내역 보임"})
    assert out["status"] == "done"
    assert out["message"].startswith("확인됐어요. 밀린 일을 이어서 돌려요: 고르기 · 결과 확인")
    assert not is_blocked()
    # 다음 claim에서 바로: 고르기 먼저(결과 확인은 고르기가 끝날 때까지 기다림)
    pick, token = claim(client)
    assert pick is not None
    with SessionLocal() as session:
        assert session.get(models.TrialPick, pick["id"]).trigger == "daily"
    assert claim_check(client)[0] is None
    tick(clock)
    submit(client, pick["id"], token, [cand(1)])
    check, _ = claim_check(client)
    assert check is not None and check["trigger"] == "daily" and check["mode"] == "incremental"
    assert block_mails(sent) == []


def test_catch_up_pick_blocked_again_stops_the_check_and_mails_again(client, clock, reset_logins):
    sent = reset_logins
    report_ok()
    settings(client, auto_pick_prompt="블랙 니트")
    add_due(clock)
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)  # 오늘 자동 고르기가 보안 확인에 막힘
    fail_pick(client, pick["id"], token)
    assert len(block_mails(sent)) == 1 and claim_check(client)[0] is None
    tick(clock, 30)
    out = login_check(client, clock, {"logged_in": True})
    assert "고르기" in out["message"]
    tick(clock)
    again, token = claim(client)  # 오늘 고르기가 보안 확인으로 실패했어도 다시 만든다
    assert again is not None and again["id"] != pick["id"]
    tick(clock)
    fail_pick(client, again["id"], token)  # 또 막힘 → 결과 확인은 만들지 않는다
    assert is_blocked() and claim_check(client)[0] is None
    assert len(block_mails(sent)) == 2  # 풀렸다가 다시 막혀서 한 번 더
    with SessionLocal() as session:
        assert not session.scalars(select(models.TrialCheck).where(models.TrialCheck.trigger == "daily")).first()


# ---------------------------------------------------------------- 지시문

def test_prompts_stop_at_challenge_without_clicking():
    pick = bridge.pick_prompt({"id": 1, "prompt": "니트", "max_count": 10})
    assert '"blocked_reason":"challenge"' in pick and "체크박스를 포함해 아무것도 누르지 말고" in pick
    login = bridge.login_check_prompt()
    assert '"challenge": true' in login and "체크박스를 포함해 아무것도 누르지 말고" in login
    assert "로그인 화면이 아닙니다" in login


def test_connector_pick_challenge_answer_posts_challenge_failure(client, clock, reset_logins, monkeypatch):
    report_ok()
    client.post("/api/trials/picks", json={"prompt": "니트"})
    data = client.post("/api/trials/agent/picks/claim", headers=AUTH).json()
    fake_aside(monkeypatch, [aside_out(json.dumps({"blocked_reason": "challenge", "logged_in": None, "candidates": [],
                                                   "note": "보안 확인 화면에서 멈춤"}))])
    assert bridge.run_pick_job(ClientApi(client), data["pick"], data["claim_token"], "aside.exe") == "failed"
    with SessionLocal() as session:
        row = session.get(models.TrialPick, data["pick"]["id"])
        assert row.status == "failed" and row.result.get("challenge") is True
    assert is_blocked() and state() == models.LOGIN_OK


# ---------------------------------------------------------------- 아무것도 못 읽은 '성공'(2026-12-02)

def submit_check(client, check, owner, **body):
    return client.post(f"/api/trials/agent/checks/{check['id']}/result", headers=AUTH,
                       json={**owner, "items": [], **body}).json()


def test_empty_check_result_fails_and_keeps_block_and_login(client, clock, reset_logins):
    add_due(clock)
    report_ok()
    add_check(clock, "failed", {"mode": "incremental", "challenge": True}, minutes_ago=30)
    assert is_blocked()
    assert client.post("/api/trials/checks").status_code in (200, 201)  # 수동은 막힌 동안에도 된다
    check, owner = claim_check(client)
    tick(clock)
    with SessionLocal() as session:
        before = logins.get(session, local_id(), logins.MUSINSA).detail
    out = submit_check(client, check, owner, message="화면이 비어 있음")
    assert out["accepted"] is True and out["check"]["status"] == "failed"
    assert out["check"]["message"].startswith(checks.NOTHING_READ_MESSAGE) and "화면이 비어 있음" in out["check"]["message"]
    with SessionLocal() as session:
        row = session.get(models.TrialCheck, check["id"])
        assert row.result.get("nothing_read") is True and not row.result.get("challenge")
        assert logins.get(session, local_id(), logins.MUSINSA).detail == before  # '응모 내역을 읽음'으로 기록하지 않는다
    assert is_blocked() and state() == models.LOGIN_OK and block_mails(reset_logins) == []
    # 응답 유실로 같은 답을 다시 보내도 그대로(409 아님)
    again = submit_check(client, check, owner, message="화면이 비어 있음")
    assert again["accepted"] is True and again["check"]["status"] == "failed"
    # 탭 숫자가 틀린 형식뿐이어도 읽은 것이 없다
    tick(clock)
    client.post("/api/trials/checks")
    check, owner = claim_check(client)
    tick(clock)
    assert submit_check(client, check, owner, tab_counts={"엉뚱": 3})["check"]["status"] == "failed"
    assert is_blocked()


def test_check_result_with_tab_counts_only_is_success_and_clears_block(client, clock, reset_logins):
    add_due(clock)
    report_ok()
    add_check(clock, "failed", {"mode": "incremental", "challenge": True}, minutes_ago=30)
    client.post("/api/trials/checks")
    check, owner = claim_check(client)
    tick(clock)
    out = submit_check(client, check, owner, tab_counts={"전체": 1, "신청": 1, "당첨": 0, "종료": 0})
    assert out["check"]["status"] == "done"
    assert not is_blocked() and state() == models.LOGIN_OK


def test_empty_pick_result_fails_like_a_plain_failure_and_keeps_block(client, clock, reset_logins):
    sent = reset_logins
    report_ok()
    settings(client, auto_pick_prompt="블랙 니트")
    add_check(clock, "failed", {"mode": "incremental", "challenge": True}, minutes_ago=30)
    assert is_blocked()
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    tick(clock)
    out = submit(client, pick["id"], token, [], scanned=0, note="목록이 비어 보임")
    assert out["status"] == "failed" and out["message"].startswith(picks.NOTHING_READ_MESSAGE)
    assert out["result"].get("nothing_read") is True and not out["result"].get("challenge")
    assert is_blocked() and state() == models.LOGIN_OK and block_mails(sent) == []
    assert submit(client, pick["id"], token, [])["status"] == "failed"  # 다시 보내도 그대로
    # 본 번호나 훑은 수가 있으면(후보 0개) 성공이고 막힘이 풀린다
    tick(clock)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    tick(clock)
    assert submit(client, pick["id"], token, [], scanned_ids=["50113"])["status"] == "done"
    assert not is_blocked()


def test_empty_daily_pick_notifies_and_retries_like_plain_failure(client, clock, reset_logins):
    sent = reset_logins
    report_ok()
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    assert pick is not None
    tick(clock)
    assert submit(client, pick["id"], token, [])["status"] == "failed"
    assert [m for m in sent if m[0] == "체험단 자동 고르기 실패"] and block_mails(sent) == []
    assert not is_blocked()
    with SessionLocal() as session:
        row = session.get(models.TrialPick, pick["id"])
        assert daily.retry_at(session, [row]) is not None  # 1시간 뒤 다시 하기는 일반 실패와 같다


# ---------------------------------------------------------------- 연결기 판정 한 곳(classify_block)

def test_challenge_regex_is_the_same_on_server_and_connector():
    assert bridge.CHECK_CHALLENGE_RE.pattern == checks.CHALLENGE_RE.pattern
    assert bridge.CHECK_CHALLENGE_RE.flags == checks.CHALLENGE_RE.flags


def test_classify_block_rules():
    yes, no = "challenge", ""
    assert bridge.classify_block({"blocked_reason": "challenge", "candidates": []}) == yes
    assert bridge.classify_block({"challenge": True, "logged_in": None}, login_check=True) == yes
    assert bridge.classify_block({"status": "blocked", "note": "Cloudflare 화면"}) == yes
    assert bridge.classify_block({"status": "blocked", "blocked_reason": "login", "note": "로그인 화면"}) == no
    assert bridge.classify_block({"logged_in": False, "detail": "사람인지 확인 체크박스"}, login_check=True) == yes
    assert bridge.classify_block({"logged_in": False, "detail": "로그인 화면"}, login_check=True) == no
    # 읽기에 성공한 답은 메모에 낱말이 있어도 막힘이 아니다
    assert bridge.classify_block({"status": "ok", "items": [], "note": "보안 확인 없이 읽음"}) == no
    assert bridge.classify_block({"logged_in": True, "detail": "보안 확인 뒤 응모 내역 보임"}, login_check=True) == no
    assert bridge.classify_block({"logged_in": False, "candidates": [], "note": "캡차는 없었음"}) == no  # 고르기 답
    assert bridge.classify_block({"challenge": "true"}) == no and bridge.classify_block(None) == no


def test_connector_uses_one_rule_for_check_pick_and_login(client, clock, reset_logins, monkeypatch):
    add_due(clock)
    report_ok()
    api = ClientApi(client)
    # 결과 확인: blocked_reason 없이 메모만 있어도, status 없이 blocked_reason만 있어도 보안 확인
    for answer in ({"status": "blocked", "items": [], "note": "사람인지 확인 체크박스"},
                   {"blocked_reason": "challenge", "note": "멈춤"}):
        client.post("/api/trials/checks")
        check, owner = claim_check(client)
        tick(clock)
        fake_aside(monkeypatch, [aside_out(json.dumps(answer))])
        assert bridge.run_check_job(api, check, owner["claim_token"], "aside.exe", "test-profile") == "failed"
        with SessionLocal() as session:
            assert session.get(models.TrialCheck, check["id"]).result.get("challenge") is True
        tick(clock)
    # 로그인 확인: challenge 칸 없이 logged_in=false + 메모여도 보안 확인(로그인 풀림으로 보내지 않는다)
    assert client.post("/api/trials/checks/login").status_code == 201
    check, owner = claim_check(client)
    tick(clock)
    fake_aside(monkeypatch, [aside_out(json.dumps({"logged_in": False, "detail": "Cloudflare 보안 확인 화면"}))])
    assert bridge.run_check_job(api, check, owner["claim_token"], "aside.exe", "test-profile") == "failed"
    with SessionLocal() as session:
        assert session.get(models.TrialCheck, check["id"]).result.get("challenge") is True
    assert state() == models.LOGIN_OK and is_blocked()
    # 연결기가 '아무것도 못 읽음'을 실패로 돌려준다(결과 확인·고르기)
    tick(clock)
    client.post("/api/trials/checks")
    check, owner = claim_check(client)
    tick(clock)
    fake_aside(monkeypatch, [aside_out(json.dumps({"status": "ok", "items": [], "note": ""}))])
    assert bridge.run_check_job(api, check, owner["claim_token"], "aside.exe", "test-profile") == "failed"
    client.post("/api/trials/picks", json={"prompt": "니트"})
    data = client.post("/api/trials/agent/picks/claim", headers=AUTH).json()
    tick(clock)
    fake_aside(monkeypatch, [aside_out(json.dumps({"logged_in": True, "candidates": [], "note": ""}))])
    assert bridge.run_pick_job(api, data["pick"], data["claim_token"], "aside.exe") == "failed"
    assert is_blocked()


def test_pick_prompt_challenge_stops_and_partial_answer_is_only_for_login_screens():
    prompt = bridge.pick_prompt({"id": 1, "prompt": "니트", "max_count": 10})
    assert "로그인·본인인증·접근 차단 화면이 나오면 그때까지 고른 것만 답하고" in prompt
    assert "그런 화면이 나오면 그때까지 고른 것만" not in prompt
    assert "그때까지 고른 것이 있어도 이렇게만 답합니다" in prompt
