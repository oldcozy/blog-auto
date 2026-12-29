"""뒤로 돌아가기(이슈 #145, app/shortform/depends.py·undo.py·kept.py): 표의 줄마다 무엇이 다시 만들어지고 무엇이 그대로인지를 부른 횟수
(Claude·Codex·뮤즈·영상)까지 본다. 예전 영상은 새것이 될 때까지 남고, [돌아가기 취소]로 원래대로 돌아온다.

뮤즈·인식기·그림·영상은 test_shortform_voice_reuse의 가짜, 대본·조사는 가짜 제공자를 쓴다."""

from pathlib import Path

import pytest
from sqlalchemy import delete

from app import models, worker
from app.ai import shortform as writer
from app.ai.base import AIError
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import depends, jobs, kept, motion, providers, rewrite, undo
from tests.test_accounts import accounts  # noqa: F401
from tests.test_muse_feed import make_token, muse_env  # noqa: F401
from tests.test_muse_results import env, needs_ffmpeg  # noqa: F401
from tests.test_muse_shortform import row, set_sf, sf_env, view  # noqa: F401
from tests.test_shortform_narration import heard, make, post, recording, sf_row, take, upload  # noqa: F401
from tests.test_shortform_rewrite import CLAIMS, FINAL, REVIEW, VOICE, _new_script, exists, live, script_done, snap
from tests.test_shortform_voice_reuse import PNG, finished, finished_old_way, requests, run_until, studio, with_motion  # noqa: F401

pytestmark = needs_ffmpeg


@pytest.fixture
def done(studio, monkeypatch):  # noqa: F811
    """뮤즈 목소리로 영상까지 만든 편. calls는 그 뒤에 부른 횟수."""
    client, ids, state, rendered = studio
    with SessionLocal() as session:
        session.execute(delete(models.ShortformMotion))  # SQLite는 지운 숏폼의 번호를 다시 쓴다
        session.execute(delete(models.ShortformMotionRun))
        session.commit()
    token, sf_id = finished(client, ids, state)
    with SessionLocal() as session:  # 화면 설명이 있는 장면들(글자 카드가 아니라 AI 그림)
        sf = session.get(models.Shortform, sf_id)
        sf.research = CLAIMS
        sf.scenes = [{**s, "visual": {"kind": "gen_image", "action": f"thing {s['n']} moves", "shot": "wide", "prompt": f"p{s['n']}"}} for s in sf.scenes]
        for asset in jobs.live_assets(sf).values():
            asset.kind, asset.ai_generated = models.SF_ASSET_GEN_IMAGE, True
        session.commit()
    calls = {"claude": 0, "codex": 0}

    def count(owner, name, kind):
        real = getattr(owner, name)

        def called(*args, **kwargs):
            calls[kind] += 1
            return real(*args, **kwargs)
        monkeypatch.setattr(owner, name, called)

    for name in ("research", "write_story", "check"):
        count(writer, name, "claude")
    count(providers, "make_image", "codex")
    asked = len(requests(sf_id))
    calls["muse"] = lambda: len(requests(sf_id)) - asked
    calls["video"] = lambda made=len(rendered): len(rendered) - made
    return client, token, sf_id, calls


def spent(calls) -> tuple[int, int, int, int]:
    """(Claude, Codex, 뮤즈, 영상) 부른 횟수."""
    return calls["claude"], calls["codex"], calls["muse"](), calls["video"]()


def forward(client, sf_id, **render) -> None:
    """대본 승인 → 그림 → [영상 만들기] → 영상까지."""
    if sf_row(sf_id).status == REVIEW:
        post(client, sf_id, "approve-script", muse_narration=False)
    if run_until(sf_id, VOICE, FINAL) == VOICE:
        post(client, sf_id, "render", **{"voice_mode": "upload", "motion": False, **render})
        run_until(sf_id, FINAL)


def cancel_back(client, sf_id, expect=200) -> dict:
    response = client.post(f"/api/shortforms/{sf_id}/back/cancel")
    assert response.status_code == expect, response.text
    return response.json()


def png(client, sf_id, n) -> dict:
    response = client.post(f"/api/shortforms/{sf_id}/scenes/{n}/upload", files={"file": ("a.png", PNG)},
                           data={"base_updated_at": view(client, sf_id)["updated_at"]})
    assert response.status_code == 200, response.text
    return response.json()


def bare(state: dict) -> dict:
    """견줄 때 뺄 것: 이전 대본으로 남긴 것과 거기 딸린 그림의 표시. 그림 줄은 따로 본다."""
    return {**state, "assets": [], "options": {k: v for k, v in state["options"].items() if k not in (*kept.KEYS, "asset_meta")}}


# ---------- 표 ----------

@pytest.mark.parametrize("to", ["voice", "script"])
def test_nothing_changed_makes_nothing(done, to):
    client, _, sf_id, calls = done
    before = snap(sf_id)
    out = post(client, sf_id, "back", to=to)
    assert out["old_video"] and out["has_video"] and out["undo"]["unchanged"] and exists(before["video"])
    forward(client, sf_id)
    assert snap(sf_id) == before and spent(calls) == (0, 0, 0, 0)
    out = view(client, sf_id)
    assert out["undo"] is None and not out["old_video"]


