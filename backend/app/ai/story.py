"""숏폼 대본의 이야기 규칙(이슈 #142): 첫마디로 뒤집고, 질문 하나를 끝까지 끌고 가고, 안 쓰는 사실은 버린다.

12-24 사용자: "기승전결이 부족하거나 내용이 적재적소에 안 쓰인다", "1번부터 궁금증이 안 생긴다". 예전 지시문에는 사실·글자 수·화면
규칙만 있어서 찾은 사실을 번호 순서대로 다 넣은 대본이 나왔다. 아래 규칙은 메인이 실제 Claude로 시험하고 사용자가 고른 것이다.

- 지시문 조각: rules()(이야기·말투), ANSWER_FIELDS(답 형식). app/ai/shortform.build_script_prompt가 끼워 넣는다.
- 답 읽기: read() → 이야기 {hooks, hook, question, answer, thread, drop: [{id, why}], turn, chosen(사용자가 정한 첫마디), warnings}.
  research["story"]에 저장한다(다시 조사하면 research와 같이 새로 바뀐다). 장면마다 part(PARTS)도.
- 코드 검사: problems()(두 번째 답도 어기면 warnings로 남김), asks()(한 번만 되묻고 남기지 않음).
사실·화면·강조 색 규칙은 shortform.py에 그대로 있다. 이 파일은 shortform.py를 불러오지 않는다(서로 물리지 않게).
"""

import re

from app.clips.scenes import plain_text

PARTS = ("시작", "단서", "풀림", "뒤집기", "맺음")
REVEAL_FIRST = '  reveal을 달 장면은 part가 "풀림"인 장면에서 먼저 고릅니다(답이 눈으로 드러나는 자리입니다).'  # 대본 지시문의 REVEAL_GUIDE 바로 뒤
HOOKS = 5
HOOK_MAX = 48  # 첫마디 = 장면 하나. shortform.SCENE_TEXT_MAX와 같은 값(시험으로 고정)
GEODEUNYO_MAX = 2  # "~거든요"는 한 편에 두 번까지
SAME_ENDING = 3  # 같은 말끝이 이만큼 이어지면 문제
LINE_MAX = 200  # question·answer 같은 한 줄의 글자 수
# 고른 첫마디를 대본 모델에 넘기는 options 이름(shortform/rewrite.writer_options가 다시 쓰는 동안만 넣는다)
HOOK_KEY = "hook"
HOOK_WARNING = "첫 장면이 첫마디와 달라요"


# ---------- 지시문 ----------

def _hook_rule(opening: str, hook: str) -> str:
    if opening or hook:
        return (f"- hook: 첫마디는 이미 정해졌습니다. 정확히 \"{opening or hook}\"입니다. 한 글자도 바꾸지 않고 hook과 장면 1에 그대로 씁니다.\n"
                "  hooks는 빈 목록으로 둡니다. question·thread·turn과 장면 차례는 이 첫마디에 맞춰 새로 짭니다.")
    return f"""- hooks: 첫마디 후보 다섯 개를 쓰고 가장 센 것을 hook으로 고릅니다. 하나하나 띄어쓰기 포함 {HOOK_MAX}자 이하입니다.
  좋은 첫마디 = 사람들이 당연하다고 여긴 것(까닭·상태·쓰임)을 한 문장으로 부정하거나, 말이 안 되어 보이는 두 사실을 붙입니다.
  예: "활주로는 매끈하면 안 됩니다." 듣자마자 "어? 왜?"가 나와야 합니다.
  나쁜 첫마디: 누구나 아는 장면 묘사("~해 본 적 있죠?"), 그냥 질문("왜 ~할까요?"), 통계로 시작, 답을 다 말해 버림.
  부정은 사실 목록으로 뒷받침되어야 합니다. 목록이 조심스럽게 말한 것은 첫마디도 "~지도 모릅니다"로 씁니다."""


