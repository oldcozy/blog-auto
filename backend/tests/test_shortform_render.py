"""숏폼 영상 만들기(이슈 #5): 장면 → SceneInput → clips.render.render(), 새 스타일 explain, 한 줄(반 문장) 자막(이슈 #94),
영상 조각 소리 끄기."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from app import models, muse_spec
from app.ai.base import AIError
from app.clips import media
from app.clips import render as clip_render
from app.clips import scenes as clip_scenes
from app.clips import style_explain
from app.clips.scenes import word_groups
from app.config import get_settings
from app.shortform import jobs
from app.shortform import render as sf_render
from app.shortform import voice as sf_voice

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")


def _font_or_skip():
    try:
        clip_render.drawing.find_font()
    except clip_render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _words(chunk_text: str) -> int:
    return sum(len(group) for group in word_groups(chunk_text))


# ---------- 한 줄(반 문장) 자막(이슈 #94) ----------

def test_line_text_makes_half_sentence_lines():
    """한두 낱말씩 바꾸지 않고 한 줄(반 문장)씩: 문장부호에서 끊고, 긴 것은 LINE_SYLLABLES 안팎으로 고르게."""
    text = "라면 봉지는 왜 은색일까요? 빛과 산소를 막으려고 ==알루미늄==을 입혔거든요."
    pieces = style_explain.line_text(text).split(" / ")
    assert pieces[0] == "라면 봉지는 왜 은색일까요?"  # 문장 끝에서 끊는다
    assert all(_words(piece) >= 2 for piece in pieces)  # 한두 낱말 조각이 아니다
    assert all(style_explain.limits.syllables(piece) <= style_explain.LINE_SYLLABLES for piece in pieces)
    assert "==알루미늄==을" in style_explain.line_text(text)
    assert "==백== ==년==" in style_explain.line_text("이 다리는 사실 ==백 년== 전에 만들어졌어요")  # 두 낱말 핵심어는 붙여 둔다


def test_line_text_keeps_existing_breaks_but_joins_tiny_ones():
    assert style_explain.line_text("왜 그럴까요 / 답은 간단해요") == "왜 그럴까요 / 답은 간단해요"
    assert style_explain.line_text("자 / 이제 / 볼까요") == "자 이제 볼까요"  # 짧은 조각은 한 줄로 합친다
    assert style_explain.line_text("왜 그럴까요 / 답은 간단해요", pieces_max=1) == "왜 그럴까요 답은 간단해요"


def test_hold_keeps_each_caption_at_least_least_seconds():
    chunks = [(0.1, 0.6, "가"), (0.6, 2.0, "나다"), (2.0, 2.5, "라"), (2.5, 4.0, "마바")]
    held = style_explain.hold(chunks)
    assert all(end - start >= style_explain.CAPTION_LEAST - 1e-6 for start, end, _ in held)
    # 한 번 합친 뒤에는 더 합치지 않고 경계를 옮긴다(이슈 #137)
    assert held == [(0.1, 1.6, "가 나다"), (1.6, 2.8, "라"), (2.8, 4.0, "마바")]
    assert style_explain.hold([(0.1, 0.5, "가")]) == [(0.1, 0.5, "가")]  # 하나뿐이면 그대로


def test_regroup_joins_voice_chunks_back_into_lines():
    chunks = [(0.2, 0.5, "물은"), (0.6, 0.8, "왜"), (0.9, 2.2, "아래로 흐를까요")]
    assert style_explain.regroup(chunks, "물은 왜 아래로 흐를까요") == [(0.2, 2.2, "물은 왜 아래로 흐를까요")]
    assert style_explain.regroup(chunks, "물은 왜 / 아래로 흐를까요") == [(0.2, 0.8, "물은 왜"), (0.9, 2.2, "아래로 흐를까요")]
    assert style_explain.regroup(chunks, "다른 글") == chunks  # 낱말 수가 안 맞으면 그대로


def test_timing_without_voice_is_slower_with_line_chunks():
    """목소리 없이: 저장된 seconds(목소리 걸음이 이미 SLOW배로 적음)는 그대로, 저장값이 없을 때만 읽는 속도 × SLOW.
    자막은 한 줄씩이고 한 조각 CAPTION_LEAST초 이상(이슈 #94, PR #97 검토 1: 두 번 곱하지 않는다)."""
    data = jobs.RenderJob(1, [{"n": 1, "text": "물은 왜 아래로 흐를까요? 궁금하지 않나요", "seconds": 3.6},
                              {"n": 2, "text": "==중력== 때문이에요"}], {}, "", None)
    seconds, chunks = sf_render.timing(data, 0.0)
    paced = clip_scenes.pace_seconds("==중력== 때문이에요", 1, 2)
    assert seconds[0] == 3.6 and seconds[1] == pytest.approx(paced * style_explain.SLOW, abs=0.01)
    assert [text for _, _, text in chunks[0]] == ["물은 왜 아래로 흐를까요?", "궁금하지 않나요"]
    for scene_chunks, length in zip(chunks, seconds):
        assert scene_chunks and scene_chunks[-1][1] <= length
        assert all(end - start >= style_explain.CAPTION_LEAST - 1e-6 for start, end, _ in scene_chunks)


def test_timing_without_voice_keeps_video_clip_length():
    """목소리 없이(voice_mode none): 목소리 걸음이 읽는 속도로 seconds를 채워도 영상 조각 장면은 조각 제 길이([메인] 5),
    그림 장면은 저장된 seconds 그대로(SLOW는 목소리 걸음이 이미 곱했다). 조각 길이는 60초 상한."""
    data = jobs.RenderJob(1, [{"n": 1, "text": "짧은 말", "seconds": 1.5}, {"n": 2, "text": "짧은 말", "seconds": 1.5},
                              {"n": 3, "text": "짧은 말", "seconds": 1.5}],
                          {1: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, "x.mp4", 8.0),
                           2: jobs.Visual(models.SF_ASSET_UPLOAD, "x.jpg", 0.0),
                           3: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, "y.mp4", 75.0)}, "", None)
    seconds, chunks = sf_render.timing(data, 0.0)
    assert seconds == [8.0, 1.5, 60.0]
    assert chunks[0][-1][1] <= 8.0