@pytest.mark.parametrize("to", ["voice", "script"])
def test_a_look_chosen_before_approving_again_is_kept(done, to):
    """영상 확인에서 돌아가 그림 느낌만 바꾸고 승인하면 고른 느낌이 예전 것으로 되돌아갔다(#191). 그림은 저절로 다시 그리지 않는다."""
    client, _, sf_id, calls = done
    before = snap(sf_id)
    post(client, sf_id, "back", to=to)
    chosen = "render3d" if view(client, sf_id)["picture_look"]["look"] != "render3d" else "photo"
    out = post(client, sf_id, "picture-look", look=chosen)
    assert out["picture_look"]["look"] == chosen and out["undo"]["unchanged"]
    forward(client, sf_id)
    out = view(client, sf_id)
    assert out["status"] == FINAL and out["picture_look"]["look"] == chosen and out["picture_look"]["stale"]
    assert snap(sf_id)["video"] == before["video"] and spent(calls) == (0, 0, 0, 0)


def test_topic_and_back_makes_nothing(done):
    """주제까지 갔다가 그대로 다시 시작해도 조사·대본을 다시 하지 않는다."""
    client, _, sf_id, calls = done
    before = snap(sf_id)
    out = post(client, sf_id, "back", to="topic")
    out = post(client, sf_id, "approve-topic", topic=out["topic"], title=out["title"])
    assert out["status"] == REVIEW
    forward(client, sf_id)
    after = snap(sf_id)
    assert after["scenes"] == before["scenes"] and after["video"] == before["video"] and spent(calls) == (0, 0, 0, 0)


def test_one_sentence(done):
    """문장 하나: 목소리와 합치기만. 모든 장면의 그림은 그대로(문장을 고쳐도 화면 설명은 그대로다)."""
    client, token, sf_id, calls = done
    before, pictures = snap(sf_id), live(sf_id)
    out = post(client, sf_id, "scenes/2/text", text="식물학에서는 씨방 하나가 자란 열매를 모두 베리라고 불러요.")
    assert out["old_video"] and exists(before["video"]) and exists(before["voice"])
    post(client, sf_id, "approve-script", muse_narration=False)
    run_until(sf_id, VOICE)
    post(client, sf_id, "narration")
    assert live(sf_id) == pictures and spent(calls) == (0, 0, 1, 0)
    post(client, sf_id, "render", voice_mode="none", motion=False, expect=409)  # 예전 목소리는 저절로 버리지 않는다
    client.delete(f"/api/shortforms/{sf_id}/voice")
    post(client, sf_id, "render", voice_mode="none", motion=False)
    run_until(sf_id, FINAL)
    assert spent(calls) == (0, 0, 1, 1) and not exists(before["video"]) and not exists(before["voice"])


def test_script_again_draws_only_the_scenes_that_look_different(done, monkeypatch):
    """대본만 다시: 사실은 그대로(조사 안 함), 화면 설명이 같은 장면의 그림은 글이 달라도 그대로."""
    client, _, sf_id, calls = done
    before, pictures = snap(sf_id), live(sf_id)
    scenes = [dict(s) for s in before["scenes"]]
    scenes[0]["text"] = "같은 화면에 다른 말이에요."
    scenes[1]["visual"] = {**scenes[1]["visual"], "action": "another thing falls"}
    _new_script(monkeypatch, scenes)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert live(sf_id) == {n: i for n, i in pictures.items() if n != 2} and snap(sf_id)["research"]["claims"][0]["id"] == "c1"
    assert exists(before["video"]) and exists(before["voice"])
    post(client, sf_id, "approve-script", muse_narration=False)
    run_until(sf_id, VOICE)
    assert calls["codex"] == 1 and calls["claude"] == 1  # 2번 그림 한 장, 사실 확인 한 번(대본은 가짜로 바꿨다)
    assert {n: i for n, i in live(sf_id).items() if n != 2} == {n: i for n, i in pictures.items() if n != 2}


def test_one_picture(done):
    """그림 한 장: 그 장면과 합치기만. 목소리·대본·다른 장면은 그대로."""
    client, _, sf_id, calls = done
    before, pictures = snap(sf_id), live(sf_id)
    out = post(client, sf_id, "scenes/2/redraw")
    assert out["old_video"] and exists(before["video"])
    forward(client, sf_id)
    after = snap(sf_id)
    assert spent(calls) == (0, 1, 0, 1) and after["voice"] == before["voice"] and after["approved"] == before["approved"]
    assert {n: i for n, i in live(sf_id).items() if n != 2} == {n: i for n, i in pictures.items() if n != 2} and live(sf_id)[2] != pictures[2]
    assert not exists(before["video"]) and exists(after["video"])


def test_look_redraws_ai_pictures_and_keeps_uploads(done):
    client, _, sf_id, calls = done
    png(client, sf_id, 1)
    uploaded, voice = live(sf_id)[1], snap(sf_id)["voice"]
    post(client, sf_id, "picture-look", look="render3d")
    post(client, sf_id, "images/redraw-all")
    forward(client, sf_id)
    assert live(sf_id)[1] == uploaded and calls["codex"] == len(live(sf_id)) - 1
    assert snap(sf_id)["voice"] == voice and spent(calls)[2:] == (0, 1) and calls["claude"] == 0


