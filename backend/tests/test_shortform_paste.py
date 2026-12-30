"""써 둔 대본을 글자 그대로 붙여 넣기(이슈 #211, app/shortform/paste.py·paste_fill.py): 줄 나누기와 거절, 새 편·이미 있는 편·되돌리기,
AI가 문장을 바꿔 와도 글자가 그대로인지, 말하는 이, 담백하게의 노랑 확인, 부르지 못했을 때와 그만두기·다시 하기.

바깥 AI는 부르지 않는다: 흐름은 가짜 제공자, 답은 정해 둔 ask로."""

import json
import re
from pathlib import Path

import pytest

from app import models, worker
from app.ai import absurd
from app.ai import shortform as writer
from app.ai.base import AIAuthError, AIError, AIQuotaError
from app.clips.scenes import MARK, plain_text
from app.db import SessionLocal
from app.shortform import example_book, jobs, limits, mood, paste, paste_fill
from tests.test_shortform import _act, _create, _get, _other_user_id, _row, _run, _set, _shortform_env, _to_script_review, client  # noqa: F401

REVIEW = models.SF_SCRIPT_REVIEW
SCRIPT = """새벽 1시, 윗집이 또 쿵쿵거립니다.
참다못해 올라갔더니, 윗집도 천장을 치고 있었습니다.
"저도 윗집 때문에 못 자요."
그 윗집도, 꼭대기 층 할머니도 말없이 위를 가리켰죠.
옥상 문을 여니, 쿵쿵 소리는 하늘에서 나고 있었습니다.
그래서 주민 열 명이 사다리를 이어 붙였습니다.
사흘을 올라가, 달의 초인종을 눌렀습니다.
문을 연 건 떡방아를 찧던 토끼였습니다.
"죄송해요. 추석 물량이라서요."
사다리를 그대로 뒀더니, 달은 우리 빌라 6층이 됐습니다.
윗집 아저씨가 말했죠. "6층이면 계단 청소 당번이에요."
우리는 달에 층간소음 매트를 깔아 줬습니다.
그날 밤, 드디어 조용해졌습니다.
그런데 새벽 1시, 초인종이 울렸습니다.
6층 토끼였습니다. "아랫집 코 고는 소리 때문에 잠을 못 자겠어요."
"""
LINES = SCRIPT.splitlines()
SPEAKERS = {3: "윗집 아저씨", 9: "토끼", 11: "윗집 아저씨", 15: "토끼"}
FACTS = """라면은 1958년에 처음 나왔습니다.
면을 기름에 튀기면 구멍이 생깁니다.
물이 그 구멍으로 들어갑니다.
그래서 3분이면 익습니다.
한국에서는 삼양식품이 먼저 만들었습니다.
오늘 저녁에도 하나 끓여 볼까요?"""


def _answer(lines=LINES, **changes) -> dict:
    """AI의 답. 문장을 마음대로 바꿔 오고, 모든 줄에 말하는 이와 장난을 적는다."""
    shots = ("wide", "macro", "front", "process", "aerial", "scale")
    scenes = [{"n": n, "text": f"AI가 바꾼 문장 {n}", "speaker": SPEAKERS.get(n, "나"), "gag": f"고양이 {n}", "keyword": "", "names": [], "accent": "key",
               "visual": {"kind": "card", "shot": shots[n % 6], "setting": f"Setting {n}", "change": "조용함 → 쿵쿵", "action": f"Scene {n}", "label": "글자", "reveal": "inside"}}
              for n in range(1, len(lines) + 1)]
    for n, change in changes.pop("scenes", {}).items():
        scenes[n - 1].update(change)
    return {"characters": [{"name": "토끼", "look": "a white rabbit doll"}], "hero": "a tall wooden ladder", "visual_context": "A Korean villa.",
            "visual_style": "Soft night light.", "title": "AI가 바꾼 제목", "scenes": scenes, **changes}


