"""숏폼 움직임 엔진(scripts/motion).

앞쪽은 GL 없이 돈다(좌표·빈자리·셰이더 글자·카메라). 뒤쪽 '실제로 그리기'는 moderngl과 OpenGL(소프트웨어 Mesa도 됨)이
있어야 해서 없으면 건너뛴다. CI에는 둘 다 없다: 노트북 프로그램만 쓰는 패키지라 백엔드 이미지에 넣지 않았다.
직접 돌리기: apt install libegl1 libegl-mesa0 → pip install -r scripts/motion/requirements.txt -r backend/requirements-dev.txt
"""

import ctypes
import json
from pathlib import Path
import platform
import shutil
import sys
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from motion import camera, depth as depths, engine, geom, recipe, roadway, shader  # noqa: E402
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


def opened():
    """picture()에서 가운데를 잘라 속(어두운 바탕과 노란 관)이 보이는 뒤 그림."""
    out = picture()
    out[150:560, 60:300] = (70, 60, 50)
    out[150:560, 150:230] = (40, 180, 230)
    return out


def plan_of(sample, seconds=None):
    canvas = geom.Canvas(picture(), W, H)
    return shader.Plan(canvas, recipe.normalize(sample["recipe"]), seconds or sample["seconds"],
                       engine._depth_map(ramp(), canvas, picture()), after=geom.Canvas(opened(), W, H).image if "after" in sample else None)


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


def test_big_object_is_cut_quickly():
    """큰 물체 오리기가 하나에 6초라, 여럿이면 그리기도 전에 '너무 느림'이 됐다."""
    import time
    image = np.full((1920, 1080, 3), (90, 95, 100), np.uint8)
    cv2.rectangle(image, (300, 700), (750, 1300), (40, 60, 210), -1)
    begun = time.monotonic()
    alpha, hole = geom.cut_object(image, (260, 660, 790, 1340))
    assert time.monotonic() - begun < 5
    want = np.zeros(alpha.shape, bool)
    want[700:1300, 300:750] = True
    assert ((alpha > 0) & want).sum() / ((alpha > 0) | want).sum() > .93
    assert hole[1000, 500] and not hole[200, 200]


HIDDEN = "// /*\nwhile(true){c.r+=.1;}\n// */\nc=c;"


def test_code_hidden_in_comments_never_reaches_the_driver(tmp_path):
    """'// /*'로 주석처럼 보이게 숨긴 끝없는 반복은 그리기 전에 막아야 한다(그래픽이 멈춘다)."""
    spec = {"version": 1, "camera": {}, "effects": [], "custom": {"glsl": HIDDEN}}
    with pytest.raises(engine.RenderError) as error:  # GL을 열기 전이라 moderngl 없이도 돈다
        engine.render(picture(), spec, 1, W, H, 30, "preview", out=tmp_path / "x.jpg")
    assert error.value.code == "recipe" and "while" in str(error.value)
    assert recipe.strip_comments("a; // 한글\nb; /* 여러\n줄 */ c;").count("\n") == 2
    assert "한글" not in plan_of({"seconds": 1, "recipe": {**spec, "custom": {"glsl": "c *= 1.1; // 한글"}}}).fragment


def test_no_square_by_pow():
    """음수의 pow(x,2.)는 GLSL에서 정해지지 않은 값이라 드라이버에 따라 검은 점이 된다."""
    source = (SCRIPTS / "motion" / "shader.py").read_text(encoding="utf-8")
    body = source.split('"""', 2)[2]
    for start in [i for i in range(len(body)) if body.startswith("pow(", i)]:
        depth, end = 1, start + 4
        while depth:
            depth += {"(": 1, ")": -1}.get(body[end], 0)
            end += 1
        assert not body[start:end].replace(" ", "").endswith(",2.)"), body[start:end]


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
        assert a % 14 == b % 14 == 0 and min(a, b) >= 14 and a * b < 518 * 518 * 2


def road(w=1080, h=1920):
    """결이 있는 단색 도로와 차선·잔디."""
    noise = cv2.GaussianBlur(np.random.default_rng(1).normal(0, 1, (h, w)).astype("f4"), (0, 0), 1.3)
    noise /= noise.std()
    out = np.float32([98, 94, 92]) * np.linspace(.85, 1.1, h, dtype="f4")[:, None, None] + noise[..., None] * 5
    for x in (380, 700):
        cv2.line(out, (x, 0), (int(x + (x - 540) * .6), h), (215, 222, 225), 12, cv2.LINE_AA)
    out[:, :150] = np.float32([60, 120, 80]) + noise[:, :150, None] * 14
    return out


