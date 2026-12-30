"""물건 만들기. 이름은 scene.THINGS와 같다. 제자리(바닥 가운데가 0, 앞이 +x, 너비는 z)에서 크기 1로 쌓는다.

SURFACE: 위에 놓거나 앉는 높이, 안에 담는 높이(그릇의 바닥에서 채운 것까지).
"""

import math

import numpy as np

from . import flow, foods, pools, wares
from .solid import CLOTH, CRUMB, FUR, GLAZE, GLOW, GRAIN, LEAF, MATTE, METAL, PILE, WATER, Kit, bounds, chain, move, rgb, shade, turn

SURFACE = {"sofa": .41, "chair": .41, "bench": .4, "bed": .4, "table": .62, "low_table": .34, "counter": .8, "shelf": 1.32, "rug": .022, "cushion": .1, "pet_bed": .1,
           "plate": .03, "box": .34, "rock": .3, "bowl": .085, "cup": .09, "pot": .13, "basket": .1, "boat": .24,
           "mat": .02, "bathtub": .1, "washbasin": .72, "sink": .8, "stove": .83, "office_desk": .62, "office_chair": .435, "long_table": .622, "water_tank": .3, "kimchi_box": .12, "mortar": wares.DOUGH - .01}
FILL = {"kibble": "#9a5a2c", "water": "#a9dcf2", "milk": "#fffaf0", "rice": "#fff9ea", "soup": "#e8843c", "coffee": "#6a4128", "broth": foods.BROTH, "ramen": foods.BROTH, "noodles": foods.WET, "kimchi": "#cf3413"}
LIQUID_TOP = {"bowl": .086, "cup": .103, "pot": .158, "basket": .138, "bucket": .205, "bathtub": .4, "water_tank": 1.02}  # 국물·물을 담았을 때 그 겉의 높이
SPOUT = {"shower": (.36, 1.82, 0), "sink": (-.04, 1.0, -.2), "washbasin": (-.04, .86, 0)}  # 물줄기(stream)를 여기에 놓으면 물이 나오는 자리
GRIP = {"chopsticks": foods.HANG, "pestle": .52}  # 가운데가 아닌 데를 쥐는 것: 면이 걸린 젓가락은 젓가락 높이, 절굿공이는 얼굴을 가리지 않게 위쪽
FINISH = {"matte": MATTE, "wood": GRAIN, "metal": METAL, "fur": FUR, "glow": GLOW}
SEATS = {"sofa": (.06, .95), "chair": (.03, 0), "bench": (.03, .9), "bed": (0, 1.0), "office_chair": (.02, 0)}  # 앉는 자리: 앞뒤 치우침, 여럿이 나눠 앉는 너비


def sofa(k, c, a, t):
    k.box(move(0, .2, 0), (.4, .13, .92), c, .07, mat=CLOTH)
    for z in (-.42, .42):
        k.box(move(.05, .34, z), (.35, .085, .415), shade(c, 1.12), .07, mat=CLOTH)
    k.box(chain(move(-.33, .55, 0), turn("z", .12)), (.13, .34, .92), c, .11, mat=CLOTH)
    for z in (-.95, .95):
        k.box(move(0, .32, z), (.4, .23, .115), shade(c, .9), .1, mat=CLOTH)
    k.box(chain(move(-.12, .56, -.62), turn("x", .15), turn("z", .3)), (.07, .16, .17), a, .065, mat=CLOTH)
    for x in (-.3, .3):
        for z in (-.85, .85):
            k.rod(move(x, .04, z), .03, .035, .04, rgb("brown"), mat=GRAIN)


def chair(k, c, a, t):
    k.box(move(0, .38, 0), (.23, .03, .23), c, .028, mat=GRAIN)
    k.box(move(.01, .415, 0), (.2, .025, .2), a, .024, mat=CLOTH)
    for x in (-.19, .19):
        for z in (-.19, .19):
            k.limb((x, .02, z), (x, .37, z), .024, c, mat=GRAIN)
    for z in (-.19, .19):
        k.limb((-.2, .4, z), (-.25, .86, z), .024, c, mat=GRAIN)
    k.box(chain(move(-.24, .74, 0), turn("z", .1)), (.022, .11, .2), c, .021, mat=GRAIN)


def bench(k, c, a, t):
    for x in (-.13, 0, .13):
        k.box(move(x, .38, 0), (.055, .024, .8), c, .02, mat=GRAIN)
    for y in (.56, .7):
        k.box(chain(move(-.23, y, 0), turn("z", .15)), (.02, .055, .8), c, .018, mat=GRAIN)
    for z in (-.6, .6):
        k.box(move(0, .18, z), (.2, .18, .03), a, .025, mat=GRAIN)
        k.box(chain(move(-.22, .54, z), turn("z", .15)), (.025, .22, .03), a, .022, mat=GRAIN)


