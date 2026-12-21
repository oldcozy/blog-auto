"""대표 이미지(cover.py)와 카드뉴스(cards/)가 같이 쓰는 그리기 도구: 글꼴 찾기, 줄 맞추기, 자간 글자, 색, 도형·효과, 사진 열기.

공통 파일(메인 담당)이다. 여기를 고치면 대표 이미지와 카드 그림이 함께 바뀌므로 tests/test_render_baseline.py로 확인한다.
cover.py와 cards/common.py는 예전 이름(_font, _wrap, _clean 등)으로 다시 내보낸다.
글꼴 후보(FONT_PATHS)를 테스트에서 바꿔 끼울 때는 이 모듈의 것을 바꾼다(find_font가 여기 값을 읽는다).
"""

import colorsys
import functools
import math
import random
import re
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, UnidentifiedImageError


# ---------- 글꼴 ----------
FONT_PATHS = (
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
)
# Dockerfile이 설치하는 꾸밈 글꼴. 없으면 기본 글꼴로 대신한다.
DECOR_FONT_DIR = Path("/usr/share/fonts/truetype/cover")


class CoverError(ValueError):
    """사용자에게 설명할 수 있는 커버 생성 오류."""


class CoverFontError(CoverError):
    pass


def find_font(configured: str = "") -> str:
    candidates = (configured,) if configured else FONT_PATHS
    for candidate in candidates:
        try:
            ImageFont.truetype(candidate, 20)
            return candidate
        except OSError:
            continue
    raise CoverFontError("대표 이미지용 한글 글꼴을 찾을 수 없습니다. COVER_FONT_PATH에 사용 가능한 한글 글꼴 경로를 설정해 주세요.")


@functools.lru_cache(maxsize=512)
def load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def usable_font(path) -> bool:
    """글꼴 파일이 있고 열리는지. Pillow는 없는 경로라도 같은 파일 이름을 시스템 글꼴 폴더에서 찾아 버리므로 파일부터 확인한다."""
    if not Path(path).is_file():
        return False
    try:
        load_font(str(path), 20)
        return True
    except OSError:
        return False


# ---------- 글자 다듬기 ----------

DROP_CHARS = re.compile("[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f\u200d\u20e3]")


def clean_text(text: str) -> str:
    """한 줄로 모으고 글꼴에 없는 이모지와 서식 기호를 뺀다."""
    text = DROP_CHARS.sub("", str(text or "")).replace("**", "").replace("==", "")
    return " ".join(text.split())


# ---------- 줄 맞추기 ----------
# 줄 맞추기 알고리즘은 셋이다(fit_lines: 대표 이미지, fit_tracked: 대표 이미지 명조 띠, fit_text: 카드뉴스).
# 결과가 서로 달라 합치지 않는다. 합치면 그림이 바뀐다.


def best_split(text: str, font, positions) -> list[str]:
    split = min(positions, key=lambda i: max(font.getlength(text[:i]), font.getlength(text[i:])))
    return [text[:split].strip(), text[split:].strip()]


def word_wrap(text: str, font, max_width: float) -> list[str]:
    lines: list[str] = []
    for word in text.split(" "):
        if lines and font.getlength(lines[-1] + " " + word) <= max_width:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def wrap(text: str, font, max_width: float, max_lines: int, words_only: bool = False) -> list[str] | None:
    def fits(lines):
        return len(lines) <= max_lines and all(font.getlength(line) <= max_width for line in lines)

    if font.getlength(text) <= max_width:
        return [text]
    if max_lines < 2 or len(text) < 2:
        return None
    spaces = [i for i, ch in enumerate(text) if ch == " "]
    options = []
    if spaces:
        options.append(best_split(text, font, spaces))
        if max_lines > 2:
            options.append(word_wrap(text, font, max_width))
    if not words_only:
        options.append(best_split(text, font, range(1, len(text))))
    return next((lines for lines in options if fits(lines)), None)


def fit_lines(text: str, font_path: str, max_width: float, max_size: int, max_lines: int = 2,
              max_height: float | None = None, gap: float = 0.12) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """글자 크기를 줄여 가며 max_lines줄, max_width 폭(그리고 max_height 높이) 안에 맞춘다.

    띄어쓰기가 있으면 먼저 그 자리에서만 줄을 바꿔 본다(글자를 max_size의 50%까지 줄여서). 안 되면 글자 사이에서도 바꾼다.
    """
    if " " in text and max_lines > 1:
        for size in range(max_size, max(1, round(max_size * 0.5)) - 1, -1):
            font = load_font(font_path, size)
            lines = wrap(text, font, max_width, max_lines, words_only=True)
            if lines and (max_height is None or block_size(lines, font, gap)[1] <= max_height):
                return lines, font
    for size in range(max_size, 0, -1):
        font = load_font(font_path, size)
        lines = wrap(text, font, max_width, max_lines)
        if lines and (max_height is None or block_size(lines, font, gap)[1] <= max_height):
            return lines, font
    raise CoverError("제목이 너무 깁니다. 조금 짧게 적어 주세요.")


