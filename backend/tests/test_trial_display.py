"""입력 없이 창·좌표 안전 판정과 시작 전 실패 경로를 검증한다."""

import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

folder = Path(__file__).resolve().parents[2] / "scripts"
spec = importlib.util.spec_from_file_location("trial_display_test", folder / "trial_display.py")
display = importlib.util.module_from_spec(spec)
spec.loader.exec_module(display)
spec = importlib.util.spec_from_file_location("trial_display_bridge_test", folder / "trial_agent.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


def snapshot():
    return {"monitors": [
        {"bounds": [0, 0, 2560, 1440], "resolution": [2560, 1440], "scale_percent": 100},
        {"bounds": [2560, 0, 5120, 1440], "resolution": [2560, 1440], "scale_percent": 150}],
        "window": {"hwnd": 123, "pid": 456, "process_name": "chrome.exe", "bounds": [2560, 0, 3840, 900],
                   "dpi": 144, "minimized": False, "monitor_indices": [1]},
        "point": {"screen_x": 3100, "screen_y": 62, "root_hwnd": 123, "pid": 456}}


def test_second_monitor_point_must_hit_same_hwnd_and_process():
    current = snapshot()
    assert display.assess(current, 456, current["window"])[0]
    current["point"]["root_hwnd"] = 999  # 실제 장애: 2560+540 지점에 Explorer
    assert not display.assess(current, 456, current["window"])[0]
    current["point"]["root_hwnd"] = 123
    current["point"]["pid"] = 789
    assert not display.assess(current)[0]


@pytest.mark.parametrize("change", ["bounds", "dpi", "pid", "spanning", "minimized", "outside"])
def test_moved_scaled_replaced_or_obstructed_window_is_rejected(change):
    current = snapshot()
    expected = copy.deepcopy(current["window"])
    if change == "bounds":
        current["window"]["bounds"][0] += 50
    elif change == "dpi":
        current["window"]["dpi"] = 96
    elif change == "pid":
        current["window"]["pid"] = 999
    elif change == "spanning":
        current["window"]["monitor_indices"] = [0, 1]
    elif change == "minimized":
        current["window"]["minimized"] = True
    else:
        current["point"]["screen_x"] = 0
    assert not display.assess(current, 456, expected)[0]


def test_cli_guard_checks_frame_size_and_preserves_diagnostics(tmp_path, monkeypatch):
    current = snapshot()
    monkeypatch.setitem(sys.modules, "trial_display", SimpleNamespace(inspect_display=lambda *a: current, assess=display.assess))
    job = "a" * 32
    bridge.save_claim(tmp_path, job, "c" * 64)
    args = SimpleNamespace(command="display", job=job, hwnd=123)
    assert bridge.display_command(args, tmp_path)["ok"]
    args = SimpleNamespace(command="guard", job=job, hwnd=123, x=540, y=62, image_width=1280, image_height=900)
    assert bridge.display_command(args, tmp_path)["ok"]
    args.image_width = 640  # 배율을 추측해서 클릭하지 않는다
    assert not bridge.display_command(args, tmp_path)["ok"]
    saved = json.loads(bridge.state_path(tmp_path, job).read_text())
    assert saved["guard"]["point"]["screen_x"] == 3100
    assert saved["display"]["monitors"][1]["scale_percent"] == 150
    args.hwnd = 999
    with pytest.raises(ValueError):
        bridge.display_command(args, tmp_path)


def test_next_does_not_reach_api_without_preflight(tmp_path, monkeypatch):
    job = "a" * 32
    bridge.save_claim(tmp_path, job, "c" * 64)
    calls = []
    monkeypatch.setenv("TRIAL_AGENT_TOKEN", "t" * 40)
    monkeypatch.setattr(bridge.Api, "post", lambda *a, **k: calls.append(a))
    with pytest.raises(RuntimeError, match="next를 호출하지"):
        bridge.main(["--env-file", str(tmp_path / "missing.env"), "--state-dir", str(tmp_path), "next", "--job", job])
    assert not calls


def test_failure_report_includes_monitor_and_target_diagnostics_without_secrets(tmp_path, monkeypatch):
    job = "a" * 32
    bridge.save_context(tmp_path, job, {"claim_token": "c" * 64, "display": snapshot()})
    calls = []
    monkeypatch.setenv("TRIAL_AGENT_TOKEN", "t" * 40)
    monkeypatch.setattr(bridge.Api, "post", lambda self, path, data: calls.append((path, data)) or {"ok": True})
    bridge.main(["--env-file", str(tmp_path / "missing.env"), "--state-dir", str(tmp_path),
                 "preflight-failed", "--job", job, "--detail", "주소창 클릭 안전 차단"])
    detail = calls[0][1]["detail"]
    assert "scale_percent" in detail and "bounds" in detail and "3100" in detail
    assert "c" * 64 not in detail and "t" * 40 not in detail
