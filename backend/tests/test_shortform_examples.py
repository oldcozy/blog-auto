"""본보기 꾸러미(이슈 #147, app/ai/examples): 고르기, 단계마다 끼우기, 물건이 옮겨 가지 않기, 끄기, [본보기로 기록]."""

import json
import re
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, users
from app.ai import examples
from app.ai import motion as motion_writer
from app.ai import shortform as writer
from app.clips import motion_recipe
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import example_book, sound

RESEARCH = {"claims": [{"id": "c1", "text": "줄이 끊어져도 안전장치가 잡는다"}, {"id": "c2", "text": "조속기가 속도를 잰다"}]}
TOPIC = "엘리베이터는 왜 안 떨어질까"


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        with SessionLocal() as session:
            for table in (models.ShortformMotion, models.ShortformMotionRun, models.Shortform):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(examples.user_root(), ignore_errors=True)

    wipe()
    yield
    wipe()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_built_in_example_is_complete():
    one = examples.built_in()[0]
    assert one.key == "fuel_nozzle" and len(one.data["scenes"]) == 13 and one.data["hero"].startswith("a dark-green fuel nozzle")
    assert [scene["n"] for scene in one.data["scenes"]] == list(range(1, 14))
    assert len(one.data["flow"]) == 13 and one.data["lessons"]
    for item in one.data["motions"]:
        motion_recipe.normalize(item["recipe"])  # 지금 엔진이 받는 레시피
    for item in one.data["sounds"]["sounds"]:
        assert item["name"] in sound.EFFECTS and item["level"] in sound.LEVELS
        assert 0 <= item["at"] < one.data["scenes"][item["scene"] - 1]["seconds"]


def test_blocks_are_short_and_say_not_to_copy(monkeypatch):
    assert examples.script_block(TOPIC) == ""  # 처음부터 든 편은 예전 짜임이라 대본에는 보이지 않는다(#159)
    monkeypatch.setattr(examples, "recorded", lambda owner: [examples.Example("x", {**examples.built_in()[0].data, "topic": TOPIC}, False)])
    blocks = [examples.script_block(TOPIC), examples.motion_block(TOPIC), examples.sound_block(TOPIC)]
    for block in blocks:
        assert "베끼지 않습니다" in block and len(block) < 2600
    assert "glsl" not in blocks[1] and not re.search(r"\bpath\b|polygon", blocks[1])  # 좌표·코드는 그 그림에서만 맞는다
    assert "주유" not in examples.picture_block(TOPIC) and "노즐" not in examples.picture_block(TOPIC)


def test_motion_block_leaves_out_effects_the_scene_cannot_use():
    assert "stream(" in examples.motion_block("기름이 관을 흐른다")
    assert "stream(" not in examples.motion_block("기름이 관을 흐른다", skip={"stream"})


def _script(word: str) -> str:
    made = json.loads(writer.fake_script(TOPIC, RESEARCH))
    made["scenes"][1]["text"] = f"{word}이 바로 버텨 줍니다."
    return json.dumps(made, ensure_ascii=False)


def _write(answers: list[str], topic: str = TOPIC):
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return answers[min(len(asked), len(answers)) - 1]

    return writer.write_script(topic, topic, RESEARCH, 3, 16, ask=ask), asked


def test_example_things_do_not_leak_into_another_topic():
    made, asked = _write([_script("노즐"), _script("안전장치")])
    assert "주유기" not in asked[0] and asked[0].count("보신각 종은 꼭 33번 울립니다") == 1  # 본보기는 story.EXAMPLES 하나만(#159)
    assert "옮겨 왔어요: 노즐" in asked[1]
    assert not examples.leaked(TOPIC, " ".join(scene["text"] for scene in made))
    assert any("안전장치" in scene["text"] for scene in made)


def test_prompt_sample_does_not_leak_either():
    made, asked = _write([_script("보신각"), _script("안전장치")])  # 대본 지시문에 든 본보기(보신각 종)의 물건도 같다
    assert "옮겨 왔어요: 보신각" in asked[1] and any("안전장치" in scene["text"] for scene in made)


