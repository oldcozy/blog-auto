"""대표 이미지 배치·문구와 API의 소유권·오류·삭제 동작 검증."""

import io
import logging
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import cover, models, routes
from app.db import SessionLocal
from app.main import app


@pytest.fixture
def photos(tmp_path):
    paths = []
    for index, color in enumerate(("red", "lime", "blue", "yellow")):
        path = tmp_path / f"{index}.png"
        Image.new("RGB", (800, 400), color).save(path)
        paths.append(path)
    return paths


@pytest.mark.parametrize("count,points", [
    (1, [(100, 100)]),
    (2, [(100, 100), (700, 100)]),
    (3, [(100, 100), (100, 800), (700, 800)]),
    (4, [(100, 100), (700, 100), (100, 800), (700, 800)]),
])
def test_layout_and_jpeg(photos, count, points):
    image = Image.open(io.BytesIO(cover.create_cover(photos[:count], "맛있는 가게", "무한리필", style="basic")[0]))
    assert image.size == (900, 900) and image.format == "JPEG"
    expected = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    for point, color in zip(points, expected):
        assert all(abs(a - b) < 5 for a, b in zip(image.getpixel(point), color))
    boxes = cover.layout(count)
    assert sum((r - l) * (b - t) for l, t, r, b in boxes) == 900 * 900


def test_center_crop_preserves_ratio(tmp_path):
    path = tmp_path / "wide.png"
    source = Image.new("RGB", (1200, 400), "blue")
    ImageDraw.Draw(source).rectangle((400, 0, 799, 399), fill="red")
    source.save(path)
    image = Image.open(io.BytesIO(cover.create_cover([path], "중앙", style="basic")[0]))
    # 정사각형으로 중앙 크롭하면 양 끝의 파란 영역은 보이지 않는다.
    for point in ((20, 20), (880, 20), (20, 880), (880, 880)):
        assert image.getpixel(point)[0] > 245


def test_long_title_and_subtitle(photos):
    title = "아주긴가게이름" * 28 + "끝끝끝끝"
    title = title[:200]
    lines, font = cover.fit_title(title, cover.find_font())
    assert len(lines) == 2 and "".join(lines) == title
    assert all(font.getlength(line) <= 780 for line in lines)
    assert font.size < 88
    assert Image.open(io.BytesIO(cover.create_cover(photos, title, "한" * 100)[0])).size == (900, 900)


def test_missing_font(photos, monkeypatch):
    monkeypatch.setattr(cover, "FONT_PATHS", ("/없는글꼴.ttf",))
    with pytest.raises(cover.CoverFontError, match="COVER_FONT_PATH"):
        cover.create_cover(photos, "가게")


@pytest.fixture
def setup_api(tmp_path, photos, monkeypatch):
    monkeypatch.setattr(routes.settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(routes.settings, "cover_font_path", "")
    with TestClient(app) as client:
        with SessionLocal() as session:
            post = models.Post(status=models.APPROVED, place="장소", store_name="가게 이름")
            other = models.Post(status=models.APPROVED, place="다른 글")
            empty = models.Post(status=models.APPROVED)
            for index, path in enumerate(photos):
                post.photos.append(models.Photo(position=index + 1, filename=path.name, width=800, height=400))
            other.photos.append(models.Photo(position=1, filename=photos[0].name, width=800, height=400))
            session.add_all([post, other, empty])
            session.commit()
            ids = (post.id, other.id, empty.id, [p.id for p in post.photos], other.photos[0].id)
        yield client, ids, tmp_path
        with SessionLocal() as session:
            for post_id in ids[:3]:
                row = session.get(models.Post, post_id)
                if row:
                    session.delete(row)
            session.commit()


def test_api_get_generate_defaults_order_and_delete(setup_api, monkeypatch, caplog):
    client, (post_id, _, _, photo_ids, _), root = setup_api
    endpoint = f"/api/posts/{post_id}/cover"
    assert client.get(endpoint).status_code == 404
    assert client.get("/api/posts/99999999/cover").status_code == 404
    actual = routes.create_cover
    calls = []

    def capture(paths, title, subtitle, font, **kwargs):
        calls.append((paths, title, subtitle))
        return actual(paths, title, subtitle, font, **kwargs)

    monkeypatch.setattr(routes, "create_cover", capture)
    with caplog.at_level(logging.INFO, logger="app"):
        made = client.post(endpoint, json={"photo_ids": []})
    assert made.status_code == 200, made.text
    assert calls[-1][1] == "가게 이름" and len(calls[-1][0]) == 4
    assert any(getattr(r, "job_id", None) == post_id and getattr(r, "stage", None) == "cover" for r in caplog.records)
    fetched = client.get(made.json()["url"])
    assert fetched.status_code == 200 and fetched.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(fetched.content)).size == (900, 900)
    again = client.post(endpoint, json={"photo_ids": photo_ids[::-1], "title": "새 제목", "subtitle": "특징"})
    assert again.status_code == 200 and again.json()["url"] != made.json()["url"]
    assert [p.name for p in calls[-1][0]] == ["3.png", "2.png", "1.png", "0.png"]
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.store_name = ""
        session.commit()
    assert client.post(endpoint, json={}).status_code == 200
    assert calls[-1][1] == "장소"
    assert client.delete(f"/api/posts/{post_id}").status_code == 204
    assert not (root / str(post_id)).exists()
    assert client.get(endpoint).status_code == 404


