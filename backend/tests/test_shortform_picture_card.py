"""숏폼 그림 카드(이슈 #114): 글자 카드 장면도 Codex 그림을 배경으로(살짝 어둡게, 확대·이동 그대로), 그 위에 큰 숫자
(흰 글씨 + 검은 테두리)와 짧은 설명 한 줄. 그림이 없거나 열리지 않으면 예전 검은 바탕 카드.

바깥 AI는 부르지 않는다(그림은 시험이 만든 파일).
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app import models
from app.clips import render as clip_render
from app.clips import style_explain
from app.config import get_settings
from app.shortform import cards, jobs
from app.shortform import render as sf_render

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
TEXT = cards.CardText("18년", "LP가 다시 팔린 기간")


def _font_or_skip():
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _stripes(path: Path, size=(1024, 1792)) -> Path:
    """확대·이동이 눈에 띄는 배경(가는 세로 줄무늬 + 가로 띠)."""
    image = Image.new("RGB", size, (200, 170, 120))
    draw = ImageDraw.Draw(image)
    for x in range(0, size[0], 12):
        draw.rectangle((x, 0, x + 5, size[1]), fill=(40, 70, 110))
    for y in range(0, size[1], 160):
        draw.rectangle((0, y, size[0], y + 30), fill=(150, 40, 40))
    image.save(path)
    return path


def _sf_folder(shortform_id: int) -> Path:
    folder = jobs.shortform_dir(shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _relative(path: Path) -> str:
    return path.relative_to(Path(get_settings().upload_dir)).as_posix()


# ---------- 글자 층·카드 그림 ----------

def test_number_stroke_never_breaks():
    """큰 숫자·작은 글자의 흰 글씨가 투명한 바깥에 바로 닿는 곳이 하나도 없다(테두리 빠짐 0)."""
    _font_or_skip()
    for text in (TEXT, cards.CardText("1,200m"), cards.CardText("약 30~40%", "산소를 막는 정도"), cards.CardText("140℃", "")):
        layer = cards.text_layer(text)
        assert layer.size == (1080, 1920) and layer.mode == "RGBA"
        pixels = layer.load()
        white = 0
        broken = 0
        for y in range(1, layer.height - 1):
            for x in range(1, layer.width - 1):
                r, g, b, a = pixels[x, y]
                if a < 250 or min(r, g, b) < 245:
                    continue
                white += 1
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if pixels[x + dx, y + dy][3] < 128:
                        broken += 1
        assert white > 2000, text  # 글자가 실제로 그려졌다
        assert broken == 0, text


def test_text_layer_stays_above_caption_band():
    """글자는 자막 띠(55~60% 높이)와 겹치지 않는다: 띠 위쪽 여유(BAND_TOP)부터 아래는 투명."""
    _font_or_skip()
    layer = cards.text_layer(cards.CardText("1,234,567년", "아주 긴 설명이 들어가도 한 줄로만 들어가고 자막 띠로 내려가지 않아요"))
    alpha = layer.getchannel("A")
    assert alpha.crop((0, style_explain.BAND_TOP, 1080, 1920)).getbbox() is None
    top = alpha.getbbox()
    assert top is not None and top[1] >= round(1920 * 0.15)


def test_save_with_background_uses_darkened_picture_and_falls_back(tmp_path):
    _font_or_skip()
    background = tmp_path / "bg.png"
    Image.new("RGB", (900, 1600), (200, 200, 200)).save(background)
    on_picture = cards.save(TEXT, tmp_path / "pic.png", background)
    corner = Image.open(on_picture).convert("RGB").getpixel((20, 1900))
    assert all(abs(c - round(200 * cards.DIM)) <= 3 for c in corner)  # 그림이 배경(살짝 어둡게)
    plain = cards.save(TEXT, tmp_path / "plain.png")
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not a picture")
    fallback = cards.save(TEXT, tmp_path / "fallback.png", broken)  # 열 수 없는 그림: 검은 바탕 카드
    missing = cards.save(TEXT, tmp_path / "missing.png", tmp_path / "none.png")
    assert fallback.read_bytes() == plain.read_bytes() == missing.read_bytes()
    assert Image.open(plain).convert("RGB").getpixel((20, 1900))[0] < 40


# ---------- 영상 만들기 입력 ----------

def _card_job(shortform_id: int, background: str, path: str = "") -> jobs.RenderJob:
    scenes = [{"n": 1, "text": "LP는 ==18년== 동안 다시 팔렸어요", "seconds": 2.5, "visual": {"kind": "card"}}]
    visuals = {1: jobs.Visual(models.SF_ASSET_CARD, path, 0.0, background, (TEXT.main, TEXT.sub))}
    return jobs.RenderJob(shortform_id, scenes, visuals, "", None)


def test_picture_card_moves_background_and_keeps_text_layer(tmp_path):
    """그림 카드: 어둡게 한 배경은 다른 그림처럼 확대·이동(카드 이름이 아님), 글자 층은 장면 순번 자리에 따로."""
    _font_or_skip()
    folder = _sf_folder(9601)
    background = _stripes(folder / "scene-1-9-bg.png")
    work = tmp_path / "work"
    (item,) = sf_render.scene_inputs(_card_job(9601, _relative(background)), work, 0.0)
    assert item.photo == work / "sf-cardbg-1.png" and not style_explain.is_card(item.photo, work)
    assert Image.open(item.photo).size == (1080, 1920)
    layer = style_explain.card_text_path(work, 0)
    assert layer.is_file() and Image.open(layer).mode == "RGBA"
    style = style_explain.ExplainStyle(sf_render.look())
    job = clip_render.SceneJob(index=0, count=1, scene=item, photo=item.photo, start=0.0, total=item.seconds, workdir=work)
    cmd = style.segment("ffmpeg", job)
    assert str(layer) in cmd  # 글자 층을 입력으로 얹는다
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "zoompan" in graph and "overlay=0:0" in graph  # 배경은 움직이고 글자는 제자리


def test_picture_card_falls_back_to_still_card_without_background(tmp_path):
    """배경 그림 파일이 없으면 예전처럼 카드 그림(visual.path)을 멈춘 그림으로, 글자 층은 두지 않는다."""
    _font_or_skip()
    folder = _sf_folder(9602)
    drawn = cards.save(TEXT, folder / "scene-1-card.png")
    work = tmp_path / "work"
    (item,) = sf_render.scene_inputs(_card_job(9602, "shortforms/9602/gone-bg.png", _relative(drawn)), work, 0.0)
    assert item.photo == style_explain.card_path(work, 1) and style_explain.is_card(item.photo, work)
    assert item.photo.read_bytes() == drawn.read_bytes()
    assert not style_explain.card_text_path(work, 0).exists()
    broken = folder / "broken-bg.png"
    broken.write_bytes(b"not a picture")  # 열 수 없는 배경도 같은 길로
    (item,) = sf_render.scene_inputs(_card_job(9602, _relative(broken), _relative(drawn)), tmp_path / "work2", 0.0)
    assert style_explain.is_card(item.photo, tmp_path / "work2")
    assert not style_explain.card_text_path(tmp_path / "work2", 0).exists()


def test_render_step_passes_card_text_and_background(monkeypatch):
    """영상 만들기 걸음이 카드 줄의 배경 그림(asset_meta)과 카드 문구(사람이 고친 것)를 Visual에 넘긴다."""
    sf = models.Shortform(id=77, scenes=[{"n": 1, "text": "글 ==18년==", "visual": {"kind": "card"}}], options={},
                          research={}, voice_path="", voice_words=None)
    card = models.ShortformAsset(id=5, scene_no=1, kind=models.SF_ASSET_CARD, status=models.SF_ASSET_DONE,
                                 path="shortforms/77/card.png", prompt="18년\nLP가 다시 팔린 기간", seconds=0.0)
    sf.assets = [card]
    jobs.set_card_background(sf, 5, "shortforms/77/scene-1-5-bg.png")
    assert jobs.card_background(sf, card) == "shortforms/77/scene-1-5-bg.png"

    class _Session:
        def commit(self):
            pass

    data = jobs.RenderStep().prepare(_Session(), sf)
    visual = data.visuals[1]
    assert visual.background == "shortforms/77/scene-1-5-bg.png" and visual.card == ("18년", "LP가 다시 팔린 기간")


# ---------- 실제 영상(ffmpeg) ----------

def _frame(video: Path, at: float, out: Path) -> Image.Image:
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{at:.3f}", "-i", str(video),
                    "-frames:v", "1", str(out)], check=True)
    return Image.open(out).convert("RGB")


def _white(image: Image.Image, box) -> set[tuple[int, int]]:
    region = image.crop(box)
    pixels = region.load()
    return {(x, y) for y in range(0, region.height, 2) for x in range(0, region.width, 2) if min(pixels[x, y]) > 235}


@needs_ffmpeg
def test_real_picture_card_render_number_stays_while_background_moves(tmp_path):
    _font_or_skip()
    folder = _sf_folder(9603)
    background = _stripes(folder / "scene-1-3-bg.png")
    data = _card_job(9603, _relative(background))
    path, seconds = jobs.render_video(data)
    video = Path(get_settings().upload_dir) / path
    # 마지막 장면은 끝 0.4초에 어두워지므로(END_FADE) 그 전 프레임끼리 본다
    early, late = _frame(video, 0.2, tmp_path / "a.png"), _frame(video, 1.9, tmp_path / "b.png")
    number_box = (0, round(1920 * 0.18), 1080, round(1920 * 0.40))
    a, b = _white(early, number_box), _white(late, number_box)
    assert len(a) > 300  # 큰 숫자가 보인다(흰 글씨)
    assert len(a & b) / len(a | b) > 0.85  # 글자는 제자리
    strip = (0, 1350, 1080, 1700)  # 글자·자막이 없는 아래쪽 배경
    diff = sum(abs(x - y) for x, y in zip(early.crop(strip).tobytes(), late.crop(strip).tobytes()))
    assert diff / (1080 * 350 * 3) > 3  # 배경은 확대·이동으로 바뀐다
    bright = early.crop(strip).resize((1, 1)).getpixel((0, 0))
    assert max(bright) < 200  # 배경을 살짝 어둡게(원래 밝은 줄 200)
