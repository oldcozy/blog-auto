"""카드뉴스 렌더러: 스타일마다 표지·가게·마무리, 가게 수, 긴 문구, seed 재현, 스타일 회피, 글꼴 대체."""

import io
import random

import pytest
from PIL import Image

from app import cards, cover, drawing
from app.cards import STYLES, CardDeck, CardStore, render_cards


@pytest.fixture
def photos(tmp_path):
    paths = []
    for i, color in enumerate(("tomato", "white", "navy", "gold", "black", "lightgray", "teal", "pink")):
        path = tmp_path / f"{i}.jpg"
        Image.new("RGB", (900 if i % 2 else 600, 600 if i % 2 else 900), color).save(path)
        paths.append(path)
    return paths


def _deck(photos, count=3, **overrides) -> CardDeck:
    stores = [
        CardStore(photos[i % len(photos)], f"가게 {i + 1}", "구미시 송정동", rating=i % 6, line="앙버터는 따로 주문해요",
                  menu="고구마 · 앙버터" if i % 2 == 0 else "", post_id=i + 1)
        for i in range(count)
    ]
    values = dict(title="구미 디저트 맛집 3곳", stores=stores, kicker="구미 송정동", subtitle="주말에 들르기 좋은 곳",
                  outro_line="자세한 후기는 블로그에서")
    values.update(overrides)
    return CardDeck(**values)


def _check(result, count, outro=True):
    images, style = result
    kinds = [kind for kind, _ in images]
    assert kinds == ["cover"] + ["item"] * count + (["outro"] if outro else [])
    for _, data in images:
        image = Image.open(io.BytesIO(data))
        assert image.format == "JPEG" and image.size == (1080, 1350)
    return style


@pytest.mark.parametrize("style", list(STYLES))
def test_each_style_cover_items_outro(photos, style):
    assert _check(render_cards(_deck(photos), style=style, seed=1), 3) == style


@pytest.mark.parametrize("style", list(STYLES))
@pytest.mark.parametrize("count", [1, 8])
def test_store_counts(photos, style, count):
    _check(render_cards(_deck(photos, count), style=style, seed=2), count)


@pytest.mark.parametrize("count", [0, 9])
def test_store_count_limits(photos, count):
    with pytest.raises(cards.CardError, match="1~8곳"):
        render_cards(_deck(photos, count) if count else _deck(photos, 1, stores=[]))


@pytest.mark.slow
@pytest.mark.parametrize("style", list(STYLES))
def test_long_texts_and_no_outro(photos, style):
    long_name = "아주아주긴가게이름" * 10
    deck = _deck(photos, 2, title="제목이 아주 길어서 여러 줄로 넘어가는 경우 " * 4, subtitle="부제 " * 30,
                 kicker="머리말 " * 10, show_outro=False)
    deck.stores[0].name = long_name
    deck.stores[0].line = "한 줄 소개가 아주 길게 이어지는 경우를 시험합니다 " * 5
    deck.stores[0].menu = "메뉴 · " * 20
    deck.stores[1].name = "띄어 쓴 아주 긴 가게 이름 본점 (가상의 이름 시험)"
    deck.stores[1].line = "이모지 🍡 와 **굵게** 표시"
    _check(render_cards(deck, style=style, seed=3), 2, outro=False)


def test_fit_keeps_words_and_ellipsis():
    font = cards._fonts("")["sans"]
    lines, used = cards._fit("금오천 디저트 하우스 본점 (가상의 긴 이름 시험)", font, 936, 92, 48, 2)
    assert len(lines) == 2 and " ".join(lines) == "금오천 디저트 하우스 본점 (가상의 긴 이름 시험)"
    lines, used = cards._fit("가" * 300, font, 400, 40, 30, 1)
    assert len(lines) == 1 and lines[0].endswith("…") and used.getlength(lines[0]) <= 400


@pytest.mark.slow
def test_seed_reproduces_and_random_avoids_previous(photos):
    first = render_cards(_deck(photos), seed=42)
    again = render_cards(_deck(photos), seed=42)
    assert first[1] == again[1] and [d for _, d in first[0]] == [d for _, d in again[0]]
    for seed in range(20):
        assert render_cards(_deck(photos, 1), previous_style="editorial", seed=seed)[1] != "editorial"


def test_unknown_style(photos):
    with pytest.raises(cards.CardError):
        render_cards(_deck(photos), style="nope")


def test_missing_photo_uses_color_block(photos, tmp_path):
    deck = _deck(photos, 2)
    deck.stores[0].photo = tmp_path / "없음.jpg"
    deck.stores[1].photo = None
    for style in STYLES:
        _check(render_cards(deck, style=style, seed=5), 2)


def test_fonts_fall_back_to_base(photos, monkeypatch):
    monkeypatch.setattr(cards.common, "FONT_CANDIDATES", {role: ("/없는글꼴.ttf",) for role in cards.FONT_CANDIDATES})
    fonts = cards._fonts("")
    assert len(set(fonts.values())) == 1 and fonts["serif"] == cover.find_font()
    for style in STYLES:
        _check(render_cards(_deck(photos), style=style, seed=6), 3)


def test_no_font_at_all(photos, monkeypatch):
    monkeypatch.setattr(drawing, "FONT_PATHS", ("/없는글꼴.ttf",))
    with pytest.raises(cards.CoverFontError):
        render_cards(_deck(photos))


def test_text_readable_on_white_photo(photos, monkeypatch):
    """흰 사진 위 흰 글씨(사진 꽉 채움, 글자 아래 배치)도 글자 영역은 충분히 어두워진다.
    다른 배치는 test_cards_variants.py에서 글자 영역별로 확인한다."""
    original = cards._pick_variants

    def bottom(ctx, style):
        original(ctx, style)
        ctx.plan = ["bottom"] * len(ctx.plan)

    monkeypatch.setattr(cards.render, "_pick_variants", bottom)
    deck = _deck(photos, 1)
    deck.stores[0].photo = photos[1]  # 흰 사진
    images, _ = render_cards(deck, style="fullbleed", seed=1)
    item = Image.open(io.BytesIO(images[1][1])).convert("L")
    # 글자가 놓이는 아래쪽 왼편 바탕(글자 사이 빈 곳 포함)의 밝은 쪽 값
    strip = item.crop((20, 1150, 60, 1330))
    assert cards._percentile(strip, 0.5) < 110


def test_from_cards_fills_texts_by_post_id(photos):
    stores = [CardStore(photos[0], "가", post_id=7), CardStore(photos[1], "나", post_id=9)]
    deck = CardDeck.from_cards(
        {"cover": {"kicker": "k", "title": "", "subtitle": "s"},
         "items": [{"post_id": 9, "line": "나 줄", "menu": "나 메뉴"}, {"post_id": 7, "line": "가 줄", "menu": ""}],
         "outro": {"line": "끝", "show": False}},
        stores, fallback_title="주제",
    )
    assert deck.title == "주제" and deck.kicker == "k" and deck.show_outro is False
    assert [(s.line, s.menu) for s in deck.stores] == [("가 줄", ""), ("나 줄", "나 메뉴")]
    assert CardDeck.from_cards({}, [CardStore(None, "가")], "주제").show_outro is True
