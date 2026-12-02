"""대표 이미지 API의 꾸밈 스타일: 목록, 요청 전달, 응답 형식."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import cover, posts_api
from app.main import app


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "teal").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_cover_styles_lists_random_first(client: TestClient):
    response = client.get("/api/cover/styles")
    assert response.status_code == 200
    items = response.json()
    assert items[0] == {"id": "random", "label": "랜덤"}
    assert [(item["id"], item["label"]) for item in items[1:]] == list(cover.STYLES.items())
    groups = {item["id"]: item["group"] for item in items[1:]}
    assert {groups[key] for key in ("frame", "window", "sign", "vertical", "memo", "corner")} == {"new"}
    assert {groups[key] for key in ("basic", "basic-glass", "basic-tint", "basic-serif")} == {"basic"}
    assert {groups[key] for key in ("sticker", "bubble", "tape", "retro", "badge")} == {"classic"}


def test_cover_passes_style_and_returns_used_style(client: TestClient, monkeypatch):
    created = client.post(
        "/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "표지 시험"}
    ).json()
    style_id, label = next(iter(cover.STYLES.items()))
    calls = []

    def fake_cover(paths, title, subtitle="", font_path="", style="random", previous_style="", seed=None,
                   position=None, anchor=None, photo_seed=None, decor_seed=None):
        calls.append({"style": style, "previous_style": previous_style, "seed": seed, "title": title})
        return cover.CoverResult(_jpeg(), style_id, None, cover.MOVES[style_id], None)

    monkeypatch.setattr(posts_api, "render_cover", fake_cover)
    response = client.post(
        f"/api/posts/{created['id']}/cover",
        json={"style": "random", "previous_style": "old", "seed": 7, "title": "제목"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["url"].startswith(f"/api/posts/{created['id']}/cover?v=")
    assert data["style"] == style_id and data["style_label"] == label
    assert calls[-1] == {"style": "random", "previous_style": "old", "seed": 7, "title": "제목"}

    # 기본값: random, 앞 스타일 없음, seed 없음
    client.post(f"/api/posts/{created['id']}/cover", json={})
    assert calls[-1]["style"] == "random" and calls[-1]["previous_style"] == "" and calls[-1]["seed"] is None
    assert client.delete(f"/api/posts/{created['id']}").status_code == 204


def test_unknown_cover_style_is_422(client: TestClient):
    created = client.post(
        "/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "표지 시험"}
    ).json()
    response = client.post(f"/api/posts/{created['id']}/cover", json={"style": "없는스타일", "title": "제목"})
    assert response.status_code in (422, 503)  # 글꼴이 없는 환경이면 글꼴 오류가 먼저 날 수 있다
    assert client.delete(f"/api/posts/{created['id']}").status_code == 204
