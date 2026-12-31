"""숏폼 대본의 이야기 규칙(이슈 #142·#159·#291): 지시문·답 읽기·코드 검사·다시 묻기, 첫마디 고르기로 다시 쓰기, 예전 편·고정 첫마디.

실제 Claude는 부르지 않는다. 지시문을 실제로 돌려 보는 명령은 app/shortform/try_script.py.
"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, worker
from app.ai import shortform as writer
from app.ai import story as stories
from app.ai import story_review as reviews
from app.ai.base import AIError, AIQuotaError
from app.db import SessionLocal
from app.main import app
from app.shortform import limits, mood, paste, try_script

# 검사에 하나도 걸리지 않는 대본. 센 숫자(1억 병·350만 병)가 든 장면까지 이어진다
SOJU = [
    ("시작", "소주병은 원래 초록색이 아니었습니다.", ["c1"]),
    ("답", "한 소주가 초록 병으로 크게 뜨자, 다른 회사도 따라 쓴 거예요.", ["c1"]),
    ("이유", "예전 소주는 투명하거나 옅은 하늘색 병에 담겨 팔렸죠.", ["c2"]),
    ("이유", "1994년에 나온 새 소주는 맑은 병들 틈에서 깨끗해 보여야 했습니다.", ["c2"]),
    ("이유", "그래서 초록색 병을 골랐고, 이 소주가 큰 인기를 끌자", ["c2"]),
    ("이유", "경쟁 회사들도 앞다퉈 초록병을 쓰기 시작했습니다.", ["c3"]),
    ("이유", "그런데 병 규격이 다르면 빈 병을 골라내 서로 바꾸느라 돈이 들죠.", ["c3"]),
    ("이유", "그래서 2009년, 흔하던 360mL 초록병을 함께 쓰기로 했습니다.", ["c3"]),
    ("이유", "그렇게 같이 쓰던 2019년, 한 회사가 옛 하늘색 병을 되살려 내놨고,", ["c4"]),
    ("이유", "7개월 만에 1억 병 넘게 팔리자 빈 병이 경쟁사로 섞여 들었습니다.", ["c4"]),
    ("이유", "한 곳이 반환을 거부해 350만 병 넘게 쌓였다는 보도도 나왔죠.", ["c4"]),
    ("이유", "깨끗해 보이려던 초록을 나눠 쓰다, 서로 얽힌 사이가 된 겁니다.", ["c5"]),
    ("이유", "그래서 2022년엔 그 경쟁사도 투명한 병 소주를 따로 내놓았고,", ["c5"]),
    ("맺음", "초록병 옆자리에 맑은 병이 다시 섰습니다.", []),
]
HOOKS = [SOJU[0][1], "소주병의 초록은 소주와 상관없습니다.", "소주 회사들은 병을 나눠 씁니다.", "소주병은 공장을 떠돌아다닙니다.",
         "초록병은 한 회사의 고집이었습니다."]
STEPS = ["맑은 병들 틈에서 새 소주가 초록 병을 골랐다", "인기를 끌자 경쟁사도 따라 썼다", "빈 병을 함께 쓰게 됐다"]
REVIEWER = "까다로운 편집자"  # 검토 지시문(story_review)의 첫머리
PASS = {"title_question": "왜 초록색인가", "answers_title": True, "answer_scenes": [2],
        "lines": [{"n": n, "link": "앞 줄의 병"} for n in range(2, 17)], "problems": []}
RESEARCH = {"claims": [{"id": f"c{n}", "text": f"사실 {n}", "kind": "principle"} for n in range(1, 7)]}
SHOTS = ("macro", "wide", "cutaway", "process")


def _formed(hooks) -> list:
    return [{"form": stories.HOOK_FORMS[n % 5], "text": hook} for n, hook in enumerate(hooks)] if isinstance(hooks, list) else hooks


def _answer(rows=SOJU, **extra) -> dict:
    scenes = [{"part": part, "text": text, "claim_ids": ids, "names": [],
               "visual": {"kind": "upload_video", "shot": SHOTS[i % 4], "setting": f"place {i}", "action": f"move {i}",
                          "change": f"빈 상자 {i} → 상자에 병이 참"}}
              for i, (part, text, ids) in enumerate(rows)]
    return {"hook": rows[0][1], "title_question": "왜 다 초록색일까?", "lead": "초록 소주병", "answer": "한 회사의 초록을 따라 쓰고 나눠 써서.",
            "expect": "초록이 햇빛을 막아 줘서", "ending": "맑은 병이 다시 옆에 섰다", "steps": STEPS, "drop": ["c6: 도수 이야기라 답과 상관없음"], "fixed": ["x"], "visual_style": "Real photo.",
            "scenes": scenes, **extra, "hooks": _formed(extra.get("hooks", HOOKS))}


def _asker(*answers, reviews=()):
    """차례로 답하는 가짜 Claude와 받은 지시문. 검토는 따로 센다(ask.reviews): 정해 주지 않으면 걸리는 것이 없다고 답한다."""
    left, prompts, verdicts = list(answers), [], list(reviews)

    def ask(prompt):
        looking = REVIEWER in prompt
        (ask.reviews if looking else prompts).append(prompt)
        answer = (verdicts.pop(0) if verdicts else PASS) if looking else left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

    ask.reviews = []
    return ask, prompts


def _write(*answers, research=RESEARCH, **options):
    ask, prompts = _asker(*answers)
    scenes, story = writer.write_story("소주병", "소주병은 왜 다 초록색일까", research, 14, 16, options=options, target_seconds=55, ask=ask)
    return scenes, story, prompts


def _swap(rows, index, text=None, ids=None):
    rows = list(rows)
    part, old_text, old_ids = rows[index]
    rows[index] = (part, old_text if text is None else text, old_ids if ids is None else ids)
    return rows


# ---------- 지시문 ----------

def _prompt(**options) -> str:
    return writer.build_script_prompt("주유기", "제목", "why", RESEARCH, 14, 16, options, target_seconds=55)


def test_prompt_has_story_rules_and_no_old_ones():
    prompt = _prompt()
    for words in ("[1단계: 이야기 줄기부터 정합니다]", "사실을 다 쓰는 것은 잘못입니다", "활주로는 매끈하면 안 됩니다", "첫마디 후보 다섯 개",
                  "55초(공백 빼고 385자)", "채우려고 사실을 끼우지 않습니다", "장면 14개(많아도 16개)", "9장면·40초 아래로", "[4단계",
                  "주인공도 이야기 줄기도 하나", "시간 차례에 맞아도", "왜 하필 그렇게?", "그 이야기를 빼야 한다는 신호", "한 장면 안에서 끝냅니다", "그 수가 무슨 뜻이었는지", "서로 바꿔 놓아도 말이 되면 나열", "15초 안쪽", "새 사실은 하나만", "앞 문장이 꺼낸 말을 다음 문장이", "시대를 오가면", "처음 나온 그 자리에서", "새 궁금증을 남깁니다", "**아직 말하지 않은 것**", "질문에 직접 답하지 않아도 버리지 않습니다", "그 결과까지 미리 말하지 않습니다", "정말 없을 때만 줄기의 결론", "똑같이 고를 수 있습니다", "고개만 끄덕일 설명", "떠오르는 것**으로", "정말 눈에 보이는", "뒤에서 받아 쓰지 않는 문장(곁가지)",
                  "견줄 사실을 나란히", "그대로 씁니다", "사실이 말하는 데까지만 또렷하게", "단정해서 말할 수 있는 다른 사실로 후보를", "질문 하나로 좁힌 제목", "사실 목록이 직접 말한 것이어야", "소리를 끄고 그것만 봐도", "카메라가 다가가거나",
                  "재미보다 먼저", "많아야 1번입니다(첫마디 포함)", "혼자 묻고 바로 답하지 않습니다", "끝까지 제 이름으로",
                  "form(물음·숫자·장면·어긋남·뒤집기)", "제목을 그대로 되묻지 않습니다", "크기가 느껴지는 숫자만", "정말 그렇게 여길 때", "로 받지 말고", "사막 한가운데에", "문어는 심장이", "부정으로 끝나는 후보는 2개까지", "남은 사실은 맺음이 아닙니다", "떠올려 보세요\" 같은 빈 권유", "세운 어긋남", "정말 뒤집힐 때만", "앞 줄의 이유를 말할 때만", "\"그전에는\"처럼 말로",
                  "주어를 빼지 않습니다", "누가 그렇게 말했는지", "무엇에 쓰던 것인지", "9 [맺음] 하루를 열던 종이", "lead: 보신각 종", "베끼지 않습니다"):
        assert words in prompt, words
    for old in ("를 섞어 말하듯", "짧은 질문이나 뜻밖의 사실", "약 432자", "35~40자", "당연한 것 깨기", "시청자가 스스로 묻게", "하나를 골라 끝까지",
                "아주 짧은 문장을 두세 번", "비밀(", "쓸모(", "원리(", "정리(",
                "3분의 2", "4분의 1", "고비", "의문", "40~55초", "12~14개", "그 전에는 답을", "\"지금\"", "이야기를 세게 만드는", "turns", "두 장면에 걸쳐도", "라디오", "일본 사찰", "경성"):
        assert old not in prompt, old
    for field in ("hooks", "hook", "title_question", "lead", "answer", "expect", "ending", "steps", "link", "drop", "part", "hero", "change"):
        assert f'"{field}"' in prompt.split("[답 형식]")[1]


def test_prompt_with_fixed_or_picked_hook():
    picked = _prompt(hook="주유기는 공기를 마십니다.")
    assert '정확히 "주유기는 공기를 마십니다."입니다' in picked and "첫마디 후보 다섯 개" not in picked
    both = _prompt(hook="주유기는 공기를 마십니다.", opening="오늘의 왜!")
    assert '정확히 "오늘의 왜!"입니다' in both and "공기를 마십니다" not in both  # 고정 첫마디가 먼저


def test_check_prompt_looks_at_interpretation_and_hook():
    prompt = writer.build_check_prompt(RESEARCH, [{"n": 1, "text": SOJU[0][1], "claim_ids": ["c1"]}])
    assert "첫마디(장면 1)도 봅니다" in prompt and "없는 원인·결과" in prompt and "일상 비유 자체" in prompt and '"~수 있다"인 사실' in prompt


# ---------- 답 읽기·저장할 것 ----------

def test_limits_agree():
    assert stories.HOOK_MAX == writer.SCENE_TEXT_MAX == limits.TEXT_MAX
    assert stories.SCENES == (limits.SCENES_MIN, limits.SCENES_TARGET) and stories.SECONDS == (0, limits.TARGET_SECONDS)
    assert stories.PASTED_SCENES == paste.scenes_range(mood.PLAIN)


def test_chosen_example_passes_every_check():
    scenes, story, prompts = _write(_answer())
    assert len(prompts) == 1 and story["warnings"] == []
    assert [s["part"] for s in scenes] == [part for part, _, _ in SOJU]
    assert story["hooks"] == HOOKS and story["hook"] == SOJU[0][1] and story["chosen"] is False
    assert story["drop"] == [{"id": "c6", "why": "도수 이야기라 답과 상관없음"}]
    assert story["title_question"] == "왜 다 초록색일까?" and story["steps"] == STEPS and story["expect"] and story["lead"] == "초록 소주병"
    assert story["review"] == {"items": [], "checked": True, "rewritten": False}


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
    assert len(scenes) == len(SOJU) and story["hooks"] == [SOJU[0][1]] and story["drop"] == [] and story["warnings"] == []


# ---------- 코드 검사: 한 번 다시 묻고, 두 번째도 어기면 경고만 ----------

@pytest.mark.parametrize("rows, words", [
    (_swap(SOJU, 0, "소주병은 왜 다 초록색일까요?"), "제목을 그대로 되물어요"),
    (_swap(_swap(_swap(SOJU, 3, "새 소주는 깨끗해 보여야 했거든요."), 5, "경쟁 회사들도 따라 썼거든요."), 7, "그래서 초록병을 함께 쓰기로 했거든요."), "\"~거든요\"가 3번"),
    (_swap(SOJU, 6, "그런데 병 규격이 다르면 빈 병을 골라내느라 돈이 듭니다."), "장면 6~8의 말끝이 모두 \"~니다\""),
    (_swap(SOJU, 10, "참고로 한 곳에는 350만 병 넘게 쌓였다는 보도도 나왔죠."), "장면 11에 \"참고로\""),
    (_swap(SOJU, 10, "또한 한 곳에는 350만 병 넘게 쌓였다는 보도도 나왔죠."), "장면 11에 \"또한\""),
    (_swap(SOJU, 10, "비밀은 바로 공장 마당에 쌓인 350만 병이죠."), "장면 11에 \"비밀은 바로\""),
    (_swap(SOJU, 11, "결국 서로 따라 쓰다 모두 초록이 된 셈이죠."), "결국 ~인 셈이죠"),
    (_swap(SOJU, 11, "결국 모두가 같은 병을 나눠 쓴 셈입니다."), "결국 ~인 셈이죠"),
    (_swap(_swap(SOJU, 3, "새 소주가 맑은 병들 틈에서 안 보였기 때문입니다."), 5, "경쟁 회사들도 잘 팔고 싶었기 때문입니다."), "설명문 말끝이 2번"),
    (_swap(SOJU, 10, ids=["c6"]), "버리기로 한 사실(c6)"),
    (_swap(_swap(SOJU, 2, "그 병들은 다 어디로 갔을까요?"), 6, "그런데 병 규격이 서로 다르면 어떻게 될까요?"), "묻는 문장이 2번"),
    (_swap(SOJU, 4, "무엇을 골랐을까요? 바로 초록색 병입니다."), "장면 5에서 혼자 묻고 바로 답해요"),
    ([*SOJU[:4], SOJU[13]], "장면이 5개예요(6~14개)"),
    ([(part, "가나다라마 " * 6 + ("죠" if n % 2 else "다"), ids) for n, (part, _, ids) in enumerate(SOJU)], "길이가 약 60초예요(55초까지)"),
    ([(("답" if n == 5 else "이유" if n == 1 else part), text, ids) for n, (part, text, ids) in enumerate(SOJU)], "짧은 답이 늦게 나와요(장면 6까지"),
    ([*SOJU[:3], ("답", *SOJU[3][1:]), *SOJU[4:]], "장면 차례가 시작→답→이유→맺음가 아니에요"),
    ([(("이유" if part == "맺음" else part), text, ids) for part, text, ids in SOJU], "빠진 자리가 있어요(맺음)"),
])
def test_broken_rule_is_asked_once_then_only_warned(rows, words):
    good, _, prompts = _write(_answer(rows), _answer())
    assert "[다시 요청]" in prompts[1] and words in prompts[1]
    assert [s["text"] for s in good] == [text for _, text, _ in SOJU]
    scenes, story, prompts = _write(_answer(rows), _answer(rows))
    assert len(prompts) == 2 and len(scenes) >= len(rows)
    assert len(story["warnings"]) >= 1 and any(words in w for w in story["warnings"])


def test_scene_one_must_be_the_hook():
    other = _answer(hook=HOOKS[1])
    _, story, prompts = _write(other, other)
    assert stories.HOOK_WARNING in prompts[1] and story["warnings"] == [stories.HOOK_WARNING]
    marked = _answer(_swap(SOJU, 0, "소주병은 원래 / ==초록색==이 아니었습니다"), hook=SOJU[0][1])
    assert len(_write(marked)[2]) == 1  # 강조·끊는 표시와 끝 마침표는 다른 말이 아니다


def test_too_long_hook_is_asked_again():
    long = "소주병은 우리가 식당에서 늘 보던 것과 다르게 아주 오래전 처음에는 전혀 초록색이 아니었습니다."
    assert len(long) > stories.HOOK_MAX
    _, story, prompts = _write(_answer(_swap(SOJU, 0, long)), _answer())
    assert "hook이" in prompts[1] and story["warnings"] == []


def test_using_every_fact_is_asked_once_and_then_accepted():
    research = {"claims": RESEARCH["claims"][:5]}
    every = _answer(drop=[])
    scenes, story, prompts = _write(every, every, research=research)
    assert "하나도 버리지 않고" in prompts[1] and len(prompts) == 2
    assert story["warnings"] == [] and len(scenes) == len(SOJU)


def test_shot_and_story_problems_go_in_one_retry():
    bad = _answer(_swap(SOJU, 0, "소주병은 왜 다 초록색일까요?"))
    for scene in bad["scenes"]:
        scene["visual"]["shot"] = "wide"
    _, _, prompts = _write(bad, _answer())
    assert len(prompts) == 2 and "샷 계획" in prompts[1] and "제목을 그대로 되물어요" in prompts[1]


SIDE = "참고로 한 곳에는 350만 병 넘게 쌓였다는 보도도 나왔죠."


def test_first_answer_is_kept_when_retry_is_unreadable():
    rows = _swap(SOJU, 10, SIDE)
    scenes, story, _ = _write(_answer(rows), "형식이 아닌 답")
    assert scenes[10]["text"] == rows[10][1] and len(story["warnings"]) == 1


def test_first_answer_is_kept_when_the_retry_call_fails():
    rows = _swap(SOJU, 10, SIDE)
    scenes, story, _ = _write(_answer(rows), AIError("시간 초과"))
    assert len(scenes) == len(rows) and len(story["warnings"]) == 1
    with pytest.raises(AIQuotaError):  # 한도 오류는 워커가 쉬었다 다시 한다
        _write(_answer(rows), AIQuotaError("한도"))


def test_retry_shows_the_first_answer_and_keeps_the_better_one():
    """다시 물을 때 앞 답을 보여 주어 걸린 곳만 고치게 하고, 다시 물은 답이 규칙을 더 많이 어기면 첫 답을 쓴다(#145)."""
    one = _swap(SOJU, 10, SIDE)
    worse = _swap(_swap(one, 9, "놀랍게도 빈 병이 경쟁사로 섞여 들었습니다."), 3, "여러분, 새 소주는 깨끗해 보여야 했습니다.")
    scenes, _, prompts = _write(_answer(one), _answer(worse))
    assert len(prompts) == 2 and "[앞의 답]" in prompts[1] and one[10][1] in prompts[1] and "걸린 곳만 고치고" in prompts[1]
    assert [s["text"] for s in scenes] == [text for _, text, _ in one]
    scenes, _, _ = _write(_answer(worse), _answer(one))
    assert [s["text"] for s in scenes] == [text for _, text, _ in one]


def test_put_in_hook_does_not_leave_the_models_first_line():
    """고른 첫마디를 코드가 끼워 넣으면 모델이 쓴 첫 문장이 장면 2에 남지 않는다(첫마디가 두 번 들리지 않게, #145)."""
    hook = "소주 회사들은 병을 나눠 씁니다."
    scenes, _, _ = _write(_answer(), _answer(), **{stories.HOOK_KEY: hook})
    texts = [s["text"] for s in scenes]
    assert texts[0] == hook and SOJU[0][1] not in texts and texts[1] == SOJU[1][1]
    longer = _swap(SOJU, 0, SOJU[0][1] + " 귀가 없거든요.")  # 첫 문장 뒤에 이어진 말은 남는다
    scenes, _, _ = _write(_answer(longer), _answer(longer), **{stories.HOOK_KEY: hook})
    assert [s["text"] for s in scenes][:2] == [hook, "귀가 없거든요."]


def test_used_fact_is_not_listed_as_dropped():
    rows = _swap(SOJU, 10, ids=["c6"])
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
    rows = [("시작", "알고 계셨나요?", []), *SOJU[1:]]
    scenes, story, prompts = _write(_answer(rows, hooks=[]), opening="알고 계셨나요?", hook="버려지는 말")
    assert len(prompts) == 1 and scenes[0]["text"] == "알고 계셨나요?"  # 사용자가 정한 말은 질문이어도 둔다
    assert story["hook"] == "알고 계셨나요?" and story["hooks"] == [] and story["warnings"] == [] and story["chosen"]
    scenes, _, prompts = _write(_answer(), _answer(), opening="오늘의 왜!")  # 두 번 다 빠뜨리면 넣는다(예전과 같다)
    assert len(prompts) == 2 and scenes[0]["text"] == "오늘의 왜!" and scenes[1]["text"] == SOJU[0][1]


def test_picked_hook_is_always_scene_one():
    pick = HOOKS[3]
    scenes, story, prompts = _write(_answer(_swap(SOJU, 0, pick), hook=pick, hooks=[]), hook=pick)
    assert len(prompts) == 1 and scenes[0]["text"] == pick and story["hook"] == pick
    scenes, story, prompts = _write(_answer(SOJU[1:]), _answer(SOJU[1:]), hook=pick)
    assert len(prompts) == 2 and scenes[0]["text"] == pick and story["warnings"] == []
    assert [s["text"] for s in scenes[1:]] == [text for _, text, _ in SOJU[1:]]  # 답부터 쓴 대본의 짧은 답이 첫마디에 밀려 사라지지 않는다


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
    story = {"hooks": [], "chosen": False, "warnings": [stories.HOOK_WARNING, stories.ECHO_WARNING, "장면 2이 버리기로 한 사실(c6)을 써요"]}
    before = [{"text": "왜일까요?"}, {"text": "이렇습니다."}]
    after = stories.refresh_warnings(story, before, [{"text": "당연하지 않습니다."}, before[1]])
    assert after["warnings"] == ["장면 2이 버리기로 한 사실(c6)을 써요"]
    worse = stories.refresh_warnings(after, before, [before[0], {"text": "참고로 이렇습니다."}])
    assert stories.refresh_warnings({**story, "warnings": ["첫 장면이 질문으로 끝나요"]}, before, before)["warnings"] == []  # 이제 짚지 않는 예전 경고는 사라진다
    assert any("참고로" in w for w in worse["warnings"])


def test_edit_scene_text_updates_story_warnings(client):
    sf = _review(client)
    sf = _act(client, sf, "scenes/6/text", text="참고로 매일 쓰지만 까닭까지는 잘 몰랐던 거예요.")
    assert any("참고로" in w for w in sf["research"]["story"]["warnings"])
    sf = _act(client, sf, "scenes/6/text", text="매일 쓰지만 그 까닭까지는 아무도 잘 몰랐던 거예요.")
    assert not any("참고로" in w for w in sf["research"]["story"]["warnings"])


# ---------- 대본만 뽑아 보는 명령 ----------

def test_try_script_reads_files_and_prints(tmp_path, capsys):
    plain = tmp_path / "facts.txt"
    plain.write_text("# 주유기\nc1: 노즐 끝에 구멍이 있다\nc2 공기를 빨아들인다\n\n", encoding="utf-8")
    assert [c["id"] for c in try_script.read_facts(plain.read_text(encoding="utf-8"))["claims"]] == ["c1", "c2"]
    assert [c["id"] for c in try_script.read_facts('["하나", "둘"]')["claims"]] == ["c1", "c2"]
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"topic": "소주병", **RESEARCH}, ensure_ascii=False), encoding="utf-8")
    ask, prompts = _asker(_answer(), {"claims": [{"id": "c1", "verdict": "match"}], "scenes": [{"n": 3, "problem": "단정"}]})
    assert try_script.main([str(facts), "--check"], ask=ask) == 0
    out = capsys.readouterr().out
    assert f"* [물음] {SOJU[0][1]}" in out and " 1 [시작]" in out and "c6 사실 6 — 도수 이야기" in out and "제목의 질문: 왜 다 초록색일까?" in out and "화면: 빈 상자 0 → " in out and "장면 3: 단정" in out
    assert len(prompts) == 2
    assert try_script.main([str(facts), "--prompt"]) == 0 and "[1단계" in capsys.readouterr().out
    assert try_script.main([str(plain)]) == 2 and try_script.main([str(tmp_path / "none"), "--topic", "x"]) == 2


