"""끝 카드를 기본형·쇼츠 자막형에도(2026-12-13): 구성은 공통 함수, 모양은 그 형 것."""

import pytest
from PIL import Image

from app.clips import captions, effects, end_card, style_shorts
from app.clips import scenes as limits
from app.clips import render
from app.clips.render import HEIGHT, SAFE_BOTTOM, SAFE_LEFT, SAFE_TOP, WIDTH, Look, RenderError

INFO = (("주소", "경북 구미시 송정동 12-3"), ("영업시간", "매일 10:00~21:00"), ("전화", "054-123-4567"))
KINDS = ["name", "area", "rule", "label", "value", "label", "value", "label", "value", "tag"]


def _basic(**look):
    return Look(style="basic", store_name="앙호두", area="구미 송정동", **look)


def _shorts(caption="clean", headline="", **look):
    return style_shorts.ShortsStyle(Look(style="shorts", headline=headline, store_name="앙호두", area="구미 송정동",
                                         effects=effects.resolve({"caption": caption}, "shorts"), **look))


def _opaque_box(path):
    card = Image.open(path)
    return card.getchannel("A").point(lambda a: 255 if a > 200 else 0).getbbox()


# ---------- 기본형 ----------

def test_basic_outro_uses_common_card_with_white_tag_box(tmp_path):
    out = tmp_path / "c.png"
    render.draw_end_card(_basic(store_info=INFO), "앙호두 · 구미", out)
    card = Image.open(out)
    assert card.size == (WIDTH, HEIGHT)
    assert card.getpixel((5, 5)) == (*end_card.BG, end_card.SHADE_ALPHA)  # 모든 형 공통 어둡게 깔기(알파 185)
    box = _opaque_box(out)
    assert box and SAFE_TOP <= box[1] and box[3] <= HEIGHT - SAFE_BOTTOM + 70  # 안전 영역 안
    theme = render.basic_end_theme()
    assert theme.tag.box == (255, 255, 255, 235) and theme.tag.fill == render.INK  # 노란 상자 대신 흰 상자
    assert theme.name.font == "display" and theme.name.size == render.OUTRO_SIZE  # 예전 hook 글꼴·크기


def test_basic_card_parts_and_single_tagline():
    card = end_card.drop_rows(_basic(store_info=INFO), "앙호두 · 구미", INFO, shade=(0, 0, WIDTH, HEIGHT),
                              region_top=SAFE_TOP, region_bottom=HEIGHT - SAFE_BOTTOM, theme=render.basic_end_theme())
    assert [item.kind for item in card.items] == KINDS
    assert [item.text for item in card.items if item.kind == "tag"] == [limits.OUTRO_TAGLINE]  # 작은 꼬리 줄과 겹치지 않는다
    assert all(item.align == "center" for item in card.items if item.ink)


def test_basic_card_without_info_and_falls_back_to_scene_text(tmp_path):
    look = Look(style="basic")  # 가게 이름·지역을 따로 못 받았을 때는 장면 글 '가게 · 지역'
    card = end_card.drop_rows(look, "앙호두 · 구미", (), shade=(0, 0, WIDTH, HEIGHT), region_top=SAFE_TOP,
                              region_bottom=HEIGHT - SAFE_BOTTOM, theme=render.basic_end_theme())
    assert [(item.kind, item.text) for item in card.items] == [("name", "앙호두"), ("area", "구미"), ("rule", ""),
                                                               ("tag", limits.OUTRO_TAGLINE)]


def test_basic_segment_draws_card_only_for_last_scene(tmp_path):
    style = render.BasicStyle(_basic(store_info=INFO))
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (900, 1600), "teal").save(photo)
    for index in range(3):
        scene = render.SceneInput(photo=photo, text="앙호두 · 구미" if index == 2 else "첫 장면", seconds=3.0)
        style.segment("ffmpeg", render.SceneJob(index=index, count=3, scene=scene, photo=photo, start=0, total=9,
                                               workdir=tmp_path))
    middle, last = Image.open(tmp_path / "caption-1.png"), Image.open(tmp_path / "caption-2.png")
    assert last.getpixel((5, 5)) == (*end_card.BG, end_card.SHADE_ALPHA) and middle.getpixel((5, 5))[3] == 0  # 어둡게 까는 것은 끝 장면만


def test_basic_overflow_drops_rows_then_raises():
    long = tuple((name, "아주 긴 값 " * 40) for name in ("주소", "영업시간", "전화"))
    card = end_card.drop_rows(_basic(store_info=long), "", long, shade=(0, 0, 1, 1), region_top=SAFE_TOP,
                              region_bottom=HEIGHT - SAFE_BOTTOM, theme=render.basic_end_theme())
    assert card.items[-1].kind == "tag"
    with pytest.raises(RenderError, match="가게 정보가 너무 길어"):
        end_card.plan(_basic(), "", (), shade=(0, 0, 1, 1), region_top=1400, region_bottom=1520,
                      theme=render.basic_end_theme())


