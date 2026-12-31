"""[대본만 다시 쓰기]·[이전 대본으로 되돌리기](이슈 #142, app/shortform/rewrite.py): 영상까지 만든 편·예전 편에서 다시 쓰기, 실패·그만두기면
예전 대본·그림·목소리·영상·승인이 그대로, 되돌리면 그림·목소리도 돌아옴, 쓰는 중에 열려 있는 뮤즈 목소리 요청.

대본·사실 확인은 가짜 제공자, 뮤즈·인식기·그림·영상은 test_shortform_voice_reuse의 가짜를 쓴다."""

from pathlib import Path

import pytest

from app import models, worker
from app.ai import shortform as writer
from app.ai.base import AIError, AIAuthError
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import jobs, rewrite, states
from tests.test_accounts import accounts  # noqa: F401
from tests.test_muse_feed import feed, make_token, muse_env  # noqa: F401
from tests.test_muse_results import env, needs_ffmpeg  # noqa: F401
from tests.test_muse_shortform import row, set_sf, sf_env, view  # noqa: F401
from tests.test_shortform_narration import heard, make, post, recording, sf_row, take, upload  # noqa: F401
from tests.test_shortform_narration import SPOKEN
from tests.test_shortform_voice_reuse import answer, finished, finished_old_way, run_until, studio  # noqa: F401

pytestmark = needs_ffmpeg
CLAIMS = {"claims": [{"id": "c1", "text": "바나나는 1973년에 처음 기록됐다", "kind": "date", "value": "1973", "unit": "년", "basis": ""},
                     {"id": "c2", "text": "바나나는 베리다", "kind": "principle"}], "sources": []}
REVIEW, VOICE, FINAL = models.SF_SCRIPT_REVIEW, models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW


def exists(name: str) -> bool:
    return bool(name) and (Path(get_settings().upload_dir) / name).is_file()


