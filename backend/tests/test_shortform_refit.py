"""문장을 고친 장면의 그림 지시 맞추기(이슈 #170, app/shortform/refit.py). 하겐다즈 편: 문장은 '납품하던 집'으로 고쳤는데 그림 지시는
'통이 사라지고 빈 선반만'으로 남아 말과 화면이 반대였다. Claude는 가짜, 그림은 가짜 제공자."""

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, users, worker
from app.ai import claude_code
from app.ai import shortform as writer
from app.ai import shortform_refit as ai
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, picture_review, providers, refit, review

M = models
OLD = "통들이 사라집니다"
NEW = "창업자 가족은 원래 여러 가게에 아이스크림을 납품하던 집이었죠"
OTHERS = ["첫 장면입니다", "가게 이야기입니다", "마지막 장면입니다"]
PLAN = {"keep": False, "shot": "wide", "setting": "a delivery yard", "change": "빈 수레 → 가득 실은 수레", "action": "crates are loaded on a cart",
        "hero": False}


class Claude:
    """고친 장면을 묻는 대로 답한다. answer(n)이 그 장면의 답, broken이면 실패."""

    def __init__(self):
        self.asked: list[str] = []
        self.answer = lambda n: PLAN
        self.broken: Exception | None = None

    def __call__(self, prompt: str) -> str:
        self.asked.append(prompt)
        if self.broken:
            raise self.broken
        numbers = [int(n) for n in re.findall(r"^## 장면 (\d+)$", prompt, re.M)]
        return json.dumps({"scenes": [{"n": n, **self.answer(n)} for n in numbers]})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    def wipe():
        with SessionLocal() as session:
            for table in (M.ShortformAsset, M.Shortform, M.AiUsage):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)

    monkeypatch.setattr(get_settings(), "shortform_image_provider", "fake")
    monkeypatch.setattr(get_settings(), "shortform_tts_provider", "none")
    monkeypatch.setattr(picture_review, "on", lambda: False)
    wipe()
    yield
    wipe()


@pytest.fixture
def claude(monkeypatch):
    made = Claude()
    monkeypatch.setattr(writer, "_fake", lambda: False)
    monkeypatch.setattr(writer, "_claude", made)
    return made


@pytest.fixture
def drawn(monkeypatch):
    prompts, real = [], providers.make_image

    def make(prompt, **extra):
        prompts.append(prompt)
        return real(prompt, **extra)

    monkeypatch.setattr(providers, "make_image", make)
    return prompts


@pytest.fixture
def client():
    with TestClient(app) as made:
        yield made


def _sf(texts=(OTHERS[0], OLD, OTHERS[1], OTHERS[2])) -> int:
    with SessionLocal() as session:
        parts = ["시작", "의문", "고비", "고비", "고비", "답", "지금", "맺음"]
        scenes = [{"n": n, "text": text, "seconds": 3.0, "claim_ids": [], "names": [], "part": parts[n - 1], "visual": {
            "kind": "gen_image", "action": f"picture {n}", "change": "앞 → 뒤", "shot": "macro", "prompt": f"picture {n}"}}
            for n, text in enumerate(texts, start=1)]
        sf = M.Shortform(owner_id=users.local_user(session).id, status=M.SF_ASSETS_QUEUED, topic="주제", title="제목", seed="주제", target_seconds=55,
                         scenes=scenes, topic_approved_at=M._now(), script_approved_at=M._now(), options={})
        session.add(sf)
        session.commit()
        return sf.id


def _row(sf_id: int) -> M.Shortform:
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        _ = list(sf.assets)
        return sf


def _run(sf_id: int) -> M.Shortform:
    for _ in range(30):
        if _row(sf_id).status not in (M.SF_ASSETS_QUEUED, M.SF_ASSETS_WORKING):
            break
        assert worker.process_shortform() is True
    sf = _row(sf_id)
    assert sf.status == M.SF_VOICE_WAIT, sf.error
    return sf


def _post(client, sf_id: int, path: str, **data) -> dict:
    state = client.get(f"/api/shortforms/{sf_id}").json()
    response = client.post(f"/api/shortforms/{sf_id}/{path}", json={"base_updated_at": state["updated_at"], **data})
    assert response.status_code == 200, response.text
    return response.json()


def _edit(client, sf_id: int, n: int, text: str) -> dict:
    return _post(client, sf_id, f"scenes/{n}/text", text=text)


def _approve(client, sf_id: int) -> M.Shortform:
    _post(client, sf_id, "approve-script")
    return _run(sf_id)


def _pictures(sf) -> dict[int, int]:
    return {n: asset.id for n, asset in jobs.live_assets(sf).items()}


