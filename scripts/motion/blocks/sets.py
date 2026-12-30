"""세트(방·마당·길·들판·가게·빈 바탕, 그 밖의 곳은 places.py, 달은 moon.py)와 빛. 세트의 끝은 어디서도 보이지 않는다: 안은 벽 넷과 천장으로 막고(카메라 쪽은 빛이 지나가는 벽),
밖은 바닥이 안개 속으로 사라진다. 딸린 장식은 things·cast의 자리와 겹치면 빠진다.
"""

from dataclasses import dataclass, field
import math

import numpy as np

from . import moon, places
from .bases import FRONT, _box_room, _decor, kit_time, tint
from .solid import BOX, GHOST, GRASS, MATTE, ROAD, TILE, WATER, WOOD, Kit, bounds, chain, move, rgb, shade, turn


CEIL = rgb("#e9effa") * 2.4  # 치는 천장(lower): 천장은 되튄 빛만 받아 흰색 그대로는 벽과 비슷하게 어둡고 누렇다. 화면에서 벽보다 밝고 덜 누렇게 보이는 값


@dataclass
class Stage:
    kit: Kit
    light: dict
    inside: bool
    roam: tuple  # 다닐 수 있는 네모(왼쪽, 뒤, 오른쪽, 앞)
    back: float  # 뒤 벽(벽에 거는 것의 자리)
    limit: tuple  # 카메라가 있을 수 있는 네모(왼쪽, 오른쪽, 앞, 높이)
    decor: list = field(default_factory=list)  # (물건, 자리 x·z, 각도)
    cut: list = field(default_factory=list)  # 카메라가 그 바깥에 있으면 그리지 않는 벽: (첫 조각, 끝 조각, 축, 쪽, 자리)

    def seen(self, rows, eye):
        """좁은 곳(엘리베이터)을 밖에서 들여다볼 때 앞을 막는 벽을 뺀 조각들."""
        gone = [range(a, b) for a, b, axis, side, at in self.cut if eye[axis] * side > at - .08]
        return np.delete(rows, np.concatenate(gone), 0) if gone else rows

    def lower(self, tall, trim=True):
        """천장을 tall까지 낮춘다(이미 낮으면 그대로): 벽을 그만큼 줄이고, 천장과 거기 붙은 등은 내리고, 벽 높이 달린 차양·창은 그 아래로 옮긴다.
        천장 판은 벽보다 밝은 흰색으로 바꾼다. trim: 벽과 만나는 데에 흰 몰딩을 둘러 천장이 벽과 이어진 것이 보이게 한다."""
        roofs = [i for i, c in enumerate(self.cut) if c[2] == 1]
        if not roofs:
            return
        rows = self.kit.array()
        slab = max((i for r in roofs for i in range(*self.cut[r][:2])), key=lambda i: rows[i, 3] * rows[i, 11])  # 등이 아니라 천장 판
        old = float(bounds(rows[slab:slab + 1])[0][0, 1])
        drop = old - tall
        if drop <= 0:
            return
        low, high = (v[:, 1] for v in bounds(rows))
        roof = rows[:, 13] > old - .12
        wall = ~roof & (high > old - .12) & (low < .12)
        hung = ~roof & ~wall & (low > .5)
        rows[roof, 13] -= drop
        rows[slab, 16:19] = CEIL  # 벽과 같은 색이면 벽 위쪽을 치는 것으로 보인다
        rows[wall, 13] -= drop / 2
        rows[wall, 7] -= drop / 2
        if hung.any():
            rows[hung, 13] -= max(float(high[hung].max()) - tall + .04, 0)
        self.kit.rows = rows.tolist()
        self.cut = [(a, b, axis, side, at - drop if axis == 1 else at) for a, b, axis, side, at in self.cut]
        self.limit = (*self.limit[:3], tall - .3)
        if not trim:
            return
        half, front, white = self.limit[1] + .25, self.limit[2] + .3, rgb("white")
        self.kit.owner = "set"
        self.kit.box(move(0, tall - .045, self.back + .03), (half, .045, .03), white, .012)
        for side in (-1, 1):
            begin = len(self.kit.rows)
            self.kit.box(move(side * (half - .03), tall - .045, (self.back + front) / 2), (.03, .045, (front - self.back) / 2), white, .012, flags=GHOST)
            self.cut.append((begin, len(self.kit.rows), 0, side, half + .08))


