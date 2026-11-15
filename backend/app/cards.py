"""인스타 카드뉴스(1080×1350) 렌더러. 표지, 가게마다 1장, 마무리를 한 스타일·한 색 조합으로 그린다.

매거진 카드뉴스의 분위기(큰 제목 글씨, 넉넉한 여백, 큰 사진, 작은 머리말, 쪽 번호, 얇은 선)만 가져오고
특정 매체의 로고, 이름, 고유 디자인은 쓰지 않는다. 가게 이름, 동네, 별점은 사용자가 적은 값을 그대로 쓴다.
"""

import colorsys
import io
import logging
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps, UnidentifiedImageError

from app.cover import (
    CoverError,
    CoverFontError,
    DECOR_FONT_DIR,
    _font,
    _rotate,
    _shadow,
    _star,
    _wrap,
    contrast,
    find_font,
    photo_hue,
)

__all__ = ["STYLES", "CardDeck", "CardStore", "CardError", "CoverFontError", "render_cards", "short_area"]

logger = logging.getLogger("cards")

W, H = 1080, 1350
MAX_STORES = 8
STYLES: dict[str, str] = {
    "editorial": "매거진 지면",
    "fullbleed": "사진 꽉 채움",
    "frame": "흰 테두리",
    "block": "컬러 블록",
    "magazine": "매거진 사진",
}
CardError = CoverError

NANUM = Path("/usr/share/fonts/truetype/nanum")
# 역할별 글꼴 후보(앞에서부터). 없으면 기본 글꼴(find_font)로 대신한다.
FONT_CANDIDATES: dict[str, tuple[str, ...]] = {
    "serif": (str(NANUM / "NanumMyeongjoBold.ttf"), "C:/Windows/Fonts/batang.ttc"),
    "serif_r": (str(NANUM / "NanumMyeongjo.ttf"), "C:/Windows/Fonts/batang.ttc"),
    "sans": (str(NANUM / "NanumSquareB.ttf"), str(NANUM / "NanumBarunGothicBold.ttf"), "C:/Windows/Fonts/malgunbd.ttf"),
    "sans_r": (str(NANUM / "NanumSquareR.ttf"), str(NANUM / "NanumBarunGothic.ttf"), "C:/Windows/Fonts/malgun.ttf"),
    "heavy": (str(DECOR_FONT_DIR / "BlackHanSans-Regular.ttf"),),
    "block": (str(DECOR_FONT_DIR / "DoHyeon-Regular.ttf"),),
}

INK = (28, 26, 24)
WHITE = (255, 255, 255)


@dataclass
class CardStore:
    """가게 카드 한 장. name, area, rating은 사용자가 적은 값(가게 이름, 주소에서 뽑은 동네, 맛 별점)."""

    photo: Path | None
    name: str
    area: str = ""
    rating: int = 0  # 0 = 매기지 않음
    line: str = ""
    menu: str = ""
    post_id: int = 0
    # 매거진 사진(magazine) 스타일용. 메뉴 사진(가게당 앞 3장만 씀)과 이름표(메뉴 사진 순서대로 짝지음).
    extra_photos: list[Path] = field(default_factory=list)
    menu_labels: list[str] = field(default_factory=list)


@dataclass
class CardDeck:
    title: str  # 표지 큰 제목(cards.cover.title, 비면 모음 주제)
    stores: list[CardStore]
    kicker: str = ""
    subtitle: str = ""
    outro_line: str = ""
    show_outro: bool = True
    handle: str = ""  # 카드 구석의 계정 이름(매거진 사진). 비면 안 그림
    issue: str = ""  # 표지 회차. "3" → "No.03", 비면 안 그림
    accent: tuple | None = None  # 포인트 색(RGB). 비면 머스터드

    @classmethod
    def from_cards(cls, cards: dict, stores: list[CardStore], fallback_title: str = "") -> "CardDeck":
        """모음의 cards JSON과 가게 목록(순서대로, post_id 포함)으로 덱을 만든다. line/menu는 post_id로 맞춘다."""
        cards = cards or {}
        cover = cards.get("cover") or {}
        outro = cards.get("outro") or {}
        texts = {item.get("post_id"): item for item in cards.get("items") or [] if isinstance(item, dict)}
        for store in stores:
            item = texts.get(store.post_id) or {}
            store.line = store.line or str(item.get("line") or "")
            store.menu = store.menu or str(item.get("menu") or "")
        return cls(
            title=str(cover.get("title") or fallback_title),
            stores=stores,
            kicker=str(cover.get("kicker") or ""),
            subtitle=str(cover.get("subtitle") or ""),
            outro_line=str(outro.get("line") or ""),
            show_outro=outro.get("show", True) is not False,
        )


_METRO = ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "제주")


def short_area(address: str) -> str:
    """주소에서 동네(시/구/동 중 가장 구체적인 두 단계)를 뽑는다. 예: '서울 강남구 역삼동 1' → '강남구 역삼동'."""
    text = re.sub(r"[(),]", " ", address or "")
    parts = []
    for token in text.split():
        if token in _METRO or re.fullmatch(r"[가-힣]{1,4}(특별시|광역시|특별자치시)", token):
            parts.append(re.sub(r"(특별시|광역시|특별자치시)$", "", token))
        elif re.fullmatch(r"[가-힣]{1,6}(시|군|구)|[가-힣][가-힣0-9]{0,5}(동|읍|면)|[가-힣]{1,4}\d가", token):
            if token not in parts:
                parts.append(token)
    return " ".join(parts[-2:])


# ---------- 공용 도구 ----------

_DROP = re.compile("[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f\u200d\u20e3]")


def _clean(text: str) -> str:
    """한 줄로 모으고 글꼴에 없는 이모지와 서식 기호를 뺀다."""
    text = _DROP.sub("", str(text or "")).replace("**", "").replace("==", "")
    return " ".join(text.split())


def _fonts(font_path: str) -> dict[str, str]:
    base = find_font(font_path)
    fonts = {}
    for role, candidates in FONT_CANDIDATES.items():
        fonts[role] = base
        for candidate in candidates:
            # Pillow는 없는 경로라도 같은 파일 이름을 시스템 글꼴 폴더에서 찾아 버리므로 파일부터 확인한다.
            if Path(candidate).is_file():
                try:
                    _font(candidate, 20)
                    fonts[role] = candidate
                    break
                except OSError:
                    continue
    return fonts


def _word_lines(text: str, font, max_w: float, max_lines: int) -> list[str] | None:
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


def _fit(text: str, font_path: str, max_w: float, max_size: int, min_size: int, max_lines: int = 2):
    """글자 크기를 max_size에서 min_size까지 줄여 max_lines줄에 맞춘다. 그래도 넘치면 끝을 '…'로 줄인다."""
    text = _clean(text)
    if not text:
        return [], _font(font_path, max_size)
    # 먼저 띄어쓰기에서만 줄을 바꿔 맞춰 보고(가게 이름이 낱말 중간에서 끊기지 않게), 안 되면 글자 단위로 나눈다
    for size in range(max_size, min_size - 1, -2):
        font = _font(font_path, size)
        lines = _word_lines(text, font, max_w, max_lines)
        if lines:
            return lines, font
    for size in range(max_size, min_size - 1, -2):
        font = _font(font_path, size)
        lines = _wrap(text, font, max_w, max_lines)
        if lines:
            return lines, font
    font = _font(font_path, min_size)
    while len(text) > 1:
        text = text[:-1].rstrip()
        lines = _wrap(text + "…", font, max_w, max_lines)
        if lines:
            return lines, font
    return [text], font


def _height(lines, font, gap: float = 0.25) -> int:
    if not lines:
        return 0
    return round(font.size * (1 + gap) * (len(lines) - 1) + font.size)


def _text(draw, x: float, top: float, lines, font, fill, align: str = "left", gap: float = 0.25, **kwargs) -> int:
    """여러 줄을 위쪽 기준으로 그리고 차지한 높이를 돌려준다."""
    anchor = {"left": "lm", "center": "mm", "right": "rm"}[align]
    step = font.size * (1 + gap)
    for index, line in enumerate(lines):
        draw.text((x, top + index * step + font.size / 2), line, font=font, fill=fill, anchor=anchor, **kwargs)
    return _height(lines, font, gap)


def _spaced_width(text: str, font, spacing: float) -> float:
    return sum(font.getlength(ch) for ch in text) + spacing * max(0, len(text) - 1)


def _spaced(draw, x: float, y: float, text: str, font, fill, spacing: float = 4, align: str = "left") -> float:
    """자간을 벌린 한 줄(머리말, 쪽 번호). y는 글자 세로 가운데."""
    text = _clean(text)
    width = _spaced_width(text, font, spacing)
    if align == "center":
        x -= width / 2
    elif align == "right":
        x -= width
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill, anchor="lm")
        x += font.getlength(ch) + spacing
    return width


def _stars(draw, x: float, cy: float, rating: int, radius: float, on, off, align: str = "left") -> float:
    """별 5개(매긴 만큼 채움). 글꼴에 기대지 않고 직접 그린다. 차지한 폭을 돌려준다."""
    step = radius * 2.3
    width = step * 4 + radius * 2
    if align == "center":
        x -= width / 2
    elif align == "right":
        x -= width
    for i in range(5):
        points = _star(x + radius + i * step, cy, radius)
        if i < rating:
            draw.polygon(points, fill=on)
        else:
            draw.polygon(points, outline=off, width=max(2, round(radius / 7)))
    return width