def snap(sf_id: int) -> dict:
    """다시 쓰기가 실패·그만두기로 끝났을 때 그대로여야 하는 모든 것."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        return {"status": sf.status, "scenes": sf.scenes, "research": sf.research, "options": sf.options, "voice": sf.voice_path,
                "words": sf.voice_words, "video": sf.video_path, "approved": (sf.topic_approved_at, sf.script_approved_at),
                "assets": [(a.id, a.scene_no, a.status, a.path) for a in sf.assets]}


def live(sf_id: int) -> dict[int, int]:
    with SessionLocal() as session:
        return {n: asset.id for n, asset in jobs.live_assets(session.get(models.Shortform, sf_id)).items()}


def script_done(sf_id: int) -> None:
    assert run_until(sf_id, REVIEW, VOICE, FINAL) == REVIEW, sf_row(sf_id).error


@pytest.fixture
def done(studio):  # noqa: F811
    """뮤즈 목소리로 영상까지 만든 편(예전 편처럼 이야기 후보는 없다)."""
    client, ids, state, _ = studio
    token, sf_id = finished(client, ids, state)
    set_sf(sf_id, research=CLAIMS)
    return client, token, sf_id, state


# ---------- 새 대본으로 바뀜 ----------

def test_finished_old_piece_can_be_rewritten(done):
    client, _, sf_id, _ = done
    before = snap(sf_id)
    out = post(client, sf_id, "rewrite")
    assert out["rewriting"] and out["status"] == models.SF_SCRIPT_QUEUED and out["has_video"] and out["has_voice"]
    assert "rewrite" not in out["options"] and out["scenes"][0]["text"] == before["scenes"][0]["text"]
    assert worker.process_shortform() is True  # 대본만 새로 나옴: 사실 확인이 끝나기 전에는 아직 예전 것
    assert snap(sf_id)["scenes"] == before["scenes"] and exists(before["video"]) and exists(before["voice"])
    script_done(sf_id)
    now = view(client, sf_id)
    assert not now["rewriting"] and now["script_approved_at"] is None and now["final_approved_at"] is None
    assert len(now["research"]["story"]["hooks"]) == 5 and now["scenes"][0]["part"] == "시작"
    assert [c["text"] for c in now["research"]["claims"]] == [c["text"] for c in CLAIMS["claims"]]
    assert now["old_video"] and exists(before["video"]) and not now["has_voice"] and live(sf_id) == {}  # 영상은 새것이 나올 때까지(#145)
    assert exists(before["voice"]) and all(exists(path) for *_, path in before["assets"])  # 되돌릴 수 있게 남긴다
    assert now["previous_script"] == {"first": "바나나는 베리예요", "scenes": len(before["scenes"]),
                                      "at": now["previous_script"]["at"]}
    assert "previous_script" not in now["options"]


def test_new_script_gets_new_pictures_and_voice(done):
    client, token, sf_id, _ = done
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    out = post(client, sf_id, "approve-script")
    assert out["narration"]["reuse"] == "" and out["narration"]["candidate"] is None  # 예전 목소리는 새 대본에 붙지 않는다
    run_until(sf_id, VOICE)
    assert set(live(sf_id)) == set(jobs.scene_numbers(sf_row(sf_id))) and not view(client, sf_id)["missing_pictures"]
    post(client, sf_id, "render", 409, voice_mode="upload")


def test_revert_brings_pictures_and_voice_back_and_swaps(done):
    client, _, sf_id, _ = done
    before, pictures = snap(sf_id), live(sf_id)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    new = view(client, sf_id)["scenes"]
    post(client, sf_id, "approve-script")
    run_until(sf_id, VOICE)
    new_pictures = live(sf_id)
    out = post(client, sf_id, "previous-script")
    assert out["status"] == REVIEW and out["script_approved_at"] is None and out["scenes"][0]["text"] == before["scenes"][0]["text"]
    assert live(sf_id) == pictures and sf_row(sf_id).voice_path == before["voice"] and exists(before["voice"])
    assert out["narration"]["reuse"] == "in_use" and out["research"] == CLAIMS  # 뮤즈에게 다시 맡기지 않는다
    post(client, sf_id, "approve-script")  # 처음 그대로로 돌아왔다: 그림도 영상도 새로 만들지 않는다(#145)
    assert snap(sf_id)["status"] == FINAL and snap(sf_id)["video"] == before["video"] and live(sf_id) == pictures
    out = post(client, sf_id, "previous-script")  # 맞바꾼 것이라 새 대본으로도 돌아온다
    assert [s["text"] for s in out["scenes"]] == [s["text"] for s in new] and live(sf_id) == new_pictures and out["old_video"]


def test_voice_for_new_script_does_not_lose_the_old_one(done):
    client, token, sf_id, state = done
    before = snap(sf_id)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    post(client, sf_id, "approve-script")
    run_until(sf_id, VOICE)
    post(client, sf_id, "narration")  # 새 대본 목소리를 맡기면 앞 부탁의 받은 소리는 지워진다
    post(client, sf_id, "previous-script")
    assert sf_row(sf_id).voice_path == before["voice"] and sf_row(sf_id).voice_words == before["words"] and exists(before["voice"])
    assert feed(token).json()["items"] == []  # 새 대본으로 맡긴 요청은 낡았다


def test_old_way_voice_survives_a_new_video(studio, tmp_path):  # noqa: F811
    """목소리가 '목소리 판' 영상 안에만 있던 편: 새 영상을 만들면 그 판이 지워지므로 이전 대본과 함께 챙겨 둔다."""
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    set_sf(sf_id, research=CLAIMS)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert not sf_row(sf_id).voice_path and not jobs.pending_voice(sf_row(sf_id))
    post(client, sf_id, "approve-script")
    run_until(sf_id, VOICE)
    post(client, sf_id, "render", voice_mode="none", motion=False)
    run_until(sf_id, FINAL)
    out = post(client, sf_id, "previous-script")
    assert exists(jobs.pending_voice(sf_row(sf_id))) and out["narration"]["reuse"] == "in_use"
    post(client, sf_id, "approve-script")
    run_until(sf_id, VOICE)
    post(client, sf_id, "render", voice_mode="upload", motion=False)
    run_until(sf_id, FINAL)
    assert exists(sf_row(sf_id).voice_path)


def _new_script(monkeypatch, scenes) -> None:
    story = {"hooks": ["가"], "hook": "가", "drop": [], "warnings": [], "chosen": False}
    look = {"suggested": "render3d", "why": "새 대본 까닭"}
    monkeypatch.setattr(writer, "write_story", lambda *a, **k: (writer.Script([dict(scene) for scene in scenes], look), story))


def test_same_scene_keeps_its_picture_and_same_words_keep_the_voice(done, monkeypatch):
    client, _, sf_id, _ = done
    before, pictures = snap(sf_id), live(sf_id)
    changed = [dict(scene) for scene in before["scenes"]]
    changed[1]["text"] = "두 번째 장면만 달라졌어요."
    _new_script(monkeypatch, changed)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert live(sf_id) == {n: i for n, i in pictures.items() if n != 2} and not sf_row(sf_id).voice_path
    post(client, sf_id, "previous-script")
    _new_script(monkeypatch, before["scenes"])
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert live(sf_id) == pictures and sf_row(sf_id).voice_path == before["voice"]


def _uploaded(sf_id: int, n: int) -> str:
    """n번 장면의 그림을 사용자가 올린 것으로 친다."""
    with SessionLocal() as session:
        asset = jobs.live_assets(session.get(models.Shortform, sf_id))[n]
        asset.kind, asset.provider, path = models.SF_ASSET_UPLOAD, "upload", asset.path
        session.commit()
        return path


def test_revert_after_editing_to_the_same_words_keeps_the_uploaded_picture(done):
    """새 대본의 장면 글을 예전과 같게 고친 뒤 되돌려도 치워 둔 그림을 버리지 않는다."""
    client, _, sf_id, _ = done
    before, pictures, path = snap(sf_id), live(sf_id), _uploaded(sf_id, 1)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    post(client, sf_id, "scenes/1/text", text=before["scenes"][0]["text"])
    post(client, sf_id, "previous-script")
    assert live(sf_id) == pictures and exists(path)


def test_shared_picture_and_voice_come_back_after_the_new_script_was_edited(done, monkeypatch):
    """글이 같아 이어 쓴 그림·목소리: 새 대본의 글을 고친 뒤 되돌려도 이전 대본에 그대로 있고, 또 다시 써도 지워지지 않는다."""
    client, _, sf_id, _ = done
    before, pictures, path = snap(sf_id), live(sf_id), _uploaded(sf_id, 1)
    _new_script(monkeypatch, before["scenes"])
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    post(client, sf_id, "scenes/1/text", text="새 대본에서 고친 말이에요.")
    post(client, sf_id, "previous-script")
    assert live(sf_id) == pictures and sf_row(sf_id).voice_path == before["voice"]
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert live(sf_id) == pictures and exists(path) and exists(before["voice"]) and sf_row(sf_id).voice_path == before["voice"]


def _inside_picture(sf_id: int, n: int) -> tuple[int, str]:
    """n번 장면이 속이 드러나는 장면(#140)이라고: 앞 그림과 거기 딸린 속 그림 줄·파일. (속 그림 id, 파일)."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        front = jobs.live_assets(sf)[n]
        front.kind, front.ai_generated = models.SF_ASSET_GEN_IMAGE, True
        sf.scenes = [{**s, "visual": {**s["visual"], "kind": "gen_image", "reveal": "a pump inside"}} if s["n"] == n else s for s in sf.scenes]
        jobs.put_asset_meta(sf, front.id, **{jobs.AFTER_REVEAL: "a pump inside"})
        path = f"{Path(front.path).parent}/after-{n}.png"
        (Path(get_settings().upload_dir) / path).write_bytes(b"png")
        after = models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_GEN_AFTER, status=models.SF_ASSET_DONE, path=path, ai_generated=True)
        sf.assets.append(after)
        session.flush()
        jobs.put_asset_meta(sf, after.id, **{jobs.AFTER_FRONT: front.id})
        session.commit()
        return after.id, path