# 시간대: 해의 쪽, 햇빛, 해의 크기, 하늘빛(위·아래), 뒤 하늘(위·아래), 밝기. 앞의 것은 밖, 뒤의 것은 안
OUT = {
    "day": ((-.55, 1.05, .62), (2.2, 1.92, 1.5), .055, (.55, .74, 1.02), (.66, .7, .68), (.62, 1.15, 1.9), (1.5, 1.75, 1.9), .5),
    "evening": ((-.85, .5, .5), (2.1, 1.15, .58), .08, (.62, .55, .82), (.95, .66, .55), (.75, .66, 1.05), (1.75, 1.1, .7), .52),
    "night": ((.5, 1.1, .6), (.42, .52, .85), .08, (.16, .21, .42), (.17, .19, .32), (.03, .05, .15), (.10, .13, .28), .78)}
IN = {
    "day": ((-.6, 1.0, .72), (2.0, 1.72, 1.34), .08, (.58, .67, .82), (.76, .69, .61), (.6, .8, 1.0), (.98, .9, .8), .5),
    "evening": ((-.8, .72, .66), (1.95, 1.18, .66), .1, (.62, .52, .6), (.84, .62, .48), (.6, .5, .7), (1.0, .7, .5), .52),
    "night": ((-.25, 1.2, .55), (1.25, .92, .55), .22, (.3, .28, .36), (.4, .32, .27), (.05, .07, .18), (.12, .13, .25), .62)}
LUNAR = ((-.55, .95, .75), (1.75, 1.7, 1.62), .05, (.2, .22, .32), (.2, .2, .22), (.004, .005, .012), (.012, .013, .024), .56)  # 달 위: 하늘은 검지만 햇빛을 받아 얼굴이 환하다
TONE = {"warm": (1.03, 1.0, .95), "clear": (1.0, 1.0, 1.02), "cool": (.93, 1.0, 1.1), "pink": (1.06, .96, 1.0)}

BEAM = (-.1, 0.0, -2.0)  # 안에서 창틀 모양 햇빛이 떨어지는 바닥(뒤 벽으로 꺾여 오른다)


def light(kind, time, tone, inside):
    way, sun, wide, high, low, back_high, back_low, exposure = LUNAR if kind == "moon" else (IN if inside else OUT)[time]
    way, k = np.array(way) / np.linalg.norm(way), np.array(TONE[tone])
    out = {"sun": way, "sun_color": np.array(sun) * k, "sun_wide": wide, "sky_high": np.array(high) * k, "sky_low": np.array(low) * k,
           "back_high": np.array(back_high) * k, "back_low": np.array(back_low) * k, "haze": np.array(back_low) * k * (1 if inside else .8), "haze_far": 1e4 if inside else 38.0, "exposure": exposure,
           "beam": (*BEAM, {"day": .95, "evening": 1.1}.get(time, 0.0) if kind in ("room", "shop", *places.SUNNY) else 0.0)}
    return out


def room(kit, wall, floor):
    out = _box_room(kit, tint(wall, "#f3dfc4"), tint(floor, "#cf9a63"), WOOD, rgb("white"))
    return *out, [_decor("window", (-.75, None), FRONT), _decor("picture", (.75, None), FRONT), _decor("plant", (-2.35, -2.0), FRONT, size=1.25),
                  _decor("rug", (.1, .15), 0, size=1.25, color="#f3dba6", accent="#eeb08e"), _decor("lamp", (2.3, -2.05), FRONT), _decor("shelf", (1.7, -2.25), FRONT)]


def shop(kit, wall, floor):
    out = _box_room(kit, tint(wall, "#dcebdc"), tint(floor, "#efe2cc"), TILE, rgb("white"))
    stripes = (rgb("coral"), rgb("white"))
    for i in range(14):
        kit.box(chain(move(-3.25 + .5 * i, 2.55, -2.2), turn("x", .5)), (.25, .03, .34), stripes[i % 2], .02)
    return *out, [_decor("shelf", (-2.1, -2.25), FRONT), _decor("shelf", (-.85, -2.25), FRONT, color="teal"), _decor("shelf", (.4, -2.25), FRONT), _decor("fridge", (1.55, -2.1), FRONT),
                  _decor("plant", (2.5, -2.0), FRONT, size=1.1)]


def _ground(kit, color, mat):
    kit.box(move(0, -.5, 0), (160, .5, 160), color, .001, mat)


def _clouds(kit, time, far=-34):
    if time == "night":
        kit.ball(move(-5, 15, far), 1.5, rgb("#fff2c8") * 1.3, 4, GHOST)
        for i in range(26):
            kit.ball(move(-16 + (i * 7.3) % 32, 8 + (i * 3.7) % 15, far), .07 + .04 * (i % 3), rgb("white") * 1.2, 4, GHOST)
        return
    c = rgb("white") * (1.0 if time == "day" else .95) * (np.ones(3) if time == "day" else np.array([1, .82, .74]))
    for x, y, s in ((-8, 12, 1.5), (5, 15.5, 1.9), (12, 10, 1.3), (-15, 17, 1.7), (0, 21, 1.5)):
        for dx, dy, r in ((0, 0, 1), (1.05, -.18, .75), (-1.05, -.2, .7), (.4, .4, .7)):
            kit.ball(move(x + dx * s, y + dy * s, far), (r * s, r * s * .72, r * s * .6), c * 1.02, 4, GHOST)


