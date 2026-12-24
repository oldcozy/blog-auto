"""숏폼 대본의 이야기 규칙(이슈 #142): 지시문·답 읽기·코드 검사·다시 묻기, 첫마디 고르기로 다시 쓰기, 예전 편·고정 첫마디.

실제 Claude는 부르지 않는다. 지시문을 실제로 돌려 보는 명령은 app/shortform/try_script.py.
"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, worker
from app.ai import shortform as writer
from app.ai import story as stories
from app.ai.base import AIError, AIQuotaError
from app.db import SessionLocal
from app.main import app
from app.shortform import limits, try_script

# 사용자가 다시 고른 주유기 편(이슈 #142 두 번째 [메인] 댓글, 지시문의 본보기). 이 대본은 검사에 하나도 걸리지 않아야 한다
IDS = (["c1"], ["c1"], ["c2"], ["c2"], ["c3"], ["c4"], ["c4"], ["c4"], ["c1"], ["c5"], [], ["c5"], [])
PUMP = [(part, text, ids) for (part, text), ids in zip(stories.EXAMPLE, IDS)]
HOOKS = [PUMP[0][1], "주유기에는 기름을 재는 눈이 없습니다.", "기름을 멈추는 건 기름이 아닙니다.", "주유기는 공기를 마십니다.",
         "주유 손잡이는 넘칠 때를 모릅니다."]
RESEARCH = {"claims": [{"id": f"c{n}", "text": f"사실 {n}", "kind": "principle"} for n in range(1, 7)]}
SHOTS = ("macro", "wide", "cutaway", "process")


def _answer(rows=PUMP, **extra) -> dict:
    scenes = [{"part": part, "text": text, "claim_ids": ids, "names": [],
               "visual": {"kind": "upload_video", "shot": SHOTS[i % 4], "setting": f"place {i}", "action": f"move {i}"}}
              for i, (part, text, ids) in enumerate(rows)]
    return {"hooks": HOOKS, "hook": rows[0][1], "question": "왜 멈출까?", "answer": "공기 구멍이 막혀서.", "thread": "노즐 구멍",
            "drop": ["c6: 미국 속도 규정이라 답과 상관없음"], "useful": "더 넣지 않는다", "fixed": ["x"], "visual_style": "Real photo.",
            "scenes": scenes, **extra}


def _asker(*answers):
    """차례로 답하는 가짜 Claude와 받은 지시문."""
    left, prompts = list(answers), []

    def ask(prompt):
        prompts.append(prompt)
        answer = left.pop(0)
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

    return ask, prompts


def _write(*answers, research=RESEARCH, **options):
    ask, prompts = _asker(*answers)
    scenes, story = writer.write_story("주유기", "주유기는 왜 멈출까", research, 13, 16, options=options, target_seconds=55, ask=ask)
    return scenes, story, prompts


def _swap(rows, index, text=None, ids=None):
    rows = list(rows)
    part, old_text, old_ids = rows[index]
    rows[index] = (part, old_text if text is None else text, old_ids if ids is None else ids)
    return rows


# ---------- 지시문 ----------

def _prompt(**options) -> str:
    return writer.build_script_prompt("주유기", "제목", "why", RESEARCH, 13, 16, options, target_seconds=55)


def test_prompt_has_story_rules_and_no_old_ones():
    prompt = _prompt()
    for words in ("[1단계: 이야기 뼈대부터 정합니다]", "사실을 다 쓰는 것은 잘못입니다", "활주로는 매끈하면 안 됩니다", "첫마디 후보 다섯 개",
                  "40~55초(공백 빼고 280~385자)", "짧다고 사실을 채워 넣지 않습니다", "장면 11~13개(많아도 16개)", "[4단계",
                  "재미보다 먼저", "많아야 2번입니다(첫마디 포함)", "혼자 묻고 바로 답하지 않습니다", "끝까지 제 이름으로",
                  "한 문장이 두 장면에 걸쳐도", "13 [맺음] 다음에 '탁' 소리가 나면", "베끼지 않습니다"):
        assert words in prompt, words
    for old in ("를 섞어 말하듯", "짧은 질문이나 뜻밖의 사실", "약 432자", "35~40자", "뒤집기", "시청자가 스스로 묻게", "하나를 골라 끝까지",
                "아주 짧은 문장을 두세 번"):
        assert old not in prompt, old
    for field in ("hooks", "hook", "question", "answer", "thread", "drop", "useful", "part", "hero"):
        assert f'"{field}"' in prompt.split("[답 형식]")[1]


def test_prompt_with_fixed_or_picked_hook():
    picked = _prompt(hook="주유기는 공기를 마십니다.")
    assert '정확히 "주유기는 공기를 마십니다."입니다' in picked and "첫마디 후보 다섯 개" not in picked
    both = _prompt(hook="주유기는 공기를 마십니다.", opening="오늘의 왜!")
    assert '정확히 "오늘의 왜!"입니다' in both and "공기를 마십니다" not in both  # 고정 첫마디가 먼저


def test_check_prompt_looks_at_interpretation_and_hook():
    prompt = writer.build_check_prompt(RESEARCH, [{"n": 1, "text": PUMP[0][1], "claim_ids": ["c1"]}])
    assert "첫마디(장면 1)도 봅니다" in prompt and "없는 원인·결과" in prompt and "일상 비유 자체" in prompt and '"~수 있다"인 사실' in prompt


# ---------- 답 읽기·저장할 것 ----------

def test_limits_agree():
    assert stories.HOOK_MAX == writer.SCENE_TEXT_MAX == limits.TEXT_MAX
    assert stories.SCENES[1] == limits.SCENES_TARGET and stories.SECONDS[1] == limits.TARGET_SECONDS


def test_chosen_example_passes_every_check():
    scenes, story, prompts = _write(_answer())
    assert len(prompts) == 1 and story["warnings"] == []
    assert [s["part"] for s in scenes] == [part for part, _, _ in PUMP]
    assert story["hooks"] == HOOKS and story["hook"] == PUMP[0][1] and story["chosen"] is False
    assert story["drop"] == [{"id": "c6", "why": "미국 속도 규정이라 답과 상관없음"}]
    assert (story["question"], story["thread"], story["useful"]) == ("왜 멈출까?", "노즐 구멍", "더 넣지 않는다")


def test_drop_shapes():
    ids = {"c1", "c2", "c3", "c10"}
    assert stories._drops(["c1: 까닭 하나", "c2, c3：둘 다", "c10 - 사족", {"id": "c3", "why": "겹침"}, "c99: 없는 번호", "그냥 말", 3], ids) == [
        {"id": "c1", "why": "까닭 하나"}, {"id": "c2", "why": "둘 다"}, {"id": "c3", "why": "둘 다"}, {"id": "c10", "why": "사족"}]
    ids |= {"c4", "c5", "c6"}
    assert [d["id"] for d in stories._drops(["c3 - c1과 겹침: 이미 말함", "c4~c6: 규정", "c2·c10 사족"], ids)] == ["c3", "c4", "c5", "c6", "c2", "c10"]
    assert stories._drops(["c3 - c1과 겹침: 이미 말함"], ids)[0]["why"] == "c1과 겹침: 이미 말함"
    assert stories._drops("c1", ids) == [] and stories._drops(None, ids) == []


def test_missing_story_fields_do_not_lose_the_script():
    bare = {"scenes": _answer()["scenes"], "hooks": "x", "hook": None, "drop": {"a": 1}}
    scenes, story, prompts = _write(bare, bare)
    assert len(prompts) == 2 and "hooks" in prompts[1]
    assert len(scenes) == len(PUMP) and story["hooks"] == [PUMP[0][1]] and story["drop"] == [] and story["warnings"] == []


# ---------- 코드 검사: 한 번 다시 묻고, 두 번째도 어기면 경고만 ----------

@pytest.mark.parametrize("rows, words", [
    (_swap(PUMP, 0, "주유기는 왜 알아서 멈출까요?"), "질문으로 끝나요"),
    (_swap(_swap(PUMP, 1, "비밀은 노즐 끝에 있는 아주 작은 구멍이거든요."), 5, "그러면 노즐 안쪽 압력이 뚝 떨어지거든요."), "\"~거든요\"가 3번"),
    (_swap(_swap(PUMP, 6, "그러면 노즐 안쪽 압력이 뚝 떨어집니다."), 7, "얇은 막이 움직이면서 손잡이 걸쇠를 풀어 버립니다."), "장면 6~9의 말끝이 모두 \"~니다\""),
    (_swap(PUMP, 10, "참고로 넘친 기름은 증기 거르는 장치를 망가뜨릴 수 있어요."), "장면 11에 \"참고로\""),
    (_swap(PUMP, 10, "또한 넘친 기름은 증기 거르는 장치를 망가뜨릴 수 있어요."), "장면 11에 \"또한\""),
    (_swap(PUMP, 11, "결국 구멍이 막힌 걸 아는 셈이죠."), "결국 ~인 셈이죠"),
    (_swap(PUMP, 11, "결국 구멍이 눈인 셈입니다."), "결국 ~인 셈이죠"),
    (_swap(PUMP, 10, ids=["c6"]), "버리기로 한 사실(c6)"),
    (_swap(_swap(PUMP, 1, "대체 뭘 보고 멈추는 걸까요?"), 8, "덜 찼는데도 멈춘 적, 혹시 없으셨나요?"), "묻는 문장이 3번"),
    (_swap(PUMP, 3, "그 힘은 어디서 올까요? 바로 좁은 길을 지나가는 기름입니다."), "장면 4에서 혼자 묻고 바로 답해요"),
    ([*PUMP[:4], *PUMP[8:]], "장면이 9개예요(11~13개)"),
    ([(part, text[:14] + "죠" if n % 2 and n else text[:14] + "다", ids) for n, (part, text, ids) in enumerate(PUMP)], "길이가 약"),
])
def test_broken_rule_is_asked_once_then_only_warned(rows, words):
    good, _, prompts = _write(_answer(rows), _answer())
    assert "[다시 요청]" in prompts[1] and words in prompts[1]
    assert [s["text"] for s in good] == [text for _, text, _ in PUMP]
    scenes, story, prompts = _write(_answer(rows), _answer(rows))
    assert len(prompts) == 2 and len(scenes) >= len(rows)
    assert len(story["warnings"]) >= 1 and any(words in w for w in story["warnings"])


def test_scene_one_must_be_the_hook():
    other = _answer(hook=HOOKS[1])
    _, story, prompts = _write(other, other)
    assert stories.HOOK_WARNING in prompts[1] and story["warnings"] == [stories.HOOK_WARNING]
    marked = _answer(_swap(PUMP, 0, "주유기는 ==기름==이 / 가득 찼는지 모릅니다"), hook=PUMP[0][1])
    assert len(_write(marked)[2]) == 1  # 강조·끊는 표시와 끝 마침표는 다른 말이 아니다


def test_too_long_hook_is_asked_again():
    long = "주유기는 기름이 가득 찼는지 전혀 모르는데도 신기하게 넘치기 바로 직전에 언제나 알아서 멈춥니다."
    assert len(long) > stories.HOOK_MAX
    _, story, prompts = _write(_answer(_swap(PUMP, 0, long)), _answer())
    assert "hook이" in prompts[1] and story["warnings"] == []


def test_using_every_fact_is_asked_once_and_then_accepted():
    research = {"claims": RESEARCH["claims"][:5]}
    every = _answer(drop=[])
    scenes, story, prompts = _write(every, every, research=research)
    assert "하나도 버리지 않고" in prompts[1] and len(prompts) == 2
    assert story["warnings"] == [] and len(scenes) == len(PUMP)


def test_shot_and_story_problems_go_in_one_retry():
    bad = _answer(_swap(PUMP, 0, "주유기는 왜 알아서 멈출까요?"))
    for scene in bad["scenes"]:
        scene["visual"]["shot"] = "wide"
    _, _, prompts = _write(bad, _answer())
    assert len(prompts) == 2 and "샷 계획" in prompts[1] and "질문으로 끝나요" in prompts[1]


def test_first_answer_is_kept_when_retry_is_unreadable():
    rows = _swap(PUMP, 10, "참고로 넘친 기름은 증기 거르는 장치를 망가뜨릴 수 있어요.")
    scenes, story, _ = _write(_answer(rows), "형식이 아닌 답")
    assert scenes[10]["text"] == rows[10][1] and len(story["warnings"]) == 1


def test_first_answer_is_kept_when_the_retry_call_fails():
    rows = _swap(PUMP, 10, "참고로 넘친 기름은 증기 거르는 장치를 망가뜨릴 수 있어요.")

    def asker(error):
        answers = [json.dumps(_answer(rows), ensure_ascii=False)]

        def ask(prompt):
            if answers:
                return answers.pop()
            raise error
        return ask

    scenes, story = writer.write_story("주유기", "제목", RESEARCH, 13, 16, target_seconds=55, ask=asker(AIError("시간 초과")))
    assert len(scenes) == len(rows) and len(story["warnings"]) == 1
    with pytest.raises(AIQuotaError):  # 한도 오류는 워커가 쉬었다 다시 한다
        writer.write_story("주유기", "제목", RESEARCH, 13, 16, target_seconds=55, ask=asker(AIQuotaError("한도")))


def test_retry_shows_the_first_answer_and_keeps_the_better_one():
    """다시 물을 때 앞 답을 보여 주어 걸린 곳만 고치게 하고, 다시 물은 답이 규칙을 더 많이 어기면 첫 답을 쓴다(#145)."""
    one = _swap(PUMP, 10, "참고로 넘친 기름은 증기 거르는 장치를 망가뜨릴 수 있어요.")
    worse = _swap(_swap(one, 9, "참고로 이것도 알아 두세요."), 3, "참고로 그 구멍은 작아요.")
    scenes, _, prompts = _write(_answer(one), _answer(worse))
    assert len(prompts) == 2 and "[앞의 답]" in prompts[1] and one[10][1] in prompts[1] and "걸린 곳만 고치고" in prompts[1]
    assert [s["text"] for s in scenes] == [text for _, text, _ in one]
    scenes, _, _ = _write(_answer(worse), _answer(one))
    assert [s["text"] for s in scenes] == [text for _, text, _ in one]


def test_put_in_hook_does_not_leave_the_models_first_line():
    """고른 첫마디를 코드가 끼워 넣으면 모델이 쓴 첫 문장이 장면 2에 남지 않는다(첫마디가 두 번 들리지 않게, #145)."""
    hook = "주유기는 공기를 마십니다."
    scenes, _, _ = _write(_answer(), _answer(), **{stories.HOOK_KEY: hook})
    texts = [s["text"] for s in scenes]
    assert texts[0] == hook and PUMP[0][1] not in texts and texts[1] == PUMP[1][1]
    longer = _swap(PUMP, 0, PUMP[0][1] + " 귀가 없거든요.")  # 첫 문장 뒤에 이어진 말은 남는다
    scenes, _, _ = _write(_answer(longer), _answer(longer), **{stories.HOOK_KEY: hook})
    assert [s["text"] for s in scenes][:2] == [hook, "귀가 없거든요."]


def test_used_fact_is_not_listed_as_dropped():
    rows = _swap(PUMP, 10, ids=["c6"])
    _, story, _ = _write(_answer(rows), _answer(rows))
    assert story["drop"] == []


@pytest.mark.parametrize("text, expected", [
    ("뚫려 있거든요.", "거든요"), ("마시죠", "죠"), ("그렇지요.", "죠"), ("멈춥니다!", "니다"), ("걸까요?", "까요"), ("좋아요.", "요"),
    ("보세요.", "세요"), ("덮어 버리면?", ""), ("공기를 마시고", ""), ("\"멈춘다.\"", "다"),
])
def test_endings(text, expected):
    assert stories.ending(text) == expected


def test_word_rules_do_not_hit_other_words():
    assert stories.style_problems([{"text": "이것 또한 그렇죠."}]) != []
    assert stories.style_problems([{"text": "결국 멈춥니다."}, {"text": "결국 덧셈이 문제였네요."}]) == []
    assert not stories.is_question("학교에 가요.") and stories.is_question("정말일까요") and stories.is_question("왜죠?")


# ---------- 고정 첫마디·고른 첫마디 ----------

def test_opening_comes_first():
    rows = [("시작", "알고 계셨나요?", []), *PUMP[1:]]
    scenes, story, prompts = _write(_answer(rows, hooks=[]), opening="알고 계셨나요?", hook="버려지는 말")
    assert len(prompts) == 1 and scenes[0]["text"] == "알고 계셨나요?"  # 사용자가 정한 말은 질문이어도 둔다
    assert story["hook"] == "알고 계셨나요?" and story["hooks"] == [] and story["warnings"] == [] and story["chosen"]
    scenes, _, prompts = _write(_answer(), _answer(), opening="오늘의 왜!")  # 두 번 다 빠뜨리면 넣는다(예전과 같다)
    assert len(prompts) == 2 and scenes[0]["text"] == "오늘의 왜!" and scenes[1]["text"] == PUMP[0][1]


def test_picked_hook_is_always_scene_one():
    pick = HOOKS[3]
    scenes, story, prompts = _write(_answer(_swap(PUMP, 0, pick), hook=pick, hooks=[]), hook=pick)
    assert len(prompts) == 1 and scenes[0]["text"] == pick and story["hook"] == pick
    scenes, story, prompts = _write(_answer(PUMP[1:]), _answer(PUMP[1:]), hook=pick)
    assert len(prompts) == 2 and scenes[0]["text"] == pick and story["warnings"] == []


# ---------- 흐름: 첫마디 고르기 → 다시 쓰기 ----------

@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        with SessionLocal() as session:
            for table in (models.ShortformAsset, models.Shortform, models.AiUsage):
                session.execute(delete(table))
            session.commit()

    wipe()
    yield
    wipe()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _run(client, shortform_id: int) -> dict:
    for _ in range(12):
        sf = client.get(f"/api/shortforms/{shortform_id}").json()
        if not sf["working"]:
            return sf
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _review(client) -> dict:
    sf = client.post("/api/shortforms", json={"seed": "주유기"}).json()
    sf = _run(client, sf["id"])
    assert sf["status"] == models.SF_SCRIPT_REVIEW
    return sf


def _act(client, sf, action, expect=200, **data):
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _edit(shortform_id, fn):
    with SessionLocal() as session:
        fn(session.get(models.Shortform, shortform_id))
        session.commit()


def test_story_is_saved_and_survives_the_check(client):
    sf = _review(client)
    story = sf["research"]["story"]
    assert len(story["hooks"]) == stories.HOOKS and story["warnings"] == []
    assert sf["scenes"][0]["text"] == story["hook"] and sf["scenes"][0]["part"] == "시작"
    assert sf["script_blockers"] == []


def test_rewrite_with_a_candidate_keeps_facts_and_candidates(client, monkeypatch):
    sf = _review(client)
    before = sf["research"]
    monkeypatch.setattr(writer, "research", lambda *a, **k: pytest.fail("다시 조사하지 않는다"))
    pick = before["story"]["hooks"][2]
    sf = _act(client, sf, "rewrite", hook=pick)
    assert sf["status"] == models.SF_SCRIPT_QUEUED and sf["working"]
    sf = _run(client, sf["id"])
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["scenes"][0]["text"] == pick
    story = sf["research"]["story"]
    assert story["hooks"] == before["story"]["hooks"] and story["hook"] == pick and story["chosen"]
    assert [c["text"] for c in sf["research"]["claims"]] == [c["text"] for c in before["claims"]]
    assert stories.HOOK_KEY not in sf["options"] and not sf["rewriting"]  # 다음에 다시 조사하면 새 첫마디가 나온다
    _act(client, sf, "approve-script")


def test_rewrite_with_own_words_is_checked_against_facts(client):
    sf = _review(client)
    sf = _run(client, _act(client, sf, "rewrite", hook="  주유기는   999명이 ==만들었습니다==. ")["id"])
    assert sf["scenes"][0]["text"] == "주유기는 999명이 만들었습니다."
    assert any(i["scene"] == 1 and i["color"] == "red" for i in sf["research"]["script_issues"])  # 지어낸 숫자는 막힌다


def test_rewrite_refusals(client):
    sf = _review(client)
    _act(client, sf, "rewrite", 422, hook="가" * (stories.HOOK_MAX + 1))
    _act(client, {**sf, "updated_at": "2020-01-01T00:00:00"}, "rewrite", 409, hook="새 첫마디입니다.")
    _edit(sf["id"], lambda row: setattr(row, "options", {**(row.options or {}), "opening": "오늘의 왜!"}))
    sf = client.get(f"/api/shortforms/{sf['id']}").json()
    assert "고정 첫마디" in _act(client, sf, "rewrite", 409, hook="새 첫마디입니다.")["detail"]
    sf = _run(client, _act(client, sf, "rewrite")["id"])  # 그냥 다시 쓰기는 된다
    assert sf["scenes"][0]["text"].startswith("오늘의 왜!")


def test_first_script_failure_still_goes_back_to_topic(client, monkeypatch):
    monkeypatch.setattr(writer, "write_story", lambda *a, **k: (_ for _ in ()).throw(AIError("안 됨")))
    sf = _run(client, client.post("/api/shortforms", json={"seed": "주유기"}).json()["id"])
    assert sf["status"] == models.SF_TOPIC_WAIT


def test_going_back_to_topic_forgets_the_pick(client):
    sf = _review(client)
    sf = _act(client, _act(client, sf, "rewrite", hook="새 첫마디입니다."), "back", to="topic")
    sf = _run(client, _act(client, sf, "approve-topic", topic="신호등", title="신호등")["id"])
    assert sf["scenes"][0]["text"].startswith("신호등") and sf["research"]["story"]["hooks"][0].startswith("신호등")


def test_old_script_without_story_still_works(client):
    sf = _review(client)

    def old(row):
        row.research = {k: v for k, v in row.research.items() if k != "story"}
        row.scenes = [{k: v for k, v in scene.items() if k != "part"} for scene in row.scenes]

    _edit(sf["id"], old)
    sf = client.get(f"/api/shortforms/{sf['id']}").json()
    assert "story" not in sf["research"] and "part" not in sf["scenes"][0]
    sf = _act(client, sf, "scenes/1/text", text="주유기는 신기하죠.")
    assert "story" not in sf["research"]
    _act(client, sf, "approve-script")


def test_editing_a_scene_refreshes_warnings():
    story = {"hooks": [], "chosen": False, "warnings": [stories.HOOK_WARNING, "첫 장면이 질문으로 끝나요", "장면 2이 버리기로 한 사실(c6)을 써요"]}
    before = [{"text": "왜일까요?"}, {"text": "이렇습니다."}]
    after = stories.refresh_warnings(story, before, [{"text": "당연하지 않습니다."}, before[1]])
    assert after["warnings"] == ["장면 2이 버리기로 한 사실(c6)을 써요"]
    worse = stories.refresh_warnings(after, before, [before[0], {"text": "참고로 이렇습니다."}])
    assert "첫 장면이 질문으로 끝나요" in worse["warnings"] and any("참고로" in w for w in worse["warnings"])


def test_edit_scene_text_updates_story_warnings(client):
    sf = _review(client)
    sf = _act(client, sf, "scenes/6/text", text="참고로 매일 쓰지만 몰랐던 거예요.")
    assert any("참고로" in w for w in sf["research"]["story"]["warnings"])
    sf = _act(client, sf, "scenes/6/text", text="매일 쓰지만 몰랐던 거예요.")
    assert sf["research"]["story"]["warnings"] == []


# ---------- 대본만 뽑아 보는 명령 ----------

def test_try_script_reads_files_and_prints(tmp_path, capsys):
    plain = tmp_path / "facts.txt"
    plain.write_text("# 주유기\nc1: 노즐 끝에 구멍이 있다\nc2 공기를 빨아들인다\n\n", encoding="utf-8")
    assert [c["id"] for c in try_script.read_facts(plain.read_text(encoding="utf-8"))["claims"]] == ["c1", "c2"]
    assert [c["id"] for c in try_script.read_facts('["하나", "둘"]')["claims"]] == ["c1", "c2"]
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"topic": "주유기", **RESEARCH}, ensure_ascii=False), encoding="utf-8")
    ask, prompts = _asker(_answer(), {"claims": [{"id": "c1", "verdict": "match"}], "scenes": [{"n": 3, "problem": "단정"}]})
    assert try_script.main([str(facts), "--check"], ask=ask) == 0
    out = capsys.readouterr().out
    assert f"* {PUMP[0][1]}" in out and " 1 [시작]" in out and "c6 사실 6 — 미국 속도 규정" in out and "장면 3: 단정" in out
    assert len(prompts) == 2
    assert try_script.main([str(facts), "--prompt"]) == 0 and "[1단계" in capsys.readouterr().out
    assert try_script.main([str(plain)]) == 2 and try_script.main([str(tmp_path / "none"), "--topic", "x"]) == 2


