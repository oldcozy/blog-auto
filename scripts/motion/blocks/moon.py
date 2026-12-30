"""달: 하늘에 크게 뜬 보름달(set.moon big), 빌라 옥상에 얹힌 달(roof), 달 위의 세트(kind moon)와 문을 둘 때 함께 서는 작은 집."""

import math

import numpy as np

from .bases import FRONT, _decor, tint
from .solid import BRICK, GHOST, GLAZE, GLOW, GRAIN, ROAD, chain, move, rgb, shade, turn

FACE = rgb("#ffefc0") * 1.12  # 스스로 빛나는 달의 빛깔
SEAS = ((-.42, .34, .27), (-.08, .52, .2), (.28, .3, .23), (-.3, -.12, .17), (.42, -.18, .15), (.05, -.5, .2), (-.5, -.42, .1), (.1, .04, .09))  # 달의 바다·구덩이: 화면에서 본 자리와 크기(반지름의 몫)
SKY = (1.6, 14.6, -34.0), 4.3  # 밤하늘의 큰 달: 가운데와 반지름
ROOF, TOP, SEAT = (.2, -22.0), 8.75, 2.7  # 달이 얹히는 빌라: 앞면 가운데(x, z), 옥상 높이(다섯 층), 그 위에 얹힌 달의 반지름
HUT = {"moon": (1.25, 2.12, 1.45), "rooftop": (.95, 2.08, 1.42)}  # 문이 달리는 작은 집: 반 너비, 벽 높이, 깊이
STONE = "#a9abb2"


def disc(kit, centre, r, face=FACE, ghost=GHOST, tilt=0.0):
    """카메라 쪽(+z)에 바다가 보이는 둥근 달."""
    kit.ball(move(*centre), r, face, GLOW, ghost)
    for x, y, s in SEAS:
        z = math.sqrt(max(1 - x * x - y * y, 0))
        way = np.array([x, y, z])
        m = chain(move(*(np.asarray(centre) + way * r * .985)), turn("y", math.atan2(x, z)), turn("x", -math.asin(y) + tilt))
        kit.ball(m, (s * r, s * r * .92, .03 * r), face * np.array([.86, .84, .76]), GLOW, ghost)
        kit.ball(m @ move(.12 * s * r, -.1 * s * r, .012 * r), (s * r * .62, s * r * .58, .024 * r), face * np.array([.79, .77, .69]), GLOW, ghost)


def stars(kit, count=60, far=-36, low=2.0):
    for i in range(count):
        kit.ball(move(-24 + (i * 7.31) % 48, low + (i * 5.17) % 30, far), .05 + .035 * (i % 3), rgb("white") * 1.25, GLOW, GHOST)


def sky(kit):
    """옥상·길에서 올려다보는 큰 보름달과 별."""
    disc(kit, *SKY)
    stars(kit, 44, low=7.0)


def bounds(how, whole=False):
    """카메라가 화면에 담을 달의 점들. roof면 달이 얹힌 옥상도, whole이면 빌라의 밑동까지."""
    (x, y, z), r = SKY if how == "big" else ((ROOF[0], TOP + SEAT * .93, ROOF[1] - 2.2), SEAT)
    ring = [(x + r * math.cos(a), y + r * math.sin(a), z) for a in np.arange(0, 2 * math.pi, math.pi / 6)]
    if how == "roof":
        ring += [(x + side * 2.4, h, ROOF[1]) for side in (-1, 1) for h in (TOP, .2 if whole else TOP - 2.2)]
    return np.array(ring)


