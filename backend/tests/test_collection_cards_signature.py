"""카드 서명(BACKLOG C1·C2): 카드를 만들 때의 내용으로 서명·장수·만든 때를 서버에 남기고,
지금 내용과 다르면 cards_stale. 화면과 올림 완료는 기기 기록 대신 이것만 본다."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import models
from app.config import get_settings
from app.main import app
from app.routes import STALE_CARDS_MESSAGE
from tests.test_collections import _draft, _jpeg, _no_leftover_queue, _set  # noqa: F401


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _render(client: TestClient, url: str, style: str = "magazine") -> dict:
    response = client.post(f"{url}/render", json={"style": style, "seed": 1})
    assert response.status_code == 200, response.text
    return response.json()


def test_new_collection_has_no_cards(client: TestClient):
    collection, _ = _draft(client, 1)
    assert collection["cards_count"] == 0 and collection["cards_stale"] is False
    assert collection["cards_rendered_at"] is None and collection["cards_signed"] is False


def test_render_saves_signature_count_without_touching_updated_at(client: TestClient):
    collection, _ = _draft(client, 2)
    url = f"/api/collections/{collection['id']}"
    _render(client, url)
    after = client.get(url).json()
    assert after["cards_count"] == 4 and after["cards_stale"] is False and after["cards_signed"] is True
    assert after["cards_rendered_at"] is not None
    # 카드 만들기는 수정이 아니다: 다른 기기의 저장(base_updated_at)이 409가 되지 않게 updated_at을 그대로 둔다
    assert after["updated_at"] == collection["updated_at"]
    assert client.get("/api/collections").json()[0]["cards_count"] == 4


def test_edit_on_other_device_makes_cards_stale_and_blocks_publish(client: TestClient):
    """다른 기기에서 문구를 고치면 어느 기기에서 보든 예전 카드이고, 올림 완료가 막힌다."""
    collection, (a, _) = _draft(client, 2)
    url = f"/api/collections/{collection['id']}"
    _render(client, url)

    # 캡션·해시태그는 카드에 그리지 않으므로 바꿔도 카드는 그대로 맞다
    current = client.get(url).json()
    response = client.patch(url, json={"caption": "새 캡션", "base_updated_at": current["updated_at"]})
    assert response.status_code == 200 and response.json()["cards_stale"] is False

    cards = response.json()["cards"]
    cards["items"][0]["line"] = "바뀐 한 줄"
    response = client.patch(url, json={"cards": cards})
    assert response.json()["cards_stale"] is True
    assert client.get(url).json()["cards_stale"] is True

    blocked = client.post(f"{url}/publish")
    assert blocked.status_code == 409 and blocked.json()["detail"] == STALE_CARDS_MESSAGE
    assert client.get(url).json()["status"] == models.DRAFT

    _render(client, url)
    assert client.get(url).json()["cards_stale"] is False
    assert client.post(f"{url}/publish").status_code == 200


@pytest.mark.parametrize("change", ["order", "photo", "outro", "issue", "title"])
def test_changes_drawn_on_cards_make_them_stale(client: TestClient, change):
    collection, (a, b) = _draft(client, 2)
    url = f"/api/collections/{collection['id']}"
    _render(client, url)
    current = client.get(url).json()
    if change == "order":
        body = {"items": [{"post_id": b["id"]}, {"post_id": a["id"]}]}
    elif change == "photo":
        body = {"items": [{"post_id": a["id"], "photo_id": a["photos"][1]["id"]}, {"post_id": b["id"]}]}
    elif change == "outro":
        cards = current["cards"]
        cards["outro"]["show"] = False
        body = {"cards": cards}
    elif change == "issue":
        body = {"issue": (current["issue"] or 0) + 5}
    else:
        # 표지 제목이 비면 모음 주제를 쓴다
        cards = current["cards"]
        cards["cover"]["title"] = ""
        assert client.patch(url, json={"cards": cards}).status_code == 200
        _render(client, url)
        body = {"title": "다른 주제"}
    response = client.patch(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["cards_stale"] is True


def test_deleted_post_keeps_rendered_count_and_marks_stale(client: TestClient):
    """C2: 카드 장수는 짐작하지 않고 서버가 만든 장수를 준다(글을 지워도 파일 장수 그대로)."""
    collection, (a, _) = _draft(client, 2)
    url = f"/api/collections/{collection['id']}"
    _render(client, url)
    assert client.delete(f"/api/posts/{a['id']}").status_code == 204
    after = client.get(url).json()
    assert len(after["items"]) == 1
    assert after["cards_count"] == 4 and after["cards_stale"] is True
    assert client.get(f"{url}/cards/3").status_code == 200


def test_legacy_cards_without_signature_use_file_count(client: TestClient):
    """서명 없이 예전에 만든 카드: 장수는 파일 수, 예전인지 알 수 없어 막지 않는다(cards_signed=false)."""
    collection, _ = _draft(client, 1)
    folder = Path(get_settings().upload_dir) / "collections" / str(collection["id"])
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(3):
        (folder / f"card-{index}.jpg").write_bytes(_jpeg())
    url = f"/api/collections/{collection['id']}"
    body = client.get(url).json()
    assert body["cards_count"] == 3 and body["cards_stale"] is False and body["cards_signed"] is False
    assert client.post(f"{url}/publish").status_code == 200


def test_signature_stored_is_64_chars(client: TestClient):
    from app.db import SessionLocal

    collection, _ = _draft(client, 1)
    _render(client, f"/api/collections/{collection['id']}")
    with SessionLocal() as session:
        saved = session.get(models.Collection, collection["id"])
        assert len(saved.cards_signature) == 64 and saved.cards_count == 3
    _set(collection["id"], cards_signature="x" * 64)
    assert client.get(f"/api/collections/{collection['id']}").json()["cards_stale"] is True