def test_reveal_goes_to_the_answer_scene_first():
    """속이 드러나는 그림(#140)은 원리 장면을 먼저 고르게 한다."""
    prompt = writer.build_script_prompt("주유기", "제목", "", RESEARCH, 13, 16)
    assert prompt.count(stories.REVEAL_FIRST) == 1 and prompt.index("visual.reveal(선택)") < prompt.index(stories.REVEAL_FIRST)


def test_no_useful_scene_is_asked_once():
    rows = [("원리" if part == "쓸모" else part, text, ids) for part, text, ids in PUMP]
    _, story, prompts = _write(_answer(rows), _answer(rows))
    assert "달라지는 것" in prompts[1] and len(prompts) == 2 and story["warnings"] == []


def test_questions_are_counted_by_sentence():
    assert len([p for p in stories.sentences("왜죠? 정말일까요") if stories.is_question(p)]) == 2
    for text in ("그 힘은 어디서 올까요? 바로 기름입니다.", "왜 울퉁불퉁하냐고요? 물 때문입니다."):
        assert stories.answers_itself(text), text
    for text in ("더 넣으신 적 있나요? 그러면 안 됩니다.", "\"기름 더 들어갈까요?\" 하고 묻는 분이 많습니다.",
                 "한번 확인해 볼까요? 손잡이를 보세요.", "더 넣은 적 있나요? 왜 그럴까요?"):
        assert not stories.answers_itself(text), text
    first = [{"text": "기름은 왜 멈출까요? 구멍 때문입니다."}]
    assert stories.style_problems(first) and stories.style_problems(first, fixed_first=True) == []  # 사용자가 정한 말