def test_only_the_edited_scene_is_refit_and_redrawn(client, claude, drawn):
    sf_id = _sf()
    before = _pictures(_run(sf_id))
    assert len(drawn) == 4 and not claude.asked
    out = _edit(client, sf_id, 2, NEW)
    assert [s.get("picture_stale", False) for s in out["scenes"]] == [False, True, False, False]
    sf = _approve(client, sf_id)
    assert len(claude.asked) == 1 and re.findall(r"^## 장면 (\d+)$", claude.asked[0], re.M) == ["2"]
    assert OLD in claude.asked[0] and NEW in claude.asked[0] and OTHERS[0] in claude.asked[0] and OTHERS[1] in claude.asked[0]
    visual = sf.scenes[1]["visual"]
    assert visual["change"] == PLAN["change"] and visual["setting"] == PLAN["setting"] and PLAN["action"] in visual["prompt"]
    after = _pictures(sf)
    assert after[2] != before[2] and {n: after[n] for n in (1, 3, 4)} == {n: before[n] for n in (1, 3, 4)}
    assert len(drawn) == 5 and PLAN["action"] in drawn[-1]
    assert not any(refit.TEXT_KEY in s or refit.NOTE_KEY in s for s in sf.scenes)


def test_before_the_first_picture_the_new_directions_are_drawn(client, claude, drawn):
    sf_id = _sf()
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.status, sf.script_approved_at = M.SF_SCRIPT_REVIEW, None
        session.commit()
    _edit(client, sf_id, 2, NEW)
    _approve(client, sf_id)
    assert len(claude.asked) == 1 and len(drawn) == 4 and sum(PLAN["action"] in prompt for prompt in drawn) == 1


def test_keep_answer_keeps_the_picture(client, claude, drawn):
    sf_id = _sf()
    before = _run(sf_id)
    claude.answer = lambda n: {"keep": True}
    _edit(client, sf_id, 2, "통들이 모두 사라집니다")
    sf = _approve(client, sf_id)
    assert len(claude.asked) == 1 and _pictures(sf) == _pictures(before) and len(drawn) == 4
    assert sf.scenes[1]["visual"] == before.scenes[1]["visual"] and refit.TEXT_KEY not in sf.scenes[1]


@pytest.mark.parametrize("text", ["==통들이== 사라집니다", "통들이 / 사라집니다", "통 들이  사라 집니다"])
def test_marks_and_spaces_only_do_not_ask(client, claude, drawn, text):
    sf_id = _sf()
    before = _pictures(_run(sf_id))
    out = _edit(client, sf_id, 2, text)
    assert not any(s.get("picture_stale") for s in out["scenes"])
    assert _pictures(_approve(client, sf_id)) == before and not claude.asked and len(drawn) == 4


def test_edited_back_to_the_pictured_sentence_does_not_ask(client, claude):
    sf_id = _sf()
    _run(sf_id)
    _edit(client, sf_id, 2, NEW)
    _edit(client, sf_id, 2, OLD)
    _approve(client, sf_id)
    assert not claude.asked


def test_failure_keeps_old_directions_and_says_so_then_retries(client, claude, drawn):
    sf_id = _sf()
    before = _run(sf_id)
    claude.broken = claude_code.ClaudeLimitError("한도")
    _edit(client, sf_id, 2, NEW)
    sf = _approve(client, sf_id)
    assert sf.scenes[1]["visual"] == before.scenes[1]["visual"] and _pictures(sf) == _pictures(before) and len(drawn) == 4
    assert sf.scenes[1][refit.NOTE_KEY] == refit.FAILED_NOTE
    state = client.get(f"/api/shortforms/{sf_id}").json()
    assert any(refit.FAILED_NOTE in w for w in state["visuals"][1]["quality_warnings"])
    claude.broken = None
    _post(client, sf_id, "back", to="script")
    sf = _approve(client, sf_id)
    assert sf.scenes[1]["visual"]["change"] == PLAN["change"] and refit.NOTE_KEY not in sf.scenes[1] and len(drawn) == 5


def test_old_episode_without_remembered_sentence_is_left_alone(client, claude, drawn):
    sf_id = _sf()
    before = _pictures(_run(sf_id))
    _post(client, sf_id, "back", to="script")
    assert _pictures(_approve(client, sf_id)) == before and not claude.asked and len(drawn) == 4