def rules(low: int, high: int, scenes_max: int, chars_low: int, chars_high: int, scene_max: int, seconds_low: int,
          seconds: int, opening: str = "", hook: str = "", closing: str = "") -> str:
    """대본 지시문의 이야기·말투 부분. opening(사용자가 정한 고정 첫마디)이 hook(화면에서 고른 첫마디)보다 먼저다."""
    ending = f"\n- 마지막 장면 글은 정확히 \"{closing}\"로 끝냅니다." if closing else ""
    return f"""[1단계: 이야기 뼈대부터 정합니다]
- question: 이 영상이 답할 질문 딱 하나. 시청자가 겪어 본 장면에서 나오는 질문입니다.
- answer: 그 답을 한 문장으로. 듣고 나면 "아, 그래서!"가 나와야 합니다.
- thread: 처음부터 끝까지 붙들고 갈 것 하나(물건 하나, 사람이 겪는 일 하나, 실험 하나). 장면이 바뀌어도 이것이 이어집니다.
- drop: 사실마다 "이 사실이 없으면 answer를 이해 못 하는가, 또는 반전이 되는가"를 묻습니다. 아니면 drop에 까닭과 함께 넣고 쓰지 않습니다.
  사실을 다 쓰는 것은 잘못입니다. 이야기와 상관없는 숫자·규정·나라 이야기는 정확해도 버립니다. 목록 순서도 따르지 않습니다.
- turn: 답을 안 다음에 한 번 더 뒤집는 것(뜻밖의 한계, 흔한 오해). 마땅한 사실이 없으면 비웁니다.
{_hook_rule(opening, hook)}

[2단계: 차례] 장면마다 part에 {'·'.join(PARTS)} 중 하나를 적습니다.
1. 시작: 장면 1은 hook 그대로만(짧게, 앞뒤 설명 없이). 장면 2는 그 말이 왜 이상한지 한 번 더 조여, 시청자가 스스로 묻게 합니다. 답의 핵심 낱말은 말하지 않습니다.
2. 단서(장면 3~6쯤): 답으로 가는 단서를 하나씩. 새 단서는 앞 단서 때문에 궁금해진 것이어야 합니다.
3. 풀림(전체의 55~70% 자리): 단서가 맞물려 답이 드러나는 순간. 가장 센 그림이 오는 자리입니다. 여기서 문장이 짧아집니다.
4. 뒤집기(turn이 있으면): 두세 장면.
5. 맺음(한 장면): 첫마디로 돌아가, 이제는 그 말이 왜 맞는지 알게 하는 한 문장. 앞에 한 말을 요약하지 않습니다.
- 두세 장면마다 작은 궁금증을 새로 남깁니다("그런데 이 구멍이 하는 일이 이상합니다"). 질문꼴 문장은 한 편에 세 번까지.
- 이웃한 장면은 "그래서" 또는 "그런데"로 이어져야 합니다. "그리고 또"로만 이어지면 순서가 틀렸거나 버릴 장면입니다.
- 서로 어긋나 보이는 사실(된다/안 된다)을 나란히 놓지 않습니다. 둘 다 필요하면 하나는 반전으로 씁니다.
- 앞에서 꺼낸 것은 뒤에서 거두고, 답 뒤에 새 이야기를 꺼내지 않습니다.

[3단계: 문장]
- 친구에게 이야기하듯 씁니다. 전문 용어는 쓰지 않거나, 바로 일상에서 겪는 것에 빗댑니다. 비유는 한 편에 하나를 골라 끝까지 씁니다.
  비유와 누구나 아는 일상 장면은 써도 되지만, 새 사실처럼 말하지 않습니다. 실험은 사실 목록에 나온 것까지만 말합니다.
- 말끝을 섞습니다. "~거든요"는 한 편에 두 번까지, 같은 말끝을 두 장면 잇지 않습니다. 아주 짧은 문장을 두세 번 넣어 숨을 줍니다.
- "참고로", "또한", "사실은", "결국 ~인 셈이죠"는 쓰지 않습니다. 장면 하나에 한 생각.
- 전체 길이는 {seconds_low}~{seconds}초(공백 빼고 {chars_low}~{chars_high}자)면 됩니다. 짧다고 사실을 채워 넣지 않습니다.
- 장면 {low}~{high}개(최대 {scenes_max}개), 장면마다 띄어쓰기 포함 20~42자({scene_max}자 이하). 마지막 장면은 문장 끝(다·요·죠)으로 끝냅니다.{ending}

[4단계: 처음 보는 사람 눈으로 다시 읽기]
초안을 소리 내어 읽듯 훑고 (가) 손가락이 화면을 넘길 장면 (나) 앞 장면과 안 이어지는 장면 (다) 사실보다 세게 말한 장면을 찾아 고칩니다.
고친 것을 scenes에 넣고, 무엇을 고쳤는지 fixed에 짧게 적습니다."""


ANSWER_FIELDS = ('"hooks": ["", "", "", "", ""], "hook": "", "question": "", "answer": "", "thread": "", '
                 '"drop": ["c3: 버린 까닭"], "turn": "", "fixed": ["고친 것"]')

# 사실 확인(shortform.build_check_prompt)에 넣는 줄: 이야기 규칙이 해석·비유를 늘리므로 그 문장도 본다
CHECK_RULE = """   해석하거나 빗댄 문장과 첫마디(장면 1)도 봅니다: 사실보다 단정한 문장("~수 있다"인 사실을 "~다"로, "~지도 모른다"를 "~다"로),
   사실 목록에 없는 원인·결과를 만든 문장을 적습니다. 알기 쉽게 하려는 일상 비유 자체("빨대처럼")는 문제 삼지 않습니다."""


