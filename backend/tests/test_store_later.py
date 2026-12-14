"""가게 정보 없이 초안 먼저(2026-12-14, 이슈 #29): 사진·메모만으로 초안, 나중에 가게 정보만 저장(AI 다시 안 돌림)."""

import io

from fastapi.testclient import TestClient
from PIL import Image

from app import models, worker
from app.db import SessionLocal


def _photos(count: int = 2) -> list:
    files = []
    for i in range(count):
        buf = io.BytesIO()
        Image.new("RGB", (300, 200), (40 * i, 120, 200)).save(buf, "JPEG")
        files.append(("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")))
    return files


def _drain() -> None:
    while worker.process_one():
        pass


def _draft(client: TestClient, **data) -> dict:
    created = client.post("/api/posts", files=_photos(), data=data)
    assert created.status_code == 201, created.text
    _drain()
    post = client.get(f"/api/posts/{created.json()['id']}").json()
    assert post["status"] == "draft", post
    return post


def test_draft_without_store_info_or_place(client: TestClient):
    """사진만으로 초안이 나오고 제목이 `| 문구`처럼 깨지지 않는다."""
    post = _draft(client, impression="좋았다")
    assert post["store_name"] == "" and post["decor_style"] == "plain"
    assert post["title"] and not post["title"].startswith("|")
    assert "[가게정보]" in post["body"]  # 나중에 적으면 그 자리에 상자가 들어간다


def test_store_info_saved_later_without_regenerating(client: TestClient):
    post = _draft(client, place="성수 카페")
    url = f"/api/posts/{post['id']}/store"
    saved = client.put(url, json={
        "store_name": " 소금 ", "store_address": "서울 성동구 성수이로 1", "base_updated_at": post["updated_at"],
    })
    assert saved.status_code == 200, saved.text
    after = saved.json()
    assert after["store_name"] == "소금" and after["store_address"] == "서울 성동구 성수이로 1"
    # AI를 다시 돌리지 않는다: 상태·제목·본문 그대로, 버전도 남기지 않는다
    assert after["status"] == "draft" and after["title"] == post["title"] and after["body"] == post["body"]
    assert client.get(f"/api/posts/{post['id']}/versions").json() == []
    assert after["updated_at"] != post["updated_at"]
    # 보내지 않은 칸은 그대로, 덮어쓰기 방지
    assert client.put(url, json={"store_phone": "02-1"}).json()["store_name"] == "소금"
    assert client.put(url, json={"store_name": "x", "base_updated_at": post["updated_at"]}).status_code == 409
    assert client.put(url, json={"store_name": "가" * 201}).status_code == 422
    # 비우기
    assert client.put(url, json={"store_name": "", "store_address": "", "store_phone": ""}).json()["store_name"] == ""


def test_store_info_can_be_saved_after_approval_and_publish(client: TestClient):
    post = _draft(client)
    url = f"/api/posts/{post['id']}/store"
    assert client.post(f"/api/posts/{post['id']}/approve").status_code == 200
    assert client.put(url, json={"store_name": "가게"}).status_code == 200
    assert client.post(f"/api/posts/{post['id']}/published").status_code == 200
    assert client.put(url, json={"store_name": "가게2"}).json()["status"] == "published"


def test_store_info_blocked_while_writing(client: TestClient):
    created = client.post("/api/posts", files=_photos(1)).json()
    try:
        response = client.put(f"/api/posts/{created['id']}/store", json={"store_name": "가게"})
        assert response.status_code == 409  # 쓰는 중에는 워커가 글을 덮어쓰므로 막는다
    finally:
        _drain()
    with SessionLocal() as session:
        assert session.get(models.Post, created["id"]).store_name == ""