def test_uploaded_picture_is_not_touched(client, claude, drawn):
    sf_id = _sf()
    _run(sf_id)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        asset = jobs.live_assets(sf)[2]
        asset.kind, asset.provider = M.SF_ASSET_UPLOAD, "upload"
        mine, path = asset.id, asset.path
        session.commit()
    _edit(client, sf_id, 2, NEW)
    sf = _approve(client, sf_id)
    assert jobs.live_assets(sf)[2].id == mine and (Path(get_settings().upload_dir) / path).is_file() and len(drawn) == 4
    assert sf.scenes[1]["visual"]["change"] == PLAN["change"]  # 지시(지시문 복사)는 새 문장에 맞춘다


def test_no_room_to_draw_keeps_the_old_picture(client, claude, drawn, monkeypatch):
    sf_id = _sf()
    before = _pictures(_run(sf_id))
    _edit(client, sf_id, 2, NEW)
    _post(client, sf_id, "approve-script")
    monkeypatch.setattr(jobs, "_locked_spend_reason", lambda session, usd: "이번 달 한도를 넘었어요")
    sf = _run(sf_id)
    assert _pictures(sf) == before and len(drawn) == 4 and sf.scenes[1][refit.NOTE_KEY].startswith(refit.NOT_DRAWN_NOTE)


def test_remembered_sentence_follows_the_scene_when_one_is_cut(client, claude):
    sf_id = _sf(("첫 장면입니다", "빼도 되는 말입니다", "넘기고 싶은 장면입니다", OLD, "다섯째 말입니다", "답입니다", "지금 이야기입니다", "맺는 말입니다"))
    _run(sf_id)
    _edit(client, sf_id, 4, NEW)
    out = _post(client, sf_id, "scenes/3/cut")
    assert [s["n"] for s in out["scenes"] if s.get("picture_stale")] == [3]
    _approve(client, sf_id)
    assert re.findall(r"^## 장면 (\d+)$", claude.asked[0], re.M) == ["3"] and NEW in claude.asked[0]


def test_reveal_is_only_rewritten_where_it_was():
    plan = ai.finish({"scenes": [{"n": 1, **PLAN, "reveal": "the pump inside"}]}, [1])[1]
    assert "reveal" not in ai.apply({"kind": "gen_image", "action": "a"}, plan, "")
    had = ai.apply({"kind": "gen_image", "action": "a", "reveal": "old"}, plan, "")
    assert had["reveal"] == "the pump inside" and had["shot"] == "front"


def test_an_old_movement_does_not_stay_with_a_new_direction():
    """새 지시에 change가 없으면 비운다: 예전 문장의 움직임을 새 그림에 시키지 않는다(#293)."""
    visual = {"kind": "gen_image", "action": "old", "setting": "a tower", "change": "매끈함 → 금이 번짐", "shot": "wide"}
    new = ai.apply(visual, {**PLAN, "change": "", "reveal": "", "label": ""}, "")
    assert new["change"] == "" and new["action"] == PLAN["action"]


def test_missing_scene_in_answer_is_not_accepted():
    with pytest.raises(writer.ShapeError):
        ai.finish({"scenes": [{"n": 1, "keep": True}]}, [1, 2])


# ---------- 글자 카드([메인] 댓글: 소주병 편) ----------

SOJU_OLD = "2024년 회수율은 76.3%입니다"
SOJU_NEW = "대신 회사마다 병이 달라지면, 빈 병을 골라 다시 쓰기가 더 번거롭습니다"


@pytest.fixture(autouse=True)
def _unlocked(monkeypatch):
    """사실 색 잠금은 여기서 보는 것이 아니다(출처 없는 시험용 사실은 빨강이 된다)."""
    monkeypatch.setattr(review, "script_blockers", lambda sf: [])


def _card_sf(text: str = SOJU_OLD) -> int:
    sf_id = _sf((OTHERS[0], text, OTHERS[1], OTHERS[2]))
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.scenes = [{**s, "claim_ids": ["c1"], "visual": {**s["visual"], "kind": "card"}} if s["n"] == 2 else s for s in sf.scenes]
        sf.research = {"claims": [{"id": "c1", "kind": "year", "value": "2022", "unit": "년", "text": "2022년 비표준 소주병 재사용률",
                                   "color": "green", "used": True}]}
        session.commit()
    return sf_id


def _live(sf, n: int = 2):
    return jobs.live_assets(sf)[n]


