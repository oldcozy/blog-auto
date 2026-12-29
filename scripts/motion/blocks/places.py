"""평범한 한국 동네의 곳: 옥상, 아파트 복도, 욕실, 부엌, 사무실, 회의실, 엘리베이터 안, 골목.

방·마당 같은 처음 세트(sets.py)와 같은 약속으로 짓는다: (다닐 수 있는 네모, 뒤 벽, 카메라의 네모, 장식). 바닥이 비지 않게 앞쪽에도 물건을 두고,
모두 decor=false로 끌 수 있다. 장식은 이야기의 물건·인물과 겹치면 저마다 빠진다.
"""

import math

from .bases import FRONT, _box_room, _decor, kit_time, outside, tint
from .solid import BOX, BRICK, CITY, GHOST, GLAZE, GLOW, GRAIN, MATTE, METAL, ROAD, TILE, WALLTILE, WOOD, chain, move, rgb, shade, turn

LEFT, RIGHT = math.pi, 0.0


def _sky_panel(kit, x, y, z, w, h):
    """창밖: 하늘과 먼 건물이 보이는 네모(벽에 붙는다)."""
    time = kit_time(kit)
    kit.box(move(x, y, z), (w, h, .01), {"day": rgb("#a8dcf5") * 1.45, "evening": rgb("#ff9a68") * 1.6, "night": rgb("#26355f") * .8}[time], .004, GLOW)
    far = {"day": rgb("#9db9c9") * 1.1, "evening": rgb("#a8688a"), "night": rgb("#141c38")}[time]
    for i in range(5):
        tall, u = h * (.35 + .3 * ((i * 7 + 2) % 5) / 4), -w + (i + .5) * w * .4
        kit.box(move(x + u, y - h + tall, z + .008), (w * .17, tall, .004), far, .002, GLOW)
        if time != "day":
            for j in range(3):
                kit.box(move(x + u + w * .07 * (-1) ** (i + j), y - h + tall * (.6 + .5 * j), z + .014), (.02, .025, .002), rgb("#ffd98a") * 1.5, .001, GLOW)


def _city(kit, far, low, rows):
    """뒤로 겹겹이 선 건물. 창문의 불은 셰이더가 켠다(건물마다 조각 하나). low: 바닥보다 얼마나 아래에서 솟는가."""
    for i in range(4):  # 옆으로도 이어지는 건물
        for side in (-1, 1):
            h = 2.5 + 1.3 * ((i * 3 + side) % 4)
            kit.add(BOX, move(side * (13 + 2.2 * (i % 2)), (h - low) / 2, -8.5 + 3.4 * i), (1.2, (h + low) / 2, 1.3), rgb(("#d9cbb8", "#b9c4cc", "#cfb7a6", "#c4cdb9")[(i + side) % 4]), CITY, (.02, 0 if kit_time(kit) == "day" else .5, 0, 0), GHOST)
    lit = {"day": 0.0, "evening": .35, "night": .55}[kit_time(kit)]
    tones = ("#d9cbb8", "#b9c4cc", "#cfb7a6", "#c4cdb9", "#d6d3cb", "#b8a99f", "#a9b6c6")
    for n, (z, step, tall) in enumerate(rows):
        for i in range(-5, 6):
            w, h = step * (.34 + .1 * ((i * 3 + n) % 3)), tall * (.55 + .16 * ((i * 5 + n * 3) % 5))
            x = i * step + .3 * step * math.sin(i * 2.3 + n)
            kit.add(BOX, move(far + x, (h - low) / 2, z - .4 * ((i + n) % 3)), (w, (h + low) / 2, .9), rgb(tones[(i * 3 + n) % 7]), CITY, (.02, lit, 0, 0), GHOST)
            if (i + n) % 3 == 0:
                kit.rod(move(far + x + w * .3, h + .3, z), .35, .35, .3, rgb("#4a7fd0" if i % 2 else "#d9b23c"), flags=GHOST)