def _ask(monkeypatch, answer, judged=None):
    """채우기와 심판이 부르는 Claude를 정해 둔 답으로. answer가 오류면 채우기에서 낸다. 부른 지시문을 돌려준다."""
    seen = []

    def ask(prompt, *args, **kwargs):
        seen.append(prompt)
        filling = "문장은 한 글자도 바꾸지 않습니다" in prompt
        found = answer if filling else judged
        if isinstance(found, Exception) or found is None:
            raise found or AIError("심판을 부르지 못했어요")
        return json.dumps(found, ensure_ascii=False)

    monkeypatch.setattr(writer, "_fake", lambda: False)
    monkeypatch.setattr(absurd, "_claude", ask)
    monkeypatch.setattr(writer, "_claude", ask)
    return seen


def _paste(client, text=SCRIPT, expect=201, **data) -> dict:  # noqa: F811
    response = client.post("/api/shortforms/paste", json={"text": text, "mood": "absurd", **data})
    assert response.status_code == expect, response.text
    return response.json()


def _filled(client, text=SCRIPT, **data) -> dict:  # noqa: F811
    sf = _paste(client, text, **data)
    assert _run(sf["id"]) == REVIEW
    return _get(client, sf["id"])


def _said(sf: dict) -> list[str]:
    return [scene["text"] for scene in sf["scenes"]]


# ---------- 줄 나누기 ----------

def test_only_blank_lines_numbers_and_outer_spaces_are_removed():
    text = "\n".join(["  1. 첫  줄은 두 칸 띄움 ", "", "2) 둘째 줄", "③ 셋째 줄", "   ", "1.5배로 늘었습니다", "10.26 사태 이야기", "3... 2... 1...", "2024년 1. 2. 3.",
                      "12명이 왔습니다", "\u200b(4) 괄호 번호는 그대로\ufeff", "- 줄표도 그대로 / 여기서 끊고 ==강조=="])
    assert paste.split_lines(text) == ["첫  줄은 두 칸 띄움", "둘째 줄", "셋째 줄", "1.5배로 늘었습니다", "10.26 사태 이야기", "3... 2... 1...", "2024년 1. 2. 3.",
                                       "12명이 왔습니다", "(4) 괄호 번호는 그대로", "- 줄표도 그대로 / 여기서 끊고 ==강조=="]
    assert paste.split_lines("1. 2. 둘을 다 떼지 않아요\r\n1.\r\n①가") == ["2. 둘을 다 떼지 않아요", "가"]
    assert paste.parse(SCRIPT, mood.ABSURD) == LINES


def test_long_lines_are_told_with_number_and_length_and_nothing_is_made(client):  # noqa: F811
    lines = [*LINES]
    lines[4], lines[9] = "가" * 56, "나" * 49
    detail = _paste(client, "\n\n".join(lines), 422)["detail"]
    assert "5번째 줄(“가가가가가가가가가가가가…”)이 56자예요." in detail and "10번째 줄" in detail and "49자" in detail
    assert f"{limits.TEXT_MAX}자까지" in detail and client.get("/api/shortforms").json() == []
    lines[4], lines[9] = "가" * limits.TEXT_MAX, "나" * 10
    assert _said(_paste(client, "\n".join(lines)))[4] == "가" * limits.TEXT_MAX


@pytest.mark.parametrize("mood_,count,ok", [("absurd", 18, True), ("absurd", 19, False), ("absurd", 6, True), ("absurd", 5, False),
                                            ("plain", 16, True), ("plain", 17, False), ("plain", 5, False)])
def test_line_count_limits(client, mood_, count, ok):  # noqa: F811
    text = "\n".join(f"줄 하나 {chr(0xAC00 + n)}" for n in range(count))
    found = _paste(client, text, 201 if ok else 422, mood=mood_)
    if ok:
        assert len(found["scenes"]) == count
    else:
        assert f"지금 {count}줄이에요" in found["detail"] and f"6~{18 if mood_ == 'absurd' else 16}줄" in found["detail"]