def test_editing_a_line_updates_length_warnings():
    def rows(seconds, first="가."):
        return [{"text": first if n == 1 else f"{n}번입니다" if n % 2 else f"{n}번이죠", "seconds": seconds} for n in range(1, 13)]
    story = {"chosen": False, "warnings": ["길이가 약 60초예요(40~55초)", "장면 3이 버리기로 한 사실(c1)을 써요"]}
    kept = stories.refresh_warnings(story, rows(5.0), rows(4.0))
    assert kept["warnings"] == ["장면 3이 버리기로 한 사실(c1)을 써요"]
    assert stories.refresh_warnings(kept, rows(4.0), rows(5.0))["warnings"][-1] == "길이가 약 60초예요(40~55초)"
    # 목소리를 꽂아 장면 길이가 달라진 뒤에도 예전 길이 경고가 남거나 둘로 늘지 않는다
    assert stories.refresh_warnings(story, rows(4.0), rows(4.0))["warnings"] == ["장면 3이 버리기로 한 사실(c1)을 써요"]
    short = [{"text": "가죠.", "seconds": 4.0}]  # 원래부터 짧던 편(가짜 대본)은 글을 고쳐도 새 경고를 달지 않는다
    assert stories.refresh_warnings({"warnings": []}, short, [{"text": "나죠.", "seconds": 4.0}])["warnings"] == []


