"""로그인 쿠키 속성·로그 형식·설정 검사. 계정별 로그인과 권한은 test_accounts.py."""

import json
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import auth
from app.config import Settings, get_settings
from app.logging_config import JsonFormatter
from app.main import app
from tests.test_accounts import PASSWORD_A, accounts  # noqa: F401  (픽스처 재사용)


def test_cookie_attributes(accounts):  # noqa: F811
    with TestClient(app) as c:
        response = c.post("/api/login", json={"username": "alice", "password": PASSWORD_A})
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" not in cookie
        assert "Max-Age=2592000" in cookie
        assert response.headers["cache-control"] == "no-store"
        assert c.get("/api/session").headers["cache-control"] == "no-store"


def test_secure_cookie_setting(accounts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "session_cookie_secure", True)
    with TestClient(app) as c:
        assert "Secure" in c.post("/api/login", json={"username": "alice", "password": PASSWORD_A}).headers["set-cookie"]


def test_wrong_password_json_log_has_no_password(accounts, caplog):  # noqa: F811
    a, _, _ = accounts  # 새 TestClient를 열면 로그 설정이 caplog 처리기를 지우므로 이미 연 것을 쓴다
    with caplog.at_level(logging.WARNING, logger="app"):
        assert a.post("/api/login", json={"username": "alice", "password": "틀린 비밀번호"}).status_code == 401
    record = next(record for record in caplog.records if record.message == "로그인 실패")
    entry = json.loads(JsonFormatter().format(record))
    assert entry["stage"] == "auth"
    assert "틀린 비밀번호" not in json.dumps(entry, ensure_ascii=False)


def test_short_session_secret_blocks_login(accounts, monkeypatch):  # noqa: F811
    a, _, _ = accounts
    monkeypatch.setattr(get_settings(), "session_secret", "짧음")
    with TestClient(app) as c:
        response = c.post("/api/login", json={"username": "alice", "password": PASSWORD_A})
        assert response.status_code == 503 and "SESSION_SECRET" in response.json()["detail"]
    assert a.get("/api/posts").status_code == 401  # 비밀값이 짧으면 기존 쿠키도 믿지 않는다


@pytest.mark.parametrize("path", ["/api/posts", "/api/status", "/api/style-samples", "/api/photos/1", "/api/unknown",
                                  "/api/users", "/api/me"])
def test_api_requires_login(accounts, path):  # noqa: F811
    with TestClient(app) as c:
        assert c.get(path).status_code == 401
        assert c.get("/health").status_code == 200


def test_secret_required_when_lock_enabled():
    with pytest.raises(ValidationError):
        Settings(app_password="잠금", session_secret="")
    assert Settings(app_password="", session_secret="").session_days == 30
    assert auth.FAILURE_LIMIT == 5 and auth.IP_FAILURE_LIMIT == 20 and auth.GLOBAL_FAILURE_LIMIT == 100