def test_recorded_old_script_does_not_bring_back_the_old_order(monkeypatch):
    def block(parts):
        data = {"title": TOPIC, "scenes": [{"text": f"글 {part}"} for part in parts], "flow": parts}
        monkeypatch.setattr(examples, "recorded", lambda owner: [examples.Example("x", data, False)])
        return examples.script_block(TOPIC)
    old, new = block(["시작", "비밀", "원리", "정리", "쓸모", "맺음"]), block(["시작", "답", "이유", "이유", "이유", "맺음"])
    assert "비밀: " not in old and "[2단계: 차례]를 따릅니다" in old
    assert "답: " in new and "[2단계: 차례]" not in new
    middle = block(["시작", "의문", "고비", "답", "지금", "맺음"])  # 답을 뒤로 미루던 짜임(#291 전)도 되살리지 않는다
    assert "고비: " not in middle and "[2단계: 차례]를 따릅니다" in middle


def test_leak_never_makes_the_script_fail():
    made, asked = _write([_script("노즐"), _script("노즐")])  # 두 번 다 섞이면 쓴다(사람이 대본을 본다)
    assert made and len([a for a in asked if "옮겨 왔어요" in a]) == 1
    made, _ = _write([_script("노즐"), "{}"])  # 다시 물은 답이 깨지면 첫 답
    assert any("노즐" in scene["text"] for scene in made)


def test_own_topic_may_use_its_words():
    _, asked = _write([_script("노즐")], topic="주유 노즐은 왜 멈출까")
    assert not any("옮겨 왔어요" in prompt for prompt in asked)


def _motion_prompt() -> str:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (90, 160), "teal").save(out, "JPEG")
    item = motion_writer.PlanItem(1, "물이 관을 흐릅니다", 4.0, out.getvalue())
    return "\n".join(part for part in motion_writer.plan_parts([item]) if isinstance(part, str))


@pytest.mark.parametrize("value, shown", [("on", {"script", "motion", "sound", "picture"}), ("off", set()), ("motion, sound", {"motion", "sound"})])
def test_switch(monkeypatch, value, shown):
    monkeypatch.setattr(get_settings(), "shortform_examples", value)
    assert {kind for kind in examples.KINDS if examples.on(kind)} == shown
    _, asked = _write([_script("안전장치")])
    monkeypatch.setattr(examples, "recorded", lambda owner: [examples.Example("x", {"title": "문은 왜 저절로 닫힐까", "scenes": [{"text": "문은 저절로 닫힙니다"}]}, False)])
    _, asked = _write([_script("안전장치")], topic="문은 왜 저절로 닫힐까")
    assert ("문은 저절로 닫힙니다" in asked[0]) == ("script" in shown)
    monkeypatch.setattr(examples, "recorded", lambda owner: [])
    assert ("[본보기" in _motion_prompt()) == ("motion" in shown)
    assert bool(examples.sound_block(TOPIC)) == ("sound" in shown)
    assert bool(examples.picture_block(TOPIC)) == ("picture" in shown)


# ---------- [본보기로 기록] ----------

def _done(topic: str = "엘리베이터는 왜 안 떨어질까", status: str = models.SF_APPROVED) -> int:
    with SessionLocal() as session:
        sf = models.Shortform(
            owner_id=users.local_user(session).id, status=status, topic=topic, title="줄이 끊어져도 안 떨어져요", seed=topic, target_seconds=55,
            scenes=[{"n": 1, "text": "==줄==이 끊어져도 / 안 떨어집니다", "seconds": 3.4, "visual": {"prompt": "a lift shaft", "hero": "a steel lift car"}},
                    {"n": 2, "text": "쐐기가 레일을 뭅니다", "seconds": 4.1, "visual": {"prompt": "a wedge", "reveal": "inside of the brake"}}],
            options={"sound": {"plan": {"key": "k", "bed": "tense", "sounds": [{"scene": 2, "at": 1, "name": "click", "level": "strong", "why": "쐐기"}]}}})
        session.add(sf)
        session.flush()
        run = models.ShortformMotionRun(shortform_id=sf.id)
        session.add(run)
        session.flush()
        recipe = {"version": 1, "camera": {"push": 0.1}, "parallax": 0.4, "effects": [{"type": "sweep"}], "note": "쐐기가 물리며 빛이 지나감"}
        session.add(models.ShortformMotion(run_id=run.id, shortform_id=sf.id, scene_no=2, status=models.MOTION_DONE, recipe=recipe,
                                           history=[{"recipe": recipe, "problems": "쐐기가 두 개로 보임(x0.27~0.8, y0.34)"}]))
        session.commit()
        return sf.id