# ---------- 쇼츠 ----------

@pytest.mark.parametrize("caption", captions.KEYS)
def test_shorts_outro_card_inside_safe_area_for_every_caption_look(tmp_path, caption):
    style = _shorts(caption, "작은 줄\n큰 줄 하나", store_info=INFO)
    out = tmp_path / "o.png"
    style.caption_png("앙호두 · 구미", "outro", out)
    assert Image.open(out).size == (WIDTH, HEIGHT)
    box = _opaque_box(out)
    assert box and box[3] <= HEIGHT - SAFE_BOTTOM + 90


def test_shorts_card_starts_below_the_fixed_title_and_keeps_it_on_top(tmp_path):
    style = _shorts("clean", "작은 줄\n큰 줄 하나\n큰 줄 둘", store_info=INFO)
    scratch = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    bottom = style.title_bottom(scratch)
    assert bottom > SAFE_TOP + 100
    card = style.end_card_plan("", bottom)
    assert card.items[0].y >= bottom and [item.kind for item in card.items] == KINDS
    out = tmp_path / "o.png"
    style.caption_png("", "outro", out)
    image = Image.open(out)
    title_only = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    style._top_title(title_only)
    top_box = title_only.getchannel("A").getbbox()
    # 제목 글자는 어둡게 까는 것에 눌리지 않고 그대로 보인다(제목이 있는 줄의 불투명도 같다)
    y = (top_box[1] + top_box[3]) // 2
    assert max(image.getpixel((x, y))[3] for x in range(top_box[0], top_box[2])) == max(
        title_only.getpixel((x, y))[3] for x in range(top_box[0], top_box[2]))
    assert style_shorts.ShortsStyle(Look(style="shorts", store_name="앙호두")).title_bottom(scratch) == SAFE_TOP


def test_shorts_card_uses_shorts_fonts_and_tagline_ink():
    style = _shorts("clean", store_info=INFO)
    card = style.end_card_plan("", SAFE_TOP)
    cap = style.cap
    inks = {item.kind: item.ink for item in card.items if item.ink}
    assert inks["name"] == cap.name and inks["tag"] == style_shorts.tagline_ink(cap)
    assert [item.text for item in card.items if item.kind == "tag"] == [limits.OUTRO_TAGLINE]
    assert card.theme.shade_alpha == style_shorts.OUTRO_DIM[3] and card.theme.align == "center"
    texts = " ".join(item.text for item in card.items)
    assert "http" not in texts and "blog.naver" not in texts


def test_shorts_card_without_info_is_name_area_rule_tag():
    card = _shorts().end_card_plan("", SAFE_TOP)
    assert [item.kind for item in card.items] == ["name", "area", "rule", "tag"]


def test_shorts_card_overflow_drops_rows_then_raises():
    long = tuple((name, "아주 긴 값 " * 40) for name in ("주소", "영업시간", "전화"))
    assert _shorts(store_info=long).end_card_plan("", SAFE_TOP).items[-1].kind == "tag"
    with pytest.raises(RenderError, match="가게 정보가 너무 길어"):
        _shorts().end_card_plan("", 1450)


def test_info_and_story_default_theme_values_are_the_old_constants():
    theme = end_card.INFO_THEME
    assert (theme.align, theme.shade_color, theme.shade_alpha) == ("left", end_card.BG, end_card.SHADE_ALPHA)
    assert (theme.label_color, theme.value_color, theme.rule_color) == (end_card.MUTED, end_card.WHITE, end_card.RULE)
    assert theme.name is theme.area is theme.tag is None


# ---------- 2026-12-13 [메인] 보정: 공통 어둡게 깔기 · 쇼츠 꼬리 문구 상자 ----------

def test_shade_is_one_common_value_for_all_styles():
    assert end_card.SHADE_ALPHA == 185
    assert render.basic_end_theme().shade_alpha == end_card.SHADE_ALPHA
    assert style_shorts.end_theme(captions.look("", "shorts")).shade_alpha == end_card.SHADE_ALPHA
    assert style_shorts.OUTRO_DIM[3] == end_card.SHADE_ALPHA


@pytest.mark.parametrize("key", ["clean", "bold"])
def test_shorts_tagline_is_boxed_and_big(key):
    ink = style_shorts.tagline_ink(captions.look(key, "shorts"))
    assert ink.box and ink.box[3] >= 200 and ink.least >= 42 and ink.size >= 42
    card = _shorts(key, store_info=INFO).end_card_plan("", SAFE_TOP)
    tag = [item for item in card.items if item.kind == "tag"][0]
    assert tag.ink.box and tag.face.size >= 42
