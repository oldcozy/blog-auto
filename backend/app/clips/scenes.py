"""장면 표 상한과 맞추기. 대본(AI 답)은 서버가 고쳐서 맞추고, 화면에서 고친 것은 상한을 넘으면 거절한다(api.py).

장면 하나: {"photo": 사진 번호(글의 [사진N], 1부터), "text": 자막, "seconds": 길이(초)}.
직접 올린 소재(5단계)를 쓰는 장면은 "photo" 대신 {"media": clip_media.id, "start": 영상 시작 초}(사진 소재는 start 0).
나중에 인트로·아우트로처럼 사진도 소재도 아닌 장면이 생기면 같은 자리에 다른 키(예: "kind")를 더한다(scene_source).
첫 장면은 멈추게 하는 한 문장(크게), 마지막 장면은 가게 이름·지역(+ 영상이 '자세한 후기는 블로그에서'를 붙인다).

자막 표시(2026-12-04, 스타일): `==단어==`는 강조 색(블로그 본문과 같은 꼴). 정보형만 남기고, 기본·쇼츠 자막형은
표시를 지우고 그린다(4단계: 실제 쇼츠는 강조 색이 없다). 글자 수 상한은 `==` 표시를 빼고 센다.
위 고정 제목(clips.headline): 정보형은 한 줄, 쇼츠 자막형은 '작은 줄\n큰 줄(두 줄까지)'(top_title_parts).
"""

import re
from dataclasses import dataclass

from app import models
from app.ai.base import clip as clip_text

# 화면에서 고칠 때(그리고 영상 만들기 직전). 스타일과 상관없이 같다
SCENES_MAX = 10
SECONDS_MIN = 1.5
SECONDS_MAX = 8.0
TOTAL_MAX = 60.0
# 자막: 한 줄 16자 안팎, 최대 2줄(쇼츠 자막형도 2줄). 줄은 영상이 글자 폭에 맞춰 나눈다(직접 줄을 바꾸면 그대로)
TEXT_LINE = 16
TEXT_MAX = 34
LINES_MAX = 3  # 화면에서 고칠 때 살리는 줄 수(예전 숏폼 자막형의 구절 수). 기본·정보형 영상은 2줄로 다시 맞춘다
HEADLINE_MAX = 20  # 정보형 위 제목(표시 빼고)
TOP_SMALL_MAX = 24  # 쇼츠 자막형 위 제목 작은 줄
TOP_BIG_MAX = 26  # 쇼츠 자막형 위 제목 큰 줄(두 줄 합쳐서, 줄 바꿈 빼고)
CAPTION_MAX = 1000
HASHTAGS_MAX = 10
HASHTAG_LEN = 30
OUTRO_TAGLINE = "자세한 후기는 블로그에서"
MARK = "=="
MARKS_PER_SCENE = 2  # 한 장면에 강조는 한두 단어만


@dataclass(frozen=True)
class StyleSpec:
    """스타일별 AI 대본 상한(서버가 맞춘다). 화면에서 고칠 때 상한은 위의 공통 값."""

    key: str
    label: str
    summary: str
    scenes_min: int
    scenes_max: int
    seconds_min: float
    seconds_max: float
    total_min: float
    total_max: float
    text_max: int  # 표시 빼고
    first_text_max: int
    lines_max: int
    marks: bool  # 강조 표시를 남기는지(기본 스타일은 지운다)


STYLES: dict[str, StyleSpec] = {
    models.CLIP_STYLE_BASIC: StyleSpec(
        models.CLIP_STYLE_BASIC, "기본", "사진이 천천히 움직이고 아래에 자막 상자", 4, 8, SECONDS_MIN, SECONDS_MAX, 20.0, 40.0,
        TEXT_MAX, TEXT_MAX - 6, 2, False,
    ),
    models.CLIP_STYLE_SHORTS: StyleSpec(
        models.CLIP_STYLE_SHORTS, "쇼츠 자막형", "꽉 찬 화면에 작은 자막이 이어 말하듯", 6, 10, 1.5, 3.0, 15.0, 30.0,
        24, 20, 2, False,
    ),
    models.CLIP_STYLE_INFO: StyleSpec(
        models.CLIP_STYLE_INFO, "정보형", "위 제목 띠 고정, 가운데 사진, 마지막에 가게 정보", 5, 8, 3.0, 4.0, 20.0, 40.0,
        TEXT_MAX, TEXT_MAX - 6, 2, True,
    ),
}
STYLE_LABELS = {key: spec.label for key, spec in STYLES.items()}

