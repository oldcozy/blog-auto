"""달리는 차가 도로를 벗어나지 않는가(이슈 #166). 진짜 카메라로 찍은 것처럼 그린 길에서, 그려질 자리를 땅 위로 되돌려 숫자로 잰다.

GL 없이 CPU가 준비한 것(shader.Plan)만 본다: 물체의 자리·크기는 프레임마다 place(t)가 정하고 셰이더는 그대로 그린다."""

import math
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from motion import engine, geom, recipe, roadway, shader  # noqa: E402

W, H = 1080, 1920


class Camera:
    def __init__(self, tilt, height, focal=1400, back=0.):
        self.t, self.high, self.f, self.back = math.radians(tilt), height, focal, back
        self.horizon = H / 2 - focal * math.tan(self.t)

    def project(self, x, g, up=0.):
        """땅 위의 점(높이 up) → 화면 (x, y)."""
        x, g = np.asarray(x, "f8"), np.asarray(g, "f8") - self.back
        down = self.high - up
        deep = np.maximum(g * math.cos(self.t) + down * math.sin(self.t), .05)
        return np.stack(np.broadcast_arrays(W / 2 + self.f * x / deep, H / 2 + self.f * (down * math.cos(self.t) - g * math.sin(self.t)) / deep), -1)

    def ground(self, px, py):
        """화면 → 땅 (X, G). 지평선 위는 아주 먼 곳."""
        ray = (np.asarray(py, "f8") - H / 2) / self.f
        drop = np.maximum(ray * math.cos(self.t) + math.sin(self.t), 1e-4)
        deep = self.high / drop
        return (np.asarray(px, "f8") - W / 2) / self.f * deep, deep * (math.cos(self.t) - ray * math.sin(self.t)) + self.back


class Way:
    """땅 위의 길 가운데 선. bend(g) → X."""

    def __init__(self, bend, half=5.5, span=(-30, 400)):
        self.half = half
        g = np.arange(*span, .25)
        self.c = np.stack([bend(g), g], 1)
        step = np.gradient(self.c, axis=0)
        self.t = step / np.linalg.norm(step, axis=1)[:, None]
        self.s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(self.c, axis=0), axis=1))]

    def locate(self, x, g):
        """땅 위의 점 → (길을 따라 잰 거리, 옆자리 -1~1(오른쪽이 +))."""
        x, g = (np.asarray(v, "f4") for v in (x, g))
        flat = np.stack([x.ravel(), g.ravel()], 1)
        index = np.empty(len(flat), int)
        for a in range(0, len(flat), 20000):
            part = flat[a:a + 20000]
            index[a:a + 20000] = ((part[:, None, 0] - self.c[None, ::2, 0].astype("f4")) ** 2 + (part[:, None, 1] - self.c[None, ::2, 1].astype("f4")) ** 2).argmin(1) * 2
        d, t = flat - self.c[index], self.t[index]
        return (self.s[index] + (d * t).sum(1)).reshape(x.shape), ((d[:, 0] * t[:, 1] - d[:, 1] * t[:, 0]) / self.half).reshape(x.shape)

    def at(self, g, side):
        i = int(np.abs(self.c[:, 1] - g).argmin())
        t = self.t[i]
        return self.c[i] + np.array([t[1], -t[0]]) * side * self.half, math.atan2(t[0], t[1])


def draw(camera, way, cars, field=(70, 170, 200), lanes=2, seed=1, sky=(225, 200, 170), shoulder=.94, sun=0., dim=.55):
    """(차 없는 그림, 차 있는 그림, 차마다 dict). cars: (앞 거리 G, 옆자리, 색, 방향). sun: 햇빛 그림자가 오른쪽으로 뻗은 만큼(차 반너비의 배수), dim: 그림자가 어두운 정도(1이면 검정)."""
    rng = np.random.default_rng(seed)
    grain = lambda size, much: cv2.GaussianBlur(rng.normal(0, much * size, (H, W)).astype("f4"), (0, 0), size)[..., None]  # noqa: E731
    yy, xx = np.mgrid[0:H:4, 0:W:4].astype("f4") + 1.5
    x, g = camera.ground(xx, yy)
    s, v = way.locate(np.clip(x, -900, 900), np.clip(g, -900, 900))
    s, v = (cv2.resize(m.astype("f4"), (W, H), interpolation=cv2.INTER_LINEAR) for m in (s, v))
    full = np.mgrid[0:H, 0:W].astype("f4")
    px = 1 / np.maximum(camera.f / np.maximum(camera.high / np.maximum((full[0] - H / 2) / camera.f * math.cos(camera.t) + math.sin(camera.t), 1e-4), .1), 1e-3)
    soft = lambda edge: np.clip((edge / (px / way.half)) + .5, 0, 1)[..., None]  # 한 픽셀 너비로 부드럽게  # noqa: E731
    road = np.float32([96, 93, 90]) + grain(1.2, 9) + grain(30, 3)
    land = np.float32(field) + grain(3, 9) + grain(20, 6)
    image = land + (road - land) * soft(1 - np.abs(v))
    line = np.zeros((H, W, 1), "f4")
    for edge in (-shoulder, shoulder):
        line = np.maximum(line, soft(.014 - np.abs(v - edge)))
    for k in range(1, lanes):
        at = -1 + 2 * k / lanes
        line = np.maximum(line, soft(.012 - np.abs(v - at)) * ((s % 9 < 4)[..., None]))
    image = image + (np.float32([225, 228, 230]) - image) * line
    top = full[0] < camera.horizon + 2
    image[top] = sky
    clean, found = image.copy(), []
    for g0, side, color, way_ in sorted(cars, key=lambda c: -c[0]):
        (cx, cg), heading = way.at(g0, side)
        ahead, right = np.array([math.sin(heading), math.cos(heading)]), np.array([math.cos(heading), -math.sin(heading)])
        corner = lambda a, b, up: camera.project(*(np.array([cx, cg]) + ahead * a * 2.1 + right * b * .9), up)  # noqa: E731
        shade = np.zeros((H, W), "f4")
        cv2.fillPoly(shade, [np.int32([corner(a, b, 0) for a, b in ((-1.07, -1.15), (-1.07, 1.15 + sun), (1.07, 1.15 + sun), (1.07, -1.15))])], 1)
        size = float(np.linalg.norm(corner(-1, 1, 0) - corner(-1, -1, 0)))
        image = image * (1 - dim * cv2.GaussianBlur(shade, (0, 0), max(.03 * size, .8)))[..., None]
        parts, paint = [], np.float32(color)
        back = [corner(-1, b, up) for b, up in ((-1, .25), (1, .25), (1, 1.), (-1, 1.))]
        front = [corner(1, b, up) for b, up in ((-1, .25), (1, .25), (1, 1.), (-1, 1.))]
        sides = [[corner(a, b, up) for a, up in ((-1, .25), (1, .25), (1, 1.), (-1, 1.))] for b in (-1, 1)]
        deck = [corner(a, b, 1.) for a, b in ((-1, -1), (-1, 1), (1, 1), (1, -1))]
        glass = [corner(a, b, u) for a, b, u in ((-.75, -.85, 1.), (-.75, .85, 1.), (-.45, .72, 1.45), (-.45, -.72, 1.45))]
        roof = [corner(a, b, 1.45) for a, b in ((-.45, -.72), (-.45, .72), (.35, .72), (.35, -.72))]
        parts = [(front, .5), *((q, .62) for q in sides), (deck, 1.), (roof, 1.05), (glass, .3), (back, .85)]
        wheels = [[corner(-1, b + k, up) for k, up in ((-.17, 0), (.17, 0), (.17, .4), (-.17, .4))] for b in (-.75, .75)]
        for quad in wheels:
            cv2.fillPoly(image, [np.int32(np.round(quad))], (28, 28, 28), cv2.LINE_AA)
        for quad, light in parts:
            cv2.fillPoly(image, [np.int32(np.round(quad))], tuple(float(c) for c in np.clip(paint * light, 0, 255)), cv2.LINE_AA)
        every = np.array([*back, *front, *roof, *deck, *(p for q in wheels for p in q)])
        box = [*every.min(0), *every.max(0)]
        found.append({"box": box, "dir": way_, "g": g0, "side": side, "foot": (corner(-1, -.9, 0), corner(-1, .9, 0)), "size": size})
    return (*(np.clip(cv2.GaussianBlur(m, (0, 0), .7), 0, 255).astype("u1") for m in (clean, image)), found)


