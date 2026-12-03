"""연결기 API 주소 여러 개(넘어가기)와 대답을 잃은 claim·next·결과 재전송(2026-12-03 infra 요청).

가짜 HTTP 서버와 테스트 앱(TestClient)으로만 본다. 실제 서버·Aside는 부르지 않는다.
"""

from datetime import datetime, timezone
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from test_trial_agent_bridge import (  # noqa: F401  (fixture server를 같이 쓴다)
    AUTH, TOKEN, FlakyApi, bridge, queue_job, queue_pick, server,
)
from app import models, users
from app.db import SessionLocal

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


# ------------------------------------------------------------ claim 번호(연결기 쪽)

def test_claim_keeps_request_id_after_transient_error_only():
    sent, failures = [], [common.ConnectionLostError("lost"), None, RuntimeError("API 409"), None]

    def post(path, data=None):
        sent.append(data["request_id"])
        failure = failures.pop(0)
        if failure:
            raise failure
        return {"execution": None}
    api = SimpleNamespace(post=post)
    with pytest.raises(common.TransientApiError):
        bridge.claim(api, "claim")
    bridge.claim(api, "claim")
    assert sent[0] == sent[1]  # 대답을 못 받은 claim은 같은 번호로 다시
    with pytest.raises(RuntimeError):
        bridge.claim(api, "claim")
    bridge.claim(api, "claim")
    assert len(set(sent)) == 3 and sent[2] != sent[1] and sent[3] != sent[2]  # 받았거나 다른 오류면 새 번호


# ------------------------------------------------------------ 서버: 같은 번호의 claim은 같은 작업

