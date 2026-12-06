"""클립 5단계: 직접 찍은 영상·세로 사진 넣기(docs/tasks/clips.md '직접 찍은 영상').

실제 `claude -p`는 부르지 않는다(가짜 제공자). ffmpeg가 있으면(Docker 이미지) 실제로 영상을 바꾸고 섞어 본다.
"""

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, worker
from app.ai.base import AIError
from app.clips import media as media_files
from app.clips import render, script
from app.clips import scenes as limits
from app.config import get_settings
from app.db import SessionLocal
from app.main import app

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


def _jpeg(color: str = "plum", size=(120, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def _set(model, row_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(model, row_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


@pytest.fixture(autouse=True)
def _no_first_video(monkeypatch):
    """대본 단계만 보는 테스트: 처음 대본 뒤 1차 영상 자동 만들기(6단계)를 끈다. 자동 만들기는 test_clip_story가 본다."""
    monkeypatch.setattr(worker, "_first_video_ready", lambda session, clip: False)


@pytest.fixture(autouse=True)
def _clean_queue():
    """남긴 대기 클립·변환 대기 소재를 끝에 실패로 돌려 다른 테스트의 워커가 집지 않게 한다."""
    yield
    with SessionLocal() as session:
        for clip in session.scalars(select(models.Clip).where(models.Clip.status.in_(models.CLIP_WORKING))):
            clip.status = models.CLIP_FAILED
        for item in session.scalars(select(models.ClipMedia).where(
                models.ClipMedia.status.in_([models.MEDIA_QUEUED, models.MEDIA_CONVERTING]))):
            item.status = models.MEDIA_FAILED
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _clip(client: TestClient, photos: int = 4) -> dict:
    data = {"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3"}
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    post = client.post("/api/posts", files=files, data=data)
    assert post.status_code == 201, post.text
    _set(models.Post, post.json()["id"], status=models.DRAFT, title="구미 송정동 빵집 앙호두 | 앙버터", body="버터.\n[사진1]")
    created = client.post("/api/clips", json={"post_id": post.json()["id"], "make_script": False})
    assert created.status_code == 201, created.text
    return created.json()


def _upload(client, clip_id, name, data, note=""):
    return client.post(f"/api/clips/{clip_id}/media", files={"file": (name, data)}, data={"note": note})


def _other_clip_id() -> int:
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "mediaother"))
        if user is None:
            user = models.User(username="mediaother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        clip = models.Clip(owner_id=user.id, status=models.CLIP_NEW)
        session.add(clip)
        session.commit()
        return clip.id


# ---------- 올리기 ----------

def test_photo_upload_is_ready_with_thumb_and_no_exif(client):
    clip = _clip(client)
    buf = io.BytesIO()
    image = Image.new("RGB", (900, 1600), "teal")
    exif = image.getexif()
    exif[0x8825] = {2: (37, 30, 0)}  # GPS
    image.save(buf, "JPEG", exif=exif)
    response = _upload(client, clip["id"], "세로.jpg", buf.getvalue(), "창가 자리")
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["kind"] == "photo" and item["status"] == "ready" and item["note"] == "창가 자리"
    assert item["width"] == 900 and item["height"] == 1600
    saved = client.get(item["url"])
    assert saved.status_code == 200 and saved.headers["content-type"] == "image/jpeg"
    assert not Image.open(io.BytesIO(saved.content)).getexif()
    assert client.get(item["thumb_url"]).status_code == 200
    assert client.get(f"/api/clips/{clip['id']}").json()["media"][0]["id"] == item["id"]


def test_video_upload_waits_for_worker_and_checks_shape(client):
    clip = _clip(client)
    queued = _upload(client, clip["id"], "IMG_0001.MOV", FAKE_MP4)
    assert queued.status_code == 201, queued.text
    item = queued.json()
    assert item["kind"] == "video" and item["status"] == "queued" and item["url"] == ""
    assert _upload(client, clip["id"], "a.gif", b"GIF89a").status_code == 415
    assert _upload(client, clip["id"], "fake.mp4", b"not a video at all").status_code == 415
    assert _upload(client, clip["id"], "empty.mov", b"").status_code in (400, 415)
    with SessionLocal() as session:
        row = session.get(models.ClipMedia, item["id"])
        assert row.source and (Path(get_settings().upload_dir) / row.source).is_file()


def test_media_limits_and_ownership(client, monkeypatch):
    clip = _clip(client)
    monkeypatch.setattr(media_files, "MEDIA_MAX_MB", 0)  # 0MB: 아무것도 못 올림
    assert _upload(client, clip["id"], "big.mp4", FAKE_MP4).status_code == 413
    monkeypatch.setattr(media_files, "MEDIA_MAX_MB", 95)
    monkeypatch.setattr(media_files, "MEDIA_MAX_FILES", 1)
    assert _upload(client, clip["id"], "a.jpg", _jpeg()).status_code == 201
    assert _upload(client, clip["id"], "b.jpg", _jpeg()).status_code == 409
    other = _other_clip_id()
    assert _upload(client, other, "a.jpg", _jpeg()).status_code == 403


# ---------- 장면·소리 ----------

def test_scenes_can_use_media_and_media_in_use_cannot_be_deleted(client):
    clip = _clip(client)
    photo = _upload(client, clip["id"], "p.jpg", _jpeg(size=(90, 160))).json()
    video = _upload(client, clip["id"], "v.mp4", FAKE_MP4).json()
    _set(models.ClipMedia, video["id"], status=models.MEDIA_READY, seconds=10.0, filename="x.mp4", has_audio=True)
    scenes = [
        {"photo": 1, "text": "첫 장면", "seconds": 3},
        {"media": video["id"], "start": 9, "text": "영상", "seconds": 3},  # 10초 영상: 7초부터로 당긴다
        {"media": photo["id"], "start": 5, "text": "사진 소재", "seconds": 3},  # 사진은 시작 0
        {"photo": 2, "text": "앙호두 · 구미", "seconds": 3},
    ]
    saved = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "scenes": scenes})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["scenes"][1] == {"media": video["id"], "start": 7.0, "text": "영상", "seconds": 3.0}
    assert body["scenes"][2]["start"] == 0.0 and "photo" not in body["scenes"][2]

    both = [{"photo": 1, "media": photo["id"], "text": "둘 다", "seconds": 3}]
    assert client.patch(f"/api/clips/{clip['id']}", json={"scenes": both}).status_code == 422
    unknown = [{"media": 999999, "text": "없음", "seconds": 3}]
    assert client.patch(f"/api/clips/{clip['id']}", json={"scenes": unknown}).status_code == 422
    assert client.delete(f"/api/clips/{clip['id']}/media/{video['id']}").status_code == 409

    # 소리 고르기: 영상을 만든 뒤 바꾸면 예전 영상
    _set(models.Clip, clip["id"], status=models.CLIP_DONE, video_path="clips/x.mp4")
    sound = client.patch(f"/api/clips/{clip['id']}", json={"sound": "mix"})
    assert sound.status_code == 200 and sound.json()["sound"] == "mix" and sound.json()["video_stale"] is True
    assert client.patch(f"/api/clips/{clip['id']}", json={"sound": "loud"}).status_code == 422

    # 장면에서 빼면 지울 수 있다(파일도 지운다)
    client.patch(f"/api/clips/{clip['id']}", json={"scenes": [scenes[0], scenes[3]]})
    assert client.delete(f"/api/clips/{clip['id']}/media/{video['id']}").status_code == 204
    assert [m["id"] for m in client.get(f"/api/clips/{clip['id']}").json()["media"]] == [photo["id"]]


def test_render_waits_for_converted_video(client):
    clip = _clip(client)
    video = _upload(client, clip["id"], "v.mov", FAKE_MP4).json()
    scenes = [{"photo": 1, "text": "첫", "seconds": 3}, {"media": video["id"], "text": "영상", "seconds": 3}]
    saved = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "scenes": scenes})
    assert saved.status_code == 200, saved.text  # 변환 중이어도 장면에는 넣을 수 있다
    rendered = client.post(f"/api/clips/{clip['id']}/render", json={})
    assert rendered.status_code == 422 and "바꾸는 중" in rendered.json()["detail"]