# ---------- 조사: 보는 사람에게 달라지는 것 ----------

def test_research_looks_for_useful_facts():
    prompt = writer.build_research_prompt("주유기", "제목", "why")
    assert "보는 사람에게 달라지는 것" in prompt and "제조사 설명서" in prompt and "0개도" in prompt
    schema = writer.RESEARCH_SCHEMA["properties"]["claims"]["items"]
    assert schema["properties"]["useful"] == {"type": "boolean"} and "useful" in schema["required"]
    evidence = [{"source_id": "a", "quote": "탁 소리가 나면 멈추십시오", "value": ""}]
    made = writer.finish_research({"sources": [{"id": "a", "url": "https://example.org/a", "kind": "official"}], "claims": [
        {"text": "더 넣으면 장치가 손상될 수 있다", "kind": "other", "useful": True, "evidence": evidence},
        {"text": "구멍이 있다", "kind": "principle", "useful": "yes", "evidence": evidence}]})
    assert [c["useful"] for c in made["claims"]] == [True, False]
    lines = writer.fact_lines(made).splitlines()
    assert "써먹을 사실" in lines[0] and "써먹을 사실" not in lines[1]


# ---------- 주인공 물건 ----------

HERO = "a black fuel nozzle with a silver spout and one small hole near the tip"


