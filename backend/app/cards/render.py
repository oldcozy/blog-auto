"""카드 묶음 그리기: 스타일 고르기, 색·배치 정하기, 표지·가게·마무리 장을 JPEG로."""

import io
import logging
import random

from PIL import Image, ImageOps

from app.cards.common import (
    CardDeck,
    CardError,
    MAX_STORES,
    STYLES,
    TOKENS,
    _Ctx,
    _Photos,
    _fonts,
    _palette,
    _pick_variants,
    logger,
)
from app.cards.editorial import _editorial_cover, _editorial_item, _editorial_outro
from app.cards.fullbleed import _fullbleed_cover, _fullbleed_item, _fullbleed_outro
from app.cards.frame import _frame_cover, _frame_item, _frame_outro
from app.cards.block import _block_cover, _block_item, _block_outro
from app.cards.magazine import (
    _mag_palette,
    _magazine_cover,
    _magazine_item,
    _magazine_outro,
    _mg_pick_cover,
    _mg_pick_outro,
    _mg_pick_variant,
    _mg_plan,
)
from app.drawing import photo_hue

logger = logging.getLogger("cards")

RENDERERS = {
    "editorial": (_editorial_cover, _editorial_item, _editorial_outro),
    "fullbleed": (_fullbleed_cover, _fullbleed_item, _fullbleed_outro),
    "frame": (_frame_cover, _frame_item, _frame_outro),
    "block": (_block_cover, _block_item, _block_outro),
    "magazine": (_magazine_cover, _magazine_item, _magazine_outro),
}


def pick_style(style: str, previous_style: str, rng: random.Random) -> str:
    if style == "random":
        return rng.choice([key for key in STYLES if key != previous_style])
    if style not in STYLES:
        raise CardError("알 수 없는 카드 스타일입니다.")
    return style


def _hue(photos: _Photos, paths: list, rng: random.Random) -> float:
    """가게 사진들을 작게 모아 대표 색을 뽑는다(대표 이미지와 같은 방식)."""
    tiles = [photos.source(path) for path in paths]
    tiles = [tile for tile in tiles if tile is not None]
    if not tiles:
        return rng.choice((0.02, 0.08, 0.55, 0.92))
    board = Image.new("RGB", (64 * len(tiles), 64))
    for i, tile in enumerate(tiles):
        board.paste(ImageOps.fit(tile, (64, 64)), (64 * i, 0))
    return photo_hue(board, rng)


def _jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=90, optimize=True)
    return out.getvalue()


def render_cards(collection: CardDeck, style: str = "random", previous_style: str = "", seed: int | None = None,
                 font_path: str = "") -> tuple[list[tuple[str, bytes]], str]:
    """카드 JPEG 목록 [(kind, JPEG)]과 실제로 쓴 스타일 id. kind는 cover, item, outro."""
    cards, style, _ = _render(collection, style, previous_style, seed, font_path)
    return cards, style


def _render(collection: CardDeck, style: str, previous_style: str, seed: int | None,
            font_path: str) -> tuple[list[tuple[str, bytes]], str, _Ctx]:
    """render_cards 본체. 테스트가 고른 배치(ctx.plan)와 글자 영역(ctx.boxes)을 볼 수 있게 ctx도 돌려준다."""
    if not 1 <= len(collection.stores) <= MAX_STORES:
        raise CardError(f"카드를 만들 가게를 1~{MAX_STORES}곳 골라 주세요.")
    rng = random.Random(seed)
    style = pick_style(style, previous_style, rng)
    fonts = _fonts(font_path)
    photos = _Photos((60, 56, 52))
    paths = [store.photo for store in collection.stores]
    if style == "magazine":
        colors = _mag_palette(collection)
    else:
        colors = _palette(style, _hue(photos, paths, rng), rng)
    photos.fill = colors.get("dark") or colors.get("rule") or colors["bg"]
    total = 1 + len(collection.stores) + (1 if collection.show_outro else 0)
    usable = [p for p in paths if photos.source(p) is not None] or paths[:1]
    ctx = _Ctx(collection, fonts, colors, photos, rng, total, cover_photos=usable[:4], tokens=dict(TOKENS[style]))
    if style == "magazine":
        ctx.plan = _mg_plan(collection.stores, photos, rng)
        _mg_pick_variant(ctx)
        ctx.cover_kind = _mg_pick_cover(ctx)
        ctx.outro_kind = _mg_pick_outro(ctx)
    else:
        _pick_variants(ctx, style)
    logger.info("%s layouts: cover=%s items=%s outro=%s variant=%s", style, ctx.cover_kind, ",".join(ctx.plan),
                ctx.outro_kind, ctx.variant, extra={"stage": "cards"})
    cover, item, outro = RENDERERS[style]
    cards = [("cover", _jpeg(cover(ctx)))]
    for number, store in enumerate(collection.stores, start=1):
        cards.append(("item", _jpeg(item(ctx, store, number, number + 1))))
    if collection.show_outro:
        cards.append(("outro", _jpeg(outro(ctx, total))))
    return cards, style, ctx