def bed(k, c, a, t):
    k.box(move(0, .16, 0), (1.0, .12, .72), rgb("brown"), .05, mat=GRAIN)
    k.box(move(0, .32, 0), (.97, .1, .69), a, .09, mat=CLOTH)
    k.box(move(.24, .345, 0), (.76, .095, .73), c, .08, mat=CLOTH)
    k.box(move(-1.0, .42, 0), (.05, .4, .76), rgb("brown"), .048, mat=GRAIN)
    for z in (-.32, .32):
        k.box(chain(move(-.68, .46, z), turn("z", .15)), (.17, .07, .27), rgb("white"), .068, mat=CLOTH)


def _table(k, c, a, x, z, y):
    k.box(move(0, y - .03, 0), (x, .03, z), c, .028, mat=GRAIN)
    for i in (-1, 1):
        for j in (-1, 1):
            k.rod(move(i * (x - .08), (y - .05) / 2, j * (z - .08)), .024, .036, (y - .05) / 2, a, mat=GRAIN)


def table(k, c, a, t):
    _table(k, c, a, .36, .62, .62)


def low_table(k, c, a, t):
    _table(k, c, a, .3, .52, .34)


def counter(k, c, a, t):
    k.box(move(0, .37, 0), (.3, .37, .85), c, .04, mat=GRAIN)
    k.box(move(0, .765, 0), (.36, .035, .92), a, .03, mat=GRAIN)
    for z in (-.56, 0, .56):
        k.box(move(.3, .38, z), (.012, .27, .24), shade(c, .93), .01, mat=GRAIN)


def shelf(k, c, a, t):
    for z in (-.55, .55):
        k.box(move(0, .66, z), (.16, .66, .025), c, .02, mat=GRAIN)
    k.box(move(-.15, .66, 0), (.012, .65, .55), shade(c, .8), .01, mat=GRAIN)
    for y in (.04, .46, .88, 1.3):
        k.box(move(0, y, 0), (.16, .02, .55), c, .015, mat=GRAIN)
    tones = [a, rgb("coral"), rgb("teal"), rgb("yellow"), rgb("sky"), rgb("lavender")]
    for row, y in enumerate((.06, .48, .9)):
        z = -.47
        i = row
        while z < .42:
            w, h = (.035, .13) if (i * 7 + row) % 3 else (.06, .09)
            k.box(move(.02, y + h, z + w), (.09, h, w * .92), tones[i % 6], .014)
            z, i = z + w * 2 + (.1 if i % 4 == 3 else .004), i + 1


def fridge(k, c, a, t):
    k.box(move(0, .8, 0), (.33, .78, .36), c, .07, mat=GLAZE)
    k.box(move(.325, 1.2, 0), (.02, .35, .34), shade(c, 1.1), .018, mat=GLAZE)
    k.box(move(.325, .44, 0), (.02, .39, .34), shade(c, 1.1), .018, mat=GLAZE)
    for y, h in ((1.05, .13), (.66, .13)):
        k.limb((.37, y - h, -.25), (.37, y + h, -.25), .016, a, METAL)


def lamp(k, c, a, t):
    k.rod(move(0, .02, 0), .15, .13, .02, a, r=.012, mat=GRAIN)
    k.limb((0, .03, 0), (0, 1.2, 0), .015, a, mat=GRAIN)
    k.rod(move(0, 1.32, 0), .2, .13, .15, c if t["time"] == "day" else rgb("#ffe2a8") * 1.6, r=.01, mat=MATTE if t["time"] == "day" else GLOW)


def tv(k, c, a, t):
    k.box(move(0, .2, 0), (.2, .2, .7), a, .03, mat=GRAIN)
    k.box(move(0, .78, 0), (.035, .34, .58), c, .03)
    k.box(move(.034, .78, 0), (.006, .305, .545), rgb("#28323c"), .005, mat=GLAZE)
    k.box(move(0, .42, 0), (.1, .025, .2), c, .02)


def plant(k, c, a, t):
    k.rod(move(0, .13, 0), .11, .155, .13, c, r=.02, mat=GLAZE)
    k.rod(move(0, .255, 0), .165, .17, .025, shade(c, .9), r=.015, mat=GLAZE)
    k.rod(move(0, .27, 0), .14, .14, .015, rgb("dark brown"))
    for i in range(9):
        way, tilt, tall = i * 2.4, .28 + .5 * (i % 3) / 2, .5 - .07 * (i % 3)
        k.ball(chain(move(0, .27, 0), turn("y", way), turn("z", -tilt), move(0, tall * .62, 0)), (.028, tall * .62, .085), shade(a, .82 + .12 * (i % 3)), mat=LEAF)


