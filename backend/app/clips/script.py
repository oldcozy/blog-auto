"""대본 만들기: 글 본문·가게 정보·사진 목록 → 장면 표, 설명글, 해시태그(docs/tasks/clips.md '흐름' 2번).

Claude에게는 JSON 하나만 달라고 한다. 모양이 틀리면 한 번 다시 묻고, 그래도 틀리면 실패로 닫는다.
AI_PROVIDER=fake(테스트·임시 앱)면 Claude를 부르지 않고 글로 정해진 대본을 만든다.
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

    @property
    def store_label(self) -> str:
        return " · ".join(part for part in (self.store_name, self.area) if part)


@dataclass
class ClipScript:
    scenes: list[dict]
    caption: str
    hashtags: list[str] = field(default_factory=list)


class ScriptShapeError(ValueError):
    """AI 답이 약속한 JSON 모양이 아님. 메시지는 다시 물을 때 Claude에게 알려 준다."""


def request_for(post) -> ScriptRequest:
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
    )


def build_prompt(request: ScriptRequest) -> str:
    photo_lines = "\n".join(
        f"- 사진{p.position}: " + (" / ".join(part for part in (p.note, p.caption) if part) or "(설명 없음)")
        for p in request.photos
    )
    info_lines = "\n".join(f"- {name}: {value}" for name, value in request.store_info) or "- (적힌 정보 없음)"
    return f"""내 블로그 후기 글로 네이버 클립·유튜브 쇼츠·인스타 릴스에 올릴 세로 짧은 영상(20~40초)의 대본을 만들어 주세요.
영상은 글에 있는 실제 사진에 자막과 음악만 얹습니다(목소리 해설 없음).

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
1. 장면은 {limits.AI_SCENES_MIN}~{limits.AI_SCENES_MAX}개. 장면마다 쓸 사진 번호(위 목록에 있는 번호만), 자막, 길이(초)를 정합니다.
2. 첫 장면: 보는 사람이 넘기지 않고 멈추게 하는 한 문장(제목처럼 크게 나옵니다, 20자 안쪽).
3. 가운데 장면: 글에서 가장 좋았던 점을 사진과 맞춰 짧게. 자막은 한 줄 {limits.TEXT_LINE}자 안팎, 최대 2줄({limits.TEXT_MAX - 2}자 안쪽). 말투는 글과 같게.
4. 마지막 장면: 가게 이름과 지역만 짧게 적습니다(영상이 '{limits.OUTRO_TAGLINE}'를 따로 붙입니다).
5. 길이는 장면마다 {limits.SECONDS_MIN:g}~{limits.SECONDS_MAX:g}초, 모두 합해 {limits.AI_TOTAL_MIN:g}~{limits.AI_TOTAL_MAX:g}초. 자막이 길면 조금 길게.
6. 글에 없는 정보는 지어내지 않습니다. 가격·위치·영업시간은 가게 정보 블록에 적힌 값만 씁니다.
7. 이모지는 쓰지 않습니다(영상 글꼴에 없음).
8. caption: 올릴 때 쓸 설명글(2~4문장, 300자 안쪽, 글 내용만). hashtags: 해시태그 5~{limits.HASHTAGS_MAX}개('#' 없이, 띄어쓰기 없이).

[답 형식] 아래 모양의 JSON 하나만 답합니다. 설명이나 코드 블록 표시는 붙이지 않습니다.
{{"scenes": [{{"photo": 1, "text": "자막", "seconds": 3.5}}], "caption": "설명글", "hashtags": ["태그1", "태그2"]}}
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
    return {"scenes": cleaned, "caption": caption, "hashtags": hashtags}


def finish(data: dict, request: ScriptRequest) -> ClipScript:
    """모양이 맞는 답을 계약(사진 번호, 장면 수, 자막·전체 길이)에 맞춘다."""
    caption = " ".join(data["caption"].split()) if "\n" not in data["caption"] else data["caption"].strip()
    return ClipScript(
        scenes=limits.normalize_ai_scenes(data["scenes"], len(request.photos), request.store_label),
        caption=caption[: limits.CAPTION_MAX],
        hashtags=limits.clean_hashtags(data["hashtags"]),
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
    """가짜 제공자: Claude 없이 글로 정해진 대본(JSON 글자)을 만든다."""
    photos = list(request.photos) or [PhotoInfo(position=1)]
    name = request.store_name or "이곳"
    scenes = [{"photo": photos[0].position, "text": f"{name}, 여기 꼭 가 보세요", "seconds": 3.5}]
    for photo in photos[1:5]:
        line = photo.note or photo.caption or "분위기도 맛도 좋았어요"
        scenes.append({"photo": photo.position, "text": line, "seconds": 4})
    while len(scenes) < limits.AI_SCENES_MIN - 1:
        scenes.append({"photo": photos[len(scenes) % len(photos)].position, "text": "또 가고 싶은 곳", "seconds": 4})
    scenes.append({"photo": photos[-1].position, "text": request.store_label or name, "seconds": 4})
    return json.dumps(
        {
            "scenes": scenes,
            "caption": f"{name} 다녀온 후기예요. 자세한 이야기는 블로그에 적어 두었어요.",
            "hashtags": [name.replace(" ", ""), *(request.area.split() if request.area else []), "맛집", "후기"],
        },
        ensure_ascii=False,
    )
