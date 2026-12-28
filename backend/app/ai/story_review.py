"""대본을 쓴 뒤 따로 묻는 짧은 검토(이슈 #159): 제목이 던진 질문에 정말 답했는지, 이야기가 이어지는지.

코드로는 못 보는 것(제목에 답하는가·바꿔 놓아도 되는 나열·풀이한 인과·처지는 장면)을 Claude가 새 눈으로 보고, 자리와 몫(60%·25%)은 검토가
짚은 답 장면으로 코드가 셈한다. 부르고 다시 쓰게 하는 순서는 app/ai/shortform.write_story에 있다. 이 파일은 지시문과 답 읽기만 한다
(shortform.py를 불러오지 않는다).

지적 하나: {kind, scenes(장면 번호), text(화면에 그대로 보이는 한 줄)}. research["story"]["review"]에 {items, rewritten, checked}로 저장한다.
"""

from app.ai import story as stories
from app.clips.scenes import plain_text

# 종류: (화면에 보이는 말, 무게). 무게는 다시 쓴 대본이 나아졌는지 견줄 때만 쓴다
KINDS = {
    "answer": ("제목의 질문에 바로 답하지 않아요", 5),
    "timing": ("", 3),  # 말은 stories.timing_problems가 만든다
    "list": ("순서를 바꿔도 말이 되는 나열이에요", 3),
    "cause": ("사실 목록이 직접 말하지 않은 까닭을 단정해요", 3),
    "wish": ("꼭 넣을 이야기가 빠졌어요", 3),
    "tail": ("답 뒤의 이야기가 답과 이어지지 않아요", 2),
    "number": ("견줄 것이 없는 숫자예요", 1),
    "skip": ("넘기고 싶은 장면이에요", 1),
}
WHY_MAX = 160
ITEMS_MAX = 8
FAILED = "제목에 답했는지 따로 검토하지 못했어요. 한번 읽어 보고 승인해 주세요"


def build_prompt(topic: str, title: str, facts: str, scenes: list[dict], wish: str = "") -> str:
    """대본을 쓴 쪽이 적은 질문·답(title_question·answer)은 보이지 않는다: 그럴듯한 풀이에 끌려가지 않고 들리는 말만으로 보게."""
    lines = "\n".join(f"{n}. {plain_text(str(scene.get('text') or ''))} (사실: {', '.join(scene.get('claim_ids') or []) or '없음'})"
                      for n, scene in enumerate(scenes, start=1))
    wished = f"\n[꼭 넣을 이야기] 사용자가 넣어 달라고 한 것: \"{wish}\"\n" if wish else ""
    wish_rule = "\n- wish: [꼭 넣을 이야기]가 대본에 없음. 사실 목록에도 없으면 why에 \"찾아 둔 사실에 없음\"이라고 적습니다." if wish else ""
    return f"""당신은 이 대본을 처음 보는 까다로운 편집자입니다. 다른 작가가 쓴 세로 해설 영상 대본을 읽고, 아래에 걸리는 곳만 짚어 주세요. 대본은 고치지 않습니다.

[주제] {topic}
[제목] {title}
{wished}
[사실 목록]
{facts}

[대본] (번호. 글)
{lines}

[보는 순서]
1. 제목만 읽고, 보는 사람이 알고 싶어 하는 질문 하나를 title_question에 적습니다("왜 비쌀까"면 값이 비싼 까닭).
2. 대본에서 그 질문에 답하는 장면 번호를 answer_scenes에 적습니다. 비슷한 다른 질문의 답("왜 비쌀까"에 "그래서 진하다")은 답이 아닙니다.
   답하는 장면이 없으면 빈 목록입니다. 답이 여러 장면이면 답이 다 끝나는 장면까지 적습니다.
3. answers_title: 그 장면들이 질문에 곧바로 답하면 true, 옆길로 새거나 돌려 말하거나 답이 없으면 false.
4. problems: 걸리는 것만 {{kind, scenes(장면 번호), why(무엇이 문제이고 어떻게 고치면 되는지 한 문장)}}로 적습니다. 없으면 빈 목록입니다.
- answer: answers_title이 false인 까닭.
- list: 앞 일이 풀린 까닭으로 다음 일이 생기는 것이 아니라, 장면 순서를 바꿔 놓아도 말이 되는 나열(종류·층·이름을 차례로 소개).
- cause: "그래서·때문에·~니"로 이은 까닭이나 결과를 사실 목록이 직접 말하지 않음(두 사실을 이어 만든 풀이). 누그러뜨려 말한 것은 걸지 않습니다.
- tail: 답이 끝난 뒤의 장면이 답이나 주제와 상관없는 생활 정보·훈계·요약.
- number: 크기·양·값·비율인데 견줄 것(보통은 얼마)이 없어 큰지 작은지 알 수 없는 숫자. 연도와 날짜는 걸지 않습니다.
- skip: 앞 말을 되풀이하거나 늘어져 넘기고 싶은 장면. 정말 넘길 것 같은 것만, 많아야 두 개.{wish_rule}
취향 차이는 적지 않습니다. 첫 장면이 답을 말하지 않는 것, 마지막 장면이 짧은 것은 일부러 그런 것입니다.

[답 형식] JSON 하나만:
{{"title_question": "...", "answer_scenes": [11, 12], "answers_title": true, "problems": [{{"kind": "skip", "scenes": [10], "why": "..."}}]}}
"""