def block_size(lines: list[str], font, gap: float = 0.12) -> tuple[int, int]:
    step = font.size * (1 + gap)
    width = max(font.getlength(line) for line in lines)
    return math.ceil(width), math.ceil(step * (len(lines) - 1) + font.size)


def word_lines(text: str, font, max_w: float, max_lines: int) -> list[str] | None:
    """띄어쓰기 기준으로 줄을 나눈다. 줄 수가 같으면 줄 길이가 고르게 되도록 마지막 줄로 낱말을 옮긴다."""
    words = text.split(" ")
    if font.getlength(text) <= max_w:
        return [text]
    best = None
    # 낱말 사이 나눔 위치를 모두 시험하기엔 많으므로 2~3줄까지만 고르게 나눈다
    if max_lines >= 2:
        for i in range(1, len(words)):
            lines = [" ".join(words[:i]), " ".join(words[i:])]
            if all(font.getlength(line) <= max_w for line in lines):
                score = max(font.getlength(line) for line in lines)
                if best is None or score < best[0]:
                    best = (score, lines)
    if best is None and max_lines >= 3:
        for i in range(1, len(words)):
            for j in range(i + 1, len(words)):
                lines = [" ".join(words[:i]), " ".join(words[i:j]), " ".join(words[j:])]
                if all(font.getlength(line) <= max_w for line in lines):
                    score = max(font.getlength(line) for line in lines)
                    if best is None or score < best[0]:
                        best = (score, lines)
    return best[1] if best else None


def fit_text(text: str, font_path: str, max_w: float, max_size: int, min_size: int, max_lines: int = 2):
    """글자 크기를 max_size에서 min_size까지 줄여 max_lines줄에 맞춘다. 그래도 넘치면 끝을 '…'로 줄인다."""
    text = clean_text(text)
    if not text:
        return [], load_font(font_path, max_size)
    # 먼저 띄어쓰기에서만 줄을 바꿔 맞춰 보고(가게 이름이 낱말 중간에서 끊기지 않게), 안 되면 글자 단위로 나눈다
    for size in range(max_size, min_size - 1, -2):
        font = load_font(font_path, size)
        lines = word_lines(text, font, max_w, max_lines)
        if lines:
            return lines, font
    for size in range(max_size, min_size - 1, -2):
        font = load_font(font_path, size)
        lines = wrap(text, font, max_w, max_lines)
        if lines:
            return lines, font
    font = load_font(font_path, min_size)
    while len(text) > 1:
        text = text[:-1].rstrip()
        lines = wrap(text + "…", font, max_w, max_lines)
        if lines:
            return lines, font
    return [text], font


# ---------- 자간 넣은 글자 ----------
# tracked_*는 자간이 글자 크기 대비 비율(대표 이미지), spaced_*는 픽셀(카드뉴스)이다.


def tracked_width(text: str, font, tracking: float) -> float:
    return sum(font.getlength(ch) for ch in text) + tracking * font.size * max(0, len(text) - 1)


def draw_tracked(draw, cx: float, cy: float, text: str, font, tracking: float, **kwargs) -> None:
    """자간을 벌려(tracking: 글자 크기 대비) 가운데 맞춤으로 한 줄을 쓴다."""
    x = cx - tracked_width(text, font, tracking) / 2
    for ch in text:
        draw.text((x, cy), ch, font=font, anchor="lm", **kwargs)
        x += font.getlength(ch) + tracking * font.size


def fit_tracked(text: str, font_path: str, max_width: float, max_size: int, tracking: float,
                 max_lines: int = 2) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """자간을 넣은 폭으로 맞춘다. 띄어쓰기 자리에서 먼저 줄을 바꾼다."""
    for size in range(max_size, 0, -1):
        font = load_font(font_path, size)
        if tracked_width(text, font, tracking) <= max_width:
            return [text], font
        words = text.split(" ")
        if max_lines >= 2 and len(words) > 1:
            best = min(range(1, len(words)),
                       key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:]))))
            lines = [" ".join(words[:best]), " ".join(words[best:])]
            if size >= max_size * 0.5 and all(tracked_width(line, font, tracking) <= max_width for line in lines):
                return lines, font
        if max_lines >= 2 and size < max_size * 0.5 and len(text) > 1:
            half = (len(text) + 1) // 2
            lines = [text[:half].strip(), text[half:].strip()]
            if all(tracked_width(line, font, tracking) <= max_width for line in lines):
                return lines, font
    raise CoverError("제목이 너무 깁니다. 조금 짧게 적어 주세요.")


def spaced_width(text: str, font, spacing: float) -> float:
    return sum(font.getlength(ch) for ch in text) + spacing * max(0, len(text) - 1)


