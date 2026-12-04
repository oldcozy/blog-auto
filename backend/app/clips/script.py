"""대본 만들기: 글 본문·가게 정보·사진 목록 → 장면 표, 설명글, 해시태그(docs/tasks/clips.md '흐름' 2번).

Claude에게는 JSON 하나만 달라고 한다. 모양이 틀리면 한 번 다시 묻고, 그래도 틀리면 실패로 닫는다.
AI_PROVIDER=fake(테스트·임시 앱)면 Claude를 부르지 않고 글로 정해진 대본을 만든다.
스타일(기본·숏폼 자막형·정보형)마다 말투·자막 길이·장면 수·강조 표시·(정보형) 위 제목을 다르게 요구한다(docs/tasks/clips.md '스타일').

3단계(docs/tasks/clips.md '기획'): 글을 요약하지 않는다. Claude를 숏폼 기획·편집자로 세우고 글은 재료로만 쓰게 한다.
지시문 안에서 이해 → 기획안 3개 → 하나 골라 대본 순서로 생각하게 하고, 그 생각을 답의 plan에 받아 저장한다.
사용자가 고른 기획(ScriptRequest.concept)이나 이미 본 기획 이름(avoid)을 지시문에 넣어 다시 만들 수 있다.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from app.ai.base import AIError, plain_body
from app.cards import short_area
from app.clips import scenes as limits
from app.config import get_settings

BODY_CHARS = 2500

# 시스템 지시문(클립 대본만). 기본 claude_code.SYSTEM_PROMPT('짧은 글 쓰는 도우미')는 요약으로 흐르기 쉬워 바꿨다.
SYSTEM_PROMPT = (
    "당신은 한국 숏폼(네이버 클립·유튜브 쇼츠·인스타 릴스) 기획·편집자입니다. "
    "블로그 후기 글은 재료일 뿐입니다. 글을 요약하지 않고, 먼저 이 가게만의 매력을 파악해 "
    "보는 사람이 끝까지 보게 할 각도를 정한 뒤 자기 말로 대본을 씁니다. "
    "가격·메뉴 이름·영업시간·위치·조건 같은 사실은 재료에 있는 것만 씁니다. "
    "요청한 JSON 하나만 답하고 다른 말은 덧붙이지 않습니다."
)

# plan 글자 상한(화면 기획 칸이 휴대폰 폭에서 넘치지 않게. 넘으면 자른다)
PLAN_CONCEPTS = 3
PLAN_UNDERSTANDING_MAX = 120
PLAN_TITLE_MAX = 30
PLAN_IDEA_MAX = 120
PLAN_HOOK_MAX = 60
PLAN_WHY_MAX = 120
PLAN_SEEN_MAX = 15  # 지금까지 본 기획 이름(다른 기획 더 보기 때 피할 목록)


@dataclass(frozen=True)
class PhotoInfo:
    position: int
    note: str = ""
    caption: str = ""


@dataclass(frozen=True)
class ScriptRequest:
    title: str
    store_name: str
    area: str
    store_info: tuple[tuple[str, str], ...]  # (이름, 값) 사용자가 적은 가게 정보만
    body: str
    photos: tuple[PhotoInfo, ...]
    tags: tuple[str, ...] = ()
    style: str = "basic"
    concept: tuple[str, str, str] | None = None  # 사용자가 고른 기획(이름, 흐름, 훅): 이 기획으로 쓴다
    avoid: tuple[str, ...] = ()  # 이미 본 기획 이름: 이것들과 다른 각도로 새 기획 3개
    seen: tuple[str, ...] = ()  # 지금까지 본 기획 이름(지시문에는 안 넣고 새 plan.seen에 이어 붙인다)

    @property
    def store_label(self) -> str:
        return " · ".join(part for part in (self.store_name, self.area) if part)


@dataclass
class ClipScript:
    scenes: list[dict]
    caption: str
    hashtags: list[str] = field(default_factory=list)
    headline: str = ""  # 정보형 위 제목(다른 스타일은 빈 값)
    plan: dict = field(default_factory=dict)  # 이해·기획안 3개·고른 번호·이유(docs/tasks/clips.md '기획')


class ScriptShapeError(ValueError):
    """AI 답이 약속한 JSON 모양이 아님. 메시지는 다시 물을 때 Claude에게 알려 준다."""


def request_for(post, style: str = "basic", plan_request: dict | None = None) -> ScriptRequest:
    """글을 대본 입력으로 바꾼다(사진은 보내지 않는다. 사진별 메모·설명만).

    plan_request: API가 clips.plan['request']에 남긴 값({"concept": {...}} 또는 {"avoid": [...]}).
    """
    concept, avoid, seen = _plan_request(plan_request)
    info = (
        ("주소", post.store_address), ("영업시간", post.store_hours), ("전화", post.store_phone),
        ("찾아가는 길", post.store_transit), ("주차", post.store_parking),
    )
    return ScriptRequest(
        title=(post.title or "").strip(),
        store_name=((post.store_name or "").strip() or (post.place or "").strip()),
        area=short_area(post.store_address or ""),
        store_info=tuple((name, " ".join(str(value).split())) for name, value in info if str(value or "").strip()),
        body=plain_body(post.body or "", BODY_CHARS),
        photos=tuple(
            PhotoInfo(position=photo.position, note=(photo.note or "").strip(), caption=(photo.caption or "").strip())
            for photo in post.photos
        ),
        tags=tuple(post.tags or ()),
        style=style,
        concept=concept,
        avoid=avoid,
        seen=seen,
    )


def _titles(value) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return _dedupe(_text(item, PLAN_TITLE_MAX) for item in value)[-PLAN_SEEN_MAX:]


def _plan_request(plan_request: dict | None):
    """(고른 기획, 피할 이름들, 지금까지 본 이름들)."""
    if not isinstance(plan_request, dict):
        return None, (), ()
    seen = _titles(plan_request.get("seen"))
    concept = plan_request.get("concept")
    if isinstance(concept, dict) and _text(concept.get("title"), PLAN_TITLE_MAX):
        pinned = (_text(concept.get("title"), PLAN_TITLE_MAX), _text(concept.get("idea"), PLAN_IDEA_MAX),
                  _text(concept.get("hook"), PLAN_HOOK_MAX))
        return pinned, (), seen
    avoid = _titles(plan_request.get("avoid"))
    return None, avoid, _dedupe([*seen, *avoid])


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _dedupe(items) -> tuple[str, ...]:
    seen: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.append(item)
    return tuple(seen)


def _style_rules(request: ScriptRequest) -> tuple[str, str, str, str]:
    """(영상 소개, 기획의 결, 스타일 규칙 1~5번, 답 형식 JSON 예)."""
    rules = limits.spec(request.style)
    seconds = f"장면마다 {rules.seconds_min:g}~{rules.seconds_max:g}초, 모두 합해 {rules.total_min:g}~{rules.total_max:g}초"
    outro = f"마지막 장면: 가게 이름과 지역만 짧게 적습니다(영상이 '{limits.OUTRO_TAGLINE}'를 따로 붙입니다)."
    plan = ('"plan": {{"understanding": "누구에게 왜 좋은 곳인지 한 줄", "concepts": ['
            '{{"title": "기획 이름", "idea": "무엇을 어떤 흐름으로 보여 주는지 한 줄", "hook": "첫 장면 훅 문장"}}, '
            '{{"title": "…", "idea": "…", "hook": "…"}}, {{"title": "…", "idea": "…", "hook": "…"}}], '
            '"chosen": 0, "why": "고른 이유 한 줄"}}')
    example = ('{{' + plan + ', "scenes": [{{"photo": 1, "text": "자막", "seconds": 3.5}}], '
               '"caption": "설명글", "hashtags": ["태그1", "태그2"]}}')
    if request.style == "shorts":
        intro = (f"요즘 숏폼처럼 빠르게 넘어가는 세로 영상({rules.total_min:g}~{rules.total_max:g}초)입니다. "
                 "소리 없이 봐도 읽히게 크고 굵은 자막이 한 구절씩 바뀌어 나옵니다.")
        tone = ("이 스타일의 결은 재미와 속도입니다. 컷이 빠르게 넘어가도 한 줄 한 줄이 다음 장면을 보고 싶게 만드는 기획, "
                "반전·상황(POV)·모아 보기처럼 빠른 컷이 사는 각도가 잘 맞습니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. 첫 장면(훅): 고른 기획의 hook을 첫 1~2초에 넘기던 손을 멈추게 하는 아주 짧은 말로({rules.first_text_max}자 안쪽, 두 줄까지).
3. 가운데 장면: 입말로 아주 짧게. 자막 하나는 2~3구절이고 구절마다 줄을 바꿉니다(줄 하나가 화면에 한 번씩 차례로 나옵니다). 구절은 8자 안팎, 한 장면 {rules.text_max}자 안쪽. 모양 예: "줄 서는 이유\\n==한 입==에 이해됨" (JSON 글자 안의 줄 바꿈은 \\n).
4. 강조: 장면마다 가장 중요한 한두 낱말만 ==낱말== 처럼 감쌉니다(그 낱말이 노란색으로 나옵니다). 강조가 없는 장면이 있어도 됩니다.
5. {outro} 길이는 {seconds}. 컷이 빨라야 하니 대부분 2~2.5초로."""
    elif request.style == "info":
        intro = (f"한국 맛집 정보 쇼츠처럼 위쪽에 큰 제목 띠가 내내 고정되고 가운데 사진, 아래 자막이 나오는 세로 영상"
                 f"({rules.total_min:g}~{rules.total_max:g}초)입니다.")
        tone = ("이 스타일의 결은 정보를 기획으로 묶는 것입니다. 글에 있는 정보를 나열하지 말고 하나의 틀로 묶습니다"
                "(예: 'OO 좋은 이유 3가지', '가기 전에 알아 둘 것', 'OO와 OO 중 고르기'). 위 제목(headline)도 고른 기획에서 나옵니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. headline: 영상 내내 위에 고정되는 큰 제목 한 줄. 고른 기획을 한눈에 보여 주는 말로(14자 안팎, {limits.HEADLINE_MAX}자 안쪽). 가장 중요한 낱말 하나를 ==낱말== 처럼 감싸면 강조 색으로 나옵니다.
3. 가운데 장면: 고른 기획의 틀을 따라 장면마다 정보 하나(예: '좋은 이유 3가지'면 장면마다 이유 하나와 그 근거). 한 줄 {limits.TEXT_LINE}자 안팎, 최대 2줄({rules.text_max - 2}자 안쪽). 장면마다 핵심 낱말 하나를 ==낱말== 로 감쌀 수 있습니다.
4. 첫 장면 자막: 고른 기획의 hook({rules.first_text_max}자 안쪽).
5. 마지막 장면: 가게 이름과 지역만 짧게 적습니다(영상이 가게 정보 카드와 '{limits.OUTRO_TAGLINE}'를 붙입니다). 길이는 {seconds}."""
        example = example.replace('"scenes"', '"headline": "위 제목", "scenes"', 1)
    else:
        intro = f"영상은 글에 있는 실제 사진에 자막과 음악만 얹습니다({rules.total_min:g}~{rules.total_max:g}초)."
        tone = ("이 스타일의 결은 차분한 흐름입니다. 자막이 천천히 바뀌니 한 장면에 한 생각을 담되, "
                "역시 글 순서가 아니라 고른 기획에서 출발합니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. 첫 장면: 고른 기획의 hook을 한 문장으로(제목처럼 크게 나옵니다, 20자 안쪽).
3. 가운데 장면: 고른 기획의 흐름대로 차분하게. 자막은 한 줄 {limits.TEXT_LINE}자 안팎, 최대 2줄({rules.text_max - 2}자 안쪽).
4. {outro}
5. 길이는 {seconds}. 자막이 길면 조금 길게."""
    return intro, tone, body, example.replace("{{", "{").replace("}}", "}")


def look_for(post, style: str, headline: str = ""):
    """영상 스타일이 쓰는 글 정보(정보형 위 작은 줄·가게 정보 카드). 가게 정보는 업로드 때 적은 값만."""
    from app.clips.render import Look

    request = request_for(post, style)
    place = (post.title or "").split("|")[0]
    if request.store_name:
        place = place.replace(request.store_name, "")
    info = tuple((name, value) for name, value in request.store_info if name in ("주소", "영업시간", "전화"))
    return Look(
        style=style, headline=limits.clean_headline(headline) or request.store_name,
        subline=" ".join(place.split()) if "|" in (post.title or "") else request.area,
        store_name=request.store_name, area=request.area, store_info=info,
    )


def _plan_steps(request: ScriptRequest, tone: str) -> str:
    steps = f"""[생각하는 순서] 생각은 모두 답의 plan 안에만 적고, 답은 JSON 하나만 합니다.
1. 이해(plan.understanding): 이 글에서 이 가게만의 것 한두 가지, 누구에게 좋은지, 가장 눈길을 끄는 사진이 무엇인지 생각하고 '누구에게 왜 좋은 곳인지'를 한 줄로 적습니다.
2. 기획안 {PLAN_CONCEPTS}개(plan.concepts): 서로 다른 각도로 생각합니다. 각도 예: 찾기·모아 보기, 순위·체크리스트, 상황(POV), 비교·반전, 추천 대상. 예일 뿐이니 이 글에 더 맞는 각도가 있으면 그것을 씁니다. 기획마다 title(짧은 이름, 15자 안쪽), idea(무엇을 어떤 흐름으로 보여 주는지 한 줄), hook(첫 장면 훅 문장).
3. 하나 고르기(plan.chosen: 0~{PLAN_CONCEPTS - 1} 번호, plan.why: 고른 이유 한 줄). 고른 기획으로 대본(scenes)과 설명글을 씁니다.
{tone}"""
    if request.concept:
        title, idea, hook = request.concept
        steps += f"""

[이번에 쓸 기획: 사용자가 골랐습니다]
- 이름: {title}
- 흐름: {idea or "(적힌 흐름 없음)"}
- 훅: {hook or "(적힌 훅 없음)"}
이 기획으로 대본을 씁니다. plan.concepts의 첫 번째(0번)에 이 기획을 그대로 두고 chosen은 0, 나머지 {PLAN_CONCEPTS - 1}개는 이것과 다른 각도로 새로 생각합니다."""
    elif request.avoid:
        names = "\n".join(f"- {name}" for name in request.avoid)
        steps += f"""

[이미 본 기획: 이것들과 다른 각도로 새 기획 {PLAN_CONCEPTS}개를 냅니다. 이름만 바꾼 같은 기획은 안 됩니다]
{names}"""
    return steps


def build_prompt(request: ScriptRequest) -> str:
    photo_lines = "\n".join(
        f"- 사진{p.position}: " + (" / ".join(part for part in (p.note, p.caption) if part) or "(설명 없음)")
        for p in request.photos
    )
    info_lines = "\n".join(f"- {name}: {value}" for name, value in request.store_info) or "- (적힌 정보 없음)"
    intro, tone, rules, example = _style_rules(request)
    return f"""내 블로그 후기 글을 재료로 삼아 네이버 클립·유튜브 쇼츠·인스타 릴스에 올릴 세로 짧은 영상을 기획하고 대본을 써 주세요.
글을 줄여 옮기는 영상이 아니라, 이 글을 읽은 숏폼 기획자가 자기 생각으로 만든 영상이어야 합니다.
{intro} 영상은 글에 있는 실제 사진에 자막과 음악만 얹습니다(목소리 해설 없음).

[재료]
[가게 이름] {request.store_name or "(없음)"}
[지역] {request.area or "(없음)"}
[가게 정보 블록: 여기 적힌 값은 사실로 씁니다]
{info_lines}
[글 제목] {request.title or "(없음)"}
[사진 목록: 번호와 사용자가 적은 설명]
{photo_lines}
[글 본문]
{request.body or "(본문 없음)"}

{_plan_steps(request, tone)}

[대본 규칙]
- 흐름은 고른 기획이 이끕니다: 훅 → 근거·전개 → 마지막 한 방 → 가게 이름·지역.
- 글 순서를 따르지 않아도 됩니다. 기획에 안 맞는 내용은 뺍니다. 사진도 기획에 맞게 고르고, 같은 사진을 다시 써도 됩니다.
- 자막은 당신의 말로 씁니다. 글 문장을 줄여 옮기지 않습니다(특히 훅). 의견·감탄·비유·추천 대상·보는 사람에게 하는 말("저장해 두세요" 같은)은 자유롭게 씁니다.
- 훅은 이 가게에만 맞는 구체적인 말로 씁니다. 다른 가게에 그대로 붙여도 말이 되는 훅(예: "여기 꼭 가 보세요")은 쓰지 않습니다.
{rules}
6. 사실은 그대로 지킵니다: 가격·메뉴 이름·영업시간·위치·무료 주차 같은 조건은 글 본문·가게 정보 블록·사진 설명에 있는 것만 씁니다. 없는 메뉴·가격·순위·숫자를 지어내지 않습니다(느낌과 의견은 당신의 말이어도 됩니다).
7. 이모지는 쓰지 않습니다(영상 글꼴에 없음).
8. caption: 올릴 때 쓸 설명글. 고른 기획에 맞춰 당신의 말로 2~4문장, 300자 안쪽(사실은 6번 규칙대로). hashtags: 해시태그 5~{limits.HASHTAGS_MAX}개('#' 없이, 띄어쓰기 없이).

[답 형식] 아래 모양의 JSON 하나만 답합니다(plan을 먼저 채웁니다). 설명이나 코드 블록 표시는 붙이지 않습니다.
{example}
"""


def retry_prompt(prompt: str, problem: str) -> str:
    return (
        prompt
        + f"\n[다시 요청] 앞의 답은 형식이 맞지 않았어요({problem}). 위 [답 형식]의 JSON 하나만 다시 답해 주세요."
    )


_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def parse_answer(text: str) -> dict:
    """AI 답에서 JSON을 꺼내 모양을 검사한다. 틀리면 ScriptShapeError."""
    text = _FENCE.sub("", (text or "").strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ScriptShapeError("JSON이 없음")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        raise ScriptShapeError("JSON을 읽을 수 없음")
    if not isinstance(data, dict):
        raise ScriptShapeError("JSON 객체가 아님")
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) < limits.AI_SCENES_MIN:
        raise ScriptShapeError(f"scenes는 장면 {limits.AI_SCENES_MIN}개 이상의 목록이어야 함")
    cleaned = []
    for index, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            raise ScriptShapeError(f"{index}번째 장면이 객체가 아님")
        text_value = scene.get("text")
        if not isinstance(text_value, str) or not text_value.strip():
            raise ScriptShapeError(f"{index}번째 장면의 text가 비었음")
        try:
            photo = int(scene.get("photo"))
            seconds = float(scene.get("seconds"))
        except (TypeError, ValueError):
            raise ScriptShapeError(f"{index}번째 장면의 photo·seconds가 숫자가 아님")
        cleaned.append({"photo": photo, "text": text_value, "seconds": seconds})
    caption = data.get("caption")
    hashtags = data.get("hashtags")
    if not isinstance(caption, str):
        raise ScriptShapeError("caption이 글자가 아님")
    if not isinstance(hashtags, list):
        raise ScriptShapeError("hashtags가 목록이 아님")
    headline = data.get("headline")
    return {"scenes": cleaned, "caption": caption, "hashtags": hashtags,
            "headline": headline if isinstance(headline, str) else "", "plan": parse_plan(data.get("plan"))}


def parse_plan(plan) -> dict:
    """plan 모양 검사: concepts 1~3개(제목 있는 객체), chosen이 그 범위 안. 글자는 상한으로 자른다."""
    if not isinstance(plan, dict):
        raise ScriptShapeError("plan이 객체가 아님")
    concepts = plan.get("concepts")
    if not isinstance(concepts, list) or not 1 <= len(concepts) <= PLAN_CONCEPTS:
        raise ScriptShapeError(f"plan.concepts는 기획 1~{PLAN_CONCEPTS}개의 목록이어야 함")
    cleaned = []
    for index, concept in enumerate(concepts, start=1):
        if not isinstance(concept, dict) or not _text(concept.get("title"), PLAN_TITLE_MAX):
            raise ScriptShapeError(f"plan.concepts의 {index}번째 기획에 title이 없음")
        cleaned.append({"title": _text(concept.get("title"), PLAN_TITLE_MAX),
                        "idea": _text(concept.get("idea"), PLAN_IDEA_MAX),
                        "hook": _text(concept.get("hook"), PLAN_HOOK_MAX)})
    chosen = plan.get("chosen")
    if isinstance(chosen, bool) or not isinstance(chosen, int) or not 0 <= chosen < len(cleaned):
        raise ScriptShapeError(f"plan.chosen은 0~{len(cleaned) - 1} 사이 번호여야 함")
    return {"understanding": _text(plan.get("understanding"), PLAN_UNDERSTANDING_MAX), "concepts": cleaned,
            "chosen": chosen, "why": _text(plan.get("why"), PLAN_WHY_MAX)}


def finish_plan(plan: dict, request: ScriptRequest) -> dict:
    """사용자가 고른 기획은 그대로 0번·chosen으로 박고, 지금까지 본 기획 이름(seen)을 더한다."""
    plan = {**plan, "concepts": [dict(c) for c in plan["concepts"]]}
    if request.concept:
        title, idea, hook = request.concept
        pinned = {"title": title, "idea": idea, "hook": hook}
        others = [c for c in plan["concepts"] if c["title"] != title][: PLAN_CONCEPTS - 1]
        plan["concepts"] = [pinned, *others]
        plan["chosen"] = 0
    previous = list(request.seen) + ([request.concept[0]] if request.concept else [])
    plan["seen"] = list(_dedupe([*previous, *(c["title"] for c in plan["concepts"])]))[-PLAN_SEEN_MAX:]
    return plan


def finish(data: dict, request: ScriptRequest) -> ClipScript:
    """모양이 맞는 답을 계약(사진 번호, 장면 수, 자막·전체 길이)에 맞춘다."""
    caption = " ".join(data["caption"].split()) if "\n" not in data["caption"] else data["caption"].strip()
    headline = ""
    if request.style == "info":  # 정보형만 위 제목을 쓴다. 빠지면 가게 이름
        headline = limits.clean_headline(data.get("headline") or "") or limits.clean_headline(request.store_name)
    return ClipScript(
        scenes=limits.normalize_ai_scenes(data["scenes"], len(request.photos), request.store_label, request.style),
        caption=caption[: limits.CAPTION_MAX],
        hashtags=limits.clean_hashtags(data["hashtags"]),
        headline=headline,
        plan=finish_plan(data["plan"], request),
    )


Asker = Callable[[str, ScriptRequest], str]


def write_script(request: ScriptRequest, ask: Asker | None = None) -> ClipScript:
    """대본을 받는다. 답 모양이 틀리면 한 번 다시 묻고, 그래도 틀리면 AIError."""
    if not request.photos:
        raise AIError("글에 사진이 없어 클립을 만들 수 없어요.")
    ask = ask or get_asker()
    prompt = build_prompt(request)
    try:
        return finish(parse_answer(ask(prompt, request)), request)
    except ScriptShapeError as first:
        try:
            return finish(parse_answer(ask(retry_prompt(prompt, str(first)), request)), request)
        except ScriptShapeError as second:
            raise AIError(f"Claude가 보낸 대본이 형식에 맞지 않아 읽지 못했어요(두 번 시도). 다시 눌러 주세요. ({second})")


def get_asker() -> Asker:
    if get_settings().ai_provider == "fake":
        return fake_answer
    from app.ai import claude_code

    return lambda prompt, request: claude_code.run_text(prompt, system_prompt=SYSTEM_PROMPT)


FAKE_CONCEPTS = (
    ("사진으로 먼저 보기", "가장 눈길 가는 사진부터 거꾸로 훑고 마지막에 가게 이름", "이 장면 보고 바로 감"),
    ("가기 전 체크리스트", "가기 전에 알아 둘 것을 하나씩 짚기", "가기 전에 저장해 두세요"),
    ("이런 날 가세요", "어떤 날, 누구와 가면 좋은지 상황으로 보여 주기", "이런 날엔 여기"),
)


def fake_plan(request: ScriptRequest) -> dict:
    """가짜 기획 3개. 고른 기획이 있으면 0번에 두고, 피할 이름이 있으면 다른 이름(번호를 붙임)으로."""
    round_no = len(request.avoid) // PLAN_CONCEPTS + 1
    concepts = [{"title": title if round_no == 1 else f"{title} {round_no}", "idea": idea, "hook": hook}
                for title, idea, hook in FAKE_CONCEPTS]
    if request.concept:
        title, idea, hook = request.concept
        concepts = [{"title": title, "idea": idea, "hook": hook},
                    *[c for c in concepts if c["title"] != title][: PLAN_CONCEPTS - 1]]
    name = request.store_name or "이곳"
    return {"understanding": f"{name}: 사진이 많은 글이라 눈으로 먼저 보여 주기 좋은 곳(가짜 제공자)",
            "concepts": concepts, "chosen": 0, "why": "사진이 가장 강한 재료라서(가짜 제공자)"}


def fake_answer(prompt: str, request: ScriptRequest) -> str:
    """가짜 제공자: Claude 없이 글로 정해진 대본(JSON 글자)을 만든다. 스타일마다 장면 수·길이·자막 모양을 다르게.

    기획처럼 보이게 사진은 글 순서가 아니라 거꾸로(마지막 사진부터) 쓴다(시험이 '글 순서 그대로가 아님'을 확인).
    """
    photos = list(reversed(request.photos)) or [PhotoInfo(position=1)]
    name = request.store_name or "이곳"
    plan = fake_plan(request)
    hook = plan["concepts"][plan["chosen"]]["hook"]
    pick = lambda i: photos[i % len(photos)].position  # noqa: E731
    lines = [p.note or p.caption for p in photos[1:]] or []
    if request.style == "shorts":
        bodies = ["이 비주얼\n==실화?==", "보자마자\n==저장==", "누구랑 와도\n좋은 곳", "분위기까지\n==완벽==",
                  "재방문\n==무조건=="]
        scenes = [{"photo": pick(0), "text": f"{hook}\n==여기==", "seconds": 2.5}]
        scenes += [{"photo": pick(i + 1), "text": (lines[i] if i < len(lines) and lines[i] else bodies[i % len(bodies)]),
                    "seconds": 2.2} for i in range(6)]
        scenes.append({"photo": pick(len(scenes)), "text": request.store_label or name, "seconds": 2.5})
    elif request.style == "info":
        infos = ["가기 전에 ==이것==부터", "사진 찍기 ==좋은== 자리", "자리도 넉넉하고 깔끔해요", "누구와 와도 ==좋아요=="]
        scenes = [{"photo": pick(0), "text": hook, "seconds": 3.5}]
        scenes += [{"photo": pick(i + 1), "text": (lines[i] if i < len(lines) and lines[i] else infos[i % len(infos)]),
                    "seconds": 3.5} for i in range(4)]
        scenes.append({"photo": pick(len(scenes)), "text": request.store_label or name, "seconds": 4})
    else:
        scenes = [{"photo": photos[0].position, "text": hook, "seconds": 3.5}]
        for photo in photos[1:5]:
            line = photo.note or photo.caption or "분위기가 먼저 반겨 주는 곳"
            scenes.append({"photo": photo.position, "text": line, "seconds": 4})
        while len(scenes) < limits.AI_SCENES_MIN - 1:
            scenes.append({"photo": photos[len(scenes) % len(photos)].position, "text": "또 가고 싶은 곳", "seconds": 4})
        scenes.append({"photo": photos[0].position, "text": request.store_label or name, "seconds": 4})
    answer = {
        "plan": plan,
        "scenes": scenes,
        "caption": f"{name}, {plan['concepts'][plan['chosen']]['title']}로 담아 봤어요. 자세한 이야기는 블로그에 적어 두었어요.",
        "hashtags": [name.replace(" ", ""), *(request.area.split() if request.area else []), "맛집", "후기"],
    }
    if request.style == "info":
        answer["headline"] = f"{request.area.split()[-1] if request.area else ''} ==맛집== {name}".strip()
    return json.dumps(answer, ensure_ascii=False)
