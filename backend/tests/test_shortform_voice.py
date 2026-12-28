"""숏폼 목소리(이슈 #4, app/shortform/voice.py·jobs.VoiceStep·api.py 목소리 부분): 올리기 → 소리 뽑기·인식 → 대본과 시간 맞추기
(voice_words·장면 길이) → render_queued, 녹음이 대본과 다르면 경고, 목소리 없이(자막만), AI 음성 자리.

바깥 AI는 부르지 않는다(AI_PROVIDER=fake). 인식(faster-whisper 별도 프로세스)은 클립 recognize를 바꿔 끼우고,
소리 뽑기는 ffmpeg가 있으면 진짜로 돌린다(작은 견본 wav).
"""

import io
import shutil
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models, worker
from app.clips import style_explain
from app.clips import voice as clip_voice
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, voice

HUMAN_OR_END = {models.SF_TOPIC_WAIT, models.SF_SCRIPT_REVIEW, models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW,
                models.SF_APPROVED, models.SF_CANCELLED}
has_ffmpeg = shutil.which(get_settings().ffmpeg_bin) is not None


@pytest.fixture(autouse=True)
def _shortform_env(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "none")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.execute(delete(models.AiUsage))
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)  # SQLite는 지운 id를 다시 쓴다


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _root() -> Path:
    return Path(get_settings().upload_dir)


def _row(shortform_id: int) -> models.Shortform:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        session.expunge_all()
        return row


