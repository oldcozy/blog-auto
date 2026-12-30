"""장면 영상을 사용자가 올리는 길(이슈 #216): "내가 올리기"로 승인하기, 두 장면에 올린 것 바꾸기. 여러 개를 차례로 올리는 것은 화면이
장면 하나 올리기를 잇따라 부르는 것이라(BulkUpload.tsx) 눌러 본 점검은 docs/tasks/shortform-ux/bulk.mjs에 있다.

그림·Claude·노트북 프로그램은 다른 시험의 가짜를 쓴다."""

import io
from pathlib import Path

import pytest
from PIL import Image

from app import models as M
from app import worker
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import jobs, providers, refit
from tests.test_shortform_approve_line import _photo, _step, ids, line
from tests.test_shortform_assets import _other_user_id
from tests.test_shortform_button_names import SCREENS, flat
from tests.test_shortform_doll import _act as act
from tests.test_shortform_doll import _env as _doll_env  # noqa: F401
from tests.test_shortform_doll import _finish as finish
from tests.test_shortform_doll import _get as get
from tests.test_shortform_doll import _make as make_doll
from tests.test_shortform_doll import _pictures as pictures
from tests.test_shortform_doll import _pump as pump
from tests.test_shortform_doll import claude, client, program, renders  # noqa: F401


def upload(client, sf_id: int, n: int, color: str, expect: int = 200) -> dict:
    out = io.BytesIO()
    Image.new("RGB", (1080, 1920), color).save(out, "PNG")
    response = client.post(f"/api/shortforms/{sf_id}/scenes/{n}/upload", files={"file": (f"{color}.png", out.getvalue())},
                           data={"base_updated_at": get(client, sf_id)["updated_at"]})
    assert response.status_code == expect, response.text
    return response.json()


def color(sf_id: int, n: int) -> str:
    """장면 n에 지금 붙은 그림의 색."""
    with SessionLocal() as session:
        asset = jobs.live_assets(session.get(M.Shortform, sf_id)).get(n)
        if asset is None:
            return ""
        with Image.open(Path(get_settings().upload_dir) / asset.path) as opened:
            r, _, b = opened.convert("RGB").getpixel((5, 5))
        return "red" if r > 200 else "blue" if b > 200 else "other"


def own(client, sf_id: int) -> dict:
    return act(client, sf_id, "approve-script", pictures="own")


# ---------- 승인할 때 고르기 ----------

@pytest.mark.parametrize("look", ["photo", "doll"])
def test_own_pictures_starts_nothing(client, program, claude, monkeypatch, look):
    sf_id = _photo(client, monkeypatch, "codex") if look == "photo" else make_doll(4)
    monkeypatch.setattr(providers, "make_image", lambda *args, **kwargs: pytest.fail("그림을 만들었다"))
    monkeypatch.setattr(refit.ai, "ask", lambda *args, **kwargs: pytest.fail("Claude에게 물었다"))
    assert get(client, sf_id)["approve_line_own"] == "AI가 만들기 시작하지 않아요. 다음 화면에서 장면마다 영상이나 그림을 올려요."
    sf = own(client, sf_id)
    assert sf["status"] == "voice_wait" and sf["script_approved_at"] and sf["options"]["own_pictures"] is True
    assert sf["assets"] == [] and sf["missing_pictures"] == [1, 2, 3, 4]
    assert not worker.process_shortform() and program.draw() is None
    assert claude.asked == [] and get(client, sf_id)["status"] == "voice_wait"


def test_the_default_is_still_ai(client, program, claude):
    sf_id = make_doll(3)
    sf = act(client, sf_id, "approve-script")
    assert sf["status"] == "assets_queued" and "own_pictures" not in sf["options"]
    worker.process_shortform()
    assert set(ids(sf_id)) == {1, 2, 3}


