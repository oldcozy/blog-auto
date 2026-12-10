"""글 화면의 네이버 글 주소 저장(PUT /api/posts/{id}/blog-url)."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.main import app

URL = "https://blog.naver.com/oldcozy/224000000001"


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), "plum").save(buf, "JPEG")
    return buf.getvalue()


def _set(model, row_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(model, row_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _post(client, status: str = models.PUBLISHED) -> int:
    response = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))],
                           data={"store_name": "앙호두"})
    assert response.status_code == 201, response.text
    post_id = response.json()["id"]
    _set(models.Post, post_id, status=status, title="구미 빵집 앙호두 | 앙버터", body="버터.\n[사진1]")
    return post_id


def _put(client, post_id: int, value: str):
    return client.put(f"/api/posts/{post_id}/blog-url", json={"blog_url": value})


def test_save_trim_and_clear(client):
    post_id = _post(client)
    assert client.get(f"/api/posts/{post_id}").json()["blog_url"] == ""
    response = _put(client, post_id, f"  {URL} ")
    assert response.status_code == 200, response.text
    assert response.json()["blog_url"] == URL
    assert client.get(f"/api/posts/{post_id}").json()["blog_url"] == URL
    assert _put(client, post_id, "").json()["blog_url"] == ""
    assert client.get(f"/api/posts/{post_id}").json()["blog_url"] == ""


def test_approved_is_allowed_and_no_version_recorded(client):
    post_id = _post(client, models.APPROVED)
    assert _put(client, post_id, URL).status_code == 200
    with SessionLocal() as session:
        assert session.scalars(select(models.PostVersion).where(models.PostVersion.post_id == post_id)).first() is None


def test_rejects_non_naver_address(client):
    post_id = _post(client)
    bad = _put(client, post_id, "https://example.com/a")
    assert bad.status_code == 422 and "네이버 블로그 글 주소" in bad.json()["detail"]
    assert client.get(f"/api/posts/{post_id}").json()["blog_url"] == ""


def test_other_users_post_is_403(client):
    post_id = _post(client)
    with SessionLocal() as session:
        other = models.User(username="blogurlother", display_name="다른 사람", password_hash="")
        session.add(other)
        session.commit()
        other_id = other.id
    _set(models.Post, post_id, owner_id=other_id)
    assert _put(client, post_id, URL).status_code == 403


def test_draft_post_is_409(client):
    post_id = _post(client, models.DRAFT)
    assert _put(client, post_id, URL).status_code == 409


def test_clip_of_same_post_shows_address(client):
    post_id = _post(client)
    clip = client.post("/api/clips", json={"post_id": post_id, "style": "story", "make_script": False}).json()
    assert clip["blog_url"] == ""
    assert _put(client, post_id, URL).status_code == 200
    assert client.get(f"/api/clips/{clip['id']}").json()["blog_url"] == URL