def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _get(client: TestClient, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client: TestClient, sf: dict, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _run(shortform_id: int, limit: int = 40) -> str:
    for _ in range(limit):
        status = _row(shortform_id).status
        if status in HUMAN_OR_END:
            return status
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _to_voice_wait(client: TestClient) -> dict:
    response = client.post("/api/shortforms", json={"seed": "육교"})
    assert response.status_code == 201, response.text
    sf = response.json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _act(client, _get(client, sf["id"]), "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    return _get(client, sf["id"])


def _wav(seconds: float = 3.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x00\x10" * int(16000 * seconds))
    return buf.getvalue()


def _upload(client: TestClient, sf: dict, data: bytes | None = None, name: str = "voice.wav", expect: int = 200) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/voice", files={"file": (name, data if data is not None else _wav())},
                           data={"base_updated_at": sf["updated_at"]})
    assert response.status_code == expect, response.text
    return response.json()


def _heard(scenes: list[dict], start: float = 0.3, per_char: float = 0.12, gap: float = 0.25, wrong: bool = False):
    """장면 글을 읽은 것처럼 낱말 시간을 만든다([[글자, 시작, 끝]]). wrong이면 대본과 다른 말."""
    words, at = [], start
    for scene in scenes:
        for word in str(scene["text"]).replace("==", "").replace(" / ", " ").split():
            length = max(len([c for c in word if c.isalnum()]), 1) * per_char
            words.append(["바다" if wrong else word, round(at, 3), round(at + length, 3)])
            at += length + 0.05
        at += gap
    return words, at


def _fake_process(monkeypatch, words, seconds: float, note: str = ""):
    """소리 뽑기·인식 대신: 뽑은 소리 자리에 m4a 머리만 쓰고 정한 낱말을 돌려준다(ffmpeg 없이 흐름만)."""
    seen = {}

    def fake(src: Path, m4a: Path):
        seen["src"] = src
        assert src.is_file()
        m4a.parent.mkdir(parents=True, exist_ok=True)
        m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
        return clip_voice.VoiceResult(seconds=seconds, words=words, note=note, elapsed_extract=0.1,
                                      elapsed_recognize=0.1, peak_mb=0.0, model="base")

    monkeypatch.setattr(voice, "process", fake)
    return seen


# ---------- 올리기 ----------

def test_upload_checks_owner_and_stale(client):
    sf = _to_voice_wait(client)
    assert _upload(client, sf, b"hello", name="voice.txt", expect=415)
    assert _upload(client, sf, b"not an mp3 at all", name="voice.mp3", expect=415)
    assert _upload(client, sf, b"", name="voice.wav", expect=400)
    stale = {**sf, "updated_at": "2000-01-01T00:00:00+00:00"}
    _upload(client, stale, expect=409)
    assert not list((_root() / "shortforms" / str(sf["id"]) / "voice").glob("*"))  # 실패한 올리기는 파일을 남기지 않는다

    other = _row(sf["id"])
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "sfvoiceother"))
        if user is None:
            user = models.User(username="sfvoiceother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        other_id = user.id
    _set(sf["id"], owner_id=other_id)
    _upload(client, sf, expect=403)
    assert client.delete(f"/api/shortforms/{sf['id']}/voice").status_code == 403
    _set(sf["id"], owner_id=other.owner_id)

    sf = _upload(client, _get(client, sf["id"]))
    source = sf["options"]["voice"]["source"]
    assert source.startswith(f"shortforms/{sf['id']}/voice/src-") and source.endswith(".wav")
    assert (_root() / source).is_file()
    assert sf["options"]["voice"]["name"] == "voice.wav" and sf["options"]["voice"]["mode"] == "upload"
    assert not sf["has_voice"]  # 아직 처리 전
    assert client.get(f"/api/shortforms/{sf['id']}/voice/file").status_code == 404


def test_render_asks_once_when_text_changed_after_voice(client):
    """이슈 #152: 목소리를 받은 뒤 문장을 고치면 장면 번호를 알리고 멈춘다. [그래도 만들기]면 넘어가고 다시 묻지 않는다."""
    sf = _upload(client, _to_voice_wait(client))
    assert sf["voice_changed_scenes"] == []
    n = sf["scenes"][0]["n"]
    sf = client.post(f"/api/shortforms/{sf['id']}/scenes/{n}/text",
                     json={"base_updated_at": sf["updated_at"], "text": "목소리를 받은 뒤 고친 문장이에요"}).json()
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert sf["voice_changed_scenes"] == [n]
    body = {"base_updated_at": sf["updated_at"], "voice_mode": "upload"}
    response = client.post(f"/api/shortforms/{sf['id']}/render", json=body)
    assert response.status_code == 409 and f"{n}." in response.json()["detail"], response.text
    response = client.post(f"/api/shortforms/{sf['id']}/render", json={**body, "keep_voice": True})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == models.SF_VOICE_QUEUED and response.json()["voice_changed_scenes"] == []


def test_upload_align_and_render_queued(client, monkeypatch):
    """완료 기준: 올리기 → 맞추기 → render_queued. 인식 낱말은 voice_words에, 장면 길이는 목소리에 맞춘다."""
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"])
    seen = _fake_process(monkeypatch, words, end + 0.3)
    sf = _upload(client, sf)
    source = sf["options"]["voice"]["source"]
    sf = _act(client, sf, "render")  # 기본 방식 upload, 올린 원본이 처리 전이어도 된다
    assert sf["status"] == models.SF_VOICE_QUEUED
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and row.error == ""
    assert seen["src"] == _root() / source
    assert not (_root() / source).exists()  # 원본은 지우고 소리만 남긴다
    assert row.voice_path == voice.output_for(source) and row.voice_path.endswith(".m4a")
    assert (_root() / row.voice_path).is_file()
    assert row.voice_words == words and row.voice_seconds == pytest.approx(end + 0.3)
    options = row.options["voice"]
    assert "source" not in options and options["matched"] > 0.95 and options["approx"] is False
    assert options["warning"] == "" and options["note"] == ""
    # 장면 길이: 둘째 장면은 그 장면 첫 낱말 조금 앞에서 시작, 합은 목소리 끝 + 여유
    seconds = [scene["seconds"] for scene in row.scenes]
    second_start = next(w[1] for w in words if w[0] == row.scenes[1]["text"].split()[0] and w[1] > words[0][1])
    assert seconds[0] == pytest.approx(second_start - clip_voice.SCENE_LEAD, abs=0.01)
    assert sum(seconds) == pytest.approx(end + 0.3 + 0.5, abs=0.02)
    assert [scene["text"] for scene in row.scenes] == [scene["text"] for scene in sf["scenes"]]  # 글은 그대로
    fit = voice.timing(row.scenes, row.voice_words, row.voice_seconds)  # 영상 만들기(#5)가 다시 얻는 값과 같다
    assert fit.seconds == seconds and all(fit.chunks)

    response = client.get(f"/api/shortforms/{sf['id']}/voice/file")
    assert response.status_code == 200 and response.headers["content-type"] == "audio/mp4"
    assert response.content == b"\x00\x00\x00\x18ftypM4A "


@pytest.mark.skipif(not has_ffmpeg, reason="ffmpeg 없음")
def test_real_extract_with_small_sample(client, monkeypatch):
    """진짜 ffmpeg로 작은 견본 소리를 뽑는다. 인식은 별도 프로세스 자리(clip recognize)를 바꿔 끼워 16kHz 모노 wav를 받는지 본다."""
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"], per_char=0.05, gap=0.1)
    got = {}

    def fake_recognize(wav: Path, timeout: float):
        with wave.open(str(wav), "rb") as source:
            got["rate"], got["channels"] = source.getframerate(), source.getnchannels()
        return words, "", 123.0

    monkeypatch.setattr(clip_voice, "recognize", fake_recognize)
    sf = _upload(client, sf, _wav(end + 0.2))
    sf = _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED, row.error
    assert got == {"rate": 16000, "channels": 1}
    raw = row.options["voice"]["raw"]  # 받은 그대로의 소리는 남기고, 쓰는 것은 빠르기를 맞춘 소리(#147)
    assert raw["seconds"] == pytest.approx(end + 0.2, abs=0.1) and raw["words"] == words and (_root() / raw["path"]).is_file()
    assert [w[0] for w in row.voice_words] == [w[0] for w in words] and row.voice_words[-1][2] <= row.voice_seconds
    assert (_root() / row.voice_path).read_bytes()[4:8] == b"ftyp"
    assert not list((_root() / row.voice_path).parent.glob("*.wav"))  # 인식용 wav·원본 wav는 남지 않는다
    assert row.options["voice"]["matched"] > 0.95


def test_mismatch_warns_once_then_renders(client, monkeypatch):
    """녹음이 대본과 많이 다르면 voice_wait로 돌아가 경고. 다시 [영상 만들기]를 누르면 그 목소리로 그대로 만든다."""
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"], wrong=True)
    _fake_process(monkeypatch, words, end)
    sf = _act(client, _upload(client, sf), "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "대본과 많이 달라요" in row.error
    assert row.script_approved_at is not None and row.voice_path  # 승인 ②·처리한 소리는 그대로
    assert row.options["voice"]["warned"] == row.voice_path and row.options["voice"]["matched"] < voice.WARN_BELOW
    assert all(scene["seconds"] > 0 for scene in row.scenes)

    sf = _act(client, _get(client, sf["id"]), "render")
    assert sf["error"] == ""
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and row.error == ""
    assert "대본과 많이 달라요" in row.options["voice"]["warning"]  # 화면이 계속 보여 줄 수 있게 남긴다

    # 새로 올리면 경고를 다시 본다
    _set(sf["id"], status=models.SF_VOICE_WAIT)
    sf = _upload(client, _get(client, sf["id"]))
    assert "warned" not in sf["options"]["voice"] and not sf["has_voice"]
    assert not (_root() / row.voice_path).exists()  # 예전 소리는 지운다
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    assert _row(sf["id"]).status == models.SF_VOICE_WAIT


def test_recognizer_missing_gives_rough_timing_without_warning(client, monkeypatch):
    sf = _to_voice_wait(client)
    _fake_process(monkeypatch, None, 30.0, note="서버에 음성 인식이 아직 없어 타이밍을 대략 맞췄어요.")
    sf = _act(client, _upload(client, sf), "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED
    options = row.options["voice"]
    assert options["approx"] is True and options["warning"] == "" and "대략" in options["note"]
    assert row.voice_words is None
    assert sum(scene["seconds"] for scene in row.scenes) == pytest.approx(30.5, abs=0.02)  # 목소리 길이를 글자 비율로


def test_long_voice_note(client, monkeypatch):
    sf = _to_voice_wait(client)
    _fake_process(monkeypatch, None, 75.0)
    _act(client, _upload(client, sf), "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and "75초" in row.options["voice"]["note"]


def test_processing_failure_goes_back_and_asks_again(client, monkeypatch):
    sf = _to_voice_wait(client)

    def broken(src, m4a):
        raise voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요.")

    monkeypatch.setattr(voice, "process", broken)
    sf = _upload(client, sf)
    source = sf["options"]["voice"]["source"]
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "소리를 뽑지 못했어요" in row.error
    assert "source" not in row.options["voice"] and not (_root() / source).exists()
    response = _act(client, _get(client, sf["id"]), "render", 409)
    assert "목소리를 맡기거나" in response["detail"]


def test_missing_source_file_is_reported(client, monkeypatch):
    sf = _to_voice_wait(client)
    sf = _upload(client, sf)
    (_root() / sf["options"]["voice"]["source"]).unlink()
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "다시 맡겨" in row.error


# ---------- 목소리 없이·AI 음성 ----------

def test_no_voice_paces_scenes_by_text(client):
    sf = _to_voice_wait(client)
    sf = _upload(client, sf)
    response = _act(client, sf, "render", 409, voice_mode="none")
    assert "먼저 빼" in response["detail"]
    response = client.delete(f"/api/shortforms/{sf['id']}/voice", params={"base_updated_at": "2000-01-01T00:00:00+00:00"})
    assert response.status_code == 409  # 덮어쓰기 방지
    response = client.delete(f"/api/shortforms/{sf['id']}/voice")
    assert response.status_code == 200, response.text
    sf = response.json()
    assert not list((_root() / "shortforms" / str(sf["id"]) / "voice").glob("*"))
    assert "source" not in sf["options"]["voice"]
    sf = _act(client, sf, "render", voice_mode="none")
    assert sf["options"]["voice"]["mode"] == "none"
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and not row.voice_path and row.voice_words is None
    slow = [round(p * style_explain.SLOW, 2) for p in voice.paced_seconds(row.scenes)]  # 읽는 속도 × 1.2(이슈 #94)
    assert [scene["seconds"] for scene in row.scenes] == slow
    assert all(scene["seconds"] >= 1.5 for scene in row.scenes)


def test_ai_voice_off_shows_reason_and_fake_sets_scene_seconds(client):
    sf = _to_voice_wait(client)
    assert "AI 음성" in _act(client, sf, "render", 409, voice_mode="ai")["detail"]  # 제공자 none: 까닭 표시
    get_settings().shortform_tts_provider = "fake"
    sf = _act(client, sf, "render", voice_mode="ai")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and row.voice_path.endswith(".wav")
    assert sum(scene["seconds"] for scene in row.scenes) >= row.voice_seconds + 0.5 - 0.02  # 목소리 끝 + 여유(마지막 장면 하한)
    assert row.options["voice"]["approx"] is True and row.options["voice"]["warning"] == ""
    response = client.get(f"/api/shortforms/{sf['id']}/voice/file")
    assert response.status_code == 200 and response.headers["content-type"] == "audio/wav"


# ---------- 상태 ----------

def test_voice_locked_while_busy_and_final_review_goes_back(client, monkeypatch):
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"])
    _fake_process(monkeypatch, words, end)
    sf = _act(client, _upload(client, sf), "render")
    _upload(client, sf, expect=409)  # 목소리 대기 중
    assert client.delete(f"/api/shortforms/{sf['id']}/voice").status_code == 409
    monkeypatch.setattr(jobs, "render_video", lambda data: ("shortforms/x/video.mp4", 30.0))
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    sf = _get(client, sf["id"])
    old_voice = _row(sf["id"]).voice_path
    sf = _upload(client, sf)  # 영상 확인 중에 바꾸면 그림·목소리 고르기로(만든 영상은 예전 목소리 것)
    assert sf["status"] == models.SF_VOICE_WAIT and sf["final_approved_at"] is None and sf["script_approved_at"]
    assert (_root() / old_voice).exists()  # [돌아가기 취소]로 돌아올 수 있게 새 영상이 나올 때까지 둔다(#145)
    _act(client, _get(client, sf["id"]), "cancel")
    assert not (_root() / old_voice).exists()
    _upload(client, _get(client, sf["id"]), expect=409)


def test_voice_file_visible_to_others(client, monkeypatch):
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"])
    _fake_process(monkeypatch, words, end)
    _act(client, _upload(client, sf), "render")
    assert worker.process_shortform() is True
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "sfvoiceother"))
        if user is None:
            user = models.User(username="sfvoiceother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        other_id = user.id
    _set(sf["id"], owner_id=other_id)
    assert client.get(f"/api/shortforms/{sf['id']}/voice/file").status_code == 200


# ---------- 검토에서 찾은 것(되풀이 막기) ----------

def test_long_voice_note_not_repeated_after_warning(client, monkeypatch):
    """경고 뒤 다시 [영상 만들기]를 눌러도 알림이 겹쳐 붙지 않는다."""
    sf = _to_voice_wait(client)
    words, _ = _heard(sf["scenes"], wrong=True)
    _fake_process(monkeypatch, words, 75.0, note="알림 하나.")
    _act(client, _upload(client, sf), "render")
    assert worker.process_shortform() is True
    assert _row(sf["id"]).status == models.SF_VOICE_WAIT
    for _ in range(2):
        _set(sf["id"], status=models.SF_VOICE_WAIT)
        _act(client, _get(client, sf["id"]), "render")
        assert worker.process_shortform() is True
        note = _row(sf["id"]).options["voice"]["note"]
        assert note.count("75초") == 1 and note.count("알림 하나.") == 1


def test_dropped_result_keeps_source_and_cleans_up(client, monkeypatch):
    """목소리를 맞추는 사이 되돌리면 워커 결과를 버린다: 올린 원본은 남아 다시 처리할 수 있고, 뽑아 둔 소리는 바로 지운다(#145)."""
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"])
    inner = _fake_process(monkeypatch, words, end)
    fake = voice.process

    def back_while_working(src, m4a):
        result = fake(src, m4a)
        _set(sf["id"], status=models.SF_VOICE_WAIT)  # 사용자가 [되돌리기]를 누른 셈
        return result

    monkeypatch.setattr(voice, "process", back_while_working)
    sf = _upload(client, sf)
    source = sf["options"]["voice"]["source"]
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and not row.voice_path and row.options["voice"]["source"] == source
    assert (_root() / source).is_file() and not (_root() / voice.output_for(source)).exists()
    assert inner["src"] == _root() / source

    response = client.delete(f"/api/shortforms/{sf['id']}/voice")
    assert response.status_code == 200, response.text
    assert not list((_root() / "shortforms" / str(sf["id"]) / "voice").glob("*"))


def test_upload_before_voice_stage_keeps_status_and_error(client):
    response = client.post("/api/shortforms", json={"seed": "육교"})
    sf = response.json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    _set(sf["id"], error="조사 까닭")
    sf = _upload(client, _get(client, sf["id"]))
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["error"] == "조사 까닭"
    assert sf["options"]["voice"]["source"]


def test_ai_voice_never_throws_away_an_uploaded_voice(client, monkeypatch):
    """올린 목소리는 사람이 뺀 뒤에만 AI 음성으로 바꿀 수 있다(#145)."""
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"])
    _fake_process(monkeypatch, words, end)
    _act(client, _upload(client, sf), "render")
    assert worker.process_shortform() is True
    uploaded = _row(sf["id"]).voice_path
    _set(sf["id"], status=models.SF_VOICE_WAIT)
    sf = _upload(client, _get(client, sf["id"]))  # 처리 전 원본도 하나 남긴 채
    pending = sf["options"]["voice"]["source"]
    get_settings().shortform_tts_provider = "fake"
    _act(client, sf, "render", 409, voice_mode="ai")
    assert (_root() / pending).exists()
    assert client.delete(f"/api/shortforms/{sf['id']}/voice").status_code == 200
    _act(client, _get(client, sf["id"]), "render", voice_mode="ai")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and row.voice_path.endswith(".wav")
    assert "source" not in row.options["voice"]
    assert not (_root() / uploaded).exists() and not (_root() / pending).exists()