def rug(k, c, a, t):
    k.rod(move(0, .008, 0), .95, .95, .008, c, r=.006, mat=PILE)
    k.rod(move(0, .0125, 0), .72, .72, .0085, a, r=.004, mat=PILE)
    k.rod(move(0, .0155, 0), .5, .5, .0085, c, r=.004, mat=PILE)


def cushion(k, c, a, t):
    k.box(move(0, .06, 0), (.27, .058, .27), c, .055, mat=CLOTH)
    k.ball(move(0, .115, 0), (.03, .012, .03), a, mat=CLOTH)


def pet_bed(k, c, a, t):
    k.rod(move(0, .045, 0), .44, .44, .045, shade(c, .9), r=.03, mat=CLOTH)
    for i in range(16):
        w = i * math.pi / 8
        if abs(math.sin(w / 2)) > .2:  # 앞은 낮게 비워 둔다
            k.ball(move(.42 * math.cos(w), .12, .42 * math.sin(w)), (.115, .105, .115), c, mat=CLOTH)
    k.ball(move(0, .075, 0), (.35, .045, .35), a, mat=CLOTH)


def door(k, c, a, t):
    for z in (-.46, .46):
        k.box(move(0, .92, z), (.05, .92, .045), rgb("white"), .02)
    k.box(move(0, 1.86, 0), (.05, .05, .505), rgb("white"), .02)
    dark, hollow = rgb("#4b3a34"), t.get("hollow")  # hollow: 사람이 나오는 문. "room"이면 뚫린 벽 뒤의 어두운 칸, "frame"이면 벽이 없어 문틀만
    if not hollow:
        k.box(move(-.025, .91, 0), (.012, .91, .42), dark, .005)
    elif hollow == "room":
        k.box(move(-1.3, .92, 0), (.02, .95, .47), dark, .004)
        for side in (-1, 1):
            k.box(move(-.68, .92, side * .45), (.62, .95, .02), dark, .004)
        k.box(move(-.68, 1.85, 0), (.62, .02, .47), dark, .004)
        k.box(move(-.68, -.016, 0), (.62, .02, .47), shade(dark, 1.1), .004)
    leaf = chain(move(.01, 0, -.41), turn("y", -1.35 * t.get("open", 0)), move(0, 0, .41))
    k.box(leaf @ move(0, .91, 0), (.025, .9, .41), c, .02)
    for y in (.5, 1.3):
        k.box(leaf @ move(.024, y, 0), (.01, .29, .27), shade(c, 1.15), .009)
    k.ball(leaf @ move(.06, .88, .31), .032, a, METAL)


def window(k, c, a, t):
    night = {"day": a, "evening": rgb("#ff8a5e") * 1.9, "night": rgb("#33477c") * .8}[t["time"]]
    k.box(move(-.03, 1.55, 0), (.01, .48, .58), night * (1.5 if t["time"] == "day" else 1), .005, GLOW)
    if t["time"] != "night":
        for z, y, w in ((-.22, 1.42, .16), (-.1, 1.47, .1), (.28, 1.72, .13)):
            k.ball(move(-.018, y, z), (.004, .05, w), rgb("white") * 1.4, GLOW)
    else:
        k.ball(move(-.018, 1.78, .3), (.004, .09, .09), rgb("#fff3c4") * 1.6, GLOW)
        for z, y in ((-.35, 1.8), (-.1, 1.65), (-.28, 1.35), (.12, 1.42)):
            k.ball(move(-.018, y, z), (.004, .012, .012), rgb("white") * 1.5, GLOW)
    for z in (-.61, 0, .61):
        k.box(move(0, 1.55, z), (.03, .52, .035 if z else .018), c, .012)
    for y in (1.05, 2.05):
        k.box(move(.01, y, 0), (.045, .035, .66), c, .012)
    k.box(move(.02, 1.55, 0), (.012, .015, .6), c, .008)


def picture(k, c, a, t):
    k.box(move(.02, 1.62, 0), (.02, .26, .34), c, .015, mat=GRAIN)
    k.box(move(.034, 1.62, 0), (.01, .21, .29), a, .004)
    k.ball(move(.042, 1.52, .08), (.006, .1, .16), rgb("green"))
    k.ball(move(.042, 1.5, -.12), (.007, .08, .15), rgb("dark green"))
    k.ball(move(.042, 1.74, .15), (.006, .04, .04), rgb("yellow"))