def rooftop(kit, wall, floor):
    """옥상: 초록 방수 바닥, 난간, 뒤로 도시와 하늘."""
    ground, wall = tint(floor, "#5d9c7c"), tint(wall, "#d8d2c6")
    kit.box(move(0, -.1, 3.4), (5.2, .1, 6.6), ground, .001, ROAD)
    for i in range(-3, 4):  # 방수 칠의 이음새
        kit.box(move(i * 1.45, -.0985, 3.4), (.012, .1, 6.6), shade(ground, .82), .001)
    for z in (-1.7, .4, 2.5, 4.6):
        kit.box(move(0, -.0985, z), (5.2, .1, .012), shade(ground, .82), .001)
    line = shade(rgb("#e9ecdf"), .92)  # 바닥에 칠한 공놀이 줄
    for x, z, w, d in ((0, -.75, 2.1, .022), (0, 1.35, 2.1, .022), (0, 3.45, 2.1, .022), (-2.1, 1.35, .022, 2.1), (2.1, 1.35, .022, 2.1), (0, 2.4, .022, 1.05)):
        kit.box(move(x, -.0975, z), (w, .1, d), line, .001)
    kit.box(move(0, .34, -3.0), (5.2, .44, .11), wall, .02)
    kit.box(move(0, .8, -3.0), (5.25, .04, .16), shade(wall, 1.1), .02)
    for side in (-1, 1):
        kit.box(move(side * 4.6, .34, 2.4), (.11, .44, 5.4), wall, .02, flags=GHOST)
        kit.box(move(side * 4.6, .8, 2.4), (.16, .04, 5.4), shade(wall, 1.1), .02, flags=GHOST)
    steel = rgb("silver")
    for y in (1.02, 1.22):
        kit.limb((-4.6, y, -3.0), (4.6, y, -3.0), .022, steel, METAL)
    for i in range(-3, 4):
        kit.limb((i * 1.5, .8, -3.0), (i * 1.5, 1.22, -3.0), .02, steel, METAL)
    _city(kit, 0, 12, ((-11, 2.7, 2.6), (-17, 3.3, 6.0), (-26, 4.4, 11.0)))
    return (-3.5, -2.55, 3.5, 2.8), -2.85, (-4.3, 4.3, 9.5, 5.5), [
        _decor("water_tank", [(-2.35, -2.05), (2.3, -2.05)], FRONT + .25, color="yellow", size=1.05), _decor("outdoor_unit", [(1.05, -2.5), (-.6, -2.5)], FRONT), _decor("clothesline", [(2.35, -1.55), (-2.3, -1.2)], FRONT - .35),
        _decor("outdoor_unit", [(-.15, -2.5)], FRONT, size=.9), _decor("plant", [(-2.5, .5), (2.7, .3)], 0, size=.9, color="#b8542f"), _decor("plant", [(-2.75, .95)], 1, size=.7, color="light gray"),
        _decor("box", [(2.45, .75)], FRONT + .3, color="#7fb7e0", accent="white"), _decor("bush", [(-1.95, 1.9)], 0, size=.7), _decor("cushion", [(1.25, 1.95), (-1.2, 2.1)], .3), _decor("bucket", [(-1.15, 2.3)], .4, color="coral"), _decor("ball", [(.35, 2.75)], 0, color="yellow")]