def test_approving_again_with_ai_fills_the_blanks(client, monkeypatch):
    sf_id = _photo(client, monkeypatch, "codex")
    own(client, sf_id)
    upload(client, sf_id, 2, "red")
    act(client, sf_id, "back", to="script")
    assert line(client, sf_id) == "장면 1, 3, 4의 그림을 새로 만들어요. 나머지 장면은 그대로예요."
    assert get(client, sf_id)["approve_line_own"] == "AI가 만들기 시작하지 않아요. 장면 1, 3, 4에 넣을 영상이나 그림을 다음 화면에서 올려요. 나머지 장면은 그대로예요."
    assert "own_pictures" not in act(client, sf_id, "approve-script")["options"]
    _step(sf_id)
    assert set(ids(sf_id)) == {1, 2, 3, 4} and color(sf_id, 2) == "red"


def test_own_pictures_does_not_loosen_the_approval(client, monkeypatch):
    sf_id = _photo(client, monkeypatch, "codex")
    with SessionLocal() as session:
        session.get(M.Shortform, sf_id).research = {"claims": [{"id": "c1", "text": "거짓", "color": "red", "used": True, "source_ids": []}]}
        session.commit()
    assert "빨강" in act(client, sf_id, "approve-script", expect=409, pictures="own")["detail"]
    assert get(client, sf_id)["status"] == "script_review" and get(client, sf_id)["approve_line_own"] == ""


def test_asking_ai_for_one_scene_makes_only_that_scene(client, program, claude, monkeypatch):
    """빈 장면이 여럿이어도 한 장면만 시키면 그 장면만 만든다."""
    sf_id = _photo(client, monkeypatch, "codex")
    own(client, sf_id)
    act(client, sf_id, "scenes/4/redraw")
    _step(sf_id)
    assert set(ids(sf_id)) == {4}
    doll_id = make_doll(3)
    own(client, doll_id)
    act(client, doll_id, "scenes/2/remake")
    worker.process_shortform()
    assert set(ids(doll_id)) == {2}


def test_an_edited_sentence_keeps_its_picture_and_says_so(client, program, claude):
    sf_id = make_doll(3)
    pictures(client, program, sf_id)
    before, asked = ids(sf_id), len(claude.asked)
    act(client, sf_id, "scenes/2/text", text="강아지가 그릇을 엎어요")
    assert get(client, sf_id)["approve_line_own"] == "AI가 만들기 시작하지 않아요. 지금 있는 그림과 영상을 그대로 써요. 장면 2의 그림은 문장을 고치기 전 것 그대로예요."
    sf = own(client, sf_id)
    assert sf["status"] == "voice_wait" and ids(sf_id) == before and len(claude.asked) == asked
    assert [v["n"] for v in sf["visuals"] if any(refit.OWN_NOTE in w for w in v["quality_warnings"])] == [2]
    act(client, sf_id, "scenes/1/remake")  # 다른 장면을 시켜도 그대로 두기로 한 장면은 그대로
    worker.process_shortform()
    after = ids(sf_id)
    assert after[1] != before[1] and after[2] == before[2] and after[3] == before[3]
    pump(program, sf_id)
    assert any(refit.OWN_NOTE in w for w in get(client, sf_id)["visuals"][1]["quality_warnings"])
    act(client, sf_id, "scenes/2/remake")  # 그 장면을 시키면 새 문장으로 짜고 알림도 지운다
    worker.process_shortform()
    pump(program, sf_id)
    assert ids(sf_id)[2] != before[2] and not any(refit.OWN_NOTE in w for v in get(client, sf_id)["visuals"] for w in v["quality_warnings"])


def test_the_note_goes_away_when_the_person_replaces_the_picture(client, program, claude):
    sf_id = make_doll(2)
    pictures(client, program, sf_id)
    act(client, sf_id, "scenes/2/text", text="강아지가 그릇을 엎어요")
    own(client, sf_id)
    assert not any(v["quality_warnings"] for v in upload(client, sf_id, 2, "red")["visuals"])


def test_going_back_while_drawing_then_choosing_own_drops_the_queue(client, monkeypatch):
    sf_id = _photo(client, monkeypatch, "codex")
    act(client, sf_id, "approve-script")
    _step(sf_id)
    act(client, sf_id, "back", to="script")
    sf = own(client, sf_id)
    assert sf["missing_pictures"] == [1, 2, 3, 4] and not worker.process_shortform()