def _fill(k, fill, y, r, level=1.0, topping=None):
    """그릇 안을 채운다(1판 설명의 모양. 2판은 pools가 채운다). level이 줄면 내려간다. topping: 위에 얹는 건더기."""
    if level <= .02:
        return
    if fill in ("ramen", "broth", "noodles", "kimchi") or topping:
        foods.fill(k, fill, y, r, level, foods.PLAIN if topping is None and fill == "ramen" else topping or ())
    if fill in ("none", "ramen", "broth", "noodles", "kimchi"):
        return
    c = rgb(FILL[fill])
    if fill in ("kibble", "rice"):
        top, big = y - .03 * (1 - level), .03 if fill == "kibble" else .022
        k.ball(move(0, top - .035, 0), (r * .98, .05, r * .98), shade(c, .85))
        for i in range(26 if fill == "kibble" else 30):
            d, w = r * .9 * math.sqrt((i + .5) / 28), i * 2.4
            k.ball(chain(move(min(d, r * .9) * math.cos(w), top + .012 - .05 * (d / r) ** 2 + .006 * (i % 3), min(d, r * .9) * math.sin(w)), turn("y", w)), (big, big * .72, big), shade(c, .88 + .14 * (i % 3)), CRUMB)
    else:
        k.rod(move(0, y - .02 - .03 * (1 - level), 0), r, r, .008, c, r=.002)
        if fill == "soup":
            for i in range(6):
                k.ball(move(r * .6 * math.cos(i * 2.4), y - .012, r * .6 * math.sin(i * 2.4)), (.022, .01, .022), rgb(("green", "yellow", "white")[i % 3]))


def bowl(k, c, a, t):
    k.tub(move(0, .065, 0), .145, .2, .065, c, wall=.016, r=.012, mat=METAL if t["color"] in ("silver", "gold") else GLAZE)
    k.rod(move(0, .012, 0), .175, .15, .012, shade(c, .8), r=.008, mat=GLAZE)
    _fill(k, t["fill"], .098, .16, t.get("level", 1.0), t.get("topping"))


def plate(k, c, a, t):
    k.tub(move(0, .017, 0), .13, .2, .017, c, wall=.012, r=.006, mat=GLAZE)
    k.rod(move(0, .0075, 0), .135, .15, .0075, a, r=.004, mat=GLAZE)


def cup(k, c, a, t):
    k.tub(move(0, .065, 0), .047, .058, .065, c, wall=.009, r=.006, mat=GLAZE)
    for i in range(5):
        w0, w1 = (-1.3 + .52 * i for i in (i, i + 1))
        k.limb((.052 + .034 * math.cos(w0), .068 + .034 * math.sin(w0), 0), (.052 + .034 * math.cos(w1), .068 + .034 * math.sin(w1), 0), .009, c, mat=GLAZE)
    _fill(k, t["fill"], .115, .048, topping=t.get("topping"))


def pot(k, c, a, t):
    k.tub(move(0, .1, 0), .17, .18, .1, c, wall=.014, r=.01, mat=GLAZE)
    for z in (-.2, .2):
        k.box(move(0, .16, z), (.05, .014, .03), a, .013, mat=GLAZE)
    _fill(k, t["fill"], .17, .163, topping=t.get("topping"))


def bottle(k, c, a, t):
    k.rod(move(0, .11, 0), .05, .05, .11, c, r=.018, mat=GLAZE)
    k.rod(move(0, .24, 0), .048, .02, .026, c, r=.004, mat=GLAZE)
    k.rod(move(0, .285, 0), .019, .019, .03, c, r=.004, mat=GLAZE)
    k.rod(move(0, .318, 0), .024, .024, .014, rgb("white"), r=.006, mat=GLAZE)
    k.rod(move(0, .11, 0), .0515, .0515, .05, a, r=.002, mat=GLAZE)


def can(k, c, a, t):
    k.rod(move(0, .07, 0), .05, .05, .066, c, r=.006, mat=GLAZE)
    for y in (.005, .137):
        k.rod(move(0, y, 0), .047, .047, .006, a, r=.003, mat=METAL)


def box(k, c, a, t):
    k.box(move(0, .17, 0), (.21, .17, .25), c, .018)
    k.box(move(0, .342, 0), (.05, .004, .251), a, .002)
    k.box(move(.211, .3, 0), (.003, .045, .05), a, .002)


def bag(k, c, a, t):
    k.box(move(0, .2, 0), (.09, .2, .15), c, .06, mat=CLOTH)
    k.box(move(0, .4, 0), (.03, .035, .145), shade(c, .85), .025, mat=CLOTH)
    k.ball(move(.075, .2, 0), (.025, .08, .09), a, mat=CLOTH)


def basket(k, c, a, t):
    for i in range(4):
        r = .15 + .014 * i
        k.tub(move(0, .025 + .043 * i, 0), r, r + .012, .024, c if i % 2 else shade(c, .85), wall=.016, r=.008, mat=CLOTH)
    for i in range(8):
        w0, w1 = math.pi * i / 8, math.pi * (i + 1) / 8
        k.limb((0, .17 + .17 * math.sin(w0), .19 * math.cos(w0)), (0, .17 + .17 * math.sin(w1), .19 * math.cos(w1)), .012, a, mat=CLOTH)
    _fill(k, t["fill"], .15, .16, topping=t.get("topping"))