def test_media_note_edit_and_others_can_view_only(client):
    clip = _clip(client)
    item = _upload(client, clip["id"], "p.jpg", _jpeg()).json()
    edited = client.patch(f"/api/clips/{clip['id']}/media/{item['id']}", json={"note": " 불꽃 쇼 3초부터 "})
    assert edited.json()["note"] == "불꽃 쇼 3초부터"
    _set(models.Clip, clip["id"], owner_id=_other_owner())
    assert client.get(item["url"]).status_code == 200
    assert client.patch(f"/api/clips/{clip['id']}/media/{item['id']}", json={"note": "x"}).status_code == 403
    assert client.delete(f"/api/clips/{clip['id']}/media/{item['id']}").status_code == 403


def _other_owner() -> int:
    with SessionLocal() as session:
        return session.get(models.Clip, _other_clip_id()).owner_id


# ---------- 워커 변환 ----------

def test_worker_converts_and_deletes_original(client, monkeypatch):
    clip = _clip(client)
    item = _upload(client, clip["id"], "v.mov", FAKE_MP4).json()
    with SessionLocal() as session:
        source = Path(get_settings().upload_dir) / session.get(models.ClipMedia, item["id"]).source

    def fake_convert(src, out, thumb, timeout):
        assert src == source
        out.write_bytes(FAKE_MP4)
        thumb.write_bytes(_jpeg())
        return media_files.ConvertResult(seconds=12.5, width=1080, height=1920, has_audio=True, hdr=True,
                                         elapsed=0.1, peak_mb=200)

    monkeypatch.setattr(media_files, "convert", fake_convert)
    assert worker.process_one()
    done = client.get(f"/api/clips/{clip['id']}").json()["media"][0]
    assert done["status"] == "ready" and done["seconds"] == 12.5 and done["has_audio"] is True
    assert done["url"] and done["thumb_url"]
    assert not source.exists()  # 원본(위치 정보가 들었을 수 있음)은 지운다


