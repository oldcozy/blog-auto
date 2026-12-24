"""숏폼 강조 글자 색(이슈 #120): 장면마다 색 이름(scene["accent"]), AI 값 저장·모르는 값, 예전 편 낱말 규칙, 렌더에서 실제 색,
글자 카드 막대 색, 사용자가 바꾸기, 뮤즈 피드·클립이 그대로인지. 바깥 AI·영상 API는 부르지 않는다."""

import json
from pathlib import Path

import pytest
from PIL import Image

from app import models, muse_spec
from app.ai import shortform as writer
from app.clips import captions
from app.clips import render as clip_render
from app.clips import style_explain
from app.shortform import accent, cards, jobs
from app.shortform import render as sf_render
from tests.test_shortform_assets import (  # noqa: F401  (픽스처·도우미 재사용)
    _act, _get, _live, _run, _set, _shortform_env, _voice_wait, client,
)

WATER, KEY = accent.rgb("water"), accent.rgb("key")


def _font_or_skip():
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _has_color(image: Image.Image, rgb, tol=6) -> bool:
    return any(a > 200 and all(abs(c - t) <= tol for c, t in zip(px[:3], rgb)) for px in image.getdata() for a in [px[3]])


# ---------- 팔레트·값 다듬기 ----------

def test_palette_is_the_six_fixed_colors():
    assert accent.NAMES == ("key", "water", "heat", "nature", "warn", "tech")
    assert [accent.rgb(n) for n in accent.NAMES] == [
        (255, 214, 10), (110, 205, 255), (255, 150, 60), (170, 230, 110), (255, 120, 105), (120, 235, 200)]
    assert accent.rgba("water") == (110, 205, 255, 255)
    assert accent.rgb("모름") == accent.rgb(None) == KEY  # 모르는 이름은 key


def test_unknown_and_empty_values_are_filled_by_code():
    assert accent.clean(" Water ") == "water" and accent.clean("보라") == "" and accent.clean(None) == ""
    assert accent.resolve("heat", "물이 흘러요") == "heat"  # AI 값이 있으면 그대로
    assert accent.resolve("보라", "==얼음==이 녹아요") == "water"  # 모르는 값은 낱말 규칙
    assert accent.resolve("", "그냥 글이에요") == "key"


# ---------- AI 값 저장 ----------

def _answer(texts, accents):
    scenes = [{"text": t, "claim_ids": [], "names": [], "accent": a, "visual": {"kind": "card", "shot": "", "setting": "x", "action": "y"}}
              for t, a in zip(texts, accents)]
    return {"visual_style": "s", "scenes": scenes}


def test_script_keeps_ai_accent_and_fills_unknown_ones():
    texts = ["처음이에요.", "얼음이 ==물==에 떠요.", "그래서 ==1973년==이에요.", "끝이에요."]
    scenes = writer.fit_scenes(_answer(texts, ["tech", "보라", None, "warn"]), set(), 16)
    assert [s["accent"] for s in scenes] == ["tech", "water", "key", "warn"]  # 모르는 값·빈 값은 코드가 메운다
    assert all(s["accent"] in accent.NAMES for s in scenes)


def test_split_scene_pieces_share_the_scene_color():
    long = "그래서 ==물==이 아주 천천히 흘러서 바다까지 닿는데 그 길이가 정말 길고 오래 걸린답니다. 그래도 끝까지 갑니다."
    scenes = writer.fit_scenes(_answer(["처음이에요.", long, "끝이에요."], ["key", "heat", "key"]), set(), 16)
    assert {s["accent"] for s in scenes if "물" in s["text"] or "갑니다" in s["text"]} == {"heat"}


def test_prompt_lists_palette_and_answer_shape():
    prompt = writer.build_script_prompt("육교", "제목", "why", {"claims": []}, 12, 16, {})
    assert '"accent"' in prompt and "같은 색이 세 장면 넘게" in prompt
    assert all(name in prompt for name in accent.NAMES)


def test_fake_script_gets_accent_from_words():
    data = json.loads(writer.fake_script("육교", {"claims": []}))
    scenes = writer.fit_scenes(data, set(), 16)
    assert all(s["accent"] in accent.NAMES for s in scenes)


# ---------- 예전 편: 낱말 규칙 ----------

@pytest.mark.parametrize("text, expected", [
    ("얼음이 ==물==에 뜨는 이유", "water"),
    ("==뜨거운== 불꽃이 튀어요", "heat"),
    ("==흙==과 식물이 자라요", "nature"),
    ("==위험==한 사고가 났어요", "warn"),
    ("전기 모터가 돌아가요", "tech"),
    ("동물과 건물과 식당이에요", "key"),  # 동물·건물의 '물'은 물이 아니다
    ("==1973년==에 처음 나왔어요", "key"),
    ("그냥 평범한 문장이에요", "key"),
])
def test_old_scenes_get_a_color_from_words(text, expected):
    assert accent.guess(text) == expected
    assert accent.of_scene({"text": text}) == expected