def bathtub(k, c, a, t):
    wares.bathtub(k, c, a, t)
    if t["fill"] in FILL:
        k.box(move(0, .37, 0), (.36, .03, .76), rgb(FILL[t["fill"]]), .01, mat=WATER)
        if t["fill"] == "ramen":
            _tub_noodles(k, .39, .3)
    if t.get("topping"):
        wet = t["fill"] == "ramen"  # 라면에는 달걀·파가 이미 얹혀 있다
        for i, name in enumerate(n for n in t["topping"] if not (wet and n in foods.PLAIN)):  # 긴 욕조를 따라 늘어놓는다
            one = Kit()
            foods.fill(one, "none", (.425 if wet else .41) if t["fill"] in FILL else .14, .3, 1.0, [name])
            k.join(one, move(0, 0, (0, .42, -.42, .2)[i]))


def bucket(k, c, a, t):
    wares.bucket(k, c, a, t)
    _fill(k, t["fill"], .215, .128, topping=t.get("topping"))


def water_tank(k, c, a, t):
    wares.water_tank(k, c, a, t)
    if t["fill"] in ("ramen", "noodles", "kimchi", "broth") or t.get("topping"):
        foods.fill(k, t["fill"], 1.032 if t["fill"] in FILL else .35, .55, t.get("level", 1.0), foods.PLAIN if t.get("topping") is None and t["fill"] == "ramen" else t.get("topping") or ())
    if t["fill"] in FILL and t["fill"] not in ("ramen", "noodles", "kimchi", "broth"):
        k.rod(move(0, 1.0, 0), .55, .55, .02, rgb(FILL[t["fill"]]), r=.004, mat=GLAZE)


def _tub_noodles(k, y, half):
    for z in (-.4, .05, .46):
        k.ball(move(.05 * math.sin(z * 9), y, z), (half * .8, .035, .24), rgb(foods.WET), foods.NOODLE)
    foods.egg(k, .12, y + .035, -.2, 1.6)
    foods.scallion(k, y + .02, half, 1.5)


def gift(k, c, a, t):
    k.box(move(0, .1, 0), (.12, .1, .12), c, .014)
    k.box(move(0, .1, 0), (.123, .102, .022), a, .004)
    k.box(move(0, .1, 0), (.022, .102, .123), a, .004)
    for side in (-1, 1):
        k.ball(chain(move(0, .225, side * .042), turn("x", side * .7)), (.02, .026, .05), a)


def kibble(k, c, a, t):
    for x, y, z in ((0, .026, 0), (.045, .024, .035), (-.03, .025, .045), (.02, .024, -.048), (-.045, .024, -.02), (.0, .062, .012)):
        k.ball(chain(move(x, y, z), turn("y", x * 40)), (.034, .024, .032), shade(c, .9 + 2.5 * abs(x)), CRUMB)


def bone(k, c, a, t):
    k.limb((0, .035, -.08), (0, .035, .08), .022, c)
    for x in (-.022, .022):
        for z in (-.09, .09):
            k.ball(move(x, .035, z), .03, c)


def bread(k, c, a, t):
    k.box(move(0, .06, 0), (.07, .06, .12), c, .055, CRUMB)
    for z in (-.06, 0, .06):
        k.box(chain(move(0, .113, z), turn("y", .5)), (.045, .01, .012), a, .009)


def apple(k, c, a, t):
    k.ball(move(0, .055, 0), (.06, .055, .06), c, mat=GLAZE)
    k.limb((0, .1, 0), (.008, .13, 0), .006, rgb("brown"))
    k.ball(chain(move(.03, .125, 0), turn("z", .4)), (.026, .006, .014), a, mat=LEAF)


def fish(k, c, a, t):
    k.ball(move(0, .045, .02), (.028, .045, .11), c, mat=GLAZE)
    k.box(chain(move(0, .045, -.105), turn("x", math.pi / 4)), (.012, .034, .034), a, .01)
    k.ball(move(.022, .058, .085), (.008, .01, .01), rgb("black"))


def cake(k, c, a, t):
    k.rod(move(0, .06, 0), .15, .15, .06, c, r=.02)
    k.rod(move(0, .125, 0), .155, .15, .018, a, r=.014)
    for i in range(6):
        k.ball(move(.11 * math.cos(i * math.pi / 3), .155, .11 * math.sin(i * math.pi / 3)), .022, rgb("red"))
    k.limb((0, .14, 0), (0, .21, 0), .01, rgb("sky"))
    k.ball(move(0, .235, 0), (.011, .02, .011), rgb("#ffd66b") * 2, GLOW)