def afters(sf_id: int) -> dict[int, int]:
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        return {n: a.id for n, a in jobs.live_afters(sf).items() if jobs.after_fits(sf, a)}


def test_inside_picture_and_look_follow_their_script(done, monkeypatch):
    """속 그림(#140)은 앞 그림에 딸려 치워지고 돌아온다. 추천 느낌도 그 대본의 것."""
    client, _, sf_id, _ = done
    after, path = _inside_picture(sf_id, 2)
    before, pictures = snap(sf_id), live(sf_id)
    assert afters(sf_id) == {2: after} and pictures[2] != after
    changed = [{**s, "text": "완전히 다른 글이에요."} if s["n"] == 2 else s for s in before["scenes"]]
    _new_script(monkeypatch, changed)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert afters(sf_id) == {} and exists(path) and live(sf_id) == {n: i for n, i in pictures.items() if n != 2}
    assert view(client, sf_id)["picture_look"]["suggested"] == "render3d"
    post(client, sf_id, "previous-script")
    assert afters(sf_id) == {2: after} and exists(path) and live(sf_id) == pictures
    assert view(client, sf_id)["picture_look"]["suggested"] == before["options"]["picture_look"].get("suggested", "")
    post(client, sf_id, "rewrite")  # 또 다시 쓰면 그 전에 치워 둔 새 대본만 버리고, 이 대본의 속 그림은 치워 둔다
    script_done(sf_id)
    assert afters(sf_id) == {} and exists(path)


