"""카드 스타일: 컬러 블록(block)."""

from PIL import Image, ImageDraw

from app.cards.common import (
    CardStore,
    H,
    STAR_W,
    W,
    _Ctx,
    _arch_mask,
    _ax,
    _circle_mask,
    _corner,
    _cta_text,
    _deck_fit,
    _deck_height,
    _fit,
    _fit_spaced,
    _gx,
    _height,
    _kicker,
    _layout,
    _outro_layout,
    _paste,
    _round_mask,
    _spaced,
    _spaced_width,
    _stack,
    _stars,
    _text,
)
from app.drawing import load_font as _font

# ---------- 컬러 블록(block) ----------
# 사진에서 뽑은 진한 색 바탕, 모양 있는 사진 창, 큰 번호와 둥근 글꼴. 포스터 같은 스타일.
# 큰 번호는 모든 배치에서 같은 크기(TOKENS num)로, 사진 창 아래 글자 시작선도 모든 장이 같다.
# 변형(묶음 단위): 내용 장 사진 창(아치/원/둥근 사각/한쪽 아치 + 큰 번호)과 좌우, 표지 배치, 마무리 목록 모양.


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