def moon(kit, wall, floor):
    """달 위: 잿빛 땅, 구덩이, 둥글게 굽은 지평선, 검은 하늘의 별과 작은 지구."""
    ground = tint(floor, STONE)
    kit.rod(move(0, -.25, 0), 5.2, 5.2, .25, ground, r=.001, mat=ROAD)
    for low, high, y, half, k in ((6.6, 5.2, -.045, .045, 1.0), (8.6, 6.6, -.19, .1, .97), (11.5, 8.6, -.54, .25, .93), (15.5, 11.5, -1.24, .45, .88), (21, 15.5, -2.6, .92, .82)):
        kit.rod(move(0, y, 0), low, high, half, shade(ground, k), r=.001, mat=ROAD)
    # 구덩이: 가장자리가 솟은 얕은 고리와 어두운 바닥
    for x, z, r in ((-2.6, .9, .5), (2.75, 1.75, .42), (1.5, 3.1, .5), (-1.75, 3.0, .3), (3.3, -.9, .55), (-3.5, -1.6, .6), (.2, -3.9, .8), (-5.2, -4.4, 1.2), (4.9, -4.2, 1.0), (-1.05, 1.75, .17), (.95, 1.5, .13), (2.1, .55, .15)):
        drop = max(math.hypot(x, z) - 5.2, 0) * .05
        rim = min(.075 * r, .04)
        kit.tub(move(x, -.03 - drop, z), r * 1.35, r * 1.02, .03 + rim, shade(ground, 1.04), wall=.24 * r, r=rim, mat=ROAD)
        kit.rod(move(x, -.004 - drop, z), r * .98, r * .98, .01, shade(ground, .74), r=.002, mat=ROAD)
    for x, z, s in ((-3.0, -.3, .13), (3.05, .5, .1), (-2.2, 2.2, .08), (2.3, 2.6, .12), (-4.3, .4, .2), (4.2, 1.2, .17)):
        kit.ball(chain(move(x, s * .45, z), turn("y", x * 3)), (s * 1.2, s * .8, s), shade(ground, .92), ROAD)
    stars(kit, 70, low=-2.0)
    # 작은 지구
    x, y, z, r = 5.4, 13.2, -34, 1.7
    kit.ball(move(x, y, z), r, rgb("#4f9be6") * 1.0, GLOW, GHOST)
    for a, b, s, color in ((-.35, .35, .42, "#6fbf6a"), (.35, -.1, .34, "#6fbf6a"), (-.15, -.55, .3, "#6fbf6a"), (.45, .5, .24, "#f4fbff"), (-.62, -.12, .2, "#f4fbff"), (.05, .8, .26, "#f4fbff")):
        way = np.array([a, b, math.sqrt(max(1 - a * a - b * b, 0))])
        kit.ball(chain(move(*(np.array([x, y, z]) + way * r * .97)), turn("y", math.atan2(a, way[2])), turn("x", -math.asin(b))), (s * r, s * r * .6, .06 * r), rgb(color), GLOW, GHOST)
    return (-3.6, -1.5, 3.6, 2.9), -1.95, (-7, 7, 11, 7.0), []


def hut(kit, kind, x, back):
    """문이 달리는 작은 집: 달 위에서는 둥근 지붕의 집, 옥상에서는 계단참. 앞벽의 겉이 back에 온다(문은 deeds._doorway가 뚫는다)."""
    half, tall, deep = HUT[kind]
    x += .16 if kind == "moon" else 0.0  # 초인종 쪽을 조금 넓게
    wall = rgb("#efe6d6") if kind == "moon" else rgb("#cfc8bb")
    kit.box(move(x, tall / 2, back - .05), (half, tall / 2, .05), wall, .004)
    for side in (-1, 1):
        kit.box(move(x + side * (half - .05), tall / 2, back - deep / 2 - .05), (.05, tall / 2, deep / 2 - .05), shade(wall, .95), .004)
    kit.box(move(x, tall / 2, back - deep), (half, tall / 2, .05), shade(wall, .9), .004)
    if kind == "moon":
        roof = rgb("#5a76c4")
        kit.box(move(x, tall + .04, back - deep / 2), (half + .16, .055, deep / 2 + .18), shade(roof, .82), .05)
        kit.box(move(x, tall + .36, back - deep / 2), (half + .04, .32, deep / 2 + .06), roof, .3, GLAZE)
        kit.rod(move(x - .62, tall + .62, back - deep / 2), .11, .11, .22, rgb("#d98262"), r=.02, mat=BRICK)
        kit.rod(move(x - .62, tall + .85, back - deep / 2), .14, .14, .03, shade(rgb("#d98262"), .8), r=.012)
    else:
        kit.box(move(x, tall + .05, back - deep / 2), (half + .1, .06, deep / 2 + .14), shade(wall, .78), .015)
        kit.box(move(x, tall - .14, back + .1), (.62, .025, .16), rgb("dark gray"), .012)
        kit.ball(move(x + .66, tall - .28, back + .03), (.06, .045, .05), rgb("#ffd98a") * 1.5, GLOW)
    return x, back - deep / 2, 0.0, half + .12, deep / 2 + .08  # 막는 네모(가운데 x·z, 각도, 반 길이)


