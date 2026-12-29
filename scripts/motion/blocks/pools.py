"""담긴 것: 그릇·냄비·물탱크 안의 국물과 면이 얼마나 차 있고 무엇으로 바뀌는가(2판 장면 설명). 붓기(pour)·넣기(add)는 이 상태를 시간에 따라 바꾼다.

    Pool(liquid, level, solid, heap, topping)   # 한때의 모습
    first(now, brings) → 붓거나 넣기 바로 전의 모습 · after(now, brings, makes) → 그 뒤의 모습 · blend(a, b, u) → 그 사이
    draw(kit, thing, pool)                      # 그 안에 그린다
"""

from dataclasses import dataclass, replace
import math

import numpy as np

from . import foods
from .solid import CRUMB, GLAZE, NOODLE, WATER, Kit, chain, move, rgb, rise, shade, turn

# 안쪽: 바닥 높이, 가득 찬 겉의 높이, 그 두 곳의 반지름
INSIDE = {"bowl": (.024, .084, .135, .172), "cup": (.014, .108, .039, .047), "pot": (.018, .165, .158, .164), "basket": (.03, .142, .14, .165), "bucket": (.016, .21, .1, .127), "water_tank": (.29, 1.05, .52, .553)}
TUB = (.12, .41, .36, .76)  # 욕조: 바닥, 겉, 반 너비(x·z)
COLORS = {"water": "#a9dcf2", "milk": "#fffaf0", "coffee": "#6a4128", "soup": "#e8843c", "broth": foods.BROTH, "ramen": foods.BROTH, "noodles": foods.WET, "kimchi": "#cf3413", "kibble": "#9a5a2c", "rice": "#fff9ea"}
LIQUIDS = ("water", "milk", "coffee", "soup", "broth")
LEFT = .3  # 붓기 전부터 같은 것이 담겨 있다고 적었으면 이만큼에서 시작한다(차오르는 것이 보이게)


@dataclass(frozen=True)
class Pool:
    liquid: str = ""  # LIQUIDS 가운데 하나
    level: float = 0.0  # 국물의 높이 0~1
    solid: str = ""  # noodles·kibble·rice·kimchi
    heap: float = 0.0  # 그 양 0~1
    topping: tuple = ()
    top: float = 1.0  # 건더기가 나타난 정도
    tint: tuple = ()  # 섞이는 중의 국물 빛깔(비면 liquid의 것)


def of(fill, topping=None):
    """설명의 fill·topping → 처음 모습."""
    fill, extra = fill or "none", tuple(topping or ())
    if fill == "ramen":
        return Pool("broth", 1.0, "noodles", 1.0, foods.PLAIN if topping is None else extra)
    if fill in LIQUIDS:
        return Pool(fill, 1.0, topping=extra)
    return Pool(solid="" if fill == "none" else fill, heap=0.0 if fill == "none" else 1.0, topping=extra)


def first(now, brings, makes=None):
    """처음부터 넣을 것이 담겨 있다고 적은 설명: 넣기 전에는 그것이 없거나 적게 보인다."""
    new = of(brings)
    if makes and brings == "none":  # 무엇을 넣는지 모르면 다 된 모습과 견준다
        new = of(makes)
        new = replace(new, liquid="") if new.solid and now.solid == new.solid else new
    if new.solid and now.solid == new.solid:
        now = replace(now, solid="", heap=0.0, topping=tuple(t for t in now.topping if t not in foods.PLAIN))
    if new.liquid and now.liquid and (now.liquid == new.liquid or brings == "water"):
        now = replace(now, level=LEFT)
    return now


def after(now, brings, makes=None, share=1.0):
    """brings를 붓거나 넣은 뒤의 모습. makes를 적었으면 그것이 된다. share: 가득 찰 때까지 남은 몫 가운데 이번에 차는 만큼."""
    if makes:
        done = of(makes)
        return replace(done, topping=tuple(dict.fromkeys((*now.topping, *done.topping))), level=max(done.level * lerp(now.level, 1.0, share), 0.0))
    new = of(brings)
    if brings == "kimchi" and (now.liquid or now.solid):
        return replace(now, topping=tuple(dict.fromkeys((*now.topping, "kimchi"))))
    out = now
    if new.liquid:
        keep = now.liquid and brings == "water"  # 국물에 물을 더 부어도 국물이다
        out = replace(out, liquid=now.liquid if keep else new.liquid, level=lerp(now.level, 1.0, share))
    if new.solid:
        out = replace(out, solid=new.solid, heap=1.0)
    return replace(out, topping=tuple(dict.fromkeys((*out.topping, *new.topping))))