def hallway(kit, wall, floor):
    """아파트 복도: 문이 줄지어 있고 벽 아래쪽은 짙게 칠했다. 가운데 창으로 밖이 보인다."""
    wall, ground = tint(wall, "#efe9dc"), tint(floor, "#cfcac0")
    out = _box_room(kit, wall, ground, TILE, rgb("dark gray"), tall=3.3)
    band = shade(rgb("#7fa79a") if kit.wall is None else wall, .92)
    kit.box(move(0, .55, -2.49), (3.4, .55, .012), band, .004)
    kit.box(move(0, 1.11, -2.485), (3.4, .018, .018), rgb("white"), .006)
    for side in (-1, 1):
        begin = len(kit.rows)
        kit.box(move(side * 3.39, .55, 2.3), (.012, .55, 4.8), band, .004, flags=GHOST)
        outside(kit, begin, 0, side, 3.4)
    for z in (-1.55, 1.75):  # 바닥의 띠
        kit.box(move(0, -.0985, z), (3.4, .1, .05), shade(ground, .68), .002)
    begin = len(kit.rows)
    for z in (-.6, 2.0, 4.6):  # 천장 등
        kit.box(move(0, 3.28, z), (.55, .02, .12), rgb("#fff6df") * 1.5, .01, GLOW, GHOST)
    outside(kit, begin, 1, 1, 3.3)
    return *out, [
        _decor("door", [(-2.35, None)], FRONT, color="#5f8f86", accent="silver"), _decor("door", [(1.0, None)], FRONT, color="#5f8f86", accent="silver"), _decor("door", [(2.75, None)], FRONT, color="#5f8f86", accent="silver"),
        _decor("window", [(-.75, None)], FRONT), _decor("meter", [(-1.62, None)], FRONT), _decor("meter", [(1.76, None)], FRONT),
        _decor("mat", [(-2.35, -1.95)], FRONT, color="brown", accent="sand", size=.75), _decor("mat", [(1.0, -1.95)], FRONT, color="dark gray", accent="gray", size=.75),
        _decor("umbrella", [(-1.75, -2.28)], FRONT, color="red"), _decor("umbrella", [(.35, -2.28)], FRONT), _decor("box", [(2.0, -2.0)], FRONT + .2, group="boxes"), _decor("box", [(2.05, -1.98)], FRONT - .1, size=.7, up=.35, group="boxes"),
        _decor("plant", [(-.3, -2.1)], 0, size=.8), _decor("plant", [(-2.75, .35)], 1, size=1.15, color="white"), _decor("umbrella", [(2.95, .5)], LEFT, color="yellow"), _decor("box", [(2.6, 1.0)], FRONT + .5, size=1.1),
        _decor("box", [(1.3, 2.1), (-1.3, 2.3)], FRONT - .35, size=.95), _decor("bag", [(1.75, 2.0)], FRONT - .2, color="mint"), _decor("ball", [(-1.0, 2.25), (.2, 2.6)], 0, color="red"), _decor("letter", [(.15, 1.75)], .5, accent="white"), _decor("umbrella", [(-1.75, 2.1)], RIGHT, color="sky")]


def bathroom(kit, wall, floor):
    """욕실: 벽과 바닥이 타일. 세면대·욕조·샤워기."""
    wall, ground = tint(wall, "#cfe6e6"), tint(floor, "#e9eef0")
    out = _box_room(kit, wall, ground, TILE, shade(wall, .8), half=2.9, tall=3.6, wall_mat=WALLTILE)
    kit.box(move(0, 1.12, -2.488), (2.9, .05, .014), rgb("teal"), .004, GLAZE)
    kit.rod(move(-.55, -.0935, .9), .11, .11, .1, rgb("silver"), r=.004, mat=METAL)  # 배수구
    for i in range(3):
        kit.box(move(-.55, .0068, .86 + .04 * i), (.07, .001, .008), rgb("dark gray"), .0005)
    return *out, [
        _decor("bathtub", [(-1.55, -1.95), (1.5, -1.95)], FRONT, fill="water"), _decor("shower", [(-2.35, -2.42), (.72, -2.42)], FRONT), _decor("washbasin", [(1.0, -2.2), (-.9, -2.2), (2.1, -2.2)], FRONT),
        _decor("towel", [(.05, None)], FRONT), _decor("mat", [(0, .5), (0, 1.3)], FRONT, color="sky", accent="white"), _decor("basket", [(2.15, -1.9)], FRONT, color="white", accent="sky", size=1.3), _decor("plant", [(2.25, .1), (-2.3, .4)], 1, size=.8, color="white"),
        _decor("bucket", [(-1.95, .75), (1.9, .9)], 0), _decor("bottle", [(1.95, 1.15)], 0, color="coral"),
        _decor("mat", [(.75, 2.45)], FRONT + .25, color="mint", accent="white", size=.8), _decor("basket", [(-1.15, 2.2)], FRONT, color="white", accent="coral", size=1.35), _decor("ball", [(1.35, 1.8)], 0, color="yellow"), _decor("bucket", [(-1.6, 1.85)], 0, color="mint", size=.8)]


