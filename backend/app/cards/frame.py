"""카드 스타일: 흰 테두리(frame)."""

from PIL import Image, ImageDraw

from app.cards.common import (
    CardStore,
    H,
    W,
    _Ctx,
    _ax,
    _clean,
    _cta_text,
    _deck_fit,
    _deck_height,
    _fit,
    _fit_spaced,
    _grid,
    _gx,
    _height,
    _kicker,
    _layout,
    _page,
    _paste,
    _second,
    _spaced,
    _stack,
    _stars,
    _text,
)
from app.drawing import load_font as _font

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
