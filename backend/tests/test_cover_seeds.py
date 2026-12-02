"""대표 이미지 무작위 값 나누기: photo_seed(사진 배치·자르기)와 decor_seed(스타일 고르기·꾸밈 색·변형).

화면의 세 버튼이 서로 다른 쪽을 바꾸지 않는지 본다:
[이미지 새로 만들기]=photo_seed만, [꾸밈 스타일 새로 만들기]=스타일·decor_seed, [같은 꾸밈 스타일로 새로 만들기]=decor_seed만.
"""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageChops, ImageDraw

from app import cover, worker
from app.main import app


@pytest.fixture
def photos(tmp_path):
    """자르는 위치가 바뀌면 결과가 달라지도록 무늬가 있는 사진."""
    paths = []
    for index, color in enumerate(("red", "lime", "blue", "yellow")):
        image = Image.new("RGB", (800, 600), color)
        draw = ImageDraw.Draw(image)
        for x in range(0, 800, 40):
            draw.line((x, 0, x + 300, 600), fill="white", width=8)
        path = tmp_path / f"{index}.png"
        image.save(path)
        paths.append(path)
    return paths


def _image(result) -> Image.Image:
    return Image.open(io.BytesIO(result.data)).convert("RGB")


def _same(a: Image.Image, b: Image.Image, box) -> bool:
    """JPEG 압축 차이를 빼고 box 영역이 같은지."""
    diff = ImageChops.difference(a.crop(box), b.crop(box)).convert("L")
    return diff.getextrema()[1] < 40


def _px(box):
    return tuple(round(v * 900) for v in box)


def test_photo_seed_changes_only_photos(photos):
    """sign: 위쪽 색 띠(꾸밈)는 같고 아래 사진만 바뀐다."""
    base = cover.render_cover(photos[:3], "가게 이름", "부제", style="sign", photo_seed=1, decor_seed=7)
    changed = None
    for seed in range(2, 12):
        other = cover.render_cover(photos[:3], "가게 이름", "부제", style="sign", photo_seed=seed, decor_seed=7)
        assert other.box == base.box
        band = _px(base.box)
        # 꾸밈 띠(색·글씨) 그대로. 띠와 사진 경계는 JPEG 블록이 걸쳐 10px 떼고 본다
        assert _same(_image(base), _image(other), (0, 0, 900, band[3] - 10))
        if not _same(_image(base), _image(other), (0, band[3] + 10, 900, 900)):
            changed = other
    assert changed is not None  # 어떤 photo_seed에서는 사진 배치·자르기가 달라진다


def test_decor_seed_changes_only_decor(photos):
    """sign: 아래 사진은 같고 띠 색만 바뀐다."""
    base = cover.render_cover(photos[:3], "가게 이름", "부제", style="sign", photo_seed=5, decor_seed=1)
    changed = False
    for seed in range(2, 12):
        other = cover.render_cover(photos[:3], "가게 이름", "부제", style="sign", photo_seed=5, decor_seed=seed)
        band = _px(other.box)
        assert _same(_image(base), _image(other), (0, band[3] + 10, 900, 900))  # 사진 그대로
        changed = changed or not _same(_image(base), _image(other), (0, 0, 900, band[3] - 10))
    assert changed  # 꾸밈 색은 바뀐다


@pytest.mark.parametrize("style", ["sticker", "memo", "basic-tint", "corner"])
def test_photo_seed_keeps_decor_place_for_overlay_styles(photos, style):
    """사진 위에 얹는 스타일도 사진 배치만 바꾸면 꾸밈 자리(box)는 그대로."""
    first = cover.render_cover(photos[:4], "가게", "부제", style=style, photo_seed=1, decor_seed=3)
    second = cover.render_cover(photos[:4], "가게", "부제", style=style, photo_seed=9, decor_seed=3)
    assert first.box == second.box and first.style == second.style


def test_random_style_follows_decor_seed_only(photos):
    chosen = {cover.render_cover(photos[:1], "가게", style="random", photo_seed=p, decor_seed=4).style
              for p in range(6)}
    assert len(chosen) == 1


def test_single_seed_means_both(photos):
    one = cover.render_cover(photos[:2], "가게", "부제", style="frame", seed=8)
    both = cover.render_cover(photos[:2], "가게", "부제", style="frame", photo_seed=8, decor_seed=8)
    assert one.data == both.data
    # 한쪽만 주면 나머지는 seed
    assert cover.render_cover(photos[:2], "가게", style="frame", seed=8, photo_seed=8).data == \
        cover.render_cover(photos[:2], "가게", style="frame", seed=8).data


@pytest.mark.parametrize("count", [2, 3, 4])
@pytest.mark.parametrize("box", [(0, 0, 900, 900), (36, 36, 864, 640), (0, 0, 600, 900)])
def test_variant_tiles_keep_order_and_stay_inside(count, box):
    for variant in range(len(cover.PHOTO_VARIANTS[count]) + 1):
        tiles = cover._variant_tiles(count, box, 10, variant)
        assert len(tiles) == count
        for left, top, right, bottom in tiles:
            assert box[0] <= left < right <= box[2] and box[1] <= top < bottom <= box[3]
        for i, a in enumerate(tiles):  # 겹치지 않음
            for b in tiles[i + 1:]:
                assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        areas = [(r - l) * (b - t) for l, t, r, b in tiles]
        if variant or count >= 3:
            assert areas[0] == max(areas)  # 첫 사진(1번)이 가장 크다


def test_no_seed_keeps_default_layout(photos):
    """photo_seed가 없으면 예전과 같은 기본 배치·가운데 자르기."""
    plain = Image.new("RGB", (900, 900))
    cover._photo_ground(plain, [Image.open(p).convert("RGB") for p in photos[:3]], (0, 0, 900, 900))
    again = Image.new("RGB", (900, 900))
    cover._photo_ground(again, [Image.open(p).convert("RGB") for p in photos[:3]], (0, 0, 900, 900), seed=None)
    assert ImageChops.difference(plain, again).getbbox() is None


# ---------------------------------------------------------------- API

def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "skyblue").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    while worker.process_one():  # 만든 글이 뒤 테스트의 대기열에 남지 않게
        pass


def test_api_passes_both_seeds(client, monkeypatch):
    from app import posts_api

    post = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "씨앗"}).json()
    seen = []
    real = posts_api.render_cover

    def spy(*args, **kwargs):
        seen.append({k: kwargs.get(k) for k in ("seed", "photo_seed", "decor_seed")})
        return real(*args, **kwargs)

    monkeypatch.setattr(posts_api, "render_cover", spy)
    url = f"/api/posts/{post['id']}/cover"
    assert client.post(url, json={"style": "frame", "photo_seed": 3, "decor_seed": 4}).status_code == 200
    assert seen[-1] == {"seed": None, "photo_seed": 3, "decor_seed": 4}
    assert client.post(url, json={"style": "frame", "seed": 5}).status_code == 200
    assert seen[-1] == {"seed": 5, "photo_seed": None, "decor_seed": None}
    extra = client.post(f"{url}/with-photos", data={"slots": "e0", "style": "sign", "photo_seed": "1", "decor_seed": "2"},
                        files=[("extra", ("n.jpg", _jpeg(), "image/jpeg"))])
    assert extra.status_code == 200, extra.text
    assert seen[-1] == {"seed": None, "photo_seed": 1, "decor_seed": 2}