def _with_hero(*numbers, hero=HERO):
    answer = _answer(hero=hero)
    for n in numbers:
        answer["scenes"][n - 1]["visual"]["hero"] = True
    return answer


def test_hero_look_is_the_same_text_in_its_scenes():
    scenes, _, prompts = _write(_with_hero(1, 2, 5))
    assert "visual.hero를 true" in prompts[0] and "그 물건 안에서" in prompts[0]
    assert [s["n"] for s in scenes if writer.hero_of(s["visual"])] == [1, 2, 5]
    assert all((HERO in s["visual"]["prompt"]) == (s["n"] in (1, 2, 5)) for s in scenes)
    assert HERO in writer.scene_prompt(scenes[0]["visual"], "render3d")
    assert not any("hero" in s["visual"] for s in _write(_with_hero(1, hero=""))[0])


def test_first_picture_of_the_hero_is_the_reference(tmp_path, monkeypatch):
    """같은 모습(hero)으로 그린 그림만 '같은 물건' 참고로 붙인다. 없으면 예전처럼 색감만."""
    from app.config import get_settings
    from app.shortform import jobs, providers

    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path))
    for n in (1, 2, 3):
        (tmp_path / f"{n}.png").write_bytes(b"x")
    pictures = [models.ShortformAsset(id=n, scene_no=n, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_DONE, path=f"{n}.png")
                for n in (1, 2, 3)]
    sf = models.Shortform(options={}, scenes=[], assets=pictures)
    jobs.put_asset_meta(sf, 2, **{jobs.ASSET_HERO: "an old nozzle"})
    jobs.put_asset_meta(sf, 3, **{jobs.ASSET_HERO: HERO})
    assert jobs.reference_image(sf, 4, HERO) == str(tmp_path / "3.png") and jobs.reference_image(sf, 3, HERO) == ""
    assert jobs.reference_image(sf, 4) == str(tmp_path / "1.png")
    sf.scenes = [{"n": 3, "visual": {"shot": "aerial"}}]  # 넓은 장면은 물건이 작아 물건의 본으로 쓰지 않는다
    assert jobs.reference_image(sf, 4, HERO) == ""
    same = providers.build_image_prompt("x", with_reference=True, same_object=True)
    assert providers.SAME_OBJECT_RULE in same and "Do NOT copy its objects" not in same
    assert providers.SAME_OBJECT_RULE not in providers.build_image_prompt("x", with_reference=False, same_object=True)