# ---------- 답 읽기 ----------

def _line(value, limit: int = LINE_MAX) -> str:
    return " ".join(plain_text(str(value or "")).split())[:limit] if isinstance(value, (str, int, float)) else ""


def clean_hook(value) -> str:
    """첫마디 한 줄: 강조·끊는 표시와 겹친 띄어쓰기를 뺀다. 자르지 않는다(길면 부르는 쪽이 거절하거나 버린다)."""
    return _line(value, 1000)


def _same(a: str, b: str) -> bool:
    """띄어쓰기·표시와 끝의 마침표만 다르면 같은 말로 본다."""
    def key(text: str) -> str:
        return "".join(plain_text(text).split()).rstrip(".")
    return key(a) == key(b)


_ID = re.compile(r"([A-Za-z]+)(\d+)")
_IDS = re.compile(r"\s*[A-Za-z]+\d+(?:\s*[,·~]\s*[A-Za-z]+\d+)*")  # 맨 앞에 이어 적은 번호만("c3 - c1과 겹침"의 c1은 까닭이다)


def _ids(head: str) -> list[str]:
    """"c3", "c4, c5", "c4~c6" → 번호들. 범위는 펼친다."""
    out: list[str] = []
    for part in re.split(r"[,·]", head):
        found = _ID.findall(part)
        if len(found) == 2 and "~" in part and found[0][0] == found[1][0]:
            out += [f"{found[0][0]}{n}" for n in range(int(found[0][1]), min(int(found[1][1]), int(found[0][1]) + 99) + 1)]
        else:
            out += ["".join(pair) for pair in found]
    return out


def _drops(raw, claim_ids: set[str]) -> list[dict]:
    """버린 사실 ["c3: 까닭", "c4, c5: 까닭"] → [{"id", "why"}]. 없는 번호는 버린다."""
    out: dict[str, str] = {}
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            head, why = str(item.get("id") or ""), _line(item.get("why"))
        else:
            text = str(item or "")
            found = _IDS.match(text)
            head, why = (found.group(0), text[found.end():]) if found else ("", "")
            why = _line(why).lstrip(":：-–— ")
        for cid in _ids(head):
            if cid in claim_ids:
                out.setdefault(cid, why)
    return [{"id": cid, "why": why} for cid, why in out.items()]


def read(data: dict, claim_ids: set[str], first_text: str, fixed: str = "") -> dict:
    """대본 답에서 이야기 뼈대를 읽는다. 모자란 것은 빈 값(대본 자체를 버리지 않는다). fixed는 정해진 첫마디(고정 또는 고른 것)."""
    hooks: list[str] = []
    for item in data.get("hooks") if isinstance(data.get("hooks"), list) else []:
        hook = clean_hook(item)
        if hook and len(hook) <= HOOK_MAX and not any(_same(hook, other) for other in hooks):
            hooks.append(hook)
    hook = fixed or clean_hook(data.get("hook")) or clean_hook(first_text)
    if not fixed and hook and len(hook) <= HOOK_MAX and not any(_same(hook, other) for other in hooks):
        hooks.insert(0, hook)
    return {"hooks": hooks[:HOOKS], "hook": hook, **{key: _line(data.get(key)) for key in ("question", "answer", "thread", "turn")},
            "drop": _drops(data.get("drop"), claim_ids), "chosen": bool(fixed), "warnings": []}


def part_of(scene: dict) -> str:
    part = _line(scene.get("part"), 20)
    return part if part in PARTS else ""


# ---------- 코드 검사 ----------

_TAIL = " \n\"'”’)」』.!…~"
_QUESTION = re.compile(r"(까요|[은는인던]가요|습니까|입니까)$")
_ENDINGS = ("거든요", "까요", "네요", "세요", "죠", "니다", "요", "다")  # 앞의 것부터 맞춰 본다
_BANNED = (("참고로", re.compile(r"(?<![가-힣])참고로")), ("또한", re.compile(r"(?<![가-힣])또한")),
           ("결국 ~인 셈이죠", re.compile(r"결국[^.?!]*(?<![가-힣])셈[이입인]")))


def is_question(text: str) -> bool:
    body = plain_text(text).rstrip(_TAIL)
    return body.endswith("?") or bool(_QUESTION.search(body))


def ending(text: str) -> str:
    """장면 글의 말끝 갈래("거든요"·"죠"·"니다" …). 문장으로 끝나지 않으면 빈 값(긴 글을 나눈 앞 조각)."""
    body = plain_text(text).rstrip(_TAIL + "?")
    if body.endswith("지요"):
        return "죠"
    return next((end for end in _ENDINGS if body.endswith(end)), "")