def test_timing_with_voice_follows_word_times():
    scenes = [{"n": 1, "text": "물은 왜 아래로 흐를까요"}, {"n": 2, "text": "중력 때문이에요"}]
    words = [["물은", 0.2, 0.5], ["왜", 0.6, 0.8], ["아래로", 0.9, 1.4], ["흐를까요", 1.5, 2.2],
             ["중력", 2.6, 3.0], ["때문이에요", 3.1, 3.9]]
    data = jobs.RenderJob(1, scenes, {}, "v.m4a", words)
    seconds, chunks = sf_render.timing(data, 4.2)
    # 장면 경계는 목소리 걸음과 같은 shortform.voice.timing 그대로(화면에 보인 장면 길이 = 영상, [메인] 6)
    assert seconds == sf_voice.timing(scenes, words, 4.2).seconds
    assert abs(seconds[0] - (2.6 - 0.08)) < 0.05  # 두 번째 장면은 '중력' 바로 앞에서 바뀐다
    first = chunks[0]
    assert [text for _, _, text in first] == ["물은 왜 아래로 흐를까요"]  # 한 줄로(한두 낱말씩 바꾸지 않는다)
    assert first[0][0] == 0.0  # 영상의 첫 자막만 첫 프레임부터(이슈 #147), 다음 장면부터는 낱말 시각을 따른다
    assert seconds[0] + chunks[1][0][0] == pytest.approx(2.6, abs=0.05)
    for scene_chunks, length in zip(chunks, seconds):
        assert all(end <= length for _, end, _ in scene_chunks)


def test_timing_with_voice_keeps_least_seconds():
    """목소리가 있어도 자막 조각은 CAPTION_LEAST초 이상(짧은 조각은 이웃과 합친다)."""
    scenes = [{"n": 1, "text": "자, 보세요. 물은 왜 아래로 흐를까요"}]
    words = [["자,", 0.1, 0.2], ["보세요.", 0.25, 0.6], ["물은", 0.7, 0.9], ["왜", 0.95, 1.1], ["아래로", 1.2, 1.6],
             ["흐를까요", 1.7, 2.6]]
    seconds, chunks = sf_render.timing(jobs.RenderJob(1, scenes, {}, "v.m4a", words), 2.8)
    # "자, 보세요."는 0.5초뿐이라 다음 줄과 합친다
    assert [(start, text) for start, _, text in chunks[0]] == [(0.0, "자, 보세요. 물은 왜 아래로 흐를까요")]
    assert all(end - start >= style_explain.CAPTION_LEAST - 1e-6 for start, end, _ in chunks[0])