def test_voice_only(done):
    """목소리만: 대본·그림은 그대로. 예전 소리는 새 영상이 나올 때 지운다."""
    client, _, sf_id, calls = done
    before, pictures = snap(sf_id), live(sf_id)
    assert client.delete(f"/api/shortforms/{sf_id}/voice").status_code == 200
    assert exists(before["voice"]) and exists(before["video"])
    post(client, sf_id, "render", voice_mode="none", motion=False)
    run_until(sf_id, FINAL)
    assert live(sf_id) == pictures and snap(sf_id)["scenes"][0]["text"] == before["scenes"][0]["text"] and spent(calls) == (0, 0, 0, 1)
    assert not exists(before["voice"]) and not exists(before["video"])


def test_screen_text_comes_from_the_same_table(done):
    client, _, sf_id, _ = done
    changes = view(client, sf_id)["changes"]
    assert set(changes) == set(depends.CHANGES)
    assert changes["none"]["remake"] == [] and "영상" in changes["none"]["keep"]
    assert changes["text"]["remake"] == ["고친 문장", "목소리", "뜻이 달라진 장면의 그림", "영상 합치기"] and "뜻이 같은 장면의 그림" in changes["text"]["keep"]
    assert "찾아 둔 사실" in changes["script"]["keep"] and "조사" in changes["research"]["remake"]
    assert changes["picture"]["remake"] == ["바꾼 장면의 그림", "영상 합치기"] and {"대본", "목소리", "다른 장면의 그림"} <= set(changes["picture"]["keep"])
    assert "목소리" in changes["voice"]["remake"] and {"대본", "그림"} <= set(changes["voice"]["keep"])


# ---------- 돌아가기 취소 ----------

def change_text(client, sf_id):
    post(client, sf_id, "scenes/1/text", text="완전히 다른 첫 문장이에요.")


def change_picture(client, sf_id):
    post(client, sf_id, "scenes/2/redraw")
    run_until(sf_id, VOICE)


def change_upload(client, sf_id):
    png(client, sf_id, 3)


def change_voice(client, sf_id):
    client.delete(f"/api/shortforms/{sf_id}/voice")


def change_pace(client, sf_id):
    post(client, sf_id, "voice/pace", speed="fast")


def change_script(client, sf_id):
    post(client, sf_id, "rewrite")
    script_done(sf_id)


def change_research(client, sf_id):
    post(client, sf_id, "back", to="script")
    post(client, sf_id, "research")
    script_done(sf_id)


def change_while_writing(client, sf_id):
    post(client, sf_id, "back", to="script")
    post(client, sf_id, "rewrite")


@pytest.mark.parametrize("change", [change_text, change_picture, change_upload, change_voice, change_pace, change_script, change_research,
                                    change_while_writing], ids=lambda f: f.__name__)
def test_undo_brings_everything_back(done, change):
    client, _, sf_id, calls = done
    before = snap(sf_id)
    change(client, sf_id)
    assert view(client, sf_id)["undo"] and exists(before["video"])
    out = cancel_back(client, sf_id)
    after = snap(sf_id)
    assert out["status"] == FINAL and out["undo"] is None and not out["old_video"]
    assert bare(after) == bare(before)
    assert {k: v for k, v in after["options"].get("asset_meta", {}).items() if k in before["options"].get("asset_meta", {})} == before["options"].get("asset_meta", {})
    was = {a[0]: a[1:] for a in before["assets"]}
    assert {a[0]: a[1:] for a in after["assets"] if a[0] in was} == was and all(a[2] == models.SF_ASSET_REJECTED for a in after["assets"] if a[0] not in was)
    assert all(exists(name) for name in (after["video"], after["voice"], *(a[3] for a in before["assets"] if a[3])))
    assert calls["video"]() == 0
    cancel_back(client, sf_id, 409)
    post(client, sf_id, "approve-final")


@pytest.mark.parametrize("to, status, edit", [("voice", VOICE, "scenes/2/redraw"), ("script", REVIEW, "scenes/1/text")])
def test_one_press_goes_back_ready_to_edit_and_cancel_returns_the_video(done, to, status, edit):
    """[그림 고치기]·[대본 고치기]는 back 한 번이다: 바로 고칠 수 있고, [돌아가기 취소]로 영상까지 그대로 돌아온다(#208)."""
    client, _, sf_id, calls = done
    before = snap(sf_id)
    out = post(client, sf_id, "back", to=to)
    assert out["status"] == status and out["can_edit"] and out["undo"]["unchanged"] and out["old_video"]
    out = cancel_back(client, sf_id)
    assert out["status"] == FINAL and out["undo"] is None and not out["old_video"] and snap(sf_id) == before
    post(client, sf_id, "back", to=to)
    post(client, sf_id, edit, **({"text": "새 문장이에요"} if edit.endswith("text") else {}))
    assert not view(client, sf_id)["undo"]["unchanged"]
    out = cancel_back(client, sf_id)
    after = snap(sf_id)
    assert out["status"] == FINAL and after["video"] == before["video"] and after["voice"] == before["voice"] and after["scenes"] == before["scenes"]
    assert spent(calls)[2:] == (0, 0)