def test_going_back_without_a_change_still_keeps_the_video(client, program, claude, renders):
    sf_id = make_doll(2)
    pictures(client, program, sf_id)
    act(client, sf_id, "render", voice_mode="none", again=True)
    finish(client, program, sf_id)
    act(client, sf_id, "back", to="script")
    assert "새로 만들지 않아요" in get(client, sf_id)["approve_line_own"]
    assert own(client, sf_id)["status"] == "final_review"


# ---------- 순서 고치기 ----------

@pytest.fixture
def two(client, monkeypatch):
    """장면 1에 빨강, 2에 파랑을 올린 편. 3·4는 비어 있다."""
    sf_id = _photo(client, monkeypatch, "codex")
    own(client, sf_id)
    upload(client, sf_id, 1, "red")
    upload(client, sf_id, 2, "blue")
    return sf_id


def test_swap_two_uploads(client, two):
    before = {v["n"]: v for v in get(client, two)["visuals"]}
    sf = act(client, two, "scenes/1/swap", other=2)
    assert (color(two, 1), color(two, 2)) == ("blue", "red")
    now = {v["n"]: v for v in sf["visuals"]}
    assert now[1]["file_v"] != before[1]["file_v"] and now[1]["ready"] and now[2]["ready"]  # 화면이 예전 그림을 보이지 않게
    assert not [a for a in sf["assets"] if a["scene_no"] in (1, 2) and a["ai_generated"]]
    act(client, two, "scenes/2/swap", other=1)
    assert (color(two, 1), color(two, 2)) == ("red", "blue")


def test_swap_moves_to_an_empty_scene(client, two):
    sf = act(client, two, "scenes/1/swap", other=3)
    assert (color(two, 1), color(two, 3)) == ("", "red") and sf["missing_pictures"] == [1, 4]
    act(client, two, "scenes/1/swap", other=2)  # 빈 쪽에서 불러도 같다
    assert (color(two, 1), color(two, 2)) == ("blue", "")


def test_swap_keeps_the_size_warnings_with_the_file(client, two):
    small = io.BytesIO()
    Image.new("RGB", (640, 480), "red").save(small, "PNG")
    client.post(f"/api/shortforms/{two}/scenes/3/upload", files={"file": ("a.png", small.getvalue())}, data={"base_updated_at": get(client, two)["updated_at"]})
    sf = act(client, two, "scenes/3/swap", other=4)
    warned = {v["n"] for v in sf["visuals"] if v["quality_warnings"]}
    assert warned == {4}


def test_swap_refusals(client, two, monkeypatch):
    assert "올린 것이 없어요" in act(client, two, "scenes/3/swap", expect=409, other=4)["detail"]
    act(client, two, "scenes/1/swap", expect=409, other=1)
    act(client, two, "scenes/1/swap", expect=404, other=9)  # 이 편에 없는 장면
    act(client, two, "scenes/9/swap", expect=404, other=1)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, two)
        sf.assets.append(M.ShortformAsset(scene_no=3, kind="gen_image", status=M.SF_ASSET_DONE, path="x.png", ai_generated=True))
        session.commit()
    assert "직접 올린" in act(client, two, "scenes/1/swap", expect=409, other=3)["detail"]
    assert (color(two, 1), color(two, 2)) == ("red", "blue")
    act(client, two, "scenes/4/redraw")  # 만드는 중
    assert "그림 대기" in act(client, two, "scenes/1/swap", expect=409, other=2)["detail"]
    act(client, two, "cancel")
    assert "그만둔" in act(client, two, "scenes/1/swap", expect=409, other=2)["detail"]


def test_swap_of_another_persons_episode_is_refused(client, two):
    owner = _other_user_id()
    with SessionLocal() as session:
        session.get(M.Shortform, two).owner_id = owner
        session.commit()
    act(client, two, "scenes/1/swap", expect=403, other=2)