# 예전 이름(1단계 테스트·코드가 쓰던 값 = 기본 스타일)
AI_SCENES_MIN = 4  # AI 답 모양 검사(어느 스타일이든 이보다 적으면 다시 묻는다)
AI_SCENES_MAX = STYLES[models.CLIP_STYLE_BASIC].scenes_max
AI_TOTAL_MIN = STYLES[models.CLIP_STYLE_BASIC].total_min
AI_TOTAL_MAX = STYLES[models.CLIP_STYLE_BASIC].total_max


def spec(style: str | None) -> StyleSpec:
    return STYLES.get(style or "", STYLES[models.CLIP_STYLE_BASIC])


# ---------- 강조 표시(==단어==) ----------

def strip_marks(text: str) -> str:
    return str(text or "").replace(MARK, "")


def visible_len(text: str) -> int:
    return len(strip_marks(text))


def mark_spans(line: str) -> list[tuple[str, bool]]:
    """한 줄을 (글자, 강조) 조각으로. 짝이 안 맞는 표시는 지운다."""
    if line.count(MARK) % 2:
        return [(strip_marks(line), False)] if strip_marks(line) else []
    parts = line.split(MARK)
    return [(part, index % 2 == 1) for index, part in enumerate(parts) if part]


def tidy_marks(line: str, keep: int = MARKS_PER_SCENE) -> str:
    """짝이 안 맞는 표시·빈 표시를 지우고 강조는 앞쪽 keep개만 남긴다."""
    spans = mark_spans(line)
    out, used = [], 0
    for part, marked in spans:
        if marked and part.strip() and used < keep:
            out.append(f"{MARK}{part}{MARK}")
            used += 1
        else:
            out.append(part)
    return "".join(out)


def clean_scene_text(text: str, limit: int = TEXT_MAX, lines_max: int = LINES_MAX, marks: bool = True) -> str:
    """줄 바꿈은 lines_max줄까지 살리고 줄마다 띄어쓰기를 모은 뒤 (표시 빼고) limit자 안으로 자른다.

    강조 표시는 장면 전체에서 앞쪽 MARKS_PER_SCENE개만 남긴다. 너무 길어 잘라야 하면 표시를 지우고 한 줄로 자른다.
    """
    lines = [" ".join(line.split()) for line in str(text or "").replace("\r", "").split("\n")]
    lines = [line for line in lines if strip_marks(line).strip()]
    if not marks:
        lines = [strip_marks(line) for line in lines]
    if len(lines) > lines_max:  # 넘치는 줄은 마지막 줄에 붙인다
        lines = lines[: lines_max - 1] + [" ".join(lines[lines_max - 1:])]
    left = MARKS_PER_SCENE
    tidy = []
    for line in lines:
        line = tidy_marks(line, left)
        left -= line.count(MARK) // 2
        tidy.append(line)
    if sum(visible_len(line) for line in tidy) + len(tidy) - 1 <= limit:
        return "\n".join(tidy)
    return clip_text(" ".join(strip_marks(line) for line in tidy), limit)


def clean_headline(text: str) -> str:
    line = " ".join(str(text or "").replace("\n", " ").split())
    line = tidy_marks(line, 1)
    if visible_len(line) <= HEADLINE_MAX:
        return line
    return clip_text(strip_marks(line), HEADLINE_MAX)


def _one_line(text: str) -> str:
    return " ".join(strip_marks(text).replace("\n", " ").split())


def top_title_parts(text: str) -> tuple[str, list[str]]:
    """쇼츠 자막형 위 제목 → (작은 줄, 큰 줄들). 줄 바꿈이 없으면 큰 줄만(정보형에서 쓰던 값),
    있으면 첫 줄이 작은 줄(비어도 됨)이고 나머지가 큰 줄(두 줄까지)."""
    text = str(text or "").replace("\r", "")
    if "\n" not in text:
        line = _one_line(text)
        return "", [line] if line else []
    small, rest = text.split("\n", 1)
    big = [_one_line(line) for line in rest.split("\n")]
    big = [line for line in big if line]
    if len(big) > 2:
        big = [big[0], " ".join(big[1:])]
    return _one_line(small), big