def test_reveal_goes_to_the_answer_scene_first():
    """속이 드러나는 그림(#140)은 원리 장면을 먼저 고르게 한다."""
    prompt = writer.build_script_prompt("주유기", "제목", "", RESEARCH, 14, 16)
    assert prompt.count(stories.REVEAL_FIRST) == 1 and prompt.index("visual.reveal(선택)") < prompt.index(stories.REVEAL_FIRST)


def test_missing_outline_is_asked_once():
    """제목의 질문·답·줄기를 비워 두거나 예전 자리(비밀·원리)를 쓰면 한 번 되묻는다. 두 번째도 같으면 받는다."""
    bare = _answer(title_question="", lead="", answer="", steps=STEPS[:1])
    _, story, prompts = _write(bare, bare)
    assert "title_question·lead·answer가 비었음" in prompts[1] and "(steps)이 1개임(2~6개" in prompts[1]
    assert len(prompts) == 2 and story["warnings"] == []
    old = _answer([("비밀" if part == "답" else part, text, ids) for part, text, ids in SOJU])
    scenes, _, prompts = _write(old, old)
    assert "part(시작·답·이유·맺음)가 없는 장면" in prompts[1] and "part" not in scenes[1]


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
    story = {"chosen": False, "warnings": ["길이가 약 60초예요(55초까지)", "장면 3이 버리기로 한 사실(c1)을 써요"]}
    kept = stories.refresh_warnings(story, rows(5.0), rows(4.0))
    assert kept["warnings"] == ["장면 3이 버리기로 한 사실(c1)을 써요"]
    assert stories.refresh_warnings(kept, rows(4.0), rows(5.0))["warnings"][-1] == "길이가 약 60초예요(55초까지)"
    # 목소리를 꽂아 장면 길이가 달라진 뒤에도 예전 길이 경고가 남거나 둘로 늘지 않는다
    assert stories.refresh_warnings(story, rows(4.0), rows(4.0))["warnings"] == ["장면 3이 버리기로 한 사실(c1)을 써요"]
    short = [{"text": "가죠.", "seconds": 4.0}]  # 원래부터 짧던 편(가짜 대본)은 글을 고쳐도 새 경고를 달지 않는다
    assert stories.refresh_warnings({"warnings": []}, short, [{"text": "나죠.", "seconds": 4.0}])["warnings"] == []


