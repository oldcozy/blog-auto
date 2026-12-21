"""강조 표시(==낱말==)가 든 자막 그리기(해설형·쇼츠 자막형·정보형).

- 낱말 경계에서 줄을 바꾸고, 맞을 때까지 글자를 줄인다(직접 바꾼 줄은 그대로 두고 그 안에서만 다시 나눈다)
- 꾸밈 글꼴(검은고딕·개구·나눔펜 등)에 없는 글자(가운뎃점, 드문 한글 등)는 나눔 글꼴로 그 글자만 바꿔 그린다
- 강조 조각은 강조 색, 나머지는 기본 색. 테두리(stroke)는 둘 다 같은 색
- 자막 모양(7단계, app/clips/captions.py)은 Ink 하나로 적는다: 글꼴·색·테두리·부드러운 그림자·상자(paint_block)
"""

import functools
import re
from dataclasses import dataclass, replace
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app import drawing
from app.clips.scenes import MARK, mark_spans, strip_marks

# 굵은 본문 글꼴 후보(Docker 이미지의 fonts-nanum에는 나눔고딕 ExtraBold가 없고 나눔스퀘어 Bold가 있다)
STRONG_FONTS = (
    "/usr/share/fonts/truetype/nanum/NanumSquareB.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicExtraBold.ttf",
)
BLACK_HAN = drawing.DECOR_FONT_DIR / "BlackHanSans-Regular.ttf"


def strong_font() -> str:
    """굵은 본문 글꼴: 나눔스퀘어 Bold, 없으면 설정·기본 한글 글꼴(나눔고딕 Bold)."""
    return next((path for path in STRONG_FONTS if drawing.usable_font(path)), None) or drawing.find_font()


def caption_font() -> str:
    """정보 자막 글꼴: 도현(대표 이미지용 OFL, 음식 콘텐츠에 흔한 굵은 글씨), 없으면 굵은 본문 글꼴."""
    path = drawing.DECOR_FONT_DIR / "DoHyeon-Regular.ttf"
    return str(path) if drawing.usable_font(path) else strong_font()


def display_font() -> str:
    """아주 굵은 제목 글꼴: 검은고딕(대표 이미지용 OFL), 없으면 굵은 본문 글꼴."""
    return str(BLACK_HAN) if drawing.usable_font(BLACK_HAN) else strong_font()


# 자막 모양(7단계)이 쓰는 글꼴. 모두 서버 이미지에 있다(꾸밈 글꼴은 Dockerfile, 나눔은 fonts-nanum). 없으면 굵은 본문 글꼴
NANUM_DIR = "/usr/share/fonts/truetype/nanum/"
FONT_FILES = {
    "hand": str(drawing.DECOR_FONT_DIR / "Gaegu-Bold.ttf"),
    "pen": str(drawing.DECOR_FONT_DIR / "NanumPenScript-Regular.ttf"),
    "dohyeon": str(drawing.DECOR_FONT_DIR / "DoHyeon-Regular.ttf"),
    "jua": str(drawing.DECOR_FONT_DIR / "Jua-Regular.ttf"),
    "serif": NANUM_DIR + "NanumMyeongjoBold.ttf",
    "gothic": NANUM_DIR + "NanumGothic.ttf",
    "barun": NANUM_DIR + "NanumBarunGothicBold.ttf",
}


def font_path(name: str) -> str:
    """글꼴 이름 → 파일. display(검은고딕)·strong(나눔스퀘어 B)과 FONT_FILES의 이름. 없으면 굵은 본문 글꼴."""
    if name == "display":
        return display_font()
    path = FONT_FILES.get(name)
    return path if path and drawing.usable_font(path) else strong_font()


@functools.lru_cache(maxsize=4096)
def has_glyph(path: str, char: str) -> bool:
    """글꼴에 글자가 있는지. 없는 글자는 .notdef(빈 네모 등)로 그려지므로 그 모양과 비교한다."""
    if char.isspace():
        return True
    font = drawing.load_font(path, 40)
    return _shape(font, char) != _shape(font, "\U0010fffd")


