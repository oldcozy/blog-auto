"""이미 받은 목소리 다시 쓰기(이슈 #136): 대본이 그대로면 영상만 다시 만들거나 앞 단계로 돌아갔다 와도 뮤즈에게 다시 맡기지 않는다.

완성한 편에서 영상을 다시 만드는 길을 모두 돈다. 가짜 뮤즈·인식기는 test_shortform_narration 것을 쓰고, 그림·영상 만들기는
빠른 가짜로 바꾼다(목소리 걸음은 진짜). 옛 방식(kind=voice)은 목소리가 '목소리 판' 영상 안에만 있던 편이다.
"""

import subprocess
from pathlib import Path

import pytest

from app import models, muse_spec, worker
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import jobs, motion, narration, providers, voice
from tests.shortform_reuse import reused
from tests.test_accounts import accounts  # noqa: F401
from tests.test_muse_feed import feed, make_token, muse_env  # noqa: F401
from tests.test_muse_results import env, needs_ffmpeg  # noqa: F401
from tests.test_muse_shortform import row, set_sf, sf_env, view  # noqa: F401
from tests.test_shortform_narration import SPOKEN, TEXTS, files, heard, make, post, misread, recording, sf_row, take, upload  # noqa: F401

pytestmark = needs_ffmpeg
MARKED = "바나나는 ==베리예요=="  # TEXTS[0]에서 강조·끊는 자리만 바꾼 것(읽는 말은 같다)
EDITED = "바나나도 베리예요"


@pytest.fixture
def studio(sf_env, heard, monkeypatch):  # noqa: F811
    """그림(가짜 Codex)·영상 만들기(가짜, 길이 = 장면 합)·승인 막힘 없음."""
    monkeypatch.setattr("app.shortform.review.script_blockers", lambda sf: [])
    monkeypatch.setattr(providers, "image_off_reason", lambda: "")
    monkeypatch.setattr(providers, "image_estimate_usd", lambda: 0.0)
    monkeypatch.setattr(providers, "make_image", lambda prompt, **kwargs: providers.ImageResult(
        data=PNG, ext="png", provider="fake", model="m", unit="image", cost_usd=0.0))
    rendered = []

    def render(data):
        name = f"shortforms/{data.shortform_id}/video-{jobs.new_stamp()}.mp4"
        path = Path(get_settings().upload_dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-mp4")
        rendered.append(data)
        return name, round(sum(s["seconds"] for s in data.scenes), 2)

    monkeypatch.setattr(jobs, "render_video", render)
    return sf_env[0], sf_env[2], heard, rendered


def _png() -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (90, 160), "navy").save(out, "PNG")
    return out.getvalue()


PNG = _png()


def run_until(sf_id: int, *states) -> str:
    for _ in range(40):
        if sf_row(sf_id).status in states:
            return sf_row(sf_id).status
        assert worker.process_shortform() is True, sf_row(sf_id).status
    raise AssertionError(sf_row(sf_id).status)


def answer(token: str, state: dict, speed: float = 1.0) -> int:
    """뮤즈가 요청을 가져가 읽어 올리고 워커가 검사까지."""
    item = take(token)
    audio, state["words"] = recording([s / speed for s in SPOKEN])
    assert upload(token, item["id"], audio).status_code == 200
    assert worker.process_narration() is True
    return item["id"]


def finished(client, ids, state, motion_on: bool = False) -> tuple[str, int]:
    """목소리 먼저로 만든 '영상 확인' 편."""
    token, sf_id = make_token(client), make(ids[0], status=models.SF_ASSETS_QUEUED)
    with reused():
        run_until(sf_id, models.SF_VOICE_WAIT)
        post(client, sf_id, "narration")
        answer(token, state)
        post(client, sf_id, "render", voice_mode="upload", motion=motion_on)
        run_until(sf_id, models.SF_FINAL_REVIEW)
    return token, sf_id


