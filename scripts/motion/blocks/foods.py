"""라면과 반찬: 그릇을 채우는 면·국물·건더기, 봉지, 김치통, 젓가락. 면은 겉감(NOODLE)이 가닥을 그리고 위에 진짜 가닥 몇 줄만 얹는다(조각을 아끼려고)."""

import math

from .solid import GLAZE, GRAIN, LEAF, METAL, NOODLE, chain, move, rgb, shade, turn

BROTH, WET, DRY = "#d9521c", "#f7d683", "#efc56c"  # 라면 국물, 익은 면, 마른 면
LIQUID = {"water", "milk", "soup", "coffee", "broth", "ramen"}  # 물건이 뜨는 것
PLAIN = ("egg", "scallion")  # 라면에 적지 않아도 얹는 건더기


def _strand(k, x, z, y, size, way, color, r=.0062):
    """국물 위로 솟았다 잠기는 구불구불한 한 가닥."""
    c, s, last = math.cos(way), math.sin(way), None
    for i in range(6):
        u = i / 5 - .5
        side = .016 * math.sin(i * 2.1 + way * 3)
        here = (x + (u * c - side * s / size * .5) * size, y + .02 * math.cos(u * math.pi) - .004, z + (u * s + side * c / size * .5) * size)
        if last:
            k.limb(last, here, r, color, GLAZE)
        last = here


def mound(k, y, r, color, tall=.03):
    """그릇에 담긴 면 더미. y: 더미의 밑, r: 반지름."""
    c = rgb(color)
    k.ball(move(0, y, 0), (r * .92, tall, r * .92), c, NOODLE)
    k.ball(chain(move(r * .2, y + tall * .35, -r * .18), turn("y", .8)), (r * .55, tall * .95, r * .5), c, NOODLE)
    for i in range(7):
        w, d = i * 2.4 + .5, r * .5 * math.sqrt((i + .4) / 7)
        _strand(k, d * math.cos(w), d * math.sin(w), y + tall * (1.02 - .45 * (d / r) ** 2), r * .85, w * 1.7, shade(c, .97 + .04 * (i % 3)), min(.0062, r * .05))


def egg(k, x, y, z, s):
    """반숙 달걀 반쪽."""
    m = chain(move(x, y, z), turn("y", .6), turn("z", .18))
    k.ball(m, (.052 * s, .022 * s, .04 * s), rgb("white"), GLAZE)
    k.ball(m @ move(.004 * s, .013 * s, 0), (.026 * s, .014 * s, .024 * s), rgb("#ffa51f"), GLAZE)


def scallion(k, y, r, s, count=9):
    for i in range(count):
        w, d = i * 2.4 + 1.1, r * .78 * math.sqrt((i + .6) / count)
        k.tub(chain(move(d * math.cos(w), y + .004 * (i % 3), d * math.sin(w)), turn("x", .35 * math.sin(i * 1.9)), turn("z", .35 * math.cos(i * 2.7))), .0125 * s, .0125 * s, .006 * s, rgb(("green", "#8fcf5a", "#b9e08a")[i % 3]), wall=.0045 * s, r=.002, mat=LEAF)


def kimchi(k, x, y, z, s, count=5):
    """배추김치 몇 조각: 붉은 잎과 흰 줄기."""
    for i in range(count):
        w, d = i * 2.4, .034 * s * math.sqrt(i)
        m = chain(move(x + d * math.cos(w), y + .007 * s * (i % 3), z + d * math.sin(w)), turn("y", w * 1.3), turn("z", .3 * math.sin(i * 2.2)), turn("x", .25 * math.cos(i * 1.7)))
        k.ball(m, (.04 * s, .0075 * s, .026 * s), rgb(("#c92f12", "#dc4418", "#b32409")[i % 3]), GLAZE)
        k.ball(m @ move(-.022 * s, .003 * s, .003 * s), (.024 * s, .0065 * s, .015 * s), rgb("#f3c48e" if i % 2 else "#ee9a66"), GLAZE)


def block(k, y, size=1.0):
    """마른 면 덩어리."""
    c = rgb(DRY)
    k.box(move(0, y + .027 * size, 0), (.094 * size, .027 * size, .094 * size), c, .02 * size, NOODLE)
    k.box(move(0, y + .05 * size, 0), (.078 * size, .01 * size, .078 * size), shade(c, 1.12), .009 * size, NOODLE)