def test_timing_with_voice_keeps_chunks_inside_scene():
    """자막 덩어리는 장면 길이 안으로 자른다(한두 낱말 timing과 장면 경계 timing이 조금 달라도 다음 장면으로 넘치지 않게)."""
    assert sf_render._clip_chunks([(0.1, 0.9, "가"), (0.9, 2.5, "나"), (2.4, 2.6, "다")], 2.0) == [(0.1, 0.9, "가"),
                                                                                                (0.9, 2.0, "나")]


# ---------- 글자 카드 ----------

def test_card_text_prefers_visual_text_then_keywords_then_text():
    assert sf_render.card_text({"text": "a", "visual": {"kind": "card", "text": "1969년"}}) == "1969년"
    assert sf_render.card_text({"text": "높이는 ==300미터== 예요", "visual": {"kind": "card"}}) == "300미터"
    assert sf_render.card_text({"text": "그냥 / 글자", "visual": {"kind": "card"}}) == "그냥 글자"


def test_card_png_is_vertical_and_text_stays_above_caption_band(tmp_path):
    _font_or_skip()
    out = tmp_path / f"{style_explain.CARD_PREFIX}1.png"
    sf_render.draw_card("1969년 처음 열렸어요", out)
    with Image.open(out) as image:
        assert image.size == (1080, 1920)
        gray = image.convert("L")
        band = gray.crop((0, style_explain.CAPTION_CENTER - 150, 1080, style_explain.CAPTION_CENTER + 150))
        text = gray.crop((0, sf_render.CARD_TEXT_CENTER - 120, 1080, sf_render.CARD_TEXT_CENTER + 120))
        assert band.getextrema()[1] < 80  # 자막 자리는 비어 있다(어두운 바탕만)
        assert text.getextrema()[1] > 200  # 흰 글자


# ---------- explain 스타일 ----------

def test_style_renderer_knows_explain_and_story_is_unchanged():
    from app.clips.style_story import StoryStyle

    explain = clip_render.style_renderer(clip_render.Look(style="explain"))
    story = clip_render.style_renderer(clip_render.Look(style="story"))
    assert isinstance(explain, style_explain.ExplainStyle)
    assert type(story) is StoryStyle


def test_explain_has_no_store_title_or_blog_card_and_uses_outline_caption():
    style = style_explain.ExplainStyle(sf_render.look())
    assert style.cap.key == "outline"
    assert style.extra_seconds(2, 3) == 0.0
    assert style.top_png(Path("/nonexistent.png")) is False
    assert 0.55 * 1920 <= style_explain.CAPTION_CENTER <= 0.60 * 1920
    band_bottom = style_explain.CAPTION_CENTER + style_explain.CAPTION_BAND / 2
    assert band_bottom <= 1920 - clip_render.SAFE_BOTTOM
    assert not hasattr(style_explain, "NOTICE_TEXT")  # 끝 안내 문구는 영상에 넣지 않는다(이슈 #94 [메인], 설명란에만)


def _job(tmp_path, scene, index, count):
    return clip_render.SceneJob(index=index, count=count, scene=scene, photo=scene.photo, start=0.0, total=6.0,
                                workdir=tmp_path)


def test_explain_segment_places_captions_without_notice_or_overlap(tmp_path):
    _font_or_skip()
    style = style_explain.ExplainStyle(sf_render.look())
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1620, 2880), "teal").save(photo)
    chunks = ((0.1, 0.8, "물은 왜"), (0.8, 1.9, "아래로"))
    scene = clip_render.SceneInput(photo=photo, text="물은 왜 아래로", seconds=2.0, chunks=chunks)
    first = " ".join(style.segment("ffmpeg", _job(tmp_path, scene, 0, 3)))
    last = " ".join(style.segment("ffmpeg", _job(tmp_path, scene, 2, 3)))
    top = round(style_explain.CAPTION_CENTER - style_explain.CAPTION_BAND / 2)
    assert f"overlay=0:{top}" in first
    assert "notice" not in first and "notice" not in last  # 끝 안내 문구 없음(이슈 #94 [메인])
    # 앞 조각 끝 = 다음 조각 시작인 프레임에 두 조각이 겹쳐 그려지지 않는다(between은 양 끝을 다 넣었다)
    assert "between(" not in first and "lt(t,0.800)" in first and "gte(t,0.800)" in first
    assert not list(tmp_path.glob("top-*.png")) and not list(tmp_path.glob("outro-*.png"))