def test_worker_conversion_failure_marks_failed_and_deletes_original(client, monkeypatch):
    clip = _clip(client)
    item = _upload(client, clip["id"], "v.mp4", FAKE_MP4).json()
    with SessionLocal() as session:
        source = Path(get_settings().upload_dir) / session.get(models.ClipMedia, item["id"]).source

    def broken(src, out, thumb, timeout):
        raise media_files.ConvertError("영상 파일을 읽지 못했어요.")

    monkeypatch.setattr(media_files, "convert", broken)
    assert worker.process_one()
    failed = client.get(f"/api/clips/{clip['id']}").json()["media"][0]
    assert failed["status"] == "failed" and "읽지 못했어요" in failed["error"]
    assert not source.exists()


def test_render_job_passes_media_scenes_and_sound(client, monkeypatch):
    clip = _clip(client)
    video = _upload(client, clip["id"], "v.mp4", FAKE_MP4).json()
    _set(models.ClipMedia, video["id"], status=models.MEDIA_READY, seconds=8.0, filename="clips/v.mp4",
         has_audio=True, width=1920, height=1080)
    scenes = [{"photo": 1, "text": "첫", "seconds": 3}, {"media": video["id"], "start": 2, "text": "영상", "seconds": 3},
              {"photo": 2, "text": "앙호두 · 구미", "seconds": 3}]
    clip = client.patch(f"/api/clips/{clip['id']}", json={"scenes": scenes, "sound": "live"}).json()
    seen = {}

    def fake_render(scenes, music, out, workdir, look=None, sound="music", voice=None):
        seen.update(scenes=scenes, sound=sound)
        out.write_bytes(FAKE_MP4)
        return render.RenderResult(path=out, seconds=9, bytes=10, elapsed=0.1, peak_mb=0)

    monkeypatch.setattr(render, "render", fake_render)
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 200
    assert worker.process_one()
    assert client.get(f"/api/clips/{clip['id']}").json()["status"] == models.CLIP_DONE
    middle = seen["scenes"][1]
    assert middle.video and middle.start == 2 and middle.duration == 8 and middle.audio and middle.tall is False
    assert seen["sound"] == "live"