bump = lambda g, at, wide: 1 / (1 + np.exp(-(g - at) / wide))  # noqa: E731
DARK, WHITE, RED = (60, 52, 48), (225, 225, 225), (50, 50, 190)
VIEWS = {
    # 비스듬히 내려다본 S자: 오른쪽으로 살짝 갔다가 멀리서 왼쪽으로 굽는다
    "S자": (Camera(28, 14, back=-6), lambda g: 5 * bump(g, 22, 5) - 34 * bump(g, 62, 11) - 1, [(8, .5, WHITE, 1), (22, .5, WHITE, 1), (36, .5, DARK, 1)], {}),
    "반대": (Camera(28, 14, back=-6), lambda g: -5 * bump(g, 22, 5) + 34 * bump(g, 62, 11) + 1, [(8, .5, WHITE, 1), (22, .5, RED, 1), (36, .5, DARK, 1)], {}),
    "곧은": (Camera(12, 5, back=-6), lambda g: 0 * g, [(10, .5, WHITE, 1), (24, .5, DARK, 1), (30, -.5, RED, -1)], {}),
    "위": (Camera(89.9, 46, back=0), lambda g: 5 * np.sin(g / 14), [(-14, .5, WHITE, 1), (2, .5, DARK, 1), (10, -.5, RED, -1)], {}),
    "양방향": (Camera(28, 14, back=-6), lambda g: 5 * bump(g, 22, 5) - 34 * bump(g, 62, 11) - 1, [(8, .5, WHITE, 1), (30, .5, DARK, 1), (16, -.5, RED, -1), (42, -.5, WHITE, -1)], {}),
}


# 레시피에 적힌 길 [x, y, 너비]. "두 점"은 일부러 틀린 길: 굽이를 모르고 곧게 이었다
WRITTEN = {
    "S자": {"두 점": [[.62, 1, .95], [.55, .2, .12]], "세 점": [[.45, 1, .9], [.56, .5, .4], [.6, .34, .25]],
           "눈대중": [[.4, 1, 1.], [.5, .7, .62], [.56, .5, .42], [.55, .38, .33], [.3, .29, .2]]},
    "반대": {"두 점": [[.38, 1, .95], [.45, .2, .12]], "눈대중": [[.6, 1, 1.], [.5, .7, .62], [.44, .5, .42], [.45, .38, .33], [.7, .29, .2]]},
    "곧은": {"두 점": [[.5, 1, 1.5], [.5, .36, .05]], "세 점": [[.5, .38, .1], [.5, .6, .9], [.5, 1, 1.6]]},
    "위": {"두 점": [[.4, 1, .32], [.62, 0, .32]], "일곱 점": [[.4, 1, .3], [.37, .85, .3], [.4, .7, .3], [.5, .5, .3], [.58, .35, .3], [.64, .15, .3], [.6, 0, .3]]},
    "양방향": {"두 점": [[.62, 1, .95], [.55, .2, .12]], "눈대중": [[.4, 1, 1.], [.5, .7, .62], [.56, .5, .42], [.55, .38, .33], [.3, .29, .2]]},
}
EVERY = [(view, path) for view, paths in WRITTEN.items() for path in paths]
_drawn = {}


def picture(view):
    if view not in _drawn:
        camera, bend, cars, more = VIEWS[view]
        way = Way(bend)
        _drawn[view] = camera, way, *draw(camera, way, cars, **more)
    return _drawn[view]


def drive(view, path, image=None, cars=None, pad=0., distance=1.2):
    """그 그림에 그 길을 적은 레시피의 Plan. pad: 상자가 차보다 큰 비율."""
    _, _, _, shown, found = picture(view)
    path = WRITTEN[view][path] if isinstance(path, str) else path
    items = []
    for car in found if cars is None else cars:
        x0, y0, x1, y1 = car["box"]
        dx, dy = (x1 - x0) * pad, (y1 - y0) * pad
        box = [(x0 - dx) / W, (y0 - dy) / H, (x1 + dx) / W, (y1 + dy) / H]
        items.append({"box": [min(max(v, 0), 1) for v in box], "dir": car["dir"] if path[0][1] > path[-1][1] else -car["dir"]})
    spec = {"version": 1, "camera": {"push": -.08}, "parallax": .4, "effects": [
        {"type": "move", "path": path, "items": items, "distance": distance, "turn": view == "위"}]}
    return shader.Plan(geom.Canvas(shown if image is None else image, W, H), recipe.normalize(spec), 5.5, None)


