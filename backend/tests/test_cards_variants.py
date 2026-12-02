"""매거진 사진 외 4종(editorial, fullbleed, frame, block)의 seed 변형: 배치가 seed마다 달라지는지, 연속 중복 없음,
모든 배치·표지·마무리 조합 렌더, 흰 사진 위 흰 글씨 대비(사진 꽉 채움), seed 재현, 계정 이름·회차 표시."""

import io
import random

import pytest
from PIL import Image

from app import cards
from app.cards import CardDeck, CardStore, VARIANTS

STYLES = list(VARIANTS)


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
        CardStore(photos[i % 8], f"가게 {i + 1}", "구미시 송정동", rating=i % 6, line="앙버터는 따로 주문해요",
                  menu="고구마 · 앙버터" if i % 2 == 0 else "",
                  extra_photos=[photos[(i + 3) % 8]] if i % 2 else [])
        for i in range(count)
    ]
    values = dict(title="구미 디저트 맛집", stores=stores, kicker="구미", subtitle="주말에", handle="@mine", issue="3")
    values.update(overrides)
    return CardDeck(**values)


def _ctx(deck, seed):
    usable = [s.photo for s in deck.stores][:4]
    return cards._Ctx(deck, {}, {}, cards._Photos((0, 0, 0)), random.Random(seed), len(deck.stores) + 2,
                      cover_photos=usable)


def _force(monkeypatch, layout=None, cover=None, outro=None):
    """_pick_variants를 감싸 고른 값 일부를 고정한다."""
    original = cards._pick_variants

    def fake(ctx, style):
        original(ctx, style)
        if layout:
            ctx.plan = [layout] * len(ctx.deck.stores)
        if cover:
            ctx.cover_kind = cover
        if outro:
            ctx.outro_kind = outro

    monkeypatch.setattr(cards.render, "_pick_variants", fake)


@pytest.mark.slow
@pytest.mark.parametrize("style", STYLES)
def test_layouts_vary_by_seed_but_same_within_deck(photos, style):
    """다시 만들기(seed)마다 배치가 바뀌지만, 한 묶음 안의 내용 장은 모두 같은 배치를 반복한다."""
    layouts, covers, outros = VARIANTS[style]
    deck = _deck(photos, 8)
    seen_layouts, seen_covers, seen_outros, signatures = set(), set(), set(), set()
    for seed in range(80):
        ctx = _ctx(deck, seed)
        cards._pick_variants(ctx, style)
        assert len(ctx.plan) == 8 and len(set(ctx.plan)) == 1
        seen_layouts |= set(ctx.plan)
        seen_covers.add(ctx.cover_kind)
        seen_outros.add(ctx.outro_kind)
        signatures.add((ctx.cover_kind, tuple(ctx.plan), ctx.outro_kind, tuple(sorted(ctx.variant.items()))))
    assert seen_layouts == set(layouts)
    assert seen_covers == set(covers)
    assert seen_outros == set(outros)
    assert len(signatures) >= 12


@pytest.mark.slow
@pytest.mark.parametrize("style", STYLES)
def test_seeds_give_different_layouts_and_images(photos, style):
    """seed가 다르면 배치 기록이 달라지고, 배치가 다르면 가게 카드 이미지도 다르다."""
    deck = _deck(photos, 3)
    results = {}
    for seed in (1, 2, 3, 4):
        images, _, ctx = cards._render(deck, style, "", seed, "")
        results[seed] = ((ctx.cover_kind, tuple(ctx.plan), ctx.outro_kind, tuple(sorted(ctx.variant.items()))),
                         [data for _, data in images])
    assert len({plan for plan, _ in results.values()}) >= 2
    for a in results:
        for b in results:
            if a < b and results[a][0] != results[b][0]:
                assert results[a][1] != results[b][1]


@pytest.mark.parametrize("style", STYLES)
def test_seed_reproduces(photos, style):
    first = cards._render(_deck(photos), style, "", 11, "")
    again = cards._render(_deck(photos), style, "", 11, "")
    assert [d for _, d in first[0]] == [d for _, d in again[0]]
    assert (first[2].plan, first[2].cover_kind, first[2].variant) == (again[2].plan, again[2].cover_kind,
                                                                       again[2].variant)