def test_record_a_finished_episode_and_use_it(client):
    sf_id = _done()
    made = client.post(f"/api/shortforms/{sf_id}/example")
    assert made.status_code == 200 and made.json()["recorded"] == 1
    item = made.json()["items"][0]
    assert item["key"] == f"sf-{sf_id}" and item["can_remove"] and not item["built_in"]
    owner = _owner(sf_id)
    data = examples.recorded(owner)[0].data
    assert data["hero"] == "a steel lift car" and data["own"] == ["엘리베이터"]
    assert data["scenes"][0] == {"n": 1, "seconds": 3.4, "text": "줄이 끊어져도 안 떨어집니다", "picture": "a lift shaft"}
    assert data["scenes"][1]["after"] == "inside of the brake"
    assert data["motions"][0]["note"] == "쐐기가 물리며 빛이 지나감" and data["sounds"]["bed"] == "tense"
    assert data["lessons"] == [{"wrong": "쐐기가 두 개로 보임", "fix": "쐐기가 물리며 빛이 지나감"}]
    assert examples.pick("엘리베이터 문은 왜 다시 열릴까", owner=owner)[0].key == f"sf-{sf_id}"  # 글감이 맞으면 기록한 것을
    assert examples.pick("참치 캔")[0].built_in
    assert "쐐기가 레일을" in examples.script_block("엘리베이터 문", owner)
    assert client.post(f"/api/shortforms/{sf_id}/example").json()["recorded"] == 1  # 다시 눌러도 하나


def _owner(sf_id):
    with SessionLocal() as session:
        return session.get(models.Shortform, sf_id).owner_id


def test_other_peoples_records_are_never_shown_or_used(client):
    """다른 사람이 기록한 편은 목록에도, 내 지시문 어디에도 나오지 않는다(#145). 상한도 사람마다 센다."""
    sf_id = _done()
    client.post(f"/api/shortforms/{sf_id}/example")
    mine, other = _owner(sf_id), (_owner(sf_id) or 0) + 100
    assert [item["built_in"] for item in example_book.listing(other)] == [True] * len(examples.built_in())
    about = "엘리베이터 문은 왜 다시 열릴까"
    for block in (examples.script_block, examples.motion_block, examples.sound_block, examples.picture_block):
        assert block(about, owner=other) == block(about)  # 처음부터 든 것만 쓴 것과 같다
    assert "쐐기" in examples.motion_block(about, owner=mine) and "쐐기" not in examples.motion_block(about, owner=other)
    for n in range(100, 100 + examples.RECORD_MAX):
        examples.save(n, {"title": str(n), "owner_id": other})
    assert client.post(f"/api/shortforms/{sf_id}/example").status_code == 200
    assert client.delete("/api/shortform-examples/sf-100").status_code == 404 and len(examples.recorded(other)) == examples.RECORD_MAX


def test_only_finished_episodes_can_be_recorded(client):
    assert client.post(f"/api/shortforms/{_done(status=models.SF_FINAL_REVIEW)}/example").status_code == 409


def test_at_most_eight_and_removable(client):
    ids = [_done(f"주제 {n}") for n in range(9)]
    for sf_id in ids[:8]:
        assert client.post(f"/api/shortforms/{sf_id}/example").status_code == 200
    full = client.post(f"/api/shortforms/{ids[8]}/example")
    assert full.status_code == 409 and "8개" in full.json()["detail"]
    assert client.delete(f"/api/shortform-examples/sf-{ids[0]}").json()["recorded"] == 7
    assert client.post(f"/api/shortforms/{ids[8]}/example").status_code == 200
    assert client.delete("/api/shortform-examples/fuel_nozzle").status_code == 403
    assert client.delete("/api/shortform-examples/sf-999999").status_code == 404
    assert examples.built_in()


def test_broken_record_file_is_skipped():
    folder = examples.user_root() / "sf-5"
    folder.mkdir(parents=True)
    (folder / examples.FILE).write_text("{깨짐", encoding="utf-8")
    assert examples.recorded(1) == [] and examples.sound_block(TOPIC)
