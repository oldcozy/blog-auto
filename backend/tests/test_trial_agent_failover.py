"""연결기 API 주소 여러 개(넘어가기, 2026-12-03 infra 요청).

가짜 HTTP 서버와 테스트 앱(TestClient)으로만 본다. 실제 서버·Aside는 부르지 않는다.
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from test_trial_agent_bridge import bridge

common = bridge.aside_common


# ------------------------------------------------------------ 가짜 서버

class _Handler(BaseHTTPRequestHandler):
    """경로 끝 숫자를 상태 코드로(…/409 → 409). 받은 요청 경로를 server.seen에 남긴다."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append(self.path)
        tail = self.path.rsplit("/", 1)[-1]
        code = int(tail) if tail.isdigit() else 200
        body = json.dumps({"ok": True, "name": self.server.name} if code == 200 else {"detail": f"code {code}"}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def app_server():
    started = []

    def start(name):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        httpd.seen, httpd.name = [], name
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        started.append(httpd)
        return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"
    yield start
    for httpd in started:
        httpd.shutdown()
        httpd.server_close()


def _closed_address():
    """아무도 듣지 않는 주소(연결 거부)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}"


@pytest.fixture
def silent_address():
    """연결은 받지만(대기열) 대답하지 않는 주소(시간 초과)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    sock.close()


def _lines(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


# ------------------------------------------------------------ 주소 목록

def test_addresses_are_split_and_each_checked():
    api = bridge.Api(" http://100.118.184.104:8000 , http://127.0.0.1:8000/ ", "x" * 40)
    assert api.bases == ["http://100.118.184.104:8000", "http://127.0.0.1:8000"]
    assert api.base == "http://100.118.184.104:8000"
    assert [t[1] for t in api.targets] == ["100.118.184.104", "127.0.0.1"]
    single = bridge.Api("http://127.0.0.1:8000", "x" * 40)
    assert single.bases == ["http://127.0.0.1:8000"] and len(single.targets) == 1
    # 주소마다 같은 규칙: http는 이 PC·Tailscale만, 빈 칸도 안 된다
    for value in ("http://127.0.0.1:8000,http://192.168.0.2:8000", "http://example.com,https://ok.example.com",
                  "http://127.0.0.1:8000,", ",http://127.0.0.1:8000", "https://a.example.com,https://u:p@b.example.com"):
        with pytest.raises(ValueError):
            bridge.Api(value, "x" * 40)
    bridge.Api("https://a.example.com,http://localhost:8000", "x" * 40)


# ------------------------------------------------------------ 넘어가기

def test_refused_first_address_goes_to_second_and_logs_once(app_server, capsys):
    second, address = app_server("second")
    first = _closed_address()
    api = bridge.Api(f"{first},{address}", "x" * 40)
    for _ in range(3):
        assert api.post("heartbeat") == {"ok": True, "name": "second"}
    assert len(second.seen) == 3
    lines = [line for line in _lines(capsys) if "번째" in line["message"]]
    assert len(lines) == 1  # 끊긴 동안 요청마다 쌓이지 않는다
    text = json.dumps(lines[0], ensure_ascii=False)
    assert "1번째" in lines[0]["message"] and "2번째" in lines[0]["message"]
    assert first.rsplit(":", 1)[-1] not in text and "127.0.0.1" not in text and "x" * 40 not in text


def test_timeout_on_first_address_goes_to_second(app_server, silent_address, monkeypatch):
    monkeypatch.setattr(common, "API_TIMEOUT", 0.3)
    second, address = app_server("second")
    api = bridge.Api(f"{silent_address},{address}", "x" * 40)
    assert api.post("claim", {"request_id": "a" * 32}) == {"ok": True, "name": "second"}
    assert second.seen == ["/api/trials/agent/claim"]


def test_each_request_starts_from_first_address(app_server, monkeypatch):
    first, first_address = app_server("first")
    second, second_address = app_server("second")
    api = bridge.Api(f"{first_address},{second_address}", "x" * 40)
    assert api.post("heartbeat")["name"] == "first"
    first.shutdown()
    first.server_close()
    api.close()
    assert api.post("heartbeat")["name"] == "second"  # 그 요청만 넘어간다
    assert api.post("heartbeat")["name"] == "second"
    assert len(first.seen) == 1 and len(second.seen) == 2


@pytest.mark.parametrize("code, error", [(409, RuntimeError), (422, RuntimeError), (503, common.TransientApiError),
                                         (401, bridge.AuthError)])
def test_http_errors_are_not_sent_to_next_address(app_server, code, error):
    first, first_address = app_server("first")
    second, second_address = app_server("second")
    api = bridge.Api(f"{first_address},{second_address}", "x" * 40)
    with pytest.raises(error) as caught:
        api.post(str(code))
    assert not isinstance(caught.value, common.ConnectionLostError)
    assert len(first.seen) == 1 and second.seen == []  # 서버가 대답한 오류는 그 주소의 답이다


def test_all_addresses_failing_raises_transient_error():
    api = bridge.Api(f"{_closed_address()},{_closed_address()}", "x" * 40)
    with pytest.raises(common.ConnectionLostError) as caught:
        api.post("heartbeat")
    assert bridge.transient(caught.value)  # 호출하는 쪽의 재시도·재연결 규칙은 그대로


def test_single_address_behaves_as_before(app_server):
    only, address = app_server("only")
    api = bridge.Api(address, "x" * 40)
    assert api.post("heartbeat") == {"ok": True, "name": "only"}
    with pytest.raises(RuntimeError):
        api.post("409")
    with pytest.raises(common.TransientApiError):
        bridge.Api(_closed_address(), "x" * 40).post("heartbeat")


def test_connect_uses_short_limit_then_normal_read_limit(app_server):
    """연결은 CONNECT_TIMEOUT(짧게), 보낸 뒤 대답은 API_TIMEOUT."""
    _, address = app_server("only")
    api = bridge.Api(address, "x" * 40)
    api.post("heartbeat")
    conn = api._conns()[0][0]
    assert conn.timeout == min(common.CONNECT_TIMEOUT, common.API_TIMEOUT) < common.API_TIMEOUT
    assert conn.sock.gettimeout() == common.API_TIMEOUT


def test_env_value_with_two_addresses_reaches_api(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("TRIAL_AGENT_API_BASE=http://100.118.184.104:8000,http://127.0.0.1:8000\n"
                    f"TRIAL_AGENT_TOKEN={'x' * 40}\n", encoding="utf-8")
    seen = {}
    monkeypatch.delenv("TRIAL_AGENT_API_BASE", raising=False)
    monkeypatch.delenv("TRIAL_AGENT_TOKEN", raising=False)
    monkeypatch.setattr(bridge, "serve", lambda api, args, folder: seen.setdefault("api", api))
    bridge.main(["--env-file", str(path), "--state-dir", str(tmp_path / "state"), "serve"])
    assert seen["api"].bases == ["http://100.118.184.104:8000", "http://127.0.0.1:8000"]