# ---------- 조사: 보는 사람에게 달라지는 것 ----------

def test_research_looks_for_useful_facts():
    prompt = writer.build_research_prompt("주유기", "제목", "why")
    for words in ("질문에 바로 답하는 사실", "견줄 숫자", "보통 제품은 몇 %", "흔한 짐작과 왜 틀렸는지", "요즘 달라진 모습이나 예외", "0개도",
                  "서로 다른 곳의 출처 2개 이상", "그대로**(20~150자"):  # 출처 규칙은 그대로다
        assert words in prompt, words
    assert "꼭 넣을 이야기" not in prompt
    schema = writer.RESEARCH_SCHEMA["properties"]["claims"]["items"]
    assert schema["properties"]["useful"] == {"type": "boolean"} and "useful" in schema["required"]
    evidence = [{"source_id": "a", "quote": "탁 소리가 나면 멈추십시오", "value": ""}]
    made = writer.finish_research({"sources": [{"id": "a", "url": "https://example.org/a", "kind": "official"}], "claims": [
        {"text": "더 넣으면 장치가 손상될 수 있다", "kind": "other", "useful": True, "evidence": evidence},
        {"text": "구멍이 있다", "kind": "principle", "useful": "yes", "evidence": evidence}]})
    assert [c["useful"] for c in made["claims"]] == [True, False]
    lines = writer.fact_lines(made).splitlines()
    assert "요즘 모습이나 쓸모" in lines[0] and "쓸 만함" not in lines[1]


# ---------- 주인공 물건 ----------

HERO = "a slim green glass bottle with a silver cap and a long narrow neck"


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
    head, tail = "소주병은 초록색이 아니었습니다.", "원래는 투명했죠."
    whole = f"{head} {tail}"
    rows = [("시작", head, ["c1"]), ("시작", tail, ["c1"]), *SOJU[1:8], *SOJU[9:]]
    scenes, story, prompts = _write(_answer(rows, hook=whole))
    assert len(prompts) == 1 and [s["text"] for s in scenes[:2]] == [head, tail] and story["warnings"] == []
    scenes, story, prompts = _write(_answer(rows, hook=whole, hooks=[]), hook=whole)
    assert len(prompts) == 1 and len(scenes) == 14 and story["hook"] == whole


def test_first_scene_is_kept_under_three_and_a_half_seconds():
    """이슈 #147: 첫 장면은 3.5초 이하(초당 5.5음절). 한 번만 되묻고, 그래도 길면 그대로 받는다."""
    head = SOJU[0][1]
    assert stories.first_too_long([{"text": head}]) == "" and stories.FIRST_SYLLABLES / 5.5 <= 3.5
    tail = "원래는 투명한 병이었죠."
    long = [("시작", f"{head} {tail}", ["c1"]), *SOJU[1:]]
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
    assert "두 그림(넓게" not in writer.build_script_prompt("a", "b", "why", {}, 14, 16, fixed)
    assert "두 그림(넓게" in writer.build_script_prompt("a", "b", "why", {}, 14, 16)
    data = _answer([("시작", head, ["c1"]), ("시작", tail, ["c2"]), *SOJU[1:]])
    scenes = writer.fit_scenes(data, {"c1", "c2"}, 16, fixed, image_on=True)
    assert scenes[0]["text"] == fixed["opening"] and scenes[0]["claim_ids"] == ["c1", "c2"] and scenes[1]["text"] == SOJU[1][1]
    data["scenes"][1]["text"] = tail + " 신기하죠."
    for options in (fixed, {stories.HOOK_KEY: f"{head} {tail}"}):
        scenes = writer.fit_scenes(data, {"c1", "c2"}, 16, options, image_on=True)
        assert [s["text"] for s in scenes[:2]] == [fixed["opening"], "신기하죠."]


# ---------- 새 짜임(이슈 #159) ----------

@pytest.mark.parametrize("sample", stories.EXAMPLES, ids=lambda one: one.title)
def test_examples_follow_their_own_rules(sample):
    scenes = [{"text": text, "part": part, "seconds": writer.scene_seconds(text), "visual": {"change": change}} for part, text, change in sample.scenes]
    assert not (stories.style_problems(scenes) + stories.carry_problems(scenes) + stories.flow_problems(scenes) + stories.change_asks(scenes)
                + stories.size_problems(scenes))
    assert all(18 <= len(scene["text"]) <= 40 for scene in scenes)
    assert stories.STEPS[0] <= len(sample.steps) <= stories.STEPS[1]


def test_example_is_about_another_thing():
    """같은 물건의 본보기를 보이면 문장을 그대로 베낀다."""
    for topic in ("소주병", "소주병은 왜 다 초록색일까"):
        assert stories.example_for(topic) is stories.EXAMPLES[0]
    for topic in ("제야의 종", "보신각 종은 언제부터 새해 종이 됐을까"):
        assert stories.example_for(topic) is stories.EXAMPLES[1]
    assert stories.example_for("하겐다즈는 왜 비쌀까") is stories.example_for("도로 밑 땅꺼짐") is stories.EXAMPLES[0]
    prompt = writer.build_script_prompt("소주병", "소주병은 왜 다 초록색일까", "why", RESEARCH, 14, 16)
    assert SOJU[0][1] not in prompt and stories.EXAMPLES[0].scenes[0][1] in prompt


# 메인이 본 세 편 가운데 제목에 답하지 않은 것(하겐다즈: "왜 비쌀까"에 "그래서 진하다")
CREAM = [("시작", "이 아이스크림 이름은 지어낸 말입니다.", ["c1"]), ("답", "공기를 덜 섞어서 맛이 이렇게 진한 겁니다.", ["c5"]), *SOJU[2:]]
MISS = {"title_question": "왜 값이 비싼가", "answers_title": False, "answer_scenes": [2], "lines": PASS["lines"], "problems": [
    {"kind": "answer", "scenes": [2], "why": "진한 까닭만 말하고 값이 비싼 까닭은 말하지 않음"},
    {"kind": "list", "scenes": [5, 6, 7], "why": "순서를 바꿔도 말이 됨"}]}


def _reviewed(*answers, reviews, **options):
    ask, prompts = _asker(*answers, reviews=reviews)
    scenes, story = writer.write_story("소주병", "소주병은 왜 비쌀까", RESEARCH, 14, 16, options=options, target_seconds=55, ask=ask)
    return scenes, story, prompts, ask.reviews


def test_script_that_misses_the_title_is_written_again_once():
    miss = _answer(CREAM, hook=CREAM[0][1])
    scenes, story, prompts, reviews = _reviewed(miss, _answer(), reviews=[MISS, PASS])
    assert len(prompts) == 2 and len(reviews) == 2 and scenes[1]["text"] == SOJU[1][1]
    assert "왜 비쌀까" in reviews[0] and CREAM[1][1] in reviews[0] and "사실 5" in reviews[0]
    assert "한 회사의 초록을" not in reviews[0]  # 쓴 쪽의 풀이는 보이지 않는다
    for words in ("[편집자 검토]", "진한 까닭만 말하고", "순서를 바꿔도 말이 되는 나열", "[앞의 대본]", CREAM[1][1], "steps부터 다시"):
        assert words in prompts[1], words
    assert story["review"] == {"items": [], "checked": True, "rewritten": True} and story["warnings"] == []


def test_what_is_still_wrong_after_the_rewrite_is_a_warning():
    miss = _answer(CREAM, hook=CREAM[0][1])
    _, story, prompts, reviews = _reviewed(miss, miss, reviews=[MISS, MISS])
    assert len(prompts) == 2 and len(reviews) == 2  # 한 번만 다시 쓴다
    assert story["warnings"][0] == "장면 2: 제목의 질문에 바로 답하지 않아요 — 진한 까닭만 말하고 값이 비싼 까닭은 말하지 않음"
    assert story["warnings"][1].startswith("장면 5, 6, 7: 순서를 바꿔도") and story["review"]["rewritten"]


