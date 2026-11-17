"""사진을 가운데 잘라 배치하고 한글 문구를 꾸밈 스타일로 얹는 대표 이미지."""

import colorsys
import functools
import io
import math
import random
from dataclasses import dataclass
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
# 명조(basic-serif). 꾸밈 글꼴 폴더에 있으면 그것, 없으면 fonts-nanum이 까는 나눔명조, 그것도 없으면 기본 글꼴
SERIF_FONT = "NanumMyeongjo-ExtraBold.ttf"
SERIF_SYSTEM_PATHS = (
    "/usr/share/fonts/truetype/nanum/NanumMyeongjoExtraBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumMyeongjoBold.ttf",
)
STYLES: dict[str, str] = {
    "frame": "흰 액자",
    "window": "글자 창",
    "sign": "간판",
    "vertical": "세로 간판",
    "memo": "손글씨",
    "corner": "모서리 라벨",
    # 예전 스타일(2026-11-17 사용자 결정으로 새 6종과 함께 유지). 사진 한가운데에 꾸밈 덩어리를 얹는다
    "basic": "기본",
    "basic-glass": "기본: 흐린 유리 띠",
    "basic-tint": "기본: 사진색 띠",
    "basic-serif": "기본: 명조 띠",
    "sticker": "손글씨 스티커",
    "bubble": "말풍선",
    "tape": "마스킹 테이프",
    "retro": "레트로 간판",
    "badge": "도장 배지",
}
# 꾸밈 옮기기(화면에서 끌기). free: 아무 데나 / band: 가로 띠라 위아래로만 / corner: 가까운 모서리로 붙음
# / anchor: 틀이 정해져 있어 ANCHORS의 자리 중에서만(끌기 대신 버튼)
MOVES = {
    "frame": "anchor", "window": "anchor", "sign": "anchor", "vertical": "anchor",
    "memo": "free", "corner": "corner",
    "basic": "band", "basic-glass": "band", "basic-tint": "band", "basic-serif": "band",
    "sticker": "free", "bubble": "free", "tape": "free", "retro": "free", "badge": "free",
}
ANCHORS = {
    "frame": ("bottom", "top"),
    "window": ("bottom", "top"),
    "sign": ("top", "bottom"),
    "vertical": ("right", "left"),
}
CORNERS = ("bl", "br", "tl", "tr")


@dataclass
class Place:
    """꾸밈 위치. center는 꾸밈 덩어리 가운데의 0~1 비율 좌표(없으면 스타일 기본 자리), anchor는 정해진 자리 이름.

    렌더러는 실제로 그린 꾸밈 영역을 box(픽셀)에 남긴다(화면이 끌기 손잡이를 그 자리에 그린다).
    """

    center: tuple[float, float] | None = None
    anchor: str | None = None
    box: tuple[int, int, int, int] | None = None
    photo_seed: int | None = None  # 사진 배치·자르기 무작위 값(None이면 기본 배치, 가운데 자르기)


def _band_top(place: "Place", band_h: int, default_top: int) -> int:
    """가로 띠의 위쪽 y. 위치가 오면 띠 가운데를 그 높이에 두되 화면 밖으로 나가지 않게."""
    top = default_top
    if place.center is not None:
        top = round(place.center[1] * SIZE - band_h / 2)
    top = min(max(top, 0), max(0, SIZE - band_h))
    place.box = (0, top, SIZE, min(SIZE, top + band_h))
    return top