def _shape(font, char: str) -> bytes:
    image = Image.new("L", (90, 90))
    ImageDraw.Draw(image).text((15, 15), char, font=font, fill=255)
    return image.tobytes()


@functools.lru_cache(maxsize=8192)
def ink_extent(path: str, size: int, char: str) -> tuple[float, float]:
    """글자 하나를 기준선 원점에 그렸을 때 잉크의 (왼쪽, 오른쪽) x. 잉크가 없으면 (0, 진행폭)."""
    font = drawing.load_font(path, size)
    image = Image.new("L", (size * 3, size * 2))
    ImageDraw.Draw(image).text((size, size * 1.5), char, font=font, fill=255, anchor="ls")
    box = image.getbbox()
    return (box[0] - size, box[2] - size) if box else (0.0, font.getlength(char))


class Face:
    """한 크기의 글꼴 한 벌: 주 글꼴 + 없는 글자를 대신 그릴 글꼴.

    spacing(글자 크기 배율)을 주면 글꼴의 진행폭 대신 잉크 폭 + spacing으로 글자를 잇는다(광학 자간).
    개구(손글씨)는 한글 글자 모양이 좁은데 진행폭이 넓고 글자마다 달라 '소 금빵'처럼 들쭉날쭉 벌어져 보여서 쓴다."""

    SPACE = 0.28  # 광학 자간일 때 띄어쓰기 폭(글자 크기 배율)

    def __init__(self, path: str, size: int, fallback: str | None = None, spacing: float | None = None):
        self.path, self.size, self.spacing = path, size, spacing
        self.fallback_path = fallback if fallback and fallback != path else None
        self.main = drawing.load_font(path, size)
        self.fallback = drawing.load_font(fallback, size) if self.fallback_path else None
        self.ascent = self.main.getmetrics()[0]

    def _path_of(self, font) -> str:
        return self.path if font is self.main else self.fallback_path

    def glyphs(self, part: str, font) -> list[tuple[str, float, float]]:
        """광학 자간: (글자, 그릴 x 보정, 진행폭)."""
        out = []
        for char in part:
            if char.isspace():
                out.append((char, 0.0, self.size * self.SPACE))
                continue
            left, right = ink_extent(self._path_of(font), self.size, char)
            out.append((char, -left, right - left + self.size * self.spacing))
        return out

    def advance(self, part: str, font) -> float:
        """같은 글꼴로 이어지는 글자들의 진행폭(한 번에 잰다: 커닝 포함)."""
        if self.spacing is None:
            return font.getlength(part)
        return sum(step for _, _, step in self.glyphs(part, font))

    def runs(self, text: str) -> list[tuple[str, object]]:
        """글자들을 그릴 글꼴별로 묶는다."""
        result: list[tuple[str, object]] = []
        for char in text:
            font = self.main if self.fallback is None or has_glyph(self.path, char) else self.fallback
            if result and result[-1][1] is font:
                result[-1] = (result[-1][0] + char, font)
            else:
                result.append((char, font))
        return result

    def width(self, line: str) -> float:
        return sum(self.advance(part, font) for span, _ in mark_spans(line) for part, font in self.runs(span))


def _tokens(line: str) -> list[str]:
    """띄어쓰기로 나누되 ==여러 낱말== 강조는 한 덩어리로."""
    return re.findall(r"==[^=]+==\S*|\S+", line) or [line]


def _wrap(line: str, face: Face, max_width: float) -> list[str] | None:
    lines, current = [], ""
    for token in _tokens(line):
        joined = f"{current} {token}" if current else token
        if face.width(joined) <= max_width:
            current = joined
            continue
        if not current or face.width(token) > max_width:
            return None
        lines.append(current)
        current = token
    if current:
        lines.append(current)
    if len(lines) == 2:  # 두 줄이면 한쪽만 길지 않게 가장 고른 자리에서 나눈다
        tokens = _tokens(line)
        splits = [(" ".join(tokens[:i]), " ".join(tokens[i:])) for i in range(1, len(tokens))]
        fitting = [pair for pair in splits if max(face.width(pair[0]), face.width(pair[1])) <= max_width]
        if fitting:
            lines = list(min(fitting, key=lambda pair: max(face.width(pair[0]), face.width(pair[1]))))
    return lines


