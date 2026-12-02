"""연결기 경로(AGENT_PATHS)는 로그인 검사를 거치지 않는다. 그래서 모든 경로가 연결기 인증 없이는 401이어야 한다.
새 연결기 경로를 만들면서 인증을 빠뜨리면 이 테스트가 잡는다(리팩토링 점검: 백엔드 공통 3번)."""

import re

import pytest
from fastapi.testclient import TestClient

from app import agent_common
from app.config import get_settings
from app.main import app


def _agent_routes():
    """앱의 모든 경로(OpenAPI 목록) 중 AGENT_PATHS 아래 것."""
    found = []
    for path, methods in app.openapi()["paths"].items():
        if any(path.startswith(prefix) for prefix in agent_common.AGENT_PATHS):
            found += [(method.upper(), path) for method in sorted(methods) if method in ("get", "post", "put", "patch", "delete")]
    return found


def test_there_are_agent_routes():
    assert len(_agent_routes()) >= 20  # 체험단 신청·고르기·결과 확인, 후기 등록·가져오기


@pytest.mark.parametrize("method,path", _agent_routes())
def test_agent_route_needs_agent_token(method, path, monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)
    url = re.sub(r"\{[^}]+\}", "1", path)
    with TestClient(app) as client:
        assert client.request(method, url).status_code == 401, (method, path)
        wrong = client.request(method, url, headers={"Authorization": "Bearer " + "x" * 40})
        assert wrong.status_code == 401, (method, path)


def test_old_names_still_point_to_common_module():
    """예전 이름으로 가져다 쓰는 곳이 같은 함수를 가리킨다(옮기기만 했다)."""
    from app import main, review_agent
    from app.trials import checks, executions, picks

    for module in (executions, checks, picks, review_agent):
        assert module.authenticate_agent is agent_common.authenticate_agent
        assert module.online is agent_common.online
        assert module.owner_profile is agent_common.owner_profile
        assert module.NO_PROFILE == agent_common.NO_PROFILE
    assert main.AGENT_PATHS is agent_common.AGENT_PATHS
