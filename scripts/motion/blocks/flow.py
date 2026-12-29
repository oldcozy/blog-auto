"""흐르는 것: 물줄기·연기·불. 자리와 시각에서 조각을 바로 만든다. 조각마다 크기 0에서 자라 0으로 돌아가므로 프레임 사이에 튀지 않는다."""

import math

import numpy as np

from .solid import GLOW, PUFF, WATER, chain, move, rgb, rise, shade, turn

BOX = {"stream": ((-.05, -.05, -.05), (.05, .05, .05)), "smoke": ((-.16, 0, -.16), (.16, 1.0, .16)), "fire": ((-.18, 0, -.18), (.18, .62, .18))}
LIFE, PUFFS = 2.4, 13
PARTS = 26  # 물줄기의 마디 수


def smoke(kit, m, size, color, accent, t, span, phase):
    """덩이가 태어나 자라며 떠올라 스러진다. span 밖에서는 새로 태어나지 않는다."""
    gap = LIFE / PUFFS
    for j in range(math.floor((t + phase - LIFE) / gap) + 1, math.floor((t + phase) / gap) + 1):
        born = j * gap - phase
        if not span[0] <= born <= span[1]:
            continue
        f, w = (t - born) / LIFE, j * 2.4
        r = size * (.085 + .14 * f) * math.sin(math.pi * min(f, 1) ** .6) * (1 + .2 * math.sin(j * 1.7))
        if r < .002:
            continue
        away = size * (.03 + .12 * f)
        spot = m[:3, 3] + np.array([away * math.cos(w) + .1 * size * math.sin(1.6 * f * math.pi + j), size * 1.05 * f ** .85, .7 * away * math.sin(w)])
        kit.ball(move(*spot), (r, r * .9, r), rgb(accent if j % 3 == 0 else color), PUFF)


def fire(kit, m, size, color, accent, t, seen, phase):
    """겉불·속불의 혀가 저마다 다른 빠르기로 늘었다 준다. 위로 불티가 오른다."""
    if seen < .01:
        return
    u, size = t + phase, size * seen
    out, core = rgb(color) * 1.8, rgb(accent) * 2.1
    for i in range(9):  # 혀마다 밑은 속불 빛깔, 끝으로 갈수록 겉불 빛깔의 마디 다섯
        w, far = i * 2.4, .16 * math.sqrt((i + .2) / 9)
        beat = math.sin(u * (6.1 + 1.3 * (i % 3)) + i * 1.9) * .5 + math.sin(u * (9.7 + .9 * (i % 5)) + i) * .3
        h = size * .56 * (1 - .5 * (far / .16) ** 2) * (1 + .26 * beat)
        for j in range(5):
            f = j / 4
            bend = size * .07 * f * f * math.sin(u * 4.3 + i * 1.3 - 2.2 * f)
            r = size * .085 * (1 - .86 * f) * (1 - .1 * beat)
            at = m @ move(size * far * (1 - .5 * f) * math.cos(w), r * .7 + h * f, size * far * (1 - .5 * f) * math.sin(w) + bend)
            c = core + (out - core) * min(f * 1.35, 1)
            kit.ball(at, (r, max(h * .2, r), r), c * (1 - .3 * max(f - .6, 0)), GLOW)
    for i in range(6):
        f = (u / (1.1 + .13 * i) + i * .37) % 1
        r = size * .013 * math.sin(math.pi * f)
        if r > .0012:
            kit.ball(m @ move(0, size * (.35 + .75 * f), size * (.12 * math.cos(i * 2.4) + .07 * math.sin(5 * f + i))), r, core, GLOW)


def stream(kit, a, b, arc, size, color, accent, t, span, phase, pool):
    """a에서 b까지 앞머리가 뻗어 가며 자라고, 그칠 때는 꼬리가 따라 떨어진다. pool: 바닥이면 웅덩이가 번진다."""
    a, b, c = np.asarray(a, float), np.asarray(b, float), rgb(color)
    far = float(np.linalg.norm(b - a))
    took = .18 + .24 * far
    head = 1.0 if span[0] == -math.inf else min(max((t - span[0]) / took, 0), 1) ** 1.3
    tail = 0.0 if span[1] == math.inf else min(max((t - span[1]) / took, 0), 1) ** 1.3
    u, r = t + phase, .036 * size

    def spot(s):
        d = lerp_drop(a, b, s, arc)
        return d + np.array([.012 * math.sin(9 * s - 7 * u), 0, .012 * math.cos(7 * s - 6 * u)]) * size * min(s * 3, 1)
    if head - tail > .01:
        way = [spot(tail + (head - tail) * i / PARTS) for i in range(PARTS + 1)]
        for i, (p, q) in enumerate(zip(way, way[1:])):
            s = tail + (head - tail) * (i + .5) / PARTS
            thick = r * (1 + .13 * math.sin(13 * s - 13 * u) + .07 * math.sin(23 * s - 19 * u)) * (1 - .12 * s)
            kit.limb(p, q, thick * min((head - tail) * 6, 1), shade(c, 1.09 + .09 * math.sin(19 * s - 17 * u)), WATER)
    begun, over = (span[0] + took if span[0] > -math.inf else -math.inf), span[1] + took * .9
    here = lerp_drop(a, b, 1, arc)
    life = .5
    for j in range(math.floor((u - life) / .06) + 1, math.floor(u / .06) + 1):  # 튀는 방울
        born = j * .06 - phase
        if not begun <= born <= over:
            continue
        f, w = (t - born) / life, j * 2.4
        drop = size * (.014 + .008 * (j % 3)) * min(4 * f, 1, 5 * (1 - f))
        if drop > .001:
            out = size * (.1 + .05 * (j % 4)) * f * 1.6
            kit.ball(move(here[0] + out * math.cos(w), here[1] + size * (.9 + .25 * (j % 2)) * f * (1 - f) * .55, here[2] + out * math.sin(w)), drop, rgb(accent), WATER)
    k = rise(begun, begun + .3, t) * (1 - rise(over, over + .35, t)) if begun > -math.inf else 1 - rise(over, over + .35, t) if over < math.inf else 1.0
    for i in range(6):  # 떨어지는 자리의 거품
        if k > .01:
            w = i * 1.05 + .2 * math.sin(3 * u + i)
            foam = size * .035 * k * (1 + .25 * math.sin(8 * u + i * 2))
            kit.ball(move(here[0] + 1.3 * r * math.cos(w), here[1] + .3 * foam, here[2] + 1.3 * r * math.sin(w)), (foam, foam * .7, foam), rgb(accent), WATER)
    if pool:
        since = min(t, over) - max(begun, 0)
        wide = size * .5 * (1 - math.exp(-max(since, 0) / 1.4)) if begun > -math.inf else size * .5
        if wide > .01:
            kit.ball(move(here[0], here[1] + .002, here[2]), (wide, .014, wide * .8), c, WATER)


def lerp_drop(a, b, s, arc):
    """a → b. 옆으로는 고르게, 아래로는 점점 빨리 떨어지고, 가운데가 arc만큼 솟는다."""
    out = a + (b - a) * s
    flat = math.hypot(*(b - a)[[0, 2]])
    if flat > .05:
        out[1] = a[1] + (b[1] - a[1]) * s * s + arc * 4 * s * (1 - s)
    return out