def test_the_better_script_is_kept_after_the_rewrite():
    skip = {**PASS, "problems": [{"kind": "skip", "scenes": [10], "why": "늘어짐"}]}
    worse = _answer(CREAM, hook=CREAM[0][1])
    scenes, story, _, _ = _reviewed(_answer(), worse, reviews=[skip, MISS])
    assert scenes[1]["text"] == SOJU[1][1] and not story["review"]["rewritten"]
    assert story["warnings"] == ["장면 10: 넘기고 싶은 장면이에요 — 늘어짐"]


@pytest.mark.parametrize("broken", [AIError("시간 초과"), AIQuotaError("한도"), RuntimeError("x"), "형식이 아닌 답"])
def test_script_comes_out_even_if_the_review_fails(broken):
    scenes, story, prompts, _ = _reviewed(_answer(), reviews=[broken, broken])
    assert len(prompts) == 1 and len(scenes) == 14
    assert story["warnings"] == [writer.reviews.FAILED] and not story["review"]["checked"]


@pytest.mark.parametrize("broken", [AIError("시간 초과"), AIQuotaError("한도"), "형식이 아닌 답"])
def test_script_comes_out_even_if_the_rewrite_fails(broken):
    miss = _answer(CREAM, hook=CREAM[0][1])
    scenes, story, _, _ = _reviewed(miss, broken, broken, reviews=[MISS])
    assert scenes[1]["text"] == CREAM[1][1] and "바로 답하지 않아요" in story["warnings"][0] and not story["review"]["rewritten"]


def test_answer_place_is_counted_from_the_reviewers_scenes():
    """검토가 짚은 답 장면으로 셈한다: part에 "답"이라고 적은 곳보다 뒤에서야 답하면 걸린다."""
    scenes = writer.fit_scenes(_answer(), set(), 16)
    late = writer.reviews.finish({**PASS, "answer_scenes": [5, 6]}, scenes)
    assert [item["kind"] for item in late] == ["timing"] and "늦게 나와요(장면 6까지" in late[0]["text"]
    assert writer.reviews.finish({**PASS, "answer_scenes": [2, 14]}, scenes) == []  # 끝에서 답을 다시 말해도 처음 답한 자리로 본다
    assert writer.reviews.finish(PASS, scenes) == []
    none = writer.reviews.finish({**PASS, "answer_scenes": []}, scenes)
    assert none[0]["kind"] == "answer" and "왜 초록색인가" in none[0]["text"]
    odd = {**PASS, "problems": [3, {"kind": "모름", "why": "x"}, {"kind": "cause", "scenes": ["11", 99, "x"], "why": 5}]}
    assert writer.reviews.finish(odd, scenes) == [{"kind": "cause", "scenes": [11], "text": "장면 11: 사실 목록이 직접 말하지 않은 이유를 단정해요 — 5"}]
    assert writer.reviews.finish({"problems": []}, scenes) is None


def test_editing_a_reviewed_scene_drops_that_note():
    note = {"kind": "skip", "scenes": [2], "text": "장면 2: 넘기고 싶은 장면이에요"}
    story = {"warnings": [note["text"], "답이 끝난 뒤가 전체의 40%예요(25%까지)", "짧은 답이 늦게 나와요(장면 6까지 약 25초. 15초 안쪽으로)"], "review": {"items": [note]}}
    before = [{"text": "하나입니다."}, {"text": "둘이죠."}]
    assert stories.refresh_warnings(story, before, [before[0], {"text": "두 번째죠."}])["warnings"] == []
    assert stories.refresh_warnings(story, before, [{"text": "첫째입니다."}, before[1]])["warnings"] == [note["text"]]


@pytest.mark.parametrize("change, fine", [
    ("초록 소주병 → 초록빛이 빠지며 투명한 병이 됨", True), ("작은 병 -> 큰 병", True), ("닫힌 문 → 열린 문", True),
    ("소주병", False), ("", False), (" → 투명한 병", False), ("컵 전체 → 컵이 천천히 확대됨", False),
    ("카메라가 멀리 있음 → 카메라가 컵에 다가감", False), ("밝은 도로 → 밝은 도로를 위에서 비춤", False), ("병 → 병을 가까이서 봄", False),
    ("도로 → 도로가 갈라짐", True), ("마른 노면 → 젖은 노면", True),
])
def test_change_must_be_a_real_change(change, fine):
    assert (stories.change_problem(stories.clean_change(change)) == "") is fine


def test_change_is_asked_once_and_saved():
    bad = _answer()
    bad["scenes"][2]["visual"]["change"] = "병 → 병이 확대됨"
    del bad["scenes"][4]["visual"]["change"]
    scenes, story, prompts = _write(bad, _answer())
    assert "장면 3의 visual.change가 카메라만" in prompts[1] and "장면 5의 visual.change가" in prompts[1]
    assert scenes[2]["visual"]["change"] == "빈 상자 2 → 상자에 병이 참"
    scenes, story, _ = _write(bad, bad)
    assert scenes[4]["visual"]["change"] == "" and story["warnings"] == []


def test_change_is_in_the_scene_api_and_empty_for_old_scenes(client):
    sf = _review(client)
    assert sf["visuals"][0]["change"] == sf["scenes"][0]["visual"]["change"] != ""
    _edit(sf["id"], lambda row: setattr(row, "scenes", [{**s, "visual": {k: v for k, v in s["visual"].items() if k != "change"}} for s in row.scenes]))
    assert client.get(f"/api/shortforms/{sf['id']}").json()["visuals"][0]["change"] == ""


def test_still_picture_shows_the_moment_of_change():
    from app.ai import shortform_picture as picture
    from app.shortform import providers

    assert picture.MOMENT_RULE in providers.build_image_prompt("x") and picture.MOMENT_RULE not in providers.build_image_prompt("x", before=True)


# ---------- 꼭 넣을 이야기(이슈 #159) ----------

WISH = "요즘 투명·하늘색 병 이야기를 끝에 넣어 줘"


def test_wish_goes_into_research_script_and_review(client, monkeypatch):
    seen = {}
    real_research, real_write = writer.research, writer.write_story
    monkeypatch.setattr(writer, "research", lambda *a: seen.update(research=a) or real_research(*a))
    monkeypatch.setattr(writer, "write_story", lambda *a, **k: seen.update(script=k["options"]) or real_write(*a, **k))
    sf = _review(client)
    assert seen["research"][3] == "" and "wish" not in sf["options"]
    sf = _run(client, _act(client, sf, "research", wish=f"  {WISH} ")["id"])
    assert seen["research"][3] == WISH and seen["script"]["wish"] == WISH and sf["options"]["wish"] == WISH
    seen.clear()
    sf = _run(client, _act(client, sf, "rewrite")["id"])  # 안 보내면 적어 둔 그대로
    assert "research" not in seen and seen["script"]["wish"] == WISH
    sf = _run(client, _act(client, sf, "rewrite", wish="")["id"])
    assert "wish" not in seen["script"] and "wish" not in sf["options"]
    _act(client, sf, "research", 422, wish="가" * (stories.WISH_MAX + 1))


def test_wish_is_in_every_prompt():
    assert WISH in writer.build_research_prompt("소주병", "제목", "why", WISH)
    prompt = writer.build_script_prompt("소주병", "제목", "why", RESEARCH, 14, 16, {"wish": WISH})
    assert WISH in prompt and "[꼭 넣을 이야기]" not in writer.build_script_prompt("소주병", "제목", "why", RESEARCH, 14, 16)
    gone = {**PASS, "problems": [{"kind": "wish", "scenes": [], "why": "찾아 둔 사실에 없음"}]}
    _, story, prompts, reviews = _reviewed(_answer(), _answer(), reviews=[gone, gone], wish=WISH)
    assert WISH in reviews[0] and WISH in prompts[1] and story["warnings"] == ["꼭 넣을 이야기가 빠졌어요 — 찾아 둔 사실에 없음"]


def test_new_topic_forgets_the_wish(client):
    sf = _run(client, _act(client, _review(client), "research", wish=WISH)["id"])
    sf = _act(client, _act(client, sf, "back", to="topic"), "approve-topic", topic="신호등", title="신호등")
    assert "wish" not in sf["options"]


# ---------- 다시 쓴 대본이 밋밋해지지 않게(이슈 #159 두 번째 [메인] 댓글, 실제 Claude 시험에서 나온 문장) ----------

STRONG = "7개월 만에 1억 병 넘게 팔리자 빈 병이 경쟁사로 섞여 들었습니다."
PILE = "한 곳에는 350만 병 넘게 쌓였다는 보도도 나왔죠."
STRONG_ROWS = _swap(_swap(SOJU, 9, STRONG), 10, PILE)
CAUSE = {**PASS, "problems": [{"kind": "cause", "scenes": [10, 11], "why": "목록은 섞였다고만 말함"}]}


@pytest.mark.parametrize("flat", [
    _swap(STRONG_ROWS, 9, "하늘색 병이 돌아와 많이 팔리자 빈 병이 경쟁사로 섞여 들었습니다."),
    _swap(STRONG_ROWS, 10, "한 곳에는 하늘색 병이 잔뜩 쌓였다는 보도도 나왔죠."),
])
def test_first_script_stays_if_the_rewrite_loses_strong_numbers(flat):
    scenes, story, prompts, reviews = _reviewed(_answer(STRONG_ROWS), _answer(flat), reviews=[CAUSE, PASS])
    assert len(prompts) == 2 and [scene["text"] for scene in scenes] == [text for _, text, _ in STRONG_ROWS]
    assert not story["review"]["rewritten"] and story["warnings"][0].startswith("장면 10, 11: 사실 목록이 직접")


ICE = "같은 한 통에 원료가 더 들어가는 것이, 비싼 값에 한몫합니다."
ICE_ROWS = _swap(STRONG_ROWS, 1, ICE)


def test_first_script_stays_if_the_rewrite_blurs_the_answer():
    skip = {**PASS, "problems": [{"kind": "skip", "scenes": [2, 3], "why": "늘어짐"}]}
    blurred = _swap(ICE_ROWS, 1, "원료가 더 들어가는 것이, 비싼 값에 한몫하는 것으로 볼 수 있습니다.")
    scenes, story, prompts, _ = _reviewed(_answer(ICE_ROWS), _answer(blurred), reviews=[skip, PASS])
    assert len(prompts) == 2 and scenes[1]["text"] == ICE and not story["review"]["rewritten"]


def test_first_script_stays_if_the_rewrite_drops_a_part():
    """맺음을 통째로 뺀 대본은 쓰지 않는다(뼈대부터 다시 쓰게 했어도)."""
    scenes, story, _, _ = _reviewed(_answer(STRONG_ROWS), _answer([*STRONG_ROWS[:11], STRONG_ROWS[11]]), reviews=[
        {**PASS, "problems": [{"kind": "side", "scenes": [13, 14], "why": "곁가지"}]}, PASS])
    assert scenes[-1]["part"] == "맺음" and not story["review"]["rewritten"] and not any("빠진 자리" in w for w in story["warnings"])


