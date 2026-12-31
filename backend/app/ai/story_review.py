"""대본을 쓴 뒤 따로 묻는 짧은 검토(이슈 #159): 제목이 던진 질문에 정말 답했는지, 이야기 줄기 하나로 이어지는지(#291).

코드로는 못 보는 것(제목에 답하는가·앞 줄과 이어지는가·곁가지·바뀐 주인공·뒤섞인 차례·풀이한 인과·처지는 장면)을 Claude가 새 눈으로 본다. 줄마다 앞 줄과
무엇으로 이어지는지(link)를 적어 내게 하고, 비워 둔 줄은 지적으로 적지 않았어도 코드가 건다. 줄기 문제가 한 군데뿐이면 그 줄만 고치거나 빼고,
되돌아가거나 차례가 뒤섞였거나 두 군데 이상이면 뼈대부터 다시 쓴다(knotted). 다시 쓴 뒤에도 남은 것은 그 장면만 한 번 더 고친다(plan_spots).
짧은 답의 자리는 검토가 짚은 답 장면으로 코드가 셈한다. 부르고 다시 쓰게 하는 순서는 app/ai/shortform.write_story에 있다. 이 파일은 지시문과
답 읽기만 한다(shortform.py를 불러오지 않는다).

다시 쓴 대본이 밋밋해지지 않게(#159 두 번째: 실제로 "7개월 만에 1억 병" → "많이", 답 "한몫합니다" → "한몫하는 것으로 볼 수 있습니다"가 됐다)
걸리지 않은 장면은 글자까지 되돌리고(put_back), 센 숫자·이름이 사라졌거나 말이 흐려졌으면(blander) 첫 대본을 쓴다. 다만 곁가지를 빼며 같이 빠진
숫자·이름은 밋밋해진 것이 아니다(#291: 제야의 종 편).

지적 하나: {kind, scenes(장면 번호), text(화면에 그대로 보이는 한 줄)}. research["story"]["review"]에 {items, rewritten, checked}로 저장한다.
"""

import re
from difflib import SequenceMatcher

from app.ai import story as stories
from app.clips.scenes import plain_text

# 종류: (화면에 보이는 말, 무게). 무게는 다시 쓴 대본이 나아졌는지 견줄 때만 쓴다
KINDS = {
    "answer": ("제목의 질문에 바로 답하지 않아요", 5),
    "hook": ("첫마디가 제목과 동떨어졌거나 아무도 안 하는 짐작을 깨요", 4),
    "timing": ("", 3),  # 말은 stories.timing_problems가 만든다
    "jump": ("앞 줄과 이어지지 않아요", 4),
    "back": ("이미 한 이야기로 되돌아가요", 4),
    "side": ("이야기 줄기에서 벗어난 곁가지예요", 4),
    "lead": ("이야기의 주인공이 바뀌었어요", 4),
    "order": ("일어난 차례가 뒤섞였어요", 4),
    "list": ("순서를 바꿔도 말이 되는 나열이에요", 3),
    "cause": ("사실 목록이 직접 말하지 않은 이유를 단정해요", 3),
    "wish": ("꼭 넣을 이야기가 빠졌어요", 3),
    "open": ("스스로 낸 물음을 풀지 않고 끝나요", 3),
    "ending": ("맺음이 약해요. 앞에서 아직 말하지 않은 것(답에 이어진 일)이나, 첫 줄로 돌아가 처음과 지금을 맞대는 말로 끝내 주세요", 2),
    "number": ("많은지 적은지 알 수 없는 숫자예요. 견줄 사실을 붙이거나 뜻을 풀어 주세요", 1),
    "skip": ("넘기고 싶은 장면이에요", 1),
    "flat": ("답 뒤가 같은 말의 되풀이뿐이에요. 아직 말하지 않은 것 하나를 넣어 주세요", 1),
}
THREAD = ("jump", "back", "side", "lead", "order")  # 이야기 줄기가 하나가 아닌 것(#291)
RESHAPE = ("answer", "timing", "list", "back", "order")  # 장면 몇 개만 고쳐서는 안 풀리는 것: 뼈대부터 다시 짠다. jump·side·lead는 두 군데부터(knotted)
WHY_MAX = 160
ITEMS_MAX = 8
FAILED = "제목에 답했는지 따로 검토하지 못했어요. 한번 읽어 보고 승인해 주세요"