# ---------- 대본 재료 ----------

def _request(media=()) -> script.ScriptRequest:
    photos = tuple(script.PhotoInfo(position=i) for i in range(1, 5))
    return script.ScriptRequest(title="t", store_name="앙호두", area="구미", store_info=(), body="버터", photos=photos,
                                media=tuple(media))


def test_prompt_lists_ready_media_with_notes():
    refs = [limits.MediaRef(id=41, kind="video", status="ready", seconds=12, note="불꽃 쇼", has_audio=True),
            limits.MediaRef(id=42, kind="photo", status="ready", note="입구")]
    rows = script.media_refs(refs + [limits.MediaRef(id=43, kind="video", status="queued")])
    assert [r.id for r in rows] == [41, 42]  # 변환 중인 것은 재료가 아니다
    prompt = script.build_prompt(_request(rows))
    assert "소재1: 영상 12초, 현장 소리 있음 / 메모: 불꽃 쇼" in prompt and "소재2: 세로 사진 / 메모: 입구" in prompt
    assert '"media": 1' in prompt and "메모에 없는 장면 내용을 자막으로 지어내지 않습니다" in prompt
    plain = script.build_prompt(_request())
    assert "소재1" not in plain and '"media"' not in plain


def test_ai_media_numbers_become_ids_and_bad_numbers_fall_back():
    refs = (limits.MediaRef(id=41, kind="video", status="ready", seconds=5),)
    raw = [{"photo": 1, "text": "훅", "seconds": 3}, {"media": 1, "start": 9, "photo": None, "text": "영상", "seconds": 3},
           {"media": 7, "start": 0, "photo": None, "text": "없는 소재", "seconds": 3}, {"photo": 2, "text": "앙호두", "seconds": 3}]
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "basic", refs)
    assert scenes[1]["media"] == 41 and scenes[1]["start"] <= 5 - scenes[1]["seconds"] + 0.05
    assert "media" not in scenes[2] and 1 <= scenes[2]["photo"] <= 4


def test_fake_script_uses_media(client):
    clip = _clip(client)
    video = _upload(client, clip["id"], "v.mp4", FAKE_MP4).json()
    _set(models.ClipMedia, video["id"], status=models.MEDIA_READY, seconds=10.0, filename="x.mp4")
    assert client.post(f"/api/clips/{clip['id']}/script", json={}).status_code == 200
    assert worker.process_one()
    result = client.get(f"/api/clips/{clip['id']}").json()
    assert result["status"] == models.CLIP_READY, result["error"]
    assert any(scene.get("media") == video["id"] for scene in result["scenes"])


def test_parse_answer_reads_media_scenes():
    answer = {"plan": {"concepts": [{"title": "a"}], "chosen": 0}, "caption": "c", "hashtags": [],
              "scenes": [{"photo": 1, "text": "a", "seconds": 3}, {"media": "2", "start": "x", "text": "b", "seconds": 3},
                         {"photo": 1, "text": "c", "seconds": 3}, {"photo": 1, "text": "d", "seconds": 3}]}
    parsed = script.parse_answer(json.dumps(answer))
    assert parsed["scenes"][1]["media"] == 2 and parsed["scenes"][1]["start"] == 0


# ---------- 명령 모양 ----------

