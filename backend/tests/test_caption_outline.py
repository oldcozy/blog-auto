"""굵은 테두리 자막의 테두리 빠짐(이슈 #104).

Pillow draw.text(stroke_width=...) 테두리는 판과 상관없이 윤곽이 겹친 글자에서 바깥 테두리를 빠뜨려, 숏폼 #3 장면 5
"아주 얇게 입히는"의 '아'가 '0 주'처럼 보이고 '히'·'늄'·'얇' 둘레에 흰 얼룩이 생겼다(검은고딕). richtext는 이제 채움 모양을
원판으로 넓혀 테두리를 직접 그린다. 시험: 글자 잉크에서 (테두리 - 2)px 안쪽은 모두 테두리나 글자로 덮여 있어야 한다.
"""

from dataclasses import replace

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.clips import render as clip_render
from app.clips import richtext, style_explain
from app.shortform import render as sf_render

SENTENCE = "플라스틱 필름 위에 알루미늄을 / 아주 얇게 입히는 ==증착== 방식이 쓰이거든요."
PLAIN = "플라스틱 필름 위에 알루미늄을 아주 얇게 입히는 증착 방식이 쓰이거든요."
WHITE, BLACK = (255, 255, 255, 255), (0, 0, 0, 255)


def _font_or_skip():
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _gaps(alpha_fill: np.ndarray, alpha_stroked: np.ndarray, stroke: int) -> int:
    """글자 잉크에서 stroke-2 안쪽인데 덮이지 않은(완전 불투명이 아닌) 픽셀 수. 0이어야 테두리가 빠짐없다."""
    ink = (alpha_fill >= 128).astype(np.uint8)
    radius = max(stroke - 2, 1)
    near = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1)))
    return int(((near == 1) & (alpha_stroked < 255)).sum())


