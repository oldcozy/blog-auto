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


def _text(draw, x: float, top: float, lines, font, fill, align: str = "left", gap: float = 0.25, track: float = 0,
          **kwargs) -> int:
    """여러 줄을 위쪽 기준으로 그리고 차지한 높이를 돌려준다.
    track은 자간(글자 크기 대비 비율). 큰 제목은 조금 좁혀(-0.02 안팎) 덩어리로 읽히게 한다. 좁히기만 하므로 폭 맞춤은 그대로 안전하다."""
    step = font.size * (1 + gap)
    if not track:
        anchor = {"left": "lm", "center": "mm", "right": "rm"}[align]
        for index, line in enumerate(lines):
            draw.text((x, top + index * step + font.size / 2), line, font=font, fill=fill, anchor=anchor, **kwargs)
        return _height(lines, font, gap)
    spacing = font.size * track
    for index, line in enumerate(lines):
        width = _spaced_width(line, font, spacing)
        lx = x - width / 2 if align == "center" else x - width if align == "right" else x
        cy = top + index * step + font.size / 2
        for ch in line:
            draw.text((lx, cy), ch, font=font, fill=fill, anchor="lm", **kwargs)
            lx += font.getlength(ch) + spacing
    return _height(lines, font, gap)


def _line_w(line: str, font, track: float = 0) -> float:
    return _spaced_width(line, font, font.size * track) if track else font.getlength(line)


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
    plan: list = field(default_factory=list)  # 가게 카드마다 고른 배치(MAG_LAYOUTS, VARIANTS[style][0])
    boxes: list = field(default_factory=list)  # 사진 위 흰 글씨 영역 [(page, box)] (대비 확인용)
    numbers: list = field(default_factory=list)  # 매거진 사진: 큰 번호 영역 [(page, box)] (대비 확인용)
    cover_kind: str = "bottom"  # 표지 배치(MAG_COVERS, VARIANTS[style][1])
    outro_kind: str = "list"  # 마무리 배치(MAG_OUTROS, VARIANTS[style][2])
    variant: dict = field(default_factory=dict)  # 덱 전체 규칙(정렬, 여백, 머리줄, 좌우 뒤집기 등). 모든 장이 같이 쓴다
    tokens: dict = field(default_factory=dict)  # 스타일 디자인 규칙(TOKENS[style]). 표지·내용·마무리 모두 이것만 쓴다
    sizes: dict = field(default_factory=dict)  # 덱 단위로 맞춘 글자 크기 {(역할, 폭, ...): 크기}
    heights: dict = field(default_factory=dict)  # 덱 단위로 맞춘 글자 묶음 높이 {역할: 높이}
    used_sizes: dict = field(default_factory=dict)  # 테스트용: 역할별로 실제 그린 글자 크기 {역할: {크기,...}}

    def tk(self, name: str):
        return self.tokens[name]


# ---------- 덱 단위 맞춤 ----------
# 한 묶음 안의 내용 장은 같은 틀을 반복하므로 가게 이름·한 줄 소개·추천 메뉴의 글자 크기를 장마다 따로 줄이지 않는다.
# 묶음의 모든 가게 문구가 들어가는 가장 큰 크기 하나를 정해 모든 장에 같이 쓴다(1장보다 2장 이름이 갑자기 커지는 일 방지).
# 글자 묶음 높이도 묶음에서 가장 큰 값으로 자리를 잡아 사진 틀과 글자 시작선이 모든 장에서 같게 한다.


def _deck_fit(ctx: "_Ctx", role: str, text: str, getter, font_path: str, width: float, max_size: int, min_size: int,
              max_lines: int = 2):
    """text를 덱 공통 크기로 맞춘다. 공통 크기 = 묶음의 모든 가게 문구(getter(store))가 max_lines에 들어가는 크기 중 최소."""
    key = (role, font_path, round(width), max_size, min_size, max_lines)
    if key not in ctx.sizes:
        sizes = [_fit(t, font_path, width, max_size, min_size, max_lines)[1].size
                 for t in (getter(store) for store in ctx.deck.stores) if _clean(t)]
        ctx.sizes[key] = min(sizes) if sizes else max_size
    size = ctx.sizes[key]
    lines, font = _fit(text, font_path, width, size, size, max_lines)
    if lines:
        ctx.used_sizes.setdefault(role, set()).add(font.size)
    return lines, font


def _deck_height(ctx: "_Ctx", role: str, measure) -> float:
    """묶음의 모든 가게에서 measure(store, number)가 돌려준 높이 중 최대(덱 공통 글자 자리)."""
    if role not in ctx.heights:
        ctx.heights[role] = max(measure(store, i) for i, store in enumerate(ctx.deck.stores, start=1))
    return ctx.heights[role]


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


# ---------- 공용: 배치 고르기, 머리줄, 글자 묶음 ----------
# 매거진 사진 외 4종도 seed로 표지·가게 카드·마무리 배치를 고른다. 바탕, 글꼴, 선, 색 같은 스타일의 정체성은 그대로 두고
# 사진과 글자의 자리, 사진 모양만 바꾼다. 가게 카드는 바로 앞 카드와 같은 배치를 피한다.

M = 72  # 바깥 여백

ED_LAYOUTS = ("top", "bottom", "pair", "side")  # 사진 위 / 글 위 사진 아래 / 사진 두 장 나란히 / 사진 한쪽 세로
ED_COVERS = ("below", "above", "side")  # 사진 아래 제목 / 제목 아래 사진 / 사진 왼쪽 제목 오른쪽
ED_OUTROS = ("left", "center")  # 정렬(덱 정렬을 따른다)
FB_LAYOUTS = ("bottom", "top", "center", "left")  # 글자 아래 / 위 / 가운데 / 왼쪽 세로 그러데이션
FB_COVERS = ("slices", "rows", "single")  # 세로 띠 + 아래 제목 / 가로 띠 + 가운데 제목 / 사진 한 장 + 위 제목
FB_OUTROS = ("left", "center")
FR_LAYOUTS = ("tall", "square", "wide", "pair")  # 사진 비율: 세로로 길게 / 정사각 / 가로 / 두 장 나란히
FR_COVERS = ("grid", "single", "title_top")
FR_OUTROS = ("center", "left")
BL_LAYOUTS = ("arch", "circle", "round", "side")  # 사진 창: 아치 / 원 / 둥근 사각 / 한쪽 아치 + 큰 번호
BL_COVERS = ("circles", "arch", "title_top")
BL_OUTROS = ("pills", "plain")
VARIANTS = {
    "editorial": (ED_LAYOUTS, ED_COVERS, ED_OUTROS),
    "fullbleed": (FB_LAYOUTS, FB_COVERS, FB_OUTROS),
    "frame": (FR_LAYOUTS, FR_COVERS, FR_OUTROS),
    "block": (BL_LAYOUTS, BL_COVERS, BL_OUTROS),
}
STAR_W = 15 * 2.3 * 4 + 30  # 반지름 15 별 5개 폭
CTA = "자세한 후기는 블로그에서"

# 스타일 디자인 규칙(토큰). 한 묶음의 표지·내용·마무리는 이 값만 쓴다. 같은 스타일의 변형(배치, 정렬, 여백)도 같은 값을 공유한다.
# 크기(px, 1080×1350 기준): small = 머리말·쪽 번호, num = 내용 장 번호, name/line/menu = 가게 이름·한 줄 소개·추천 메뉴
# (최대, 최소, 줄 수), title/sub = 표지 제목·부제, head = 마무리 제목, list = 마무리 목록 가게 이름 최대, star = 별 반지름.
# lead_* = 줄 간격(글자 크기 대비), track_* = 자간(큰 글씨는 살짝 좁힌다), gap_* = 글자 묶음 사이 간격.
# 휴대폰에서 1080px 카드는 대략 1/3로 줄어 보이므로 본문(한 줄 소개)은 28px 아래로 내리지 않는다.
TOKENS: dict[str, dict] = {
    "editorial": {
        "m": 80, "head_y": 72, "small": 24, "num": 34, "star": 14,
        "name": (84, 46, 2), "line": (36, 28, 2), "menu": (28, 24), "title": (128, 64), "sub": (38, 28),
        "head": (88, 48), "list": 42, "lead_title": 0.12, "lead_name": 0.14, "lead_line": 0.45,
        "track_title": -0.035, "track_name": -0.025, "gap_name": 18, "gap_line": 28, "gap_tail": 26, "gap_photo": 44,
    },
    "fullbleed": {
        "m": 72, "head_y": 76, "small": 26, "num": 60, "star": 15,
        "name": (108, 56, 2), "line": (38, 30, 2), "menu": (30, 24), "title": (148, 72), "sub": (40, 28),
        "head": (92, 52), "list": 42, "lead_title": 0.06, "lead_name": 0.08, "lead_line": 0.36,
        "track_title": -0.02, "track_name": -0.02, "gap_name": 18, "gap_line": 24, "gap_tail": 30, "gap_photo": 0,
    },
    "frame": {
        "m": 104, "head_y": 62, "small": 22, "num": 22, "star": 12,
        "name": (64, 40, 2), "line": (32, 28, 2), "menu": (26, 22), "title": (84, 48), "sub": (32, 26),
        "head": (64, 40), "list": 38, "lead_title": 0.22, "lead_name": 0.2, "lead_line": 0.5,
        "track_title": -0.02, "track_name": -0.015, "gap_name": 20, "gap_line": 28, "gap_tail": 20, "gap_photo": 52,
    },
    "block": {
        "m": 72, "head_y": 76, "small": 24, "num": 156, "star": 15,
        "name": (92, 50, 2), "line": (34, 28, 2), "menu": (28, 22), "title": (132, 64), "sub": (36, 26),
        "head": (84, 50), "list": 40, "lead_title": 0.1, "lead_name": 0.1, "lead_line": 0.4,
        "track_title": -0.01, "track_name": -0.01, "gap_name": 16, "gap_line": 22, "gap_tail": 28, "gap_photo": 48,
    },
    "magazine": {
        "m": 72, "head_y": 76, "small": 26, "num": 54, "num_big": 520, "star": 15,
        "name": (112, 52, 2), "line": (38, 30, 2), "menu": (30, 24), "title": (164, 76), "sub": (40, 28),
        "head": (88, 50), "list": 42, "lead_title": 0.06, "lead_name": 0.08, "lead_line": 0.34,
        "track_title": -0.025, "track_name": -0.02, "gap_name": 18, "gap_line": 24, "gap_tail": 30, "gap_photo": 0,
    },
}


def _one_layout(rng: random.Random, count: int, weights: dict) -> list[str]:
    """묶음 전체에 쓸 내용 장 배치 하나를 고른다. 내용 장은 모두 같은 틀을 반복한다(장마다 따로 고르지 않음)."""
    weights = {key: w for key, w in weights.items() if w > 0}
    pick = rng.choices(list(weights), list(weights.values()))[0]
    return [pick] * count


