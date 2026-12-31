"""클립 6단계 추가 4: 사용자가 만든 목소리를 올리면 낱말 시간에 자막·장면을 맞춘다.

실제 음성 인식(faster-whisper)은 부르지 않는다(가짜 인식 결과). ffmpeg가 있으면 소리 뽑기·섞기를 실제로 해 본다.
"""

import io
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, worker
from app.clips import render, voice
from app.config import get_settings
from app.db import SessionLocal
from app.main import app

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
TEXTS = ["트리가 네 군데 있는 카페, 가 보셨어요?", "입구부터 트리가 있어서", "안쪽으로 들어갈수록 더 반짝여요", "자세한 건 블로그에"]


def _heard(texts, start=0.3, per_syllable=0.15, gap=0.25, wrong=False):
    """가짜 인식 결과: 대본을 음절 속도로 읽은 것처럼 낱말 시간을 만든다(wrong이면 글자를 조금 틀림)."""
    words, at = [], start
    for text in texts:
        for word in text.split():
            length = max(len([c for c in word if c.isalnum()]), 1) * per_syllable
            heard = word.replace("트리", "투리") if wrong else word
            words.append([heard, round(at, 3), round(at + length, 3)])
            at += length + 0.05
        at += gap
    return words, at


@pytest.fixture(autouse=True)
def _clean_queue():
    yield
    with SessionLocal() as session:
        for clip in session.scalars(select(models.Clip).where(models.Clip.status.in_(models.CLIP_WORKING))):
            clip.status = models.CLIP_FAILED
        for clip in session.scalars(select(models.Clip).where(models.Clip.voice_status.in_(["queued", "working"]))):
            clip.voice_status = "failed"
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


# ---------- 맞추기 ----------

def test_align_follows_heard_word_times():
    words, end = _heard(TEXTS)
    timing = voice.align(TEXTS, words, end + 0.2)
    assert not timing.approx and timing.matched > 0.95
    second_scene_first_word = next(w for w in words if w[0] == "입구부터")
    assert sum(timing.seconds[:1]) == pytest.approx(second_scene_first_word[1] - voice.SCENE_LEAD, abs=0.01)
    assert timing.total >= end + 0.2  # 마지막 장면은 목소리 끝 + 여유까지
    chunks = timing.chunks[2]
    assert " ".join(text for _, _, text in chunks) == TEXTS[2]  # 자막은 대본 글자
    assert chunks[0][0] == pytest.approx(voice.SCENE_LEAD, abs=0.01)


def test_align_survives_wrong_recognition_and_falls_back_when_unmatched():
    words, end = _heard(TEXTS, wrong=True)
    timing = voice.align(TEXTS, words, end)
    assert not timing.approx and timing.chunks[1][0][2] == "입구부터 트리가"  # 인식이 '투리'여도 대본 글자
    rough = voice.align(TEXTS, [["전혀", 0.1, 0.5], ["다른 말", 0.6, 1.2]], 12.0)
    assert rough.approx and rough.total >= 12.0
    none = voice.align(TEXTS, None, 9.0)
    assert none.approx and len(none.seconds) == len(TEXTS) and all(s >= voice.MIN_SCENE for s in none.seconds)


# ---------- 올리기와 워커 ----------

def _clip(client) -> dict:
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), "plum").save(buf, "JPEG")
    files = [("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")) for i in range(4)]
    post = client.post("/api/posts", files=files, data={"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3"})
    post_id = post.json()["id"]
    with SessionLocal() as session:
        row = session.get(models.Post, post_id)
        row.status, row.title = models.DRAFT, "구미 송정동 빵집 앙호두 | 앙버터"
        session.commit()
    clip = client.post("/api/clips", json={"post_id": post_id, "make_script": False, "style": "story"}).json()
    scenes = [{"photo": (i % 4) + 1, "text": text, "seconds": 2} for i, text in enumerate(TEXTS)]
    return client.patch(f"/api/clips/{clip['id']}", json={"scenes": scenes}).json()


def _wav_bytes(seconds=1.0) -> bytes:
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x00\x10" * int(16000 * seconds))
    return buf.getvalue()