def track(plan, view, count=25):
    """차마다 (차, [장면 안 위치마다 (왼 바퀴의 옆자리, 오른 바퀴의 옆자리, 배율, 간 거리 m, 원근이 맞는 배율)]). 옆자리는 도로 안이 -1~1."""
    camera, way, _, _, cars = picture(view)
    out = []
    (sprite,) = plan.sprites
    for j, it in enumerate(sprite["items"]):
        car = min(cars, key=lambda c: abs((c["box"][0] + c["box"][2]) / 2 - it["center"][0]) + abs((c["box"][1] + c["box"][3]) / 2 - it["center"][1]))
        rows, low = [], np.mean([f[1] for f in car["foot"]]) - camera.horizon
        for t in np.linspace(0, 1, count):
            x, y, size, turned, _ = sprite["place"](t)[j]
            cos, sin = math.cos(turned), math.sin(turned)
            feet = []
            for foot in car["foot"]:
                dx, dy = (np.array(foot) - it["center"]) * size
                feet.append((x + cos * dx - sin * dy, y + sin * dx + cos * dy))
            feet = np.array(feet)
            if not ((feet > 0) & (feet < (W, H))).all(1).any():
                continue  # 화면 밖
            along, side = way.locate(*camera.ground(feet[:, 0], np.maximum(feet[:, 1], camera.horizon + 1)))
            rows.append((*side, size, along.mean(), (feet[:, 1].mean() - camera.horizon) / low))
        out.append((car, np.array(rows)))
    return out


def widest(plan, view):
    """장면 내내 바퀴가 길 한가운데에서 가장 멀리 간 만큼(1을 넘으면 도로 밖)."""
    return max(np.abs(rows[:, :2]).max() for _, rows in track(plan, view))


@pytest.mark.parametrize("view,path", EVERY)
def test_every_wheel_stays_on_the_road(view, path):
    """처음부터 끝까지 모든 차의 바퀴가 도로 안이고, 제 차선을 지키며, 멀수록 작고, 분명히 달린다."""
    plan = drive(view, path)
    assert not any("알아보지" in w or "세워" in w for w in plan.warnings)
    for car, rows in track(plan, view):
        middle = rows[:, :2].mean(1)
        assert np.abs(rows[:, :2]).max() < .9, car["g"]  # 도로 안
        assert np.abs(middle - car["side"]).max() < .25 and (np.sign(middle) == np.sign(car["side"])).all(), car["g"]  # 차선 안
        assert np.abs(rows[:, 2] / rows[:, 4] - 1).max() < .08 or view == "위", car["g"]  # 원근에 맞는 크기
        step = np.diff(rows[:, 3]) * car["dir"]
        assert (step > 0).all() and abs(np.ptp(rows[:, 3])) > 8, car["g"]  # 뒤로 가지 않고 차 두 대 길이 넘게 간다


def _as_before(monkeypatch):
    """엔진 5: 적힌 길을 그대로 믿고, 도로 안인지 보지 않고 적은 만큼 보낸다."""
    monkeypatch.setattr(roadway, "steer", lambda canvas, path, effect, items: (path, None, ""))
    monkeypatch.setattr(roadway, "leash", lambda strip, path, items, effect: ([roadway.reach(it, effect) for it in items], []))


@pytest.mark.parametrize("view,path", [("S자", "두 점"), ("S자", "세 점"), ("반대", "두 점"), ("양방향", "두 점")])
def test_the_old_way_left_the_road(monkeypatch, view, path):
    """[메인] 장면 14: 맨 앞차가 끝 1~2초에 도로 밖 밭으로 나갔다. 같은 그림·같은 길에서 고치기 전에는 정말 나간다."""
    _as_before(monkeypatch)
    assert widest(drive(view, path), view) > 1.05


def test_straight_roads_are_left_as_written(monkeypatch):
    """곧은 길은 이슈 #160에서 맞춘 그대로다: 찾은 도로와 어긋나지 않으면 길도 거리도 건드리지 않는다."""
    now = [drive("곧은", path) for path in WRITTEN["곧은"]]
    _as_before(monkeypatch)
    for plan, old in zip(now, [drive("곧은", path) for path in WRITTEN["곧은"]]):
        assert not plan.warnings
        for t in (0, .3, .7, 1):
            np.testing.assert_allclose(np.array(plan.sprites[0]["place"](t)), np.array(old.sprites[0]["place"](t)), atol=2)


def test_loose_boxes_shade_and_unlisted_cars():
    """상자가 헐겁고, 나무 그늘이 가장자리를 덮고, 목록에 없는 차가 서 있어도 도로를 벗어나지 않는다."""
    _, _, _, shown, cars = picture("S자")
    shade = np.zeros((H, W), "f4")
    for at, size in (((250, 900), (150, 60)), ((800, 1080), (130, 50)), ((330, 520), (60, 25)), ((560, 1500), (200, 70))):
        cv2.ellipse(shade, (at, size, 0), 1, -1)
    dim = np.clip(shown * (1 - .45 * cv2.GaussianBlur(shade, (0, 0), 3))[..., None], 0, 255).astype("u1")
    for listed in (cars, [car for car in cars if car["g"] != 22]):
        plan = drive("S자", "두 점", dim, listed, pad=.1)
        assert widest(plan, "S자") < 1 and max(np.ptp(rows[:, 3]) for _, rows in track(plan, "S자")) > 8


def test_no_road_to_see_means_a_short_trip(monkeypatch):
    """도로를 못 알아본 그림: 적힌 길로 가되 반만 가고, 바퀴 밑이 바닥색이 아니게 되면 거기서 멈춘다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    plan = drive("곧은", "두 점")
    assert [w for w in plan.warnings if "도로를 알아보지 못해 거리를 줄임" in w]
    short = {car["g"]: np.ptp(rows[:, 3]) for car, rows in track(plan, "곧은")}
    for view in ("S자", "반대", "양방향"):
        assert widest(drive(view, "두 점"), view) < 1.05, view
    _as_before(monkeypatch)
    for car, rows in track(drive("곧은", "두 점"), "곧은"):
        assert short[car["g"]] < .65 * np.ptp(rows[:, 3])


def test_a_row_of_cars_still_drives_when_the_road_is_unknown(monkeypatch):
    """앞차에 가려 바퀴 밑을 못 본 것은 막힌 것이 아니다: 줄지어 선 차도 짧게는 달린다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    camera, way = Camera(12, 5, back=-6), Way(lambda g: 0 * g, 5.5)
    _drawn["줄"] = camera, way, *draw(camera, way, [(10, .5, WHITE, 1), (24, .5, RED, 1), (38, .5, DARK, 1)])
    monkeypatch.setitem(WRITTEN, "줄", {})
    plan = drive("줄", [[.5, 1, 1.5], [.5, .36, .05]])
    assert not any("세워" in w for w in plan.warnings) and widest(plan, "줄") < 1
    assert all(np.ptp(rows[:, 3]) > 5 for _, rows in track(plan, "줄"))