def lerp(a, b, k):
    return a + (b - a) * k


def blend(a, b, u):
    """a에서 b로 u(0~1)만큼 바뀐 모습."""
    if u <= 0:
        return a
    if u >= 1:
        return b
    ink = tuple(lerp(color(a if a.liquid else b), color(b if b.liquid else a), rise(0, .8, u)))
    solid = b.solid or a.solid
    return Pool(b.liquid or a.liquid, lerp(a.level, b.level, u), solid, lerp(a.heap if a.solid == solid else 0.0, b.heap if b.solid == solid else 0.0, u),
                b.topping if u > .5 or a.topping == b.topping else a.topping, 1.0 if a.topping == b.topping or u <= .5 else rise(.5, 1, u), ink)


def color(pool):
    return np.array(pool.tint) if pool.tint else rgb(COLORS[pool.liquid]) if pool.liquid else rgb(COLORS["water"])


def height(thing, pool):
    """겉의 높이(물건의 제자리에서, 크기를 곱한 것)."""
    kind = thing["kind"]
    low, high = TUB[:2] if kind == "bathtub" else INSIDE.get(kind, (0, 0))[:2]
    full = pool.level if pool.liquid else .55 * pool.heap
    return lerp(low, high, full) * thing["size"]


def draw(k, kind, pool, size=1.0):
    """제자리(크기 1)에 담긴 것을 그린다."""
    if kind == "bathtub":
        return _tub(k, pool)
    if kind not in INSIDE:
        return None
    low, high, r0, r1 = INSIDE[kind]
    y, r = lerp(low, high, pool.level), lerp(r0, r1, pool.level)
    s = min(r1 / .16, 1.6)
    if pool.liquid and pool.level > .02:
        ink, plain = color(pool), pool.liquid == "water" and not pool.tint
        k.rod(move(0, y - .006, 0), r, r, .006, ink, r=.002, mat=WATER if plain else GLAZE)
        if pool.liquid == "broth":
            for i in range(7):  # 기름방울
                w, d = i * 2.4, r * .92 * math.sqrt((i + .5) / 7)
                k.ball(move(d * math.cos(w), y + .0005, d * math.sin(w)), (.013 * s, .0015, .013 * s), shade(ink, 1.18), GLAZE)
        elif pool.liquid == "soup":
            for i in range(6):
                k.ball(move(r * .6 * math.cos(i * 2.4), y + .004, r * .6 * math.sin(i * 2.4)), (.022 * s, .01, .022 * s), rgb(("green", "yellow", "white")[i % 3]))
    else:
        y, r = lerp(low, high, .45), lerp(r0, r1, .45)  # 국물 없이 담긴 것은 바닥에서 쌓인다
    top = y
    if pool.solid and pool.heap > .03:
        top = _solid(k, pool, y, r, s)
    for name in pool.topping:
        grown = Kit()
        foods.fill(grown, "none", top + .012, r * .92, 1.0, [name])
        if pool.top > .03:
            k.join(grown, move(0, top * (1 - pool.top), 0), pool.top)
    return None


