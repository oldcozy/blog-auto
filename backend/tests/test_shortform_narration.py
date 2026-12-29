"""숏폼 목소리 먼저(이슈 #122): 대본 승인 → 뮤즈가 소리만 먼저 → 검사·자동 다시 부탁 → 영상이 목소리에 맞춰짐.

가짜 뮤즈(피드를 읽고 시험용 소리를 올림)와 가짜 인식기(시험용 소리의 낱말 시각)로 워커까지 돌린다. 실제 뮤즈·인식기는 부르지 않는다.
시험용 소리는 말하는 동안 삐 소리, 쉬는 동안 무음이라 침묵·길이 검사는 실제 ffmpeg로 돈다.
"""

import array
import io
import json
import math
import subprocess
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event

from app import models, muse, muse_results, muse_spec, worker
from app.clips import render as clip_render
from app.clips import scenes as clip_scenes
from app.clips import voice as clip_voice
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, limits, narration, providers, voice
from tests.test_accounts import accounts  # noqa: F401
from tests.test_muse_feed import bearer, feed, get_media, make_token, media_path, muse_env  # noqa: F401
from tests.test_muse_results import env, needs_ffmpeg  # noqa: F401
from tests.test_muse_shortform import row, set_sf, sf_env, video_file, view  # noqa: F401

TEXTS = [
    "바나나는 / ==베리==예요",
    "식물학에서는 / 씨방 하나가 자라 / 과육이 된 열매를 / 모두 베리라고 불러요. 그래서 / 포도와 토마토도 베리예요",
    "딸기는 / 베리가 아니에요. 씨가 / 겉에 있거든요",
    "오늘도 하나 배웠어요",
]
SPOKEN = [1.5, 8.0, 3.6, 1.8]  # 장면마다 말하는 시간(초)
PAUSE = 0.4
RATE = 16000


def scenes(texts=TEXTS):
    return [{"n": n, "text": text, "seconds": 2.5, "visual": {"kind": "card", "text": f"장면 {n}"}} for n, text in enumerate(texts, 1)]


def recording(spoken=SPOKEN, pause=PAUSE, texts=TEXTS, hole=None):
    """(wav 바이트, 낱말 시각). hole=(장면 자리, 초)면 그 장면 첫 낱말 뒤에 무음을 넣는다."""
    samples, words, at = array.array("h"), [], 0.0

    def put(seconds, loud):
        nonlocal at
        start = len(samples)
        for i in range(int(seconds * RATE)):
            samples.append(int(9000 * math.sin(2 * math.pi * 220 * (start + i) / RATE)) if loud else 0)
        at += seconds

    for index, (text, seconds) in enumerate(zip(texts, spoken)):
        tokens = clip_scenes.plain_text(text).split()
        total = sum(clip_scenes.syllables(token) for token in tokens)
        for k, token in enumerate(tokens):
            length = seconds * clip_scenes.syllables(token) / total
            words.append([token, at, at + length])
            put(length, True)
            if hole and hole[0] == index and k == 0:
                put(hole[1], False)
        put(pause, False)
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(samples.tobytes())
    return out.getvalue(), words


def misread(**extra):
    """대본과 다른 말을 읽은 목소리: 다시 맡기는 까닭(빠르기·긴 쉼은 우리가 맞추므로 다시 맡기지 않는다, #147)."""
    audio, words = recording(**extra)
    return audio, [["전혀", *words[0][1:]], ["다른말", *words[1][1:]]]


def convert(data: bytes, tmp_path: Path, ext: str, *args: str) -> bytes:
    source, target = tmp_path / "in.wav", tmp_path / f"out.{ext}"
    source.write_bytes(data)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(source), *args, str(target)], check=True)
    return target.read_bytes()


@pytest.fixture
def heard(monkeypatch):
    """가짜 인식기가 돌려줄 (낱말, 알림). words가 None이면 인식기가 없는 서버."""
    state = {"words": None, "note": "", "before": None}

    def recognize(wav, timeout):
        if state["before"]:
            action, state["before"] = state["before"], None
            action()
        return state["words"], state["note"], 0.0

    monkeypatch.setattr(clip_voice, "recognize", recognize)
    return state


def make(owner_id: int, status=models.SF_VOICE_WAIT, **fields) -> int:
    with SessionLocal() as session:
        sf = models.Shortform(owner_id=owner_id, status=status, seed="베리", topic="바나나는 베리", title="바나나가 베리라고?",
                              scenes=scenes(), options={"voice": {"mode": "upload"}}, **fields)
        sf.topic_approved_at = muse._now()
        if status != models.SF_SCRIPT_REVIEW:
            sf.script_approved_at = muse._now()
        session.add(sf)
        session.commit()
        return sf.id


def post(client, sf_id: int, action: str, expect=200, **data) -> dict:
    body = {"base_updated_at": view(client, sf_id)["updated_at"], **data}
    response = client.post(f"/api/shortforms/{sf_id}/{action}", json=body)
    assert response.status_code == expect, response.text
    return response.json()


def upload(token, request_id, data: bytes, field="narration", name="SECRET.wav"):
    with TestClient(app) as muse_client:
        return muse_client.post("/api/muse/results", data={"request_id": str(request_id)}, files={field: (name, data)},
                                headers=bearer(token))


def take(token) -> dict:
    items = feed(token).json()["items"]
    assert len(items) == 1, items
    return items[0]


def sf_row(sf_id: int) -> models.Shortform:
    with SessionLocal() as session:
        return session.get(models.Shortform, sf_id)


def files(folder: str) -> list[str]:
    root = Path(get_settings().upload_dir)
    return sorted(p.relative_to(root).as_posix() for p in (root / folder).rglob("*") if p.is_file())


