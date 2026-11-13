"""묶음 A: 올림 취소, 작성 취소, 대기 글 삭제, 워커 상태, 길이 검사, 상태 이름."""

import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import models, worker, worker_state
from app.db import SessionLocal
from app.main import app


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "skyblue").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _create(client: TestClient, **data) -> dict:
    response = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data=data)
    assert response.status_code == 201, response.text
    return response.json()


def _drain() -> None:
    """앞 테스트가 남긴 대기 글까지 모두 처리해 대기열을 비운다."""
    while worker.process_one():
        pass


def _set_status(post_id: int, status: str) -> None:
    with SessionLocal() as session:
        session.get(models.Post, post_id).status = status
        session.commit()


def _draft(client: TestClient) -> dict:
    _drain()
    post = _create(client, place="카페")
    _drain()
    post = client.get(f"/api/posts/{post['id']}").json()
    assert post["status"] == "draft"
    return post


def test_unpublish_returns_to_approved(client: TestClient):
    post_id = _draft(client)["id"]
    assert client.post(f"/api/posts/{post_id}/unpublish").status_code == 409  # 초안
    client.post(f"/api/posts/{post_id}/approve")
    assert client.post(f"/api/posts/{post_id}/unpublish").status_code == 409  # 승인됨
    assert client.post(f"/api/posts/{post_id}/published").json()["status"] == "published"

    response = client.post(f"/api/posts/{post_id}/unpublish")
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["body"]  # 본문은 그대로


def test_cancel_queued_without_body_fails(client: TestClient):
    _drain()
    post = _create(client, place="공원")
    response = client.post(f"/api/posts/{post['id']}/cancel")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed" and body["error"] == "작성을 취소했습니다"
    assert worker.process_one() is False  # 대기열에서 빠졌다
    # 실패한 글은 다시 쓸 수 있다
    assert client.post(f"/api/posts/{post['id']}/regenerate").json()["status"] == "queued"
    _drain()


def test_cancel_revision_returns_to_draft(client: TestClient):
    post = _draft(client)
    queued = client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"}).json()
    assert queued["status"] == "queued" and queued["revision_instruction"] == "더 짧게"
    _set_status(post["id"], models.GENERATING)  # 워커가 집어간 상태

    cancelled = client.post(f"/api/posts/{post['id']}/cancel").json()
    assert cancelled["status"] == "draft"
    assert cancelled["error"] == "작성을 취소했습니다"
    assert cancelled["revision_instruction"] == "" and cancelled["revision_target"] == ""
    assert cancelled["body"] == post["body"]
    assert cancelled["can_undo"] is False  # 보관본이 지금과 같아 되돌릴 것이 없다


def test_cancel_keeps_distinct_previous_version(client: TestClient):
    post = _draft(client)
    # 그 전 버전이 따로 있는 경우: 보관본이 지금과 다르면 그대로 둔다
    with SessionLocal() as session:
        row = session.get(models.Post, post["id"])
        row.prev_title, row.prev_body, row.prev_tags = "옛 제목", "옛 본문", ["옛"]
        row.status = models.QUEUED
        session.commit()
    cancelled = client.post(f"/api/posts/{post['id']}/cancel").json()
    assert cancelled["status"] == "draft" and cancelled["can_undo"] is True
    undone = client.post(f"/api/posts/{post['id']}/undo").json()
    assert undone["body"] == "옛 본문" and undone["title"] == "옛 제목"


@pytest.mark.parametrize("status", ["draft", "failed", "approved", "published"])
def test_cancel_rejected_outside_queue(client: TestClient, status: str):
    post_id = _draft(client)["id"]
    _set_status(post_id, status)
    assert client.post(f"/api/posts/{post_id}/cancel").status_code == 409


def test_cancel_and_unpublish_unknown_post(client: TestClient):
    assert client.post("/api/posts/999999/cancel").status_code == 404
    assert client.post("/api/posts/999999/unpublish").status_code == 404