def test_hero_pictures_are_drawn_from_the_first_one(client, monkeypatch):
    """승인 뒤 그림 걸음까지: 첫 그림은 기준 그림 없이, 같은 물건이 나오는 다음 그림은 그것을 참고로."""
    from app.shortform import providers

    calls = []
    real = providers.make_image

    def spy(prompt, **kwargs):
        calls.append((prompt, kwargs))
        return real(prompt, **kwargs)

    monkeypatch.setattr(providers, "make_image", spy)
    monkeypatch.setattr(providers, "image_off_reason", lambda: "")
    monkeypatch.setattr(providers, "image_provider", lambda: "fake")
    sf = _review(client)

    def hero(row):
        row.scenes = [{**s, "visual": {**s["visual"], "kind": "gen_image" if s["n"] <= 3 else "card", "action": "x", "shot": "cutaway",
                                       **({"hero": HERO} if s["n"] in (1, 3) else {})}} for s in row.scenes]

    _edit(sf["id"], hero)
    sf = client.get(f"/api/shortforms/{sf['id']}").json()
    _run(client, _act(client, sf, "approve-script")["id"])
    first, second, third = calls[:3]
    assert HERO in first[0] and "reference" not in first[1]
    assert HERO not in second[0] and "same_object" not in second[1]
    assert HERO in third[0] and third[1]["same_object"] is True and third[1]["reference"].name.startswith("scene-1-")


