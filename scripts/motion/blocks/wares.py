"""옥상·복도·욕실·부엌·사무실·골목의 물건. 만드는 법은 props.py와 같다(바닥 가운데가 0, 앞이 +x, 너비는 z, 화면 오른쪽이 -z)."""

import math

from .solid import CLOTH, GLAZE, GLOW, GRAIN, METAL, PILE, chain, move, rgb, shade, turn

STEEL = rgb("silver")
DOUGH, SQUASH = .44, .055  # 절구에 담긴 떡 반죽의 꼭대기 높이와, 찧을 때 눌려 내려가는 깊이
LUMP = .33, .17  # 반죽 덩이의 가운데 높이와 반 너비
PESTLE = .7  # 절굿공이의 길이
RUNG, RAIL, LADDER = .18, .19, 11.0  # 사다리: 가로대 사이, 기둥까지의 반 너비, 길이. 가로대 n의 가운데는 (0, n*RUNG, 0)이고 오르는 사람은 +x 쪽에 있다
BUTTON = .052, 1.02  # 초인종 단추의 겉: 벽에서 나온 거리, 높이


def _tap(k, x, y, z, reach=.17, tall=.2):
    """수도꼭지: 솟았다가 앞으로 굽는다."""
    k.limb((x, y, z), (x, y + tall, z), .017, STEEL, METAL)
    k.limb((x, y + tall, z), (x + reach, y + tall, z), .015, STEEL, METAL)
    k.limb((x + reach, y + tall, z), (x + reach, y + tall - .05, z), .016, STEEL, METAL)
    k.limb((x, y + .05, z - .05), (x, y + .05, z + .05), .012, STEEL, METAL)


def mat(k, c, a, t):
    k.box(move(0, .008, 0), (.38, .008, .62), c, .006, PILE)
    k.box(move(0, .0105, 0), (.31, .0085, .55), a, .004, PILE)


def bathtub(k, c, a, t):
    """옆으로 긴 욕조. 채운 것(fill)은 props가 넣는다."""
    for x in (-.4, .4):
        k.box(move(x, .27, 0), (.055, .27, .85), c, .05, GLAZE)
    for z in (-.8, .8):
        k.box(move(0, .27, z), (.44, .27, .055), c, .05, GLAZE)
    k.box(move(0, .05, 0), (.4, .05, .8), shade(c, .93), .02, GLAZE)
    for x in (-.4, .4):
        k.limb((x, .53, -.8), (x, .53, .8), .045, c, GLAZE)
    k.limb((-.4, .55, .5), (-.4, .72, .5), .02, a, METAL)
    k.limb((-.4, .72, .5), (-.24, .72, .5), .018, a, METAL)


def washbasin(k, c, a, t):
    """세면대와 위에 걸린 거울."""
    k.box(move(-.1, .3, 0), (.09, .3, .11), shade(c, .95), .06, GLAZE)
    k.tub(move(0, .7, 0), .2, .27, .085, c, wall=.03, r=.02, mat=GLAZE)
    k.box(move(-.2, .76, 0), (.07, .03, .3), c, .025, GLAZE)
    _tap(k, -.19, .78, 0, .15, .13)
    k.box(move(-.27, 1.5, 0), (.012, .36, .3), a, .01, METAL)
    k.box(move(-.262, 1.5, 0), (.012, .325, .265), rgb("#cfe3ec"), .006, METAL)
    k.box(move(-.2, 1.08, 0), (.07, .012, .28), shade(c, .96), .01, GLAZE)
    k.rod(move(-.19, 1.14, -.15), .03, .035, .05, rgb("mint"), r=.008, mat=GLAZE)
    k.limb((-.19, 1.16, -.15), (-.175, 1.27, -.165), .008, rgb("coral"))


def shower(k, c, a, t):
    """벽에 붙은 샤워기: 물은 머리(props.SPOUT)에서 나온다."""
    k.limb((-.02, .8, 0), (-.02, 1.92, 0), .02, c, METAL)
    k.limb((-.02, 1.92, 0), (.34, 1.92, 0), .018, c, METAL)
    k.rod(move(.36, 1.87, 0), .13, .05, .03, c, r=.012, mat=METAL)
    k.rod(move(.36, 1.835, 0), .115, .115, .008, shade(a, .7), r=.004)
    k.box(move(0, .95, 0), (.035, .035, .14), a, .03, METAL)
    for z in (-.15, .15):
        k.ball(move(.02, .95, z), .035, rgb("red" if z > 0 else "blue"), GLAZE)


