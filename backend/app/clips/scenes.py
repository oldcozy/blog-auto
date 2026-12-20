"""장면 표 상한과 맞추기. 대본(AI 답)은 서버가 고쳐서 맞추고, 화면에서 고친 것은 상한을 넘으면 거절한다(api.py).

장면 하나: {"photo": 사진 번호(글의 [사진N], 1부터), "text": 자막, "seconds": 길이(초)}.
직접 올린 소재(5단계)를 쓰는 장면은 "photo" 대신 {"media": clip_media.id, "start": 영상 시작 초}(사진 소재는 start 0).
나중에 인트로·아우트로처럼 사진도 소재도 아닌 장면이 생기면 같은 자리에 다른 키(예: "kind")를 더한다(scene_source).
첫 장면은 멈추게 하는 한 문장(크게), 마지막 장면은 가게 이름·지역(+ 영상이 '자세한 후기는 블로그에서'를 붙인다).

자막 표시(2026-12-04, 스타일): `==단어==`는 강조 색(블로그 본문과 같은 꼴). 정보형만 남기고, 기본·쇼츠 자막형은
표시를 지우고 그린다(4단계: 실제 쇼츠는 강조 색이 없다). 글자 수 상한은 `==` 표시를 빼고 센다.
해설형(7단계): `==핵심어==`(영상 전체 3~5개, 덩어리마다 하나까지)를 남기고, 장면 글자 안의 ` / `는 자막 덩어리를 끊는 자리다.
`/`는 영상·SRT·대본 복사 어디에도 글자로 나오지 않는다(plain_text). 숫자 사이의 `/`(예: 1/2)는 글자로 둔다.
위 고정 제목(clips.headline): 정보형은 한 줄, 쇼츠 자막형·해설형은 '작은 줄\n큰 줄(두 줄까지)'(top_title_parts).
"""

import re
from dataclasses import dataclass

from app import models
from app.ai.base import clip as clip_text