def test_convert_command_strips_metadata_and_tonemaps_hdr():
    info = media_files.ProbeInfo(seconds=90, width=1080, height=1920, has_video=True, has_audio=True,
                                 transfer="arib-std-b67")
    cmd = media_files.convert_command("ffmpeg", Path("in.mov"), Path("out.mp4"), info, True)
    joined = " ".join(cmd)
    assert "-t 60" in joined and "-map_metadata -1" in joined and "-map_chapters -1" in joined
    assert "-map 0:v:0" in joined and "-map 0:a:0?" in joined  # 위치가 든 데이터 트랙은 버린다
    assert "tonemap" in joined and "tin=arib-std-b67" in joined and "fps=30" in joined and "scale=1080:-2" in joined
    sdr = " ".join(media_files.convert_command("ffmpeg", Path("a"), Path("b"), info, False))
    assert "tonemap" not in sdr


@pytest.mark.parametrize("sound,live,music,expect", [
    ("music", True, True, ["loudnorm=I=-18"]),
    ("live", True, True, ["loudnorm=I=-16"]),
    ("mix", True, True, ["amix=inputs=2", "volume=0.3"]),
    ("mix", False, True, ["loudnorm=I=-18"]),
    ("live", False, True, ["anullsrc"]),
])
def test_final_command_sound_layers(sound, live, music, expect):
    cmd = render.final_command("ffmpeg", Path("list.txt"), 10, Path("m.mp3") if music else None, Path("o.mp4"),
                               Path("live.wav") if live else None, sound)
    joined = " ".join(cmd)
    for part in expect:
        assert part in joined
    if sound == "music":
        assert "live.wav" not in joined
    if sound == "live":
        assert "m.mp3" not in joined


def test_video_scene_start_is_clamped():
    scene = render.SceneInput(photo=Path("v.mp4"), text="", seconds=4, video=True, start=9, duration=10)
    assert scene.video_start == 6
    assert render.SceneInput(photo=Path("v.mp4"), text="", seconds=4, video=True, start=1, duration=3).video_start == 0


# ---------- 실제 ffmpeg(이미지 안에서만) ----------

def _make_video(path: Path, size: str, seconds: float, *, hdr: bool = False, audio: bool = True) -> None:
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=25:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    cmd += ["-metadata", "location=+37.5665+126.9780/", "-c:v", "libx264", "-preset", "ultrafast"]
    if hdr:
        cmd += ["-pix_fmt", "yuv420p10le", "-x264-params", "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc"]
    else:
        cmd += ["-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    subprocess.run(cmd + [str(path)], check=True)


def _probe(path: Path) -> dict:
    return json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_name,codec_type,width,height,r_frame_rate,color_transfer,pix_fmt:format=duration:format_tags",
         "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout)


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
@pytest.mark.parametrize("hdr", [False, True])
def test_real_convert_makes_1080_h264_30fps_sdr_without_location(tmp_path, hdr):
    src = tmp_path / ("hdr.mov" if hdr else "sdr.mov")
    _make_video(src, "720x1280", 2, hdr=hdr)
    out, thumb = tmp_path / "out.mp4", tmp_path / "thumb.jpg"
    result = media_files.convert(src, out, thumb, 120)
    probe = _probe(out)
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert video["codec_name"] == "h264" and video["width"] == 1080 and video["height"] == 1920
    assert video["r_frame_rate"] == "30/1" and video["pix_fmt"] == "yuv420p"
    assert video.get("color_transfer") in (None, "bt709")
    assert any(s["codec_type"] == "audio" for s in probe["streams"]) and result.has_audio
    assert "location" not in json.dumps(probe.get("format", {}).get("tags", {}))
    assert result.hdr is hdr and abs(result.seconds - 2) < 0.2 and thumb.is_file()


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
@pytest.mark.parametrize("style", ["basic", "shorts", "info"])
def test_real_render_with_video_scene_and_live_sound(tmp_path, style):
    tall, wide = tmp_path / "tall.mp4", tmp_path / "wide.mp4"
    _make_video(tall, "540x960", 2)
    _make_video(wide, "640x360", 1, audio=False)
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (300, 400), "tomato").save(photo)
    scenes = [
        render.SceneInput(photo=photo, text="첫 장면", seconds=1.5),
        render.SceneInput(photo=tall, text="세로 영상", seconds=1.5, video=True, start=1, duration=2, audio=True),
        render.SceneInput(photo=wide, text="짧은 가로 영상", seconds=2, video=True, duration=1, tall=False),
        render.SceneInput(photo=photo, text="앙호두 · 구미", seconds=1.5),
    ]
    music = tmp_path / "m.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
                    str(music)], check=True)
    look = render.Look(style=style, headline="작은 줄\n큰 제목" if style == "shorts" else "제목", store_name="앙호두",
                       area="구미")
    result = render.render(scenes, music, tmp_path / "out.mp4", tmp_path / "work", look, "mix")
    probe = _probe(result.path)
    codecs = {s["codec_name"]: s for s in probe["streams"]}
    assert codecs["h264"]["width"] == 1080 and codecs["h264"]["height"] == 1920 and "aac" in codecs
    assert abs(float(probe["format"]["duration"]) - 6.5) < 0.25