def _grass(kit, color, spots):
    """풀포기 몇 개(바닥이 밋밋하지 않게)."""
    for i in range(spots):
        w, d = i * 2.4, 1.1 + 4.4 * math.sqrt((i + .5) / spots)
        x, z = d * math.cos(w), d * math.sin(w) * .9
        for j in (-1, 0, 1):
            kit.rod(chain(move(x + .03 * j, .035, z), turn("z", -.4 * j), turn("x", .25 * (i % 3 - 1))), .016, .003, .05 + .014 * (i % 3), shade(color, .85 + .12 * (i % 3)), r=.002)


def yard(kit, wall, floor):
    grass = tint(floor, "#7fb955")
    _ground(kit, grass, GRASS)
    _grass(kit, grass, 26)
    more = [_decor("fence", (x, -2.75), FRONT) for x in (-4.5, -3, -1.5, 0, 1.5, 3, 4.5)]
    more += [_decor("fence", (side * 3.7, z), math.pi if side > 0 else 0) for side in (-1, 1) for z in (-2, -.5, 1)]
    more += [_decor("tree", (-2.4, -3.9), 0, size=1.5), _decor("tree", (2.9, -4.4), 1, size=1.7), _decor("bush", (.7, -3.4), 0, size=1.3), _decor("house", (-6.2, -7.5), FRONT + .3, size=1.8, color="cream"),
             _decor("tree", (6.5, -8), 2, size=2), _decor("tree", (.5, -9), 2.5, size=2), _decor("flower", (-2.7, -2.2), 0), _decor("flower", (2.6, -2.3), 1, color="yellow", accent="orange"), _decor("bush", (3.1, .2), 2)]
    return (-3.1, -2.2, 3.1, 2.6), -2.7, (-3.4, 3.4, 9.5, 5.0), more


def street(kit, wall, floor):
    _ground(kit, rgb("#8f8d90"), ROAD)
    walk = tint(floor, "#d9cdb9")
    kit.box(move(0, -.02, -2.0), (60, .1, 1.35), walk, .02, TILE)  # 보도(뒤쪽). 찻길은 앞쪽
    kit.box(move(0, -.01, -.66), (60, .095, .06), rgb("#eee7da"), .02)
    kit.box(move(0, -.09, 5.2), (60, .1, .05), rgb("white"), .002)
    for i in range(-9, 10):
        kit.box(move(i * 1.9, -.092, 2.0), (.5, .1, .055), rgb("white"), .002)
    tones = ("#f1c9a5", "#a9cfd8", "#f2dd9a", "#d9b3c4", "#b9d3a6", "#e7a98c", "#c9c1e2")
    for i in range(-4, 5):
        kind = (i + 4) % 7
        tall, x = 2.1 + .65 * ((i * 5 + 3) % 4), i * 2.75
        kit.box(move(x, tall, -4.6), (1.33, tall, 1.2), rgb(tones[kind]) if wall is None else wall, .06)
        kit.box(move(x, 2 * tall, -4.6), (1.42, .09, 1.28), shade(rgb(tones[kind]), .8), .05)
        kit.box(move(x - .55, .55, -3.4), (.34, .62, .03), rgb("brown"), .02)
        for y in range(1, int(tall * 2 / 1.15) + 1):
            for dx in (-.6, .6):
                if y * 1.15 + .5 < tall * 2:
                    lit = kit_time(kit) != "day" and (i * 3 + y * 5 + (dx > 0)) % 3 != 0
                    kit.box(move(x + dx, y * 1.15 + .35, -3.4), (.3, .3, .03), rgb("white"), .02)
                    kit.box(move(x + dx, y * 1.15 + .35, -3.385), (.24, .24, .03), rgb("#ffd98a") * 1.4 if lit else rgb("#9cc6d8"), .01, 4 if lit else MATTE)
        kit.box(move(x + .5, .72, -3.4), (.5, .42, .03), rgb("#ffe2a0") * (1.3 if kit_time(kit) != "day" else 1), .02, 4 if kit_time(kit) != "day" else MATTE)
        for j in range(5):
            kit.box(chain(move(x + .1 + .2 * j, 1.28, -3.2), turn("x", .55)), (.1, .02, .24), (rgb("white"), rgb(("coral", "teal", "yellow")[i % 3]))[j % 2], .015)
    return (-3.4, -2.9, 3.4, 3.2), -3.3, (-6, 6, 10, 5.0), [
        _decor("street_lamp", (-1.9, -1.0), FRONT), _decor("tree", (2.3, -1.5), 0, size=1.15), _decor("tree", (-4.6, -1.5), 1, size=1.2), _decor("street_lamp", (5.4, -1.0), FRONT), _decor("mailbox", (1.15, -2.7), FRONT)]