def test_undo_keeps_what_was_uploaded_meanwhile(done):
    """취소해도 그사이 올린 그림은 이전 대본으로 남는다(사람이 지우지 않는 한 잃지 않는다)."""
    client, _, sf_id, _ = done
    png(client, sf_id, 3)
    mine = live(sf_id)[3]
    out = cancel_back(client, sf_id)
    assert out["previous_script"] and live(sf_id)[3] != mine
    post(client, sf_id, "previous-script")
    assert live(sf_id)[3] == mine


def test_undo_while_the_worker_is_rendering_drops_the_result(done, monkeypatch):
    client, _, sf_id, _ = done
    before = snap(sf_id)
    post(client, sf_id, "scenes/2/redraw")
    run_until(sf_id, VOICE)
    real, made = jobs.render_video, []

    def slow(data):
        made.append(real(data))
        cancel_back(client, sf_id)
        return made[-1]

    monkeypatch.setattr(jobs, "render_video", slow)
    post(client, sf_id, "render", voice_mode="upload", motion=False)
    while sf_row(sf_id).status != FINAL:
        assert worker.process_shortform()
    assert made and not exists(made[0][0]) and snap(sf_id)["video"] == before["video"] and exists(before["video"])


def test_motion_change_can_be_undone(done):
    client, _, sf_id, _ = done
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.options = {**sf.options, "motion": True}
        session.add(models.ShortformMotionRun(shortform_id=sf_id))
        session.commit()
    with_motion(sf_id)
    before = motion_state(sf_id)
    post(client, sf_id, "motion", off=[1])
    assert motion_state(sf_id) != before
    cancel_back(client, sf_id)
    assert motion_state(sf_id) == before


def motion_state(sf_id) -> list:
    with SessionLocal() as session:
        run = motion.latest_run(session, sf_id)
        return [run.id, [(r.id, r.status) for r in motion.rows_of(session, run.id)]]


# ---------- 다시 만드는 중 실패·동시에 누르기·워커 재시작 ----------

def test_failed_render_leaves_the_old_video_and_the_way_back(done, monkeypatch):
    client, _, sf_id, _ = done
    before = snap(sf_id)
    post(client, sf_id, "scenes/2/redraw")
    run_until(sf_id, VOICE)
    monkeypatch.setattr(jobs, "render_video", lambda data: (_ for _ in ()).throw(AIError("디스크가 가득")))
    post(client, sf_id, "render", voice_mode="upload", motion=False)
    assert run_until(sf_id, VOICE, FINAL) == VOICE
    out = view(client, sf_id)
    assert "디스크가 가득" in out["error"] and out["old_video"] and out["undo"] and exists(before["video"])
    cancel_back(client, sf_id)
    assert snap(sf_id)["video"] == before["video"] and live(sf_id) == {a[1]: a[0] for a in before["assets"] if a[2] == "done"}


@pytest.mark.parametrize("step", ["research", "write_story", "check"])
def test_failed_research_leaves_the_old_script(done, monkeypatch, step):
    client, _, sf_id, _ = done
    post(client, sf_id, "back", to="script")
    before = snap(sf_id)
    monkeypatch.setattr(writer, step, lambda *a, **k: (_ for _ in ()).throw(AIError("답이 이상해요")))
    out = post(client, sf_id, "research")
    assert out["rewriting"] and out["rewriting_change"] == "research" and out["scenes"]
    assert run_until(sf_id, REVIEW, models.SF_TOPIC_WAIT) == REVIEW
    assert snap(sf_id) == {**before, "options": snap(sf_id)["options"]} and "예전 것을 그대로" in sf_row(sf_id).error
    assert cancel_back(client, sf_id)["status"] == FINAL


def test_failed_new_topic_leaves_the_old_script(done, monkeypatch):
    client, _, sf_id, _ = done
    before, old_topic = snap(sf_id), view(client, sf_id)["topic"]
    monkeypatch.setattr(writer, "research", lambda *a, **k: (_ for _ in ()).throw(AIError("못 찾음")))
    post(client, sf_id, "back", to="topic")
    post(client, sf_id, "approve-topic", topic="신호등", title="신호등은 왜 세 색일까")
    assert run_until(sf_id, models.SF_TOPIC_WAIT, REVIEW) == models.SF_TOPIC_WAIT
    out = view(client, sf_id)
    assert out["script_topic"]["topic"] == old_topic and snap(sf_id)["scenes"] == before["scenes"] and exists(before["voice"])
    post(client, sf_id, "approve-topic", topic=old_topic, title=out["script_topic"]["title"])  # 예전 주제로 돌아가면 조사 없이
    assert sf_row(sf_id).status == REVIEW and view(client, sf_id)["script_topic"] is None