def test_first_line_can_be_split_over_two_pictures():
    """첫 문장을 두 그림(넓게 → 가까이)으로 나눠도 첫마디로 본다. 고른 첫마디여도 또 끼워 넣지 않는다."""
    head, tail = "주유기는 기름이 가득 찼는지 모릅니다.", "그런데도 알아서 딱 멈추죠."
    whole = f"{head} {tail}"
    rows = [("시작", head, ["c1"]), ("시작", tail, ["c1"]), *PUMP[2:]]
    scenes, story, prompts = _write(_answer(rows, hook=whole))
    assert len(prompts) == 1 and [s["text"] for s in scenes[:2]] == [head, tail] and story["warnings"] == []
    scenes, story, prompts = _write(_answer(rows, hook=whole, hooks=[]), hook=whole)
    assert len(prompts) == 1 and len(scenes) == 13 and story["hook"] == whole


def test_first_scene_is_kept_under_three_and_a_half_seconds():
    """이슈 #147: 첫 장면은 3.5초 이하(초당 5.5음절). 한 번만 되묻고, 그래도 길면 그대로 받는다."""
    head, tail = PUMP[0][1], PUMP[1][1]
    assert stories.first_too_long([{"text": head}]) == "" and stories.FIRST_SYLLABLES / 5.5 <= 3.5
    long = [("시작", f"{head} {tail}", ["c1"]), *PUMP[2:]]
    scenes, story, prompts = _write(_answer(long, hook=long[0][1]), _answer())
    assert "장면 1과 2로 나눌 것" in prompts[1] and scenes[0]["text"] == head
    scenes, story, prompts = _write(_answer(long, hook=long[0][1]), _answer(long, hook=long[0][1]))
    assert len(prompts) == 2 and scenes[0]["text"] == long[0][1] and story["warnings"] == []
    one = "주유기는 기름이 가득 찼는지 하나도 모르고 그냥 멈춥니다."  # 고른 첫마디가 한 문장이면 나눌 수도 줄일 수도 없다
    assert stories.first_too_long([{"text": one}]) and not stories.first_too_long([{"text": one}], fixed=one)
    assert "3초 안팎" in prompts[0]