# 새 눈 검토에서 엔진이 메모리 오류로 죽거나(13) 틀린 길을 믿고 차선을 가로지르던(22) 그림: 카메라·굽이만 다른 S자
@pytest.mark.parametrize("tilt,high,focal,back,bend,half,field,seed,cars,path", [
    pytest.param(22.86, 9.46, 1129.13, -8.25, (-1, 7.46, 36.07, 22.17, 50.51, 5.62, 9.67), 4.75, (70, 170, 200), 13,
                 [(8.7, 0.5, WHITE, 1), (21.2, 0.5, DARK, 1), (36.2, 0.5, WHITE, 1), (49.7, -0.5, (170, 110, 50), -1)],
                 [[0.49, 0.75, 0.81], [0.48, 0.52, 0.44], [0.42, 0.44, 0.31], [0.47, 0.39, 0.22], [0.61, 0.37, 0.16], [0.76, 0.35, 0.14]], id="13"),
    pytest.param(24.57, 16.74, 1206.33, -8.62, (-1, 5.43, 36.73, 23.1, 46.92, 5.24, 9.72), 5.83, (60, 95, 75), 30,
                 [(7.3, 0.5, RED, 1), (22.5, 0.5, WHITE, 1), (35.1, -0.5, WHITE, -1), (44.2, -0.5, (170, 110, 50), -1)],
                 [[0.54, 0.95, 0.83], [0.52, 0.68, 0.53], [0.52, 0.56, 0.39], [0.54, 0.49, 0.3], [0.65, 0.44, 0.23], [0.79, 0.41, 0.2]], id="30"),
    pytest.param(26.4, 8.6, 1361.16, -6.65, (-1, 2.06, 24.01, 17.92, 47.52, 4.56, 8.82), 4.64, (80, 130, 90), 22,
                 [(9.5, -0.5, (120, 120, 122), -1), (23.4, 0.5, (120, 120, 122), 1), (33.5, -0.5, (120, 120, 122), -1), (44.3, -0.5, WHITE, -1)],
                 [[0.54, 0.79, 1.1], [0.49, 0.51, 0.62], [0.5, 0.4, 0.43], [0.52, 0.34, 0.33], [0.62, 0.31, 0.25], [0.74, 0.28, 0.21]], id="22"),
    pytest.param(18.11, 8.44, 1644.43, -4.81, (-1, 4.99, 39.82, 17.49, 60.21, 5.01, 8.39), 4.56, (60, 95, 75), 0,
                 [(6.3, -0.5, (170, 110, 50), -1), (16.2, 0.5, (120, 120, 122), 1), (30.0, 0.5, RED, 1), (44.7, 0.5, RED, 1)],
                 [[0.37, 0.62, 0.73], [0.33, 0.47, 0.47], [0.41, 0.41, 0.33], [0.57, 0.37, 0.23], [0.81, 0.34, 0.18]], id="0"),
])
def test_other_views_of_an_s_bend(tilt, high, focal, back, bend, half, field, seed, cars, path):
    side, a, b, g1, g2, w1, w2 = bend
    camera, way = Camera(tilt, high, focal=focal, back=back), Way(lambda g: side * (a * bump(g, g1, w1) - b * bump(g, g2, w2)), half)
    _drawn["다른 S자"] = camera, way, *draw(camera, way, cars, field=field, seed=seed)
    plan = drive("다른 S자", path)
    assert widest(plan, "다른 S자") < 1.02
    for car, rows in track(plan, "다른 S자"):
        assert np.abs(rows[:, :2].mean(1) - car["side"]).max() < .7, car["g"]  # 한 차로의 폭이 1: 옆 차로로 넘어가지 않는다