def test_empty_text_unreadable_lines_and_long_title_are_refused(client):  # noqa: F811
    assert "붙여 넣어" in _paste(client, " \n\n1.\n", 422)["detail"]
    assert "3번째 줄에 읽을 글이 없어요" in _paste(client, "\n".join([*LINES[:2], "==", *LINES[3:]]), 422)["detail"]
    assert "제목은 100자까지예요(지금 101자)" in _paste(client, title="가" * 101, expect=422)["detail"]


# ---------- 글자 그대로 ----------

def test_the_script_is_there_at_once_and_stays_the_same_after_filling(client, monkeypatch):  # noqa: F811
    seen = _ask(monkeypatch, _answer())
    sf = _paste(client)
    assert _said(sf) == LINES and sf["working"] and sf["status_label"] == paste.FILLING and sf["pasted"] == {"filled": False, "filling": True, "error": ""}
    assert sf["title"] == LINES[0] and sf["script_mood"] == "absurd" and sf["topic_approved_at"]
    assert _run(sf["id"]) == REVIEW
    sf = _get(client, sf["id"])
    assert len(sf["scenes"]) == 15 and _said(sf) == LINES  # AI가 문장을 모두 바꿔 왔다
    assert sf["title"] == LINES[0] and sf["pasted"] == {"filled": True, "filling": False, "error": ""} and not sf["error"]
    assert {s["n"]: s["speaker"] for s in sf["scenes"] if s.get("speaker")} == SPEAKERS
    assert [s["n"] for s in sf["scenes"] if s.get("gag")] == [1, 2, 3, 4]  # 서너 장면만
    visuals = [s["visual"] for s in sf["scenes"]]
    assert all(v["kind"] == "upload_video" and v["action"] == f"Scene {n}" and v["prompt"] and "reveal" not in v for n, v in enumerate(visuals, start=1))
    assert all(a["shot"] != b["shot"] for a, b in zip(visuals, visuals[1:]))
    story = sf["research"]["story"]
    assert story["characters"] == [{"name": "토끼", "look": "a white rabbit doll"}] and len(seen) == 2  # 채우기 한 번 + 심판 한 번
    assert absurd.FAILED in story["warnings"]  # 심판을 부르지 못해도 채운 것은 남는다
    assert all(line in seen[0] for line in LINES)
    assert sf["script_blockers"] == []
    assert _act(client, sf, "approve-script")["script_approved_at"]


def test_fake_provider_walks_the_same_way(client):  # noqa: F811
    sf = _filled(client)
    assert _said(sf) == LINES and {s["n"] for s in sf["scenes"] if s.get("speaker")} == set(SPEAKERS) and sf["script_blockers"] == []


def test_keyword_marks_only_when_the_letters_stay_the_same(client, monkeypatch):  # noqa: F811
    words = {1: "쿵쿵", 2: "없는 낱말", 3: "\"저도 윗집 때문에 못 자요.\"" + "!", 4: "==할머니==", 5: "하늘", 6: "사다리", 7: "달의 초인종", 8: 3}
    _ask(monkeypatch, _answer(scenes={n: {"keyword": word} for n, word in words.items()}))
    sf = _filled(client)
    marked = {s["n"]: s["text"] for s in sf["scenes"] if MARK in s["text"]}
    assert set(marked) == {1, 4, 5, 6} and marked[1] == "새벽 1시, 윗집이 또 ==쿵쿵==거립니다."  # 네 장면까지
    assert [text.replace(MARK, "") for text in _said(sf)] == LINES
    assert paste_fill.mark("a / b", "a / b", 4) == "a / b" and paste_fill.mark("==이미== 있음", "있음", 4) == "==이미== 있음"


def test_a_short_answer_is_asked_again_then_fails_without_touching_the_script(client, monkeypatch):  # noqa: F811
    answer = _answer()
    answer["scenes"] = answer["scenes"][:14]
    seen = _ask(monkeypatch, answer)
    sf = _filled(client)
    assert len(seen) == 2 and _said(sf) == LINES and not sf["pasted"]["filled"] and sf["pasted"]["error"]