def fit(text: str, path: str, max_width: float, max_size: int, min_size: int, max_lines: int = 2,
        fallback: str | None = None, spacing: float | None = None) -> tuple[list[str], Face]:
    """글자를 줄여 가며 max_lines줄, max_width 폭 안에 맞춘다. 직접 바꾼 줄(\\n)은 줄 수에 들어간다.
    가장 작은 크기로도 안 맞으면 그 크기에서 낱말 단위로 앞쪽만 남긴다."""
    given = [" ".join(part.split()) for part in str(text or "").split("\n")]
    given = [part for part in given if strip_marks(part).strip()] or [" "]
    fallback = fallback or strong_font()
    for size in range(max_size, min_size - 1, -2):
        face = Face(path, size, fallback, spacing)
        lines: list[str] = []
        for part in given:
            wrapped = _wrap(part, face, max_width)
            if wrapped is None:
                break
            lines += wrapped
        else:
            if len(lines) <= max_lines:
                return lines, face
    face = Face(path, min_size, fallback, spacing)
    lines = []
    for part in given:
        lines += _wrap(part, face, max_width) or [part]
    return lines[:max_lines], face


def line_step(face: Face, gap: float) -> float:
    return face.size * (1 + gap)


def block_height(lines: list[str], face: Face, gap: float) -> float:
    return line_step(face, gap) * (len(lines) - 1) + face.size


WordFill = Callable[[int], tuple | None]  # 낱말 번호(덩어리 전체에서 0부터) → 그 낱말 색(None이면 기본 색)


def _word_spans(line: str, first: int) -> list[tuple[str, bool, int]]:
    """(글자 조각, 강조, 낱말 번호). 띄어쓰기는 앞 낱말에 붙인다."""
    out: list[tuple[str, bool, int]] = []
    word, seen, space = first, False, False
    for span, marked in mark_spans(line):
        for char in span:
            if char.isspace():
                space = True
            elif space and seen:
                word, space = word + 1, False
            else:
                space = False
            seen = seen or not char.isspace()
            if out and out[-1][1] == marked and out[-1][2] == word:
                out[-1] = (out[-1][0] + char, marked, word)
            else:
                out.append((char, marked, word))
    return out


def _outline(draw: ImageDraw.ImageDraw, placed: list[tuple[float, float, str, object]], stroke: int, stroke_fill) -> None:
    """테두리를 직접 그린다: 글자 채움 모양(테두리 없이)을 반지름 stroke 원판으로 넓혀 stroke_fill로 칠한다.

    Pillow 11.3부터 stroke_width 테두리(FreeType 윤곽 따라 그리기)가 윤곽이 겹친 글자에서 바깥 테두리를 빠뜨린다.
    검은고딕(굵은 테두리 자막)의 '아·히·위·는·얇' 둘레에 흰 글자가 바탕에 그대로 닿고 ㅇ 속이 뚫려 '아주'가 '0 주'처럼
    보였다(이슈 #104, 11.0~11.2는 멀쩡). 채움 모양만 쓰면 윤곽 방향과 상관없이 같은 둥근 테두리가 된다."""
    mask = Image.new("L", draw.im.size)
    pen = ImageDraw.Draw(mask)
    for x, y, text, font in placed:
        pen.text((x, y), text, font=font, fill=255, anchor="ls")
    box = mask.getbbox()
    if box is None:
        return
    pad = stroke + 1
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, mask.width), min(box[3] + pad, mask.height))
    grown = cv2.dilate(np.asarray(mask.crop(box)), _disk(stroke))
    draw.bitmap((box[0], box[1]), Image.fromarray(grown), fill=stroke_fill)