def test_explain_card_scene_is_one_framing_and_video_is_not_cut(tmp_path):
    _font_or_skip()
    style = style_explain.ExplainStyle(sf_render.look())
    card = style_explain.card_path(tmp_path, 1)
    Image.new("RGB", (1080, 1920), "navy").save(card)
    scene = clip_render.SceneInput(photo=card, text="카드", seconds=3.5, chunks=((0.1, 3.4, "카드"),))
    graph = " ".join(style.segment("ffmpeg", _job(tmp_path, scene, 0, 2)))
    picture = re.sub(r"crop=1080:\d+:0:'\d+\*min\([^']*'", "", graph)  # 자막이 톡 나타나는 띠(#147)는 그림이 아니다
    assert "zoompan" not in graph and "crop=" not in picture  # 카드는 확대·컷 없이 그대로
    # 작업 폴더 밖의 올린 그림은 이름이 sf-card-여도 카드가 아니다(kind=card일 때만 render가 작업 폴더에 둔다)
    other = tmp_path / "uploads"
    other.mkdir()
    upload = other / f"{style_explain.CARD_PREFIX}9.png"
    Image.new("RGB", (900, 1600), "navy").save(upload)
    assert style_explain.is_card(card, tmp_path) and not style_explain.is_card(upload, tmp_path)
    video = clip_render.SceneInput(photo=tmp_path / "v.mp4", text="영상", seconds=3.5, video=True, duration=8.0,
                                   chunks=((0.1, 3.4, "영상"),))
    cmd = style.segment("ffmpeg", _job(tmp_path, video, 0, 2))
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "select=" not in graph and "tpad=stop_mode=clone" in graph  # 원본을 건너뛰어 컷 내지 않고 video_chain 그대로
    assert cmd[cmd.index("-ss") + 1] == "0.000"


# ---------- 장면 → SceneInput ----------

def _sf_folder(shortform_id: int) -> Path:
    folder = jobs.shortform_dir(shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _relative(path: Path) -> str:
    return path.relative_to(Path(get_settings().upload_dir)).as_posix()


def _photo(path: Path, color: str, size=(900, 1600)) -> Path:
    Image.new("RGB", size, color).save(path)
    return path


def _clip(path: Path, seconds: float, size=(720, 1280), tone: bool = True) -> Path:
    """시험용 영상 조각(색 막대 + 큰 소리)."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", f"testsrc2=size={size[0]}x{size[1]}:rate=24:duration={seconds}"]
    if tone:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-filter:a", "volume=8"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", *(["-c:a", "aac"] if tone else []), "-shortest", str(path)]
    subprocess.run(cmd, check=True)
    return path


def _voice_file(path: Path, seconds: float) -> Path:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"sine=frequency=220:duration={seconds}", "-c:a", "aac", str(path)], check=True)
    return path


def _probe(path: Path) -> dict:
    data = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate:format=duration",
         "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout)
    return {
        "video": next(s for s in data["streams"] if s["codec_type"] == "video"),
        "audio": [s for s in data["streams"] if s["codec_type"] == "audio"],
        "seconds": float(data["format"]["duration"]),
    }


def _max_volume(path: Path) -> float:
    proc = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-map", "0:a", "-af", "volumedetect",
                           "-f", "null", "-"], capture_output=True, text=True)
    line = next(line for line in proc.stderr.splitlines() if "max_volume" in line)
    return float(line.split("max_volume:")[1].split("dB")[0])


def test_card_scene_uses_drawn_card_file_when_present(tmp_path):
    """#82가 그린 카드 그림(visual.path)이 있으면 그 파일 그대로(사용자가 고친 문구), 없을 때만 장면 글로 그린다([메인] 1)."""
    _font_or_skip()
    folder = _sf_folder(9003)
    from app.shortform import cards

    drawn = cards.save(cards.CardText("300미터", "사람이 고친 문구"), folder / "scene-1-abc.png")  # #82가 그린 카드
    scenes = [{"n": 1, "text": "높이는 ==300미터==", "seconds": 2.0, "visual": {"kind": "card"}},
              {"n": 2, "text": "그냥 글", "seconds": 2.0, "visual": {"kind": "card"}}]
    visuals = {1: jobs.Visual(models.SF_ASSET_CARD, _relative(drawn), 0.0), 2: jobs.Visual(models.SF_ASSET_CARD, "", 0.0)}
    work = tmp_path / "work"
    first, second = sf_render.scene_inputs(jobs.RenderJob(9003, scenes, visuals, "", None), work, 0.0)
    assert first.photo == style_explain.card_path(work, 1) and first.photo.read_bytes() == drawn.read_bytes()
    assert second.photo == style_explain.card_path(work, 2) and second.photo.read_bytes() != drawn.read_bytes()
    assert drawn.is_file()  # 원본 카드는 그대로
    assert style_explain.is_card(first.photo, work) and style_explain.is_card(second.photo, work)


def test_needs_convert_only_for_non_h264_hdr_or_big():
    def info(codec="h264", width=1080, height=1920, transfer="bt709"):
        return media.ProbeInfo(seconds=5.0, width=width, height=height, has_video=True, has_audio=False,
                               transfer=transfer, fps=30.0, codec=codec)

    assert not sf_render.needs_convert(info())
    assert not sf_render.needs_convert(info(width=1920, height=1080))  # 가로 1080p
    assert sf_render.needs_convert(info(codec="hevc"))
    assert sf_render.needs_convert(info(transfer="arib-std-b67"))  # HLG
    assert sf_render.needs_convert(info(transfer="smpte2084"))  # PQ
    assert sf_render.needs_convert(info(width=1440, height=2560))


@needs_ffmpeg
def test_non_h264_clip_is_converted_in_workdir_and_original_kept(tmp_path):
    folder = _sf_folder(9004)
    src = folder / "scene-1.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc2=size=720x1280:rate=24:duration=2", "-c:v", "mpeg4", str(src)], check=True)
    before = src.read_bytes()
    data = jobs.RenderJob(9004, [{"n": 1, "text": "영상", "seconds": 2.0}],
                          {1: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, _relative(src), 2.0)}, "", None)
    work = tmp_path / "work"
    (scene,) = sf_render.scene_inputs(data, work, 0.0)
    assert scene.photo.parent == work and scene.photo != src
    converted = media.probe(scene.photo)
    assert converted.codec == "h264" and converted.width == 1080
    assert src.read_bytes() == before


