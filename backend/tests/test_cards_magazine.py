"""매거진 사진(magazine) 카드: 가게 수, 메뉴 사진 유무, seed 재현, 배치 연속 금지, 흰 사진 위 글자 대비."""

import io
import random

import pytest
from PIL import Image

from app import cards
from app.cards import CardDeck, CardStore, render_cards


@pytest.fixture
def photos(tmp_path):
    paths = []
    for i, color in enumerate(("tomato", "white", "navy", "gold", "black", "lightgray", "teal", "pink")):
        path = tmp_path / f"{i}.jpg"
        Image.new("RGB", (900 if i % 2 else 600, 600 if i % 2 else 900), color).save(path)
        paths.append(path)
    return paths


def _deck(photos, count=3, extras=True, **overrides) -> CardDeck:
    stores = [
        CardStore(photos[i % 8], f"가게 {i + 1}", "구미시 송정동", rating=i % 6, line="앙버터는 따로 주문해요",
                  menu="고구마 · 앙버터" if i % 2 == 0 else "",
                  extra_photos=[photos[(i + k) % 8] for k in range(1, 1 + (i % 3) + 1)] if extras else [],
                  menu_labels=["앙버터", "고구마", "통팥"] if i % 2 else [])
        for i in range(count)
    ]
    values = dict(title="구미 디저트 맛집", stores=stores, kicker="구미", subtitle="주말에", issue="3")
    values.update(overrides)
    return CardDeck(**values)


def _sizes(images):
    for _, data in images:
        assert Image.open(io.BytesIO(data)).size == (1080, 1350)


@pytest.mark.parametrize("count", [1, 3, 8])
@pytest.mark.parametrize("extras", [True, False])
def test_counts_with_and_without_menu_photos(photos, count, extras):
    images, style, ctx = cards._render(_deck(photos, count, extras), "magazine", "", 3, "")
    assert style == "magazine" and [k for k, _ in images] == ["cover"] + ["item"] * count + ["outro"]
    _sizes(images)
    assert len(ctx.plan) == count
    if not extras:
        assert not {"collage", "callout"} & set(ctx.plan)


def test_plan_no_repeat_and_varies_by_seed(photos):
    stores = _deck(photos, 8).stores
    plans = set()
    for seed in range(40):
        plan = cards._mg_plan(stores, cards._Photos((0, 0, 0)), random.Random(seed))
        assert all(a != b for a, b in zip(plan, plan[1:]))
        plans.add(tuple(plan))
    assert len(plans) > 20
    used = {layout for plan in plans for layout in plan}
    assert used == set(cards.MAG_LAYOUTS)


def test_seed_reproduces(photos):
    first = render_cards(_deck(photos), style="magazine", seed=11)
    again = render_cards(_deck(photos), style="magazine", seed=11)
    assert [d for _, d in first[0]] == [d for _, d in again[0]]


def test_missing_and_broken_extra_photos(photos, tmp_path):
    deck = _deck(photos, 2)
    deck.stores[0].photo = None
    deck.stores[0].extra_photos = [tmp_path / "없음.jpg"]
    deck.stores[1].extra_photos = [photos[2]] * 6  # 3장까지만 씀
    images, _, ctx = cards._render(deck, "magazine", "", 1, "")
    _sizes(images)
    assert ctx.plan[0] not in ("collage", "callout")


def test_every_layout_and_long_texts(photos, monkeypatch):
    deck = _deck(photos, 1, title="제목이 아주 길어서 여러 줄로 넘어가는 경우 " * 4, kicker="머리말 " * 10,
                 handle="@아주긴계정이름", accent=(30, 60, 200), show_outro=False)
    deck.stores[0].name = "띄어 쓴 아주 긴 가게 이름 본점 (가상의 이름 시험)"
    deck.stores[0].menu_labels = ["아주 긴 메뉴 이름이 들어간 이름표 " * 3, "", "통팥"]
    deck.stores[0].extra_photos = photos[1:4]
    for layout in cards.MAG_LAYOUTS:
        monkeypatch.setattr(cards, "_mg_plan", lambda stores, photos, rng, layout=layout: [layout])
        images, _, ctx = cards._render(deck, "magazine", "", 2, "")
        assert ctx.plan == [layout] and len(images) == 2
        _sizes(images)


@pytest.mark.parametrize("layout", cards.MAG_LAYOUTS)
def test_white_text_readable_on_white_photo(photos, monkeypatch, layout):
    """흰 사진 위 흰 글씨도 글자 영역 바탕은 충분히 어두워진다(대비 4.5 이상 ≈ 밝기 중앙값 110 미만)."""
    white = photos[1]
    deck = _deck(photos, 1, kicker="구미")
    deck.stores[0].photo = white
    deck.stores[0].extra_photos = [white, white]
    monkeypatch.setattr(cards, "_mg_plan", lambda stores, photos, rng: [layout])
    for seed in (1, 2, 3):
        images, _, ctx = cards._render(deck, "magazine", "", seed, "")
        pages = [Image.open(io.BytesIO(data)).convert("L") for _, data in images]
        assert ctx.boxes
        for page, box in ctx.boxes:
            region = pages[page - 1].crop(tuple(round(v) for v in box))
            assert cards._percentile(region, 0.5) < 110, (layout, page, box)
        # 위쪽 계정 이름·쪽 번호 줄
        for image in pages:
            assert cards._percentile(image.crop((20, 50, 60, 100)), 0.5) < 110