def test_inside_picture_of_a_shared_front(done, monkeypatch):
    """앞 그림은 이어 쓰지만 새 대본의 reveal이 다르면 속 그림만 치워 둔다. 새 대본에서 앞 그림을 바꿔도 되돌리면 앞 그림의 표시가 돌아온다."""
    client, _, sf_id, _ = done
    after, path = _inside_picture(sf_id, 2)
    before, pictures = snap(sf_id), live(sf_id)
    _new_script(monkeypatch, before["scenes"])  # 글도 reveal도 같다: 그대로 이어 쓴다
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert afters(sf_id) == {2: after} and live(sf_id) == pictures
    _new_script(monkeypatch, [{**s, "visual": {k: v for k, v in s["visual"].items() if k != "reveal"}} for s in before["scenes"]])
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert afters(sf_id) == {} and live(sf_id) == pictures and exists(path)
    with SessionLocal() as session:  # 새 대본에서 2번 그림을 버렸다(이전 대본이 쓰므로 파일과 표시는 남는다, #145)
        from app.shortform import assets
        sf = session.get(models.Shortform, sf_id)
        assert assets.reject_live(sf, 2) == [] and jobs.asset_meta(sf, pictures[2])
        session.commit()
    post(client, sf_id, "previous-script")
    assert live(sf_id) == pictures and afters(sf_id) == {2: after} and exists(path)


def test_voice_is_locked_while_rewriting(done):
    client, _, sf_id, _ = done
    before = snap(sf_id)
    post(client, sf_id, "rewrite")
    assert client.delete(f"/api/shortforms/{sf_id}/voice").status_code == 409
    assert client.post(f"/api/shortforms/{sf_id}/voice", files={"file": ("a.wav", b"RIFF")}).status_code == 409
    post(client, sf_id, "rewrite/stop")
    assert snap(sf_id) == before


def test_second_rewrite_keeps_the_script_with_uploads(done):
    """[대본만 다시 쓰기]를 연달아 눌러도 올린 그림·목소리가 든 처음 대본은 남고(#145), 사람이 지울 때만 그 파일을 지운다. AI 그림 파일은 둔다."""
    client, _, sf_id, _ = done
    before = snap(sf_id)
    with SessionLocal() as session:  # 1번 장면은 사용자가 올린 그림이라고 치고
        asset = jobs.live_assets(session.get(models.Shortform, sf_id))[1]
        asset.kind, asset.provider, uploaded = models.SF_ASSET_UPLOAD, "upload", asset.path
        drawn = jobs.live_assets(session.get(models.Shortform, sf_id))[2]  # 2번은 AI 그림이라고
        drawn.kind, picture = models.SF_ASSET_GEN_IMAGE, drawn.path
        session.commit()
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert exists(uploaded) and exists(before["voice"])
    post(client, sf_id, "rewrite", hook="바나나는 나무에서 열리지 않습니다.")
    script_done(sf_id)
    out = view(client, sf_id)
    assert exists(uploaded) and exists(before["voice"]) and exists(picture)
    assert out["previous_script"]["first"] != before["scenes"][0]["text"] and len(out["older_scripts"]) == 1
    older = out["older_scripts"][0]
    assert older["first"] == "바나나는 베리예요" and older["uploads"] == 1 and older["voice"]
    assert client.delete(f"/api/shortforms/{sf_id}/older-scripts/none").status_code == 409
    response = client.delete(f"/api/shortforms/{sf_id}/older-scripts/{older['key']}")
    assert response.status_code == 200 and response.json()["older_scripts"] == []
    assert exists(uploaded) and exists(before["voice"])  # [돌아가기 취소]가 아직 쥐고 있다
    post(client, sf_id, "cancel")
    assert not exists(uploaded) and not exists(before["voice"]) and exists(picture)


# ---------- 실패·그만두기: 예전 그대로 ----------