def sink(k, c, a, t):
    """싱크대: 아래 찬장, 물이 담기는 통, 수도꼭지."""
    k.box(move(0, .37, 0), (.3, .37, .8), c, .03, GRAIN)
    top = rgb("light gray")
    for x, z, w, d in ((-.26, 0, .08, .84), (.26, 0, .08, .84), (0, -.62, .34, .22), (0, .42, .34, .42)):
        k.box(move(x, .77, z), (w, .03, d), top, .012, METAL)
    k.box(move(0, .68, -.2), (.2, .012, .21), shade(a, .8), .006, METAL)
    _tap(k, -.24, .8, -.2, .2, .26)
    for z in (-.53, 0, .53):
        k.box(move(.3, .4, z), (.014, .28, .24), shade(c, 1.12), .012, GRAIN)
        k.limb((.325, .62, z - .07), (.325, .62, z + .07), .011, a, METAL)


def stove(k, c, a, t):
    """가스레인지: 화구 둘. 올려놓는 것은 가운데 화구 위에 선다."""
    k.box(move(0, .37, 0), (.3, .37, .5), c, .03, GRAIN)
    k.box(move(0, .77, 0), (.34, .03, .54), rgb("dark gray"), .02, GLAZE)
    k.box(move(.302, .36, 0), (.012, .2, .36), rgb("#2f3238"), .01, GLAZE)
    k.limb((.33, .6, -.3), (.33, .6, .3), .014, STEEL, METAL)
    k.rod(move(0, .803, 0), .1, .1, .008, STEEL, r=.004, mat=METAL)
    for i in range(4):
        w = math.pi / 4 + i * math.pi / 2
        k.limb((.07 * math.cos(w), .82, .07 * math.sin(w)), (.17 * math.cos(w), .82, .17 * math.sin(w)), .01, a, METAL)
    for z in (-.38, .38):
        k.rod(chain(move(.335, .69, z), turn("z", math.pi / 2)), .035, .035, .02, a, r=.008)


def cupboard(k, c, a, t):
    """벽에 걸린 찬장."""
    k.box(move(.13, 1.72, 0), (.16, .3, .8), c, .02, GRAIN)
    for z in (-.53, 0, .53):
        k.box(move(.295, 1.72, z), (.014, .265, .245), shade(c, 1.12), .012, GRAIN)
        k.limb((.32, 1.5, z - .05), (.32, 1.5, z + .05), .011, a, METAL)


def office_desk(k, c, a, t):
    """사무실 책상: 앞에서 보면 모니터의 뒤가 아니라 화면이 비스듬히 보인다."""
    k.box(move(0, .59, 0), (.36, .028, .7), c, .02, GRAIN)
    for z in (-.66, .66):
        k.box(move(0, .28, z), (.32, .28, .025), shade(c, .9), .02)
    k.box(move(-.3, .36, 0), (.015, .2, .64), shade(c, .85), .01)
    k.box(move(.02, .37, -.45), (.28, .19, .17), a, .02)
    for y in (.27, .4, .5):
        k.limb((.31, y, -.5), (.31, y, -.4), .01, STEEL, METAL)
    m = chain(move(-.14, .62, .16), turn("y", .25))
    k.rod(m @ move(0, .01, 0), .1, .09, .01, a, r=.006)
    k.limb((-.14, .63, .16), (-.14, .76, .16), .018, a)
    k.box(m @ move(0, .3, 0), (.02, .19, .31), rgb("#33363c"), .018)
    k.box(m @ move(.018, .3, 0), (.006, .165, .285), rgb("#a9d3ea") * .95, .004, GLOW)
    for i, (y, w) in enumerate(((.39, .2), (.34, .13), (.29, .17), (.24, .1))):  # 글자가 아닌 줄무늬
        k.box(m @ move(.025, y, .24 - w), (.003, .012, w), rgb(("white", "sky", "white", "coral")[i]) * .95, .002, GLOW)
    k.box(move(.14, .625, .14), (.065, .01, .2), rgb("white"), .009)
    k.box(move(.05, .64, -.45), (.12, .022, .09), rgb("white"), .004)
    k.box(move(.05, .67, -.45), (.12, .01, .09), rgb("yellow"), .004)


