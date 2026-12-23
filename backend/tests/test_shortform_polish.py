"""숏폼 첫 편 다듬기(이슈 #94): 글꼴에 없는 글자 바꾸기, 한 줄 자막 그림, 그림 지시문(실제 모양·한국 맥락)."""

import logging

import pytest
from PIL import Image

from app.ai import shortform as writer
from app.clips import render as clip_render
from app.clips import richtext
from app.clips import style_explain
from app.shortform import cards, glyphs, jobs, providers
from app.shortform import render as sf_render


def _font_or_skip():
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _caption_fonts() -> tuple[str, ...]:
    return glyphs.ink_fonts(style_explain.caption_look(sf_render.look()).caption)


# ---------- 글자(이슈 #94 2) ----------

def test_substitute_replaces_symbols_bold_fonts_lack():
    assert glyphs.substitute("140~160℃에서") == "140~160도에서"
    assert glyphs.substitute("30°C · 5㎏ — 약…") == "30도 · 5kg - 약..."
    assert glyphs.substitute("3～6%") == "3~6%"


def test_safe_drops_characters_no_font_has_and_widens_tilde():
    _font_or_skip()
    fonts = _caption_fonts()
    assert glyphs.safe("가🔥나", fonts) == "가나"  # 빈 네모로 그리지 않는다
    assert glyphs.missing("가🔥나", fonts) == ["🔥"]
    assert glyphs.safe("3~6%", fonts, wide_tilde=True) == f"3{glyphs.WIDE_TILDE}6%"  # 테두리 자막: 숫자와 붙지 않게
    assert glyphs.safe("3~6%", fonts) == "3~6%"  # 테두리 없는 글자는 그대로
    assert glyphs.safe("좋아요~", fonts, wide_tilde=True) == "좋아요~"  # 글자 사이가 아닌 물결은 그대로
    for text in ("140~160℃ PET 필름 3~6%", "약 30~40% · 1,200m"):
        assert glyphs.missing(glyphs.safe(text, fonts, True), fonts) == []


def test_caption_png_draws_substituted_text(tmp_path):
    _font_or_skip()
    style = style_explain.ExplainStyle(sf_render.look())
    style.chunk_png("140~160℃에서", tmp_path / "a.png")
    style.chunk_png(f"140{glyphs.WIDE_TILDE}160도에서", tmp_path / "b.png")
    assert (tmp_path / "a.png").read_bytes() == (tmp_path / "b.png").read_bytes()


def test_caption_half_sentence_stays_on_one_line(tmp_path):
    """반 문장 자막은 조금 줄여서라도 한 줄로(두 줄은 한 줄에 정말 안 들어갈 때만)."""
    _font_or_skip()
    style = style_explain.ExplainStyle(sf_render.look())
    ink = style.cap.caption

    def height(text: str) -> int:
        out = tmp_path / "c.png"
        style.chunk_png(text, out)
        with Image.open(out) as image:
            box = image.getchannel("A").getbbox()
        return box[3] - box[1]

    one = height("라면 봉지는 왜 은색일까?")  # 85%까지만 줄인다(이슈 #137): 글꼴이 없는 CI의 대체 글꼴로도 한 줄
    assert one < ink.size * 1.6
    assert height("라면 봉지는 왜 은색일까요? 빛과 산소를 막으려고 알루미늄을") > one * 1.4  # 너무 길면 두 줄



def test_caption_overflow_logs_dropped_words(tmp_path, caplog):
    """두 줄로도 넘쳐 뒷낱말이 버려지면 로그를 남긴다(PR #97 검토 2). 넘치지 않으면 남기지 않는다."""
    _font_or_skip()
    style = style_explain.ExplainStyle(sf_render.look())
    with caplog.at_level("WARNING", logger="worker"):
        style.chunk_png("라면 봉지는 왜 은색일까요?", tmp_path / "ok.png")
        assert not [r for r in caplog.records if "caption overflow" in r.getMessage()]
        style.chunk_png("라면 봉지는 " * 30 + "마지막낱말", tmp_path / "long.png")  # 짧은 낱말(글꼴이 달라도 한 낱말은 한 줄에 든다)
    dropped = [r.getMessage() for r in caplog.records if "caption overflow" in r.getMessage()]
    assert dropped and "마지막낱말" in dropped[0]

def test_card_with_celsius_keeps_bold_font():
    """℃ 하나 때문에 카드 큰 글자가 가는 글꼴로 바뀌지 않는다(℃ → 도로 바꿔 굵은 글꼴 그대로)."""
    _font_or_skip()
    a = cards.render(cards.CardText("140~160℃", "PET 필름 3~6%"))
    b = cards.render(cards.CardText("140~160도", "PET 필름 3~6%"))
    assert a.tobytes() == b.tobytes()


def test_check_glyphs_logs_characters_drawn_without(caplog):
    _font_or_skip()
    data = jobs.RenderJob(5, [{"n": 1, "text": "온도는 160℃"}, {"n": 2, "text": "불꽃 🔥 조심"}], {}, "", None)
    with caplog.at_level(logging.WARNING, logger="worker"):
        found = sf_render.check_glyphs(data)
    assert found == {2: ["🔥"]}  # ℃는 바꿔 그리니 빠지지 않는다
    assert any("glyphs missing" in record.getMessage() for record in caplog.records)


def test_has_glyph_is_cached():
    _font_or_skip()
    path = richtext.strong_font()
    glyphs._has.cache_clear()
    glyphs.missing("가가가나", (path,))
    assert glyphs._has.cache_info().hits >= 1


# ---------- 그림 지시문(이슈 #94 3) ----------

def test_image_prompt_asks_real_shapes_and_korean_context():
    prompt = providers.build_image_prompt("Instant noodles in a pot", "")
    assert providers.REALISM_RULE in prompt and providers.KOREA_RULE in prompt
    assert "real product photography" in prompt and "South Korea" in prompt and "logos" in prompt
    assert prompt.index("Realism (within the given Style):") < prompt.index("Do not run any commands.")
    assert "follow that instead" in providers.KOREA_RULE  # 다른 나라·맥락이면 그쪽(PR #97 검토 2)


def test_script_prompt_asks_visual_context_from_scene_text():
    prompt = writer.build_script_prompt("라면 봉지", "라면 봉지는 왜 은색일까", "why", {"claims": []}, 14, 16)
    assert "visual_context" in prompt and "Korean" in prompt and "상표" in prompt
    assert '"visual_context": "..."' in prompt


def test_visual_context_goes_into_every_scene_prompt():
    context = "Korean instant ramyeon: red plastic packet with a silver inner lining, a square block of wavy noodles."
    data = {"visual_style": "Real photo.", "visual_context": context,
            "scenes": [{"text": f"장면 {k} 글이에요.", "claim_ids": [], "visual": {"kind": "gen_image", "action": f"Shot {k}"}}
                       for k in range(1, 5)]}
    scenes = writer.fit_scenes(data, set(), 16, image_on=True)
    for scene in scenes:
        assert scene["visual"]["context"] == context
        assert f"Real-world context: {context}" in scene["visual"]["prompt"]
        assert scene["visual"]["prompt"].index("Real-world context") < scene["visual"]["prompt"].index(scene["visual"]["action"])
    plain = writer.fit_scenes({**data, "visual_context": ""}, set(), 16, image_on=True)
    assert "context" not in plain[0]["visual"] and "Real-world context" not in plain[0]["visual"]["prompt"]