def style_problems(scenes: list[dict], fixed_first: bool = False) -> list[str]:
    """장면 글만 보고 아는 문제. fixed_first면(사용자가 정한 첫마디) 장면 1이 질문이어도 둔다."""
    texts = [plain_text(str(scene.get("text") or "")) for scene in scenes]
    out = []
    if texts and not fixed_first and is_question(texts[0]):
        out.append("첫 장면이 질문으로 끝나요")
    count = sum(text.count("거든요") for text in texts)
    if count > GEODEUNYO_MAX:
        out.append(f"\"~거든요\"가 {count}번 나와요({GEODEUNYO_MAX}번까지)")
    ends = [ending(text) for text in texts]
    start = 0
    for i in range(1, len(ends) + 1):
        if i < len(ends) and ends[i] == ends[start]:
            continue
        if ends[start] and i - start >= SAME_ENDING:
            out.append(f"장면 {start + 1}~{i}의 말끝이 모두 \"~{ends[start]}\"예요")
        start = i
    for label, pattern in _BANNED:
        found = [str(n) for n, text in enumerate(texts, start=1) if pattern.search(text)]
        if found:
            out.append(f"장면 {', '.join(found)}에 \"{label}\"가 있어요")
    return out


def problems(scenes: list[dict], story: dict, first_text: str, fixed: str = "") -> list[str]:
    """이야기 규칙을 어긴 곳(사람이 읽는 말). scenes는 맞춘 장면, first_text는 모델이 쓴 장면 1(맞추면서 첫마디를 끼워 넣기 전)."""
    out = [] if _same(first_text, story["hook"]) else [HOOK_WARNING]
    out += style_problems(scenes, fixed_first=bool(fixed))
    dropped = {item["id"] for item in story["drop"]}
    for n, scene in enumerate(scenes, start=1):
        used = [cid for cid in scene.get("claim_ids") or [] if cid in dropped]
        if used:
            out.append(f"장면 {n}이 버리기로 한 사실({', '.join(used)})을 써요")
    return out


def asks(scenes: list[dict], story: dict, claim_ids: set[str], fixed: str = "") -> list[str]:
    """한 번만 되묻는 것. 두 번째 답도 같으면 그대로 받고 경고도 남기지 않는다."""
    out = []
    if not fixed and len(story["hook"]) > HOOK_MAX:
        out.append(f"hook이 {len(story['hook'])}자임({HOOK_MAX}자 이하로)")
    if not fixed and len(story["hooks"]) < HOOKS:
        out.append(f"{HOOK_MAX}자 이하인 서로 다른 첫마디 후보(hooks)가 {len(story['hooks'])}개뿐임({HOOKS}개 필요)")
    if not all(part_of(scene) for scene in scenes):
        out.append(f"part({'·'.join(PARTS)})가 없는 장면이 있음")
    used = {cid for scene in scenes for cid in scene.get("claim_ids") or []}
    if len(claim_ids) > 1 and claim_ids <= used:
        out.append("사실을 하나도 버리지 않고 다 썼음. 빼도 answer를 이해할 수 있는 사실이 정말 없는지 다시 보고, 있으면 drop에 넣고 "
                   "그 장면을 뺄 것(정말 없으면 그대로 둬도 됨)")
    return out


def finish(story: dict, scenes: list[dict], warnings: list[str]) -> dict:
    """저장할 이야기: 경고를 붙이고, 버린다면서 실제로는 쓴 사실은 버린 목록에서 뺀다(화면의 "버린 사실"이 거짓이 되지 않게)."""
    used = {cid for scene in scenes for cid in scene.get("claim_ids") or []}
    return {**story, "drop": [item for item in story["drop"] if item["id"] not in used], "warnings": warnings}


# ---------- 저장된 이야기 ----------

def of(research: dict | None) -> dict:
    story = (research or {}).get("story")
    return story if isinstance(story, dict) else {}


def keep_hooks(story: dict, before: dict) -> dict:
    """고른 첫마디로 다시 쓴 이야기에 예전 후보를 이어 준다(다른 후보로 또 바꿔 볼 수 있게)."""
    return {**story, "hooks": list(before.get("hooks") or []) or story["hooks"]}


def refresh_warnings(story: dict, before: list[dict], after: list[dict]) -> dict:
    """사람이 문장을 고친 뒤: 글만 보고 아는 경고를 새로 셈하고, 나머지는 둔다(첫 장면을 고쳤으면 첫마디 경고는 뺀다)."""
    chosen = bool(story.get("chosen"))
    old = style_problems(before, chosen)
    kept = [w for w in story.get("warnings") or [] if w not in old]
    if before and after and before[0].get("text") != after[0].get("text"):
        kept = [w for w in kept if w != HOOK_WARNING]
    return {**story, "warnings": kept + style_problems(after, chosen)}