def office_chair(k, c, a, t):
    k.box(move(.01, .39, 0), (.22, .045, .22), c, .04, CLOTH)
    k.box(chain(move(-.23, .72, 0), turn("z", .1)), (.035, .24, .2), c, .034, CLOTH)
    k.limb((-.2, .42, 0), (-.25, .6, 0), .02, a)
    k.limb((0, .12, 0), (0, .36, 0), .028, a, METAL)
    for i in range(5):
        w = i * math.tau / 5
        k.limb((0, .1, 0), (.2 * math.cos(w), .06, .2 * math.sin(w)), .018, a)
        k.ball(move(.21 * math.cos(w), .03, .21 * math.sin(w)), .03, rgb("black"))


def long_table(k, c, a, t):
    """회의 탁자."""
    k.box(move(0, .59, 0), (.44, .032, 1.35), c, .03, GRAIN)
    for z in (-1.0, 1.0):
        k.box(move(0, .29, z), (.26, .28, .04), a, .03)
        k.box(move(0, .025, z), (.34, .025, .07), a, .02)
    k.box(move(0, .4, 0), (.02, .06, .98), a, .015)


def water_tank(k, c, a, t):
    """옥상 물탱크. fill이 있으면 뚜껑이 열려 안이 보인다."""
    for x in (-.36, .36):
        for z in (-.36, .36):
            k.box(move(x, .11, z), (.06, .11, .06), rgb("dark gray"), .02)
    k.box(move(0, .235, 0), (.5, .025, .5), rgb("gray"), .015)
    k.tub(move(0, .72, 0), .56, .6, .46, c, wall=.045, r=.03, mat=GLAZE)
    for y in (.42, .66, .9):
        k.rod(move(0, y, 0), .592 + .01 * (y - .7), .598 + .01 * (y - .7), .022, shade(c, .86), r=.014, mat=GLAZE)
    if t.get("fill", "none") == "none":
        k.rod(move(0, 1.2, 0), .62, .5, .04, shade(c, 1.1), r=.02, mat=GLAZE)
        k.rod(move(0, 1.27, 0), .2, .17, .04, shade(c, .9), r=.02, mat=GLAZE)
    k.limb((.58, .34, .22), (.72, .34, .22), .025, a, METAL)
    k.limb((.72, .34, .22), (.72, .02, .22), .025, a, METAL)


def outdoor_unit(k, c, a, t):
    """에어컨 실외기."""
    for z in (-.26, .26):
        k.box(move(0, .03, z), (.17, .03, .04), a, .01)
    k.box(move(0, .37, 0), (.17, .31, .42), c, .03, GLAZE)
    m = chain(move(.168, .38, .1), turn("z", math.pi / 2))
    k.rod(m, .245, .245, .012, a, r=.005)
    for i in range(3):
        k.box(chain(move(.182, .38, .1), turn("x", i * math.pi / 3)), (.006, .2, .035), shade(a, 1.25), .005)
    for i in range(5):  # 앞 살
        k.box(move(.19, .2 + .09 * i, .1), (.006, .006, .24), shade(c, .9), .004)
    for y in (.5, .42, .34):
        k.box(move(.172, y, -.3), (.006, .012, .07), a, .004)


def clothesline(k, c, a, t):
    """기둥 둘 사이의 줄에 빨래가 널려 있다."""
    for z in (-1.0, 1.0):
        k.rod(move(0, .04, z), .13, .1, .04, rgb("gray"), r=.02)
        k.limb((0, .05, z), (0, 1.45, z), .022, STEEL, METAL)
        k.limb((-.14, 1.43, z), (.14, 1.43, z), .016, STEEL, METAL)
    k.limb((.1, 1.41, -1.0), (.1, 1.41, 1.0), .006, rgb("dark gray"))
    k.box(move(.1, 1.13, -.62), (.012, .28, .24), c, .01, CLOTH)
    k.box(move(.1, 1.18, -.08), (.016, .2, .17), a, .015, CLOTH)
    for side in (-1, 1):
        k.box(chain(move(.1, 1.32, -.08 + side * .2), turn("x", side * .6)), (.016, .06, .09), a, .015, CLOTH)
    for z in (.36, .5):
        k.box(move(.1, 1.1, z), (.016, .29, .065), rgb("blue"), .015, CLOTH)
    k.box(move(.1, 1.36, .43), (.017, .05, .135), rgb("blue"), .015, CLOTH)
    for z in (-.82, -.42, -.2, .04, .33, .53):
        k.box(move(.1, 1.415, z), (.018, .028, .01), rgb("yellow"), .006)