def _hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h % 1, s, v))


def _readable(h: float, s: float, v: float, against, ratio: float, darker: bool) -> tuple[int, int, int]:
    """against 위에서 ratio 이상 대비가 나오도록 명도를 조절한 색."""
    color = _hsv(h, s, v)
    for _ in range(40):
        if contrast(color, against) >= ratio:
            break
        v = max(0.0, v - 0.03) if darker else min(1.0, v + 0.03)
        s = s if darker else max(0.0, s - 0.03)
        color = _hsv(h, s, v)
    return color


def _page(index: int, total: int) -> str:
    return f"{index:02d} / {total:02d}"


def _outro_layout(head_h: float, gap: float, rows: int, row_max: float, upper: float, bottom: float) -> tuple[float, float]:
    """마무리 카드의 (시작 y, 목록 한 줄 높이). 가게가 적으면 제목과 목록을 세로 가운데쯤에 모은다."""
    row = min(row_max, (bottom - upper - head_h - gap) / rows)
    total = head_h + gap + row * rows
    return max(upper, (upper + bottom - total) / 2 - 40), row


class _Photos:
    """사진을 상자 크기에 맞춰 가운데 잘라 준다. 열 수 없는 사진은 색 면으로 대신한다."""

    def __init__(self, fill):
        self.fill = fill
        self._cache: dict = {}

    def source(self, path: Path | None) -> Image.Image | None:
        key = str(path)
        if key not in self._cache:
            image = None
            if path is not None:
                try:
                    with Image.open(path) as opened:
                        image = ImageOps.exif_transpose(opened).convert("RGB")
                        image.thumbnail((1600, 1600))
                except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
                    logger.warning("card photo unreadable: %s", path, extra={"stage": "cards"})
            self._cache[key] = image
        return self._cache[key]

    def fit(self, path: Path | None, size: tuple[int, int]) -> Image.Image:
        size = (max(1, round(size[0])), max(1, round(size[1])))
        image = self.source(path)
        if image is None:
            return Image.new("RGB", size, self.fill)
        return ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)


def _paste(canvas: Image.Image, photo: Image.Image, xy, mask: Image.Image | None = None) -> None:
    canvas.paste(photo, (round(xy[0]), round(xy[1])), mask)