def clean_top_title(text: str) -> str:
    """쇼츠 자막형 위 제목을 저장할 모양('작은 줄\n큰 줄[\n큰 줄]', 강조 표시 없음)으로. 둘 다 비면 빈 값."""
    small, big = top_title_parts(text)
    small = clip_text(small, TOP_SMALL_MAX) if len(small) > TOP_SMALL_MAX else small
    if sum(len(line) for line in big) > TOP_BIG_MAX:
        big = [clip_text(" ".join(big), TOP_BIG_MAX)]
    if not small and not big:
        return ""
    return "\n".join([small, *big]) if big else small + "\n"  # 작은 줄만 있어도 줄 바꿈을 남겨 큰 줄과 헷갈리지 않게


def headline_for_style(text: str, style: str | None) -> str:
    """위 제목을 스타일에 맞게 다듬는다. 정보형은 한 줄(쇼츠 모양이면 큰 줄만), 쇼츠는 작은 줄 + 큰 줄."""
    if style == models.CLIP_STYLE_SHORTS:
        return clean_top_title(text)
    if "\n" in str(text or ""):
        text = " ".join(top_title_parts(text)[1])
    return clean_headline(text)


# ---------- 장면 표 ----------

@dataclass(frozen=True)
class MediaRef:
    """장면이 가리킬 수 있는 직접 올린 소재(clip_media 한 줄 요약)."""

    id: int
    kind: str  # video | photo
    status: str  # queued | converting | ready | failed
    seconds: float = 0.0  # 영상 길이
    note: str = ""
    has_audio: bool = False


def scene_media(scene: dict) -> int | None:
    """장면이 직접 올린 소재를 가리키면 그 id, 글 사진이면 None."""
    media = scene.get("media")
    return media if isinstance(media, int) and not isinstance(media, bool) else None


def scene_source(scene: dict) -> tuple[str, int]:
    """('media', id) | ('photo', 번호)."""
    media = scene_media(scene)
    return ("media", media) if media is not None else ("photo", int(scene.get("photo") or 0))


def clean_start(value, media: MediaRef | None, seconds: float) -> float:
    """영상 시작 위치: 0 이상, 영상 길이를 알면 장면 길이만큼 남게(영상이 짧으면 0). 사진 소재는 0."""
    if media is None or media.kind != "video":
        return 0.0
    try:
        start = max(float(value or 0), 0.0)
    except (TypeError, ValueError):
        start = 0.0
    if media.seconds > 0:
        start = min(start, max(media.seconds - seconds, 0.0))
    return _round(start)


def total_seconds(scenes: list[dict]) -> float:
    return round(sum(float(scene.get("seconds") or 0) for scene in scenes), 2)


def _round(value: float) -> float:
    return round(value * 10) / 10


def fit_durations(seconds: list[float], low: float = AI_TOTAL_MIN, high: float = AI_TOTAL_MAX,
                  each_min: float = SECONDS_MIN, each_max: float = SECONDS_MAX) -> list[float]:
    """장면마다 each_min~each_max로 자른 뒤 전체가 low~high 밖이면 같은 비율로 늘이거나 줄인다."""
    values = [min(max(float(s), each_min), each_max) for s in seconds]
    for _ in range(4):  # 비율을 맞춘 뒤 다시 자르면 조금 어긋나므로 몇 번 되풀이한다
        total = sum(values)
        target = min(max(total, low), high)
        if abs(total - target) < 0.05:
            break
        ratio = target / total
        values = [min(max(v * ratio, each_min), each_max) for v in values]
    return [_round(v) for v in values]