def test_voice_upload_checks_and_worker_flow(client, monkeypatch):
    clip = _clip(client)
    assert client.post(f"/api/clips/{clip['id']}/voice", files={"file": ("a.txt", b"hello")}).status_code == 415
    assert client.post(f"/api/clips/{clip['id']}/voice", files={"file": ("a.mp3", b"not mp3 at all")}).status_code == 415
    uploaded = client.post(f"/api/clips/{clip['id']}/voice", files={"file": ("녹음.wav", _wav_bytes())})
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["voice_status"] == "queued" and uploaded.json()["voice_name"] == "녹음.wav"
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 422  # 맞추는 중에는 영상 안 만듦

    words, end = _heard(TEXTS)

    def fake_process(src, m4a, timeout):
        assert src.is_file()
        m4a.parent.mkdir(parents=True, exist_ok=True)
        m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
        return voice.VoiceResult(seconds=end, words=words, note="", elapsed_extract=0.1, elapsed_recognize=1.0,
                                 peak_mb=180, model="base")

    monkeypatch.setattr(voice, "process", fake_process)
    assert worker.process_one()
    current = client.get(f"/api/clips/{clip['id']}").json()
    assert current["voice_status"] == "ready" and current["voice_url"] and current["voice_approx"] is False
    with SessionLocal() as session:
        row = session.get(models.Clip, clip["id"])
        assert row.voice_source == "" and row.voice_words == words

    seen = {}

    def fake_render(scenes, music, out, workdir, look=None, sound="music", voice=None):
        seen.setdefault("calls", []).append((scenes, voice))
        out.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return render.RenderResult(path=out, seconds=sum(s.seconds for s in scenes), bytes=10, elapsed=0.1, peak_mb=0)

    monkeypatch.setattr(render, "render", fake_render)
    assert current["status"] == "ready"  # 7단계: 목소리를 맞춰도 영상은 [영상 만들기]를 눌러야 만든다
    assert not worker.process_one()
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 200
    assert worker.process_one()
    scenes, voice_path = seen["calls"][0]
    assert voice_path is not None and voice_path.name.endswith(".m4a")
    assert all(s.chunks is not None for s in scenes)
    assert sum(s.seconds for s in scenes) >= end
    srt = client.get(f"/api/clips/{clip['id']}/captions.srt").text
    assert "입구부터 트리가 있어서" in srt

    removed = client.delete(f"/api/clips/{clip['id']}/voice").json()
    assert removed["voice_status"] == "" and removed["video_stale"] is True


def test_voice_failure_is_shown(client, monkeypatch):
    clip = _clip(client)
    client.post(f"/api/clips/{clip['id']}/voice", files={"file": ("v.wav", _wav_bytes())})

    def broken(src, m4a, timeout):
        raise voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요.")

    monkeypatch.setattr(voice, "process", broken)
    assert worker.process_one()
    current = client.get(f"/api/clips/{clip['id']}").json()
    assert current["voice_status"] == "failed" and "뽑지 못했어요" in current["voice_error"]


def test_recognizer_missing_gives_rough_timing(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "ai_provider", "codex")
    monkeypatch.setattr(voice.sys, "executable", "python3-does-not-exist")
    wav = tmp_path / "v.wav"
    wav.write_bytes(_wav_bytes())
    words, note, _ = voice.recognize(wav, 5)
    assert words is None and "대략" in note


def test_final_command_puts_voice_on_top_with_ducking():
    cmd = " ".join(render.final_command("ffmpeg", Path("l.txt"), 10, Path("m.mp3"), Path("o.mp4"), None, "music",
                                        Path("voice.m4a")))
    assert "voice.m4a" in cmd and "sidechaincompress" in cmd and "asplit=2" in cmd
    alone = " ".join(render.final_command("ffmpeg", Path("l.txt"), 10, None, Path("o.mp4"), None, "music",
                                          Path("voice.m4a")))
    assert "sidechaincompress" not in alone and "voice.m4a" in alone


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
def test_real_voice_extract_from_video(tmp_path, monkeypatch):
    src = tmp_path / "capcut.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x568:rate=25:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=2", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", "-shortest", str(src)], check=True)
    result = voice.process(src, tmp_path / "voice.m4a", 60)  # 가짜 제공자: 인식은 건너뜀
    assert abs(result.seconds - 2) < 0.2 and result.words is None and (tmp_path / "voice.m4a").is_file()
    assert not (tmp_path / "voice.wav").exists()


# ---------- 다시 올리기가 실패해도 앞 목소리가 남는다(이슈 #286) ----------

def _voice_ok(monkeypatch, seconds=12.0, note=""):
    def fake(src, m4a, timeout):
        m4a.parent.mkdir(parents=True, exist_ok=True)
        m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
        return voice.VoiceResult(seconds=seconds, words=[["가", 0.1, 0.4]], note=note, elapsed_extract=0.1,
                                 elapsed_recognize=1.0, peak_mb=1, model="base")

    monkeypatch.setattr(voice, "process", fake)