def test_new_topic_parks_the_old_script_with_its_topic(done, monkeypatch):
    client, _, sf_id, _ = done
    before, pictures, old_topic = snap(sf_id), live(sf_id), view(client, sf_id)["topic"]
    post(client, sf_id, "back", to="topic")
    post(client, sf_id, "approve-topic", topic="신호등", title="신호등은 왜 세 색일까")
    script_done(sf_id)
    out = view(client, sf_id)
    assert out["topic"] == "신호등" and out["previous_script"] and out["old_video"] and live(sf_id) == {} and exists(before["voice"])
    out = post(client, sf_id, "previous-script")
    assert out["topic"] == old_topic and live(sf_id) == pictures and sf_row(sf_id).voice_path == before["voice"]


def test_research_again_does_not_put_old_pictures_on_new_words(done, monkeypatch):
    """[다시 조사] 뒤 번호만 같은 장면에 예전 그림이 붙지 않는다. 글까지 같은 장면만 이어 쓴다."""
    client, _, sf_id, _ = done
    before, pictures = snap(sf_id), live(sf_id)
    scenes = [dict(s) for s in before["scenes"]]
    scenes[1]["text"] = "화면은 같아도 새 사실을 말해요."
    _new_script(monkeypatch, scenes)
    post(client, sf_id, "back", to="script")
    post(client, sf_id, "research")
    script_done(sf_id)
    assert live(sf_id) == {n: i for n, i in pictures.items() if n != 2} and all(exists(a[3]) for a in before["assets"] if a[3])


def test_worker_restart_in_the_middle_changes_nothing_old(done):
    """쓰다가 워커가 죽었다 켜져도 예전 것은 그대로고 새 대본은 이어서 나온다."""
    client, _, sf_id, _ = done
    before = snap(sf_id)
    post(client, sf_id, "rewrite")
    for running in (models.SF_SCRIPTING, models.SF_CHECKING):
        while sf_row(sf_id).status not in (models.SF_SCRIPT_QUEUED if running == models.SF_SCRIPTING else models.SF_CHECK_QUEUED,):
            assert worker.process_shortform()
        set_sf(sf_id, status=running)
        with SessionLocal() as session:
            jobs.recover(session)
            session.commit()
        assert snap(sf_id)["scenes"] == before["scenes"] and exists(before["video"]) and exists(before["voice"])
    script_done(sf_id)
    assert snap(sf_id)["scenes"] != before["scenes"] and view(client, sf_id)["undo"]


def test_second_tap_on_an_old_screen_is_refused(done):
    """두 창에서 잇달아 누르기(줄 잠금으로 차례로 처리된다): 늦은 쪽은 옛 화면이라 거절되고, 영상과 그림은 짝이 맞는다."""
    client, _, sf_id, _ = done
    before = snap(sf_id)
    at = view(client, sf_id)["updated_at"]
    post(client, sf_id, "back", to="voice")
    cancel_back(client, sf_id)
    for path, body in (("scenes/2/redraw", {}), ("back", {"to": "script"}), ("rewrite", {})):
        assert client.post(f"/api/shortforms/{sf_id}/{path}", json={"base_updated_at": at, **body}).status_code == 409
    cancel_back(client, sf_id, 409)
    assert snap(sf_id) == before


def test_approved_is_still_locked(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "approve-final")
    post(client, sf_id, "back", 409, to="script")
    post(client, sf_id, "scenes/1/redraw", 409)
    cancel_back(client, sf_id, 409)


# ---------- 남기는 수와 남는 파일 ----------

def test_uploaded_scripts_are_kept_up_to_a_limit(done):
    """올린 그림이 든 대본은 상한까지 남고, 차면 새로 쓰기 전에 하나를 지워 달라고 한다. 저절로 지우지 않는다."""
    client, _, sf_id, _ = done
    uploads = []
    for turn in range(kept.OLDER_MAX + 1):
        png(client, sf_id, 1)
        uploads.append({a.scene_no: a.path for a in sf_row_assets(sf_id)}[1])
        post(client, sf_id, "rewrite", hook=f"첫마디 {turn}번입니다.")
        script_done(sf_id)
        post(client, sf_id, "approve-script", muse_narration=False)
        run_until(sf_id, VOICE)
    png(client, sf_id, 1)
    refused = post(client, sf_id, "rewrite", 409)
    assert "하나 지운 뒤" in refused["detail"] and all(exists(path) for path in uploads)
    post(client, sf_id, "back", to="script")
    post(client, sf_id, "research", 409)
    older = view(client, sf_id)["older_scripts"]
    assert len(older) == kept.OLDER_MAX and all(one["uploads"] for one in older)
    post(client, sf_id, "previous-script", key=older[-1]["key"])  # 가장 오래된 것으로도 돌아간다
    assert {a.scene_no: a.path for a in sf_row_assets(sf_id)}[1] == uploads[0]


def sf_row_assets(sf_id):
    with SessionLocal() as session:
        return list(jobs.live_assets(session.get(models.Shortform, sf_id)).values())


def test_only_one_old_video_is_kept(done):
    client, _, sf_id, _ = done
    folder = Path(get_settings().upload_dir) / f"shortforms/{sf_id}"
    for _ in range(3):
        post(client, sf_id, "scenes/2/redraw")
        assert len(list(folder.glob("video-*.mp4"))) == 1
        forward(client, sf_id)
    assert len(list(folder.glob("video-*.mp4"))) == 1