@pytest.mark.parametrize("view,path,cars,field,shoulder,sun", [
    ("S자", "두 점", None, (70, 170, 200), .94, 2), ("S자", "두 점", None, (60, 95, 75), .82, 2),
    ("반대", "두 점", None, (60, 95, 75), .94, 2), ("양방향", "두 점", None, (60, 95, 75), .82, 2),
    ("S자", "눈대중", [(22, .5, DARK, 1)], (70, 170, 200), .8, 3), ("S자", "눈대중", [(22, .7, DARK, 1)], (70, 170, 200), .94, 3),
], ids=["밭", "풀밭", "반대로 굽음", "양방향", "어두운 차 한 대", "가장자리에 붙은 차"])
def test_nothing_is_left_where_the_cars_stood(view, path, cars, field, shoulder, sun):
    """이슈 #174: 그림자가 가장자리 선·갓길에 걸친 차를 굽은 길에서 들어내면 흰 선이 한 번 더 그려지고 그림자가 네모난 조각으로 남았다."""
    camera, bend, usual, _ = VIEWS[view]
    clean, shown, found = draw(camera, Way(bend), cars or usual, field=field, shoulder=shoulder, sun=sun)
    plate = drive(view, path, image=shown, cars=found).plate
    near = np.zeros((H, W), bool)  # 차와 그 그림자가 있던 둘레
    for car in found:
        x0, y0, x1, y1 = (int(v) for v in car["box"])
        near[max(y0 - (y1 - y0) // 2, 0):y1 + (y1 - y0) // 2, max(2 * x0 - x1, 0):x1 + int(1.6 * (x1 - x0))] = True
    was, now = (cv2.GaussianBlur(m, (0, 0), 2).astype("f4") for m in (clean, plate))
    line = near & (was.min(2) > 150)
    wrong = float((np.abs(now - was).max(2)[near] > 20).mean())
    lost, twice = float((now.min(2)[line] < was.min(2)[line] - 40).mean()), float((now.min(2) > was.min(2) + 25)[near].mean())
    print(f"틀린 넓이 {wrong:.4f} · 끊긴 선 {lost:.3f} · 두 겹인 선 {twice:.5f}")
    assert wrong < .012 and lost < .06 and twice < .003


@pytest.mark.parametrize("dim", [.9, 1.])
def test_a_black_shadow_is_lifted_too(dim):
    """그림자가 검정이면 바닥의 0배다: 0으로 나누지 않고, 결이 없는 그 자리는 걷는 대신 메운다."""
    camera, bend, *_ = VIEWS["S자"]
    clean, shown, found = draw(camera, Way(bend), [(22, .5, WHITE, 1)], shoulder=.82, sun=2, dim=dim)
    with np.errstate(divide="raise", invalid="raise"):
        plate = drive("S자", "눈대중", image=shown, cars=found).plate
    x0, y0, x1, y1 = (int(v) for v in found[0]["box"])
    near = np.s_[y0 - 20:y1 + 20, x0 - 20:x1 + int(1.6 * (x1 - x0))]
    was, now = (cv2.GaussianBlur(m, (0, 0), 2).astype("f4").mean(2)[near] for m in (clean, plate))
    print(f"어두운 채 남은 넓이 {float((now < was - 25).mean()):.4f}")
    assert (now < was - 25).mean() < .03


@pytest.mark.parametrize("owner,broken", [(geom, "_spill"), (geom.Road, "mend"), (geom, "join_along")], ids=["_spill", "mend", "join_along"])
def test_an_error_while_cleaning_falls_back_to_the_old_way(monkeypatch, owner, broken):
    """떠난 자리를 찾은 길에 맞춰 고치다 넘어져도 장면을 버리지 않는다: 그 일만 예전 방식으로 하고 까닭을 남긴다."""
    def fail(*args):
        if broken != "_spill":
            args[-1 if broken == "mend" else 0][:] = 0  # 고치던 것을 반쯤 망쳐 놓고 넘어진다
        raise ValueError("고치다가\n넘어짐")
    usual = drive("S자", "두 점")
    if broken == "mend":
        monkeypatch.setattr(owner, broken, lambda road, beyond, plate, hole: fail(beyond))
    else:
        monkeypatch.setattr(owner, broken, fail)
    plan = drive("S자", "두 점")
    told = [w for w in plan.warnings if "오류" in w]
    assert told and set(told) == {"effects[0](move): 떠난 자리를 고치다 오류가 나 예전 방식으로 메움(ValueError: 고치다가 넘어짐)"}
    assert (np.abs(plan.plate.astype(int) - usual.plate).max(2) > 40).mean() < .01  # 그림은 거의 같다
    for t in (0, 1):
        np.testing.assert_allclose(np.array(plan.sprites[0]["place"](t)), np.array(usual.sprites[0]["place"](t)))


def _road_ahead(known):
    """앞으로 곧게 뻗은 폭 200px 도로와, 거기까지만 가장자리를 잰 Strip."""
    image = np.full((H, W, 3), (60, 130, 80), "u1")
    image[:, 440:640] = 95
    path = roadway.Flat([(540, y) for y in range(1900, 10, -90)], [100] * 21, False)
    return roadway.Strip(path, known, roadway._Eye(image, []), np.float32([96, 96, 96]))


def _thing(y, way=1, x=590, here=.35):
    return {"center": (x, y), "bounds": (x - 30, y - 50, x + 30, y + 50), "across": 30, "angle": -math.pi / 2, "dir": way, "pass": here}


def test_leash_shifts_then_shortens_then_holds():
    """앞이 막히면 뒤에서 오게 구간을 옮기고, 모자라면 거리를 줄이고, 갈 곳이 없으면 세워 둔다. 같은 줄은 똑같이 줄인다."""
    effect = {"distance": 2., "speed": 1., "turn": True}
    free = _road_ahead((-math.inf, math.inf))
    spans, notes = roadway.leash(free, free.path, [_thing(900)], effect)
    np.testing.assert_allclose(spans, [(-1.4, 2.6)], atol=.01)
    assert not notes
    short = _road_ahead((-math.inf, 11.))  # 900은 u=10쯤: 앞으로 2쯤만 갈 수 있다
    ((begin, end),), notes = roadway.leash(short, short.path, [_thing(900)], effect)
    assert end < 2.2 and end - begin == pytest.approx(4, abs=.01) and not notes
    spans, notes = roadway.leash(short, short.path, [_thing(900), _thing(1300), _thing(1100, x=490, way=-1)], effect)
    assert spans[0] == spans[1] and spans[2][0] > 0 > spans[2][1]
    tight = _road_ahead((9.5, 10.5))
    ((begin, end),), notes = roadway.leash(tight, tight.path, [_thing(900)], effect)
    assert 0 < end - begin < 3.6 and "거리를 줄임" in notes[0]
    away = _road_ahead((0, 5.))  # 가장자리를 잰 데에서 한참 먼 곳에 서 있다
    spans, notes = roadway.leash(away, away.path, [_thing(900), _thing(1500)], effect)
    assert spans[0] == (0, 0) and spans[1][1] > spans[1][0] and any("세워 둠" in n for n in notes)


def test_other_cars_do_not_run_into_a_held_one():
    """세워 둔 차의 바로 뒤차는 그 앞까지만 온다(같은 줄이면 가는 쪽이 달라도)."""
    strip = _road_ahead((-math.inf, math.inf))
    strip.sound = -math.inf, 10.  # 900은 u=10쯤: 앞은 틀린 길이고, 뒤로도 잘려 있어 갈 곳이 없다
    for way in (1, -1):
        spans, notes = roadway.leash(strip, strip.path, [_thing(850, here=0.), _thing(1500, way=way)], {"distance": 2., "speed": 1., "turn": True})
        assert spans[0] == (0, 0) and "1개를 세워 둠" in notes[-1]
        assert max(spans[1]) < 6.5 - 1  # 두 차 사이는 6.5(반너비의 배수)


def test_a_sharp_bend_stops_before_the_car_slides_sideways():
    """물체 그림은 한 방향뿐이다: 비스듬히 본 길이 40도 넘게 꺾이면 거기까지만 간다."""
    s = np.linspace(0, 20, 60)
    turn = np.radians(np.clip(s - 8, 0, None) * 12)
    x, y = np.cumsum(np.sin(turn)) * 20 / 59, np.cumsum(np.cos(turn)) * 20 / 59 + 4
    path = roadway.Ground(np.stack([540 + 1400 * x / y * .3, 200 + 6000 / y], 1), 900 / y, 540, 200, 1500., 30., .25 * 4)
    strip = roadway.Strip(path, (-math.inf, math.inf), roadway._Eye(np.full((H, W, 3), 95, "u1"), []), np.float32([96, 96, 96]))
    px, py, *_ = path.spot(.3 * path.s[-1], 0)
    car = {**_thing(py, x=px, here=0.), "bounds": (px - 40, py - 80, px + 40, py + 4)}
    effect = {"distance": 6., "speed": 1., "turn": False}
    ((begin, end),), notes = roadway.leash(strip, path, [car], effect)
    turned = [abs(path.heading(strip.stand(car) + far * path.pace) - path.heading(strip.stand(car))) for far in (end, end + 1)]
    assert begin == 0 and turned[0] <= roadway.BEND + 1 < turned[1] and "거리를 줄임" in notes[0]


def test_wheels_off_the_floor_colour_stop_the_trip():
    """찾은 길이 틀렸어도(곧게 잘못 이은 길) 바퀴 밑이 도로색이 아니면 거기서 멈춘다."""
    strip = _road_ahead((-math.inf, math.inf))
    strip.eye = roadway._Eye(np.where(np.arange(H)[:, None, None] < 700, np.uint8([60, 130, 80]), np.uint8([95, 95, 95])).repeat(W, 1).astype("u1"), [])
    ((begin, end),), _ = roadway.leash(strip, strip.path, [_thing(900, here=0.)], {"distance": 2., "speed": 1., "turn": True})
    assert begin == 0 and 1 < end < 2.6 - .4  # 900 → 700


def test_last_closeups_show_where_the_cars_end():
    """시험 그림의 끝 무렵 칸은 멀리 간 차를 크게 담는다."""
    plan = drive("S자", "두 점")
    x, y, wide = engine.riders(plan, 1.)
    far = plan.sprites[0]["place"](1.)[0]
    assert abs(x - far[0] / W) < wide / 2 and abs(y - far[1] / H) < wide / 2 * W / H and .35 <= wide <= .75
    still = shader.Plan(geom.Canvas(picture("S자")[3], W, H), recipe.normalize({"version": 1, "effects": []}), 4, None)
    assert engine.riders(still, 1.) is None


# ---- 도로가 아닌 곳의 움직임은 줄이지 않는다(이슈 #171)
def _side_car(image, x, base, long_, color=(50, 50, 190)):
    """옆에서 본 차. 바퀴 밑이 base. → 상자(0~1)."""
    left, high, r = x - long_ / 2, long_ * .36, long_ * .085
    body = [(0, r * .7), (0, high * .55), (.17, high * .6), (.3, high), (.68, high), (.83, high * .6), (1, high * .5), (1, r * .7)]
    cv2.fillPoly(image, [np.int32([(left + a * long_, base - up) for a, up in body])], color, cv2.LINE_AA)
    for k in (.2, .8):
        cv2.circle(image, (int(left + long_ * k), int(base - r)), int(r), (25, 25, 25), -1, cv2.LINE_AA)
    return [left / W, (base - high) / H, (left + long_) / W, base / H]


def _grainy(image, seed=3):
    noise = np.random.default_rng(seed).normal(0, 8, (H, W)).astype("f4")
    return np.clip(image + cv2.GaussianBlur(noise, (0, 0), 1.2)[..., None], 0, 255).astype("u1")


def _street(thick=80, cars=((540, 480),)):
    """얇은 도로 띠 위의 큰 차들 (가운데 x, 너비). 바로 아래는 색이 다른 보도라 바닥색이 (111, 140, 150)으로 뽑힌다."""
    image = np.full((H, W, 3), (225, 200, 170), "f4")
    image[1000:1000 + thick] = (110, 108, 105)
    image[1000 + thick:] = (111, 140, 150)
    boxes = [_side_car(image, x, 1000 + .8 * thick, wide) for x, wide in cars]
    return _grainy(image), [[0, 1.04 * 1000 / H, .28], [1, 1.04 * 1000 / H, .28]], boxes


def _sea():
    image = np.full((H, W, 3), (225, 205, 180), "f4")
    image[800:] = np.linspace((150, 120, 70), (120, 80, 35), H - 800)[:, None]
    cv2.fillPoly(image, [np.int32([(400, 1200), (680, 1200), (640, 1260), (440, 1260)])], (240, 240, 240), cv2.LINE_AA)
    cv2.rectangle(image, (470, 1140), (580, 1200), (60, 60, 190), -1)
    return _grainy(image), [[.45, 1, .7], [.6, .45, .12]], [[400 / W, 1140 / H, 680 / W, 1260 / H]]


def _belt():
    image = np.full((H, W, 3), (150, 155, 160), "f4")
    image[1150:1230], image[1230:1300] = (50, 50, 52), (120, 125, 60)
    for x in (250, 560, 870):
        cv2.rectangle(image, (x - 80, 1010), (x + 80, 1155), (90, 140, 190), -1)
    return _grainy(image), [[0, .62, .25], [1, .62, .25]], [[(x - 82) / W, 1008 / H, (x + 82) / W, 1157 / H] for x in (250, 560, 870)]


def _station():
    image = np.full((H, W, 3), (215, 195, 170), "f4")
    image[950:] = (165, 170, 172)
    image[500:640] = (50, 60, 200)
    for x in (180, 900):
        cv2.rectangle(image, (x - 70, 1000), (x + 70, 1250), (60, 160, 220), -1)
    box = _side_car(image, 520, 1420, 420, (190, 120, 60))
    return _grainy(image), [[.2, 1, .9], [.62, .55, .3]], [box]


def _trip(scene, **more):
    """→ (물체마다 (간 픽셀, 적은 대로 갔을 때의 픽셀), Plan)."""
    image, path, boxes = scene
    spec = recipe.normalize({"version": 1, "effects": [{"type": "move", "path": path, "items": [{"box": b} for b in boxes], **more}]})
    canvas = geom.Canvas(image, W, H)
    plan = shader.Plan(canvas, spec, 4, None)
    (sprite,), (effect,) = plan.sprites, spec["effects"]
    first, last = (np.array(sprite["place"](t))[:, :2] for t in (0, 1))
    written, out = geom.travel_path(canvas, effect["path"]), []
    for it, went in zip(sprite["items"], np.hypot(*(last - first).T)):
        go = roadway.ride(written, it, False)
        begin, end = (np.array(go(far)[:2]) for far in roadway.reach(it, effect))
        out.append((went, np.hypot(*(end - begin))))
    return out, plan


@pytest.mark.parametrize("scene,more", [
    pytest.param(_street, {}, id="옆모습"), pytest.param(_belt, {}, id="컨베이어"), pytest.param(_sea, {"road": False}, id="멀어지는 배"),
    pytest.param(_station, {"road": False}, id="주유소"), pytest.param(_street, {"road": True}, id="road가 true여도 옆모습"),
    pytest.param(_belt, {"road": True}, id="road가 true여도 컨베이어")])
def test_nothing_to_leave_means_the_whole_trip(scene, more):
    """벗어날 길이 없는 움직임은 적은 거리를 다 간다. #169에서는 반만 가거나(배·주유소) 아예 멈췄다(옆모습·컨베이어)."""
    trips, plan = _trip(scene(), **more)
    assert trips and all(more.get("road") and "바닥색만 확인함" in w for w in plan.warnings)  # 도로라는데 못 찾았으면 말은 남긴다
    for went, asked in trips:
        assert asked > 100 and went == pytest.approx(asked, rel=.01)


class Across(Way):
    """화면을 가로지르는 길. bend(x) → G."""

    def __init__(self, bend, half):
        self.half, x = half, np.arange(-60, 60, .1)
        self.c = np.stack([x, bend(x)], 1)
        step = np.gradient(self.c, axis=0)
        self.t = step / np.linalg.norm(step, axis=1)[:, None]
        self.s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(self.c, axis=0), axis=1))]

    def at(self, x, side):
        i = int(np.abs(self.c[:, 0] - x).argmin())
        t = self.t[i]
        return self.c[i] + np.array([t[1], -t[0]]) * side * self.half, math.atan2(t[0], t[1])