def umbrella(k, c, a, t):
    """접어서 벽에 기대 세운 우산."""
    m = chain(move(-.05, 0, 0), turn("z", .14))
    k.limb((-.05, .02, 0), (-.165, .84, 0), .011, STEEL, METAL)
    k.rod(m @ move(0, .37, 0), .018, .062, .27, c, r=.01, mat=CLOTH)
    k.rod(m @ move(0, .655, 0), .062, .018, .02, shade(c, .8), r=.008, mat=CLOTH)
    top = m @ move(0, .86, 0)
    for i in range(5):
        w0, w1 = (math.pi * v / 5 for v in (i, i + 1))
        k.limb((top @ [.0, .035 * math.sin(w0) * 1.3, .04 - .04 * math.cos(w0), 1])[:3], (top @ [.0, .035 * math.sin(w1) * 1.3, .04 - .04 * math.cos(w1), 1])[:3], .014, a, GRAIN)


def meter(k, c, a, t):
    """벽의 계량기 상자."""
    k.box(move(.03, 1.25, 0), (.045, .21, .16), c, .02)
    k.box(move(.075, 1.31, 0), (.006, .07, .1), rgb("#dfeaf0"), .004, GLAZE)
    for i in range(4):
        k.box(move(.083, 1.31, -.06 + .04 * i), (.004, .026, .013), rgb("black" if i else "red"), .003)
    k.ball(move(.078, 1.16, .07), .016, rgb("red"), GLAZE)
    k.limb((.02, 1.04, -.08), (.02, .1, -.08), .018, a, METAL)


def utility_pole(k, c, a, t):
    """전봇대: 가로대·변압기·늘어진 줄."""
    k.rod(move(0, 2.2, 0), .11, .075, 2.2, c, r=.02)
    for i in range(4):  # 아래쪽의 노랑·검정 띠
        k.rod(move(0, .5 + .14 * i, 0), .113, .112, .07, rgb("yellow" if i % 2 else "black"), r=.004)
    for y in (3.7, 4.05):
        k.box(move(0, y, 0), (.05, .04, .62), a, .02)
        for z in (-.55, -.25, .25, .55):
            k.rod(move(0, y + .09, z), .03, .025, .05, rgb("white"), r=.012, mat=GLAZE)
    k.rod(move(.17, 3.25, .02), .15, .15, .22, shade(c, .9), r=.03)
    for y, z0 in ((3.84, -.55), (3.84, .55), (4.19, -.25), (4.19, .25)):
        for side in (-1, 1):  # 화면 옆으로 늘어진 줄
            way = [(.0, y - .5 * (1 - (1 - f) ** 2), z0 + side * 4.6 * f) for f in (0, .3, .65, 1)]
            for p, q in zip(way, way[1:]):
                k.limb(p, q, .012, rgb("#3a3a40"))


def copier(k, c, a, t):
    k.box(move(0, .38, 0), (.3, .38, .34), c, .03)
    k.box(move(0, .82, 0), (.3, .05, .35), a, .03)
    k.box(move(.303, .55, 0), (.008, .035, .26), a, .006)
    k.box(move(.36, .5, 0), (.09, .01, .2), rgb("white"), .006)
    k.box(move(.2, .885, -.2), (.07, .012, .09), rgb("sky"), .008, GLOW)


