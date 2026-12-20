"""대본 만들기: 글 본문·가게 정보·사진 목록 → 장면 표, 설명글, 해시태그(docs/tasks/clips.md '흐름' 2번).

Claude에게는 JSON 하나만 달라고 한다. 모양이 틀리면 한 번 다시 묻고, 그래도 틀리면 실패로 닫는다.
AI_PROVIDER=fake(테스트·임시 앱)면 Claude를 부르지 않고 글로 정해진 대본을 만든다.
스타일(기본·쇼츠 자막형·정보형)마다 말투·자막 길이·장면 수·강조 표시·(정보형) 위 제목을 다르게 요구한다(docs/tasks/clips.md '스타일').

3단계(docs/tasks/clips.md '기획'): 글을 요약하지 않는다. Claude를 숏폼 기획·편집자로 세우고 글은 재료로만 쓰게 한다.
지시문 안에서 이해 → 기획안 3개 → 하나 골라 대본 순서로 생각하게 하고, 그 생각을 답의 plan에 받아 저장한다.
사용자가 고른 기획(ScriptRequest.concept)이나 이미 본 기획 이름(avoid)을 지시문에 넣어 다시 만들 수 있다.

4단계(docs/tasks/clips.md '담백하게'): 기획은 구성·순서에서 드러내고 말은 담백하게. 유행어·과장·의문형 훅·숫자 세기를
쓰지 않게 하고(TONE_RULES), 자막은 한 흐름의 말을 여러 장면에 나눠 이어 말하듯 쓰게 한다.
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
    "기획은 구성과 순서로 드러내고, 말은 과장 없이 담백하게 씁니다. "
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

# 쓰지 않는 말(4단계, 2026-12-04 사용자 의견 "너무 과장스러워"). 지시문에 예로 넣고 테스트가 들어 있는지 본다
BANNED_WORDS = ("POV", "실화", "미쳤다", "보스", "역대급", "한 판", "찐", "무조건", "레전드")
ANGLE_EXAMPLES = ("누구와 가기 좋은지", "공간 둘러보기", "하루 코스", "가기 전에 알아 둘 것", "이 계절에 가기 좋은 이유",
                  "메뉴 하나 자세히")
TONE_RULES = f"""[말투] 어느 스타일이든 지킵니다.
- 기획은 구성과 순서에서 드러나고, 말은 담백하게 씁니다. 글쓴이가 블로그에 쓰는 정도로 차분하게, 혼잣말이나 관찰하듯("~해서", "~인데", "~보다") 씁니다. 들뜬 말투가 아닙니다.
- 쓰지 않는 것: 유행어·밈({", ".join(BANNED_WORDS)} 같은 말), 과장("최고", "완벽" 같은 단정), 의문형 낚시 훅("~가 몇 개?", "이게 말이 돼?"), 하나·둘·셋처럼 숫자를 세며 넘기는 연출, 느낌표.
- 훅은 구체적인 사실이나 장면을 담담한 평서문으로 씁니다(예: "트리가 네 군데 있는 카페"). 물음표로 끝내지 않습니다.
- 자막은 장면마다 끊긴 문구를 늘어놓지 말고, 한 흐름의 말을 여러 장면에 나눠 이어 말하듯 씁니다. 예: "입구부터 트리가 있어서" → "안쪽으로 들어갈수록" → "조금씩 더 반짝여요". 장면 하나 자막은 짧게(한 줄 위주, 길어도 두 줄).
- 설명글(caption)도 같은 말투로 씁니다."""

# ---------- 해설형 자막 품질(7단계, docs/tasks/clips.md '자막 품질'). 나중에 고치기 쉽게 숫자·문구를 여기 모은다 ----------
STORY_CHUNK_SYLLABLES = 10  # 자막 덩어리 하나(한 호흡) 한글 음절 안팎. 서버는 scenes.CHUNK_SYLLABLES_LONG을 넘으면 다시 나눈다
STORY_KEYWORDS = (2, limits.KEYWORDS_MAX)  # 영상 전체 핵심어(==) 수(12-08 '추가 7': 2~4개)
STORY_HOOK_SYLLABLES = (12, 16)  # 첫 문장(2초 안) 한글 음절
STORY_NAME_SECONDS = (2, 7)  # 가게 이름을 말로 한 번 말할 때(초)
STORY_MENUS = (2, 5)  # 본문에서 다룰 메뉴(또는 볼거리) 수
STORY_SECONDS = (20, 30)  # 보통 길이(최대는 scenes.STYLES의 total_max)
STORY_HOOKS = (  # 실제 쇼츠 22편의 첫 문장 유형(docs/tasks/clips.md '레퍼런스'). 사실만
    "가격·가성비(예: 만 원에 이 구성이요)", "내 추천(예: 청주에서 제일 자주 가는 빵집)", "유명세·화제(글에 있을 때만)",
    "수고·거리(예: 한 시간 줄 서서 먹은)", "신상·발견(예: 이번 주에 문 연)", "궁금증 질문(예: 트리가 네 군데 있는 카페, 가 보셨어요?)",
    "현장 감탄(예: 문 열자마자 버터 냄새가)", "눈 끄는 그림 + 소리 말(예: 바삭, 이 소리 들리세요?)",
)
STORY_CLICHES = ("분위기 좋아요", "강추", "꼭 가 보세요", "맛있어요(만으로 끝나는 말)", "인생 ○○", "가성비 최고", "재방문 의사")
STORY_CHUNK_GOOD = "창가 쪽 자리부터 / 보면 / 햇빛이 길게 / 들어와요"
STORY_CHUNK_BAD = "창가 쪽 / 자리부터 보면 햇빛이 / 길게 들어와요"
STORY_EXAMPLE = [  # 좋은 해설 예(가짜 가게). 사실은 늘 글·가게 정보·사진 메모에서만. 문장 끝(요·다·죠)에는 마침표
    "소금빵이 하루 / 세 번 나온대요.",
    "오전 11시에 / 맞춰 갔더니",
    "버터 향이 / 문 앞까지 나더라고요.",
    "==소금빵==은 / 3200원인데",
    "겉은 얇게 / 바삭하고 속은 버터가 / 고여 있어요.",
    "커피 없이도 / 하나 금방 비웠어요.",
    "빵 좋아하시면 / 오전에 한번 가 보세요.",
]
STORY_ORDER = """[쓰는 순서] 장면을 바로 쓰지 말고 속으로 세 단계를 거칩니다.
① 이야기 한 편을 먼저 씁니다: 왜 여기 갔는지 → 무엇이 좋았는지(메뉴·둘러본 순서대로) → 그래서 추천하는 한마디. 장면마다 사실 하나씩 던져 놓는 나열이 아니라, 앞 문장이 다음 문장의 이유나 이어짐이 되는 한 편의 말입니다.
② 그 이야기를 장면 구간으로 나눕니다(문장 중간에서 끊어도 되는 규칙은 그대로).
③ 구간을 이어 소리 내 읽어 본다고 생각하고, 어색한 곳(같은 어미 반복, 읽기 어려운 낱말)을 한 번 다듬은 뒤 답합니다."""
STORY_TEXT_RULES = f"""- 자막 끊기: 가운데 장면 text 안에서 자막이 바뀔 자리를 " / "로 표시합니다. 덩어리 하나 = 말할 때 한 호흡, 뜻이 이어지는 단위(1~3낱말, 한글 {STORY_CHUNK_SYLLABLES}음절 안팎). 조사·어미는 앞 낱말에 붙이고, 꾸미는 말과 꾸밈 받는 말은 가르지 않습니다. 좋은 예: "{STORY_CHUNK_GOOD}" / 나쁜 예: "{STORY_CHUNK_BAD}". "/"는 화면에 나오지 않습니다.
- 핵심어: 영상 전체에서 {STORY_KEYWORDS[0]}~{STORY_KEYWORDS[1]}개만 ==낱말== 처럼 감쌉니다. 가격·숫자·메뉴 이름 한 낱말만 고르고(예: ==3200원==, ==소금빵==), 한 덩어리에 하나까지. 꾸미려고 감싸지 않습니다.
- 말맛: 문장마다 구체적인 것 하나(숫자, 메뉴 이름, 직접 본 것, 사진 메모의 감상)를 담습니다. 뻔한 말({", ".join(STORY_CLICHES)})로 채우지 않습니다. 말끝이 '~요' 하나로만 반복되지 않게 '~더라고요', '~인데', '~거든요', '~했어요'처럼 자연스럽게 섞습니다.
- 이어 말하기: "~고요", "~했고", "~있어서", "~는데" 같은 연결어미가 연달아 두 번 넘게 이어지지 않게 합니다. 두 번 이어졌으면 문장을 끝맺고 새 문장으로 시작합니다. 앞뒤 문장은 '그래서', '덕분에', '그중에서도'처럼 이유·순서가 보이게 이어 말합니다.
- 소리 내 읽기: 소리 내 읽기 어색한 낱말(외래어를 붙인 말, 줄임말, 한자어 나열 — 예: 레이스보)은 쉬운 말로 풀어 씁니다(예: "레이스 천을 덮은 상").
- 문장 끝 부호: 문장이 끝나는 구간(요·다·죠로 끝남)의 맨 끝에는 마침표(.)를 붙입니다(첫 문장 훅은 유형에 따라 물음표도 됩니다). 목소리가 이 부호에서 숨을 쉬고 문장을 끊어 읽습니다. 문장 중간 구간에는 붙이지 않고, 느낌표는 쓰지 않습니다.
- 좋은 해설 예(다른 가게입니다. 말투와 끊는 모양만 보고, 사실은 재료에서만 가져옵니다): {" → ".join(f'"{line}"' for line in STORY_EXAMPLE)}"""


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
    media: tuple[limits.MediaRef, ...] = ()  # 직접 올린 소재(변환을 마친 것만). 지시문에는 '소재N'과 메모로 보인다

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


def request_for(post, style: str = "basic", plan_request: dict | None = None, media=()) -> ScriptRequest:
    """글을 대본 입력으로 바꾼다(사진은 보내지 않는다. 사진별 메모·설명만).

    plan_request: API가 clips.plan['request']에 남긴 값({"concept": {...}} 또는 {"avoid": [...]}).
    media: 클립에 직접 올린 소재(clip_media 줄들). 변환을 마친 것만 대본 재료가 된다(AI는 영상을 못 보니 메모로 고른다).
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
        media=tuple(media_refs(media)),
    )


