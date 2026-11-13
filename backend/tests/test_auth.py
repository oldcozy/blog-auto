import json
import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import auth
from app.config import Settings, get_settings
from app.logging_config import JsonFormatter
from app.main import app


@pytest.fixture
def client(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_password", "테스트 전용 비밀번호")
    monkeypatch.setattr(settings, "session_secret", "a" * 64)
    monkeypatch.setattr(settings, "session_cookie_secure", False)
    auth._failures.clear()
    with TestClient(app) as client:
        yield client
    auth._failures.clear()


def login(client):
    return client.post("/api/login", json={"password": get_settings().app_password})


def test_unlocked_access(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_password", "")
    assert client.get("/api/posts").status_code == 200
    assert client.get("/api/session").json() == {"authenticated": True, "locked": False}
    assert client.post("/api/login", json={"password": ""}).status_code == 200
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("path", ["/api/posts", "/api/status", "/api/style-samples", "/api/photos/1", "/api/unknown"])
def test_locked_api_requires_cookie(client, path):
    assert client.get(path).status_code == 401
    assert client.get("/health").status_code == 200
    assert client.get("/api/session").json() == {"authenticated": False, "locked": True}


def test_login_access_and_logout(client):
    response = login(client)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" not in cookie
    assert "Max-Age=2592000" in cookie
    assert client.get("/api/posts").status_code == 200
    assert client.get("/api/session").json()["authenticated"] is True
    assert client.get("/api/session").headers["cache-control"] == "no-store"
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/posts").status_code == 401


def test_wrong_password_and_json_log(client, caplog):
    with caplog.at_level(logging.WARNING, logger="app"):
        assert client.post("/api/login", json={"password": "틀린 비밀번호"}).status_code == 401
    record = next(record for record in caplog.records if record.message == "로그인 실패")
    entry = json.loads(JsonFormatter().format(record))
    assert entry["stage"] == "auth"
    assert "틀린 비밀번호" not in json.dumps(entry, ensure_ascii=False)
    assert not client.cookies.get(auth.COOKIE_NAME)


def test_tampered_cookie(client):
    login(client)
    token = client.cookies.get(auth.COOKIE_NAME)
    client.cookies.clear()
    client.cookies.set(auth.COOKIE_NAME, token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert client.get("/api/posts").status_code == 401


def test_expired_cookie(client, monkeypatch):
    login(client)
    future = auth.time.time() + get_settings().session_days * 86400 + 1
    monkeypatch.setattr(auth, "time", SimpleNamespace(time=lambda: future))
    assert client.get("/api/posts").status_code == 401
    assert client.get("/api/session").json()["authenticated"] is False
    assert client.get("/health").status_code == 200


def test_failure_limit_and_recovery(client, monkeypatch):
    for _ in range(auth.FAILURE_LIMIT):
        assert client.post("/api/login", json={"password": "틀림"}).status_code == 401
    response = login(client)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"
    future = auth.time.monotonic() + auth.FAILURE_WINDOW + 1
    monkeypatch.setattr(auth, "time", SimpleNamespace(time=auth.time.time, monotonic=lambda: future))
    assert login(client).status_code == 200


def test_secure_cookie_setting(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "session_cookie_secure", True)
    assert "Secure" in login(client).headers["set-cookie"]


def test_password_change_revokes_cookie(client, monkeypatch):
    login(client)
    monkeypatch.setattr(get_settings(), "app_password", "바뀐 비밀번호")
    assert client.get("/api/posts").status_code == 401


def test_secret_required_when_lock_enabled():
    with pytest.raises(ValidationError):
        Settings(app_password="잠금", session_secret="")
    assert Settings(app_password="", session_secret="").session_days == 30
