"""카드 서명(BACKLOG C1·C2): 카드를 만들 때의 내용으로 서명·장수·만든 때를 서버에 남기고,
지금 내용과 다르면 cards_stale. 화면과 올림 완료는 기기 기록 대신 이것만 본다."""

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import models
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.routes import STALE_CARDS_MESSAGE
from tests.test_collections import _create, _draft, _jpeg, _no_leftover_queue, _post, _set, _set_post  # noqa: F401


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


# --- 서명 값 고정과 빠졌던 항목(리팩토링 점검 2026-12-02, 7-a) ---


def _signature(collection_id: int) -> str:
    with SessionLocal() as session:
        return session.get(models.Collection, collection_id).cards_signature


def _set_photo(photo_id: int, **fields) -> None:
    with SessionLocal() as session:
        photo = session.get(models.Photo, photo_id)
        for key, value in fields.items():
            setattr(photo, key, value)
        session.commit()


def _expected_signature(payload: dict) -> str:
    """서명 형식을 여기 따로 적어 둔다. 이 값이 바뀌면 이미 만든 카드가 전부 '예전 카드'로 보인다."""
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cards_plain(post_ids: list[int]) -> dict:
    return {
        "cover": {"kicker": "", "title": "표지", "subtitle": ""},
        "items": [{"post_id": pid, "line": "줄", "menu": ""} for pid in post_ids],
        "outro": {"line": "", "show": True},
    }


def test_signature_value_is_pinned(client: TestClient):
    """서명에 들어가는 항목·이름·순서·기본값을 고정한다(운영 모음의 서명이 그대로 나와야 한다)."""
    a = _post(client, photos=4, store_name="  가게A ", store_address="경기 수원시 영통구 매탄동 1", rating_taste="5")
    b = _post(client, photos=1, store_name="", place="송정 카페거리", store_address="", rating_taste="0")
    collection = _create(client, [a["id"], b["id"]], title="수원 맛집")
    cards = {
        "cover": {"kicker": "수원", "title": "", "subtitle": "부제"},
        "items": [
            {"post_id": a["id"], "line": "한 줄", "menu": "메뉴1 · 메뉴2", "menu_labels": ["라떼", ""]},
            {"post_id": b["id"], "line": "", "menu": ""},
        ],
        "outro": {"line": "블로그에서", "show": True},
    }
    _set(collection["id"], status=models.DRAFT, cards=cards, issue=7)
    pa = [p["id"] for p in a["photos"]]
    url = f"/api/collections/{collection['id']}"
    # 메인은 둘째 사진, 메뉴 사진은 넷째·첫째(고른 순서 그대로)
    body = {"items": [{"post_id": a["id"], "photo_id": pa[1], "extra_photo_ids": [pa[3], pa[0]]}, {"post_id": b["id"]}]}
    assert client.patch(url, json=body).status_code == 200
    _set_photo(pa[3], blur_faces=True)
    _set_photo(b["photos"][0]["id"], note="메모는 메뉴 사진일 때만 이름표")
    _render(client, url, style="editorial")

    expected = {
        "style": "editorial",
        "title": "수원 맛집",  # 표지 제목이 비면 모음 주제
        "kicker": "수원",
        "subtitle": "부제",
        "outro": {"line": "블로그에서", "show": True},
        "issue": 7,
        "items": [
            {
                "post": a["id"], "name": "가게A", "area": "영통구 매탄동", "rating": 5,
                "photo": pa[1], "blur": [False, True, False], "extra": [pa[3], pa[0]],
                "line": "한 줄", "menu": "메뉴1 · 메뉴2", "labels": ["라떼", ""],
            },
            {
                "post": b["id"], "name": "송정 카페거리", "area": "", "rating": 0,
                "photo": b["photos"][0]["id"], "blur": [False], "extra": [],
                "line": "", "menu": "", "labels": [],
            },
        ],
    }
    assert _signature(collection["id"]) == _expected_signature(expected)
    assert client.get(url).json()["cards_stale"] is False


def test_signature_uses_photo_notes_as_labels_and_first_photo_when_main_missing(client: TestClient):
    """이름표를 저장하지 않았으면 메뉴 사진의 메모, 메인 사진을 안 골랐으면 첫 사진(카드 입력과 같은 규칙)."""
    a = _post(client, photos=3, store_name="가게A")
    collection = _create(client, [a["id"]])
    pa = [p["id"] for p in a["photos"]]
    _set(collection["id"], status=models.DRAFT, cards=_cards_plain([a["id"]]), issue=None)
    url = f"/api/collections/{collection['id']}"
    body = {"items": [{"post_id": a["id"], "extra_photo_ids": [pa[2], pa[1]]}]}
    assert client.patch(url, json=body).status_code == 200
    _set_photo(pa[2], note=" 소금빵 ")
    _render(client, url)
    expected = {
        "style": "magazine", "title": "표지", "kicker": "", "subtitle": "",
        "outro": {"line": "", "show": True}, "issue": None,
        "items": [{
            "post": a["id"], "name": "가게A", "area": "구미시 송정동", "rating": 4,
            "photo": pa[0], "blur": [False, False, False], "extra": [pa[2], pa[1]],
            "line": "줄", "menu": "", "labels": ["소금빵", ""],
        }],
    }
    assert _signature(collection["id"]) == _expected_signature(expected)