def test_scenes_without_a_note_are_put_back_word_for_word():
    skip = {**PASS, "problems": [{"kind": "skip", "scenes": [5], "why": "늘어짐"}]}
    better = "그래서 고른 초록색 병이 새 소주와 함께 크게 떴고,"
    rows = _swap(_swap(_swap(STRONG_ROWS, 4, better), 9, "하늘색 병이 많이 팔렸습니다."), 1, "예전에는 병 색이 달랐는데,")
    scenes, story, prompts, reviews = _reviewed(_answer(STRONG_ROWS), _answer(rows), reviews=[skip, PASS])
    assert "고칠 장면은 5번뿐입니다" in prompts[1] and "글자 하나 바꾸지 말고" in prompts[1]
    assert [scene["text"] for scene in scenes] == [text for _, text, _ in _swap(STRONG_ROWS, 4, better)]
    assert story["review"]["rewritten"] and STRONG in reviews[1]
    # 걸린 장면을 합쳐 장면 수가 줄어도 나머지는 그대로다
    fewer = _swap(rows, 9, "하늘색 병이 많이 팔렸습니다.")
    del fewer[4]
    scenes, _, _, _ = _reviewed(_answer(STRONG_ROWS), _answer(fewer), reviews=[skip, PASS])
    assert STRONG in [scene["text"] for scene in scenes]


def test_a_script_that_now_answers_the_title_wins_even_with_fewer_numbers():
    miss = _answer(_swap(CREAM, 9, STRONG), hook=CREAM[0][1])
    scenes, story, _, _ = _reviewed(miss, _answer(_swap(SOJU, 9, "그 병이 날개 돋친 듯 팔리자 빈 병이 경쟁사로 섞여 들었습니다.")), reviews=[MISS, PASS])
    assert scenes[1]["text"] == SOJU[1][1] and story["review"]["rewritten"]


@pytest.mark.parametrize("kind, scene, text, caught", [
    ("number", 10, STRONG, False), ("number", 11, PILE, False), ("number", 10, "공기를 20%만 섞은 아이스크림입니다.", True),
    ("number", 10, "그 높이가 85데시벨까지 올라갔습니다.", True), ("cause", 12, ICE, False), ("cause", 12, "원료가 많아서 비쌉니다.", True),
])
def test_reviewer_is_not_stricter_than_asked(kind, scene, text, caught):
    scenes = writer.fit_scenes(_answer(_swap(STRONG_ROWS, scene - 1, text)), set(), 16)
    found = writer.reviews.finish({**PASS, "problems": [{"kind": kind, "scenes": [scene], "why": "x"}]}, scenes)
    assert bool(found) is caught


def test_review_and_rewrite_do_not_ask_to_delete_numbers():
    review = writer.reviews.build_prompt("소주병", "제목", "", [{"text": STRONG}])
    for words in ("숫자를 빼라고 적지 말고", "듣자마자 크기가 느껴지는", "이미 누그러뜨린 말"):
        assert words in review, words
    note = writer.reviews.rewrite_note(["장면 3: x"], "{}", {3})
    assert "빼거나 \"많이·잔뜩\"으로 바꾸지 않습니다" in note and "네 자리" in note and "누그러뜨립니다" not in note


def test_softened_words_are_counted_without_soft_facts():
    vague = _swap(SOJU, 1, "모두 초록이 된 것은 서로 따라 쓴 탓으로 볼 수 있습니다.")
    scenes, story, prompts = _write(_answer(vague), _answer(vague))
    assert "장면 2에서 답을 흐리게 말해요" in prompts[1] and any("답을 흐리게" in w for w in story["warnings"])
    soft = {"claims": [{**c, "text": "값이 오를 수 있다"} if c["id"] == "c1" else c for c in RESEARCH["claims"]]}
    assert not any("답을 흐리게" in w for w in _write(_answer(vague), _answer(vague), research=soft)[1]["warnings"])  # 사실이 그렇게 말한다
    many = [{"text": "그럴 수 있습니다.", "part": "고비"}] * 3
    assert stories.hedge_problems([{**scene, "part": "이유"} for scene in many]) == stories.hedge_problems(many) == ["장면 1, 2, 3에 누그러뜨린 말이 모두 3번 나와요(2번까지)"]
    assert stories.hedge_problems([{**scene, "part": "비밀"} for scene in many]) == []  # 예전 대본


def test_hook_that_can_be_said_plainly_comes_first():
    soft = "소주병은 투명했을지도 모릅니다."
    _, story, prompts = _write(_answer(_swap(SOJU, 0, soft), hook=soft), _answer())
    assert "hook이 누그러뜨린 말임" in prompts[1] and story["hook"] == HOOKS[0]


# ---------- 나열형 제목 좁히기 ----------

NARROW = "도로 밑에 뭐가 있길래 땅이 꺼질까?"


def test_list_title_is_narrowed_and_reviewed_with_the_new_one():
    ask, _ = _asker(_answer(new_title=NARROW))
    _, story = writer.write_story("소주병", "소주병에는 어떤 종류가 있을까", RESEARCH, 14, 16, target_seconds=55, ask=ask)
    assert story["new_title"] == NARROW and f"[제목] {NARROW}" in ask.reviews[0]


@pytest.mark.parametrize("value, title", [
    ("왜 진할까?", "하겐다즈는 왜 비쌀까"), (NARROW, NARROW), ("", "도로 밑에는 뭐가 있을까"), ("5가지로 보는 도로", "도로 밑에는 뭐가 있을까"),
    ("가" * (stories.TITLE_MAX + 1), "도로 밑에는 뭐가 있을까"),
])
def test_title_that_already_asks_one_thing_is_not_changed(value, title):
    assert stories.new_title(value, title) == ""


def _offer(row):
    row.research = {**row.research, "story": {**row.research["story"], "new_title": NARROW}}


def test_user_takes_or_leaves_the_new_title(client):
    sf = _review(client)
    _act(client, sf, "new-title", 409, accept=True)  # 제안이 없다
    _edit(sf["id"], _offer)
    sf = client.get(f"/api/shortforms/{sf['id']}").json()
    before = sf["title"]
    sf = _act(client, sf, "new-title", accept=False)
    assert sf["title"] == before and sf["research"]["story"]["new_title"] == "" and sf["status"] == models.SF_SCRIPT_REVIEW
    _edit(sf["id"], _offer)
    sf = _act(client, client.get(f"/api/shortforms/{sf['id']}").json(), "new-title", accept=True)
    assert sf["title"] == NARROW and sf["topic"] == "주유기" and sf["scenes"]
    _act(client, sf, "new-title", 409, accept=True)


# ---------- 오래 걸리면 건너뛰기, 예전 경고 ----------

@pytest.mark.parametrize("asked_before_late, rewrites, looks", [(2, 1, 1), (3, 2, 1), (9, 2, 2)])
def test_rewrite_and_second_review_are_skipped_when_late(monkeypatch, asked_before_late, rewrites, looks):
    """시작한 지 12분이 넘었으면: 검토 뒤면 다시 쓰지 않고, 다시 쓴 뒤면 다시 검토하지 않는다."""
    miss = _answer(CREAM, hook=CREAM[0][1])
    answers, seen = [miss, _answer()], {"script": 0, "review": 0}

    def ask(prompt):
        kind = "review" if REVIEWER in prompt else "script"
        seen[kind] += 1
        return json.dumps((MISS if seen["review"] == 1 else PASS) if kind == "review" else answers.pop(0), ensure_ascii=False)

    monkeypatch.setattr(writer, "_clock", lambda: 0 if sum(seen.values()) < asked_before_late else writer.REWRITE_UNTIL + 1)
    scenes, story = writer.write_story("소주병", "소주병은 왜 비쌀까", RESEARCH, 14, 16, target_seconds=55, ask=ask)
    assert (seen["script"], seen["review"]) == (rewrites, looks) and len(scenes) == 14 and story["warnings"] == ([] if looks == 2 else story["warnings"])
    if rewrites == 1:
        assert "바로 답하지 않아요" in story["warnings"][0]


def test_old_limits_in_saved_warnings_are_cleared():
    """묻는 문장 상한이 두 번 → 한 번이 되기 전에 저장된 경고도 글을 고치면 새로 센다."""
    old = ["묻는 문장이 3번 나와요(2번까지)", "\"~거든요\"가 4번 나와요(3번까지)", "장면 2~5의 말끝이 모두 \"~니다\"예요", "장면 2이 버리기로 한 사실(c6)을 써요"]
    before = [{"text": "하나입니다."}, {"text": "둘일까요?"}, {"text": "셋일까요?"}]
    after = stories.refresh_warnings({"warnings": old}, before, [*before[:2], {"text": "셋이죠."}])
    assert after["warnings"] == ["장면 2이 버리기로 한 사실(c6)을 써요"]


# ---------- 첫마디가 제목과 이어지는가, 되돌리기(#152) ----------

def test_detached_first_line_is_written_again_with_the_candidates_in_view():
    bad = {**PASS, "problems": [{"kind": "hook", "scenes": [1], "why": "후보의 다른 것이 제목과 이어짐"}]}
    _, story, prompts, reviews = _reviewed(_answer(), _answer(), reviews=[bad, PASS])
    assert "[첫마디 후보]" in reviews[0] and "- hook:" in reviews[0]
    assert "첫마디가 제목과 동떨어졌" in prompts[1] and "1번뿐" in prompts[1] and "한국의 보통 사람" in prompts[0]
    assert story["review"]["rewritten"]


def test_first_line_the_user_picked_is_not_judged():
    bad = {**PASS, "problems": [{"kind": "hook", "scenes": [1], "why": "x"}]}
    picked = SOJU[0][1]
    _, story, prompts, reviews = _reviewed(_answer(), _answer(), reviews=[bad], **{stories.HOOK_KEY: picked})
    assert len(reviews) == 1 and "- hook:" not in reviews[0] and story["review"]["items"] == []
    assert all("[편집자 검토]" not in prompt for prompt in prompts)


def test_skeleton_stays_when_only_some_scenes_are_rewritten():
    first = {"hook": "처음 첫마디", "hooks": ["처음 첫마디"], "expect": "앞 짐작", "steps": ["앞 일"], "scenes": [{"text": "가"}, {"text": "나"}, {"text": "다"}]}
    second = {"hook": "딴 첫마디", "hooks": [], "expect": "뒤 짐작", "steps": ["뒤 일"], "scenes": [{"text": "라"}, {"text": "마"}, {"text": "바"}]}
    out = reviews.put_back(first, second, {2}, 3)
    assert [s["text"] for s in out["scenes"]] == ["가", "마", "다"] and (out["hook"], out["expect"], out["steps"]) == ("처음 첫마디", "앞 짐작", ["앞 일"])
    assert reviews.put_back(first, second, {1}, 3)["hook"] == "딴 첫마디"


def test_scenes_matched_by_number_that_repeat_or_vanish_are_noticed():
    first = [{"text": "가"}, {"text": "나"}, {"text": "다"}]
    assert not reviews.jumbled(first, [{"text": "가"}, {"text": "새"}, {"text": "다"}], {2})
    assert reviews.jumbled(first, [{"text": "가"}, {"text": "가"}, {"text": "다"}], {2})
    assert reviews.jumbled(first, [{"text": "새"}, {"text": "나"}], {1})
    assert not reviews.jumbled(first, [{"text": "x"}], None)


def test_object_spinning_counts_as_a_change():
    assert stories.change_problem("멈춘 바퀴 → 빠르게 회전함") == ""
    assert stories.change_problem("가게 앞 → 카메라가 천천히 회전함")