def _claim(client, path, request_id=None):
    body = {} if request_id is None else {"request_id": request_id}
    response = client.post(f"/api/trials/agent/{path}", headers=AUTH, json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.usefixtures("web_apply_on")
def test_execution_claim_resent_gets_same_job(server):
    queue_job(server, 1, claim=False)
    first = _claim(server, "claim", "1" * 32)
    again = _claim(server, "claim", "1" * 32)
    assert first["execution"]["id"] == again["execution"]["id"] and first["claim_token"] == again["claim_token"]
    assert again["aside_profile"] == first["aside_profile"] != ""
    assert _claim(server, "claim", "2" * 32)["execution"] is None  # 다른 번호는 새 작업(줄에 하나라 없음)
    assert _claim(server, "claim")["execution"] is None  # 번호 없는 예전 연결기도 그대로
    # 작업이 끝났으면 같은 번호로도 다시 주지 않는다
    server.post(f"/api/trials/agent/{first['execution']['id']}/preflight-failed", headers=AUTH,
                json={"claim_token": first["claim_token"], "detail": "점검 실패"})
    assert _claim(server, "claim", "1" * 32)["execution"] is None


@pytest.mark.usefixtures("web_apply_on")
def test_lost_claim_response_is_recovered_by_connector(server):
    """claim이 서버에 닿아 작업을 맡겼는데 대답을 잃음 → 연결기가 같은 번호로 다시 보내 같은 작업을 받는다."""
    queue_job(server, 1, claim=False)
    api = FlakyApi(server, lose_after={"claim": 1})
    with pytest.raises(common.TransientApiError):
        bridge.claim(api, "claim")
    claimed = bridge.claim(api, "claim")
    assert claimed["execution"] is not None and claimed["execution"]["status"] == "starting"
    assert api.calls[0][1] == api.calls[1][1]
    with SessionLocal() as session:
        assert session.scalar(select(models.TrialExecution.claim_token)) == claimed["claim_token"]


def test_pick_claim_resent_gets_same_job(server):
    queue_pick(server)  # 번호 없는 claim으로 하나 맡김
    with SessionLocal() as session:
        session.execute(delete(models.TrialPick))
        session.commit()
    assert server.post("/api/trials/picks", json={"prompt": "니트", "max_count": 5}).status_code == 201
    first = _claim(server, "picks/claim", "3" * 32)
    again = _claim(server, "picks/claim", "3" * 32)
    assert first["pick"]["id"] == again["pick"]["id"] and first == again
    assert _claim(server, "picks/claim", "4" * 32)["pick"] is None


@pytest.fixture
def clean_checks():
    with SessionLocal() as session:
        session.execute(delete(models.TrialCheck))
        session.commit()
    yield
    with SessionLocal() as session:
        session.execute(delete(models.TrialCheck))
        session.commit()


@pytest.mark.usefixtures("clean_checks")
def test_check_claim_resent_gets_same_job(server):
    assert server.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
    with SessionLocal() as session:
        owner = users.local_user(session)
        now = datetime.now(timezone.utc)
        session.add(models.TrialCheck(owner_id=owner.id, status="queued", trigger="manual", active_slot=1,
                                      created_at=now, updated_at=now, result={"mode": "full"}))
        session.commit()
    first = _claim(server, "checks/claim", "5" * 32)
    again = _claim(server, "checks/claim", "5" * 32)
    assert first["check"]["id"] == again["check"]["id"] and first["claim_token"] == again["claim_token"]
    assert again["check"]["mode"] == "full"
    assert _claim(server, "checks/claim", "6" * 32)["check"] is None
    # 결과를 두 번 보내도(대답 유실) 한 번만 반영
    body = {"claim_token": first["claim_token"], "items": [], "tab_counts": {"전체": 0}}
    path = f"/api/trials/agent/checks/{first['check']['id']}/result"
    one, two = server.post(path, headers=AUTH, json=body), server.post(path, headers=AUTH, json=body)
    assert one.status_code == two.status_code == 200 and two.json()["accepted"] is True
    assert one.json()["check"]["status"] == two.json()["check"]["status"] == "done"
    # 끝난 작업은 같은 번호로도 다시 주지 않는다
    assert _claim(server, "checks/claim", "5" * 32)["check"] is None


# ------------------------------------------------------------ 서버: 같은 번호의 next는 같은 상품

@pytest.mark.usefixtures("web_apply_on")
def test_next_resent_gets_same_item_and_report_twice_is_safe(server):
    ids, execution, claim_token = queue_job(server, 2)
    path = f"/api/trials/agent/{execution['id']}"
    owner = {"claim_token": claim_token}
    first = server.post(f"{path}/next", headers=AUTH, json={**owner, "request_id": "7" * 32})
    again = server.post(f"{path}/next", headers=AUTH, json={**owner, "request_id": "7" * 32})
    assert first.status_code == again.status_code == 200
    assert first.json()["item"]["trial_id"] == again.json()["item"]["trial_id"] == ids[0]
    # 다른 번호(새 next)는 지금처럼 거절: 앞 상품 결과가 아직 없다
    assert server.post(f"{path}/next", headers=AUTH, json={**owner, "request_id": "8" * 32}).status_code == 409
    assert server.post(f"{path}/next", headers=AUTH, json=owner).status_code == 409  # 번호 없는 예전 연결기
    report = {**owner, "trial_id": ids[0], "status": "applied", "detail": "완료", "evidence": "신청 완료 화면"}
    one = server.post(f"{path}/report", headers=AUTH, json=report)
    two = server.post(f"{path}/report", headers=AUTH, json=report)
    assert one.status_code == two.status_code == 200
    assert [i["status"] for i in two.json()["items"]] == ["applied", "pending"]
    following = server.post(f"{path}/next", headers=AUTH, json={**owner, "request_id": "7" * 32})
    assert following.json()["item"]["trial_id"] == ids[1]  # 결과를 기록한 뒤의 next는 다음 상품


@pytest.mark.usefixtures("web_apply_on")
def test_lost_next_response_does_not_stop_job(server, tmp_path, monkeypatch):
    """next 대답을 잃어 다시 보내도 409로 멈추지 않고 같은 상품을 한 번만 신청한다."""
    from test_trial_agent_bridge import APPLIED, LOGGED_IN, aside_out, fake_aside
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    ids, execution, claim_token = queue_job(server, 2)
    bridge.save_claim(tmp_path, execution["id"], claim_token)
    calls = fake_aside(monkeypatch, [LOGGED_IN, aside_out(APPLIED, session="s-a"), aside_out(APPLIED, session="s-b")])
    api = FlakyApi(server, lose_after={"next": 1})
    result = bridge.run_aside_job(api, tmp_path, execution["id"], execution, "aside.exe", "", (TOKEN, claim_token))
    job = server.get("/api/trials/executions").json()["execution"]
    assert result == "completed" and [i["status"] for i in job["items"]] == ["applied", "applied"]
    assert len(calls) == 3  # 로그인 확인 + 상품 2개(같은 상품을 두 번 누르지 않음)
    nexts = [body for path, body in api.calls if path.endswith("/next")]
    assert nexts[0] == nexts[1] and nexts[0]["request_id"] != nexts[2]["request_id"]


def test_claim_input_rejects_bad_request_id(server):
    assert server.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
    for path in ("claim", "picks/claim", "checks/claim"):
        response = server.post(f"/api/trials/agent/{path}", headers=AUTH, json={"request_id": "not-hex"})
        assert response.status_code == 422

