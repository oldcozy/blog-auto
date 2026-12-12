"""끝 카드 공통 함수(app/clips/end_card.py): 정보형 그리기는 꺼내기 전과 픽셀이 같다."""

import pytest
from PIL import Image, ImageChops, ImageDraw

from app.clips import effects, richtext, style_info, style_shorts
from app.clips import scenes as limits
from app.clips.render import Look, RenderError

PHOTO_Y, PHOTO_SIZE, CAPTION_BOTTOM = style_info.PHOTO_Y, style_info.PHOTO_SIZE, style_info.CAPTION_BOTTOM
WIDTH, HEIGHT, SAFE_LEFT, TEXT_WIDTH, SAFE_BOTTOM = (style_info.WIDTH, style_info.HEIGHT, style_info.SAFE_LEFT,
                                                      style_info.TEXT_WIDTH, style_info.SAFE_BOTTOM)
BG, ACCENT, MUTED, INK, WHITE = style_info.BG, style_info.ACCENT, style_info.MUTED, style_info.INK, style_info.WHITE


def legacy_card(style, text, info, *, top=None, bottom=None, shade=None) -> Image.Image:
    """공통 함수로 꺼내기 전 InfoStyle.card_png 그대로(기준 그림). top·bottom·shade를 주면 그 칸에(해설형 끝 카드 기준)."""
    region_top = PHOTO_Y if top is None else top
    region_bottom = CAPTION_BOTTOM + 10 if bottom is None else bottom
    shade = (0, PHOTO_Y, WIDTH, PHOTO_Y + PHOTO_SIZE) if shade is None else shade
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    layer.paste((*BG, 185), shade)
    plain = limits.strip_marks(text)
    name = style.look.store_name or plain.split(" · ")[0]
    area = style.look.area or (plain.split(" · ", 1)[1] if " · " in plain else "")
    left, width = SAFE_LEFT, TEXT_WIDTH
    name_lines, name_face = richtext.fit(name, style.display, width, 92, 56, 2, style.strong)
    rows = []
    for label, value in info[:3]:
        value_lines, value_face = richtext.fit(" ".join(value.split()), style.strong, width - 170, 38, 30, 2)
        rows.append((label, value_lines, value_face))
    label_face = richtext.Face(style.strong, 34)
    area_face = richtext.Face(style.strong, 46)
    tag_face = richtext.Face(style.strong, 42)
    heights = [richtext.block_height(name_lines, name_face, 0.08)]
    if area:
        heights.append(18 + 46)
    heights.append(40 + 3)
    heights += [28 + richtext.block_height(lines, face, 0.25) for _, lines, face in rows]
    heights.append(60 + 42 + 40)
    top = max(region_top + 40, region_top + (region_bottom - region_top - sum(heights)) / 2)
    _, y = richtext.draw_block(draw, name_lines, name_face, left, top, fill=WHITE, accent=ACCENT, gap=0.08, align="left")
    if area:
        richtext.draw_line(draw, left, y + 18, area, area_face, fill=ACCENT, accent=ACCENT, align="left")
        y += 18 + 46
    y += 40
    draw.rectangle((left, y, left + width, y + 2), fill=(255, 255, 255, 120))
    y += 3
    for label, lines, face in rows:
        y += 28
        richtext.draw_line(draw, left, y + 2, label, label_face, fill=MUTED, accent=MUTED, align="left")
        _, y = richtext.draw_block(draw, lines, face, left + 170, y, fill=WHITE, accent=WHITE, gap=0.25, align="left")
    y += 60
    tag_w = tag_face.width(limits.OUTRO_TAGLINE)
    draw.rounded_rectangle((left, y - 18, left + tag_w + 64, y + 42 + 22), radius=36, fill=ACCENT)
    richtext.draw_line(draw, left + 32, y, limits.OUTRO_TAGLINE, tag_face, fill=INK, accent=INK, align="left")
    if y + 64 > HEIGHT - SAFE_BOTTOM:
        raise RenderError("overflow")
    return layer


INFO = (("주소", "경북 구미시 송정동 12-3"), ("영업시간", "매일 10:00~21:00"), ("전화", "054-123-4567"))
LONG = (("주소", "아주 긴 주소 " * 30), ("영업시간", "a"), ("전화", "b"))


@pytest.mark.parametrize("info", [INFO, INFO[:1], (), LONG])
@pytest.mark.parametrize("store, area", [("앙호두", "구미 송정동"), ("아주아주 긴 가게 이름이 두 줄로 넘어가는 경우입니다 정말로", "")])
def test_info_card_pixels_unchanged_after_extracting_common_function(tmp_path, store, area, info):
    style = style_info.InfoStyle(Look(style="info", store_name=store, area=area, store_info=info))
    text = f"{store} · 구미"
    try:
        expected = legacy_card(style, text, info)
    except RenderError:
        with pytest.raises(RenderError):
            style.card_png(text, tmp_path / "x.png", info)
        return
    style.card_png(text, tmp_path / "x.png", info)
    assert ImageChops.difference(Image.open(tmp_path / "x.png").convert("RGBA"), expected).getbbox() is None


def test_shorts_top_title_pixels_unchanged_by_returning_bottom():
    """paint_top_title은 이제 끝 y를 돌려줄 뿐 그림은 같다(쇼츠 그리기 결과 그대로)."""
    from app.clips import captions

    cap = captions.look("clean", "shorts")
    layer = Image.new("RGBA", (WIDTH, 680), (0, 0, 0, 0))
    bottom = style_shorts.paint_top_title(layer, cap, "작은 줄", ["큰 줄 하나", "큰 줄 둘"])
    assert style_shorts.TOP_Y < bottom < 680
    shorts = style_shorts.ShortsStyle(Look(style="shorts", headline="작은 줄\n큰 줄 하나\n큰 줄 둘",
                                          effects=effects.resolve({"caption": "clean"}, "shorts")))
    ref = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    shorts._top_title(ref)
    assert layer.tobytes() == ref.crop((0, 0, WIDTH, 680)).tobytes()


@pytest.mark.parametrize("info", [INFO, (), LONG])
@pytest.mark.parametrize("headline", ["", "작은 줄\n큰 줄 하나\n큰 줄 둘"])
def test_story_end_card_pixels_unchanged_by_per_style_theme(tmp_path, info, headline):
    """해설형 끝 카드는 형마다 모양(Theme)을 넣기 전과 픽셀이 같다(기준: 정보형 예전 그리기를 해설형 칸에)."""
    from app.clips.style_story import StoryStyle

    look = Look(style="story", store_name="앙호두", area="구미 송정동", store_info=info, headline=headline,
                effects=effects.resolve({"caption": "clean"}, "story"))
    style = StoryStyle(look)
    try:
        card = style.end_card_plan()
    except RenderError:
        with pytest.raises(RenderError):
            legacy_card(style_info.InfoStyle(look), "", info, top=style.title_bottom(), bottom=HEIGHT - SAFE_BOTTOM,
                        shade=(0, 0, WIDTH, HEIGHT))
        return
    # 정보가 길면 drop_rows가 줄을 빼므로 기준도 같은 줄 수로
    rows = len([item for item in card.items if item.kind == "label"])
    expected = legacy_card(style_info.InfoStyle(look), "", info[:rows], top=style.title_bottom(),
                           bottom=HEIGHT - SAFE_BOTTOM, shade=(0, 0, WIDTH, HEIGHT))
    style.outro_png(tmp_path / "o.png")
    assert ImageChops.difference(Image.open(tmp_path / "o.png").convert("RGBA"), expected).getbbox() is None
