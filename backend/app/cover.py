"""사진을 가운데 잘라 배치하고 한글 문구를 꾸밈 스타일로 얹는 대표 이미지."""

import colorsys
import functools
import io
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, UnidentifiedImageError

SIZE = 900
SAFE = 820  # 글씨 꾸밈이 들어갈 수 있는 최대 폭/높이(가장자리 40px 여백)
FONT_PATHS = (
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
)
# Dockerfile이 설치하는 꾸밈 글꼴. 없으면 기본 글꼴로 대신한다.
DECOR_FONT_DIR = Path("/usr/share/fonts/truetype/cover")
DECOR_FONTS = {
    "hand": "Gaegu-Bold.ttf",
    "pen": "NanumPenScript-Regular.ttf",
    "round": "Jua-Regular.ttf",
    "block": "DoHyeon-Regular.ttf",
    "heavy": "BlackHanSans-Regular.ttf",
}
STYLES: dict[str, str] = {
    "frame": "흰 액자",
    "window": "글자 창",
    "sign": "간판",
    "vertical": "세로 간판",
    "memo": "손글씨",
    "corner": "모서리 라벨",
}
INK = (38, 32, 30)
WHITE = (255, 255, 255)
CREAM = (255, 247, 228)
POINT_BLUE = (47, 91, 255)  # 앱의 포인트 파랑(#2F5BFF)
FALLBACK_HUES = (0.02, 0.08, 0.13, 0.55, 0.62, 0.92)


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


def decor_fonts(base: str) -> dict[str, str]:
    """꾸밈 글꼴 경로. 설치되지 않은 글꼴은 기본 글꼴로 대신한다."""
    fonts = {"base": base}
    for role, name in DECOR_FONTS.items():
        path = DECOR_FONT_DIR / name
        fonts[role] = base
        # Pillow는 없는 경로라도 같은 파일 이름을 시스템 글꼴 폴더에서 찾아 버리므로 파일부터 확인한다.
        if path.is_file():
            try:
                _font(str(path), 20)
                fonts[role] = str(path)
            except OSError:
                pass
    return fonts


@functools.lru_cache(maxsize=512)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def layout(count: int, box: tuple[int, int, int, int] = (0, 0, SIZE, SIZE),
           gutter: int = 0) -> list[tuple[int, int, int, int]]:
    """box 안의 사진 칸. 1장 꽉, 2장 나란히(세로로 긴 자리면 위아래), 3장 큰 칸 하나 + 작은 두 칸, 4장 2×2."""
    if count not in (1, 2, 3, 4):
        raise CoverError("대표 이미지를 만들 사진을 1~4장 선택해 주세요.")
    left, top, right, bottom = box
    w, h, g = right - left, bottom - top, gutter
    wide = w >= h
    if count == 1:
        return [(left, top, right, bottom)]
    if count == 2:
        if wide:
            mid = left + (w - g) // 2
            return [(left, top, mid, bottom), (mid + g, top, right, bottom)]
        mid = top + (h - g) // 2
        return [(left, top, right, mid), (left, mid + g, right, bottom)]
    if count == 3:
        if wide:
            split = left + round((w - g) * 0.58)
            mid = top + (h - g) // 2
            return [(left, top, split, bottom), (split + g, top, right, mid), (split + g, mid + g, right, bottom)]
        split = top + round((h - g) * 0.58)
        mid = left + (w - g) // 2
        return [(left, top, right, split), (left, split + g, mid, bottom), (mid + g, split + g, right, bottom)]
    cx, cy = left + (w - g) // 2, top + (h - g) // 2
    return [(left, top, cx, cy), (cx + g, top, right, cy), (left, cy + g, cx, bottom), (cx + g, cy + g, right, bottom)]


# ---------- 글자 맞추기 ----------

def _best_split(text: str, font, positions) -> list[str]:
    split = min(positions, key=lambda i: max(font.getlength(text[:i]), font.getlength(text[i:])))
    return [text[:split].strip(), text[split:].strip()]