def finished_old_way(client, ids, state, tmp_path, motion_on: bool = False) -> tuple[str, int]:
    """목소리 없이 만든 영상에 뮤즈가 목소리를 입혀 준(kind=voice, with_voice) '영상 확인' 편."""
    token, sf_id = make_token(client), make(ids[0], status=models.SF_ASSETS_QUEUED)
    with reused():
        run_until(sf_id, models.SF_VOICE_WAIT)
        post(client, sf_id, "render", voice_mode="none", motion=motion_on)
        run_until(sf_id, models.SF_FINAL_REVIEW)
        post(client, sf_id, "muse-voice")
        give_old_voice(token, state, tmp_path)
    return token, sf_id


def give_old_voice(token: str, state: dict, tmp_path) -> int:
    item = take(token)
    assert item["kind"] == "voice"
    audio, state["words"] = recording()
    wav, mp4 = tmp_path / "v.wav", tmp_path / "v.mp4"
    wav.write_bytes(audio)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=plum:s=64x96:r=5", "-i", str(wav),
                    "-af", "apad", "-t", f"{item['total_seconds']}", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    response = upload(token, item["id"], mp4.read_bytes(), field="with_voice", name="v.mp4")
    assert response.status_code == 200, response.text
    return item["id"]


def requests(sf_id: int) -> list[models.MuseRequest]:
    with SessionLocal() as session:
        return list(session.query(models.MuseRequest).filter_by(shortform_id=sf_id).order_by(models.MuseRequest.id))


def with_motion(sf_id: int) -> None:
    """지난 영상에 움직임이 들어간 장면이 하나 있는 셈(뺄 수 있게)."""
    with SessionLocal() as session:
        run = motion.latest_run(session, sf_id)
        session.add(models.ShortformMotion(run_id=run.id, shortform_id=sf_id, scene_no=1, source_path="x.png", card=False, seconds=1.0,
                                           text="", status=models.MOTION_DONE, recipe={"version": 1}))
        session.commit()


# 길: 이름 → 누르는 것(영상 확인에서). 끝나면 그림·목소리 고르기(움직임은 바로 영상)
def reopen(client, sf_id):
    post(client, sf_id, "reopen-visual")


def back_voice(client, sf_id):
    post(client, sf_id, "back", to="voice")


def back_script(client, sf_id):
    post(client, sf_id, "back", to="script")
    assert view(client, sf_id)["narration"]["auto_default"] is False
    post(client, sf_id, "approve-script", muse_narration=False)


def redraw_one(client, sf_id):
    post(client, sf_id, "scenes/2/redraw")


def redraw_all(client, sf_id):
    post(client, sf_id, "images/redraw-all")


def accent(client, sf_id):
    post(client, sf_id, "scenes/1/accent", accent="water")


def motion_off(client, sf_id):
    with_motion(sf_id)
    post(client, sf_id, "motion", off=[1])


WAYS = [reopen, back_voice, back_script, redraw_one, redraw_all, accent, motion_off]


@pytest.mark.parametrize("old_way", [False, True], ids=["narration", "old_voice"])
@pytest.mark.parametrize("way", WAYS, ids=lambda way: way.__name__)
def test_every_way_back_keeps_the_voice(studio, tmp_path, way, old_way):
    """돌아갔다 와서 [영상 만들기]만 눌러도 받은 목소리가 든 영상이 나온다. 뮤즈 요청은 늘지 않는다."""
    client, ids, state, rendered = studio
    on = way is motion_off
    token, sf_id = finished_old_way(client, ids, state, tmp_path, on) if old_way else finished(client, ids, state, on)
    asked = len(requests(sf_id))
    way(client, sf_id)
    if way is back_script:  # 대본에 다녀오기만 했다: 만들어 둔 영상 그대로(#145)
        assert sf_row(sf_id).status == models.SF_FINAL_REVIEW and len(rendered) == 1 and view(client, sf_id)["has_video"]
        assert len(requests(sf_id)) == asked
        return
    if way is not motion_off:
        run_until(sf_id, models.SF_VOICE_WAIT)
        shown = view(client, sf_id)
        assert shown["narration"]["reuse"] == "in_use" and shown["narration"]["auto_default"] is False
        assert shown["narration"]["state"] in ("accepted", "none") and not shown["narration"]["voice_outdated"]
        assert shown["options"]["voice"]["mode"] == "upload"
        post(client, sf_id, "render", voice_mode="upload", again=True)
    run_until(sf_id, models.SF_FINAL_REVIEW)
    done = sf_row(sf_id)
    assert done.error == "" and done.voice_path and rendered[-1].voice_path == done.voice_path
    assert (Path(get_settings().upload_dir) / done.voice_path).is_file()
    tempo = done.options["voice"]["pace"]["tempo"]  # 받은 목소리는 꽂을 때 빠르기를 맞춘다(#147)
    assert done.scenes[1]["seconds"] == pytest.approx((SPOKEN[1] + 0.4) / tempo, abs=0.15)  # 장면 길이가 맞춘 목소리를 따른다
    assert len(requests(sf_id)) == asked and feed(token).json()["items"] == []