def test_fixed_first_line_is_never_split_or_doubled():
    """고정 첫마디는 한 장면으로 모은다(사실 대조가 한 장면 안에서만 그 말을 뺀다). 뒤에 말이 붙어도 첫마디가 두 번 나오지 않는다."""
    head, tail = "이 다리는 1973년에 멈췄습니다.", "그런데 아직 서 있죠."
    fixed = {"opening": f"{head} {tail}"}
    assert "두 그림(넓게" not in writer.build_script_prompt("a", "b", "why", {}, 13, 16, fixed)
    assert "두 그림(넓게" in writer.build_script_prompt("a", "b", "why", {}, 13, 16)
    data = _answer([("시작", head, ["c1"]), ("시작", tail, ["c2"]), *PUMP[1:]])
    scenes = writer.fit_scenes(data, {"c1", "c2"}, 16, fixed, image_on=True)
    assert scenes[0]["text"] == fixed["opening"] and scenes[0]["claim_ids"] == ["c1", "c2"] and scenes[1]["text"] == PUMP[1][1]
    data["scenes"][1]["text"] = tail + " 신기하죠."
    for options in (fixed, {stories.HOOK_KEY: f"{head} {tail}"}):
        scenes = writer.fit_scenes(data, {"c1", "c2"}, 16, options, image_on=True)
        assert [s["text"] for s in scenes[:2]] == [fixed["opening"], "신기하죠."]
