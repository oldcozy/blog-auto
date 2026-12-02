"""글 옵션(docs/tasks/post-options.md): 기타 추가 요청, 참고 글 여러 개 컨셉, 얼굴 모자이크(백엔드 부분)."""

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import collections_api, cover, images, models, posts_api
from app.config import get_settings
from app.main import app


def _jpeg(color="salmon", size=(400, 300)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def _noisy_jpeg(size=(400, 300)) -> bytes:
    """픽셀화가 눈에 띄도록 칸마다 색이 다른 사진."""
    img = Image.new("RGB", size)
    img.putdata([((x * 37) % 256, (y * 53) % 256, ((x ^ y) * 11) % 256) for y in range(size[1]) for x in range(size[0])])
    buf = io.BytesIO()
    img.save(buf, "PNG")  # 손실 없이 올려 전처리 후에도 무늬가 남게
    return buf.getvalue()


def _photos(count: int, data: bytes | None = None) -> list:
    return [("photos", (f"{i}.png", data or _jpeg(), "image/png")) for i in range(count)]


def _upload_root() -> Path:
    return Path(get_settings().upload_dir)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fake_faces(monkeypatch):
    """얼굴 찾기를 모킹한다(모델 파일, 실제 얼굴 사진 없이). boxes를 바꿔 결과를 정한다."""
    state = {"boxes": [(100, 80, 80, 80)], "calls": 0}

    def detect(img):
        state["calls"] += 1
        return list(state["boxes"])

    monkeypatch.setattr(images, "detect_faces", detect)
    return state


# ---- 1. 기타 추가 요청 ----


def test_extra_request_is_saved_patched_and_regenerated(client: TestClient):
    created = client.post("/api/posts", files=_photos(1), data={"place": "카페", "extra_request": "  짧게 써 주세요  "})
    assert created.status_code == 201, created.text
    post = created.json()
    assert post["extra_request"] == "짧게 써 주세요"

    regenerated = client.post(f"/api/posts/{post['id']}/regenerate", json={"extra_request": " 메뉴 위주로 "})
    # 대기 중에는 다시 쓰기가 안 된다(초안/실패에서만). 상태 검사가 먼저다
    assert regenerated.status_code == 409

    from app import worker

    while worker.process_one():
        pass
    regenerated = client.post(f"/api/posts/{post['id']}/regenerate", json={"extra_request": " 메뉴 위주로 "})
    assert regenerated.status_code == 200, regenerated.text
    assert regenerated.json()["extra_request"] == "메뉴 위주로"

    while worker.process_one():
        pass
    patched = client.patch(f"/api/posts/{post['id']}", json={"extra_request": "사진 많이"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["extra_request"] == "사진 많이"
    assert client.get(f"/api/posts/{post['id']}").json()["extra_request"] == "사진 많이"


def test_extra_request_defaults_to_empty_and_has_limit(client: TestClient):
    created = client.post("/api/posts", files=_photos(1))
    assert created.json()["extra_request"] == ""
    too_long = client.post("/api/posts", files=_photos(1), data={"extra_request": "가" * 1001})
    assert too_long.status_code == 422


# ---- 2. 참고 글 여러 개 ----


@pytest.mark.parametrize("value", ["naver", "plain", "review", "ref:auto", "ref:3", "ref:3,7", "ref:1,2,3,4,5"])
def test_valid_decor_styles(value: str):
    assert models.is_valid_decor_style(value)


@pytest.mark.parametrize(
    "value", ["", "ref:", "ref:3,", "ref:3,3", "ref:1,2,3,4,5,6", "ref:auto,3", "ref: 3", "ref:1234567890", "other"]
)
def test_invalid_decor_styles(value: str):
    assert not models.is_valid_decor_style(value)


def test_reference_ids():
    assert models.reference_ids("ref:3") == [3]
    assert models.reference_ids("ref:3,7,9") == [3, 7, 9]
    assert models.reference_ids("ref:auto") is None
    assert models.reference_ids("naver") is None


def test_multi_reference_decor_style_in_upload_and_regenerate(client: TestClient):
    long_value = "ref:" + ",".join(str(123456789 - i) for i in range(5))  # 53자(예전 길이 20을 넘는다)
    created = client.post("/api/posts", files=_photos(1), data={"decor_style": long_value})
    assert created.status_code == 201, created.text
    assert created.json()["decor_style"] == long_value

    duplicate = client.post("/api/posts", files=_photos(1), data={"decor_style": "ref:3,3"})
    assert duplicate.status_code == 422
    assert "중복" in duplicate.json()["detail"]

    from app import worker

    while worker.process_one():
        pass
    post_id = created.json()["id"]
    ok = client.post(f"/api/posts/{post_id}/regenerate", json={"decor_style": "ref:2,5"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["decor_style"] == "ref:2,5"
    while worker.process_one():
        pass
    bad = client.post(f"/api/posts/{post_id}/regenerate", json={"decor_style": "ref:2,2"})
    assert bad.status_code == 422
    assert "중복" in str(bad.json()["detail"])


# ---- 3. 얼굴 모자이크 ----


def test_pixelate_only_changes_face_box():
    img = Image.open(io.BytesIO(_noisy_jpeg((300, 200)))).convert("RGB")
    out = images.pixelate_faces(img, [(100, 60, 60, 60)])
    assert out.size == img.size
    # 얼굴 상자 가운데는 바뀌고, 블록 하나(최소 6px) 안은 같은 색이다
    assert out.getpixel((130, 90)) != img.getpixel((130, 90)) or out.getpixel((131, 90)) != img.getpixel((131, 90))
    block = [out.getpixel((x, y)) for x in range(96, 102) for y in range(48, 54)]
    assert len(set(block)) <= 4
    # 상자 밖(넓힌 여백 바깥)은 원본 그대로
    for point in [(0, 0), (299, 199), (20, 100), (250, 100), (130, 5), (130, 195)]:
        assert out.getpixel(point) == img.getpixel(point)


def test_detect_faces_falls_back_to_haar_without_model(monkeypatch):
    """모델 파일이 없으면 Haar cascade로 찾는다. 얼굴 없는 단색 사진에서는 빈 목록."""
    pytest.importorskip("cv2")
    monkeypatch.setattr(get_settings(), "face_model_path", "/nonexistent/yunet.onnx")
    img = Image.new("RGB", (2400, 1800), "skyblue")  # 큰 사진은 줄여서 찾는다
    assert images.detect_faces(img) == []


def test_detect_faces_with_yunet_model_if_present():
    pytest.importorskip("cv2")
    if not Path(get_settings().face_model_path).is_file():
        pytest.skip("YuNet 모델 파일이 없는 환경(이미지를 새로 빌드하면 들어간다)")
    assert images.detect_faces(Image.new("RGB", (640, 480), "white")) == []


def test_upload_with_blur_faces(client: TestClient, fake_faces):
    created = client.post(
        "/api/posts", files=_photos(2, _noisy_jpeg()), data={"blur_faces": ["1", "0"]}
    )
    assert created.status_code == 201, created.text
    post = created.json()
    first, second = post["photos"]
    assert (first["blur_faces"], first["faces_found"]) == (True, 1)
    assert (second["blur_faces"], second["faces_found"]) == (False, None)
    assert first["url"] == f"/api/photos/{first['id']}?v=blur"
    assert second["url"] == f"/api/photos/{second['id']}"

    original = (_upload_root() / f"{post['id']}/1.jpg").read_bytes()
    blurred = _upload_root() / f"{post['id']}/1.blur.jpg"
    assert blurred.is_file()
    served = client.get(first["url"])
    assert served.status_code == 200
    assert served.content == blurred.read_bytes() != original
    assert client.get(second["url"]).content == (_upload_root() / f"{post['id']}/2.jpg").read_bytes()
    assert not (_upload_root() / f"{post['id']}/2.blur.jpg").exists()


def test_blur_faces_count_and_values_are_checked(client: TestClient):
    mismatch = client.post("/api/posts", files=_photos(2), data={"blur_faces": ["1"]})
    assert mismatch.status_code == 422
    assert "모자이크" in mismatch.json()["detail"]
    bad = client.post("/api/posts", files=_photos(1), data={"blur_faces": ["yes"]})
    assert bad.status_code == 422


def test_patch_photo_toggles_blur(client: TestClient, fake_faces):
    post = client.post("/api/posts", files=_photos(1, _noisy_jpeg())).json()
    photo = post["photos"][0]
    original = client.get(photo["url"]).content
    updated_at = post["updated_at"]

    fake_faces["boxes"] = []  # 얼굴을 못 찾으면 모자이크 파일은 원본과 같다
    on = client.patch(f"/api/posts/{post['id']}/photos/{photo['id']}", json={"blur_faces": True})
    assert on.status_code == 200, on.text
    assert on.json()["blur_faces"] is True
    assert on.json()["faces_found"] == 0
    assert on.json()["url"].endswith("?v=blur")
    assert client.get(on.json()["url"]).content == original

    off = client.patch(f"/api/posts/{post['id']}/photos/{photo['id']}", json={"blur_faces": False})
    assert off.json()["blur_faces"] is False
    assert off.json()["faces_found"] == 0  # 마지막으로 만든 결과는 남는다
    assert off.json()["url"] == f"/api/photos/{photo['id']}"

    calls = fake_faces["calls"]
    again = client.patch(f"/api/posts/{post['id']}/photos/{photo['id']}", json={"blur_faces": True})
    assert again.status_code == 200
    assert fake_faces["calls"] == calls  # 이미 있으면 재사용

    # 글 화면에도 반영된다
    shown = client.get(f"/api/posts/{post['id']}").json()["photos"][0]
    assert (shown["blur_faces"], shown["faces_found"]) == (True, 0)
    # 사진만 바뀌고 글의 updated_at은 그대로(이후 저장·다시 쓰기가 409로 막히지 않게)
    assert client.get(f"/api/posts/{post['id']}").json()["updated_at"] == updated_at


def test_patch_photo_of_other_post_is_404(client: TestClient):
    a = client.post("/api/posts", files=_photos(1)).json()
    b = client.post("/api/posts", files=_photos(1)).json()
    response = client.patch(f"/api/posts/{a['id']}/photos/{b['photos'][0]['id']}", json={"blur_faces": True})
    assert response.status_code == 404
    assert client.patch(f"/api/posts/{a['id']}/photos/999999", json={"blur_faces": True}).status_code == 404


def test_display_path_makes_missing_blur_file(client: TestClient, fake_faces):
    """모자이크가 켜졌는데 파일이 없으면(지워짐 등) 원본을 내보내지 않고 그때 만든다."""
    post = client.post("/api/posts", files=_photos(1, _noisy_jpeg()), data={"blur_faces": ["1"]}).json()
    photo = post["photos"][0]
    blurred = _upload_root() / f"{post['id']}/1.blur.jpg"
    blurred.unlink()
    served = client.get(photo["url"])
    assert served.status_code == 200
    assert blurred.is_file()
    assert served.content == blurred.read_bytes()


def test_cover_and_cards_use_blurred_photo(client: TestClient, fake_faces, monkeypatch):
    post = client.post("/api/posts", files=_photos(2, _noisy_jpeg()), data={"blur_faces": ["1", "0"]}).json()
    seen: list[Path] = []

    def fake_cover(paths, *args, **kwargs):
        seen.extend(paths)
        return cover.CoverResult(_jpeg(), "basic", None, "band", None)

    monkeypatch.setattr(posts_api, "render_cover", fake_cover)
    response = client.post(f"/api/posts/{post['id']}/cover", json={"title": "가게", "style": "random"})
    assert response.status_code == 200, response.text
    assert [p.name for p in seen] == ["1.blur.jpg", "2.jpg"]

    from app.db import SessionLocal

    with SessionLocal() as session:
        photos = session.get(models.Post, post["id"]).photos
        assert collections_api._card_photo(photos[0]).name == "1.blur.jpg"
        assert collections_api._card_photo(photos[1]).name == "2.jpg"