def test_orphans_are_swept_and_everything_in_use_stays(done):
    import os
    import time

    client, _, sf_id, _ = done
    post(client, sf_id, "voice/pace", speed="fast")  # 지금 소리와 [돌아가기 취소]가 쥔 소리가 다르다
    root = Path(get_settings().upload_dir)
    folder = root / f"shortforms/{sf_id}"
    orphans = [folder / "video-1-dead.mp4", folder / "voice/paced-dead.m4a"]
    fresh = folder / "video-2-writing.mp4"
    unknown = root / "shortforms/999999/video-1-x.mp4"
    unknown.parent.mkdir(parents=True, exist_ok=True)
    for path in (*orphans, fresh, unknown):
        path.write_bytes(b"x")
    old = time.time() - jobs.ORPHAN_SECONDS - 60
    for path in folder.rglob("*"):
        if path.is_file() and path != fresh:
            os.utime(path, (old, old))
    os.utime(unknown, (old, old))
    with SessionLocal() as session:
        used = kept.in_use(session.get(models.Shortform, sf_id))
        assert jobs.sweep_orphans(session) == 2
    assert not any(path.exists() for path in orphans) and fresh.exists() and unknown.exists() and all(exists(name) for name in used)


def test_old_voice_gets_the_normal_pace_once(done):
    """빠르기 기록이 없는 목소리(이 기능 전에 꽂은 것): [영상 만들기]만 눌러도 처음 한 번은 보통으로 맞춘다. 받은 소리는 남는다."""
    client, _, sf_id, calls = done
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        voice = dict(sf.options["voice"])
        raw = voice.pop("raw")
        voice.pop("pace")
        sf.voice_path, sf.voice_seconds, sf.voice_words = raw["path"], raw["seconds"], raw["words"]
        sf.options = {**sf.options, "voice": voice}
        session.commit()
    post(client, sf_id, "scenes/2/redraw")
    forward(client, sf_id)
    after = sf_row(sf_id)
    assert after.options["voice"]["pace"]["speed"] == "normal" and after.options["voice"]["raw"]["path"] == raw["path"]
    assert after.voice_path != raw["path"] and exists(raw["path"]) and exists(after.voice_path) and calls["muse"]() == 0
    first = after.voice_path
    post(client, sf_id, "scenes/2/redraw")
    forward(client, sf_id)
    assert sf_row(sf_id).voice_path == first


def test_undo_module_holds_only_final_review(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "back", to="voice")
    first = kept.undo(sf_row(sf_id))
    post(client, sf_id, "back", to="script")
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        undo.keep(sf)
        assert kept.undo(sf) == first


# ---------- 돌아가기 취소와 대본 다시 쓰기가 겹칠 때(올리기 전 검토에서 나온 것) ----------

def parked(client, sf_id) -> list[str]:
    """남아 있는 이전 대본들의 첫 장면 글."""
    out = view(client, sf_id)
    return [one["first"] for one in ([out["previous_script"]] if out["previous_script"] else []) + out["older_scripts"]]


def first_text(client, sf_id) -> str:
    return rewrite.plain_text(view(client, sf_id)["scenes"][0]["text"])


def held(sf_id, name) -> bool:
    with SessionLocal() as session:
        return name in kept.in_use(session.get(models.Shortform, sf_id))


def test_undo_keeps_an_upload_made_before_a_rewrite(done):
    """돌아가 그림을 올리고 대본까지 다시 쓴 뒤 취소: 새 대본도, 예전 대본에 올린 그림도 남는다."""
    client, _, sf_id, _ = done
    first = first_text(client, sf_id)
    post(client, sf_id, "back", to="voice")
    png(client, sf_id, 3)
    path = {a.scene_no: a.path for a in sf_row_assets(sf_id)}[3]
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    new = first_text(client, sf_id)
    cancel_back(client, sf_id)
    assert exists(path) and held(sf_id, path) and parked(client, sf_id) == [new, first]
    post(client, sf_id, "previous-script", key=view(client, sf_id)["older_scripts"][0]["key"])
    assert {a.scene_no: a.path for a in sf_row_assets(sf_id)}[3] == path


def test_undo_leaves_no_copy_when_nothing_was_uploaded(done):
    """대본만 다시 쓰고 취소하면 새 대본 하나만 남는다(지금 대본의 사본은 남기지 않는다)."""
    client, _, sf_id, _ = done
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    new = first_text(client, sf_id)
    cancel_back(client, sf_id)
    assert parked(client, sf_id) == [new]


def test_undo_twice_keeps_the_rewritten_script(done):
    client, _, sf_id, _ = done
    old = first_text(client, sf_id)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    new = first_text(client, sf_id)
    cancel_back(client, sf_id)
    post(client, sf_id, "previous-script")
    assert first_text(client, sf_id) == new
    cancel_back(client, sf_id)
    assert first_text(client, sf_id) == old and parked(client, sf_id) == [new]