def _numbers(raw, count: int) -> list[int]:
    out = []
    for item in raw if isinstance(raw, list) else [raw]:
        try:
            n = int(item)
        except (TypeError, ValueError):
            continue
        if 1 <= n <= count and n not in out:
            out.append(n)
    return sorted(out)


def _item(kind: str, scenes: list[int], why: str) -> dict:
    head = f"장면 {', '.join(map(str, scenes))}: " if scenes else ""
    return {"kind": kind, "scenes": scenes, "text": f"{head}{KINDS[kind][0]}{f' — {why}' if why else ''}"}


def finish(data: dict, scenes: list[dict]) -> list[dict] | None:
    """검토 답 → 지적 목록(없으면 빈 목록). 쓸 수 없는 모양이면 None."""
    if not isinstance(data.get("answers_title"), bool) or not isinstance(data.get("problems"), list):
        return None
    answers = _numbers(data.get("answer_scenes") or [], len(scenes))
    found = []
    for raw in data["problems"]:
        kind = str(raw.get("kind") or "") if isinstance(raw, dict) else ""
        if kind in KINDS and kind not in ("answer", "timing"):
            found.append(_item(kind, _numbers(raw.get("scenes") or [], len(scenes)), stories.line(raw.get("why"), WHY_MAX)))
    if data["answers_title"] is False or not answers:
        why = next((stories.line(raw.get("why"), WHY_MAX) for raw in data["problems"]
                    if isinstance(raw, dict) and raw.get("kind") == "answer"), "")
        asked = stories.line(data.get("title_question"), WHY_MAX)
        found.insert(0, _item("answer", answers, why or (f"제목이 묻는 것: {asked}" if asked else "")))
    elif answers != stories.answer_scenes(scenes):  # 같으면 코드 검사(stories.flow_problems)가 이미 본다
        found += [{"kind": "timing", "scenes": answers, "text": text} for text in stories.timing_problems(scenes, answers)]
    return found[:ITEMS_MAX]


def weight(items: list[dict] | None) -> int:
    return sum(KINDS[item["kind"]][1] for item in items or [])


def rewrite_note(notes: list[str], answer: str) -> str:
    """다시 쓰게 할 때 대본 지시문 뒤에 붙이는 말. answer는 앞의 대본(JSON)."""
    listed = "\n".join(f"- {note}" for note in notes)
    return f"""

[편집자 검토] 앞의 대본을 다른 사람이 읽고 짚은 것입니다.
{listed}

지적한 까닭이 사라지게 고칩니다. 제목에 답하지 않았거나 나열이면 문장만 손보지 말고 title_question·answer·turns부터 다시 짭니다. 사실 목록에 근거가
없는 까닭은 근거 있는 사실로 바꾸거나 단정하지 않게 누그러뜨립니다. 걸리지 않은 장면은 되도록 그대로 두고, 위 규칙은 모두 그대로 지킵니다.
[답 형식]의 JSON 하나만 처음부터 끝까지 다시 답해 주세요.

[앞의 대본]
{answer}"""