def test_numbers_only_the_old_title_had_are_checked_again_with_the_new_title(client):
    sf = _review(client)

    def arrange(row):
        row.title = "1987년 주유기"
        row.scenes = [{**row.scenes[0], "text": "1987년 이야기예요", "claim_ids": []}, *row.scenes[1:]]
        _offer(row)

    _edit(sf["id"], arrange)
    sf = client.get(f"/api/shortforms/{sf['id']}").json()
    assert not any("근거 없는" in b for b in sf["script_blockers"])
    sf = _act(client, sf, "new-title", accept=True)
    assert any("근거 없는" in b for b in sf["script_blockers"])


# ---------- 이야기 줄기 하나(이슈 #291). 12-31에 그대로 통과한 제야의 종 대본과 사용자가 "괜찮다"고 한 대본 ----------

TANGLED = [("시작" if n == 1 else "답" if n == 2 else "맺음" if n == 12 else "이유", text, [f"c{n}"]) for n, text in enumerate((
    "보신각 종은 원래 새해 종이 아니었습니다.",
    "지금은 해마다 자정, 보신각에서 종이 33번 울리는데,",
    "조선 시대 이 종은 도성의 문을 여닫는 신호였습니다.",
    "그런데 밤 시각을 알리는 북소리를 모든 주민이 들을 수 없어서",
    "통행금지와 해제 때 종을 쳤죠. 밤엔 28번, 새벽엔 33번이었습니다.",
    "그런데 새해 종소리는 보신각보다 앞선 1929년, 라디오에서 먼저 나왔습니다.",
    "경성방송국이 내보낸 그 종소리는 남산에 있던 일본 사찰의 종이었죠.",
    "하지만 보신각의 33번은 일본 절이 아니라 조선의 새벽 종, 파루에서 왔습니다.",
    "도성 문을 여닫던 그 종이 해마다 새해를 열기 시작한 건 1953년,",
    "방송으로 먼저 울린 새해 종소리보다 늦은 일이었던 거죠.",
    "그 옛 종은 균열로 칠 수 없게 돼 국립중앙박물관에 보관됐고,",
    "지금 보신각에 걸린 종은 1985년 국민 성금으로 새로 만든 종이죠."), start=1)]
ONE_THREAD = [("시작" if n == 1 else "답" if n == 2 else "맺음" if n == 9 else "이유", text, [f"c{n}"]) for n, text in enumerate((
    "자정에 울리는 보신각 종, 원래는 새해 종이 아니었습니다.",
    "이 종으로 새해를 알리기 시작한 건 1953년이에요.",
    "그전에는 조선 시대에 서울 성문을 여닫는 시간을 알리던 종이었죠.",
    "왜 종이었냐면, 시각을 알리는 북소리는 모두에게 들리지 않았거든요.",
    "그래서 통행금지를 알릴 땐 종을 쳤습니다. 밤에 28번, 새벽에 33번.",
    "28번은 이제 나오지 마라, 33번은 이제 나와도 된다는 뜻이었죠.",
    "그러다 1953년부터, 이 종이 새해가 온 것도 알리게 됩니다.",
    "그래서 지금 자정에 치는 33번도, 그 새벽 종에서 이어진 거예요.",
    "하루를 열던 종이 한 해를 여는 종이 된 거죠. 자정에 33번, 세어 보세요."), start=1)]
BELL = {"claims": [{"id": f"c{n}", "text": f"사실 {n}", "kind": "year"} for n in range(1, 15)]}
ASIDE = [{"kind": "side", "scenes": [6, 7], "why": "라디오 이야기는 뺄 것"}, {"kind": "back", "scenes": [8], "why": "조선 이야기로 되돌아감"},
         {"kind": "order", "scenes": [9, 10], "why": "1929년 다음에 다시 1953년"}, {"kind": "side", "scenes": [11, 12], "why": "종을 새로 만든 이야기는 뺄 것"}]


def _bell(*answers, reviews, **options):
    ask, prompts = _asker(*answers, reviews=reviews)
    scenes, story = writer.write_story("제야의 종", "보신각 종은 언제부터 새해 종이 됐을까", BELL, 14, 16, options=options, target_seconds=55, ask=ask)
    return [scene["text"] for scene in scenes], story, prompts, ask.reviews


def _texts(rows) -> list[str]:
    return [text for _, text, _ in rows]


def _bell_answer(rows, **extra) -> dict:
    hooks = [rows[0][1], *(f"그 종은 새해와 상관없던 종입니다, 후보 {n}." for n in range(4))]
    return _answer(rows, **{"hooks": hooks, "steps": ["성문을 여닫던 종이었다", "통행금지도 알렸다", "1953년부터 새해도 알렸다"], "drop": ["c13: 줄기에 없음"], "title_question": "언제부터?", "lead": "보신각 종", "ending": "하루를 열던 종이 한 해를 연다", "answer": "1953년부터", **extra})


@pytest.mark.parametrize("found", [ASIDE, [ASIDE[0], ASIDE[2]]], ids=["모두 짚음", "일부만 짚음"])
def test_tangled_script_is_rebuilt_even_if_side_numbers_go(found):
    """곁가지를 빼면 1929년·1985년이 사라진다. 그것을 밋밋해졌다고 보고 앞 대본을 고르면 안 된다(12-31에 그랬다)."""
    texts, story, prompts, reviews = _bell(_bell_answer(TANGLED), _bell_answer(ONE_THREAD), reviews=[{**PASS, "problems": found}, PASS])
    assert len(prompts) == 2 and len(reviews) == 2 and texts == _texts(ONE_THREAD)
    assert "steps부터 다시" in prompts[1] and "곁가지예요 — 라디오 이야기는 뺄 것" in prompts[1] and "그 문장과 함께 뺍니다" in prompts[1]
    assert story["review"] == {"items": [], "checked": True, "rewritten": True} and story["warnings"] == []


def test_rebuilt_script_is_not_taken_if_it_is_no_better():
    first = {**PASS, "problems": [ASIDE[0], ASIDE[2]]}
    texts, story, _, _ = _bell(_bell_answer(TANGLED), _bell_answer(ONE_THREAD), reviews=[first, {**PASS, "problems": ASIDE[1:2]}])
    assert texts == _texts(TANGLED) and not story["review"]["rewritten"]  # 여전히 뒤섞였으면 짚지 않은 장면의 1985년은 지킨다
    flat = _swap(ONE_THREAD, 4, "그래서 통행금지를 알릴 땐 종을 많이 쳤습니다.")
    texts, _, _, _ = _bell(_bell_answer(TANGLED), _bell_answer(flat), reviews=[first, PASS])
    assert texts == _texts(TANGLED)  # 줄기가 풀렸어도 숫자를 "많이"로 뭉갠 것은 받지 않는다


def test_side_numbers_are_forgiven_only_where_noted():
    first, second = [{"text": text} for text in _texts(TANGLED)], [{"text": text} for text in _texts(ONE_THREAD)]
    skip, side = [{"kind": "skip", "scenes": [10]}], [{"kind": "side", "scenes": [6, 7]}]
    assert reviews.blander(first, second, skip, {})[0] == ["1929년", "1985년"]
    assert reviews.blander(first, second, side, {})[0] == ["1985년"]
    assert reviews.blander(first, second, side, {}, untangled=True) == ([], [])


def test_script_the_user_liked_has_no_warnings():
    """9장면·약 35초인 줄기 하나짜리 대본: 경고가 없다. 첫 장면이 23자(3.5초 넘음, #147)라는 것만 한 번 되묻고 그대로 받는다."""
    texts, story, prompts, _ = _bell(_bell_answer(ONE_THREAD), _bell_answer(ONE_THREAD), reviews=[PASS])
    assert texts == _texts(ONE_THREAD) and story["warnings"] == []
    asked = prompts[1].split("[다시 요청]")[1].split("위 규칙과")[0].split("아래 [앞의 답]")[0]
    assert "장면 1이 띄어쓰기 빼고 23자라" in asked and ";" not in asked
    _, story, prompts, _ = _bell(_bell_answer(ONE_THREAD), reviews=[PASS], hook=ONE_THREAD[0][1])  # 고른 첫마디면 되묻지도 않는다
    assert len(prompts) == 1 and story["warnings"] == []


def test_each_line_is_read_against_the_one_before():
    """검토가 줄마다 적은 것과 지적이 어긋나면(받은 것이 없다면서 걸지 않음) 줄마다 적은 것으로 건다."""
    scenes = [{"text": text, "part": part, "seconds": 4.0} for part, text, _ in TANGLED]
    lines = [{"n": n, "link": "" if n in (6, 11, 12) else "그 종"} for n in range(1, 13)]
    found = reviews.finish({**PASS, "lines": lines}, scenes)
    assert [(item["kind"], item["scenes"]) for item in found] == [("jump", [6, 11])]  # 맺음은 짧은 마무리라 뺀다
    assert found[0]["text"] == "장면 6, 11: 앞 줄과 이어지지 않아요" and reviews.plan(found, [])[1] is None
    noted = reviews.finish({**PASS, "lines": lines, "problems": ASIDE[:1]}, scenes)
    assert [(item["kind"], item["scenes"]) for item in noted] == [("side", [6, 7]), ("jump", [11])]  # 같은 줄을 두 번 걸지 않는다
    assert reviews.weight(ASIDE) >= 3 * reviews.KINDS["list"][1]
    prompt = reviews.build_prompt("종", "제목", "", scenes, wish="성금 이야기")
    for words in ("바로 앞 줄의 어떤 말이나 일을", "한 줄도 빠짐없이", "- jump:", "- back:", "- side:", "- lead:", "- order:", "- flat:", "- open:", "- ending:", "누구의 설명", "이것을 말하는 줄은 곁가지나 바뀐 주인공으로 걸지 않습니다", "시간 차례에 맞고 앞뒤 말이 이어져도", "억지 이음말", "무슨 뜻인지 알 수 없는데", '"lines"',
                  "그 뒤 어느 줄도 받아 쓰지 않는", "없어도 답을 이해할 수 있다는 것만으로는 곁가지가 아닙니다", "앞 줄을 듣고 생기는", "지금 어떻게 됐는지", "이미 한 말뿐이거나", "제목에 직접 답하지 않아도"):
        assert words in prompt, words
    assert "need" not in prompt


@pytest.mark.parametrize("problems, rebuilt", [
    ([("side", [4])], False), ([("side", [7, 8])], False), ([("jump", [6])], False), ([("side", [6]), ("jump", [7])], False), ([("side", [4]), ("skip", [9])], False),
    ([("side", [7]), ("side", [11])], True), ([("side", [4]), ("jump", [8])], True), ([("side", [4, 8])], True), ([("lead", [7, 8, 9])], False), ([("lead", [7]), ("lead", [11])], True), ([("back", [8])], True), ([("order", [9])], True),
])
def test_one_loose_spot_is_not_a_reason_to_rebuild(problems, rebuilt):
    """뼈대부터 다시는 되돌아감·뒤섞인 차례가 있거나 줄기 문제가 두 군데 이상일 때만. 붙어 있는 줄은 한 군데다."""
    items = [{"kind": kind, "scenes": scenes, "text": kind} for kind, scenes in problems]
    touch = reviews.plan(items, [])[1]
    assert (touch is None) is rebuilt is reviews.knotted(items)
    if not rebuilt:
        assert touch == {n for _, scenes in problems for n in scenes}


