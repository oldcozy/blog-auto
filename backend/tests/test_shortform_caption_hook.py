"""이슈 #137: 작아지는 자막, 첫 장면 규칙. 카드 글 겹침은 test_shortform_card_polish.py."""

import pytest

from app.ai import shortform as writer
from app.clips import richtext, style_explain
from app.shortform import render as sf_render

SENTENCES = (
    "그래서 주유하는 동안엔 / 감지 구멍으로 공기가 계속 빨려 들어가요.",
    "그런데 연료가 차올라 이 구멍을 덮으면 / 공기가 들어갈 길이 막히거든요.",
)
SECONDS = (3.0, 3.4, 3.8, 4.2, 4.6, 4.9)


def _drawn_sizes(monkeypatch, tmp_path, chunks) -> list[int]:
    """자막 조각을 실제로 그릴 때 쓴 글자 크기."""
    sizes = []
    real = richtext.paint_block

    def record(layer, lines, face, *args, **kwargs):
        sizes.append(face.size)
        return real(layer, lines, face, *args, **kwargs)

    monkeypatch.setattr(richtext, "paint_block", record)
    style = style_explain.ExplainStyle(sf_render.look())
    for index, (_, _, text) in enumerate(chunks):
        style.chunk_png(text, tmp_path / f"{index}.png")
    return sizes


def _words(chunks) -> list[str]:
    return " ".join(text for _, _, text in chunks).split()


@pytest.mark.parametrize("seconds", SECONDS)
@pytest.mark.parametrize("sentence", SENTENCES)
def test_captions_stay_one_size_and_readable(monkeypatch, tmp_path, sentence, seconds):
    lined = style_explain.line_text(sentence, style_explain.pieces_for(seconds))
    chunks = style_explain.hold(style_explain.timed_lines(lined, seconds))
    normal = style_explain.ExplainStyle(sf_render.look()).cap.caption.size
    sizes = _drawn_sizes(monkeypatch, tmp_path, chunks)
    assert len(sizes) == len(chunks) >= 2 and min(sizes) >= normal * 0.85
    assert all(end - start >= style_explain.CAPTION_FLOOR - 1e-6 for start, end, _ in chunks)
    assert _words(chunks) == [word for word in sentence.split() if word != "/"]  # 낱말이 버려지지 않는다


def test_hold_moves_the_boundary_instead_of_merging_within_voice_shift():
    a, b = "그런데 연료가 차올라 이 구멍을 덮으면", "공기가 들어갈 길이 막히거든요."
    held = style_explain.hold([(0.1, 1.0, a), (1.0, 2.9, b)], shift=style_explain.VOICE_SHIFT)
    assert held == [(0.1, 1.3, a), (1.3, 2.9, b)]


def test_hold_allows_one_second_when_merging_would_shrink():
    a, b = "그런데 연료가 차올라 이 구멍을 덮으면", "공기가 들어갈 길이 막히거든요."
    assert not style_explain.caption_fits(f"{a} {b}")
    held = style_explain.hold([(0.1, 0.9, a), (0.9, 2.3, b)], shift=style_explain.VOICE_SHIFT)
    assert held == [(0.1, 1.1, a), (1.1, 2.3, b)]


def test_hold_never_moves_a_boundary_more_than_voice_shift_and_merges_if_it_fits():
    chunks = [(0.1, 0.4, "그래서"), (0.4, 3.0, "감지 구멍으로 공기가")]
    assert style_explain.hold(chunks, shift=style_explain.VOICE_SHIFT) == [(0.1, 3.0, "그래서 감지 구멍으로 공기가")]


def test_first_scene_rule_is_in_both_prompts():
    research = writer.fake_research("주유기")
    script = writer.build_script_prompt("주유기", "주유기는 어떻게 멈출까", "why", research, 14, 16)
    plan = writer.build_shot_plan_prompt("주유기", "제목", [{"n": 1, "text": "글", "visual": {"kind": "card"}}])
    for prompt in (script, plan):
        assert writer.FIRST_SCENE_RULE in prompt
        for word in ("잘린 단면", "극접사", "답을 다 알려 주지는", "구도·거리", "전경이나 제품 사진", "과장"):
            assert word in prompt
    assert "짧은 질문이나 뜻밖의 사실" not in script and "visual.label" in script  # 첫마디 규칙은 이야기 규칙으로(#142)
    opening = writer.build_script_prompt("주유기", "제목", "why", research, 14, 16, {"opening": "알고 계셨나요"})
    assert '첫마디는 이미 정해졌습니다. 정확히 "알고 계셨나요"입니다' in opening


def test_script_keeps_card_label():
    data = {"scenes": [{"text": f"장면 {i}입니다.", "visual": {"kind": "card", "label": "영국 LP" if i == 1 else ""}}
                       for i in range(1, 5)]}
    scenes = writer.fit_scenes(data, set(), 16)
    assert scenes[0]["visual"]["label"] == "영국 LP" and "label" not in scenes[1]["visual"]


def test_hold_fixes_other_short_pieces_when_one_cannot_be_fixed():
    a, b = "그런데 연료가 차올라 이 구멍을 덮으면", "공기가 들어갈 길이 막히거든요."
    c, d = "감지 구멍으로 공기가 계속 빨려", "들어가면서 기름이 넘치게 돼요."
    held = style_explain.hold([(0.0, 0.15, a), (0.15, 2.0, b), (2.0, 2.95, c), (2.95, 5.5, d)],
                              shift=style_explain.VOICE_SHIFT)
    assert [text for _, _, text in held] == [a, b, c, d]
    assert all(end - start >= style_explain.CAPTION_LEAST - 1e-6 for start, end, text in held if text != a)


def test_many_marked_words_in_a_row_do_not_shrink_captions():
    text = "==나사라자하라구== ==타으기바아공파면== ==가공으차아공나=="
    pieces = style_explain.line_text(text).split(" / ")
    assert len(pieces) >= 2 and all(style_explain.caption_fits(piece) for piece in pieces)
    assert " ".join(pieces) == text
