"""AI 없이 직접 쓰기(BACKLOG C3, docs/tasks/login-state.md 카드뉴스 1).

Codex가 풀렸거나 문구 만들기가 실패해 모음이 대기·작성 중·실패에 머물 때, 빈 문구 초안으로 바꿔 사용자가 채운다.
"""

import pytest
from fastapi.testclient import TestClient

from app import insta_brand, models, worker
from app.db import SessionLocal
from app.main import app
from tests.test_collections import _cards, _create, _draft, _no_leftover_queue, _post, _set  # noqa: F401


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _manual(client: TestClient, collection_id: int):
    return client.post(f"/api/collections/{collection_id}/manual")


@pytest.mark.parametrize("status", [models.QUEUED, models.GENERATING, models.FAILED])
def test_manual_makes_blank_draft_from_stuck_collection(client: TestClient, status):
    posts = [_post(client, store_name=f"가게{i}") for i in range(2)]
    created = _create(client, [p["id"] for p in posts], title="구미 디저트")
    _set(created["id"], status=status, error="Codex 로그인이 필요합니다")

    response = _manual(client, created["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == models.DRAFT and body["error"] == ""
    assert body["cards"]["cover"] == {"kicker": "", "title": "구미 디저트", "subtitle": ""}
    assert [item["post_id"] for item in body["cards"]["items"]] == [p["id"] for p in posts]
    assert all(item["line"] == "" and item["menu"] == "" for item in body["cards"]["items"])
    assert body["cards"]["outro"] == {"line": "", "show": True}
    assert body["caption"] == "" and body["hashtags"] == []

    # 바로 카드를 만들 수 있다(가게 이름·동네·별점은 글에 적은 값)
    rendered = client.post(f"/api/collections/{created['id']}/render", json={"style": "magazine", "seed": 1})
    assert rendered.status_code == 200, rendered.text
    assert client.get(f"/api/collections/{created['id']}").json()["cards_count"] == 4


def test_manual_applies_brand_hashtags_and_footer(client: TestClient):
    posts = [_post(client)]
    created = _create(client, [p["id"] for p in posts])
    with SessionLocal() as session:
        owner_id = session.get(models.Collection, created["id"]).owner_id
        saved = insta_brand.get_brand(session, owner_id)
        insta_brand.save_brand(session, owner_id, {**saved, "fixed_hashtags": ["내계정"], "caption_footer": "저장해 두세요"})
        session.commit()
    try:
        body = _manual(client, created["id"]).json()
        assert body["hashtags"] == ["내계정"] and body["caption"] == "저장해 두세요"
    finally:
        with SessionLocal() as session:
            insta_brand.save_brand(session, owner_id, {**saved})
            session.commit()


def test_manual_keeps_existing_text_when_regenerate_was_waiting(client: TestClient):
    """다시 만들기를 기다리던 모음은 지금 문구를 그대로 두고 초안으로 돌린다."""
    collection, posts = _draft(client, 2)
    url = f"/api/collections/{collection['id']}"
    assert client.post(f"{url}/regenerate", json={}).status_code == 200
    body = _manual(client, collection["id"]).json()
    assert body["status"] == models.DRAFT
    assert body["cards"] == _cards([p["id"] for p in posts]) and body["caption"] == "첫 줄"


def test_manual_only_when_stuck_and_own(client: TestClient):
    collection, _ = _draft(client, 1)
    response = _manual(client, collection["id"])
    assert response.status_code == 409
    _set(collection["id"], status=models.PUBLISHED)
    assert _manual(client, collection["id"]).status_code == 409
    assert client.post("/api/collections/999999/manual").status_code == 404


def test_manual_without_posts_is_refused(client: TestClient):
    posts = [_post(client)]
    created = _create(client, [p["id"] for p in posts])
    assert client.delete(f"/api/posts/{posts[0]['id']}").status_code == 204
    _set(created["id"], status=models.FAILED)
    response = _manual(client, created["id"])
    assert response.status_code == 409 and "남은 글" in response.json()["detail"]


def test_worker_result_is_dropped_after_manual(client: TestClient, monkeypatch):
    """작성 중에 직접 쓰기로 바꾸면 늦게 끝난 AI 결과가 사용자의 빈 초안을 덮지 않는다."""
    posts = [_post(client)]
    created = _create(client, [p["id"] for p in posts], title="직접")

    def slow_collect(request):
        # 워커가 집어 간 뒤(작성 중) 사용자가 직접 쓰기를 누른다
        assert _manual(client, created["id"]).status_code == 200
        return worker.CollectionDraft(cards=_cards([p["id"] for p in posts]), caption="AI 캡션", hashtags=["ai"])

    class Provider:
        collect = staticmethod(slow_collect)

    monkeypatch.setattr(worker, "get_provider", lambda: Provider())
    # 다른 대기 모음이 먼저 집히지 않게 이 모음만 남긴다
    with SessionLocal() as session:
        for other in session.query(models.Collection).filter(
            models.Collection.status == models.QUEUED, models.Collection.id != created["id"]
        ):
            other.status = models.FAILED
        session.commit()
    assert worker.process_collection() is True
    body = client.get(f"/api/collections/{created['id']}").json()
    assert body["status"] == models.DRAFT and body["caption"] == "" and body["cards"]["items"][0]["line"] == ""
