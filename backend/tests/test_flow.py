import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import worker
from app.config import get_settings
from app.images import InvalidImage, process_image
from app.main import app


def _jpeg(size=(4000, 3000), *, orientation: int | None = None, gps: bool = False) -> bytes:
    img = Image.new("RGB", size, "skyblue")
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if gps:
        exif[0x8825] = {1: "N", 2: (37.0, 30.0, 0.0), 3: "E", 4: (127.0, 0.0, 0.0)}
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_process_image_strips_gps_resizes_and_rotates(tmp_path: Path):
    source = _jpeg((4000, 3000), orientation=6, gps=True)  # 6 = 시계 방향 90도 회전 필요
    assert Image.open(io.BytesIO(source)).getexif().get_ifd(0x8825), "테스트 원본에 GPS가 있어야 한다"

    dest = tmp_path / "out.jpg"
    width, height = process_image(source, dest, max_px=1600)

    assert (width, height) == (1200, 1600)  # 세로로 돌아가고 긴 변이 1600
    saved = Image.open(dest)
    assert saved.size == (1200, 1600)
    assert len(saved.getexif()) == 0  # GPS를 포함한 촬영 정보 없음


def test_process_image_rejects_non_image(tmp_path: Path):
    with pytest.raises(InvalidImage):
        process_image(b"not an image", tmp_path / "x.jpg", max_px=1600)


def test_upload_generate_edit_approve_publish(client: TestClient):
    files = [("photos", ("a.jpg", _jpeg((800, 600)), "image/jpeg")), ("photos", ("b.jpg", _jpeg((600, 800)), "image/jpeg"))]
    created = client.post("/api/posts", files=files, data={"place": "호수 공원", "impression": "조용해서 좋았다"})
    assert created.status_code == 201, created.text
    post = created.json()
    assert post["status"] == "queued"
    assert [p["position"] for p in post["photos"]] == [1, 2]
    post_id = post["id"]

    # 사진을 다시 받을 수 있다
    photo = client.get(post["photos"][0]["url"])
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"

    # 초안이 없을 때는 승인할 수 없다
    assert client.post(f"/api/posts/{post_id}/approve").status_code == 409

    assert worker.process_one() is True
    draft = client.get(f"/api/posts/{post_id}").json()
    assert draft["status"] == "draft"
    assert "호수 공원" in draft["title"]
    assert "[사진1]" in draft["body"] and "[사진2]" in draft["body"]
    assert draft["photos"][1]["caption"] == "사진 2"

    edited = client.patch(f"/api/posts/{post_id}", json={"title": "고친 제목", "tags": ["호수"]}).json()
    assert edited["title"] == "고친 제목" and edited["tags"] == ["호수"] and edited["body"] == draft["body"]

    assert client.post(f"/api/posts/{post_id}/approve").json()["status"] == "approved"
    assert client.post(f"/api/posts/{post_id}/published").json()["status"] == "published"

    upload_dir = Path(get_settings().upload_dir) / str(post_id)
    assert upload_dir.is_dir()
    assert client.delete(f"/api/posts/{post_id}").status_code == 204
    assert client.get(f"/api/posts/{post_id}").status_code == 404
    assert not upload_dir.exists()


def test_upload_rejects_non_image_and_leaves_nothing(client: TestClient):
    before = len(client.get("/api/posts").json())
    files = [("photos", ("a.jpg", _jpeg((800, 600)), "image/jpeg")), ("photos", ("b.txt", b"hello", "text/plain"))]
    response = client.post("/api/posts", files=files)
    assert response.status_code == 400
    assert len(client.get("/api/posts").json()) == before


def test_regenerate_requeues_with_updated_memo(client: TestClient):
    created = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg((800, 600)), "image/jpeg"))]).json()
    worker.process_one()
    again = client.post(f"/api/posts/{created['id']}/regenerate", json={"place": "바닷가"}).json()
    assert again["status"] == "queued" and again["place"] == "바닷가"
    worker.process_one()
    assert "바닷가" in client.get(f"/api/posts/{created['id']}").json()["title"]


def test_missing_photo_markers_are_appended():
    assert worker._with_all_photo_markers("본문 [사진1]", 3) == "본문 [사진1]\n\n[사진2]\n\n[사진3]"
    assert worker._with_all_photo_markers("본문 [사진1]", 1) == "본문 [사진1]"
