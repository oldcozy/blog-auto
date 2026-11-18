"""인스타 카드뉴스 모음 API: 생성 검증, 조회 형식, PATCH, 상태 규칙, 카드 만들기와 내려주기, 글 삭제 연동."""

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.routes import CANCELLED_MESSAGE, STALE_MESSAGE


def _jpeg(color: str = "plum", size=(120, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _post(client: TestClient, *, photos: int = 2, **data) -> dict:
    data = {"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3", "rating_taste": "4", **data}
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    response = client.post("/api/posts", files=files, data=data)
    assert response.status_code == 201, response.text
    # 대기 글을 남기면 다른 테스트의 worker.process_one()이 이 글을 먼저 집으므로 초안으로 둔다
    _set_post(response.json()["id"], status=models.DRAFT, title="제목", body="본문")
    return client.get(f"/api/posts/{response.json()['id']}").json()


@pytest.fixture(autouse=True)
def _no_leftover_queue():
    """이 파일이 만든 대기·작성 중 모음을 끝에 실패로 돌려 다른 테스트의 워커가 집지 않게 한다."""
    yield
    with SessionLocal() as session:
        for collection in session.scalars(
            select(models.Collection).where(models.Collection.status.in_([models.QUEUED, models.GENERATING]))
        ):
            collection.status = models.FAILED
        session.commit()


def _set_post(post_id: int, **fields) -> None:
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        for key, value in fields.items():
            setattr(post, key, value)
        session.commit()


def _set(collection_id: int, **fields) -> None:
    with SessionLocal() as session:
        collection = session.get(models.Collection, collection_id)
        for key, value in fields.items():
            setattr(collection, key, value)
        session.commit()


def _create(client: TestClient, post_ids: list[int], title: str = "디저트 맛집") -> dict:
    response = client.post("/api/collections", json={"title": title, "post_ids": post_ids})
    assert response.status_code == 201, response.text
    return response.json()


def _cards(post_ids: list[int]) -> dict:
    return {
        "cover": {"kicker": "구미 송정동", "title": "디저트 맛집 3곳", "subtitle": ""},
        "items": [{"post_id": pid, "line": "앙버터는 따로 주문 필수", "menu": "고구마 · 앙버터"} for pid in post_ids],
        "outro": {"line": "자세한 후기는 블로그에서", "show": True},
    }


def _draft(client: TestClient, n: int = 2) -> tuple[dict, list[dict]]:
    """문구가 채워진 초안 모음(워커 대신 직접 채운다)."""
    posts = [_post(client, store_name=f"가게{i}") for i in range(n)]
    created = _create(client, [p["id"] for p in posts])
    _set(
        created["id"],
        status=models.DRAFT,
        cards=_cards([p["id"] for p in posts]),
        caption="첫 줄",
        hashtags=["구미맛집"],
    )
    return client.get(f"/api/collections/{created['id']}").json(), posts


# --- 생성 ---


def test_create_returns_queued_with_items_and_photos(client: TestClient):
    a = _post(client, photos=2)
    b = _post(client, photos=1, store_name="", place="송정 카페거리")
    created = _create(client, [b["id"], a["id"]], title="  디저트 맛집  ")

    assert created["status"] == "queued"
    assert created["title"] == "디저트 맛집"
    assert created["cards"] == {} and created["caption"] == "" and created["hashtags"] == []
    assert created["card_style"] == "" and created["error"] == "" and created["cards_count"] == 0
    assert created["created_at"].endswith("+00:00")
    assert [item["post_id"] for item in created["items"]] == [b["id"], a["id"]]
    assert [item["position"] for item in created["items"]] == [1, 2]
    first, second = created["items"]
    assert first["store_name"] == "" and first["place"] == "송정 카페거리"
    assert second["store_name"] == "앙호두" and second["rating_taste"] == 4
    assert second["store_address"] == "경북 구미시 송정동 12-3"
    assert second["photo_id"] is None
    assert [p["id"] for p in second["photos"]] == [p["id"] for p in a["photos"]]
    assert second["photos"][0]["url"] == f"/api/photos/{a['photos'][0]['id']}"
    assert set(second["photos"][0]) == {"id", "url", "note"}

    listed = client.get("/api/collections").json()
    assert listed[0]["id"] == created["id"]  # 최신순
    assert client.get(f"/api/collections/{created['id']}").json() == created


@pytest.mark.parametrize(
    "post_ids, status",
    [
        ([], 422),  # 0개
        (list(range(1, 10)), 422),  # 9개
    ],
)
def test_create_rejects_count(client: TestClient, post_ids, status):
    assert client.post("/api/collections", json={"title": "주제", "post_ids": post_ids}).status_code == status


def test_create_validation_messages(client: TestClient):
    good = _post(client)
    no_photo = _post(client)
    with SessionLocal() as session:
        for photo in session.scalars(select(models.Photo).where(models.Photo.post_id == no_photo["id"])):
            session.delete(photo)
        session.commit()
    no_name = _post(client, store_name="  ", place="")

    def create(ids, title="주제"):
        return client.post("/api/collections", json={"title": title, "post_ids": ids})

    response = create([good["id"], good["id"]])
    assert response.status_code == 422 and "두 번" in response.json()["detail"]
    response = create([good["id"], 999999])
    assert response.status_code == 422 and "999999번 글을 찾을 수 없습니다" in response.json()["detail"]
    response = create([no_photo["id"]])
    assert response.status_code == 400 and "사진" in response.json()["detail"]
    response = create([no_name["id"]])
    assert response.status_code == 400 and "가게 이름" in response.json()["detail"]
    assert create([good["id"]], title="   ").status_code == 422
    assert create([good["id"]], title="가" * 101).status_code == 422


def test_get_unknown_collection(client: TestClient):
    assert client.get("/api/collections/999999").status_code == 404
    assert client.patch("/api/collections/999999", json={}).status_code == 404
    assert client.delete("/api/collections/999999").status_code == 404


# --- PATCH ---


def test_patch_only_in_draft(client: TestClient):
    post = _post(client)
    created = _create(client, [post["id"]])
    response = client.patch(f"/api/collections/{created['id']}", json={"caption": "x"})
    assert response.status_code == 409 and "대기 중" in response.json()["detail"]


def test_patch_texts_order_and_photos(client: TestClient):
    collection, posts = _draft(client, 3)
    a, b, c = posts
    cards = _cards([c["id"], a["id"]])
    cards["cover"]["title"] = "새 제목"
    response = client.patch(
        f"/api/collections/{collection['id']}",
        json={
            "title": "새 주제",
            "cards": cards,
            "caption": "캡션",
            "hashtags": ["#구미맛집", " 디저트 ", "구미맛집", ""],
            "items": [
                {"post_id": c["id"]},
                {"post_id": a["id"], "photo_id": a["photos"][1]["id"]},
                {"post_id": b["id"], "photo_id": None},
            ],
            "base_updated_at": collection["updated_at"],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "새 주제"
    assert body["cards"]["cover"]["title"] == "새 제목"
    assert body["cards"]["items"][0] == {"post_id": c["id"], "line": "앙버터는 따로 주문 필수", "menu": "고구마 · 앙버터"}
    assert body["caption"] == "캡션"
    assert body["hashtags"] == ["구미맛집", "디저트"]
    assert [(i["post_id"], i["position"], i["photo_id"]) for i in body["items"]] == [
        (c["id"], 1, None),
        (a["id"], 2, a["photos"][1]["id"]),
        (b["id"], 3, None),
    ]
    assert body["updated_at"] != collection["updated_at"]


def test_patch_items_only_changes_updated_at(client: TestClient):
    collection, (a, b) = _draft(client, 2)
    body = client.patch(
        f"/api/collections/{collection['id']}",
        json={"items": [{"post_id": b["id"]}, {"post_id": a["id"]}], "base_updated_at": collection["updated_at"]},
    ).json()
    assert body["updated_at"] != collection["updated_at"]
    # 예전 시각으로 다시 보내면 409
    response = client.patch(
        f"/api/collections/{collection['id']}", json={"caption": "x", "base_updated_at": collection["updated_at"]}
    )
    assert response.status_code == 409 and response.json()["detail"] == STALE_MESSAGE


def test_patch_stale_409_and_bad_timestamp(client: TestClient):
    collection, _ = _draft(client, 1)
    old = (datetime.fromisoformat(collection["updated_at"]) - timedelta(seconds=5)).isoformat()
    response = client.patch(f"/api/collections/{collection['id']}", json={"caption": "x", "base_updated_at": old})
    assert response.status_code == 409 and response.json()["detail"] == STALE_MESSAGE
    response = client.patch(f"/api/collections/{collection['id']}", json={"caption": "x", "base_updated_at": "어제"})
    assert response.status_code == 422
    # 시간대 표기가 달라도 같은 시각이면 통과
    same = datetime.fromisoformat(collection["updated_at"]).astimezone(timezone(timedelta(hours=9))).isoformat()
    assert client.patch(
        f"/api/collections/{collection['id']}", json={"caption": "y", "base_updated_at": same}
    ).status_code == 200


def test_patch_rejects_bad_items(client: TestClient):
    collection, (a, b) = _draft(client, 2)
    other = _post(client)
    url = f"/api/collections/{collection['id']}"
    for items in (
        [{"post_id": a["id"]}],  # 빠짐
        [{"post_id": a["id"]}, {"post_id": a["id"]}],  # 중복
        [{"post_id": a["id"]}, {"post_id": other["id"]}],  # 다른 글
    ):
        response = client.patch(url, json={"items": items})
        assert response.status_code == 422, items
    response = client.patch(url, json={"items": [{"post_id": a["id"], "photo_id": other["photos"][0]["id"]},
                                                 {"post_id": b["id"]}]})
    assert response.status_code == 422 and "사진" in response.json()["detail"]
    response = client.patch(url, json={"cards": _cards([a["id"], other["id"]])})
    assert response.status_code == 422
    # 실패한 요청은 아무것도 바꾸지 않는다
    after = client.get(url).json()
    assert [i["post_id"] for i in after["items"]] == [a["id"], b["id"]]
    assert after["updated_at"] == collection["updated_at"]


# --- 다시 만들기, 취소, 삭제 ---


def test_regenerate_rules(client: TestClient):
    collection, _ = _draft(client, 1)
    url = f"/api/collections/{collection['id']}"
    stale = (datetime.fromisoformat(collection["updated_at"]) - timedelta(seconds=5)).isoformat()
    assert client.post(f"{url}/regenerate", json={"base_updated_at": stale}).status_code == 409
    response = client.post(f"{url}/regenerate", json={"base_updated_at": collection["updated_at"]})
    assert response.status_code == 200 and response.json()["status"] == "queued"
    assert client.post(f"{url}/regenerate").status_code == 409  # 대기 중에는 안 됨
    _set(collection["id"], status=models.FAILED, error="실패")
    body = client.post(f"{url}/regenerate").json()  # 본문 없이도 된다
    assert body["status"] == "queued" and body["error"] == ""


def test_cancel_rules(client: TestClient):
    # 문구 없음 → 실패
    post = _post(client)
    created = _create(client, [post["id"]])
    body = client.post(f"/api/collections/{created['id']}/cancel").json()
    assert body["status"] == "failed" and body["error"] == CANCELLED_MESSAGE
    assert client.post(f"/api/collections/{created['id']}/cancel").status_code == 409

    # 문구 있음(다시 만들기 중) → 초안
    collection, _ = _draft(client, 1)
    _set(collection["id"], status=models.GENERATING)
    body = client.post(f"/api/collections/{collection['id']}/cancel").json()
    assert body["status"] == "draft" and body["error"] == CANCELLED_MESSAGE
    assert body["cards"]["cover"]["title"] == "디저트 맛집 3곳"


def test_delete_rules_and_card_folder(client: TestClient):
    collection, (post,) = _draft(client, 1)
    folder = Path(get_settings().upload_dir) / "collections" / str(collection["id"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "card-0.jpg").write_bytes(_jpeg())

    _set(collection["id"], status=models.GENERATING)
    response = client.delete(f"/api/collections/{collection['id']}")
    assert response.status_code == 409 and "작성 중" in response.json()["detail"]
    _set(collection["id"], status=models.QUEUED)
    assert client.delete(f"/api/collections/{collection['id']}").status_code == 204
    assert not folder.exists()
    assert client.get(f"/api/collections/{collection['id']}").status_code == 404
    assert client.get(f"/api/posts/{post['id']}").status_code == 200  # 글은 그대로
    with SessionLocal() as session:
        assert session.scalars(
            select(models.CollectionItem).where(models.CollectionItem.collection_id == collection["id"])
        ).all() == []


def test_deleting_post_removes_its_items(client: TestClient):
    collection, (a, b) = _draft(client, 2)
    assert client.delete(f"/api/posts/{a['id']}").status_code == 204
    body = client.get(f"/api/collections/{collection['id']}").json()
    assert [i["post_id"] for i in body["items"]] == [b["id"]]
    with SessionLocal() as session:
        assert session.scalars(select(models.CollectionItem).where(models.CollectionItem.post_id == a["id"])).all() == []


def test_regenerate_without_items_is_rejected(client: TestClient):
    collection, (a,) = _draft(client, 1)
    client.delete(f"/api/posts/{a['id']}")
    response = client.post(f"/api/collections/{collection['id']}/regenerate")
    assert response.status_code == 409 and "남은 글" in response.json()["detail"]


# --- 카드 ---


def test_card_styles_list(client: TestClient):
    from app.cards import STYLES

    styles = client.get("/api/cards/styles").json()
    assert styles[0] == {"id": "random", "label": "랜덤"}
    assert [s["id"] for s in styles[1:]] == list(STYLES)


def test_get_card_404_before_render(client: TestClient):
    collection, _ = _draft(client, 1)
    assert client.get(f"/api/collections/{collection['id']}/cards/0").status_code == 404
    assert client.get("/api/collections/999999/cards/0").status_code == 404


def test_render_only_in_draft(client: TestClient):
    post = _post(client)
    created = _create(client, [post["id"]])
    response = client.post(f"/api/collections/{created['id']}/render", json={})
    assert response.status_code == 409


def test_render_unknown_style_is_422(client: TestClient):
    collection, _ = _draft(client, 1)
    response = client.post(f"/api/collections/{collection['id']}/render", json={"style": "없는스타일"})
    assert response.status_code == 422


def test_render_writes_cards_and_replaces_old_files(client: TestClient):
    collection, (a, b) = _draft(client, 2)
    url = f"/api/collections/{collection['id']}"
    client.patch(url, json={"items": [{"post_id": a["id"], "photo_id": a["photos"][1]["id"]}, {"post_id": b["id"]}]})
    folder = Path(get_settings().upload_dir) / "collections" / str(collection["id"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "card-9.jpg").write_bytes(b"old")  # 지난번에 더 많이 만든 카드

    response = client.post(f"{url}/render", json={"style": "random", "previous_style": "", "seed": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    from app.cards import STYLES

    assert body["style"] in STYLES and body["style_label"] == STYLES[body["style"]]
    kinds = [card["kind"] for card in body["cards"]]
    assert kinds == ["cover", "item", "item", "outro"]
    assert [card["index"] for card in body["cards"]] == [0, 1, 2, 3]
    assert body["cards"][1]["url"].startswith(f"/api/collections/{collection['id']}/cards/1?v=")
    assert not (folder / "card-9.jpg").exists()
    after = client.get(url).json()
    assert after["card_style"] == body["style"] and after["cards_count"] == 4
    assert client.get("/api/collections").json()[0]["cards_count"] == 4

    image = client.get(f"{url}/cards/1")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(image.content)).size == (1080, 1350)
    assert client.get(f"{url}/cards/4").status_code == 404

    # 마무리를 끄면 카드가 줄고 남은 옛 파일은 지운다. 다른 스타일 요청도 반영된다
    cards = client.get(url).json()["cards"]
    cards["outro"]["show"] = False
    client.patch(url, json={"cards": cards})
    other = next(style for style in STYLES if style != body["style"])
    second = client.post(f"{url}/render", json={"style": other}).json()
    assert [card["kind"] for card in second["cards"]] == ["cover", "item", "item"]
    assert second["style"] == other
    assert client.get(f"{url}/cards/3").status_code == 404
    assert client.get(url).json()["cards_count"] == 3
