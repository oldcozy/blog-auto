"""아주 큰 그림은 풀기 전에 거절한다(#246). 휴대폰 고화소 사진은 막지 않는다."""

import io
import struct
import zlib

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageChops

from app import images
from app.main import app


def _image(fmt: str, size=(400, 300), mode="RGB", color="salmon", **save) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, fmt, **save)
    return buf.getvalue()


def _png_claiming(width: int, height: int) -> bytes:
    """머리에 적힌 크기만 큰 PNG(풀면 안 되므로 내용은 작다)."""
    data = bytearray(_image("PNG", (4, 4)))
    data[16:24] = struct.pack(">II", width, height)
    data[29:33] = struct.pack(">I", zlib.crc32(bytes(data[12:29])))
    return bytes(data)


def _jpeg_claiming(width: int, height: int, **save) -> bytes:
    data = bytearray(_image("JPEG", (16, 16), **save))
    start = max(data.find(b"\xff\xc0"), data.find(b"\xff\xc2"))
    data[start + 5:start + 9] = struct.pack(">HH", height, width)
    return bytes(data)


def test_too_large_is_rejected_before_decoding(tmp_path, monkeypatch):
    def no_load(self):
        raise AssertionError("풀기 전에 거절해야 한다")

    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", no_load)
    for size in ((12000, 9000), (30000, 20000)):  # 뒤의 것은 Pillow의 화소 수 제한도 넘는다
        with pytest.raises(images.ImageTooLarge) as error:
            images.process_image(_png_claiming(*size), tmp_path / "o.jpg", 1600)
        assert str(error.value) == (
            f"사진이 너무 커요(가로 {size[0]:,} × 세로 {size[1]:,}). 크기를 줄이거나 JPEG로 바꿔서 다시 올려 주세요"
        )


@pytest.mark.parametrize("size", [(12000, 9000), (16320, 12240)])
@pytest.mark.parametrize("max_px", [1600, 2560])
def test_high_resolution_phone_jpeg_passes_the_check(size, max_px):
    img = images._open(_jpeg_claiming(*size))
    ratio = max_px * 2 / max(img.size)
    img.draft("RGB", (round(img.width * ratio), round(img.height * ratio)))
    images._check_memory(img, size, 1)


def test_huge_progressive_jpeg_is_rejected(tmp_path):
    with pytest.raises(images.ImageTooLarge) as error:
        images.process_image(_jpeg_claiming(16320, 12240, progressive=True), tmp_path / "o.jpg", 2560)
    assert "크기를 줄여서 다시 올려 주세요" in str(error.value)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "HEIF"])
def test_ordinary_formats_still_work(tmp_path, fmt):
    assert images.process_image(_image(fmt), tmp_path / "o.jpg", 200) == (200, 150)


def test_large_heic_in_strips_looks_the_same(tmp_path, monkeypatch):
    source = Image.linear_gradient("L").resize((1300, 1100)).convert("RGB")
    buf = io.BytesIO()
    source.save(buf, "HEIF", quality=90)
    assert images.process_image(buf.getvalue(), tmp_path / "whole.jpg", 300) == (300, 254)
    monkeypatch.setattr(images, "HEIF_STRIP_OVER", 1000)
    monkeypatch.setattr(images, "HEIF_STRIP_ROWS", 16)  # 띠가 여러 개 생기게
    used = []
    real = images._load_heif_in_strips
    monkeypatch.setattr(images, "_load_heif_in_strips", lambda data, factor: used.append(factor) or real(data, factor))
    assert images.process_image(buf.getvalue(), tmp_path / "strips.jpg", 300) == (300, 254)
    assert used == [2]
    with Image.open(tmp_path / "whole.jpg") as whole, Image.open(tmp_path / "strips.jpg") as strips:
        assert max(high for _low, high in ImageChops.difference(whole, strips).getextrema()) <= 8


# ---------- 올리는 곳마다 같은 까닭을 400으로 ----------

MESSAGE = "사진이 너무 커요(가로 400 × 세로 300). 크기를 줄여서 다시 올려 주세요"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_post_cover_review_and_clip_uploads_explain(client, monkeypatch):
    files = [("photos", ("a.jpg", _image("JPEG"), "image/jpeg"))]
    post = client.post("/api/posts", files=files)
    assert post.status_code == 201, post.text
    post_id = post.json()["id"]
    clip = client.post("/api/clips", json={"post_id": post_id, "make_script": False})
    review = client.post("/api/reviews", data={"platform": "coupang", "product_name": "깔창", "rating": "5", "draft": "좋아요"})
    assert review.status_code == 201, review.text

    monkeypatch.setattr(images, "DECODE_BUDGET", 1000)
    responses = [
        client.post("/api/posts", files=files),
        client.post(f"/api/posts/{post_id}/cover/with-photos", data={"slots": "e0", "title": "가"},
                    files=[("extra", ("a.jpg", _image("JPEG"), "image/jpeg"))]),
        client.post(f"/api/reviews/{review.json()['id']}/photos", files=files),
    ]
    assert clip.status_code == 201, clip.text
    responses.append(client.post(f"/api/clips/{clip.json()['id']}/media", files={"file": ("a.jpg", _image("JPEG"))}))
    for response in responses:
        assert response.status_code == 400, response.text
        assert response.json()["detail"].endswith(MESSAGE)
    # 대기 상태를 남기면 다른 시험의 워커가 집는다
    client.delete(f"/api/reviews/{review.json()['id']}")
    client.delete(f"/api/clips/{clip.json()['id']}")
    client.delete(f"/api/posts/{post_id}")


def test_shortform_upload_explains(monkeypatch, tmp_path):
    from app.shortform import assets

    monkeypatch.setattr(images, "DECODE_BUDGET", 1000)
    with pytest.raises(assets.AssetError) as error:
        assets._save_image(io.BytesIO(_image("JPEG")), tmp_path, 1)
    assert (error.value.status, str(error.value)) == (400, MESSAGE)
    assert not list(tmp_path.iterdir())
