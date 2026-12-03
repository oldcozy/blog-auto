"""카드 스타일: 매거진 지면(editorial)."""

from PIL import Image, ImageDraw

from app.cards.common import (
    CardStore,
    H,
    STAR_W,
    W,
    _Ctx,
    _ax,
    _clean,
    _corner,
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
    _outro_layout,
    _page,
    _paste,
    _second,
    _spaced,
    _spaced_width,
    _stack,
    _stars,
    _text,
)
from app.drawing import load_font as _font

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
