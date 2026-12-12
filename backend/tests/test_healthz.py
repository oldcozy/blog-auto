"""바깥 감시용 /api/healthz: 잠긴 상태에서도 로그인 없이 200 ok, 다른 /api/* 인증은 그대로."""

from fastapi.testclient import TestClient

from app import db
from app.main import app
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용: 계정이 있어 잠긴 상태)


def test_healthz_open_without_login(accounts):  # noqa: F811
    with TestClient(app) as c:
        r = c.get("/api/healthz")
        assert r.status_code == 200
        assert r.text == "ok"
        assert r.headers["content-type"].startswith("text/plain")
        assert r.headers["cache-control"] == "no-store"
        assert c.get("/api/posts").status_code == 401


def test_healthz_exact_path_only(accounts):  # noqa: F811
    with TestClient(app) as c:
        assert c.post("/api/healthz").status_code == 405
        assert c.get("/api/healthz/x").status_code == 401
        assert c.get("/api/healthzz").status_code == 401


def test_healthz_does_not_read_db(accounts, monkeypatch):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("DB를 읽으면 안 된다")

    monkeypatch.setattr(db, "SessionLocal", boom)
    monkeypatch.setattr("app.main.request_user_id", boom)
    with TestClient(app) as c:
        r = c.get("/api/healthz")
        assert r.status_code == 200 and r.text == "ok"
