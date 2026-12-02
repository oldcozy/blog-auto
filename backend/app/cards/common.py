"""인스타 카드뉴스(1080×1350) 렌더러. 표지, 가게마다 1장, 마무리를 한 스타일·한 색 조합으로 그린다.

매거진 카드뉴스의 분위기(큰 제목 글씨, 넉넉한 여백, 큰 사진, 작은 머리말, 쪽 번호, 얇은 선)만 가져오고
특정 매체의 로고, 이름, 고유 디자인은 쓰지 않는다. 가게 이름, 동네, 별점은 사용자가 적은 값을 그대로 쓴다.
"""

import colorsys
import logging
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

from app.cover import CoverError, DECOR_FONT_DIR, _font, _star, _wrap, contrast, find_font
from app.schemas import MAX_COLLECTION_POSTS, MAX_MENU_PHOTOS

logger = logging.getLogger("cards")

W, H = 1080, 1350
MAX_STORES = MAX_COLLECTION_POSTS  # 가게 수 한도(8곳). 값은 schemas 한 곳에만 적는다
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
    if style == "block":
        cream = (250, 244, 232)
        bg = _readable(hue, 0.62, 0.5, cream, 7, True)
        return {"bg": bg, "ink": cream, "muted": _hsv(hue, 0.2, 0.88),
                "accent": _readable(hue, 0.38, 1.0, bg, 6, False), "on_accent": bg}
    raise CardError("알 수 없는 카드 스타일입니다.")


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
    elif style == "block":
        ctx.variant = {"flip": rng.random() < 0.5}
        weights = {"arch": 3, "circle": 2.5, "round": 2, "side": 2}
    else:
        raise CardError("알 수 없는 카드 스타일입니다.")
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


# ---------- 공용: 여러 스타일이 함께 쓰는 사진 도우미 ----------

MAG_EXTRA_MAX = MAX_MENU_PHOTOS  # 가게당 메뉴 사진 수 한도(3장). 값은 schemas 한 곳에만 적는다


def _mg_extras(photos: _Photos, store: CardStore) -> list:
    """열 수 있는 메뉴 사진 앞 3장."""
    return [p for p in store.extra_photos if photos.source(p) is not None][:MAG_EXTRA_MAX]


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


def _issue_label(issue: str) -> str:
    issue = _clean(issue)
    if not issue:
        return ""
    return f"No.{int(issue):02d}" if issue.isdigit() else issue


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