def field_(kit, wall, floor):
    grass = tint(floor, "#93c15c")
    _ground(kit, grass, GRASS)
    _grass(kit, grass, 40)
    for x, z, w, h, k in ((-13, -26, 15, 5.2, .86), (12, -30, 18, 6.5, .8), (0, -40, 26, 8, .74)):
        kit.ball(move(x, -.6, z), (w, h, w * .5), shade(grass, k), GRASS)
    return (-3.6, -3.4, 3.6, 2.8), -6, (-6, 6, 10, 5.0), [
        _decor("tree", (-3.6, -5.5), 0, size=1.9), _decor("tree", (4.6, -8), 1, size=2.2), _decor("pine", (7.5, -12), 0, size=2), _decor("pine", (-8, -13), 0, size=2.4), _decor("bush", (2.6, -4.2), 0, size=1.3),
        _decor("flower", (-1.7, -2.3), 0, color="white", accent="yellow"), _decor("flower", (2.3, -1.9), 1), _decor("rock", (-2.7, -2.9), 0), _decor("flower", (-2.6, .3), 2, color="yellow", accent="orange")]


def studio(kit, wall, floor):
    c = tint(floor if floor is not None else wall, "#f0d9b8")
    if kit.time == "night" and floor is None:
        c = shade(c, .8) if wall is not None else rgb("#56607f")
    elif kit.time == "night":
        c = shade(c, .5)
    kit.box(move(0, -.5, 0), (160, .5, 160), c, .001)
    return (-3, -2.6, 3, 2.6), -2.6, (-6, 6, 10, 5.5), []


def water(kit, level, flood, t):
    """세트를 채운 물. 겉이 물결치는 큰 상자라 어느 세트에서나 끝이 보이지 않는다."""
    if level > .004:
        kit.add(BOX, move(0, (level - .4) / 2, 0), (160, (level + .4) / 2, 160), rgb(flood["color"]), WATER, (.001, t, flood["waves"], 0))


MAKERS = {"room": room, "shop": shop, "yard": yard, "street": street, "field": field_, "studio": studio, "moon": moon.moon, **places.MAKERS}


def make(setting):
    kit, kind = Kit(), setting["kind"]
    kit.owner, kit.time = "set", setting["time"]
    kit.cut = []
    inside = kind in ("room", "shop") or kind in places.INSIDE
    wall, floor = (rgb(setting[n]) if setting[n] else None for n in ("wall", "floor"))
    kit.wall = wall
    roam, back, limit, decor = (moon.village if setting.get("moon") == "roof" else MAKERS[kind])(kit, wall, floor)
    rays = light(kind, setting["time"], setting["tone"], inside or kind == "studio")
    if kind == "studio" and setting["time"] == "night":  # 밤: 바닥은 제 빛깔 그대로 두고, 멀리는 바탕(wall)의 어두운 빛깔로 잦아든다
        dark = light(kind, "night", setting["tone"], False)
        rays.update({n: rays[n] * .45 + dark[n] * .55 for n in ("sun_color", "sky_high", "sky_low")})
        far = wall if wall is not None else shade(floor, .3) if floor is not None else rgb("#1d2540")
        glow = np.minimum(far * (rays["sky_high"] + rays["sky_low"]) * .9, .12 + .25 * far)
        rays.update(back_high=glow * .55, back_low=glow * 1.25, haze=glow * 1.25, haze_far=13.0)
    elif kind == "studio":  # 바닥이 같은 빛깔의 뒤 배경으로 이어진다
        c = floor if floor is not None else wall if wall is not None else rgb("#f0d9b8")
        glow = c * (rays["sun_color"] * rays["sun"][1] + (rays["sky_high"] + rays["sky_low"]) * .5)
        rays.update(back_high=glow * .86, back_low=glow, haze=glow, haze_far=11.0)
    elif setting.get("moon") == "big":
        moon.sky(kit)
    elif not inside and kind != "moon" and not setting.get("moon"):
        _clouds(kit, setting["time"])
    return Stage(kit, rays, inside, roam, back, limit, decor if setting["decor"] else [], kit.cut)
