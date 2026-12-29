"""시간에 따라 바뀌는 물건: 옮김·커짐·돎(moves), 흔들림(sway), 나타남·사라짐(show). 모두 시각만의 함수라 어느 프레임부터 그려도 같다.

물건의 제자리 좌표(앞이 +x, 위가 +y, 화면 오른쪽이 -z)에서 점 p는 g*p + o로 간다. 커질 때 붙박인 쪽(hold)이 움직이지 않게 o를 함께 셈한다.
"""

from dataclasses import dataclass
import math

import numpy as np

from .solid import chain, rise, turn

POP = .22  # 나타나고 사라지는 데 걸리는 초
ONE, ZERO = np.ones(3), np.zeros(3)
SIDE = {"bottom": (0, -1, 0), "top": (0, 1, 0), "left": (0, 0, 1), "right": (0, 0, -1), "front": (1, 0, 0), "back": (-1, 0, 0), "center": (0, 0, 0)}


@dataclass
class State:
    shift: np.ndarray  # 세계(또는 build)의 오른쪽·위·앞으로 옮긴 만큼
    turn: np.ndarray  # 4×4
    grow: np.ndarray  # 제자리 축(앞뒤·위아래·좌우)마다의 배율
    off: np.ndarray
    seen: float  # 0이면 없다
    bob: float = 0.0  # 떠서 오르내리는 높이

    @property
    def plain(self):
        return bool((self.grow == 1).all() and (self.off == 0).all())


def pace(how, a, b, t):
    """a~b초에 0에서 1로. fall은 점점 빨라져 닿은 뒤 한 번 살짝 튄다."""
    if how == "soft":
        return rise(a, b, t)
    u = min(max((t - a) / max(b - a, 1e-6), 0.0), 1.0)
    if how == "even":
        return u
    return (u / .8) ** 2 if u < .8 else 1 - .05 * math.sin(math.pi * (u - .8) / .2)


def spin(degrees):
    """[x, y, z] 도 → 도는 행렬(build의 조각과 같은 차례)."""
    ax, ay, az = (math.radians(v) for v in degrees)
    return chain(turn("y", ay), turn("z", -ax), turn("x", az))


class Change:
    """물건이나 build 조각 하나의 변화."""

    def __init__(self, row, seconds, low, high, phase=0.0, targets=()):
        """low·high: 제자리에서의 크기. targets: moves의 to를 옮길 만큼(오른쪽·위·앞)으로 푼 것. 줄 번호 → 세 숫자."""
        self.middle, self.half = (np.asarray(low, float) + high) / 2, (np.asarray(high, float) - low) / 2
        self.steps = [(m["start"] * seconds, m["end"] * seconds, m["pace"], dict(targets).get(i, m.get("shift")), m.get("grow"), self.side(m.get("hold", "bottom")), m.get("turn"))
                      for i, m in enumerate(row.get("moves", []))]
        self.sway = (row["sway"]["how"], row["sway"]["size"]) if row.get("sway") else ("", 0.0)
        a, b = row.get("show", (0, 1))
        self.span = (a * seconds if a > 0 else -math.inf, b * seconds if b < 1 else math.inf)
        self.phase = phase

    def side(self, hold):
        return self.middle + self.half * SIDE[hold]

    def there(self, t):
        """보이는 정도 0~1."""
        a, b = self.span
        return float((rise(a, a + POP, t) if a > -math.inf else 1.0) * (1 - rise(b - POP, b, t) if b < math.inf else 1.0))

    def at(self, t, calm=1.0):
        """calm: 흔들림을 줄이는 몫(손에 들리기 앞, 아직 물에 뜨지 않았을 때)."""
        shift, spun, g, o, bob = ZERO, ZERO, ONE, ZERO, 0.0

        def scale(to, pivot, k=1.0):
            nonlocal g, o
            new = g + (np.asarray(to, float) - g) * k
            g, o = new, o + (g - new) * pivot
        for a, b, how, goal, grow, pivot, angle in self.steps:
            k = pace(how, a, b, t)
            if k <= 0:
                continue
            if goal is not None:
                shift = shift + (np.asarray(goal, float) - shift) * k
            if angle is not None:
                spun = spun + (np.asarray(angle, float) - spun) * k
            if grow is not None:
                scale(np.asarray(grow, float)[::-1], pivot, min(k, 1.0))  # [너비, 높이, 깊이] → (앞뒤, 위아래, 좌우)
        m = spin(spun) if spun.any() else np.eye(4)
        how, size = self.sway
        size, u = size * calm, t + self.phase
        if how == "float":
            shift, bob = shift + (.05 * size * math.sin(.8 * u + .5), 0, 0), .1 * size * math.sin(1.9 * u)
            # 긴 것은 끝이 물에 박히지 않게 덜 기운다
            m = m @ turn("x", .2 * size / (1 + 2.5 * self.half[2]) * math.sin(1.45 * u + .6)) @ turn("z", .15 * size / (1 + 2.5 * self.half[0]) * math.sin(1.15 * u))
        elif how == "shake":
            shift = shift + (.022 * size * math.sin(50 * u), .014 * size * abs(math.sin(43 * u)), .012 * size * math.sin(57 * u))
            m = m @ turn("x", .05 * size * math.sin(46 * u))
        elif how == "wobble":
            tall = 1 + .16 * size * math.sin(5.1 * u)
            scale(g * (1 / math.sqrt(tall), tall, 1 / math.sqrt(tall)) * (1 + .05 * size * math.sin(3.3 * u + 1), 1, 1 - .05 * size * math.sin(3.3 * u + 1)), self.side("bottom"))
            m = m @ turn("x", .12 * size * math.sin(3.7 * u)) @ turn("z", .07 * size * math.sin(2.9 * u + 2))
        seen = self.there(t)
        if seen < 1:
            scale(g * max(seen, 1e-3), self.side("bottom"))
        return State(np.asarray(shift, float), m, g, o, seen, bob)


def climb(level, base, soft=.03):
    """물 높이 level이 base를 넘은 만큼(넘는 곳에서 꺾이지 않게)."""
    u = level - base
    return .5 * (u + math.sqrt(u * u + soft * soft))