def _pick_variants(ctx: "_Ctx", style: str) -> None:
    """매거진 사진 외 스타일의 덱 규칙(ctx.variant), 내용 장 배치(ctx.plan, 모두 같음), 표지·마무리 배치를 고른다.
    다시 만들기(seed가 바뀜)는 이 묶음 단위 선택만 바꾼다. 글꼴 크기 단계·여백 같은 규칙은 TOKENS[style]로 고정."""
    rng, photos, stores = ctx.rng, ctx.photos, ctx.deck.stores
    _, covers, outros = VARIANTS[style]
    tall = sum(_tall(photos, store.photo) for store in stores) * 2 >= len(stores)  # 세로 사진이 절반 이상
    extras = all(_mg_extras(photos, store) for store in stores)  # 모든 가게에 메뉴 사진이 있을 때만 두 장 배치를 더 고른다
    if style == "editorial":
        ctx.variant = {"align": rng.choice(("left", "left", "center")), "head": rng.choice(("rule", "double")),
                       "flip": rng.random() < 0.5}
        weights = {"top": 3, "bottom": 2, "pair": 1 + 1.5 * extras, "side": 2.5 if tall else 1}
    elif style == "fullbleed":
        ctx.variant = {}
        weights = {"bottom": 3, "top": 2, "center": 1.5, "left": 2}
    elif style == "frame":
        ctx.variant = {"margin": rng.choice((88, 104, 120)), "align": rng.choice(("center", "center", "left"))}
        weights = {"tall": 3 if tall else 1, "wide": 1 if tall else 3, "square": 2, "pair": 1 + 1.5 * extras}
    else:
        ctx.variant = {"flip": rng.random() < 0.5}
        weights = {"arch": 3, "circle": 2.5, "round": 2, "side": 2}
    ctx.plan = _one_layout(rng, len(stores), weights)
    options = [kind for kind in covers if not (kind == "rows" and len(ctx.cover_photos) < 2)]
    ctx.cover_kind = rng.choice(options)
    # 정렬이 있는 스타일의 마무리는 덱 정렬을 따른다(한 세트 안에서 정렬이 섞이지 않게)
    ctx.outro_kind = ctx.variant["align"] if "align" in ctx.variant else rng.choice(outros)


def _cta_text(deck: CardDeck) -> str:
    """마무리 장의 블로그 안내 문구: 마무리 문구(cards.outro.line), 비면 기본 문구."""
    return _clean(deck.outro_line) or CTA


def _tall(photos: _Photos, path) -> bool:
    image = photos.source(path)
    return image is None or image.height >= image.width


def _layout(ctx: "_Ctx", number: int, default: str) -> str:
    return ctx.plan[number - 1] if number - 1 < len(ctx.plan) else default


def _second(ctx: "_Ctx", store: CardStore, size) -> Image.Image:
    """두 번째 사진: 메뉴 사진 첫 장, 없으면 같은 사진의 한 부분을 크게 잘라 쓴다."""
    extras = _mg_extras(ctx.photos, store)
    return ctx.photos.fit(extras[0], size) if extras else _mg_zoom(ctx, store.photo, size)


def _fit_spaced(text: str, font, spacing: float, max_w: float) -> str:
    """자간 벌린 한 줄이 max_w를 넘으면 끝을 '…'로 줄인다."""
    text = _clean(text)
    if _spaced_width(text, font, spacing) <= max_w:
        return text
    while text:
        text = text[:-1].rstrip()
        if text and _spaced_width(text + "…", font, spacing) <= max_w:
            return text + "…"
    return ""


def _kicker(ctx: "_Ctx", page: int) -> str:
    """머리말. 표지에는 회차(있을 때)를 앞에 붙인다: 'No.03 · 구미 송정동'."""
    parts = (_issue_label(ctx.deck.issue) if page == 1 else "", _clean(ctx.deck.kicker))
    return " · ".join(part for part in parts if part)


def _corner(draw, ctx: "_Ctx", page: int, y: float, font, color, right: float = W - M) -> float:
    """오른쪽 위: 계정 이름(있을 때) | 쪽 번호. 차지한 폭을 돌려준다."""
    width = _spaced(draw, right, y, _page(page, ctx.total), font, color, 3, align="right")
    handle = _fit_spaced(ctx.deck.handle, font, 2, 300)
    if handle:
        bar = right - width - 18
        draw.line((bar, y - 11, bar, y + 11), fill=color, width=2)
        width += 36 + _spaced(draw, bar - 18, y, handle, font, color, 2, align="right")
    return width


def _ax(x: float, width: float, align: str) -> float:
    """정렬 기준 x(왼쪽 끝 x와 폭에서)."""
    return {"left": x, "center": x + width / 2, "right": x + width}[align]


def _gx(x: float, width: float, group_w: float, align: str) -> float:
    """폭 group_w짜리 묶음의 왼쪽 끝 x."""
    return {"left": x, "center": x + (width - group_w) / 2, "right": x + width - group_w}[align]


def _stack(rows):
    """[(앞 간격, 높이, 그리기(draw, x, y))] → (전체 높이, 그리기(draw, x, top)). 첫 줄의 앞 간격은 무시한다."""
    height = sum(gap + h for gap, h, _ in rows) - (rows[0][0] if rows else 0)

    def draw_all(draw, x, top):
        y = top
        for i, (gap, h, fn) in enumerate(rows):
            y += gap if i else 0
            fn(draw, x, y)
            y += h

    return height, draw_all


def _fade(size, points, vertical: bool = True, color=(0, 0, 0)) -> Image.Image:
    """points [(위치, 투명도)] 사이를 부드럽게 잇는 색 막. vertical=False면 가로 방향."""
    w, h = size
    n = h if vertical else w
    strip = Image.new("L", (1, n) if vertical else (n, 1))
    for i in range(n):
        if i <= points[0][0]:
            a = points[0][1]
        elif i >= points[-1][0]:
            a = points[-1][1]
        else:
            for (p0, a0), (p1, a1) in zip(points, points[1:]):
                if p0 <= i <= p1:
                    t = (i - p0) / max(1, p1 - p0)
                    a = a0 + (a1 - a0) * t * t * (3 - 2 * t)
                    break
        strip.putpixel((0, i) if vertical else (i, 0), round(a))
    layer = Image.new("RGBA", size, color + (0,))
    layer.putalpha(strip.resize(size))
    return layer


# ---------- 매거진 지면(editorial) ----------
# 따뜻한 종이색 바탕, 위쪽 머리말 줄과 얇은 선, 큰 사진, 명조 큰 제목. 잡지 본문면처럼 넉넉한 바깥 여백(80)과
# 좁힌 자간의 명조 제목, 넓은 행간의 명조 본문, 작은 고딕 머리말로 위계를 만든다. 장식은 포인트 색 짧은 막대 하나.
# 변형(묶음 단위): 정렬(왼쪽/가운데), 머리줄(한 줄 선 / 가운데 명조 머리말 + 겹줄), 내용 장 사진 위·아래·두 장·세로 한쪽(+좌우),
# 표지 사진 아래 제목 / 제목 아래 사진 / 사진 왼쪽 + 제목 오른쪽.

ED_TOP = 136  # 머리줄 아래 내용 시작선(모든 장 공통)


def _ed_header(draw, ctx: _Ctx, page: int) -> None:
    c, f, m, y = ctx.colors, ctx.fonts, ctx.tk("m"), ctx.tk("head_y")
    small = _font(f["sans_r"], ctx.tk("small"))
    if ctx.variant.get("head") == "double":
        page_w = _spaced(draw, W - m, y, _page(page, ctx.total), small, c["muted"], 3, align="right")
        handle = _fit_spaced(ctx.deck.handle, small, 2, 300)
        handle_w = _spaced(draw, m, y, handle, small, c["muted"], 2) if handle else 0
        serif = _font(f["serif_r"], ctx.tk("small") + 2)
        side = max(page_w, handle_w) + 30
        _spaced(draw, W / 2, y, _fit_spaced(_kicker(ctx, page), serif, 4, W - 2 * m - 2 * side), serif, c["ink"], 4,
                align="center")
        draw.line((m, y + 30, W - m, y + 30), fill=c["rule"], width=1)
        draw.line((m, y + 36, W - m, y + 36), fill=c["rule"], width=1)
        return
    used = _corner(draw, ctx, page, y, small, c["muted"], right=W - m)
    _spaced(draw, m, y, _fit_spaced(_kicker(ctx, page), small, 5, W - 2 * m - used - 40), small, c["muted"], 5)
    draw.line((m, y + 32, W - m, y + 32), fill=c["rule"], width=1)


def _ed_text(ctx: _Ctx, store: CardStore, number: int, width: float, align: str = "left"):
    """가게 글자 묶음: 번호—동네 / 이름(명조) / 한 줄 소개 / 추천·별점. 크기는 덱 공통(_deck_fit)."""
    c, f, t = ctx.colors, ctx.fonts, ctx.tokens
    narrow = width < 600
    small = t["small"]
    label_f, area_f, num_f = _font(f["sans"], small), _font(f["sans_r"], small), _font(f["serif"], t["num"])
    label_w = label_f.getlength("추천") + 20
    star_room = 0 if narrow or not any(s.rating for s in ctx.deck.stores) else STAR_W + 36
    name_max, name_min, name_lines = t["name"]
    if narrow:  # 세로 한쪽 사진 배치: 좁은 단이라 한 단계 작게, 세 줄까지
        name_max, name_lines = round(name_max * 0.82), 3
    name, nf = _deck_fit(ctx, "name", store.name, lambda s: s.name, f["serif"], width, name_max, name_min, name_lines)
    line, lf = _deck_fit(ctx, "line", store.line, lambda s: s.line, f["serif_r"], width, t["line"][0], t["line"][1],
                         3 if narrow else t["line"][2])
    menu, mf = _deck_fit(ctx, "menu", store.menu, lambda s: s.menu, f["sans_r"], width - label_w - star_room,
                         t["menu"][0], t["menu"][1], 1)
    area = _fit_spaced(store.area, area_f, 3, width - 136)
    num = f"{number:02d}"
    num_w = num_f.getlength("00")

    def meta(draw, x, y):
        group = num_w + 60 + (16 + _spaced_width(area, area_f, 3) if area else 0)
        x0, cy = _gx(x, width, group, align), y + 20
        draw.text((x0, cy), num, font=num_f, fill=c["accent"], anchor="lm")
        draw.line((x0 + num_w + 14, cy, x0 + num_w + 56, cy), fill=c["accent"], width=1)
        if area:
            _spaced(draw, x0 + num_w + 72, cy, area, area_f, c["muted"], 3)

    def tail(show_menu, show_stars):
        def fn(draw, x, y):
            cy = y + 18
            menu_w = label_w + mf.getlength(menu[0]) if show_menu else 0
            gap = 36 if show_menu and show_stars else 0
            x0 = x if align == "left" and gap else _gx(x, width, menu_w + gap + (STAR_W if show_stars else 0), align)
            if show_menu:
                draw.text((x0, cy), "추천", font=label_f, fill=c["accent"], anchor="lm")
                draw.text((x0 + label_w, cy), menu[0], font=mf, fill=c["ink"], anchor="lm")
            if show_stars:
                if align == "left" and gap:  # 왼쪽 정렬: 별점은 오른쪽 끝
                    _stars(draw, x + width, cy, store.rating, t["star"], c["accent"], c["muted"], align="right")
                else:
                    _stars(draw, x0 + menu_w + gap, cy, store.rating, t["star"], c["accent"], c["muted"])
        return fn

    rows = [(0, 40, meta),
            (t["gap_name"], _height(name, nf, t["lead_name"]),
             lambda d, x, y: _text(d, _ax(x, width, align), y, name, nf, c["ink"], align, gap=t["lead_name"],
                                   track=t["track_name"]))]
    if line:
        rows.append((t["gap_line"], _height(line, lf, t["lead_line"]),
                     lambda d, x, y: _text(d, _ax(x, width, align), y, line, lf, c["ink"], align, gap=t["lead_line"])))
    if menu and store.rating and narrow:
        rows += [(t["gap_tail"], 36, tail(True, False)), (8, 36, tail(False, True))]
    elif menu or store.rating:
        rows.append((t["gap_tail"], 36, tail(bool(menu), bool(store.rating))))
    return _stack(rows)


