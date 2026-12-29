"""연결기가 백엔드의 긴 끊김(연결 거부·시간 초과) 뒤 스스로 다시 붙는지(2026-12-02 16:11~16:44 서버 사고).

그때 C 드라이브가 0바이트라 연결기의 기록(표준 출력 → connector.log) 쓰기도 실패했을 것으로 본다. 기록 쓰기 오류가
줄(lane) 스레드를 죽이면 프로세스는 살아 있는데 heartbeat가 멈춘다(작업 스케줄러는 '실행 중', 앱은 '연결 안 됨').
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import socket
import threading
import time

import pytest

spec = importlib.util.spec_from_file_location("trial_agent_outage", Path(__file__).resolve().parents[2] / "scripts/trial_agent.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class _App(BaseHTTPRequestHandler):
    """가짜 앱: heartbeat를 세고, claim에는 '할 일 없음'으로 답한다. server.hang이면 답하지 않는다(시간 초과)."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.server.hang.is_set():
            self.server.release.wait(5)
            self.close_connection = True
            return
        if self.path.endswith("/heartbeat"):
            self.server.beats.append(threading.current_thread().name)
            self.server.beat.set()
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _start_app(port=0, hang=False):
    """hang: 처음부터 답하지 않는다. 켠 다음에 정하면 그 사이에 닿은 신호에는 답해 버린다."""
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _App)
    httpd.daemon_threads = True
    httpd.beats, httpd.beat = [], threading.Event()
    httpd.hang, httpd.release = threading.Event(), threading.Event()
    if hang:
        httpd.hang.set()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def _stop_app(httpd):
    httpd.release.set()
    httpd.shutdown()
    httpd.server_close()


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Clock:
    """연결기의 time.sleep을 짧게 줄이고(실제 0.01초), 연결기가 쉬려던 시간을 더해 둔다."""

    def __init__(self, monkeypatch):
        self.slept, self.lock = 0.0, threading.Lock()
        monkeypatch.setattr(bridge.time, "sleep", self.sleep)

    def sleep(self, seconds):
        with self.lock:
            self.slept += seconds
        threading.Event().wait(0.01)


class _FullDisk:
    """가득 찬 디스크의 기록 파일처럼, 켜 두면 쓰기가 OSError(28)로 실패한다."""

    def __init__(self):
        self.full, self.lines = False, []

    def write(self, text):
        if self.full:
            raise OSError(28, "No space left on device")
        self.lines.append(text)

    def flush(self):
        if self.full:
            raise OSError(28, "No space left on device")


def _serve(port, tmp_path, lane="all"):
    """연결기를 스레드로 돌린다. (스레드, 끝난 이유를 담는 목록)."""
    api = bridge.Api(f"http://127.0.0.1:{port}", "x" * 40)
    aside = tmp_path / "aside.exe"
    aside.write_text("", encoding="utf-8")
    ended = []

    def run():
        try:
            bridge.serve(api, type("Args", (), {"lane": lane, "aside": str(aside), "pick_timeout": ""})(), tmp_path)
        except BaseException as exc:  # noqa: BLE001  (끝난 이유를 테스트가 본다)
            ended.append(exc)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    _running.append(thread)
    return thread, ended


_running = []


def _interrupt(seconds):
    raise KeyboardInterrupt