@functools.lru_cache(maxsize=64)
def _disk(radius: int):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def draw_line(draw: ImageDraw.ImageDraw, cx: float, top: float, line: str, face: Face, *, fill, accent, stroke: int = 0,
              stroke_fill=(0, 0, 0, 255), align: str = "center", word_fill: WordFill | None = None,
              first_word: int = 0) -> float:
    """한 줄을 그린다(cx는 가운데 정렬이면 가운데, 왼쪽 정렬이면 왼쪽 끝). 그린 폭을 돌려준다.
    word_fill: 낱말마다 색(가라오케). 강조(핵심어)는 늘 강조 색.
    테두리는 줄 전체를 먼저 그리고(_outline) 그 위에 글자를 채운다(뒤 조각의 테두리가 앞 글자를 덮지 않는다)."""
    width = face.width(line)
    x = cx - width / 2 if align == "center" else cx
    baseline = top + face.ascent * 0.92  # 글꼴마다 위 여백이 달라 크기 기준으로 살짝 끌어올린다
    if word_fill is None:
        pieces = [(span, marked, fill) for span, marked in mark_spans(line)]
    else:
        pieces = [(span, marked, word_fill(number) or fill) for span, marked, number in _word_spans(line, first_word)]
    placed: list[tuple[float, float, str, object]] = []  # (x, 기준선, 글자, 글꼴)
    paints: list = []
    for span, marked, color in pieces:
        for part, font in face.runs(span):  # 같은 글꼴로 이어지는 글자는 한 번에 그린다(커닝·진행폭은 글꼴 그대로)
            paint = accent if marked else color
            if face.spacing is None:
                placed.append((x, baseline, part, font))
                paints.append(paint)
            else:
                at = x
                for char, shift, step in face.glyphs(part, font):
                    if not char.isspace():
                        placed.append((at + shift, baseline, char, font))
                        paints.append(paint)
                    at += step
            x += face.advance(part, font)
    if stroke:
        _outline(draw, placed, stroke, stroke_fill)
    for (at, y, text, font), paint in zip(placed, paints):
        draw.text((at, y), text, font=font, fill=paint, anchor="ls")
    return width


def draw_block(draw: ImageDraw.ImageDraw, lines: list[str], face: Face, cx: float, top: float, *, fill, accent,
               stroke: int = 0, stroke_fill=(0, 0, 0, 255), gap: float = 0.14, align: str = "center",
               word_fill: WordFill | None = None) -> tuple[float, float]:
    """줄들을 그린다. (위, 아래) y."""
    step = line_step(face, gap)
    first = 0
    for index, line in enumerate(lines):
        draw_line(draw, cx, top + step * index, line, face, fill=fill, accent=accent, stroke=stroke,
                  stroke_fill=stroke_fill, align=align, word_fill=word_fill, first_word=first)
        first += len(strip_marks(line).split())
    return top, top + block_height(lines, face, gap)


# ---------- 자막 모양 한 벌(7단계) ----------

@dataclass(frozen=True)
class Ink:
    """글자 한 벌의 모양. 크기는 쓰는 자리마다 정하고(size·least), 색·테두리·그림자·상자는 모양마다 같다."""

    font: str  # font_path의 이름(display, strong, hand, pen, dohyeon, jua, serif, gothic)
    size: int
    least: int  # 맞출 때 가장 작은 크기
    fill: tuple = (255, 255, 255, 255)
    accent: tuple | None = None  # 핵심어 색(없으면 fill)
    stroke: int = 0
    stroke_fill: tuple = (0, 0, 0, 255)
    shadow: tuple[int, int, int] | None = None  # 부드러운 그림자 (알파, 흐림, 아래로 px)
    box: tuple | None = None  # 상자 색
    box_lines: bool = False  # True면 줄마다 상자, 아니면 덩어리 하나에 상자 하나
    pad: tuple[int, int] = (0, 0)  # 상자 안 여백(가로, 세로)
    radius: int = 0
    gap: float = 0.1  # 줄 사이(글자 크기 배율)
    spacing: float | None = None  # 광학 자간(글자 사이, 글자 크기 배율). None이면 글꼴 진행폭 그대로(Face)

    def sized(self, size: int, least: int | None = None) -> "Ink":
        return replace(self, size=size, least=self.least if least is None else least)

    def scaled(self, scale: float) -> "Ink":
        """튀어나오는 자막('강하게')처럼 잠깐 크게."""
        if scale == 1.0:
            return self
        return replace(self, size=round(self.size * scale), least=round(self.least * scale),
                       stroke=round(self.stroke * scale))