def _ed_footer(draw, ctx: _Ctx, text: str, align: str) -> None:
    c, m = ctx.colors, ctx.tk("m")
    draw.line((m, H - 82, W - m, H - 82), fill=c["rule"], width=1)
    _spaced(draw, _ax(m, W - 2 * m, align), H - 54, text, _font(ctx.fonts["sans_r"], ctx.tk("small")), c["muted"], 3,
            align=align)


def _ed_bar(draw, ctx: _Ctx, x: float, y: float) -> None:
    draw.rectangle((x, y, x + 56, y + 5), fill=ctx.colors["accent"])


def _editorial_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _ed_header(draw, ctx, 1)
    kind = ctx.cover_kind
    align = "left" if kind == "side" else ctx.variant.get("align", "left")
    top, bottom = ED_TOP, H - 110
    photos = ctx.cover_photos
    lead, track = t["lead_title"], t["track_title"]
    if kind == "side":
        pw = 560
        for path, box in zip(photos, _grid((m, top, m + pw, bottom), len(photos), 10)):
            _paste(canvas, ctx.photos.fit(path, (box[2] - box[0], box[3] - box[1])), box[:2])
        tx = m + pw + 40
        tw = W - m - tx
        title, tf = _fit(deck.title, f["serif"], tw, round(t["title"][0] * 0.72), round(t["title"][1] * 0.7), 4)
        sub, sf = _fit(deck.subtitle, f["serif_r"], tw, round(t["sub"][0] * 0.85), t["sub"][1] - 4, 3)
        y = bottom - _height(title, tf, lead) - (24 + _height(sub, sf, 0.4) if sub else 0)
        _ed_bar(draw, ctx, tx, y - 40)
        y += _text(draw, tx, y, title, tf, c["ink"], gap=lead, track=track)
        if sub:
            _text(draw, tx, y + 24, sub, sf, c["muted"], gap=0.4)
    else:
        title, tf = _fit(deck.title, f["serif"], W - 2 * m, t["title"][0], t["title"][1], 2)
        sub, sf = _fit(deck.subtitle, f["serif_r"], W - 2 * m, t["sub"][0], t["sub"][1], 1)
        text_h = 40 + _height(title, tf, lead) + (24 + _height(sub, sf) if sub else 0)
        if kind == "above":
            ty = top + 34
            pbox = (m, ty + text_h + 46, W - m, bottom)
        else:
            pbox = (m, top, W - m, bottom - text_h - 36)
            ty = pbox[3] + 28
        for path, box in zip(photos, _grid(pbox, len(photos), 10)):
            _paste(canvas, ctx.photos.fit(path, (box[2] - box[0], box[3] - box[1])), box[:2])
        _ed_bar(draw, ctx, _gx(m, W - 2 * m, 56, align), ty)
        x = _ax(m, W - 2 * m, align)
        y = ty + 40 + _text(draw, x, ty + 40, title, tf, c["ink"], align, gap=lead, track=track)
        if sub:
            _text(draw, x, y + 24, sub, sf, c["muted"], align)
    _ed_footer(draw, ctx, f"{len(deck.stores)}곳의 기록", align)
    return canvas


def _ed_text_h(ctx: _Ctx, width: float, align: str) -> float:
    return _deck_height(ctx, f"ed_text_{round(width)}", lambda s, n: _ed_text(ctx, s, n, width, align)[0])


def _editorial_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c, t = ctx.colors, ctx.tokens
    m = t["m"]
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _ed_header(draw, ctx, page)
    layout = _layout(ctx, number, "top")
    top, bottom, width = ED_TOP, H - 72, W - 2 * m
    if layout == "side":  # 사진을 한쪽에 세로로 길게, 글자는 반대쪽 아래(좌우는 묶음 전체가 같다)
        pw = 540
        photo_left = not ctx.variant.get("flip", False)
        tw = width - pw - 44
        _, draw_text = _ed_text(ctx, store, number, tw, "left")
        h = _ed_text_h(ctx, tw, "left")
        _paste(canvas, ctx.photos.fit(store.photo, (pw, bottom - top)), (m if photo_left else W - m - pw, top))
        draw_text(draw, m + pw + 44 if photo_left else m, bottom - h)
        return canvas
    align = ctx.variant.get("align", "left")
    _, draw_text = _ed_text(ctx, store, number, width, align)
    h = _ed_text_h(ctx, width, align)
    gap = t["gap_photo"]
    if layout == "bottom":
        draw_text(draw, m, top + 20)
        pbox = (m, top + 20 + h + gap, W - m, bottom)
    else:
        pbox = (m, top, W - m, bottom - h - gap)
        draw_text(draw, m, pbox[3] + gap - 10)
    if layout == "pair":
        first, second = _grid(pbox, 2, 12)
        _paste(canvas, ctx.photos.fit(store.photo, (first[2] - first[0], first[3] - first[1])), first[:2])
        _paste(canvas, _second(ctx, store, (second[2] - second[0], second[3] - second[1])), second[:2])
    else:
        _paste(canvas, ctx.photos.fit(store.photo, (pbox[2] - pbox[0], pbox[3] - pbox[1])), pbox[:2])
    return canvas


def _editorial_outro(ctx: _Ctx, page: int) -> Image.Image:
    """마무리: 정리 제목(표지 제목) + 가게 목록 + 블로그 안내(마무리 문구)."""
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _ed_header(draw, ctx, page)
    align = ctx.outro_kind if ctx.outro_kind in ("left", "center") else "left"
    small = _font(f["sans_r"], t["small"])
    head, hf = _fit(deck.title, f["serif"], W - 2 * m, t["head"][0], t["head"][1], 2)
    head_h = 44 + _height(head, hf, t["lead_title"])
    start, row = _outro_layout(head_h, 90, len(deck.stores), 124, 200, H - 130)
    _spaced(draw, _ax(m, W - 2 * m, align), start + 12, "한눈에 보기", small, c["accent"], 5, align=align)
    y = start + 44 + _text(draw, _ax(m, W - 2 * m, align), start + 44, head, hf, c["ink"], align, gap=t["lead_title"],
                           track=t["track_title"])
    _ed_bar(draw, ctx, _gx(m, W - 2 * m, 56, align), y + 36)
    top = y + 90
    num_f = _font(f["serif"], min(t["num"], round(row * 0.34)))
    area_f = _font(f["sans_r"], min(t["small"], round(row * 0.24)))
    list_size = min(t["list"], round(row * 0.38))
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        num = f"{i + 1:02d}"
        if align == "center":  # 번호 + 이름을 가운데, 동네는 그 아래 작게
            area = _fit_spaced(store.area, area_f, 2, W - 2 * m)
            num_w = num_f.getlength(num) + 24
            name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["serif"], W - 2 * m - num_w, list_size,
                                 22, 1)
            name_cy = cy - (area_f.size + 8) / 2 if area else cy
            x0 = W / 2 - (num_w + nf.getlength(name[0])) / 2
            draw.text((x0, name_cy), num, font=num_f, fill=c["accent"], anchor="lm")
            draw.text((x0 + num_w, name_cy), name[0], font=nf, fill=c["ink"], anchor="lm")
            if area:
                _spaced(draw, W / 2, cy + (nf.size + 8) / 2, area, area_f, c["muted"], 2, align="center")
        else:
            draw.text((m, cy), num, font=num_f, fill=c["accent"], anchor="lm")
            area_w = max((area_f.getlength(_clean(s.area)) + 20 for s in deck.stores if s.area), default=0)
            name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["serif"], W - 2 * m - 90 - area_w,
                                 list_size, 22, 1)
            _text(draw, m + 90, cy - nf.size / 2, name, nf, c["ink"])
            if store.area:
                draw.text((W - m, cy), _clean(store.area), font=area_f, fill=c["muted"], anchor="rm")
        draw.line((m, top + row * (i + 1), W - m, top + row * (i + 1)), fill=c["rule"], width=1)
    _ed_footer(draw, ctx, _cta_text(deck) + "  →", align)
    return canvas


# ---------- 사진 꽉 채움(fullbleed) ----------
# 사진이 카드 전체를 덮고 어두운 그러데이션 위에 굵은 고딕 큰 흰 글씨. 포스터처럼 제목 하나가 화면을 잡고
# 나머지(머리말, 번호, 추천)는 작게 물러난다. 장식은 포인트 색 막대·알약 하나.
# 변형(묶음 단위): 내용 장 글자 자리(아래/위/가운데/왼쪽 세로 그러데이션), 표지 세로 띠·가로 띠·한 장, 마무리 정렬.


def _fb_header(rgba: Image.Image, ctx: _Ctx, page: int) -> Image.Image:
    """위쪽 머리말 줄을 깔고 그린 RGB 카드를 돌려준다."""
    m, y = ctx.tk("m"), ctx.tk("head_y")
    rgba.alpha_composite(_vertical_fade(rgba.size, 0, 260, 120, 0))
    _darken_for_text(rgba, (0, y - 36, W, y + 34), WHITE)
    canvas = rgba.convert("RGB")
    draw = ImageDraw.Draw(canvas)
    small = _font(ctx.fonts["sans"], ctx.tk("small"))
    used = _corner(draw, ctx, page, y, small, WHITE, right=W - m)
    _spaced(draw, m, y, _fit_spaced(_kicker(ctx, page), small, 5, W - 2 * m - used - 40), small, WHITE, 5)
    return canvas


def _fb_shade(rgba: Image.Image, kind: str, box) -> None:
    """글자 영역(box)을 kind에 맞는 방향의 그러데이션으로 깔고, 흰 글씨 대비가 4.5 이상 되게 더 덮는다."""
    x0, y0, x1, y1 = box
    if kind == "top":
        rgba.alpha_composite(_fade(rgba.size, [(y1 - 20, 215), (y1 + 300, 0)]))
        _darken_for_text(rgba, (0, 0, W, y1 + 30), WHITE)
    elif kind == "center":
        rgba.alpha_composite(_fade(rgba.size, [(y0 - 300, 0), (y0 - 30, 200), (y1 + 30, 200), (y1 + 300, 0)]))
        _darken_for_text(rgba, (0, y0 - 30, W, y1 + 30), WHITE)
    elif kind == "left":
        rgba.alpha_composite(_fade(rgba.size, [(x1 - 40, 215), (x1 + 320, 0)], vertical=False))
        rgba.alpha_composite(_fade(rgba.size, [(y0 - 300, 0), (y0, 90)]))
        _darken_for_text(rgba, (0, y0 - 30, x1 + 30, H), WHITE)
    else:
        rgba.alpha_composite(_fade(rgba.size, [(y0 - 300, 0), (y0 + 40, 215)]))
        _darken_for_text(rgba, (0, y0 - 30, W, H), WHITE)


