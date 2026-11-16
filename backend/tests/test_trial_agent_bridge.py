"""PC 연결기는 가짜 API·Orca 명령으로 검증한다. 실제 브라우저나 사용자 계정에 접근하지 않는다."""

import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("trial_agent_bridge", Path(__file__).resolve().parents[2] / "scripts/trial_agent.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
JOB = "a" * 32


def test_url_validation_and_secret_context(tmp_path):
    for address in ("http://example.com", "https://user:pass@example.com", "https://example.com/path", "https://example.com?token=x"):
        with pytest.raises(ValueError):
            bridge.Api(address, "x" * 40)
    bridge.Api("http://127.0.0.1:8000", "x" * 40)
    bridge.Api("https://server.example.com", "x" * 40)
    with pytest.raises(ValueError):
        bridge.state_path(tmp_path, "../escape")
    bridge.save_claim(tmp_path, JOB, "c" * 64)
    assert json.loads(bridge.state_path(tmp_path, JOB).read_text())["claim_token"] == "c" * 64
    with pytest.raises(FileExistsError):
        bridge.save_claim(tmp_path, JOB, "d" * 64)


def test_env_file_does_not_execute_or_read_other_secrets(tmp_path):
    path = tmp_path / ".env"
    path.write_text('APP_PASSWORD=private\nTRIAL_AGENT_TOKEN="abc"\nTRIAL_AGENT_API_BASE=http://127.0.0.1:8000\n', encoding="utf-8")
    assert bridge.read_env(path) == {"TRIAL_AGENT_TOKEN": "abc", "TRIAL_AGENT_API_BASE": "http://127.0.0.1:8000"}


@pytest.mark.parametrize("dispatch_result", ["success", "error", "timeout", "invalid-json", "not-ready"])
def test_dispatch_once_or_pause_never_auto_resend(tmp_path, monkeypatch, dispatch_result):
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_test")
    calls = []
    api_calls = []
    class Api:
        def post(self, path, body=None):
            api_calls.append((path, body))
            if path == "claim":
                return {"execution": {"id": JOB}, "claim_token": "c" * 64}
            return {"ok": True}
    def run(argv, **kwargs):
        calls.append(argv)
        assert kwargs["shell"] is False
        if "show" in argv:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "result": {"terminal": {"connected": True}}}))
        if dispatch_result == "timeout":
            raise subprocess.TimeoutExpired(argv, 30)
        if dispatch_result == "invalid-json":
            return SimpleNamespace(returncode=0, stdout="unrecognized")
        success = dispatch_result in ("success", "not-ready")
        return SimpleNamespace(returncode=0 if success else 1, stdout=json.dumps({"ok": success, "result": {
            "state": "ready" if dispatch_result == "success" else "starting", "dispatchId": "ctx_test", "taskId": "task_test",
        }}))
    monkeypatch.setattr(bridge.shutil, "which", lambda _: "orca.exe")
    monkeypatch.setattr(bridge.subprocess, "run", run)
    monkeypatch.setattr(bridge.time, "sleep", lambda _: (_ for _ in ()).throw(KeyboardInterrupt()))
    args = SimpleNamespace(terminal="term_test", orca="orca", env_file=tmp_path / ".env")
    with pytest.raises(KeyboardInterrupt if dispatch_result == "success" else RuntimeError):
        bridge.serve(Api(), args, tmp_path)
    assert len([c for c in calls if "worker-start" in c]) == 1
    assert not any("send" in c for c in calls)
    assert any(path.endswith("/pause") for path, _ in api_calls) == (dispatch_result != "success")
    command = next(c for c in calls if "worker-start" in c)
    assert command[command.index("--agent") + 1] == "codex"
    assert command[command.index("--worktree") + 1].startswith("path:")
    body = Path(command[command.index("--spec-file") + 1]).read_text(encoding="utf-8")
    assert "claim_token" not in body and "c" * 64 not in body
    assert "再申請" not in body
    assert ("heartbeat", {"protocol_version": 2}) in api_calls