@pytest.mark.parametrize("step", ["write_story", "check"])
@pytest.mark.parametrize("stage", [REVIEW, VOICE, FINAL])
def test_failure_leaves_everything(done, monkeypatch, step, stage):
    client, _, sf_id, _ = done
    if stage != FINAL:
        post(client, sf_id, "back", to={REVIEW: "script", VOICE: "voice"}[stage])
    before = snap(sf_id)

    def boom(*args, **kwargs):
        raise AIError("답이 이상해요.")

    monkeypatch.setattr(writer, step, boom)
    post(client, sf_id, "rewrite", hook="바나나는 나무에서 열리지 않습니다.")
    assert run_until(sf_id, REVIEW, VOICE, FINAL) == stage
    assert snap(sf_id) == before and exists(before["video"]) and exists(before["voice"])
    out = view(client, sf_id)
    assert "예전 것을 그대로" in out["error"] and "답이 이상해요" in out["error"] and out["previous_script"] is None
    if stage == FINAL:
        post(client, sf_id, "approve-final")


def test_stop_returns_to_where_it_was(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "rewrite/stop", 409)  # 쓰고 있지 않다
    before = snap(sf_id)
    set_sf(sf_id, error="앞의 알림")
    post(client, sf_id, "rewrite")
    post(client, sf_id, "rewrite", 409)
    assert worker.process_shortform() is True
    out = post(client, sf_id, "rewrite/stop")
    assert snap(sf_id) == before and out["error"] == "앞의 알림" and not out["rewriting"]


def test_stop_while_the_writer_is_running_drops_its_answer(done, monkeypatch):
    client, _, sf_id, _ = done
    before, real = snap(sf_id), writer.write_story

    def slow(*args, **kwargs):
        post(client, sf_id, "rewrite/stop")
        return real(*args, **kwargs)

    monkeypatch.setattr(writer, "write_story", slow)
    post(client, sf_id, "rewrite")
    assert worker.process_shortform() is True
    assert snap(sf_id) == before


def test_login_error_waits_and_can_be_stopped(done, monkeypatch):
    client, _, sf_id, _ = done
    before = snap(sf_id)

    def logged_out(*args, **kwargs):
        raise AIAuthError("다시 로그인해 주세요")

    paused = []
    monkeypatch.setattr(writer, "write_story", logged_out)
    monkeypatch.setattr(worker, "_pause", lambda seconds, message: paused.append(seconds))  # 진짜로 60초를 쉬지 않는다
    post(client, sf_id, "rewrite")
    worker.process_shortform()
    assert paused == [worker.AUTH_PAUSE_SECONDS]
    assert view(client, sf_id)["rewriting"]
    post(client, sf_id, "rewrite/stop")
    assert snap(sf_id) == before


# ---------- 할 수 없는 때 ----------

def test_refusals(done, accounts):  # noqa: F811
    client, _, sf_id, _ = done
    post(client, sf_id, "previous-script", 409)
    for status in (models.SF_APPROVED, models.SF_CANCELLED, models.SF_ASSETS_QUEUED, models.SF_VOICE_WORKING, models.SF_RENDER_QUEUED,
                   models.SF_RESEARCHING, models.SF_SCRIPT_QUEUED):
        set_sf(sf_id, status=status)
        post(client, sf_id, "rewrite", 409)
        post(client, sf_id, "previous-script", 409)
        post(client, sf_id, "rewrite/stop", 409)
    set_sf(sf_id, status=FINAL, research={})
    assert "사실이 없어요" in post(client, sf_id, "rewrite", 409)["detail"]


def test_other_user_cannot_rewrite(done):
    client, _, sf_id, _ = done
    with SessionLocal() as session:
        other = session.query(models.User).filter(models.User.id != session.get(models.Shortform, sf_id).owner_id).first()
        assert other is not None
        session.get(models.Shortform, sf_id).owner_id = other.id
        session.commit()
    for action in ("rewrite", "rewrite/stop", "previous-script"):
        assert client.post(f"/api/shortforms/{sf_id}/{action}", json={}).status_code == 403


def test_new_topic_keeps_the_old_script_and_its_voice(done):
    client, _, sf_id, _ = done
    voice = snap(sf_id)["voice"]
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    post(client, sf_id, "rewrite")
    post(client, sf_id, "back", to="topic")
    assert rewrite.REWRITE_KEY not in sf_row(sf_id).options and view(client, sf_id)["previous_script"]
    post(client, sf_id, "approve-topic", topic="신호등", title="신호등")
    out = view(client, sf_id)
    assert out["rewriting"] and out["rewriting_change"] == "topic" and out["previous_script"] and exists(voice)