# ---------- 최대 메모리는 작업마다 ffmpeg 하나씩 잰다(2026-12-06 운영에서 모두 327MB로 찍힘) ----------

@pytest.mark.skipif(not hasattr(os, "wait4"), reason="wait4가 없는 Windows(최대 메모리는 0)")
def test_peak_is_per_process_not_worker_lifetime(monkeypatch):
    real = render._wait4
    fake_kb = iter([300 * 1024, 120 * 1024, 80 * 1024, 1024])

    def fake_wait4(pid):
        status, usage = real(pid)
        return status, type("Usage", (), {"ru_maxrss": next(fake_kb)})()

    monkeypatch.setattr(render, "_wait4", fake_wait4)
    cmd = [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"]
    render.reset_peak()
    first = render.run_measured(cmd, 30)
    assert first.returncode == 0 and first.stdout.strip() == "out" and "err" in first.stderr
    assert render.measured_peak_mb() == 300  # 한 작업 안에서는 가장 큰 것
    render.reset_peak()  # 다음 작업은 앞 작업 값과 섞이지 않는다
    render.run_measured(cmd, 30)
    render.run_measured(cmd, 30)
    assert render.measured_peak_mb() == 120
    with pytest.raises(subprocess.TimeoutExpired):
        render.run_measured([sys.executable, "-c", "import time; time.sleep(5)"], 0.3)


def test_convert_log_has_source_size_fps_codec():
    source = media_files.ProbeInfo(seconds=6.9, width=3840, height=2160, has_video=True, has_audio=True,
                                   transfer="arib-std-b67", fps=59.94, codec="hevc")
    result = media_files.ConvertResult(seconds=6.9, width=1080, height=1920, has_audio=True, hdr=True, elapsed=10,
                                       peak_mb=212.5, source=source)
    message = worker._ClipMediaJob(1).finished_message(10, result)
    assert "src 3840x2160 59.94fps hevc → 1080x1920" in message and "ffmpeg peak 212MB" in message


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
def test_probe_reads_fps_and_codec(tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:duration=1",
                    "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
    info = media_files.probe(src)
    assert info.fps == 25 and info.codec == "h264"


def test_unused_media_are_placed_into_middle_scenes():
    """추가 6: AI가 소재 5개 중 1개만 써도 나머지를 가운데 글 사진 장면에 넣는다(첫·마지막 장면은 그대로)."""
    refs = [limits.MediaRef(id=100 + i, kind="video", status="ready", seconds=10) for i in range(5)]
    raw = [{"photo": 1, "text": "첫 장면", "seconds": 3}, {"media": 2, "text": "둘", "seconds": 3}]
    raw += [{"photo": 1 + i % 3, "text": f"장면 {i}", "seconds": 3} for i in range(6)]
    raw += [{"photo": 2, "text": "마지막", "seconds": 3}]
    scenes = limits.normalize_ai_scenes(raw, 3, "앙호두", models.CLIP_STYLE_SHORTS, refs)
    used = [s.get("media") for s in scenes if s.get("media")]
    assert sorted(used) == [100, 101, 102, 103, 104]
    assert "photo" in scenes[0] and "photo" in scenes[-1]
    assert [s["text"] for s in scenes][1] == "둘"