def test_marked_word_beats_rest_of_scene():
    assert accent.guess("전기와 기계가 ==불꽃==을 만들어요") == "heat"


def test_display_fills_old_scenes_without_saving():
    scenes = [{"n": 1, "text": "==얼음==이에요"}, {"n": 2, "text": "그래요", "accent": "tech"}]
    shown = accent.with_accents(scenes)
    assert [s["accent"] for s in shown] == ["water", "tech"] and "accent" not in scenes[0]


# ---------- 렌더: 실제 자막 색 ----------

def _chunk(tmp_path, text, color):
    style = style_explain.ExplainStyle(sf_render.look())
    style.accent = color
    out = tmp_path / "c.png"
    style.chunk_png(text, out)
    return Image.open(out).convert("RGBA")


def test_caption_accent_word_uses_scene_color(tmp_path):
    _font_or_skip()
    water = _chunk(tmp_path, "얼음은 ==물==이에요", accent.rgba("water"))
    assert _has_color(water, WATER) and not _has_color(water, KEY)
    for name in accent.NAMES:  # 여섯 색 모두 실제로 그려진다
        assert _has_color(_chunk(tmp_path, "이건 ==핵심==이에요", accent.rgba(name)), accent.rgb(name)), name


def test_caption_without_accent_keeps_old_yellow(tmp_path):
    _font_or_skip()
    assert _has_color(_chunk(tmp_path, "이건 ==핵심==이에요", None), captions.YELLOW[:3])


def test_one_scene_has_one_color(tmp_path):
    _font_or_skip()
    image = _chunk(tmp_path, "==물==과 ==얼음==", accent.rgba("heat"))
    assert _has_color(image, accent.rgb("heat")) and not _has_color(image, WATER) and not _has_color(image, KEY)


def test_segment_takes_color_from_the_scene(tmp_path):
    _font_or_skip()
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1620, 2880), "teal").save(photo)
    style = style_explain.ExplainStyle(sf_render.look())
    scene = clip_render.SceneInput(photo=photo, text="==물==", seconds=2.0, chunks=((0.1, 1.9, "==물=="),),
                                   accent=accent.rgba("water"))
    job = clip_render.SceneJob(index=0, count=1, scene=scene, photo=photo, start=0.0, total=2.0, workdir=tmp_path)
    style.segment("ffmpeg", job)
    assert style.accent == accent.rgba("water")
    assert _has_color(Image.open(tmp_path / "chunk-0-1-1.png").convert("RGBA"), WATER)


def test_scene_inputs_carry_the_scene_accent(tmp_path):
    _font_or_skip()
    scenes = [{"n": 1, "text": "==얼음==이에요", "seconds": 2.0, "visual": {"kind": "card"}},
              {"n": 2, "text": "==불꽃==이에요", "seconds": 2.0, "accent": "tech", "visual": {"kind": "card"}}]
    visuals = {n: jobs.Visual(models.SF_ASSET_CARD, "", 0.0) for n in (1, 2)}
    first, second = sf_render.scene_inputs(jobs.RenderJob(9120, scenes, visuals, "", None), tmp_path / "w", 0.0)
    assert first.accent == accent.rgba("water")  # 저장값 없음 → 낱말 규칙
    assert second.accent == accent.rgba("tech")  # 저장값 우선


# ---------- 글자 카드 막대 ----------

def _bar_rows(image: Image.Image, rgb) -> int:
    px = image.convert("RGB").load()
    x = image.width // 2
    return sum(1 for y in range(image.height) if all(abs(c - t) <= 3 for c, t in zip(px[x, y], rgb)))


def test_card_bar_follows_scene_color():
    _font_or_skip()
    text = cards.card_text({"n": 1, "text": "==얼음==이에요", "claim_ids": []}, None)
    assert text.accent == "water" and "water" not in text.as_prompt()  # 문구(prompt)에는 색이 들어가지 않는다
    assert _bar_rows(cards.render(text), WATER) >= 10
    plain = cards.card_text({"n": 1, "text": "==얼음==이에요", "accent": "heat"}, None, "직접 쓴 글\n설명")
    assert plain.accent == "heat" and plain.main == "직접 쓴 글"
    assert _bar_rows(cards.render(plain), accent.rgb("heat")) >= 10 and _bar_rows(cards.render(plain), WATER) == 0
    assert _bar_rows(cards.render(cards.CardText("1973")), KEY) >= 10  # 색 이름이 없으면 key


# ---------- 사용자가 바꾸기 ----------

def _scene_accent(sf: dict, n: int) -> str:
    return next(s for s in sf["scenes"] if s["n"] == n)["accent"]


