"""대본 승인 버튼 위 한 줄(이슈 #198, jobs.approve_line): 적힌 장면과 정말 만들어지는 장면이 같은가. 목록의 인형 편 상태도 본다.

그림·Claude·노트북 프로그램은 다른 시험의 가짜를 쓴다."""

import re

import pytest
from sqlalchemy import delete

from app import models as M
from app import worker
from app.db import SessionLocal
from app.shortform import doll, jobs, providers
from tests import test_shortform_refit as photo
from tests.test_shortform_doll import _act as act
from tests.test_shortform_doll import _env as _doll_env  # noqa: F401
from tests.test_shortform_doll import _finish as finish
from tests.test_shortform_doll import _get as get
from tests.test_shortform_doll import _make as make_doll
from tests.test_shortform_doll import _pictures as pictures
from tests.test_shortform_doll import claude, client, program, renders  # noqa: F401


def line(client, sf_id: int) -> str:
    return get(client, sf_id)["approve_line"]


def ids(sf_id: int) -> dict[int, int]:
    with SessionLocal() as session:
        return {n: asset.id for n, asset in jobs.live_assets(session.get(M.Shortform, sf_id)).items()}


def test_doll_first_time_counts_every_scene(client, program, claude):
    sf_id = make_doll(3)
    assert line(client, sf_id) == "인형 장면 3개를 만들기 시작해요."
    assert get(client, sf_id)["status"] == "script_review"
    act(client, sf_id, "approve-script")
    assert line(client, sf_id) == ""  # 승인한 뒤에는 말할 것이 없다
    worker.process_shortform()
    assert set(ids(sf_id)) == {1, 2, 3}


def test_doll_after_an_edit_names_only_that_scene(client, program, claude):
    sf_id = make_doll(3)
    pictures(client, program, sf_id)
    before = ids(sf_id)
    act(client, sf_id, "scenes/2/text", text="강아지가 그릇을 엎어요")
    assert line(client, sf_id) == "장면 2의 인형 장면을 새로 만들어요. 나머지 장면은 그대로예요."
    act(client, sf_id, "approve-script")
    worker.process_shortform()
    after = ids(sf_id)
    assert [n for n in after if after[n] != before[n]] == [2]


def test_doll_going_back_without_a_change_makes_nothing(client, program, claude, renders):
    sf_id = make_doll(2)
    pictures(client, program, sf_id)
    act(client, sf_id, "render", voice_mode="none", again=True)
    assert finish(client, program, sf_id)["status"] == "final_review"
    act(client, sf_id, "back", to="script")
    assert "새로 만들지 않아요" in line(client, sf_id)
    assert act(client, sf_id, "approve-script")["status"] == "final_review"


def test_list_says_the_laptop_program_is_off_only_for_working_doll_episodes(client, claude):
    """목록에서 인형 편을 'AI 그림을 만들고 있어요'라고 하지 않으려면 목록 응답에도 인형 칸이 있어야 한다(#196 10번)."""
    sf_id = make_doll(2)
    one = lambda: next(sf for sf in client.get("/api/shortforms?scope=mine").json() if sf["id"] == sf_id)  # noqa: E731
    assert one()["motion"] is None and get(client, sf_id)["motion"]["doll"]["waiting"] == doll.IDLE_NOTES[doll.OFF_NOTE]
    act(client, sf_id, "approve-script")
    assert one()["motion"]["doll"]["waiting"] == doll.OFF_NOTE
    worker.process_shortform()
    assert one()["motion"]["doll"]["waiting"] == doll.OFF_NOTE
    with SessionLocal() as session:
        session.get(M.Shortform, sf_id).options = {"picture_look": {"look": "photo"}}
        session.execute(delete(M.ShortformAsset))
        session.commit()
    assert one()["motion"] is None  # 인형 편이 아니면 읽지 않는다


# ---------- 그림 편 ----------

KINDS = ("gen_image", "card", "upload", "gen_image")