# ---------------------------------------------------------------- 대본 단계에 다녀오기

def test_marks_only_edit_keeps_voice_and_refits_captions(studio):
    """강조·끊는 자리만 바꾸면 같은 대본이다: 목소리를 그대로 쓰고, 장면 길이와 자막 시각은 지금 대본으로 다시 나눈다."""
    client, ids, state, rendered = studio
    token, sf_id = finished(client, ids, state)
    before = sf_row(sf_id)
    shown = post(client, sf_id, "scenes/1/text", text=MARKED)
    assert shown["status"] == models.SF_SCRIPT_REVIEW and shown["narration"]["reuse"] == "in_use"
    assert sf_row(sf_id).scenes[0]["seconds"] != before.scenes[0]["seconds"]  # 대본 고치기가 어림값으로 되돌린다
    post(client, sf_id, "approve-script", muse_narration=False)
    now = sf_row(sf_id)
    assert now.voice_path == before.voice_path and now.scenes[0]["seconds"] == before.scenes[0]["seconds"]
    run_until(sf_id, models.SF_VOICE_WAIT)
    post(client, sf_id, "render", voice_mode="upload")
    run_until(sf_id, models.SF_FINAL_REVIEW)
    chunks = voice.timing(rendered[-1].scenes, rendered[-1].voice_words, now.voice_seconds).chunks[0]
    assert [text for _, _, text in chunks] == ["바나나는 ==베리예요=="] and len(requests(sf_id)) == 1


def test_changed_words_are_still_outdated(studio):
    client, ids, state, _ = studio
    _, sf_id = finished(client, ids, state)
    shown = post(client, sf_id, "scenes/1/text", text=EDITED)["narration"]
    assert shown["reuse"] == "" and shown["voice_outdated"] and shown["state"] == "stale" and shown["candidate"] is None
    shown = post(client, sf_id, "approve-script")["narration"]
    assert shown["reuse"] == "" and shown["voice_outdated"]
    shown = post(client, sf_id, "scenes/1/text", text=TEXTS[0])["narration"]  # 처음 글로 되돌리면 다시 쓸 수 있다
    assert shown["reuse"] == "in_use" and not shown["voice_outdated"]


@pytest.mark.parametrize("when", ["before_back", "in_script", "after_approve"])
def test_request_survives_script_stage_and_is_not_asked_twice(studio, when):
    """뮤즈가 만드는 중에 대본 단계로 돌아갔다가 그대로 다시 승인: 그 요청의 결과를 받아 꽂고, 체크를 켜 보내도 두 번 맡기지 않는다."""
    client, ids, state, _ = studio
    token, sf_id = make_token(client), make(ids[0])
    asked = post(client, sf_id, "narration")["narration"]["request_id"]
    item = take(token)
    audio, state["words"] = recording()

    def result():
        assert upload(token, item["id"], audio).status_code == 200

    if when == "before_back":
        result()  # 받아서 검사 대기인 채로 돌아간다
    shown = post(client, sf_id, "back", to="script")["narration"]
    assert shown["reuse"] == "coming" and shown["auto_default"] is False
    if when != "after_approve":
        if when == "in_script":
            result()
        assert worker.process_narration() is True
        shown = view(client, sf_id)
        assert shown["narration"]["state"] == "accepted" and shown["narration"]["reuse"] == "received"
        assert not shown["has_voice"] and not shown["narration"]["candidate"]["can_use"]
        post(client, sf_id, "narration/use", 409)
        shown = post(client, sf_id, "approve-script", muse_narration=False)
    else:
        shown = post(client, sf_id, "approve-script", muse_narration=True)
        assert shown["narration"]["state"] == "making" and shown["narration"]["entrust_note"] == ""
        result()
        assert worker.process_narration() is True
        shown = view(client, sf_id)
    assert shown["has_voice"] and shown["narration"]["reuse"] == "in_use" and shown["narration"]["candidate"]["in_use"]
    assert [r.id for r in requests(sf_id)] == [asked]