def village(kit, wall, floor):
    """밤 골목 끝의 다섯 층 빌라와 그 옥상에 여섯째 층처럼 얹힌 달. 옥상에서 달의 집까지 사다리가 이어져 있다."""
    kit.box(move(0, -.5, 0), (160, .5, 160), tint(floor, "#8d8a8c"), .001, ROAD)
    for side in (-1, 1):  # 빌라로 이어지는 길 가장자리
        kit.box(move(side * 2.9, .05, -8.9), (.09, .05, 11.9), rgb("#c9c4ba"), .02)
    from .places import _villa  # places가 이 파일보다 뒤에 만들어진다
    (x, z), brick = ROOF, tint(wall, "#b5583c")
    _villa(kit, x, 2.75, TOP, z, brick, True, 1)
    # 현관
    kit.box(move(x - .02, .95, z + .02), (.55, .95, .06), rgb("#3f6a63"), .012, GLAZE)
    kit.box(move(x - .02, 2.0, z + .3), (.8, .05, .36), rgb("#d8d0c2"), .015)
    kit.ball(move(x - .02, 1.88, z + .32), (.1, .04, .1), rgb("#ffe0a0") * 1.6, GLOW)
    for i, (dx, wide, tall, tone, is_brick) in enumerate(((-6.4, 2.6, 5.2, "#d5c7b0", False), (6.9, 2.5, 3.6, "#cdb79a", False), (-12.2, 2.6, 3.6, "#a9553f", True), (12.8, 2.7, 5.3, "#a8bcc0", False))):
        _villa(kit, x + dx, wide, tall, z - .3 - .5 * (i % 2), rgb(tone), is_brick, i + 2)
    # 옥상 난간
    edge = shade(brick, 1.25)
    for a, half in (((x, TOP + .28, z - .02), (2.8, .16, .06)), ((x - 2.76, TOP + .28, z - 1.4), (.06, .16, 1.4)), ((x + 2.76, TOP + .28, z - 1.4), (.06, .16, 1.4))):
        kit.box(move(*a), half, edge, .012)
    # 얹힌 달: 밑이 옥상에 조금 눌려 앉는다
    c = np.array([x, TOP + SEAT * .93, z - 2.2])
    disc(kit, c, SEAT, ghost=0)
    kit.rod(move(x, TOP + .17, z - 2.2), 1.25, 1.05, .05, FACE * .8, r=.03, mat=GLOW)
    # 달 꼭대기의 작은 집
    home = chain(move(*c), turn("z", -.42), move(0, SEAT - .06, .35))
    kit.box(home @ move(0, .34, 0), (.42, .36, .36), rgb("#efe6d6"), .03)
    kit.box(home @ move(0, .82, 0), (.48, .17, .42), rgb("#5a76c4"), .16, GLAZE)
    kit.box(home @ move(-.1, .28, .36), (.13, .26, .02), rgb("brown"), .012, GRAIN)
    kit.box(home @ move(.2, .4, .36), (.09, .09, .02), rgb("#ffd287") * 1.5, .01, GLOW)
    # 옥상에서 곧게 올라 달의 배에 닿고, 달을 타고 넘어 꼭대기의 집까지 이어지는 사다리
    out, far = SEAT + .07, math.asin(1.62 / (SEAT + .07))
    way = np.array([math.sin(far), 0, math.cos(far)])
    path = [c + (way[0] * out, TOP + .05 - c[1], way[2] * out)] + [c + out * (way * math.cos(w) + np.array([0, math.sin(w), 0])) for w in np.linspace(0, 1.12, 9)]
    side, wood, along = np.array([math.cos(far), 0, -math.sin(far)]) * .24, rgb("#6b3f22"), 0.0
    for a, b in zip(path, path[1:]):
        for k in (-1, 1):
            kit.limb(a + side * k, b + side * k, .05, wood, GRAIN)
        long_ = float(np.linalg.norm(b - a))
        while along < long_:
            at = a + (b - a) * along / long_
            kit.limb(at - side, at + side, .034, wood, GRAIN)
            along += .3
        along -= long_
    stars(kit, 44, low=9.0)
    return (-2.6, -2.5, 2.6, 3.0), -2.92, (-6, 6, 14, 6.0), [_decor("street_lamp", [(-2.55, -2.2), (2.6, -2.2)], FRONT), _decor("bag", [(2.45, -1.2)], FRONT, color="white", accent="light gray"), _decor("plant", [(-2.5, -.6)], 0, size=.9, color="#b8542f"), _decor("bin", [(2.5, -.2)], 0, color="green")]
