"""숏폼 해설형(키 `explain`, 숏폼 1단계 #5, docs/tasks/shortform-design.md 3-2 '고쳐 쓸 것').

해설형(style_story.py)에서 가게 요소를 뺀 것이다. 기존 `story`(블로그 클립)는 건드리지 않고 그림 도구(photo_cuts·chunk_png·_pieces)만
물려받는다.
- 위 고정 제목·끝 가게 카드('자세한 후기는 블로그에서')가 없다. 끝 안내 문구도 넣지 않는다(이슈 #94 [메인]: 출처·AI 표시는
  설명란에만)
- 자막(레퍼런스 10편 실측, 이슈 #67 [메인] 12-21): 화면 높이 55~60% 가운데(CAPTION_CENTER), 흰 굵은 글씨 + 검은 테두리
  (자막 모양 outline = 검은고딕). 한 번에 한 줄(반 문장, line_text, 이슈 #94: 한두 낱말씩은 너무 빨리 지나갔다), 한 조각은
  CAPTION_LEAST초 이상(hold, 짧은 조각은 이웃과 합친다). 시간은 목소리 낱말 시각(voice.align → SceneInput.chunks),
  목소리가 없으면 읽는 속도(timed_lines). 핵심어(==)는 강조 색. 그리기 전에 글꼴에 없는 글자를 바꾼다(shortform.glyphs)
- 영상 조각(사용자가 Flow 등에서 만든 장면 영상)은 잘라 컷을 내지 않고 처음부터 장면 길이만큼 그대로(render.video_chain).
  원래 소리는 쓰지 않는다(숏폼 render가 sound=music·audio=False로 부른다)
- 그림은 해설형처럼 컷마다 다른 구도로 천천히 확대·이동. 글자 카드는 확대·컷 없이 그대로(글자가 잘리지 않게).
  카드인지는 숏폼 render가 장면 kind(card)로 정해 작업 폴더에 CARD_PREFIX 이름으로 둔 파일인지로 안다(올린 그림은 작업 폴더 밖이라
  이름이 같아도 카드가 아니다)
- 주석(이슈 #91): 숏폼 render가 그림·카드 장면의 주석 계획(app/ai/shortform.plan_annotations)을 작업 폴더에
  MARKS_PREFIX<장면 순번>.json으로 두면, 그 장면은 컷 대신 focus 쪽으로 천천히 다가가는 한 컷(레퍼런스 컷 4~5초)이 되고
  그 위에 빨간 표시(동그라미·화살표·빨간 띠 흰 글씨 라벨·숫자 올라가기)가 at초에 0.3초 동안 나타난다. 이슈 #94: 진한 빨강 한
  가지, 선 굵기·라벨 띠 높이 일정, 동그라미는 물체 크기(r)에 맞춤, 글자 카드 장면에는 표시를 넣지 않는다(카드가 곧 강조). 동그라미·화살표는
  카메라를 따라 그림 속 대상에 붙어 있고(overlay 식), 라벨·숫자는 나타난 자리에 멈춘다. 자막 띠(CAPTION_CENTER ± 띠 절반)와
  겹치지 않게 카메라·화살표 방향·라벨 자리를 고르고, 맞출 수 없는 표시는 버린다. 표시는 작은 PNG + overlay라 메모리가
  거의 늘지 않고, 장면 하나의 ffmpeg 입력은 INPUTS_MAX개까지(넘치는 표시는 버린다). 영상 조각 장면에는 넣지 않는다
"""

import json
import logging
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from app import drawing
from app.clips import captions, richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, PAN_MAX_RATIO, PORTRAIT_MAX_RATIO, SAFE_BOTTOM, SAFE_LEFT, SOURCE_SCALE, TEXT_WIDTH, WIDTH, Look,
    SceneJob, ffmpeg_head, scene_frames, segment_tail, source_args, source_filter,
)
from app.clips.style_story import CAPTION_BAND, StoryStyle, photo_cuts
from app.shortform import glyphs

logger = logging.getLogger("worker")

STYLE = "explain"
CAPTION_KEY = "outline"  # 기본 자막 모양: 흰 굵은 글씨 + 검은 테두리(captions.py)
CAPTION_CENTER = round(HEIGHT * 0.575)  # 약 1104(화면 높이 55~60% 가운데). 띠 954~1254는 아래 안전 영역(1520) 안
LINE_SYLLABLES = 11  # 자막 한 조각(한 줄, 반 문장)에 담을 음절(검은고딕 70px 안팎으로 자막 폭 780에 한 줄로 들어가는 만큼)
SIZE_LEAST_RATIO = 0.85  # 자막 글자는 보통 크기의 이 비율 아래로 줄이지 않는다(이슈 #137). 한 줄, 안 되면 두 줄
LINE_LEAST = 4  # 이보다 짧은 조각은 이웃 조각과 합쳐도 한 줄에 들어가면 합친다
CAPTION_LEAST = 1.2  # 자막 한 조각이 보이는 최소 시간(초, 이슈 #94)
CAPTION_FLOOR = 1.0  # 합치면 글자가 작아져 합칠 수 없을 때 받아 주는 최소 시간(이슈 #137)
VOICE_SHIFT = 0.3  # 조각 경계를 옮겨도 목소리와 이보다 어긋나지 않게(초, 이슈 #137)
SLOW = 1.2  # 목소리 없을 때 장면 길이·다가가기를 이만큼 느리게(이슈 #94: 전체 약 20% 느리게)
_CLAUSE_END = re.compile(r"[,.?!]$")
END_FADE = 0.4

CARD_PREFIX = "sf-card-"  # 숏폼 render가 글자 카드(kind=card)를 작업 폴더에 둘 때 쓰는 이름 앞부분
# 그림 카드(이슈 #114): 숏폼 render가 카드 장면의 글자 층(1080×1920 투명 PNG)을 장면 순번(0부터)별로 두면, 그 장면 그림(어둡게 한
# 배경, CARD_PREFIX가 아니라 다른 그림처럼 확대·이동) 위에 제자리로 얹는다(자막 아래 층)
CARD_TEXT_PREFIX = "sf-cardtext-"


def card_path(workdir: Path, n: int) -> Path:
    return Path(workdir) / f"{CARD_PREFIX}{n}.png"


def card_text_path(workdir: Path, index: int) -> Path:
    return Path(workdir) / f"{CARD_TEXT_PREFIX}{index}.png"


def is_card(path: Path, workdir: Path) -> bool:
    """숏폼 render가 작업 폴더에 둔 글자 카드인지(올린 파일은 작업 폴더 밖에 있다)."""
    path = Path(path)
    return path.name.startswith(CARD_PREFIX) and path.parent.resolve() == Path(workdir).resolve()


def _syl(words: list[str]) -> float:
    return limits.syllables(" ".join(words))


# 말의 마디(이슈 #147): 앞말에 붙어야 뜻이 되는 낱말 앞, 뒷말을 꾸미는 짧은 낱말 뒤에서는 되도록 끊지 않는다("있거든요"만 남지 않게)
_CLINGS = re.compile(
    r"^(?:(?:것|거|게|수|때|뿐|줄|채|데|적|중|척|리|터|만큼|때문)"
    r"(?:은|는|이|가|을|를|도|만|에|의|과|로|까지|부터|처럼|조차|밖에|에는|엔|이다|입니다|이에요|예요|이죠|죠|인데|인지|이라|이라고|이거든요|거든요)?$"
    r"|있|없|않|싶|못하|못해|못합|버리|버립|버려|버렸|거든요|마세요|말아|말고|드려|드립|보세요|봅니다|볼까요|주세요|줍니다|주죠|됩니다|돼요|되죠"
    r"|될까요|합니다|하죠|해요|하는|할까요|입니다|이에요|예요)")
