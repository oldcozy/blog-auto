"""인스타 카드 2차(백엔드): 브랜드 설정 API, 회차 배정, PATCH 확장(메뉴 사진, 이름표, 회차), CollectionOut 형식,
렌더러에 넘기는 값(handle/issue/accent/extra_photos/menu_labels, 기본 스타일)."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import users
from app import collections_api, insta_brand, models
from app.db import SessionLocal
from app.main import app

BRAND = {
    "handle": "@testmag",
    "accent": "#F5BA28",
    "default_style": "magazine",
    "next_issue": 1,
    "fixed_hashtags": [],
    "caption_footer": "",
}


def _jpeg(color: str = "plum") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_leftover_queue():
    """만든 대기 모음을 끝에 실패로 돌려 다른 테스트의 워커가 집지 않게 한다."""
    yield
    with SessionLocal() as session:
        for collection in session.scalars(
            select(models.Collection).where(models.Collection.status.in_([models.QUEUED, models.GENERATING]))
        ):
            collection.status = models.FAILED
        session.commit()


def _put_brand(client: TestClient, **changes) -> dict:
    response = client.put("/api/insta/brand", json={**BRAND, **changes})
    assert response.status_code == 200, response.text
    return response.json()


def _post(client: TestClient, photos: int = 4, notes: list[str] | None = None) -> dict:
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    data = {"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3", "rating_taste": "4"}
    if notes is not None:
        data["notes"] = notes
    response = client.post("/api/posts", files=files, data=data)
    assert response.status_code == 201, response.text
    post_id = response.json()["id"]
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.status, post.title, post.body = models.DRAFT, "제목", "본문"
        session.commit()
    return client.get(f"/api/posts/{post_id}").json()


def _draft(client: TestClient, posts: list[dict]) -> dict:
    created = client.post("/api/collections", json={"title": "디저트", "post_ids": [p["id"] for p in posts]})
    assert created.status_code == 201, created.text
    with SessionLocal() as session:
        collection = session.get(models.Collection, created.json()["id"])
        collection.status = models.DRAFT
        collection.cards = {
            "cover": {"kicker": "구미", "title": "디저트 맛집", "subtitle": ""},
            "items": [{"post_id": p["id"], "line": "한 줄", "menu": "고구마 · 앙버터"} for p in posts],
            "outro": {"line": "끝", "show": True},
        }
        session.commit()
    return client.get(f"/api/collections/{created.json()['id']}").json()


# --- 브랜드 설정 ---


def test_get_brand_defaults_when_no_row(client: TestClient):
    with SessionLocal() as session:
        session.query(models.InstaBrand).delete()
        session.commit()
    assert client.get("/api/insta/brand").json() == {
        "handle": "",
        "accent": "#F5BA28",
        "default_style": "magazine",
        "next_issue": 1,
        "fixed_hashtags": [],
        "caption_footer": "",
    }
    with SessionLocal() as session:
        assert insta_brand.get_brand(session, users.local_user(session).id)["accent"] == "#F5BA28"
        assert session.query(models.InstaBrand).count() == 0  # 읽기만으로 행을 만들지 않는다


def test_put_brand_saves_and_cleans(client: TestClient):
    saved = _put_brand(
        client,
        handle="  @yourmagazine ",
        accent="#ff7f50",
        default_style="editorial",
        next_issue=7,
        fixed_hashtags=["#구미맛집", " 구미맛집", "", "디저트"],
        caption_footer=" 저장해 두고 가 보세요 ",
    )
    assert saved == {
        "handle": "@yourmagazine",
        "accent": "#FF7F50",
        "default_style": "editorial",
        "next_issue": 7,
        "fixed_hashtags": ["구미맛집", "디저트"],
        "caption_footer": "저장해 두고 가 보세요",
    }
    assert client.get("/api/insta/brand").json() == saved
    with SessionLocal() as session:
        assert insta_brand.get_brand(session, users.local_user(session).id) == saved
    _put_brand(client)


@pytest.mark.parametrize(
    "changes",
    [
        {"accent": "F5BA28"},
        {"accent": "#F5BA2"},
        {"accent": "#GGGGGG"},
        {"default_style": "없는스타일"},
        {"default_style": "random"},
        {"next_issue": 0},
        {"fixed_hashtags": [f"태그{i}" for i in range(11)]},
        {"fixed_hashtags": ["가" * 51]},
        {"handle": "@" + "a" * 40},
    ],
)
def test_put_brand_rejects_invalid(client: TestClient, changes):
    response = client.put("/api/insta/brand", json={**BRAND, **changes})
    assert response.status_code == 422, response.text


def test_put_brand_requires_full_body(client: TestClient):
    _put_brand(client, handle="@a", next_issue=5)
    # 전체 덮어쓰기: 빠진 필드는 기본값이 된다
    saved = client.put("/api/insta/brand", json={"accent": "#000000"}).json()
    assert saved["handle"] == "" and saved["next_issue"] == 1 and saved["accent"] == "#000000"
    _put_brand(client)


# --- 회차 ---


def test_create_assigns_issue_and_increments(client: TestClient):
    _put_brand(client, next_issue=41)
    post = _post(client, photos=1)
    first = client.post("/api/collections", json={"title": "하나", "post_ids": [post["id"]]}).json()
    second = client.post("/api/collections", json={"title": "둘", "post_ids": [post["id"]]}).json()
    assert (first["issue"], second["issue"]) == (41, 42)
    assert client.get("/api/insta/brand").json()["next_issue"] == 43


def test_create_assigns_issue_without_brand_row(client: TestClient):
    with SessionLocal() as session:
        session.query(models.InstaBrand).delete()
        session.commit()
    post = _post(client, photos=1)
    created = client.post("/api/collections", json={"title": "하나", "post_ids": [post["id"]]}).json()
    assert created["issue"] == 1
    assert client.get("/api/insta/brand").json()["next_issue"] == 2
    _put_brand(client)


def test_failed_create_does_not_use_issue(client: TestClient):
    _put_brand(client, next_issue=9)
    response = client.post("/api/collections", json={"title": "x", "post_ids": [999999]})
    assert response.status_code == 422
    assert client.get("/api/insta/brand").json()["next_issue"] == 9


def test_patch_issue_set_clear_and_keep(client: TestClient):
    collection = _draft(client, [_post(client, photos=1)])
    url = f"/api/collections/{collection['id']}"
    assert client.patch(url, json={"issue": 12}).json()["issue"] == 12
    assert client.patch(url, json={"title": "새 주제"}).json()["issue"] == 12  # 보내지 않으면 그대로
    assert client.patch(url, json={"issue": None}).json()["issue"] is None
    assert client.patch(url, json={"issue": 0}).status_code == 422


# --- 메뉴 사진과 이름표 ---


def test_collection_out_shape(client: TestClient):
    post = _post(client, photos=2, notes=["앙버터", ""])
    collection = _draft(client, [post])
    assert isinstance(collection["issue"], int)
    item = collection["items"][0]
    assert item["extra_photo_ids"] == []
    assert item["photos"] == [
        {"id": post["photos"][0]["id"], "url": f"/api/photos/{post['photos'][0]['id']}", "note": "앙버터"},
        {"id": post["photos"][1]["id"], "url": f"/api/photos/{post['photos'][1]['id']}", "note": ""},
    ]


def test_patch_extra_photos_saved_in_order(client: TestClient):
    a, b = _post(client), _post(client)
    collection = _draft(client, [a, b])
    url = f"/api/collections/{collection['id']}"
    pa = [p["id"] for p in a["photos"]]
    response = client.patch(
        url,
        json={"items": [
            {"post_id": a["id"], "photo_id": pa[1], "extra_photo_ids": [pa[3], pa[0]]},
            {"post_id": b["id"]},
        ]},
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert items[0]["extra_photo_ids"] == [pa[3], pa[0]]
    assert items[1]["extra_photo_ids"] == []

    # 보내지 않으면 그대로 두되, 새 메인 사진과 겹치는 것은 뺀다
    again = client.patch(url, json={"items": [{"post_id": a["id"], "photo_id": pa[3]}, {"post_id": b["id"]}]}).json()
    assert again["items"][0]["extra_photo_ids"] == [pa[0]]
    # 빈 목록이면 지운다
    cleared = client.patch(
        url, json={"items": [{"post_id": a["id"], "extra_photo_ids": []}, {"post_id": b["id"]}]}
    ).json()
    assert cleared["items"][0]["extra_photo_ids"] == []


@pytest.mark.parametrize("case", ["other_post", "four", "duplicate", "same_as_main", "same_as_first_when_no_main"])
def test_patch_extra_photos_rejects(client: TestClient, case):
    a, b = _post(client), _post(client, photos=1)
    collection = _draft(client, [a, b])
    pa = [p["id"] for p in a["photos"]]
    item = {
        "other_post": {"photo_id": pa[0], "extra_photo_ids": [b["photos"][0]["id"]]},
        "four": {"photo_id": pa[0], "extra_photo_ids": pa[1:] + [pa[1]]},
        "duplicate": {"photo_id": pa[0], "extra_photo_ids": [pa[1], pa[1]]},
        "same_as_main": {"photo_id": pa[2], "extra_photo_ids": [pa[2]]},
        "same_as_first_when_no_main": {"extra_photo_ids": [pa[0]]},
    }[case]
    response = client.patch(
        f"/api/collections/{collection['id']}",
        json={"items": [{"post_id": a["id"], **item}, {"post_id": b["id"]}]},
    )
    assert response.status_code == 422, response.text
    assert client.get(f"/api/collections/{collection['id']}").json()["items"][0]["extra_photo_ids"] == []


def test_patch_menu_labels(client: TestClient):
    post = _post(client)
    collection = _draft(client, [post])
    url = f"/api/collections/{collection['id']}"
    cards = collection["cards"]
    cards["items"][0]["menu_labels"] = [" 앙버터 ", "", "고구마"]
    saved = client.patch(url, json={"cards": cards}).json()
    assert saved["cards"]["items"][0]["menu_labels"] == ["앙버터", "", "고구마"]

    # 보내지 않으면 키를 남기지 않는다
    del cards["items"][0]["menu_labels"]
    assert "menu_labels" not in client.patch(url, json={"cards": cards}).json()["cards"]["items"][0]

    for labels in (["가" * 13], ["a", "b", "c", "d"]):
        cards["items"][0]["menu_labels"] = labels
        assert client.patch(url, json={"cards": cards}).status_code == 422
    cards["items"][0]["menu_labels"] = ["가" * 12]
    assert client.patch(url, json={"cards": cards}).status_code == 200


# --- 렌더러에 넘기는 값 ---


@pytest.fixture
def captured(monkeypatch):
    calls: list[dict] = []

    def fake_render(deck, style="random", previous_style="", seed=None, font_path=""):
        calls.append({"deck": deck, "style": style})
        used = "magazine" if style == "random" else style
        return [("cover", b"jpeg")] + [("item", b"jpeg") for _ in deck.stores], used

    monkeypatch.setattr(collections_api, "render_cards", fake_render)
    return calls


def test_render_passes_brand_issue_and_default_style(client: TestClient, captured):
    _put_brand(client, handle="@yourmagazine", accent="#FF7F50", default_style="frame")
    collection = _draft(client, [_post(client, photos=1)])
    url = f"/api/collections/{collection['id']}"
    client.patch(url, json={"issue": 3})

    assert client.post(f"{url}/render", json={}).status_code == 200
    call = captured[-1]
    assert call["style"] == "frame"  # 보내지 않으면 브랜드 기본 스타일
    deck = call["deck"]
    assert deck.handle == "@yourmagazine" and deck.issue == "3" and deck.accent == (255, 127, 80)

    client.post(f"{url}/render")  # 본문 없이도 기본 스타일
    assert captured[-1]["style"] == "frame"
    client.post(f"{url}/render", json={"style": "random"})
    assert captured[-1]["style"] == "random"
    client.post(f"{url}/render", json={"style": "editorial"})
    assert captured[-1]["style"] == "editorial"

    client.patch(url, json={"issue": None})
    _put_brand(client, handle="")
    client.post(f"{url}/render", json={})
    assert captured[-1]["deck"].handle == "" and captured[-1]["deck"].issue == ""
    _put_brand(client)


def test_render_menu_label_priority(client: TestClient, captured):
    _put_brand(client)
    a = _post(client, notes=["메인", "앙버터", "", "고구마"])
    b = _post(client, notes=["메인", "", "", ""])
    c = _post(client, notes=["메인", "통팥", "", ""])
    collection = _draft(client, [a, b, c])
    url = f"/api/collections/{collection['id']}"
    pa, pb, pc = ([p["id"] for p in post["photos"]] for post in (a, b, c))
    client.patch(url, json={"items": [
        {"post_id": a["id"], "photo_id": pa[0], "extra_photo_ids": [pa[3], pa[2], pa[1]]},
        {"post_id": b["id"], "photo_id": pb[0], "extra_photo_ids": [pb[1], pb[2]]},
        {"post_id": c["id"], "photo_id": pc[0], "extra_photo_ids": [pc[1]]},
    ]})
    cards = client.get(url).json()["cards"]
    cards["items"][2]["menu_labels"] = ["직접 적은 이름"]
    client.patch(url, json={"cards": cards})

    client.post(f"{url}/render", json={})
    stores = captured[-1]["deck"].stores
    # a: 사진별 메모(빈 것도 자리 유지, 메뉴 사진 순서대로)
    assert stores[0].menu_labels == ["고구마", "", "앙버터"]
    assert [p.name for p in stores[0].extra_photos] == [
        Path_name(a, 3), Path_name(a, 2), Path_name(a, 1)
    ]
    # b: 메모가 다 비었으면 빈 목록(렌더러가 추천 메뉴를 나눠 씀)
    assert stores[1].menu_labels == [] and len(stores[1].extra_photos) == 2
    # c: cards의 menu_labels가 메모보다 먼저
    assert stores[2].menu_labels == ["직접 적은 이름"]
    assert stores[0].photo.name == Path_name(a, 0)


def Path_name(post: dict, index: int) -> str:
    with SessionLocal() as session:
        photo = session.get(models.Photo, post["photos"][index]["id"])
        return photo.filename.replace("\\", "/").rsplit("/", 1)[-1]


def test_render_skips_deleted_extra_photos(client: TestClient, captured):
    post = _post(client, notes=["", "앙버터", "고구마", ""])
    collection = _draft(client, [post])
    url = f"/api/collections/{collection['id']}"
    ids = [p["id"] for p in post["photos"]]
    client.patch(url, json={"items": [{"post_id": post["id"], "photo_id": ids[0], "extra_photo_ids": [ids[1], ids[2]]}]})
    with SessionLocal() as session:
        session.delete(session.get(models.Photo, ids[1]))
        session.commit()
    client.post(f"{url}/render", json={})
    store = captured[-1]["deck"].stores[0]
    assert len(store.extra_photos) == 1 and store.menu_labels == ["고구마"]
