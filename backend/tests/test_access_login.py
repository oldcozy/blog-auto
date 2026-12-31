"""모든 주소를 로그인 없이 부른다. 아래 예외 밖에서 401이 아니면 실패한다(이슈 #258).

새 주소를 로그인 없이 열어야 하면 PUBLIC에 (방법, 주소): (나올 수 있는 상태, 까닭) 한 줄을 더한다.
연결기 주소(agent_common.AGENT_PATHS)는 따로 적지 않아도 되고, 연결기 인증 없이는 401이어야 한다.
"""

from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from tests import access_sweep as sweep
from tests.test_accounts import accounts  # noqa: F401  (실제 계정이 있어야 로그인 검사가 켜진다)

DOCS = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}

PUBLIC = {
    ("GET", "/health"): ({200}, "가동 감시"),
    ("GET", "/health/agent.txt"): ({200}, "노트북 안 감시용 숫자 한 줄, 바깥에서 오면 404"),
    ("GET", "/api/healthz"): ({200}, "바깥 감시용, 본문은 ok뿐"),
    ("GET", "/api/session"): ({200}, "로그인했는지 묻는 주소"),
    ("POST", "/api/login"): ({401, 422}, "로그인"),
    ("POST", "/api/logout"): ({200}, "쿠키를 지울 뿐"),
    ("GET", "/api/muse/feed"): ({401}, "뮤즈: Bearer 열쇠로 지킨다"),
    ("GET", "/api/muse/media/{signed}"): ({401}, "뮤즈: 서명한 주소로 지킨다"),
    ("GET", "/api/muse/status/{status_id}"): ({404}, "뮤즈: 긴 임의 번호를 알아야 한다"),
    ("POST", "/api/muse/results"): ({401}, "뮤즈: Bearer 열쇠로 지킨다"),
    **{("GET", path): ({200}, "API 설명서, 서버에서는 API_DOCS=false로 닫는다") for path in DOCS},
}


def open_routes(client, route_list) -> list[str]:
    """로그인 없이 불러서 막히지 않은 주소."""
    problems = []
    for method, path in route_list:
        response = client.request(method, sweep.fill(path, lambda name: "1"))
        client.cookies.clear()
        if sweep.is_agent(path):
            allowed, detail = {401}, sweep.AGENT_DETAIL
        elif (method, path) in PUBLIC:
            allowed, detail = PUBLIC[method, path][0], None
        else:
            allowed, detail = {401}, sweep.LOGIN_DETAIL
        if response.status_code not in allowed or (detail and response.json().get("detail") != detail):
            problems.append(f"{method} {path} → {response.status_code} {response.text[:100]}")
    return problems


@pytest.fixture
def outside(accounts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)
    tried = sweep.block_outside(monkeypatch)
    yield TestClient(app, raise_server_exceptions=False)
    assert not tried, tried


def test_every_route_needs_login(outside):
    route_list = sweep.routes(app)
    assert len(route_list) > 200  # 목록을 제대로 뽑았는지
    missing = set(PUBLIC) - set(route_list) - {("GET", path) for path in DOCS}
    assert not missing, f"없어진 주소는 PUBLIC에서 지워 주세요: {missing}"
    problems = open_routes(outside, route_list)
    assert not problems, "로그인 없이 열리는 주소가 있어요(일부러 연 것이면 PUBLIC에 까닭과 함께):\n" + "\n".join(problems)


@contextmanager
def fake_routes(*specs):
    """일부러 틀린 주소를 잠깐 앱에 더한다. specs: (방법, 주소, 함수)."""
    before = list(app.router.routes)
    try:
        for method, path, endpoint in specs:
            app.router.add_api_route(path, endpoint, methods=[method])
        yield [(method, path) for method, path, _ in specs]
    finally:
        app.router.routes[:] = before
        app.router._mark_routes_changed()


def test_sweep_catches_a_route_without_login_check(outside):
    """/api 밖이거나 연결기 주소 아래면 미들웨어가 지켜 주지 않는다."""
    def leak() -> dict:
        return {"secret": 1}

    with fake_routes(("GET", "/fake/leak", leak), ("GET", "/api/motion/agent/fake", leak)) as added:
        assert set(added) <= set(sweep.routes(app))
        assert len(open_routes(outside, added)) == 2
    assert not set(added) & set(sweep.routes(app))


def test_route_added_twice_is_swept_once():
    def twice() -> dict:
        return {}

    with fake_routes(("DELETE", "/api/fake/twice", twice), ("DELETE", "/api/fake/twice", twice)):
        assert sweep.routes(app).count(("DELETE", "/api/fake/twice")) == 1