def _across(tilt, high, amp, wave, field=(70, 170, 200), slant=0., road=True, stand=(-2, -.5), wide=(.35, .35)):
    """비스듬히 내려다본 S자 길이 화면을 좌우로 가로지르는데 곧게 적은 레시피 → (그림의 이름, Plan). stand: 차가 선 (X, 옆자리), wide: 양 끝에 적은 너비."""
    name = tilt, high, amp, wave, field, stand
    if name not in _drawn:
        camera = Camera(tilt, high, back=-high / math.tan(math.radians(tilt)))
        way = Across(lambda x: amp * np.sin(x / wave), 3.6)
        _drawn[name] = camera, way, *draw(camera, way, [(*stand, WHITE, 1)], field=field)
    _, _, _, shown, (car,) = picture(name)
    x0, y0, x1, y1 = car["box"]
    y = np.mean([f[1] for f in car["foot"]]) / H
    move = {"type": "move", "path": [[0, y + slant, wide[0]], [1, y - slant, wide[1]]], "items": [{"box": [x0 / W, y0 / H, x1 / W, y1 / H]}], "distance": 1.2, "road": road}
    return name, shader.Plan(geom.Canvas(shown, W, H), recipe.normalize({"version": 1, "effects": [move]}), 5.5, None)


@pytest.mark.parametrize("slant", [0., .05], ids=["수평", "기운"])
@pytest.mark.parametrize("view", [(40, 26, 7, 8), (50, 34, 8, 9), (60, 34, 7, 9), (50, 34, 8, 9, (60, 95, 75))], ids=["40도", "50도", "60도", "풀밭"])
def test_a_bend_across_the_picture_is_followed(view, slant):
    """[메인] 화면을 가로지르는 굽은 길을 수평 두 점으로 적으면 옆모습으로 보고 도로를 찾지 않아 차가 밭으로 나갔다. road가 true면 찾는다."""
    name, plan = _across(*view, slant=slant)
    assert plan.strips[0].path is not None and any("도로에 맞춤" in w for w in plan.warnings)
    ((_, rows),) = track(plan, name)
    assert np.abs(rows[:, :2]).max() < .9 and np.ptp(rows[:, 3]) > 3