def _solid(k, pool, y, r, s):
    """면·먹이·밥·김치. 돌려주는 값은 그 꼭대기."""
    n = pool.heap
    if pool.solid == "noodles":
        tall = (.034 if pool.liquid else .06) * min(s, 1.5) * (.35 + .65 * n)
        nest(k, y - .008, r * .93 * (.55 + .45 * n), tall)
        return y + tall * .82
    if pool.solid == "kimchi":
        k.ball(move(0, y - .01, 0), (r * .96, .035 * n, r * .96), rgb("#a92a10"), GLAZE)
        for i in range(4):
            foods.kimchi(k, r * .45 * math.cos(i * 1.6), y + .02 * n, r * .45 * math.sin(i * 1.6), s * 1.15 * n, 4)
        return y + .03 * n
    c, big = rgb(COLORS[pool.solid]), (.03 if pool.solid == "kibble" else .022) * min(s, 1.3)
    k.ball(move(0, y - .03, 0), (r * .98, .055 * n, r * .98), shade(c, .85))
    for i in range(28):
        d, w = r * .9 * math.sqrt((i + .5) / 28), i * 2.4
        k.ball(chain(move(d * math.cos(w), y - .03 + .055 * n * (1.1 - .6 * (d / r) ** 2) + .005 * (i % 3), d * math.sin(w)), turn("y", w)), (big, big * .72, big), shade(c, .88 + .14 * (i % 3)), CRUMB)
    return y + .03 * n


def nest(k, y, r, tall, strands=None, ink=foods.WET):
    """면 둥지: 굵은 가닥이 겹겹이 휘돌아 얹힌다. 가닥 하나하나가 보여 빵이나 방석으로 읽히지 않는다. y: 밑, r: 반지름, tall: 높이."""
    c, thick = rgb(ink), min(max(r * .062, .0042), .017)
    k.ball(move(0, y, 0), (r * .9, tall * .8, r * .9), shade(c, .74), NOODLE)  # 가닥 사이로 비치는 속
    count = strands or 15
    for i in range(count):
        # 안쪽 가닥은 꼭대기를 감고, 바깥 가닥은 둘레를 따라 돈다. 저마다 조금씩 어긋난 동그라미의 한 토막
        f = (i + .5) / count
        ring, begin, long_ = r * (.98 - .8 * f), i * 2.4, 2.2 + 1.5 * f
        off, last = .16 * r * (1 - f), None
        steps = 7 if f < .6 else 6
        for j in range(steps + 1):
            w = begin + long_ * j / steps
            wave = math.sin(j * 2.3 + i * 1.7)
            far = min(ring * (1 + .13 * wave), r)
            x, z = off * math.cos(i * 1.3) + far * math.cos(w), off * math.sin(i * 1.3) + far * math.sin(w)
            ends = .5 * thick if j in (0, steps) else 0  # 가닥의 끝은 속으로 파묻힌다
            here = (x, y + tall * math.sqrt(max(1 - min(math.hypot(x, z) / r, 1) ** 2, 0)) * .84 + thick * (.75 + .5 * math.cos(j * 1.9 + i)) - 2 * ends, z)
            if last:
                k.limb(last, here, thick, shade(c, .9 + .07 * (i % 4)), GLAZE)
            last = here


def _tub(k, pool):
    low, high, x, z = TUB
    y = lerp(low, high, pool.level if pool.liquid else .3)
    if pool.liquid and pool.level > .02:
        k.box(move(0, y - .03, 0), (x, .03, z), color(pool), .01, mat=WATER if pool.liquid == "water" and not pool.tint else GLAZE)
    top = y
    if pool.solid == "noodles" and pool.heap > .03:
        for at in (-.46, 0, .46):
            one = Kit()
            nest(one, 0, .3 * (.6 + .4 * pool.heap), .07 * pool.heap, 11)
            k.join(one, chain(move(0, y - .01, at), turn("y", at * 4)))
        top += .05 * pool.heap
    elif pool.solid and pool.heap > .03:
        for at in (-.4, .4):
            one = Kit()
            _solid(one, pool, 0, .32, 1.6)
            k.join(one, move(0, y, at))
        top += .03
    for i, name in enumerate(pool.topping):  # 긴 욕조를 따라 늘어놓는다
        one = Kit()
        foods.fill(one, "none", .012, .3, 1.0, [name])
        if pool.top > .03:
            k.join(one, move(0, top, (0, .42, -.42, .2)[i % 4]), pool.top)


def pile(k, c):
    """바닥이나 그릇 위로 수북이 쌓인 면(noodle_pile)."""
    nest(k, .0, .2, .15, 24, foods.WET)