def kitchen(kit, wall, floor):
    """부엌: 싱크대·가스레인지·찬장·냉장고가 뒤 벽을 따라 늘어선다."""
    wall, ground = tint(wall, "#f4e6c8"), tint(floor, "#d8a877")
    out = _box_room(kit, wall, ground, WOOD, rgb("white"))
    kit.box(move(0, 1.12, -2.488), (3.4, .3, .014), rgb("white"), .003, WALLTILE)
    return *out, [
        _decor("sink", [(-1.5, -2.15)], FRONT, color="#8fbfae"), _decor("stove", [(-.12, -2.15)], FRONT, color="#8fbfae", group="stove"), _decor("counter", [(1.2, -2.15)], FRONT, size=.96, color="#8fbfae", accent="light gray", group="counter"), _decor("fridge", [(2.6, -2.1)], FRONT, color="cream"),
        _decor("cupboard", [(-1.5, None)], FRONT, color="#8fbfae"), _decor("cupboard", [(1.2, None)], FRONT, color="#8fbfae"), _decor("pot", [(-.12, -2.15)], FRONT, group="stove", up=.83, color="red"), _decor("bottle", [(.75, -2.2)], 0, group="counter", up=.77, size=.85), _decor("cup", [(1.05, -2.1)], 0, group="counter", up=.77, color="white"),
        _decor("basket", [(1.6, -2.15)], FRONT, group="counter", up=.77, size=.9), _decor("mat", [(-1.0, -1.35), (.3, .55)], FRONT, color="coral", accent="cream", size=1.1), _decor("rug", [(.2, .75)], 0, size=1.0, color="#f0dcb0", accent="#a9cbb4"),
        _decor("plant", [(-2.8, -.7), (2.8, -.2)], 1, size=1.1), _decor("basket", [(2.45, .75), (-2.4, .9)], FRONT, size=1.5, color="sand"),
        _decor("box", [(-1.35, 2.2)], FRONT + .3, color="sand", accent="green"), _decor("apple", [(-.8, 2.45)], 0), _decor("apple", [(-.62, 2.3)], 1, color="green"), _decor("bag", [(1.35, 2.15)], FRONT - .3, color="cream", accent="green"), _decor("mat", [(.5, 2.7)], FRONT + .15, color="teal", accent="cream", size=.8)]


def office(kit, wall, floor):
    """사무실: 줄지은 책상과 모니터, 창에는 블라인드."""
    wall, ground = tint(wall, "#e4e8ea"), tint(floor, "#8d9dab")
    out = _box_room(kit, wall, ground, TILE, rgb("dark gray"), tall=3.4)
    for x in (-1.7, 1.7):
        _sky_panel(kit, x, 1.85, -2.48, 1.2, .62)
        for i in range(5):
            kit.box(move(x, 2.44 - .075 * i, -2.44), (1.22, .012, .03), rgb("white"), .008)
        for side in (-1, 0, 1):
            kit.box(move(x + side * 1.2, 1.85, -2.46), (.035, .66, .025), rgb("white"), .01)
        for y in (1.21, 2.49):
            kit.box(move(x, y, -2.46), (1.24, .035, .035), rgb("white"), .01)
    begin = len(kit.rows)
    for x in (-1.6, 1.6):
        for z in (-.5, 2.2, 4.9):
            kit.box(move(x, 3.38, z), (.6, .02, .3), rgb("#f4faff") * 1.4, .01, GLOW, GHOST)
    outside(kit, begin, 1, 1, 3.4)
    more = []
    for i, x in enumerate((-2.25, -.62, 1.0)):
        more += [_decor("office_desk", [(x, -2.08)], FRONT), _decor("office_chair", [(x + .1, -1.48)], -FRONT + (.35, -.5, .2)[i], color=("navy", "teal", "coral")[i])]
    return *out, more + [
        _decor("copier", [(2.65, -2.0)], FRONT, color="white", accent="dark gray"), _decor("plant", [(2.85, -1.1)], 0, size=1.2, color="white"), _decor("office_chair", [(-2.35, .35)], .6, color="teal"),
        _decor("bin", [(2.55, .2)], 0), _decor("box", [(-2.55, 1.2)], FRONT + .3), _decor("box", [(2.6, 1.0)], FRONT - .3, color="light gray", accent="white"), _decor("mat", [(0, .6)], FRONT, color="#73859a", accent="#8398ae", size=1.9),
        _decor("office_chair", [(1.4, 2.2)], 2.5, color="coral"), _decor("box", [(-1.3, 2.35)], FRONT + .35, color="light gray", accent="white"), _decor("letter", [(-.55, 2.1)], .4, accent="white"), _decor("letter", [(-.3, 2.4)], 1.1, accent="white"), _decor("bin", [(-1.85, 2.0)], 0)]