def test_untaken_request_waits_out_script_stage(studio):
    """아직 안 가져간 요청은 대본 단계 동안 내보내지 않고, 다시 승인하면 상태 버전을 올려 뮤즈가 가져가게 한다."""
    client, ids, _, _ = studio
    token, sf_id = make_token(client), make(ids[0])
    asked = post(client, sf_id, "narration")["narration"]["request_id"]

    def version():
        with SessionLocal() as session:
            return session.query(models.MuseStatus).filter_by(user_id=ids[0]).one().version

    post(client, sf_id, "back", to="script")
    before = version()
    assert feed(token).json()["items"] == [] and row(asked).status == models.MUSE_WAITING
    assert post(client, sf_id, "approve-script", muse_narration=True)["narration"]["request_id"] == asked
    assert version() == before + 1 and take(token)["id"] == asked


def test_bad_result_in_script_stage_is_asked_again_after_approval(studio):
    client, ids, state, _ = studio
    token, sf_id = make_token(client), make(ids[0])
    post(client, sf_id, "narration")
    item = take(token)
    post(client, sf_id, "back", to="script")
    audio, state["words"] = misread()
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    assert view(client, sf_id)["narration"]["state"] == "retrying" and feed(token).json()["items"] == []
    post(client, sf_id, "approve-script")
    assert take(token)["attempt"] == 2


def test_uploaded_voice_stays_and_removed_voice_does_not_come_back(studio):
    client, ids, state, _ = studio
    token, sf_id = make_token(client), make(ids[0])
    post(client, sf_id, "narration")
    answer(token, state)
    base = view(client, sf_id)["updated_at"]
    assert client.delete(f"/api/shortforms/{sf_id}/voice", params={"base_updated_at": base}).status_code == 200
    post(client, sf_id, "back", to="script")
    shown = view(client, sf_id)["narration"]
    assert shown["reuse"] == "" and shown["candidate"] and shown["auto_default"] is False
    shown = post(client, sf_id, "approve-script")
    assert not shown["has_voice"] and shown["narration"]["candidate"]["can_use"]  # 고르면 쓸 수 있다
    mine = f"shortforms/{sf_id}/voice/mine.m4a"
    (Path(get_settings().upload_dir) / mine).write_bytes(b"mine")
    set_sf(sf_id, voice_path=mine, voice_seconds=9.0, options={"voice": {"mode": "upload", "name": "내 녹음"}})
    post(client, sf_id, "back", to="script")
    shown = post(client, sf_id, "approve-script")["narration"]
    assert sf_row(sf_id).voice_path == mine and shown["reuse"] == "uploaded"


def test_checkbox_never_turns_itself_on_when_a_voice_exists(studio, tmp_path):
    """지난번에 "바로 맡기기"를 골랐어도, 옛 방식 목소리 판이 있는 편에서는 저절로 켜지지 않는다."""
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.options = {**sf.options, narration.AUTO_KEY: True}
        session.commit()
    shown = post(client, sf_id, "back", to="script")["narration"]
    assert shown["reuse"] == "received" and shown["auto_default"] is False
    assert post(client, sf_id, "scenes/1/text", text=EDITED)["narration"]["auto_default"] is True


# ---------------------------------------------------------------- 이미 멈춰 있는 편, 옛 값

