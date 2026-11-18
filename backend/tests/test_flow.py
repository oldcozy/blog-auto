import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import worker
from app.ai.base import Memo, build_prompt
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


def _gradient_jpeg(size, *, orientation: int | None = None, gps: bool = False) -> bytes:
    """색이 고르게 변하는 큰 JPEG(줄여서 풀었을 때와 다 풀었을 때 결과를 비교하려고)."""
    small = Image.linear_gradient("L").resize((size[0] // 8, size[1] // 8))
    img = Image.merge("RGB", (small, small.transpose(Image.Transpose.FLIP_LEFT_RIGHT), small.rotate(180))).resize(size)
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if gps:
        exif[0x8825] = {1: "N", 2: (37.0, 30.0, 0.0), 3: "E", 4: (127.0, 0.0, 0.0)}
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, exif=exif)
    return buf.getvalue()


def test_process_image_decodes_large_jpeg_reduced(tmp_path: Path, monkeypatch):
    """BACKLOG B5: 큰 JPEG는 원래 크기로 다 풀지 않고 줄여서 푼다(48MP 장당 메모리 +391MB → 줄임).
    회전 보정·촬영 정보 제거·결과 크기는 그대로다."""
    from app import images

    source = _gradient_jpeg((8000, 6000), orientation=6, gps=True)
    decoded: list[tuple[int, int]] = []
    original_transpose = images.ImageOps.exif_transpose

    def spy(img, *args, **kwargs):
        decoded.append(img.size)
        return original_transpose(img, *args, **kwargs)

    monkeypatch.setattr(images.ImageOps, "exif_transpose", spy)
    dest = tmp_path / "out.jpg"
    assert process_image(source, dest, max_px=1600) == (1200, 1600)
    # 풀린 크기가 원본(8000×6000)보다 작고, 줄일 크기(1600)의 두 배보다는 크다(화질 유지)
    assert decoded and decoded[0][0] < 8000 and min(decoded[0]) >= 1600 * 2 * 3 // 4
    saved = Image.open(dest)
    assert saved.size == (1200, 1600) and len(saved.getexif()) == 0

    # 다 풀어서 만든 결과와 거의 같다
    monkeypatch.setattr(images.Image.Image, "draft", lambda self, mode, size: None)
    full = tmp_path / "full.jpg"
    process_image(source, full, max_px=1600)
    a = Image.open(dest).convert("L")
    b = Image.open(full).convert("L")
    diff = sum(abs(x - y) for x, y in zip(a.getdata(), b.getdata())) / (a.width * a.height)
    assert diff < 2, diff


def test_process_image_small_and_png_unchanged(tmp_path: Path):
    """작은 JPEG·PNG는 줄여서 풀기와 상관없이 예전과 같다."""
    small = tmp_path / "small.jpg"
    assert process_image(_jpeg((800, 600), orientation=6), small, max_px=1600) == (600, 800)
    png = io.BytesIO()
    Image.new("RGBA", (3000, 2000), (255, 0, 0, 0)).save(png, "PNG")
    out = tmp_path / "png.jpg"
    assert process_image(png.getvalue(), out, max_px=1600) == (1600, 1067)
    assert Image.open(out).getpixel((10, 10)) == (255, 255, 255)  # 투명은 흰 바탕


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

    # 참고 블로그 컨셉이 아니면 참고 글 제목은 비어 있다
    assert client.get(f"/api/posts/{post_id}").json()["reference_title"] == ""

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


def test_style_samples_are_stored_and_used_in_draft(client: TestClient):
    assert client.post("/api/style-samples", json={"body": "너무 짧음"}).status_code == 400

    sample = client.post("/api/style-samples", json={"title": "지난 글", "body": "주말에 다녀왔는데요, 진짜 좋았음. " * 10})
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["id"]
    assert [s["id"] for s in client.get("/api/style-samples").json()] == [sample_id]

    created = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg((800, 600)), "image/jpeg"))]).json()
    worker.process_one()
    assert "문체 샘플 1편" in client.get(f"/api/posts/{created['id']}").json()["body"]

    assert client.delete(f"/api/style-samples/{sample_id}").status_code == 204
    assert client.get("/api/style-samples").json() == []
    assert client.delete(f"/api/style-samples/{sample_id}").status_code == 404


def test_style_sample_count_is_limited(client: TestClient):
    ids = []
    for _ in range(5):
        ids.append(client.post("/api/style-samples", json={"body": "가" * 100}).json()["id"])
    assert client.post("/api/style-samples", json={"body": "가" * 100}).status_code == 400
    for sample_id in ids:
        client.delete(f"/api/style-samples/{sample_id}")


def test_prompt_uses_samples_for_tone_only_when_present():
    memo = Memo("호수 공원", "", "", "")
    plain = build_prompt(memo, 1)
    assert "[문체 샘플]" not in plain and "편안한 존댓말" in plain

    styled = build_prompt(memo, 1, ["내 말투 글", "   ", "긴 글" * 2000])
    assert "<샘플1>\n내 말투 글\n</샘플1>" in styled
    assert "<샘플3>" not in styled  # 빈 샘플은 뺀다
    assert "편안한 존댓말" not in styled  # 기본 말투 규칙 대신 샘플을 따른다
    assert len(styled) < len(plain) + 2500  # 긴 샘플은 잘라서 넣는다


def test_missing_photo_markers_are_appended():
    assert worker._with_all_photo_markers("본문 [사진1]", 3) == "본문 [사진1]\n\n[사진2]\n\n[사진3]"
    assert worker._with_all_photo_markers("본문 [사진1]", 1) == "본문 [사진1]"