@pytest.mark.slow
@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("count", [1, 8])
def test_every_layout_cover_outro_renders(photos, monkeypatch, style, count):
    layouts, covers, outros = VARIANTS[style]
    for i, layout in enumerate(layouts):
        deck = _deck(photos, count, title="제목이 아주 길어서 여러 줄로 넘어가는 경우 " * 3, kicker="머리말 " * 12,
                     handle="@" + "a" * 40, outro_line="이번 주말엔 여기" if i % 2 else "")
        deck.stores[0].name = "띄어 쓴 아주 긴 가게 이름 본점 (가상의 이름 시험)"
        deck.stores[0].line = "한 줄 소개가 아주 길게 이어지는 경우를 시험합니다 " * 4
        deck.stores[0].menu = "메뉴 · " * 15
        deck.stores[0].rating = 5
        _force(monkeypatch, layout, covers[i % len(covers)], outros[i % len(outros)])
        images, _, ctx = cards._render(deck, style, "", i, "")
        assert ctx.plan == [layout] * count and ctx.cover_kind == covers[i % len(covers)]
        assert [k for k, _ in images] == ["cover"] + ["item"] * count + ["outro"]
        for _, data in images:
            assert Image.open(io.BytesIO(data)).size == (1080, 1350)


@pytest.mark.parametrize("layout", cards.FB_LAYOUTS)
@pytest.mark.parametrize("cover", cards.FB_COVERS)
def test_fullbleed_white_text_readable_on_white_photo(photos, monkeypatch, layout, cover):
    """사진 꽉 채움: 흰 사진 위 흰 글씨도 글자 영역 바탕은 충분히 어두워진다(밝기 중앙값 110 미만)."""
    white = photos[1]
    deck = _deck(photos, 2)
    for store in deck.stores:
        store.photo = white
    _force(monkeypatch, layout, cover)
    images, _, ctx = cards._render(deck, "fullbleed", "", 1, "")
    pages = [Image.open(io.BytesIO(data)).convert("L") for _, data in images]
    assert {page for page, _ in ctx.boxes} >= {1, 2, 3}
    for page, box in ctx.boxes:
        region = pages[page - 1].crop(tuple(round(v) for v in box))
        assert cards._percentile(region, 0.5) < 110, (layout, cover, page, box)
    for image in pages:  # 위쪽 머리말·쪽 번호 줄
        assert cards._percentile(image.crop((20, 50, 60, 100)), 0.5) < 110


@pytest.mark.parametrize("style", STYLES)
def test_handle_shown_only_when_given(tmp_path, style):
    """계정 이름이 있으면 머리줄(흰 테두리는 아랫줄)에 작게 나오고, 비면 그 자리에 아무것도 없다."""
    path = tmp_path / "navy.jpg"
    Image.new("RGB", (900, 1100), (20, 30, 90)).save(path)
    pages = {}
    for handle in ("", "@mine_account"):
        deck = CardDeck(title="제목", stores=[CardStore(path, "가게")], handle=handle, kicker="", show_outro=False)
        images, _, _ = cards._render(deck, style, "", 1, "")
        pages[handle] = Image.open(io.BytesIO(images[1][1])).convert("L")
    band = (0, 1350 - 90, 1080, 1350 - 30) if style == "frame" else (0, 40, 1080, 110)
    empty, shown = pages[""].crop(band), pages["@mine_account"].crop(band)
    assert empty.getextrema()[1] - empty.getextrema()[0] < 25 or style != "frame"
    assert list(empty.getdata()) != list(shown.getdata())


def test_kicker_adds_issue_on_cover_only(photos):
    ctx = _ctx(_deck(photos, 1, issue="3", kicker="구미"), 1)
    assert cards._kicker(ctx, 1) == "No.03 · 구미" and cards._kicker(ctx, 2) == "구미"
    ctx.deck.issue = ""
    assert cards._kicker(ctx, 1) == "구미"


@pytest.mark.parametrize("style", ["editorial", "frame"])
def test_outro_follows_deck_align(photos, style):
    for seed in range(20):
        ctx = _ctx(_deck(photos, 3), seed)
        cards._pick_variants(ctx, style)
        assert ctx.outro_kind == ctx.variant["align"]


def test_fullbleed_rows_cover_needs_two_photos(photos):
    deck = _deck(photos, 1)
    kinds = set()
    for seed in range(40):
        ctx = _ctx(deck, seed)
        cards._pick_variants(ctx, "fullbleed")
        kinds.add(ctx.cover_kind)
    assert "rows" not in kinds and kinds