def start(client, ids, **kwargs) -> tuple[str, int, dict]:
    token, sf_id = make_token(client), make(ids[0], **kwargs)
    post(client, sf_id, "narration")
    return token, sf_id, take(token)


# ---------------------------------------------------------------- 끝까지

@needs_ffmpeg
def test_approve_entrust_bad_retry_good_then_video_follows_voice(sf_env, heard, tmp_path, monkeypatch):
    """승인하며 맡김 → 나쁜 결과 → 자동 다시 부탁 → 좋은 결과(그림 만드는 중에 도착) → [영상 만들기] → 목소리 길이의 영상."""
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")
    a, _, ids = sf_env
    monkeypatch.setattr("app.shortform.review.script_blockers", lambda sf: [])
    token, sf_id = make_token(a), make(ids[0], status=models.SF_SCRIPT_REVIEW)
    assert view(a, sf_id)["narration"]["auto_default"] is False
    out = post(a, sf_id, "approve-script", muse_narration=True)
    assert out["status"] == models.SF_ASSETS_QUEUED and out["narration"]["state"] == "waiting"

    first = take(token)
    assert view(a, sf_id)["narration"]["state"] == "making"
    fast, heard["words"] = misread()
    assert upload(token, first["id"], fast).status_code == 200
    assert view(a, sf_id)["narration"]["state"] == "checking"
    assert worker.process_narration() is True
    shown = view(a, sf_id)
    assert shown["status"] == models.SF_ASSETS_QUEUED and not shown["has_voice"]
    assert shown["narration"]["state"] == "retrying" and shown["narration"]["attempt"] == 2
    second = take(token)
    assert second["id"] != first["id"] and second["attempt"] == 2 and second["voice"] == first["voice"]
    assert "대본 낱말 그대로" in second["previous_issues"][0]["issue"]
    assert upload(token, first["id"], fast).status_code == 404  # 닫힌 앞 요청

    good, words = recording()
    heard["words"] = words
    set_sf(sf_id, status=models.SF_ASSETS_WORKING)  # 그림을 그리는 중에 와도 검사하고 꽂는다
    assert upload(token, second["id"], convert(good, tmp_path, "mp3"), name="a.bin").status_code == 200
    assert worker.process_narration() is True and worker.process_narration() is False
    shown = view(a, sf_id)
    assert shown["status"] == models.SF_ASSETS_WORKING  # 그림 단계는 그대로
    assert shown["narration"]["state"] == "accepted" and shown["narration"]["candidate"]["in_use"]
    lengths = [v["scene_seconds"] for v in shown["visuals"]]
    tempo = sf_row(sf_id).options["voice"]["pace"]["tempo"]
    assert 1.1 < tempo < 1.3  # 쉼을 넣어 초당 4.7음절로 읽어 5.5에 맞췄다(#147)
    assert lengths[0] == pytest.approx(1.82 / tempo, abs=0.1) and lengths[1] == pytest.approx(8.4 / tempo, abs=0.1)
    assert files(f"muse/{first['id']}") == []  # 나쁜 소리는 버렸다

    set_sf(sf_id, status=models.SF_ASSETS_QUEUED)
    while sf_row(sf_id).status != models.SF_VOICE_WAIT:
        assert worker.process_shortform() is True
    before = sf_row(sf_id).voice_path
    post(a, sf_id, "render", voice_mode="upload")
    while sf_row(sf_id).status != models.SF_FINAL_REVIEW:
        assert worker.process_shortform() is True
    done = sf_row(sf_id)
    assert done.error == "" and done.voice_path == before
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json",
         str(Path(get_settings().upload_dir) / done.video_path)], capture_output=True, text=True, check=True).stdout)
    assert {s["codec_type"] for s in probe["streams"]} == {"video", "audio"}
    assert float(probe["format"]["duration"]) == pytest.approx(sum(s["seconds"] for s in done.scenes), abs=0.2)
    assert float(probe["format"]["duration"]) == pytest.approx(done.voice_seconds + 0.5, abs=0.3)
    assert view(a, make(ids[0], status=models.SF_SCRIPT_REVIEW))["narration"]["auto_default"] is True  # 지난 선택을 따른다