# 화면에서 스타일을 묶어 보여 줄 때 쓰는 묶음(GET /api/cover/styles의 group)
STYLE_GROUPS = {
    "new": ("frame", "window", "sign", "vertical", "memo", "corner"),
    "basic": ("basic", "basic-glass", "basic-tint", "basic-serif"),
    "classic": ("sticker", "bubble", "tape", "retro", "badge"),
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
    fonts["serif"] = base
    for candidate in (DECOR_FONT_DIR / SERIF_FONT, *map(Path, SERIF_SYSTEM_PATHS)):
        if candidate.is_file():
            try:
                _font(str(candidate), 20)
                fonts["serif"] = str(candidate)
                break
            except OSError:
                continue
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


def _place(canvas: Image.Image, group: Image.Image, center, place: "Place | None" = None) -> Image.Image:
    """꾸밈 묶음을 안전 여백 안에 들어오게 줄여서 사진 위에 얹는다(가운데가 center, 화면 밖으로는 못 나감)."""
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
    if place is not None:
        place.box = (x, y, x + group.width, y + group.height)
    return canvas


def _group() -> Image.Image:
    return Image.new("RGBA", (1800, 1800))


GROUP_CENTER = (900, 900)


# ---------- 사진 배치 ----------

# 사진 배치 변형(0은 기본 layout). 넓은 자리 기준의 비율 칸이고, 세로로 긴 자리면 가로·세로를 바꿔 쓴다.
# 칸 순서는 사용자가 누른 사진 순서이고 첫 칸이 늘 가장 크다(2장 기본 변형만 반반).
PHOTO_VARIANTS: dict[int, list[list[tuple[float, float, float, float]]]] = {
    2: [
        [(0, 0, 0.62, 1), (0.62, 0, 1, 1)],  # 왼쪽 큰 칸
        [(0, 0, 1, 0.6), (0, 0.6, 1, 1)],  # 위 큰 칸
    ],
    3: [
        [(0, 0, 1, 0.6), (0, 0.6, 0.5, 1), (0.5, 0.6, 1, 1)],  # 위 큰 칸 + 아래 둘
        [(0, 0, 0.66, 1), (0.66, 0, 1, 0.5), (0.66, 0.5, 1, 1)],  # 더 큰 왼쪽 칸
    ],
    4: [
        [(0, 0, 0.62, 1), (0.62, 0, 1, 1 / 3), (0.62, 1 / 3, 1, 2 / 3), (0.62, 2 / 3, 1, 1)],  # 왼쪽 큰 칸 + 오른쪽 셋
        [(0, 0, 1, 0.62), (0, 0.62, 1 / 3, 1), (1 / 3, 0.62, 2 / 3, 1), (2 / 3, 0.62, 1, 1)],  # 위 큰 칸 + 아래 셋
    ],
}


def _variant_tiles(count: int, box, gutter: int, variant: int) -> list[tuple[int, int, int, int]]:
    """variant 0은 layout() 그대로, 1부터는 PHOTO_VARIANTS 칸을 box 크기에 맞춰 픽셀로(안쪽 경계에만 틈)."""
    if variant == 0 or count not in PHOTO_VARIANTS:
        return layout(count, box, gutter)
    left, top, right, bottom = box
    w, h = right - left, bottom - top
    tiles = []
    for fx0, fy0, fx1, fy1 in PHOTO_VARIANTS[count][variant - 1]:
        if h > w:  # 세로로 긴 자리: 가로·세로를 바꾼다
            fx0, fy0, fx1, fy1 = fy0, fx0, fy1, fx1
        x0, x1 = left + round(fx0 * w), left + round(fx1 * w)
        y0, y1 = top + round(fy0 * h), top + round(fy1 * h)
        half = gutter / 2
        tiles.append((
            x0 + (round(half) if fx0 > 0 else 0), y0 + (round(half) if fy0 > 0 else 0),
            x1 - (gutter - round(half) if fx1 < 1 else 0), y1 - (gutter - round(half) if fy1 < 1 else 0),
        ))
    return tiles


def _fit(image: Image.Image, size: tuple[int, int], rng: random.Random | None) -> Image.Image:
    """칸 크기에 맞게 자른다. rng가 있으면 자르는 위치(가운데 근처)와 확대(1~1.25배)를 무작위로."""
    if rng is None:
        return ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)
    zoom = rng.uniform(1.0, 1.25)
    centering = (rng.uniform(0.3, 0.7), rng.uniform(0.3, 0.7))
    bigger = (max(1, round(size[0] * zoom)), max(1, round(size[1] * zoom)))
    fitted = ImageOps.fit(image, bigger, method=Image.Resampling.LANCZOS, centering=centering)
    x = round((bigger[0] - size[0]) * centering[0])
    y = round((bigger[1] - size[1]) * centering[1])
    return fitted.crop((x, y, x + size[0], y + size[1]))


def _photo_ground(canvas: Image.Image, images: list[Image.Image], box, gutter: int = 0, color=WHITE,
                  seed: int | None = None) -> None:
    """box 안에 사진을 붙인다. 사이 틈은 color.

    seed가 없으면 기본 배치(layout)에 가운데 자르기. 있으면 그 값으로 배치 변형과 사진마다 자르는 위치·확대를 고른다
    (같은 seed면 늘 같은 결과라 한 이미지 안에서 여러 번 불러도 맞는다).
    """
    rng = random.Random(seed) if seed is not None else None
    count = len(images)
    variant = rng.randrange(len(PHOTO_VARIANTS.get(count, [])) + 1) if rng else 0
    if gutter:
        ImageDraw.Draw(canvas).rectangle(box, fill=color)
    for image, tile in zip(images, _variant_tiles(count, box, gutter, variant)):
        size = (max(1, tile[2] - tile[0]), max(1, tile[3] - tile[1]))
        canvas.paste(_fit(image, size, rng), tile[:2])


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

def _style_frame(images, title, subtitle, fonts, colors, rng, place):
    """흰 액자: 흰 종이에 사진을 붙이고 아래 흰 칸에 검은 굵은 이름, 부제는 파랑(앱과 같은 말투)."""
    margin, gutter = 36, 10
    width = SIZE - 2 * margin
    lines, tf = fit_lines(title, fonts["heavy"], width, 150, max_height=250, gap=0.08)
    _, th = _block(lines, tf, 0.08)
    sub, sf = _fit_sub(subtitle, fonts["base"], width, 36)
    sh = _block(sub, sf, 0.25)[1] if sub else 0
    panel = 30 + th + (18 + sh if sub else 0) + 44
    canvas = Image.new("RGB", (SIZE, SIZE), WHITE)
    if place.anchor == "top":  # 이름 칸이 위, 사진이 아래
        _photo_ground(canvas, images, (margin, panel, SIZE - margin, SIZE - margin), gutter, seed=place.photo_seed)
        top = margin
        place.box = (0, 0, SIZE, panel)
    else:
        _photo_ground(canvas, images, (margin, margin, SIZE - margin, SIZE - panel), gutter, seed=place.photo_seed)
        top = SIZE - panel + 30
        place.box = (0, SIZE - panel, SIZE, SIZE)
    draw = ImageDraw.Draw(canvas)
    _draw_left(draw, margin, top, lines, tf, 0.08, fill=(0, 0, 0))
    if sub:
        _draw_left(draw, margin + 2, top + th + 18, sub, sf, 0.25, fill=POINT_BLUE)
    return canvas