@pytest.mark.parametrize("current", ["", "term_other"])
def test_wrong_terminal_is_refused_before_heartbeat_or_claim(tmp_path, monkeypatch, current):
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", current)
    calls = []
    api = SimpleNamespace(post=lambda *args: calls.append(args))
    with pytest.raises(ValueError, match="터미널|대화"):
        bridge.serve(api, SimpleNamespace(terminal="term_report", orca="orca"), tmp_path)
    assert not calls


def test_start_error_text_reaches_app_and_metadata_with_secrets_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_test")
    monkeypatch.setattr(bridge.shutil, "which", lambda _: "orca.exe")
    token = "private-api-token-" * 3
    claim_token = "c" * 64
    calls = []
    class Api:
        def post(self, path, body=None):
            calls.append((path, body))
            if path == "claim":
                return {"execution": {"id": JOB}, "claim_token": claim_token}
            return {"ok": True}
    api = Api()
    api.token = token
    def run(argv, **kwargs):
        if "show" in argv:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "result": {"terminal": {"connected": True}}}))
        return SimpleNamespace(returncode=1, stdout=json.dumps({"ok": False, "error": {
            "code": "sender_identity_mismatch", "message": "실행자와 from이 다름 " + token}}), stderr="ORCA 시작 거부 " + claim_token)
    monkeypatch.setattr(bridge.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="sender_identity_mismatch"):
        bridge.serve(api, SimpleNamespace(terminal="term_test", orca="orca", env_file=tmp_path / ".env"), tmp_path)
    detail = next(body["detail"] for path, body in calls if path.endswith("/pause"))
    metadata = bridge.state_path(tmp_path, JOB).with_suffix(".worker.json").read_text(encoding="utf-8")
    for text in (detail, metadata):
        assert "sender_identity_mismatch" in text
        assert token not in text and claim_token not in text


def test_prompt_limits_account_actions_and_requires_result_checks(tmp_path):
    text = bridge.instruction(JOB, tmp_path / "trial_agent.py", tmp_path / "python.exe", tmp_path / ".env", tmp_path)
    for required in ("로그인·MFA·캡차", "cancel_requested", "--evidence", "unknown", "next --job", "wait --job", "CDP·웹드라이버", "worker_done", "preflight-failed"):
        assert required in text


def test_prompt_uses_verified_click_path_and_authorized_free_option(tmp_path):
    text = bridge.instruction(JOB, tmp_path / "trial_agent.py", tmp_path / "python.exe", tmp_path / ".env", tmp_path)
    for required in ("mcp__cua_repl을 우선", "app.getScreenshot()", "app.click([x,y])", "두 도구의 좌표·상태를 섞지",
                     "무해한 입력으로 클릭을 확인", "신청 결과가 불명확한 클릭은 반복하지", "FREE(프리) 하나뿐이면",
                     "별도 색상 항목이 있으면 색상 우선순위는 유지", "배송비 무료"):
        assert required in text
    assert text.index("무해한 입력으로 클릭을 확인") < text.index(" next --job ")
    for required in ("후보 창이 정확히 하나", "--hwnd", " guard --job", " preflight-ok --job", "모니터 목록(위치·해상도·배율)"):
        assert required in text


def test_prompt_limits_consent_to_required_items_and_policy(tmp_path):
    text = bridge.instruction(JOB, tmp_path / "trial_agent.py", tmp_path / "python.exe", tmp_path / ".env", tmp_path)
    for required in ("policy.delivery_request", "policy.apply_consent가 true일 때만", "개인정보 제3자 제공",
                     "0원으로 명시된", "선택 동의(마케팅·광고·알림·이벤트 수신 등)는 체크하지", "전체 동의",
                     "0원이 아닌 금액", "결제 수단 등록·변경", "금액을 확인할 수 없는 결제 동의",
                     "동의: 체크한 항목 이름들", "앱 설정에서 '필수 동의 대행'을 켜면 진행할 수 있어요",
                     "비슷한 문구를 고르거나", "선물하기", "주소/연락처 변경"):
        assert required in text
    assert "클릭 전마다" not in text
    for required in ("작업 시작 때와", "클릭마다 그 직전에 아래 guard", "스크린샷 1장으로", "새 스크린샷을 얻고"):
        assert required in text
