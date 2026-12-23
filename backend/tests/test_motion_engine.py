"""숏폼 움직임 엔진(scripts/motion).

앞쪽은 GL 없이 돈다(좌표·빈자리·셰이더 글자·카메라). 뒤쪽 '실제로 그리기'는 moderngl과 OpenGL(소프트웨어 Mesa도 됨)이
있어야 해서 없으면 건너뛴다. CI에는 둘 다 없다: 노트북 프로그램만 쓰는 패키지라 백엔드 이미지에 넣지 않았다.
직접 돌리기: apt install libegl1 libegl-mesa0 → pip install -r scripts/motion/requirements.txt -r backend/requirements-dev.txt
"""

import json
from pathlib import Path
import shutil
import sys

import cv2
import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from motion import camera, depth as depths, engine, geom, recipe, shader  # noqa: E402
from motion.samples import make_pictures  # noqa: E402,F401  (견본 그림을 만드는 코드가 깨지지 않았는지)

SAMPLES = SCRIPTS / "motion" / "samples"
EFFECTS = json.loads((SAMPLES / "effects.json").read_text(encoding="utf-8"))
SCENES = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in SAMPLES.glob("*.json") if p.stem != "effects"}
W, H = 180, 320


def picture(w=360, h=640):
    """얼룩 바닥 위에 알갱이·초록·밝은 상자가 있는 그림(효과마다 붙잡을 것이 있게)."""
    out = np.dstack([geom.blobs(w, h, size, size) for size in (18, 24, 30)]).astype("f4") * 150 + 40
    out[: h // 5, :, 1] += 60
    cv2.rectangle(out, (int(w * .4), int(h * .45)), (int(w * .6), int(h * .55)), (40, 190, 235), -1)
    cv2.rectangle(out, (int(w * .62), int(h * .6)), (int(w * .74), int(h * .68)), (225, 230, 232), -1)
    return np.clip(out, 0, 255).astype(np.uint8)


def ramp(w=360, h=640):
    return np.repeat(np.linspace(0, 1, h, dtype="f4")[:, None], w, 1)


def plan_of(sample, seconds=None):
    canvas = geom.Canvas(picture(), W, H)
    return shader.Plan(canvas, recipe.normalize(sample["recipe"]), seconds or sample["seconds"],
                       engine._depth_map(ramp(), canvas, picture()))


# ---- GL 없이
@pytest.mark.parametrize("name", [*EFFECTS, *SCENES])
def test_shader_text(name):
    plan = plan_of(EFFECTS.get(name) or SCENES[name])
    text = plan.fragment
    assert text.count("{") == text.count("}") and text.count("(") == text.count(")")
    assert "nan" not in text.lower() and "None" not in text and " inf" not in text
    for t in (0., .5, 1.):
        for value in plan.frame_values(t).values():
            assert np.all(np.isfinite(value))


def test_canvas_keeps_recipe_places():
    """가로로 넓은 그림을 세로로 잘라도 레시피의 가운데는 가운데, 크기는 같은 비율."""
    canvas = geom.Canvas(np.zeros((400, 1200, 3), np.uint8), 1080, 1920)
    x, y = canvas.pt((.5, .5))
    assert abs(x - canvas.w / 2) < 1.5 and abs(y - canvas.h / 2) < 1.5


@pytest.mark.parametrize("setting", [{"push": .3}, {"push": -.2}, {"pan": [.1, .05]}, {"push": .2, "focus": [.1, .9]}, {"zoom": [1, 1.6]}])
def test_camera_never_shows_the_edge(setting):
    clean = recipe.normalize({"version": 1, "camera": setting, "effects": []})["camera"]
    assert camera.reach(clean, camera.base_zoom(clean)) <= 0


def test_big_hole_fills_quickly_with_nearby_colour():
    """기계처럼 큰 물체를 들어낸 자리. 흐림 폭을 빈자리 크기만큼 키웠을 때 몇 분이 걸렸다."""
    import time
    image = np.full((960, 540, 3), (60, 90, 120), np.uint8)
    hole = np.zeros((960, 540), np.uint8)
    hole[200:700, 60:480] = 255
    image[hole > 0] = (0, 0, 255)
    begun = time.monotonic()
    filled = geom.fill_holes(image, hole)
    assert time.monotonic() - begun < 10
    assert np.abs(filled[450, 270].astype(int) - (60, 90, 120)).max() < 40


def test_samples_stay_inside_the_scene():
    for frames in (1, 45, 270):
        times = [t for n in range(frames) for t in engine.samples(n, frames, 3)]
        assert times == sorted(times) and 0 <= times[0] and times[-1] <= 1


def test_blank_check():
    black, noisy = np.zeros((H, W, 3), np.uint8), picture(W, H)
    assert engine.looks_blank(black, (100., 40., 0.))
    assert not engine.looks_blank(noisy, (100., 40., 0.))
    assert not engine.looks_blank(black, (3., 1., 1.))  # 원래 깜깜한 그림


def test_nvidia_name():
    assert engine.is_nvidia("NVIDIA GeForce GTX 1050/PCIe/SSE2")
    assert not engine.is_nvidia("Intel(R) UHD Graphics 630")


def test_depth_input_size():
    for w, h in ((1024, 1536), (1080, 1920), (1920, 1080), (300, 300)):
        a, b = depths.input_size(w, h)
        assert a % 14 == b % 14 == 0 and min(a, b) >= 14 and a * b < 392 * 392 * 3


# ---- 실제로 그리기
@pytest.fixture(scope="module")
def gl():
    pytest.importorskip("moderngl", reason="moderngl은 노트북 프로그램 전용 패키지(백엔드·CI에는 없음)")
    try:
        context = engine.open_context()
    except Exception as exc:
        pytest.skip(f"OpenGL을 열 수 없음: {exc}")
    yield context


def scene_of(gl, sample):
    return engine.Scene(gl, plan_of(sample), W, H)


@pytest.mark.parametrize("name", [*EFFECTS, *SCENES])
def test_draws_and_moves(gl, name):
    """효과가 카메라만 있는 그림과 다르고, 시간에 따라 바뀐다."""
    sample = EFFECTS.get(name) or SCENES[name]
    plain = {"seconds": sample["seconds"], "recipe": {**sample["recipe"], "effects": []}}
    plain["recipe"].pop("custom", None)
    a, b = scene_of(gl, sample), scene_of(gl, plain)
    times = (.3, .5, .7, .95)
    drawn = [a.frame([t], 1).astype(int) for t in times]
    added = [x - b.frame([t], 1) for x, t in zip(drawn, times)]
    assert not any(engine.looks_blank(x.astype("u1"), (100., 40., 0.)) for x in drawn)
    # 물방울·먼지처럼 작은 효과도 있어 화면 평균이 아니라 가장 크게 달라진 곳을 본다
    assert max(np.abs(x).max() for x in added) > 12
    assert max(np.abs(x - y).max() for x, y in zip(added, added[1:])) > 8


def test_water_only_moves_forward(gl):
    """사용자 지적(물이 되돌아온다): 이웃한 프레임을 맞춰 보면 언제나 길을 따라 앞으로 밀려 있어야 한다."""
    flow = {"type": "flow", "path": [[.5, .02, .6], [.5, .5, .6], [.5, .98, .6]], "strength": 1, "foam": 1}
    scene = scene_of(gl, {"seconds": 4, "recipe": {"version": 1, "camera": {"push": 0}, "parallax": 0, "effects": [flow]}})
    shifts = []
    for t in np.linspace(.3, .9, 13):
        a, b = (scene.frame([t + d], 1)[60:-60, 60:120].mean(2) for d in (0, 1 / 60))
        a, b = a - cv2.GaussianBlur(a, (0, 0), 12), b - cv2.GaussianBlur(b, (0, 0), 12)
        size = 16
        score = [float((a[size:-size] * b[size + k:len(b) - size + k]).mean()) for k in range(-size, size + 1)]
        shifts.append(int(np.argmax(score)) - size)
    assert min(shifts) >= 0 and np.mean(shifts) > .5, shifts


def test_pace_does_not_depend_on_scene_length(gl):
    """같은 0.5초 동안 물이 움직인 양은 장면이 2초든 8초든 같다(시간 식을 한 길이에 묶지 않기)."""
    moved = []
    for seconds in (2, 8):
        sample = {"seconds": seconds, "recipe": {**EFFECTS["flow"]["recipe"], "camera": {"push": 0}}}
        scene = engine.Scene(gl, plan_of(sample), W, H)
        a, b = (scene.frame([at / seconds], 1).astype(int) for at in (1., 1.5))
        moved.append(np.abs(a - b).mean())
    assert moved[0] == pytest.approx(moved[1], rel=.35)


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg가 없음")
@pytest.mark.parametrize("seconds, frames", [(.5, 15), (2.37, 71)])
def test_final_has_exact_frames(gl, tmp_path, seconds, frames):
    import subprocess
    out = tmp_path / "scene.mp4"
    done = engine.render(picture(), SCENES["road_rain"]["recipe"], seconds, W, H, 30, "final", out=out, depth=ramp(), ctx=gl, sub=1)
    seen = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=codec_name,pix_fmt,width,height,nb_read_frames",
                           "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
    assert seen == f"h264,{W},{H},yuv420p,{frames}" and done.frames == frames
    assert done.recipe_hash == recipe.recipe_hash(SCENES["road_rain"]["recipe"])
    assert [p.name for p in tmp_path.iterdir()] == ["scene.mp4"]


def test_preview_is_one_sheet(gl, tmp_path):
    out = tmp_path / "sheet.jpg"
    engine.render(picture(), SCENES["drain"]["recipe"], 4, W, H, 30, "preview", out=out, depth=ramp(), ctx=gl)
    assert cv2.imread(str(out)).shape == (H * 2, W * 4, 3)


@pytest.mark.parametrize("glsl, code", [
    ("c = nothing(c);", "glsl"),
    ("c = vec3(0.0);", "blank"),
    ("c = vec3(1.0);", "blank"),
    ("c = vec3(0.2, 0.5, 0.3);", "blank"),
    ("c = c / 0.0;", "blank"),
])
def test_bad_custom_code_is_refused(gl, tmp_path, glsl, code):
    spec = {"version": 1, "camera": {}, "effects": [], "custom": {"glsl": glsl}}
    with pytest.raises(engine.RenderError) as error:
        engine.render(picture(), spec, 1, W, H, 30, "preview", out=tmp_path / "x.jpg", ctx=gl)
    assert error.value.code == code
    assert not list(tmp_path.iterdir())


def test_too_slow_is_refused(gl, tmp_path):
    with pytest.raises(engine.RenderError) as error:
        engine.render(picture(), SCENES["drain"]["recipe"], 9, 1080, 1920, 30, "final", out=tmp_path / "x.mp4", ctx=gl, limit=2)
    assert error.value.code == "slow"
    assert not list(tmp_path.iterdir())
