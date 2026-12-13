"""뮤즈 2단계(docs/tasks/muse-feed.md "2단계"): POST /api/muse/results로 영상 받기와 결과 보기, 상태 주소.

계정 두 개(alice, bob)로 로그인한 상태에서 시험한다. 시험 영상은 ffmpeg로 짧게 만든다(ffmpeg·ffprobe가 없으면 그 시험만 건너뜀).
"""

import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models, muse, muse_results
from app.config import get_settings
from app.db import SessionLocal
from app.logging_config import JsonFormatter, redact
from app.main import app
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)
from tests.test_muse_feed import bearer, feed, make_post, make_token, media_path, muse_env, send  # noqa: F401

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg·ffprobe가 없는 환경")
FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"not really a video" * 20


def _ffmpeg(out: Path, *args: str) -> bytes:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args, str(out)],
                   check=True, timeout=120)
    return out.read_bytes()


@pytest.fixture(scope="module")
def videos(tmp_path_factory) -> dict[str, bytes]:
    if not HAS_FFMPEG:
        return {}
    folder = tmp_path_factory.mktemp("muse-videos")
    color = ["-f", "lavfi", "-i", "color=c=plum:size=64x96:rate=10"]
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    return {
        "good": _ffmpeg(folder / "good.mp4", *color, *tone, "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest"),
        "silent": _ffmpeg(folder / "silent.mp4", *color, "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        "mpeg4": _ffmpeg(folder / "mpeg4.mp4", *color, "-t", "1", "-c:v", "mpeg4"),
        "mp3": _ffmpeg(folder / "mp3.mp4", *color, *tone, "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                       "-c:a", "libmp3lame", "-shortest"),
        "mkv": _ffmpeg(folder / "h264.mkv", *color, "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                       "-f", "matroska"),
        "long": _ffmpeg(folder / "long.mp4", "-f", "lavfi", "-i", "color=c=plum:size=16x16:rate=1", "-t", "121",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p"),
    }


@pytest.fixture
def env(muse_env):  # noqa: F811
    yield muse_env
    with SessionLocal() as session:
        session.execute(delete(models.MuseResult))
        session.execute(delete(models.MuseStatus))
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / muse_results.MUSE_DIR, ignore_errors=True)


def taken_request(client) -> tuple[str, dict, dict]:
    """열쇠를 만들고 글을 보내 피드로 가져가게 한다 → (열쇠, 글, 요청)."""
    token = make_token(client)
    post = make_post(client)
    request = send(client, post["id"])
    assert feed(token).status_code == 200
    return token, post, request


def upload(token: str | None, request_id, files: dict[str, bytes] | None = None, headers=None, **kwargs):
    data = {} if request_id is None else {"request_id": str(request_id)}
    parts = [(name, (f"SECRETNAME-{name}.mp4", content, "video/mp4")) for name, content in (files or {}).items()]
    with TestClient(app) as anonymous:
        return anonymous.post("/api/muse/results", data=data, files=parts or None,
                              headers={**(bearer(token) if token else {}), **(headers or {})}, **kwargs)


def multipart(request_id: int, payload: bytes, boundary: str = "museboundary") -> tuple[bytes, bytes, str]:
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"request_id\"\r\n\r\n{request_id}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"with_subs\"; filename=\"a.mp4\"\r\n"
            "Content-Type: video/mp4\r\n\r\n").encode()
    return head, payload + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def result_rows(request_id: int) -> list[models.MuseResult]:
    with SessionLocal() as session:
        return list(session.scalars(select(models.MuseResult).where(models.MuseResult.request_id == request_id)
                                    .order_by(models.MuseResult.variant)))


def status_of(request_id: int) -> str:
    with SessionLocal() as session:
        return session.get(models.MuseRequest, request_id).status


def incoming_files() -> list[Path]:
    folder = Path(get_settings().upload_dir) / muse_results.MUSE_DIR / muse_results.INCOMING_DIR
    return list(folder.glob("*")) if folder.is_dir() else []


# ---------------------------------------------------------------- 인증·경로

def test_results_path_is_public_exactly(env):
    assert muse.is_public_path("/api/muse/results")
    for path in ("/api/muse/results/", "/api/muse/resultsx", "/api/muse/results/1/file", "/api/muse/result"):
        assert not muse.is_public_path(path), path
    with TestClient(app) as anonymous:
        for path in ("/api/muse/results/1/file", "/api/muse/requests", "/api/muse/resultsx"):
            assert anonymous.get(path).status_code == 401, path
        assert anonymous.post("/api/muse/resultsx").status_code == 401


def test_401_without_key_wrong_key_or_disabled_key(env):
    a, _, _ = env
    token, _, request = taken_request(a)
    for headers in ({}, bearer("w" * 43), {"Authorization": f"Basic {token}"}, {"Authorization": token}):
        response = upload(None, request["id"], {"with_subs": FAKE_MP4}, headers=headers)
        assert response.status_code == 401, headers
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json() == {"detail": "Unauthorized"}
    assert a.delete("/api/muse/token").status_code == 200
    response = upload(token, request["id"], {"with_subs": FAKE_MP4})
    assert response.status_code == 401 and response.json() == {"detail": "Unauthorized"}
    assert result_rows(request["id"]) == [] and incoming_files() == []


def test_404_for_others_waiting_cancelled_or_missing(env):
    a, b, _ = env
    token, post, request = taken_request(a)
    bob_token = make_token(b)
    bob_post = make_post(b)
    bob_request = send(b, bob_post["id"])
    assert feed(bob_token).status_code == 200  # bob 요청도 taken
    waiting_post = make_post(a)
    waiting = send(a, waiting_post["id"])  # 아직 안 가져감
    cancelled_post = make_post(a)
    cancelled = send(a, cancelled_post["id"])
    assert feed(token).status_code == 200
    assert a.post(f"/api/muse/requests/{cancelled['id']}/cancel").status_code == 200
    a.post(f"/api/muse/requests/{waiting['id']}/resend")  # taken → waiting
    assert status_of(waiting["id"]) == models.MUSE_WAITING
    bodies = set()
    for request_id in (bob_request["id"], waiting["id"], cancelled["id"], 999999):
        response = upload(token, request_id, {"with_subs": FAKE_MP4})
        assert response.status_code == 404, request_id
        bodies.add(response.text)
    assert bodies == {json.dumps({"detail": "Not Found"}, separators=(",", ":"))}
    assert incoming_files() == []
    assert status_of(bob_request["id"]) == models.MUSE_TAKEN


def test_400_without_files_or_request_id(env):
    a, _, _ = env
    token, _, request = taken_request(a)
    assert upload(token, request["id"]).status_code == 400  # 파일 없음(multipart가 아님)
    response = upload(token, request["id"], {"other": FAKE_MP4})  # 모르는 칸만
    assert response.status_code == 400 and "하나 이상" in response.json()["detail"]
    assert upload(token, request["id"], {"with_subs": b""}).status_code == 400  # 빈 파일은 안 보낸 것
    assert upload(token, None, {"with_subs": FAKE_MP4}).status_code == 400
    assert incoming_files() == [] and status_of(request["id"]) == models.MUSE_TAKEN


def test_bad_request_id_is_404_not_500(env):
    a, _, _ = env
    token, _, request = taken_request(a)
    for raw in ("abc", "-1", "1.5", "１２", "2147483648", "99999999999", "12345678901", "0x10"):
        response = upload(token, raw, {"with_subs": FAKE_MP4})
        assert response.status_code == 404, raw
        assert response.json() == {"detail": "Not Found"}
    assert incoming_files() == [] and status_of(request["id"]) == models.MUSE_TAKEN


# ---------------------------------------------------------------- 크기

def test_413_when_content_length_too_big_before_reading(env, monkeypatch):
    a, _, _ = env
    token, _, request = taken_request(a)
    read = []

    def body():
        read.append(1)
        yield b"x" * 10

    with TestClient(app) as anonymous:
        response = anonymous.post("/api/muse/results", content=body(), headers={
            **bearer(token), "Content-Type": "multipart/form-data; boundary=x",
            "Content-Length": str(muse_results.MAX_BYTES + 1)})
    assert response.status_code == 413
    assert response.json() == {"detail": "파일을 하나씩 올려 주세요(요청 한 번에 95MB까지)"}
    assert muse_results.MAX_BYTES == 95 * 1024 * 1024
    assert incoming_files() == []


def test_413_when_streamed_body_without_length_too_big(env, monkeypatch):
    a, _, _ = env
    token, _, request = taken_request(a)
    monkeypatch.setattr(muse_results, "MAX_BYTES", 300_000)
    head, tail, content_type = multipart(request["id"], b"")
    sent = []

    def body():  # 길이 없이(chunked) 흘려 보낸다
        yield head
        for _ in range(100):
            sent.append(1)
            yield b"\0" * 10_000
        yield tail

    with TestClient(app) as anonymous:
        response = anonymous.post("/api/muse/results", content=body(),
                                  headers={**bearer(token), "Content-Type": content_type})
    assert response.status_code == 413
    assert response.json()["detail"] == muse_results.TOO_LARGE
    assert incoming_files() == []  # 받던 임시 파일은 지웠다
    assert result_rows(request["id"]) == [] and status_of(request["id"]) == models.MUSE_TAKEN


def test_413_when_content_length_lies(env, monkeypatch):
    a, _, _ = env
    token, _, request = taken_request(a)
    monkeypatch.setattr(muse_results, "MAX_BYTES", 300_000)
    head, tail, content_type = multipart(request["id"], b"\0" * 400_000)
    with TestClient(app) as anonymous:
        response = anonymous.post("/api/muse/results", content=head + tail,
                                  headers={**bearer(token), "Content-Type": content_type, "Content-Length": "100"})
    # 거짓 길이는 서버(또는 HTTP 층)에서 거절된다. 어느 쪽이든 받은 파일은 남지 않는다
    assert response.status_code in (400, 413)
    assert incoming_files() == [] and result_rows(request["id"]) == []


def test_507_when_disk_nearly_full(env, monkeypatch):
    a, _, _ = env
    token, _, request = taken_request(a)
    monkeypatch.setattr(muse_results, "MIN_FREE_BYTES", 10 ** 18)
    response = upload(token, request["id"], {"with_subs": FAKE_MP4})
    assert response.status_code == 507


# ---------------------------------------------------------------- 영상 검사

@needs_ffmpeg
def test_422_for_bad_videos(env, videos):
    a, _, _ = env
    token, _, request = taken_request(a)
    cases = {"fake": FAKE_MP4, "mkv": videos["mkv"], "mpeg4": videos["mpeg4"], "mp3": videos["mp3"],
             "long": videos["long"]}
    expected = {"fake": "", "mkv": "", "mpeg4": "h264", "mp3": "aac", "long": "120초"}
    for name, content in cases.items():
        response = upload(token, request["id"], {"no_subs": content})
        assert response.status_code == 422, name
        detail = response.json()["detail"]
        assert detail.startswith("no_subs:") and expected[name] in detail, (name, detail)
    # 한쪽만 틀려도 둘 다 받지 않는다(어느 칸이 왜인지 알려 줌)
    response = upload(token, request["id"], {"with_subs": videos["good"], "no_subs": videos["mpeg4"]})
    assert response.status_code == 422 and "no_subs" in response.json()["detail"]
    assert "with_subs" not in response.json()["detail"]
    assert result_rows(request["id"]) == [] and incoming_files() == []
    assert status_of(request["id"]) == models.MUSE_TAKEN
    folder = Path(get_settings().upload_dir) / muse_results.request_dir(request["id"])
    assert not folder.exists() or list(folder.iterdir()) == []


@needs_ffmpeg
def test_success_marks_done_and_replace_swaps_file(env, videos):
    a, b, _ = env
    token, post, request = taken_request(a)
    response = upload(token, request["id"], {"with_subs": videos["good"], "no_subs": videos["silent"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["request_id"] == request["id"]
    assert [item["variant"] for item in body["files"]] == ["with_subs", "no_subs"]
    assert body["id"] == body["files"][0]["id"]
    assert body["files"][0]["size_bytes"] == len(videos["good"]) and 0.5 < body["files"][0]["seconds"] <= 2
    assert status_of(request["id"]) == models.MUSE_DONE
    rows = {row.variant: row for row in result_rows(request["id"])}
    root = Path(get_settings().upload_dir)
    first = rows["with_subs"]
    assert first.filename.startswith(f"muse/{request['id']}/with_subs-") and first.filename.endswith(".mp4")
    assert "SECRETNAME" not in first.filename and (first.width, first.height) == (64, 96)
    assert (root / first.filename).read_bytes() == videos["good"]

    # 같은 칸을 다시 올리면(done 상태도 받는다) 행은 그대로, 파일은 바뀌고 옛 파일은 지워진다
    again = upload(token, request["id"], {"with_subs": videos["silent"]})
    assert again.status_code == 200, again.text
    assert [item["variant"] for item in again.json()["files"]] == ["with_subs"]
    rows2 = {row.variant: row for row in result_rows(request["id"])}
    assert rows2["with_subs"].id == first.id and rows2["with_subs"].filename != first.filename
    assert not (root / first.filename).exists()
    assert (root / rows2["with_subs"].filename).read_bytes() == videos["silent"]
    assert rows2["no_subs"].filename == rows["no_subs"].filename  # 안 보낸 칸은 그대로
    assert incoming_files() == []

    # 요청 보기에 결과 칸이 붙는다
    listed = a.get("/api/muse/requests").json()["requests"]
    mine = next(item for item in listed if item["id"] == request["id"])
    assert mine["status"] == "done" and mine["post_title"] == post["title"]
    assert {r["variant"] for r in mine["results"]} == {"with_subs", "no_subs"}
    assert set(mine["results"][0]) == {"id", "variant", "seconds", "size_bytes", "width", "height", "updated_at"}
    assert a.get(f"/api/posts/{post['id']}/muse").json()["request"]["results"]
    assert b.get("/api/muse/requests").json()["requests"] == []

    # 완료한 요청은 다시 보내기(→ waiting)할 수 있고, 그동안은 결과를 받지 않는다
    assert a.post(f"/api/muse/requests/{request['id']}/resend").json()["request"]["status"] == "waiting"
    assert upload(token, request["id"], {"with_subs": videos["good"]}).status_code == 404
    assert len(result_rows(request["id"])) == 2


@needs_ffmpeg
def test_replace_upload_bumps_request_and_result_time(env, videos):
    """점검 1번(12-14): 결과를 다시 받아(교체) 저장하면 요청 updated_at과 결과 행 시각이 새로 된다(처음 받은 시각에 머물지 않음)."""
    a, _, _ = env
    token, post, request = taken_request(a)
    assert upload(token, request["id"], {"with_subs": videos["good"]}).status_code == 200
    first = a.get(f"/api/posts/{post['id']}/muse").json()["request"]
    assert first["status"] == "done"
    again = upload(token, request["id"], {"with_subs": videos["silent"]})
    assert again.status_code == 200, again.text
    second = a.get(f"/api/posts/{post['id']}/muse").json()["request"]
    assert second["status"] == "done"
    assert second["updated_at"] > first["updated_at"]
    assert second["results"][0]["id"] == first["results"][0]["id"]
    assert second["results"][0]["updated_at"] > first["results"][0]["updated_at"]


@needs_ffmpeg
def test_single_variant_upload_ok(env, videos):
    a, _, _ = env
    token, _, request = taken_request(a)
    response = upload(token, request["id"], {"no_subs": videos["silent"]})
    assert response.status_code == 200, response.text
    assert [row.variant for row in result_rows(request["id"])] == ["no_subs"]


@needs_ffmpeg
def test_result_file_get_rules(env, videos):
    a, b, _ = env
    token, _, request = taken_request(a)
    result_id = upload(token, request["id"], {"with_subs": videos["good"]}).json()["id"]
    path = f"/api/muse/results/{result_id}/file"
    full = a.get(path)
    assert full.status_code == 200 and full.headers["content-type"] == "video/mp4"
    assert full.content == videos["good"] and "content-disposition" not in full.headers
    part = a.get(path, headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and part.content == videos["good"][:10]
    download = a.get(path + "?download=1")
    assert download.status_code == 200 and download.headers["content-disposition"].startswith("attachment")
    assert b.get(path).status_code == 404
    assert a.get("/api/muse/results/999999/file").status_code == 404
    with TestClient(app) as anonymous:
        assert anonymous.get(path).status_code == 401
        assert anonymous.get(path, headers=bearer(token)).status_code == 401  # 열쇠로는 못 본다


@needs_ffmpeg
def test_deleting_post_deletes_results_and_files(env, videos):
    a, _, _ = env
    token, post, request = taken_request(a)
    assert upload(token, request["id"], {"with_subs": videos["good"]}).status_code == 200
    folder = Path(get_settings().upload_dir) / muse_results.request_dir(request["id"])
    assert any(folder.iterdir())
    assert a.delete(f"/api/posts/{post['id']}").status_code in (200, 204)
    assert not folder.exists()
    assert result_rows(request["id"]) == []


def test_remove_request_files_stays_inside_upload_dir(env, tmp_path):
    outside = tmp_path / "keep.txt"
    outside.write_text("x")
    muse_results.remove_request_files([-1, 0])  # 이상한 id도 muse/ 아래만 본다
    assert outside.exists()


# ---------------------------------------------------------------- 한도

def test_rate_limit_11th_is_429_and_feed_media_untouched(env):
    a, _, _ = env
    token, _, request = taken_request(a)  # 피드 1번
    for _ in range(muse_results.RESULT_RATE_LIMIT):
        assert upload(token, request["id"]).status_code == 400  # 한도는 본문 검사 전에 센다
    limited = upload(token, request["id"], {"with_subs": FAKE_MP4})
    assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
    assert muse_results.RESULT_RATE_LIMIT == 10
    # 피드·미디어 칸은 따로: 피드는 남은 29번, 미디어도 그대로
    post = make_post(a)
    send(a, post["id"])
    response = feed(token)
    assert response.status_code == 200
    with TestClient(app) as anonymous:
        assert anonymous.get(media_path(response.json()["items"][0]["media"][0]["url"]),
                             headers=bearer(token)).status_code == 200
    for _ in range(muse.RATE_LIMIT - 2):
        assert feed(token).status_code == 200
    assert feed(token).status_code == 429


# ---------------------------------------------------------------- 로그

def test_redact_results_paths():
    assert redact("POST /api/muse/results HTTP/1.1") == "POST /api/muse/results HTTP/1.1"
    assert redact("GET /api/muse/results/12/file?download=1 HTTP/1.1") == "GET /api/muse/results/*** HTTP/1.1"
    assert redact("POST /api/muse/results?x=1 HTTP/1.1") == "POST /api/muse/results?*** HTTP/1.1"


@needs_ffmpeg
def test_logs_have_no_token_or_filename(env, videos):
    a, _, _ = env
    token, _, request = taken_request(a)
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    keep = Keep()
    keep.setLevel(logging.DEBUG)
    loggers = [logging.getLogger(name) for name in ("", "app", "uvicorn", "uvicorn.access", "uvicorn.error",
                                                     "httpx", "fastapi")]
    for logger in loggers:
        logger.addHandler(keep)
    try:
        assert upload(token, request["id"], {"with_subs": videos["good"]}).status_code == 200
        assert upload(None, request["id"], {"with_subs": FAKE_MP4}, headers=bearer("z" * 43)).status_code == 401
    finally:
        for logger in loggers:
            logger.removeHandler(keep)
    mine = [r for r in records if getattr(r, "stage", None) == "muse_result"]
    assert len(mine) == 1
    assert mine[0].getMessage() == f"muse result request={request['id']} variant=with_subs bytes={len(videos['good'])}"
    stored = result_rows(request["id"])[0].filename
    formatted = "\n".join(JsonFormatter().format(r) for r in records)
    for secret in (token, "z" * 43, "SECRETNAME", "Bearer", stored.rsplit("/", 1)[1]):
        assert secret not in formatted, secret


# ---------------------------------------------------------------- 상태 주소(열쇠 없음)

def make_status(client) -> str:
    response = client.post("/api/muse/status-id")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status_path"] == "/api/muse/status/" + body["status_id"] and body["exists"] is True
    return body["status_id"]


def get_status(status_id: str, ip: str | None = None):
    with TestClient(app) as anonymous:
        return anonymous.get(f"/api/muse/status/{status_id}", headers={"CF-Connecting-IP": ip} if ip else {})


def test_status_path_public_one_level_only(env):
    assert muse.is_public_path("/api/muse/status/abc")
    for path in ("/api/muse/status", "/api/muse/status/", "/api/muse/statusx", "/api/muse/statusx/abc",
                 "/api/muse/status/abc/def", "/api/muse/status-id"):
        assert not muse.is_public_path(path), path
    with TestClient(app) as anonymous:
        for path in ("/api/muse/status", "/api/muse/statusx", "/api/muse/status/a/b", "/api/muse/status-id"):
            assert anonymous.get(path).status_code == 401, path
        assert anonymous.post("/api/muse/status-id").status_code == 401


def test_status_unknown_404_same_body(env):
    bodies = set()
    for status_id in ("u" * 43, "short", "x" * 300):
        response = get_status(status_id)
        assert response.status_code == 404
        bodies.add(response.text)
    assert len(bodies) == 1


def test_status_version_and_pending(env):
    a, b, _ = env
    status_id = make_status(a)
    first = get_status(status_id)
    assert first.status_code == 200 and first.json() == {"version": 0, "pending": 0}
    assert set(first.json()) == {"version", "pending"}
    assert first.headers["cache-control"] == "no-store" and first.headers["x-robots-tag"] == "noindex"
    token = make_token(a)
    post = make_post(a)
    request = send(a, post["id"])
    assert get_status(status_id).json() == {"version": 1, "pending": 1}
    send(b, make_post(b)["id"])  # 다른 사람 요청은 세지 않는다
    assert get_status(status_id).json() == {"version": 1, "pending": 1}
    assert feed(token).status_code == 200  # 가져감: pending 줄고 version 그대로
    assert get_status(status_id).json() == {"version": 1, "pending": 0}
    assert a.post(f"/api/muse/requests/{request['id']}/resend").status_code == 200
    assert get_status(status_id).json() == {"version": 2, "pending": 1}
    assert a.post(f"/api/muse/requests/{request['id']}/cancel").status_code == 200
    assert get_status(status_id).json() == {"version": 2, "pending": 0}


def test_status_independent_of_token_and_rotation(env):
    a, _, _ = env
    status_id = make_status(a)
    make_token(a)
    make_token(a)  # 열쇠 바꾸기
    assert get_status(status_id).status_code == 200
    assert a.delete("/api/muse/token").status_code == 200  # 열쇠 끄기
    assert get_status(status_id).status_code == 200
    new_id = make_status(a)
    assert get_status(status_id).status_code == 404
    assert get_status(new_id).status_code == 200
    assert a.get("/api/muse/status-id").json()["exists"] is True
    with SessionLocal() as session:
        row = session.scalar(select(models.MuseStatus))
        assert row.status_hash == muse.hash_token(new_id) and new_id not in (row.status_hash or "")


def test_status_ip_limit_and_global_limit(env, monkeypatch):
    a, _, _ = env
    # 시간을 고정한다: 느린 기계에서 720번 요청이 1분을 넘기면 창이 지나 한도가 풀려 흔들렸다
    monkeypatch.setattr(muse.time, "monotonic", lambda: 5000.0)
    token = make_token(a)
    status_id = make_status(a)
    for _ in range(muse.STATUS_IP_LIMIT):
        assert get_status(status_id, "203.0.113.1").status_code == 200
    limited = get_status(status_id, "203.0.113.1")
    assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
    assert get_status(status_id, "203.0.113.2").status_code == 200  # 다른 IP는 통과
    assert feed(token).status_code == 200  # 피드 칸과 따로
    muse.reset_limits()
    # 전체 칸: IP를 바꿔도 분당 600을 넘지 못한다
    for i in range(muse.STATUS_ALL_LIMIT):
        assert get_status(status_id, f"198.51.100.{i % 250}-{i}").status_code == 200
    assert get_status(status_id, "192.0.2.9").status_code == 429


def test_status_id_not_in_logs(env):
    a, _, _ = env
    status_id = make_status(a)
    assert redact(f"GET /api/muse/status/{status_id} HTTP/1.1") == "GET /api/muse/status/*** HTTP/1.1"
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    keep = Keep()
    loggers = [logging.getLogger(name) for name in ("", "app", "uvicorn", "uvicorn.access", "httpx")]
    for logger in loggers:
        logger.addHandler(keep)
    try:
        assert get_status(status_id).status_code == 200
        assert a.post("/api/muse/status-id").status_code == 200
    finally:
        for logger in loggers:
            logger.removeHandler(keep)
    formatted = "\n".join(JsonFormatter().format(r) for r in records)
    assert status_id not in formatted


def test_status_unknown_ids_do_not_block_valid_id(env):
    a, _, _ = env
    status_id = make_status(a)
    # 모르는 id를 IP 여러 개로 전체 한도보다 많이 보내도(IP 칸만 씀) 맞는 id는 통과한다
    for i in range(muse.STATUS_ALL_LIMIT + 50):
        assert get_status("u" * 43, f"10.0.{i // 100}.{i % 100}").status_code == 404
    assert get_status(status_id, "192.0.2.50").status_code == 200


def test_status_ipv6_same_64_is_one_bucket(env):
    a, _, _ = env
    status_id = make_status(a)
    for i in range(muse.STATUS_IP_LIMIT):
        assert get_status(status_id, f"2001:db8:1:2::{i + 1:x}").status_code == 200
    assert get_status(status_id, "2001:db8:1:2:ffff::9").status_code == 429  # 같은 /64
    assert get_status(status_id, "2001:db8:1:3::1").status_code == 200  # 다른 /64


def test_limits_sweep_old_buckets(env, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(muse.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(muse, "_last_sweep", 0.0)
    assert muse._allow("old-bucket", 5)
    clock[0] += muse.RATE_WINDOW + muse._SWEEP_EVERY + 1
    assert muse._allow("new-bucket", 5)
    assert "old-bucket" not in muse._hits and "new-bucket" in muse._hits


def test_receive_cleans_part_file_on_cancel(env, tmp_path):
    import asyncio

    head, _, content_type = multipart(1, b"")

    class Cut:
        headers = {"content-type": content_type}

        async def stream(self):
            yield head
            yield b"\0" * 50_000
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(muse_results._receive(Cut(), tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_clear_incoming_on_start(env):
    folder = Path(get_settings().upload_dir) / muse_results.MUSE_DIR / muse_results.INCOMING_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "left.part").write_bytes(b"x")
    keep = folder / "note.txt"
    keep.write_text("keep")
    muse_results.clear_incoming()
    assert not (folder / "left.part").exists() and keep.exists()
    keep.unlink()
    with TestClient(app):  # 앱 시작 때도 부른다
        pass
