"""강조 표시(==낱말==)가 든 자막 그리기(숏폼 자막형·정보형).

- 낱말 경계에서 줄을 바꾸고, 맞을 때까지 글자를 줄인다(직접 바꾼 줄은 그대로 두고 그 안에서만 다시 나눈다)
- 굵은 꾸밈 글꼴(검은고딕)에 없는 글자(가운뎃점 등)는 나눔 글꼴로 그 글자만 바꿔 그린다
- 강조 조각은 강조 색, 나머지는 기본 색. 테두리(stroke)는 둘 다 같은 색
"""

import functools
import re

from PIL import Image, ImageDraw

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


class Face:
    """한 크기의 글꼴 한 벌: 주 글꼴 + 없는 글자를 대신 그릴 글꼴."""

    def __init__(self, path: str, size: int, fallback: str | None = None):
        self.path, self.size = path, size
        self.main = drawing.load_font(path, size)
        self.fallback = drawing.load_font(fallback, size) if fallback and fallback != path else None
        self.ascent = self.main.getmetrics()[0]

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
        return sum(font.getlength(part) for span, _ in mark_spans(line) for part, font in self.runs(span))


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
        fallback: str | None = None) -> tuple[list[str], Face]:
    """글자를 줄여 가며 max_lines줄, max_width 폭 안에 맞춘다. 직접 바꾼 줄(\\n)은 줄 수에 들어간다.
    가장 작은 크기로도 안 맞으면 그 크기에서 낱말 단위로 앞쪽만 남긴다."""
    given = [" ".join(part.split()) for part in str(text or "").split("\n")]
    given = [part for part in given if strip_marks(part).strip()] or [" "]
    fallback = fallback or strong_font()
    for size in range(max_size, min_size - 1, -2):
        face = Face(path, size, fallback)
        lines: list[str] = []
        for part in given:
            wrapped = _wrap(part, face, max_width)
            if wrapped is None:
                break
            lines += wrapped
        else:
            if len(lines) <= max_lines:
                return lines, face
    face = Face(path, min_size, fallback)
    lines = []
    for part in given:
        lines += _wrap(part, face, max_width) or [part]
    return lines[:max_lines], face


def line_step(face: Face, gap: float) -> float:
    return face.size * (1 + gap)


def block_height(lines: list[str], face: Face, gap: float) -> float:
    return line_step(face, gap) * (len(lines) - 1) + face.size


def draw_line(draw: ImageDraw.ImageDraw, cx: float, top: float, line: str, face: Face, *, fill, accent, stroke: int = 0,
              stroke_fill=(0, 0, 0, 255), align: str = "center") -> float:
    """한 줄을 그린다(cx는 가운데 정렬이면 가운데, 왼쪽 정렬이면 왼쪽 끝). 그린 폭을 돌려준다."""
    width = face.width(line)
    x = cx - width / 2 if align == "center" else cx
    baseline = top + face.ascent * 0.92  # 글꼴마다 위 여백이 달라 크기 기준으로 살짝 끌어올린다
    for span, marked in mark_spans(line):
        for part, font in face.runs(span):
            draw.text((x, baseline), part, font=font, fill=accent if marked else fill, anchor="ls",
                      stroke_width=stroke, stroke_fill=stroke_fill)
            x += font.getlength(part)
    return width


def draw_block(draw: ImageDraw.ImageDraw, lines: list[str], face: Face, cx: float, top: float, *, fill, accent,
               stroke: int = 0, gap: float = 0.14, align: str = "center") -> tuple[float, float]:
    """줄들을 그린다. (위, 아래) y."""
    step = line_step(face, gap)
    for index, line in enumerate(lines):
        draw_line(draw, cx, top + step * index, line, face, fill=fill, accent=accent, stroke=stroke, align=align)
    return top, top + block_height(lines, face, gap)


__all__ = ["MARK", "Face", "fit", "draw_line", "draw_block", "block_height", "strong_font", "display_font", "has_glyph"]