def test_going_to_the_topic_while_rewriting_can_be_undone(done):
    """영상 확인에서 [대본만 다시 쓰기]를 누르고 쓰는 중에 주제로 돌아가도 마지막 영상과 목소리로 돌아온다."""
    client, _, sf_id, _ = done
    before = snap(sf_id)
    assert post(client, sf_id, "rewrite")["undo"] is None  # [다시 쓰기 그만두기]가 같은 일을 한다
    out = post(client, sf_id, "back", to="topic")
    assert out["undo"] and out["old_video"]
    post(client, sf_id, "approve-topic", topic=out["topic"], title=out["title"])
    post(client, sf_id, "approve-script", muse_narration=False)
    if view(client, sf_id)["status"] == FINAL:  # 바뀐 것이 없어 그대로 돌아왔다
        post(client, sf_id, "back", to="voice")
    client.delete(f"/api/shortforms/{sf_id}/voice")
    assert exists(before["voice"])
    cancel_back(client, sf_id)
    assert bare(snap(sf_id)) == bare(before)


def test_stopping_a_rewrite_leaves_no_way_back(done):
    """그만두면 떠나지 않은 셈이다: 남긴 모습도 놓는다(다음에 돌아갈 때 그때 모습을 새로 남기게)."""
    client, _, sf_id, _ = done
    before = snap(sf_id)
    post(client, sf_id, "rewrite")
    assert kept.undo(sf_row(sf_id))
    assert client.post(f"/api/shortforms/{sf_id}/rewrite/stop", json={}).status_code == 200
    assert not kept.undo(sf_row(sf_id)) and snap(sf_id) == before


def test_uploads_after_undo_do_not_push_out_another_script(done):
    """취소할 때 남기는 '올린 파일만 다른 대본'이 이전 대본 자리의 다른 대본을 밀어내지 않는다. 자리가 넘쳐도 취소는 되고 잃는 것이 없다."""
    client, _, sf_id, _ = done
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    new = first_text(client, sf_id)
    cancel_back(client, sf_id)
    paths = []
    for _ in range(kept.OLDER_MAX + 1):
        png(client, sf_id, 3)
        paths.append({a.scene_no: a.path for a in sf_row_assets(sf_id)}[3])
        cancel_back(client, sf_id)
    assert parked(client, sf_id)[0] == new and all(exists(path) and held(sf_id, path) for path in paths)
    png(client, sf_id, 3)
    post(client, sf_id, "previous-script")  # 올린 그림이 든 지금 대본이 이전 대본 자리로
    assert "2개 지운 뒤" in post(client, sf_id, "rewrite", 409)["detail"]


def test_undo_does_not_pile_up_copies_of_a_voice_it_plugged_in_itself(studio, tmp_path):  # noqa: F811
    """목소리 판만 받아 둔 편: 돌아갈 때마다 그 목소리를 저절로 꽂지만, 취소할 때마다 사본을 남기지는 않는다."""
    client, ids, state, _ = studio
    _, sf_id = finished_old_way(client, ids, state, tmp_path)
    for _ in range(3):
        post(client, sf_id, "back", to="voice")
        plugged = jobs.pending_voice(sf_row(sf_id))
        assert plugged and exists(plugged)
        cancel_back(client, sf_id)
        assert parked(client, sf_id) == [] and not exists(plugged)


def test_sound_is_locked_while_the_script_is_rewritten(done):
    """쓰는 중에 소리를 바꾸면 영상에 든 소리와 고른 값이 어긋난다."""
    client, _, sf_id, _ = done
    post(client, sf_id, "rewrite")
    assert "다시 쓰는 중" in post(client, sf_id, "sound", 409, on=False, bed="auto", volume="normal")["detail"]


# ---------- 완성한 편에서도 한 번에 다시 조사하고 대본 쓰기(이슈 #159) ----------

def _finished(client, sf_id, status) -> None:
    if status == models.SF_APPROVED:
        assert post(client, sf_id, "approve-final")["status"] == models.SF_APPROVED


@pytest.mark.parametrize("status", [VOICE, FINAL, models.SF_APPROVED])
def test_research_again_from_any_human_stage_keeps_the_old_video(done, status):
    client, _, sf_id, calls = done
    if status == VOICE:
        post(client, sf_id, "back", to="voice")
    _finished(client, sf_id, status)
    before = snap(sf_id)
    out = post(client, sf_id, "research", wish="요즘 이야기")
    assert out["rewriting_change"] == "research" and out["options"]["wish"] == "요즘 이야기" and out["old_video"]
    assert snap(sf_id)["scenes"] == before["scenes"] and exists(before["video"])
    script_done(sf_id)
    out = view(client, sf_id)
    assert out["status"] == REVIEW and out["final_approved_at"] is None and out["previous_script"] and out["old_video"]
    assert snap(sf_id)["scenes"] != before["scenes"] and exists(before["video"])
    assert cancel_back(client, sf_id)["status"] == FINAL  # 완성했던 편도 영상 확인으로 온다(최종 승인은 다시)
    assert snap(sf_id)["scenes"] == before["scenes"] and snap(sf_id)["video"] == before["video"]


