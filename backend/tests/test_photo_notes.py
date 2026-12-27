"""사진별 한 줄 메모: 저장, 응답, 개수 검증, 기존 클라이언트 호환, 지시문 반영."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import worker
from app.ai.base import Memo, build_prompt
from app.main import app


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), "salmon").save(buf, "JPEG")
    return buf.getvalue()


def _photos(count: int) -> list:
    return [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(count)]

def test_notes_are_stored_in_photo_order_and_reach_provider(client: TestClient):
    data = {"place": "한옥 카페", "notes": ["창가 자리, 햇살 좋았음", "", "  쑥 라떼  "]}
    created = client.post("/api/posts", files=_photos(3), data=data)
    assert created.status_code == 201, created.text
    photos = created.json()["photos"]
    assert [p["note"] for p in photos] == ["창가 자리, 햇살 좋았음", "", "쑥 라떼"]

    # 다시 읽어도 같다
    again = client.get(f"/api/posts/{created.json()['id']}").json()
    assert [p["note"] for p in again["photos"]] == ["창가 자리, 햇살 좋았음", "", "쑥 라떼"]

    # 워커가 메모를 제공자까지 넘긴다 (가짜 제공자는 메모를 사진 설명으로 쓴다)
    # 앞선 시험이 남긴 대기 글이 있으면 process_one()이 그것부터 집으므로 모두 처리한다(test_decor._drain과 같은 까닭)
    while worker.process_one():
        pass
    draft = client.get(f"/api/posts/{created.json()['id']}").json()
    assert [p["caption"] for p in draft["photos"]] == ["창가 자리, 햇살 좋았음", "사진 2", "쑥 라떼"]


def test_notes_count_must_match_photos(client: TestClient):
    before = len(client.get("/api/posts").json())
    response = client.post("/api/posts", files=_photos(2), data={"notes": ["하나만"]})
    assert response.status_code == 422
    assert "메모 개수" in response.json()["detail"]
    assert len(client.get("/api/posts").json()) == before


def test_single_empty_note_counts_as_one(client: TestClient):
    response = client.post("/api/posts", files=_photos(1), data={"notes": [""]})
    assert response.status_code == 201, response.text
    assert response.json()["photos"][0]["note"] == ""


def test_upload_without_notes_is_still_accepted(client: TestClient):
    response = client.post("/api/posts", files=_photos(2), data={"place": "바닷가"})
    assert response.status_code == 201, response.text
    assert [p["note"] for p in response.json()["photos"]] == ["", ""]


def test_too_long_note_is_rejected(client: TestClient):
    response = client.post("/api/posts", files=_photos(1), data={"notes": ["가" * 301]})
    assert response.status_code == 422


def test_prompt_includes_only_photos_with_notes():
    memo = Memo("한옥 카페", "", "", "", ["창가 자리", "", "  쑥 라떼 "])
    prompt = build_prompt(memo, 3)
    assert "[사진별 메모]\n[사진1] 창가 자리\n[사진3] 쑥 라떼\n" in prompt
    assert "[사진2] " not in prompt
    assert "해당 사진 자리 앞뒤 문단" in prompt

    plain = build_prompt(Memo("한옥 카페", "", "", "", ["", " "]), 2)
    assert "[사진별 메모]" not in plain and "해당 사진 자리 앞뒤 문단" not in plain

    # 기존처럼 사진 메모 없이 만든 Memo도 그대로 동작한다
    assert "[사진별 메모]" not in build_prompt(Memo("한옥 카페", "", "", ""), 1)