def _style_window(images, title, subtitle, fonts, colors, rng, place):
    """글자 창: 아래 흰 띠에 이름 모양 구멍을 내고 그 속으로 사진이 비친다."""
    lines, tf = fit_lines(title, fonts["heavy"], SIZE - 70, 190, max_height=300, gap=0.02)
    _, th = _block(lines, tf, 0.02)
    sub, sf = _fit_sub(subtitle, fonts["base"], SIZE - 120, 34)
    sh = _block(sub, sf, 0.25)[1] if sub else 0
    band_h = 34 + th + (16 + sh if sub else 0) + 40
    top = 0 if place.anchor == "top" else SIZE - band_h
    place.box = (0, top, SIZE, top + band_h)
    canvas = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(canvas, images, (0, 0, SIZE, SIZE), seed=place.photo_seed)  # 글자 속에 비칠 사진(화면 전체 배치)
    visible = Image.new("RGB", (SIZE, SIZE - band_h))
    _photo_ground(visible, images, (0, 0, SIZE, SIZE - band_h), seed=place.photo_seed)  # 띠 밖으로 보이는 사진은 띠를 뺀 자리에 맞춰 다시 배치
    mask = Image.new("L", canvas.size, 0)
    _draw_lines(ImageDraw.Draw(mask), SIZE / 2, top + 34, lines, tf, 0.02, fill=255)
    # 밝은 사진에서도 글자가 흰 띠와 구분되게 글자 속 사진을 사진의 진한 색으로 눌러 준다
    inside = Image.blend(ImageEnhance.Brightness(canvas).enhance(0.7),
                         Image.new("RGB", canvas.size, colors["shade"]), 0.35)
    band = Image.new("RGB", canvas.size, WHITE)
    band.paste(inside, mask=mask)
    canvas.paste(band.crop((0, top, SIZE, top + band_h)), (0, top))
    canvas.paste(visible, (0, band_h if place.anchor == "top" else 0))
    if sub:
        _draw_lines(ImageDraw.Draw(canvas), SIZE / 2, top + 34 + th + 16, sub, sf, 0.25, fill=(0, 0, 0))
    return canvas


def _style_sign(images, title, subtitle, fonts, colors, rng, place):
    """간판: 가게 위 간판처럼 위쪽 색 띠(사진의 진한 색)에 흰 이름."""
    lines, tf = fit_lines(title, fonts["block"], SIZE - 100, 150, max_height=300, gap=0.04)
    _, th = _block(lines, tf, 0.04)
    sub, sf = _fit_sub(subtitle, fonts["block"], SIZE - 140, 44)
    sh = _block(sub, sf, 0.12)[1] if sub else 0
    band_h = 44 + th + (14 + sh if sub else 0) + 40
    canvas = Image.new("RGB", (SIZE, SIZE), colors["deep"])
    band_top = SIZE - band_h if place.anchor == "bottom" else 0
    place.box = (0, band_top, SIZE, band_top + band_h)
    if band_top:
        _photo_ground(canvas, images, (0, 0, SIZE, band_top), seed=place.photo_seed)
    else:
        _photo_ground(canvas, images, (0, band_h, SIZE, SIZE), seed=place.photo_seed)
    draw = ImageDraw.Draw(canvas)
    _draw_lines(draw, SIZE / 2, band_top + 44, lines, tf, 0.04, fill=WHITE)
    if sub:
        _draw_lines(draw, SIZE / 2, band_top + 44 + th + 14, sub, sf, 0.12, fill=colors["pastel"])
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


def _style_vertical(images, title, subtitle, fonts, colors, rng, place):
    """세로 간판: 노포 골목의 세로 간판처럼 오른쪽 색 기둥에 이름을 세로로. 너무 길면 간판 모양으로 대신한다."""
    columns = _vertical_columns(title)
    if columns is None:
        return _style_sign(images, title, subtitle, fonts, colors, rng, Place(photo_seed=place.photo_seed))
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
    strip_left = 0 if place.anchor == "left" else SIZE - strip
    place.box = (strip_left, 0, strip_left + strip, SIZE)
    if strip_left:
        _photo_ground(canvas, images, (0, 0, strip_left, SIZE), seed=place.photo_seed)
    else:
        _photo_ground(canvas, images, (strip, 0, SIZE, SIZE), seed=place.photo_seed)
    draw = ImageDraw.Draw(canvas)
    x = strip_left + strip - 30 - col_w / 2
    for column in columns:  # 오른쪽 줄부터 읽는다
        _draw_vertical(draw, x, top, column, font, size, fill=WHITE)
        x -= col_w
    if sub_font:
        _draw_vertical(draw, x + col_w / 2 - 14 - sub_step / 2, top + 4, sub_text, sub_font, sub_step,
                       fill=colors["pastel"])
    return canvas