# 사용자가 직접 쓴 소주병 대본(12-31). 7·8번이 "없어도 답을 이해한다"고 곁가지로 걸렸다
BY_HAND = [(part, text, ["c1"]) for part, text in (
    ("시작", "소주병은 원래 초록색이 아니었습니다."),
    ("답", "하늘색이나 투명한 병이었죠."),
    ("답", "그런데 1994년, 그린소주가 초록 병에 담겨 나옵니다."),
    ("이유", "병이 초록색이니, 왠지 깨끗하고 덜 독해 보였거든요."),
    ("이유", "이게 크게 팔리자, 경쟁사들도 너도나도 초록 병으로 바꿉니다."),
    ("이유", "나중엔 아예 똑같은 병을 같이 쓰기로 합의하죠."),
    ("이유", "모양이 같으면, 어느 회사 빈 병이든 거둬서 다시 쓸 수 있으니까요."),
    ("맺음", "그러니 지금 드시는 그 초록 병, 전에는 다른 회사 소주가 담겨 있었을지도 모릅니다."))]


def _liked(name, *answers, reviews):
    if name == "종":
        return _bell(*answers, reviews=reviews, hook=ONE_THREAD[0][1])
    scenes, story, prompts, asked = _reviewed(*answers, reviews=reviews)
    return [scene["text"] for scene in scenes], story, prompts, asked


@pytest.mark.parametrize("name, rows, spot", [("종", ONE_THREAD, [4]), ("소주병", BY_HAND, [7]), ("소주병", BY_HAND, [7, 8])])
def test_scripts_the_user_liked_are_not_rebuilt(name, rows, spot):
    answer = _bell_answer if name == "종" else _answer
    needless = {**PASS, "lines": [{**line, "need": line["n"] not in spot} for line in PASS["lines"]]}
    texts, story, prompts, _ = _liked(name, answer(rows), reviews=[needless])
    assert len(prompts) == 1 and texts == _texts(rows) and story["review"]["items"] == [] == story["warnings"]  # need: false만으로는 걸지 않는다
    side = {**PASS, "problems": [{"kind": "side", "scenes": spot, "why": "곁가지"}]}
    fixed = "그 병은 모두 똑같이 생겼죠."
    better = [row if n != spot[0] else (row[0], fixed, row[2]) for n, row in enumerate(rows, start=1)]
    changed = [(part, text if n in spot or n == 1 else text.replace("종", "큰 종").replace("병", "유리병"), ids) for n, (part, text, ids) in enumerate(better, start=1)]
    texts, story, prompts, _ = _liked(name, answer(rows), answer(changed), reviews=[side, PASS])
    assert f"고칠 장면은 {', '.join(map(str, spot))}번뿐입니다" in prompts[1] and "steps부터 다시" not in prompts[1]
    assert texts == _texts(better) and story["review"]["rewritten"]  # 걸리지 않은 줄은 글자까지 그대로다


# 진짜 Claude가 이 PR의 첫 지시로 쓴 것(12-31): 차례는 맞지만 주인공이 보신각 종에서 라디오에 나온 다른 종으로 바뀐다
DRIFTED = [*ONE_THREAD[:6],
           ("이유", "통행금지가 아니라 한 해의 마지막 밤을 알린 종소리는", ["c6"]),
           ("이유", "1929년에 이미 경성에서 라디오를 탔는데", ["c6"]),
           ("이유", "그때 울린 건 남산에 있던 일본 사찰의 종이었죠.", ["c6"]), *ONE_THREAD[6:]]


def test_a_story_about_another_thing_is_taken_out_with_its_numbers():
    noted = {**PASS, "problems": [{"kind": "lead", "scenes": [7, 8, 9], "why": "라디오에 나온 다른 종 이야기라 뺄 것"}]}
    texts, story, prompts, _ = _bell(_bell_answer(DRIFTED), _bell_answer(DRIFTED), _bell_answer(ONE_THREAD), reviews=[noted, PASS], hook=ONE_THREAD[0][1])
    assert "장면 7~9이 한 문장이에요" in prompts[1] and "이야기의 주인공이 바뀌었어요" in prompts[2]  # 코드가 먼저 되묻고, 그래도 남으면 검토가 짚는다
    assert texts == _texts(ONE_THREAD) and story["warnings"] == []
    assert reviews.blander([{"text": text} for text in _texts(DRIFTED)], [{"text": text} for text in _texts(ONE_THREAD)], [{"kind": "lead", "scenes": [7, 8, 9]}], {}) == ([], [])


def test_one_sentence_is_not_stretched_over_three_scenes():
    def scenes(rows):
        return [{"text": text, "part": part, "seconds": 4.0} for part, text, _ in rows]
    assert stories.carry_problems(scenes(DRIFTED)) == ["장면 7~9이 한 문장이에요(새 사실은 한 장면 안에서 끝내기)"]
    for rows in (ONE_THREAD, BY_HAND, TANGLED):
        assert stories.carry_problems(scenes(rows)) == []
    pasted = [{"text": text, "seconds": 4.0} for _, text, _ in DRIFTED]
    assert stories.carry_problems(pasted) == []  # 붙여 넣은 대본(자리 없음)은 전처럼 보지 않는다


def test_a_count_nobody_can_read_may_be_asked_about():
    """횟수는 크기가 느껴져도 무슨 뜻인지 모를 수 있다. 연도·개수를 짚은 것은 전처럼 버린다."""
    scenes = [{"text": text, "part": "이유", "seconds": 4.0} for text in ("새벽에는 종을 33번 쳤습니다.", "1억 병 넘게 팔렸습니다.", "1953년에 시작했죠.", "맺습니다.")]
    given = {**PASS, "problems": [{"kind": "number", "scenes": [n], "why": "무슨 뜻인지"} for n in (1, 2, 3)]}
    assert [item["scenes"] for item in reviews.finish(given, scenes)] == [[1]]


def test_a_single_side_line_may_be_dropped_with_its_number():
    extra = [*ONE_THREAD[:6], ("이유", "지금 걸린 종은 1985년 국민 성금으로 새로 만들었습니다.", ["c10"]), *ONE_THREAD[6:]]
    side = {**PASS, "problems": [{"kind": "side", "scenes": [7], "why": "뺄 것"}]}
    texts, story, prompts, _ = _bell(_bell_answer(extra), _bell_answer(ONE_THREAD), reviews=[side, PASS], hook=ONE_THREAD[0][1])
    assert "줄기에서 벗어났다고 걸린 장면은 빼도 되고" in prompts[1] and texts == _texts(ONE_THREAD) and story["review"]["rewritten"]


def test_tail_that_only_repeats_the_answer_is_a_light_note():
    scenes = [{"text": text, "part": part, "seconds": 4.0} for part, text, _ in ONE_THREAD]
    found = reviews.finish({**PASS, "problems": [{"kind": "flat", "scenes": [], "why": "1953년만 되풀이"}]}, scenes)
    assert found[0]["scenes"] == [8, 9] and reviews.plan(found, [])[1] == {8, 9} and reviews.weight(found) == 1
    assert "아직 말하지 않은 것 하나를" in found[0]["text"]


def test_reviewer_is_asked_once_for_skipped_lines():
    half = {**PASS, "lines": PASS["lines"][:5]}
    _, story, _, reviews = _bell(_bell_answer(ONE_THREAD), reviews=[half, PASS], hook=ONE_THREAD[0][1])
    assert len(reviews) == 2 and "lines에 7, 8, 9번 줄이 빠졌음" in reviews[1] and story["review"]["checked"]
    skip = {**half, "problems": [{"kind": "skip", "scenes": [4], "why": "늘어짐"}]}
    for second in (skip, "형식이 아닌 답", AIError("시간 초과")):  # 또 빠뜨리거나 답이 깨져도 읽은 것은 쓴다
        _, story, _, _ = _bell(_bell_answer(ONE_THREAD), AIError("시간 초과"), reviews=[skip, second], hook=ONE_THREAD[0][1])
        assert [item["kind"] for item in story["review"]["items"]] == ["skip"]


def test_words_the_user_fixed_need_not_connect():
    rows = [("시작", "오늘의 왜!", []), *ONE_THREAD[:-1], ("맺음", "하루를 열던 종이 한 해를 여는 종이 된 거죠.", ["c9"]), ("맺음", "내일 또 만나요.", [])]
    lines = [{"n": n, "link": "" if n in (2, 11) else "그 종"} for n in range(2, 12)]
    verdict = {**PASS, "answer_scenes": [3], "lines": lines, "problems": [{"kind": "jump", "scenes": [11], "why": "인사말"}]}
    _, story, prompts, _ = _bell(_bell_answer(rows, hook="오늘의 왜!", hooks=[]), reviews=[verdict], opening="오늘의 왜!", closing="내일 또 만나요.")
    assert len(prompts) == 1 and story["review"]["items"] == []


def test_short_scripts_have_no_size_warnings_wherever_they_came_from():
    """새 대본·예전 대본·직접 써 붙인 대본 모두(#291·#295). 붙여 넣기는 받는 줄 수(6~16)와 같다. 너무 긴 것은 그대로 알린다."""
    from app.shortform import paste_fill

    def rows(parts, seconds=4.0):
        return [{"text": f"{n}번입니다" if n % 2 else f"{n}번이죠", "seconds": seconds, **({"part": part} if part else {})} for n, part in enumerate(parts, start=1)]
    new, old = rows([part for part, _, _ in ONE_THREAD]), rows(["시작", "의문", *["고비"] * 5, "답", "지금", "맺음"])
    long = [{**scene, "seconds": 8.0} for scene in new]
    assert stories.refresh_warnings({"warnings": ["길이가 약 72초예요(55초까지)"]}, long, new)["warnings"] == []
    assert stories.refresh_warnings({"warnings": []}, new, new)["warnings"] == [] == stories.flow_problems(old)
    assert stories.refresh_warnings({"warnings": ["장면이 10개예요(12~14개)"]}, old, old)["warnings"] == []  # 예전 경고도 고치면 사라진다
    for count in (6, 7, 9, 13, 16):
        pasted = rows([""] * count, 3.0)
        assert paste_fill._plain_story({}, pasted)["warnings"] == [] == stories.refresh_warnings({"warnings": ["장면이 9개예요(12~14개)"]}, pasted, pasted)["warnings"], count
    assert paste_fill._plain_story({}, rows([""] * 16))["warnings"] == ["길이가 약 64초예요(55초까지)"]


def test_first_lines_are_not_all_denials():
    """새 방식 16편 가운데 13편의 첫 줄이 "~가 아닙니다"였다(12-31)."""
    for text in ("그건 소금이 아닙니다.", "활주로는 매끈하면 안 됩니다.", "소주와 상관없습니다.", "끝까지 차지 않아요.", "아무도 못 봅니다."):
        assert stories.is_denial(text), text
    for text in ("문어는 심장이 세 개입니다.", "역에서 길을 안내합니다.", "벽에 못을 박습니다.", "아무도 없는 섬에 우체통이 있습니다."):
        assert not stories.is_denial(text), text
    many = _answer(hooks=[HOOKS[0], HOOKS[1], "소주병은 안 바뀝니다.", *HOOKS[3:]])
    _, story, prompts = _write(many, _answer())
    assert "부정으로 끝나는 첫마디 후보가 3개임(2개까지" in prompts[1] and story["warnings"] == []
    _, _, prompts = _write(many, hook=HOOKS[0])  # 사용자가 고른 첫마디면 묻지 않는다
    assert len(prompts) == 1
    assert [stories.is_denial(sample.scenes[0][1]) for sample in stories.EXAMPLES] == [False, True]  # 본보기의 첫 줄도 서로 다른 꼴