def board(k, c, a, t):
    """벽에 거는 흰 칠판(글자 대신 그래프 모양)."""
    k.box(move(.02, 1.5, 0), (.02, .42, .85), rgb("silver"), .015, METAL)
    k.box(move(.036, 1.5, 0), (.01, .385, .81), c, .006, GLAZE)
    for i, h in enumerate((.1, .16, .13, .24, .3)):
        k.box(move(.05, 1.22 + h, .6 - .17 * i), (.004, h, .05), rgb(("sky", "mint", "yellow", "coral", "red")[i]), .003)
    way = [(1.5, -.15), (1.42, -.3), (1.6, -.45), (1.72, -.6)]
    for (y0, z0), (y1, z1) in zip(way, way[1:]):
        k.limb((.05, y0, z0), (.05, y1, z1), .011, a)
    k.box(move(.06, 1.07, 0), (.04, .012, .4), rgb("silver"), .008, METAL)


def towel(k, c, a, t):
    """걸이에 걸린 수건."""
    k.limb((.06, 1.42, -.3), (.06, 1.42, .3), .014, STEEL, METAL)
    k.box(move(.07, 1.2, .02), (.022, .24, .19), c, .02, CLOTH)
    k.box(move(.09, 1.08, .02), (.006, .02, .19), a, .004, CLOTH)


def bucket(k, c, a, t):
    k.tub(move(0, .13, 0), .11, .15, .13, c, wall=.012, r=.008, mat=GLAZE)
    last = None
    for i in range(7):
        w = math.pi * i / 6
        here = (.05, .25 + .1 * math.sin(w), .15 * math.cos(w))
        if last:
            k.limb(last, here, .008, a, METAL)
        last = here


def bin(k, c, a, t):  # noqa: A001  물건 이름이 함수 이름이다
    k.tub(move(0, .22, 0), .15, .19, .22, c, wall=.014, r=.01)
    k.ball(move(.03, .4, .02), (.09, .07, .1), a)
    k.ball(move(-.06, .41, -.05), (.07, .06, .07), shade(a, .9))



def broom(k, c, a, t):
    """빗자루: 솔이 아래, 자루가 위."""
    k.limb((0, .2, 0), (0, 1.2, 0), .017, c, GRAIN)
    k.rod(move(0, .245, 0), .05, .022, .03, shade(c, .8), r=.008, mat=GRAIN)
    k.box(move(0, .12, 0), (.125, .115, .036), a, .022, CLOTH)
    for y in (.17, .2):
        k.box(move(0, y, 0), (.128, .006, .039), rgb("red"), .004, CLOTH)
    for i in range(6):  # 솔의 결
        k.box(move(-.1 + .04 * i, .085, 0), (.004, .075, .0385), shade(a, .72), .002, CLOTH)


def stick(k, c, a, t):
    """긴 막대."""
    k.limb((0, .02, 0), (0, 1.2, 0), .02, c, GRAIN)
    k.limb((0, .1, 0), (0, .16, 0), .022, shade(a, .7), GRAIN)


def back_scratcher(k, c, a, t):
    """효자손: 긴 자루 끝에 앞으로 굽은 손."""
    k.limb((0, .014, 0), (0, .5, 0), .014, c, GRAIN)
    k.limb((0, .05, 0), (0, .09, 0), .0165, a, GRAIN)
    k.box(move(.004, .525, 0), (.013, .035, .042), c, .012, GRAIN)
    for z in (-.032, -.011, .011, .032):
        k.limb((.006, .55, z), (.04, .578, z), .0095, c, GRAIN)


def ladle(k, c, a, t):
    """국자: 자루가 아래, 앞을 보는 국자가 위."""
    k.limb((0, .016, 0), (0, .15, 0), .016, a, GLAZE)
    k.limb((0, .15, 0), (0, .42, 0), .01, c, METAL)
    k.tub(chain(move(.012, .478, 0), turn("z", -math.pi / 2)), .045, .072, .034, c, wall=.008, r=.006, mat=METAL)


def spatula(k, c, a, t):
    """뒤집개: 자루가 아래, 넓적한 날이 위."""
    k.limb((0, .016, 0), (0, .15, 0), .016, a, GLAZE)
    k.limb((0, .15, 0), (0, .37, 0), .01, c, METAL)
    k.box(move(.004, .45, 0), (.007, .09, .06), c, .006, METAL)
    for z in (-.028, 0, .028):
        k.box(move(.004, .455, z), (.0085, .055, .006), rgb("dark gray"), .003)