def _grid(box, count: int, gap: int) -> list[tuple[float, float, float, float]]:
    """상자를 사진 수(1~4)에 맞게 나눈다. 3장은 위 큰 칸 + 아래 두 칸."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if count <= 1:
        return [box]
    if count == 2:
        half = (w - gap) / 2
        return [(x0, y0, x0 + half, y1), (x1 - half, y0, x1, y1)]
    if count == 3:
        top = (h - gap) * 0.58
        half = (w - gap) / 2
        return [(x0, y0, x1, y0 + top), (x0, y0 + top + gap, x0 + half, y1), (x1 - half, y0 + top + gap, x1, y1)]
    half_w, half_h = (w - gap) / 2, (h - gap) / 2
    return [(x0, y0, x0 + half_w, y0 + half_h), (x1 - half_w, y0, x1, y0 + half_h),
            (x0, y1 - half_h, x0 + half_w, y1), (x1 - half_w, y1 - half_h, x1, y1)]


def _vertical_fade(size, start: float, end: float, top_alpha: int, bottom_alpha: int, color=(0, 0, 0)) -> Image.Image:
    """start~end 사이에서 투명도가 바뀌는 색 막(위아래 그러데이션)."""
    w, h = size
    column = Image.new("L", (1, h))
    for y in range(h):
        if y <= start:
            a = top_alpha
        elif y >= end:
            a = bottom_alpha
        else:
            t = (y - start) / (end - start)
            t = t * t * (3 - 2 * t)
            a = top_alpha + (bottom_alpha - top_alpha) * t
        column.putpixel((0, y), round(a))
    layer = Image.new("RGBA", size, color + (0,))
    layer.putalpha(column.resize(size))
    return layer




def _percentile(gray: Image.Image, ratio: float) -> int:
    """흑백 이미지 밝기의 ratio 분위 값(0~255)."""
    histogram = gray.histogram()
    target = sum(histogram) * ratio
    seen = 0
    for level, count in enumerate(histogram):
        seen += count
        if seen >= target:
            return level
    return 255


def _darken_for_text(canvas: Image.Image, box, text_color, ratio: float = 4.5) -> None:
    """글자 영역의 평균 밝기를 보고 글자가 읽힐 때까지 어둡게 덮는다(밝은 사진 대비 확보)."""
    box = (max(0, box[0]), max(0, box[1]), min(canvas.width, box[2]), min(canvas.height, box[3]))
    if box[2] - box[0] < 2 or box[3] - box[1] < 2:
        return
    region = canvas.crop(tuple(round(v) for v in box)).convert("RGB")
    # 밝은 쪽 10%를 기준으로 본다(흰 접시, 하늘 같은 밝은 부분 위의 글자도 읽히게)
    level = _percentile(region.convert("L"), 0.9)
    bright = (level, level, level)
    alpha = 0
    while alpha < 230:
        mixed = tuple(round(c * (1 - alpha / 255)) for c in bright)
        if contrast(mixed, text_color) >= ratio:
            break
        alpha += 15
    if alpha:
        overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        ImageDraw.Draw(overlay).rectangle(box, fill=(0, 0, 0, alpha))
        canvas.alpha_composite(overlay)


@dataclass
class _Ctx:
    deck: CardDeck
    fonts: dict
    colors: dict
    photos: _Photos
    rng: random.Random
    total: int
    cover_photos: list = field(default_factory=list)
    plan: list = field(default_factory=list)  # 매거진 사진: 가게 카드마다 고른 배치
    boxes: list = field(default_factory=list)  # 매거진 사진: 사진 위 흰 글씨 영역 [(page, box)] (대비 확인용)
    numbers: list = field(default_factory=list)  # 매거진 사진: 큰 번호 영역 [(page, box)] (대비 확인용)
    cover_kind: str = "bottom"  # 매거진 사진: 표지 배치(MAG_COVERS)
    outro_kind: str = "list"  # 매거진 사진: 마무리 배치(MAG_OUTROS)


def _palette(style: str, hue: float, rng: random.Random) -> dict:
    """스타일별 색. 한 세트(표지·가게·마무리)는 같은 색 조합을 쓴다."""
    if style == "editorial":
        paper = _hsv(hue, 0.05, 0.965)
        return {"bg": paper, "ink": INK, "muted": (110, 104, 98), "rule": (60, 56, 52),
                "accent": _readable(hue, 0.75, 0.62, paper, 4.5, True)}
    if style == "fullbleed":
        return {"ink": WHITE, "muted": (225, 225, 225), "accent": _readable(hue, 0.6, 1.0, (20, 20, 20), 7, False),
                "dark": _hsv(hue, 0.5, 0.14)}
    if style == "frame":
        return {"bg": WHITE, "ink": (24, 24, 24), "muted": (128, 128, 128), "rule": (205, 205, 205),
                "accent": _readable(hue, 0.55, 0.6, WHITE, 4.5, True)}
    cream = (250, 244, 232)
    bg = _readable(hue, 0.62, 0.5, cream, 7, True)
    return {"bg": bg, "ink": cream, "muted": _hsv(hue, 0.2, 0.88), "accent": _readable(hue, 0.38, 1.0, bg, 6, False),
            "on_accent": bg}


# ---------- 매거진 지면(editorial) ----------
# 따뜻한 종이색 바탕, 위쪽 머리말 줄과 얇은 선, 큰 사진, 명조 큰 제목을 왼쪽 정렬.

M = 72  # 바깥 여백


def _ed_header(draw, ctx: _Ctx, page: int) -> None:
    c, f = ctx.colors, ctx.fonts
    small = _font(f["sans_r"], 26)
    _spaced(draw, M, 70, ctx.deck.kicker, small, c["muted"], 5)
    _spaced(draw, W - M, 70, _page(page, ctx.total), small, c["muted"], 3, align="right")
    draw.line((M, 104, W - M, 104), fill=c["rule"], width=2)


def _editorial_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _ed_header(draw, ctx, 1)
    title, tf = _fit(deck.title, f["serif"], W - 2 * M, 132, 64, 2)
    sub, sf = _fit(deck.subtitle, f["serif_r"], W - 2 * M, 42, 28, 1)
    text_h = _height(title, tf, 0.18) + (24 + _height(sub, sf) if sub else 0)
    bottom = H - 110
    photo_bottom = bottom - text_h - 56
    for path, box in zip(ctx.cover_photos, _grid((M, 136, W - M, photo_bottom), len(ctx.cover_photos), 10)):
        _paste(canvas, ctx.photos.fit(path, (box[2] - box[0], box[3] - box[1])), box[:2])
    y = photo_bottom + 44
    draw.rectangle((M, y - 20, M + 64, y - 14), fill=c["accent"])
    y += _text(draw, M, y, title, tf, c["ink"], gap=0.18)
    if sub:
        _text(draw, M, y + 24, sub, sf, c["muted"])
    draw.line((M, H - 82, W - M, H - 82), fill=c["rule"], width=1)
    foot = _font(f["sans_r"], 24)
    _spaced(draw, M, H - 54, f"{len(deck.stores)}곳의 기록", foot, c["muted"], 3)
    return canvas


def _editorial_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c, f = ctx.colors, ctx.fonts
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _ed_header(draw, ctx, page)
    width = W - 2 * M
    name, nf = _fit(store.name, f["serif"], width, 92, 48, 2)
    line, lf = _fit(store.line, f["serif_r"], width, 40, 30, 2)
    label_f = _font(f["sans"], 26)
    menu, mf = _fit(store.menu, f["sans_r"], width - 120 - (300 if store.rating else 0), 32, 24, 1)
    meta_h = 40
    text_h = meta_h + 22 + _height(name, nf, 0.15) + (22 + _height(line, lf, 0.35) if line else 0)
    text_h += 40 if (menu or store.rating) else 0
    photo_bottom = H - 70 - text_h - 46
    _paste(canvas, ctx.photos.fit(store.photo, (width, photo_bottom - 136)), (M, 136))
    y = photo_bottom + 34
    num_f = _font(f["serif"], 40)
    draw.text((M, y + meta_h / 2), f"{number:02d}", font=num_f, fill=c["accent"], anchor="lm")
    draw.line((M + 68, y + meta_h / 2, M + 120, y + meta_h / 2), fill=c["accent"], width=2)
    if store.area:
        _spaced(draw, M + 136, y + meta_h / 2, store.area, _font(f["sans_r"], 26), c["muted"], 3)
    y += meta_h + 22
    y += _text(draw, M, y, name, nf, c["ink"], gap=0.15)
    if line:
        y += 22 + _text(draw, M, y + 22, line, lf, c["ink"], gap=0.35)
    if menu or store.rating:
        cy = y + 40
        if menu:
            draw.text((M, cy), "추천", font=label_f, fill=c["accent"], anchor="lm")
            draw.text((M + 76, cy), menu[0], font=mf, fill=c["ink"], anchor="lm")
        if store.rating:
            _stars(draw, W - M, cy, store.rating, 15, c["accent"], c["muted"], align="right")
    return canvas


def _editorial_outro(ctx: _Ctx, page: int) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _ed_header(draw, ctx, page)
    head, hf = _fit(deck.outro_line or deck.title, f["serif"], W - 2 * M, 76, 44, 2)
    start, row = _outro_layout(_height(head, hf, 0.2), 100, len(deck.stores), 124, 190, H - 110)
    y = start + _text(draw, M, start, head, hf, c["ink"], gap=0.2)
    draw.rectangle((M, y + 40, M + 64, y + 46), fill=c["accent"])
    top = y + 100
    num_f = _font(f["serif"], round(min(40, row * 0.36)))
    area_f = _font(f["sans_r"], round(min(26, row * 0.24)))
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        draw.text((M, cy), f"{i + 1:02d}", font=num_f, fill=c["accent"], anchor="lm")
        area_w = area_f.getlength(_clean(store.area)) + 20 if store.area else 0
        name, nf = _fit(store.name, f["serif"], W - 2 * M - 90 - area_w, round(min(46, row * 0.4)), 24, 1)
        _text(draw, M + 90, cy - nf.size / 2, name, nf, c["ink"])
        if store.area:
            draw.text((W - M, cy), _clean(store.area), font=area_f, fill=c["muted"], anchor="rm")
        draw.line((M, top + row * (i + 1), W - M, top + row * (i + 1)), fill=c["rule"], width=1)
    return canvas


# ---------- 사진 꽉 채움(fullbleed) ----------
# 사진이 카드 전체를 덮고 아래쪽 어두운 그러데이션 위에 굵은 고딕 큰 글씨.


def _fb_frame(canvas: Image.Image, ctx: _Ctx, page: int, text_top: float) -> ImageDraw.ImageDraw:
    c, f = ctx.colors, ctx.fonts
    rgba = canvas.convert("RGBA")
    rgba.alpha_composite(_vertical_fade(canvas.size, 0, 260, 120, 0))
    rgba.alpha_composite(_vertical_fade(canvas.size, text_top - 260, text_top + 40, 0, 215))
    _darken_for_text(rgba, (0, text_top, W, H), WHITE)
    _darken_for_text(rgba, (0, 40, W, 110), WHITE)
    canvas.paste(rgba.convert("RGB"))
    draw = ImageDraw.Draw(canvas)
    small = _font(f["sans"], 26)
    _spaced(draw, M, 76, ctx.deck.kicker, small, c["ink"], 5)
    _spaced(draw, W - M, 76, _page(page, ctx.total), small, c["ink"], 3, align="right")
    return draw


def _fullbleed_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["dark"])
    paths = ctx.cover_photos[:3]
    slice_w = W / len(paths)
    for i, path in enumerate(paths):
        _paste(canvas, ctx.photos.fit(path, (slice_w + 1, H)), (i * slice_w, 0))
    title, tf = _fit(deck.title, f["heavy"], W - 2 * M, 150, 72, 3)
    sub, sf = _fit(deck.subtitle, f["sans"], W - 2 * M, 40, 28, 2)
    title_h = _height(title, tf, 0.08)
    sub_h = 28 + _height(sub, sf, 0.3) if sub else 0
    top = H - 120 - sub_h - title_h
    draw = _fb_frame(canvas, ctx, 1, top - 110)
    draw.rectangle((M, top - 52, M + 90, top - 40), fill=c["accent"])
    y = top + _text(draw, M, top, title, tf, WHITE, gap=0.08)
    if sub:
        _text(draw, M, y + 28, sub, sf, c["muted"], gap=0.3)
    _spaced(draw, W - M, H - 64, f"{len(deck.stores)}곳 →", _font(f["sans"], 26), c["accent"], 3, align="right")
    return canvas


def _fullbleed_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c, f = ctx.colors, ctx.fonts
    canvas = ctx.photos.fit(store.photo, (W, H))
    width = W - 2 * M
    name, nf = _fit(store.name, f["heavy"], width, 116, 56, 2)
    line, lf = _fit(store.line, f["sans"], width, 40, 30, 2)
    menu, mf = _fit(store.menu, f["sans_r"], width - 110, 30, 24, 1)
    num_f = _font(f["heavy"], 64)
    blocks = [num_f.size, 20, _height(name, nf, 0.08)]
    if line:
        blocks += [26, _height(line, lf, 0.3)]
    if menu or store.rating or store.area:
        blocks += [34, 40]
    top = H - 92 - sum(blocks)
    draw = _fb_frame(canvas, ctx, page, top - 60)
    y = top
    draw.text((M, y + num_f.size / 2), f"{number:02d}", font=num_f, fill=c["accent"], anchor="lm")
    if store.area:
        bar_x = M + num_f.getlength(f"{number:02d}") + 24
        draw.line((bar_x, y + num_f.size / 2, bar_x + 40, y + num_f.size / 2), fill=c["accent"], width=3)
        _spaced(draw, bar_x + 58, y + num_f.size / 2, store.area, _font(f["sans"], 28), WHITE, 3)
    y += num_f.size + 20
    y += _text(draw, M, y, name, nf, WHITE, gap=0.08)
    if line:
        y += 26 + _text(draw, M, y + 26, line, lf, WHITE, gap=0.3)
    if menu or store.rating:
        cy = y + 34 + 20
        x = M
        if menu:
            label = _font(f["sans"], 24)
            lw = label.getlength("추천") + 28
            draw.rounded_rectangle((M, cy - 21, M + lw, cy + 21), radius=21, fill=c["accent"])
            draw.text((M + lw / 2, cy), "추천", font=label, fill=INK, anchor="mm")
            draw.text((M + lw + 18, cy), menu[0], font=mf, fill=WHITE, anchor="lm")
            x = M + lw + 18 + mf.getlength(menu[0]) + 36
        if store.rating:
            _stars(draw, W - M if menu else x, cy, store.rating, 15, c["accent"], (220, 220, 220),
                   align="right" if menu else "left")
    return canvas


def _fullbleed_outro(ctx: _Ctx, page: int) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    base = ctx.photos.fit(ctx.cover_photos[0], (W // 4, H // 4)).filter(ImageFilter.GaussianBlur(6))
    canvas = base.resize((W, H), Image.Resampling.BICUBIC).convert("RGBA")
    canvas.alpha_composite(Image.new("RGBA", (W, H), c["dark"] + (200,)))
    canvas = canvas.convert("RGB")
    draw = _fb_frame(canvas, ctx, page, H)
    head, hf = _fit(deck.outro_line or deck.title, f["heavy"], W - 2 * M, 96, 52, 2)
    start, row = _outro_layout(_height(head, hf, 0.1), 90, len(deck.stores), 120, 170, H - 110)
    y = start + _text(draw, M, start, head, hf, WHITE, gap=0.1)
    top = y + 90
    num_f = _font(f["heavy"], round(min(44, row * 0.4)))
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        draw.text((M, cy), f"{i + 1:02d}", font=num_f, fill=c["accent"], anchor="lm")
        name, nf = _fit(store.name, f["sans"], W - 2 * M - 100, round(min(42, row * 0.38)), 22, 1)
        _text(draw, M + 100, cy - nf.size / 2, name, nf, WHITE)
    return canvas


# ---------- 흰 테두리(frame) ----------
# 흰 바탕에 여백을 두른 사진, 가운데 정렬의 작은 고딕, 회색 가는 선. 가장 조용한 스타일.

FM = 96


def _fr_page(draw, ctx: _Ctx, page: int) -> None:
    _spaced(draw, W / 2, 62, _page(page, ctx.total), _font(ctx.fonts["sans_r"], 24), ctx.colors["muted"], 4,
            align="center")


def _fr_foot(draw, ctx: _Ctx) -> None:
    if ctx.deck.kicker:
        _spaced(draw, W / 2, H - 58, ctx.deck.kicker, _font(ctx.fonts["sans_r"], 24), ctx.colors["muted"], 6,
                align="center")


def _frame_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _fr_page(draw, ctx, 1)
    title, tf = _fit(deck.title, f["sans"], W - 2 * FM, 84, 48, 2)
    sub, sf = _fit(deck.subtitle, f["sans_r"], W - 2 * FM, 34, 26, 2)
    text_h = 40 + _height(title, tf, 0.25) + (26 + _height(sub, sf, 0.35) if sub else 0)
    photo_bottom = H - 130 - text_h - 60
    for path, box in zip(ctx.cover_photos, _grid((FM, 104, W - FM, photo_bottom), len(ctx.cover_photos), 12)):
        _paste(canvas, ctx.photos.fit(path, (box[2] - box[0], box[3] - box[1])), box[:2])
    y = photo_bottom + 60
    draw.line((W / 2 - 30, y, W / 2 + 30, y), fill=c["accent"], width=3)
    y += 40
    y += _text(draw, W / 2, y, title, tf, c["ink"], align="center")
    if sub:
        _text(draw, W / 2, y + 26, sub, sf, c["muted"], align="center", gap=0.35)
    _fr_foot(draw, ctx)
    return canvas


def _frame_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c, f = ctx.colors, ctx.fonts
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _fr_page(draw, ctx, page)
    width = W - 2 * FM
    name, nf = _fit(store.name, f["sans"], width, 64, 38, 2)
    line, lf = _fit(store.line, f["sans_r"], width, 34, 26, 2)
    menu, mf = _fit(("추천 · " + store.menu) if store.menu else "", f["sans_r"], width, 28, 22, 1)
    meta = _font(f["sans_r"], 24)
    blocks = [24, 22, _height(name, nf, 0.2), 30, 2]
    if line:
        blocks += [30, _height(line, lf, 0.4)]
    if menu:
        blocks += [22, mf.size]
    if store.rating:
        blocks += [26, 26]
    text_h = sum(blocks)
    photo_bottom = H - 120 - text_h - 50
    photo = ctx.photos.fit(store.photo, (width, photo_bottom - 104))
    _paste(canvas, photo, (FM, 104))
    y = photo_bottom + 50
    label = f"No. {number:02d}" + (f"   {_clean(store.area)}" if store.area else "")
    _spaced(draw, W / 2, y + 12, label, meta, c["muted"], 4, align="center")
    y += 24 + 22
    y += _text(draw, W / 2, y, name, nf, c["ink"], align="center", gap=0.2)
    y += 30
    draw.line((W / 2 - 24, y, W / 2 + 24, y), fill=c["accent"], width=2)
    y += 2
    if line:
        y += 30 + _text(draw, W / 2, y + 30, line, lf, c["ink"], align="center", gap=0.4)
    if menu:
        y += 22 + _text(draw, W / 2, y + 22, menu, mf, c["muted"], align="center")
    if store.rating:
        _stars(draw, W / 2, y + 26 + 13, store.rating, 12, c["accent"], c["rule"], align="center")
    _fr_foot(draw, ctx)
    return canvas


def _frame_outro(ctx: _Ctx, page: int) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _fr_page(draw, ctx, page)
    head, hf = _fit(deck.outro_line or deck.title, f["sans"], W - 2 * FM, 56, 36, 2)
    rows = len(deck.stores)
    row = min(96, 760 / rows)
    list_h = row * rows
    head_h = _height(head, hf, 0.3)
    top = (H - head_h - 70 - list_h) / 2
    y = top + _text(draw, W / 2, top, head, hf, c["ink"], align="center", gap=0.3)
    y += 35
    draw.line((W / 2 - 30, y, W / 2 + 30, y), fill=c["accent"], width=3)
    y += 35
    for i, store in enumerate(deck.stores):
        cy = y + row * i + row / 2
        text = f"{i + 1:02d}  {_clean(store.name)}"
        lines, nf = _fit(text, f["sans_r"], W - 2 * FM, round(min(36, row * 0.4)), 22, 1)
        _text(draw, W / 2, cy - nf.size / 2, lines, nf, c["ink"], align="center")
    _fr_foot(draw, ctx)
    return canvas


# ---------- 컬러 블록(block) ----------
# 사진에서 뽑은 진한 색 바탕, 아치형 사진 창, 큰 번호와 둥근 글꼴. 포스터 같은 스타일.


def _arch_mask(size) -> Image.Image:
    w, h = size
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0, w - 1, w - 1), fill=255)
    draw.rectangle((0, w / 2, w - 1, h - 1), fill=255)
    return mask


def _circle_mask(d: int) -> Image.Image:
    big = Image.new("L", (d * 3, d * 3), 0)
    ImageDraw.Draw(big).ellipse((0, 0, d * 3 - 1, d * 3 - 1), fill=255)
    return big.resize((d, d), Image.Resampling.LANCZOS)


def _bl_header(draw, ctx: _Ctx, page: int) -> None:
    c, f = ctx.colors, ctx.fonts
    small = _font(f["sans"], 26)
    if ctx.deck.kicker:
        kicker = _clean(ctx.deck.kicker)
        kw = _spaced_width(kicker, small, 3) + 40
        draw.rounded_rectangle((M, 52, M + kw, 100), radius=24, fill=c["accent"])
        _spaced(draw, M + 20, 76, kicker, small, c["on_accent"], 3)
    _spaced(draw, W - M, 76, _page(page, ctx.total), small, c["ink"], 3, align="right")


def _block_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _bl_header(draw, ctx, 1)
    paths = ctx.cover_photos[:3]
    if len(paths) == 1:
        spots = [(W / 2, 470, 640)]
    elif len(paths) == 2:
        spots = [(W / 2 - 170, 420, 500), (W / 2 + 170, 560, 460)]
    else:
        spots = [(W / 2 - 200, 380, 430), (W / 2 + 210, 430, 400), (W / 2 - 10, 650, 380)]
    for path, (cx, cy, d) in zip(paths, spots):
        d = round(d)
        ring = _circle_mask(d + 16)
        canvas.paste(c["bg"], (round(cx - d / 2 - 8), round(cy - d / 2 - 8)), ring)
        canvas.paste(ctx.photos.fit(path, (d, d)), (round(cx - d / 2), round(cy - d / 2)), _circle_mask(d))
    title, tf = _fit(deck.title, f["block"], W - 2 * M, 136, 64, 2)
    sub, sf = _fit(deck.subtitle, f["sans"], W - 2 * M, 38, 26, 2)
    title_h = _height(title, tf, 0.1)
    sub_h = 30 + _height(sub, sf, 0.3) if sub else 0
    top = max(890, H - 100 - title_h - sub_h)
    y = top + _text(draw, W / 2, top, title, tf, c["ink"], align="center", gap=0.1)
    if sub:
        _text(draw, W / 2, y + 30, sub, sf, c["muted"], align="center", gap=0.3)
    return canvas


def _block_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c, f = ctx.colors, ctx.fonts
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _bl_header(draw, ctx, page)
    width = W - 2 * M
    name, nf = _fit(store.name, f["block"], width, 96, 50, 2)
    line, lf = _fit(store.line, f["sans"], width, 36, 28, 2)
    menu, mf = _fit(store.menu, f["sans"], width - 200, 30, 22, 1)
    blocks = [_height(name, nf, 0.1)]
    if store.area:
        blocks = [30, 18] + blocks
    if line:
        blocks += [24, _height(line, lf, 0.35)]
    if menu or store.rating:
        blocks += [30, 52]
    text_h = sum(blocks)
    arch_w = 780
    arch_top = 150
    arch_bottom = H - 80 - text_h - 50
    arch = ctx.photos.fit(store.photo, (arch_w, arch_bottom - arch_top))
    _paste(canvas, arch, ((W - arch_w) / 2, arch_top), _arch_mask(arch.size))
    num_f = _font(f["heavy"], 150)
    draw.text(((W - arch_w) / 2 - 30, arch_bottom + 10), f"{number:02d}", font=num_f, fill=c["bg"],
              anchor="ls", stroke_width=10, stroke_fill=c["bg"])
    draw.text(((W - arch_w) / 2 - 30, arch_bottom + 10), f"{number:02d}", font=num_f, fill=c["accent"], anchor="ls")
    y = arch_bottom + 50
    if store.area:
        _spaced(draw, W / 2, y + 15, store.area, _font(f["sans"], 28), c["muted"], 4, align="center")
        y += 48
    y += _text(draw, W / 2, y, name, nf, c["ink"], align="center", gap=0.1)
    if line:
        y += 24 + _text(draw, W / 2, y + 24, line, lf, c["ink"], align="center", gap=0.35)
    if menu or store.rating:
        cy = y + 30 + 26
        parts_w = 0
        label = _font(f["sans"], 24)
        if menu:
            parts_w += label.getlength("추천") + mf.getlength(menu[0]) + 70
        if store.rating:
            parts_w += (30 if menu else 0) + 15 * 2.3 * 4 + 30
        x = W / 2 - parts_w / 2
        if menu:
            pill = label.getlength("추천") + mf.getlength(menu[0]) + 70
            draw.rounded_rectangle((x, cy - 26, x + pill, cy + 26), radius=26, fill=c["accent"])
            draw.text((x + 26, cy), "추천", font=label, fill=c["on_accent"], anchor="lm")
            draw.text((x + 44 + label.getlength("추천"), cy), menu[0], font=mf, fill=c["on_accent"], anchor="lm")
            x += pill + 30
        if store.rating:
            _stars(draw, x, cy, store.rating, 15, c["accent"], c["muted"])
    return canvas


def _block_outro(ctx: _Ctx, page: int) -> Image.Image:
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _bl_header(draw, ctx, page)
    head, hf = _fit(deck.outro_line or deck.title, f["block"], W - 2 * M, 92, 50, 2)
    start, row = _outro_layout(_height(head, hf, 0.12), 80, len(deck.stores), 112, 170, H - 100)
    y = start + _text(draw, W / 2, start, head, hf, c["ink"], align="center", gap=0.12)
    top = y + 80
    pill_h = row * 0.72
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        num = f"{i + 1:02d}"
        num_f = _font(f["heavy"], round(pill_h * 0.5))
        name, nf = _fit(store.name, f["sans"], W - 2 * M - 160, round(pill_h * 0.42), 20, 1)
        draw.rounded_rectangle((M, cy - pill_h / 2, W - M, cy + pill_h / 2), radius=pill_h / 2,
                               outline=c["accent"], width=3)
        draw.text((M + 40, cy), num, font=num_f, fill=c["accent"], anchor="lm")
        _text(draw, M + 130, cy - nf.size / 2, name, nf, c["ink"])
    return canvas


# ---------- 매거진 사진(magazine) ----------
# 사진이 카드 전체를 덮고 흰 글씨. 표지·가게 카드·마무리마다 배치를 seed로 골라 매번 달라지고(가게 카드는 같은 배치
# 연속 금지), 통일감은 글꼴, 흰 글씨, 포인트 색 하나, 구석의 계정 이름(있을 때), 쪽 번호, 표지의 회차(있을 때)로 잡는다.

MAG_ACCENT = (245, 186, 40)  # 머스터드
MAG_EXTRA_MAX = 3
MAG_CTA = "자세한 후기는 블로그에서"
MAG_LAYOUTS = ("full", "collage", "circles", "split", "number")
MAG_COVERS = ("bottom", "top", "collage", "issue")  # 큰 제목 아래 / 위, 가게 사진 3장 콜라주, 큰 회차 번호
MAG_OUTROS = ("list", "grid")  # 흐린 배경 + 가게 목록 / 가게 사진 바둑판


def _mag_palette(deck: CardDeck) -> dict:
    accent = tuple(deck.accent[:3]) if deck.accent else MAG_ACCENT
    on_accent = INK if contrast(accent, INK) >= contrast(accent, WHITE) else WHITE
    return {"ink": WHITE, "muted": (225, 225, 225), "accent": accent, "on_accent": on_accent, "dark": (40, 38, 36)}


def _mg_extras(photos: _Photos, store: CardStore) -> list:
    """열 수 있는 메뉴 사진 앞 3장."""
    return [p for p in store.extra_photos if photos.source(p) is not None][:MAG_EXTRA_MAX]


def _mg_labels(store: CardStore, count: int) -> list[str]:
    """메뉴 사진에 붙일 이름표(메뉴 사진 순서와 짝). 빈 값("")인 사진은 이름표 없이 그린다.
    menu_labels가 아예 없을 때만 추천 메뉴('고구마 · 앙버터')를 나눠 쓴다."""
    if store.menu_labels:
        labels = [_clean(label) for label in store.menu_labels]
    else:
        labels = [part for part in (_clean(p) for p in re.split(r"[·,/]", store.menu)) if part]
    return (labels + [""] * count)[:count]


def _mg_plan(stores: list[CardStore], photos: _Photos, rng: random.Random) -> list[str]:
    """가게 카드마다 배치를 고른다. 바로 앞 카드와 같은 배치는 빼고, 이미 쓴 배치는 덜 나오게 한다.
    메뉴 사진이 없으면 콜라주·동그란 메뉴 사진은 후보에서 빠지고, 세로 사진이면 위아래 나누기를 덜 고른다."""
    plan: list[str] = []
    used: dict[str, int] = {}
    for store in stores:
        main = photos.source(store.photo)
        tall = main is None or main.height >= main.width
        weights = {"full": 3.0, "number": 2.0, "split": 1.5 if tall else 3.0}
        if _mg_extras(photos, store):
            weights.update(collage=4.0, circles=3.0, split=weights["split"] + 1)
        options = [key for key in weights if not plan or key != plan[-1]]
        layout = rng.choices(options, [weights[key] / (1 + 1.5 * used.get(key, 0)) for key in options])[0]
        used[layout] = used.get(layout, 0) + 1
        plan.append(layout)
    return plan


def _mg_cover_pool(ctx: _Ctx) -> list:
    """표지 콜라주에 쓸 서로 다른 사진들(가게 대표 사진 먼저, 모자라면 메뉴 사진)."""
    pool: list = []
    for path in [s.photo for s in ctx.deck.stores] + [p for s in ctx.deck.stores for p in s.extra_photos]:
        if path is not None and path not in pool and ctx.photos.source(path) is not None:
            pool.append(path)
    return pool


def _mg_pick_cover(ctx: _Ctx) -> str:
    options = ["bottom", "top"]
    if len(_mg_cover_pool(ctx)) >= 3:
        options.append("collage")
    if _clean(ctx.deck.issue).isdigit():
        options.append("issue")
    return ctx.rng.choice(options)


def _mg_pick_outro(ctx: _Ctx) -> str:
    return ctx.rng.choice(MAG_OUTROS)


def _mg_photo(ctx: _Ctx, path, size=(W, H)) -> Image.Image:
    return ctx.photos.fit(path, size).convert("RGBA")


def _mg_shade_bottom(canvas: Image.Image, top: float) -> None:
    """top 아래 글자 영역을 그러데이션으로 어둡게 깔고, 흰 글씨 대비가 4.5 이상 되게 더 덮는다."""
    canvas.alpha_composite(_vertical_fade(canvas.size, top - 320, top + 40, 0, 200))
    _darken_for_text(canvas, (0, top, W, H), WHITE)


def _mg_shade_top(canvas: Image.Image, top: float, bottom: float, color=WHITE, ratio: float = 4.5) -> None:
    """위쪽 글자 영역(top~bottom)을 어둡게 깔고 아래로 부드럽게 풀어 준다."""
    canvas.alpha_composite(_vertical_fade(canvas.size, bottom - 40, bottom + 280, 200, 0))
    _darken_for_text(canvas, (0, top, W, bottom), color, ratio)


def _mg_chrome(canvas: Image.Image, ctx: _Ctx, page: int) -> Image.Image:
    """모든 카드 공통: 왼쪽 위 계정 이름(포인트 색 점, 비면 안 그림), 오른쪽 위 쪽 번호."""
    canvas.alpha_composite(_vertical_fade(canvas.size, 0, 240, 130, 0))
    _darken_for_text(canvas, (0, 46, W, 106), WHITE)
    draw = ImageDraw.Draw(canvas)
    small = _font(ctx.fonts["sans"], 26)
    handle = _clean(ctx.deck.handle)
    if handle:
        draw.ellipse((M, 70, M + 12, 82), fill=ctx.colors["accent"])
        _spaced(draw, M + 26, 76, handle, small, WHITE, 2)
    _spaced(draw, W - M, 76, _page(page, ctx.total), small, WHITE, 3, align="right")
    return canvas.convert("RGB")


def _mg_pill(draw, ctx: _Ctx, cx: float, cy: float, text: str, size: int = 28) -> None:
    """포인트 색 알약 띠 이름표."""
    lines, font = _fit(text, ctx.fonts["sans"], 320, size, 20, 1)
    if not lines:
        return
    w, h = font.getlength(lines[0]) + 44, font.size + 24
    cx = min(max(cx, 24 + w / 2), W - 24 - w / 2)
    draw.rounded_rectangle((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), radius=h / 2, fill=ctx.colors["accent"])
    draw.text((cx, cy), lines[0], font=font, fill=ctx.colors["on_accent"], anchor="mm")


def _mg_text(ctx: _Ctx, store: CardStore, number: int, width: float, *, show_number: bool = True,
             show_name: bool = True, name_max: int = 116):
    """가게 글자 묶음(번호·동네 / 이름 / 한 줄 소개 / 추천·별점)의 높이와 그리는 함수."""
    c, f = ctx.colors, ctx.fonts
    rows = []  # (앞 간격, 높이, 그리기(draw, x, y, align))
    area = _clean(store.area)
    if show_number or area:
        num_f, area_f = _font(f["heavy"], 54), _font(f["sans"], 28)
        num = f"{number:02d}" if show_number else ""

        def meta(draw, x, y, align):
            num_w = num_f.getlength(num) if num else 0
            area_w = _spaced_width(area, area_f, 3) if area else 0
            total = num_w + (82 if num and area else 0) + area_w
            x = x - total / 2 if align == "center" else x
            cy = y + 27
            if num:
                draw.text((x, cy), num, font=num_f, fill=c["accent"], anchor="lm")
                x += num_w
            if num and area:
                draw.line((x + 22, cy, x + 62, cy), fill=c["accent"], width=3)
                x += 82
            if area:
                _spaced(draw, x, cy, area, area_f, WHITE, 3)

        rows.append((0, 54, meta))
    if show_name:
        name, nf = _fit(store.name, f["heavy"], width, name_max, 52, 2)
        rows.append((18, _height(name, nf, 0.08),
                     lambda draw, x, y, align: _text(draw, x, y, name, nf, WHITE, align, gap=0.08)))
    line, lf = _fit(store.line, f["sans"], width, 38, 28, 2)
    if line:
        rows.append((24, _height(line, lf, 0.32),
                     lambda draw, x, y, align: _text(draw, x, y, line, lf, WHITE, align, gap=0.32)))
    menu, mf = _fit(store.menu, f["sans_r"], width - 130 - (200 if store.rating else 0), 30, 24, 1)
    if menu or store.rating:
        label = _font(f["sans"], 24)

        def tail(draw, x, y, align):
            pill_w = label.getlength("추천") + 28
            parts = (pill_w + 18 + mf.getlength(menu[0]) if menu else 0)
            parts += (30 if menu and store.rating else 0) + (15 * 2.3 * 4 + 30 if store.rating else 0)
            x = x - parts / 2 if align == "center" else x
            cy = y + 22
            if menu:
                draw.rounded_rectangle((x, cy - 21, x + pill_w, cy + 21), radius=21, fill=c["accent"])
                draw.text((x + pill_w / 2, cy), "추천", font=label, fill=c["on_accent"], anchor="mm")
                draw.text((x + pill_w + 18, cy), menu[0], font=mf, fill=WHITE, anchor="lm")
                x += pill_w + 18 + mf.getlength(menu[0]) + 30
            if store.rating:
                _stars(draw, x, cy, store.rating, 15, c["accent"], (225, 225, 225))

        rows.append((30, 44, tail))
    if rows:
        rows[0] = (0,) + rows[0][1:]
    height = sum(gap + h for gap, h, _ in rows)

    def draw_all(draw, x, top, align="left"):
        y = top
        for gap, h, fn in rows:
            y += gap
            fn(draw, x, y, align)
            y += h

    return height, draw_all


def _mg_bottom_text(canvas, ctx: _Ctx, store, number, page, align="left", **options) -> float:
    """아래쪽에 가게 글자를 깔고 글자 윗선을 돌려준다."""
    height, draw_text = _mg_text(ctx, store, number, W - 2 * M, **options)
    top = H - 96 - height
    if height:
        _mg_shade_bottom(canvas, top - 30)
        draw_text(ImageDraw.Draw(canvas), W / 2 if align == "center" else M, top, align)
        ctx.boxes.append((page, (M, top, W - M, top + height)))
    return top


def _mg_full(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """1. 사진 꽉 채움 + 큰 흰 제목."""
    canvas = _mg_photo(ctx, store.photo)
    align = ctx.rng.choice(("left", "left", "center"))
    _mg_bottom_text(canvas, ctx, store, number, page, align, name_max=124)
    return canvas


def _mg_frame_layer(photo: Image.Image, kind: str) -> tuple[Image.Image, float]:
    """메뉴 사진 한 장을 폴라로이드(흰 테두리, 아래 두툼) 또는 둥근 모서리 흰 테두리로 감싼다.
    (조각, 이름표 세로 위치 = 조각 가운데에서 아래로 떨어진 거리)"""
    w, h = photo.size
    if kind == "polaroid":
        pad, bottom = 16, 70
        layer = Image.new("RGBA", (w + 2 * pad, h + pad + bottom), (250, 248, 244, 255))
        layer.paste(photo, (pad, pad))
        return layer, layer.height / 2 - bottom / 2
    ring = 9
    layer = Image.new("RGBA", (w + 2 * ring, h + 2 * ring), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle((0, 0, layer.width - 1, layer.height - 1), radius=34 + ring,
                                            fill=(255, 255, 255, 255))
    mask = Image.new("L", photo.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=34, fill=255)
    layer.paste(photo, (ring, ring), mask)
    return layer, layer.height / 2


def _mg_collage(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """2. 메인 사진 위에 메뉴 사진 1~3장을 살짝 기울여 겹쳐 붙이고 이름표."""
    rng = ctx.rng
    canvas = _mg_photo(ctx, store.photo)
    top = _mg_bottom_text(canvas, ctx, store, number, page, name_max=100)
    extras = _mg_extras(ctx.photos, store)
    labels = _mg_labels(store, len(extras))
    y0, y1 = 170, top - 80
    spots = {1: [(0.62, 0.5)], 2: [(0.33, 0.35), (0.67, 0.66)], 3: [(0.29, 0.28), (0.72, 0.42), (0.45, 0.76)]}
    count = len(extras)
    size = min({1: 520, 2: 430, 3: 350}[count], (y1 - y0) * (0.72 if count == 1 else 0.5))
    flip = rng.random() < 0.5
    kind = rng.choice(("polaroid", "round"))
    pills = []
    for path, label, (sx, sy) in zip(extras, labels, spots[count]):
        sx = 1 - sx if flip else sx
        cx = sx * W + rng.uniform(-24, 24)
        cy = y0 + sy * (y1 - y0) + rng.uniform(-16, 16)
        photo = ctx.photos.fit(path, (size, size * 1.12))
        layer, pill_dy = _mg_frame_layer(photo, kind)
        angle = rng.choice((-1, 1)) * rng.uniform(3, 8)
        layer = _shadow(_rotate(layer, angle), offset=(8, 14), blur=14, opacity=140)
        canvas.alpha_composite(layer, (round(cx - layer.width / 2), round(cy - layer.height / 2)))
        if label:
            pills.append((cx, cy + pill_dy, label))
    draw = ImageDraw.Draw(canvas)
    for cx, cy, label in pills:  # 사진이 이름표를 덮지 않게 마지막에 그린다
        _mg_pill(draw, ctx, cx, cy, label)
    return canvas


def _circle_layer(photo: Image.Image, ring: int) -> Image.Image:
    d = photo.width
    layer = Image.new("RGBA", (d + 2 * ring, d + 2 * ring), (0, 0, 0, 0))
    layer.paste((255, 255, 255, 255), (0, 0), _circle_mask(d + 2 * ring))
    layer.paste(photo, (ring, ring), _circle_mask(d))
    return layer


def _mg_circles(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """3. 동그란 메뉴 사진 + 이름표. 한쪽 세로로 지그재그로 쌓거나(column), 글자 위에 가로로 늘어놓는다(row).
    메인 사진 속 메뉴 위치를 알 수 없으므로 사진의 한 지점을 가리키는 선은 긋지 않는다."""
    rng = ctx.rng
    canvas = _mg_photo(ctx, store.photo)
    top = _mg_bottom_text(canvas, ctx, store, number, page, name_max=104)
    extras = _mg_extras(ctx.photos, store)
    labels = _mg_labels(store, len(extras))
    count = len(extras)
    y0, y1 = 170, top - 50
    spots = []  # (가운데 x, 가운데 y, 지름)
    if count >= 2 and rng.random() < 0.5:
        d = min(250, (W - 2 * M - (count - 1) * 40) / count, (y1 - y0) - 80)
        step = (W - 2 * M - d) / (count - 1)
        cy = y1 - 60 - d / 2
        for i in range(count):
            spots.append((M + d / 2 + step * i, cy + (rng.uniform(-24, 24) if count > 2 else 0), d))
    else:
        slot = (y1 - y0) / count
        d = min({1: 330, 2: 260, 3: 210}[count], slot - 76)
        side = rng.choice((-1, 1))  # -1: 왼쪽
        zig = rng.uniform(40, 90)
        for i in range(count):
            cx = (M + 10 + d / 2) if side < 0 else (W - M - 10 - d / 2)
            cx += -side * zig * (i % 2)
            spots.append((cx, y0 + slot * (i + 0.5) - 20, d))
    for (cx, cy, d), path in zip(spots, extras):
        thumb = _shadow(_circle_layer(ctx.photos.fit(path, (d, d)), 8), offset=(4, 10), blur=12, opacity=130)
        canvas.alpha_composite(thumb, (round(cx - thumb.width / 2), round(cy - thumb.height / 2)))
    draw = ImageDraw.Draw(canvas)
    for (cx, cy, d), label in zip(spots, labels):
        if label:
            _mg_pill(draw, ctx, cx, cy + d / 2 + 26, label, 26)
    return canvas


def _mg_zoom(ctx: _Ctx, path, size) -> Image.Image:
    """메뉴 사진이 없을 때 아래 칸: 같은 사진의 한 부분을 크게 잘라 쓴다."""
    image = ctx.photos.source(path)
    if image is None:
        return Image.new("RGB", (round(size[0]), round(size[1])), ctx.photos.fill)
    w, h = image.size
    zw, zh = w * 0.6, h * 0.6
    x, y = ctx.rng.uniform(0, w - zw), ctx.rng.uniform(0, h - zh)
    crop = image.crop((round(x), round(y), round(x + zw), round(y + zh)))
    return ImageOps.fit(crop, (round(size[0]), round(size[1])), method=Image.Resampling.LANCZOS)


def _mg_split(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """4. 위아래 두 장 + 이음새 위 가게 이름 띠."""
    c, f, rng = ctx.colors, ctx.fonts, ctx.rng
    seam = round(H * rng.uniform(0.44, 0.54))
    canvas = Image.new("RGBA", (W, H), c["dark"] + (255,))
    extras = _mg_extras(ctx.photos, store)
    other = ctx.photos.fit(extras[0], (W, H - seam)) if extras else _mg_zoom(ctx, store.photo, (W, H - seam))
    canvas.paste(ctx.photos.fit(store.photo, (W, seam)), (0, 0))
    canvas.paste(other, (0, seam))
    _mg_bottom_text(canvas, ctx, store, number, page, show_number=False, show_name=False)
    num_f = _font(f["heavy"], 64)
    name, nf = _fit(store.name, f["heavy"], W - 2 * M - 130, 84, 46, 2)
    band_h = max(140, _height(name, nf, 0.08) + 70)
    band = (0, seam - band_h / 2, W, seam + band_h / 2)
    shade = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle(band, fill=(12, 12, 12, 225))
    canvas.alpha_composite(shade)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, band[1], 14, band[3]), fill=c["accent"])
    draw.text((M, seam), f"{number:02d}", font=num_f, fill=c["accent"], anchor="lm")
    name_top = seam - _height(name, nf, 0.08) / 2
    _text(draw, M + 130, name_top, name, nf, WHITE, gap=0.08)
    ctx.boxes.append((page, (M, band[1] + 20, W - M, band[3] - 20)))
    return canvas


def _mg_big_number(canvas: Image.Image, ctx: _Ctx, text: str, right: bool, page: int) -> None:
    """사진 위에 큰 흰 번호를 깐다. 번호 자리의 밝기를 재서, 밝을수록 번호를 진하게 하고
    둘레에 어두운 외곽선과 번진 그림자를 둘러 흰 사진 위에서도 번호 모양이 보이게 한다."""
    big = _font(ctx.fonts["heavy"], 560)
    mask = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(mask).text((W - M + 30 if right else M - 30, 130), text, font=big, fill=255,
                              anchor="ra" if right else "la")
    bbox = mask.getbbox()
    if bbox is None:
        return
    pad = 40
    box = (max(0, bbox[0] - pad), max(0, bbox[1] - pad), min(W, bbox[2] + pad), min(H, bbox[3] + pad))
    glyph = mask.crop(box)
    behind = canvas.crop(box).convert("L")
    level = _percentile(behind, 0.5)
    strength = min(1.0, max(0.0, (level - 80) / 120))  # 0: 어두운 사진, 1: 아주 밝은 사진
    if strength:
        ring = glyph.filter(ImageFilter.MaxFilter(11))
        glow = ring.filter(ImageFilter.GaussianBlur(18))
        shade = Image.new("RGBA", glyph.size, (0, 0, 0, 0))
        shade.putalpha(glow.point(lambda a: round(a * (0.3 + 0.45 * strength))))
        edge = Image.new("RGBA", glyph.size, (20, 20, 20, 0))
        edge.putalpha(ring.point(lambda a: round(a * 0.75 * strength)))
        shade.alpha_composite(edge)
        canvas.alpha_composite(shade, box[:2])
    fill = Image.new("RGBA", glyph.size, WHITE + (0,))
    fill.putalpha(glyph.point(lambda a: round(a * (120 + 115 * strength) / 255)))
    canvas.alpha_composite(fill, box[:2])
    ctx.numbers.append((page, bbox))


def _mg_number(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """5. 큰 번호를 사진 위에 깔고 가게 이름."""
    canvas = _mg_photo(ctx, store.photo)
    _mg_big_number(canvas, ctx, f"{number:02d}", ctx.rng.random() < 0.5, page)
    _mg_bottom_text(canvas, ctx, store, number, page, show_number=False, name_max=124)
    return canvas


_MG_ITEMS = {"full": _mg_full, "collage": _mg_collage, "circles": _mg_circles, "split": _mg_split,
             "number": _mg_number}


def _issue_label(issue: str) -> str:
    issue = _clean(issue)
    if not issue:
        return ""
    return f"No.{int(issue):02d}" if issue.isdigit() else issue


def _mg_cover_text(canvas: Image.Image, ctx: _Ctx, at_top: bool, show_issue: bool = True) -> None:
    """표지 글자: (회차·머리말) / 큰 제목 / 부제, 오른쪽 아래 'N곳 →'. 회차가 비면 회차 자리를 뺀다."""
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    title, tf = _fit(deck.title, f["heavy"], W - 2 * M, 168, 76, 3)
    sub, sf = _fit(deck.subtitle, f["sans"], W - 2 * M, 40, 28, 2)
    issue = _issue_label(deck.issue) if show_issue else ""
    kicker = _clean(deck.kicker)
    head_h = 50 if (issue or kicker) else 0
    title_h = _height(title, tf, 0.06)
    sub_h = 28 + _height(sub, sf, 0.3) if sub else 0
    block = head_h + (26 if head_h else 0) + title_h + sub_h
    if at_top:
        top = 170
        _mg_shade_top(canvas, top, top + block)
    else:
        top = H - 140 - block
        _mg_shade_bottom(canvas, top - 20)
    draw = ImageDraw.Draw(canvas)
    y = top
    if head_h:
        x = M
        if issue:
            issue_f = _font(f["heavy"], 50)
            draw.text((x, y + 25), issue, font=issue_f, fill=c["accent"], anchor="lm")
            x += issue_f.getlength(issue) + 24
            if kicker:
                draw.line((x, y + 25, x + 40, y + 25), fill=c["accent"], width=3)
                x += 58
        if kicker:
            _spaced(draw, x, y + 25, kicker, _font(f["sans"], 30), WHITE, 5)
        y += head_h + 26
    y += _text(draw, M, y, title, tf, WHITE, gap=0.06)
    if sub:
        _text(draw, M, y + 28, sub, sf, (235, 235, 235), gap=0.3)
    ctx.boxes.append((1, (M, top, W - M, top + block)))
    count = f"{len(deck.stores)}곳 →"
    count_f = _font(f["sans"], 28)
    if at_top:  # 아래 "N곳 →"도 읽히게 아래쪽을 부드럽게 깐다(사각형 자국이 남지 않게 전체 폭)
        canvas.alpha_composite(_vertical_fade(canvas.size, H - 260, H - 60, 0, 170))
        _darken_for_text(canvas, (0, H - 92, W, H), WHITE)
    _spaced(ImageDraw.Draw(canvas), W - M, H - 64, count, count_f, c["accent"], 3, align="right")


def _mg_cover_photo(ctx: _Ctx) -> Image.Image:
    # 바로 다음 카드(첫 가게)와 같은 사진이 이어지지 않게 다른 가게 사진을 먼저 고른다
    choices = [p for p in ctx.cover_photos if p != ctx.deck.stores[0].photo] or ctx.cover_photos
    return _mg_photo(ctx, ctx.rng.choice(choices))


def _mg_cover_collage(ctx: _Ctx) -> Image.Image:
    """가게 사진 3장 콜라주(큰 칸 1 + 작은 칸 2, 위 큰 칸 또는 왼쪽 큰 칸) + 아래 큰 제목."""
    rng, gap = ctx.rng, 8
    paths = _mg_cover_pool(ctx)[:3]
    rng.shuffle(paths)
    canvas = Image.new("RGBA", (W, H), ctx.colors["dark"] + (255,))
    if rng.random() < 0.5:
        top_h = round(H * rng.uniform(0.5, 0.6))
        half = (W - gap) // 2
        tiles = [(0, 0, W, top_h), (0, top_h + gap, half, H), (W - half, top_h + gap, W, H)]
    else:
        left = round(W * rng.uniform(0.56, 0.64))
        half = (H - gap) // 2
        tiles = [(0, 0, left, H), (left + gap, 0, W, half), (left + gap, H - half, W, H)]
    for path, (x0, y0, x1, y1) in zip(paths, tiles):
        canvas.paste(ctx.photos.fit(path, (x1 - x0, y1 - y0)), (x0, y0))
    _mg_cover_text(canvas, ctx, at_top=False)
    return canvas


def _mg_cover_issue(ctx: _Ctx) -> Image.Image:
    """큰 회차 번호 표지: 위쪽에 작은 'ISSUE No.'와 포인트 색 큰 숫자('03'), 아래 큰 제목."""
    c, f = ctx.colors, ctx.fonts
    canvas = _mg_cover_photo(ctx)
    number = f"{int(_clean(ctx.deck.issue)):02d}"
    big = _font(f["heavy"], 400)
    label_f = _font(f["sans"], 34)
    top = 170
    bbox = ImageDraw.Draw(canvas).textbbox((M - 12, top + 40), number, font=big, anchor="la")
    _mg_shade_top(canvas, top - 10, bbox[3] + 10, c["accent"], 3.0)
    draw = ImageDraw.Draw(canvas)
    _spaced(draw, M, top, "ISSUE No.", label_f, WHITE, 6)
    draw.text((M - 12, top + 40), number, font=big, fill=c["accent"], anchor="la")
    _mg_cover_text(canvas, ctx, at_top=False, show_issue=False)
    return canvas


def _magazine_cover(ctx: _Ctx) -> Image.Image:
    """표지: 사진 꽉 채움 + 큰 제목 아래(bottom) / 위(top), 가게 사진 3장 콜라주(collage), 큰 회차 번호(issue)."""
    kind = ctx.cover_kind
    if kind == "collage":
        canvas = _mg_cover_collage(ctx)
    elif kind == "issue":
        canvas = _mg_cover_issue(ctx)
    else:
        canvas = _mg_cover_photo(ctx)
        _mg_cover_text(canvas, ctx, at_top=kind == "top")
    return _mg_chrome(canvas, ctx, 1)


def _magazine_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    layout = ctx.plan[number - 1] if number - 1 < len(ctx.plan) else "full"
    if layout in ("collage", "circles") and not _mg_extras(ctx.photos, store):
        layout = "full"
    return _mg_chrome(_MG_ITEMS[layout](ctx, store, number, page), ctx, page)


def _mg_outro_base(ctx: _Ctx) -> tuple[Image.Image, list, object, bool]:
    """마무리 공통: 흐린 어두운 사진 배경과 머리 문구(마무리 문구 또는 블로그 안내)."""
    base = ctx.photos.fit(ctx.cover_photos[-1], (W // 4, H // 4)).filter(ImageFilter.GaussianBlur(5))
    canvas = base.resize((W, H), Image.Resampling.BICUBIC).convert("RGBA")
    canvas.alpha_composite(Image.new("RGBA", (W, H), (10, 10, 10, 190)))
    head_text = ctx.deck.outro_line or MAG_CTA
    head, hf = _fit(head_text, ctx.fonts["heavy"], W - 2 * M, 92, 50, 2)
    return canvas, head, hf, _clean(head_text) != MAG_CTA


def _mg_cta(draw, ctx: _Ctx) -> None:
    cta_f = _font(ctx.fonts["sans"], 30)
    text = MAG_CTA + "  →"
    w = cta_f.getlength(text) + 60
    draw.rounded_rectangle((M, H - 150, M + w, H - 90), radius=30, outline=ctx.colors["accent"], width=3)
    draw.text((M + 30, H - 120), text, font=cta_f, fill=WHITE, anchor="lm")


def _mg_outro_list(ctx: _Ctx, page: int) -> Image.Image:
    """마무리 1: 흐린 사진 배경 + 가게 목록 + 블로그 안내."""
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas, head, hf, cta = _mg_outro_base(ctx)
    start, row = _outro_layout(_height(head, hf, 0.1), 90, len(deck.stores), 120, 170, H - (190 if cta else 110))
    draw = ImageDraw.Draw(canvas)
    y = start + _text(draw, M, start, head, hf, WHITE, gap=0.1)
    draw.rectangle((M, y + 36, M + 70, y + 44), fill=c["accent"])
    top = y + 90
    num_f = _font(f["heavy"], round(min(44, row * 0.4)))
    area_f = _font(f["sans_r"], round(min(26, row * 0.24)))
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        draw.text((M, cy), f"{i + 1:02d}", font=num_f, fill=c["accent"], anchor="lm")
        area_w = area_f.getlength(_clean(store.area)) + 24 if store.area else 0
        name, nf = _fit(store.name, f["sans"], W - 2 * M - 100 - area_w, round(min(42, row * 0.38)), 22, 1)
        _text(draw, M + 100, cy - nf.size / 2, name, nf, WHITE)
        if store.area:
            draw.text((W - M, cy), _clean(store.area), font=area_f, fill=c["muted"], anchor="rm")
        draw.line((M, top + row * (i + 1), W - M, top + row * (i + 1)), fill=(110, 110, 110), width=1)
    ctx.boxes.append((page, (M, start, W - M, top + row * len(deck.stores))))
    if cta:
        _mg_cta(draw, ctx)
    return canvas


def _mg_outro_grid(ctx: _Ctx, page: int) -> Image.Image:
    """마무리 2: 머리 문구 아래에 가게 사진 바둑판(번호 + 가게 이름)."""
    c, f, deck = ctx.colors, ctx.fonts, ctx.deck
    canvas, head, hf, cta = _mg_outro_base(ctx)
    draw = ImageDraw.Draw(canvas)
    y = 170 + _text(draw, M, 170, head, hf, WHITE, gap=0.1)
    draw.rectangle((M, y + 30, M + 70, y + 38), fill=c["accent"])
    n = len(deck.stores)
    cols = n if n <= 3 else 2
    rows = -(-n // cols)
    gap = 18
    gy0, gy1 = y + 80, H - (190 if cta else 110)
    tw = (W - 2 * M - (cols - 1) * gap) / cols
    th = min(tw * 1.45, (gy1 - gy0 - (rows - 1) * gap) / rows)
    gy0 += max(0, (gy1 - gy0 - rows * th - (rows - 1) * gap) / 2)
    num_f = _font(f["heavy"], round(min(48, th * 0.24)))
    for i, store in enumerate(deck.stores):
        x0 = M + (i % cols) * (tw + gap)
        y0 = gy0 + (i // cols) * (th + gap)
        tile = ctx.photos.fit(store.photo, (tw, th)).convert("RGBA")
        name, nf = _fit(store.name, f["sans"], tw - 36, round(min(36, th * 0.17)), 20, 1)
        label_h = nf.size + 28
        tile.alpha_composite(_vertical_fade(tile.size, tile.height - label_h - 110, tile.height - label_h, 0, 200))
        _darken_for_text(tile, (0, tile.height - label_h, tile.width, tile.height), WHITE)
        tdraw = ImageDraw.Draw(tile)
        tdraw.text((18, 14), f"{i + 1:02d}", font=num_f, fill=c["accent"], anchor="la",
                   stroke_width=2, stroke_fill=(20, 20, 20))
        _text(tdraw, 18, tile.height - label_h + 8, name, nf, WHITE)
        mask = Image.new("L", tile.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, tile.width - 1, tile.height - 1), radius=18, fill=255)
        canvas.paste(tile, (round(x0), round(y0)), mask)
        ctx.boxes.append((page, (x0 + 18, y0 + th - label_h + 8, x0 + tw - 18, y0 + th - 10)))
    if cta:
        _mg_cta(ImageDraw.Draw(canvas), ctx)
    return canvas


def _magazine_outro(ctx: _Ctx, page: int) -> Image.Image:
    """마무리: 가게 목록(list) 또는 가게 사진 바둑판(grid)."""
    canvas = (_mg_outro_grid if ctx.outro_kind == "grid" else _mg_outro_list)(ctx, page)
    return _mg_chrome(canvas, ctx, page)


RENDERERS = {
    "editorial": (_editorial_cover, _editorial_item, _editorial_outro),
    "fullbleed": (_fullbleed_cover, _fullbleed_item, _fullbleed_outro),
    "frame": (_frame_cover, _frame_item, _frame_outro),
    "block": (_block_cover, _block_item, _block_outro),
    "magazine": (_magazine_cover, _magazine_item, _magazine_outro),
}


def pick_style(style: str, previous_style: str, rng: random.Random) -> str:
    if style == "random":
        return rng.choice([key for key in STYLES if key != previous_style])
    if style not in STYLES:
        raise CardError("알 수 없는 카드 스타일입니다.")
    return style


def _hue(photos: _Photos, paths: list, rng: random.Random) -> float:
    """가게 사진들을 작게 모아 대표 색을 뽑는다(대표 이미지와 같은 방식)."""
    tiles = [photos.source(path) for path in paths]
    tiles = [tile for tile in tiles if tile is not None]
    if not tiles:
        return rng.choice((0.02, 0.08, 0.55, 0.92))
    board = Image.new("RGB", (64 * len(tiles), 64))
    for i, tile in enumerate(tiles):
        board.paste(ImageOps.fit(tile, (64, 64)), (64 * i, 0))
    return photo_hue(board, rng)


def _jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=90, optimize=True)
    return out.getvalue()


def render_cards(collection: CardDeck, style: str = "random", previous_style: str = "", seed: int | None = None,
                 font_path: str = "") -> tuple[list[tuple[str, bytes]], str]:
    """카드 JPEG 목록 [(kind, JPEG)]과 실제로 쓴 스타일 id. kind는 cover, item, outro."""
    cards, style, _ = _render(collection, style, previous_style, seed, font_path)
    return cards, style


def _render(collection: CardDeck, style: str, previous_style: str, seed: int | None,
            font_path: str) -> tuple[list[tuple[str, bytes]], str, _Ctx]:
    """render_cards 본체. 테스트가 고른 배치(ctx.plan)와 글자 영역(ctx.boxes)을 볼 수 있게 ctx도 돌려준다."""
    if not 1 <= len(collection.stores) <= MAX_STORES:
        raise CardError(f"카드를 만들 가게를 1~{MAX_STORES}곳 골라 주세요.")
    rng = random.Random(seed)
    style = pick_style(style, previous_style, rng)
    fonts = _fonts(font_path)
    photos = _Photos((60, 56, 52))
    paths = [store.photo for store in collection.stores]
    if style == "magazine":
        colors = _mag_palette(collection)
    else:
        colors = _palette(style, _hue(photos, paths, rng), rng)
    photos.fill = colors.get("dark") or colors.get("rule") or colors["bg"]
    total = 1 + len(collection.stores) + (1 if collection.show_outro else 0)
    usable = [p for p in paths if photos.source(p) is not None] or paths[:1]
    ctx = _Ctx(collection, fonts, colors, photos, rng, total, cover_photos=usable[:4])
    if style == "magazine":
        ctx.plan = _mg_plan(collection.stores, photos, rng)
        ctx.cover_kind = _mg_pick_cover(ctx)
        ctx.outro_kind = _mg_pick_outro(ctx)
        logger.info("magazine layouts: cover=%s items=%s outro=%s", ctx.cover_kind, ",".join(ctx.plan),
                    ctx.outro_kind, extra={"stage": "cards"})
    cover, item, outro = RENDERERS[style]
    cards = [("cover", _jpeg(cover(ctx)))]
    for number, store in enumerate(collection.stores, start=1):
        cards.append(("item", _jpeg(item(ctx, store, number, number + 1))))
    if collection.show_outro:
        cards.append(("outro", _jpeg(outro(ctx, total))))
    return cards, style, ctx