def meeting(kit, wall, floor):
    """회의실: 긴 탁자와 의자 줄, 흰 칠판."""
    wall, ground = tint(wall, "#e8e2d6"), tint(floor, "#7f8a9e")
    out = _box_room(kit, wall, ground, TILE, rgb("dark gray"), tall=3.4)
    for i in range(-3, 4):  # 나무 살을 댄 벽
        if abs(i) > 1:
            kit.box(move(i * 1.0, 1.7, -2.48), (.42, 1.62, .02), rgb("#b98a5b"), .008, GRAIN)
    begin = len(kit.rows)
    for z in (-.4, 2.4, 5.0):
        kit.box(move(0, 3.38, z), (1.5, .02, .14), rgb("#fff4dc") * 1.5, .01, GLOW, GHOST)
    outside(kit, begin, 1, 1, 3.4)
    chairs = [_decor("office_chair", [(x, -2.08)], FRONT, group="table", color="navy") for x in (-1.0, -.33, .33, 1.0)]
    chairs += [_decor("office_chair", [(-1.72, -1.42)], RIGHT, group="table", color="navy"), _decor("office_chair", [(1.72, -1.42)], LEFT, group="table", color="navy")]
    return *out, [
        _decor("long_table", [(0, -1.42)], FRONT, group="table"), *chairs, _decor("cup", [(-.7, -1.4)], 0, group="table", up=.622, color="white"), _decor("cup", [(.45, -1.5)], 1, group="table", up=.622, color="sky"),
        _decor("letter", [(-.2, -1.35)], .3, group="table", up=.622, accent="white"), _decor("board", [(0, None)], FRONT), _decor("plant", [(-2.85, -2.0)], 0, size=1.3, color="white"), _decor("plant", [(2.85, -2.0)], 1, size=1.3, color="white"),
        _decor("office_chair", [(-2.45, .45)], .5, color="navy"), _decor("office_chair", [(2.45, .55)], LEFT - .5, color="navy"), _decor("mat", [(0, .7)], FRONT, color="#65718a", accent="#77839c", size=2.0),
        _decor("office_chair", [(-1.3, 2.2)], .9, color="navy"), _decor("office_chair", [(1.35, 2.3)], 2.2, color="navy"), _decor("letter", [(.1, 2.3)], .7, accent="white"), _decor("letter", [(.35, 2.65)], 1.6, accent="white")]