def _word_wrap(text: str, font, max_width: float) -> list[str]:
    lines: list[str] = []
    for word in text.split(" "):
        if lines and font.getlength(lines[-1] + " " + word) <= max_width:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def _wrap(text: str, font, max_width: float, max_lines: int, words_only: bool = False) -> list[str] | None:
    def fits(lines):
        return len(lines) <= max_lines and all(font.getlength(line) <= max_width for line in lines)

    if font.getlength(text) <= max_width:
        return [text]
    if max_lines < 2 or len(text) < 2:
        return None
    spaces = [i for i, ch in enumerate(text) if ch == " "]
    options = []
    if spaces:
        options.append(_best_split(text, font, spaces))
        if max_lines > 2:
            options.append(_word_wrap(text, font, max_width))
    if not words_only:
        options.append(_best_split(text, font, range(1, len(text))))
    return next((lines for lines in options if fits(lines)), None)


def fit_lines(text: str, font_path: str, max_width: float, max_size: int, max_lines: int = 2,
              max_height: float | None = None, gap: float = 0.12) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """글자 크기를 줄여 가며 max_lines줄, max_width 폭(그리고 max_height 높이) 안에 맞춘다.

    띄어쓰기가 있으면 먼저 그 자리에서만 줄을 바꿔 본다(글자를 max_size의 50%까지 줄여서). 안 되면 글자 사이에서도 바꾼다.
    """
    if " " in text and max_lines > 1:
        for size in range(max_size, max(1, round(max_size * 0.5)) - 1, -1):
            font = _font(font_path, size)
            lines = _wrap(text, font, max_width, max_lines, words_only=True)
            if lines and (max_height is None or _block(lines, font, gap)[1] <= max_height):
                return lines, font
    for size in range(max_size, 0, -1):
        font = _font(font_path, size)
        lines = _wrap(text, font, max_width, max_lines)
        if lines and (max_height is None or _block(lines, font, gap)[1] <= max_height):
            return lines, font
    raise CoverError("제목이 너무 깁니다. 조금 짧게 적어 주세요.")


def fit_title(text: str, font_path: str) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """두 줄까지 허용하며 모든 글자가 안전 여백 안에 들어오도록 줄인다."""
    return fit_lines(text, font_path, 780, 88)


def _block(lines: list[str], font, gap: float = 0.12) -> tuple[int, int]:
    step = font.size * (1 + gap)
    width = max(font.getlength(line) for line in lines)
    return math.ceil(width), math.ceil(step * (len(lines) - 1) + font.size)


def _draw_lines(draw, cx: float, top: float, lines, font, gap: float = 0.12, **kwargs) -> None:
    step = font.size * (1 + gap)
    for index, line in enumerate(lines):
        draw.text((cx, top + index * step + font.size / 2), line, font=font, anchor="mm", **kwargs)


# ---------- 색 ----------

def _hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h % 1, s, v))


def _luminance(rgb) -> float:
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def ink_for(background) -> tuple[int, int, int]:
    """배경 위에서 더 잘 읽히는 글자색(진한 먹색 또는 흰색)."""
    return INK if contrast(INK, background) >= contrast(WHITE, background) else WHITE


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


def make_colors(hue: float, rng: random.Random) -> dict:
    other = (hue + rng.choice((0.42, 0.5, 0.58))) % 1
    return {
        "accent": _hsv(hue, 0.72, 0.88),
        "deep": _hsv(hue, 0.78, 0.42),
        "shade": _hsv(hue, 0.8, 0.22),
        "pastel": _hsv(hue, 0.42, 0.98),
        "other": _hsv(other, 0.34, 0.98),
        "badge": _hsv(hue, 0.74, 0.62),
        "tail": _hsv(hue, 0.32, 0.84),
        "fold": _hsv(hue, 0.4, 0.58),
    }


# ---------- 그리기 도구 ----------

