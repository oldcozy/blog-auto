"""카드 스타일: 사진 꽉 채움(fullbleed)."""

from PIL import Image, ImageDraw, ImageFilter

from app.cards.common import (
    CardStore,
    H,
    INK,
    STAR_W,
    W,
    WHITE,
    _Ctx,
    _ax,
    _corner,
    _cta_text,
    _darken_for_text,
    _deck_fit,
    _deck_height,
    _fade,
    _fit,
    _fit_spaced,
    _gx,
    _height,
    _kicker,
    _layout,
    _outro_layout,
    _spaced,
    _spaced_width,
    _stack,
    _stars,
    _text,
    _vertical_fade,
)
from app.drawing import load_font as _font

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
