"""올린 영상 조각을 장면 길이에 맞추기(이슈 #149): 속도, 멈춘 구간 덜기, 중요한 순간. 프레임마다 번호를 적은 합성 영상으로 본다."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app import models
from app.clips import effects
from app.clips import render as clip_render
from app.config import get_settings
from app.shortform import assets, clip_fit, jobs
from app.shortform import render as sf_render

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg가 없는 환경")
SIZE = (108, 192)
BITS = 9


def _picture(number: int | None, moved: float) -> np.ndarray:
    """맨 윗줄 아홉 칸에 프레임 번호(이진수, 없으면 빈 칸), 그 아래는 moved만큼 옆으로 흐르는 넓은 띠."""
    image = np.zeros((SIZE[1], SIZE[0]), np.uint8)
    x = np.arange(SIZE[0])
    image[24:] = (120 + 90 * np.sin((x + moved) * 2 * np.pi / 54)).astype(np.uint8)
    for bit in range(BITS):
        image[:12, bit * 12:(bit + 1) * 12] = 255 if number is not None and number >> bit & 1 else 0
    return image


def _clip(path: Path, moves: list[float], fps: int = 30) -> Path:
    """moves[k]는 k번째 화면의 띠 위치. 번호 칸도 '움직임'이라, 재는 데 쓸 번호 없는 짝(clean-*)을 함께 만든다."""
    _write(path, [_picture(k, moved) for k, moved in enumerate(moves)], fps)
    return _write(path.with_name(f"clean-{path.name}"), [_picture(None, moved) for moved in moves], fps) and path


def _write(path: Path, pictures: list, fps: int) -> Path:
    frames = b"".join(picture.tobytes() for picture in pictures)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{SIZE[0]}x{SIZE[1]}",
                    "-r", str(fps), "-i", "-", "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", str(path)], input=frames, check=True)
    return path


def _flow(seconds: float, fps: int = 30, speed: float = 40.0) -> list[float]:
    return [k / fps * speed for k in range(round(seconds * fps))]


def _with_event(seconds: float, at: float, fps: int = 30) -> list[float]:
    """거의 안 흐르다가 at초에 0.2초 동안 크게 바뀐다."""
    return [k / fps * 3 + 27 * min(1.0, max(0.0, (k / fps - at + 0.1) / 0.2)) for k in range(round(seconds * fps))]


def _shown(path: Path, fitted: clip_fit.Fit, seconds: float) -> list[int]:
    """렌더러의 입력·필터 그대로 돌려 화면마다 원본 프레임 번호를 읽는다."""
    scene = clip_render.SceneInput(photo=path, text="", seconds=seconds, video=True, duration=99, retime=fitted.knots)
    job = type("Job", (), {"scene": scene, "photo": path})()
    chain = clip_render.video_chain(clip_render.scene_frames(seconds), *SIZE, True, retime=fitted.knots)
    out = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", *clip_render.source_args(job), "-an", "-vf", chain,
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    seen = np.frombuffer(out, np.uint8).reshape(-1, SIZE[1], SIZE[0])
    return [sum(1 << bit for bit in range(BITS) if frame[3:9, bit * 12 + 3:bit * 12 + 9].mean() > 128) for frame in seen]


def _fit(path: Path, clip: float, seconds: float, cue: float | None = None) -> clip_fit.Fit:
    return clip_fit.of_clip(path.with_name(f"clean-{path.name}"), clip, seconds, cue, {})


@needs_ffmpeg
@pytest.mark.parametrize("fps", [24, 30, 60])
@pytest.mark.parametrize("clip, scene", [(5.4, 4.4), (3.7, 4.0), (4.0, 4.6)])
def test_whole_clip_is_shown_from_first_to_last_frame(tmp_path, clip, scene, fps):
    path = _clip(tmp_path / "c.mp4", _flow(clip, fps), fps)
    fitted = _fit(path, clip, scene)
    shown = _shown(path, fitted, scene)
    last = round(clip * fps) - 1
    assert len(shown) == round(scene * 30) and shown == sorted(shown)
    assert shown[0] <= (1 if fps == 60 else 0) and shown[-1] == last
    assert shown.count(last) <= 2  # 마지막 화면에서 멈추지 않는다
    assert fitted.trimmed == fitted.freeze == fitted.cut == 0 and clip_fit.SLOW <= fitted.speed <= clip_fit.FAST


@needs_ffmpeg
def test_almost_same_length_is_left_alone(tmp_path):
    path = _clip(tmp_path / "c.mp4", _flow(4.0))
    assert _fit(path, 4.0, 4.1) == _fit(path, 4.0, 3.9) == clip_fit.Fit()
    shown = _shown(path, clip_fit.Fit(), 3.9)
    assert shown == list(range(117))


@needs_ffmpeg
def test_too_long_or_short_goes_to_the_limit_then_cuts_or_freezes(tmp_path):
    long = _clip(tmp_path / "long.mp4", _flow(8.0))
    fitted = _fit(long, 8.0, 4.0)
    shown = _shown(long, fitted, 4.0)
    assert fitted.speed == clip_fit.FAST and fitted.cut == 0 and fitted.trimmed == pytest.approx(3.0, abs=0.05)
    assert len(shown) == 120 and shown[0] == 0 and shown[-1] == pytest.approx(149, abs=1)
    short = _clip(tmp_path / "short.mp4", _flow(2.0))
    fitted = _fit(short, 2.0, 4.0)
    shown = _shown(short, fitted, 4.0)
    assert fitted.speed == clip_fit.SLOW and fitted.freeze == pytest.approx(1.7, abs=0.05)
    assert len(shown) == 120 and shown[-1] == 59 and shown.count(59) == pytest.approx(51, abs=2)


@needs_ffmpeg
def test_still_part_is_taken_out_before_the_end_is_cut(tmp_path):
    """2~4초가 멈춘 6.5초 조각 → 4초: 멈춘 곳만 덜고 끝까지 보인다."""
    moves = [40 * (t if t < 2 else 2 if t < 4 else t - 2) for t in (k / 30 for k in range(195))]
    path = _clip(tmp_path / "c.mp4", moves)
    fitted = _fit(path, 6.5, 4.0)
    shown = _shown(path, fitted, 4.0)
    assert fitted.trimmed == 0 and fitted.cut == pytest.approx(1.5, abs=0.06)
    assert len(shown) == 120 and shown[0] == 0 and shown[-1] == 194
    jumps = [(a, b) for a, b in zip(shown, shown[1:]) if b - a > 3]
    assert len(jumps) == 1 and jumps[0][0] >= 60 and jumps[0][1] <= 120  # 덜어 낸 곳은 멈춘 구간 안 한 군데


def test_still_part_with_a_jumping_seam_is_kept():
    """이웃끼리는 거의 같아도 조금씩 밝아져 이어 붙이면 튀는 구간은 두고, 다른 멈춘 구간에서 던다."""
    seen = np.full((60, *reversed(clip_fit.SMALL)), 100, np.uint8)
    for k in range(5, 40):
        seen[k] = 100 + (k - 5) // 3  # 3.5초 동안 천천히(가끔 1씩) 밝아짐
    seen[40:] = 200
    moved = [(0.4, 0.4) if k < 39 else pair for k, pair in enumerate(clip_fit.changes(seen))]
    cuts = clip_fit.still_cuts(seen, moved, 1.5)
    assert cuts and all(begin >= 4.0 for begin, _ in cuts)


@needs_ffmpeg
def test_pace_changed_twice_starts_from_the_original(tmp_path):
    path = _clip(tmp_path / "c.mp4", _flow(5.0))
    before = path.read_bytes()
    first = _fit(path, 5.0, 4.4)
    assert _fit(path, 5.0, 5.6).speed < 1 < first.speed
    assert _fit(path, 5.0, 4.4) == first and path.read_bytes() == before


# ---------- 중요한 순간 ----------

def _shown_at(shown: list[int], source: int) -> float:
    return min(range(len(shown)), key=lambda k: abs(shown[k] - source)) / 30


@needs_ffmpeg
def test_moment_is_pulled_to_the_word(tmp_path):
    """순간 2.0초, 낱말 2.4초인 5초 → 4.8초 장면: 고르면 1.92초라 0.48초 이르다. 앞은 느리게 뒤는 빠르게."""
    path = _clip(tmp_path / "c.mp4", _with_event(5.0, 2.0))
    fitted = _fit(path, 5.0, 4.8, 2.4)
    shown = _shown(path, fitted, 4.8)
    assert fitted.moment and abs(_shown_at(shown, 60) - 2.4) <= 0.25
    assert len(shown) == 144 and shown[0] == 0 and shown[-1] == 149
    slopes = [(b[0] - a[0]) / (b[1] - a[1]) for a, b in zip(fitted.knots, fitted.knots[1:])]
    assert clip_fit.SLOW - 1e-3 <= min(slopes) and max(slopes) <= clip_fit.FAST + 1e-3
    assert max(abs(a - b) for a, b in zip(slopes, slopes[1:])) < 0.1  # 갑자기 바뀌지 않는다


@needs_ffmpeg
def test_moment_at_two_seconds_with_word_at_three_goes_as_far_as_the_limit(tmp_path):
    """0.85배로도 2초의 순간은 2.35초까지만 늦출 수 있다: 갈 수 있는 데까지만 간다."""
    path = _clip(tmp_path / "c.mp4", _with_event(5.0, 2.0))
    fitted = _fit(path, 5.0, 4.8, 3.0)
    shown = _shown(path, fitted, 4.8)
    assert fitted.moment and shown[-1] == 149
    assert _shown_at(shown, 60) == pytest.approx(2.0 / clip_fit.SLOW, abs=0.1)


@needs_ffmpeg
@pytest.mark.parametrize("moves, cue", [
    (_flow(5.0), 3.0),  # 내내 고르게 흐름
    (_with_event(5.0, 2.0), None),  # 낱말 시각을 모름
    (_with_event(5.0, 2.0), 2.0),  # 이미 0.4초 안
    ([a + b for a, b in zip(_with_event(5.0, 1.5), _with_event(5.0, 3.5))], 3.0),  # 비슷한 순간이 둘
], ids=["flowing", "no-word-time", "close-enough", "two-moments"])
def test_unclear_moment_is_fitted_evenly(tmp_path, moves, cue):
    path = _clip(tmp_path / "c.mp4", moves)
    fitted = _fit(path, 5.0, 4.4, cue)
    assert not fitted.moment and len(fitted.knots) == 2 and fitted.trimmed == fitted.freeze == 0


def test_cue_is_the_emphasized_word_or_the_last_one():
    scenes = [{"text": "기름이 ==탁== 멈춰요"}, {"text": "구멍이 막혔거든요"}, {"text": "정말 신기하죠"}]
    words = [["기름이", 0.2, 0.7], ["탁", 1.0, 1.2], ["멈춰요", 1.3, 1.9], ["구멍이", 2.4, 2.9], ["막혔거든요", 3.0, 3.8]]
    assert clip_fit.cue_times(scenes, words, 5.0, [0.0, 2.3, 4.0]) == [pytest.approx(1.0), pytest.approx(0.7), None]
    assert clip_fit.cue_times(scenes, None, 5.0, [0.0, 2.3, 4.0]) == [None] * 3
    assert clip_fit.cue_times(scenes, [["전혀", 0.1, 0.5], ["다른", 0.6, 1.0]], 5.0, [0.0, 2.3, 4.0]) == [None] * 3


# ---------- 렌더·화면 ----------

@needs_ffmpeg
def test_render_uses_the_fit_and_leaves_pictures_alone(tmp_path, monkeypatch):
    """렌더 입력: 올린 조각만 맞추고 장면 길이(소리·검수가 쓰는 시각)는 그대로다."""
    folder = jobs.shortform_dir(9490)
    folder.mkdir(parents=True, exist_ok=True)
    _clip(folder / "scene-1.mp4", _with_event(5.0, 2.0))
    clip = folder / "clean-scene-1.mp4"
    from PIL import Image

    Image.new("RGB", (1080, 1920), "teal").save(folder / "scene-2.jpg")
    scenes = [{"n": 1, "text": "기름이 차면 ==탁== 멈춰요", "seconds": 4.5}, {"n": 2, "text": "정말 신기하죠", "seconds": 2.0}]
    visuals = {1: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, jobs._relative(clip), 5.0),
               2: jobs.Visual(models.SF_ASSET_UPLOAD, jobs._relative(folder / "scene-2.jpg"), 0.0)}
    words = [["기름이", 0.2, 0.8], ["차면", 1.0, 1.6], ["탁", 2.4, 2.7], ["멈춰요", 3.0, 3.9], ["정말", 4.6, 5.0], ["신기하죠", 5.1, 6.0]]
    data = jobs.RenderJob(9490, scenes, visuals, "v.m4a", words)
    seconds, _ = sf_render.timing(data, 6.2)
    first, second = sf_render.scene_inputs(data, tmp_path / "work", 6.2)
    assert [first.seconds, second.seconds] == seconds and second.retime == ()
    assert first.retime[-1] == (pytest.approx(149 / 30, abs=0.01), pytest.approx((round(seconds[0] * 30) - 1) / 30, abs=0.001))
    assert list(data.fits) == [1] and data.fits[1].moment and json.dumps(data.fits[1].as_dict())


def test_notes_name_the_scene_only_when_the_end_is_cut_or_frozen():
    for clip, scene in ((5.4, 4.4), (3.7, 4.0), (4.0, 4.05), (4.0, 4.0)):
        plan = assets.plan_video(clip, scene)
        assert plan.freeze_seconds <= 0.1 and plan.trimmed_seconds <= 0.1 and assets.plan_warnings(plan, 3) == []
    assert re.search(r"장면 3: .*1\.25배.*잘려요", assets.plan_warnings(assets.plan_video(8.0, 4.0), 3)[0])
    assert re.search(r"장면 3: .*멈춰요", assets.plan_warnings(assets.plan_video(2.0, 4.0), 3)[0])


def test_after_the_video_is_made_the_real_result_is_shown():
    sf = models.Shortform(options={jobs.CLIP_FIT_KEY: {"1": {"speed": 1.25, "cut": 1.5, "trimmed": 0.0, "freeze": 0.0, "moment": []}}},
                          video_path="shortforms/1/v.mp4")
    plan = assets.plan_of(sf, 1, 6.5, 4.0)
    assert plan.made and plan.take_seconds == 5.0 and assets.plan_warnings(plan, 1) == []
    sf.video_path = ""  # 아직 영상이 없으면 어림
    plan = assets.plan_of(sf, 1, 6.5, 4.0)
    assert not plan.made and not plan.unfitted


def test_video_made_before_fitting_says_so():
    """맞춘 기록이 없는 예전 영상이나, 만든 뒤 바꾼 조각에 '몇 배로 맞춤'이라고 하지 않는다(#145)."""
    sf = models.Shortform(options={}, video_path="shortforms/1/v.mp4")
    plan = assets.plan_of(sf, 1, 4.9, 4.0, "new.mp4")
    assert plan.unfitted and not plan.made and "다시 만들면 맞춰져요" in assets.plan_warnings(plan, 1)[0]
    assert assets.plan_warnings(assets.plan_of(sf, 1, 4.0, 4.0, "new.mp4"), 1) == []  # 맞출 것이 없던 조각
    sf.options = {jobs.CLIP_FIT_KEY: {"1": {"speed": 1.2, "trimmed": 0.0, "freeze": 0.0, "path": "old.mp4"}}}
    assert assets.plan_of(sf, 1, 4.9, 4.0, "new.mp4").unfitted and assets.plan_of(sf, 1, 4.9, 4.0, "old.mp4").made


def test_never_more_cuts_than_ffmpeg_can_take():
    """잠깐씩 멈추는 곳이 아주 많은 조각: 덜어 내는 개수에 상한이 있다(#145)."""
    seen = np.zeros((1000, 96, 54), np.uint8)
    moved = [(0.0, 0.0) if k % 10 < 5 else (5.0, 9.0) for k in range(999)]
    assert len(clip_fit.still_cuts(seen, moved, 90.0)) == clip_fit.MAX_CUTS


@needs_ffmpeg
def test_failed_fit_still_makes_the_video(monkeypatch):
    """맞춘 필터를 ffmpeg가 거부해도 영상은 원래 속도로 나오고, 그 장면을 알린다(#145)."""
    folder = jobs.shortform_dir(9492)
    folder.mkdir(parents=True, exist_ok=True)
    _clip(folder / "scene-1.mp4", _flow(1.6))
    _clip(folder / "scene-2.mp4", _flow(1.6))
    scenes = [{"n": n, "text": f"{n}번 이야기예요", "seconds": 2.0} for n in (1, 2)]
    visuals = {n: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, jobs._relative(folder / f"scene-{n}.mp4"), 1.6) for n in (1, 2)}
    real = sf_render.timing
    monkeypatch.setattr(sf_render, "timing", lambda data, voice: ([2.2, 2.2], real(data, voice)[1]))  # 조각(1.6초)보다 긴 장면
    monkeypatch.setattr(clip_render, "retime_filter", lambda knots: "setpts='nonsense('")
    data = jobs.RenderJob(9492, scenes, visuals, "", None)
    path, _ = jobs.render_video(data)
    assert (Path(get_settings().upload_dir) / path).is_file() and data.unfitted == {1, 2}
    assert data.fits[1].failed and data.fits[1].freeze > 0.3
    sf = models.Shortform(options={jobs.CLIP_FIT_KEY: {"1": data.fits[1].as_dict()}}, video_path=path)
    assert "원래 속도로" in assets.plan_warnings(assets.plan_of(sf, 1, 1.6, 2.0), 1)[0]