def _style_memo(images, title, subtitle, fonts, colors, rng, place):
    """손글씨: 사진 위에 펜으로 쓴 듯한 흰 이름과 형광펜 밑줄. 아래쪽만 살짝 어둡게 깔아 읽히게."""
    canvas = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(canvas, images, (0, 0, SIZE, SIZE), seed=place.photo_seed)
    canvas = canvas.convert("RGBA")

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
    x, y = 44, max(30, SIZE - 50 - layer.height)
    if place.center is not None:
        x = round(place.center[0] * SIZE - layer.width / 2)
        y = round(place.center[1] * SIZE - layer.height / 2)
    x = min(max(x, 20), max(20, SIZE - 20 - layer.width))
    y = min(max(y, 20), max(20, SIZE - 20 - layer.height))
    # 흰 글씨가 읽히게 글씨가 있는 높이 둘레만 어둡게(기본 자리면 예전처럼 아래쪽 그라데이션)
    if place.center is None:
        profile = [0 if i < 140 else min(150, (i - 140) * 150 // 100) for i in range(256)]
        ramp = Image.new("L", (1, 256))
        ramp.putdata(profile)
        alpha = ramp.resize(canvas.size)
    else:
        top, bottom = y - 40, y + layer.height + 40
        column = [round(150 * max(0.0, 1 - max(top - i, i - bottom, 0) / 160)) for i in range(SIZE)]
        ramp = Image.new("L", (1, SIZE))
        ramp.putdata(column)
        alpha = ramp.resize(canvas.size)
    shade = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shade.putalpha(alpha)
    canvas.alpha_composite(shade)
    canvas.alpha_composite(layer, (x, y))
    place.box = (x, y, min(SIZE, x + layer.width), min(SIZE, y + layer.height))
    return canvas.convert("RGB")


def _style_corner(images, title, subtitle, fonts, colors, rng, place):
    """모서리 라벨: 디저트 상자에 붙이는 라벨처럼 왼쪽 아래 모서리에 붙은 연한 색 종이(오른쪽 위만 둥글게)."""
    canvas = Image.new("RGB", (SIZE, SIZE))
    _photo_ground(canvas, images, (0, 0, SIZE, SIZE), seed=place.photo_seed)
    padx, pady = 44, 34
    lines, tf = fit_lines(title, fonts["round"], 700, 140, max_height=270, gap=0.06)
    tw, th = _block(lines, tf, 0.06)
    sub, sf = _fit_sub(subtitle, fonts["round"], 640, 40)
    sw, sh = _block(sub, sf, 0.15) if sub else (0, 0)
    w = max(tw, sw) + 2 * padx
    h = th + (12 + sh if sub else 0) + 2 * pady + 10
    corner = place.anchor if place.anchor in CORNERS else "bl"
    right, upper = corner[1] == "r", corner[0] == "t"
    x0, x1 = (SIZE - w, SIZE + 60) if right else (-60, w)
    y0, y1 = (-60, h) if upper else (SIZE - h, SIZE + 60)
    # 화면 안쪽을 향한 모서리 하나만 둥글게(Pillow 순서: 왼위, 오른위, 오른아래, 왼아래)
    rounded = {"bl": (False, True, False, False), "br": (True, False, False, False),
               "tl": (False, False, True, False), "tr": (False, False, False, True)}[corner]
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((x0, y0, x1, y1), radius=56, fill=colors["pastel"], corners=rounded)
    ink = colors["shade"]
    left = (SIZE - w if right else 0) + padx
    top = (pady + 6 if upper else SIZE - h + pady)
    _draw_left(draw, left, top, lines, tf, 0.06, fill=ink)
    if sub:
        _draw_left(draw, left + 2, top + th + 12, sub, sf, 0.15, fill=ink)
    place.box = (max(0, x0), max(0, y0), min(SIZE, x1), min(SIZE, y1))
    return canvas


# ---------- 예전 스타일(사진 위 가운데에 얹는 꾸밈) ----------

def _style_basic(canvas, title, subtitle, fonts, colors, rng, place):
    """굵은 흰 글씨와 어두운 띠(처음부터 있던 모양)."""
    lines, title_font = fit_title(title, fonts["base"])
    subtitle_size = 34
    subtitle_font = _font(fonts["base"], subtitle_size)
    while subtitle_font.getlength(subtitle) > 780 and subtitle_size > 1:
        subtitle_size -= 1
        subtitle_font = _font(fonts["base"], subtitle_size)
    title_height = title_font.size + 18
    height = len(lines) * title_height + (subtitle_size + 30 if subtitle else 0)
    top = _band_top(place, height + 48, (SIZE - height) // 2 - 28) + 28
    overlay = Image.new("RGBA", canvas.size)
    ImageDraw.Draw(overlay).rectangle((0, top - 28, SIZE, top + height + 20), fill=(0, 0, 0, 155))
    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    for index, line in enumerate(lines):
        draw.text((450, top + index * title_height), line, font=title_font, anchor="mt",
                  fill="white", stroke_width=2, stroke_fill=(0, 0, 0, 200))
    if subtitle:
        draw.text((450, top + len(lines) * title_height + 12), subtitle, font=subtitle_font,
                  anchor="mt", fill="white", stroke_width=1, stroke_fill="black")
    return canvas


def _style_sticker(canvas, title, subtitle, fonts, colors, rng):
    """흰 둥근 스티커에 손글씨 제목, 형광펜 부제, 위에 테이프 조각. 살짝 기울어짐."""
    lines, tf = fit_lines(title, fonts["hand"], 700, 100)
    tw, th = _block(lines, tf)
    sub, sf, sw, sh = [], None, 0, 0
    if subtitle:
        sub, sf = fit_lines(subtitle, fonts["pen"], 620, 64, max_lines=1)
        sw, sh = _block(sub, sf)
    padx, pady, gap, m = 54, 42, (16 if sub else 0), 40
    w, h = max(tw, sw, 300) + 2 * padx, th + gap + sh + 2 * pady
    layer = Image.new("RGBA", (w + 2 * m, h + 2 * m))
    ImageDraw.Draw(layer).rounded_rectangle((m, m, m + w, m + h), radius=30, fill=(255, 253, 247, 255))
    cx = m + w / 2
    if sub:
        sy = m + pady + th + gap
        mark = Image.new("RGBA", layer.size)
        skew = rng.uniform(-4, 4)
        ImageDraw.Draw(mark).polygon(
            [(cx - sw / 2 - 12, sy + sh * 0.5 + skew), (cx + sw / 2 + 12, sy + sh * 0.5 - skew),
             (cx + sw / 2 + 8, sy + sh + 4), (cx - sw / 2 - 8, sy + sh + 4)], fill=colors["pastel"] + (200,))
        layer.alpha_composite(mark)
    draw = ImageDraw.Draw(layer)
    _draw_lines(draw, cx, m + pady, lines, tf, fill=INK)
    if sub:
        _draw_lines(draw, cx, sy, sub, sf, fill=colors["deep"])
    tape = Image.new("RGBA", layer.size)
    ImageDraw.Draw(tape).polygon(
        _rot_rect(cx + rng.uniform(-0.15, 0.15) * w, m + 4, 150, 44, rng.uniform(-9, 9)),
        fill=colors["other"] + (190,))
    layer.alpha_composite(tape)
    sticker = _shadow(_rotate(layer, rng.choice((-1, 1)) * rng.uniform(1.5, 4)), (5, 10), 12, 120)
    group = _group()
    _paste_center(group, sticker, GROUP_CENTER)
    return group


def _style_bubble(canvas, title, subtitle, fonts, colors, rng):
    """두꺼운 테두리 말풍선과 꼬리, 모서리에 강조 선. 만화 같은 진한 그림자."""
    lines, tf = fit_lines(title, fonts["round"], 640, 104)
    tw, th = _block(lines, tf)
    sub, sf, sw, sh = [], None, 0, 0
    if subtitle:
        sub, sf = fit_lines(subtitle, fonts["round"], 600, 46, max_lines=1)
        sw, sh = _block(sub, sf)
    padx, pady, gap, m, line = 66, 46, (18 if sub else 0), 90, 7
    w, h = max(tw, sw, 260) + 2 * padx, th + gap + sh + 2 * pady
    radius = min(h // 2, 110)
    layer = Image.new("RGBA", (w + 2 * m, h + 2 * m + 40))
    draw = ImageDraw.Draw(layer)
    left, top, right, bottom = m, m, m + w, m + h
    draw.rounded_rectangle((left, top, right, bottom), radius=radius, fill=WHITE, outline=INK, width=line)
    side = rng.choice((-1, 1))
    reach = max(radius * 0.8, w * 0.2)
    if side < 0:
        x1 = left + reach
        x2, tip = x1 + 64, (x1 - 34, bottom + 78)
    else:
        x2 = right - reach
        x1, tip = x2 - 64, (x2 + 34, bottom + 78)
    draw.polygon([(x1, bottom - line - 2), (x2, bottom - line - 2), tip], fill=WHITE)
    draw.line([(x1, bottom - 3), tip], fill=INK, width=line)
    draw.line([(x2, bottom - 3), tip], fill=INK, width=line)
    # 꼬리 반대쪽 위 모서리에 "번쩍" 선 세 개
    corner = (right - radius * 0.29, top + radius * 0.29) if side < 0 else (left + radius * 0.29, top + radius * 0.29)
    for angle in (20, 45, 70):
        a = math.radians(angle)
        dx, dy = math.cos(a) * -side, -math.sin(a)
        draw.line([(corner[0] + dx * 22, corner[1] + dy * 22), (corner[0] + dx * 62, corner[1] + dy * 62)],
                  fill=INK, width=8)
    _draw_lines(draw, left + w / 2, top + pady, lines, tf, fill=INK)
    if sub:
        _draw_lines(draw, left + w / 2, top + pady + th + gap, sub, sf, fill=colors["deep"])
    bubble = _shadow(_rotate(layer, rng.uniform(-3, 3)), (10, 10), 0, 120, INK)
    group = _group()
    _paste_center(group, bubble, GROUP_CENTER)
    return group


def _tape_strip(lines, font, fill, angle):
    tw, th = _block(lines, font)
    padx, pady, tooth = 70, 26, 13
    w, h = tw + 2 * padx, th + 2 * pady
    teeth = max(3, round(h / (tooth * 1.6)))
    left = [(0 if i % 2 == 0 else tooth, h * i / (2 * teeth)) for i in range(2 * teeth + 1)]
    right = [(w if i % 2 == 0 else w - tooth, h * i / (2 * teeth)) for i in range(2 * teeth, -1, -1)]
    layer = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(layer)
    draw.polygon(left + right, fill=fill + (234,))
    for y in (4, h - 5):
        draw.line((tooth, y, w - tooth, y), fill=(255, 255, 255, 70), width=3)
    _draw_lines(draw, w / 2, pady, lines, font, fill=ink_for(fill))
    return _shadow(_rotate(layer, angle), (3, 6), 6, 90)


def _style_tape(canvas, title, subtitle, fonts, colors, rng):
    """반투명 마스킹 테이프 띠(끝은 지그재그)가 비스듬히 붙고 그 위에 글씨. 부제는 다른 색 테이프."""
    lines, tf = fit_lines(title, fonts["block"], 680, 100)
    sign = rng.choice((-1, 1))
    main = _tape_strip(lines, tf, colors["pastel"], sign * rng.uniform(3, 7))
    group = _group()
    if not subtitle:
        _paste_center(group, main, GROUP_CENTER)
        return group
    sub, sf = fit_lines(subtitle, fonts["block"], 600, 48, max_lines=1)
    small = _tape_strip(sub, sf, colors["other"], -sign * rng.uniform(2, 5))
    cy = GROUP_CENTER[1] - small.height / 3
    _paste_center(group, main, (GROUP_CENTER[0], cy))
    _paste_center(group, small, (GROUP_CENTER[0] + rng.uniform(-60, 60),
                                 cy + main.height / 2 + small.height / 2 - 40))
    return group


def _style_retro(canvas, title, subtitle, fonts, colors, rng):
    """두꺼운 글꼴에 색 외곽선과 입체 그림자를 겹친 간판 글씨. 부제는 별 달린 알약 띠."""
    lines, tf = fit_lines(title, fonts["heavy"], 680, 118)
    stroke, depth = max(3, tf.size // 14), max(4, tf.size // 11)
    tw, th = _block(lines, tf, 0.08)
    sub, sf, pw, ph = [], None, 0, 0
    if subtitle:
        sub, sf = fit_lines(subtitle, fonts["round"], 520, 44, max_lines=1)
        sw, sh = _block(sub, sf)
        star = sf.size * 0.42
        pw, ph = sw + 2 * 34 + 4 * star, sh + 2 * 16
    m = 30
    w = round(max(tw + 2 * stroke + depth, pw)) + 2 * m
    h = round(th + 2 * stroke + depth + (26 + ph if sub else 0)) + 2 * m
    layer = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(layer)
    cx, top = w / 2, m + stroke
    for k in range(depth, 0, -1):
        _draw_lines(draw, cx + k, top + k, lines, tf, 0.08, fill=colors["shade"],
                    stroke_width=stroke, stroke_fill=colors["shade"])
    _draw_lines(draw, cx, top, lines, tf, 0.08, fill=CREAM, stroke_width=stroke, stroke_fill=colors["badge"])
    if sub:
        py = m + th + 2 * stroke + depth + 26
        draw.rounded_rectangle((cx - pw / 2, py, cx + pw / 2, py + ph), radius=ph / 2, fill=colors["shade"],
                               outline=CREAM, width=3)
        _draw_lines(draw, cx, py + 16, sub, sf, fill=CREAM)
        for x in (cx - pw / 2 + 22 + star / 2, cx + pw / 2 - 22 - star / 2):
            draw.polygon(_star(x, py + ph / 2, star), fill=colors["pastel"])
    sign = _shadow(_rotate(layer, rng.uniform(-4, 4)), (0, 8), 14, 110)
    group = _group()
    _paste_center(group, sign, GROUP_CENTER)
    return group


def _style_badge(canvas, title, subtitle, fonts, colors, rng):
    """톱니 테두리 원형 배지(점선 안쪽 테두리)에 부제, 제목은 아래 리본 띠. 배지는 도장처럼 기울어짐."""
    radius = 170
    size = 2 * radius + 20
    badge = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(badge)
    c = size / 2
    teeth = 40
    draw.polygon([(c + (radius if i % 2 == 0 else radius - 14) * math.cos(math.pi * i / teeth),
                   c + (radius if i % 2 == 0 else radius - 14) * math.sin(math.pi * i / teeth))
                  for i in range(2 * teeth)], fill=colors["badge"])
    ink = ink_for(colors["badge"])
    inner = radius - 32
    for start in range(0, 360, 12):
        draw.arc((c - inner, c - inner, c + inner, c + inner), start, start + 7, fill=ink, width=4)
    if subtitle:
        sub, sf = fit_lines(subtitle, fonts["round"], inner * 1.42, 56, max_lines=3, max_height=inner * 1.25)
        _, sh = _block(sub, sf)
        _draw_lines(draw, c, c - sh / 2, sub, sf, fill=ink)
    else:
        for dx in (-62, 0, 62):
            draw.polygon(_star(c + dx, c + (0 if dx == 0 else 8), 34 if dx == 0 else 26), fill=ink)
    badge = _shadow(_rotate(badge, rng.choice((-1, 1)) * rng.uniform(5, 14)), (4, 8), 10, 110)

    lines, tf = fit_lines(title, fonts["block"], 700, 88)
    tw, th = _block(lines, tf)
    padx, pady, tail, drop = 50, 20, 56, 22
    w, h = tw + 2 * padx, th + 2 * pady
    ribbon = Image.new("RGBA", (w + 2 * tail, h + drop))
    draw = ImageDraw.Draw(ribbon)
    x0, x1 = tail, tail + w
    for edge, out in ((x0, 0), (x1, w + 2 * tail)):
        inward = edge + (40 if edge == x0 else -40)
        notch = out + (24 if edge == x0 else -24)
        draw.polygon([(out, drop), (inward, drop), (inward, h + drop), (out, h + drop), (notch, drop + h / 2)],
                     fill=colors["tail"])
        draw.polygon([(edge, h), (inward, h + drop), (inward, h)], fill=colors["fold"])
    draw.rectangle((x0, 0, x1, h), fill=CREAM)
    _draw_lines(draw, x0 + w / 2, pady, lines, tf, fill=colors["shade"])
    ribbon = _shadow(_rotate(ribbon, rng.uniform(-2, 2)), (3, 8), 10, 110)

    group = _group()
    total = badge.height + ribbon.height - 110
    top = GROUP_CENTER[1] - total / 2
    _paste_center(group, badge, (GROUP_CENTER[0], top + badge.height / 2))
    _paste_center(group, ribbon, (GROUP_CENTER[0], top + total - ribbon.height / 2))
    return group


# ---------- basic 묶음(사진 위를 가로지르는 반투명 띠 + 가운데 이름) ----------

def _tracked_width(text: str, font, tracking: float) -> float:
    return sum(font.getlength(ch) for ch in text) + tracking * font.size * max(0, len(text) - 1)


def _draw_tracked(draw, cx: float, cy: float, text: str, font, tracking: float, **kwargs) -> None:
    """자간을 벌려(tracking: 글자 크기 대비) 가운데 맞춤으로 한 줄을 쓴다."""
    x = cx - _tracked_width(text, font, tracking) / 2
    for ch in text:
        draw.text((x, cy), ch, font=font, anchor="lm", **kwargs)
        x += font.getlength(ch) + tracking * font.size


def _fit_tracked(text: str, font_path: str, max_width: float, max_size: int, tracking: float,
                 max_lines: int = 2) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """자간을 넣은 폭으로 맞춘다. 띄어쓰기 자리에서 먼저 줄을 바꾼다."""
    for size in range(max_size, 0, -1):
        font = _font(font_path, size)
        if _tracked_width(text, font, tracking) <= max_width:
            return [text], font
        words = text.split(" ")
        if max_lines >= 2 and len(words) > 1:
            best = min(range(1, len(words)),
                       key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:]))))
            lines = [" ".join(words[:best]), " ".join(words[best:])]
            if size >= max_size * 0.5 and all(_tracked_width(line, font, tracking) <= max_width for line in lines):
                return lines, font
        if max_lines >= 2 and size < max_size * 0.5 and len(text) > 1:
            half = (len(text) + 1) // 2
            lines = [text[:half].strip(), text[half:].strip()]
            if all(_tracked_width(line, font, tracking) <= max_width for line in lines):
                return lines, font
    raise CoverError("제목이 너무 깁니다. 조금 짧게 적어 주세요.")


def _style_basic_glass(canvas, title, subtitle, fonts, colors, rng, place):
    """흐린 유리 띠: 띠 자리의 사진만 뿌옇게 흐리고 밝게 덮어 김 서린 창처럼. 글씨는 사진의 가장 진한 색."""
    lines, tf = fit_lines(title, fonts["heavy"], 760, 120, max_height=260, gap=0.06)
    _, th = _block(lines, tf, 0.06)
    sub, sf = _fit_sub(subtitle, fonts["base"], 720, 34)
    sh = _block(sub, sf, 0.2)[1] if sub else 0
    band_h = 46 + th + (16 + sh if sub else 0) + 46
    top = _band_top(place, band_h, round((SIZE - band_h) / 2))
    box = (0, top, SIZE, top + band_h)
    frosted = canvas.crop(box).filter(ImageFilter.GaussianBlur(22)).convert("RGBA")
    frosted.alpha_composite(Image.new("RGBA", frosted.size, (255, 255, 255, 120)))
    canvas.alpha_composite(frosted, box[:2])
    draw = ImageDraw.Draw(canvas)
    ink = colors["shade"]
    _draw_lines(draw, SIZE / 2, top + 46, lines, tf, 0.06, fill=ink)
    if sub:
        _draw_lines(draw, SIZE / 2, top + 46 + th + 16, sub, sf, 0.2, fill=ink)
    return canvas


def _style_basic_tint(canvas, title, subtitle, fonts, colors, rng, place):
    """사진색 띠: 사진에서 뽑은 진한 색의 얇은 반투명 띠를 아래쪽 1/3에. 부제가 이름 위에 작게."""
    lines, tf = fit_lines(title, fonts["block"], 800, 110, max_height=230, gap=0.04)
    _, th = _block(lines, tf, 0.04)
    sub, sf = _fit_sub(subtitle, fonts["block"], 760, 40)
    sh = _block(sub, sf, 0.12)[1] if sub else 0
    band_h = 30 + (sh + 10 if sub else 0) + th + 34
    top = _band_top(place, band_h, min(SIZE - band_h - 60, round(SIZE * 0.64 - band_h / 2)))
    overlay = Image.new("RGBA", canvas.size)
    ImageDraw.Draw(overlay).rectangle((0, top, SIZE, top + band_h), fill=colors["shade"] + (205,))
    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    y = top + 30
    if sub:
        _draw_lines(draw, SIZE / 2, y, sub, sf, 0.12, fill=colors["pastel"])
        y += sh + 10
    _draw_lines(draw, SIZE / 2, y, lines, tf, 0.04, fill=WHITE)
    return canvas


def _style_basic_serif(canvas, title, subtitle, fonts, colors, rng, place):
    """명조 띠: 넉넉한 어두운 반투명 띠에 자간을 벌린 명조 이름, 부제는 위에 작게."""
    tracking = 0.12
    lines, tf = _fit_tracked(title, fonts["serif"], 780, 104, tracking)
    step = tf.size * 1.18
    th = step * (len(lines) - 1) + tf.size
    sub_font = None
    if subtitle:
        size = 30
        sub_font = _font(fonts["base"], size)
        while _tracked_width(subtitle, sub_font, 0.08) > 760 and size > 12:
            size -= 1
            sub_font = _font(fonts["base"], size)
    sh = sub_font.size if sub_font else 0
    band_h = 64 + (sh + 26 if sub_font else 0) + th + 66
    top = _band_top(place, band_h, round((SIZE - band_h) / 2))
    overlay = Image.new("RGBA", canvas.size)
    ImageDraw.Draw(overlay).rectangle((0, top, SIZE, top + band_h), fill=(0, 0, 0, 170))
    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    y = top + 64
    if sub_font:
        if _tracked_width(subtitle, sub_font, 0.08) <= 760:
            _draw_tracked(draw, SIZE / 2, y + sh / 2, subtitle, sub_font, 0.08, fill=(255, 255, 255, 220))
        y += sh + 26
    for index, line in enumerate(lines):
        _draw_tracked(draw, SIZE / 2, y + index * step + tf.size / 2, line, tf, tracking, fill=WHITE)
    return canvas


RENDERERS = {
    "frame": _style_frame,
    "window": _style_window,
    "sign": _style_sign,
    "vertical": _style_vertical,
    "memo": _style_memo,
    "corner": _style_corner,
}
# 예전 스타일: 사진을 꽉 채운 캔버스(RGBA)를 받아 캔버스나 꾸밈 묶음을 돌려준다
LEGACY_RENDERERS = {
    "basic": _style_basic,
    "basic-glass": _style_basic_glass,
    "basic-tint": _style_basic_tint,
    "basic-serif": _style_basic_serif,
    "sticker": _style_sticker,
    "bubble": _style_bubble,
    "tape": _style_tape,
    "retro": _style_retro,
    "badge": _style_badge,
}


def pick_style(style: str, previous_style: str, rng: random.Random) -> str:
    if style == "random":
        choices = [key for key in STYLES if key != previous_style]
        return rng.choice(choices)
    if style not in STYLES:
        raise CoverError("알 수 없는 꾸밈 스타일입니다.")
    return style


@dataclass
class CoverResult:
    data: bytes
    style: str
    box: tuple[float, float, float, float] | None  # 꾸밈 영역(왼, 위, 오른, 아래) 0~1 비율
    move: str  # MOVES 값
    anchor: str | None  # 정해진 자리 스타일이면 실제로 쓴 자리, 모서리 라벨이면 모서리


def _check_place(style: str, position: tuple[float, float] | None, anchor: str | None,
                 chosen_randomly: bool) -> Place:
    """요청한 위치를 스타일에 맞게 정리한다. 범위 밖 좌표·쓸 수 없는 자리 이름은 오류(랜덤으로 고른 스타일이면 무시)."""
    move = MOVES[style]
    if position is not None:
        x, y = position
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise CoverError("꾸밈 위치는 0~1 사이 비율로 보내 주세요.")
    if anchor is not None and move == "anchor" and anchor not in ANCHORS[style]:
        if not chosen_randomly:
            raise CoverError("이 스타일에서 쓸 수 없는 자리예요.")
        anchor = None
    if move == "anchor":
        return Place(anchor=anchor or ANCHORS[style][0])
    if move == "corner":
        if position is not None:  # 끌어 놓은 곳에서 가장 가까운 모서리
            anchor = ("t" if position[1] < 0.5 else "b") + ("l" if position[0] < 0.5 else "r")
        elif anchor not in CORNERS:
            anchor = None
        return Place(anchor=anchor or "bl")
    if move == "band" and position is not None:
        return Place(center=(0.5, position[1]))  # 가로 띠는 위아래로만
    return Place(center=position)


def render_cover(paths: list[Path], title: str, subtitle: str = "", font_path: str = "",
                 style: str = "random", previous_style: str = "", seed: int | None = None,
                 position: tuple[float, float] | None = None, anchor: str | None = None,
                 photo_seed: int | None = None, decor_seed: int | None = None) -> CoverResult:
    """사진 1~4장과 문구로 900×900 JPEG를 만든다.

    position은 꾸밈 덩어리 가운데의 0~1 비율 좌표(화면에서 끌어 놓은 곳). 꾸밈이 화면 밖으로 나가지 않게 서버가 맞춘다.
    anchor는 틀이 정해진 스타일(frame·window·sign·vertical)의 자리 이름(ANCHORS). 같은 seed면 위치만 바뀐다.
    무작위 값은 둘로 나뉜다: photo_seed(사진 배치 변형·자르는 위치·확대)와 decor_seed(랜덤 스타일 고르기·꾸밈 색·변형).
    seed 하나만 오면(예전 요청) 둘 다 그 값. 꾸밈 색은 기본 배치 사진에서 뽑아 사진 배치가 바뀌어도 그대로다.
    """
    if photo_seed is None:
        photo_seed = seed
    if decor_seed is None:
        decor_seed = seed
    rng = random.Random(decor_seed)
    chosen_randomly = style == "random"
    style = pick_style(style, previous_style, rng)
    place = _check_place(style, position, anchor, chosen_randomly)
    place.photo_seed = photo_seed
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
    _photo_ground(sample, images, (0, 0, SIZE, SIZE))  # 색 뽑기용 기본 배치(사진 배치가 바뀌어도 색은 그대로)
    colors = make_colors(photo_hue(sample, rng), rng)
    if style in LEGACY_RENDERERS:
        ground = Image.new("RGB", (SIZE, SIZE))
        _photo_ground(ground, images, (0, 0, SIZE, SIZE), seed=photo_seed)
        canvas = ground.convert("RGBA")
        renderer = LEGACY_RENDERERS[style]
        if MOVES[style] == "band":
            result = renderer(canvas, title, subtitle, fonts, colors, rng, place)
        else:
            result = renderer(canvas, title, subtitle, fonts, colors, rng)
        if result is not canvas and result.size != canvas.size:
            # 같은 seed면 다른 무작위 값이 그대로 나오게 흔들림 값은 늘 뽑고, 위치를 받았으면 쓰지 않는다
            jitter = (0, 0) if style == "basic" else (rng.uniform(-16, 16), rng.uniform(-16, 16))
            center = ((place.center[0] * SIZE, place.center[1] * SIZE) if place.center is not None
                      else (450 + jitter[0], 450 + jitter[1]))
            canvas = _place(canvas, result, center, place)
        else:
            canvas = result
    else:
        canvas = RENDERERS[style](images, title, subtitle, fonts, colors, rng, place)
    output = io.BytesIO()
    canvas.convert("RGB").save(output, "JPEG", quality=92, optimize=True)
    box = tuple(round(v / SIZE, 4) for v in place.box) if place.box else None
    return CoverResult(output.getvalue(), style, box, MOVES[style], place.anchor)


def create_cover(paths: list[Path], title: str, subtitle: str = "", font_path: str = "",
                 style: str = "random", previous_style: str = "", seed: int | None = None,
                 position: tuple[float, float] | None = None, anchor: str | None = None,
                 photo_seed: int | None = None, decor_seed: int | None = None) -> tuple[bytes, str]:
    """사진 1~4장과 문구로 900×900 JPEG를 만들고 (JPEG, 실제로 쓴 스타일 id)를 돌려준다."""
    result = render_cover(paths, title, subtitle, font_path, style, previous_style, seed, position, anchor,
                          photo_seed, decor_seed)
    return result.data, result.style