def fit_ink(text: str, ink: Ink, max_width: float, max_lines: int = 2) -> tuple[list[str], Face]:
    """Ink의 글꼴·크기로 맞춘다(상자가 있으면 여백만큼, 부드러운 그림자가 있으면 번지는 만큼과 테두리만큼 좁게).
    그림자가 없는 모양(굵은 테두리·반투명 띠)은 6단계·4단계와 같은 폭으로 맞춘다."""
    width = max_width - (2 * ink.pad[0] if ink.box else 0) - (2 * (ink.shadow[1] + ink.stroke) if ink.shadow else 0)
    return fit(text, font_path(ink.font), width, ink.size, ink.least, max_lines, strong_font(), ink.spacing)


def ink_height(lines: list[str], face: Face, ink: Ink) -> float:
    return block_height(lines, face, ink.gap)


def _blurred(layer: Image.Image, paint: Callable[[ImageDraw.ImageDraw], None], blur: int) -> None:
    """paint로 그린 그림자를 흐려서 layer에 겹친다(그린 곳 둘레만 흐려 빠르게)."""
    shade = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    paint(ImageDraw.Draw(shade))
    box = shade.getbbox()
    if box is None:
        return
    margin = blur * 3
    box = (max(box[0] - margin, 0), max(box[1] - margin, 0), min(box[2] + margin, layer.width),
           min(box[3] + margin, layer.height))
    part = shade.crop(box).filter(ImageFilter.GaussianBlur(blur)) if blur else shade.crop(box)
    layer.alpha_composite(part, (box[0], box[1]))


def paint_block(layer: Image.Image, lines: list[str], face: Face, x: float, top: float, ink: Ink, *,
                align: str = "center", word_fill: WordFill | None = None) -> tuple[float, float]:
    """Ink 모양으로 줄들을 그린다: 상자 → 그림자 → 글자(테두리). x는 가운데 정렬이면 가운데, 왼쪽 정렬이면 글자 왼쪽 끝.
    (위, 아래) y를 돌려준다."""
    step = line_step(face, ink.gap)
    height = block_height(lines, face, ink.gap)
    accent = ink.accent or ink.fill
    if ink.box:
        draw = ImageDraw.Draw(layer)
        widths = [face.width(line) for line in lines]
        rows = list(enumerate(widths)) if ink.box_lines else [(0, max(widths))]
        for index, width in rows:
            left = x - width / 2 if align == "center" else x
            y = top + step * index
            bottom = (y + face.size if ink.box_lines else top + height) + ink.pad[1] + face.size * 0.1
            draw.rounded_rectangle((left - ink.pad[0], y - ink.pad[1], left + width + ink.pad[0], bottom),
                                   radius=ink.radius, fill=ink.box)
    if ink.shadow:
        alpha, blur, down = ink.shadow
        dark = (0, 0, 0, alpha)
        _blurred(layer, lambda draw: draw_block(draw, lines, face, x, top + down, fill=dark, accent=dark,
                                                stroke=ink.stroke, stroke_fill=dark, gap=ink.gap, align=align), blur)

    def text(draw):
        draw_block(draw, lines, face, x, top, fill=ink.fill, accent=accent, stroke=ink.stroke,
                   stroke_fill=ink.stroke_fill, gap=ink.gap, align=align, word_fill=word_fill)

    if ink.stroke and ink.stroke_fill[3] < 255:  # 반투명 테두리는 따로 그려 겹친다(그림자를 지우지 않게)
        _blurred(layer, text, 0)
    else:
        text(ImageDraw.Draw(layer))
    return top, top + height


__all__ = ["MARK", "Face", "Ink", "fit", "fit_ink", "paint_block", "ink_height", "draw_line", "draw_block",
           "block_height", "strong_font", "display_font", "font_path", "has_glyph"]
