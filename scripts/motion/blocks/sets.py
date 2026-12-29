"""세트(방·마당·길·들판·가게·빈 바탕)와 빛. 세트의 끝은 어디서도 보이지 않는다: 안은 벽 넷과 천장으로 막고(카메라 쪽은 빛이 지나가는 벽),
밖은 바닥이 안개 속으로 사라진다. 딸린 장식은 things·cast의 자리와 겹치면 빠진다.
"""

from dataclasses import dataclass, field
import math

import numpy as np

from .scene import THINGS
from .solid import BOX, GHOST, GRASS, MATTE, ROAD, TILE, WATER, WOOD, Kit, chain, move, rgb, shade, turn


@dataclass
class Stage:
    kit: Kit
    light: dict
    inside: bool
    roam: tuple  # 다닐 수 있는 네모(왼쪽, 뒤, 오른쪽, 앞)
    back: float  # 뒤 벽(벽에 거는 것의 자리)
    limit: tuple  # 카메라가 있을 수 있는 네모(왼쪽, 오른쪽, 앞, 높이)
    decor: list = field(default_factory=list)  # (물건, 자리 x·z, 각도)


# 시간대: 해의 쪽, 햇빛, 해의 크기, 하늘빛(위·아래), 뒤 하늘(위·아래), 밝기. 앞의 것은 밖, 뒤의 것은 안
OUT = {
    "day": ((-.55, 1.05, .62), (2.2, 1.92, 1.5), .055, (.55, .74, 1.02), (.66, .7, .68), (.62, 1.15, 1.9), (1.5, 1.75, 1.9), .5),
    "evening": ((-.85, .5, .5), (2.1, 1.15, .58), .08, (.62, .55, .82), (.95, .66, .55), (.75, .66, 1.05), (1.75, 1.1, .7), .52),
    "night": ((.5, 1.1, .6), (.42, .52, .85), .08, (.16, .21, .42), (.17, .19, .32), (.03, .05, .15), (.10, .13, .28), .78)}
IN = {
    "day": ((-.6, 1.0, .72), (2.0, 1.72, 1.34), .08, (.58, .67, .82), (.76, .69, .61), (.6, .8, 1.0), (.98, .9, .8), .5),
    "evening": ((-.8, .72, .66), (1.95, 1.18, .66), .1, (.62, .52, .6), (.84, .62, .48), (.6, .5, .7), (1.0, .7, .5), .52),
    "night": ((-.25, 1.2, .55), (1.25, .92, .55), .22, (.3, .28, .36), (.4, .32, .27), (.05, .07, .18), (.12, .13, .25), .62)}
TONE = {"warm": (1.03, 1.0, .95), "clear": (1.0, 1.0, 1.02), "cool": (.93, 1.0, 1.1), "pink": (1.06, .96, 1.0)}

BEAM = (-.1, 0.0, -2.0)  # 안에서 창틀 모양 햇빛이 떨어지는 바닥(뒤 벽으로 꺾여 오른다)


def light(kind, time, tone, inside):
    way, sun, wide, high, low, back_high, back_low, exposure = (IN if inside else OUT)[time]
    way, k = np.array(way) / np.linalg.norm(way), np.array(TONE[tone])
    out = {"sun": way, "sun_color": np.array(sun) * k, "sun_wide": wide, "sky_high": np.array(high) * k, "sky_low": np.array(low) * k,
           "back_high": np.array(back_high) * k, "back_low": np.array(back_low) * k, "haze": np.array(back_low) * k * (1 if inside else .8), "haze_far": 1e4 if inside else 38.0, "exposure": exposure,
           "beam": (*BEAM, {"day": .95, "evening": 1.1}.get(time, 0.0) if kind in ("room", "shop") else 0.0)}
    return out


def tint(own, usual):
    """적어 둔 빛깔(배열), 없으면 늘 쓰던 것."""
    return rgb(usual) if own is None else own


def _decor(kind, at, yaw, **more):
    _, color, accent, _ = THINGS[kind]
    return {"id": "", "kind": kind, "size": 1.0, "color": color, "accent": accent, "fill": "none", "open": 0.0, **more}, at, yaw


FRONT = -math.pi / 2  # 화면 앞(카메라)을 보는 각도


def _box_room(kit, wall, floor, mat, base, half=3.4, back=-2.5, front=7.2, tall=4.6):
    middle, deep = (back + front) / 2, (front - back) / 2
    kit.box(move(0, -.1, middle), (half + .3, .1, deep + .3), floor, .001, mat)
    kit.box(move(0, tall / 2, back - .1), (half + .3, tall / 2 + .1, .1), wall, .001)
    for side in (-1, 1):  # 옆벽·앞벽·천장은 카메라에만 보인다(빛이 옆에서 들어와 장난감 상자처럼 환하다)
        kit.box(move(side * (half + .1), tall / 2, middle), (.1, tall / 2 + .1, deep + .3), wall, .001, flags=GHOST)
        kit.box(move(side * (half - .02), .07, middle), (.02, .07, deep), base, .006, flags=GHOST)
    kit.box(move(0, tall / 2, front + .1), (half + .3, tall / 2 + .1, .1), wall, .001, flags=GHOST)
    kit.box(move(0, tall + .1, middle), (half + .3, .1, deep + .3), rgb("white"), .001, flags=GHOST)
    kit.box(move(0, .07, back + .02), (half, .07, .02), base, .008)
    return (-half + .5, back + .45, half - .5, 2.6), back, (-half + .25, half - .25, front - .3, tall - .3)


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
    kit.box(move(0, -.5, 0), (160, .5, 160), c, .001)
    return (-3, -2.6, 3, 2.6), -2.6, (-6, 6, 10, 5.5), []


def water(kit, level, flood, t):
    """세트를 채운 물. 겉이 물결치는 큰 상자라 어느 세트에서나 끝이 보이지 않는다."""
    if level > .004:
        kit.add(BOX, move(0, (level - .4) / 2, 0), (160, (level + .4) / 2, 160), rgb(flood["color"]), WATER, (.001, t, flood["waves"], 0))


def kit_time(kit):
    return kit.time


MAKERS = {"room": room, "shop": shop, "yard": yard, "street": street, "field": field_, "studio": studio}


def make(setting):
    kit, kind = Kit(), setting["kind"]
    kit.owner, kit.time = "set", setting["time"]
    inside = kind in ("room", "shop")
    wall, floor = (rgb(setting[n]) if setting[n] else None for n in ("wall", "floor"))
    roam, back, limit, decor = MAKERS[kind](kit, wall, floor)
    rays = light(kind, setting["time"], setting["tone"], inside or kind == "studio")
    if kind == "studio":  # 바닥이 같은 빛깔의 뒤 배경으로 이어진다
        c = floor if floor is not None else wall if wall is not None else rgb("#f0d9b8")
        glow = c * (rays["sun_color"] * rays["sun"][1] + (rays["sky_high"] + rays["sky_low"]) * .5)
        rays.update(back_high=glow * .86, back_low=glow, haze=glow, haze_far=11.0)
    elif not inside:
        _clouds(kit, setting["time"])
    return Stage(kit, rays, inside, roam, back, limit, decor if setting["decor"] else [])