def test_scene_inputs_missing_file_is_easy_error(tmp_path):
    data = jobs.RenderJob(9001, [{"n": 1, "text": "가", "seconds": 2.0}],
                          {1: jobs.Visual(models.SF_ASSET_UPLOAD, "shortforms/9001/none.jpg", 0.0)}, "", None)
    with pytest.raises(AIError, match="장면 1의 그림·영상 파일이 없어요"):
        sf_render.scene_inputs(data, tmp_path, 0.0)


@needs_ffmpeg
def test_scene_inputs_video_is_muted_video_chain_input(tmp_path):
    folder = _sf_folder(9002)
    wide = _clip(folder / "wide.mp4", 3.0, size=(1280, 720))
    data = jobs.RenderJob(9002, [{"n": 1, "text": "가로 영상", "seconds": 2.0}],
                          {1: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, _relative(wide), 3.0)}, "", None)
    (scene,) = sf_render.scene_inputs(data, tmp_path, 0.0)
    assert scene.video and scene.duration == 3.0 and scene.audio is False and scene.tall is False
    assert scene.chunks


def test_render_video_goes_through_shortform_render(monkeypatch):
    seen = []
    monkeypatch.setattr(sf_render, "render_job", lambda data: seen.append(data) or ("shortforms/1/video-1.mp4", 7.5))
    data = jobs.RenderJob(1, [], {}, "", None)
    assert jobs.render_video(data) == ("shortforms/1/video-1.mp4", 7.5)
    assert seen == [data]


def test_render_job_without_scenes_is_easy_error():
    with pytest.raises(AIError, match="장면이 없어"):
        sf_render.render_job(jobs.RenderJob(1, [], {}, "", None))


# ---------- 실제 영상(ffmpeg) ----------

CLIP_SECONDS = (3.0, 2.5, 2.0)  # 목소리 없이는 영상 조각 장면 = 조각 제 길이. 목소리가 있으면 3번은 장면보다 짧다(멈춰 채움)
SCENE_TEXTS = ["물은 왜 아래로 ==흐를까요==", "답은 바로 중력 때문이에요", "오늘도 하나 배웠어요"]