def test_delete_queued_allowed_but_generating_blocked(client: TestClient):
    _drain()
    queued = _create(client)
    assert client.delete(f"/api/posts/{queued['id']}").status_code == 204
    assert client.get(f"/api/posts/{queued['id']}").status_code == 404
    assert worker.process_one() is False

    generating = _create(client)
    _set_status(generating["id"], models.GENERATING)
    response = client.delete(f"/api/posts/{generating['id']}")
    assert response.status_code == 409
    assert "작성 중" in response.json()["detail"]
    # 취소한 뒤에는 지울 수 있다
    client.post(f"/api/posts/{generating['id']}/cancel")
    assert client.delete(f"/api/posts/{generating['id']}").status_code == 204


def test_status_error_uses_korean_labels(client: TestClient):
    post_id = _draft(client)["id"]
    detail = client.post(f"/api/posts/{post_id}/published").json()["detail"]
    assert "초안" in detail and "draft" not in detail


def test_length_limits(client: TestClient):
    post_id = _draft(client)["id"]
    assert client.patch(f"/api/posts/{post_id}", json={"title": "가" * 301}).status_code == 422
    assert client.patch(f"/api/posts/{post_id}", json={"title": "가" * 300}).status_code == 200
    assert client.post(f"/api/posts/{post_id}/regenerate", json={"place": "가" * 201}).status_code == 422
    response = client.post(
        "/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "가" * 201}
    )
    assert response.status_code == 422


def test_long_filename_is_truncated(client: TestClient):
    _drain()
    response = client.post("/api/posts", files=[("photos", ("가" * 400 + ".jpg", _jpeg(), "image/jpeg"))])
    assert response.status_code == 201
    with SessionLocal() as session:
        photo = session.get(models.Photo, response.json()["photos"][0]["id"])
        assert len(photo.original_name) == 300
    _drain()


def _clear_worker_state() -> None:
    with SessionLocal() as session:
        row = session.get(models.WorkerState, worker_state.ROW_ID)
        if row is not None:
            session.delete(row)
            session.commit()


def test_worker_state_unknown_then_alive(client: TestClient):
    _clear_worker_state()
    status = client.get("/api/status").json()
    assert {"backend", "db", "ai_provider"} <= status.keys()
    assert status["worker"] == {"alive": False, "state": "unknown", "message": "", "post_id": None, "last_seen_at": None}

    worker_state.beat("working", "글 쓰는 중", post_id=7)
    status = client.get("/api/status").json()["worker"]
    assert status["alive"] is True and status["state"] == "working"
    assert status["message"] == "글 쓰는 중" and status["post_id"] == 7
    seen = datetime.fromisoformat(status["last_seen_at"])
    assert seen.tzinfo is not None and abs((datetime.now(timezone.utc) - seen).total_seconds()) < 10

    worker_state.beat("paused", "로그인이 필요합니다")  # 같은 줄을 갱신한다
    with SessionLocal() as session:
        assert session.query(models.WorkerState).count() == 1
        status = worker_state.read(session)
    assert status["state"] == "paused" and status["post_id"] is None


def test_worker_state_not_alive_after_timeout(client: TestClient):
    worker_state.beat("idle")
    with SessionLocal() as session:
        row = session.get(models.WorkerState, worker_state.ROW_ID)
        row.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=worker_state.ALIVE_SECONDS + 5)
        session.commit()
        assert worker_state.read(session)["alive"] is False
        row.last_seen_at = datetime.now(timezone.utc) - timedelta(seconds=worker_state.ALIVE_SECONDS - 5)
        session.commit()
        assert worker_state.read(session)["alive"] is True


def test_beat_swallows_errors(monkeypatch):
    def broken():
        raise RuntimeError("db down")

    monkeypatch.setattr(worker_state, "SessionLocal", broken)
    worker_state.beat("idle")  # 예외가 밖으로 나오지 않는다