def test_voice_left_behind_before_this_fix_is_used_right_away(studio):
    """고치기 전에 낡았다고 꽂지 못한 채 그림·목소리 고르기에 있던 편: [영상 만들기] 한 번이면 된다."""
    client, ids, state, rendered = studio
    token, sf_id = make_token(client), make(ids[0], status=models.SF_ASSETS_QUEUED)
    run_until(sf_id, models.SF_VOICE_WAIT)
    post(client, sf_id, "narration")
    asked = answer(token, state)
    set_sf(sf_id, voice_path="", voice_words=None, voice_seconds=0.0, options={"voice": {"mode": "none"}})
    with SessionLocal() as session:  # 옛 표시: 표시까지 넣은 해시와 지난 승인 시각
        item = session.get(models.MuseRequest, asked)
        item.spec = {**item.spec, "script_key": "0" * 16, "script_approved_at": "2026-12-01T00:00:00"}
        session.commit()
    shown = view(client, sf_id)["narration"]
    assert shown["reuse"] == "received" and shown["candidate"]["can_use"]
    post(client, sf_id, "render", voice_mode="upload")
    run_until(sf_id, models.SF_FINAL_REVIEW)
    assert rendered[-1].voice_path and len(requests(sf_id)) == 1


def test_script_key_ignores_marks_and_knows_old_values():
    import hashlib

    scenes = [{"text": text} for text in TEXTS]
    old = hashlib.sha1("\n".join(TEXTS).encode()).hexdigest()[:16]
    key = jobs.script_key(scenes)
    assert key == jobs.script_key([{"text": MARKED}, *scenes[1:]]) != jobs.script_key([{"text": EDITED}, *scenes[1:]])
    assert key != jobs.script_key([{"text": f"{TEXTS[0]} {TEXTS[1]}"}, *scenes[2:]])  # 장면이 바뀌면 다른 대본
    assert jobs.same_script(key, scenes) and jobs.same_script(old, scenes)
    assert not jobs.same_script(old, [{"text": EDITED}, *scenes[1:]]) and not jobs.same_script("", scenes) and not jobs.same_script(None, [])


@pytest.mark.parametrize("stored", ["old", "new"])
def test_seen_mismatch_warning_is_not_repeated(studio, stored):
    """경고를 보고 그대로 쓰기로 한 목소리: 예전 해시로 기억했어도, 표시만 고쳤어도 다시 멈추지 않는다."""
    import hashlib

    client, ids, _, _ = studio
    sf_id = make(ids[0], status=models.SF_ASSETS_QUEUED)
    run_until(sf_id, models.SF_VOICE_WAIT)
    mine = f"shortforms/{sf_id}/voice/mine.m4a"
    path = Path(get_settings().upload_dir) / mine
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"mine")
    key = hashlib.sha1("\n".join(TEXTS).encode()).hexdigest()[:16] if stored == "old" else jobs.script_key(sf_row(sf_id).scenes)
    set_sf(sf_id, voice_path=mine, voice_seconds=9.0, voice_words=[["전혀", 0, 1], ["다른", 1, 2], ["말", 2, 3]],
           options={"voice": {"mode": "upload", "warned": mine, "warned_script": key}})
    if stored == "new":
        post(client, sf_id, "scenes/1/text", text=MARKED)
        post(client, sf_id, "approve-script")
        run_until(sf_id, models.SF_VOICE_WAIT)
    post(client, sf_id, "render", voice_mode="upload")
    assert run_until(sf_id, models.SF_FINAL_REVIEW, models.SF_VOICE_WAIT) == models.SF_FINAL_REVIEW


# ---------------------------------------------------------------- 옛 방식 목소리 판

def test_old_voice_version_can_be_removed_and_picked_again(studio, tmp_path):
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    shown = post(client, sf_id, "reopen-visual")
    source = shown["options"]["voice"]["source"]
    assert shown["narration"]["candidate"]["in_use"] and (Path(get_settings().upload_dir) / source).is_file()
    base = shown["updated_at"]
    assert client.delete(f"/api/shortforms/{sf_id}/voice", params={"base_updated_at": base}).status_code == 200
    assert not (Path(get_settings().upload_dir) / source).exists()
    shown = post(client, sf_id, "scenes/1/accent", accent="water")
    assert shown["narration"]["reuse"] == "" and "source" not in shown["options"]["voice"]  # 뺀 것은 저절로 돌아오지 않는다
    assert post(client, sf_id, "narration/use")["narration"]["reuse"] == "in_use"


