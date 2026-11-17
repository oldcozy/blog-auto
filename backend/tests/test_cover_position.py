"""대표 이미지 꾸밈 위치 옮기기(화면에서 끌기): 위치 값 반영, 범위 밖 거절, 화면 밖으로 넘치면 보정."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import cover, worker
from app.main import app


@pytest.fixture
def photos(tmp_path):
    paths = []
    for index, color in enumerate(("red", "lime", "blue")):
        path = tmp_path / f"{index}.png"
        Image.new("RGB", (600, 400), color).save(path)
        paths.append(path)
    return paths


def _center(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


@pytest.mark.parametrize("style", [s for s, move in cover.MOVES.items() if move == "free"])
def test_free_styles_follow_position(photos, style):
    default = cover.render_cover(photos[:1], "가게 이름", "부제", style=style, seed=3)
    moved = cover.render_cover(photos[:1], "가게 이름", "부제", style=style, seed=3, position=(0.3, 0.25))
    assert moved.move == "free" and moved.data != default.data
    cx, cy = _center(moved.box)
    width, height = moved.box[2] - moved.box[0], moved.box[3] - moved.box[1]
    # 넓은 꾸밈은 화면 밖으로 나가지 않게 안쪽으로 밀린다(가운데가 갈 수 있는 범위로 보정)
    want_x = min(max(0.3, width / 2), 1 - width / 2)
    want_y = min(max(0.25, height / 2), 1 - height / 2)
    assert abs(cx - want_x) < 0.06 and abs(cy - want_y) < 0.06
    assert all(0 <= v <= 1 for v in moved.box)


@pytest.mark.parametrize("style", [s for s, move in cover.MOVES.items() if move in ("free", "band")])
def test_position_at_edge_is_kept_inside(photos, style):
    for position in ((0.0, 0.0), (1.0, 1.0), (0.0, 1.0)):
        result = cover.render_cover(photos[:2], "을지로 노포 국수집 할머니손칼국수", "비 오는 날", style=style,
                                    seed=1, position=position)
        left, top, right, bottom = result.box
        assert 0 <= left < right <= 1 and 0 <= top < bottom <= 1


@pytest.mark.parametrize("style", [s for s, move in cover.MOVES.items() if move == "band"])
def test_band_styles_move_only_up_and_down(photos, style):
    result = cover.render_cover(photos[:1], "가게", "부제", style=style, seed=2, position=(0.1, 0.2))
    left, top, right, bottom = result.box
    assert (left, right) == (0, 1)
    assert abs((top + bottom) / 2 - 0.2) < 0.06 or top == 0


def test_corner_snaps_to_nearest_corner(photos):
    for position, corner in (((0.9, 0.1), "tr"), ((0.1, 0.1), "tl"), ((0.8, 0.9), "br"), ((0.2, 0.7), "bl")):
        result = cover.render_cover(photos[:1], "가게", "", style="corner", seed=1, position=position)
        assert result.anchor == corner
        left, top, right, bottom = result.box
        assert (top == 0) == (corner[0] == "t") and (bottom == 1) == (corner[0] == "b")
        assert (left == 0) == (corner[1] == "l") and (right == 1) == (corner[1] == "r")


@pytest.mark.parametrize("style", list(cover.ANCHORS))
def test_fixed_styles_use_anchors(photos, style):
    first, second = cover.ANCHORS[style]
    default = cover.render_cover(photos[:2], "가게 이름", "부제", style=style, seed=4)
    other = cover.render_cover(photos[:2], "가게 이름", "부제", style=style, seed=4, anchor=second)
    assert default.anchor == first and other.anchor == second and default.data != other.data
    # 위치(끌기)는 정해진 자리 스타일에서 쓰지 않는다
    assert cover.render_cover(photos[:2], "가게 이름", "부제", style=style, seed=4, position=(0.5, 0.5)).data == default.data
    with pytest.raises(cover.CoverError, match="자리"):
        cover.render_cover(photos[:2], "가게 이름", style=style, anchor="middle")


def test_anchor_box_matches_side(photos):
    assert cover.render_cover(photos[:1], "가게", style="frame", anchor="top", seed=1).box[1] == 0
    assert cover.render_cover(photos[:1], "가게", style="sign", anchor="bottom", seed=1).box[3] == 1
    assert cover.render_cover(photos[:1], "가게", style="vertical", anchor="left", seed=1).box[0] == 0


def test_out_of_range_position_is_rejected(photos):
    with pytest.raises(cover.CoverError, match="0~1"):
        cover.render_cover(photos[:1], "가게", style="sticker", position=(1.2, 0.5))


def test_default_render_is_unchanged_by_new_arguments(photos):
    for style in cover.STYLES:
        plain = cover.create_cover(photos, "가게", "부제", style=style, seed=9)
        assert cover.create_cover(photos, "가게", "부제", style=style, seed=9, position=None, anchor=None) == plain


def test_random_style_ignores_anchor_it_cannot_use(photos):
    for seed in range(12):
        result = cover.render_cover(photos[:1], "가게", style="random", seed=seed, anchor="left")
        assert result.style in cover.STYLES


# ---------------------------------------------------------------- API

def _jpeg(color="skyblue") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    while worker.process_one():  # 만든 글이 뒤 테스트의 대기열에 남지 않게
        pass


@pytest.fixture
def post(client):
    created = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "위치 시험"})
    assert created.status_code == 201, created.text
    return created.json()


def test_api_returns_box_and_applies_position(client, post):
    url = f"/api/posts/{post['id']}/cover"
    made = client.post(url, json={"style": "sticker", "seed": 5, "position": {"x": 0.7, "y": 0.3}})
    assert made.status_code == 200, made.text
    data = made.json()
    assert data["move"] == "free" and data["anchor"] is None
    cx, cy = _center(data["box"])
    assert abs(cx - 0.7) < 0.1 and abs(cy - 0.3) < 0.1


def test_api_anchor_and_validation(client, post):
    url = f"/api/posts/{post['id']}/cover"
    fixed = client.post(url, json={"style": "sign", "anchor": "bottom", "seed": 1}).json()
    assert fixed["move"] == "anchor" and fixed["anchor"] == "bottom" and fixed["box"][3] == 1
    assert client.post(url, json={"style": "sign", "anchor": "left"}).status_code == 422
    assert client.post(url, json={"style": "sticker", "position": {"x": 1.5, "y": 0.2}}).status_code == 422
    assert client.post(url, json={"style": "sticker", "position": {"x": 0.5}}).status_code == 422


def test_api_with_photos_position(client, post):
    url = f"/api/posts/{post['id']}/cover/with-photos"
    files = [("extra", ("n.jpg", _jpeg("red"), "image/jpeg"))]
    made = client.post(url, data={"slots": "e0", "title": "가게", "style": "memo", "seed": "2",
                                  "position_x": "0.5", "position_y": "0.2"}, files=files)
    assert made.status_code == 200, made.text
    assert abs(_center(made.json()["box"])[1] - 0.2) < 0.1
    half = client.post(url, data={"slots": "e0", "title": "가게", "position_x": "0.5"}, files=files)
    assert half.status_code == 422


def test_styles_list_has_move_rules(client):
    items = {item["id"]: item for item in client.get("/api/cover/styles").json()[1:]}
    assert items["sticker"]["move"] == "free" and items["sticker"]["anchors"] == []
    assert items["basic"]["move"] == "band"
    assert items["corner"]["move"] == "corner"
    assert items["vertical"] == {**items["vertical"], "move": "anchor", "anchors": ["right", "left"]}