def mortar(k, c, a, t):
    """절구: 허리가 잘록한 통에 하얀 반죽이 수북하다. press(0~1)만큼 반죽이 눌려 퍼진다."""
    k.rod(move(0, .045, 0), .195, .12, .045, shade(c, .82), r=.014, mat=GRAIN)
    k.tub(move(0, .245, 0), .125, .225, .165, c, wall=.045, r=.016, mat=GRAIN)
    k.rod(move(0, .32, 0), .211, .218, .012, shade(c, .7), r=.005, mat=GRAIN)
    press = t.get("press", 0.0)
    k.ball(move(0, LUMP[0], 0), (LUMP[1], DOUGH - SQUASH * press - LUMP[0], LUMP[1]), a)
    k.tub(move(0, .358 + .03 * press, 0), .168, .15, .035, a, wall=.075, r=.034)  # 눌리면 공이 둘레로 밀려 올라오는 반죽


def pestle(k, c, a, t):
    """절굿공이: 양 끝이 굵고 가운데가 가늘다."""
    for low, high, y, half in ((.05, .054, .06, .06), (.054, .025, .145, .03), (.025, .044, PESTLE - .16, .03), (.044, .04, PESTLE - .065, .065)):
        k.rod(move(0, y, 0), low, high, half, c, r=.016, mat=GRAIN)
    k.limb((0, .13, 0), (0, PESTLE - .15, 0), .026, shade(c, 1.05), GRAIN)
    k.rod(move(0, .1, 0), .057, .057, .011, a, r=.004, mat=GRAIN)


def rice_cake(k, c, a, t):
    """하얀 떡 세 덩이."""
    for x, y, z in ((0, .034, -.052), (0, .034, .052), (.004, .092, 0)):
        k.box(move(x, y, z), (.06, .034, .048), c, .032, GLAZE)


def ladder(k, c, a, t):
    """이어 붙인 긴 사다리. tall만큼 솟고, 마디마다 빛깔이 다르고 이은 데를 끈으로 묶었다."""
    tall, part = t.get("tall", LADDER), 2.0
    tones = (c, STEEL, shade(c, .72))
    for n in range(math.ceil(tall / part)):
        low, high = n * part, min((n + 1) * part, tall)
        color, mat = tones[n % 3], METAL if n % 3 == 1 else GRAIN
        for z in (-RAIL, RAIL):
            k.box(move(0, (low + high) / 2, z), (.026, (high - low) / 2 + .1 * (high < tall), .02), color, .012, mat)
            if n:
                k.box(move(0, low, z), (.034, .07, .028), a, .012, CLOTH)
    for n in range(1, int((tall - .04) / RUNG) + 1):
        at = min(int(n * RUNG / part), 2 ** 9)
        k.rod(chain(move(0, n * RUNG, 0), turn("x", math.pi / 2)), .0145, .0145, RAIL, tones[at % 3], r=.004, mat=METAL if at % 3 == 1 else GRAIN)


def doorbell(k, c, a, t):
    """벽의 초인종. 누르면(press 0~1) 단추가 들어가고 불이 켜진다."""
    out, y = BUTTON
    press = t.get("press", 0.0)
    k.box(move(.014, y + .012, 0), (.014, .088, .056), c, .013, GLAZE)
    k.box(move(.028, y + .066, 0), (.004, .009, .03), rgb("#ffcf6b") * 1.5 if press > .3 else rgb("dark gray"), .003, GLOW if press > .3 else GLAZE)
    k.rod(chain(move(.026, y, 0), turn("z", -math.pi / 2)), .036, .036, .006, rgb("dark gray"), r=.003, mat=GLAZE)
    half = (out - .02) / 2
    k.rod(chain(move(.02 + half - .011 * press, y, 0), turn("z", -math.pi / 2)), .027, .027, half, a if press < .3 else rgb("#ffb347") * 1.2, r=.006, mat=GLAZE)


THINGS = (mortar, pestle, rice_cake, ladder, doorbell, broom, stick, back_scratcher, ladle, spatula, towel, bucket, bin, mat, bathtub, washbasin, shower, sink, stove, cupboard, office_desk, office_chair, long_table, water_tank, outdoor_unit, clothesline, umbrella, meter, utility_pole, copier, board)