OUTER = [(40, 26, 7, 8), (50, 34, 8, 9), (60, 34, 7, 9), (50, 34, 8, 9, (60, 95, 75))]


@pytest.mark.parametrize("x", [-7, -2, 4])
@pytest.mark.parametrize("view", OUTER, ids=["40도", "50도", "60도", "풀밭"])
def test_a_car_in_the_outer_lane_stays_on_the_road(view, x):
    """이슈 #174: 바깥 차로에 선 차는 둘레에 도로보다 밭이 넓어 밭 색을 바닥색으로 알았다. 도로를 못 찾고 반만 가면서도 밭으로 나갔다."""
    name, plan = _across(*view, stand=(x, .5))
    ((_, rows),) = track(plan, name)
    print(f"벗어남 {np.abs(rows[:, :2]).max():.2f} · 간 거리 {np.ptp(rows[:, 3]):.1f}m")
    assert np.abs(rows[:, :2]).max() < .95
    assert plan.strips[0].path is not None and np.abs(plan.strips[0].ground - (97, 94, 91)).max() < 8 and np.ptp(rows[:, 3]) > 1


@pytest.mark.parametrize("wide", [(.35, .35), (.28, .42), (.42, .28)], ids=["고른 너비", "넓어짐", "좁아짐"])
@pytest.mark.parametrize("view", OUTER, ids=["40도", "50도", "60도", "풀밭"])
def test_a_car_in_the_outer_lane_barely_moves_when_the_road_is_unknown(monkeypatch, view, wide):
    """둘째로 흔한 색으로도 도로를 못 찾고 양옆의 색이 갈리면, 어느 쪽이 도로여도 벗어나지 않는 데까지만 가고 말을 남긴다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    name, plan = _across(*view, stand=(-2, .5), wide=wide)
    ((_, rows),) = track(plan, name)
    print(f"벗어남 {np.abs(rows[:, :2]).max():.2f} · 간 거리 {np.ptp(rows[:, 3]):.1f}m · {plan.warnings}")
    assert np.abs(rows[:, :2]).max() < 1 and any("알아보지 못해" in w for w in plan.warnings)


@pytest.mark.parametrize("tilt,high", [(12, 5), (28, 14)])
@pytest.mark.parametrize("side", [.72, -.6])
def test_an_unknown_straight_road_ahead_still_lets_the_outer_lane_drive(monkeypatch, tilt, high, side):
    """멀어지는 곧은 길에서는 양옆이 차선 밖이라 바깥 차로 차의 양옆 색이 갈리는 것이 당연하다. 그것으로 세우지 않고 전처럼 반만 간다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    camera, name = Camera(tilt, high, back=-6), ("멀어지는 곧은 길", tilt, side)
    _drawn[name] = camera, Way(lambda g: 0 * g), *draw(camera, Way(lambda g: 0 * g), [(12, side, WHITE, 1)])
    _, _, _, shown, (car,) = picture(name)
    (x0, y0, x1, y1), far = car["box"], float(camera.project(0, 60)[1])
    broad = lambda y: float(np.ptp(camera.project([-5.5, 5.5], camera.ground(W / 2, y)[1])[:, 0])) / W  # noqa: E731
    move = {"type": "move", "path": [[.5, 1, broad(H)], [.5, far / H, broad(far)]], "items": [{"box": [x0 / W, y0 / H, x1 / W, y1 / H]}], "distance": 1.2, "road": True}
    plan = shader.Plan(geom.Canvas(shown, W, H), recipe.normalize({"version": 1, "effects": [move]}), 5.5, None)
    (it,), ((_, rows),) = plan.sprites[0]["items"], track(plan, name)
    assert plan.strips[0].path is None and plan.strips[0].split(it)
    assert np.abs(rows[:, :2]).max() < 1 and np.ptp(rows[:, 3]) > 4 and not any("세워" in w for w in plan.warnings)