def normalize_ai_scenes(raw: list, photo_count: int, store_label: str = "", style: str = models.CLIP_STYLE_BASIC,
                        media: tuple[MediaRef, ...] | list[MediaRef] = ()) -> list[dict]:
    """AI 장면 표를 계약(스타일별 상한)에 맞춘다. 모양 검사(script.parse_answer)는 끝난 상태로 받는다.

    - 사진 번호는 글에 있는 사진만(없는 번호는 아직 안 쓴 사진으로 바꾼다)
    - 소재 번호(AI에게 보인 '소재N', 1부터)는 media의 id로 바꾼다. 없는 번호면 사진 장면으로 바꾼다
    - 장면은 스타일의 최대 수까지(넘으면 앞쪽과 마지막 장면을 남긴다)
    - 자막 길이·줄 수·강조 표시, 장면 길이, 전체 길이
    - 마지막 장면에 가게 이름이 없으면 가게 이름·지역으로 바꾼다
    """
    rules = spec(style)
    scenes = [dict(scene) for scene in raw]
    if len(scenes) > rules.scenes_max:
        scenes = scenes[: rules.scenes_max - 1] + [scenes[-1]]
    used: list[int] = []
    for scene in scenes:
        number = scene.get("media")
        if isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= len(media):
            scene["media_ref"] = media[number - 1]
            continue
        photo = scene.get("photo")
        if not isinstance(photo, int) or not 1 <= photo <= photo_count:
            unused = [n for n in range(1, photo_count + 1) if n not in used]
            photo = unused[0] if unused else (len(used) % photo_count) + 1
        used.append(photo)
        scene["photo"] = photo
    for index, scene in enumerate(scenes):
        scene["text"] = clean_scene_text(
            scene.get("text") or "", rules.text_max if index else rules.first_text_max, rules.lines_max, rules.marks,
        )
    if store_label and len(scenes) > 1:
        name = store_label.split(" · ")[0]
        if name.replace(" ", "") not in strip_marks(scenes[-1]["text"]).replace(" ", ""):
            scenes[-1]["text"] = clean_scene_text(store_label, marks=False)
    durations = fit_durations(
        [float(scene.get("seconds") or 3) for scene in scenes],
        rules.total_min, rules.total_max, rules.seconds_min, rules.seconds_max,
    )
    result = []
    for scene, seconds in zip(scenes, durations):
        ref = scene.get("media_ref")
        if ref is not None:
            result.append({"media": ref.id, "start": clean_start(scene.get("start"), ref, seconds),
                           "text": scene["text"], "seconds": seconds})
        else:
            result.append({"photo": scene["photo"], "text": scene["text"], "seconds": seconds})
    return result


def clean_hashtags(tags) -> list[str]:
    result: list[str] = []
    for tag in tags or []:
        tag = "".join(str(tag).split()).lstrip("#").strip(".,")
        if tag and tag[:HASHTAG_LEN] not in result:
            result.append(tag[:HASHTAG_LEN])
    return result[:HASHTAGS_MAX]


def check_scenes(scenes: list[dict], photo_count: int, media: dict[int, MediaRef] | None = None,
                 ready: bool = False) -> str:
    """화면에서 고친 장면 표 검사. 문제가 없으면 빈 문자열, 있으면 쉬운 문구.
    media: 이 클립의 소재(id → MediaRef). ready면 소재가 모두 변환을 마쳤는지도 본다(영상 만들기 직전)."""
    media = media or {}
    if not scenes:
        return "장면이 하나도 없어요. 장면을 하나 이상 넣어 주세요."
    if len(scenes) > SCENES_MAX:
        return f"장면은 {SCENES_MAX}개까지 넣을 수 있어요."
    for index, scene in enumerate(scenes, start=1):
        media_id = scene_media(scene)
        if media_id is not None:
            ref = media.get(media_id)
            if ref is None or ref.status == models.MEDIA_FAILED:
                return f"{index}번째 장면의 영상·사진을 찾을 수 없어요. 다른 사진이나 영상으로 바꿔 주세요."
            if ready and ref.status != models.MEDIA_READY:
                return f"{index}번째 장면의 영상을 아직 바꾸는 중이에요. 변환이 끝난 뒤 영상을 만들어 주세요."
            if not SECONDS_MIN <= scene["seconds"] <= SECONDS_MAX:
                return f"{index}번째 장면 길이는 {SECONDS_MIN:g}~{SECONDS_MAX:g}초로 맞춰 주세요."
            continue
        if not 1 <= int(scene.get("photo") or 0) <= photo_count:
            return f"{index}번째 장면의 사진 번호가 글에 없어요(사진은 1~{photo_count}번)."
        if not SECONDS_MIN <= scene["seconds"] <= SECONDS_MAX:
            return f"{index}번째 장면 길이는 {SECONDS_MIN:g}~{SECONDS_MAX:g}초로 맞춰 주세요."
    if total_seconds(scenes) > TOTAL_MAX:
        return f"전체 길이가 {TOTAL_MAX:g}초를 넘어요. 장면을 줄이거나 짧게 해 주세요."
    return ""
