"""카드 스타일: 매거진 사진(magazine)."""

import random
import re

from PIL import Image, ImageDraw, ImageFilter

from app.cards.common import (
    CardDeck,
    CardStore,
    H,
    INK,
    MAG_EXTRA_MAX,
    STAR_W,
    W,
    WHITE,
    _Ctx,
    _Photos,
    _circle_mask,
    _clean,
    _cta_text,
    _darken_for_text,
    _deck_fit,
    _deck_height,
    _fit,
    _fit_spaced,
    _height,
    _issue_label,
    _mg_extras,
    _mg_zoom,
    _one_layout,
    _outro_layout,
    _page,
    _percentile,
    _spaced,
    _spaced_width,
    _stars,
    _text,
    _vertical_fade,
)
from app.drawing import contrast
from app.drawing import load_font as _font
from app.drawing import rotate as _rotate
from app.drawing import shadow as _shadow

# ---------- 매거진 사진(magazine) ----------
# 사진이 카드 전체를 덮고 흰 글씨. 다시 만들 때마다 표지·내용·마무리 배치가 seed로 바뀌지만 한 묶음 안의 내용 장은 모두
# 같은 배치를 반복한다(번호 크기, 글자 자리, 메뉴 사진 모양·위치가 장마다 튀지 않게). 통일감은 글꼴, 흰 글씨, 포인트 색 하나,
# 구석의 계정 이름(있을 때), 쪽 번호, 표지의 회차(있을 때), 그리고 TOKENS["magazine"]의 크기 단계로 잡는다.

MAG_ACCENT = (245, 186, 40)  # 머스터드
MAG_LAYOUTS = ("full", "collage", "circles", "split", "number")
MAG_COVERS = ("bottom", "top", "collage", "issue")  # 큰 제목 아래 / 위, 가게 사진 3장 콜라주, 큰 회차 번호
MAG_OUTROS = ("list", "grid")  # 흐린 배경 + 가게 목록 / 가게 사진 바둑판
MAG_TEXT_BOTTOM = 96  # 내용 장 글자 묶음 아랫선(화면 아래에서)


def _mag_palette(deck: CardDeck) -> dict:
    accent = tuple(deck.accent[:3]) if deck.accent else MAG_ACCENT
    on_accent = INK if contrast(accent, INK) >= contrast(accent, WHITE) else WHITE
    return {"ink": WHITE, "muted": (225, 225, 225), "accent": accent, "on_accent": on_accent, "dark": (40, 38, 36)}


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