def with_car(clean, cx, cy, w=190, h=230):
    """차 한 대: 번진 그림자(6할 어두움)와 앞 도로에 비친 전조등 빛까지."""
    out = clean.copy()
    yy, xx = np.mgrid[0:clean.shape[0], 0:clean.shape[1]].astype("f4")
    shadow = np.zeros(clean.shape[:2], "f4")
    cv2.ellipse(shadow, ((cx + 18, cy + h * .42), (w * 1.35, h * .55), 0), 1, -1)
    out *= (1 - .6 * cv2.GaussianBlur(shadow, (0, 0), 16))[..., None]
    for side in (-1, 1):
        beam = np.exp(-(((xx - cx - side * w * .3) / (w * .22)) ** 2 + ((yy - cy - h * .85) / (h * .3)) ** 2))
        out += beam[..., None] * np.float32([70, 95, 105])
    cv2.rectangle(out, (cx - w // 2, cy - h // 2), (cx + w // 2, cy + h // 2), (40, 45, 200), -1)
    cv2.rectangle(out, (cx - w // 2 + 18, cy - h // 2 + 20), (cx + w // 2 - 18, cy - 20), (60, 50, 45), -1)
    return out


CARS = {"version": 1, "camera": {"push": 0}, "parallax": 0, "effects": [
    {"type": "move", "path": [[.5, .05, .5], [.5, .95, .5]], "distance": .15,
     "items": [{"box": [.27, .40, .46, .54]}, {"box": [.57, .61, .76, .75]}]}]}


@pytest.fixture(scope="module")
def cars():
    clean = road()
    shown = np.clip(with_car(with_car(clean, 395, 900), 720, 1300), 0, 255).astype("u1")
    return clean, shown, shader.Plan(geom.Canvas(shown, 1080, 1920), recipe.normalize(CARS), 3, None)


def test_moved_car_leaves_no_mark(cars):
    """[메인] 실제 도로 그림에서 차가 떠난 자리에 그림자 얼룩, 전조등 빛, 끊긴 차선이 남았다."""
    clean, shown, plan = cars
    blur = lambda a: cv2.GaussianBlur(np.clip(a, 0, 255).astype("f4"), (0, 0), 4).mean(2)  # noqa: E731
    left, before = np.abs(blur(plan.plate) - blur(clean)), np.abs(blur(shown) - blur(clean))
    for cx, cy, line in ((395, 900, 380), (720, 1300, 700)):
        lane = np.zeros(left.shape, "u1")  # 차선 둘레는 아래에서 따로 본다
        cv2.line(lane, (line, 0), (int(line + (line - 540) * .6), 1920), 1, 40)
        spot = np.zeros(left.shape, bool)
        spot[cy - 280:cy + 400, max(cx - 220, 160):cx + 240] = True
        assert before[spot & (lane == 0)].max() > 60
        assert left[spot & (lane == 0)].max() < 12  # 같은 결을 새로 뿌리기만 해도 11쯤 다르다
        # 차에 가렸던 차선이 이어져 있다
        for y in range(cy - 80, cy + 90, 20):
            x = int(line + (line - 540) * .6 * y / 1920)
            assert plan.plate[y, x].mean() > 150, (cx, y)


def test_lane_survives_rough_ground_and_cars_side_by_side():
    """거친 바닥에서는 결을 자국으로 알아 차선을 못 이었고, 나란히 붙은 차 사이에는 얼룩이 남았다."""
    noise = cv2.GaussianBlur(np.random.default_rng(7).normal(0, 1, (1920, 1080)).astype("f4"), (0, 0), 2.2)
    rough = road() + (noise / noise.std())[..., None] * 13
    shown = np.clip(with_car(with_car(rough, 395, 900), 720, 1300), 0, 255).astype("u1")
    plate = shader.Plan(geom.Canvas(shown, 1080, 1920), recipe.normalize(CARS), 3, None).plate
    for cy, line in ((900, 380), (1300, 700)):
        for y in range(cy - 80, cy + 90, 20):
            x = int(line + (line - 540) * .6 * y / 1920)
            assert plate[y, x - 2:x + 3].mean() > 150, (line, y)
    clean = road()
    shown = np.clip(with_car(with_car(clean, 440, 1000), 670, 1040), 0, 255).astype("u1")
    spec = {**CARS, "effects": [{**CARS["effects"][0], "items": [{"box": [.31, .455, .50, .585]}, {"box": [.525, .475, .715, .605]}]}]}
    plate = shader.Plan(geom.Canvas(shown, 1080, 1920), recipe.normalize(spec), 3, None).plate
    between = np.s_[850:1350, 440:680]
    blur = lambda a: cv2.GaussianBlur(np.clip(a, 0, 255).astype("f4"), (0, 0), 4).mean(2)[between]  # noqa: E731
    assert np.abs(blur(plate) - blur(clean)).max() < 12


STREET = ((300, 420, (40, 45, 200)), (462, 1150, (190, 120, 60)), (800, 800, (60, 160, 210)), (655, 420, (225, 225, 225)))  # 차: 가운데, 색


def street(evening):
    """보도 블록·연석·가로수·노란 중앙선이 있는 길과, 차선·연석·가로수에 바짝 붙은 차 네 대. (차 없는 그림, 차 있는 그림, 도로인 곳)"""
    w, h = 1080, 1920
    yy, xx = np.mgrid[0:h, 0:w].astype("f4")

    def noise(seed, sigma):
        field = cv2.GaussianBlur(np.random.default_rng(seed).normal(0, 1, (h, w)).astype("f4"), (0, 0), sigma)
        return (field / field.std())[..., None]
    clean = np.float32([98, 94, 92]) * np.linspace(.85, 1.1, h, dtype="f4")[:, None, None] + noise(1, 1.3) * 5
    for x, colour in ((380, (215, 222, 225)), (545, (40, 170, 215)), (563, (40, 170, 215))):
        cv2.line(clean, (x, 0), (x + 30, h), colour, 9, cv2.LINE_AA)
    paved = (xx > 205) & (xx < 900)
    blocks = np.float32([176, 178, 182]) + noise(2, 1) * 4
    blocks[(xx % 60 < 3) | (yy % 60 < 3)] = 128
    clean[~paved] = blocks[~paved]
    clean[(xx > 180) & (xx <= 205) | (xx >= 900) & (xx < 925)] = 206
    rng, leaves = np.random.default_rng(4), np.zeros((h, w), "u1")
    for cy in range(150, h, 370):
        for _ in range(60):
            cv2.circle(leaves, (int(960 + rng.normal(0, 42)), int(cy + rng.normal(0, 60))), int(rng.integers(12, 28)), 1, -1)
    clean = np.where(leaves[..., None] > 0, np.float32([52, 118, 70]) * (1 + .25 * noise(6, 4)), clean)
    if evening:
        clean = clean * np.float32([.62, .48, .42])
    out = clean
    for cx, cy, colour in STREET:
        shadow = np.zeros((h, w), "f4")
        cv2.ellipse(shadow, ((cx + 14, cy + 92), (234, 110), 0), 1, -1)
        out = out * (1 - .55 * cv2.GaussianBlur(shadow, (0, 0), 14))[..., None]
        for side in (-1, 1):
            beam = np.exp(-(((xx - cx - side * 54) / 36) ** 2 + ((yy - cy - 187) / 66) ** 2))
            out = out + beam[..., None] * np.float32((40, 105, 150) if evening else (70, 95, 105))
        cv2.rectangle(out, (cx - 90, cy - 110), (cx + 90, cy + 110), colour, -1)
        cv2.rectangle(out, (cx - 72, cy - 90), (cx + 72, cy - 20), (60, 50, 45), -1)
    return *(np.clip(m, 0, 255).astype("u1") for m in (clean, out)), paved & (leaves == 0)


STREET_CARS = {"version": 1, "camera": {"push": 0}, "parallax": 0, "effects": [
    {"type": "move", "path": [[.52, .02, .6], [.52, .98, .6]], "distance": .25,
     "items": [{"box": [round((x - 92) / 1080, 4), round((y - 112) / 1920, 4), round((x + 92) / 1080, 4), round((y + 112) / 1920, 4)]}
               for x, y, _ in STREET]}]}


@pytest.fixture(scope="module", params=[False, True], ids=["낮", "저녁"])
def streets(request):
    clean, shown, paved = street(request.param)
    return clean, shown, paved, shader.Plan(geom.Canvas(shown, 1080, 1920), recipe.normalize(STREET_CARS), 3, None)


def inside(mask, margin=13):
    return cv2.erode(mask.astype("u1"), np.ones((margin, margin), "u1")) > 0


def soft(image):
    return cv2.GaussianBlur(image.astype("f4"), (0, 0), 3).mean(2)


def test_pavement_and_trees_beside_the_cars_stay(streets):
    """[메인] 길가 차에서 보도 블록·연석·가로수까지 '전조등 빛'으로 알아, 하얗고 초록인 얼룩이 차를 따라 번쩍였다."""
    clean, shown, paved, plan = streets
    off = inside(~paved)
    for cx, cy, _ in STREET:
        off[cy - 125:cy + 126, cx - 105:cx + 106] = False  # 차가 있던 자리
    assert np.abs(soft(plan.plate) - soft(shown))[off].max() < 20  # 옛 방식은 보도 무늬를 옮겨 심어 60을 넘었다
    (where,) = plan.paved.values()
    assert where[off & inside(~paved, 21)].max() < .05  # 도로 밖에는 빛·그림자를 곱하지 않는다
    assert where[inside(paved, 21)].mean() > .95


def slanted(shown):
    """길을 35도 돌려 줄인 그림과 레시피, 돌린 행렬."""
    spin = cv2.getRotationMatrix2D((540, 900), 35, .62)
    turned = cv2.warpAffine(shown, spin, (1080, 1920), borderMode=cv2.BORDER_REFLECT)
    at = lambda x, y: (spin @ [x, y, 1]) / [1080, 1920]  # noqa: E731
    boxes = []
    for x, y, _ in STREET:
        corners = np.array([at(x + a, y + b) for a in (-92, 92) for b in (-112, 112)])
        boxes.append({"box": [round(float(v), 4) for v in (*corners.min(0), *corners.max(0))]})
    move = {**STREET_CARS["effects"][0], "items": boxes, "path": [[*map(float, at(560, y)), .37] for y in (40, 1880)]}
    return turned, recipe.normalize({**STREET_CARS, "effects": [move]}), spin


def test_car_on_a_slanted_road_leaves_the_kerb(streets):
    """비스듬한 길에서는 상자에 보도가 함께 들어가, 연석 조각이 차에 딸려 가고 그 자리가 도로색으로 패였다."""
    _, shown, paved, _ = streets
    turned, sheet, spin = slanted(shown)
    plan = shader.Plan(geom.Canvas(turned, 1080, 1920), sheet, 3, None)
    # 빨간 차 왼쪽의 보도(차 몸체 밖): 판에서도 그대로이고 차가 들고 가지 않는다
    beside = np.zeros(paved.shape, "u1")
    cv2.fillPoly(beside, [np.int32([spin @ [x, y, 1] for x, y in ((120, 290), (196, 290), (196, 560), (120, 560))])], 1)
    beside = beside > 0
    worst = np.abs(soft(plan.plate) - soft(turned))[beside].max()
    assert worst < 35, (worst, why(plan))
    assert plan.cutouts[0][0][beside].max() < .1, why(plan)


@pytest.mark.parametrize("seed", [1, 2])
def test_one_level_of_noise_keeps_the_slanted_kerb(seed):
    """[이슈 200] 색이 한 단계만 달라도 차 옆 연석에 걸친 가는 빈자리 둘레로 도로색이 번져 연석이 패였다(차이 47)."""
    _, shown, paved = street(False)
    noisy = np.clip(shown.astype(int) + np.random.default_rng(seed).integers(-1, 2, shown.shape), 0, 255).astype("u1")
    test_car_on_a_slanted_road_leaves_the_kerb((None, noisy, paved, None))


def test_a_stripe_of_just_the_limit_is_never_the_road_edge():
    """[이슈 238] 세 칸짜리 줄(차선)의 틈이 도로 끝으로 볼 문턱(반너비의 .11)과 똑같아, 너비의 끝자리에 따라 도로 끝이 되기도 하고 안 되기도 했다."""
    middle = roadway.COUNT // 2

    def edge(wide, stripe):
        k, state = np.linspace(-roadway.SPAN * wide, roadway.SPAN * wide, roadway.COUNT), np.zeros(roadway.COUNT, int)
        state[middle - 40:middle + 41] = 1
        state[middle + 34:middle + 34 + stripe] = 0
        eye = SimpleNamespace(across=lambda *a: (k, state, np.ones((roadway.COUNT, 3))), ends=lambda *a: roadway._Eye.ends(None, *a))
        return roadway._measure(eye, None, None, wide, np.ones(3))[0][1] / wide
    wides = np.random.default_rng(1).uniform(20, 900, 300)
    assert {round(edge(w, 3), 6) for w in wides} == {round(40.5 * .0275, 6)}  # 차선 너머의 진짜 끝
    assert {round(edge(w, 4), 6) for w in wides} == {round(33.5 * .0275, 6)}


@pytest.mark.parametrize("scene", ["비스듬한 길", "위에서 본 길"])
def test_last_digits_do_not_choose_the_road(scene, monkeypatch):
    """[이슈 238] CPU마다 행렬 계산의 끝자리(1e-15쯤)가 달라, 같은 그림에서 다른 길을 찾았다. 비스듬한 길에서는 맞게 적힌 길을 버려
    연석이 차에 딸려 갔다(CI의 AMD에서 차이 86.6. OPENBLAS_CORETYPE=Haswell이면 어디서나 같은 값). 끝자리를 흔들어도 같은 길이어야 한다."""
    if scene == "비스듬한 길":
        image, sheet, _ = slanted(street(False)[1])
    else:
        _, image, found = drive("위")
        sheet = drive_recipe("위", found)
    canvas, effect = geom.Canvas(image, 1080, 1920), sheet["effects"][0]
    soften, polyfit, seen = roadway._soften, np.polyfit, []
    for seed in range(7):
        rng = np.random.default_rng(1000 + seed)
        shake = lambda m, rng=rng: m * (1 + (1e-14 * rng.uniform(-1, 1, np.shape(m)) if seed else 0))  # noqa: E731
        monkeypatch.setattr(roadway, "_soften", lambda *a, shake=shake: shake(soften(*a)))
        monkeypatch.setattr(np, "polyfit", lambda *a, shake=shake: shake(polyfit(*a)))
        path = geom.travel_path(canvas, effect["path"])
        strip = roadway.trace(canvas.image, path, [canvas.box(it["box"]) for it in effect["items"]])
        seen.append((type(strip.path).__name__, strip.path.o if strip.path else np.zeros((1, 3)), strip.known))
    kinds, paths, known = zip(*seen)
    assert len(set(kinds)) == 1 and kinds[0] != "NoneType", (kinds, blas())
    assert len({p.shape for p in paths}) == 1, ([p.shape for p in paths], blas())
    assert max(np.abs(p - paths[0]).max() for p in paths) < .01 and np.allclose(known, known[0]), blas()


def test_street_lights_and_yellow_line_leave_no_mark(streets):
    """[메인] 주황 전조등이 걸러져 두 줄로 남고, 노란 중앙선은 조각이 떠서 차를 따라갔다."""
    clean, shown, paved, plan = streets
    left, before = np.abs(soft(plan.plate) - soft(clean)), np.abs(soft(shown) - soft(clean))
    lines = np.zeros(paved.shape, "u1")
    for x in (380, 545, 563):
        cv2.line(lines, (x, 0), (x + 30, 1920), 1, 30)
    lamps = np.zeros(paved.shape, bool)
    for cx, cy, _ in STREET:
        lamps[cy + 120:cy + 330, cx - 110:cx + 110] = True
    lamps &= inside(paved, 31) & (lines == 0)
    assert before[lamps].max() > 60 and left[lamps].max() < 20 and left[lamps].mean() < 4
    for y in range(0, 1920, 20):  # 노란 두 줄이 노란 채로 이어져 있다
        for x in (545, 563):
            blue, green, red = plan.plate[y, int(x + 30 * y / 1920)].astype(float)
            assert (green + red) / 2 > 1.4 * blue, (x, y)
    assert all(it["halo"] for it in plan.sprites[0]["items"])  # 넷 다 제 그림자·빛을 데리고 간다


def test_shadow_and_light_travel_with_the_car(cars):
    (item, other) = cars[2].sprites[0]["items"]
    assert item["halo"] and other["halo"] and len(cars[2].fields) == 1
    assert cars[2].fields[0][..., :3].min() < -.35 and cars[2].fields[0][..., :3].max() > .5  # 그림자와 빛이 모두 담겼다


def test_grass_beside_the_road_is_not_a_shadow():
    """물체 옆의 다른 바닥(잔디)을 그림자로 알고 도로 색으로 바꾸지 않는다."""
    clean = road()
    shown = np.clip(with_car(clean, 290, 900), 0, 255).astype("u1")
    spec = {**CARS, "effects": [{**CARS["effects"][0], "items": [{"box": [.17, .40, .37, .54]}]}]}
    plate = shader.Plan(geom.Canvas(shown, 1080, 1920), recipe.normalize(spec), 3, None).plate
    grass = np.s_[700:1200, :110]
    assert np.abs(plate[grass].astype("f4").mean((0, 1)) - clean[grass].mean((0, 1))).max() < 6


# ---- 실제로 그리기
# ---- 원근이 있는 낮 도로. 차의 크기가 거리마다 다르고, 어두운 차·차선에 걸친 차·뒷모습이 섞여 있다
def beside(q, y):
    """길 옆자리 q(-1~1)의 가로 자리(화면 높이 y에서)."""
    return 560 + q * (60 + 470 * (y - 250) / 1670)


# 옆자리, 바퀴가 닿는 높이, 색(파랑·초록·빨강)
HIGHWAY = {"은색": (-.5, 620, (188, 186, 182)), "진회색": (.55, 900, (66, 62, 60)), "검은 SUV": (-.48, 1150, (26, 25, 24)),
           "차선에 걸침": (.02, 1420, (150, 70, 40)), "흰색": (.62, 1560, (226, 228, 228))}


def seat(name):
    q, y, _ = HIGHWAY[name]
    size = .12 + .88 * (y - 250) / 1670
    return beside(q, y), y, 330 * size, 270 * size


def highway(level, sun):
    """차 없는 그림, 차가 있는 그림, 길(연석 안쪽), 차선 둘레를 뺀 길. level: 아스팔트의 밝기, sun: 옆으로 진 햇빛 그림자의 세기."""
    rng = np.random.default_rng(1)
    yy, xx = np.mgrid[0:1920, 0:1080].astype("f4")
    half = 60 + 470 * (yy - 250).clip(0) / 1670
    q = (xx - 560) / half
    blur = lambda a, s: cv2.GaussianBlur(a, (0, 0), s)  # noqa: E731
    grit = blur(rng.normal(0, 1, (1920, 1080)).astype("f4"), 1.2)
    clean = np.float32([1.04, 1, .97]) * level * np.linspace(1.12, .94, 1920, dtype="f4")[:, None, None] + (grit / grit.std())[..., None] * 4
    paved = (np.abs(q) < 1.12) & (yy > 250)
    clean[~paved] = (84, 128, 112)
    clean[(np.abs(q) >= 1.12) & (np.abs(q) < 1.2) & (yy > 250)] = 176
    clean[yy < 250] = (214, 200, 184)
    dash = (np.log((yy - 150).clip(1)) * 7) % 1 < .5
    clean[paved & ((np.abs(np.abs(q) - 1.02) < .014) | ((np.abs(q) < .013) & dash))] = (214, 218, 220)
    clean = blur(clean, .7)
    shade, cars = np.ones((1920, 1080, 3), "f4"), np.zeros((1920, 1080), "u1")
    for name in HIGHWAY:
        x, y, w, h = seat(name)
        for (cx, cy), wide, tall, dark, soft_ in (((x + w * .06, y - h * .02), 1.22, .34, .62, .06), ((x, y - h * .03), .98, .17, .7, .02)):
            spot = np.zeros((1920, 1080), "f4")  # 차 밑에 닿은 그림자: 가운데는 거의 검고 가장자리는 번진다
            cv2.ellipse(spot, ((cx, cy), (w * wide, h * tall), 0), 1, -1)
            shade *= 1 - dark * blur(spot, max(w * soft_, 1))[..., None]
        if sun:
            spot = np.zeros((1920, 1080), "f4")
            cv2.fillPoly(spot, [np.int32([(x - w * .4, y), (x + w * .45, y), (x + w * 1.15, y - h * .22), (x + w, y - h * .5), (x + w * .3, y - h * .45)])], 1)
            shade *= 1 - blur(spot, max(w * .02, 1))[..., None] * sun * np.float32([.8, .95, 1])
    shown = np.where(paved[..., None], clean * shade, clean)
    for name, (_, _, colour) in HIGHWAY.items():
        x, y, w, h = seat(name)
        for part, tone in ((((-.43, -.12), (-.43, 0), (-.27, 0), (-.27, -.12)), (18, 18, 18)), (((.43, -.12), (.43, 0), (.27, 0), (.27, -.12)), (18, 18, 18)),
                           (((-.5, -.55), (-.47, -.1), (.47, -.1), (.5, -.55), (.36, -.98), (-.36, -.98)), colour),
                           (((-.4, -.58), (.4, -.58), (.31, -.92), (-.31, -.92)), (62, 54, 48)),
                           (((-.47, -.48), (-.33, -.48), (-.33, -.36), (-.47, -.36)), (50, 50, 190)), (((.47, -.48), (.33, -.48), (.33, -.36), (.47, -.36)), (50, 50, 190))):
            cv2.fillPoly(shown, [np.int32([((x + a * w) * 16, (y + b * h) * 16) for a, b in part])], tone, cv2.LINE_AA, 4)
    # 가장자리 차선 바깥(연석 옆)에 진 그림자는 아직 남는다: 도로인지 확실하지 않은 곳에는 손대지 않는다
    plain = inside(paved, 9) & (np.abs(q) < 1) & (np.min([np.abs(q - at) for at in (-1.02, 0, 1.02)], axis=0) * half > 16)
    return *(np.clip(m, 0, 255).astype("u1") for m in (clean, blur(shown, .7))), paved, plain


def highway_cars(pad, camera_=None, distance=.25):
    """pad: 레시피의 상자가 차보다 큰(음수면 작은) 비율. Claude가 적는 상자는 딱 맞지 않는다."""
    items = [{"box": [round(v, 4) for v in ((x - w * (.5 + pad)) / 1080, (y - h * (1 + pad)) / 1920, (x + w * (.5 + pad)) / 1080, (y + h * pad) / 1920)]}
             for x, y, w, h in map(seat, HIGHWAY)]
    path = [[beside(0, y) / 1080, y / 1920, 2 * (60 + 470 * (y - 250) / 1670) / 1080] for y in (290, 700, 1200, 1900)]
    return recipe.normalize({"version": 1, "camera": camera_ or {"push": 0}, "parallax": 0,
                             "effects": [{"type": "move", "path": path, "distance": distance, "items": items}]})


@pytest.fixture(scope="module", params=[(92, .5, -.05), (92, .5, .14), (58, .5, .14)], ids=["작은 상자", "큰 상자", "어두운 아스팔트"])
def highways(request):
    level, sun, pad = request.param
    clean, shown, paved, plain = highway(level, sun)
    return clean, shown, paved, plain, shader.Plan(geom.Canvas(shown, 1080, 1920), highway_cars(pad), 3, None)


def left_spot(name, plain):
    """차와 그림자가 있던 자리(차선 둘레는 빼고)."""
    x, y, w, h = seat(name)
    spot = np.zeros(plain.shape, bool)
    spot[int(y - h * 1.1):int(y + h * .4), max(int(x - w * .85), 0):int(x + w * 1.25)] = True
    return spot & plain


def blas():
    """NumPy의 행렬 계산(OpenBLAS)이 고른 CPU 종류. 같은 값을 OPENBLAS_CORETYPE에 주면 그 기계의 끝자리가 다른 기계에서도 나온다."""
    for lib in (Path(np.__file__).parents[1] / "numpy.libs").glob("*openblas*"):
        try:
            name = ctypes.CDLL(str(lib)).scipy_openblas_get_corename64_
        except (OSError, AttributeError):
            continue
        name.restype = ctypes.c_char_p
        return name().decode()
    return "모름"


def why(plan):
    """도로 시험의 실패 글: 적힌 길을 버렸는지(roadway.steer의 알림), 그 판단에 쓴 옆자리 어긋남(DRIFT를 넘으면 버린다), CPU."""
    strip, path, effect, drift = plan.strips[0], plan.written[0], plan.recipe["effects"][0], []
    for item in effect["items"] if getattr(strip, "path", None) is not None else []:
        x0, y0, x1, y1 = bounds = plan.canvas.box(item["box"])
        it = {"dir": item["dir"], "bounds": bounds, "center": ((x0 + x1) / 2, (y0 + y1) / 2), "ahead": (y1 - y0) / 2, "across": min(x1 - x0, y1 - y0) / 2}
        it["angle"] = path.at(path.project(*it["center"])[0])[3]
        plan.depart(it, path)
        base = np.mean(roadway._seats(strip, it))
        drift.append(round(float(max((abs(row[2] - base) for row in roadway.follow(strip, path, it, effect) if row[4]), default=0)), 3))
    cpuinfo = Path("/proc/cpuinfo")
    cpu = next((line.split(":", 1)[1].strip() for line in cpuinfo.read_text().splitlines() if line.startswith("model name")), "") if cpuinfo.exists() else platform.processor()
    return (f"알림={plan.warnings} 옆자리 어긋남={drift} (DRIFT={roadway.DRIFT}) 잰 구간={getattr(strip, 'known', None)} "
            f"CPU={cpu} OpenBLAS={blas()} [{cv2.getCPUFeaturesLine()}] IPP={cv2.ipp.useIPP()} numpy={np.__version__} cv2={cv2.__version__}")


@pytest.mark.parametrize("seed", [6, 30])
def test_one_level_of_noise_keeps_the_written_road(seed):
    """[이슈 200] 색이 한 단계만 달라도(CPU마다 계산 끝자리가 다르다) 곧은 길을 버리고 잘못 찾은 길로 차를 보냈다.
    화면 밖으로 나간 가장자리 때문에 한쪽만 본 끝의 방향을 화면 밖까지 늘인 탓이었다."""
    clean, shown, _, plain = highway(92, .5)
    noisy = np.clip(shown.astype(int) + np.random.default_rng(seed).integers(-1, 2, shown.shape), 0, 255).astype("u1")
    plan = shader.Plan(geom.Canvas(noisy, 1080, 1920), highway_cars(-.05), 3, None)
    assert not plan.warnings, why(plan)
    left = np.abs(soft(plan.plate) - soft(clean))
    assert max(left[left_spot(name, plain)].max() for name in HIGHWAY) < 15, why(plan)


def test_cars_on_dark_asphalt_leave_no_patch(highways):
    """[메인] 도로 그림에서 차 밑 그림자가 네모·활 모양의 어두운 자국으로, 진회색 차의 테두리가 옅은 네모로 남았다."""
    clean, shown, _, plain, plan = highways
    left, before = np.abs(soft(plan.plate) - soft(clean)), np.abs(soft(shown) - soft(clean))
    for name in HIGHWAY:
        spot = left_spot(name, plain)
        assert before[spot].max() > 40, name
        assert left[spot].max() < 15 and left[spot].mean() < 2.5, (name, left[spot].max(), left[spot].mean(), why(plan))  # 같은 결을 새로 뿌리기만 해도 8쯤 다르다


@pytest.mark.parametrize("light,box,path", [
    (150, [.4895, .2, .5105, .8], [[.5, .02, .3], [.5, .98, .3]]), (230, [.07, .4895, .93, .5105], [[.02, .5, .3], [.98, .5, .3]])], ids=["세로", "가로"])
def test_thin_bright_thing_along_the_way_is_not_a_lane(light, box, path):
    """[메인] 길 방향으로 놓인 가늘고 밝은 물체(파이프·빛줄기)를 통째로 차선으로 보고 떼어 내 오류가 났다."""
    image = np.full((1920, 1080, 3), 90, "u1")
    if box[2] - box[0] < .1:
        image[:, 533:547] = light
    else:
        image[953:967, 54:1027] = light  # 상자보다 조금 길다
    plan = shader.Plan(geom.Canvas(image, 1080, 1920), recipe.normalize({"version": 1, "camera": {"push": 0}, "parallax": 0, "effects": [
        {"type": "move", "path": path, "distance": .2, "items": [{"box": box}]}]}), 3, None)
    assert plan.cutouts[0][0][image[..., 0] == light].mean() > .4  # 물체가 오려져 있다
    assert all("): 도로" in w for w in plan.warnings)  # 한 가지 색뿐인 그림에는 도로 가장자리가 없어 거리만 줄인다


def test_thing_with_nothing_left_is_skipped(monkeypatch):
    """떼어 내고 남은 것이 없는 물체는 그것만 빼고, 나머지는 그대로 움직인다."""
    _, shown, _, _ = highway(92, 0)
    real, seen = geom.Road.trim, []

    def trim(self, image, alpha):
        seen.append(1)
        return alpha * 0 if len(seen) == 1 else real(self, image, alpha)

    monkeypatch.setattr(geom.Road, "trim", trim)
    plan = shader.Plan(geom.Canvas(shown, 1080, 1920), highway_cars(.03), 3, None)
    assert len(plan.sprites[0]["items"]) == len(HIGHWAY) - 1 and any("못 오림" in w for w in plan.warnings)
    x, y, w, h = map(int, seat("은색"))
    assert (plan.plate[y - h // 2, x - w // 4:x + w // 4] == shown[y - h // 2, x - w // 4:x + w // 4]).all()  # 뺀 차는 제자리에 그대로
    monkeypatch.setattr(geom.Road, "trim", lambda self, image, alpha: alpha * 0)
    assert "못 오림" in " ".join(shader.Plan(geom.Canvas(shown, 1080, 1920), highway_cars(.03), 3, None).warnings)


def test_left_place_is_as_bright_as_the_road_around_it(highways):
    """떠난 자리(차 밑과 옆으로 진 그림자)와 바로 옆 도로의 밝기 차이가 차가 없던 도로와 같아야 한다. 사람 눈에 띄는 것은 이 차이다."""
    clean, _, paved, plain, plan = highways
    now, true = soft(plan.plate), soft(clean)
    for name in HIGHWAY:
        x, y, w, h = seat(name)
        around = left_spot(name, plain)
        around = (cv2.dilate(around.astype("u1"), np.ones((61, 61), "u1")) > 0) & ~around & plain
        for part, (x0, x1, y0, y1) in {"차 밑": (-.45, .45, -.12, .1), "옆 그림자": (.55, 1.05, -.42, -.2)}.items():
            spot = np.zeros(plain.shape, bool)
            spot[int(y + h * y0):int(y + h * y1), max(int(x + w * x0), 0):int(x + w * x1)] = True
            spot &= plain
            if spot.sum() < 50:
                continue
            gap = (now[spot].mean() - now[around].mean()) - (true[spot].mean() - true[around].mean())
            assert abs(gap) < 3, (name, part, gap)


def test_hidden_lane_is_joined_straight(highways):
    """[메인] 검은 SUV에 가렸던 차선이 가는 빗금으로 이어졌다. 흰 차에 가린 오른쪽 차선이 제 굵기로 제자리에 있어야 한다."""
    clean, _, _, _, plan = highways
    x, y, w, h = seat("흰색")
    for row in range(int(y - h * .9), int(y), 12):
        at, half = beside(1.02, row), 60 + 470 * (row - 250) / 1670
        a, b = int(at - half * .06), int(at + half * .06)
        now, true = (m[row, a:b].astype("f4").mean(1) for m in (plan.plate, clean))
        middle = (true.max() + true.min()) / 2
        assert abs((now > middle).sum() - (true > middle).sum()) <= 5, (row, (now > middle).sum(), (true > middle).sum(), why(plan))
        off = abs(np.where(now > middle)[0].mean() - np.where(true > middle)[0].mean())
        assert off < 3.5, (row, off, why(plan))


# ---- 속이 드러남(뒤 그림)
PUMP = SCENES["pump"]


@pytest.fixture(scope="module")
def pump():
    """견본 펌프의 앞 그림·뒤 그림·깊이(540×960). 두 그림은 몸통 앞판의 창 안에서만 다르다."""
    front, depth, extra = make_pictures.pump()
    front, after = (np.clip(cv2.resize(m, (540, 960), interpolation=cv2.INTER_AREA), 0, 255).astype(np.uint8) for m in (front, extra["after"]))
    return front, after, cv2.resize(depth.astype("f4"), (540, 960))


def pump_plan(pump, effects, front=None, use_after=True, camera_=None, seconds=4):
    image = pump[0] if front is None else front
    canvas = geom.Canvas(image, 270, 480)
    spec = recipe.normalize({**PUMP["recipe"], "effects": effects, **({"camera": camera_} if camera_ else {})})
    after = engine._after_picture(pump[1], image, 270, 480) if use_after else None
    return shader.Plan(canvas, spec, seconds, engine._depth_map(pump[2], canvas, image), after=after)


def test_reveal_place_follows_what_really_changed(pump):
    """눈대중 polygon이 조금 커도 안 바뀐 바탕과 손은 앞 그림 그대로, 달라진 곳은 온전히 뒤 그림이다."""
    canvas = geom.Canvas(pump[0], 270, 480)
    after = engine._after_picture(pump[1], pump[0], 270, 480)
    differs = np.abs(canvas.image.astype(int) - after).max(2)
    for area in ({}, {"polygon": PUMP["recipe"]["effects"][0]["polygon"]}, {"polygon": [[.1, .3], [.95, .3], [.95, .9], [.1, .9]]}):
        mask = geom.reveal_mask(canvas, after, area)
        assert np.quantile(mask[differs > 40], .001) > .98  # 손가락 사이의 점 몇 개는 빼고
        h, w = mask.shape
        assert mask[: int(h * .3)].max() < .01 and mask[int(h * .85):].max() < .01 and mask[:, : int(w * .1)].max() < .01
    behind = geom.reveal_mask(canvas, after, {"behind": [{"box": [.7, .5, 1, .66]}]})
    assert behind[int(.58 * h), int(.76 * w)] < .01


def test_tone_of_the_after_picture_is_matched(pump):
    """뒤 그림이 통째로 조금 밝게 그려져도 드러난 자리 둘레에서 색이 튀지 않는다. 크게 다르면 손대지 않는다."""
    front, after = pump[0], pump[1]
    fixed = geom.match_tone(front, np.clip(after.astype(int) + 7, 0, 255).astype(np.uint8))
    assert np.abs(fixed[:200].astype(int) - front[:200]).mean() < 1.2
    assert geom.match_tone(front, front) is front
    dark = geom.match_tone(front, np.clip(after.astype(int) - 20, 0, 255).astype(np.uint8))
    assert geom.changed(front, dark).mean() < 1.15 * geom.changed(front, after).mean()  # 바탕까지 통째로 바뀐 곳으로 보지 않는다


def test_same_picture_twice_only_warns(pump):
    """뒤 그림이 앞 그림과 같으면 드러낼 것이 없다: 오류 없이 앞 그림만."""
    plan = pump_plan((pump[0], pump[0], pump[2]), PUMP["recipe"]["effects"][:1])
    assert plan.after is None and any("reveal" in w for w in plan.warnings)
    assert "uniform sampler2D aft" not in plan.fragment


def test_old_recipes_draw_with_the_same_shader():
    """뒤 그림이 없는 예전 레시피의 셰이더에는 새 부품이 한 글자도 섞이지 않는다."""
    assert shader.PIC in plan_of(SCENES["drain"]).fragment and "aft" not in plan_of(SCENES["drain"]).fragment


def test_after_picture_must_fit(pump):
    with pytest.raises(engine.RenderError) as error:
        engine._after_picture(pump[1][:700], pump[0], 270, 480)
    assert error.value.code == "source"


def test_camera_place_and_spot_are_opposite():
    v = camera.view(recipe.normalize({"version": 1, "camera": {"zoom": [1, 1.3], "pan": [.02, .05], "focus": [.4, .7]}, "effects": []})["camera"], .7, 1.1)
    x, y = camera.place(v, camera.spot(v, (.3, .8)))
    assert abs(x - .3) < 1e-6 and abs(y - .8) < 1e-6


# ---- 달리는 차: 위에서 본 길과 낮은 시점의 길 (#160)
ROAD = {"위": [(240, 1350, 120, 250, (40, 40, 190), 1), (440, 620, 120, 250, (225, 225, 225), 1), (640, 1150, 120, 250, (150, 90, 40), -1)],
        "낮은": [(482, 946, 75, 62, (200, 200, 200), -1), (639, 1073, 127, 104, (50, 50, 190), 1), (814, 1595, 339, 278, (150, 80, 35), 1)]}
FAR = 540, 760  # 낮은 시점의 길에서 차선이 모이는 점


def drive(view):
    """(차 없는 그림, 차 있는 그림, 차마다 (가운데, 폭, 높이, 방향)). 낮은 시점은 (x, 바퀴 자리 y)로 적혀 있다."""
    yy, xx = np.mgrid[0:1920, 0:1080].astype("f4")
    grain = lambda seed, size: cv2.GaussianBlur(np.random.default_rng(seed).normal(0, 9 * size, (1920, 1080)).astype("f4"), (0, 0), size)[..., None]  # noqa: E731
    image, grass = np.float32([90, 89, 87]) + grain(1, 1.2), np.float32([62, 111, 80]) + grain(3, 3)
    if view == "위":
        side = np.abs(xx - 540)
        image = np.where(side[..., None] > 430, grass, image)
        image[(np.abs(side - 400) < 6) | (np.abs(side - 200) < 5) & (yy % 180 < 90)] = 225
        image[side < 5] = 70, 190, 225
    else:
        near = np.maximum((yy - FAR[1]) / 1160, 1e-3)
        side = np.abs(xx - FAR[0]) / (760 * near)
        image = np.where(side[..., None] > 1, grass, image)
        image[(np.abs(side - .95) < .012) | (side < .012) & (np.log(near) * 3.2 % 1 < .45)] = 225
        image[yy < FAR[1]] = 225, 200, 170
    clean, cars = image.copy(), []
    for x, y, w, h, color, way in ROAD[view]:
        shade = np.zeros((1920, 1080), "f4")
        if view == "위":
            cv2.rectangle(shade, (x - w // 2 + 22, y - h // 2 + 16), (x + w // 2 + 22, y + h // 2 + 16), 1, -1)
            corners, glass = [(-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5)], [(-.4, -.25), (.4, -.25), (.4, .25), (-.4, .25)]
        else:
            cv2.ellipse(shade, (x, y - 2), (int(w * .55), max(int(h * .1), 4)), 0, 0, 360, 1, -1)
            y -= h // 2
            corners, glass = [(-.37, -.5), (.37, -.5), (.5, 0), (.48, .5), (-.48, .5), (-.5, 0)], [(-.32, -.44), (.32, -.44), (.4, -.1), (-.4, -.1)]
        image = image * (1 - .6 * cv2.GaussianBlur(shade, (0, 0), 5 if view == "위" else max(.02 * w, 1)))[..., None]
        for part, paint in ((corners, color), (glass, (50, 46, 42))):
            cv2.fillPoly(image, [np.int32([(x + a * w, y + b * h) for a, b in part])], paint, cv2.LINE_AA)
        cars.append(((x, y), w, h, way))
    return (*(np.clip(cv2.GaussianBlur(m, (0, 0), .7), 0, 255).astype("u1") for m in (clean, image)), cars)


# Claude가 눈대중으로 적은 길: 너비가 실제 길과도, 서로도 맞지 않는다
GUESSED = {"위": [[.5, 0, .75], [.5, .5, .75], [.5, 1, .75]], "낮은": [[.5, .44, .15], [.5, .6, .45], [.5, .8, .7], [.5, 1, .8]]}


class Drive(shader.Plan):
    def halos(self, items, index, paved):
        self.carried = [it["halo"] for it in items]  # 텍스처에 담고 나면 지운다
        super().halos(items, index, paved)


def drive_recipe(view, found, path=None):
    items = [{"box": [(x - .54 * w) / 1080, (y - .54 * h) / 1920, (x + .54 * w) / 1080, (y + .54 * h) / 1920], "dir": way} for (x, y), w, h, way in found]
    spec = {"version": 1, "camera": {"push": .14}, "parallax": .6, "effects": [{"type": "move", "path": path or GUESSED[view], "items": items}]}
    return recipe.normalize(spec)


def drive_plan(view, depth=None, path=None, cars=None):
    clean, shown, found = drive(view)
    return clean, shown, found, Drive(geom.Canvas(shown, 1080, 1920), drive_recipe(view, found, path), 4, depth)


@pytest.fixture(scope="module", params=list(ROAD))
def drives(request):
    return (request.param, *drive_plan(request.param))


def test_driving_cars_leave_a_clean_road(drives):
    """낮은 시점에서 앞뒤로 늘어선 차의 자리를 풀밭색·검은 얼룩으로 메웠다(차마다 평균 6~16). 뭉갠 그림의 차이로 잰다."""
    view, clean, shown, cars, plan = drives
    left, before = np.abs(soft(plan.plate) - soft(clean)), np.abs(soft(shown) - soft(clean))
    for (x, y), w, h, _ in cars:
        spot = np.s_[int(y - .7 * h):int(y + .8 * h), int(x - .7 * w):int(x + .8 * w)]
        assert left[spot].mean() < min(3.5, .6 * before[spot].mean()), view


def test_grass_behind_a_big_car_stays_grass(drives):
    """큰 차가 가렸던 풀밭 조각을 도로색으로 메워 길이 옆으로 불룩했다."""
    view, clean, _, _, plan = drives
    if view == "낮은":
        yy, xx = np.mgrid[0:1920, 0:1080]
        grass = (xx - FAR[0] > 1.03 * 760 * (yy - FAR[1]) / 1160) & (yy > 1322) & (yy < 1420) & (xx < 965)
        tint = lambda m: (m[..., 1].astype("f4") - m[..., 2])[grass].mean()  # noqa: E731
        assert grass.sum() > 800 and tint(plan.plate) > .7 * tint(clean)


def test_driving_cars_follow_the_lane_in_perspective(drives):
    view, _, _, cars, plan = drives
    sprite, far = plan.sprites[0], np.array(FAR)
    for n, it in enumerate(sprite["items"]):
        (x, y), w, h, way = min(cars, key=lambda c: abs(c[0][0] - it["center"][0]))
        spots = np.array([sprite["place"](t)[n][:3] for t in np.linspace(0, 1, 9)])
        assert (np.diff(spots[:, 1]) * way > 0).all()  # 거꾸로 가거나 멈추지 않는다
        if view == "위":
            assert np.ptp(spots[:, 0]) < 3 and np.ptp(spots[:, 2]) < .01  # 제 차선 그대로, 크기 그대로
            assert np.ptp(spots[:, 1]) > 2.5 * h
        else:
            # 모이는 점에서 본 방향은 그대로이고, 크기는 거기까지의 거리에 비례한다
            away, here = spots[:, :2] - far, np.array([x, y]) - far
            lean = np.degrees(np.arctan2(away[:, 0], away[:, 1]) - np.arctan2(*here))
            assert np.abs(lean).max() < 1.5
            assert np.abs(away[:, 1] / here[1] / spots[:, 2] - 1).max() < .05
            assert spots[:, 2].max() / spots[:, 2].min() > 1.5


def test_shadow_travels_with_the_driving_car(drives):
    """바퀴 자리 그림자가 차에 딸려 간다: 차 바로 밑(위에서 본 길은 오른쪽)이 오린 조각이든 옮길 배율이든 바닥보다 어둡고,
    그 배율을 곱하는 도로에 구멍이 없다(구멍을 지날 때마다 그림자가 이가 빠졌다)."""
    view, clean, shown, cars, plan = drives
    for it, ((x0, y0, _, _), carry) in zip(plan.sprites[0]["items"], plan.carried):
        (x, y), w, h, _ = min(cars, key=lambda c: abs(c[0][0] - it["center"][0]))
        px, py = (int(x + w / 2) + 12, int(y)) if view == "위" else (int(x), int(y + h / 2))
        spot = np.s_[py - 1:py + 4, px - 1:px + 2]
        there = np.s_[py - 1 - y0:py + 4 - y0, px - 1 - x0:px + 2 - x0]
        solid = plan.cutouts[0][0][spot]
        seen = solid * shown[spot].mean(2) + (1 - solid) * carry[there].mean(2) * clean[spot].mean(2)
        assert seen.mean(1).min() < .75 * clean[spot].mean(), (view, w)
    (paved,) = plan.paved.values()
    count, marks = cv2.connectedComponents((paved < .9).astype("u1"))
    edge = set(np.unique(np.r_[marks[0], marks[-1], marks[:, 0], marks[:, -1]]))
    assert not set(range(1, count)) - edge  # 도로 밖(화면 끝에 닿은 곳) 말고는 비어 있지 않다


def test_cars_do_not_ride_over_their_old_bump():
    """차가 있던 자리의 깊이가 남아, 다가가는 카메라에서 빈 도로가 볼록하고 그 위를 지나는 차가 휘었다."""
    depth = np.full((480, 270), .45, "f4")
    for x, y, w, h, *_ in ROAD["위"]:
        depth[(y - h // 2) // 4:(y + h // 2) // 4, (x - w // 2) // 4:(x + w // 2) // 4] = .8
    plan = drive_plan("위", depth)[-1]
    assert np.ptp(plan.depth[..., 1]) < .02 and depth.max() > .79
    ground = np.repeat(np.linspace(0, 1, 480, dtype="f4")[:, None], 270, 1)  # 차가 없는 곳의 깊이는 그대로
    assert np.abs(drive_plan("위", ground)[-1].depth[..., 1] - ground).max() < .03


def test_guessed_widths_are_fitted_to_the_picture():
    """너비를 어떻게 어림해도 차는 그림의 차선이 모이는 점을 보고 간다. 위에서 본 길과 굽은 길은 적은 그대로."""
    canvas = geom.Canvas(drive("낮은")[1], 1080, 1920)
    for points in (GUESSED["낮은"], GUESSED["낮은"][::-1], [[.5, .42, .1], [.5, 1, .5]], [[.52, .42, .05], [.65, .65, .25], [.86, 1, .5]]):
        way = geom.travel_path(canvas, points).o
        near, far = (way[-1], way[0]) if way[-1, 2] > way[0, 2] else (way[0], way[-1])
        point = far[:2] - (near[:2] - far[:2]) * far[2] / (near[2] - far[2])  # 너비가 0이 되는 곳
        assert np.abs(point - FAR).max() < 12
        assert (way[-1, 1] > way[0, 1]) == (points[-1][1] > points[0][1])  # dir의 뜻이 뒤집히지 않는다
    for points in (GUESSED["위"], [[.2, 0, .3], [.5, .5, .5], [.2, 1, .7]]):
        assert np.array_equal(geom.travel_path(canvas, points).o, geom.recipe_path(canvas, points).o)


def test_car_cut_by_the_frame_never_shows_the_cut():
    """화면 끝에 잘린 차가 안으로 더 들어오면 잘린 단면이 보인다. 들어오는 차는 제자리에서 끝나고 나가는 차는 거기서 떠난다."""
    image = drive("위")[0]
    for x, color in ((240, (40, 40, 190)), (640, (150, 90, 40))):
        cv2.rectangle(image, (x - 60, 1780), (x + 60, 1919), color, -1)
    items = [{"box": [(x - 65) / 1080, 1775 / 1920, (x + 65) / 1080, 1], "dir": way} for x, way in ((240, 1), (640, -1))]
    spec = {"version": 1, "effects": [{"type": "move", "path": GUESSED["위"], "items": items}]}
    plan = shader.Plan(geom.Canvas(image, 1080, 1920), recipe.normalize(spec), 4, None)
    sprite = plan.sprites[0]
    for n, it in enumerate(sprite["items"]):
        ys = [sprite["place"](t)[n][1] for t in np.linspace(0, 1, 9)]
        assert min(ys) > it["center"][1] - 1 and max(ys) > it["center"][1] + 200


@pytest.fixture(scope="module")
def gl():
    pytest.importorskip("moderngl", reason="moderngl은 노트북 프로그램 전용 패키지(백엔드·CI에는 없음)")
    try:
        context = engine.open_context()
    except Exception as exc:
        pytest.skip(f"OpenGL을 열 수 없음: {exc}")
    yield context


def test_nothing_flickers_beside_the_road(gl, streets):
    """[메인] 카메라와 입체감을 끄면 차가 지나가도 도로 밖(보도·연석·가로수)은 시간이 흘러도 그대로여야 한다."""
    _, _, paved, plan = streets
    scene = engine.Scene(gl, plan, 1080, 1920)
    off = inside(~paved)
    for cx, _, _ in STREET:
        off[:, cx - 98:cx + 99] = False  # 차 몸체가 지나가는 줄
    frames = [soft(scene.frame([t], 1)) for t in (.05, .35, .65, .95)]
    assert max(np.abs(a - frames[0])[off].max() for a in frames[1:]) < 6  # 옛 방식은 100을 넘었다


def test_big_camera_shows_no_mark_where_the_car_was(gl):
    """새 지시문은 큰 카메라(확대 1.3배, 세로로 0.15)를 자주 쓴다. 크게 다가가도 차가 떠난 자리가 깨끗해야 한다."""
    clean, shown, _, plain = highway(92, 0)
    move = {"push": 0, "zoom": [1, 1.3], "pan": [0, .15]}
    still = recipe.normalize({"version": 1, "camera": move, "parallax": 0, "effects": []})
    spot = np.repeat(left_spot("은색", plain)[..., None].astype("u1") * 255, 3, 2)
    late = []
    for image, what in ((shown, highway_cars(.03, move, .6)), (clean, still), (spot, still)):
        scene = engine.Scene(gl, shader.Plan(geom.Canvas(image, 1080, 1920), what, 3, None), 1080, 1920)
        late.append(soft(scene.frame([.97], 1)))
    where = inside(late[2] > 250, 9)  # 가장 위의 차가 있던 자리: 뒤따라오는 차가 없다
    off = np.abs(late[0] - late[1])[where]
    assert where.sum() > 3000 and np.percentile(off, 99) < 13 and off.mean() < 3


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


def sides(mask):
    """화면에 그린 마스크 → 확실히 밖, 확실히 안(부드러운 가장자리는 뺌)."""
    inner, grid = (mask > 127).astype(np.uint8), np.ones((13, 13), np.uint8)
    return cv2.dilate(inner, grid) == 0, cv2.erode(inner, grid) == 1


@pytest.mark.parametrize("moving", [False, True])
def test_outside_is_the_front_and_inside_is_the_after_picture(gl, pump, moving):
    """[이슈 #141] 바뀐 자리 밖은 끝까지 앞 그림 그대로, 드러난 자리는 뒤 그림 그대로. 카메라·입체감이 있어도 두 그림이 어긋나지 않는다."""
    view = PUMP["recipe"]["camera"] if moving else {"push": 0}
    reveal = PUMP["recipe"]["effects"][:1]
    plan = pump_plan(pump, reveal, camera_=view)
    mask = plan.revealed.copy()
    both = engine.Scene(gl, plan, 270, 480)
    front = engine.Scene(gl, pump_plan(pump, [], use_after=False, camera_=view), 270, 480)
    after = engine.Scene(gl, pump_plan(pump, [], front=pump[1], use_after=False, camera_=view), 270, 480)
    # 마스크도 같은 카메라로 그려 화면의 어디가 안팎인지 안다
    spot = np.repeat((cv2.resize(mask, (540, 960), interpolation=cv2.INTER_AREA) * 255).astype("u1")[..., None], 3, 2)
    where = engine.Scene(gl, pump_plan(pump, [], front=spot, use_after=False, camera_=view), 270, 480)
    for t in (0., .2, .5, .75, 1.):
        now, a, b = (s.frame([t], 1).astype(int) for s in (both, front, after))
        out, inside_ = sides(where.frame([t], 1)[..., 0])
        assert out.sum() > 20000 and inside_.sum() > 15000
        assert np.abs(now - a)[out].max() <= 1, t
        if t <= .25:
            assert np.abs(now - a).max() <= 1, t
        elif t >= .45:
            assert np.abs(now - b)[inside_].max() <= 1, t


def test_stream_fills_then_keeps_flowing(gl, pump):
    """차오르기 전에는 관이 어둡게 비고, 가운데쯤에는 상류만 차 있고, 다 찬 뒤에도 계속 흐른다. 관 밖은 뒤 그림 그대로."""
    reveal, stream = PUMP["recipe"]["effects"][:2]
    still = {"push": 0}
    scene = engine.Scene(gl, pump_plan(pump, [reveal, stream], camera_=still), 270, 480)
    plain = engine.Scene(gl, pump_plan(pump, [reveal], camera_=still), 270, 480)
    low, high = (slice(350, 366), slice(150, 168)), (slice(208, 220), slice(120, 130))  # 관의 상류(아래)와 하류
    def light(t, at):
        return scene.frame([t], 1)[at].mean()
    assert np.abs(scene.frame([.2], 1).astype(int) - plain.frame([.2], 1)).max() <= 1  # 드러나기 전에는 아무것도
    empty, half, full = (light(t, low) for t in (.45, .55, .8)), (light(t, high) for t in (.45, .5, .8)), None
    (e1, h1, f1), (e2, h2, f2) = empty, half
    assert e1 < 45 and e2 < 45 and h1 > 80 and h2 < 45 and f1 > 80 and f2 > 80
    a, b = (scene.frame([t], 1).astype(int) for t in (.8, .83))
    assert np.abs(a - b)[low].mean() > 1.5
    gears = (slice(300, 318), slice(180, 192))
    assert np.abs(a - plain.frame([.8], 1))[gears].max() <= 1


@pytest.mark.parametrize("width", [.074, .2])
def test_wide_stream_fills_to_its_round_end(gl, pump, width):
    """길의 끝은 반너비만큼 둥글게 더 나간다. 넓은 관이면 그 자리가 끝까지 어둡게 남거나 처음부터 차 있던 일이 있었다."""
    flat = np.full_like(pump[0], (60, 160, 200))
    stream = {"type": "stream", "path": [[.5, .75, width], [.5, .5, width], [.5, .3, width]], "fill_at": [.2, .6], "light": 0}
    scene = engine.Scene(gl, pump_plan(pump, [stream], front=flat, use_after=False, camera_={"push": 0}), 270, 480)
    tip, tail = ((slice(int(480 * y) - 2, int(480 * y) + 2), slice(133, 138)) for y in (.3 - width * .4 * 9 / 16, .75 + width * .4 * 9 / 16))
    before, done = (scene.frame([t], 1).astype(int) for t in (.18, .65))
    assert before[tip].max() < 90 and before[tail].max() < 90
    assert done[tip].mean() > 110 and done[tail].mean() > 110


def test_no_line_across_the_liquid(gl, pump):
    """흐르는 액체에 관 밖의 색이 가는 가로줄로 비치지 않는다(색이 고른 액체로 잰다)."""
    flat = pump[0].copy()
    flat[:] = (120, 40, 40)
    cv2.rectangle(flat, (240, 300), (300, 700), (40, 200, 230), -1)
    stream = {"type": "stream", "path": [[.5, .76, .16], [.5, .28, .16]], "color": {"hue": [40, 62], "sat": [.4, 1]}, "light": 0, "strength": 0}
    scene = engine.Scene(gl, pump_plan(pump, [stream], front=flat, use_after=False, camera_={"push": 0}), 1080, 1920)
    for t in np.linspace(.3, .44, 9):  # 한 주기(0.55초)
        ends = scene.frame([t], 1, (510, 610, 570, 1390)).astype("f4").mean((1, 2))  # 액체의 위아래 끝 바로 안쪽까지
        assert np.abs(ends - np.median(ends)).max() < 6, t


@pytest.mark.parametrize("style", ["air", "spark"])
def test_stream_has_other_looks(gl, pump, style):
    stream = {**PUMP["recipe"]["effects"][1], "style": style, "tint": [.4, .8, 1]}
    stream.pop("color")
    a, b = (engine.Scene(gl, pump_plan(pump, e, use_after=False, camera_={"push": 0}), 270, 480) for e in ([stream], []))
    early, late = (a.frame([t], 1).astype(int) for t in (.8, .84))
    assert np.abs(late - b.frame([.84], 1)).max() > 12 and np.abs(late - early).max() > 12


def test_closeups_find_the_reveal(gl, pump, tmp_path):
    """시험 그림에 확대한 두 줄이 붙고, 가장 크게 바뀌는 때(드러나는 때)와 자리를 스스로 찾는다."""
    out = tmp_path / "sheet.jpg"
    engine.render(pump[0], PUMP["recipe"], 4, W, H, 30, "preview", out=out, depth=pump[2], ctx=gl, after=pump[1], closeup=True)
    assert cv2.imread(str(out)).shape == (H * 2 + W * 2, W * 4, 3)
    scene = engine.Scene(gl, pump_plan(pump, PUMP["recipe"]["effects"]), 270, 480)
    begin, step, x, y, wide = engine.busiest(scene, 4)
    assert (scene.w, scene.h) == (270, 480)
    assert .7 < begin < 1.3 and 1.7 < begin + step * 7 < 2.8 and .1 <= step <= .2
    assert .3 < x < .7 and .4 < y < .75 and .5 <= wide <= 1


def test_reveal_without_after_picture_is_a_recipe_error(tmp_path):
    with pytest.raises(engine.RenderError) as error:
        engine.render(picture(), PUMP["recipe"], 4, W, H, 30, "preview", out=tmp_path / "x.jpg")
    assert error.value.code == "recipe"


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
