"""매거진 사진(magazine) 카드: 가게 수, 메뉴 사진 유무, seed 재현, 배치 연속 금지, 흰 사진 위 글자 대비,
계정 이름·회차 빈 값, 큰 번호 대비, 동그란 메뉴 사진(선 없음), 표지·마무리 배치, 이름표 빈 값."""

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
        assert not {"collage", "circles"} & set(ctx.plan)


@pytest.mark.slow
def test_plan_same_within_deck_and_varies_by_seed(photos):
    """다시 만들기(seed)마다 배치가 바뀌지만 한 묶음의 내용 장은 모두 같은 배치(1장보다 2장 번호가 갑자기 커지는 일 방지)."""
    stores = _deck(photos, 8).stores
    plans = set()
    for seed in range(60):
        plan = cards._mg_plan(stores, cards._Photos((0, 0, 0)), random.Random(seed))
        assert len(plan) == 8 and len(set(plan)) == 1
        plans.add(tuple(plan))
    used = {layout for plan in plans for layout in plan}
    assert used == set(cards.MAG_LAYOUTS)


def test_menu_photo_layouts_only_when_every_store_has_them(photos):
    stores = _deck(photos, 3).stores
    stores[1].extra_photos = []
    for seed in range(40):
        plan = cards._mg_plan(stores, cards._Photos((0, 0, 0)), random.Random(seed))
        assert not {"collage", "circles"} & set(plan)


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
    assert ctx.plan[0] not in ("collage", "circles")


@pytest.mark.slow
def test_every_layout_and_long_texts(photos, monkeypatch):
    deck = _deck(photos, 1, title="제목이 아주 길어서 여러 줄로 넘어가는 경우 " * 4, kicker="머리말 " * 10,
                 handle="@아주긴계정이름", accent=(30, 60, 200), show_outro=False)
    deck.stores[0].name = "띄어 쓴 아주 긴 가게 이름 본점 (가상의 이름 시험)"
    deck.stores[0].menu_labels = ["아주 긴 메뉴 이름이 들어간 이름표 " * 3, "", "통팥"]
    deck.stores[0].extra_photos = photos[1:4]
    for layout in cards.MAG_LAYOUTS:
        monkeypatch.setattr(cards.render, "_mg_plan", lambda stores, photos, rng, layout=layout: [layout])
        images, _, ctx = cards._render(deck, "magazine", "", 2, "")
        assert ctx.plan == [layout] and len(images) == 2
        _sizes(images)
    long_deck = _deck(photos, 8, title=deck.title, kicker=deck.kicker, issue="123",
                      outro_line="마무리 문구가 아주 길어서 두 줄을 넘기는 경우 " * 3)
    for store in long_deck.stores:
        store.name = deck.stores[0].name
    for cover in cards.MAG_COVERS:
        for outro in cards.MAG_OUTROS:
            monkeypatch.setattr(cards.render, "_mg_pick_cover", lambda ctx, cover=cover: cover)
            monkeypatch.setattr(cards.render, "_mg_pick_outro", lambda ctx, outro=outro: outro)
            images, _, ctx = cards._render(long_deck, "magazine", "", 5, "")
            assert (ctx.cover_kind, ctx.outro_kind) == (cover, outro) and len(images) == 10
            _sizes(images)


@pytest.mark.parametrize("layout", cards.MAG_LAYOUTS)
def test_white_text_readable_on_white_photo(photos, monkeypatch, layout):
    """흰 사진 위 흰 글씨도 글자 영역 바탕은 충분히 어두워진다(대비 4.5 이상 ≈ 밝기 중앙값 110 미만)."""
    white = photos[1]
    deck = _deck(photos, 1, kicker="구미")
    deck.stores[0].photo = white
    deck.stores[0].extra_photos = [white, white]
    monkeypatch.setattr(cards.render, "_mg_plan", lambda stores, photos, rng: [layout])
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