def test_old_voice_version_of_other_words_is_not_used(studio, tmp_path):
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    post(client, sf_id, "scenes/1/text", text=EDITED)
    shown = post(client, sf_id, "approve-script")
    assert shown["narration"]["reuse"] == "" and shown["narration"]["candidate"] is None
    assert "source" not in shown["options"]["voice"]


def test_unreadable_old_voice_version_is_not_tried_forever(studio, tmp_path, monkeypatch):
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    post(client, sf_id, "reopen-visual")

    def broken(source, output):
        raise voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요.")

    monkeypatch.setattr(voice, "process", broken)
    post(client, sf_id, "render", voice_mode="upload")
    assert run_until(sf_id, models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW) == models.SF_VOICE_WAIT
    shown = post(client, sf_id, "scenes/1/accent", accent="water")
    assert shown["narration"]["reuse"] == "" and not shown["has_voice"]
    post(client, sf_id, "render", 409, voice_mode="upload")
    post(client, sf_id, "render", voice_mode="none")


def test_full_disk_does_not_block_approval(studio, tmp_path, monkeypatch):
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    post(client, sf_id, "back", to="script")

    def full(source, target):
        Path(target).write_bytes(b"half")
        raise OSError("No space left on device")

    monkeypatch.setattr(narration.shutil, "copyfile", full)
    shown = post(client, sf_id, "approve-script")
    assert shown["script_approved_at"] and shown["narration"]["reuse"] == "received"
    assert not [name for name in files(f"shortforms/{sf_id}") if "/voice/" in name]


def test_late_voice_does_not_enter_video_by_motion_change(studio):
    """목소리 없이 만든 뒤 늦게 온 '목소리 먼저' 결과는 새 영상에도 사라지지 않으니, 움직임만 바꿀 때 끼워 넣지 않는다."""
    client, ids, state, rendered = studio
    token, sf_id = make_token(client), make(ids[0], status=models.SF_ASSETS_QUEUED)
    run_until(sf_id, models.SF_VOICE_WAIT)
    post(client, sf_id, "narration")
    post(client, sf_id, "render", voice_mode="none", motion=True)
    run_until(sf_id, models.SF_FINAL_REVIEW)
    answer(token, state)
    motion_off(client, sf_id)
    run_until(sf_id, models.SF_FINAL_REVIEW)
    assert rendered[-1].voice_path == ""
    assert post(client, sf_id, "reopen-visual")["narration"]["reuse"] == "in_use"  # 돌아가면 꽂는다


# ---------------------------------------------------------------- 받은 것이 여럿일 때, 뺀 것, 모르는 것

def remove_voice(client, sf_id):
    base = view(client, sf_id)["updated_at"]
    assert client.delete(f"/api/shortforms/{sf_id}/voice", params={"base_updated_at": base}).status_code == 200


def at_voice_wait(client, ids):
    token, sf_id = make_token(client), make(ids[0], status=models.SF_ASSETS_QUEUED)
    run_until(sf_id, models.SF_VOICE_WAIT)
    return token, sf_id


@pytest.mark.parametrize("first", ["removed", "late"])
def test_newer_voice_version_wins_over_older_narration(studio, tmp_path, first):
    """목소리 먼저로 받은 것을 뺐거나(removed) 영상 뒤에 와서 못 꽂았고(late), 그 뒤 예전 방식으로 새로 받았으면 나중 것을 쓴다."""
    client, ids, state, rendered = studio
    token, sf_id = at_voice_wait(client, ids)
    post(client, sf_id, "narration")
    if first == "removed":
        answer(token, state)
        remove_voice(client, sf_id)
    post(client, sf_id, "render", voice_mode="none", motion=False)
    run_until(sf_id, models.SF_FINAL_REVIEW)
    if first == "late":
        answer(token, state)
    post(client, sf_id, "muse-voice")
    newest = give_old_voice(token, state, tmp_path)
    shown = post(client, sf_id, "reopen-visual")
    assert shown["options"]["voice"]["muse_request_id"] == newest == shown["narration"]["candidate"]["request_id"]
    assert shown["narration"]["reuse"] == "in_use"
    post(client, sf_id, "render", voice_mode="upload")
    run_until(sf_id, models.SF_FINAL_REVIEW)
    assert rendered[-1].voice_path
    remove_voice(client, sf_id)
    assert view(client, sf_id)["narration"]["reuse"] == ""  # 뺀 뒤 그보다 먼저 받은 것이 저절로 들어오지 않는다
    assert not post(client, sf_id, "scenes/1/accent", accent="water")["has_voice"]