# ---------- 심판과 이름 ----------

def test_judge_only_tells_and_copying_is_not_a_reason_but_real_names_are(client, monkeypatch):  # noqa: F811
    lines = [*LINES]
    lines[7] = "문을 연 건 유재석이었습니다."
    judged = {"link": {"ok": False, "scenes": [6], "why": "갑자기 이어져요"}, "grow": {"ok": True, "flip": 10, "scenes": [], "why": "달이 6층이 돼요"},
              "end": {"ok": True, "scenes": [], "why": "돌아와요"}, "title_name": "",
              "problems": [{"kind": "copy", "scenes": [1], "why": "본보기 같아요"}, {"kind": "dull", "scenes": [12], "why": "없어도 돼요"}]}
    seen = _ask(monkeypatch, _answer(lines), judged)
    sf = _filled(client, "\n".join(lines))
    told = sf["research"]["story"]["warnings"]
    assert any("갑자기 이어져요" in text for text in told) and any("없어도 돼요" in text for text in told)
    assert _said(sf) == lines and any("유재석" in reason for reason in sf["script_blockers"])
    assert not any("본보기" in text for text in [*sf["script_blockers"], *sf["research"]["story"]["warnings"]])
    assert "유재석" in _act(client, sf, "approve-script", 409)["detail"]
    fixed = _act(client, sf, "scenes/8/text", text=LINES[7])
    assert fixed["script_blockers"] == [] and not any("본보기" in text for text in fixed["research"]["story"]["warnings"])
    assert len(seen) == 2  # 지적이 있어도 고쳐 쓰게 하지 않는다


# ---------- 이미 있는 편 ----------

def test_paste_over_keeps_the_old_script_and_revert_brings_back_the_title(client):  # noqa: F811
    old = _to_script_review(client)
    new = _act(client, old, "paste", text=SCRIPT, title="층간소음", mood="absurd")
    assert _said(new) == LINES and new["title"] == "층간소음" and new["previous_script"]["scenes"] == len(old["scenes"]) and new["script_mood"] == "absurd"
    assert _run(old["id"]) == REVIEW
    new = _get(client, old["id"])
    assert _said(new) == LINES and "claims" not in new["research"]
    back = _act(client, new, "previous-script")
    assert _said(back) == _said(old) and (back["title"], back["topic"], back["mood"]) == (old["title"], old["topic"], "plain")
    assert back["pasted"] is None and len(back["research"]["claims"]) == len(old["research"]["claims"])
    again = _act(client, back, "previous-script")
    assert _said(again) == LINES and again["title"] == "층간소음" and again["pasted"]["filled"]


def test_bad_paste_over_changes_nothing(client):  # noqa: F811
    old = _to_script_review(client)
    _act(client, old, "paste", 422, text="한 줄", title="", mood="plain")
    now = _get(client, old["id"])
    assert _said(now) == _said(old) and now["previous_script"] is None and now["updated_at"] == old["updated_at"]


def test_paste_from_later_steps_and_refused_while_working_or_closed(client):  # noqa: F811
    sf = _act(client, _filled(client), "approve-script")
    _set(sf["id"], status=models.SF_VOICE_WAIT)
    text = SCRIPT.replace("사흘", "나흘")
    sf = _act(client, _get(client, sf["id"]), "paste", text=text, title="", mood="absurd")
    assert sf["script_approved_at"] is None and sf["previous_script"]
    assert "이미" in _act(client, sf, "paste", 409, text=text, title="", mood="absurd")["detail"]
    _run(sf["id"])
    sf = _act(client, _get(client, sf["id"]), "cancel")
    _act(client, sf, "paste", 409, text=text, title="", mood="absurd")