def _solid(tmp_path, color, name="solid.jpg", size=(900, 1100)):
    path = tmp_path / name
    Image.new("RGB", size, color).save(path)
    return path


def test_empty_handle_draws_nothing_in_corner(tmp_path):
    """계정 이름이 비면 왼쪽 위에 점도 글자도 없다(임시 이름으로 채우지 않는다)."""
    navy = _solid(tmp_path, (20, 30, 90))
    corners = {}
    for handle in ("", "@mine"):
        deck = CardDeck(title="제목", stores=[CardStore(navy, "가게")], handle=handle, show_outro=False)
        images, _, _ = cards._render(deck, "magazine", "", 1, "")
        item = Image.open(io.BytesIO(images[1][1])).convert("L")
        corners[handle] = item.crop((cards.M - 4, 60, 420, 94)).getextrema()
    assert corners[""][1] - corners[""][0] < 25
    assert corners["@mine"][1] > 200


@pytest.mark.slow
def test_empty_issue_hides_issue(photos, monkeypatch):
    """회차가 비면 큰 회차 표지를 고르지 않고, 표지 머리줄에도 회차 자리가 없다."""
    for issue in ("", "봄 특집"):
        deck = _deck(photos, 3, issue=issue)
        kinds = {cards._mg_pick_cover(cards._Ctx(deck, {}, {}, cards._Photos((0, 0, 0)), random.Random(s), 5))
                 for s in range(40)}
        assert "issue" not in kinds
    heights = {}
    monkeypatch.setattr(cards.render, "_mg_pick_cover", lambda ctx: "bottom")  # 큰 회차 표지는 머리줄에 회차를 빼므로 고정
    for issue in ("", "7"):
        deck = _deck(photos, 1, issue=issue, kicker="", show_outro=False)
        _, _, ctx = cards._render(deck, "magazine", "", 1, "")
        box = next(b for page, b in ctx.boxes if page == 1)
        heights[issue] = box[3] - box[1]
    assert heights["7"] - heights[""] == cards.TOKENS["magazine"]["num"] + 26  # 회차 줄 높이 + 간격


@pytest.mark.slow
def test_cover_and_outro_layouts_vary_by_seed(photos):
    deck = _deck(photos, 3)
    covers, outros = set(), set()
    for seed in range(60):
        ctx = cards._Ctx(deck, {}, {}, cards._Photos((0, 0, 0)), random.Random(seed), 5)
        covers.add(cards._mg_pick_cover(ctx))
        outros.add(cards._mg_pick_outro(ctx))
    assert covers == set(cards.MAG_COVERS) and len(covers) >= 3
    assert outros == set(cards.MAG_OUTROS) and len(outros) >= 2
    # 사진이 3장 미만이면 콜라주 표지는 빠진다
    single = _deck(photos, 1, extras=False)
    kinds = {cards._mg_pick_cover(cards._Ctx(single, {}, {}, cards._Photos((0, 0, 0)), random.Random(s), 3))
             for s in range(40)}
    assert "collage" not in kinds and kinds


@pytest.mark.slow
@pytest.mark.parametrize("cover", cards.MAG_COVERS)
@pytest.mark.parametrize("outro", cards.MAG_OUTROS)
@pytest.mark.parametrize("count", [1, 3, 8])
def test_cover_outro_white_text_readable_on_white_photos(photos, monkeypatch, cover, outro, count):
    white = photos[1]
    deck = _deck(photos, count, outro_line="이번 주말엔 여기" if count == 3 else "")
    for store in deck.stores:
        store.photo = white
        store.extra_photos = [white]
    monkeypatch.setattr(cards.render, "_mg_pick_cover", lambda ctx: cover)
    monkeypatch.setattr(cards.render, "_mg_pick_outro", lambda ctx: outro)
    images, _, ctx = cards._render(deck, "magazine", "", 4, "")
    assert ctx.cover_kind == cover and ctx.outro_kind == outro
    _sizes(images)
    pages = [Image.open(io.BytesIO(data)).convert("L") for _, data in images]
    checked = {page for page, _ in ctx.boxes}
    assert 1 in checked and len(pages) in checked
    for page, box in ctx.boxes:
        if page in (1, len(pages)):
            region = pages[page - 1].crop(tuple(round(v) for v in box))
            assert cards._percentile(region, 0.5) < 110, (cover, outro, page, box)


