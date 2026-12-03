"""대본 만들기: 글 본문·가게 정보·사진 목록 → 장면 표, 설명글, 해시태그(docs/tasks/clips.md '흐름' 2번).

Claude에게는 JSON 하나만 달라고 한다. 모양이 틀리면 한 번 다시 묻고, 그래도 틀리면 실패로 닫는다.
AI_PROVIDER=fake(테스트·임시 앱)면 Claude를 부르지 않고 글로 정해진 대본을 만든다.
스타일(기본·숏폼 자막형·정보형)마다 말투·자막 길이·장면 수·강조 표시·(정보형) 위 제목을 다르게 요구한다(docs/tasks/clips.md '스타일').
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

    @property
    def store_label(self) -> str:
        return " · ".join(part for part in (self.store_name, self.area) if part)


@dataclass
class ClipScript:
    scenes: list[dict]
    caption: str
    hashtags: list[str] = field(default_factory=list)
    headline: str = ""  # 정보형 위 제목(다른 스타일은 빈 값)


class ScriptShapeError(ValueError):
    """AI 답이 약속한 JSON 모양이 아님. 메시지는 다시 물을 때 Claude에게 알려 준다."""


def request_for(post, style: str = "basic") -> ScriptRequest:
    """글을 대본 입력으로 바꾼다(사진은 보내지 않는다. 사진별 메모·설명만)."""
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
    )


def _style_rules(request: ScriptRequest) -> tuple[str, str, str]:
    """(영상 소개, 스타일 규칙 1~5번, 답 형식 JSON 예)."""
    rules = limits.spec(request.style)
    seconds = f"장면마다 {rules.seconds_min:g}~{rules.seconds_max:g}초, 모두 합해 {rules.total_min:g}~{rules.total_max:g}초"
    outro = f"마지막 장면: 가게 이름과 지역만 짧게 적습니다(영상이 '{limits.OUTRO_TAGLINE}'를 따로 붙입니다)."
    example = '{{"scenes": [{{"photo": 1, "text": "자막", "seconds": 3.5}}], "caption": "설명글", "hashtags": ["태그1", "태그2"]}}'
    if request.style == "shorts":
        intro = (f"요즘 숏폼처럼 빠르게 넘어가는 세로 영상({rules.total_min:g}~{rules.total_max:g}초)입니다. "
                 "소리 없이 봐도 읽히게 크고 굵은 자막이 한 구절씩 바뀌어 나옵니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다. 같은 사진을 두 번 써도 됩니다.
2. 첫 장면(훅): 첫 1~2초에 넘기던 손을 멈추게 하는 아주 짧은 말({rules.first_text_max}자 안쪽, 두 줄까지). 예: "이 가격 실화?", "구미에서 제일 바삭함".
3. 가운데 장면: 입말로 아주 짧게. 자막 하나는 2~3구절이고 구절마다 줄을 바꿉니다(줄 하나가 화면에 한 번씩 차례로 나옵니다). 구절은 8자 안팎, 한 장면 {rules.text_max}자 안쪽. 예: "웨이팅 30분\\n그래도 ==또 감==" (JSON 글자 안의 줄 바꿈은 \\n).
4. 강조: 장면마다 가장 중요한 한두 낱말만 ==낱말== 처럼 감쌉니다(그 낱말이 노란색으로 나옵니다). 강조가 없는 장면이 있어도 됩니다.
5. {outro} 길이는 {seconds}. 컷이 빨라야 하니 대부분 2~2.5초로."""
    elif request.style == "info":
        intro = (f"한국 맛집 정보 쇼츠처럼 위쪽에 큰 제목 띠가 내내 고정되고 가운데 사진, 아래 자막이 나오는 세로 영상"
                 f"({rules.total_min:g}~{rules.total_max:g}초)입니다.")
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. headline: 영상 내내 위에 고정되는 큰 제목 한 줄(14자 안팎, {limits.HEADLINE_MAX}자 안쪽). 예: "성수동 웨이팅 맛집". 가장 중요한 낱말 하나를 ==낱말== 처럼 감싸면 강조 색으로 나옵니다.
3. 자막은 정보 위주로: 메뉴, 맛, 분위기, 가격(가격은 가게 정보 블록과 본문에 적힌 값만). 한 줄 {limits.TEXT_LINE}자 안팎, 최대 2줄({rules.text_max - 2}자 안쪽). 장면마다 핵심 낱말 하나를 ==낱말== 로 감쌀 수 있습니다. 말투는 글과 같게.
4. 첫 장면 자막: 이 가게를 한 문장으로 소개({rules.first_text_max}자 안쪽).
5. 마지막 장면: 가게 이름과 지역만 짧게 적습니다(영상이 가게 정보 카드와 '{limits.OUTRO_TAGLINE}'를 붙입니다). 길이는 {seconds}."""
        example = ('{{"headline": "위 제목", "scenes": [{{"photo": 1, "text": "자막", "seconds": 3.5}}], '
                   '"caption": "설명글", "hashtags": ["태그1", "태그2"]}}')
    else:
        intro = f"영상은 글에 있는 실제 사진에 자막과 음악만 얹습니다({rules.total_min:g}~{rules.total_max:g}초)."
        body = f"""1. 장면은 {rules.scenes_min}~{rules.scenes_max}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. 첫 장면: 보는 사람이 넘기지 않고 멈추게 하는 한 문장(제목처럼 크게 나옵니다, 20자 안쪽).