def _fb_text(ctx: _Ctx, store: CardStore, number: int, width: float, align: str):
    """가게 글자 묶음: 번호—동네 / 이름 / 한 줄 소개 / 추천 알약·별점. 크기는 덱 공통."""
    c, f, t = ctx.colors, ctx.fonts, ctx.tokens
    num_f, area_f, label = _font(f["heavy"], t["num"]), _font(f["sans"], t["small"] + 2), _font(f["sans"], t["small"] - 2)
    num = f"{number:02d}"
    num_w = num_f.getlength(num)
    area = _fit_spaced(store.area, area_f, 3, width - num_w - 82)
    narrow = width < 700
    name_max = round(t["name"][0] * 0.85) if narrow else t["name"][0]
    name, nf = _deck_fit(ctx, "name", store.name, lambda s: s.name, f["heavy"], width, name_max, t["name"][1],
                         t["name"][2])
    line, lf = _deck_fit(ctx, "line", store.line, lambda s: s.line, f["sans"], width, *t["line"])
    pill_w = label.getlength("추천") + 28
    star_room = STAR_W + 36 if any(s.rating for s in ctx.deck.stores) else 0
    menu, mf = _deck_fit(ctx, "menu", store.menu, lambda s: s.menu, f["sans_r"], width - pill_w - 18 - star_room,
                         t["menu"][0], t["menu"][1], 1)
    meta_h = round(t["num"] * 1.05)

    def meta(draw, x, y):
        x0, cy = _gx(x, width, num_w + (82 + _spaced_width(area, area_f, 3) if area else 0), align), y + meta_h / 2
        draw.text((x0, cy), num, font=num_f, fill=c["accent"], anchor="lm")
        if area:
            bar_x = x0 + num_w + 24
            draw.line((bar_x, cy, bar_x + 40, cy), fill=c["accent"], width=3)
            _spaced(draw, bar_x + 58, cy, area, area_f, WHITE, 3)

    def tail(draw, x, y):
        cy = y + 20
        menu_w = pill_w + 18 + mf.getlength(menu[0]) if menu else 0
        gap = 36 if menu and store.rating else 0
        x0 = _gx(x, width, menu_w + gap + (STAR_W if store.rating else 0), align)
        if menu:
            draw.rounded_rectangle((x0, cy - 21, x0 + pill_w, cy + 21), radius=21, fill=c["accent"])
            draw.text((x0 + pill_w / 2, cy), "추천", font=label, fill=INK, anchor="mm")
            draw.text((x0 + pill_w + 18, cy), menu[0], font=mf, fill=WHITE, anchor="lm")
        if store.rating:
            _stars(draw, x0 + menu_w + gap, cy, store.rating, t["star"], c["accent"], (220, 220, 220))

    rows = [(0, meta_h, meta),
            (t["gap_name"], _height(name, nf, t["lead_name"]),
             lambda d, x, y: _text(d, _ax(x, width, align), y, name, nf, WHITE, align, gap=t["lead_name"],
                                   track=t["track_name"]))]
    if line:
        rows.append((t["gap_line"], _height(line, lf, t["lead_line"]),
                     lambda d, x, y: _text(d, _ax(x, width, align), y, line, lf, WHITE, align, gap=t["lead_line"])))
    if menu or store.rating:
        rows.append((t["gap_tail"], 40, tail))
    return _stack(rows)


def _fb_count(draw, ctx: _Ctx, text: str) -> None:
    """오른쪽 아래 작은 안내('N곳 →', 블로그 안내). 표지와 마무리가 같은 자리·크기를 쓴다."""
    m = ctx.tk("m")
    _spaced(draw, W - m, H - 64, _fit_spaced(text, _font(ctx.fonts["sans"], ctx.tk("small")), 3, W - 2 * m),
            _font(ctx.fonts["sans"], ctx.tk("small")), ctx.colors["accent"], 3, align="right")


def _fullbleed_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    kind = ctx.cover_kind
    paths = ctx.cover_photos[:3]
    rgba = Image.new("RGBA", (W, H), c["dark"] + (255,))
    if kind == "rows" and len(paths) >= 2:
        band = H / len(paths)
        for i, path in enumerate(paths):
            rgba.paste(ctx.photos.fit(path, (W, band + 1)), (0, round(i * band)))
    elif kind == "single":
        # 바로 다음 카드(첫 가게)와 같은 사진이 이어지지 않게 고른다
        choices = [p for p in paths if p != ctx.deck.stores[0].photo] or paths
        rgba.paste(ctx.photos.fit(ctx.rng.choice(choices), (W, H)), (0, 0))
    else:
        slice_w = W / len(paths)
        for i, path in enumerate(paths):
            rgba.paste(ctx.photos.fit(path, (slice_w + 1, H)), (round(i * slice_w), 0))
    align = "center" if kind == "rows" else "left"
    title, tf = _fit(deck.title, f["heavy"], W - 2 * m, t["title"][0], t["title"][1], 3)
    sub, sf = _fit(deck.subtitle, f["sans"], W - 2 * m, t["sub"][0], t["sub"][1], 2)
    text_h = 64 + _height(title, tf, t["lead_title"]) + (28 + _height(sub, sf, 0.3) if sub else 0)
    top = {"rows": (H - text_h) / 2, "single": 170}.get(kind, H - 120 - text_h)
    _fb_shade(rgba, {"rows": "center", "single": "top"}.get(kind, "bottom"), (m, top, W - m, top + text_h))
    if kind != "slices":  # 오른쪽 아래 'N곳 →'도 읽히게
        rgba.alpha_composite(_fade(rgba.size, [(H - 260, 0), (H - 60, 170)]))
        _darken_for_text(rgba, (0, H - 92, W, H), WHITE)
    canvas = _fb_header(rgba, ctx, 1)
    draw = ImageDraw.Draw(canvas)
    bar_x = _gx(m, W - 2 * m, 80, align)
    draw.rectangle((bar_x, top, bar_x + 80, top + 10), fill=c["accent"])
    x = _ax(m, W - 2 * m, align)
    y = top + 64 + _text(draw, x, top + 64, title, tf, WHITE, align, gap=t["lead_title"], track=t["track_title"])
    if sub:
        _text(draw, x, y + 28, sub, sf, c["muted"], align, gap=0.3)
    ctx.boxes.append((1, (m, top + 64, W - m, top + text_h)))
    _fb_count(draw, ctx, f"{len(deck.stores)}곳 →")
    return canvas


def _fullbleed_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    m = ctx.tk("m")
    layout = _layout(ctx, number, "bottom")
    width = 640 if layout == "left" else W - 2 * m
    align = "center" if layout == "center" else "left"
    _, draw_text = _fb_text(ctx, store, number, width, align)
    h = _deck_height(ctx, "fb_text", lambda s, n: _fb_text(ctx, s, n, width, align)[0])
    # 글자 묶음은 덱 공통 높이 자리에 둔다: 아래 배치는 아랫선, 위 배치는 윗선, 가운데는 가운데를 모든 장이 같이 쓴다
    top = {"top": 168, "center": (H - h) / 2 + 30}.get(layout, H - 96 - h)
    box = (m, top, m + width, top + h)
    rgba = ctx.photos.fit(store.photo, (W, H)).convert("RGBA")
    _fb_shade(rgba, layout, box)
    canvas = _fb_header(rgba, ctx, page)
    draw_text(ImageDraw.Draw(canvas), m, top)
    ctx.boxes.append((page, box))
    return canvas