def _rot_rect(cx, cy, w, h, degrees):
    a = math.radians(degrees)
    cos, sin = math.cos(a), math.sin(a)
    return [(cx + x * cos - y * sin, cy + x * sin + y * cos)
            for x, y in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))]


def _star(cx, cy, r):
    return [(cx + (r if i % 2 == 0 else r * 0.45) * math.sin(math.pi * i / 5),
             cy - (r if i % 2 == 0 else r * 0.45) * math.cos(math.pi * i / 5)) for i in range(10)]


def _rotate(layer: Image.Image, degrees: float) -> Image.Image:
    return layer.rotate(degrees, resample=Image.Resampling.BICUBIC, expand=True)


def _shadow(layer: Image.Image, offset=(6, 10), blur=10, opacity=110, color=(0, 0, 0)) -> Image.Image:
    pad = blur * 3 + max(abs(o) for o in offset)
    out = Image.new("RGBA", (layer.width + 2 * pad, layer.height + 2 * pad), color + (0,))
    shade = Image.new("RGBA", layer.size, color + (0,))
    shade.putalpha(layer.getchannel("A").point(lambda a: a * opacity // 255))
    out.alpha_composite(shade, (pad + offset[0], pad + offset[1]))
    if blur:
        out = out.filter(ImageFilter.GaussianBlur(blur))
    out.alpha_composite(layer, (pad, pad))
    return out


def _paste_center(target: Image.Image, layer: Image.Image, center) -> None:
    target.alpha_composite(layer, (round(center[0] - layer.width / 2), round(center[1] - layer.height / 2)))


def _place(canvas: Image.Image, group: Image.Image, center) -> Image.Image:
    """꾸밈 묶음을 안전 여백 안에 들어오게 줄여서 사진 위에 얹는다."""
    box = group.getbbox()
    if not box:
        return canvas
    group = group.crop(box)
    scale = min(1.0, SAFE / group.width, SAFE / group.height)
    if scale < 1:
        group = group.resize((max(1, round(group.width * scale)), max(1, round(group.height * scale))),
                             Image.Resampling.LANCZOS)
    margin = (SIZE - SAFE) // 2
    x = min(max(round(center[0] - group.width / 2), margin), SIZE - margin - group.width)
    y = min(max(round(center[1] - group.height / 2), margin), SIZE - margin - group.height)
    canvas.alpha_composite(group, (x, y))
    return canvas


def _group() -> Image.Image:
    return Image.new("RGBA", (1800, 1800))


GROUP_CENTER = (900, 900)


# ---------- 사진 배치 ----------

def _photo_ground(canvas: Image.Image, images: list[Image.Image], box, gutter: int = 0, color=WHITE) -> None:
    """box 안에 사진을 layout 규칙대로 붙인다. 사이 틈은 color."""
    if gutter:
        ImageDraw.Draw(canvas).rectangle(box, fill=color)
    for image, tile in zip(images, layout(len(images), box, gutter)):
        size = (max(1, tile[2] - tile[0]), max(1, tile[3] - tile[1]))
        canvas.paste(ImageOps.fit(image, size, method=Image.Resampling.LANCZOS), tile[:2])


def _fit_sub(text: str, font_path: str, max_width: float, max_size: int):
    if not text:
        return [], None
    return fit_lines(text, font_path, max_width, max_size, max_lines=2)


def _draw_left(draw, x: float, top: float, lines, font, gap: float = 0.12, **kwargs) -> None:
    step = font.size * (1 + gap)
    for index, line in enumerate(lines):
        draw.text((x, top + index * step + font.size / 2), line, font=font, anchor="lm", **kwargs)


# ---------- 스타일 ----------
# 공통: 꾸밈은 사진 가장자리에(가운데 음식은 비움), 그림자·별·효과선 없음, 이름은 썸네일(160px)에서 읽히게 크게.

def _style_frame(images, title, subtitle, fonts, colors, rng):
    """흰 액자: 흰 종이에 사진을 붙이고 아래 흰 칸에 검은 굵은 이름, 부제는 파랑(앱과 같은 말투)."""
    margin, gutter = 36, 10
    width = SIZE - 2 * margin
    lines, tf = fit_lines(title, fonts["heavy"], width, 150, max_height=250, gap=0.08)
    _, th = _block(lines, tf, 0.08)
    sub, sf = _fit_sub(subtitle, fonts["base"], width, 36)
    sh = _block(sub, sf, 0.25)[1] if sub else 0
    panel = 30 + th + (18 + sh if sub else 0) + 44
    canvas = Image.new("RGB", (SIZE, SIZE), WHITE)
    _photo_ground(canvas, images, (margin, margin, SIZE - margin, SIZE - panel), gutter)
    draw = ImageDraw.Draw(canvas)
    top = SIZE - panel + 30
    _draw_left(draw, margin, top, lines, tf, 0.08, fill=(0, 0, 0))
    if sub:
        _draw_left(draw, margin + 2, top + th + 18, sub, sf, 0.25, fill=POINT_BLUE)
    return canvas


def _style_window(images, title, subtitle, fonts, colors, rng):
    """글자 창: 아래 흰 띠에 이름 모양 구멍을 내고 그 속으로 사진이 비친다."""
    lines, tf = fit_lines(title, fonts["heavy"], SIZE - 70, 190, max_height=300, gap=0.02)
    _, th = _block(lines, tf, 0.02)
    sub, sf = _fit_sub(subtitle, fonts["base"], SIZE - 120, 34)
    sh = _block(sub, sf, 0.25)[1] if sub else 0
    band_h = 34 + th + (16 + sh if sub else 0) + 40
    top = SIZE - band_h
    canvas = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(canvas, images, (0, 0, SIZE, SIZE))  # 글자 속에 비칠 사진(화면 전체 배치)
    visible = Image.new("RGB", (SIZE, top))
    _photo_ground(visible, images, (0, 0, SIZE, top))  # 띠 위로 보이는 사진은 띠를 뺀 자리에 맞춰 다시 배치
    mask = Image.new("L", canvas.size, 0)
    _draw_lines(ImageDraw.Draw(mask), SIZE / 2, top + 34, lines, tf, 0.02, fill=255)
    # 밝은 사진에서도 글자가 흰 띠와 구분되게 글자 속 사진을 사진의 진한 색으로 눌러 준다
    inside = Image.blend(ImageEnhance.Brightness(canvas).enhance(0.7),
                         Image.new("RGB", canvas.size, colors["shade"]), 0.35)
    band = Image.new("RGB", canvas.size, WHITE)
    band.paste(inside, mask=mask)
    canvas.paste(band.crop((0, top, SIZE, SIZE)), (0, top))
    canvas.paste(visible, (0, 0))
    if sub:
        _draw_lines(ImageDraw.Draw(canvas), SIZE / 2, top + 34 + th + 16, sub, sf, 0.25, fill=(0, 0, 0))
    return canvas


def _style_sign(images, title, subtitle, fonts, colors, rng):
    """간판: 가게 위 간판처럼 위쪽 색 띠(사진의 진한 색)에 흰 이름."""
    lines, tf = fit_lines(title, fonts["block"], SIZE - 100, 150, max_height=300, gap=0.04)
    _, th = _block(lines, tf, 0.04)
    sub, sf = _fit_sub(subtitle, fonts["block"], SIZE - 140, 44)
    sh = _block(sub, sf, 0.12)[1] if sub else 0
    band_h = 44 + th + (14 + sh if sub else 0) + 40
    canvas = Image.new("RGB", (SIZE, SIZE), colors["deep"])
    _photo_ground(canvas, images, (0, band_h, SIZE, SIZE))
    draw = ImageDraw.Draw(canvas)
    _draw_lines(draw, SIZE / 2, 44, lines, tf, 0.04, fill=WHITE)
    if sub:
        _draw_lines(draw, SIZE / 2, 44 + th + 14, sub, sf, 0.12, fill=colors["pastel"])
    return canvas


VERTICAL_ONE = 7  # 세로 간판 한 줄 최대 글자 수
VERTICAL_TWO = 9  # 두 줄일 때 줄마다 최대 글자 수


def _vertical_columns(title: str) -> list[str] | None:
    """세로 간판 글자 줄(오른쪽 줄부터). 띄어쓰기 자리에서 먼저 나눈다. 너무 길면 None."""
    flat = title.replace(" ", "")
    if len(flat) <= VERTICAL_ONE:
        return [title]
    if len(flat) > 2 * VERTICAL_TWO:
        return None
    words = title.split(" ")
    if len(words) > 1:
        best = min(range(1, len(words)), key=lambda i: max(len("".join(words[:i])), len("".join(words[i:]))))
        columns = [" ".join(words[:best]), " ".join(words[best:])]
        if max(len(c.replace(" ", "")) for c in columns) <= VERTICAL_TWO:
            return columns
    half = (len(flat) + 1) // 2
    return [flat[:half], flat[half:]]


def _vertical_height(text: str, step: float) -> float:
    return sum(step * 0.4 if ch == " " else step for ch in text)


def _draw_vertical(draw, cx: float, top: float, text: str, font, step: float, **kwargs) -> None:
    y = top
    for ch in text:
        if ch == " ":
            y += step * 0.4
            continue
        draw.text((cx, y + step / 2), ch, font=font, anchor="mm", **kwargs)
        y += step


def _style_vertical(images, title, subtitle, fonts, colors, rng):
    """세로 간판: 노포 골목의 세로 간판처럼 오른쪽 색 기둥에 이름을 세로로. 너무 길면 간판 모양으로 대신한다."""
    columns = _vertical_columns(title)
    if columns is None:
        return _style_sign(images, title, subtitle, fonts, colors, rng)
    top, usable = 56, SIZE - 2 * 56
    longest = max(_vertical_height(column, 1.0) for column in columns)
    size = int(min(150 if len(columns) == 1 else 118, usable / longest))
    font = _font(fonts["heavy"], size)
    col_w = size * 1.12
    sub_font, sub_step, sub_text = None, 0.0, ""
    if subtitle:
        sub_text = subtitle[:24]
        sub_size = int(min(34, usable / max(1.0, _vertical_height(sub_text, 1.05))))
        sub_font, sub_step = _font(fonts["base"], sub_size), sub_size * 1.05
    strip = round(len(columns) * col_w + (sub_step + 20 if sub_font else 0) + 60)
    canvas = Image.new("RGB", (SIZE, SIZE), colors["deep"])
    _photo_ground(canvas, images, (0, 0, SIZE - strip, SIZE))
    draw = ImageDraw.Draw(canvas)
    x = SIZE - 30 - col_w / 2
    for column in columns:  # 오른쪽 줄부터 읽는다
        _draw_vertical(draw, x, top, column, font, size, fill=WHITE)
        x -= col_w
    if sub_font:
        _draw_vertical(draw, x + col_w / 2 - 14 - sub_step / 2, top + 4, sub_text, sub_font, sub_step,
                       fill=colors["pastel"])
    return canvas


def _style_memo(images, title, subtitle, fonts, colors, rng):
    """손글씨: 사진 위에 펜으로 쓴 듯한 흰 이름과 형광펜 밑줄. 아래쪽만 살짝 어둡게 깔아 읽히게."""
    canvas = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(canvas, images, (0, 0, SIZE, SIZE))
    canvas = canvas.convert("RGBA")
    ramp = Image.new("L", (1, 256))
    ramp.putdata([0 if i < 140 else min(150, (i - 140) * 150 // 100) for i in range(256)])
    shade = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shade.putalpha(ramp.resize(canvas.size))
    canvas.alpha_composite(shade)

    lines, tf = fit_lines(title, fonts["hand"], 780, 180, max_height=340, gap=-0.04)
    _, th = _block(lines, tf, -0.04)
    sub, sf = _fit_sub(subtitle, fonts["pen"], 700, 70)
    sh = _block(sub, sf, 0.0)[1] if sub else 0
    layer = Image.new("RGBA", (SIZE, 100 + sh + th + 60))
    draw = ImageDraw.Draw(layer)
    y = 40
    if sub:
        _draw_left(draw, 40, y, sub, sf, 0.0, fill=WHITE)
        y += sh + 6
    # 마지막 줄 아래쪽에 형광펜(글자 뒤에 깔리게 먼저 그림)
    last_w = tf.getlength(lines[-1])
    base_y = y + th - tf.size * 0.18
    points = [(30 + i * (last_w + 30) / 14, base_y + rng.uniform(-4, 4)) for i in range(15)]
    draw.line(points, fill=colors["pastel"] + (235,), width=max(14, round(tf.size * 0.2)), joint="curve")
    _draw_left(draw, 40, y, lines, tf, -0.04, fill=WHITE)
    box = layer.getbbox()
    layer = _rotate(layer.crop(box) if box else layer, rng.uniform(1.5, 3.5))
    canvas.alpha_composite(layer, (44, max(30, SIZE - 50 - layer.height)))
    return canvas.convert("RGB")


def _style_corner(images, title, subtitle, fonts, colors, rng):
    """모서리 라벨: 디저트 상자에 붙이는 라벨처럼 왼쪽 아래 모서리에 붙은 연한 색 종이(오른쪽 위만 둥글게)."""
    canvas = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(canvas, images, (0, 0, SIZE, SIZE))
    padx, pady = 44, 34
    lines, tf = fit_lines(title, fonts["round"], 700, 140, max_height=270, gap=0.06)
    tw, th = _block(lines, tf, 0.06)
    sub, sf = _fit_sub(subtitle, fonts["round"], 640, 40)
    sw, sh = _block(sub, sf, 0.15) if sub else (0, 0)
    w = max(tw, sw) + 2 * padx
    h = th + (12 + sh if sub else 0) + 2 * pady + 10
    top = SIZE - h
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((-60, top, w, SIZE + 60), radius=56, fill=colors["pastel"],
                           corners=(False, True, False, False))
    ink = colors["shade"]
    _draw_left(draw, padx, top + pady, lines, tf, 0.06, fill=ink)
    if sub:
        _draw_left(draw, padx + 2, top + pady + th + 12, sub, sf, 0.15, fill=ink)
    return canvas


RENDERERS = {
    "frame": _style_frame,
    "window": _style_window,
    "sign": _style_sign,
    "vertical": _style_vertical,
    "memo": _style_memo,
    "corner": _style_corner,
}


def pick_style(style: str, previous_style: str, rng: random.Random) -> str:
    if style == "random":
        choices = [key for key in STYLES if key != previous_style]
        return rng.choice(choices)
    if style not in STYLES:
        raise CoverError("알 수 없는 꾸밈 스타일입니다.")
    return style


def create_cover(paths: list[Path], title: str, subtitle: str = "", font_path: str = "",
                 style: str = "random", previous_style: str = "", seed: int | None = None) -> tuple[bytes, str]:
    """사진 1~4장과 문구로 900×900 JPEG를 만들고 (JPEG, 실제로 쓴 스타일 id)를 돌려준다."""
    rng = random.Random(seed)
    style = pick_style(style, previous_style, rng)
    layout(len(paths))  # 장수 확인
    fonts = decor_fonts(find_font(font_path))
    images = []
    for path in paths:
        try:
            with Image.open(path) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
                images.append(image)
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise CoverError("선택한 사진 파일을 열 수 없습니다. 사진을 확인해 주세요.") from exc

    title = " ".join(title.split())
    subtitle = " ".join(subtitle.split())
    sample = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(sample, images, (0, 0, SIZE, SIZE))
    colors = make_colors(photo_hue(sample, rng), rng)
    canvas = RENDERERS[style](images, title, subtitle, fonts, colors, rng)
    output = io.BytesIO()
    canvas.convert("RGB").save(output, "JPEG", quality=92, optimize=True)
    return output.getvalue(), style