3. 가운데 장면: 글에서 가장 좋았던 점을 사진과 맞춰 짧게. 자막은 한 줄 {limits.TEXT_LINE}자 안팎, 최대 2줄({rules.text_max - 2}자 안쪽). 말투는 글과 같게.
4. {outro}
5. 길이는 {seconds}. 자막이 길면 조금 길게."""
    return intro, body, example.replace("{{", "{").replace("}}", "}")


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


def build_prompt(request: ScriptRequest) -> str:
    photo_lines = "\n".join(
        f"- 사진{p.position}: " + (" / ".join(part for part in (p.note, p.caption) if part) or "(설명 없음)")
        for p in request.photos
    )
    info_lines = "\n".join(f"- {name}: {value}" for name, value in request.store_info) or "- (적힌 정보 없음)"
    intro, rules, example = _style_rules(request)
    return f"""내 블로그 후기 글로 네이버 클립·유튜브 쇼츠·인스타 릴스에 올릴 세로 짧은 영상의 대본을 만들어 주세요.
{intro} 영상은 글에 있는 실제 사진에 자막과 음악만 얹습니다(목소리 해설 없음).

[가게 이름] {request.store_name or "(없음)"}
[지역] {request.area or "(없음)"}
[가게 정보 블록: 여기 적힌 값만 사실로 씁니다]
{info_lines}
[글 제목] {request.title or "(없음)"}
[사진 목록: 번호와 사용자가 적은 설명]
{photo_lines}
[글 본문]
{request.body or "(본문 없음)"}

[규칙]
{rules}
6. 글에 없는 정보는 지어내지 않습니다. 가격·위치·영업시간은 가게 정보 블록에 적힌 값만 씁니다.
7. 이모지는 쓰지 않습니다(영상 글꼴에 없음).
8. caption: 올릴 때 쓸 설명글(2~4문장, 300자 안쪽, 글 내용만). hashtags: 해시태그 5~{limits.HASHTAGS_MAX}개('#' 없이, 띄어쓰기 없이).

[답 형식] 아래 모양의 JSON 하나만 답합니다. 설명이나 코드 블록 표시는 붙이지 않습니다.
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
            "headline": headline if isinstance(headline, str) else ""}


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

    return lambda prompt, request: claude_code.run_text(prompt)


def fake_answer(prompt: str, request: ScriptRequest) -> str:
    """가짜 제공자: Claude 없이 글로 정해진 대본(JSON 글자)을 만든다. 스타일마다 장면 수·길이·자막 모양을 다르게."""
    photos = list(request.photos) or [PhotoInfo(position=1)]
    name = request.store_name or "이곳"
    pick = lambda i: photos[i % len(photos)].position  # noqa: E731
    lines = [p.note or p.caption for p in photos[1:]] or []
    if request.style == "shorts":
        bodies = ["이 비주얼\n==실화?==", "한 입 먹자마자\n==감탄==", "웨이팅 있어도\n그래도 감", "분위기까지\n==완벽==",
                  "재방문\n==무조건=="]
        scenes = [{"photo": pick(0), "text": f"{name}\n==여기== 꼭 가요", "seconds": 2.5}]
        scenes += [{"photo": pick(i + 1), "text": (lines[i] if i < len(lines) and lines[i] else bodies[i % len(bodies)]),
                    "seconds": 2.2} for i in range(6)]
        scenes.append({"photo": pick(len(scenes)), "text": request.store_label or name, "seconds": 2.5})
    elif request.style == "info":
        infos = ["대표 메뉴는 ==꼭== 시켜요", "겉은 바삭, 속은 ==촉촉==", "자리도 넉넉하고 깔끔해요", "포장도 ==가능==해요"]
        scenes = [{"photo": pick(0), "text": f"{request.area or '동네'} 숨은 맛집 {name}", "seconds": 3.5}]
        scenes += [{"photo": pick(i + 1), "text": (lines[i] if i < len(lines) and lines[i] else infos[i % len(infos)]),
                    "seconds": 3.5} for i in range(4)]
        scenes.append({"photo": pick(len(scenes)), "text": request.store_label or name, "seconds": 4})
    else:
        scenes = [{"photo": photos[0].position, "text": f"{name}, 여기 꼭 가 보세요", "seconds": 3.5}]
        for photo in photos[1:5]:
            line = photo.note or photo.caption or "분위기도 맛도 좋았어요"
            scenes.append({"photo": photo.position, "text": line, "seconds": 4})
        while len(scenes) < limits.AI_SCENES_MIN - 1:
            scenes.append({"photo": photos[len(scenes) % len(photos)].position, "text": "또 가고 싶은 곳", "seconds": 4})
        scenes.append({"photo": photos[-1].position, "text": request.store_label or name, "seconds": 4})
    answer = {
        "scenes": scenes,
        "caption": f"{name} 다녀온 후기예요. 자세한 이야기는 블로그에 적어 두었어요.",
        "hashtags": [name.replace(" ", ""), *(request.area.split() if request.area else []), "맛집", "후기"],
    }
    if request.style == "info":
        answer["headline"] = f"{request.area.split()[-1] if request.area else ''} ==맛집== {name}".strip()
    return json.dumps(answer, ensure_ascii=False)