def elevator(kit, wall, floor):
    """엘리베이터 안: 쇠 벽·손잡이·거울·단추. 문이 열려 있어 복도 쪽에서 들여다본다(카메라가 옆벽·천장 밖에 있으면 그 벽은 그리지 않는다)."""
    wall, ground = tint(wall, "#b9b4ab"), tint(floor, "#8f7a68")
    half, back, front, tall = 1.75, -1.75, 1.5, 2.75
    middle, deep, steel = (back + front) / 2, (front - back) / 2, rgb("silver")
    kit.box(move(0, -.1, middle), (half + .1, .1, deep), ground, .001, TILE)
    kit.box(move(0, -.106, 2.4), (6, .1, 4.6), rgb("#cfcac0"), .001, TILE)  # 문 앞 복도
    kit.box(move(0, -.09, front + .1), (half + .1, .1, .1), steel, .004, METAL)
    for i in range(3):
        kit.box(move(0, -.0885, front + .05 + .05 * i), (half + .1, .1, .008), rgb("dark gray"), .002)

    def panels(place, wide, count):
        """벽널: 한 줄에 count장."""
        for i in range(count):
            u = -wide + (i + .5) * 2 * wide / count
            kit.box(place @ move(u, tall / 2, 0), (wide / count - .012, tall / 2, .04), wall, .012, GLAZE, GHOST if place is not flat else 0)
        kit.box(place @ move(0, tall / 2, -.03), (wide, tall / 2, .03), shade(wall, .6), .002, flags=GHOST if place is not flat else 0)
        kit.box(place @ move(0, .08, .045), (wide, .08, .01), rgb("dark gray"), .004, flags=GHOST if place is not flat else 0)
    flat = move(0, 0, back)
    panels(flat, half, 3)
    kit.box(move(0, 1.62, back + .046), (half / 3 - .06, .68, .008), rgb("#cfe0e6"), .004, METAL)  # 거울
    rails = [((-half + .15, .92, back + .13), (half - .15, .92, back + .13))]
    for a, b in rails:
        kit.limb(a, b, .025, steel, METAL)
    for x in (-half + .3, 0, half - .3):
        kit.limb((x, .92, back + .13), (x, .92, back + .03), .016, steel, METAL)
    for side in (-1, 1):
        begin = len(kit.rows)
        place = chain(move(side * half, 0, middle), turn("y", -side * math.pi / 2))
        panels(place, deep, 3)
        kit.limb((side * (half - .13), .92, back + .3), (side * (half - .13), .92, front - .75), .025, steel, METAL)
        if side > 0:  # 단추판
            kit.box(move(half - .05, 1.3, front - .38), (.012, .42, .15), steel, .01, METAL, GHOST)
            for i in range(10):
                kit.rod(chain(move(half - .068, 1.0 + .13 * (i // 2), front - .44 + .12 * (i % 2)), turn("z", math.pi / 2)), .035, .035, .008, rgb("#ffb347") * 1.5 if i == 7 else rgb("white"), r=.004, mat=GLOW if i == 7 else GLAZE, flags=GHOST)
            kit.box(move(half - .066, 1.62, front - .38), (.006, .05, .09), rgb("#ff7a45") * .9, .004, GLOW, GHOST)
        kit.box(move(side * (half + .02), tall / 2, front + .05), (.12, tall / 2, .1), steel, .012, METAL, GHOST)  # 문틀
        kit.cut.append((begin, len(kit.rows), 0, side, half))
    for side in (-1, 1):  # 문 밖 복도 벽
        begin = len(kit.rows)
        kit.box(move(side * (half + .14 + 2.2), 1.9, front + .02), (2.2, 1.9, .08), rgb("#efe9dc"), .004, flags=GHOST)
        kit.box(move(side * (half + .14 + 2.2), .08, front + .11), (2.2, .08, .012), rgb("dark gray"), .004, flags=GHOST)
        kit.cut.append((begin, len(kit.rows), 0, side, half - .7))
    begin = len(kit.rows)
    kit.box(move(0, tall + 2.2, front + .02), (half + .2, 2.02, .08), rgb("#efe9dc"), .004, flags=GHOST)
    kit.box(move(0, tall + .42, front + .11), (.26, .1, .02), rgb("#33363c"), .02, GLAZE, GHOST)  # 층 표시등(글자 없이 화살표 불빛)
    for i in range(3):
        kit.ball(move(-.1 + .1 * i, tall + .42, front + .135), .025, rgb("#ff8a4a") * 1.5 if i == 1 else rgb("gray"), GLOW if i == 1 else GLAZE, GHOST)
    kit.cut.append((begin, len(kit.rows), 1, 1, tall))  # 위에서 내려다보면 문 위의 벽도 뺀다
    begin = len(kit.rows)
    kit.box(move(0, tall + .05, middle), (half + .1, .05, deep), rgb("light gray"), .002, flags=GHOST)
    for x in (-.8, .8):
        kit.box(move(x, tall - .01, middle), (.5, .015, 1.0), rgb("#fff8e8") * 1.6, .01, GLOW, GHOST)
    kit.box(move(0, tall + .02, front + .05), (half + .1, .16, .1), steel, .012, METAL, GHOST)
    kit.cut.append((begin, len(kit.rows), 1, 1, tall))
    return (-half + .28, back + .3, half - .28, 2.4), back + .02, (-4.5, 4.5, 6.8, 5.0), [
        _decor("mat", [(0, -.1)], FRONT, color="#6d5a4c", accent="#7d6857", size=1.75), _decor("plant", [(-2.45, 1.75)], 1, size=1.1, color="white"), _decor("bin", [(2.4, 1.75)], 0), _decor("mat", [(0, 2.5)], FRONT, color="dark gray", accent="gray", size=1.3), _decor("box", [(1.35, 2.75)], FRONT - .3), _decor("umbrella", [(-1.5, 2.6)], RIGHT, color="red"), _decor("bag", [(-1.15, 3.0)], FRONT + .3, color="mint")]


def _villa(kit, x, wide, tall, z, color, brick, seed):
    """빌라 한 채: 층마다 창과 난간, 아래에 문과 필로티 그늘."""
    time = kit_time(kit)
    kit.box(move(x, tall / 2, z - 1.4), (wide, tall / 2, 1.4), color, .02, BRICK if brick else MATTE)
    kit.box(move(x, tall + .06, z - 1.4), (wide + .08, .07, 1.48), shade(color, .75), .02)
    for floor in range(int(tall / 1.75)):
        y = 1.55 + floor * 1.75
        kit.box(move(x, y + .92, z + .01), (wide, .05, .03), rgb("#d8d0c2"), .01)
        for i, u in enumerate((-.5, .5)):
            if floor == 0 and i == seed % 2:
                continue
            lit = time != "day" and (seed * 3 + floor * 5 + i * 2) % 3 != 1
            kit.box(move(x + u * wide, y, z + .01), (.42, .42, .035), rgb("white"), .012)
            for dx in (-.19, .19):
                kit.box(move(x + u * wide + dx, y, z + .03), (.175, .36, .02), rgb("#ffd287") * 1.35 if lit else rgb("#86a9b8") * (1 if time == "day" else .5), .006, GLOW if lit else GLAZE)
            for j in range(6):  # 방범창
                kit.box(move(x + u * wide - .36 + .144 * j, y, z + .07), (.008, .4, .008), rgb("light gray"), .004)


def alley(kit, wall, floor):
    """골목: 붉은 벽돌 빌라와 담 사이로 길이 이어지고, 전봇대와 늘어진 줄이 있다."""
    kit.box(move(0, -.5, 0), (160, .5, 160), tint(floor, "#8d8a8c"), .001, ROAD)
    for z in (-2.2, 3.4):
        kit.box(move(0, -.049, z), (30, .05, .05), rgb("#e9d36a" if z > 0 else "#c9c4ba"), .003)
    kit.rod(move(.95, -.093, 1.15), .33, .33, .1, rgb("dark gray"), r=.006, mat=METAL)  # 맨홀
    for r in (.24, .13):
        kit.rod(move(.95, -.0915 + (.24 - r) * .01, 1.15), r, r, .1, rgb("gray" if r > .2 else "dark gray"), r=.004, mat=METAL)
    chalk = rgb("#e6e2da")
    for i, (n, z) in enumerate(((1, 2.0), (2, 2.36), (1, 2.72), (2, 3.08))):  # 분필로 그린 사방치기
        for edge in (z - .18, z + .18):
            kit.box(move(-.15, -.0985, edge), (.18 * n, .1, .013), chalk, .001)
        for j in range(n + 1):
            kit.box(move(-.15 - .18 * n + .36 * j, -.0985, z), (.013, .1, .18), chalk, .001)
    brick = tint(wall, "#b5583c")
    _villa(kit, -2.35, 2.0, 5.6, -3.0, brick, True, 0)
    _villa(kit, 3.95, 1.9, 5.4, -3.0, shade(brick, .92) if wall is not None else rgb("#cdb79a"), wall is not None, 1)
    _villa(kit, -6.9, 2.3, 6.6, -3.2, rgb("#d5c7b0"), False, 3)
    _villa(kit, 8.4, 2.2, 7.0, -3.2, rgb("#a9553f"), True, 2)
    kit.box(move(-3.35, .93, -2.98), (.42, .93, .05), rgb("#3f6a63"), .012, GLAZE)  # 대문
    kit.box(move(-3.35, 1.95, -2.75), (.6, .04, .3), rgb("#d8d0c2"), .015)
    kit.box(move(3.0, .93, -2.98), (.42, .93, .05), rgb("#6b4a3a"), .012, GLAZE)
    kit.box(move(3.0, 1.95, -2.75), (.6, .04, .3), rgb("#d8d0c2"), .015)
    for x in (-1.05, 2.25):  # 가스관
        kit.limb((x, .05, -2.94), (x, 5.2, -2.94), .028, rgb("yellow"), GLAZE)
        kit.box(move(x + .16, .95, -2.93), (.1, .14, .07), rgb("light gray"), .02)
    # 두 빌라 사이로 멀어지는 길과 담, 그 끝의 집들
    for x, z, w, h, t in ((-.62, -6.5, .5, 1.5, "#d2c3a8"), (2.15, -7.5, .4, 1.3, "#b9a48c")):
        kit.box(move(x, h / 2, z), (w, h / 2, 2.0), rgb(t), .02)
    _villa(kit, .4, 1.6, 4.9, -11, rgb("#c08a6a"), True, 5)
    _villa(kit, 3.6, 1.5, 6.2, -14, rgb("#cfc6b4"), False, 4)
    _villa(kit, -2.4, 1.4, 6.8, -15, rgb("#a8bcc0"), False, 6)
    return (-3.5, -2.5, 3.5, 3.0), -2.92, (-6, 6, 10, 5.0), [
        _decor("utility_pole", [(1.72, -2.35), (-.2, -2.4)], FRONT), _decor("street_lamp", [(-4.3, -2.3)], FRONT), _decor("plant", [(-2.55, -2.55)], 0, size=.8, color="#b8542f"), _decor("plant", [(-2.1, -2.6)], 1, size=.65, color="light gray"),
        _decor("bag", [(1.1, -2.45), (-.6, -2.5)], FRONT, color="white", accent="light gray"), _decor("bag", [(.75, -2.55)], FRONT + .4, color="mint", accent="white", size=.85), _decor("box", [(2.45, -2.4)], FRONT + .3),
        _decor("outdoor_unit", [(-1.5, -2.72)], FRONT), _decor("bin", [(2.75, -.4)], 0, color="green"), _decor("plant", [(-2.85, .6), (2.8, .9)], 2, size=1.1, color="#b8542f"), _decor("box", [(-2.7, 1.45)], FRONT - .4, color="#d79a5a"),
        _decor("box", [(-1.35, 2.35)], FRONT + .25, color="#d79a5a"), _decor("ball", [(.15, 2.6)], 0, color="sky"), _decor("bag", [(1.75, 2.35)], FRONT - .3, color="white", accent="light gray"), _decor("bush", [(-2.4, 2.3)], 0, size=.6)]


MAKERS = {"rooftop": rooftop, "hallway": hallway, "bathroom": bathroom, "kitchen": kitchen, "office": office, "meeting": meeting, "elevator": elevator, "alley": alley}
INSIDE = {"hallway", "bathroom", "kitchen", "office", "meeting", "elevator"}
SUNNY = {"kitchen", "hallway", "office"}  # 창으로 햇빛이 드는 곳
OPEN = {"rooftop", "alley"}  # 하늘이 보이는 곳