@needs_ffmpeg
def test_three_bad_attempts_keep_best_and_ask_human(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    asked = [item["id"]]
    for attempt, right in enumerate((0, 3, 0), start=1):  # 두 번째가 조금 낫다(대본 낱말 몇 개는 맞다)
        audio, said = recording()
        heard["words"] = said[:right] + misread()[1]
        assert upload(token, asked[-1], audio).status_code == 200
        assert worker.process_narration() is True
        if attempt < 3:
            asked.append(take(token)["id"])
    assert feed(token).json()["items"] == []  # 네 번째 부탁은 없다
    shown = view(a, sf_id)["narration"]
    assert shown["state"] == "needs_human" and shown["candidate"]["request_id"] == asked[1]
    assert len(shown["candidate"]["issues"]) == 1 and "대본 낱말 그대로" in shown["candidate"]["issues"][0]["issue"]
    assert not view(a, sf_id)["has_voice"]
    assert files(f"muse/{asked[0]}") == files(f"muse/{asked[2]}") == [] and len(files(f"muse/{asked[1]}")) == 2
    used = post(a, sf_id, "narration/use")
    assert used["has_voice"] and used["narration"]["candidate"]["in_use"]


# ---------------------------------------------------------------- 피드·예전 요청

def test_feed_item_has_script_and_no_video(sf_env):
    a, _, ids = sf_env
    _, sf_id, item = start(a, ids)
    assert item["kind"] == "narration" and item["outputs"] == ["narration"] and item["voice"] == "resonant-male"
    assert "video" not in item and item["media"] == [] and item["attempt"] == 1 and item["previous_issues"] == []
    assert "==" not in item["script"] and " / " not in item["script"]
    assert [s["n"] for s in item["scenes"]] == [1, 2, 3, 4]
    assert all(item["script"][s["script_from"]:s["script_until"]] == s["narration"] for s in item["scenes"])
    total = item["total_seconds"]
    assert 0 < total["min"] < total["max"] < total["limit"] == muse_results.MAX_SECONDS == voice.MAX_SECONDS
    assert not any("60초" in line for line in [item["instructions"], *item["reading"]])
    assert view(a, sf_id)["muse_voice"]["request"] is None  # 예전 목소리 입히기 칸에는 안 섞인다


VOICE_KEYS = {"id", "title", "body_text", "place", "store_name", "store_address", "media", "request_note", "created_at", "kind",
              "follow", "instructions", "outputs", "voice", "video", "total_seconds", "script", "scenes", "source"}


def test_old_voice_request_is_unchanged_and_shares_one_open_slot(sf_env):
    a, _, ids = sf_env
    token = make_token(a)
    sf_id = make(ids[0], status=models.SF_FINAL_REVIEW, video_seconds=10.0)
    set_sf(sf_id, video_path=video_file(sf_id))
    post(a, sf_id, "muse-voice")
    item = take(token)
    assert set(item) == VOICE_KEYS and item["kind"] == "voice" and item["outputs"] == ["with_voice"]
    assert item["instructions"] == f"{muse_spec.VOICE_INSTRUCTIONS}. {muse_spec.SHORTFORM_VOICE_NOTE}"
    assert get_media(media_path(item["video"]["url"]), token).status_code == 200
    assert upload(token, item["id"], b"x" * 100).status_code == 422  # 목소리 먼저 칸은 이 요청에 안 맞는다
    post(a, sf_id, "reopen-visual")
    assert "열려 있어요" in post(a, sf_id, "narration", 409)["detail"]
    assert a.post(f"/api/muse/requests/{item['id']}/cancel").status_code == 200
    post(a, sf_id, "narration")
    set_sf(sf_id, status=models.SF_FINAL_REVIEW, video_path=video_file(sf_id))
    assert "맡긴 목소리 요청" in post(a, sf_id, "muse-voice", 409)["detail"]


# ---------------------------------------------------------------- 결과 받기

@needs_ffmpeg
def test_results_check_real_content(sf_env, tmp_path):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, _ = recording()
    silent_video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-pix_fmt", "yuv420p",
                    str(silent_video)], check=True)
    assert upload(token, item["id"], silent_video.read_bytes(), name="a.m4a").status_code == 422
    assert upload(token, item["id"], b"#EXTM3U\n/etc/passwd\n" * 20, name="a.mp3").status_code == 422
    assert upload(token, item["id"], audio, field="with_voice").status_code == 422
    assert upload("x" * 43, item["id"], audio).status_code == 401
    assert row(item["id"]).status == models.MUSE_TAKEN and files(f"muse/{item['id']}") == [] and files("muse/.incoming") == []
    with_picture = ["-f", "lavfi", "-i", "color=c=red:s=64x64:r=5", "-shortest", "-pix_fmt", "yuv420p"]
    for ext, args in (("m4a", []), ("mp3", []), ("mp4", with_picture), ("wav", [])):
        response = upload(token, item["id"], convert(audio, tmp_path, ext, *args), name="nope.txt")
        assert response.status_code == 200, (ext, response.text)
        kept = files(f"muse/{item['id']}")
        assert len(kept) == 1 and kept[0].endswith(f".{ext}")  # 바꾼 파일은 지운다
    result_id = response.json()["id"]
    assert a.get(f"/api/muse/results/{result_id}/file").headers["content-type"].startswith("audio/")


def test_other_account_cannot_touch(sf_env):
    a, b, ids = sf_env
    _, sf_id, item = start(a, ids)
    other = make_token(b)
    assert upload(other, item["id"], b"x" * 100).status_code == 404
    assert view(b, sf_id)["narration"] is None
    for action in ("narration", "narration/cancel", "narration/use"):
        assert b.post(f"/api/shortforms/{sf_id}/{action}", json={}).status_code == 403


# ---------------------------------------------------------------- 겹침·낡음

@pytest.mark.parametrize("change", ["edit", "edit_and_approve", "topic"])  # 대본 단계에 다녀오기만 한 것은 낡지 않는다(#136)
@needs_ffmpeg
def test_script_change_makes_request_stale(sf_env, heard, monkeypatch, change):
    a, _, ids = sf_env
    monkeypatch.setattr("app.shortform.review.script_blockers", lambda sf: [])
    token, sf_id = make_token(a), make(ids[0])
    post(a, sf_id, "narration")
    taken = take(token)["id"]
    if change == "topic":
        post(a, sf_id, "back", to="topic")
    else:
        post(a, sf_id, "scenes/1/text", text="바나나도 베리예요")
        if change == "edit_and_approve":
            post(a, sf_id, "approve-script")
    audio, heard["words"] = recording()
    assert upload(token, taken, audio).status_code == 404
    assert view(a, sf_id)["narration"]["state"] == "stale" and files("muse") == []
    with SessionLocal() as session:  # 아직 안 가져간 것이면 피드에서 빠진다
        session.get(models.MuseRequest, taken).status = models.MUSE_WAITING
        session.commit()
    assert feed(token).json()["items"] == []
    assert row(taken).status == models.MUSE_CANCELLED