def draw_spaced(draw, x: float, y: float, text: str, font, fill, spacing: float = 4, align: str = "left") -> float:
    """자간을 벌린 한 줄(머리말, 쪽 번호). y는 글자 세로 가운데."""
    text = clean_text(text)
    width = spaced_width(text, font, spacing)
    if align == "center":
        x -= width / 2
    elif align == "right":
        x -= width
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill, anchor="lm")
        x += font.getlength(ch) + spacing
    return width


# ---------- 색 ----------

FALLBACK_HUES = (0.02, 0.08, 0.13, 0.55, 0.62, 0.92)


def hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h % 1, s, v))


def luminance(rgb) -> float:
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def photo_hue(canvas: Image.Image, rng: random.Random) -> float:
    """사진에서 많이 보이면서 채도가 있는 색의 색상값. 무채색 사진이면 기본 색 중 하나."""
    quantized = canvas.resize((48, 48)).quantize(colors=8)
    palette = quantized.getpalette()
    scored = []
    for count, index in quantized.getcolors() or []:
        r, g, b = palette[index * 3:index * 3 + 3]
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s > 0.2 and v > 0.2:
            scored.append((count * s, h))
    scored.sort(reverse=True)
    hue = rng.choice(scored[:2])[1] if scored else rng.choice(FALLBACK_HUES)
    return (hue + rng.uniform(-0.03, 0.03)) % 1


# ---------- 도형·효과 ----------


def star(cx, cy, r):
    return [(cx + (r if i % 2 == 0 else r * 0.45) * math.sin(math.pi * i / 5),
             cy - (r if i % 2 == 0 else r * 0.45) * math.cos(math.pi * i / 5)) for i in range(10)]


def rotate(layer: Image.Image, degrees: float) -> Image.Image:
    return layer.rotate(degrees, resample=Image.Resampling.BICUBIC, expand=True)


@functools.lru_cache(maxsize=64)
def _disk(radius: int):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def draw_outline(draw: ImageDraw.ImageDraw, placed, stroke: int, stroke_fill) -> None:
    """테두리를 직접 그린다: 글자 채움 모양(테두리 없이)을 반지름 stroke 원판으로 넓혀 stroke_fill로 칠한다.

    Pillow stroke_width 테두리(FreeType 윤곽 따라 그리기)는 판과 상관없이 윤곽이 겹친 글자(검은고딕·개구·나눔손글씨펜 등)에서
    바깥 테두리를 빠뜨린다(이슈 #104, #108). 채움 모양만 쓰면 윤곽 방향과 상관없이 같은 둥근 테두리가 된다.
    placed: (x, y, 글자, 글꼴, anchor) 목록(anchor가 없으면 "ls")."""
    mask = Image.new("L", draw.im.size)
    pen = ImageDraw.Draw(mask)
    for item in placed:
        x, y, text, font, *rest = item
        pen.text((x, y), text, font=font, fill=255, anchor=rest[0] if rest else "ls")
    box = mask.getbbox()
    if box is None:
        return
    pad = stroke + 1
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, mask.width), min(box[3] + pad, mask.height))
    grown = cv2.dilate(np.asarray(mask.crop(box)), _disk(stroke))
    draw.bitmap((box[0], box[1]), Image.fromarray(grown), fill=stroke_fill)


def stroked_text(draw: ImageDraw.ImageDraw, xy, text: str, font, *, fill, stroke_width: int = 0, stroke_fill=None,
                 anchor: str = "la") -> None:
    """draw.text(stroke_width=...) 대신: 테두리는 draw_outline으로 직접 그리고 그 위에 글자를 채운다."""
    if stroke_width and text:
        draw_outline(draw, [(xy[0], xy[1], text, font, anchor)], stroke_width, stroke_fill if stroke_fill is not None else fill)
    draw.text(xy, text, font=font, fill=fill, anchor=anchor)


def shadow(layer: Image.Image, offset=(6, 10), blur=10, opacity=110, color=(0, 0, 0)) -> Image.Image:
    pad = blur * 3 + max(abs(o) for o in offset)
    out = Image.new("RGBA", (layer.width + 2 * pad, layer.height + 2 * pad), color + (0,))
    shade = Image.new("RGBA", layer.size, color + (0,))
    shade.putalpha(layer.getchannel("A").point(lambda a: a * opacity // 255))
    out.alpha_composite(shade, (pad + offset[0], pad + offset[1]))
    if blur:
        out = out.filter(ImageFilter.GaussianBlur(blur))
    out.alpha_composite(layer, (pad, pad))
    return out


# ---------- 사진 ----------

PHOTO_ERRORS = (OSError, UnidentifiedImageError, Image.DecompressionBombError)


def open_photo(path, limit: int, resample=Image.Resampling.BICUBIC) -> Image.Image:
    """사진을 열어 방향을 바로잡고 RGB로 바꾼 뒤 긴 변이 limit을 넘으면 줄인다. 열 수 없으면 PHOTO_ERRORS 중 하나가 난다."""
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail((limit, limit), resample)
    return image