def _fullbleed_outro(ctx: _Ctx, page: int) -> Image.Image:
    """마무리: 흐린 사진 위 정리 제목(표지 제목) + 가게 목록 + 블로그 안내."""
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    base = ctx.photos.fit(ctx.cover_photos[0], (W // 4, H // 4)).filter(ImageFilter.GaussianBlur(6))
    rgba = base.resize((W, H), Image.Resampling.BICUBIC).convert("RGBA")
    rgba.alpha_composite(Image.new("RGBA", (W, H), c["dark"] + (205,)))
    canvas = _fb_header(rgba, ctx, page)
    draw = ImageDraw.Draw(canvas)
    align = "center" if ctx.outro_kind == "center" else "left"
    head, hf = _fit(deck.title, f["heavy"], W - 2 * m, t["head"][0], t["head"][1], 2)
    start, row = _outro_layout(64 + _height(head, hf, t["lead_title"]), 80, len(deck.stores), 120, 170, H - 130)
    bar_x = _gx(m, W - 2 * m, 80, align)
    draw.rectangle((bar_x, start, bar_x + 80, start + 10), fill=c["accent"])
    y = start + 64 + _text(draw, _ax(m, W - 2 * m, align), start + 64, head, hf, WHITE, align, gap=t["lead_title"],
                           track=t["track_title"])
    top = y + 80
    num_f = _font(f["heavy"], round(min(44, row * 0.4)))
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        num = f"{i + 1:02d}"
        name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["sans"], W - 2 * m - 100,
                             round(min(t["list"], row * 0.38)), 22, 1)
        x0 = m if align == "left" else W / 2 - (100 + nf.getlength(name[0])) / 2
        draw.text((x0, cy), num, font=num_f, fill=c["accent"], anchor="lm")
        draw.text((x0 + 100, cy), name[0], font=nf, fill=WHITE, anchor="lm")
    _fb_count(draw, ctx, _cta_text(deck) + "  →")
    return canvas


# ---------- 흰 테두리(frame) ----------
# 흰 바탕에 여백을 두른 사진, 작은 고딕, 회색 가는 선. 가장 조용한 스타일(갤러리 도록 느낌).
# 여백을 넉넉히(88~120) 두고 글자는 작게, 포인트 색은 짧은 선 하나만 쓴다.
# 변형(묶음 단위): 여백(88/104/120)과 정렬(가운데/왼쪽), 내용 장 사진 비율(세로/정사각/가로/두 장), 표지 배치.

FR_TOP, FR_BOTTOM = 104, H - 120  # 쪽 번호 아래 / 아래 머리말 위 (모든 장 공통)


def _fr_m(ctx: _Ctx) -> int:
    return ctx.variant.get("margin", ctx.tk("m"))


def _fr_align(ctx: _Ctx) -> str:
    return ctx.variant.get("align", "center")


def _fr_page(draw, ctx: _Ctx, page: int) -> None:
    m, align = _fr_m(ctx), _fr_align(ctx)
    _spaced(draw, _ax(m, W - 2 * m, align), ctx.tk("head_y"), _page(page, ctx.total),
            _font(ctx.fonts["sans_r"], ctx.tk("small")), ctx.colors["muted"], 4, align=align)


def _fr_foot(draw, ctx: _Ctx, page: int, text: str | None = None) -> None:
    """아래 머리말 · 계정 이름(있을 때). 표지는 회차도 앞에 붙는다. 마무리는 블로그 안내를 쓴다."""
    m, align = _fr_m(ctx), _fr_align(ctx)
    font = _font(ctx.fonts["sans_r"], ctx.tk("small"))
    if text is None:
        text = " · ".join(part for part in (_kicker(ctx, page), _clean(ctx.deck.handle)) if part)
    _spaced(draw, _ax(m, W - 2 * m, align), H - 58, _fit_spaced(text, font, 6, W - 2 * m), font, ctx.colors["muted"],
            6, align=align)


def _fr_rule(draw, ctx: _Ctx, x: float, y: float, align: str, half: int = 24, width: int = 2) -> None:
    x0 = x - half if align == "center" else x
    draw.line((x0, y, x0 + 2 * half, y), fill=ctx.colors["accent"], width=width)


def _fr_text(ctx: _Ctx, store: CardStore, number: int, width: float, align: str):
    c, f, t = ctx.colors, ctx.fonts, ctx.tokens
    meta = _font(f["sans_r"], t["small"])
    label = _fit_spaced(f"No. {number:02d}" + (f"   {_clean(store.area)}" if store.area else ""), meta, 4, width)
    name, nf = _deck_fit(ctx, "name", store.name, lambda s: s.name, f["sans"], width, *t["name"])
    line, lf = _deck_fit(ctx, "line", store.line, lambda s: s.line, f["sans_r"], width, *t["line"])
    menu_text = lambda s: ("추천 · " + s.menu) if s.menu else ""
    menu, mf = _deck_fit(ctx, "menu", menu_text(store), menu_text, f["sans_r"], width, t["menu"][0], t["menu"][1], 1)
    ax = _ax(0, width, align)  # x에 더할 정렬 기준
    rows = [(0, t["small"], lambda d, x, y: _spaced(d, x + ax, y + t["small"] / 2, label, meta, c["muted"], 4,
                                                     align=align)),
            (t["gap_name"], _height(name, nf, t["lead_name"]),
             lambda d, x, y: _text(d, x + ax, y, name, nf, c["ink"], align, gap=t["lead_name"], track=t["track_name"])),
            (28, 2, lambda d, x, y: _fr_rule(d, ctx, x + ax, y, align))]
    if line:
        rows.append((t["gap_line"], _height(line, lf, t["lead_line"]),
                     lambda d, x, y: _text(d, x + ax, y, line, lf, c["ink"], align, gap=t["lead_line"])))
    if menu:
        rows.append((t["gap_tail"], mf.size, lambda d, x, y: _text(d, x + ax, y, menu, mf, c["muted"], align)))
    if store.rating:
        r = t["star"]
        rows.append((t["gap_tail"] + 4, 2 * r + 2, lambda d, x, y: _stars(d, x + ax, y + r + 1, store.rating, r,
                                                                           c["accent"], c["rule"], align=align)))
    return _stack(rows)


def _frame_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _fr_page(draw, ctx, 1)
    m, align, kind = _fr_m(ctx), _fr_align(ctx), ctx.cover_kind
    width = W - 2 * m
    title, tf = _fit(deck.title, f["sans"], width, t["title"][0], t["title"][1], 2)
    sub, sf = _fit(deck.subtitle, f["sans_r"], width, t["sub"][0], t["sub"][1], 2)
    text_h = 40 + _height(title, tf, t["lead_title"]) + (26 + _height(sub, sf, 0.4) if sub else 0)
    top, bottom = FR_TOP, H - 130

    def titles(y):
        _fr_rule(draw, ctx, _ax(m, width, align), y, align, 30, 3)
        y += 40 + _text(draw, _ax(m, width, align), y + 40, title, tf, c["ink"], align, gap=t["lead_title"],
                        track=t["track_title"])
        if sub:
            _text(draw, _ax(m, width, align), y + 26, sub, sf, c["muted"], align, gap=0.4)

    def photos(box):
        for path, cell in zip(ctx.cover_photos, _grid(box, len(ctx.cover_photos), 12)):
            _paste(canvas, ctx.photos.fit(path, (cell[2] - cell[0], cell[3] - cell[1])), cell[:2])

    if kind == "title_top":
        titles(150)
        photos((m, 150 + text_h + 60, W - m, bottom))
    elif kind == "single":
        side = min(width, bottom - top - text_h - 60)
        gy = top + (bottom - top - side - 60 - text_h) / 2
        px = _gx(m, width, side, align)
        _paste(canvas, ctx.photos.fit(ctx.cover_photos[0], (side, side)), (px, gy))
        titles(gy + side + 60)
    else:
        photo_bottom = bottom - text_h - 60
        photos((m, top, W - m, photo_bottom))
        titles(photo_bottom + 60)
    _fr_foot(draw, ctx, 1)
    return canvas


def _frame_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c = ctx.colors
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _fr_page(draw, ctx, page)
    m, align = _fr_m(ctx), _fr_align(ctx)
    width = W - 2 * m
    layout = _layout(ctx, number, "tall")
    _, draw_text = _fr_text(ctx, store, number, width, align)
    h = _deck_height(ctx, "fr_text", lambda s, n: _fr_text(ctx, s, n, width, align)[0])
    gap = ctx.tk("gap_photo")
    avail = FR_BOTTOM - FR_TOP - h - gap
    pw, ph = {
        "square": (min(width * 0.86, avail),) * 2,
        "wide": (width, min(avail, width * 0.68)),
        "pair": (width, min(avail, (width - 14) / 2 * 1.3)),
    }.get(layout, (width, avail))
    gy = FR_TOP + (avail - ph) / 2 if layout != "tall" else FR_TOP
    px = _gx(m, width, pw, align)
    if layout == "pair":
        first, second = _grid((px, gy, px + pw, gy + ph), 2, 14)
        _paste(canvas, ctx.photos.fit(store.photo, (first[2] - first[0], first[3] - first[1])), first[:2])
        _paste(canvas, _second(ctx, store, (second[2] - second[0], second[3] - second[1])), second[:2])
    else:
        _paste(canvas, ctx.photos.fit(store.photo, (pw, ph)), (px, gy))
    draw_text(draw, m, gy + ph + gap)
    _fr_foot(draw, ctx, page)
    return canvas


def _frame_outro(ctx: _Ctx, page: int) -> Image.Image:
    """마무리: 정리 제목(표지 제목) + 가게 목록, 아래 줄에 블로그 안내."""
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _fr_page(draw, ctx, page)
    m = _fr_m(ctx)
    align = "left" if ctx.outro_kind == "left" else "center"
    width = W - 2 * m
    head, hf = _fit(deck.title, f["sans"], width, t["head"][0], t["head"][1], 2)
    rows = len(deck.stores)
    row = min(96, 760 / rows)
    head_h = _height(head, hf, t["lead_title"])
    top = (H - head_h - 70 - row * rows) / 2
    y = top + _text(draw, _ax(m, width, align), top, head, hf, c["ink"], align, gap=t["lead_title"],
                    track=t["track_title"])
    y += 35
    _fr_rule(draw, ctx, _ax(m, width, align), y, align, 30, 3)
    y += 35
    area_f = _font(f["sans_r"], round(min(t["small"], row * 0.26)))
    size = round(min(t["list"], row * 0.4))
    label = lambda s: f"{deck.stores.index(s) + 1:02d}  {_clean(s.name)}"
    area_w = max((area_f.getlength(_clean(s.area)) + 24 for s in deck.stores if s.area), default=0)
    for i, store in enumerate(deck.stores):
        cy = y + row * i + row / 2
        if align == "center":
            lines, nf = _deck_fit(ctx, "list", label(store), label, f["sans_r"], width, size, 22, 1)
            _text(draw, W / 2, cy - nf.size / 2, lines, nf, c["ink"], align="center")
            continue
        lines, nf = _deck_fit(ctx, "list", label(store), label, f["sans_r"], width - area_w, size, 22, 1)
        _text(draw, m, cy - nf.size / 2, lines, nf, c["ink"])
        if store.area:
            draw.text((W - m, cy), _clean(store.area), font=area_f, fill=c["muted"], anchor="rm")
        draw.line((m, y + row * (i + 1), W - m, y + row * (i + 1)), fill=c["rule"], width=1)
    _fr_foot(draw, ctx, page, _cta_text(deck) + "  →")
    return canvas


# ---------- 컬러 블록(block) ----------
# 사진에서 뽑은 진한 색 바탕, 모양 있는 사진 창, 큰 번호와 둥근 글꼴. 포스터 같은 스타일.
# 큰 번호는 모든 배치에서 같은 크기(TOKENS num)로, 사진 창 아래 글자 시작선도 모든 장이 같다.
# 변형(묶음 단위): 내용 장 사진 창(아치/원/둥근 사각/한쪽 아치 + 큰 번호)과 좌우, 표지 배치, 마무리 목록 모양.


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


def _round_mask(size, radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    return mask


def _bl_header(draw, ctx: _Ctx, page: int) -> None:
    c, f, m, y = ctx.colors, ctx.fonts, ctx.tk("m"), ctx.tk("head_y")
    small = _font(f["sans"], ctx.tk("small"))
    used = _corner(draw, ctx, page, y, small, c["ink"], right=W - m)
    kicker = _fit_spaced(_kicker(ctx, page), small, 3, W - 2 * m - used - 80)
    if kicker:
        kw = _spaced_width(kicker, small, 3) + 40
        draw.rounded_rectangle((m, y - 23, m + kw, y + 23), radius=23, fill=c["accent"])
        _spaced(draw, m + 20, y, kicker, small, c["on_accent"], 3)


def _bl_number(draw, ctx: _Ctx, xy, text: str, anchor: str) -> None:
    """바탕색 테두리를 두른 큰 번호(사진 창에 걸쳐도 또렷하게). 크기는 모든 배치가 같다."""
    font = _font(ctx.fonts["heavy"], ctx.tk("num"))
    draw.text(xy, text, font=font, fill=ctx.colors["bg"], anchor=anchor, stroke_width=10,
              stroke_fill=ctx.colors["bg"])
    draw.text(xy, text, font=font, fill=ctx.colors["accent"], anchor=anchor)
    ctx.used_sizes.setdefault("num", set()).add(font.size)


def _bl_text(ctx: _Ctx, store: CardStore, width: float, align: str):
    """가게 글자 묶음: 동네 / 이름(둥근 글꼴) / 한 줄 소개 / 추천 알약·별점. 크기는 덱 공통."""
    c, f, t = ctx.colors, ctx.fonts, ctx.tokens
    area_f, label = _font(f["sans"], t["small"] + 2), _font(f["sans"], t["small"])
    area = _fit_spaced(store.area, area_f, 4, width)
    name, nf = _deck_fit(ctx, "name", store.name, lambda s: s.name, f["block"], width, *t["name"])
    line, lf = _deck_fit(ctx, "line", store.line, lambda s: s.line, f["sans"], width, *t["line"])
    star_room = STAR_W + 30 if any(s.rating for s in ctx.deck.stores) else 0
    menu, mf = _deck_fit(ctx, "menu", store.menu, lambda s: s.menu, f["sans"], width - 120 - star_room,
                         t["menu"][0], t["menu"][1], 1)
    ax = _ax(0, width, align)

    def tail(draw, x, y):
        cy = y + 26
        pill = label.getlength("추천") + mf.getlength(menu[0]) + 70 if menu else 0
        gap = 30 if menu and store.rating else 0
        x0 = _gx(x, width, pill + gap + (STAR_W if store.rating else 0), align)
        if menu:
            draw.rounded_rectangle((x0, cy - 26, x0 + pill, cy + 26), radius=26, fill=c["accent"])
            draw.text((x0 + 26, cy), "추천", font=label, fill=c["on_accent"], anchor="lm")
            draw.text((x0 + 44 + label.getlength("추천"), cy), menu[0], font=mf, fill=c["on_accent"], anchor="lm")
        if store.rating:
            _stars(draw, x0 + pill + gap, cy, store.rating, t["star"], c["accent"], c["muted"])

    # 동네가 없는 가게도 같은 자리를 비워 두어 이름 시작선이 장마다 같게 한다
    rows = [(0, 30, lambda d, x, y: _spaced(d, x + ax, y + 15, area, area_f, c["muted"], 4, align=align) if area
             else None)]
    rows.append((t["gap_name"], _height(name, nf, t["lead_name"]),
                 lambda d, x, y: _text(d, x + ax, y, name, nf, c["ink"], align, gap=t["lead_name"],
                                       track=t["track_name"])))
    if line:
        rows.append((t["gap_line"], _height(line, lf, t["lead_line"]),
                     lambda d, x, y: _text(d, x + ax, y, line, lf, c["ink"], align, gap=t["lead_line"])))
    if menu or store.rating:
        rows.append((t["gap_tail"], 52, tail))
    return _stack(rows)


def _bl_circle(canvas: Image.Image, ctx: _Ctx, path, cx: float, cy: float, d: float) -> None:
    """바탕색 고리를 두른 동그란 사진(겹쳐도 경계가 보이게)."""
    d = round(d)
    canvas.paste(ctx.colors["bg"], (round(cx - d / 2 - 8), round(cy - d / 2 - 8)), _circle_mask(d + 16))
    canvas.paste(ctx.photos.fit(path, (d, d)), (round(cx - d / 2), round(cy - d / 2)), _circle_mask(d))


def _block_cover(ctx: _Ctx) -> Image.Image:
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _bl_header(draw, ctx, 1)
    paths = ctx.cover_photos[:3]
    kind = ctx.cover_kind
    title, tf = _fit(deck.title, f["block"], W - 2 * m, t["title"][0], t["title"][1], 2)
    sub, sf = _fit(deck.subtitle, f["sans"], W - 2 * m, t["sub"][0], t["sub"][1], 2)
    text_h = _height(title, tf, t["lead_title"]) + (30 + _height(sub, sf, 0.3) if sub else 0)

    def titles(top):
        y = top + _text(draw, W / 2, top, title, tf, c["ink"], align="center", gap=t["lead_title"],
                        track=t["track_title"])
        if sub:
            _text(draw, W / 2, y + 30, sub, sf, c["muted"], align="center", gap=0.3)

    if kind == "title_top":  # 제목 위, 동그란 사진을 아래에 가로로 조금씩 겹쳐 지그재그로
        titles(160)
        y0, y1 = 160 + text_h + 60, H - 70
        n = len(paths)
        lift = min(90, (y1 - y0) * 0.14) if n > 1 else 0
        step = 0.78  # 이웃 원과 겹치는 비율(지름 대비 간격)
        d = min((W - 2 * m + 40) / (1 + step * (n - 1)), y1 - y0 - 2 * lift)
        x0 = (W - d * (1 + step * (n - 1))) / 2
        for i, path in enumerate(paths):
            _bl_circle(canvas, ctx, path, x0 + d / 2 + i * d * step, (y0 + y1) / 2 + (lift if i % 2 else -lift), d)
        return canvas
    top = max(890, H - 100 - text_h)
    if kind == "arch":  # 큰 아치 창 하나 + (사진이 더 있으면) 아래 귀퉁이에 동그란 사진
        arch_w = 700
        arch = ctx.photos.fit(paths[0], (arch_w, top - 60 - 140))
        _paste(canvas, arch, ((W - arch_w) / 2, 140), _arch_mask(arch.size))
        if len(paths) > 1:
            _bl_circle(canvas, ctx, paths[1], (W + arch_w) / 2 - 20, top - 60 - 120, 250)
    else:
        if len(paths) == 1:
            spots = [(W / 2, 470, 640)]
        elif len(paths) == 2:
            spots = [(W / 2 - 170, 420, 500), (W / 2 + 170, 560, 460)]
        else:
            spots = [(W / 2 - 200, 380, 430), (W / 2 + 210, 430, 400), (W / 2 - 10, 650, 380)]
        for path, (cx, cy, d) in zip(paths, spots):
            _bl_circle(canvas, ctx, path, cx, cy, d)
    titles(top)
    return canvas


def _block_item(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    c, t = ctx.colors, ctx.tokens
    m = t["m"]
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _bl_header(draw, ctx, page)
    layout = _layout(ctx, number, "arch")
    win_left = not ctx.variant.get("flip", False)  # 좌우는 묶음 전체가 같다
    align = {"arch": "center", "circle": "center", "round": "left"}.get(layout) or ("left" if win_left else "right")
    width = W - 2 * m
    _, draw_text = _bl_text(ctx, store, width, align)
    h = _deck_height(ctx, "bl_text", lambda s, n: _bl_text(ctx, s, width, align)[0])
    top = 150
    win_bottom = H - 80 - h - t["gap_photo"]
    avail = win_bottom - top
    num = f"{number:02d}"
    if layout == "circle":  # 큰 원 창, 번호는 오른쪽 위에 걸침
        d = round(min(760, avail))
        cx, cy = W / 2, top + avail / 2
        _paste(canvas, ctx.photos.fit(store.photo, (d, d)), (cx - d / 2, cy - d / 2), _circle_mask(d))
        _bl_number(draw, ctx, (cx + d * 0.36, cy - d * 0.34), num, "mm")
    elif layout == "round":  # 가로 꽉 찬 둥근 사각 창, 번호는 오른쪽 아래에 걸침
        photo = ctx.photos.fit(store.photo, (width, avail))
        _paste(canvas, photo, (m, top), _round_mask(photo.size, 64))
        _bl_number(draw, ctx, (W - m - 24, win_bottom + 24), num, "rs")
    elif layout == "side":  # 한쪽 아치 창, 반대쪽 빈 칸에 큰 번호
        ww = 560
        arch = ctx.photos.fit(store.photo, (ww, avail))
        _paste(canvas, arch, (m if win_left else W - m - ww, top), _arch_mask(arch.size))
        col = (m + ww + W - m) / 2 if win_left else (m + W - m - ww) / 2
        _bl_number(draw, ctx, (col, top + avail / 2), num, "mm")
    else:  # 가운데 아치 창, 번호는 왼쪽 아래에 걸침
        arch_w = 780
        arch = ctx.photos.fit(store.photo, (arch_w, avail))
        _paste(canvas, arch, ((W - arch_w) / 2, top), _arch_mask(arch.size))
        _bl_number(draw, ctx, ((W - arch_w) / 2 - 30, win_bottom + 10), num, "ls")
    draw_text(draw, m, win_bottom + t["gap_photo"])
    return canvas


def _block_outro(ctx: _Ctx, page: int) -> Image.Image:
    """마무리: 정리 제목(표지 제목) + 가게 목록 + 아래 블로그 안내 알약."""
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    canvas = Image.new("RGB", (W, H), c["bg"])
    draw = ImageDraw.Draw(canvas)
    _bl_header(draw, ctx, page)
    head, hf = _fit(deck.title, f["block"], W - 2 * m, t["head"][0], t["head"][1], 2)
    start, row = _outro_layout(_height(head, hf, t["lead_title"]), 80, len(deck.stores), 112, 170, H - 170)
    y = start + _text(draw, W / 2, start, head, hf, c["ink"], align="center", gap=t["lead_title"],
                      track=t["track_title"])
    top = y + 80
    pill_h = row * 0.72
    num_f = _font(f["heavy"], round(pill_h * 0.5))
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        num = f"{i + 1:02d}"
        if ctx.outro_kind == "plain":  # 테두리 없이 번호 + 이름을 가운데로, 줄 사이 작은 점
            name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["block"], W - 2 * m - 120,
                                 round(min(t["list"] + 4, pill_h * 0.5)), 22, 1)
            num_w = num_f.getlength(num) + 28
            x0 = W / 2 - (num_w + nf.getlength(name[0])) / 2
            draw.text((x0, cy), num, font=num_f, fill=c["accent"], anchor="lm")
            draw.text((x0 + num_w, cy), name[0], font=nf, fill=c["ink"], anchor="lm")
            if i:
                draw.ellipse((W / 2 - 4, cy - row / 2 - 4, W / 2 + 4, cy - row / 2 + 4), fill=c["accent"])
            continue
        name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["sans"], W - 2 * m - 160,
                             round(min(t["list"], pill_h * 0.42)), 20, 1)
        draw.rounded_rectangle((m, cy - pill_h / 2, W - m, cy + pill_h / 2), radius=pill_h / 2,
                               outline=c["accent"], width=3)
        draw.text((m + 40, cy), num, font=num_f, fill=c["accent"], anchor="lm")
        _text(draw, m + 130, cy - nf.size / 2, name, nf, c["ink"])
    cta_f = _font(f["sans"], t["small"] + 4)
    text = _fit_spaced(_cta_text(deck) + "  →", cta_f, 2, W - 2 * m - 60)
    w = _spaced_width(text, cta_f, 2) + 60
    draw.rounded_rectangle((W / 2 - w / 2, H - 132, W / 2 + w / 2, H - 76), radius=28, fill=c["accent"])
    _spaced(draw, W / 2, H - 104, text, cta_f, c["on_accent"], 2, align="center")
    return canvas


# ---------- 매거진 사진(magazine) ----------
# 사진이 카드 전체를 덮고 흰 글씨. 다시 만들 때마다 표지·내용·마무리 배치가 seed로 바뀌지만 한 묶음 안의 내용 장은 모두
# 같은 배치를 반복한다(번호 크기, 글자 자리, 메뉴 사진 모양·위치가 장마다 튀지 않게). 통일감은 글꼴, 흰 글씨, 포인트 색 하나,
# 구석의 계정 이름(있을 때), 쪽 번호, 표지의 회차(있을 때), 그리고 TOKENS["magazine"]의 크기 단계로 잡는다.

MAG_ACCENT = (245, 186, 40)  # 머스터드
MAG_EXTRA_MAX = 3
MAG_CTA = CTA
MAG_LAYOUTS = ("full", "collage", "circles", "split", "number")
MAG_COVERS = ("bottom", "top", "collage", "issue")  # 큰 제목 아래 / 위, 가게 사진 3장 콜라주, 큰 회차 번호
MAG_OUTROS = ("list", "grid")  # 흐린 배경 + 가게 목록 / 가게 사진 바둑판
MAG_TEXT_BOTTOM = 96  # 내용 장 글자 묶음 아랫선(화면 아래에서)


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
    """묶음 전체의 내용 장 배치 하나를 고른다(모든 장이 같은 배치). 모든 가게에 메뉴 사진이 있을 때만
    콜라주·동그란 메뉴 사진이 후보가 되고, 세로 사진이 많으면 위아래 나누기를 덜 고른다."""
    tall = sum(1 for s in stores if (lambda im: im is None or im.height >= im.width)(photos.source(s.photo)))
    tall = tall * 2 >= len(stores)
    weights = {"full": 3.0, "number": 2.0, "split": 1.5 if tall else 3.0}
    if all(_mg_extras(photos, store) for store in stores):
        weights.update(collage=4.0, circles=3.0, split=weights["split"] + 1)
    return _one_layout(rng, len(stores), weights)


def _mg_pick_variant(ctx: _Ctx) -> None:
    """내용 장 배치의 세부(정렬, 메뉴 사진 모양과 자리, 나누는 선, 큰 번호 쪽)를 묶음 단위로 한 번 고른다."""
    rng = ctx.rng
    ctx.variant = {
        "align": rng.choice(("left", "left", "center")),
        "frame": rng.choice(("polaroid", "round")),
        "flip": rng.random() < 0.5,
        "circles": rng.choice(("row", "column")),
        "side": rng.choice((-1, 1)),  # 동그란 메뉴 사진 세로 쌓기: -1 왼쪽, 1 오른쪽
        "seam": round(rng.uniform(0.46, 0.52), 3),  # 위아래 나누기 선 위치(높이 비율)
        "number_right": rng.random() < 0.5,
        # 메뉴 사진 자리의 작은 흔들림·기울기: 슬롯마다 한 번 정해 모든 장이 같은 모양을 쓴다
        "jitter": [(round(rng.uniform(-20, 20)), round(rng.uniform(-14, 14)),
                    round(rng.choice((-1, 1)) * rng.uniform(3, 7), 1)) for _ in range(MAG_EXTRA_MAX)],
        "zoom": (round(rng.uniform(0.25, 0.75), 2), round(rng.uniform(0.25, 0.75), 2)),
    }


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
    m, y = ctx.tk("m"), ctx.tk("head_y")
    canvas.alpha_composite(_vertical_fade(canvas.size, 0, 240, 130, 0))
    _darken_for_text(canvas, (0, y - 30, W, y + 30), WHITE)
    draw = ImageDraw.Draw(canvas)
    small = _font(ctx.fonts["sans"], ctx.tk("small"))
    handle = _clean(ctx.deck.handle)
    if handle:
        draw.ellipse((m, y - 6, m + 12, y + 6), fill=ctx.colors["accent"])
        _spaced(draw, m + 26, y, handle, small, WHITE, 2)
    _spaced(draw, W - m, y, _page(page, ctx.total), small, WHITE, 3, align="right")
    return canvas.convert("RGB")


def _mg_pill(draw, ctx: _Ctx, cx: float, cy: float, text: str, size: int = 26) -> None:
    """포인트 색 알약 띠 이름표(모든 메뉴 사진 이름표가 같은 크기)."""
    lines, font = _fit(text, ctx.fonts["sans"], 320, size, 20, 1)
    if not lines:
        return
    w, h = font.getlength(lines[0]) + 44, font.size + 24
    cx = min(max(cx, 24 + w / 2), W - 24 - w / 2)
    draw.rounded_rectangle((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), radius=h / 2, fill=ctx.colors["accent"])
    draw.text((cx, cy), lines[0], font=font, fill=ctx.colors["on_accent"], anchor="mm")


def _mg_text(ctx: _Ctx, store: CardStore, number: int, width: float, *, show_number: bool = True,
             show_name: bool = True):
    """가게 글자 묶음(번호·동네 / 이름 / 한 줄 소개 / 추천·별점)의 높이와 그리는 함수. 크기는 덱 공통."""
    c, f, t = ctx.colors, ctx.fonts, ctx.tokens
    rows = []  # (앞 간격, 높이, 그리기(draw, x, y, align))
    area = _clean(store.area)
    any_area = any(_clean(s.area) for s in ctx.deck.stores)
    if show_number or any_area:  # 동네가 없는 가게도 같은 줄을 비워 두어 이름 시작선을 맞춘다
        num_f, area_f = _font(f["heavy"], t["num"]), _font(f["sans"], t["small"] + 2)
        num = f"{number:02d}" if show_number else ""

        def meta(draw, x, y, align):
            num_w = num_f.getlength(num) if num else 0
            area_w = _spaced_width(area, area_f, 3) if area else 0
            total = num_w + (82 if num and area else 0) + area_w
            x = x - total / 2 if align == "center" else x
            cy = y + t["num"] / 2
            if num:
                draw.text((x, cy), num, font=num_f, fill=c["accent"], anchor="lm")
                x += num_w
            if num and area:
                draw.line((x + 22, cy, x + 62, cy), fill=c["accent"], width=3)
                x += 82
            if area:
                _spaced(draw, x, cy, area, area_f, WHITE, 3)

        rows.append((0, t["num"], meta))
    if show_name:
        name, nf = _deck_fit(ctx, "name", store.name, lambda s: s.name, f["heavy"], width, *t["name"])
        rows.append((t["gap_name"], _height(name, nf, t["lead_name"]),
                     lambda draw, x, y, align: _text(draw, x, y, name, nf, WHITE, align, gap=t["lead_name"],
                                                     track=t["track_name"])))
    line, lf = _deck_fit(ctx, "line", store.line, lambda s: s.line, f["sans"], width, *t["line"])
    if line:
        rows.append((t["gap_line"], _height(line, lf, t["lead_line"]),
                     lambda draw, x, y, align: _text(draw, x, y, line, lf, WHITE, align, gap=t["lead_line"])))
    star_room = 200 if any(s.rating for s in ctx.deck.stores) else 0
    menu, mf = _deck_fit(ctx, "menu", store.menu, lambda s: s.menu, f["sans_r"], width - 130 - star_room,
                         t["menu"][0], t["menu"][1], 1)
    if menu or store.rating:
        label = _font(f["sans"], t["small"] - 2)

        def tail(draw, x, y, align):
            pill_w = label.getlength("추천") + 28
            parts = (pill_w + 18 + mf.getlength(menu[0]) if menu else 0)
            parts += (30 if menu and store.rating else 0) + (STAR_W if store.rating else 0)
            x = x - parts / 2 if align == "center" else x
            cy = y + 22
            if menu:
                draw.rounded_rectangle((x, cy - 21, x + pill_w, cy + 21), radius=21, fill=c["accent"])
                draw.text((x + pill_w / 2, cy), "추천", font=label, fill=c["on_accent"], anchor="mm")
                draw.text((x + pill_w + 18, cy), menu[0], font=mf, fill=WHITE, anchor="lm")
                x += pill_w + 18 + mf.getlength(menu[0]) + 30
            if store.rating:
                _stars(draw, x, cy, store.rating, t["star"], c["accent"], (225, 225, 225))

        rows.append((t["gap_tail"], 44, tail))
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
    """아래쪽에 가게 글자를 깔고 글자 윗선을 돌려준다. 윗선은 묶음에서 가장 긴 글자 묶음에 맞춰 모든 장이 같다."""
    m = ctx.tk("m")
    _, draw_text = _mg_text(ctx, store, number, W - 2 * m, **options)
    key = "mg_text_" + "_".join(f"{k}={v}" for k, v in sorted(options.items()))
    height = _deck_height(ctx, key, lambda s, n: _mg_text(ctx, s, n, W - 2 * m, **options)[0])
    top = H - MAG_TEXT_BOTTOM - height
    if height:
        _mg_shade_bottom(canvas, top - 30)
        draw_text(ImageDraw.Draw(canvas), W / 2 if align == "center" else m, top, align)
        ctx.boxes.append((page, (m, top, W - m, top + height)))
    return top


def _mg_full(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """1. 사진 꽉 채움 + 큰 흰 제목(정렬은 묶음 단위)."""
    canvas = _mg_photo(ctx, store.photo)
    _mg_bottom_text(canvas, ctx, store, number, page, ctx.variant.get("align", "left"))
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
    """2. 메인 사진 위에 메뉴 사진 1~3장을 살짝 기울여 겹쳐 붙이고 이름표. 모양·자리·기울기는 묶음 단위."""
    v = ctx.variant
    canvas = _mg_photo(ctx, store.photo)
    top = _mg_bottom_text(canvas, ctx, store, number, page)
    extras = _mg_extras(ctx.photos, store)
    labels = _mg_labels(store, len(extras))
    y0, y1 = 170, top - 80
    spots = {1: [(0.62, 0.5)], 2: [(0.33, 0.35), (0.67, 0.66)], 3: [(0.29, 0.28), (0.72, 0.42), (0.45, 0.76)]}
    count = len(extras)
    # 사진 크기는 메뉴 사진 수가 아니라 묶음에서 가장 많은 수에 맞춰 장마다 같게 한다
    most = max(len(_mg_extras(ctx.photos, s)) for s in ctx.deck.stores)
    size = min({1: 520, 2: 430, 3: 350}[most], (y1 - y0) * (0.72 if most == 1 else 0.5))
    pills = []
    for (path, label, (sx, sy)), (dx, dy, angle) in zip(zip(extras, labels, spots[count]), v["jitter"]):
        sx = 1 - sx if v["flip"] else sx
        cx = sx * W + dx
        cy = y0 + sy * (y1 - y0) + dy
        photo = ctx.photos.fit(path, (size, size * 1.12))
        layer, pill_dy = _mg_frame_layer(photo, v["frame"])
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
    방식·쪽·지름은 묶음 단위. 메인 사진 속 메뉴 위치를 알 수 없으므로 사진의 한 지점을 가리키는 선은 긋지 않는다."""
    v, m = ctx.variant, ctx.tk("m")
    canvas = _mg_photo(ctx, store.photo)
    top = _mg_bottom_text(canvas, ctx, store, number, page)
    extras = _mg_extras(ctx.photos, store)
    labels = _mg_labels(store, len(extras))
    count = len(extras)
    most = max(len(_mg_extras(ctx.photos, s)) for s in ctx.deck.stores)
    y0, y1 = 170, top - 50
    spots = []  # (가운데 x, 가운데 y, 지름)
    if v["circles"] == "row" and most >= 2:
        d = min(250, (W - 2 * m - (most - 1) * 40) / most, (y1 - y0) - 80)
        step = (W - 2 * m - d) / max(1, most - 1)
        cy = y1 - 60 - d / 2
        for i in range(count):
            spots.append((m + d / 2 + step * i, cy + (v["jitter"][i][1] if most > 2 else 0), d))
    else:
        slot = (y1 - y0) / most
        d = min({1: 330, 2: 260, 3: 210}[most], slot - 76)
        side = v["side"]
        zig = 40 + abs(v["jitter"][0][0]) * 2.5
        for i in range(count):
            cx = (m + 10 + d / 2) if side < 0 else (W - m - 10 - d / 2)
            cx += -side * zig * (i % 2)
            spots.append((cx, y0 + slot * (i + 0.5) - 20, d))
    for (cx, cy, d), path in zip(spots, extras):
        thumb = _shadow(_circle_layer(ctx.photos.fit(path, (d, d)), 8), offset=(4, 10), blur=12, opacity=130)
        canvas.alpha_composite(thumb, (round(cx - thumb.width / 2), round(cy - thumb.height / 2)))
    draw = ImageDraw.Draw(canvas)
    for (cx, cy, d), label in zip(spots, labels):
        if label:
            _mg_pill(draw, ctx, cx, cy + d / 2 + 26, label)
    return canvas


def _mg_zoom(ctx: _Ctx, path, size) -> Image.Image:
    """메뉴 사진이 없을 때 아래 칸: 같은 사진의 한 부분을 크게 잘라 쓴다(자르는 자리는 묶음 단위)."""
    image = ctx.photos.source(path)
    if image is None:
        return Image.new("RGB", (round(size[0]), round(size[1])), ctx.photos.fill)
    w, h = image.size
    zw, zh = w * 0.6, h * 0.6
    fx, fy = ctx.variant.get("zoom", (0.5, 0.5))
    x, y = fx * (w - zw), fy * (h - zh)
    crop = image.crop((round(x), round(y), round(x + zw), round(y + zh)))
    return ImageOps.fit(crop, (round(size[0]), round(size[1])), method=Image.Resampling.LANCZOS)


def _mg_split(ctx: _Ctx, store: CardStore, number: int, page: int) -> Image.Image:
    """4. 위아래 두 장 + 이음새 위 가게 이름 띠. 이음새 위치와 띠 높이는 묶음 단위."""
    c, f, t = ctx.colors, ctx.fonts, ctx.tokens
    m = t["m"]
    seam = round(H * ctx.variant.get("seam", 0.49))
    canvas = Image.new("RGBA", (W, H), c["dark"] + (255,))
    extras = _mg_extras(ctx.photos, store)
    other = ctx.photos.fit(extras[0], (W, H - seam)) if extras else _mg_zoom(ctx, store.photo, (W, H - seam))
    canvas.paste(ctx.photos.fit(store.photo, (W, seam)), (0, 0))
    canvas.paste(other, (0, seam))
    _mg_bottom_text(canvas, ctx, store, number, page, show_number=False, show_name=False)
    num_f = _font(f["heavy"], round(t["num"] * 1.2))
    band_max = round(t["name"][0] * 0.75)
    name, nf = _deck_fit(ctx, "band_name", store.name, lambda s: s.name, f["heavy"], W - 2 * m - 130, band_max,
                         t["name"][1] - 6, 2)
    band_h = _deck_height(ctx, "band", lambda s, n: max(140, _height(
        _deck_fit(ctx, "band_name", s.name, lambda q: q.name, f["heavy"], W - 2 * m - 130, band_max,
                  t["name"][1] - 6, 2)[0], nf, t["lead_name"]) + 70))
    band = (0, seam - band_h / 2, W, seam + band_h / 2)
    shade = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle(band, fill=(12, 12, 12, 225))
    canvas.alpha_composite(shade)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, band[1], 14, band[3]), fill=c["accent"])
    draw.text((m, seam), f"{number:02d}", font=num_f, fill=c["accent"], anchor="lm")
    name_top = seam - _height(name, nf, t["lead_name"]) / 2
    _text(draw, m + 130, name_top, name, nf, WHITE, gap=t["lead_name"], track=t["track_name"])
    ctx.boxes.append((page, (m, band[1] + 20, W - m, band[3] - 20)))
    return canvas


def _mg_big_number(canvas: Image.Image, ctx: _Ctx, text: str, right: bool, page: int) -> None:
    """사진 위에 큰 흰 번호를 깐다(크기는 TOKENS num_big, 모든 장 같음). 번호 자리의 밝기를 재서, 밝을수록 번호를
    진하게 하고 둘레에 어두운 외곽선과 번진 그림자를 둘러 흰 사진 위에서도 번호 모양이 보이게 한다."""
    m = ctx.tk("m")
    big = _font(ctx.fonts["heavy"], ctx.tk("num_big"))
    ctx.used_sizes.setdefault("num_big", set()).add(big.size)
    mask = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(mask).text((W - m + 30 if right else m - 30, 130), text, font=big, fill=255,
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
    """5. 큰 번호를 사진 위에 깔고 가게 이름. 번호 쪽(왼쪽/오른쪽)은 묶음 단위."""
    canvas = _mg_photo(ctx, store.photo)
    _mg_big_number(canvas, ctx, f"{number:02d}", ctx.variant.get("number_right", False), page)
    _mg_bottom_text(canvas, ctx, store, number, page, show_number=False)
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
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    title, tf = _fit(deck.title, f["heavy"], W - 2 * m, t["title"][0], t["title"][1], 3)
    sub, sf = _fit(deck.subtitle, f["sans"], W - 2 * m, t["sub"][0], t["sub"][1], 2)
    issue = _issue_label(deck.issue) if show_issue else ""
    kicker = _clean(deck.kicker)
    head_h = t["num"] if (issue or kicker) else 0
    title_h = _height(title, tf, t["lead_title"])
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
        x, cy = m, y + head_h / 2
        if issue:
            issue_f = _font(f["heavy"], t["num"] - 4)
            draw.text((x, cy), issue, font=issue_f, fill=c["accent"], anchor="lm")
            x += issue_f.getlength(issue) + 24
            if kicker:
                draw.line((x, cy, x + 40, cy), fill=c["accent"], width=3)
                x += 58
        if kicker:
            _spaced(draw, x, cy, kicker, _font(f["sans"], t["small"] + 4), WHITE, 5)
        y += head_h + 26
    y += _text(draw, m, y, title, tf, WHITE, gap=t["lead_title"], track=t["track_title"])
    if sub:
        _text(draw, m, y + 28, sub, sf, (235, 235, 235), gap=0.3)
    ctx.boxes.append((1, (m, top, W - m, top + block)))
    count = f"{len(deck.stores)}곳 →"
    count_f = _font(f["sans"], t["small"] + 2)
    if at_top:  # 아래 "N곳 →"도 읽히게 아래쪽을 부드럽게 깐다(사각형 자국이 남지 않게 전체 폭)
        canvas.alpha_composite(_vertical_fade(canvas.size, H - 260, H - 60, 0, 170))
        _darken_for_text(canvas, (0, H - 92, W, H), WHITE)
    _spaced(ImageDraw.Draw(canvas), W - m, H - 64, count, count_f, c["accent"], 3, align="right")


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
    c, f, m = ctx.colors, ctx.fonts, ctx.tk("m")
    canvas = _mg_cover_photo(ctx)
    number = f"{int(_clean(ctx.deck.issue)):02d}"
    big = _font(f["heavy"], round(ctx.tk("num_big") * 0.77))
    label_f = _font(f["sans"], ctx.tk("small") + 8)
    top = 170
    bbox = ImageDraw.Draw(canvas).textbbox((m - 12, top + 40), number, font=big, anchor="la")
    _mg_shade_top(canvas, top - 10, bbox[3] + 10, c["accent"], 3.0)
    draw = ImageDraw.Draw(canvas)
    _spaced(draw, m, top, "ISSUE No.", label_f, WHITE, 6)
    draw.text((m - 12, top + 40), number, font=big, fill=c["accent"], anchor="la")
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


def _mg_outro_base(ctx: _Ctx) -> tuple[Image.Image, list, object]:
    """마무리 공통: 흐린 어두운 사진 배경과 정리 제목(표지 제목)."""
    t = ctx.tokens
    base = ctx.photos.fit(ctx.cover_photos[-1], (W // 4, H // 4)).filter(ImageFilter.GaussianBlur(5))
    canvas = base.resize((W, H), Image.Resampling.BICUBIC).convert("RGBA")
    canvas.alpha_composite(Image.new("RGBA", (W, H), (10, 10, 10, 190)))
    head, hf = _fit(ctx.deck.title, ctx.fonts["heavy"], W - 2 * t["m"], t["head"][0], t["head"][1], 2)
    return canvas, head, hf


def _mg_cta(draw, ctx: _Ctx) -> None:
    """아래 블로그 안내(마무리 문구, 비면 기본 문구). 모든 마무리 배치가 같은 자리·크기."""
    m = ctx.tk("m")
    cta_f = _font(ctx.fonts["sans"], ctx.tk("small") + 4)
    text = _fit_spaced(_cta_text(ctx.deck) + "  →", cta_f, 0, W - 2 * m - 60)
    w = cta_f.getlength(text) + 60
    draw.rounded_rectangle((m, H - 150, m + w, H - 90), radius=30, outline=ctx.colors["accent"], width=3)
    draw.text((m + 30, H - 120), text, font=cta_f, fill=WHITE, anchor="lm")


def _mg_head(draw, ctx: _Ctx, head, hf, y: float) -> float:
    """마무리 머리: 작은 '한눈에 보기' + 정리 제목 + 포인트 막대. 막대 아래 y를 돌려준다."""
    t, m = ctx.tokens, ctx.tk("m")
    _spaced(draw, m, y + 14, "한눈에 보기", _font(ctx.fonts["sans"], t["small"]), ctx.colors["accent"], 5)
    y += 48
    y += _text(draw, m, y, head, hf, WHITE, gap=t["lead_title"], track=t["track_title"])
    draw.rectangle((m, y + 32, m + 70, y + 40), fill=ctx.colors["accent"])
    return y + 40


def _mg_outro_list(ctx: _Ctx, page: int) -> Image.Image:
    """마무리 1: 흐린 사진 배경 + 정리 제목 + 가게 목록 + 블로그 안내."""
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    canvas, head, hf = _mg_outro_base(ctx)
    start, row = _outro_layout(48 + _height(head, hf, t["lead_title"]), 90, len(deck.stores), 120, 170, H - 190)
    draw = ImageDraw.Draw(canvas)
    y = _mg_head(draw, ctx, head, hf, start)
    top = y + 50
    num_f = _font(f["heavy"], round(min(44, row * 0.4)))
    area_f = _font(f["sans_r"], round(min(t["small"], row * 0.24)))
    area_w = max((area_f.getlength(_clean(s.area)) + 24 for s in deck.stores if s.area), default=0)
    for i, store in enumerate(deck.stores):
        cy = top + row * i + row / 2
        draw.text((m, cy), f"{i + 1:02d}", font=num_f, fill=c["accent"], anchor="lm")
        name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["sans"], W - 2 * m - 100 - area_w,
                             round(min(t["list"], row * 0.38)), 22, 1)
        _text(draw, m + 100, cy - nf.size / 2, name, nf, WHITE)
        if store.area:
            draw.text((W - m, cy), _clean(store.area), font=area_f, fill=c["muted"], anchor="rm")
        draw.line((m, top + row * (i + 1), W - m, top + row * (i + 1)), fill=(110, 110, 110), width=1)
    ctx.boxes.append((page, (m, start, W - m, top + row * len(deck.stores))))
    _mg_cta(draw, ctx)
    return canvas


def _mg_outro_grid(ctx: _Ctx, page: int) -> Image.Image:
    """마무리 2: 정리 제목 아래에 가게 사진 바둑판(번호 + 가게 이름) + 블로그 안내."""
    c, f, deck, t = ctx.colors, ctx.fonts, ctx.deck, ctx.tokens
    m = t["m"]
    canvas, head, hf = _mg_outro_base(ctx)
    draw = ImageDraw.Draw(canvas)
    y = _mg_head(draw, ctx, head, hf, 160)
    n = len(deck.stores)
    cols = n if n <= 3 else 2
    rows = -(-n // cols)
    gap = 18
    gy0, gy1 = y + 44, H - 190
    tw = (W - 2 * m - (cols - 1) * gap) / cols
    th = min(tw * 1.45, (gy1 - gy0 - (rows - 1) * gap) / rows)
    gy0 += max(0, (gy1 - gy0 - rows * th - (rows - 1) * gap) / 2)
    num_f = _font(f["heavy"], round(min(48, th * 0.24)))
    for i, store in enumerate(deck.stores):
        x0 = m + (i % cols) * (tw + gap)
        y0 = gy0 + (i // cols) * (th + gap)
        tile = ctx.photos.fit(store.photo, (tw, th)).convert("RGBA")
        name, nf = _deck_fit(ctx, "list", store.name, lambda s: s.name, f["sans"], tw - 36,
                             round(min(36, th * 0.17)), 20, 1)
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
    _mg_cta(ImageDraw.Draw(canvas), ctx)
    return canvas


def _magazine_outro(ctx: _Ctx, page: int) -> Image.Image:
    """마무리: 가게 목록(list) 또는 가게 사진 바둑판(grid). 둘 다 정리 제목 + 블로그 안내."""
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
    ctx = _Ctx(collection, fonts, colors, photos, rng, total, cover_photos=usable[:4], tokens=dict(TOKENS[style]))
    if style == "magazine":
        ctx.plan = _mg_plan(collection.stores, photos, rng)
        _mg_pick_variant(ctx)
        ctx.cover_kind = _mg_pick_cover(ctx)
        ctx.outro_kind = _mg_pick_outro(ctx)
    else:
        _pick_variants(ctx, style)
    logger.info("%s layouts: cover=%s items=%s outro=%s variant=%s", style, ctx.cover_kind, ",".join(ctx.plan),
                ctx.outro_kind, ctx.variant, extra={"stage": "cards"})
    cover, item, outro = RENDERERS[style]
    cards = [("cover", _jpeg(cover(ctx)))]
    for number, store in enumerate(collection.stores, start=1):
        cards.append(("item", _jpeg(item(ctx, store, number, number + 1))))
    if collection.show_outro:
        cards.append(("outro", _jpeg(outro(ctx, total))))
    return cards, style, ctx