def _case(shortform_id: int, kinds: list[str]) -> jobs.RenderJob:
    folder = _sf_folder(shortform_id)
    scenes, visuals = [], {}
    for n, (kind, text) in enumerate(zip(kinds, SCENE_TEXTS), start=1):
        scenes.append({"n": n, "text": text, "seconds": 2.5, "visual": {"kind": kind}})
        if kind == models.SF_ASSET_UPLOAD_VIDEO:
            size = (1280, 720) if n == 2 else (720, 1280)
            length = CLIP_SECONDS[n - 1]
            path = _clip(folder / f"scene-{n}.mp4", length, size=size)
            visuals[n] = jobs.Visual(kind, _relative(path), length)
        elif kind == models.SF_ASSET_CARD:
            visuals[n] = jobs.Visual(kind, "", 0.0)
        else:
            colors = ("teal", "orange", "purple")
            size = (900, 1600) if n != 2 else (1600, 1200)  # 가로 그림은 가로로 훑기
            path = _photo(folder / f"scene-{n}.jpg", colors[n - 1], size)
            visuals[n] = jobs.Visual(kind, _relative(path), 0.0)
    return jobs.RenderJob(shortform_id, scenes, visuals, "", None)


@needs_ffmpeg
@pytest.mark.parametrize("shortform_id, kinds", [
    (9101, [models.SF_ASSET_UPLOAD, models.SF_ASSET_GEN_IMAGE, models.SF_ASSET_UPLOAD]),  # 그림만
    (9102, [models.SF_ASSET_UPLOAD_VIDEO] * 3),  # 영상 조각만
    (9103, [models.SF_ASSET_UPLOAD_VIDEO, models.SF_ASSET_UPLOAD, models.SF_ASSET_CARD]),  # 섞어서
], ids=["pictures", "videos", "mixed"])
def test_real_shortform_render_is_vertical_30fps_with_sound(shortform_id, kinds, caplog):
    _font_or_skip()
    data = _case(shortform_id, kinds)
    expected = sum(CLIP_SECONDS[i] if kind == models.SF_ASSET_UPLOAD_VIDEO else 2.5
                   for i, kind in enumerate(kinds))  # 그림·카드는 저장된 seconds 그대로
    with caplog.at_level("INFO", logger="worker"):
        path, seconds = jobs.render_video(data)
    out = Path(get_settings().upload_dir) / path
    assert path.startswith(f"shortforms/{shortform_id}/video-") and path.endswith(".mp4")
    assert out.is_file() and not list(out.parent.glob("*.part")) and not list(out.parent.glob("work-*"))
    info = _probe(out)
    assert (info["video"]["width"], info["video"]["height"]) == (1080, 1920)
    assert info["video"]["r_frame_rate"] == "30/1"
    assert info["video"]["codec_name"] == "h264"
    assert [a["codec_name"] for a in info["audio"]] == ["aac"]
    assert seconds == pytest.approx(expected, abs=0.05)
    assert info["seconds"] == pytest.approx(expected, abs=0.2)
    finished = [r.getMessage() for r in caplog.records if "shortform render finished" in r.getMessage()]
    assert finished and "ffmpeg peak" in finished[0] and "children max" in finished[0]
    assert any("shortform render started" in r.getMessage() for r in caplog.records)


def _unvoiced_case(shortform_id: int, kinds: list[str]) -> tuple[list[dict], dict, list[float]]:
    """목소리 걸음(VOICE_NONE)처럼 장면 길이를 세어 저장한 장면, 그림·조각, 센 길이."""
    case = _case(shortform_id, kinds)
    bare = [{key: value for key, value in scene.items() if key != "seconds"} for scene in case.scenes]
    clips = {n: visual.seconds for n, visual in case.visuals.items() if visual.kind == models.SF_ASSET_UPLOAD_VIDEO}
    counted = jobs.unvoiced_seconds(bare, clips)
    return sf_voice.with_seconds(bare, counted), case.visuals, counted


def test_unvoiced_seconds_are_slow_only_for_picture_and_card_scenes():
    """PR #97 검토 1: 1.2배는 저장값(jobs.unvoiced_seconds)에서 한 번, 그림·카드 장면만. 영상 조각은 제 길이."""
    scenes = [{"n": 1, "text": SCENE_TEXTS[0]}, {"n": 2, "text": SCENE_TEXTS[1]}]
    paced = sf_voice.paced_seconds(scenes)
    assert jobs.unvoiced_seconds(scenes, {}) == [round(p * style_explain.SLOW, 2) for p in paced]
    assert jobs.unvoiced_seconds(scenes, {2: 4.0}) == [round(paced[0] * style_explain.SLOW, 2), 4.0]


