"""GET /health/agent.txt: 노트북 감시가 연결기 연결 상태를 로그인 없이 숫자 한 줄로 본다(2026-12-03)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import auth, logins, models, ops, users, worker_state
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.timeutil import now

@pytest.fixture
def clean(monkeypatch):
    """연결 기록과 로그인 상태를 비우고, 연결기 토큰을 켠다(끝나면 다시 비운다)."""
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)

    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.TrialAgentConnection))
            session.execute(delete(models.ServiceLogin))
            session.commit()
        worker_state.beat(models.WORKER_IDLE)

    wipe()
    yield
    wipe()


def _numbers(response) -> list[int]:
    return [int(n) for n in response.text.splitlines()[0].split()]


def _seen(seconds_ago: int) -> None:
    with SessionLocal() as session:
        row = session.get(models.TrialAgentConnection, 1)
        if row is None:
            row = models.TrialAgentConnection(id=1, protocol_version=2)
            session.add(row)
        row.last_seen_at = now() - timedelta(seconds=seconds_ago)
        row.protocol_version = 2
        session.commit()


def test_no_connection_record(client, clean):
    response = client.get("/health/agent.txt")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/plain")
    connected, count, last_seen, busy, lost, codex = _numbers(response)
    assert (connected, count, last_seen, lost, codex) == (0, 0, -1, 0, -1) and busy >= 0
    assert response.text.splitlines()[1] == ops.AGENT_STATUS_HELP


def test_connected_then_stale(client, clean):
    _seen(5)
    connected, count, last_seen, _busy, _lost, _codex = _numbers(client.get("/health/agent.txt"))
    assert (connected, count) == (1, 1) and 4 <= last_seen <= 30
    # 작업은 '실행 중'인데 서버에 안 붙은 경우: heartbeat가 오래 없다
    _seen(600)
    connected, count, last_seen, _busy, _lost, _codex = _numbers(client.get("/health/agent.txt"))
    assert (connected, count) == (0, 0) and last_seen >= 600


def _report(musinsa_ok=None, codex_ok=None):
    with SessionLocal() as session:
        user = users.local_user(session)
        if musinsa_ok is not None:
            logins.report(session, user.id, logins.MUSINSA, musinsa_ok, "x")
        if codex_ok is not None:
            logins.report(session, None, logins.CODEX, codex_ok, "x")
        session.commit()
        return sum(ops.busy_jobs(session).values())


def test_busy_matches_ops_and_lost_count_excludes_codex(client, clean):
    expected_busy = _report(musinsa_ok=False, codex_ok=False)
    _c, _n, _last, busy, lost, codex = _numbers(client.get("/health/agent.txt"))
    assert busy == expected_busy and lost == 1 and codex == 0


def test_codex_states(client, clean):
    assert _numbers(client.get("/health/agent.txt"))[4:] == [0, -1]  # 줄 없음 = 모름
    _report(codex_ok=True)
    assert _numbers(client.get("/health/agent.txt"))[4:] == [0, 1]
    _report(codex_ok=False)
    assert _numbers(client.get("/health/agent.txt"))[4:] == [0, 0]
    _report(codex_ok=True)  # 다시 로그인하면 1로 돌아온다
    assert _numbers(client.get("/health/agent.txt"))[4:] == [0, 1]
    _report(musinsa_ok=False)
    assert _numbers(client.get("/health/agent.txt"))[4:] == [1, 1]


def test_needs_no_login_even_when_locked(client, clean, monkeypatch):
    """계정 로그인이 켜져 있어도(잠금) 이 주소는 로그인 없이 숫자만 준다. /api 경로는 그대로 잠겨 있다."""
    monkeypatch.setattr(auth, "mode", lambda *args, **kwargs: "accounts", raising=False)
    monkeypatch.setattr(get_settings(), "app_password", "x" * 12)
    assert client.get("/health/agent.txt").status_code == 200
    assert client.get("/health").status_code == 200


def test_hidden_from_cloudflare(client, clean, monkeypatch):
    monkeypatch.setattr(get_settings(), "trust_cf_connecting_ip", True)
    response = client.get("/health/agent.txt", headers={auth.CF_IP_HEADER: "203.0.113.5"})
    assert response.status_code == 404


def test_db_failure_gives_503_and_minus_ones(client, clean, monkeypatch):
    def boom(session):
        raise RuntimeError("db down")

    monkeypatch.setattr(ops, "agent_status_text", boom)
    response = client.get("/health/agent.txt")
    assert response.status_code == 503 and response.text.splitlines()[0] == "-1 -1 -1 -1 -1 -1"