def fill(k, what, y, r, level, topping):
    """국물·면·김치를 그릇에 담고 건더기를 얹는다. y: 채운 높이, r: 안쪽 반지름, level: 남은 몫(국물의 겉은 play가 물건을 띄울 때 쓰는 높이와 같다)."""
    s, top = min(r / .16, 1.6), y - .012 - .03 * (1 - level)
    wet = what in LIQUID
    if what in ("ramen", "broth"):
        k.rod(move(0, top - .008, 0), r, r, .008, rgb(BROTH), r=.002, mat=GLAZE)
        for i in range(8):  # 기름방울
            w, d = i * 2.4, r * .9 * math.sqrt((i + .5) / 8)
            k.ball(move(d * math.cos(w), top + .0005, d * math.sin(w)), (.013 * s, .0015, .013 * s), rgb("#f08a2c"), GLAZE)
    if what in ("ramen", "noodles"):
        mound(k, top - (.006 if wet else .02), r * (.84 if wet else .95) * (.7 + .3 * level), WET, (.026 if wet else .045) * min(s, 1.3) * (.4 + .6 * level))
    elif what == "kimchi":
        k.ball(move(0, y - .035, 0), (r * .96, .035, r * .96), rgb("#a92a10"), GLAZE)
        for i in range(4):
            kimchi(k, r * .45 * math.cos(i * 1.6), y - .01, r * .45 * math.sin(i * 1.6), s * 1.15, 4)
    high = top + (.026 * min(s, 1.3) * level if what == "ramen" else .04 if what == "noodles" else .002)
    for name in topping:
        if name == "egg":
            egg(k, r * .3, high + .006, r * .26, s)
        elif name == "scallion":
            scallion(k, high + .003, r, s)
        elif name == "kimchi":
            kimchi(k, -r * .3, high + .008, -r * .3, s * .9)
        elif name == "noodle_block":
            block(k, top - .02, min(r / .15, 1.7))


# ---------------------------------------------------------------- 물건
def noodle_block(k, c, a, t):
    block(k, 0, 1.15)


def ramen_bag(k, c, a, t):
    """세워 둔 라면 봉지. 무늬만 있고 글자·상표는 없다."""
    k.box(move(0, .15, 0), (.045, .125, .12), c, .04, GLAZE)
    for y in (.018, .282):
        k.box(move(0, y, 0), (.008, .018, .12), shade(c, .85), .006, GLAZE)
        for i in range(9):
            k.box(move(.009, y, -.106 + .0265 * i), (.002, .016, .004), shade(c, .7), .001)
    k.ball(move(.03, .165, 0), (.022, .066, .08), a, GLAZE)
    k.box(move(.047, .145, 0), (.006, .022, .052), rgb("white"), .005, GLAZE)  # 그릇 모양
    for i in range(3):
        k.limb((.052, .176, -.03 + .03 * i), (.052, .194, -.024 + .03 * i), .005, rgb("orange"))
    k.box(move(.036, .068, 0), (.012, .012, .095), rgb("white"), .008, GLAZE)


def soup_packet(k, c, a, t):
    """스프 봉지."""
    k.box(move(0, .012, 0), (.055, .011, .04), c, .009, METAL)
    for x in (-.056, .056):
        k.box(move(x, .01, 0), (.007, .003, .04), shade(c, .85), .002, METAL)
    k.box(move(0, .021, 0), (.03, .004, .034), a, .003, GLAZE)


def kimchi_box(k, c, a, t):
    """뚜껑을 비껴 연 김치통."""
    for x in (-.105, .105):
        k.box(move(x, .075, 0), (.01, .075, .16), c, .009, GLAZE)
    for z in (-.155, .155):
        k.box(move(0, .075, z), (.11, .075, .01), c, .009, GLAZE)
    k.box(move(0, .01, 0), (.105, .01, .155), c, .006, GLAZE)
    k.box(move(0, .07, 0), (.095, .04, .145), rgb("#b02d12"), .02, GLAZE)
    for i, (x, z) in enumerate(((-.028, -.08), (.03, -.05), (-.028, .0), (.03, .045), (-.02, .085))):
        kimchi(k, x, .118, z, 1.05, 5)
    k.box(chain(move(-.15, .1, .02), turn("z", .2)), (.012, .105, .165), a, .01, GLAZE)
    k.box(chain(move(-.136, .1, .02), turn("z", .2)), (.008, .08, .14), shade(a, 1.15), .006, GLAZE)


HANG = .27  # 젓가락에 걸린 면의 길이


def chopsticks(k, c, a, t):
    """젓가락 한 벌. fill이 noodles면 면이 걸려 늘어진다(드는 자리는 젓가락 높이: props.GRIP)."""
    if t.get("fill", "none") != "noodles":
        for x in (-.012, .012):
            k.rod(chain(move(x, .008, 0), turn("x", math.pi / 2)), .0045, .008, .13, c, r=.002, mat=GRAIN)
        return
    for z in (-.011, .011):
        k.limb((-.12, HANG + .02, z * 1.8), (.17, HANG, z), .0075, c, GRAIN)
    wet = rgb(WET)
    k.box(chain(move(.13, HANG * .56, 0), turn("z", math.pi / 2)), (HANG * .42, .016, .036), wet, .014, NOODLE)
    k.ball(move(.13, HANG + .004, 0), (.034, .017, .04), wet, NOODLE)
    for i in range(8):
        z, x, last = -.036 + .0103 * i, .13 + (.021 if i % 2 else -.021), None
        for j in range(6):
            here = (x + .006 * math.sin(j * 2.2 + i), HANG * (1 - j / 5 * (1 - .03 * (i % 4))) + .004, z + .007 * math.sin(j * 1.9 + i * 1.3))
            if last:
                k.limb(last, here, .0062, shade(wet, .96 + .03 * (i % 3)), GLAZE)
            last = here


def noodle_pile(k, c, a, t):
    """수북이 쌓인 익은 면 더미."""
    from . import pools  # pools가 이 파일의 건더기를 쓴다
    pools.pile(k, c)


THINGS = (noodle_block, ramen_bag, soup_packet, kimchi_box, chopsticks, noodle_pile)