def test_swapped_order_goes_into_the_video_and_back_can_be_cancelled(client, two, program, claude, renders):
    """바꾼 차례대로 영상에 들어가고, [돌아가기 취소]를 하면 바꾸기 전 차례로 돌아온다(#145)."""
    upload(client, two, 3, "red")
    upload(client, two, 4, "red")
    act(client, two, "scenes/1/swap", other=2)
    act(client, two, "render", voice_mode="none", motion=False)
    assert finish(client, program, two)["status"] == "final_review"
    front = {n: Path(visual.path).name for n, visual in renders.seen[-1].visuals.items()}
    with SessionLocal() as session:
        live = jobs.live_assets(session.get(M.Shortform, two))
        assert front == {n: Path(asset.path).name for n, asset in live.items()}
    assert color(two, 1) == "blue"
    act(client, two, "scenes/1/swap", other=2)
    assert get(client, two)["status"] == "voice_wait" and color(two, 1) == "red" and get(client, two)["undo"]["unchanged"] is False
    assert act(client, two, "back/cancel")["status"] == "final_review"
    assert (color(two, 1), color(two, 2)) == ("blue", "red")


def test_a_doll_episode_with_every_scene_uploaded_has_no_draft(client, program, claude):
    sf_id = make_doll(2)
    own(client, sf_id)
    assert get(client, sf_id)["finish"] is not None
    upload(client, sf_id, 1, "red")
    sf = upload(client, sf_id, 2, "blue")
    assert sf["missing_pictures"] == [] and sf["finish"] is None  # 화면이 "저화질 초안을 먼저 만들어요"라고 하지 않는다
    act(client, sf_id, "scenes/1/swap", other=2)
    assert (color(sf_id, 1), color(sf_id, 2)) == ("blue", "red")


# ---------- 화면(tsx의 줄. 눌러 본 점검은 docs/tasks/shortform-ux/bulk.mjs) ----------

def screen(name: str) -> str:
    return flat((SCREENS / name).read_text(encoding="utf-8"))


def test_the_approval_card_asks_who_adds_the_pictures():
    text = screen("[id]/ScriptStep.tsx")
    assert '{ own: false, label: "AI가 만들기" }, { own: true, label: "내가 올리기" }' in text
    assert "const own = ownPick ?? sf.options.own_pictures === true;" in text  # 고르지 않으면 AI
    assert 'own ? sf.approve_line_own ||' in text and 'own ? "own" : "ai"' in text


def test_several_files_go_through_the_one_scene_upload():
    """올리는 길은 하나다: 여러 개도 장면마다의 검사와 덮어쓰기 막기를 그대로 지난다. 이미 채운 장면은 보내기 전에 빠진다."""
    text = screen("[id]/BulkUpload.tsx")
    assert text.count("shortformApi.scene.upload(") == 2  # 처음과, 편이 바뀐 뒤 한 번 더
    assert "const empty = sf ? aiFillable(sf) : [];" in text and "if (!aiFillable(fresh).includes(n)) throw" in text
    assert "if (!aiFillable(now).includes(n)) throw" in text  # 파일마다 보내기 직전에도 본다
    for name in ("위로", "아래로", "빼기", "파일 더 고르기", "모두 취소"):
        assert f"{name} </Button>" in text, name


def test_the_look_card_does_not_promise_a_draft_to_an_uploaded_episode():
    assert 'look === "doll" && (sf.finish || !sf.script_approved_at) && " 저화질로 먼저 보고' in screen("[id]/LookCard.tsx")


def test_both_topic_lists_are_the_same_part():
    """주제 후보(27번): 두 화면이 같은 부품, 같은 버튼 이름을 쓴다."""
    part = screen("CandidateList.tsx")
    assert '{candidates.length ? "다른 후보 5개 받기" : "AI 후보 5개 받기"}' in part and "이 주제로 시작 </Button>" in part
    for name in ("new/page.tsx", "[id]/TopicStep.tsx"):
        text = screen(name)
        assert text.count("<CandidateList") == 1 and "css.pickList" not in text, name
        assert "이 후보로 시작" not in text and "다른 후보 받기" not in text, name