# 화면에서 고칠 때(그리고 영상 만들기 직전). 스타일과 상관없이 같다
SCENES_MAX = 16  # 해설형은 말 한 마디마다 컷이 바뀌어 장면이 많다(6단계에서 10 → 16)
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
KEYWORDS_MAX = 4  # 해설형 핵심어: 영상 전체에서(AI 대본, 7단계 '추가 7': 실제 쇼츠는 2~4개)
BREAK = "/"  # 해설형 자막 끊는 자리(7단계)
_BREAK = re.compile(r"(?<!\d)/|/(?!\d)")  # 숫자 사이(1/2)가 아닌 '/'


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
    # 해설형(6단계): 장면 자막 = 읽어 줄 해설의 한 구간. 길이는 서버가 읽는 속도로 정한다(pace_seconds)
    # 7단계: 핵심어(==)를 남긴다(그리기는 강조 색만, 크기·움직임 변화 없음)
    # 7단계 '추가 7'(실제 쇼츠 22편): 인트로·아우트로 카드 없이 먹음직스러운 첫 장면으로 시작해 같은 사진으로 끝난다. 기본 20~30초, 최대 45초
    models.CLIP_STYLE_STORY: StyleSpec(
        models.CLIP_STYLE_STORY, "해설형", "먹음직스러운 첫 장면, 말에 맞춘 짧은 자막, 첫 장면으로 끝", 7, 14, SECONDS_MIN, 3.5, 15.0,
        45.0,
        26, 26, 1, True,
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


def has_marks(text: str) -> bool:
    """짝이 맞는 강조 표시가 하나라도 있는지."""
    return any(marked and part.strip() for part, marked in mark_spans(str(text or "").replace("\n", " ")))


# ---------- 자막 끊는 자리(/, 7단계) ----------

def strip_breaks(text: str) -> str:
    """끊는 표시(/)를 띄어쓰기로 바꾸고 줄마다 띄어쓰기를 모은다(줄 바꿈은 그대로)."""
    return "\n".join(" ".join(_BREAK.sub(" ", line).split()) for line in str(text or "").replace("\r", "").split("\n"))


def has_breaks(text: str) -> bool:
    return bool(_BREAK.search(str(text or "")))


def plain_text(text: str) -> str:
    """화면·SRT·복사에 보이는 글자: 강조 표시와 끊는 표시를 뺀다(줄 바꿈은 그대로)."""
    return strip_breaks(strip_marks(text))


def tidy_breaks(line: str) -> str:
    """끊는 표시를 ' / ' 모양으로 맞추고 빈 덩어리(앞뒤·겹친 표시)를 없앤다."""
    if not has_breaks(line):
        return line
    parts = [" ".join(part.split()) for part in _BREAK.split(line)]
    return " / ".join(part for part in parts if strip_marks(part).strip())


def split_breaks(text: str) -> list[str]:
    """끊는 표시로 나눈 덩어리 글자들(빈 것 빼고)."""
    return [part for part in (" ".join(p.split()) for p in _BREAK.split(str(text or ""))) if strip_marks(part).strip()]


def text_len(text: str) -> int:
    """글자 수 상한에 세는 길이(표시 빼고)."""
    return len(plain_text(text))


def _shorten(text: str, limit: int) -> str:
    """너무 긴 장면 글자: 표시를 지우고, 끊는 표시가 있으면 들어가는 덩어리까지만, 없으면 낱말 경계에서 자른다."""
    text = strip_marks(text)
    if has_breaks(text):
        kept: list[str] = []
        for part in split_breaks(text):
            if text_len(" / ".join([*kept, part])) > limit:
                break
            kept.append(part)
        if kept:
            return " / ".join(kept)
    return clip_text(strip_breaks(text), limit)


def clean_scene_text(text: str, limit: int = TEXT_MAX, lines_max: int = LINES_MAX, marks: bool = True) -> str:
    """줄 바꿈은 lines_max줄까지 살리고 줄마다 띄어쓰기·끊는 표시를 모은 뒤 (표시 빼고) limit자 안으로 자른다.

    강조 표시는 장면 전체에서 앞쪽 MARKS_PER_SCENE개만 남긴다(끊는 표시가 있으면 덩어리마다 하나). 너무 길어 잘라야 하면 강조 표시를 지우고 한 줄로 자른다
    (끊는 표시가 있으면 들어가는 덩어리까지).
    """
    lines = [tidy_breaks(" ".join(line.split())) for line in str(text or "").replace("\r", "").split("\n")]
    lines = [line for line in lines if plain_text(line).strip()]
    if not marks:
        lines = [strip_marks(line) for line in lines]
    if len(lines) > lines_max:  # 넘치는 줄은 마지막 줄에 붙인다
        lines = lines[: lines_max - 1] + [" ".join(lines[lines_max - 1:])]
    left = MARKS_PER_SCENE
    tidy = []
    for line in lines:
        if has_breaks(line):  # 끊는 표시가 있으면(해설형) 덩어리마다 하나까지
            line, left = limit_keywords(line, left + len(split_breaks(line)) - 1)
            tidy.append(line)
            continue
        line = tidy_marks(line, left)
        left -= line.count(MARK) // 2
        tidy.append(line)
    if sum(text_len(line) for line in tidy) + len(tidy) - 1 <= limit:
        return "\n".join(tidy)
    return _shorten(" ".join(tidy), limit)


def limit_keywords(text: str, left: int) -> tuple[str, int]:
    """해설형 핵심어: 덩어리(/)마다 하나, 모두 left개까지 남긴다. (고친 글자, 남은 수)."""
    if not has_breaks(text):
        text = tidy_marks(text, min(left, 1))
        return text, left - text.count(MARK) // 2
    parts = []
    for part in split_breaks(text):
        part = tidy_marks(part, min(left, 1))
        left -= part.count(MARK) // 2
        parts.append(part)
    return " / ".join(parts), left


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
    """위 제목을 스타일에 맞게 다듬는다. 정보형은 한 줄(쇼츠 모양이면 큰 줄만), 쇼츠·해설형은 작은 줄 + 큰 줄."""
    if style in (models.CLIP_STYLE_SHORTS, models.CLIP_STYLE_STORY):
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


def _media_slot(scenes: list[dict]) -> int:
    """올린 소재를 넣을 장면: 첫·마지막 장면(훅·인트로, 아우트로)은 두고, 글 사진 장면 중 같은 사진을 두 번 쓰는 장면 →
    첫 글 사진 장면 순. 없으면 -1. 화면(page.tsx의 slotFor)과 같은 규칙."""
    middle = [i for i in range(1, len(scenes) - 1) if scenes[i].get("media_ref") is None]
    repeated = [i for i in middle if sum(1 for s in scenes if s.get("media_ref") is None
                                         and s.get("photo") == scenes[i].get("photo")) > 1]
    return (repeated or middle or [-1])[0]


def place_unused_media(scenes: list[dict], media) -> None:
    """AI가 쓰지 않은 올린 소재를 장면에 넣는다(6단계 추가 6: 올린 소재는 기본으로 쓰인다). 자막·길이는 그대로."""
    for ref in media:
        if any(scene.get("media_ref") is ref for scene in scenes):
            continue
        slot = _media_slot(scenes)
        if slot < 0:
            return
        scenes[slot]["media_ref"] = ref
        scenes[slot]["start"] = 0


TOO_LONG_HEAD = "대본이 너무 길어요. 글을 줄이거나 다른 스타일로 만들어 보세요."


class SceneFitError(ValueError):
    """해설형 AI 장면을 자르지 않고는 맞출 수 없을 때(너무 많음·마지막이 문장 끝이 아님). script.finish가 다시 묻는 문제로 바꾼다."""


SENTENCE_END = ("다", "요", "죠", ".", "!", "?")


def ends_sentence(text: str) -> bool:
    """글이 문장 끝(다·요·죠·.·!·?)으로 끝나는지(뒤의 표시·따옴표·괄호·띄어쓰기는 무시)."""
    return plain_text(text).rstrip(" \n\"'”’)」』").endswith(SENTENCE_END)


def _merge_marks(text: str) -> str:
    """낱말마다 다시 감싼 강조(==두== ==단어==)를 이웃끼리 다시 합친다(==두 단어==)."""
    return text.replace(f"{MARK} {MARK}", " ")


def _units(text: str, limit: int) -> list[tuple[str, str]]:
    """장면 글을 (앞에 붙일 구분, 조각)으로. 끊는 표시(/) 덩어리는 통째로(구분 ' / '), 덩어리가 limit보다 길 때만 낱말로 나눈다
    (낱말 사이는 ' '). limit보다 긴 낱말은 글자 수로 나눈다."""
    units: list[tuple[str, str]] = []
    for g_index, group in enumerate(word_groups(text)):
        sep = " / " if g_index else ""
        chunk = " ".join(group)
        if text_len(chunk) <= limit:
            units.append((sep, chunk))
            continue
        for w_index, word in enumerate(group):
            lead = sep if not w_index else " "
            if text_len(word) <= limit:
                units.append((lead, word))
                continue
            plain = strip_marks(word)  # 한 낱말이 상한보다 긴 드문 경우: 표시를 지우고 글자 수로
            for at in range(0, len(plain), limit):
                units.append((lead if not at else " ", plain[at:at + limit]))
    return units


def split_scene_text(text: str, limit: int, marks: bool = True) -> list[str]:
    """해설형 장면 글이 limit자(표시 빼고)를 넘으면 자르지 않고 여러 장면 글로 나눈다.
    끊는 표시(/)가 있으면 덩어리 경계에서, 없으면(또는 덩어리 하나가 너무 길면) 낱말 경계에서 나눈다.
    강조(==)는 낱말 단위로 따라가 한 표시가 두 장면에 걸치지 않는다. 줄 바꿈은 한 줄로 모은다."""
    text = " ".join(str(text or "").replace("\r", "").split("\n"))
    text = tidy_breaks(" ".join(text.split()))
    if not marks:
        text = strip_marks(text)
    if text_len(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for sep, unit in _units(text, limit):
        joined = f"{current}{sep}{unit}" if current else unit
        if current and text_len(joined) > limit:
            pieces.append(current)
            current = unit
        else:
            current = joined
    if current:
        pieces.append(current)
    return [_merge_marks(piece) for piece in pieces]


def _same_picture(a: dict, b: dict) -> bool:
    return a.get("photo") == b.get("photo") and a.get("media_ref") == b.get("media_ref")


def merge_pieces(cut: list[dict], origins: list[int], limit: int, scenes_max: int) -> None:
    """해설형: 나눈 조각이 scenes_max를 넘으면 같은 사진을 쓰는 이웃 조각을 합친다(제자리에서 고친다).
    합친 글은 limit자(표시 빼고)를 넘지 않고 ' / '(자막 끊는 자리)로 이어 붙인다. 첫·마지막 조각은 그대로 둔다.
    내용은 지우지 않는다. 더 합칠 수 없으면 멈춘다(호출한 쪽이 그래도 넘는지 본다)."""
    while len(cut) > scenes_max:
        best: tuple[int, int] | None = None
        for i in range(1, len(cut) - 2):  # i, i+1 모두 첫·마지막이 아님
            if not _same_picture(cut[i], cut[i + 1]):
                continue
            size = text_len(f"{cut[i]['text']} / {cut[i + 1]['text']}")
            if size <= limit and (best is None or size < best[0]):
                best = (size, i)
        if best is None:
            return
        i = best[1]
        cut[i] = {**cut[i], "text": f"{cut[i]['text']} / {cut[i + 1]['text']}"}
        del cut[i + 1]
        del origins[i + 1]


def normalize_ai_scenes(raw: list, photo_count: int, store_label: str = "", style: str = models.CLIP_STYLE_BASIC,
                        media: tuple[MediaRef, ...] | list[MediaRef] = ()) -> list[dict]:
    """AI 장면 표를 계약(스타일별 상한)에 맞춘다. 모양 검사(script.parse_answer)는 끝난 상태로 받는다.

    - 사진 번호는 글에 있는 사진만(없는 번호는 아직 안 쓴 사진으로 바꾼다)
    - 소재 번호(AI에게 보인 '소재N', 1부터)는 media의 id로 바꾼다. 없는 번호면 사진 장면으로 바꾼다
    - AI가 쓰지 않은 소재는 가운데 글 사진 장면에 넣는다(place_unused_media)
    - 장면은 스타일의 최대 수까지(넘으면 앞쪽과 마지막 장면을 남긴다. 해설형은 자르지 않는다: 아래)
    - 해설형: 장면 글이 상한을 넘으면 자르지 않고 같은 사진·소재의 여러 장면으로 나눈다(split_scene_text). 나눈 조각이 최대 수를 넘으면
      같은 사진의 이웃 조각을 합치고(merge_pieces), 합쳐도 넘거나 마지막 장면이 문장 끝이 아니면 SceneFitError(script.finish가 한 번 다시 묻는다)
    - 자막 길이·줄 수·강조 표시, 장면 길이, 전체 길이
    - 마지막 장면에 가게 이름이 없으면 가게 이름·지역으로 바꾼다
    """
    rules = spec(style)
    scenes = [dict(scene) for scene in raw]
    story = style == models.CLIP_STYLE_STORY
    if len(scenes) > rules.scenes_max and not story:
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
    place_unused_media(scenes, media)
    last_from = len(scenes) - 1  # 해설형: 마지막 원래 장면에서 나온 조각이 시작하는 자리
    if story:
        cut: list[dict] = []
        origins: list[int] = []
        for index, scene in enumerate(scenes):
            for piece in split_scene_text(scene.get("text") or "", rules.text_max, rules.marks):
                cut.append({**scene, "text": piece})
                origins.append(index)
        split_count = len(cut)
        merge_pieces(cut, origins, rules.text_max, rules.scenes_max)
        last_from = origins.index(len(scenes) - 1)
        if len(cut) > rules.scenes_max:
            why = f"장면 글이 너무 길어 {split_count}개로 나뉨" if split_count > len(scenes) else f"장면이 {split_count}개로 너무 많음"
            raise SceneFitError(f"{TOO_LONG_HEAD} {why}(합쳐도 {len(cut)}개, 최대 {rules.scenes_max}개)")
        scenes = cut
    for index, scene in enumerate(scenes):
        scene["text"] = clean_scene_text(
            scene.get("text") or "", rules.text_max if index else rules.first_text_max, rules.lines_max, rules.marks,
        )
    if story and not ends_sentence(scenes[-1]["text"]):
        raise SceneFitError("마지막 장면이 문장으로 끝나지 않았어요")
    if style == models.CLIP_STYLE_STORY:  # 핵심어: 덩어리마다 하나, 모두 KEYWORDS_MAX개까지
        left = KEYWORDS_MAX
        for scene in scenes:
            scene["text"], left = limit_keywords(scene["text"], left)
        if len(scenes) > 1:  # 마지막 장면은 첫 장면과 같은 그림(반복 재생이 자연스럽게, '추가 7')
            first = scenes[0]
            for last in scenes[max(last_from, 1):]:  # 마지막 장면을 나눴으면 조각 모두
                last.pop("media_ref", None)
                if first.get("media_ref") is not None:
                    last["media_ref"] = first["media_ref"]
                    last["start"] = first.get("start")
                else:
                    last["photo"] = first["photo"]
    if store_label and len(scenes) > 1 and style != models.CLIP_STYLE_STORY:  # 해설형은 이름을 처음 2~7초에 말로 한 번
        name = store_label.split(" · ")[0]
        if name.replace(" ", "") not in strip_marks(scenes[-1]["text"]).replace(" ", ""):
            scenes[-1]["text"] = clean_scene_text(store_label, marks=False)
    if style == models.CLIP_STYLE_STORY:  # 해설형: 장면 길이는 읽는 속도로(AI가 적은 초는 쓰지 않는다)
        durations = [pace_seconds(scene["text"], index, len(scenes)) for index, scene in enumerate(scenes)]
    else:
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


# ---------- 해설형: 읽는 속도, 자막 덩어리, SRT(6단계) ----------
# 목소리는 사용자가 CapCut에서 붙인다(앱 안 목소리는 만들지 않음, 2026-12-06 사용자 결정). 그래서 시간은 말소리가 아니라
# 읽는 속도로 정한다. 나중에 음성 엔진을 붙이면 단어별 시간으로 caption_chunks만 바꾸면 된다.
# 7단계 '추가 7': 실제 쇼츠 22편의 해설 속도(초당 약 7.5음절)로 올렸다(6단계는 6.5).
SYLLABLES_PER_SECOND = 7.5
LAST_SECONDS_MIN = 1.5  # 마지막 장면(첫 장면 사진으로 끝맺는 한 문장)은 이만큼은 보인다
CHUNK_WORDS = 3
CHUNK_SYLLABLES = 9  # 덩어리 하나가 넘지 않을 음절(한 줄에 크게 들어가게)
CHUNK_SYLLABLES_LONG = 14  # AI가 정한 덩어리(/)가 이보다 길면 위 규칙으로 다시 나눈다
FPS = 30  # render.FPS와 같다(장면 시간은 프레임 단위로 반올림된다)


def syllables(text: str) -> float:
    """읽는 데 드는 음절 수(한글 1, 숫자·영문 글자 0.5, 띄어쓰기·문장부호·표시(==, /) 0)."""
    count = 0.0
    for char in strip_marks(text):
        if "가" <= char <= "힣":
            count += 1
        elif char.isalnum():
            count += 0.5
    return count


def pace_seconds(text: str, index: int, count: int) -> float:
    """해설 구간을 읽는 시간에 맞춘 장면 길이(마지막 장면은 LAST_SECONDS_MIN 이상)."""
    seconds = syllables(text) / SYLLABLES_PER_SECOND + 0.3
    low, high = SECONDS_MIN, STYLES[models.CLIP_STYLE_STORY].seconds_max
    if index == count - 1 and count > 1:
        low = max(low, LAST_SECONDS_MIN)
    return _round(min(max(seconds, low), high))


def _marked_word(chars: list[tuple[str, bool]]) -> str:
    out, current = [], False
    for char, marked in chars:
        if marked != current:
            out.append(MARK)
            current = marked
        out.append(char)
    if current:
        out.append(MARK)
    return "".join(out)


def word_groups(text: str) -> list[list[str]]:
    """장면 글자 → 끊는 표시(/)로 나눈 무리마다 낱말들. 표시가 없으면 무리 하나.
    강조(==…==)는 낱말마다 다시 감싸서 무리·덩어리로 나눠도 짝이 맞는다(짝이 안 맞으면 강조 없음)."""
    text = str(text or "").replace("\r", "").replace("\n", " ")
    balanced = text.count(MARK) % 2 == 0
    cuts = {match.start() for match in _BREAK.finditer(text)}
    groups: list[list[str]] = [[]]
    word: list[tuple[str, bool]] = []
    marked, at = False, 0

    def close():
        if word:
            groups[-1].append(_marked_word(word))
            word.clear()

    while at < len(text):
        if text.startswith(MARK, at):
            marked = (not marked) if balanced else False
            at += len(MARK)
            continue
        char = text[at]
        if at in cuts:
            close()
            groups.append([])
        elif char.isspace():
            close()
        else:
            word.append((char, marked))
        at += 1
    close()
    return [group for group in groups if group]


def _auto_chunks(words: list[str]) -> list[list[str]]:
    """예전 규칙: 1~3낱말, 덩어리 하나는 CHUNK_SYLLABLES음절까지, 문장 끝(, . 요 다)에서 끊는다."""
    chunks: list[list[str]] = []
    for word in words:
        last = chunks[-1] if chunks else None
        fits = last and len(last) < CHUNK_WORDS and syllables(" ".join([*last, word])) <= CHUNK_SYLLABLES
        if fits and not strip_marks(last[-1]).endswith((",", ".", "요", "다")):
            last.append(word)
        else:
            chunks.append([word])
    return chunks


def chunk_words(text: str) -> list[list[str]]:
    """해설 구간을 자막 덩어리(낱말 목록)로. AI(또는 사용자)가 ' / '로 끊을 곳을 정했으면 그대로 따르고, 너무 긴 덩어리
    (CHUNK_SYLLABLES_LONG음절 넘음)만 예전 규칙으로 다시 나눈다. 표시가 없으면(예전 클립) 예전 규칙.
    낱말에 강조 표시(==)가 남는다(그리기가 강조 색으로 쓴다. 음절·목소리 맞추기는 표시를 세지 않는다)."""
    groups = word_groups(text)
    if len(groups) <= 1:
        return _auto_chunks(groups[0] if groups else [])
    chunks: list[list[str]] = []
    for group in groups:
        if syllables(" ".join(group)) > CHUNK_SYLLABLES_LONG:
            chunks += _auto_chunks(group)
        else:
            chunks.append(group)
    return chunks


def caption_chunks(text: str, seconds: float, lead: float = 0.1) -> list[tuple[float, float, str]]:
    """해설 구간을 자막 덩어리로 나눠(chunk_words) (시작, 끝, 글자). 시간은 음절 수에 비례해 장면 길이를 나눈다.
    목소리를 올렸으면 voice.align이 인식한 낱말 시간으로 대신 정한다."""
    chunks = chunk_words(text)
    if not chunks:
        return []
    weights = [max(syllables(" ".join(chunk)), 1.0) for chunk in chunks]
    span = max(seconds - lead - 0.05, 0.3)
    result, at = [], lead
    for chunk, weight in zip(chunks, weights):
        length = span * weight / sum(weights)
        result.append((round(at, 3), round(at + length, 3), " ".join(chunk)))
        at += length
    return result


def _srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(scenes: list[dict]) -> str:
    """CapCut용 자막 대본(SRT): 장면마다 한 줄, 시간은 영상의 장면 자리(프레임 단위로 맞춘 값).
    CapCut에서 자막에 '텍스트 음성 변환'을 붙이면 장면마다 해설을 읽는다."""
    out, at, number = [], 0.0, 0
    for scene in scenes:
        length = max(1, round(float(scene.get("seconds") or 0) * FPS)) / FPS
        text = " ".join(plain_text(str(scene.get("text") or "")).replace("\n", " ").split())
        if text:
            number += 1
            out.append(f"{number}\n{_srt_time(at)} --> {_srt_time(at + length)}\n{text}\n")
        at += length
    return "\n".join(out)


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
