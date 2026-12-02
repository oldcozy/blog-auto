"""대표 이미지에 글 사진 말고 기기에서 새로 고른 사진 섞기(POST /api/posts/{id}/cover/with-photos)."""

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import cover, posts_api, worker
from app.config import get_settings
from app.main import app


def _jpeg(size=(64, 48), color="skyblue", orientation: int | None = None) -> bytes:
    buf = io.BytesIO()
    image = Image.new("RGB", size, color)
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation  # 촬영 방향
        exif[0x010F] = "TestCam"  # 제조사(촬영 정보가 지워지는지 보려고)
        image.save(buf, "JPEG", exif=exif.tobytes())
    else:
        image.save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    # 여기서 만든 글이 대기열에 남으면 뒤 테스트의 worker.process_one()이 이 글을 먼저 꺼낸다
    while worker.process_one():
        pass


@pytest.fixture
def post(client: TestClient) -> dict:
    response = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "앙호두"})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def seen(monkeypatch):
    """create_cover가 받은 사진을 (크기, 촬영 정보 유무, 픽셀 하나)로 기록한다(임시 파일은 응답 뒤 지워지므로)."""
    calls: list[list[dict]] = []
    real = posts_api.render_cover

    def spy(paths, *args, **kwargs):
        info = []
        for path in paths:
            with Image.open(path) as image:
                info.append({"path": Path(path), "size": image.size, "exif": dict(image.getexif()),
                             "pixel": image.convert("RGB").getpixel((image.width // 2, image.height // 2))})
        calls.append(info)
        return real(paths, *args, **kwargs)

    monkeypatch.setattr(posts_api, "render_cover", spy)
    return calls


def _make(client, post_id, slots, extras=(), **data):
    files = [("extra", (f"n{i}.jpg", body, "image/jpeg")) for i, body in enumerate(extras)]
    return client.post(f"/api/posts/{post_id}/cover/with-photos", data={"slots": slots, "title": "앙호두", **data},
                       files=files or None)


def _upload_root() -> Path:
    return Path(get_settings().upload_dir)


def test_mix_post_and_new_photos_in_order(client, post, seen):
    photo_id = post["photos"][0]["id"]
    response = _make(client, post["id"], f"e1,p{photo_id},e0", [_jpeg(color="red"), _jpeg(color="lime")],
                     style="frame", seed=1)
    assert response.status_code == 200, response.text
    assert response.json()["style"] == "frame"
    pixels = [entry["pixel"] for entry in seen[-1]]
    assert pixels[0][1] > 200 and pixels[0][0] < 60  # 1번 칸: 두 번째 새 사진(초록)
    assert pixels[1][2] > 200  # 2번 칸: 글 사진(하늘색)
    assert pixels[2][0] > 200 and pixels[2][1] < 60  # 3번 칸: 첫 새 사진(빨강)
    assert (_upload_root() / str(post["id"]) / "cover.jpg").is_file()


def test_new_photos_are_not_added_to_post(client, post, seen):
    before = sorted(p.name for p in (_upload_root() / str(post["id"])).iterdir())
    assert _make(client, post["id"], "e0", [_jpeg(color="red")]).status_code == 200
    after = client.get(f"/api/posts/{post['id']}").json()
    assert [photo["id"] for photo in after["photos"]] == [photo["id"] for photo in post["photos"]]
    names = sorted(p.name for p in (_upload_root() / str(post["id"])).iterdir())
    assert set(names) - set(before) <= {"cover.jpg"}
    # 임시 파일은 응답 뒤 남지 않는다
    assert not seen[-1][0]["path"].exists()


def test_new_photo_is_preprocessed(client, post, seen, monkeypatch):
    monkeypatch.setattr(posts_api.settings, "max_image_px", 300)
    # 가로 800×400으로 찍혔지만 촬영 방향이 '90도 돌림'인 사진 → 세로로 바로잡고 긴 변 300, 촬영 정보 없음
    assert _make(client, post["id"], "e0", [_jpeg((800, 400), orientation=6)]).status_code == 200
    entry = seen[-1][0]
    assert entry["size"] == (150, 300)
    assert entry["exif"] == {}


def test_face_blur_for_new_photo(client, post, seen, monkeypatch):
    calls = []

    def fake_blur(src, dest):
        calls.append(src)
        Image.new("RGB", (40, 40), "black").save(dest, "JPEG")
        return 1

    monkeypatch.setattr(posts_api, "make_blurred", fake_blur)
    response = _make(client, post["id"], "e0,e1", [_jpeg(color="red"), _jpeg(color="lime")], extra_blur=["1", "0"])
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert seen[-1][0]["pixel"] == (0, 0, 0) or max(seen[-1][0]["pixel"]) < 20  # 모자이크본을 씀
    assert seen[-1][1]["pixel"][1] > 200  # 두 번째는 원본


def test_post_photos_only_still_works(client, post, seen):
    photo_id = post["photos"][0]["id"]
    assert _make(client, post["id"], f"p{photo_id}").status_code == 200
    assert len(seen[-1]) == 1


@pytest.mark.parametrize("slots,extras,blur", [
    ("", 0, None),  # 사진 없음
    ("p1,p1", 0, None),  # 중복
    ("e0,e1,e2,e3,e4", 5, None),  # 5장
    ("e1", 1, None),  # 보낸 새 사진보다 큰 번호
    ("x0", 0, None),  # 모르는 종류
    ("e0", 1, ["1", "0"]),  # 얼굴 가리기 개수가 다름
])
def test_validation(client, post, slots, extras, blur):
    data = {"extra_blur": blur} if blur else {}
    response = _make(client, post["id"], slots, [_jpeg() for _ in range(extras)], **data)
    assert response.status_code == 422, response.text


def test_other_post_photo_is_rejected(client, post):
    other = client.post("/api/posts", files=[("photos", ("b.jpg", _jpeg(), "image/jpeg"))]).json()
    response = _make(client, post["id"], f"p{other['photos'][0]['id']}")
    assert response.status_code == 422


def test_not_an_image_and_too_big(client, post, monkeypatch):
    bad = client.post(f"/api/posts/{post['id']}/cover/with-photos", data={"slots": "e0", "title": "가"},
                      files=[("extra", ("x.jpg", b"not an image", "image/jpeg"))])
    assert bad.status_code == 400
    monkeypatch.setattr(posts_api, "MAX_PHOTO_BYTES", 10)
    big = _make(client, post["id"], "e0", [_jpeg()])
    assert big.status_code == 413


def test_unknown_style_is_422(client, post):
    assert _make(client, post["id"], "e0", [_jpeg()], style="neon").status_code == 422
    assert cover.STYLES  # 스타일 목록은 그대로