_LEANS = re.compile(r"^(?:이|그|저|한|두|세|네|몇|더|덜|안|못|잘|꼭|딱|또|왜|참|좀|막|갓|새|첫|각|매|온|단|아주|매우|너무|가장|제일|바로|모든|어떤|무슨|이런|그런|저런"
                    r"|\S*(?:좁|작|넓|많|적|높|낮|깊|얇|굵|짧|같)은|다른|큰|긴|\S*(?:있|없|나오|들어가|흐르|움직이|쓰|하|되)는)$")
CLING_COST, LEAN_COST = 6.0, 3.0  # 음절로 친 벌점. 이만큼 덜 고르게 나뉘더라도 다른 자리에서 끊는다(한 줄을 넘기면서까지는 아니다)


def _bare(word: str) -> str:
    return limits.strip_marks(word).strip(" \"'“”‘’.,!?…~()")


def _cut_cost(before: str, after: str) -> float:
    """이 두 낱말 사이에서 끊을 때의 벌점(음절)."""
    if _CLINGS.search(_bare(after)):
        return CLING_COST
    before = _bare(before)
    future = bool(before) and "가" <= before[-1] <= "힣" and (ord(before[-1]) - 0xAC00) % 28 == 8 and before[-1] not in "을를"  # "들어올 길"
    return LEAN_COST if future or _LEANS.search(before) else 0.0


def _clauses(groups: list[list[str]]) -> list[list[str]]:
    """끊는 표시(/) 무리를 문장부호(, . ? !)로 한 번 더 나누고, LINE_LEAST음절보다 짧은 조각은 이웃과 합쳐도 한 줄이면 합친다."""
    joined: list[list[str]] = []
    for group in groups:  # 대본의 끊는 표시라도 "빨아들이고 / 있어요"처럼 앞말에 붙어야 하는 자리면 잇고 아래에서 다시 나눈다
        if joined and group and _CLINGS.search(_bare(group[0])) and not _CLAUSE_END.search(limits.strip_marks(joined[-1][-1])):
            joined[-1] = joined[-1] + group
        else:
            joined.append(list(group))
    parts: list[list[str]] = []
    for group in joined:
        current: list[str] = []
        for word in group:
            current.append(word)
            if _CLAUSE_END.search(limits.strip_marks(word)):
                parts.append(current)
                current = []
        if current:
            parts.append(current)
    merged: list[list[str]] = []
    for part in parts:
        if merged and min(_syl(merged[-1]), _syl(part)) < LINE_LEAST and _syl(merged[-1] + part) <= LINE_SYLLABLES:
            merged[-1] = merged[-1] + part
        else:
            merged.append(part)
    return merged


def _balanced(words: list[str]) -> list[list[str]]:
    """낱말들을 한 줄(LINE_SYLLABLES음절)씩 되도록 고르게 나눈다. 조각 수는 가장 적게, 그 안에서 가장 긴 조각이 짧게.
    두 낱말짜리 핵심어(==백== ==년==) 사이는 되도록 자르지 않는다. 앞말에 붙는 낱말 앞도 되도록 피한다(_cut_cost)."""
    count = min(len(words), max(1, math.ceil(_syl(words) / LINE_SYLLABLES - 1e-9)))
    if count <= 1:
        return [words]
    marked = [limits.has_marks(word) for word in words]

    best: dict[tuple[int, int], tuple[float, float, list[int]]] = {}

    def solve(at: int, left: int) -> tuple[float, float, list[int]]:
        """words[at:]를 left조각으로: (가장 긴 조각 음절 + 벌점, 벌점의 합, 자를 자리들). 앞의 두 값이 작은 것."""
        if (at, left) in best:
            return best[(at, left)]
        if left == 1:
            result = (_syl(words[at:]), 0.0, [])
        else:
            result = (math.inf, math.inf, [])
            for cut in range(at + 1, len(words) - left + 2):
                penalty = 100.0 if marked[cut - 1] and marked[cut] else _cut_cost(words[cut - 1], words[cut])
                rest, more, cuts = solve(cut, left - 1)
                score = (max(_syl(words[at:cut]) + penalty, rest), penalty + more)
                if score < result[:2]:
                    result = (*score, [cut, *cuts])
        best[(at, left)] = result
        return result

    cuts = [0, *solve(0, count)[2], len(words)]
    return [words[a:b] for a, b in zip(cuts, cuts[1:])]


POP = (0.88, 0.91, 0.94, 0.97)  # 자막이 톡 나타나는 첫 네 프레임의 크기(그다음은 100%, 이슈 #147)


def first_frame(start: float) -> int:
    """gte(t,start)가 처음 참인 프레임(글자로 적은 소수 셋째 자리 기준)."""
    return max(0, math.ceil(float(f"{start:.3f}") * FPS - 1e-6))