def test_paste_into_a_shortform_still_choosing_its_topic(client):  # noqa: F811
    sf = _create(client, suggest=True, seed="")
    sf = _act(client, sf, "paste", text=SCRIPT, title="달", mood="absurd")
    assert _run(sf["id"]) == REVIEW
    sf = _get(client, sf["id"])
    assert _said(sf) == LINES and sf["title"] == "달" and sf["previous_script"] is None and sf["candidates"] == []
    topic = _act(client, sf, "back", to="topic")
    kept = _act(client, topic, "approve-topic", topic=sf["topic"], title=sf["title"], mood="absurd")
    assert kept["status"] == REVIEW and _said(kept) == LINES  # 같은 주제로 돌아오면 쓴 글이 그대로


def test_others_cannot_paste_or_fill(client):  # noqa: F811
    sf = _filled(client)
    _set(sf["id"], owner_id=_other_user_id())
    for action in ("paste", "paste/fill"):
        assert client.post(f"/api/shortforms/{sf['id']}/{action}", json={"text": SCRIPT}).status_code == 403


# ---------- 담백하게 ----------

def test_plain_paste_asks_to_confirm_every_number_and_name(client, monkeypatch):  # noqa: F811
    lines = FACTS.splitlines()
    seen = _ask(monkeypatch, _answer(lines, scenes={5: {"names": ["삼양식품", "대본에 없는 회사"]}}, picture_look="photo", picture_look_why="음식이라서"))
    sf = _filled(client, FACTS, mood="plain")
    issues = {(i["scene"], i["kind"], i["text"]): i for i in sf["research"]["script_issues"]}
    assert _said(sf) == lines and {i["color"] for i in issues.values()} == {"yellow"} and len(seen) == 1
    assert (1, "number", "1958년") in issues and (4, "number", "3분") in issues and (5, "name", "삼양식품") in issues  # 제목이 된 첫 줄도 봐주지 않는다
    assert not any("없는 회사" in key[2] for key in issues)
    assert sf["picture_look"]["suggested"] == "photo" and sf["script_blockers"]
    _act(client, sf, "approve-script", 409)
    for issue in issues.values():
        sf = _act(client, sf, "confirm", item_id=issue["id"])
    assert sf["script_blockers"] == [] and _act(client, sf, "approve-script")["script_approved_at"]


def test_plain_paste_edit_with_a_new_number_is_yellow_and_other_scripts_stay_red(client):  # noqa: F811
    sf = _act(client, _filled(client, FACTS, mood="plain"), "scenes/2/text", text="면은 77년 동안 튀겼습니다.")
    assert [i["color"] for i in sf["research"]["script_issues"] if i["scene"] == 2] == ["yellow"]
    other = _act(client, _to_script_review(client), "scenes/2/text", text="면은 77년 동안 튀겼습니다.")
    assert "red" in [i["color"] for i in other["research"]["script_issues"] if i["scene"] == 2]


def test_pasted_plain_script_is_not_kept_as_an_example(client):  # noqa: F811
    sf = _filled(client, FACTS, mood="plain")
    _set(sf["id"], status=models.SF_APPROVED)
    assert "직접 써서" in example_book.refusal(_row(sf["id"]))


# ---------- 부르지 못했을 때 ----------

@pytest.mark.parametrize("error", [AIError("Claude가 답하지 않았어요."), AIAuthError("Claude 로그인이 풀렸어요."), AIQuotaError("Claude 한도를 다 썼어요.")])
def test_failure_keeps_the_script_and_can_be_done_again(client, monkeypatch, error):  # noqa: F811
    monkeypatch.setattr(worker, "_pause_seconds", lambda failure: 0)
    with monkeypatch.context() as broken:
        _ask(broken, error)
        sf = _filled(client)
    assert _said(sf) == LINES and str(error) in sf["pasted"]["error"] and not sf["pasted"]["filled"] and not sf["error"] and not sf["working"]
    assert paste.BLOCKED in sf["script_blockers"]
    _act(client, sf, "approve-script", 409)
    sf = _act(client, sf, "scenes/2/text", text="고친 둘째 줄입니다.")  # 그동안 고친 문장으로 다시 채운다
    sf = _act(client, sf, "paste/fill")
    assert sf["pasted"] == {"filled": False, "filling": True, "error": ""}
    assert _run(sf["id"]) == REVIEW
    sf = _get(client, sf["id"])
    assert _said(sf) == [LINES[0], "고친 둘째 줄입니다.", *LINES[2:]] and sf["pasted"]["filled"] and sf["script_blockers"] == []
    _act(client, sf, "paste/fill", 409)