def test_newly_asked_voice_replaces_old_one_after_script_stage(studio):
    client, ids, state, _ = studio
    token, sf_id = at_voice_wait(client, ids)
    post(client, sf_id, "narration")
    answer(token, state)
    newest = post(client, sf_id, "narration", voice="shortform-1")["narration"]["request_id"]
    item = take(token)
    post(client, sf_id, "back", to="script")
    audio, state["words"] = recording()
    assert upload(token, item["id"], audio).status_code == 200 and worker.process_narration() is True
    shown = post(client, sf_id, "approve-script")
    assert shown["options"]["voice"]["muse_request_id"] == newest and shown["narration"]["reuse"] == "in_use"


def test_removed_muse_voice_stays_away_after_own_upload_is_removed(studio):
    client, ids, state, _ = studio
    token, sf_id = at_voice_wait(client, ids)
    post(client, sf_id, "narration")
    answer(token, state)
    remove_voice(client, sf_id)
    audio, _ = recording()
    response = client.post(f"/api/shortforms/{sf_id}/voice", files={"file": ("me.wav", audio, "audio/wav")},
                           data={"base_updated_at": view(client, sf_id)["updated_at"]})
    assert response.status_code == 200 and response.json()["narration"]["reuse"] == "uploaded"
    remove_voice(client, sf_id)
    shown = post(client, sf_id, "scenes/1/accent", accent="water")
    assert not shown["has_voice"] and shown["narration"]["reuse"] == "" and shown["narration"]["candidate"]["can_use"]


def test_voice_of_unknown_script_is_kept_but_not_called_matching(studio):
    """#136 전에 꽂았고 요청 기록도 지운 목소리: 빼지는 않되 '이미 받은 목소리를 그대로 써요'라고 하지 않는다."""
    client, ids, state, _ = studio
    token, sf_id = at_voice_wait(client, ids)
    post(client, sf_id, "narration")
    asked = answer(token, state)
    placed = dict(sf_row(sf_id).options["voice"])
    placed.pop("script_key")
    set_sf(sf_id, options={"voice": placed, narration.AUTO_KEY: True})
    assert view(client, sf_id)["narration"]["reuse"] == "in_use"  # 요청이 남아 있으면 그 요청의 대본으로 안다
    assert client.delete(f"/api/muse/requests/{asked}").status_code == 204
    shown = view(client, sf_id)
    assert shown["has_voice"] and shown["narration"]["reuse"] == "" and shown["narration"]["auto_default"] is False


def test_motion_redo_on_old_voice_version_goes_through_voice_step(studio, tmp_path, monkeypatch):
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path, True)
    with_motion(sf_id)
    monkeypatch.setattr(motion, "agent_state", lambda session: "on")
    real = narration.shutil.copyfile

    def full(source, target):
        raise OSError("No space left on device")

    monkeypatch.setattr(narration.shutil, "copyfile", full)
    post(client, sf_id, "motion", 503, redo=[1])  # 소리를 못 옮기면 영상을 새로 만들지 않는다(목소리 판이 지워지지 않게)
    assert view(client, sf_id)["status"] == models.SF_FINAL_REVIEW
    monkeypatch.setattr(narration.shutil, "copyfile", real)
    shown = post(client, sf_id, "motion", redo=[1])
    assert shown["status"] == models.SF_VOICE_QUEUED and shown["options"]["voice"]["source"]


def test_failed_commit_leaves_no_copied_voice(studio, tmp_path, monkeypatch):
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    before = files(f"shortforms/{sf_id}")
    from sqlalchemy.orm import Session

    def broken(self):
        raise RuntimeError("commit")

    base = view(client, sf_id)["updated_at"]
    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", broken)
        with pytest.raises(RuntimeError):
            client.post(f"/api/shortforms/{sf_id}/reopen-visual", json={"base_updated_at": base})
    assert files(f"shortforms/{sf_id}") == before and view(client, sf_id)["status"] == models.SF_FINAL_REVIEW