def test_user_changes_color_in_voice_wait_keeps_everything_else(client):
    _font_or_skip()
    sf = _voice_wait(client)
    assert len(sf["accents"]) == 6 and sf["accents"][1]["name"] == "water" and sf["accents"][1]["rgb"] == list(WATER)
    after = _act(client, sf, "scenes/1/accent", accent="warn")
    assert _scene_accent(after, 1) == "warn" and after["status"] == models.SF_VOICE_WAIT
    assert after["updated_at"] != sf["updated_at"]
    assert _scene_accent(after, 2) == _scene_accent(sf, 2)  # 다른 장면은 그대로
    again = _act(client, after, "scenes/1/accent", accent="warn")  # 같은 색 다시: 그대로
    assert _scene_accent(again, 1) == "warn"


def _asset_path(asset_id: int) -> str:
    from app.db import SessionLocal

    with SessionLocal() as session:
        return session.get(models.ShortformAsset, asset_id).path


def test_card_is_redrawn_with_new_bar_color(client):
    _font_or_skip()
    from app.config import get_settings

    sf = _voice_wait(client)
    n = next(s["n"] for s in sf["scenes"])
    old_path = Path(get_settings().upload_dir) / _asset_path(_live(sf, n)["id"])
    assert old_path.is_file()
    sf = _act(client, sf, f"scenes/{n}/accent", accent="tech")
    new_path = Path(get_settings().upload_dir) / _asset_path(_live(sf, n)["id"])
    assert new_path != old_path and new_path.is_file() and not old_path.exists()
    assert _bar_rows(Image.open(new_path), accent.rgb("tech")) >= 10


def test_change_in_final_review_goes_back_and_keeps_voice(client, monkeypatch):
    sf = _voice_wait(client)
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    monkeypatch.setattr(jobs, "render_video", lambda data: ("shortforms/x/video.mp4", 30.0))
    sf = _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    sf = _get(client, sf["id"])
    assert sf["has_video"]
    sf = _act(client, sf, "scenes/1/accent", accent="nature")
    assert sf["status"] == models.SF_VOICE_WAIT and sf["final_approved_at"] is None  # 영상을 다시 만들어야 한다
    assert sf["script_approved_at"] and sf["old_video"] and sf["error"] == ""  # 예전 영상은 새것이 나올 때까지 둔다(#145)
    from app.db import SessionLocal

    with SessionLocal() as session:
        assert session.get(models.Shortform, sf["id"]).voice_path == "shortforms/x/voice.m4a"  # 목소리는 버리지 않는다
    assert _scene_accent(sf, 1) == "nature"


def test_change_in_script_review_and_bad_requests(client):
    created = client.post("/api/shortforms", json={"seed": "육교"}).json()
    assert _run(created["id"]) == models.SF_SCRIPT_REVIEW
    sf = _get(client, created["id"])
    after = _act(client, sf, "scenes/1/accent", accent="heat")
    assert after["status"] == models.SF_SCRIPT_REVIEW and _scene_accent(after, 1) == "heat"
    assert "모르는 색" in _act(client, after, "scenes/1/accent", 422, accent="보라")["detail"]
    _act(client, after, "scenes/99/accent", 404, accent="heat")
    stale = {**after, "updated_at": sf["updated_at"]}
    _act(client, stale, "scenes/1/accent", 409, accent="tech")  # 덮어쓰기 방지


def test_approved_shortform_color_is_locked(client, monkeypatch):
    sf = _voice_wait(client)
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    monkeypatch.setattr(jobs, "render_video", lambda data: ("shortforms/x/video.mp4", 30.0))
    sf = _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    sf = _act(client, _get(client, sf["id"]), "approve-final")
    assert "완성된" in _act(client, sf, "scenes/1/accent", 409, accent="tech")["detail"]


def test_text_edit_keeps_chosen_color(client):
    created = client.post("/api/shortforms", json={"seed": "육교"}).json()
    assert _run(created["id"]) == models.SF_SCRIPT_REVIEW
    sf = _act(client, _get(client, created["id"]), "scenes/1/accent", accent="warn")
    sf = _act(client, sf, "scenes/1/text", text="고친 글이에요 ==핵심==")
    assert _scene_accent(sf, 1) == "warn"


# ---------- 다른 곳은 그대로 ----------

def test_muse_feed_scenes_ignore_accent():
    base = [{"n": 1, "text": "바나나는 / ==베리==예요", "seconds": 2.5}, {"n": 2, "text": "딸기예요", "seconds": 3.0}]
    colored = [{**s, "accent": "heat"} for s in base]
    assert muse_spec._voice_scenes(base, "없음") == muse_spec._voice_scenes(colored, "없음")


def test_clip_captions_keep_their_color():
    assert captions.YELLOW == (255, 214, 0, 255)  # 클립 자막 색은 이슈 #120 전 그대로
    assert style_explain.ExplainStyle(sf_render.look()).accent is None
    assert clip_render.SceneInput(photo=Path("x"), text="t", seconds=1.0).accent is None


def test_marked_text_itself_is_not_changed_by_accent():
    scene = {"n": 1, "text": "얼음이 ==물==에 / 떠요", "accent": "water"}
    assert accent.with_accents([scene])[0]["text"] == scene["text"]
    assert accent.set_scene_accent.__doc__  # 색만 바꾼다(글자는 review.edit_scene_text만)
