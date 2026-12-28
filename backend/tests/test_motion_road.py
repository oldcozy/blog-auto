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


def draw(camera, way, cars, field=(70, 170, 200), lanes=2, seed=1, sky=(225, 200, 170), shoulder=.94):
    """(차 없는 그림, 차 있는 그림, 차마다 dict). cars: (앞 거리 G, 옆자리, 색, 방향)."""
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
        cv2.fillPoly(shade, [np.int32([corner(a, b, 0) for a, b in ((-1.07, -1.15), (-1.07, 1.15), (1.07, 1.15), (1.07, -1.15))])], 1)
        size = float(np.linalg.norm(corner(-1, 1, 0) - corner(-1, -1, 0)))
        image = image * (1 - .55 * cv2.GaussianBlur(shade, (0, 0), max(.03 * size, .8)))[..., None]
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