@needs_ffmpeg
def test_video_has_exactly_the_frames_of_its_scenes():
    """자막 그림의 시간 단위(1/25초) 때문에 장면 끝이 한 장씩 잘리던 것: 이어 붙인 장수 = 장면 장수의 합."""
    folder = jobs.shortform_dir(9491)
    folder.mkdir(parents=True, exist_ok=True)
    lengths = (2.0, 2.2, 1.9)
    scenes, visuals = [], {}
    for n, seconds in enumerate(lengths, start=1):
        _clip(folder / f"scene-{n}.mp4", _flow(seconds))
        scenes.append({"n": n, "text": f"{n}번 이야기예요", "seconds": seconds})
        visuals[n] = jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, jobs._relative(folder / f"scene-{n}.mp4"), seconds)
    path, _ = jobs.render_video(jobs.RenderJob(9491, scenes, visuals, "", None))
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
                          "-of", "csv=p=0", str(Path(get_settings().upload_dir) / path)], capture_output=True, text=True, check=True).stdout
    assert int(out.strip().strip(",")) == sum(clip_render.scene_frames(seconds) for seconds in lengths)


@needs_ffmpeg
@pytest.mark.parametrize("style", ["basic", "story", "info", "shorts", "explain"])
def test_every_style_keeps_the_frames_of_its_scenes(tmp_path, style):
    """#152: 글자 그림의 시간 단위(1/25초) 때문에 장면 끝 한 장이 빠지던 것(#149는 해설형만 고쳤다)."""
    work = tmp_path / "work"
    work.mkdir()
    scenes = []
    for n, seconds in enumerate((2.0, 2.2, 1.9)):
        Image.new("RGB", (900, 1600), "teal").save(tmp_path / f"p{n}.jpg")
        scenes.append(clip_render.SceneInput(photo=tmp_path / f"p{n}.jpg", text="첫 줄이에요 / 둘째 줄", seconds=seconds))
    out = tmp_path / "out.mp4"
    clip_render.render(scenes, None, out, work, clip_render.Look(style=style, effects=effects.resolve(None, style)))
    extra = 60 if style == "story" else 0  # 해설형은 마지막 장면 뒤 2초 안내
    packets = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
                              "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True).stdout
    assert int(packets.strip().strip(",")) == sum(clip_render.scene_frames(s.seconds) for s in scenes) + extra
