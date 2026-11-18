"""Codex 로그인 상태 보고(B2), 한도 풀리는 시각(B3), 앱 화면에서 기기 코드로 다시 로그인(B1).

docs/tasks/login-state.md '블로그'. 실제 codex는 부르지 않는다(가짜 파이썬 스크립트로 기기 코드 흐름을 흉내 낸다).
메일은 logins.dispatch를 바꿔 끼워 실제로 보내지 않는다.
"""

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import logins, models, worker
from app.ai import AIAuthError, AIQuotaError, codex, codex_login
from app.auth import current_user
from app.db import SessionLocal
from app.main import app

KST = timezone(timedelta(hours=9))


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(logins, "dispatch", lambda text, *, subject, to: sent.append((subject, text, to)))
    return sent


@pytest.fixture(autouse=True)
def fresh_codex_state():
    with SessionLocal() as session:
        session.query(models.ServiceLogin).filter(models.ServiceLogin.service == logins.CODEX).delete()
        session.commit()
    codex_login.LOGIN_DONE.clear()
    yield


def _codex_state() -> str:
    with SessionLocal() as session:
        row = logins.get(session, None, logins.CODEX)
        return row.state if row else "none"


def _fake_run(monkeypatch, returncode: int, stderr: str = ""):
    monkeypatch.setattr(codex.shutil, "which", lambda name: "/usr/bin/codex")

    def run(cmd, **kwargs):
        if returncode == 0:
            out = Path(cmd[cmd.index("-o") + 1])
            out.write_text(json.dumps({"title": "t", "body": "b", "tags": [], "photo_captions": []}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    monkeypatch.setattr(codex.subprocess, "run", run)


# ---------------------------------------------------------------- B2 상태 보고

def test_auth_failure_reports_lost_and_mails_once(monkeypatch, mails):
    _fake_run(monkeypatch, 1, "Error: Not logged in. Run `codex login` first.")
    for _ in range(3):  # 워커가 60초마다 다시 시도해도 메일은 한 번
        with pytest.raises(AIAuthError):
            codex.CodexProvider()._run("지시문", [])
    assert _codex_state() == models.LOGIN_LOST
    assert len(mails) == 1 and "Codex" in mails[0][0] + mails[0][1]


def test_success_reports_ok_and_recovers(monkeypatch, mails):
    _fake_run(monkeypatch, 1, "ERROR: invalid_grant: token expired")
    with pytest.raises(AIAuthError):
        codex.CodexProvider()._run("지시문", [])
    _fake_run(monkeypatch, 0)
    assert codex.CodexProvider()._run("지시문", [])["title"] == "t"
    assert _codex_state() == models.LOGIN_OK
    assert len(mails) == 2  # 풀림 + 다시 확인됨


def test_quota_is_not_a_login_problem(monkeypatch, mails):
    _fake_run(monkeypatch, 1, "ERROR: You've hit your usage limit.")
    with pytest.raises(AIQuotaError):
        codex.CodexProvider()._run("지시문", [])
    with SessionLocal() as session:
        row = logins.get(session, None, logins.CODEX)
    assert row is not None and row.state == models.LOGIN_UNKNOWN and row.checked_at is not None
    assert mails == []


def test_auth_message_points_to_app_screen():
    message = str(codex.classify_failure(1, "Error: Not logged in."))
    assert "[Codex 다시 로그인]" in message and "관리자" in message


# ---------------------------------------------------------------- B3 한도 풀리는 시각

NOW = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "output, expected",
    [
        ("You've hit your usage limit. Try again at 3:45 PM.", NOW.replace(hour=15, minute=45)),
        ("You've hit your usage limit. Try again at 9:30 AM.", NOW.replace(hour=9, minute=30) + timedelta(days=1)),
        ("You've hit your usage limit. Try again at Nov 20th, 2026 3:45 PM.", datetime(2026, 11, 20, 15, 45, tzinfo=timezone.utc)),
        ("You've hit your usage limit. Upgrade to Pro or try again in 2 days 3 hours 5 minutes.", NOW + timedelta(days=2, hours=3, minutes=5)),
        ("Rate limit reached. Please try again in 20s", NOW + timedelta(seconds=20)),
        ("You've hit your usage limit.", None),
        ("Try again at sometime later.", None),
        ("Try again in 30 days.", None),  # 너무 먼 것은 잘못 읽은 것으로 본다
    ],
)
def test_parse_retry_at(output, expected):
    assert codex.parse_retry_at(output, NOW) == expected


def test_quota_message_has_kst_time_and_retry_at():
    error = codex.classify_failure(1, "ERROR: You've hit your usage limit. Try again at Nov 20th, 2026 6:45 AM.", NOW)
    assert isinstance(error, AIQuotaError)
    assert error.retry_at == datetime(2026, 11, 20, 6, 45, tzinfo=timezone.utc)
    assert "11월 20일 오후 3:45" in str(error)  # 한국 시각으로
    unknown = codex.classify_failure(1, "ERROR: You've hit your usage limit.", NOW)
    assert unknown.retry_at is None and str(unknown) == codex.QUOTA_MESSAGE


def test_worker_waits_until_retry_at(monkeypatch):
    soon = datetime.now(timezone.utc) + timedelta(hours=5)
    assert worker._pause_seconds(AIQuotaError("한도", retry_at=soon)) == pytest.approx(5 * 3600, abs=5)
    assert worker._pause_seconds(AIQuotaError("한도")) == worker.QUOTA_PAUSE_SECONDS
    far = datetime.now(timezone.utc) + timedelta(days=30)
    assert worker._pause_seconds(AIQuotaError("한도", retry_at=far)) == worker.QUOTA_PAUSE_MAX_SECONDS
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    assert worker._pause_seconds(AIQuotaError("한도", retry_at=past)) == worker.QUOTA_PAUSE_SECONDS
    assert worker._pause_seconds(AIAuthError("로그인")) == worker.AUTH_PAUSE_SECONDS


def test_pause_wakes_when_login_renewed(monkeypatch):
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.05)
    started = time.monotonic()
    import threading

    threading.Timer(0.1, codex_login.LOGIN_DONE.set).start()
    worker._pause(30, "쉬는 중")
    assert time.monotonic() - started < 5


