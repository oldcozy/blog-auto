"""한 묶음 안의 디자인 통일: 모든 장이 스타일 규칙(TOKENS)만 쓰고, 내용 장의 글자 크기·배치·글자 자리가 같으며,
다시 만들기 변형은 묶음 단위로 한 번만 고른다(내용 장을 그리는 동안 무작위를 쓰지 않음). 역할별 틀(표지/내용/마무리)."""

import io

import pytest
from PIL import Image

from app import cards
from app.cards import STYLES, TOKENS, CardDeck, CardStore

NAMES = ("짧은집", "동네 카페 온기", "예시 칼국수 앤 볶음밥 본점", "아주 긴 이름을 가진 가상의 가게 수원 본점")


@pytest.fixture
def photos(tmp_path):
    paths = []
    for i, color in enumerate(("tomato", "white", "navy", "gold", "black", "lightgray")):
        path = tmp_path / f"{i}.jpg"
        Image.new("RGB", (900 if i % 2 else 600, 600 if i % 2 else 900), color).save(path)
        paths.append(path)
    return paths


def _deck(photos, count=4) -> CardDeck:
    stores = [
        CardStore(photos[i % 6], NAMES[i % 4], "수원시 팔달구" if i % 2 == 0 else "", rating=(5, 0, 3, 4)[i % 4],
                  line=("짧은 소개", "햇살 드는 창가에서 쉬어가기", "칼국수 다음엔 볶음밥으로 마무리하면 좋아요", "")[i % 4],
                  menu=("라테", "칼국수 · 볶음밥", "", "미나리 샤브샤브 · 반반육수")[i % 4], post_id=i + 1,
                  extra_photos=[photos[(i + 1) % 6], photos[(i + 2) % 6]])
        for i in range(count)
    ]
    return CardDeck(title="수원 맛집 4곳", stores=stores, kicker="식사부터 카페까지", subtitle="샤브샤브부터 라테까지",
                    outro_line="자세한 후기는 블로그에서", handle="@mine", issue="3")


def test_every_style_has_same_token_keys():
    assert set(TOKENS) == set(STYLES)
    keys = set(TOKENS["editorial"]) - {"num_big"}
    for style, tokens in TOKENS.items():
        assert keys <= set(tokens), style
        assert tokens["line"][1] >= 28  # 휴대폰에서 읽히는 본문 최소 크기
        assert tokens["name"][0] > tokens["line"][0] > tokens["small"]  # 위계: 이름 > 소개 > 머리말


@pytest.mark.parametrize("style", list(STYLES))
@pytest.mark.parametrize("seed", [1, 2, 3, 7])
def test_one_size_per_role_across_cards(photos, style, seed):
    """이름 길이가 달라도 묶음 안 모든 내용 장의 가게 이름·소개·추천 메뉴(그리고 번호)가 같은 크기다."""
    _, _, ctx = cards._render(_deck(photos), style, "", seed, "")
    assert ctx.tokens == TOKENS[style]
    assert len(set(ctx.plan)) == 1
    for role, sizes in ctx.used_sizes.items():
        assert len(sizes) == 1, (role, sizes)
    assert "line" in ctx.used_sizes and "list" in ctx.used_sizes
    if ctx.plan[0] != "split":
        assert "name" in ctx.used_sizes
    if style == "block":
        assert ctx.used_sizes["num"] == {TOKENS["block"]["num"]}


@pytest.mark.parametrize("style", ["magazine", "fullbleed"])
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_text_block_sits_at_same_place_on_every_item(photos, style, seed):
    """사진 위 글자 묶음의 자리(윗선·아랫선)는 가장 긴 가게에 맞춰 모든 내용 장이 같다."""
    deck = _deck(photos)
    _, _, ctx = cards._render(deck, style, "", seed, "")
    per_page = {}
    for page, box in ctx.boxes:
        if 2 <= page < 2 + len(deck.stores):
            per_page.setdefault(page, []).append(tuple(round(v) for v in box))
    assert len(per_page) == len(deck.stores)
    assert len({tuple(sorted(boxes)) for boxes in per_page.values()}) == 1, per_page


@pytest.mark.parametrize("style", list(STYLES))
@pytest.mark.parametrize("seed", [1, 2, 5])
def test_items_do_not_roll_dice(photos, monkeypatch, style, seed):
    """다시 만들기 변형은 묶음 단위로 한 번 고르고, 내용 장을 그리는 동안에는 무작위를 쓰지 않는다."""

    class NoDice:
        def __getattr__(self, name):
            raise AssertionError(f"내용 장에서 무작위 사용: rng.{name}")

    cover, item, outro = cards.RENDERERS[style]

    def strict_item(ctx, store, number, page):
        rng, ctx.rng = ctx.rng, NoDice()
        try:
            return item(ctx, store, number, page)
        finally:
            ctx.rng = rng

    monkeypatch.setitem(cards.RENDERERS, style, (cover, strict_item, outro))
    images, _, _ = cards._render(_deck(photos), style, "", seed, "")
    assert [k for k, _ in images] == ["cover"] + ["item"] * 4 + ["outro"]


@pytest.mark.slow
@pytest.mark.parametrize("style", list(STYLES))
def test_variant_changes_whole_deck_together(photos, style):
    """seed가 바뀌면 배치·변형이 묶음 전체에 같이 적용된다(모든 내용 장이 같은 배치)."""
    seen = set()
    for seed in range(12):
        _, _, ctx = cards._render(_deck(photos, 3), style, "", seed, "")
        assert len(set(ctx.plan)) == 1
        seen.add((ctx.plan[0], ctx.cover_kind, ctx.outro_kind, tuple(sorted(map(str, ctx.variant.items())))))
    assert len(seen) >= 3


@pytest.mark.parametrize("style", list(STYLES))
def test_roles_cover_items_outro(photos, style):
    """역할 고정: 표지 1장, 가게마다 내용 1장, 마무리 1장(정리 + 블로그 안내). 모두 1080×1350."""
    images, _, ctx = cards._render(_deck(photos, 3), style, "", 4, "")
    assert [k for k, _ in images] == ["cover", "item", "item", "item", "outro"]
    assert ctx.total == 5
    for _, data in images:
        assert Image.open(io.BytesIO(data)).size == (1080, 1350)


def test_cta_text_defaults_to_blog_guide():
    deck = CardDeck(title="t", stores=[], outro_line="")
    assert cards._cta_text(deck) == cards.CTA == "자세한 후기는 블로그에서"
    deck.outro_line = "주말엔 여기로 ✨"
    assert cards._cta_text(deck) == "주말엔 여기로"