@pytest.fixture
def pictured(client, monkeypatch):
    """그림 지시 맞추기(Claude)와 그림 그리기를 흉내 낸 그림 편. 돌려주는 것은 만드는 함수와, 뜻이 달라졌다고 답할지 정하는 칸."""
    answer = {"changed": True}
    monkeypatch.setattr(photo.refit.ai, "ask", lambda topic, title, hero, items: {
        item["n"]: {"action": "new thing", "shot": "wide", "setting": "street"} if answer["changed"] else None for item in items})
    monkeypatch.setattr(photo.refit.ai, "apply", lambda visual, plan, hero: {**visual, **plan})
    return answer


def _photo(client, monkeypatch, provider: str) -> int:
    monkeypatch.setattr(providers, "image_provider", lambda: provider)
    monkeypatch.setattr(providers, "image_off_reason", lambda: "" if provider != "none" else "AI 그림 만들기가 꺼져 있어요")
    sf_id = make_doll(4, look_="photo")
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.scenes = [{**scene, "visual": {"kind": kind, "prompt": "p", "action": "a", "shot": "wide", "setting": "s"}} for scene, kind in zip(sf.scenes, KINDS)]
        session.commit()
    return sf_id


def _step(sf_id: int) -> None:
    """승인 뒤 그림 걸음이 줄을 넣는 데까지(그리지는 않는다)."""
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        words = photo.refit.prepare(sf)
        if words is not None:
            photo.refit.save(session, sf, words, photo.refit.run(words))
        else:
            jobs.plan_assets(session, sf, fill=jobs._next_queued_asset(sf) is None and providers.auto_fill())
        session.commit()


def _named(text: str) -> set[int]:
    return {int(n) for group in re.findall(r"장면 (\d+(?:, \d+)*)(?!개|\d)", text) for n in group.split(", ")}


def test_photo_first_time_fills_every_scene_when_drawing_is_free(client, monkeypatch):
    sf_id = _photo(client, monkeypatch, "codex")
    assert line(client, sf_id) == "장면 4개의 그림을 만들기 시작해요."
    act(client, sf_id, "approve-script")
    _step(sf_id)
    assert set(ids(sf_id)) == {1, 2, 3, 4}


def test_photo_leaves_the_upload_scene_to_the_person_when_drawing_costs_money(client, monkeypatch):
    sf_id = _photo(client, monkeypatch, "fake")
    text = line(client, sf_id)
    assert text == "장면 1, 2, 4의 그림을 새로 만들어요. 장면 3에는 다음 단계에서 그림이나 영상 조각을 직접 올려 주세요."
    act(client, sf_id, "approve-script")
    _step(sf_id)
    assert set(ids(sf_id)) == {1, 2, 4}


@pytest.mark.parametrize("changed", [True, False])
def test_photo_after_edits_redraws_only_when_the_meaning_changed(client, monkeypatch, pictured, changed):
    """AI 그림은 뜻이 달라졌을 때만 새로 그리고, 올린 그림은 건드리지 않는다."""
    pictured["changed"] = changed
    sf_id = _photo(client, monkeypatch, "codex")
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        for n, kind in enumerate(KINDS, start=1):
            sf.assets.append(M.ShortformAsset(scene_no=n, kind=kind, status=M.SF_ASSET_DONE, path=f"x{n}.png", ai_generated=kind != "upload"))
        session.commit()
    act(client, sf_id, "scenes/1/text", text="강아지가 하늘을 날아요")
    act(client, sf_id, "scenes/3/text", text="강아지가 바다에 가요")
    text = line(client, sf_id)
    assert text == "장면 1의 그림은 고친 문장과 안 맞을 때만 새로 만들어요. 나머지 장면은 그대로예요."
    before = ids(sf_id)
    act(client, sf_id, "approve-script")
    _step(sf_id)
    after = ids(sf_id)
    redrawn = {n for n in after if after[n] != before[n]}
    assert redrawn == ({1} if changed else set()) and redrawn <= _named(text)