def test_stop_then_late_answers_do_not_touch_the_new_script(client):  # noqa: F811
    sf = _paste(client)
    _set(sf["id"], status=models.SF_SCRIPTING)
    step = jobs.STEPS[models.SF_SCRIPTING]
    with SessionLocal() as session:
        late = step.prepare(session, session.get(models.Shortform, sf["id"]))
    stopped = client.post(f"/api/shortforms/{sf['id']}/rewrite/stop").json()
    assert stopped["status"] == REVIEW and _said(stopped) == LINES and stopped["pasted"]["error"] == paste.STOPPED and not stopped["pasted"]["filled"]
    other = [line.replace("토끼", "거북이") for line in LINES]
    _act(client, stopped, "paste", text="\n".join(other), title="", mood="absurd")
    _set(sf["id"], status=models.SF_SCRIPTING)
    ai = {"mood": "absurd"}, {"scenes": [{"n": 1, "text": "AI 대본"}], "look": None, "story": {}}  # 그만둔 AI 다시 쓰기의 답
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        step.save(session, row, late, step.call(late))
        step.save(session, row, *ai)
        step.fail(session, row, late, AIError("x"), "x")
        step.requeue(session, row, ai[0], AIQuotaError("x"))
        session.commit()
        assert row.status == models.SF_SCRIPTING
    _set(sf["id"], status=models.SF_SCRIPT_QUEUED)
    assert _run(sf["id"]) == REVIEW
    sf = _get(client, sf["id"])
    assert _said(sf) == other and sf["pasted"]["filled"]


def test_interrupted_worker_goes_on_and_back_to_topic_keeps_the_text(client):  # noqa: F811
    sf = _paste(client)
    back = _act(client, sf, "back", to="topic")
    assert back["status"] == models.SF_TOPIC_WAIT
    kept = _act(client, back, "approve-topic", topic=back["topic"], title=back["title"], mood="absurd")
    assert kept["status"] == REVIEW and _said(kept) == LINES and paste.BLOCKED in kept["script_blockers"]
    _act(client, kept, "paste/fill")
    assert _run(sf["id"]) == REVIEW and _get(client, sf["id"])["pasted"]["filled"]


def test_cut_scene_keeps_the_pasted_mark(client):  # noqa: F811
    sf = _act(client, _filled(client), "scenes/2/cut")
    assert _said(sf) == [LINES[0], *LINES[2:]] and sf["pasted"]["filled"] and [plain_text(t) for t in _said(sf)]


def test_the_screen_counts_with_the_same_limits():
    """화면이 미리 세는 한도(frontend)와 서버가 거절하는 한도가 같다. 다르면 화면은 된다고 하고 서버가 거절한다."""
    front = Path(__file__).resolve().parents[2] / "frontend"
    if not front.is_dir():
        pytest.skip("frontend 폴더가 없는 곳(백엔드 이미지 안)")
    api = (front / "lib/api/shortform.ts").read_text(encoding="utf-8")
    counter = (front / "app/shortform/pasteText.ts").read_text(encoding="utf-8")
    for name in (mood.PLAIN, mood.ABSURD):
        low, high = re.search(rf"pasteLines: \{{.*?{name}: \[(\d+), (\d+)\]", api).groups()
        assert (int(low), int(high)) == paste.scenes_range(name)
    assert int(re.search(r"textMax: (\d+)", api)[1]) == limits.TEXT_MAX
    assert int(re.search(r"secondsMax: (\d+)", api)[1]) == limits.TOTAL_MAX
    assert float(re.search(r"CHARS_PER_SECOND = ([\d.]+)", counter)[1]) == writer.CHARS_PER_SECOND
