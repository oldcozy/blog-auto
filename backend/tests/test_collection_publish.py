"""카드뉴스 올림 완료: publish 조건(카드, 상태), unpublish, published 잠금, 삭제와 카드 내려받기 허용."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import models
from app.config import get_settings
from app.main import app
from tests.test_collections import _draft, _jpeg, _no_leftover_queue, _set  # noqa: F401

LOCKED = "지금 상태(올림 완료)에서는 할 수 없는 작업입니다"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _with_card(collection_id: int) -> Path:
    folder = Path(get_settings().upload_dir) / "collections" / str(collection_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "card-0.jpg").write_bytes(_jpeg())
    return folder


def test_publish_requires_cards(client: TestClient):
    collection, _ = _draft(client, 1)
    response = client.post(f"/api/collections/{collection['id']}/publish")
    assert response.status_code == 409 and response.json()["detail"] == "카드를 먼저 만들어 주세요"
    assert client.get(f"/api/collections/{collection['id']}").json()["status"] == models.DRAFT


@pytest.mark.parametrize("status,label", [(models.QUEUED, "대기 중"), (models.GENERATING, "작성 중"), (models.FAILED, "실패")])
def test_publish_only_from_draft(client: TestClient, status, label):
    collection, _ = _draft(client, 1)
    _with_card(collection["id"])
    _set(collection["id"], status=status)
    response = client.post(f"/api/collections/{collection['id']}/publish")
    assert response.status_code == 409 and label in response.json()["detail"]


def test_publish_and_unpublish(client: TestClient):
    collection, _ = _draft(client, 1)
    _with_card(collection["id"])
    url = f"/api/collections/{collection['id']}"

    response = client.post(f"{url}/publish")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == models.PUBLISHED and body["cards_count"] == 1 and body["id"] == collection["id"]

    again = client.post(f"{url}/publish")
    assert again.status_code == 409 and again.json()["detail"] == LOCKED

    response = client.post(f"{url}/unpublish")
    assert response.status_code == 200 and response.json()["status"] == models.DRAFT
    second = client.post(f"{url}/unpublish")
    assert second.status_code == 409 and "초안" in second.json()["detail"]


def test_published_is_locked_but_cards_and_delete_work(client: TestClient):
    collection, _ = _draft(client, 1)
    folder = _with_card(collection["id"])
    url = f"/api/collections/{collection['id']}"
    assert client.post(f"{url}/publish").status_code == 200

    for response in (
        client.patch(url, json={"caption": "바꿈"}),
        client.post(f"{url}/render", json={}),
        client.post(f"{url}/regenerate", json={}),
        client.post(f"{url}/cancel"),
    ):
        assert response.status_code == 409 and response.json()["detail"] == LOCKED, response.text
    assert client.get(url).json()["caption"] == "첫 줄"

    card = client.get(f"{url}/cards/0")
    assert card.status_code == 200 and card.headers["content-type"] == "image/jpeg"

    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404
    assert not folder.exists()


def test_unknown_collection_404(client: TestClient):
    assert client.post("/api/collections/999999/publish").status_code == 404
    assert client.post("/api/collections/999999/unpublish").status_code == 404