def test_restore_needs_a_human_stage_with_its_approvals():
    sf = models.Shortform(status=models.SF_SCRIPTING, scenes=[{"text": "가"}])
    states.restore(sf, FINAL)  # 승인이 없으면 대본 확인으로
    assert sf.status == REVIEW


# ---------- 쓰는 동안 열려 있는 뮤즈 목소리 요청 ----------

@pytest.fixture
def waiting(studio):  # noqa: F811
    """목소리를 맡겨 둔(아직 안 가져감) 그림·목소리 고르기 편."""
    client, ids, state, _ = studio
    token, sf_id = make_token(client), make(ids[0], status=models.SF_ASSETS_QUEUED)
    set_sf(sf_id, research=CLAIMS)
    run_until(sf_id, VOICE)
    post(client, sf_id, "narration")
    return client, token, sf_id, state


def test_waiting_request_is_held_then_dropped_with_the_new_script(waiting):
    client, token, sf_id, _ = waiting
    post(client, sf_id, "rewrite")
    assert feed(token).json()["items"] == []  # 내보내지 않고 붙든다
    assert view(client, sf_id)["narration"]["state"] == "waiting"
    script_done(sf_id)
    post(client, sf_id, "approve-script")
    assert feed(token).json()["items"] == [] and view(client, sf_id)["narration"]["state"] == "stale"


def test_waiting_request_goes_out_after_stopping(waiting):
    client, token, sf_id, _ = waiting
    post(client, sf_id, "rewrite")
    assert feed(token).json()["items"] == []
    post(client, sf_id, "rewrite/stop")
    assert len(feed(token).json()["items"]) == 1


def _deliver(client, token, sf_id, state) -> None:
    """이미 가져간 요청의 결과가 다시 쓰는 중에 온다."""
    item = take(token)
    post(client, sf_id, "rewrite")
    audio, state["words"] = recording(SPOKEN)
    assert upload(token, item["id"], audio).status_code == 200
    assert worker.process_narration() is True
    assert not sf_row(sf_id).voice_path and "다시 쓰는 중" in view(client, sf_id)["narration"]["candidate"]["blocked"]


def test_result_during_rewrite_never_joins_the_new_script(waiting):
    client, token, sf_id, state = waiting
    _deliver(client, token, sf_id, state)
    script_done(sf_id)
    post(client, sf_id, "approve-script")
    run_until(sf_id, VOICE)
    assert not sf_row(sf_id).voice_path and view(client, sf_id)["narration"]["reuse"] == ""
    out = post(client, sf_id, "previous-script")  # 되돌리면 그 목소리를 쓴다
    assert exists(sf_row(sf_id).voice_path) and out["narration"]["reuse"] == "in_use"


def test_result_during_rewrite_is_used_after_stopping(waiting):
    client, token, sf_id, state = waiting
    _deliver(client, token, sf_id, state)
    out = post(client, sf_id, "rewrite/stop")
    assert out["status"] == VOICE and exists(sf_row(sf_id).voice_path) and out["narration"]["reuse"] == "in_use"


def test_taken_request_is_refused_once_the_script_changed(waiting):
    client, token, sf_id, _ = waiting
    item = take(token)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    audio, _ = recording(SPOKEN)
    assert upload(token, item["id"], audio).status_code == 404
    assert not sf_row(sf_id).voice_path


def test_previous_script_saved_before_the_newer_columns_still_comes_back(done):
    """#152: #142 때 치워 둔 것에는 파일 자리·표시·그림 느낌·주제 칸이 없다."""
    client, _, sf_id, _ = done
    before, pictures = snap(sf_id), live(sf_id)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    options = sf_row(sf_id).options
    old = {key: value for key, value in options[rewrite.PREVIOUS_KEY].items() if key not in ("paths", "meta", "look", "topic", "id")}
    set_sf(sf_id, options={**options, rewrite.PREVIOUS_KEY: old})
    out = post(client, sf_id, "previous-script")
    assert out["status"] == REVIEW and out["scenes"][0]["text"] == before["scenes"][0]["text"]
    assert live(sf_id) == pictures and sf_row(sf_id).voice_path == before["voice"] and exists(before["voice"])