def ball(k, c, a, t):
    k.ball(move(0, .09, 0), .09, c, mat=GLAZE)
    k.rod(chain(move(0, .09, 0), turn("x", .5)), .0905, .0905, .014, a, r=.002, mat=GLAZE)


def book(k, c, a, t):
    k.box(move(0, .02, 0), (.085, .02, .115), c, .008)
    k.box(move(.004, .02, 0), (.084, .014, .111), a, .003)


def phone(k, c, a, t):
    k.box(move(0, .008, 0), (.08, .008, .042), c, .007, mat=GLAZE)
    k.box(move(0, .0155, 0), (.072, .001, .036), a * 1.2, .0008, GLOW)


def letter(k, c, a, t):
    k.box(move(0, .006, 0), (.07, .005, .1), c, .003)
    k.ball(move(0, .012, 0), (.016, .004, .016), a)


def coin(k, c, a, t):
    k.rod(move(0, .008, 0), .05, .05, .008, c, r=.004, mat=METAL)
    k.rod(move(0, .0095, 0), .034, .034, .0085, shade(c, .85), r=.003, mat=METAL)


def clock(k, c, a, t):
    m = chain(move(0, .12, 0), turn("z", -math.pi / 2))
    k.rod(m, .11, .11, .03, a, r=.015)
    k.rod(m @ move(0, .003, 0), .092, .092, .03, c, r=.004, mat=GLAZE)
    k.limb((.036, .12, 0), (.036, .18, 0), .006, rgb("black"))
    k.limb((.036, .12, 0), (.036, .135, .042), .007, rgb("black"))
    for z in (-.055, .055):
        k.ball(move(0, .015, z), .018, a)


def tree(k, c, a, t):
    k.rod(move(0, .5, 0), .11, .075, .5, a, r=.02, mat=GRAIN)
    for x, y, z, r in ((0, 1.45, 0, .52), (.32, 1.2, .2, .36), (-.3, 1.22, -.2, .38), (.05, 1.2, -.38, .34), (-.12, 1.25, .38, .35), (.1, 1.85, .05, .34)):
        k.ball(move(x, y, z), (r, r * .88, r), shade(c, .86 + .2 * ((x * 7 + z * 5) % 1)), mat=LEAF)


def pine(k, c, a, t):
    k.rod(move(0, .16, 0), .08, .07, .16, a, r=.01, mat=GRAIN)
    for i in range(4):
        k.rod(move(0, .52 + .36 * i, 0), .52 - .1 * i, .12 - .035 * i, .24, shade(c, .85 + .08 * i), r=.03, mat=LEAF)


def bush(k, c, a, t):
    for x, y, z, r in ((0, .22, 0, .28), (.1, .18, .27, .21), (-.05, .17, -.28, .2), (.17, .14, -.05, .17)):
        k.ball(move(x, y, z), (r, r * .88, r), shade(c, .88 + .25 * (z % .5)), mat=LEAF)


def flower(k, c, a, t):
    for x, z, h in ((0, 0, .3), (.09, .12, .22), (-.08, .1, .25), (.05, -.13, .24)):
        k.limb((x, 0, z), (x, h, z), .009, rgb("green"), mat=LEAF)
        for i in range(5):
            w = i * math.tau / 5
            k.ball(move(x + .036 * math.cos(w), h + .01, z + .036 * math.sin(w)), (.027, .013, .027), c, mat=LEAF)
        k.ball(move(x, h + .017, z), (.021, .017, .021), a, mat=LEAF)
        k.ball(chain(move(x + .03, h * .4, z), turn("z", .6)), (.04, .008, .015), rgb("green"), mat=LEAF)


def rock(k, c, a, t):
    k.box(chain(move(0, .13, 0), turn("y", .4)), (.24, .17, .2), c, .15)
    k.box(chain(move(.16, .07, .16), turn("y", 1.1)), (.13, .1, .12), shade(c, .88), .09)


def fence(k, c, a, t):
    for y in (.24, .5):
        k.box(move(-.02, y, 0), (.014, .035, .75), c, .01, mat=GRAIN)
    for i in range(6):
        z = -.625 + .25 * i
        k.box(move(.01, .32, z), (.018, .32, .075), c, .016, mat=GRAIN)
        k.ball(move(.01, .64, z), (.018, .06, .073), c, mat=GRAIN)


def _roof(k, y, x, z, tall, c):
    slope = math.hypot(x, tall)
    for side in (-1, 1):
        k.box(chain(move(side * x / 2, y + tall / 2, 0), turn("z", -side * math.atan2(tall, x))), (slope / 2 + .06, .045, z), c, .035)