@pytest.mark.parametrize("color", [(255, 255, 255), (200, 200, 190), (10, 10, 10)])
def test_big_number_visible_on_any_photo(tmp_path, monkeypatch, color):
    """큰 번호: 밝은 사진이면 어두운 외곽선·그림자가 생기고 번호는 흰색으로 남는다. 어두운 사진에서도 보인다."""
    photo = _solid(tmp_path, color)
    deck = CardDeck(title="제목", stores=[CardStore(photo, "가게", "구미시 송정동")], show_outro=False)
    monkeypatch.setattr(cards.render, "_mg_plan", lambda stores, photos, rng: ["number"])
    for seed in (1, 2):
        images, _, ctx = cards._render(deck, "magazine", "", seed, "")
        assert len(ctx.numbers) == 1
        page, box = ctx.numbers[0]
        region = Image.open(io.BytesIO(images[page - 1][1])).convert("L").crop(box)
        bright, dark = cards._percentile(region, 0.98), cards._percentile(region, 0.05)
        assert bright - dark > 90, (color, bright, dark)
        if sum(color) > 400:
            assert dark < 120 and bright > 220


def test_circles_layout_has_no_pointer_lines(photos, monkeypatch):
    """동그란 메뉴 사진 배치는 사진의 한 지점을 가리키는 긴 선을 긋지 않는다."""
    long_lines = []
    original = cards.ImageDraw.ImageDraw.line

    def spy(self, xy, *args, **kwargs):
        x0, y0, x1, y1 = [v for point in xy for v in (point if isinstance(point, tuple) else (point,))][:4]
        if ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 > 60:
            long_lines.append(xy)
        return original(self, xy, *args, **kwargs)

    deck = _deck(photos, 1, show_outro=False)
    deck.stores[0].extra_photos = photos[2:5]
    monkeypatch.setattr(cards.render, "_mg_plan", lambda stores, photos, rng: ["circles"])
    monkeypatch.setattr(cards.ImageDraw.ImageDraw, "line", spy)
    for seed in range(6):
        images, _, ctx = cards._render(deck, "magazine", "", seed, "")
        assert ctx.plan == ["circles"]
    assert not long_lines


def test_menu_labels_blank_entries_skip_pill(photos, monkeypatch):
    """이름표에 빈 값이 섞이면 그 사진만 이름표 없이 그린다. 이름표 목록이 아예 없을 때만 추천 메뉴를 나눠 쓴다."""
    store = CardStore(photos[0], "가게", menu="고구마 · 앙버터", menu_labels=["", "통팥", ""])
    assert cards._mg_labels(store, 3) == ["", "통팥", ""]
    assert cards._mg_labels(CardStore(photos[0], "가게", menu="고구마 · 앙버터"), 3) == ["고구마", "앙버터", ""]
    drawn = []
    monkeypatch.setattr(cards.magazine, "_mg_pill", lambda draw, ctx, cx, cy, text, size=28: drawn.append(text))
    for layout in ("collage", "circles"):
        deck = _deck(photos, 1, show_outro=False)
        deck.stores[0].extra_photos = photos[2:5]
        deck.stores[0].menu_labels = ["", "통팥", ""]
        monkeypatch.setattr(cards.render, "_mg_plan", lambda stores, photos, rng, layout=layout: [layout])
        drawn.clear()
        cards._render(deck, "magazine", "", 3, "")
        assert drawn == ["통팥"], layout