def media_refs(rows) -> list[limits.MediaRef]:
    """clip_media 줄(또는 MediaRef) → 장면에 쓸 수 있는(변환을 마친) MediaRef, 올린 순서대로."""
    refs = []
    for row in rows or ():
        if isinstance(row, limits.MediaRef):
            ref = row
        else:
            ref = limits.MediaRef(id=row.id, kind=row.kind, status=row.status, seconds=float(row.seconds or 0),
                                  note=(row.note or "").strip(), has_audio=bool(row.has_audio))
        if ref.status == "ready":
            refs.append(ref)
    return refs


def media_lines(request: ScriptRequest) -> str:
    """지시문의 소재 목록. 번호(소재N)는 이 목록 순서다."""
    lines = []
    for number, ref in enumerate(request.media, start=1):
        if ref.kind == "video":
            what = f"영상 {ref.seconds:.0f}초" + (", 현장 소리 있음" if ref.has_audio else "")
        else:
            what = "세로 사진"
        lines.append(f"- 소재{number}: {what} / 메모: {ref.note or '(메모 없음)'}")
    return "\n".join(lines)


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
        intro = (f"실제 유튜브 쇼츠처럼 사진이 화면을 꽉 채우고 컷이 효과 없이 바로 넘어가는 세로 영상"
                 f"({rules.total_min:g}~{rules.total_max:g}초)입니다. 화면 가운데 아래에 작은 자막이 이어 말하듯 나옵니다.")
        tone = ("이 스타일의 결은 가볍게 둘러보는 흐름입니다. 컷은 2~3초로 넘어가지만 말은 서두르지 않고, "
                "한 문장을 두세 장면에 걸쳐 이어 말합니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. 첫 장면(훅): 고른 기획의 hook을 담담한 평서문 한 줄로({rules.first_text_max}자 안쪽).
3. 가운데 장면: 자막은 한 줄 12자 안팎, 길어도 두 줄({rules.text_max}자 안쪽). 한 문장을 두세 장면에 나눠 이어지게 씁니다([말투]의 예처럼).
4. 강조 표시(==낱말==)나 색은 쓰지 않습니다. top_title: 영상 내내 위에 고정되는 제목. small은 작은 한 줄(16자 안팎, 기획의 느낌을 담은 말), big은 큰 제목(두 줄까지, 줄마다 12자 안팎, 줄 바꿈은 \\n). 고른 기획에서 나오고 사실은 6번 규칙대로. 물음표·느낌표 없이.
5. {outro} 길이는 {seconds}. 대부분 2~3초로."""
        example = example.replace('"scenes"', '"top_title": {{"small": "작은 줄", "big": "큰 제목 첫 줄\\n둘째 줄"}}, "scenes"', 1)
    elif request.style == "story":
        intro = (f"목소리가 처음부터 끝까지 한 흐름으로 설명하는 세로 영상(보통 {STORY_SECONDS[0]}~{STORY_SECONDS[1]}초, "
                 f"최대 {rules.total_max:g}초)입니다. 목소리는 글쓴이가 나중에 CapCut의 '텍스트 음성 변환'으로 장면 자막을 읽혀 붙입니다. "
                 "가게 이름 카드나 정보 카드는 없습니다. 모든 장면이 사진(또는 직접 찍은 영상) 위에 해설이 1~3낱말씩 자막으로 나옵니다.")
        tone = ("이 스타일의 결은 옆 사람에게 차분히 설명해 주는 해설입니다. 장면 자막을 이어 읽으면 하나의 자연스러운 "
                "말이 되어야 합니다(쓰는 글이 아니라 말하는 문장).")
        recommended = first_scene_photo(request)
        first_hint = f" 서버가 메모·글 위치로 본 추천: 사진{recommended}(더 알맞은 음식 사진이 있으면 그것을)." if recommended else ""
        body = f"""{STORY_ORDER}
1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 text는 그 장면 동안 읽을 해설 한 구간입니다. 모든 장면의 text를 순서대로 이으면 하나의 해설이 됩니다. 구간은 문장 중간에서 끊어도 됩니다(예: "입구부터 트리가 있어서" → "안쪽으로 들어갈수록 더 반짝여요").
2. {FIRST_SCENE_RULE}{first_hint} text는 2초 안에 끝나는 첫 문장(한글 {STORY_HOOK_SYLLABLES[0]}~{STORY_HOOK_SYLLABLES[1]}음절), 고른 기획의 hook을 아래 유형 하나로: {"; ".join(STORY_HOOKS)}. 재료에 있는 사실만 쓰고, 낚시성 과장은 안 됩니다. [말투]의 물음표 금지는 이 첫 문장에만 예외입니다.
3. 가게 이름: {STORY_NAME_SECONDS[0]}~{STORY_NAME_SECONDS[1]}초 사이(둘째나 셋째 장면) 해설에서 한 번 말합니다(예: "여기는 청주 ○○인데요"). 그 뒤로는 되풀이하지 않습니다. 말투는 해요체 중심으로, 감탄은 짧게 한두 번만 한 흐름 안에서 씁니다.
4. 가운데 장면: 메뉴를 먹은 순서나 둘러본 순서대로 {STORY_MENUS[0]}~{STORY_MENUS[1]}가지. 메뉴마다 1~2문장, "이름 → 맛·식감 하나"(예: "소금빵은 / 겉이 얇게 바삭해요"). 가격·숫자는 글에 있는 그대로 메뉴와 붙여서, 가격은 앞쪽에서 말합니다. 글에 아쉬운 점이 있으면 솔직하게 하나까지만. 구간마다 한글 8~20음절({rules.text_max}자 안쪽, 한 줄, " / " 표시는 세지 않음)이고, 그 구간 말에 맞는 사진(또는 직접 찍은 소재)을 고릅니다.
5. 마지막 장면: 추천 한 문장으로 끝냅니다(질문으로 맺지 않습니다). 사진은 첫 장면과 같은 사진(서버가 맞춥니다). 이 뒤에 영상이 "자세한 후기는 블로그에서" 끝 카드를 따로 붙이니, 주소·영업시간·"자세한 건 블로그에" 같은 안내는 영상에서 말하지 않습니다.
6. 해설 전체는 한글 약 {round(STORY_SECONDS[0] * limits.SYLLABLES_PER_SECOND)}~{round(STORY_SECONDS[1] * limits.SYLLABLES_PER_SECOND)}음절(초당 {limits.SYLLABLES_PER_SECOND:g}음절로 읽어 {STORY_SECONDS[0]}~{STORY_SECONDS[1]}초). 장면 길이는 서버가 읽는 속도로 정하니 seconds는 대강 적어도 됩니다.
7. top_title: 영상 내내 위에 고정되는 제목. small은 작은 한 줄(16자 안팎, 기획의 느낌을 담은 말), big은 큰 제목(두 줄까지, 줄마다 12자 안팎, 줄 바꿈은 \\n). 고른 기획에서 나오고 사실은 재료에 있는 것만. 물음표·느낌표 없이.
{STORY_TEXT_RULES}"""
        example = example.replace('"scenes"', '"top_title": {{"small": "작은 줄", "big": "큰 제목 첫 줄\\n둘째 줄"}}, "scenes"', 1)
    elif request.style == "info":
        intro = (f"한국 맛집 정보 쇼츠처럼 위쪽에 큰 제목 띠가 내내 고정되고 가운데 사진, 아래 자막이 나오는 세로 영상"
                 f"({rules.total_min:g}~{rules.total_max:g}초)입니다.")
        tone = ("이 스타일의 결은 정보를 기획으로 묶는 것입니다. 글에 있는 정보를 나열하지 말고 하나의 틀로 묶습니다"
                "(예: '가기 전에 알아 둘 것', '이런 날 가기 좋은 이유', 'OO와 OO 중 고르기'). 위 제목(headline)도 고른 기획에서 나옵니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. headline: 영상 내내 위에 고정되는 큰 제목 한 줄. 고른 기획을 한눈에 보여 주는 말로(14자 안팎, {limits.HEADLINE_MAX}자 안쪽). 가장 중요한 낱말 하나를 ==낱말== 처럼 감싸면 강조 색으로 나옵니다.
3. 가운데 장면: 고른 기획의 틀을 따라 장면마다 정보 하나와 그 근거를 차분하게. 한 줄 {limits.TEXT_LINE}자 안팎, 최대 2줄({rules.text_max - 2}자 안쪽). 자막에는 강조 표시를 쓰지 않습니다.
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
    if style in ("shorts", "story"):
        top = limits.clean_top_title(headline)  # 비면 위 제목을 그리지 않는다(예전 해설형 클립도 그대로)
    else:
        top = limits.headline_for_style(headline, style) or request.store_name
    return Look(
        style=style, headline=top,
        subline=" ".join(place.split()) if "|" in (post.title or "") else request.area,
        store_name=request.store_name, area=request.area, store_info=info,
    )


def _plan_steps(request: ScriptRequest, tone: str) -> str:
    steps = f"""[생각하는 순서] 생각은 모두 답의 plan 안에만 적고, 답은 JSON 하나만 합니다.
1. 이해(plan.understanding): 이 글에서 이 가게만의 것 한두 가지, 누구에게 좋은지, 가장 눈길을 끄는 사진이 무엇인지 생각하고 '누구에게 왜 좋은 곳인지'를 한 줄로 적습니다.
2. 기획안 {PLAN_CONCEPTS}개(plan.concepts): 서로 다른 각도로 생각합니다. 각도 예: {", ".join(ANGLE_EXAMPLES)}. 예일 뿐이니 이 글에 더 맞는 각도가 있으면 그것을 씁니다. 기획마다 title(짧은 이름, 15자 안쪽), idea(무엇을 어떤 흐름으로 보여 주는지 한 줄), hook(첫 장면 훅 문장).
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


# 첫 장면 사진 고르기(해설형): 가게 바깥·간판 사진이 '가장 먹음직스러운 사진' 자리에 골라지던 일을 막는다.
# 사진 메모·글 속 위치(그 사진 태그 바로 앞의 소제목·문장)로 점수를 매긴다. AI에게는 지시문으로, 서버는 추천 한 장만 알려 준다.
FOOD_WORDS = ("메뉴", "음식", "요리", "디저트", "커피", "라떼", "빵", "케이크", "국수", "면", "밥", "고기", "대표", "시그니처",
              "먹", "맛", "플레이팅", "한 상", "세트")
OUTSIDE_WORDS = ("외관", "간판", "입구", "바깥", "건물", "외부", "전경", "주차", "거리", "정면", "출입문", "가게 앞")
FIRST_SCENE_RULE = ("첫 장면(0초): 먹음직스러운 음식·대표 메뉴 사진(또는 영상)으로 시작합니다. 사진 메모와 글 속 위치(어느 소제목·"
                    "문장 아래에 있는 사진인지)를 보고 고르고, 가게 바깥·간판·입구·건물 사진은 첫 장면에 쓰지 않습니다"
                    "(음식 사진이 하나도 없을 때만 마지막 수단).")
_CONTEXT_CHARS = 80


def _word_score(text: str, weight: float) -> float:
    return weight * (sum(1 for w in FOOD_WORDS if w in text) - 3 * sum(1 for w in OUTSIDE_WORDS if w in text))


def first_scene_photo(request: "ScriptRequest") -> int | None:
    """첫 장면에 쓸 사진 번호(음식·대표 메뉴 우선, 바깥·간판은 피함). 믿을 만한 단서가 없으면 None.

    점수 = 그 사진 메모·설명(가중 1) + 글 속에서 [사진N] 바로 앞 80자(소제목·문장, 가중 0.5).
    1점 이상인 사진 중 가장 높은 것(같으면 번호 작은 것)만 추천한다. 바깥 말이 든 사진은 음수라 절대 추천하지 않는다.
    """
    best: tuple[float, int] | None = None
    for photo in request.photos:
        text = " ".join(part for part in (photo.note, photo.caption) if part)
        score = _word_score(text, 1.0)
        tag = f"[사진{photo.position}]"
        at = request.body.find(tag)
        if at >= 0:
            before = request.body[max(0, at - _CONTEXT_CHARS):at]
            score += _word_score(re.split(r"\[사진\d+\]", before)[-1], 0.5)  # 앞 사진의 소제목은 이 사진 것이 아니다
        if score >= 1 and (best is None or score > best[0]):
            best = (score, photo.position)
    return best[1] if best else None


MEDIA_RULE = """- 직접 찍은 소재: 글쓴이가 현장에서 직접 찍은 영상·사진입니다. 글쓴이가 쓰려고 올린 것이니 **소재는 모두 한 번 이상 장면에 씁니다**(빠뜨리면 서버가 가운데 장면에 넣습니다). 영상은 사진보다 눈길을 끌어서 훅이나 가운데 장면에 씁니다. 장면에 "photo" 대신 "media": 소재 번호를 적습니다. 당신은 영상을 볼 수 없으니 메모만 보고 고르고, 메모에 없는 장면 내용을 자막으로 지어내지 않습니다. 영상 장면은 "start"(영상 시작 위치, 초)를 적을 수 있습니다(메모에 '몇 초부터' 같은 말이 있을 때만, 없으면 0). 장면 길이는 그 영상 길이 안에서."""


def build_prompt(request: ScriptRequest) -> str:
    photo_lines = "\n".join(
        f"- 사진{p.position}: " + (" / ".join(part for part in (p.note, p.caption) if part) or "(설명 없음)")
        for p in request.photos
    )
    info_lines = "\n".join(f"- {name}: {value}" for name, value in request.store_info) or "- (적힌 정보 없음)"
    intro, tone, rules, example = _style_rules(request)
    material = "영상은 글에 있는 실제 사진에 자막과 음악만 얹습니다(목소리 해설 없음)."
    media_block = media_rule = ""
    if request.media:
        material = "영상은 글에 있는 실제 사진과 글쓴이가 직접 찍은 영상·사진에 자막과 소리만 얹습니다(목소리 해설 없음)."
        media_block = f"[직접 찍은 소재: 번호와 사용자가 적은 메모]\n{media_lines(request)}\n"
        media_rule = MEDIA_RULE + "\n"
        example = example.replace('"scenes": [{"photo": 1, "text": "자막", "seconds": 3.5}]',
                                  '"scenes": [{"media": 1, "start": 0, "text": "자막", "seconds": 3}, '
                                  '{"photo": 1, "text": "자막", "seconds": 3.5}]')
    return f"""내 블로그 후기 글을 재료로 삼아 네이버 클립·유튜브 쇼츠·인스타 릴스에 올릴 세로 짧은 영상을 기획하고 대본을 써 주세요.
글을 줄여 옮기는 영상이 아니라, 이 글을 읽은 숏폼 기획자가 자기 생각으로 만든 영상이어야 합니다.
{intro} {material}

[재료]
[가게 이름] {request.store_name or "(없음)"}
[지역] {request.area or "(없음)"}
[가게 정보 블록: 여기 적힌 값은 사실로 씁니다]
{info_lines}
[글 제목] {request.title or "(없음)"}
[사진 목록: 번호와 사용자가 적은 설명]
{photo_lines}
{media_block}[글 본문]
{request.body or "(본문 없음)"}

{_plan_steps(request, tone)}

{TONE_RULES}

[대본 규칙]
- 흐름은 고른 기획이 이끕니다: 훅 → 근거·전개 → 마무리 한마디 → 가게 이름·지역.
- 글 순서를 따르지 않아도 됩니다. 기획에 안 맞는 내용은 뺍니다. 사진도 기획에 맞게 고르고, 같은 사진을 다시 써도 됩니다.
{media_rule}- 자막은 당신의 말로 씁니다. 글 문장을 줄여 옮기지 않습니다(특히 훅). 느낌·의견·추천 대상은 자유롭게 쓰되 [말투]대로 담백하게.
- 훅은 이 가게에만 맞는 구체적인 말로 씁니다. 다른 가게에 그대로 붙여도 말이 되는 훅(예: "여기 꼭 가 보세요")은 쓰지 않습니다.
{rules}
6. 사실은 그대로 지킵니다: 가격·메뉴 이름·영업시간·위치·무료 주차 같은 조건은 글 본문·가게 정보 블록·사진 설명에 있는 것만 씁니다. 없는 메뉴·가격·순위·숫자를 지어내지 않습니다(느낌과 의견은 당신의 말이어도 됩니다).
7. 이모지는 쓰지 않습니다(영상 글꼴에 없음).
8. caption: 올릴 때 설명란 맨 위에 둘 한 줄 요약(고른 기획에 맞춘 당신의 말 한 문장, 80자 안쪽, 사실은 6번 규칙대로). 글에 대표 메뉴 가격이 있으면 둘째 줄에 '메뉴 이름 가격'만(예: 소금빵 3,200원). 가게 이름·위치·'블로그에' 안내는 앱이 붙이니 쓰지 않고, 이모지도 쓰지 않습니다. hashtags: 해시태그 5~{limits.HASHTAGS_MAX}개('#' 없이, 띄어쓰기 없이).

[답 형식] 아래 모양의 JSON 하나만 답합니다(plan을 먼저 채웁니다). 설명이나 코드 블록 표시는 붙이지 않습니다.
{example}
"""


def retry_prompt(prompt: str, problem: str, style: str | None = None) -> str:
    extra = ""
    if style == "story":  # 해설형: 너무 길었으면 숫자로 짧게 쓰라고 다시 지시한다
        rules = limits.spec("story")
        extra = (
            f" 장면은 {rules.scenes_max}개 이하, 장면 글 한 구간은 {rules.text_max}자 이하(8~20음절)로 더 짧게 쓰고,"
            f" 전체 장면이 {rules.scenes_max}개를 넘지 않게 해 주세요."
        )
    return (
        prompt
        + f"\n[다시 요청] 앞의 답은 형식이 맞지 않았어요({problem}).{extra} 위 [답 형식]의 JSON 하나만 다시 답해 주세요."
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
            seconds = float(scene.get("seconds"))
            if scene.get("media") is not None:  # 직접 찍은 소재(소재 번호). 시작 위치는 틀려도 0으로
                media = int(scene.get("media"))
                try:
                    start = float(scene.get("start") or 0)
                except (TypeError, ValueError):
                    start = 0.0
                cleaned.append({"media": media, "start": start, "photo": None, "text": text_value, "seconds": seconds})
                continue
            photo = int(scene.get("photo"))
        except (TypeError, ValueError):
            raise ScriptShapeError(f"{index}번째 장면의 photo(또는 media)·seconds가 숫자가 아님")
        cleaned.append({"photo": photo, "text": text_value, "seconds": seconds})
    caption = data.get("caption")
    hashtags = data.get("hashtags")
    if not isinstance(caption, str):
        raise ScriptShapeError("caption이 글자가 아님")
    if not isinstance(hashtags, list):
        raise ScriptShapeError("hashtags가 목록이 아님")
    headline = data.get("headline")
    top = data.get("top_title")  # 쇼츠 자막형 위 제목 {small, big}(없거나 모양이 틀리면 비움: 다시 묻지 않는다)
    top_title = ""
    if isinstance(top, dict):
        small, big = top.get("small"), top.get("big")
        top_title = "\n".join([small if isinstance(small, str) else "", big if isinstance(big, str) else ""])
    return {"scenes": cleaned, "caption": caption, "hashtags": hashtags,
            "headline": headline if isinstance(headline, str) else "", "top_title": top_title,
            "plan": parse_plan(data.get("plan"))}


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
    if request.style == "info":  # 정보형 위 제목. 빠지면 가게 이름
        headline = limits.clean_headline(data.get("headline") or "") or limits.clean_headline(request.store_name)
    elif request.style in ("shorts", "story"):  # 쇼츠 자막형·해설형 위 고정 제목(작은 줄\n큰 줄). 빠지면 없음(영상에 안 그림)
        headline = limits.clean_top_title(data.get("top_title") or "")
    try:
        scenes = limits.normalize_ai_scenes(data["scenes"], len(request.photos), request.store_label, request.style,
                                            request.media)
    except limits.SceneFitError as error:  # 해설형: 자르지 않고는 못 맞춤 → write_script가 한 번 다시 묻는다
        raise ScriptShapeError(str(error))
    return ClipScript(
        scenes=scenes,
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
            return finish(parse_answer(ask(retry_prompt(prompt, str(first), request.style), request)), request)
        except ScriptShapeError as second:
            if limits.TOO_LONG_HEAD in str(second):  # 누구나 보는 첫 문장이 '줄이세요' 안내가 되게
                raise AIError(f"{limits.TOO_LONG_HEAD} ({str(second).replace(limits.TOO_LONG_HEAD, '').strip()})")
            raise AIError(f"Claude가 보낸 대본이 형식에 맞지 않아 읽지 못했어요(두 번 시도). 다시 눌러 주세요. ({second})")


def get_asker() -> Asker:
    if get_settings().ai_provider == "fake":
        return fake_answer
    from app.ai import claude_code

    return lambda prompt, request: claude_code.run_text(prompt, system_prompt=SYSTEM_PROMPT)


FAKE_CONCEPTS = (
    ("공간 둘러보기", "가장 눈길 가는 자리부터 거꾸로 둘러보고 마지막에 가게 이름", "사진이 많이 남는 곳"),
    ("가기 전에 알아 둘 것", "가기 전에 알아 둘 것을 하나씩 짚기", "가기 전에 알아 두면 좋은 것"),
    ("누구와 가기 좋은지", "어떤 날, 누구와 가면 좋은지 보여 주기", "조용히 이야기 나누기 좋은 곳"),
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
    if request.style == "story":
        lines_story = [f"여기는 / {name}인데요", "창가 쪽 자리부터 / 보면", "햇빛이 길게 / 들어와서", "==대표 메뉴==는 / 겉이 바삭하고",
                       "속은 / 촉촉한 편이에요", "자리 사이도 / 넉넉해서", "오래 앉아 있기 / 편했어요"]
        scenes = [{"photo": pick(0), "text": hook, "seconds": 2}]
        scenes += [{"photo": pick(i + 1), "text": line, "seconds": 2} for i, line in enumerate(lines_story)]
        scenes.append({"photo": pick(0), "text": "천천히 쉬어 가기 / 좋은 곳이에요", "seconds": 2})
    elif request.style == "shorts":
        bodies = ["들어서자마자", "창가 자리가 먼저 보여서", "천천히 둘러보게 돼요", "자리 사이가 넉넉한 편이라",
                  "오래 앉아 있기 좋았어요"]
        scenes = [{"photo": pick(0), "text": hook, "seconds": 2.5}]
        scenes += [{"photo": pick(i + 1), "text": (lines[i] if i < len(lines) and lines[i] else bodies[i % len(bodies)]),
                    "seconds": 2.2} for i in range(6)]
        scenes.append({"photo": pick(len(scenes)), "text": request.store_label or name, "seconds": 2.5})
    elif request.style == "info":
        infos = ["가기 전에 이것부터", "사진 찍기 좋은 자리", "자리도 넉넉하고 깔끔해요", "누구와 와도 편한 곳"]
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
    for offset, ref in enumerate(request.media[:2]):  # 직접 찍은 소재가 있으면 첫 장면 다음에 쓴다
        if 1 + offset < len(scenes) - 1:
            scenes[1 + offset] = {"media": offset + 1, "start": 0, "text": scenes[1 + offset]["text"],
                                  "seconds": scenes[1 + offset]["seconds"]}
    answer = {
        "plan": plan,
        "scenes": scenes,
        "caption": f"{name}, {plan['concepts'][plan['chosen']]['title']}로 담아 봤어요",
        "hashtags": [name.replace(" ", ""), *(request.area.split() if request.area else []), "맛집", "후기"],
    }
    if request.style == "info":
        answer["headline"] = f"{request.area.split()[-1] if request.area else ''} ==맛집== {name}".strip()
    elif request.style in ("shorts", "story"):
        answer["top_title"] = {"small": "천천히 둘러보기 좋은 곳",
                               "big": f"{request.area.split()[-1] if request.area else ''} {name}".strip()}
    return json.dumps(answer, ensure_ascii=False)