def house(k, c, a, t):
    k.box(move(0, .8, 0), (.9, .8, 1.1), c, .04)
    k.box(chain(move(0, 1.55, 0), turn("z", math.pi / 4)), (.62, .62, 1.06), c, .02)
    _roof(k, 1.55, 1.05, 1.25, .95, a)
    k.box(move(.9, .5, .45), (.03, .48, .26), rgb("brown"), .02)
    k.ball(move(.94, .5, .27), .03, rgb("gold"), METAL)
    glow = t["time"] != "day"
    k.box(move(.9, .95, -.45), (.03, .26, .3), rgb("white"), .02)
    k.box(move(.925, .95, -.45), (.012, .21, .25), rgb("#ffd98a") * 1.4 if glow else rgb("sky"), .005, GLOW if glow else MATTE)
    k.box(move(.935, .95, -.45), (.008, .21, .012), rgb("white"), .004)


def dog_house(k, c, a, t):
    k.box(move(0, .27, 0), (.36, .27, .33), a, .03, mat=GRAIN)
    k.box(chain(move(0, .52, 0), turn("x", math.pi / 4)), (.355, .23, .23), a, .015, mat=GRAIN)
    for side in (-1, 1):
        k.box(chain(move(0, .68, side * .2), turn("x", side * .78)), (.42, .03, .33), c, .025, mat=GRAIN)
    k.box(move(.352, .2, 0), (.012, .2, .16), rgb("#4b3a34"), .01, mat=GRAIN)
    k.rod(chain(move(.352, .4, 0), turn("z", math.pi / 2)), .16, .16, .012, rgb("#4b3a34"), mat=GRAIN)


def car(k, c, a, t):
    k.box(move(0, .36, 0), (.95, .2, .44), c, .15, mat=GLAZE)
    k.box(move(-.08, .62, 0), (.52, .19, .38), c, .15, mat=GLAZE)
    k.box(move(-.08, .635, 0), (.485, .12, .388), a, .07, mat=GLAZE)
    k.box(move(-.08, .635, 0), (.528, .12, .31), a, .07, mat=GLAZE)
    for x in (-.56, .56):
        for z in (-.41, .41):
            m = chain(move(x, .19, z), turn("x", math.pi / 2))
            k.rod(m, .19, .19, .07, rgb("#38343a"), r=.04)
            k.rod(m, .09, .09, .078, rgb("light gray"), r=.02)
    for z in (-.28, .28):
        k.ball(move(.92, .4, z), (.045, .06, .075), rgb("#fff4cf") * (1 if t["time"] == "day" else 1.8), MATTE if t["time"] == "day" else GLOW)
        k.box(move(-.935, .4, z), (.02, .045, .08), rgb("red"), .018)
    k.box(move(.93, .25, 0), (.045, .05, .36), rgb("light gray"), .035)


def street_lamp(k, c, a, t):
    k.rod(move(0, .06, 0), .1, .07, .06, c, r=.02, mat=GLAZE)
    k.limb((0, .08, 0), (0, 2.3, 0), .032, c, mat=GLAZE)
    k.limb((0, 2.3, 0), (.32, 2.42, 0), .026, c, mat=GLAZE)
    k.box(move(.42, 2.4, 0), (.16, .045, .075), c, .04, mat=GLAZE)
    k.box(move(.42, 2.35, 0), (.12, .02, .055), a * (1 if t["time"] == "day" else 2), .015, MATTE if t["time"] == "day" else GLOW)


def sign(k, c, a, t):
    k.limb((0, 0, 0), (0, .75, 0), .028, a, mat=GRAIN)
    k.box(move(.02, .85, 0), (.025, .2, .32), a, .03, mat=GRAIN)
    k.box(move(.036, .85, 0), (.016, .165, .285), c, .014, mat=GRAIN)


def mailbox(k, c, a, t):
    k.limb((0, 0, 0), (0, .55, 0), .035, a, mat=GRAIN)
    k.box(move(0, .68, 0), (.2, .13, .13), c, .1, mat=GLAZE)
    k.box(move(.198, .7, 0), (.008, .012, .075), a, .004)


def boat(k, c, a, t):
    """옆에서 본 나무배. 앞(+x)이 배의 옆면이고 너비(z)가 길이다."""
    k.box(move(0, .1, 0), (.34, .1, .74), c, .09, mat=GRAIN)
    k.box(move(0, .19, 0), (.325, .05, .78), shade(a, .9), .02, mat=GRAIN)
    for side in (-1, 1):
        k.box(chain(move(side * .36, .2, 0), turn("z", -.16 * side)), (.035, .12, .8), c, .03, mat=GRAIN)
        k.box(move(side * .385, .325, 0), (.04, .025, .84), a, .02, mat=GRAIN)
        k.box(chain(move(0, .25, side * .87), turn("x", .5 * side)), (.33, .17, .05), c, .04, mat=GRAIN)
        k.box(move(0, .39, side * .96), (.36, .03, .05), a, .025, mat=GRAIN)
    k.box(move(0, .275, .5), (.33, .02, .09), a, .015, mat=GRAIN)