def _with_voice(client, monkeypatch, name="앞.wav"):
    """목소리 하나를 맞춘 클립. (클립 id, 앞 목소리 파일)"""
    clip = _clip(client)
    _voice_ok(monkeypatch)
    client.post(f"/api/clips/{clip['id']}/voice", files={"file": (name, _wav_bytes())})
    assert worker.process_one()
    with SessionLocal() as session:
        row = session.get(models.Clip, clip["id"])
        return clip["id"], Path(get_settings().upload_dir) / row.voice_file


def _silent(monkeypatch):
    def broken(src, m4a, timeout):
        raise voice.VoiceError("올린 파일에 소리가 없어요.")

    monkeypatch.setattr(voice, "process", broken)


def _kept_old(client, clip_id, old: Path):
    out = client.get(f"/api/clips/{clip_id}").json()
    assert out["voice_status"] == "ready" and out["voice_url"]
    assert out["voice_name"] == "앞.wav" and out["voice_seconds"] == 12.0
    assert "앞 목소리를 그대로 써요" in out["voice_error"] and "앞 목소리를 그대로 써요" in out["error"]
    assert old.is_file() and list(old.parent.iterdir()) == [old]
    with SessionLocal() as session:
        row = session.get(models.Clip, clip_id)
        assert row.voice_words == [["가", 0.1, 0.4]] and row.voice_source == ""
    return out


def test_new_voice_name_shows_while_matching_without_old_length(client, monkeypatch):
    clip_id, old = _with_voice(client, monkeypatch)
    out = client.post(f"/api/clips/{clip_id}/voice", files={"file": ("새.wav", _wav_bytes())}).json()
    assert out["voice_status"] == "queued" and out["voice_name"] == "새.wav" and out["voice_seconds"] == 0
    assert worker.process_one()
    out = client.get(f"/api/clips/{clip_id}").json()
    assert out["voice_status"] == "ready" and out["voice_name"] == "새.wav" and not out["error"]
    assert not old.exists() and len(list(old.parent.iterdir())) == 1


def test_silent_file_keeps_previous_voice(client, monkeypatch):
    clip_id, old = _with_voice(client, monkeypatch)
    _silent(monkeypatch)
    client.post(f"/api/clips/{clip_id}/voice", files={"file": ("새.wav", _wav_bytes())})
    assert worker.process_one()
    out = _kept_old(client, clip_id, old)
    assert "소리가 없어요" in out["voice_error"]

    seen = []

    def fake_render(scenes, music, output, workdir, look=None, sound="music", voice=None):
        seen.append(voice)
        output.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return render.RenderResult(path=output, seconds=8.0, bytes=10, elapsed=0.1, peak_mb=0)

    monkeypatch.setattr(render, "render", fake_render)
    queued = client.post(f"/api/clips/{clip_id}/render", json={}).json()
    assert not queued["error"] and not queued["voice_error"]  # 앞 목소리로 가기로 했으니 안내는 접는다
    assert worker.process_one()
    assert seen[0] == old


def test_save_failure_keeps_previous_voice(client, monkeypatch):
    from sqlalchemy.exc import OperationalError

    clip_id, old = _with_voice(client, monkeypatch)
    client.post(f"/api/clips/{clip_id}/voice", files={"file": ("새.wav", _wav_bytes())})
    real = worker._ClipVoiceJob.save

    def save_then_lose_commit(self, session, row, result):
        real(self, session, row, result)

        def lost():
            raise OperationalError("UPDATE", {}, Exception("lost"))

        session.commit = lost

    monkeypatch.setattr(worker._ClipVoiceJob, "save", save_then_lose_commit)
    assert worker.process_one()
    _kept_old(client, clip_id, old)


def test_failing_to_remove_old_voice_is_still_success(client, monkeypatch):
    clip_id, old = _with_voice(client, monkeypatch)
    real = Path.unlink

    def stuck(self, *args, **kwargs):
        if self == old:
            raise PermissionError("busy")
        return real(self, *args, **kwargs)

    client.post(f"/api/clips/{clip_id}/voice", files={"file": ("새.wav", _wav_bytes())})
    monkeypatch.setattr(Path, "unlink", stuck)
    assert worker.process_one()
    out = client.get(f"/api/clips/{clip_id}").json()
    assert out["voice_status"] == "ready" and out["voice_name"] == "새.wav" and not out["voice_error"]
