"""사진을 가운데 잘라 배치하고 한글 문구를 꾸밈 스타일로 얹는 대표 이미지."""

import colorsys
import functools
import io
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, UnidentifiedImageError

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
    "basic": "기본",
    "sticker": "손글씨 스티커",
    "bubble": "말풍선",
    "tape": "마스킹 테이프",
    "retro": "레트로 간판",
    "badge": "도장 배지",
}
INK = (38, 32, 30)
WHITE = (255, 255, 255)
CREAM = (255, 247, 228)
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


def layout(count: int) -> list[tuple[int, int, int, int]]:
    if count == 1:
        return [(0, 0, SIZE, SIZE)]
    if count == 2:
        return [(0, 0, 450, 900), (450, 0, 900, 900)]
    if count == 3:
        return [(0, 0, 900, 450), (0, 450, 450, 900), (450, 450, 900, 900)]
    if count == 4:
        return [(0, 0, 450, 450), (450, 0, 900, 450), (0, 450, 450, 900), (450, 450, 900, 900)]
    raise CoverError("대표 이미지를 만들 사진을 1~4장 선택해 주세요.")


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


def _wrap(text: str, font, max_width: float, max_lines: int) -> list[str] | None:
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
    options.append(_best_split(text, font, range(1, len(text))))
    return next((lines for lines in options if fits(lines)), None)


def fit_lines(text: str, font_path: str, max_width: float, max_size: int, max_lines: int = 2,
              max_height: float | None = None, gap: float = 0.12) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """글자 크기를 줄여 가며 max_lines줄, max_width 폭(그리고 max_height 높이) 안에 맞춘다."""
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


# ---------- 스타일 ----------

def _style_basic(canvas, title, subtitle, fonts, colors, rng):
    """굵은 흰 글씨와 어두운 띠(처음부터 있던 모양)."""
    lines, title_font = fit_title(title, fonts["base"])
    subtitle_size = 34
    subtitle_font = _font(fonts["base"], subtitle_size)
    while subtitle_font.getlength(subtitle) > 780 and subtitle_size > 1:
        subtitle_size -= 1
        subtitle_font = _font(fonts["base"], subtitle_size)
    title_height = title_font.size + 18
    height = len(lines) * title_height + (subtitle_size + 30 if subtitle else 0)
    top = (SIZE - height) // 2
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


RENDERERS = {
    "basic": _style_basic,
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


def create_cover(paths: list[Path], title: str, subtitle: str = "", font_path: str = "",
                 style: str = "random", previous_style: str = "", seed: int | None = None) -> tuple[bytes, str]:
    """사진 1~4장과 문구로 900×900 JPEG를 만들고 (JPEG, 실제로 쓴 스타일 id)를 돌려준다."""
    rng = random.Random(seed)
    style = pick_style(style, previous_style, rng)
    boxes = layout(len(paths))
    fonts = decor_fonts(find_font(font_path))
    canvas = Image.new("RGB", (SIZE, SIZE))
    for path, box in zip(paths, boxes):
        try:
            with Image.open(path) as source:
                tile = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"),
                                    (box[2] - box[0], box[3] - box[1]), method=Image.Resampling.LANCZOS)
                canvas.paste(tile, box[:2])
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise CoverError("선택한 사진 파일을 열 수 없습니다. 사진을 확인해 주세요.") from exc

    title = " ".join(title.split())
    subtitle = " ".join(subtitle.split())
    colors = make_colors(photo_hue(canvas, rng), rng)
    canvas = canvas.convert("RGBA")
    result = RENDERERS[style](canvas, title, subtitle, fonts, colors, rng)
    if result is not canvas and result.size != canvas.size:
        jitter = (0, 0) if style == "basic" else (rng.uniform(-16, 16), rng.uniform(-16, 16))
        canvas = _place(canvas, result, (450 + jitter[0], 450 + jitter[1]))
    else:
        canvas = result
    output = io.BytesIO()
    canvas.convert("RGB").save(output, "JPEG", quality=92, optimize=True)
    return output.getvalue(), style