@pytest.mark.parametrize("answer", [PLAN, {"keep": True}, None])
def test_card_without_numbers_in_the_new_sentence_becomes_a_picture(client, claude, drawn, answer):
    sf_id = _card_sf()
    before = _run(sf_id)
    assert _live(before).kind == M.SF_ASSET_CARD
    background = jobs.card_background(before, _live(before))
    assert background
    if answer is None:
        claude.broken = claude_code.ClaudeLimitError("한도")
    else:
        claude.answer = lambda n: answer
    _edit(client, sf_id, 2, SOJU_NEW)
    sf = _approve(client, sf_id)
    picture = _live(sf)
    assert picture.kind == M.SF_ASSET_GEN_IMAGE and picture.status == M.SF_ASSET_DONE and sf.scenes[1]["visual"]["kind"] == "gen_image"
    if answer is PLAN:  # 지시가 달라졌으면 새 그림, 아니면 카드의 배경 그림을 그대로(0원)
        assert picture.path != background and len(drawn) == 5
    else:
        assert picture.path == background and len(drawn) == 4
    assert (Path(get_settings().upload_dir) / picture.path).is_file()


def test_card_words_found_in_sentence_or_facts_stay(client, claude, drawn):
    sf_id = _card_sf()
    _run(sf_id)
    claude.answer = lambda n: {"keep": True}
    _edit(client, sf_id, 2, "2024년에도 회수율은 70%가 넘습니다")  # 카드의 2022년은 이 장면의 사실에 있다
    sf = _approve(client, sf_id)
    assert _live(sf).kind == M.SF_ASSET_CARD


def test_typed_card_words_that_are_gone_drop_the_card(client, claude, drawn):
    sf_id = _card_sf()
    _run(sf_id)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        jobs.live_assets(sf)[2].prompt = "76.3%"
        session.commit()
    claude.answer = lambda n: {"keep": True}
    _edit(client, sf_id, 2, "2024년에는 덜 돌아왔습니다")
    assert _live(_approve(client, sf_id)).kind == M.SF_ASSET_GEN_IMAGE


def test_card_not_drawn_yet_is_drawn_as_a_picture(client, claude, drawn):
    sf_id = _card_sf()
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.status, sf.script_approved_at = M.SF_SCRIPT_REVIEW, None
        session.commit()
    claude.answer = lambda n: {"keep": True}
    _edit(client, sf_id, 2, SOJU_NEW)
    sf = _approve(client, sf_id)
    assert _live(sf).kind == M.SF_ASSET_GEN_IMAGE and len(drawn) == 4


def test_untouched_card_stays(client, claude, drawn):
    sf_id = _card_sf("회수율 이야기입니다")
    _run(sf_id)
    _edit(client, sf_id, 3, NEW)
    assert _live(_approve(client, sf_id)).kind == M.SF_ASSET_CARD


# ---------- #173 검토 ----------

def test_approving_again_from_the_video_retries_a_failed_scene(client, claude, drawn, monkeypatch):
    """영상 확인에서 돌아와 아무것도 안 바꾸고 승인: 예전 지시로 남은 장면이 있으면 예전 영상으로 돌아가지 않고 다시 맞춘다."""
    sf_id = _sf()
    _run(sf_id)
    claude.broken = claude_code.ClaudeLimitError("한도")
    _edit(client, sf_id, 2, NEW)
    _approve(client, sf_id)
    video = Path(get_settings().upload_dir) / "shortforms" / str(sf_id) / "video-1.mp4"
    video.write_bytes(b"video")
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.status, sf.video_path, sf.video_seconds = M.SF_FINAL_REVIEW, f"shortforms/{sf_id}/video-1.mp4", 12.0
        session.commit()
    claude.broken = None
    _post(client, sf_id, "back", to="script")
    assert client.get(f"/api/shortforms/{sf_id}").json()["undo"]["unchanged"]
    sf = _approve(client, sf_id)
    assert len(claude.asked) == 2 and sf.scenes[1]["visual"]["change"] == PLAN["change"] and len(drawn) == 5


def test_redrawing_clears_the_not_drawn_note(client, claude, drawn, monkeypatch):
    sf_id = _sf()
    _run(sf_id)
    _edit(client, sf_id, 2, NEW)
    _post(client, sf_id, "approve-script")
    with monkeypatch.context() as full:
        full.setattr(jobs, "_locked_spend_reason", lambda session, usd: "이번 달 한도를 넘었어요")
        _run(sf_id)
    _post(client, sf_id, "scenes/2/redraw")
    sf = _run(sf_id)
    assert refit.NOTE_KEY not in sf.scenes[1] and len(drawn) == 5


def test_redrawing_keeps_the_not_refit_note():
    sf = M.Shortform(scenes=[{"n": 1, refit.NOTE_KEY: f"{refit.FAILED_NOTE} {refit.NOT_DRAWN_NOTE} 한도"},
                             {"n": 2, refit.NOTE_KEY: f"{refit.CARD_NOTE} 꺼짐"}])
    refit.redrawn(sf, [1, 2])
    assert sf.scenes == [{"n": 1, refit.NOTE_KEY: refit.FAILED_NOTE}, {"n": 2}]