@pytest.mark.parametrize("floor", [None, (52, 50, 48)], ids=["바닥색을 앎", "그늘색을 바닥색으로 앎"])
def test_an_unknown_road_is_told_and_its_colour_still_watched(monkeypatch, floor):
    """[메인] road가 true인데 도로를 못 찾으면 거리는 줄이지 않더라도 바닥색은 확인하고 말을 남긴다. 말없이 다 가서 도로를 벗어났다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    if floor:
        monkeypatch.setattr(roadway, "_floor", lambda *args: np.array(floor, "f4"))
    name, plan = _across(60, 34, 7, 9)
    assert plan.strips[0].path is None and any("알아보지 못해" in w for w in plan.warnings)
    ((_, rows),) = track(plan, name)
    assert np.abs(rows[:, :2]).max() < 1


def test_colours_that_disagree_shorten_the_trip(monkeypatch):
    """도로를 못 찾았고 차 양옆의 색도 갈리면 어느 쪽이 도로인지 모른다: 짧게 간다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    image, path, boxes = _street()
    image[:, int(boxes[0][2] * W) + 10:] = (60, 160, 190)
    ((went, asked),), plan = _trip((image, path, boxes), road=True)
    assert went < .7 * asked and any("거리를 줄임" in w for w in plan.warnings)


@pytest.mark.parametrize("scene", [_sea, _station])
def test_receding_without_a_word_is_still_short(monkeypatch, scene):
    """road를 적지 않은 예전 레시피가 멀어지는데 도로를 못 알아보면 전처럼 짧게 간다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    ((went, asked),), plan = _trip(scene())
    assert .3 * asked < went < .7 * asked and any("알아보지 못해" in w for w in plan.warnings)


@pytest.mark.parametrize("cars", [
    ((540, 600),), ((540, 700),), ((300, 480),), ((330, 600),), ((360, 700),),
    ((150, 260), (430, 260), (710, 260)), ((150, 220), (430, 220), (710, 220)), ((150, 220), (490, 220), (830, 220))],
    ids=["600px", "700px", "480px 왼쪽", "600px 왼쪽", "700px 왼쪽", "세 대 20px", "세 대 60px", "세 대 120px"])
def test_a_big_or_crowded_side_view_goes_the_whole_trip(cars):
    """[메인] road가 true인 옆모습에서 차 양옆이 화면 밖이거나 옆 차에 가리면 다시 서거나 반만 갔다. 모르는 것은 갈리는 것이 아니다."""
    trips, plan = _trip(_street(cars=cars), road=True)
    assert len(trips) == len(cars) and not any("세워" in w or "줄임" in w for w in plan.warnings)
    for went, asked in trips:
        assert asked > 100 and went == pytest.approx(asked, rel=.01)


def test_top_view_without_a_road_goes_all_the_way(monkeypatch):
    """위에서 본 것(너비가 고른 길)은 도로를 못 찾아도 줄이지 않는다."""
    monkeypatch.setattr(roadway, "_starts", lambda *args: [])
    plan = drive("위", "두 점")
    assert plan.strips[0].path is None and not plan.warnings
    now = np.array(plan.sprites[0]["place"](1.))
    _as_before(monkeypatch)
    np.testing.assert_allclose(now, np.array(drive("위", "두 점").sprites[0]["place"](1.)), atol=.5)


def test_wrong_floor_colour_does_not_hold_the_car():
    """도로를 못 찾았고 선 자리부터 바닥색이 아니면 바닥색을 모르는 것이다: 세워 두지 않고 짧게 간다."""
    image, path, boxes = _street()
    ((went, asked),), plan = _trip((image, [[*path[0][:2], .2], [*path[1][:2], .32]], boxes))  # 너비가 달라 다가오는 차로 읽힌다
    (it,), strip = plan.sprites[0]["items"], plan.strips[0]
    assert strip.path is None and np.abs(strip.ground - (112, 141, 151)).max() < 6 and strip.strange(it)
    assert .3 * asked < went < .7 * asked and not any("세워" in w for w in plan.warnings)


@pytest.mark.parametrize("broken", ["trace", "_clear"])
def test_an_error_while_measuring_does_not_lose_the_scene(monkeypatch, broken):
    """도로를 재다 예외가 나면 적힌 길로 짧게 보내고 까닭을 남긴다. 전에는 같은 오류를 세 번 되풀이하고 카메라만 남았다."""
    def fail(*args):
        raise ValueError("재다가\n넘어짐")
    monkeypatch.setattr(roadway, broken, fail)
    plan = drive("S자", "두 점")
    (told,) = [w for w in plan.warnings if "오류" in w]
    assert told == "effects[0](move): 도로를 재다 오류가 나 적힌 길로 짧게 보냄(ValueError: 재다가 넘어짐)"
    monkeypatch.undo()
    _as_before(monkeypatch)
    old = drive("S자", "두 점")
    ride = lambda p: [np.array(p.sprites[0]["place"](t)) for t in (0, 1)]  # noqa: E731
    (a, b), (c, d) = ride(plan), ride(old)
    short, full = (np.hypot(*(y - x)[:, :2].T) for x, y in ((a, b), (c, d)))
    assert (short > .3 * full).all() and (short < .75 * full).all()


def test_road_key_keeps_old_recipes_as_they_are():
    """road가 없는 예전 레시피는 정리해도 칸이 생기지 않고 해시도 그대로라, 다시 만들지 않는다."""
    move = {"type": "move", "path": [[.5, 1, .9], [.5, .4, .1]], "items": [{"box": [.4, .7, .6, .8]}]}
    old = {"version": 1, "effects": [move]}
    assert "road" not in recipe.normalize(old)["effects"][0] and recipe.recipe_hash(old) == "c389c18d28bfef23"
    assert recipe.recipe_hash({"version": 1, "effects": [{"type": "steam", "box": [.2, .2, .6, .6]}]}) == "78fed1578a7e1786"
    assert recipe.normalize({"version": 1, "effects": [{**move, "road": False}]})["effects"][0]["road"] is False
    assert recipe.check({"version": 1, "effects": [{**move, "road": "아니오"}]})[1]
