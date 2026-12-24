"""숏폼 자막(이슈 #147): 톡 나타나기(첫 네 프레임 88→97%, 그다음 100%)와 말의 마디로 끊기."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.ai import examples
from app.clips import render as clip_render
from app.clips import style_explain
from app.clips.style_story import CAPTION_BAND
from app.shortform import render as sf_render

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")


@pytest.mark.parametrize("text, wanted", [
    ("압력이 낮아지면 뚜껑이 저절로 열릴 수 있거든요", "압력이 낮아지면 뚜껑이 / 저절로 열릴 수 있거든요"),
    ("이 구멍은 공기를 빨아들이고 / 있어요", "이 구멍은 공기를 / 빨아들이고 있어요"),  # 대본의 끊는 표시가 꼬리만 남겨도
    ("비밀은 노즐 끝에 뚫린 아주 작은 구멍입니다.", "비밀은 노즐 끝에 뚫린 / 아주 작은 구멍입니다."),
    ("뚜껑이 저절로 열릴 만큼 압력이 커지면 물이 넘칩니다", "뚜껑이 저절로 열릴 만큼 / 압력이 커지면 물이 넘칩니다"),
])
def test_lines_break_where_speech_breaks(text, wanted):
    assert style_explain.line_text(text) == wanted


def test_no_line_is_only_a_tail():
    """본보기 대본 전체와 꼬리가 짧은 문장들: "있거든요" 같은 꼬리로 시작하는 줄이 없다. 한 줄 길이 규칙은 그대로."""
    texts = [scene["text"] for scene in examples.built_in()[0].data["scenes"]]
    texts += ["뜨거운 물이 더 빨리 얼 수 있다는 것을 아셨나요", "냉장고는 차가운 공기를 만드는 것이 아니라 열을 밖으로 버리는 기계거든요",
              "그래서 겨울에는 창문에 물방울이 맺혀 있는 것을 자주 볼 수 있습니다"]
    for text in texts:
        lines = style_explain.line_text(text).split(" / ")
        assert " ".join(lines) == text  # 낱말을 잃지 않는다
        for line in lines[1:]:
            assert not style_explain._CLINGS.search(style_explain._bare(line.split()[0])), (text, lines)
        assert all(style_explain.caption_fits(line) for line in lines)


@pytest.mark.parametrize("start, frame", [(0.0, 0), (0.1, 3), (1.267, 39), (1.266, 38), (2.0, 60)])
def test_first_frame_matches_when_the_caption_shows(start, frame):
    assert style_explain.first_frame(start) == frame


def test_strip_grows_in_the_middle(tmp_path):
    caption = Image.new("RGBA", (1080, CAPTION_BAND), (0, 0, 0, 0))
    caption.paste((255, 255, 255, 255), (240, 100, 840, 200))
    caption.save(tmp_path / "c.png")
    strip = Image.open(style_explain.pop_strip(tmp_path / "c.png", tmp_path / "s.png"))
    assert strip.size == (1080, CAPTION_BAND * 5)
    for index, scale in enumerate((*style_explain.POP, 1.0)):
        box = strip.crop((0, CAPTION_BAND * index, 1080, CAPTION_BAND * (index + 1))).getchannel("A").point(lambda a: 255 * (a > 127)).getbbox()
        assert box[2] - box[0] == pytest.approx(600 * scale, abs=3)
        assert (box[0] + box[2]) / 2 == pytest.approx(540, abs=2) and (box[1] + box[3]) / 2 == pytest.approx(150, abs=2)


@needs_ffmpeg
def test_caption_pops_in_the_real_video(tmp_path):
    Image.new("RGB", (1080, 1920), (0, 0, 0)).save(tmp_path / "p.png")
    scene = clip_render.SceneInput(photo=tmp_path / "p.png", text="떨어지고 있거든요", seconds=2.0, chunks=((0.5, 2.0, "떨어지고 있거든요"),))
    try:
        clip_render.render([scene], None, tmp_path / "o.mp4", tmp_path / "w", sf_render.look(), sound="music")
    except clip_render.RenderError as exc:
        if "글꼴" in str(exc):
            pytest.skip(str(exc))
        raise
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(tmp_path / "o.mp4"), "-vf", "select='between(n,13,25)',scale=540:960",
                          "-fps_mode", "passthrough", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 960, 540)
    widths = [np.ptp(np.flatnonzero((frame > 128).any(axis=0))) if (frame > 128).any() else 0 for frame in frames]
    assert widths[:2] == [0, 0]  # 0.5초(15번째 프레임) 전에는 없다
    full = widths[-1]
    assert [round(w / full, 2) for w in widths[2:7]] == pytest.approx([*style_explain.POP, 1.0], abs=0.02)
    assert widths[6:] == pytest.approx([full] * len(widths[6:]), abs=1)


def test_first_caption_is_there_from_the_first_frame():
    """멈춘 첫 화면에도 자막이 있다(이슈 #147): 목소리가 0.2초 뒤에 시작해도 첫 자막은 0초부터."""
    from app.shortform import jobs
    from app.shortform import render as sf_render

    scenes = [{"n": 1, "text": "하나가 있어요"}, {"n": 2, "text": "둘이 있어요"}]
    words = [["하나가", 0.2, 0.8], ["있어요", 0.8, 1.6], ["둘이", 2.4, 3.0], ["있어요", 3.0, 3.8]]
    data = jobs.RenderJob(1, scenes, {}, "voice.m4a", words)
    _, chunks = sf_render.timing(data, 4.0)
    assert chunks[0][0][0] == 0.0 and chunks[0][0][1] > 0.8