def flowing(k, c, a, t):
    """흐르는 것은 시각마다 play가 flow.py로 만든다. 자리를 셈할 크기만 갖는다."""
    low, high = (np.array(v, float) for v in flow.BOX[t["kind"]])
    k.box(move(*((low + high) / 2)), (high - low) / 2, c, .01)


stream = smoke = fire = flowing


def build_parts(k, c, a, t):
    for part in t["parts"]:
        # 적는 사람은 화면에서 본 너비·높이·깊이로 적는다: 너비 → z, 깊이 → x(물건의 앞이 +x)
        w, h, d = (v / 2 for v in part["size"])
        x, y, z = part["at"]
        ax, ay, az = (math.radians(v) for v in part["turn"])
        m = chain(move(z, y, -x), turn("y", ay), turn("z", -ax), turn("x", az))
        color, mat, top = rgb(part["color"]), FINISH[part["finish"]], part["top"]
        if part["shape"] == "box":
            k.box(m, (d, h, w), color, max(part["round"], .04) * min(w, h, d), mat)
        elif part["shape"] == "ball":
            k.ball(m, (d, h, w), color, mat)
        else:
            r = (w + d) / 2
            low, high = r / max(top, 1), r * top / max(top, 1)
            if part["shape"] == "rod":
                k.rod(m, low, max(high, .002), h, color, r=part["round"] * min(r, h) * .5, mat=mat)
            else:
                k.tub(m, low, max(high, .02), h, color, wall=max(.12 * min(low, max(high, .02)), .004), mat=mat)


MAKERS = {name: value for name, value in list(globals().items()) if callable(value) and name in SURFACE or name in (
    "fridge", "lamp", "tv", "plant", "door", "window", "picture", "bottle", "can", "bag", "gift", "kibble", "bone", "bread", "apple", "fish", "cake", "ball", "book", "phone", "letter",
    "coin", "clock", "tree", "pine", "bush", "flower", "fence", "house", "dog_house", "car", "street_lamp", "sign", "mailbox", "boat", "stream", "smoke", "fire")}
MAKERS["build"] = build_parts
MAKERS.update({made.__name__: made for made in (*wares.THINGS, *foods.THINGS) if made.__name__ not in ("bathtub", "water_tank", "bucket")}, bathtub=bathtub, water_tank=water_tank, bucket=bucket)


def make(thing, time="day", level=1.0, open_=None, pool=None, lid=True, hollow=None, press=None):
    """물건 하나를 제자리에서 만든 Kit(크기까지 곱함). pool: 담긴 모습(pools.Pool). lid=False면 비어 있어도 뚜껑을 연다.
    hollow: 사람이 나오는 문의 뒤(door). press: 눌린 정도(mortar의 반죽, doorbell의 단추)."""
    own, out = Kit(), Kit()
    more = {"time": time, "level": level, **({} if open_ is None else {"open": open_}), **({"hollow": hollow} if hollow else {}), **({"press": press} if press else {})}
    if pool is not None and thing["kind"] in (*pools.INSIDE, "bathtub"):  # 담긴 것은 따로 그린다(물탱크는 뚜껑을 연다)
        MAKERS[thing["kind"]](own, rgb(thing["color"]), rgb(thing["accent"]), {**thing, **more, "fill": "open" if thing["kind"] == "water_tank" and (pool != pools.Pool() or not lid) else "none", "topping": None})
        pools.draw(own, thing["kind"], pool)
    else:
        MAKERS[thing["kind"]](own, rgb(thing["color"]), rgb(thing["accent"]), {**thing, **more})
    out.owner = thing["id"]
    out.join(own, np.eye(4), thing["size"])
    return out


def extent(kit):
    low, high = bounds(kit.array())
    return low.min(0), high.max(0)


def surface(thing, high):
    """위에 놓는 높이(안에 담는 것은 그 안의 높이). 모르는 것은 꼭대기."""
    if thing["kind"] == "bowl" and thing.get("fill", "none") == "none":
        return .02 * thing["size"]
    if thing["kind"] == "bucket":  # 손잡이 위가 아니라 안에
        return (.03 if thing.get("fill", "none") in ("none", *foods.LIQUID) else .18) * thing["size"]
    return SURFACE[thing["kind"]] * thing["size"] if thing["kind"] in SURFACE else float(high[1])