@needs_ffmpeg
def test_script_edit_during_check_drops_result(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200
    heard["before"] = lambda: post(a, sf_id, "scenes/1/text", text="바나나도 베리예요")
    assert worker.process_narration() is True
    assert not view(a, sf_id)["has_voice"] and row(item["id"]).status == models.MUSE_CANCELLED
    assert files(f"muse/{item['id']}") == [] and files(f"shortforms/{sf_id}") == []


def test_stale_request_muse_already_took_does_not_block_new_one(sf_env, monkeypatch):
    """뮤즈가 가져간 뒤 대본을 고쳐 다시 승인: 낡은 요청을 닫고 새로 맡겨진다(예전엔 409로 영영 막혔다)."""
    a, _, ids = sf_env
    monkeypatch.setattr("app.shortform.review.script_blockers", lambda sf: [])
    token, sf_id, item = start(a, ids)
    post(a, sf_id, "scenes/1/text", text="바나나도 베리예요")
    out = post(a, sf_id, "approve-script", muse_narration=True)["narration"]
    assert out["entrust_note"] == "" and out["state"] == "waiting" and out["request_id"] != item["id"]
    assert row(item["id"]).status == models.MUSE_CANCELLED
    assert take(token)["scenes"][0]["narration"] == "바나나도 베리예요"
    post(a, sf_id, "scenes/1/text", text="바나나는 베리일까요")  # 버튼으로 다시 맡기는 길도 같다
    post(a, sf_id, "approve-script")
    assert view(a, sf_id)["narration"]["state"] == "stale"
    assert post(a, sf_id, "narration")["narration"]["state"] == "waiting"


def test_finished_episode_can_still_use_old_voice_request(sf_env):
    """목소리 먼저를 기다리지 않고 완성한 편: 남은 요청이 예전 [목소리 입히기]를 막지 않는다."""
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    set_sf(sf_id, status=models.SF_FINAL_REVIEW, video_path=video_file(sf_id), video_seconds=9.0)
    post(a, sf_id, "muse-voice", 409)  # 아직 확인 중이면 쓸 수 있는 요청이라 취소가 먼저다
    set_sf(sf_id, status=models.SF_APPROVED)
    post(a, sf_id, "muse-voice")
    assert row(item["id"]).status == models.MUSE_CANCELLED and take(token)["kind"] == "voice"


@needs_ffmpeg
def test_bad_late_result_is_not_asked_again_after_video(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = misread()
    assert upload(token, item["id"], audio).status_code == 200
    set_sf(sf_id, status=models.SF_FINAL_REVIEW, video_path=video_file(sf_id), video_seconds=9.0)
    assert worker.process_narration() is True
    shown = view(a, sf_id)["narration"]
    assert shown["state"] == "needs_human" and "다시 부탁하지 않았어요" in shown["note"] and feed(token).json()["items"] == []


@needs_ffmpeg
def test_check_of_replaced_request_is_dropped(sf_env, heard):
    """검사 중에 더 새로운 요청이 생겼으면(경합) 앞 요청의 소리는 꽂지 않는다."""
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200

    def newer():
        with SessionLocal() as session:
            old = session.get(models.MuseRequest, item["id"])
            session.add(models.MuseRequest(post_id=None, shortform_id=sf_id, owner_id=old.owner_id, status=models.MUSE_WAITING,
                                           note="", spec={**old.spec, "chain": 0}))
            session.commit()

    heard["before"] = newer
    assert worker.process_narration() is True
    assert not view(a, sf_id)["has_voice"] and row(item["id"]).status == models.MUSE_CANCELLED
    assert files(f"muse/{item['id']}") == [] and files(f"shortforms/{sf_id}") == []


@needs_ffmpeg
def test_ai_voice_after_muse_voice_is_not_overwritten(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.status = models.SF_VOICE_WORKING
        jobs.VoiceStep().save(session, sf, jobs.VoiceJob("ai", "x", ""), providers.VoiceResult(
            data=b"AI", ext="wav", seconds=9.0, provider="fake", model="m", unit="s", cost_usd=0.1))
        sf.status = models.SF_VOICE_WAIT
        session.commit()
        ai = sf.voice_path
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    assert sf_row(sf_id).voice_path == ai and (Path(get_settings().upload_dir) / ai).is_file()
    assert not view(a, sf_id)["narration"]["candidate"]["in_use"]


@pytest.mark.parametrize("status", [models.SF_FINAL_REVIEW, models.SF_APPROVED, models.SF_CANCELLED, models.SF_RENDERING,
                                    models.SF_VOICE_QUEUED])
@needs_ffmpeg
def test_late_result_never_touches_video_or_approval(sf_env, heard, status):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200
    set_sf(sf_id, status=status, video_path=video_file(sf_id), video_seconds=9.0, final_approved_at=muse._now())
    before = {c.name: getattr(sf_row(sf_id), c.name) for c in models.Shortform.__table__.columns}
    assert worker.process_narration() is True
    assert {c.name: getattr(sf_row(sf_id), c.name) for c in models.Shortform.__table__.columns} == before
    if status == models.SF_FINAL_REVIEW:
        shown = view(a, sf_id)["narration"]
        assert shown["state"] == "accepted" and not shown["candidate"]["in_use"] and not shown["candidate"]["can_use"]
        post(a, sf_id, "narration/use", 409)
        post(a, sf_id, "reopen-visual")  # 되돌린 뒤에는 쓸 수 있다
        assert post(a, sf_id, "narration/use")["has_voice"]


@pytest.mark.parametrize("processed", [True, False])
@needs_ffmpeg
def test_uploaded_voice_is_not_overwritten_until_user_picks(sf_env, heard, processed):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    mine = f"shortforms/{sf_id}/voice/src-mine.m4a"
    path = Path(get_settings().upload_dir) / mine
    path.parent.mkdir(parents=True)
    path.write_bytes(b"mine")
    if processed:
        set_sf(sf_id, voice_path=mine, voice_seconds=9.0)
    else:
        set_sf(sf_id, options={"voice": {"mode": "upload", "source": mine}})
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200
    assert worker.process_narration() is True
    kept = sf_row(sf_id)
    assert path.is_file() and (kept.voice_path == mine if processed else jobs.pending_voice(kept) == mine)
    shown = view(a, sf_id)["narration"]
    assert shown["state"] == "accepted" and shown["candidate"]["replaces_upload"] and "직접 올린" in shown["candidate"]["blocked"]
    used = post(a, sf_id, "narration/use")
    assert used["narration"]["candidate"]["in_use"] and not path.exists() and not jobs.pending_voice(sf_row(sf_id))


@needs_ffmpeg
def test_duplicate_results_leave_one_voice(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    for _ in range(2):  # 검사 전에 두 번
        assert upload(token, item["id"], audio).status_code == 200
    heard["before"] = lambda: upload(token, item["id"], audio)  # 검사 중에 한 번 더: 그 검사는 버리고 새 파일을 검사한다
    assert worker.process_narration() is True
    assert row(item["id"]).status == models.MUSE_RECEIVED and not view(a, sf_id)["has_voice"]
    assert worker.process_narration() is True and worker.process_narration() is False
    assert upload(token, item["id"], audio).status_code == 200  # 꽂은 뒤 또 와도 하나
    assert worker.process_narration() is True
    assert view(a, sf_id)["narration"]["candidate"]["in_use"]
    now = sf_row(sf_id)
    assert sorted(files(f"shortforms/{sf_id}")) == sorted([now.voice_path, now.options["voice"]["raw"]["path"]])  # 맞춘 소리와 받은 원본(#147)
    assert len(files(f"muse/{item['id']}")) == 2  # 받은 원본과 검사 소리 하나씩


@pytest.mark.parametrize("what", ["cancel", "delete_request", "delete_shortform"])
@needs_ffmpeg
def test_cancel_or_delete_during_check(sf_env, heard, what):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200

    def act():
        if what == "cancel":
            assert a.post(f"/api/shortforms/{sf_id}/narration/cancel").status_code == 200
        else:
            url = f"/api/muse/requests/{item['id']}" if what == "delete_request" else f"/api/shortforms/{sf_id}"
            assert a.delete(url).status_code == 204

    heard["before"] = act
    assert worker.process_narration() is True and worker.process_narration() is False
    assert files("muse") == [] and files("shortforms") == []
    assert upload(token, item["id"], audio).status_code == 404


@needs_ffmpeg
def test_worker_crash_is_rechecked_and_failed_save_leaves_nothing(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200
    assert narration.claim_next() == item["id"]  # 여기서 워커가 죽음
    leftover = Path(get_settings().upload_dir) / f"muse/{item['id']}/heard-dead.m4a"
    leftover.write_bytes(b"half")
    worker.recover_interrupted()
    assert worker.process_narration() is True
    assert view(a, sf_id)["narration"]["state"] == "accepted" and not leftover.exists()

    assert upload(token, item["id"], audio).status_code == 200
    voice_before = sf_row(sf_id).voice_path
    kept = files("shortforms")

    def explode(session):
        if any(isinstance(obj, models.Shortform) for obj in session.dirty):
            raise RuntimeError("DB 끊김")

    event.listen(SessionLocal, "before_commit", explode)
    try:
        assert worker.process_narration() is True
    finally:
        event.remove(SessionLocal, "before_commit", explode)
    assert sf_row(sf_id).voice_path == voice_before and files("shortforms") == kept
    assert view(a, sf_id)["narration"]["state"] == "needs_human"


def test_entrust_rules(sf_env):
    a, _, ids = sf_env
    sf_id = make(ids[0])
    assert "뮤즈 연결 안 됨" in post(a, sf_id, "narration", 409)["detail"]
    token = make_token(a)
    post(a, sf_id, "narration", 400, voice="nobody")
    first = post(a, sf_id, "narration")["narration"]["request_id"]
    second = post(a, sf_id, "narration", voice="deep-narrator")["narration"]["request_id"]
    assert row(first).status == models.MUSE_CANCELLED and take(token)["id"] == second
    post(a, sf_id, "narration", 409)  # 뮤즈가 가져갔다
    assert a.post(f"/api/muse/requests/{second}/resend").status_code == 409
    assert a.post(f"/api/shortforms/{sf_id}/narration/cancel").json()["narration"]["state"] == "cancelled"
    assert a.post(f"/api/shortforms/{sf_id}/narration/cancel").status_code == 409
    for status in (models.SF_SCRIPT_REVIEW, models.SF_RENDERING, models.SF_FINAL_REVIEW, models.SF_APPROVED, models.SF_CANCELLED):
        set_sf(sf_id, status=status)
        post(a, sf_id, "narration", 409)
    for status in (models.SF_ASSETS_QUEUED, models.SF_ASSETS_WORKING):
        set_sf(sf_id, status=status)
        post(a, sf_id, "narration")


def test_approval_stands_when_entrust_fails(sf_env, monkeypatch):
    a, _, ids = sf_env
    monkeypatch.setattr("app.shortform.review.script_blockers", lambda sf: [])
    sf_id = make(ids[0], status=models.SF_SCRIPT_REVIEW)
    out = post(a, sf_id, "approve-script", muse_narration=True)  # 열쇠가 없다
    assert out["status"] == models.SF_ASSETS_QUEUED and out["script_approved_at"]
    assert "뮤즈 연결 안 됨" in out["narration"]["entrust_note"] and out["narration"]["state"] == "none"
    make_token(a)
    assert post(a, sf_id, "narration")["narration"]["entrust_note"] == ""


# ---------------------------------------------------------------- 검사 기준

@needs_ffmpeg
def test_no_recognizer_accepts_on_length_without_retry(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    heard["note"] = "음성 인식에 실패해 타이밍을 대략 맞췄어요."
    assert upload(token, item["id"], recording()[0]).status_code == 200
    assert worker.process_narration() is True
    shown = view(a, sf_id)
    assert shown["narration"]["state"] == "accepted" and "인식에 실패" in shown["narration"]["note"] and shown["has_voice"]
    long, _ = recording([s * 5 for s in SPOKEN])  # 60초를 넘어도 받는다(알림만)
    assert upload(token, item["id"], long).status_code == 200
    assert worker.process_narration() is True
    shown = view(a, sf_id)["narration"]
    assert shown["state"] == "accepted" and "76초예요" in shown["candidate"]["length_note"] and feed(token).json()["items"] == []


def check(words, seconds, sound=None, texts=TEXTS):
    return narration.evaluate(texts, list(range(1, len(texts) + 1)), words, seconds, sound)


def test_evaluate_finds_each_problem():
    _, words = recording()
    seconds = words[-1][2] + PAUSE
    fine = narration.Sound(-20, -5)
    assert check(words, seconds, fine).issues == []
    assert "무음" in check(words, seconds, narration.Sound(-80, -70)).issues[0]["issue"]
    wrong = check([["전혀", 0, 1], ["다른", 1, 2], ["말", 2, 3]], seconds, fine)
    assert wrong.issues[0]["scene"] is None and "맞아요" in wrong.issues[0]["issue"]
    _, slow = recording([s * 2.5 for s in SPOKEN])
    late = check(slow, slow[-1][2] + 0.4, fine)
    assert late.issues == [] and {i["scene"] for i in late.fixed} >= {2, 3} and "들어 봐 주세요" in late.note  # 우리가 맞춘다(#147)
    edge = check(words, seconds + 4, narration.Sound(-20, -5, [(words[-1][2], seconds + 4)]))
    assert edge.issues == [] and edge.fixed == [{"scene": 4, "issue": "끝 부분이 4.4초 동안 조용해요"}]


def test_evaluate_silence_is_fine_only_between_sentences_or_scenes():
    _, words = recording()
    seconds = words[-1][2] + PAUSE
    between = next(w for w in words if w[0] == "베리예요")[2]  # 장면 1 끝
    middle = next(w for w in words if w[0] == "씨방")[2]
    sentence = next(w for w in words if w[0] == "불러요.")[2]
    for at, ok in ((between, True), (sentence, True), (middle, False)):
        moved = [[t, s + (1.5 if s >= at else 0), e + (1.5 if s >= at else 0)] for t, s, e in words]
        found = check(moved, seconds + 1.5, narration.Sound(-20, -5, [(at, at + 1.5)]))
        issues = found.fixed
        assert found.issues == []  # 긴 쉼은 우리가 줄이니 다시 맡기지 않는다(#147)
        assert (issues == []) is ok, (at, issues)


def test_numbers_are_counted_as_read():
    """숫자가 많은 장면을 느리게 읽었다고 잘못 잡지 않는다(다시 부탁하면 크레딧을 쓴다)."""
    count = muse_spec.reading_syllables
    assert [count(n) for n in ("1889", "1,000", "3.5", "10000", "110", "0")] == [6, 1, 3, 2, 2, 1]
    text = "1889년에 324미터로 지었어요"  # 천팔백팔십구년에 삼백이십사미터로 지었어요 = 20음절
    assert count(text) == 20
    assert check([[w, i * 1.6, i * 1.6 + 1.6] for i, w in enumerate(text.split())], 5.0, texts=[text]).issues == []


def test_result_of_ordinary_requests_still_becomes_done():
    assert muse_spec.kind_of(None) == muse_spec.kind_of({"kind": "etc"}) == "clip"
    assert muse_spec.expected_variants(None) == ("with_subs", "no_subs")
    assert muse_results.RECEIVABLE == (models.MUSE_TAKEN, models.MUSE_DONE)


# ---------------------------------------------------------------- 크레딧 아끼기(12-23 [메인] 검토)

LONG_TEXTS = [f"{n}번째 이야기예요. 도로는 가운데가 살짝 높아서 빗물이 양쪽으로 흘러가요" for n in "하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉 열".split()]


@pytest.mark.slow  # 94초 영상을 실제로 만든다
@needs_ffmpeg
def test_long_natural_voice_passes_and_video_keeps_all_of_it(sf_env, heard, monkeypatch):
    """자연스럽게 읽어 60초(와 예전 뽑기 상한 90초)를 넘은 목소리: 다시 부탁하지 않고 꽂히며, 영상·자막이 끝까지 간다."""
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")
    a, _, ids = sf_env
    token, sf_id = make_token(a), make(ids[0], status=models.SF_ASSETS_QUEUED)
    set_sf(sf_id, scenes=scenes(LONG_TEXTS))
    while sf_row(sf_id).status != models.SF_VOICE_WAIT:
        assert worker.process_shortform() is True
    post(a, sf_id, "narration")
    item = take(token)
    spoken = [11.0] * len(LONG_TEXTS)
    audio, heard["words"] = recording(spoken, texts=LONG_TEXTS)
    assert sum(spoken) > 90
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    shown = view(a, sf_id)
    assert shown["narration"]["state"] == "accepted" and shown["narration"]["candidate"]["in_use"]
    assert shown["narration"]["issues"] == [] and feed(token).json()["items"] == []
    total = shown["voice_seconds"]  # 너무 느려 1.3배까지 당겼다(#147). 자막·영상은 그 길이를 끝까지 따른다
    assert total == pytest.approx(sum(spoken) / 1.3 + PAUSE * len(spoken), abs=4) and shown["voice_pace"]["made"]["limited"] == "fast"
    assert "초예요. 60초 안으로 하려면 대본을 줄여 주세요." in shown["narration"]["candidate"]["length_note"]

    inputs = []
    real = clip_render.render
    monkeypatch.setattr("app.shortform.render.clip_render.render", lambda scenes, *args, **kwargs: (inputs.extend(scenes), real(scenes, *args, **kwargs))[1])
    post(a, sf_id, "render", voice_mode="upload")
    while sf_row(sf_id).status != models.SF_FINAL_REVIEW:
        assert worker.process_shortform() is True
    done = sf_row(sf_id)
    assert done.error == "" and done.video_seconds == pytest.approx(total + 0.5, abs=0.3)
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json",
         str(Path(get_settings().upload_dir) / done.video_path)], capture_output=True, text=True, check=True).stdout)
    assert all(float(s["duration"]) == pytest.approx(total + 0.5, abs=0.3) for s in probe["streams"]) and len(probe["streams"]) == 2
    assert len(inputs) == len(LONG_TEXTS)
    for scene, source in zip(LONG_TEXTS, inputs):  # 자막 글자가 빠지지 않고 장면 안에서 끝까지 보인다
        assert "".join(text for _, _, text in source.chunks).replace(" ", "") == scene.replace(" ", "")
        assert source.chunks[-1][1] == pytest.approx(source.seconds, abs=0.1)


@needs_ffmpeg
def test_slow_or_paused_voice_is_fixed_here_not_asked_again(sf_env, heard):
    """느리거나 빠르거나 길게 쉰 목소리는 크레딧을 쓰지 않고 우리가 맞춰 꽂는다(#147)."""
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    for spoken, hole in (([s * 1.8 for s in SPOKEN], None), ([s / 2.5 for s in SPOKEN], None), (SPOKEN, (2, 1.8))):
        audio, heard["words"] = recording(spoken, hole=hole)
        assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
        shown = view(a, sf_id)
        assert shown["narration"]["state"] == "accepted" and shown["narration"]["candidate"]["in_use"]
        assert feed(token).json()["items"] == []
        made = shown["voice_pace"]["made"]
        assert made["raw_seconds"] == pytest.approx(heard["words"][-1][2] + PAUSE, abs=0.1) and made["tempo"] != 1.0
        assert abs(made["rate"] - 5.5) < abs(made["raw_rate"] - 5.5)


@needs_ffmpeg
def test_retry_reasons_never_mention_length(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    audio, heard["words"] = misread(spoken=[s * 4.5 for s in SPOKEN])  # 67초를 넘고 대본과도 다르다
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    issues = take(token)["previous_issues"]
    assert issues and all("대본 낱말 그대로" in i["issue"] and "길이" not in i["issue"] and "넘어요" not in i["issue"] for i in issues)


def test_wanted_length_follows_script_and_is_shown_before_entrusting(sf_env):
    a, _, ids = sf_env
    long = ["가" * 31] * 14  # 434자
    wanted = muse_spec.narration_range(long)
    assert wanted["min"] == pytest.approx(434 / 7 + 5.2, abs=0.1) and wanted["max"] == pytest.approx(434 / 5.5 + 5.2, abs=0.1)
    sf_id = make(ids[0], status=models.SF_SCRIPT_REVIEW)
    set_sf(sf_id, scenes=scenes(long))
    shown = view(a, sf_id)["narration"]
    assert shown["estimate_seconds"] == pytest.approx(434 / 6 + 5.2, abs=0.1) and shown["target_seconds"] == 60


@needs_ffmpeg
def test_uploaded_voice_stops_automatic_retry(sf_env, heard):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    set_sf(sf_id, voice_path=f"shortforms/{sf_id}/voice/mine.m4a", voice_seconds=9.0)
    audio, heard["words"] = misread()
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    shown = view(a, sf_id)["narration"]
    assert shown["state"] == "needs_human" and "직접 올린 목소리가 있어 다시 부탁하지 않았어요" in shown["note"]
    assert shown["candidate"]["request_id"] == item["id"] and feed(token).json()["items"] == []


@needs_ffmpeg
def test_checkbox_default_is_off_when_a_usable_voice_exists(sf_env, heard, monkeypatch):
    a, _, ids = sf_env
    monkeypatch.setattr("app.shortform.review.script_blockers", lambda sf: [])
    token, sf_id = make_token(a), make(ids[0], status=models.SF_SCRIPT_REVIEW)
    post(a, sf_id, "approve-script", muse_narration=True)
    audio, heard["words"] = recording()
    assert upload(token, take(token)["id"], audio).status_code == 200 and worker.process_narration() is True
    set_sf(sf_id, status=models.SF_VOICE_WAIT)

    def default():
        return view(a, sf_id)["narration"]["auto_default"]

    post(a, sf_id, "back", to="script")
    assert default() is False  # 지금 대본을 읽은 목소리가 꽂혀 있다
    post(a, sf_id, "approve-script", muse_narration=False)  # 저절로 꺼진 체크를 그대로 둔 것은 '지난 선택'이 아니다
    other = make(ids[0], status=models.SF_SCRIPT_REVIEW)
    assert view(a, other)["narration"]["auto_default"] is True
    set_sf(sf_id, status=models.SF_SCRIPT_REVIEW)
    post(a, sf_id, "scenes/1/text", text="바나나도 베리예요")
    assert default() is True  # 고친 대본에는 맞지 않는 목소리
    set_sf(sf_id, options={**sf_row(sf_id).options, "voice": {"mode": "upload"}})
    assert default() is False  # 직접 올린 목소리
    post(a, other, "approve-script", muse_narration=False)  # 목소리가 없는 편에서 끈 것은 고른 것이다
    assert view(a, make(ids[0], status=models.SF_SCRIPT_REVIEW))["narration"]["auto_default"] is False


def test_short_scene_rate_is_not_measured():
    text = "오늘도 하나를 더 배웠어요"  # 11음절을 1초에: 짧은 장면은 재지 않는다
    assert 8 <= muse_spec.reading_syllables(text) < 14
    assert check([[w, i * 0.25, i * 0.25 + 0.25] for i, w in enumerate(text.split())], 1.2, texts=[text]).issues == []


def test_latin_words_are_counted_by_sound():
    count = muse_spec.reading_syllables
    assert [count(w) for w in ("Google", "YouTube", "asphalt", "USB")] == [2, 3, 3, 3]
    text = "Netherlands Amsterdam 도로예요"  # 글자마다 세면 24음절이라 너무 빠르다고 잘못 잡는다
    assert count(text) < 14


@needs_ffmpeg
def test_unreadable_attempt_leaves_no_path_and_is_never_best(sf_env, heard, monkeypatch):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    asked, real = [item["id"]], narration.process_audio
    audio, heard["words"] = misread()

    def broken(source, output):
        raise voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요.")

    for process in (broken, real, broken):
        monkeypatch.setattr(narration, "process_audio", process)
        assert upload(token, asked[-1], audio).status_code == 200 and worker.process_narration() is True
        if process is broken:
            assert row(asked[-1]).spec["check"]["audio"] == ""
        if len(asked) < 3:
            asked.append(take(token)["id"])
    shown = view(a, sf_id)["narration"]
    assert shown["state"] == "needs_human" and shown["candidate"]["request_id"] == asked[1]


@needs_ffmpeg
def test_three_unreadable_attempts_say_nothing_is_left(sf_env, monkeypatch):
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    request_id = item["id"]

    def broken(source, output):
        raise voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요.")

    monkeypatch.setattr(narration, "process_audio", broken)
    for attempt in (1, 2, 3):
        assert upload(token, request_id, recording()[0]).status_code == 200 and worker.process_narration() is True
        request_id = take(token)["id"] if attempt < 3 else request_id
    shown = view(a, sf_id)["narration"]
    assert shown["candidate"] is None and "쓸 수 있는 소리가 없어요" in shown["note"]


# ---------------------------------------------------------------- 기본 목소리(#194: 처음 맡기면 무료 울림 있는 남자)

def test_old_request_without_voice_is_read_as_shortform_3(sf_env):
    """목소리 이름이 없는 옛 요청은 그때의 기본값(shortform-3)으로 읽었다: 화면·피드·다시 맡기기가 새 기본값으로 바뀌지 않는다."""
    a, _, ids = sf_env
    token, sf_id, item = start(a, ids)
    assert item["voice"] == "resonant-male" and view(a, sf_id)["narration"]["voice"] == "resonant-male"
    with SessionLocal() as session:
        request = session.get(models.MuseRequest, item["id"])
        request.spec = {key: value for key, value in request.spec.items() if key != "voice"}
        session.commit()
    assert muse_spec.narration_feed_fields(row(item["id"]).spec)["voice"] == "shortform-3"
    assert view(a, sf_id)["narration"]["voice"] == view(a, sf_id)["muse_voice"]["last"] == "shortform-3"
    assert a.post(f"/api/muse/requests/{item['id']}/cancel").status_code == 200
    post(a, sf_id, "narration")  # 비우면 이 편에 맡긴 목소리
    assert take(token)["voice"] == "shortform-3"


def test_narration_screen_voice_is_the_one_that_would_be_sent(sf_env):
    """목소리 먼저 뒤에 목소리 입히기로 다른 목소리를 골랐으면, 화면의 선택·크레딧 안내도 그 목소리를 따른다."""
    a, _, ids = sf_env
    _, sf_id, item = start(a, ids)
    assert a.post(f"/api/muse/requests/{item['id']}/cancel").status_code == 200
    set_sf(sf_id, status=models.SF_FINAL_REVIEW, video_seconds=10.0, video_path=video_file(sf_id))
    post(a, sf_id, "muse-voice", voice="shortform-2")
    assert view(a, sf_id)["narration"]["voice"] == "shortform-2"


def test_the_screen_says_why_this_voice_is_picked(sf_env):
    """처음에는 무료 목소리, 한 번 맡겼으면(취소했어도) 이 편에 맡긴 목소리(#205)."""
    a, _, ids = sf_env
    _, sf_id, item = start(a, ids)
    assert view(a, sf_id)["narration"]["voice_asked"] is True
    assert a.post(f"/api/muse/requests/{item['id']}/cancel").status_code == 200
    assert view(a, sf_id)["narration"]["voice_asked"] is True
    with SessionLocal() as session:
        session.execute(delete(models.MuseRequest).where(models.MuseRequest.shortform_id == sf_id))
        session.commit()
    assert view(a, sf_id)["narration"]["voice_asked"] is False
    assert view(a, sf_id)["narration"]["voice"] == muse_spec.SHORTFORM_DEFAULT_VOICE