def build_prompt(topic: str, title: str, facts: str, scenes: list[dict], wish: str = "", hooks: list[str] | None = None) -> str:
    """대본을 쓴 쪽이 적은 질문·답(title_question·answer)은 보이지 않는다: 그럴듯한 풀이에 끌려가지 않고 들리는 말만으로 보게."""
    lines = "\n".join(f"{n}. {plain_text(str(scene.get('text') or ''))} (사실: {', '.join(scene.get('claim_ids') or []) or '없음'})"
                      for n, scene in enumerate(scenes, start=1))
    wished = f"\n[꼭 넣을 이야기] 사용자가 넣어 달라고 한 것: \"{wish}\". 이것을 말하는 줄은 곁가지나 바뀐 주인공으로 걸지 않습니다.\n" if wish else ""
    wish_rule = "\n- wish: [꼭 넣을 이야기]가 대본에 없음. 사실 목록에도 없으면 why에 \"찾아 둔 사실에 없음\"이라고 적습니다." if wish else ""
    # hooks가 None이면 첫마디를 사용자가 정했다: 첫마디는 걸지 않는다
    candidates = "" if not hooks else f"\n[첫마디 후보] {' / '.join(hooks)}\n"
    hook_rule = "" if hooks is None else (
        "\n- hook: 첫 장면이 제목의 질문과 바로 이어지지 않거나, 제목을 그대로 되묻거나, 한국의 보통 사람이 하지도 않는 짐작을 깸(외국어·외국 상식 뒤집기). "
        "scenes는 [1], why에는 [첫마디 후보] 가운데 더 나은 것을 골라 적습니다(없으면 어떻게 바꿀지).")
    return f"""당신은 이 대본을 처음 보는 까다로운 편집자입니다. 다른 작가가 쓴 세로 해설 영상 대본을 읽고, 아래에 걸리는 곳만 짚어 주세요. 대본은 고치지 않습니다.

[주제] {topic}
[제목] {title}
{wished}{candidates}
[사실 목록]
{facts}

[대본] (번호. 글)
{lines}

[보는 순서]
1. 제목만 읽고, 보는 사람이 알고 싶어 하는 질문 하나를 title_question에 적습니다("왜 비쌀까"면 값이 비싼 이유).
2. 대본에서 그 질문에 처음으로 곧바로 답하는 장면 번호를 answer_scenes에 적습니다(한두 개). 비슷한 다른 질문의 답("왜 비쌀까"에 "그래서 진하다")은 답이
   아닙니다. 답하는 장면이 없으면 빈 목록입니다. 이유를 다 푼 뒤 답을 다시 말하는 곳은 적지 않습니다.
3. answers_title: 그 장면들이 질문에 곧바로 답하면 true, 옆길로 새거나 돌려 말하거나 답이 없으면 false.
4. lead에 이 이야기의 주인공 하나(질문이 묻는 그 물건·사람·일)를 적고, lines에 2번 줄부터 끝까지 한 줄도 빠짐없이 {{n, about, link}}를 적습니다.
   - about: 그 줄이 이야기하는 물건·사람·일. 이름이 비슷해도 다른 것이면 다르게 적습니다.
   - link: 바로 앞 줄의 어떤 말이나 일을 받아 이어지는지 짧게. 앞 줄을 듣고 생기는 "왜?"를 풀어 주는 것도 받은 것입니다. "그런데·하지만·그래서"만 있고 딴
     이야기를 꺼내거나, 앞말을 부정하거나 되불러 딴 이야기를 끼운 억지 이음말("○○가 아니라 △△는")이면 받은 것이 없으므로 빈 글자.
5. problems: 4에서 드러난 것과 아래에 걸리는 것만 {{kind, scenes(장면 번호), why(무엇이 문제이고 어떻게 고치면 되는지 한 문장)}}로 적습니다. 없으면 빈 목록입니다.
- jump: 앞 줄에서 받은 말이나 일이 없음(link가 빈 줄).
- back: 이미 끝낸 이야기나 지나온 때로 되돌아감.
- side: 새 인물·장소·시대·물건을 꺼내 놓고 그 뒤 어느 줄도 받아 쓰지 않는 이야기. 재미있거나 숫자가 커도 곁가지입니다.
  없어도 답을 이해할 수 있다는 것만으로는 곁가지가 아닙니다. 마지막 줄은 ending으로만 겁니다.
- lead: 주인공이 아닌 다른 것의 이야기로 넘어감(about이 lead와 다름). 시간 차례에 맞고 앞뒤 말이 이어져도 겁니다. 이어진 줄은 모두 적습니다.
  주인공이 왜 그렇게 됐는지 풀어 주려고 잠깐 나오는 것은 바뀐 것이 아닙니다.
- order: 일어난 차례나 원인→결과가 앞뒤로 뒤섞임(시대를 오감).
  아래는 위 다섯으로 걸지 않습니다. why에는 뺄지, 어디로 옮길지를 적습니다.
  · 바로 앞 줄을 듣고 생기는 "왜?"를 한두 문장으로 풀어 주는 줄
  · 그 일 때문에 지금 어떻게 됐는지, 그것이 보는 사람의 생활에 어떻게 닿는지 말하는 줄(제목에 직접 답하지 않아도), 첫 장면의 물건으로 돌아오는 맺음
  · 짧은 답을 먼저 말하고 맨 처음 일로 **한 번** 돌아가 차례로 풀다가 그 답에 다시 닿는 것
- flat: 짧은 답이 나온 뒤로 끝까지 답을 말만 바꿔 되풀이할 뿐, 새로 알게 되는 것이 하나도 없음. 하나라도 있으면 걸지 않습니다.
- open: 첫 장면이나 답이 "○○인데 △△"처럼 어긋남이나 물음을 세워 놓고 뒤에서 풀지 않음. scenes는 그것을 세운 줄, why에는 풀어 줄 사실 번호(없으면 그 말을 빼라고).
- ending: 끝 두 줄이 답이나 앞 줄에서 이미 한 말뿐이거나(말만 바꾼 결론도), 마지막 한두 줄이 답에 이어지지 않는 남은 사실(답이 아니어도 생겼을 나중 소식, "○○도 그렇다"며 꺼낸 딴 물건), "들여다보세요·떠올려 보세요" 같은 빈 권유나
  멋 부린 말로 끝남. scenes는 끝 두 줄 가운데 고칠 줄, why에는 끝으로 삼을 사실 번호(답에 나온 사람·회사가 다음에 한 일, 그래서 지금 쓰는 방법, 답의 원리로 풀리는 실제 일), 정말 없으면 "그 줄을 빼고 첫 줄로 돌아가 처음과 지금을 맞대라".
  끝으로 삼을 그런 사실이 목록에 있는데 쓰지 않고 이미 한 말로 끝나면 첫 줄을 되불렀어도 겁니다. 답에 이어진 일, 첫 줄로 돌아가 처음과 지금을 맞댄 문장, 앞에서 풀어 준 것을 콕 집어 해 보라는 말은 걸지 않습니다.
- answer: answers_title이 false인 이유.
- list: 앞 일이 풀린 이유로 다음 일이 생기는 것이 아니라, 장면 순서를 바꿔 놓아도 말이 되는 나열(종류·층·이름을 차례로 소개).
- cause: "그래서·때문에·~니"로 이은 이유나 결과를 사실 목록이 직접 말하지 않음(두 사실을 이어 만든 풀이). 누구의 설명("~라고 했다")일 뿐인 이유를 단정한 것도.
  "한몫합니다"·"맞물려 있습니다"처럼 이미 누그러뜨린 말과, 이유라고 하지 않고 두 사실을 나란히 놓은 것은 걸지 않습니다. why에는 더 누그러뜨리라고
  적지 말고, 사실 목록이 어디까지 말하는지를 적습니다.
- number: 비율이나 낯선 단위처럼 견줄 것 없이는 많은지 적은지 알 수 없는 값(예: "오버런 20%"). 듣자마자 크기가 느껴지는 개수·기간·돈(1억 병, 7개월 만에,
  350만 병)과 연도는 걸지 않습니다. 다만 정해진 횟수·번호처럼 왜 그 수인지, 무슨 뜻인지 알 수 없는데 앞뒤 줄이 풀어 주지 않으면 겁니다. why에는 숫자를 빼라고 적지 말고, 붙일 만한 견줄 사실이나 쉽게 푼 뜻을 적습니다.
- skip: 앞 말을 되풀이하거나, 알맹이 없이 다음으로 넘기기만 하거나, 늘어져 넘기고 싶은 장면. 정말 넘길 것 같은 것만, 많아야 두 개.{wish_rule}{hook_rule}
취향 차이는 적지 않습니다. 첫 장면이 답을 말하지 않는 것, 마지막 장면이 짧은 것은 일부러 그런 것입니다.

[답 형식] JSON 하나만:
{{"title_question": "...", "answer_scenes": [2], "answers_title": true, "lead": "...",
 "lines": [{{"n": 2, "about": "...", "link": "..."}}, {{"n": 3, "about": "...", "link": "..."}}],
 "problems": [{{"kind": "skip", "scenes": [5], "why": "..."}}]}}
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


_NUMBER = re.compile(r"(\d[\d,.]*(?:\s*[천만억조](?![가-힣])|\s*[천만억조](?=\s|[가-힣]))*(?:\s*\d+\s*[천만억])*)\s*([가-힣A-Za-z%℃]*)")
# 듣자마자 크기가 느껴지는 개수·기간·돈의 단위. 비율(%, 분의)과 그 밖의 단위는 아니다
_FELT = re.compile(r"병|개|명|년|달|주|일|시간|분(?!의)|초|원|달러|건|대|번|곳|마리|장|권|잔|통|봉지|그루|채|층|살|세기|가구|편|회|배|켤레|상자|사람|나라|도시|월")


def _values(text: str) -> dict[str, bool]:
    """글 속 숫자 {"1억병": 느껴지는 단위인가}. 키는 띄어쓰기·쉼표를 뺀 수와 단위 첫 글자."""
    out = {}
    for value, unit in _NUMBER.findall(plain_text(text)):
        out["".join(value.split()).replace(",", "").rstrip(".") + unit[:1]] = bool(_FELT.match(unit))
    return out


def _spoken(scene: dict) -> str:
    return plain_text(str(scene.get("text") or ""))


def _mild(kind: str, numbers: list[int], scenes: list[dict]) -> bool:
    """기준보다 넓게 건 지적인가: 느껴지는 개수·기간뿐인 숫자, 이미 "한몫합니다"로 누그러뜨린 까닭."""
    texts = [_spoken(scenes[n - 1]) for n in numbers] or [_spoken(scene) for scene in scenes]
    if kind == "number":  # 횟수는 크기가 느껴져도 무슨 뜻인지 모를 수 있다(#291: 28번·33번)
        return all(all(_values(text).values()) and not re.search(r"\d\s*[번회](?!째)", text) for text in texts)
    return kind == "cause" and bool(numbers) and all(re.search(r"한몫|맞물", text) for text in texts)


def _item(kind: str, scenes: list[int], why: str) -> dict:
    head = f"장면 {', '.join(map(str, scenes))}: " if scenes else ""
    return {"kind": kind, "scenes": scenes, "text": f"{head}{KINDS[kind][0]}{f' — {why}' if why else ''}"}


def read_lines(data: dict, count: int) -> dict[int, str]:
    """줄마다 적어 낸 것 {번호: 앞 줄에서 받은 것}. 첫 줄은 앞 줄이 없어 보지 않는다."""
    out = {}
    for raw in data.get("lines") if isinstance(data.get("lines"), list) else []:
        if isinstance(raw, dict) and (where := _numbers(raw.get("n"), count)) and where[0] > 1:
            out[where[0]] = stories.line(raw.get("link"), WHY_MAX)
    return out


def read_about(data: dict, count: int) -> dict[int, str]:
    """줄마다 적어 낸 이야기의 대상(try_script에서 보기만 한다)."""
    rows = data.get("lines") if isinstance(data.get("lines"), list) else []
    return {where[0]: stories.line(raw.get("about"), WHY_MAX) for raw in rows if isinstance(raw, dict) and (where := _numbers(raw.get("n"), count))}


def missing_lines(data: dict, count: int) -> list[int]:
    """적어 내지 않은 줄 번호."""
    return sorted(set(range(2, count + 1)) - set(read_lines(data, count)))


def finish(data: dict, scenes: list[dict], hooks: list[str] | None = None, given: frozenset[int] = frozenset()) -> list[dict] | None:
    """검토 답 → 지적 목록(없으면 빈 목록). 쓸 수 없는 모양이면 None. given은 사용자가 정한 여는 말·맺는 말 장면: 이야기와 이어지지 않아도 걸지 않는다."""
    if not isinstance(data.get("answers_title"), bool) or not isinstance(data.get("problems"), list):
        return None
    count = len(scenes)
    answers = _numbers(data.get("answer_scenes") or [], count)
    found, caught = [], set()
    for raw in data["problems"]:
        kind = str(raw.get("kind") or "") if isinstance(raw, dict) else ""
        where = _numbers(raw.get("scenes") or [], count) if isinstance(raw, dict) else []
        if kind == "hook":
            if hooks is None:
                continue
            where = sorted({1, *(n for n in where if n <= 2)})
        if kind in THREAD:
            if where and not (where := [n for n in where if n not in given]):
                continue
            caught |= set(where)
        if kind == "flat" and not where:
            where = [n for n in (count - 1, count) if n > 0]  # 마지막 두 줄 안에 새것 하나를 넣게
        if kind == "ending":  # 사용자가 정한 맺는 말은 바꿀 수 없다
            if count in given:
                continue
            where = [n for n in (count - 1, count) if n == count or (n in where and n not in given)]
        if kind in KINDS and kind not in ("answer", "timing") and not _mild(kind, where, scenes):
            found.append(_item(kind, where, stories.line(raw.get("why"), WHY_MAX)))
    # 줄마다 적은 것과 지적이 어긋나면(받은 것이 없다면서 걸지 않음) 줄마다 적은 것을 믿는다. 맺음은 짧은 마무리라 빼고 본다
    loose = sorted(n for n, link in read_lines(data, count).items() if not link and n < count and n not in caught | given and n - 1 not in given)
    found += [_item("jump", loose, "")] if loose else []
    if data["answers_title"] is False or not answers:
        why = next((stories.line(raw.get("why"), WHY_MAX) for raw in data["problems"]
                    if isinstance(raw, dict) and raw.get("kind") == "answer"), "")
        asked = stories.line(data.get("title_question"), WHY_MAX)
        found.insert(0, _item("answer", answers, why or (f"제목이 묻는 것: {asked}" if asked else "")))
    elif answers != stories.answer_scenes(scenes):  # 같으면 코드 검사(stories.flow_problems)가 이미 본다
        found += [{"kind": "timing", "scenes": answers, "text": text} for text in stories.timing_problems(scenes, answers)]
    return found[:ITEMS_MAX]


def knotted(items: list[dict] | None) -> bool:
    """이야기 줄기가 뼈대부터 뒤섞였나: 되돌아가거나 차례가 뒤섞였거나, 이어지지 않는 줄·곁가지가 두 군데 이상(붙은 줄은 한 군데). 한 군데뿐이면
    그 줄만 고치거나 뺀다: 이야기를 이야기답게 하는 줄이 하나 걸렸다고 멀쩡한 대본을 새로 쓰지 않게(#291, 사용자가 "괜찮다"고 한 대본이 걸렸다)."""
    kinds = {item["kind"] for item in items or []}
    where = {n for item in items or [] if item["kind"] in THREAD for n in item["scenes"]}
    return bool(kinds & {"back", "order"}) or sum(n - 1 not in where for n in where) > 1


def weight(items: list[dict] | None) -> int:
    return sum(KINDS[item["kind"]][1] for item in items or [])


# ---------- 다시 쓰기 ----------

_WHERE = re.compile(r"장면 (\d+(?:\s*[,~]\s*\d+)*)")


def _located(note: str) -> set[int]:
    """코드 경고가 짚은 장면 번호. 편 전체의 문제(길이·말끝 수)면 빈 집합."""
    if note == stories.HOOK_WARNING or note.startswith("첫 장면이"):
        return {1}
    found = _WHERE.match(note)
    out: set[int] = set()
    for part in found.group(1).split(",") if found else []:
        ends = [int(n) for n in part.split("~")]
        out |= set(range(ends[0], ends[-1] + 1))
    return out


def plan(items: list[dict], warnings: list[str]) -> tuple[list[str], set[int] | None]:
    """다시 쓰게 할 때 보일 말과 고쳐도 되는 장면. 짜임부터 다시 짜야 하면(제목에 답 안 함·줄기에서 벗어남·나열·답의 자리·넣을 이야기 빠짐) 장면은 None.
    장면 몇 개만 고칠 때는 편 전체의 경고(길이 등)를 붙이지 않는다: 그것까지 고치려다 멀쩡한 장면을 새로 쓴다."""
    notes = [item["text"] for item in items]
    if knotted(items) or any(item["kind"] in RESHAPE or not item["scenes"] for item in items) or any(w.startswith(stories.FLOW_HEADS) for w in warnings):
        return [*notes, *warnings], None
    placed = [(w, where) for w in warnings if (where := _located(w))]
    return [*notes, *(w for w, _ in placed)], {n for item in items for n in item["scenes"]}.union(*(where for _, where in placed))


def plan_spots(items: list[dict]) -> tuple[list[str], set[int]]:
    """다시 쓴 대본에 남은 줄기 문제·풀지 않은 물음·약한 맺음만 그 자리에서 고칠 때 보일 말과 장면. 뼈대는 다시 짜지 않는다."""
    left = [item for item in items if item["kind"] in (*THREAD, "open", "ending") and item["scenes"]]
    return [item["text"] for item in left], {n for item in left for n in item["scenes"]}


def rewrite_note(notes: list[str], answer: str, touch: set[int] | None = None) -> str:
    """다시 쓰게 할 때 대본 지시문 뒤에 붙이는 말. answer는 앞의 대본(JSON), touch는 고쳐도 되는 장면(plan)."""
    listed = "\n".join(f"- {note}" for note in notes)
    if touch is None:
        how = ("문장만 손보지 말고 title_question·lead·answer·ending·steps부터 다시 짭니다. 곁가지·되돌아간 문장·주인공이 바뀐 문장은 새 짜임에 옮기지 말고 뺍니다(짧아져도 좋습니다). 새 짜임에서도 그대로 쓸 수 있는 장면은 글자까지 그대로 옮깁니다.")
    else:
        how = (f"고칠 장면은 {', '.join(map(str, sorted(touch)))}번뿐입니다. 나머지 장면은 글·part·visual을 글자 하나 바꾸지 말고 그대로 옮기고, "
               "고친 장면이 그 앞뒤와 자연스럽게 이어지게 씁니다. 장면을 지우지 않습니다(줄기에서 벗어났다고 걸린 장면은 빼도 되고, 되풀이라 걸린 장면은 옆의 걸린 장면과 합쳐도 됩니다. 풀지 않은 물음이나 맺음으로 걸렸으면 새로 말할 장면 하나를 더해도 됩니다).")
    return f"""

[편집자 검토] 앞의 대본을 다른 사람이 읽고 짚은 것입니다.
{listed}

지적한 이유가 사라지게 고치되 앞의 대본보다 밋밋해지면 안 됩니다. {how}
- 이야기 줄기에 드는 개수·기간·이름(1억 병, 7개월 만에)은 빼거나 "많이·잔뜩"으로 바꾸지 않습니다. 곁가지에 딸린 것은 그 문장과 함께 뺍니다. 알기 어려운 숫자는 견줄 사실을 붙이거나 뜻을 풉니다.
- 사실 목록에 근거가 없는 이유는 "~수 있습니다·~로 볼 수 있습니다"를 덧대지 말고, 사실이 말하는 데까지 또렷하게 말해 나란히 놓습니다.
- 맺음을 고치라고 했으면 ending도 다시 정합니다. 이미 한 말이나 줄기에 들지 않는 사실은 다른 말로 바꾸지 말고 버립니다.
- 첫마디(장면 1)를 고치라고 했으면 hook도 같이 바꾸고 expect의 짐작도 거기에 맞춥니다.
- 네 자리(part)는 모두 남깁니다.
위 규칙은 모두 그대로 지키고, [답 형식]의 JSON 하나만 처음부터 끝까지 다시 답해 주세요.

[앞의 대본]
{answer}"""


def put_back(first: dict, second: dict, touch: set[int] | None, count: int) -> dict:
    """고치라고 하지 않은 장면은 앞의 답 그대로 되돌린다(글자까지). count는 앞의 답을 맞춘 뒤의 장면 수: 긴 글을 나눠 번호가 어긋났거나,
    둘 사이에서 어느 장면이 어느 장면인지 알 수 없는 곳은 두고 blander가 본다."""
    old, new = first.get("scenes"), second.get("scenes")
    if touch is None or not isinstance(old, list) or not isinstance(new, list) or len(old) != count:
        return second

    def words(scenes: list) -> list[str]:
        return ["".join(_spoken(scene).split()) if isinstance(scene, dict) else "" for scene in scenes]

    fixed = list(new)
    if len(old) == len(new):
        pairs = list(zip(range(len(old)), range(len(new))))
    else:
        blocks = SequenceMatcher(None, words(old), words(new), autojunk=False).get_opcodes()
        pairs = [(a1 + i, b1 + i) for _, a1, a2, b1, b2 in blocks if a2 - a1 == b2 - b1 for i in range(a2 - a1)]
    for a, b in pairs:
        if a + 1 not in touch:
            fixed[b] = old[a]
    # 몇 장면만 고칠 때는 뼈대도 앞의 것이다(#152). 첫 장면을 그대로 두면 hook도 그대로여야 서로 맞는다
    keys = ("new_title", "title_question", "lead", "answer", "expect", "steps", "tags", *(() if count in touch else ("ending",)), *(() if 1 in touch else ("hook", "hooks")))
    return {**second, **{key: first[key] for key in keys if key in first}, "scenes": fixed}


def jumbled(first: list[dict], second: list[dict], touch: set[int] | None) -> bool:
    """되돌린 뒤 같은 장면이 두 번 나오거나 고치지 말라던 장면이 사라졌으면 True: 번호로 잘못 맞췄으니 첫 대본을 쓴다(#152)."""
    if touch is None:
        return False
    after = ["".join(_spoken(scene).split()) for scene in second]
    kept = ["".join(_spoken(scene).split()) for n, scene in enumerate(first, start=1) if n not in touch]
    return any(after.count(text) > [*("".join(_spoken(s).split()) for s in first)].count(text) for text in set(after)
               if text in kept) or any(text not in after for text in kept)


_VAGUE = re.compile(r"(?<![가-힣])(?:많이|많은|잔뜩|수많은|엄청|꽤|상당히|상당한|여러|한참|오랫동안|얼마 안 돼)(?![가-힣])")


def blander(first: list[dict], second: list[dict], items: list[dict], facts: dict[str, str], untangled: bool = False) -> tuple[list[str], list[str]]:
    """다시 쓴 대본이 밋밋해진 곳 → (사라지거나 흐려진 말, 답이 흐려졌거나 빠진 자리). 뒤의 것은 제목에 답하게 고쳤더라도 받지 않는다.
    줄기에서 벗어났거나 맺음이 약하다고 짚은 장면의 숫자·이름은 없어져도 된다. untangled(뒤섞였던 이야기가 줄기 하나로 풀렸다고 다시 검토됨)면 다른 장면의
    숫자·이름도 묻지 않는다: 뼈대가 바뀌었다."""
    before, after = " ".join(map(_spoken, first)), " ".join(map(_spoken, second))
    unclear = {n for item in items if item["kind"] == "number" for n in item["scenes"]}  # 뜻을 풀어 달라고 한 숫자는 없어져도 된다
    touched = {n for item in items for n in item["scenes"]}
    aside = set(range(1, len(first) + 1)) if untangled else {n for item in items if item["kind"] in (*THREAD, "ending") for n in item["scenes"]}
    left = _values(after)
    lost = [value for n, scene in enumerate(first, start=1) if n not in aside for value, felt in _values(_spoken(scene)).items()
            if value not in left and (felt or n not in unclear)]
    lost += [name for n, scene in enumerate(first, start=1) if n not in touched | aside for name in scene.get("names") or []
             if name and name in before and name not in after]
    if len(_VAGUE.findall(after)) > len(_VAGUE.findall(before)):
        lost.append("두루뭉술한 말이 늘어남")
    was, now = stories.hedges(first, facts), stories.hedges(second, facts)
    # 맺음의 "~일지도 모릅니다"와 약한 맺음을 고치며 새로 쓴 끝("다시 쓸 수 있으니까요")은 세지 않는다: 사용자가 고른 끝이 그 꼴이다(#291)
    tail = min((n for item in items if item["kind"] == "ending" for n in item["scenes"]), default=len(first) + len(second))
    loud = lambda found, scenes: sum(count for n, count in found.items() if n < tail and stories.part_of(scenes[n - 1]) != "맺음")  # noqa: E731
    if loud(now, second) > loud(was, first):
        lost.append("누그러뜨린 말이 늘어남")
    dim = lambda found, scenes: sum(count for n, count in found.items() if n in stories.answer_scenes(scenes))  # noqa: E731
    worst = ["답을 흐리게 말함"] if dim(now, second) > dim(was, first) else []
    gone = {stories.part_of(scene) for scene in first} - {stories.part_of(scene) for scene in second} - {""}
    return list(dict.fromkeys(lost)), worst + [f"빠진 자리: {part}" for part in sorted(gone)]