def test_unvoiced_note_counts_the_same_slow_total():
    """60초 알림은 저장되는 장면 길이 합(1.2배 뒤)을 말한다: 읽는 속도로는 60초 안이어도 1.2배로 넘으면 알린다."""
    text = "가나다라마바사아자차카타파하 " * 3
    scenes = [{"n": n, "text": text} for n in range(1, 9)]
    paced = sum(sf_voice.paced_seconds(scenes))
    counted = jobs.unvoiced_seconds(scenes, {})
    total = sum(counted)
    assert total == pytest.approx(paced * style_explain.SLOW, abs=0.1)
    if total > 60.0:
        assert f"{total:.0f}초" in jobs.unvoiced_note(counted)
    assert jobs.unvoiced_note([30.0, 31.0]) and "61초" in jobs.unvoiced_note([30.0, 31.0])


def test_unvoiced_stored_seconds_are_not_multiplied_again():
    """렌더는 저장값을 그대로 쓴다(두 번 곱하지 않음). 뮤즈 요청서 장면 길이도 같은 값."""
    scenes = [{"n": 1, "text": SCENE_TEXTS[0]}, {"n": 2, "text": SCENE_TEXTS[1]}]
    counted = jobs.unvoiced_seconds(scenes, {})
    stored = sf_voice.with_seconds(scenes, counted)
    seconds, _ = sf_render.timing(jobs.RenderJob(1, stored, {}, "", None), 0.0)
    assert seconds == pytest.approx(counted)
    _, asked = muse_spec._voice_scenes(stored, "없음")
    assert [scene["seconds"] for scene in asked] == pytest.approx(counted)


@needs_ffmpeg
@pytest.mark.parametrize("shortform_id, kinds", [
    (9111, [models.SF_ASSET_UPLOAD, models.SF_ASSET_GEN_IMAGE, models.SF_ASSET_CARD]),
    (9112, [models.SF_ASSET_UPLOAD_VIDEO, models.SF_ASSET_UPLOAD, models.SF_ASSET_CARD]),
], ids=["pictures", "mixed"])
def test_real_unvoiced_muse_request_length_matches_video(shortform_id, kinds):
    """PR #97 검토 1: 목소리 없이 만든 편은 뮤즈 요청서 장면 길이 합 = 실제 영상 길이(±0.1초) = 화면 장면 초 합."""
    _font_or_skip()
    stored, visuals, counted = _unvoiced_case(shortform_id, kinds)
    _, asked = muse_spec._voice_scenes(stored, "없음")
    asked_total = sum(scene["seconds"] for scene in asked)
    path, seconds = jobs.render_video(jobs.RenderJob(shortform_id, stored, visuals, "", None))
    info = _probe(Path(get_settings().upload_dir) / path)
    assert asked_total == pytest.approx(sum(counted), abs=0.05)  # 화면 장면 초 = 저장값
    assert seconds == pytest.approx(asked_total, abs=0.1)
    assert info["seconds"] == pytest.approx(asked_total, abs=0.1)


@needs_ffmpeg
def test_real_render_drops_video_sound_and_keeps_voice():
    _font_or_skip()
    data = _case(9201, [models.SF_ASSET_UPLOAD_VIDEO] * 3)
    data.sound = {"on": False}  # 배경음·효과음(이슈 #147)을 끄면 조각의 소리가 새는지만 잴 수 있다
    path, _ = jobs.render_video(data)
    assert _max_volume(Path(get_settings().upload_dir) / path) < -60  # 영상 조각의 큰 소리는 들어가지 않는다

    voice = _voice_file(_sf_folder(9201) / "voice.m4a", 6.0)
    data.voice_path = _relative(voice)
    data.voice_words = None  # 인식 낱말이 없으면 목소리 길이에 음절 비례(voice.align 대략)
    path, seconds = jobs.render_video(data)
    out = Path(get_settings().upload_dir) / path
    assert _max_volume(out) > -30  # 목소리는 들린다
    assert seconds >= 6.0  # 장면 길이는 목소리에 맞춘다(끝 여유 포함)
    assert _probe(out)["video"]["height"] == 1920