def test_api_validation_errors(setup_api, monkeypatch):
    client, (post_id, _, empty_id, photo_ids, foreign_id), root = setup_api
    endpoint = f"/api/posts/{post_id}/cover"
    for body in ({"photo_ids": [foreign_id]}, {"photo_ids": [9999999]},
                 {"photo_ids": [photo_ids[0]] * 2}, {"photo_ids": photo_ids + [foreign_id]},
                 {"title": "가" * 201}, {"subtitle": "가" * 101}):
        assert client.post(endpoint, json=body).status_code == 422
    empty = client.post(f"/api/posts/{empty_id}/cover", json={})
    assert empty.status_code == 422 and "사진이 없습니다" in empty.json()["detail"]
    monkeypatch.setattr(cover, "FONT_PATHS", ("/없는글꼴.ttf",))
    missing = client.post(endpoint, json={})
    assert missing.status_code == 503 and "한글 글꼴" in missing.json()["detail"]
    assert "COVER_FONT_PATH" in missing.json()["detail"]
    assert not (root / str(post_id) / "cover.jpg").exists()


def test_api_missing_photo_and_blank_title(setup_api):
    client, (post_id, _, _, photo_ids, _), root = setup_api
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.store_name = post.place = ""
        session.commit()
    endpoint = f"/api/posts/{post_id}/cover"
    response = client.post(endpoint, json={})
    assert response.status_code == 422 and "제목" in response.json()["detail"]
    (root / "0.png").unlink()
    response = client.post(endpoint, json={"title": "제목", "photo_ids": [photo_ids[0]]})
    assert response.status_code == 422 and "사진 파일" in response.json()["detail"]


LONG_TITLE = "구미 송정동 골목 끝에 숨어 있는 아주 작은 호두과자 가게 앙호두 본점 아니고 송정점"


def test_styles_contract():
    assert list(cover.STYLES)[0] == "basic"
    assert set(cover.STYLES) == set(cover.RENDERERS)
    assert all(key.isascii() and key.islower() and label for key, label in cover.STYLES.items())


@pytest.mark.parametrize("style", list(cover.STYLES))
@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_every_style_and_layout(photos, style, count):
    for title, subtitle in ((LONG_TITLE, ""), ("앙호두 구미송정점", "앙버터는 따로 주문 필수!")):
        data, used = cover.create_cover(photos[:count], title, subtitle, style=style, seed=count)
        image = Image.open(io.BytesIO(data))
        assert used == style and image.size == (900, 900) and image.format == "JPEG"


def test_random_avoids_previous_style(photos):
    seen = set()
    for seed in range(40):
        _, used = cover.create_cover(photos[:1], "가게", style="random", previous_style="sticker", seed=seed)
        assert used in cover.STYLES and used != "sticker"
        seen.add(used)
    assert len(seen) >= 4


def test_seed_is_reproducible(photos):
    first = cover.create_cover(photos, "가게", "부제", style="random", seed=11)
    assert cover.create_cover(photos, "가게", "부제", style="random", seed=11) == first
    variants = {cover.create_cover(photos, "가게", "부제", style="tape", seed=s)[0] for s in range(4)}
    assert len(variants) > 1


def test_unknown_style(photos):
    with pytest.raises(cover.CoverError, match="스타일"):
        cover.create_cover(photos, "가게", style="neon")


def test_missing_decor_fonts_fall_back(photos, monkeypatch, tmp_path):
    monkeypatch.setattr(cover, "DECOR_FONT_DIR", tmp_path / "없음")
    base = cover.find_font()
    assert set(cover.decor_fonts(base).values()) == {base}
    for style in cover.STYLES:
        data, used = cover.create_cover(photos, "가게 이름", "부제", style=style, seed=1)
        assert used == style and Image.open(io.BytesIO(data)).size == (900, 900)


def test_text_colors_keep_contrast(tmp_path):
    assert cover.ink_for((255, 255, 255)) == cover.INK and cover.ink_for((0, 0, 0)) == cover.WHITE
    gray = tmp_path / "gray.png"
    Image.new("RGB", (300, 300), (128, 128, 128)).save(gray)
    # 무채색 사진이면 기본 색 중 하나를 쓴다
    hue = cover.photo_hue(Image.open(gray).convert("RGB"), random.Random(1))
    assert any(min(abs(hue - base) % 1, 1 - abs(hue - base) % 1) <= 0.031 for base in cover.FALLBACK_HUES)
    for step in range(36):
        colors = cover.make_colors(step / 36, random.Random(step))
        # 큰 글씨 기준(WCAG AA 3:1)보다 넉넉하게 4:1 이상
        for name in ("pastel", "other", "badge"):
            assert cover.contrast(cover.ink_for(colors[name]), colors[name]) >= 4
        assert cover.contrast(colors["shade"], cover.CREAM) >= 4.5
        assert cover.contrast(colors["deep"], (255, 253, 247)) >= 4.5