def _wait(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        threading.Event().wait(0.01)  # time.sleep은 연결기용으로 바꿔 끼워져 있다
    return False


@pytest.fixture(autouse=True)
def no_real_pid_file(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("ProgramData", str(tmp_path_factory.mktemp("programdata")))


@pytest.fixture
def quick(monkeypatch):
    # 끊긴 동안은 요청 제한을 아주 짧게(Windows는 연결 거부도 제한 시간까지 기다린다), 회복 직전에 _answering으로 늘린다
    monkeypatch.setattr(bridge.aside_common, "API_TIMEOUT", 0.05)
    yield _Clock(monkeypatch)
    # 테스트가 띄운 연결기를 끈다(다음 쉬기에서 Ctrl+C처럼 끝남). 남겨 두면 뒤 테스트 내내 돌며 요청을 보낸다
    monkeypatch.setattr(bridge.time, "sleep", _interrupt)
    while _running:
        thread = _running.pop()
        thread.join(10)
        assert not thread.is_alive()


def _answering(monkeypatch):
    monkeypatch.setattr(bridge.aside_common, "API_TIMEOUT", 2)


def test_reconnects_after_long_refusal_and_timeouts(tmp_path, quick, monkeypatch, capsys):
    """30분 넘게 연결 거부 → 잠깐 응답 없음(시간 초과) → 회복. 두 줄 모두 다시 heartbeat를 보낸다."""
    port = _free_port()
    thread, ended = _serve(port, tmp_path)
    # 1) 아무도 듣지 않음(10061). 연결기가 쉰 시간으로 35분이 지날 때까지 둔다
    assert _wait(lambda: quick.slept >= 35 * 60, 60)
    assert thread.is_alive() and not ended
    # 2) 앱이 올라왔지만 답하지 않음(시간 초과)
    httpd = _start_app(port, hang=True)
    before = quick.slept
    assert _wait(lambda: quick.slept >= before + 60, 30)
    assert thread.is_alive() and not ended and not httpd.beats
    # 3) 회복
    _answering(monkeypatch)
    httpd.hang.clear()
    httpd.release.set()
    out = []

    def logged():
        out.append(capsys.readouterr().out)
        return [json.loads(line) for line in "".join(out).split("\n")[:-1]]  # 마지막 조각은 아직 덜 쓴 줄
    try:
        # 신호 수만 세면 한 줄이 다 채울 수 있다. 두 줄이 각각 회복을 적을 때까지 기다린다
        assert _wait(lambda: {line["lane"] for line in logged() if line["message"] == "앱 연결 회복"} >= {"trials", "reviews"})
        assert httpd.beats and thread.is_alive() and not ended
    finally:
        _stop_app(httpd)
    lines = logged()
    errors = [line for line in lines if "앱 연결 오류" in line["message"]]
    recovered = [line for line in lines if line["message"] == "앱 연결 회복"]
    assert {line["lane"] for line in errors} == {"trials", "reviews"}
    assert {line["lane"] for line in recovered} == {"trials", "reviews"}
    assert max(line["wait_seconds"] for line in errors) == bridge.IDLE_RETRY_MAX  # 다시 시도 간격은 10초를 넘지 않는다
    # 오류·회복 줄에 시각이 있다(기록만 보고 언제 끊기고 붙었는지 알 수 있게)
    assert all(bridge.aside_common.datetime.fromisoformat(line["time"]) for line in errors + recovered)


@pytest.mark.parametrize("lane", ["all", "trials"])
def test_reconnects_when_log_writes_fail_during_outage(tmp_path, quick, monkeypatch, lane):
    """끊긴 동안 기록 쓰기가 실패해도(디스크 가득) 줄은 죽지 않고, 앱이 돌아오면 다시 붙는다."""
    disk = _FullDisk()
    monkeypatch.setattr(bridge.sys, "stdout", disk)
    port = _free_port()
    thread, ended = _serve(port, tmp_path, lane)
    assert _wait(lambda: quick.slept >= 60)
    disk.full = True
    before = quick.slept
    assert _wait(lambda: quick.slept >= before + 10 * 60, 60)
    _answering(monkeypatch)
    httpd = _start_app(port)
    try:
        assert _wait(lambda: len(httpd.beats) >= 4), f"연결기가 다시 붙지 않음(끝난 이유: {ended})"
        assert thread.is_alive() and not ended
    finally:
        _stop_app(httpd)


def test_dead_lane_thread_ends_the_process(tmp_path, quick, monkeypatch):
    """줄 스레드가 어떤 이유로든 죽으면 프로세스가 끝난다(종료 코드 1 → 실행기가 다시 켠다). 조용히 남지 않는다."""
    real = bridge.run_lane

    def run_lane(api, lane, *args, **kwargs):
        if lane == "reviews":
            raise SystemExit(3)  # except Exception에 안 걸리는 종료
        return real(api, lane, *args, **kwargs)
    monkeypatch.setattr(bridge, "run_lane", run_lane)

    def broken_log(*args, **kwargs):
        raise OSError(28, "No space left on device")
    httpd = _start_app()
    try:
        thread, ended = _serve(httpd.server_address[1], tmp_path)
        thread.join(10)
        assert not thread.is_alive() and isinstance(ended[0], SystemExit)
        # 오류 처리 중의 오류(기록 실패)로 죽어도 끝난다
        monkeypatch.setattr(bridge, "run_lane", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
        monkeypatch.setattr(bridge, "log", broken_log)
        thread, ended = _serve(httpd.server_address[1], tmp_path)
        thread.join(10)
        assert not thread.is_alive() and isinstance(ended[0], OSError)
    finally:
        _stop_app(httpd)