def test_hook_candidates_come_in_different_forms(capsys):
    same_form = [{"form": "뒤집기", "text": hook} for hook in HOOKS]
    first = {**_answer(), "hooks": same_form}
    _, story, prompts = _write(first, _answer())
    assert "첫마디 후보의 꼴(form)이 1가지임(물음·숫자·장면·어긋남·뒤집기 가운데 4가지 이상" in prompts[1]
    assert story["hooks"] == HOOKS and [stories.form_of(story, hook) for hook in story["hooks"]] == list(stories.HOOK_FORMS)
    shown = try_script.report([{**scene, "n": n} for n, scene in enumerate(_write(_answer())[0], start=1)], story, [])
    assert f"* [물음] {HOOKS[0]}" in shown and "[고른 꼴] 물음" in shown and f"  [숫자] {HOOKS[1]}" in shown
    again = stories.keep_hooks({**story, "hooks": [], "hook": HOOKS[2], "forms": {}}, story)  # 다른 후보를 골라 다시 써도 꼴이 남는다
    assert stories.form_of(again, again["hook"]) == "장면"
    assert stories.form_of({"hooks": ["가"]}, "가") == ""  # 예전 편


def test_first_line_may_be_a_question():
    """강아지 편처럼 물음으로 열어도 된다. 제목을 그대로 되묻거나, 둘째 줄이 "바로 ~"로 받는 것만 짚는다."""
    asks = "초록 병은 누가 먼저 골랐을까요?"
    scenes, story, prompts = _write(_answer(_swap(SOJU, 0, asks), hook=asks))
    assert len(prompts) == 1 and scenes[0]["text"] == asks and story["warnings"] == []
    blunt = _swap(_swap(SOJU, 0, asks), 1, "바로 새로 나온 한 소주 회사입니다.")
    _, story, prompts = _write(_answer(blunt, hook=asks), _answer(blunt, hook=asks))
    assert "장면 2에서 첫 물음에 \"바로 ~\"로 답해요" in prompts[1] and any("첫 물음에" in w for w in story["warnings"])
    fixed = stories.refresh_warnings(story, scenes_of(blunt), scenes_of(_swap(SOJU, 0, asks)))
    assert not any("첫 물음에" in w for w in fixed["warnings"])
    assert stories.style_problems([{"text": asks}, {"text": "한 회사였습니다."}]) == []
    for title in ("소주병은 왜 다 초록색일까", "소주병은 왜 다 초록색일까요?", "소주병은 왜 다 초록색인가"):
        assert stories.echoes("소주병은 왜 다 초록색일까요?", title), title
    assert not stories.echoes(asks, "소주병은 왜 다 초록색일까") and not stories.echoes("소주병은 왜 다 초록색입니다.", "소주병은 왜 다 초록색일까")


def scenes_of(rows) -> list[dict]:
    return [{"text": text, "part": part, "seconds": 3.0, "claim_ids": ids} for part, text, ids in rows]


def test_weak_ending_is_fixed_alone():
    """줄기 밖의 남은 사실로 끝난 대본(12-31 시험): 맺음만 고치고, 그 사실에 딸린 숫자가 빠져도 새것을 받는다."""
    weak = [*ONE_THREAD[:8], ("맺음", "지금 걸린 종은 1985년에 새로 만든 종이에요.", ["c10"])]
    noted = {**PASS, "problems": [{"kind": "ending", "scenes": [], "why": "남은 사실로 끝남"}]}
    texts, story, prompts, _ = _bell(_bell_answer(weak), _bell_answer(ONE_THREAD), reviews=[noted, PASS], hook=ONE_THREAD[0][1])
    assert "고칠 장면은 9번뿐입니다" in prompts[1] and "장면 9: 맺음이 약해요" in prompts[1] and "ending도 다시 정합니다" in prompts[1]
    assert texts == _texts(ONE_THREAD) and story["warnings"] == []
    scenes = [{"text": text} for text in _texts(ONE_THREAD)]
    assert reviews.finish(noted, scenes, given=frozenset({9})) == []  # 사용자가 정한 맺는 말


def _noted(*problems) -> dict:
    return {**PASS, "problems": [{"kind": kind, "scenes": scenes, "why": why} for kind, scenes, why in problems]}


def test_what_the_second_review_still_finds_is_fixed_once_more():
    """12-31 종 1: 다시 쓴 대본에 "3번을 빼라"까지 짚고도 그대로 끝났다. 뼈대는 두고 그 장면만 한 번 더 고치거나 뺀다."""
    aside = ("이유", "지금 걸린 종은 1985년 국민 성금으로 새로 만들었습니다.", ["c10"])
    half = [*ONE_THREAD[:6], aside, *ONE_THREAD[6:]]
    left = _noted(("side", [7], "7번을 뺄 것"), ("order", [7], "1985년이 1953년 앞에 옴"))
    texts, story, prompts, seen = _bell(_bell_answer(TANGLED), _bell_answer(half), _bell_answer(ONE_THREAD), reviews=[_noted(*[(a["kind"], a["scenes"], a["why"]) for a in ASIDE]), left, PASS])
    assert len(prompts) == 3 and len(seen) == 3 and texts == _texts(ONE_THREAD)
    assert "steps부터 다시" in prompts[1] and "steps부터 다시" not in prompts[2] and "고칠 장면은 7번뿐입니다" in prompts[2] and "7번을 뺄 것" in prompts[2]
    assert story["review"] == {"items": [], "checked": True, "rewritten": True} and story["warnings"] == []


@pytest.mark.parametrize("last, final", [
    (_noted(("side", [7], "가"), ("order", [7], "나"), ("list", [3, 4], "다")), "나빠짐"), ("형식이 아닌 답", "검토 못 함"), (AIError("한도"), "부르지 못함")])
def test_the_third_script_is_taken_only_if_it_got_better(last, final):
    half = [*ONE_THREAD[:6], ("이유", "지금 걸린 종은 1985년에 새로 만들었습니다.", ["c10"]), *ONE_THREAD[6:]]
    left = _noted(("side", [7], "가"), ("order", [7], "나"))
    first = _noted(*[(a["kind"], a["scenes"], a["why"]) for a in ASIDE])
    texts, story, prompts, _ = _bell(_bell_answer(TANGLED), _bell_answer(half), _bell_answer(ONE_THREAD), reviews=[first, left, last, last])
    assert len(prompts) == 3 and texts == _texts(half), final
    assert [item["kind"] for item in story["review"]["items"]] == ["side", "order"] and len(story["warnings"]) == 2


def test_no_more_than_one_extra_round_and_none_for_light_notes():
    still = _noted(("ending", [9], "되풀이"))
    texts, story, prompts, seen = _bell(*[_bell_answer(ONE_THREAD)] * 3, reviews=[still, still, still], hook=ONE_THREAD[0][1])
    assert (len(prompts), len(seen)) == (3, 3) and "맺음이 약해요" in story["warnings"][0]
    light = _noted(("skip", [5], "늘어짐"))
    _, story, prompts, seen = _bell(*[_bell_answer(ONE_THREAD)] * 2, reviews=[light, light], hook=ONE_THREAD[0][1])
    assert (len(prompts), len(seen)) == (2, 2)
    _, _, prompts, seen = _bell(_bell_answer(ONE_THREAD), reviews=[PASS], hook=ONE_THREAD[0][1])  # 통과한 대본은 전과 똑같이 바로 끝난다
    assert (len(prompts), len(seen)) == (1, 1)


def test_ending_that_repeats_the_answer_may_grow_by_a_scene():
    """12-31 소주병 둘: 끝 두 줄이 답을 되풀이했다. 되풀이를 빼고 "그래서 지금은"을 한 줄 더할 수 있다."""
    repeat = [*BY_HAND[:5], ("맺음", "그렇게 소주병은 모두 초록 병이 된 거죠.", ["c1"])]
    texts, story, prompts, _ = _liked("소주병", _answer(repeat), _answer(BY_HAND), reviews=[_noted(("ending", [5, 6], "c5로 끝낼 것")), PASS])
    assert "고칠 장면은 5, 6번뿐입니다" in prompts[1] and texts == _texts(BY_HAND) and story["warnings"] == []


def test_soft_words_are_allowed_only_in_the_ending():
    def rows(*texts):
        return [{"text": text, "part": part} for text, part in zip(texts, ("시작", "답", "이유", "맺음"))]
    first = rows("가입니다.", "나였죠.", "다입니다.", "라였죠.")
    assert reviews.blander(first, rows("가입니다.", "나였죠.", "다입니다.", "라였을지도 모릅니다."), [], {}) == ([], [])
    assert reviews.blander(first, rows("가입니다.", "나였죠.", "다였을지도 모릅니다.", "라였죠."), [], {})[0] == ["누그러뜨린 말이 늘어남"]


def test_question_the_script_raised_is_answered_by_one_more_scene():
    short = [*ONE_THREAD[:3], *ONE_THREAD[4:]]
    noted = {**PASS, "problems": [{"kind": "open", "scenes": [3], "why": "왜 종이었는지 c4로 풀 것"}]}
    texts, story, prompts, _ = _bell(_bell_answer(short), _bell_answer(ONE_THREAD), reviews=[noted, PASS], hook=ONE_THREAD[0][1])
    assert "스스로 낸 물음을 풀지 않고 끝나요" in prompts[1] and "새로 말할 장면 하나를 더해도" in prompts[1]
    assert texts == _texts(ONE_THREAD) and story["review"]["rewritten"]


def test_try_script_can_only_review_a_saved_script(tmp_path, capsys):
    script = tmp_path / "script.txt"
    script.write_text("\n".join(f"{n} {text}" for n, text in enumerate(_texts(TANGLED), start=1)), encoding="utf-8")
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"topic": "제야의 종", "research": BELL, "scenes": [{"text": text, "claim_ids": ids} for _, text, ids in TANGLED]}, ensure_ascii=False), encoding="utf-8")
    assert [scene["text"] for scene in try_script.read_scenes(script.read_text(encoding="utf-8"))] == _texts(TANGLED)
    assert try_script.read_scenes("1985년에 만든 종이죠.\n28번 칩니다.")[0]["text"] == "1985년에 만든 종이죠."
    lines = [{"n": n, "link": "" if n in (6, 8) else "그 종"} for n in range(2, 13)]
    for args in (["--review", str(script)], ["--review"]):
        ask, prompts = _asker(reviews=[{**PASS, "lines": lines}])
        assert try_script.main([str(facts), *args], ask=ask) == 0 and prompts == [] and len(ask.reviews) == 1
        out = capsys.readouterr().out
        assert "← 없음" in out and "← 그 종" in out and "장면 6, 8: 앞 줄과 이어지지 않아요" in out and "뼈대부터 다시 쓸 대본" in out
    ask, _ = _asker(reviews=[AIError("시간 초과")])
    assert try_script.main([str(facts), "--review"], ask=ask) == 1
    facts.write_text(json.dumps(BELL), encoding="utf-8")
    assert try_script.main([str(facts), "--topic", "종", "--review"], ask=ask) == 2