# ---------------------------------------------------------------- B1 기기 코드로 다시 로그인

FAKE_LOGIN = r"""
import sys, time, pathlib
print("\x1b[1mFollow these steps to sign in with ChatGPT using device code authorization:\x1b[0m", flush=True)
print("1. Open this link in your browser and sign in to your account", flush=True)
print("   https://auth.openai.com/codex/device", flush=True)
print("2. Enter this one-time code (expires in 15 minutes)", flush=True)
print("   \x1b[94mABCD-EFGHI\x1b[0m", flush=True)
marker = pathlib.Path(sys.argv[1])
mode = sys.argv[2]
if mode == "disabled":
    print("Error: device code login is not enabled for this Codex server.", flush=True)
    sys.exit(1)
for _ in range(600):
    if marker.exists():
        sys.exit(0 if marker.read_text() == "ok" else 1)
    time.sleep(0.05)
sys.exit(1)
"""


def _runner(tmp_path: Path, mode: str = "wait", on_success=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "fake_codex_login.py"
    script.write_text(FAKE_LOGIN, encoding="utf-8")
    marker = tmp_path / "approved"
    runner = codex_login.LoginRunner(
        root=tmp_path, command=[sys.executable, str(script), str(marker), mode], on_success=on_success
    )
    return runner, marker


def _tick_until(runner, root, status, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        runner.tick()
        if codex_login.view(root)["status"] == status:
            return codex_login.view(root)
        time.sleep(0.05)
    raise AssertionError(f"{status}가 되지 않음: {codex_login.view(root)}")


def _state_file(root: Path) -> str:
    return (root / codex_login.FOLDER / codex_login.STATE_FILE).read_text(encoding="utf-8")


def test_device_login_shows_code_then_succeeds(tmp_path, caplog):
    renewed = []
    runner, marker = _runner(tmp_path, on_success=lambda: renewed.append(True))
    assert codex_login.view(tmp_path)["status"] == "idle"
    codex_login.request("start", 1, tmp_path)
    assert codex_login.view(tmp_path)["status"] == "starting"

    waiting = _tick_until(runner, tmp_path, "waiting")
    assert waiting["url"] == "https://auth.openai.com/codex/device"
    assert waiting["code"] == "ABCD-EFGHI" and waiting["expires_at"]

    marker.write_text("ok")
    done = _tick_until(runner, tmp_path, "done")
    assert done["code"] == "" and done["url"] == ""
    assert "ABCD-EFGHI" not in _state_file(tmp_path)  # 끝나면 코드를 지운다
    assert "ABCD-EFGHI" not in caplog.text  # 로그에 남기지 않는다
    assert codex_login.LOGIN_DONE.is_set() and renewed == [True]


def test_device_login_cancel_kills_process(tmp_path):
    runner, _marker = _runner(tmp_path)
    codex_login.request("start", 1, tmp_path)
    _tick_until(runner, tmp_path, "waiting")
    process = runner.process
    codex_login.request("cancel", 1, tmp_path)
    cancelled = _tick_until(runner, tmp_path, "cancelled")
    assert cancelled["code"] == "" and process.poll() is not None
    assert not codex_login.LOGIN_DONE.is_set()


def test_device_login_failure_and_disabled_workspace(tmp_path):
    runner, marker = _runner(tmp_path)
    codex_login.request("start", 1, tmp_path)
    _tick_until(runner, tmp_path, "waiting")
    marker.write_text("no")
    failed = _tick_until(runner, tmp_path, "failed")
    assert "다시" in failed["message"] and failed["code"] == ""

    runner, _ = _runner(tmp_path / "b", mode="disabled")
    codex_login.request("start", 1, tmp_path / "b")
    failed = _tick_until(runner, tmp_path / "b", "failed")
    assert "기기 코드 로그인이 꺼져" in failed["message"]


def test_expired_code_is_hidden(tmp_path):
    runner, _marker = _runner(tmp_path)
    codex_login.request("start", 1, tmp_path)
    _tick_until(runner, tmp_path, "waiting")
    later = datetime.now(timezone.utc) + codex_login.CODE_TTL + timedelta(seconds=1)
    view = codex_login.view(tmp_path, now=later)
    assert view["status"] == "expired" and view["code"] == "" and view["url"] == ""
    runner.stop()


def test_worker_not_picking_up(tmp_path):
    codex_login.request("start", 1, tmp_path)
    later = datetime.now(timezone.utc) + timedelta(seconds=codex_login.WORKER_PICKUP_SECONDS + 1)
    assert codex_login.view(tmp_path, now=later)["status"] == "failed"


def test_missing_codex_cli(tmp_path):
    runner = codex_login.LoginRunner(root=tmp_path, command=lambda: None)
    codex_login.request("start", 1, tmp_path)
    runner.tick()
    assert codex_login.view(tmp_path)["status"] == "failed"


def test_restart_clears_active_state(tmp_path):
    runner, _marker = _runner(tmp_path)
    codex_login.request("start", 1, tmp_path)
    _tick_until(runner, tmp_path, "waiting")
    runner.process.kill()
    fresh = codex_login.LoginRunner(root=tmp_path, poll_seconds=0.01)
    fresh._stop.set()  # 한 번도 돌지 않고 시작 정리만
    fresh.run_forever()
    assert codex_login.view(tmp_path)["status"] == "failed" and "ABCD" not in _state_file(tmp_path)


# ---------------------------------------------------------------- API (관리자만)

def test_api_admin_only(monkeypatch, tmp_path):
    monkeypatch.setattr(codex_login, "_folder", lambda root=None: tmp_path / codex_login.FOLDER)
    with TestClient(app) as client:
        assert client.get("/api/codex/login").json()["status"] == "idle"  # 잠금 해제 모드 기본 사용자는 관리자
        started = client.post("/api/codex/login", json={"action": "start"})
        assert started.status_code == 200 and started.json()["status"] == "starting"
        assert client.post("/api/codex/login", json={"action": "other"}).status_code == 422

        app.dependency_overrides[current_user] = lambda: models.User(id=999, username="b", display_name="b", is_admin=False)
        try:
            assert client.get("/api/codex/login").status_code == 403
            assert client.post("/api/codex/login", json={"action": "start"}).status_code == 403
        finally:
            app.dependency_overrides.pop(current_user, None)