def _line_alpha(face: richtext.Face, text: str, stroke: int, pillow: bool = False) -> np.ndarray:
    layer = Image.new("RGBA", (int(face.width(text)) + 80, face.size * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if pillow:  # 예전 방식(Pillow 테두리): 이 시험이 고치기 전 결과를 잡는지 보는 용도
        draw.text((40, face.size * 1.4), text, font=face.main, fill=WHITE, anchor="ls", stroke_width=stroke,
                  stroke_fill=BLACK)
    else:
        richtext.draw_line(draw, 40, face.size * 0.3, text, face, fill=WHITE, accent=WHITE, stroke=stroke,
                           align="left")
    return np.asarray(layer)[:, :, 3]


def _fonts() -> list[str]:
    """자막에 쓰는 글꼴 중 이 PC에 있는 것(서버 이미지는 꾸밈 글꼴까지, CI는 나눔만)."""
    names = ["display", "strong", *richtext.FONT_FILES]
    return list(dict.fromkeys(richtext.font_path(name) for name in names))


def test_outline_covers_every_glyph_edge():
    """이슈 #104 문장을 자막 글꼴마다 굵은 테두리(9)로 그려도 테두리가 빠진 곳이 없다."""
    _font_or_skip()
    for path in _fonts():
        face = richtext.Face(path, 84, richtext.strong_font())
        assert _gaps(_line_alpha(face, PLAIN, 0), _line_alpha(face, PLAIN, 9), 9) == 0, path


def test_gap_check_catches_pillow_outline():
    """시험이 고치기 전 결과(Pillow stroke_width)를 잡는다. Pillow 11.2·11.3·13 모두 검은고딕·나눔스퀘어에 빠진 곳이 있다.
    Pillow가 이 문제를 고치면 이 시험은 넘어간다(그때는 직접 그리기를 다시 볼 만하다)."""
    _font_or_skip()
    face = richtext.Face(richtext.display_font(), 84, richtext.strong_font())
    if _gaps(_line_alpha(face, PLAIN, 0), _line_alpha(face, PLAIN, 9, pillow=True), 9) == 0:
        pytest.skip("이 Pillow는 테두리를 빠뜨리지 않는다")
    assert _gaps(_line_alpha(face, PLAIN, 0), _line_alpha(face, PLAIN, 9), 9) == 0


def test_shortform_caption_chunks_have_full_outline(tmp_path):
    """실제 숏폼 자막 조각(ExplainStyle.chunk_png, 한 줄 맞추기 포함)으로 장면 5 문장을 그려도 테두리가 빠지지 않는다.
    같은 조각을 테두리 없이 그린 것과 비교한다(굵은 테두리 모양은 그림자가 없어 글자 자리가 같다)."""
    _font_or_skip()
    style = style_explain.ExplainStyle(sf_render.look())
    caption = style.cap.caption
    assert caption.stroke and not caption.shadow
    bare = style_explain.ExplainStyle(sf_render.look())
    bare.cap = replace(bare.cap, caption=replace(caption, stroke=0))
    chunks = style_explain.hold(style_explain.timed_lines(style_explain.line_text(SENTENCE, 3), 6.0))
    assert len(chunks) >= 2
    for index, (_, _, text) in enumerate(chunks):
        for scale in (1.0, 1.15):
            stroked, plain = tmp_path / f"s{index}-{scale}.png", tmp_path / f"p{index}-{scale}.png"
            style.chunk_png(text, stroked, scale)
            bare.chunk_png(text, plain, scale)
            with Image.open(stroked) as a, Image.open(plain) as b:
                gaps = _gaps(np.asarray(b.getchannel("A")), np.asarray(a.getchannel("A")), caption.scaled(scale).stroke)
            assert gaps == 0, (text, scale)


def test_outline_keeps_glyph_fill_on_top():
    """테두리는 줄 전체를 먼저, 글자는 그 위에: 테두리 없이 그린 글자 자리는 그대로 글자 색이다."""
    _font_or_skip()
    face = richtext.Face(richtext.display_font(), 84, richtext.strong_font())
    text = "아주 얇게 입히는 ==증착=="
    yellow = (255, 214, 0, 255)

    def rgba(stroke: int) -> np.ndarray:
        layer = Image.new("RGBA", (int(face.width(text)) + 80, 180), (0, 0, 0, 0))
        richtext.draw_line(ImageDraw.Draw(layer), 40, 30, text, face, fill=WHITE, accent=yellow, stroke=stroke,
                           align="left")
        return np.asarray(layer)

    plain, stroked = rgba(0), rgba(9)
    solid = plain[:, :, 3] == 255
    assert solid.any()
    assert (stroked[solid] == plain[solid]).all()


def test_semi_transparent_outline_still_drawn():
    """반투명 테두리(자막 모양 중 일부)도 같은 길로 그린다: 글자 둘레에 테두리 색이 있다."""
    _font_or_skip()
    face = richtext.Face(richtext.strong_font(), 60)
    ink = richtext.Ink("strong", 60, 40, WHITE, stroke=6, stroke_fill=(0, 0, 0, 128))
    layer = Image.new("RGBA", (900, 200), (0, 0, 0, 0))
    richtext.paint_block(layer, ["아주 얇게"], face, 450, 40, ink)
    alpha = np.asarray(layer)[:, :, 3]
    assert (alpha == 128).sum() > 500  # 테두리만 있는 자리
    assert (alpha == 255).sum() > 500  # 글자


# ---------- 이슈 #108: 카드·표지·클립 끝 카드도 직접 그린 테두리 ----------

def _stroked_alpha(face: richtext.Face, text: str, stroke: int, anchor: str = "mt") -> np.ndarray:
    from app import drawing
    layer = Image.new("RGBA", (int(face.width(text)) + 80, face.size * 2), (0, 0, 0, 0))
    drawing.stroked_text(ImageDraw.Draw(layer), (40 + face.width(text) / 2, face.size * 0.3), text, face.main,
                         fill=WHITE, stroke_width=stroke, stroke_fill=BLACK, anchor=anchor)
    return np.asarray(layer)[:, :, 3]


def test_shared_stroked_text_has_no_gaps():
    """drawing.stroked_text(카드 번호·표지 제목·끝 카드가 쓴다)는 자막 글꼴마다 테두리가 빠짐없다."""
    _font_or_skip()
    for path in _fonts():
        face = richtext.Face(path, 84, richtext.strong_font())
        fill = _stroked_alpha(face, PLAIN, 0)
        assert _gaps(fill, _stroked_alpha(face, PLAIN, 9), 9) == 0, path


def test_no_pillow_stroke_width_left_in_renderers():
    """그리는 코드에 Pillow draw.text(..., stroke_width=...)가 남아 있지 않다(drawing.stroked_text를 쓴다)."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for rel in ("clips/render.py", "cards/block.py", "cards/magazine.py", "cover.py"):
        text = (root / rel).read_text(encoding="utf-8")
        assert not re.search(r"\.text\([^)]*stroke_width", text, re.S), rel


def test_cover_draw_lines_stroke_has_no_gaps():
    """표지 스티커형이 쓰는 _draw_lines(stroke_width=...)도 빠짐없다."""
    _font_or_skip()
    from app import cover
    face = richtext.Face(richtext.display_font(), 84, richtext.strong_font())

    def alpha(stroke):
        layer = Image.new("RGBA", (int(face.width(PLAIN)) + 80, face.size * 2), (0, 0, 0, 0))
        kw = {"stroke_width": stroke, "stroke_fill": BLACK} if stroke else {}
        cover._draw_lines(ImageDraw.Draw(layer), layer.width / 2, face.size * 0.3, [PLAIN], face.main, fill=WHITE, **kw)
        return np.asarray(layer)[:, :, 3]

    assert _gaps(alpha(0), alpha(9), 9) == 0
