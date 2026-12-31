"""손으로 고치거나 붙여 넣은 대본은 밀려나도 [더 예전 대본]에 남는다(이슈 #286)."""

from sqlalchemy import delete

from app import models
from app.db import SessionLocal
from app.shortform import rewrite
from tests.test_accounts import accounts  # noqa: F401
from tests.test_muse_feed import feed, make_token, muse_env  # noqa: F401
from tests.test_muse_results import env, needs_ffmpeg  # noqa: F401
from tests.test_muse_shortform import row, set_sf, sf_env, view  # noqa: F401
from tests.test_shortform_narration import heard, make, post, recording, sf_row, take, upload  # noqa: F401
from tests.test_shortform_rewrite import done, script_done  # noqa: F401
from tests.test_shortform_voice_reuse import answer, finished, finished_old_way, run_until, studio  # noqa: F401

pytestmark = needs_ffmpeg

EDITED = "손으로 고친 문장이에요."


def _plain(sf_id: int) -> None:
    """올린 것도 목소리도 없는(뮤즈에게 받아 둔 목소리도 없는), 대본 확인의 편."""
    with SessionLocal() as session:
        session.execute(delete(models.MuseRequest).where(models.MuseRequest.shortform_id == sf_id))
        session.commit()
    set_sf(sf_id, status=models.SF_SCRIPT_REVIEW, voice_path="", voice_seconds=0.0, voice_words=None, video_path="")


def _edit(client, sf_id: int, text: str = EDITED) -> None:
    post(client, sf_id, "scenes/2/text", text=text)


def _again(client, sf_id: int, hook: str) -> None:
    post(client, sf_id, "rewrite", hook=hook)
    script_done(sf_id)


def _texts(entry: dict) -> list[str]:
    return [scene["text"] for scene in entry["scenes"]]


def _older(sf_id: int) -> list[dict]:
    return (sf_row(sf_id).options or {}).get("older_scripts") or []


def test_edited_script_survives_two_rewrites_and_comes_back(done):
    client, _, sf_id, _ = done
    _plain(sf_id)
    _edit(client, sf_id)
    _again(client, sf_id, "첫 번째 새 첫마디예요.")
    _again(client, sf_id, "두 번째 새 첫마디예요.")
    assert [EDITED in _texts(one) for one in _older(sf_id)] == [True]
    key = view(client, sf_id)["older_scripts"][0]["key"]
    post(client, sf_id, "previous-script", key=key)
    assert EDITED in _texts({"scenes": sf_row(sf_id).scenes})
    # 되돌린 뒤 다시 두 번 써도 표시가 대본을 따라온다
    _again(client, sf_id, "세 번째 새 첫마디예요.")
    _again(client, sf_id, "네 번째 새 첫마디예요.")
    assert any(EDITED in _texts(one) for one in _older(sf_id))


def test_untouched_script_is_still_dropped(done):
    client, _, sf_id, _ = done
    _plain(sf_id)
    _again(client, sf_id, "첫 번째 새 첫마디예요.")
    _again(client, sf_id, "두 번째 새 첫마디예요.")
    assert _older(sf_id) == []


def test_new_script_does_not_inherit_the_mark(done):
    client, _, sf_id, _ = done
    _plain(sf_id)
    _edit(client, sf_id)
    _again(client, sf_id, "첫 번째 새 첫마디예요.")
    _again(client, sf_id, "두 번째 새 첫마디예요.")
    _again(client, sf_id, "세 번째 새 첫마디예요.")
    assert len(_older(sf_id)) == 1


def test_pasted_script_survives(done):
    client, _, sf_id, _ = done
    _plain(sf_id)
    lines = ["붙여 넣은 첫 줄이에요.", "붙여 넣은 둘째 줄이에요.", "붙여 넣은 셋째 줄이에요.", "붙여 넣은 넷째 줄이에요.", "붙여 넣은 다섯째 줄이에요.", "붙여 넣은 여섯째 줄이에요."]
    post(client, sf_id, "paste", text="\n".join(lines), title="붙여 넣은 제목")
    script_done(sf_id)
    post(client, sf_id, "research")
    script_done(sf_id)
    post(client, sf_id, "rewrite")
    script_done(sf_id)
    assert any(_texts(one)[0] == lines[0] for one in _older(sf_id))


def test_edit_after_new_script_survives_cancel_of_going_back(done):
    """영상 확인에서 대본을 다시 쓰고, 새 대본을 손본 뒤 [돌아가기 취소]: 손본 새 대본이 남고, 그다음 다시 써도 남는다."""
    client, _, sf_id, _ = done
    _again(client, sf_id, "첫 번째 새 첫마디예요.")
    _edit(client, sf_id)
    post(client, sf_id, "back/cancel")
    out = sf_row(sf_id)
    assert EDITED in _texts(out.options["previous_script"])
    set_sf(sf_id, status=models.SF_SCRIPT_REVIEW)
    _again(client, sf_id, "두 번째 새 첫마디예요.")
    assert any(EDITED in _texts(one) for one in _older(sf_id))


# ---------- 자리가 찼을 때 ----------

def _entry(name: str, at: int, hand: bool = False, voice: bool = False) -> dict:
    return {"id": name, "key": name, "at": f"2026-01-0{at}", "scenes": [{"n": 1, "text": name}], "assets": {},
            "research": {"by_hand": True} if hand else {},
            "voice": {"path": f"{name}.m4a", "options": {}} if voice else None}


def _full_piece(previous: dict, older: list[dict]) -> models.Shortform:
    return models.Shortform(options={"previous_script": previous, "older_scripts": older}, scenes=[{"n": 1, "text": "지금"}])


def _push(sf: models.Shortform) -> list[str]:
    assert rewrite.full(sf) == ""
    rewrite.push_out(sf, rewrite.previous(sf))
    return [one["id"] for one in sf.options.get("older_scripts", [])]


def test_full_with_edited_only_drops_the_oldest():
    sf = _full_piece(_entry("new", 4, hand=True), [_entry(n, at, hand=True) for n, at in (("c", 3), ("b", 2), ("a", 1))])
    assert _push(sf) == ["new", "c", "b"]


def test_full_with_files_only_still_blocks_and_drops_a_new_edited_one():
    files = [_entry(n, at, voice=True) for n, at in (("c", 3), ("b", 2), ("a", 1))]
    sf = _full_piece(_entry("new", 4, voice=True), files)
    assert "3개까지" in rewrite.full(sf) and "하나" in rewrite.full(sf)
    sf = _full_piece(_entry("new", 4, hand=True), files)
    assert _push(sf) == ["c", "b", "a"]


def test_full_and_mixed_makes_room_from_edited_only():
    older = [_entry("c", 3, voice=True), _entry("edit", 2, hand=True), _entry("a", 1, voice=True)]
    assert _push(_full_piece(_entry("new", 4, voice=True), older)) == ["new", "c", "a"]
    assert _push(_full_piece(_entry("new", 4, hand=True), older)) == ["new", "c", "a"]


def test_unmarked_entries_count_as_before():
    """표시 없는 예전 편(되돌리기로 올린 파일 없이 들어간 대본도)은 지금처럼 자리를 차지하고 저절로 지우지 않는다."""
    sf = _full_piece(_entry("new", 4, voice=True), [_entry(n, at) for n, at in (("c", 3), ("b", 2), ("a", 1))])
    assert "3개까지" in rewrite.full(sf)