def pop_strip(png: Path, out: Path) -> Path:
    """자막 그림을 크기만 바꿔 세로로 이어 붙인 띠(POP 차례 + 제 크기). 렌더는 프레임마다 볼 칸만 옮긴다(크기를 매 프레임 다시 계산하지 않는다)."""
    with Image.open(png) as opened:
        full = opened.convert("RGBA")
    strip = Image.new("RGBA", (full.width, full.height * (len(POP) + 1)), (0, 0, 0, 0))
    for index, scale in enumerate(POP):
        small = full.resize((round(full.width * scale), round(full.height * scale)), Image.LANCZOS)
        strip.paste(small, ((full.width - small.width) // 2, full.height * index + (full.height - small.height) // 2))
    strip.paste(full, (0, full.height * len(POP)))
    strip.save(out, "PNG", compress_level=1)
    return out


def least_size(ink: richtext.Ink) -> int:
    """자막 글자를 줄일 수 있는 가장 작은 크기(보통 크기의 SIZE_LEAST_RATIO 이상, 맞추기가 2px씩 줄이므로 그 걸음으로)."""
    return max(ink.least, ink.size - 2 * int(ink.size * (1 - SIZE_LEAST_RATIO) / 2))


def _fit_lines(text: str, ink: richtext.Ink, max_lines: int) -> tuple[list[str], object, bool]:
    """least_size까지만 줄여 max_lines줄에 맞춘다. (줄들, 글꼴, 낱말이 다 들어갔는지)."""
    lines, face = richtext.fit_ink(text, ink.sized(ink.size, least_size(ink)), TEXT_WIDTH, max_lines)
    return lines, face, " ".join(lines).split() == " ".join(text.split("\n")).split()


def caption_fits(text: str, ink: richtext.Ink | None = None) -> bool:
    """이 글자를 작아지지 않고(least_size 이상) 두 줄 안에 낱말을 버리지 않고 그릴 수 있는지."""
    ink = ink or captions.LOOKS[CAPTION_KEY].caption
    return _fit_lines(glyphs.safe_ink(text, ink), ink, 2)[2]


def _grouped(parts: list[list[str]], count: int) -> list[list[str]]:
    """이웃한 조각(parts)을 count개 무리로: 가장 긴 무리의 음절이 가장 적게(한쪽으로 몰아 합치지 않는다)."""
    best: dict[tuple[int, int], tuple[float, list[int]]] = {}

    def solve(at: int, left: int) -> tuple[float, list[int]]:
        if (at, left) not in best:
            if left == 1:
                best[(at, left)] = (_syl(sum(parts[at:], [])), [])
            else:
                options = []
                for cut in range(at + 1, len(parts) - left + 2):
                    rest, cuts = solve(cut, left - 1)
                    options.append((max(_syl(sum(parts[at:cut], [])), rest), [cut, *cuts]))
                best[(at, left)] = min(options)
        return best[(at, left)]

    cuts = [0, *solve(0, count)[1], len(parts)]
    return [sum(parts[a:b], []) for a, b in zip(cuts, cuts[1:])]


def line_text(text: str, pieces_max: int | None = None) -> str:
    """장면 글자를 한 줄(반 문장) 덩어리로 끊는다(' / '). 이미 있는 끊는 표시와 문장부호에서 끊고, 긴 것은 고르게 나눈다.
    pieces_max를 주면(장면 길이로 정한 조각 수 상한) 넘치는 만큼 이웃 조각을 고르게 합친다. 합친 글자가 작아져야 들어가면
    (caption_fits) 상한을 넘더라도 더 나눠 둔다(이슈 #137).
    강조(==)는 낱말마다 다시 감싼다(scenes.word_groups). voice.align·timed_lines가 이 끊음을 그대로 따른다."""
    parts: list[list[str]] = []
    for clause in _clauses(limits.word_groups(text)):
        for part in _balanced(clause):
            if len(part) > 1 and not caption_fits(" ".join(part)):  # 강조 낱말이 셋 넘게 이어져 한 덩어리로 묶인 때
                parts += _grouped([[word] for word in part], 2)
            else:
                parts.append(part)
    if pieces_max is not None and len(parts) > max(pieces_max, 1):
        for count in range(max(pieces_max, 1), len(parts) + 1):
            grouped = _grouped(parts, count)
            if count == len(parts) or all(caption_fits(" ".join(group)) for group in grouped):
                break
        parts = grouped
    return " / ".join(" ".join(part) for part in parts)


def pieces_for(seconds: float, lead: float = 0.1) -> int:
    """장면 길이 안에서 자막 조각이 저마다 CAPTION_LEAST초 넘게 보일 수 있는 조각 수(1 이상)."""
    return max(1, math.floor((seconds - lead - 0.05) / CAPTION_LEAST + 1e-9))


def timed_lines(text: str, seconds: float, lead: float = 0.1) -> list[tuple[float, float, str]]:
    """line_text로 끊은 글자(' / ')를 장면 길이 안에서 음절 수 비율로 (시작, 끝, 글자). 조각을 다시 나누지 않는다
    (scenes.caption_chunks는 끊는 표시가 없는 글자를 한두 낱말로 다시 나눈다)."""
    pieces = [piece.strip() for piece in str(text or "").split(" / ") if limits.strip_marks(piece).strip()]
    if not pieces:
        return []
    weights = [max(limits.syllables(piece), 1.0) for piece in pieces]
    span = max(seconds - lead - 0.05, 0.3)
    result, at = [], lead
    for piece, weight in zip(pieces, weights):
        length = span * weight / sum(weights)
        result.append((round(at, 3), round(at + length, 3), piece))
        at += length
    return result


def regroup(chunks: list[tuple[float, float, str]], text: str) -> list[tuple[float, float, str]]:
    """목소리 맞추기가 돌려준 자막 덩어리(끊는 표시가 하나도 없는 장면은 한두 낱말로 더 잘게 나뉜다)를 line_text 조각으로
    다시 묶는다. 낱말 수가 맞지 않으면 그대로 둔다."""
    pieces = [piece.split() for piece in str(text or "").split(" / ") if piece.strip()]
    out, at = [], 0
    for words in pieces:
        need, taken, first = len(words), 0, at
        while taken < need and at < len(chunks):
            taken += len(chunks[at][2].split())
            at += 1
        if taken != need:
            return list(chunks)
        out.append((chunks[first][0], chunks[at - 1][1], " ".join(words)))
    return out if at == len(chunks) else list(chunks)


def _retimed(items: list[list], need: list[float], shift: float | None) -> list[tuple[float, float, str]] | None:
    """조각 경계만 옮겨 k번째 조각이 need[k]초 이상 보이게. 처음·끝은 그대로, 경계는 원래 자리에서 shift초 안(None이면 제한 없음),
    되도록 적게 옮긴다. 할 수 없으면 None."""
    starts = [item[0] for item in items]
    end = items[-1][1]
    reach = math.inf if shift is None else shift
    count = len(items)
    low, high = [starts[0]] * count, [end] * (count + 1)
    for k in range(1, count):
        low[k] = max(starts[k] - reach, low[k - 1] + need[k - 1])
    for k in range(count - 1, 0, -1):
        high[k] = min(starts[k] + reach, high[k + 1] - need[k])
    if any(low[k] > high[k] + 1e-6 for k in range(1, count)) or end - low[count - 1] < need[-1] - 1e-6:
        return None
    bounds = [starts[0]]
    for k in range(1, count):
        bounds.append(min(max(starts[k], low[k], bounds[-1] + need[k - 1]), high[k]))
    result = []
    for k, (start, stop, text) in enumerate(items):
        if k + 1 < count and abs(bounds[k + 1] - starts[k + 1]) > 1e-6:
            stop = bounds[k + 1]  # 옮긴 경계: 앞 조각은 다음 조각이 시작할 때까지
        result.append((bounds[k], stop, text))
    if any(stop - start < want - 1e-6 for (start, stop, _), want in zip(result, need)):
        return None
    return result


def hold(chunks: list[tuple[float, float, str]], least: float = CAPTION_LEAST,
         shift: float | None = None) -> list[tuple[float, float, str]]:
    """least초보다 짧게 보이는 자막 조각 손보기(이슈 #137). ① 경계를 옮겨(shift초 안, 목소리가 있으면 VOICE_SHIFT) 모두 least초
    이상 ② 안 되면 짧은 조각을 이웃(더 짧은 쪽)과 합치되 글자가 작아지지 않을 때만(caption_fits) ③ 그것도 안 되면 CAPTION_FLOOR초까지
    경계를 옮기고, 그래도 안 되면 짧은 채로 둔다(글자를 줄이거나 낱말을 버리지 않는다)."""
    items = [list(chunk) for chunk in chunks]
    floor = min(CAPTION_FLOOR, least)
    while len(items) > 1:
        moved = _retimed(items, [least] * len(items), shift)
        if moved is not None:
            return [(round(a, 3), round(b, 3), text) for a, b, text in moved]
        length = [b - a for a, b, _ in items]
        pairs = []  # (짧은 조각 길이, 짧은 조각, 이웃 길이, 이웃, 앞 조각 번호)
        for k in range(len(items)):
            if length[k] >= least - 1e-6:
                continue
            for other in (k - 1, k + 1):
                if 0 <= other < len(items):
                    a = min(k, other)
                    pairs.append((length[k], k, length[other], other, a))
        merge = next((a for *_, a in sorted(pairs) if caption_fits(f"{items[a][2]} {items[a + 1][2]}")), None)
        if merge is None:
            break
        a, b = items[merge], items[merge + 1]
        items[merge:merge + 2] = [[a[0], b[1], f"{a[2]} {b[2]}"]]
    if len(items) > 1:
        items = _raised(items, floor, least, shift)
    return [(round(a, 3), round(b, 3), text) for a, b, text in items]


def _raised(items: list[list], floor: float, least: float, shift: float | None) -> list:
    """다 least초가 될 수 없을 때: 짧은 조각부터 하나씩 되는 데까지(0.5 → 0.8 → floor → least) 늘린다. 고칠 수 없는 조각 하나
    때문에 다른 조각까지 짧게 남지 않게."""
    need = [max(min(b - a, floor), 0.0) for a, b, _ in items]
    order = sorted(range(len(items)), key=lambda k: items[k][1] - items[k][0])
    best = items
    for level in (0.5, 0.8, floor, least):
        for k in order:
            if need[k] >= level:
                continue
            trial = [*need[:k], level, *need[k + 1:]]
            moved = _retimed(items, trial, shift)
            if moved is not None:
                need, best = trial, moved
    return best


def caption_look(look: Look) -> captions.CaptionLook:
    """고른 자막 모양(효과 JSON의 caption), 없거나 모르면 outline."""
    key = captions.ALIASES.get(look.effects.caption, look.effects.caption)
    return captions.LOOKS.get(key, captions.LOOKS[CAPTION_KEY])


# ---------- 주석(이슈 #91) ----------

MARKS_PREFIX = "sf-marks-"  # 숏폼 render가 장면 순번(0부터)별 주석 계획을 작업 폴더에 둘 때 쓰는 이름 앞부분
INPUTS_MAX = 24  # 장면 하나 ffmpeg 입력 상한(그림 1 + 자막 조각 + 표시). 넘치는 표시는 버린다
# 표시 모양(이슈 #94: 레퍼런스처럼 차분하게): 진한 빨강 한 가지, 선 굵기 하나, 라벨·숫자 띠는 같은 글자 크기·같은 높이
RED = (196, 18, 28, 255)
SHADE = (0, 0, 0, 90)  # 밝은 그림 위에서도 보이게 아주 옅은 그림자
MARK_APPEAR = 0.3  # 나타나기(초)
SLIDE = 40  # 화살표·라벨이 나타나며 미끄러지는 거리(px)
COUNT_SECONDS, COUNT_STEPS = 0.8, 12  # 숫자 올라가기
LINE_WIDTH = 9  # 동그라미·화살표 선 굵기
CIRCLE_RADIUS = 110  # 물체 크기(r)를 모를 때 동그라미 반지름(화면 px)
CIRCLE_MIN, CIRCLE_MAX = 48, 300
CIRCLE_PAD = 1.15  # 물체를 살짝 여유 있게 감싼다
ARROW_LENGTH, ARROW_HEAD, ARROW_GAP = 200, 44, 18
TAG_SIZE = 50  # 라벨·숫자 글자 크기(줄이지 않는다. 안 들어가면 그 표시를 버린다)
TAG_HEIGHT = 78  # 라벨·숫자 띠 높이(글자와 상관없이 같다)
TAG_PAD = 22  # 띠 좌우 여백
TAG_RADIUS = 6
TAG_INK = richtext.Ink("display", TAG_SIZE, TAG_SIZE, captions.WHITE)
LABEL_WIDTH = 520
EASE_SECONDS = 0.8 * SLOW  # focus 쪽으로 다가가는 시간(그 뒤로는 아주 천천히 DRIFT만큼 더)
DRIFT = 0.03
ZOOM_LIMIT = 1.6  # 자막 띠를 피하려고 더 다가갈 때의 상한(ai.shortform.FOCUS_ZOOM_MAX와 같다)
REGION_W, REGION_H = round(WIDTH * SOURCE_SCALE), round(HEIGHT * SOURCE_SCALE)  # zoompan이 보는 그림(1620×2880)
EDGE = 24  # 화면 좌우 끝 여유
MARK_TOP = 140  # 표시가 올라가도 되는 가장 위(화면 맨 위 상태 표시줄 피함)
MARK_BOTTOM = HEIGHT - SAFE_BOTTOM  # 1520: 아래 앱 단추 자리 위
BAND_MARGIN = 16
BAND_TOP = round(CAPTION_CENTER - CAPTION_BAND / 2) - BAND_MARGIN
BAND_BOTTOM = round(CAPTION_CENTER + CAPTION_BAND / 2) + BAND_MARGIN
_CANVAS = 1400  # 표시 하나를 그릴 임시 캔버스(대상 자리가 가운데)
# 화살표가 대상에 다가오는 방향(꼬리 → 끝): 위 왼쪽·위 오른쪽·아래 왼쪽·아래 오른쪽·왼쪽·오른쪽 차례로 맞춰 본다
ARROW_DIRECTIONS = ((1, 1), (-1, 1), (1, -1), (-1, -1), (1, 0), (-1, 0))


def marks_path(workdir: Path, index: int) -> Path:
    return Path(workdir) / f"{MARKS_PREFIX}{index}.json"


def write_marks(workdir: Path, index: int, photo: Path, plan: dict) -> None:
    """숏폼 render가 장면 순번 index(0부터)의 주석 계획을 작업 폴더에 둔다(그림 이름을 같이 적어 엉뚱한 장면에 붙지 않게)."""
    data = {"photo": Path(photo).name, "focus": plan.get("focus"), "marks": list(plan.get("marks") or [])}
    marks_path(workdir, index).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


LAST_SEGMENT = "sf-last-segment.json"  # 마지막으로 만든(만들던) 장면 조각과 표시 수


def last_segment(workdir: Path, marked: bool = True) -> int | None:
    """장면 조각을 만들다 렌더가 실패했을 때 그 장면 순번(표시를 그린 장면일 때만, marked=False면 어느 장면이든). 조각을 다 만든 뒤(이어 붙이기,
    scenes.txt가 있음)의 실패나 표시 없는 장면이면 None. render는 장면마다 segment → ffmpeg 차례로 부른다."""
    workdir = Path(workdir)
    if (workdir / "scenes.txt").exists():
        return None
    try:
        data = json.loads((workdir / LAST_SEGMENT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or (marked and not data.get("marks")):
        return None
    index = data.get("index")
    return index if isinstance(index, int) else None


def read_marks(job: SceneJob) -> dict | None:
    """이 장면의 주석 계획(없거나 그림이 다르면 None). 영상 조각 장면은 늘 None."""
    if job.scene.video:
        return None
    path = marks_path(job.workdir, job.index)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("photo") != Path(job.scene.photo).name:
        return None
    if not data.get("focus") and not data.get("marks"):
        return None
    return data


def picture_point(size: tuple[int, int], fx: float, fy: float, prepared_width: int = REGION_W) -> tuple[float, float]:
    """원래 그림(방향 바로잡은 크기 size)의 비율 좌표 → render.prepare_photo가 만든 그림의 픽셀 좌표(같은 규칙으로 계산).
    어느 규칙으로 맞췄는지는 만든 그림의 폭(prepared_width)으로 가린다(작게 연 size의 비율은 경계 0.75·2.0 근처에서 어긋날 수 있다)."""
    ow, oh = size
    ratio = ow / oh
    w, h = REGION_W, REGION_H
    if prepared_width > w + 1:  # 높이 2880, 폭은 비율대로(통째로) → 가로로 훑을 넓은 그림
        return fx * prepared_width, fy * h
    if ratio < (PORTRAIT_MAX_RATIO + PAN_MAX_RATIO) / 2:  # ImageOps.fit(가운데 기준 잘라 꽉 채움)
        scale = max(w / ow, h / oh)
        return fx * ow * scale - (ow * scale - w) / 2, fy * oh * scale - (oh * scale - h) / 2
    # 너무 납작한 그림: 흐린 배경 위 가운데에 통째로(폭 w, 높이 0.8h 안)
    scale = min(w / ow, round(h * 0.8) / oh)
    fw, fh = round(ow * scale), round(oh * scale)
    return (w - fw) // 2 + fx * fw, (h - fh) // 2 + fy * fh


@dataclass
class Camera:
    """focus 쪽으로 다가가는 한 컷: zoompan이 보는 그림(REGION 크기, 넓은 그림은 crop_x부터 잘라 씀)의 확대·위치.
    z(n) = (1 + (zoom - 1)·s(n))·(1 + DRIFT·n/frames), 가운데는 (0.5, 0.5)에서 (cx, cy)로 s(n)만큼(s = smoothstep, EASE_SECONDS).
    같은 식을 zoompan(on)과 overlay(n)에 써서 표시가 그림 속 대상에 붙어 다닌다."""

    frames: int
    zoom: float = 1.0
    cx: float = 0.5
    cy: float = 0.5
    crop_x: int | None = None  # 넓은 그림이면 잘라 쓸 왼쪽(0이어도 자른다), 화면 비율 그림이면 None
    still: bool = False  # 글자 카드: 움직이지 않음

    @property
    def ease(self) -> int:
        return max(1, min(round(EASE_SECONDS * FPS), self.frames // 2))

    def _s(self, n: float) -> float:
        u = min(max(n / self.ease, 0.0), 1.0)
        return u * u * (3 - 2 * u)

    def state(self, n: float) -> tuple[float, float, float]:
        """(배율, 왼쪽, 위) — 그림 픽셀."""
        if self.still:
            return 1.0, 0.0, 0.0
        s = self._s(n)
        z = (1 + (self.zoom - 1) * s) * (1 + DRIFT * n / max(self.frames, 1))
        cx, cy = 0.5 + (self.cx - 0.5) * s, 0.5 + (self.cy - 0.5) * s
        vw, vh = REGION_W / z, REGION_H / z
        return z, min(max(cx * REGION_W - vw / 2, 0.0), REGION_W - vw), min(max(cy * REGION_H - vh / 2, 0.0), REGION_H - vh)

    def screen(self, px: float, py: float, n: float) -> tuple[float, float]:
        """그림 픽셀(잘라 쓴 뒤) → 화면 좌표."""
        z, left, top = self.state(n)
        k = z * WIDTH / REGION_W
        return (px - left) * k, (py - top) * k

    def exprs(self, var: str) -> tuple[str, str, str]:
        """(배율, 왼쪽, 위) ffmpeg 식. var는 zoompan이면 on, overlay면 OVERLAY_FRAME(t·FPS)."""
        if self.still:
            return "1", "0", "0"
        u = f"min(max({var}/{self.ease},0),1)"
        s = f"(({u})*({u})*(3-2*({u})))"
        z = f"((1+{self.zoom - 1:.4f}*{s})*(1+{DRIFT}*{var}/{max(self.frames, 1)}))"
        left = f"clip(({0.5:.4f}+{self.cx - 0.5:.4f}*{s})*{REGION_W}-{REGION_W}/{z}/2,0,{REGION_W}-{REGION_W}/{z})"
        top = f"clip(({0.5:.4f}+{self.cy - 0.5:.4f}*{s})*{REGION_H}-{REGION_H}/{z}/2,0,{REGION_H}-{REGION_H}/{z})"
        return z, left, top

    def screen_exprs(self, px: float, py: float, var: str) -> tuple[str, str]:
        z, left, top = self.exprs(var)
        k = f"({z}*{WIDTH / REGION_W:.6f})"
        return f"(({px:.2f}-{left})*{k})", f"(({py:.2f}-{top})*{k})"

    def source(self) -> str:
        """[0:v](준비한 그림) → [p]."""
        z, left, top = self.exprs("on")
        crop = f"crop={REGION_W}:{REGION_H}:{self.crop_x}:0," if self.crop_x is not None else ""
        return (f"[0:v]{crop}zoompan=z='{z}':x='{left}':y='{top}':d={self.frames}:s={WIDTH}x{HEIGHT}:fps={FPS},"
                f"setsar=1,format=yuv420p[p]")


@dataclass
class Sprite:
    """표시 그림 하나. anchor = 그림 안에서 대상 자리(화살표 끝·동그라미 가운데)."""

    image: Image.Image
    anchor: tuple[int, int]

    def box(self, x: float, y: float) -> tuple[float, float, float, float]:
        """대상이 화면 (x, y)에 있을 때 그림이 차지하는 자리."""
        left, top = x - self.anchor[0], y - self.anchor[1]
        return left, top, left + self.image.width, top + self.image.height


def fits(box: tuple[float, float, float, float]) -> bool:
    """화면 안(좌우 EDGE, 위 MARK_TOP·아래 MARK_BOTTOM)이고 자막 띠와 겹치지 않는지."""
    x0, y0, x1, y1 = box
    if x0 < EDGE or x1 > WIDTH - EDGE or y0 < MARK_TOP or y1 > MARK_BOTTOM:
        return False
    return y1 <= BAND_TOP or y0 >= BAND_BOTTOM


def _cropped(layer: Image.Image, center: int) -> Sprite:
    bbox = layer.getbbox() or (center, center, center + 1, center + 1)
    return Sprite(layer.crop(bbox), (center - bbox[0], center - bbox[1]))


def _shaded(layer: Image.Image, paint) -> Image.Image:
    """paint로 그린 모양 아래 옅은 그림자를 깔아 밝은 그림에서도 보이게."""
    shade = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    paint(ImageDraw.Draw(shade), SHADE)
    shade = shade.filter(ImageFilter.GaussianBlur(5))
    layer.alpha_composite(shade, (0, 4))
    paint(ImageDraw.Draw(layer), RED)
    return layer


def text_tag(text: str) -> Image.Image | None:
    """흰 글씨 진한 빨간 띠 한 줄(딱 맞게 자른 RGBA). 글자 크기 TAG_SIZE·띠 높이 TAG_HEIGHT로 늘 같고, 글자는 띠 가운데
    (글자의 실제 잉크 기준). 글꼴에 없는 글자는 바꾸거나 빼고(shortform.glyphs), 한 줄에 안 들어가거나 비면 None."""
    text = " ".join(glyphs.safe_ink(text, TAG_INK).split())
    if not limits.strip_marks(text).strip():
        return None
    lines, face = richtext.fit_ink(text, TAG_INK, LABEL_WIDTH, 1)
    if len(lines) != 1 or face.width(lines[0]) > LABEL_WIDTH + 1:
        return None
    layer = Image.new("RGBA", (LABEL_WIDTH + 200, TAG_SIZE * 3), (0, 0, 0, 0))
    height = richtext.ink_height(lines, face, TAG_INK)
    richtext.paint_block(layer, lines, face, layer.width / 2, (layer.height - height) / 2, TAG_INK)
    bbox = layer.getbbox()
    if bbox is None:
        return None
    ink = layer.crop(bbox)
    tag = Image.new("RGBA", (ink.width + TAG_PAD * 2, max(TAG_HEIGHT, ink.height + 12)), (0, 0, 0, 0))
    ImageDraw.Draw(tag).rounded_rectangle((0, 0, tag.width - 1, tag.height - 1), radius=TAG_RADIUS, fill=RED)
    tag.alpha_composite(ink, ((tag.width - ink.width) // 2, (tag.height - ink.height) // 2))
    return tag


def _paste_tag(layer: Image.Image, tag: Image.Image, cx: float, cy: float) -> None:
    layer.alpha_composite(tag, (round(cx - tag.width / 2), round(cy - tag.height / 2)))


def circle_sprites(text: str, radius: float = CIRCLE_RADIUS) -> list[Sprite]:
    """빨간 테두리 동그라미(반지름 radius, 물체 크기에 맞춤) + 글자가 있으면 아래, 안 맞으면 위에 라벨."""
    tag = text_tag(text) if text else None
    variants = (1, -1) if tag is not None else (0,)
    r = round(min(max(radius, CIRCLE_MIN), CIRCLE_MAX))
    sprites = []
    for side in variants:
        c = _CANVAS // 2
        layer = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
        _shaded(layer, lambda d, color: d.ellipse((c - r, c - r, c + r, c + r), outline=color, width=LINE_WIDTH))
        if tag is not None:
            _paste_tag(layer, tag, c, c + side * (r + 14 + tag.height / 2))
        sprites.append(_cropped(layer, c))
    return sprites


def arrow_sprite(text: str, direction: tuple[int, int]) -> Sprite:
    """direction 쪽(꼬리 → 끝)으로 대상을 가리키는 빨간 화살표. 끝은 대상에서 ARROW_GAP 떨어진다. 글자는 꼬리 너머에."""
    dx, dy = direction
    norm = math.hypot(dx, dy)
    ux, uy = dx / norm, dy / norm
    c = _CANVAS // 2
    tip = (c - ux * ARROW_GAP, c - uy * ARROW_GAP)
    tail = (tip[0] - ux * ARROW_LENGTH, tip[1] - uy * ARROW_LENGTH)
    neck = (tip[0] - ux * ARROW_HEAD, tip[1] - uy * ARROW_HEAD)
    half = ARROW_HEAD * 0.55
    head = [tip, (neck[0] - uy * half, neck[1] + ux * half), (neck[0] + uy * half, neck[1] - ux * half)]
    layer = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))

    def paint(d, color):
        d.line([tail, neck], fill=color, width=LINE_WIDTH)
        d.ellipse((tail[0] - LINE_WIDTH / 2, tail[1] - LINE_WIDTH / 2, tail[0] + LINE_WIDTH / 2,
                   tail[1] + LINE_WIDTH / 2), fill=color)
        d.polygon(head, fill=color)

    _shaded(layer, paint)
    tag = text_tag(text) if text else None
    if tag is not None:
        reach = abs(ux) * tag.width / 2 + abs(uy) * tag.height / 2 + 10  # 꼬리 너머로 띠 절반만큼
        _paste_tag(layer, tag, tail[0] - ux * reach, tail[1] - uy * reach)
    return _cropped(layer, c)


def counter_frames(text: str) -> tuple[list[Image.Image], tuple[int, int]] | None:
    """숫자 올라가기 칸들(0 → 값, COUNT_STEPS칸, 끝으로 갈수록 느리게)과 칸 크기. 숫자가 없으면 None."""
    from app.ai.shortform import counter_value

    parsed = counter_value(glyphs.substitute(text))
    if parsed is None:
        return None
    head, value, decimals, tail = parsed
    comma = "," in text
    cells = []
    for k in range(COUNT_STEPS):
        p = k / (COUNT_STEPS - 1)
        shown = value * (1 - (1 - p) ** 3)
        number = f"{shown:,.{decimals}f}" if comma else f"{shown:.{decimals}f}"
        cell = text_tag(f"{head}{number}{tail}")
        if cell is None:
            return None
        cells.append(cell)
    w = max(cell.width for cell in cells)
    h = max(cell.height for cell in cells)
    framed = []
    for cell in cells:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(cell, ((w - cell.width) // 2, (h - cell.height) // 2))
        framed.append(canvas)
    return framed, (w, h)


def place_static(width: int, height: int, x: float, y: float) -> tuple[int, int] | None:
    """라벨·숫자(멈춰 있는 표시) 자리: 대상 (x, y) 가운데, 화면 안으로 밀고 자막 띠와 겹치면 띠 위(대상이 띠 위쪽이면)
    또는 아래로 옮긴다. 둘 다 안 되면 None."""
    left = min(max(x - width / 2, EDGE), WIDTH - EDGE - width)
    top = min(max(y - height / 2, MARK_TOP), MARK_BOTTOM - height)
    if fits((left, top, left + width, top + height)):
        return round(left), round(top)
    above, below = BAND_TOP - height, BAND_BOTTOM
    order = (above, below) if y < CAPTION_CENTER else (below, above)
    for candidate in order:
        if fits((left, candidate, left + width, candidate + height)):
            return round(left), round(candidate)
    return None


def _overlaps(box: tuple[float, float, float, float], others: list) -> bool:
    x0, y0, x1, y1 = box
    return any(x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1 for b in others)


@dataclass
class PlacedMark:
    kind: str
    at: float
    image: Image.Image | None = None  # 동그라미·화살표·라벨
    anchor: tuple[int, int] = (0, 0)
    point: tuple[float, float] = (0.0, 0.0)  # 동그라미·화살표: 그림 픽셀(카메라를 따라감)
    spot: tuple[int, int] = (0, 0)  # 라벨·숫자: 화면 왼쪽 위(멈춤)
    slide: tuple[int, int] = (0, 0)  # 나타나며 이 방향으로 SLIDE만큼 미끄러져 들어온다
    cells: list = field(default_factory=list)  # 숫자 칸들
    cell: tuple[int, int] = (0, 0)


def _frame_of(at: float, camera: Camera) -> int:
    return min(round(at * FPS), camera.frames - 1)


def _anchored_ok(sprite: Sprite, point: tuple[float, float], camera: Camera, at: float) -> bool:
    """카메라를 따라가는 표시가 나타난 때와 장면 끝에 모두 화면 안·자막 띠 밖인지."""
    return all(fits(sprite.box(*camera.screen(*point, n))) for n in (_frame_of(at, camera), camera.frames - 1))


LATE_TAIL = 0.8  # 표시를 늦출 때도 장면 끝 이만큼 전에는 나타나야 읽힌다(ai.shortform.MARK_TAIL과 같다)


def _times(at: float, camera: Camera) -> list[float]:
    """표시가 나타날 때 후보: 계획한 때, 안 맞으면 카메라가 다 다가간 때(장면 끝 LATE_TAIL 전까지만). 다가가기가 느려져
    (EASE_SECONDS × SLOW) 일찍 나타나는 표시가 아직 자막 띠에 걸리는 일이 있다(이슈 #94)."""
    settled = round(camera.ease / FPS, 2)
    late = settled > at and settled <= camera.frames / FPS - LATE_TAIL
    return [at, settled] if late else [at]


def _choose(anchored: list[tuple[dict, tuple[float, float], list[Sprite]]], camera: Camera
            ) -> list[tuple[Sprite, float]] | None:
    """표시마다 (고른 모양, 나타날 때). 하나라도 맞출 수 없으면 None."""
    chosen = []
    for mark, point, sprites in anchored:
        found = next(((sp, at) for at in _times(mark["at"], camera) for sp in sprites
                      if _anchored_ok(sp, point, camera, at)), None)
        if found is None:
            return None
        chosen.append(found)
    return chosen


def _grid(want: float) -> list[float]:
    return sorted((k / 20 for k in range(21)), key=lambda value: (abs(value - want), value))


def plan_camera(frames: int, focus: dict | None, anchored: list, still: bool, crop_x: int | None,
                want: tuple[float, float]) -> tuple[Camera, list[tuple[Sprite, float]], list]:
    """자막 띠를 피하는 카메라와 표시 모양을 고른다. 맞는 것이 없으면 뒤의 표시부터 하나씩 버린다.
    (카메라, 고른 (모양, 나타날 때)들, 남은 표시들)."""
    zoom = 1.0 if still else float((focus or {}).get("zoom") or 1.0)
    zooms = [zoom] if still else [round(zoom + 0.1 * k, 2) for k in range(7) if zoom + 0.1 * k <= ZOOM_LIMIT + 1e-6]
    centers = [(0.5, 0.5)] if still else sorted(
        ((cx, cy) for cy in _grid(want[1]) for cx in _grid(want[0])),
        key=lambda c: (abs(c[0] - want[0]) + abs(c[1] - want[1]), c))
    kept = list(anchored)
    while True:
        for z in zooms:
            for cx, cy in centers:
                camera = Camera(frames, z, cx, cy, crop_x, still)
                chosen = _choose(kept, camera)
                if chosen is not None:
                    return camera, chosen, kept
        if not kept:
            return Camera(frames, zoom, want[0], want[1], crop_x, still), [], []
        kept = kept[:-1]


def prepare_marks(job: SceneJob, plan: dict, frames: int, card: bool) -> tuple[Camera, list[PlacedMark]]:
    """주석 계획 → 카메라와 놓을 표시들(맞출 수 없는 표시는 버린다). 글자 카드는 표시 없이(이슈 #94: 카드가 곧 강조라
    카드의 큰 숫자 위에 동그라미·숫자가 겹쳤다)."""
    try:
        size = drawing.open_photo(job.scene.photo, 512).size
    except drawing.PHOTO_ERRORS:
        size = (REGION_W, REGION_H)
    with Image.open(job.photo) as prepared:
        prepared_width = prepared.width
    focus = plan.get("focus") if isinstance(plan.get("focus"), dict) else None
    marks = [] if card else [m for m in plan.get("marks") or [] if isinstance(m, dict)]
    fx, fy = (focus["x"], focus["y"]) if focus else (
        (sum(m["x"] for m in marks) / len(marks), sum(m["y"] for m in marks) / len(marks)) if marks else (0.5, 0.5))
    focus_px = picture_point(size, fx, fy, prepared_width)
    crop_x = None
    if prepared_width > REGION_W + 1:  # 넓은 그림: focus 둘레를 화면 비율로 잘라 쓴다(왼쪽 끝 0이어도 자른다)
        crop_x = round(min(max(focus_px[0] - REGION_W / 2, 0), prepared_width - REGION_W))
    shift = crop_x or 0
    want = (min(max((focus_px[0] - shift) / REGION_W, 0.0), 1.0), min(max(focus_px[1] / REGION_H, 0.0), 1.0))
    # 그림 비율 1(폭) → 준비한 그림 픽셀, 그리고 다가간 뒤(focus 배율) 화면 픽셀: 물체 크기(r)를 동그라미 반지름으로
    per_width = picture_point(size, 1.0, 0.0, prepared_width)[0] - picture_point(size, 0.0, 0.0, prepared_width)[0]
    near = 1.0 if card else float((focus or {}).get("zoom") or 1.0)
    anchored, loose = [], []
    for mark in marks:
        px, py = picture_point(size, mark["x"], mark["y"], prepared_width)
        point = (px - shift, py)
        if not (0 <= point[0] <= REGION_W and 0 <= point[1] <= REGION_H):
            continue  # 잘라 낸 부분에 있는 대상
        text = str(mark.get("text") or "")
        if mark["type"] == "circle":
            r = mark.get("r")
            radius = (float(r) * per_width * near * WIDTH / REGION_W * CIRCLE_PAD
                      if isinstance(r, (int, float)) and not isinstance(r, bool) and r > 0 else CIRCLE_RADIUS)
            anchored.append((mark, point, circle_sprites(text, radius)))
        elif mark["type"] == "arrow":
            anchored.append((mark, point, [arrow_sprite(text, d) for d in ARROW_DIRECTIONS]))
        else:
            loose.append((mark, point))
    camera, sprites, kept = plan_camera(frames, focus, anchored, card, crop_x, want)
    placed = []
    for (mark, point, _), (sprite, at) in zip(kept, sprites):
        slide = (0, 0)
        if mark["type"] == "arrow":  # 꼬리 쪽에서 대상 쪽으로 미끄러져 들어온다
            tip = sprite.anchor
            cx, cy = sprite.image.width / 2, sprite.image.height / 2
            norm = math.hypot(tip[0] - cx, tip[1] - cy) or 1
            slide = (round((tip[0] - cx) / norm * SLIDE), round((tip[1] - cy) / norm * SLIDE))
        placed.append(PlacedMark(mark["type"], at, sprite.image, sprite.anchor, point, slide=slide))
    taken = []  # 먼저 놓은 표시 자리(라벨·숫자가 다른 표시와 겹쳐 글자가 겹쳐 보이지 않게)
    for item in placed:
        frame = _frame_of(item.at, camera)
        x, y = camera.screen(*item.point, frame)
        taken.append((x - item.anchor[0], y - item.anchor[1], x - item.anchor[0] + item.image.width,
                      y - item.anchor[1] + item.image.height))
    for mark, point in loose:
        sx, sy = camera.screen(*point, _frame_of(mark["at"], camera))
        if mark["type"] == "counter":
            made = counter_frames(str(mark.get("text") or ""))
            if made is None:
                continue
            cells, (w, h) = made
            spot = place_static(w, h, sx, sy)
            if spot is not None and not _overlaps((spot[0], spot[1], spot[0] + w, spot[1] + h), taken):
                taken.append((spot[0], spot[1], spot[0] + w, spot[1] + h))
                placed.append(PlacedMark("counter", mark["at"], spot=spot, cells=cells, cell=(w, h), slide=(0, -SLIDE // 2)))
            continue
        tag = text_tag(str(mark.get("text") or ""))
        if tag is None:
            continue
        spot = place_static(tag.width, tag.height, sx, sy)
        if spot is not None and not _overlaps((spot[0], spot[1], spot[0] + tag.width, spot[1] + tag.height), taken):
            taken.append((spot[0], spot[1], spot[0] + tag.width, spot[1] + tag.height))
            placed.append(PlacedMark("label", mark["at"], tag, spot=spot, slide=(0, -SLIDE // 2)))
    placed.sort(key=lambda m: m.at)
    return camera, placed


# overlay에서 zoompan의 on(0부터)과 같은 프레임 번호. overlay의 n은 ffmpeg 6.1에서 첫 프레임이 1이라 한 프레임 앞선다
OVERLAY_FRAME = f"(t*{FPS})"


def mark_filters(mark: PlacedMark, number: int, png: Path, camera: Camera, current: str, loop: str
                 ) -> tuple[list[str], list[str], str]:
    """표시 하나의 (입력, 필터 줄들, 다음 이름). 나타나기: 알파 0 → 1(MARK_APPEAR초) + 미끄러져 들어오기."""
    at = mark.at
    grow = f"(1-min(max((t-{at:.3f})/{MARK_APPEAR},0),1))"
    fade = f"fade=t=in:st={at:.3f}:d={MARK_APPEAR}:alpha=1"
    if mark.kind == "counter":
        strip = Image.new("RGBA", (mark.cell[0], mark.cell[1] * len(mark.cells)), (0, 0, 0, 0))
        for k, cell in enumerate(mark.cells):
            strip.alpha_composite(cell, (0, k * mark.cell[1]))
        strip.save(png, "PNG", compress_level=1)
        step = COUNT_SECONDS / (len(mark.cells) - 1)
        last = len(mark.cells) - 1
        pick = f"crop={mark.cell[0]}:{mark.cell[1]}:0:'{mark.cell[1]}*min(max(floor((t-{at:.3f})/{step:.4f}),0),{last})'"
        chain = f"[{number}:v]format=rgba,{loop},{pick},{fade}[m{number}]"
    else:
        mark.image.save(png, "PNG", compress_level=1)
        chain = f"[{number}:v]format=rgba,{loop},{fade}[m{number}]"
    if mark.kind in ("circle", "arrow"):
        x, y = camera.screen_exprs(*mark.point, OVERLAY_FRAME)
        x, y = f"{x}-{mark.anchor[0]}", f"{y}-{mark.anchor[1]}"
    else:
        x, y = str(mark.spot[0]), str(mark.spot[1])
    if mark.slide != (0, 0):
        x = f"{x}-{mark.slide[0]}*{grow}"
        y = f"{y}-{mark.slide[1]}*{grow}"
    after = f"k{number}"
    overlay = f"[{current}][m{number}]overlay=x='{x}':y='{y}':shortest=1:enable='gte(t,{at:.3f})'[{after}]"
    return ["-i", str(png)], [chain, overlay], after


class ExplainStyle(StoryStyle):
    name = STYLE

    def __init__(self, look: Look):
        self.look = look
        self.cap = caption_look(look)
        self.small_title, self.big_title = "", []  # 위 고정 제목 없음
        self.accent: tuple | None = None  # 지금 그리는 장면의 강조 색(segment가 장면마다 정한다)

    def extra_seconds(self, index: int, count: int) -> float:
        return 0.0  # 끝 카드 없음(안내는 마지막 장면 위에 겹친다)

    def top_png(self, out: Path) -> bool:
        return False

    def chunk_png(self, text: str, out: Path, scale: float = 1.0, current: int | None = None) -> None:
        """자막 조각 그림(1080×CAPTION_BAND, 투명). 그리기 전에 글꼴에 없는 글자를 바꾸고(℃ → 도 등), 숫자 사이 ~는 테두리가
        붙지 않게 ～로. 먼저 한 줄, 안 되면 두 줄로, 어느 쪽이든 least_size 아래로 줄이지 않는다(이슈 #137). 두 줄로도 넘치는
        아주 긴 조각만 더 줄인다(낱말을 버리지 않게)."""
        text = glyphs.safe_ink(text, self.cap.caption)
        if current is not None:  # 낱말 강조(가라오케)는 숏폼에서 끈다. 켜면 해설형 그대로
            return super().chunk_png(text, out, scale, current)
        ink = self.cap.caption.scaled(scale)
        if self.accent is not None:  # 숏폼: 장면마다 강조 색(app/shortform/accent.py)
            ink = replace(ink, accent=self.accent)
        words = " ".join(text.split("\n")).split()
        lines, face, whole = _fit_lines(text, ink, 1)
        if not whole:
            lines, face, whole = _fit_lines(text, ink, 2)
        if not whole:
            lines, face = richtext.fit_ink(text, ink, TEXT_WIDTH, 2)
            if " ".join(lines).split() != words:  # 두 줄 가장 작은 글자로도 넘쳐 뒷낱말이 버려짐(PR #97 검토 2)
                logger.warning(f"shortform caption overflow, dropped words: {' '.join(words[len(' '.join(lines).split()):])!r}"
                               f" (caption {text!r})")
        layer = Image.new("RGBA", (WIDTH, CAPTION_BAND), (0, 0, 0, 0))
        height = richtext.ink_height(lines, face, ink)
        richtext.paint_block(layer, lines, face, SAFE_LEFT + TEXT_WIDTH / 2, (CAPTION_BAND - height) / 2, ink)
        layer.save(out, "PNG", compress_level=1)

    def chunks(self, job: SceneJob, seconds: float) -> list[tuple[float, float, str]]:
        if job.scene.chunks is not None:
            return list(job.scene.chunks)
        return hold(timed_lines(line_text(job.scene.text, pieces_for(seconds)), seconds))

    def _first(self, job: SceneJob, frames: int, camera: Camera | None = None) -> str:
        """[0:v] → [p]: 영상 조각은 그대로, 글자 카드는 확대·컷 없이 멈춘 그림, 주석 계획이 있는 그림은 focus 쪽 한 컷,
        그 밖의 그림은 해설형 컷."""
        if job.scene.video:
            return source_filter(job, frames, ("1", "0", "0"))
        if is_card(job.scene.photo, job.workdir):
            return (f"[0:v]loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB,"
                    f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[p]")
        if camera is not None:
            return camera.source()
        return photo_cuts(job, frames, self.look.effects.zoom)

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        frames = scene_frames(job.scene.seconds)
        seconds = frames / FPS
        self.accent = job.scene.accent
        # 그림 입력의 시간 단위는 1/25초라 그대로 30fps 시각을 적으면 내림되어, 자막이 한 장 먼저 끝나며 장면 끝도 한 장 잘렸다(이슈 #149)
        loop = f"loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB"
        last_scene = job.index == job.count - 1
        captions_list = []  # (그림, 시작, 끝, 마지막까지, 톡 나타나는가)
        if self.look.captions:
            for chunk_index, (start, end, text) in enumerate(self.chunks(job, seconds), start=1):
                last = end >= seconds - 0.1
                for piece, (png_text, scale, a, b, reading) in enumerate(self._pieces(text, start, end), start=1):
                    png = job.workdir / f"chunk-{job.index}-{chunk_index}-{piece}.png"
                    self.chunk_png(png_text, png, scale, reading)
                    pops = not (job.index == 0 and first_frame(a) == 0)  # 영상의 첫 프레임에 있는 자막은 톡 나타나지 않고 처음부터 제 크기
                    if pops:
                        png = pop_strip(png, job.workdir / f"pop-{job.index}-{chunk_index}-{piece}.png")
                    captions_list.append((png, a, b, last and b >= end - 1e-6, pops))
        camera, inputs, mark_parts, current = None, [], [], "p"
        plan = read_marks(job)
        if plan is not None:
            try:
                camera, marks = prepare_marks(job, plan, frames, is_card(job.scene.photo, job.workdir))
                room = max(INPUTS_MAX - 1 - len(captions_list), 0)
                if len(marks) > room:
                    logger.info(f"shortform marks trimmed for scene {job.index + 1}: {len(marks)} → {room} (input cap)")
                    marks = marks[:room]
                for k, mark in enumerate(marks, start=1):  # 표시는 자막 아래 층
                    more, lines, current = mark_filters(mark, k, job.workdir / f"mark-{job.index}-{k}.png", camera,
                                                        current, loop)
                    inputs += more
                    mark_parts += lines
            except Exception as exc:  # 주석은 덤: 못 그리면 지금처럼(컷 + 자막만)
                logger.warning(f"shortform marks skipped for scene {job.index + 1}: {exc}")
                camera, inputs, mark_parts, current = None, [], [], "p"
        try:  # 렌더가 이 장면에서 실패하면 표시 때문인지 가린다(shortform.render.marks_failure)
            (job.workdir / LAST_SEGMENT).write_text(
                json.dumps({"index": job.index, "marks": len(inputs) // 2 + (camera is not None)}), encoding="utf-8")
        except OSError:
            pass
        card_text = card_text_path(job.workdir, job.index)
        if card_text.is_file():  # 그림 카드 글자 층(이슈 #114): 움직이는 배경 위 제자리(움직임을 넣은 배경 영상도, #128)
            inputs += ["-i", str(card_text)]
            k = len(inputs) // 2
            mark_parts += [f"[{k}:v]format=rgba,{loop}[t{k}]", f"[{current}][t{k}]overlay=0:0:shortest=1[w{k}]"]
            current = f"w{k}"
        parts = [self._first(job, frames, camera), *mark_parts]
        number = len(inputs) // 2
        top = round(CAPTION_CENTER - CAPTION_BAND / 2)
        for png, a, b, to_end, pops in captions_list:
            number += 1
            inputs += ["-i", str(png)]
            # 끝은 열린 구간(lt): between은 양 끝을 다 넣어 b = 다음 조각 a인 프레임에 두 조각이 겹쳐 그려졌다(이슈 #94)
            until = f"gte(t,{a:.3f})" if to_end else f"gte(t,{a:.3f})*lt(t,{b:.3f})"
            pop = f"crop={WIDTH}:{CAPTION_BAND}:0:'{CAPTION_BAND}*min({len(POP)},max(0,n-{first_frame(a)}))'"
            parts.append(f"[{number}:v]format=rgba,{loop}{',' + pop if pops else ''}[c{number}]")
            parts.append(f"[{current}][c{number}]overlay=0:{top}:shortest=1:enable='{until}'[o{number}]")
            current = f"o{number}"
        end = f",fade=t=out:st={max(seconds - END_FADE, 0):.3f}:d={END_FADE}" if last_scene else ""
        parts.append(f"[{current}]format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{end}[v]")
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *source_args(job), *inputs, "-filter_complex", ";".join(parts),
                *segment_tail(frames, out)]