@pytest.mark.parametrize(
    "change", ["extra", "extra_order", "label", "note", "blur_main", "blur_extra", "style", "rating", "address", "name"]
)
def test_more_changes_drawn_on_cards_make_them_stale(client: TestClient, change):
    """메뉴 사진, 이름표, 얼굴 가리기, 스타일, 글의 별점·주소·이름이 바뀌면 예전 카드다."""
    a = _post(client, photos=4, store_name="가게A")
    collection = _create(client, [a["id"]])
    pa = [p["id"] for p in a["photos"]]
    _set(collection["id"], status=models.DRAFT, cards=_cards_plain([a["id"]]), issue=None)
    url = f"/api/collections/{collection['id']}"
    item = {"post_id": a["id"], "photo_id": pa[0], "extra_photo_ids": [pa[1], pa[2]]}
    assert client.patch(url, json={"items": [item]}).status_code == 200
    _render(client, url)
    assert client.get(url).json()["cards_stale"] is False

    if change == "extra":
        assert client.patch(url, json={"items": [{**item, "extra_photo_ids": [pa[1]]}]}).status_code == 200
    elif change == "extra_order":
        assert client.patch(url, json={"items": [{**item, "extra_photo_ids": [pa[2], pa[1]]}]}).status_code == 200
    elif change == "label":
        cards = client.get(url).json()["cards"]
        cards["items"][0]["menu_labels"] = ["라떼", ""]
        assert client.patch(url, json={"cards": cards}).status_code == 200
    elif change == "note":
        _set_photo(pa[1], note="소금빵")  # 이름표를 저장하지 않았으면 사진 메모가 이름표
    elif change == "blur_main":
        _set_photo(pa[0], blur_faces=True)
    elif change == "blur_extra":
        _set_photo(pa[2], blur_faces=True)
    elif change == "style":
        _set(collection["id"], card_style="editorial")
    elif change == "rating":
        _set_post(a["id"], rating_taste=2)
    elif change == "address":
        _set_post(a["id"], store_address="서울 강남구 역삼동 1")
    else:
        _set_post(a["id"], store_name="새 이름")
    assert client.get(url).json()["cards_stale"] is True


@pytest.mark.parametrize("change", ["unused_note", "unused_blur", "same_area", "note_with_saved_labels"])
def test_changes_not_drawn_on_cards_keep_them_fresh(client: TestClient, change):
    """카드에 안 쓰는 사진의 메모·얼굴 가리기, 동네가 같은 주소 변경, 이름표를 저장한 뒤의 메모 변경은 그대로다."""
    a = _post(client, photos=4, store_name="가게A")
    collection = _create(client, [a["id"]])
    pa = [p["id"] for p in a["photos"]]
    cards = _cards_plain([a["id"]])
    if change == "note_with_saved_labels":
        cards["items"][0]["menu_labels"] = ["라떼"]
    _set(collection["id"], status=models.DRAFT, cards=cards)
    url = f"/api/collections/{collection['id']}"
    item = {"post_id": a["id"], "photo_id": pa[0], "extra_photo_ids": [pa[1]]}
    assert client.patch(url, json={"items": [item]}).status_code == 200
    _render(client, url)

    if change == "unused_note":
        _set_photo(pa[3], note="안 쓰는 사진")
    elif change == "unused_blur":
        _set_photo(pa[3], blur_faces=True)
    elif change == "same_area":
        _set_post(a["id"], store_address="경북 구미시 송정동 99-9")
    else:
        _set_photo(pa[1], note="소금빵")
    assert client.get(url).json()["cards_stale"] is False


def test_reading_collections_never_makes_blur_files(client: TestClient, monkeypatch):
    """서명 계산은 값만 본다: 목록·조회 때 얼굴 가리기 파일(display_path)을 만들지 않는다."""
    from app import collections_api

    a = _post(client, photos=2, store_name="가게A")
    collection = _create(client, [a["id"]])
    _set(collection["id"], status=models.DRAFT, cards=_cards_plain([a["id"]]))
    url = f"/api/collections/{collection['id']}"
    _render(client, url)
    _set_photo(a["photos"][0]["id"], blur_faces=True)

    def _boom(*args, **kwargs):
        raise AssertionError("조회 때 display_path를 부르면 안 된다")

    monkeypatch.setattr(collections_api, "display_path", _boom)
    assert client.get(url).json()["cards_stale"] is True
    assert client.get("/api/collections").status_code == 200


@pytest.mark.parametrize(
    "address, area",
    [
        ("경기 수원시 영통구 매탄동 1", "영통구 매탄동"),
        ("서울특별시 강남구 테헤란로 1 (역삼동)", "강남구 역삼동"),
        ("", ""),
    ],
)
def test_item_area_is_what_the_card_draws(client: TestClient, address, area):
    """편집 화면의 동네는 서버가 내려 준다(카드에 찍히는 short_area와 같은 값, 리팩토링 점검 7-b)."""
    a = _post(client, store_name="가게A", store_address=address)
    collection = _create(client, [a["id"]])
    assert collection["items"][0]["area"] == area
    assert client.get("/api/collections").json()[0]["items"][0]["area"] == area