@pytest.mark.parametrize("step", ["research", "write_story", "check", "stop"])
def test_failed_research_leaves_a_finished_one_finished(done, monkeypatch, step):
    client, _, sf_id, _ = done
    _finished(client, sf_id, models.SF_APPROVED)
    before = snap(sf_id)
    with SessionLocal() as session:
        approved_at = session.get(models.Shortform, sf_id).final_approved_at
    if step != "stop":
        monkeypatch.setattr(writer, step, lambda *a, **k: (_ for _ in ()).throw(AIError("답이 이상해요")))
    post(client, sf_id, "research", wish="요즘 이야기")
    if step == "stop":
        post(client, sf_id, "rewrite/stop")
    else:
        run_until(sf_id, models.SF_APPROVED, REVIEW, models.SF_TOPIC_WAIT)
    after = snap(sf_id)
    assert after["options"].pop("wish") == "요즘 이야기"  # 적은 말은 남아 또 적지 않아도 된다
    assert after == before and after["status"] == models.SF_APPROVED and view(client, sf_id)["undo"] is None
    with SessionLocal() as session:
        assert session.get(models.Shortform, sf_id).final_approved_at == approved_at


def test_finished_one_opens_only_through_research(done):
    client, _, sf_id, _ = done
    _finished(client, sf_id, models.SF_APPROVED)
    for action, data in (("rewrite", {}), ("back", {"to": "script"}), ("previous-script", {})):
        post(client, sf_id, action, 409, **data)
    set_sf(sf_id, status=models.SF_CANCELLED)
    post(client, sf_id, "research", 409)
    set_sf(sf_id, status=models.SF_RENDERING)
    post(client, sf_id, "research", 409)


def test_finished_one_is_not_cancelled_for_good_while_researching(done):
    """완성한 편을 다시 조사하는 동안 [숏폼 그만두기]는 막고, [다시 쓰기 그만두기]로 완성으로 돌아간다."""
    client, _, sf_id, _ = done
    _finished(client, sf_id, models.SF_APPROVED)
    before = snap(sf_id)
    post(client, sf_id, "research")
    assert view(client, sf_id)["final_approved_at"] and view(client, sf_id)["rewriting"]
    post(client, sf_id, "cancel", 409)
    post(client, sf_id, "rewrite/stop")
    assert snap(sf_id) == before and sf_row(sf_id).status == models.SF_APPROVED


def test_chosen_title_stays_when_nothing_else_changed(done):
    client, _, sf_id, calls = done
    post(client, sf_id, "back", to="script")
    set_sf(sf_id, research={**CLAIMS, "story": {"hooks": [], "warnings": [], "new_title": "새 제목일까?"}})
    post(client, sf_id, "new-title", accept=True)
    forward(client, sf_id)
    assert sf_row(sf_id).title == "새 제목일까?" and sf_row(sf_id).status == FINAL and calls["video"]() == 0


def test_finished_one_can_clear_room_for_a_new_script(done):
    """올린 파일이 든 예전 대본이 가득 차도, 완성한 편에서 지우고 다시 조사할 수 있다."""
    client, _, sf_id, _ = done
    _finished(client, sf_id, models.SF_APPROVED)
    parked = [{"key": f"k{n}", "scenes": [{"n": 1, "text": f"예전 {n}"}], "assets": {}, "voice": {}} for n in range(kept.OLDER_MAX)]
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.options = {**sf.options, kept.OLDER_KEY: parked}
        session.commit()
    assert client.delete(f"/api/shortforms/{sf_id}/older-scripts/k0").status_code == 200
    assert len(view(client, sf_id)["older_scripts"]) == kept.OLDER_MAX - 1 and view(client, sf_id)["status"] == models.SF_APPROVED
    set_sf(sf_id, status=models.SF_CANCELLED)
    assert client.delete(f"/api/shortforms/{sf_id}/older-scripts/k1").status_code == 409


def test_old_parts_still_open_and_edit(done):
    """#159 전 대본(비밀·원리·정리·쓸모)은 그대로 열리고 고쳐지고 영상까지 다시 만들어진다."""
    client, _, sf_id, calls = done
    old = ("시작", "비밀", "원리", "정리", "쓸모", "맺음")
    story = {"hooks": ["가"], "hook": "가", "question": "왜?", "answer": "답", "thread": "끈", "useful": "쓸모", "drop": [], "warnings": []}
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.scenes = [{**scene, "part": old[min(i, 5)]} for i, scene in enumerate(sf.scenes)]
        sf.research = {**sf.research, "story": story}
        session.commit()
    out = view(client, sf_id)
    assert out["scenes"][1]["part"] == "비밀" and out["visuals"][0]["change"] == "" and out["research"]["story"]["question"] == "왜?"
    scenes = sf_row(sf_id).scenes
    out = post(client, sf_id, "scenes/2/text", text="바나나는 사실 풀에서 납니다.")
    assert out["scenes"][1]["part"] == "비밀" and not any("장면 차례" in w for w in out["research"]["story"]["warnings"])
    set_sf(sf_id, scenes=scenes)  # 읽는 말을 되돌려 목소리를 이어 쓴다
    forward(client, sf_id)
    post(client, sf_id, "back", to="voice")
    post(client, sf_id, "render", voice_mode="upload", again=True, motion=False)
    run_until(sf_id, FINAL)
    assert calls["video"]() == 1
