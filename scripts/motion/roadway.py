"""달리는 물체가 도로를 벗어나지 않게(이슈 #166): 그림에서 도로의 두 가장자리를 재고, 길을 거기에 맞추고, 갈 수 있는 데까지만 보낸다.

- trace: 물체가 서 있는 자리에서 시작해 길을 따라가며 바닥색이 끝나는 두 가장자리를 잰다 → Strip(못 알아보면 path가 None).
- Ground: 비스듬히 본 길. 가장자리 두 줄의 간격이 땅에서 어디나 같아지는 지평선을 찾아, 땅 위의 길로 바꿔 센다. 굽이에서도
  차선(옆자리)·크기·빠르기가 진짜 원근을 따른다. 위에서 본 길이나 평평하지 않은 땅은 화면에서 잰 너비 그대로(Flat).
- steer: 적힌 길로 가도 되는지 보고, 차선을 벗어나면 찾은 길로 바꾼다.
- leash: 물체마다 장면 내내 바닥에 닿는 자리를 재서, 도로 안에 있는 만큼으로 거리를 줄이거나 세워 둔다.
벗어날 길이 없는 움직임(이슈 #171: 레시피의 road가 false, 옆모습, 도로를 못 찾았는데 너비가 고른 길)은 적은 거리를 그대로 간다.
numpy·OpenCV만 쓰고 GL은 모른다.
"""

import math

import cv2
import numpy as np

from . import geom

SPAN, COUNT = 2.2, 161  # 가로지르는 줄의 길이(반너비의 배수)와 점 수
PACE = .2  # 한 걸음(반너비의 배수)
STEEP = 6.0  # 낮은 시점에서 길이 좁아지는 정도(반너비 px / 간 거리 px)의 한계
SMALL = 5.0  # 반너비가 이보다 좁아지면(px) 더 따라가지 않는다
DRIFT = .12  # 적힌 길을 그대로 쓸 수 있는 옆자리·크기의 어긋남(길 반너비, 배율)
EDGE = .04  # 가장자리를 이만큼(반너비의 배수) 넘는 것은 잰 값의 오차로 본다
BEND = 40  # 물체 그림은 한 방향뿐이다. 가는 방향이 처음과 이만큼(도) 달라지면 옆으로 미끄러져 보여 그 전까지만 간다
LEAP = 1.0  # 굽은 길에서 가장자리를 잰 데를 지나 더 갈 수 있는 거리(반너비의 배수)
UNSURE = .5  # 비스듬히 본 길에서 멀어지거나 다가오는데 도로를 못 알아보면 거리를 이만큼으로
AWAY = 1.4  # 적힌 길의 너비가 이만큼 달라지면 멀어지거나 다가오는 움직임이다(geom.travel_path와 같은 값)
FREE, BROKEN = "free", "broken"  # 찾은 도로 대신: 벗어날 길이 없는 움직임 · 재다가 오류가 남
STUCK = .12  # 남은 거리가 이보다 짧으면(적은 거리의 비율) 세워 둔다


def _unit(v):
    return v / max(float(np.hypot(*v)), 1e-9)


def _side(t):
    """가는 방향 → 옆 방향(geom.Path의 V가 커지는 쪽)."""
    return np.array([-t[1], t[0]])


def _turned(t, angle):
    cos, sin = math.cos(angle), math.sin(angle)
    return np.array([t[0] * cos - t[1] * sin, t[0] * sin + t[1] * cos])


def _soften(values, weights, sigma):
    """걸음 번호로 고르게(걸음이 너비에 비례해 멀든 가깝든 같은 정도로). 못 잰 곳은 둘레에서 채운다."""
    n = len(values)
    k = np.arange(n)
    # 직선으로 맞춰(끝에서 안쪽으로 끌려가지 않게) 자리마다 읽는다
    near = np.exp(-.5 * ((k[:, None] - k[None]) / sigma) ** 2) * weights[None] + 1e-9 * np.exp(-np.abs(k[:, None] - k[None]) / n)
    gap = (k[None] - k[:, None]).astype(float)
    s0, s1, s2 = near.sum(1), (near * gap).sum(1), (near * gap * gap).sum(1)
    rows = values.reshape(n, -1)
    m0, m1 = near @ rows, (near * gap) @ rows
    level = s0 * s2 - s1 * s1
    flat = level < 1e-3 * s0 * s0
    fit = np.where(flat[:, None], m0 / s0[:, None], (s2[:, None] * m0 - s1[:, None] * m1) / np.where(flat, 1, level)[:, None])
    return fit.reshape(values.shape)


def _same(ratio):
    """바닥색에 견준 색 → (바닥인가, 밝기). 그늘진 도로도 도로다(색조는 같고 어둡기만 하다)."""
    level = ratio.mean(1)
    return (np.abs(ratio - level[:, None]).max(1) < .13 * np.maximum(level, .4)) & (level > .25) & (level < 1.25), level


def _around(box):
    """상자와 그 둘레의 그림자."""
    x0, y0, x1, y1 = box
    dx, dy = .15 * (x1 - x0) + 2, .15 * (y1 - y0) + 2
    return x0 - dx, y0 - 2, x1 + dx, y1 + dy


def _beyond(gap, step):
    """step 간격으로 잰 거리가 gap보다 긴지 견줄 값. 그런 거리는 언제나 step의 배수라, gap도 배수면(네 칸 = .11) 계산 끝자리가 답을 정한다.
    끝자리는 CPU마다 달라 같은 그림에서 다른 길이 나온다. 두 칸 사이의 한가운데로 옮긴다: 딱 gap인 것은 언제나 길지 않은 것이고, 나머지는 그대로다."""
    return (math.floor(gap / step + 1e-6) + .5) * step


class _Eye:
    """그림을 여러 크기로 들고, 길을 가로지르는 줄에서 바닥인 곳을 읽는다."""

    def __init__(self, image, boxes):
        self.h, self.w = image.shape[:2]
        self.levels = [cv2.GaussianBlur(image.astype("f4"), (0, 0), .8)]
        while min(self.levels[-1].shape[:2]) > 40:
            self.levels.append(cv2.pyrDown(self.levels[-1]))
        self.boxes = boxes

    def colors(self, points, grain):
        n = int(np.clip(round(math.log2(max(grain, 1))), 0, len(self.levels) - 1))
        at = (points + .5) / 2 ** n - .5
        return cv2.remap(self.levels[n], at[..., 0].astype("f4"), at[..., 1].astype("f4"), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def across(self, center, t, reach, count, ground, thick):
        """가로줄의 칸마다 1 바닥 · 0 아님 · -1 모름(화면 밖, 물체에 가림)과 색. thick: 차선으로 볼 가장 굵은 줄(px)."""
        k = np.linspace(-reach, reach, count)
        grain = 2 * reach / count
        line = center + k[:, None] * _side(t)
        along = np.linspace(-1, 1, 5)[:, None, None] * max(1.5 * grain, 1) * t
        seen = np.median(self.colors(line[None] + along, grain), axis=0) + 1
        ratio = seen / ground
        state = _same(ratio)[0].astype(int)
        x, y = line.T
        state[(x < 1) | (y < 1) | (x > self.w - 2) | (y > self.h - 2)] = -1
        for x0, y0, x1, y1 in self.boxes:
            px, py = .06 * (x1 - x0) + 2, .06 * (y1 - y0) + 2
            state[(x > x0 - px) & (x < x1 + px) & (y > y0 - py) & (y < y1 + py)] = -1
        # 양옆이 바닥인 좁고 밝은 줄은 차선이다(흰색·노란색): 거기서 도로가 끝나지 않는다
        blue, green, red = ratio.T
        paint = (state == 0) & (red + green > 1.9) & (red > green - .12) & (green > blue - .1)
        cuts = np.flatnonzero(np.diff(np.r_[0, state == 0, 0]))
        for a, b in zip(cuts[::2], cuts[1::2]):
            wide = b - a
            if wide * grain <= thick and paint[a:b].mean() > .6 and all(
                    len(part) >= wide and (part != 0).all() and (part == 1).any() for part in (state[max(a - 2 * wide, 0):a], state[b:b + 2 * wide])):
                state[a:b] = 1
        return k, state, seen

    def floor(self, point, wide, ground):
        """폭 wide인 물체의 바퀴 밑이 바닥색인가. 화면 밖이거나 물체(와 그 그림자)에 가려 모르면 None. 차선을 밟은 것은 괜찮다."""
        x, y = point
        if not (1 < x < self.w - 2 and 1 < y < self.h - 2) or any(a < x < c and b < y < d for a, b, c, d in map(_around, self.boxes)):
            return None
        around = np.array([(x + i * .06 * wide, y + j * max(.03 * wide, 1)) for i in range(-3, 4) for j in (-1, 0, 1)])
        return bool(_same((self.colors(around[None], .04 * wide)[0] + 1) / ground)[0].mean() > .3)

    def ends(self, k, state, side, gap):
        """가운데에서 side 쪽으로 가며 바닥이 끝나는 자리들 [(거리, 끝난 뒤 다시 바닥이 나올 때까지의 거리)]."""
        half = len(k) // 2
        line, far = (state[half:], k[half:]) if side > 0 else (state[half::-1], -k[half::-1])
        out, last = [], None
        for n, s in enumerate(line):
            if s == 1:
                last = n
            elif s == 0 and last == n - 1:
                rest = np.flatnonzero(line[n:] != 0)
                out.append(((far[n - 1] + far[n]) / 2, (far[n + rest[0]] if len(rest) else far[-1] * 9) - far[n - 1]))
        return out if gap is None else next((at for at, wide in out if wide > _beyond(gap, k[1] - k[0])), None)


def _even(center, wide):
    """이웃한 칸의 길이가 3배 넘게 다르면 곡선이 되돌아가며 넘친다: 긴 칸을 나눈다."""
    points = [np.array([*c, w], float) for c, w in zip(center, wide)]
    i = 0
    while i < len(points) - 1 and len(points) < 400:
        size = [float(np.hypot(*(points[j + 1] - points[j])[:2])) if 0 <= j < len(points) - 1 else math.inf for j in (i - 1, i, i + 1)]
        if size[1] > max(3 * min(size[0], size[2]), .5):
            points.insert(i + 1, (points[i] + points[i + 1]) / 2)
            i = max(i - 1, 0)
        else:
            i += 1
    return points


class Flat(geom.Path):
    """화면에서 잰 가장자리로 만든 길. 위에서 본 길과 평평하지 않은 땅."""

    def __init__(self, center, wide, oblique):
        super().__init__(_even(center, wide), 12)
        self.oblique, self.tilt = oblique, 90.0

    def heading(self, u):
        return np.degrees(self.at(u)[3])


class Ground(geom.Path):
    """평평한 땅을 비스듬히 본 길. 화면 (x, y) ↔ 땅 ((x-가운데)/(y-지평선), F/(y-지평선))."""
    oblique = True

    def __init__(self, center, wide, middle, horizon, depth, tilt, half):
        super().__init__(_even(center, wide), 12)
        self.middle, self.horizon, self.depth, self.tilt, self.half = middle, horizon, depth, tilt, half
        self.c = self.ground(self.o[:, :2])
        self.s = np.r_[0, np.cumsum(np.hypot(*np.diff(self.c, axis=0).T))] / half
        t = np.gradient(self.c, axis=0)
        self.turned = np.unwrap(np.arctan2(t[:, 1], t[:, 0]))
        self.pace = 1.0  # 레시피의 거리 1이 땅 위 반너비 몇 개인가(match)

    def ground(self, points):
        points = np.asarray(points, "f8")
        down = np.maximum(points[..., 1] - self.horizon, 1e-3)
        return np.stack([(points[..., 0] - self.middle) / down, self.depth / down], -1)

    def seat(self, x, y):
        """화면의 바닥 자리 → (길을 따라 잰 거리, 옆자리). 둘 다 땅 위 길 반너비의 배수."""
        p = self.ground((x, y))
        i = int(((self.c - p) ** 2).sum(1).argmin())
        d, a = p - self.c[i], self.turned[i]
        return float(self.s[i] + (d[0] * math.cos(a) + d[1] * math.sin(a)) / self.half), float((d[0] * math.sin(a) - d[1] * math.cos(a)) / self.half)

    def lanes(self, x, y):
        """땅 위에서 잰다. 비스듬히 본 굽이에서는 화면에서 잰 옆자리가 자리마다 달라, 같은 가장자리가 도로 안이었다 밖이었다 한다."""
        x, y = np.asarray(x, "f8"), np.asarray(y, "f8")
        p = self.ground(np.stack([x, y], -1)).astype("f4")
        i = geom.nearest(self.c[:, 0], self.c[:, 1], p[..., 0], p[..., 1])
        d, a = p - self.c[i], self.turned[i]
        u = self.s[i] + (d[..., 0] * np.cos(a) + d[..., 1] * np.sin(a)) / self.half
        c = np.clip(u, 0, self.s[-1])
        gx, gy, a = (np.interp(c, self.s, m) for m in (self.c[:, 0], self.c[:, 1], self.turned))
        v = ((p[..., 0] - gx) * np.sin(a) - (p[..., 1] - gy) * np.cos(a)) / self.half
        sky = y < self.horizon + 1
        return np.where(sky, -9., np.clip(u, -9, self.s[-1] + 9)).astype("f4"), np.where(sky, 9., np.clip(v, -9, 9)).astype("f4")

    def places(self, u, v):
        c = np.clip(u, 0, self.s[-1])
        gx, gy, a = (np.interp(c, self.s, m) for m in (self.c[:, 0], self.c[:, 1], self.turned))
        gx = gx + self.half * (np.cos(a) * (u - c) + np.sin(a) * v)
        gy = gy + self.half * (np.sin(a) * (u - c) - np.cos(a) * v)
        down = self.depth / np.maximum(gy, 1e-6)
        return self.middle + gx * down, self.horizon + down

    def lane_field(self, width, height, step):
        y, x = np.mgrid[0:height:step, 0:width:step] + (step - 1) / 2
        return self.lanes(x, y)

    def lane(self, it):
        u, v = self.seat(*foot(it["bounds"]))
        return u, v, self.spot(u, v)[2] * self.half

    @property
    def span(self):
        return self.s[-1]

    def match(self, points):
        """비스듬히 보면 앞뒤가 눌려 보인다. 레시피의 거리는 화면에서 본 길 너비의 배수라, 물체들이 선 자리에서 눌린 만큼 늘려 센다."""
        self.pace = min(max(float(np.median([self.depth / max(y - self.horizon, 1) for _, y in points])), 1.), 2.5)

    def spot(self, u, v):
        """→ (x, y, 크기의 기준, 화면에서 가는 방향)."""
        def place(u):
            c = min(max(u, 0), self.s[-1])
            gx, gy, a = (float(np.interp(c, self.s, m)) for m in (self.c[:, 0], self.c[:, 1], self.turned))
            gx += self.half * (math.cos(a) * (u - c) + math.sin(a) * v)
            gy += self.half * (math.sin(a) * (u - c) - math.cos(a) * v)
            down = self.depth / max(gy, 1e-6)
            return self.middle + gx * down, self.horizon + down, down
        x, y, size = place(u)
        (x0, y0, _), (x1, y1, _) = place(u - .05), place(u + .05)
        return x, y, size, math.atan2(y1 - y0, x1 - x0)

    def heading(self, u):
        return np.degrees(np.interp(u, self.s, self.turned))


class Strip:
    """그림에서 찾은 도로. path=가운데 길(못 찾았으면 None), known=가장자리를 잰 데까지의 [처음, 끝] 거리, ground=바닥색(모르면 None)."""

    def __init__(self, path, known, eye, ground):
        self.path, self.known, self.eye, self.ground, self.h, self.w = path, known, eye, ground, eye.h, eye.w
        self.sound = -math.inf, math.inf  # 그림과 견줘 맞는 구간(prove). 이 밖으로는 한 걸음도 가지 않는다
        self.away, self.road = True, False  # 적힌 길이 멀어지거나 다가오는가 · 레시피가 도로라고 적었는가(steer)

    def prove(self, boxes):
        """찾은 길을 그림에 도로 대어 본다: 길 안쪽은 바닥색이고 가장자리 바깥은 아니어야 한다. 물체들 자리에서 앞뒤로 맞는 데까지가 sound.
        → 물체들이 선 자리 가운데 맞는 구간에 든 몫."""
        line = self.path.s if isinstance(self.path, Ground) else self.path.u
        spots, right = self.path.o, []
        inside = np.flatnonzero((spots[:, 0] > 0) & (spots[:, 0] < self.w) & (spots[:, 1] > 0) & (spots[:, 1] < self.h))
        stands = [seat(self.path, foot(b))[0] for b in boxes]
        if not len(inside):
            return 0.
        for u in np.arange(line[inside[0]], line[inside[-1]], .4):
            seen = []
            for v in (-1.3, -.8, -.4, 0, .4, .8, 1.3):
                x, y, size = self._point(u, v)
                seen.append(self.eye.floor((x, y), .5 * size, self.ground))
            road, off = [m for m in seen[1:-1] if m is not None], [m for m in (seen[0], seen[-1]) if m is not None]
            if road and np.mean(road) < .7 or len(off) == 2 and all(off):
                right.append((u, 1.))
            elif any(off):
                right.append((u, .4))  # 한쪽만 이어진 바닥: 갈림길일 수 있어 길게 이어질 때만 어긋난 것이다
            elif len(road) >= 3:
                right.append((u, 0.))
        if not right:
            return 0.
        at, wrong = np.array(right).T
        fine = wrong == 0
        begin = float(np.median(stands))
        if not fine.any():
            return 0.
        begin = at[fine][np.abs(at[fine] - begin).argmin()]
        ends = []
        for way in (-1, 1):
            much, first, end = 0., None, way * math.inf
            for k in np.flatnonzero((at - begin) * way >= 0)[::way]:
                much, first = (0., None) if fine[k] else (much + wrong[k], k if first is None else first)
                if much >= 1.9:  # 하나쯤은 얼룩이다. 잇달아 어긋나면 어긋나기 시작한 데서 끝
                    end = float(at[first]) - way * .4
                    break
            ends.append(end)
        self.sound = tuple(ends)
        return float(np.mean([ends[0] <= u <= ends[1] for u in stands]))

    @property
    def trust(self):
        """가장자리를 쟀고 그림과도 맞는 구간."""
        return max(self.known[0], self.sound[0]), min(self.known[1], self.sound[1])

    def _point(self, u, v):
        if isinstance(self.path, Ground):
            x, y, down, _ = self.path.spot(u, v)
            return x, y, down * self.path.half
        x, y, w, a = self.path.at(u)
        return x - math.sin(a) * v * w, y + math.cos(a) * v * w, w

    def beyond(self, u):
        """가장자리를 잰 데에서 얼마나 벗어난 자리인가."""
        return max(self.known[0] - u, u - self.known[1], 0)

    def stand(self, it):
        """물체가 선 자리(길을 따라 잰 거리)."""
        return seat(self.path, foot(it["bounds"]))[0]

    def outside(self, it):
        return self.beyond(self.stand(it))

    def paved(self, it, spots, size, ground):
        """물체의 바퀴 밑이 모두 바닥색인가. 하나라도 아니면 False, 가려서 모르면 None."""
        if ground is None:
            return None
        seen = [self.eye.floor(p, size * (it["bounds"][2] - it["bounds"][0]), ground) for p in spots]
        return False if False in seen else None if None in seen else True

    def beside(self, it):
        """물체가 선 자리의 바로 양옆 [((x, y), 바닥색인가)]. 화면 밖이거나 가려 모르는 쪽은 뺀다."""
        (x0, _, x1, _), (left, _, right, _) = _around(it["bounds"]), it["bounds"]
        far, y = .2 * (x1 - x0), foot(it["bounds"])[1]
        ground = np.ones(3) if self.ground is None else self.ground
        seen = [((x, y), self.eye.floor((x, y), right - left, ground)) for x in (x0 - far, x1 + far)]
        return [(at, self.ground is not None and same) for at, same in seen if same is not None]

    def stands(self, it):
        """물체가 딛고 선 바닥색. 양옆이 같은 색이면 거기서 읽은 것(둘레에서는 그늘이나 앞쪽 풀밭의 색이 뽑히기도 한다), 갈리거나 모르면 None."""
        sides = self.beside(it)
        if sides and all(same for _, same in sides):  # 한쪽은 화면 밖이어도 된다
            return self.ground
        if len(sides) < 2:
            return None
        wide = it["bounds"][2] - it["bounds"][0]
        dim, bright = sorted((self.eye.colors(np.array([[at]]), .04 * wide)[0, 0] + 1 for at, _ in sides), key=np.sum)
        return bright if _same((dim / bright)[None])[0][0] else None

    def split(self, it):
        """양옆이 다 보이는데 색이 갈리면 그 두 색, 아니면 []."""
        sides = self.beside(it)
        if len(sides) < 2 or self.stands(it) is not None:
            return []
        wide = it["bounds"][2] - it["bounds"][0]
        return [self.eye.colors(np.array([[at]]), .04 * wide)[0, 0] + 1 for at, _ in sides]

    def strange(self, it):
        """선 자리의 양옆부터 바닥색이 아닌가. 얇은 도로 띠 위의 큰 차는 앞쪽 보도·풀밭의 색이 바닥색으로 뽑힌다."""
        seen = self.beside(it)
        return self.ground is not None and bool(seen) and not any(same for _, same in seen)


def _floor(eye, box, other=None):
    """물체 아래쪽 둘레에서 가장 흔한 색 = 바닥색. other: 이 색 말고 그다음으로 흔한 색(바깥 차로에 선 차의 둘레에는 도로보다 밭이 넓다)."""
    x0, y0, x1, y1 = box
    unit = max(min(x1 - x0, y1 - y0), 6.)
    ring = [(x, y) for x in np.linspace(x0 - .5 * unit, x1 + .5 * unit, 25) for y in np.linspace((y0 + y1) / 2, y1 + .6 * unit, 13)
            if not (x0 - 3 < x < x1 + 3 and y < y1 + 3) and 1 < x < eye.w - 2 and 1 < y < eye.h - 2
            and not any(a < x < c and b < y < d for a, b, c, d in eye.boxes)]
    if len(ring) < 20:
        return None
    some = eye.colors(np.array(ring)[None], unit / 12)[0] + 1
    ratio = some[:, None] / some[None]
    level = ratio.mean(2)
    alike = (np.abs(level - 1) < .16) & (np.abs(ratio - level[..., None]).max(2) < .1)
    votes = alike.sum(0) if other is None else np.where(_same(some / other)[0], 0, alike.sum(0))
    return np.median(some[alike[:, votes.argmax()]], axis=0) if votes.max() >= (.3 if other is None else .15) * len(some) else None


def _starts(eye, path, box, second=False):
    """물체 둘레에서 길의 (가운데, 방향, 반너비, 좁아지는 정도, 바닥색) 짐작 몇 가지. 바닥을 가장 짧게 가로지르는 쪽이 길의 옆이다.
    물체 바로 곁은 그림자·전조등 빛·물체 자신이 가장자리를 가려, 앞뒤로 떨어진 자리에서도 재 본다. second: 둘레에서 두 번째로 흔한 색을 바닥으로 본다."""
    x0, y0, x1, y1 = box
    ground = _floor(eye, box)
    if second and ground is not None:
        ground = _floor(eye, box, ground)
    if ground is None:
        return []
    unit = max(min(x1 - x0, y1 - y0), 6.)
    spot = np.array(foot(box))
    along = path.at(path.project(*spot)[0])[3]
    ahead = np.array([math.cos(along), math.sin(along)])
    out = []
    for far in (0, 1, -1, 2.2, -2.2, 3.5):
        rows = []
        for degrees in range(-84, 85, 12):  # 적힌 길의 방향에서 돌려 보며. 앞은 언제나 적힌 길과 같은 쪽이다(dir의 뜻이 뒤집히지 않게)
            t = _turned(ahead, math.radians(degrees))
            at = spot + t * far * unit
            thick = .25 * unit / max(math.cos(math.radians(degrees)), .4)  # 비스듬히 건너면 차선도 굵어 보인다
            rows.append((math.inf, at, t, 0, 0))
            if 0 < at[0] < eye.w and 0 < at[1] < eye.h:
                k, state, _ = eye.across(at, t, 14 * unit, 561, ground, thick)
                left, right = (eye.ends(k, state, side, thick) for side in (-1, 1))
                if left and right and left + right > 1.2 * unit:
                    rows[-1] = left + right, at, t, left, right
        # 이웃한 방향과 동떨어지게 짧은 것은 차선 토막이나 그림자에 걸린 것이다
        wide = [math.inf, *(row[0] for row in rows), math.inf]
        fair = [sorted(wide[i:i + 3])[1] for i in range(len(rows))]
        i = int(np.argmin(fair))
        if math.isfinite(fair[i]):
            i = min((j for j in range(max(i - 1, 0), min(i + 2, len(rows))) if wide[j + 1] >= .9 * fair[i]), key=lambda j: rows[j][0], default=i)
            total, at, t, left, right = rows[i]
            if math.isfinite(total):
                out.append(_settle(eye, at + _side(t) * (right - left) / 2, t, total / 2, ground, unit))
    return sorted(out, key=lambda s: -round(s[2], 6))  # 가려서 좁게 잰 것이 넓게 잰 것보다 흔하다. 너비가 같으면 물체에서 가까운 것부터(끝자리로 고르지 않는다)


def _settle(eye, center, t, wide, ground, unit):
    """좁아지는 길에서 가장 짧은 가로줄은 비스듬하다: 앞뒤로 조금씩 재서 방향과 좁아지는 정도를 다시 잡는다."""
    rate = 0.
    for much in (.1, .2, .35, .45):
        seen = []
        for far in np.linspace(-1, 1, 9) * min(much * wide, 1.2 * unit):
            spot = center + t * far
            (left, right), *_ = _measure(eye, spot, t, max(wide + rate * far, 2.), ground, .3)
            if left and right:
                seen.append((far, *(spot + _side(t) * (right - left) / 2), (left + right) / 2))
        if len(seen) < 4:
            break
        far, x, y, w = np.array(seen).T
        (dx, x), (dy, y), (dw, w) = (np.polyfit(far, m, 1) for m in (x, y, w))
        center, t, wide, rate = np.array([x, y]), _unit(np.array([dx, dy])), max(float(w), 2.), float(np.clip(dw, -STEEP, STEEP))
    return center, t, wide, rate, ground


def _measure(eye, center, t, wide, ground, slack=.15):
    """가로줄 하나: ((왼쪽 거리, 오른쪽 거리), 그 자리가 보이는가 둘, 바닥색). 짐작한 너비와 어긋나는 가장자리는 못 잰 것으로(None)."""
    k, state, seen = eye.across(center, t, SPAN * wide, COUNT, ground, max(.14 * wide, 3.))
    allow = slack * wide + 1.5
    least = _beyond(.11 * wide, k[1] - k[0])
    left, right = ([at for at, gone in eye.ends(k, state, side, None) if gone > least] for side in (-1, 1))
    # 가운데가 조금 틀어져 있어도 두 끝의 간격이 맞으면 그 둘이 가장자리다
    pairs = [(round(abs(a + b - 2 * wide) / 2 + .3 * abs(b - a) / 2, 6), a, b) for a in left for b in right
             if abs(a + b - 2 * wide) / 2 < allow and abs(b - a) / 2 < .6 * wide]
    shown = [bool((state[np.abs(k * side - wide) < allow] >= 0).mean() > .7) for side in (-1, 1)]
    if pairs:
        found = min(pairs)[1:]
    else:
        found = tuple(min((at for at in ends if abs(at - wide) < allow), key=lambda at: abs(at - wide), default=None) for ends in (left, right))
        if None not in found:
            found = None, None
    plain = (state == 1) & (np.abs(k) < .85 * wide)
    plain &= np.abs((seen / ground).mean(1) - 1) < .2
    color = np.median(seen[plain], axis=0) if plain.sum() > 12 else ground
    return found, shown, color


def _march(eye, center, t, wide, rate, ground, way):
    """한쪽으로 걸어가며 ([(가운데, 너비)], 그 너머로도 이어지는가). 가장자리를 오래 못 보면 못 본 데부터는 버린다."""
    t, rate = t * way, rate * way
    spots, bends, lost, blind = [(center, wide)], [0.], 0, 0
    for _ in range(600):
        t = _turned(t, float(np.clip(np.mean(bends[-5:]), -.15, .15)))  # 휘던 만큼은 더 휜다
        if len(spots) > 6:
            some = spots[-16:]
            run = np.r_[0, np.cumsum([np.hypot(*(b[0] - a[0])) for a, b in zip(some, some[1:])])]
            rate = float(np.clip(np.polyfit(run, [w for _, w in some], 1)[0], -STEEP, STEEP))
        pace = max(PACE * wide / max(1.5 * abs(rate), 1), 1.5)
        center, wide = center + t * pace, wide + rate * pace
        if wide < SMALL or not (-.5 * wide < center[0] < eye.w + .5 * wide and -.5 * wide < center[1] < eye.h + .5 * wide):
            break
        # 길을 가장 짧게 가로지르는 쪽이 옆이다: 굽이에서 조금씩 돌려 보며 고른다
        best, slack = None, min(.15 + .02 * (lost + blind), .35)
        for angle in (0, -.1, .1, -.22, .22, -.4, .4):
            got = _measure(eye, center, _turned(t, angle), wide, ground, slack)
            left, right = got[0]
            cost = (left + right + .25 * abs(right - left)) / wide + .2 * abs(angle) if left and right else 9 + abs(angle)
            if best is None or cost < best[0] - 1e-6:  # 양쪽으로 똑같이 돌려 똑같이 잰 것은 끝자리로 고르지 않는다
                best = cost, angle, got
        _, angle, ((left, right), shown, color) = best
        angle = .7 * angle if left and right else 0.
        t = _turned(t, angle)
        bends.append(float(np.clip(np.mean(bends[-5:]), -.15, .15)) + angle if left and right else .8 * bends[-1])
        if left and right:
            center, wide, lost, blind = center + _side(t) * .7 * (right - left) / 2, .5 * wide + .25 * (left + right), 0, 0
        else:
            if left or right:
                center = center + _side(t) * .7 * ((right - wide) if right else (wide - left))
                lost += .3 if all(shown) else 0
            else:
                lost += 1 if any(shown) else .5
            blind += 1
        ground = .85 * ground + .15 * color
        spots.append((center, wide))
        if lost > 10 or blind > 40:
            break
    if lost > 3 or blind > 12:
        spots = spots[:max(len(spots) - max(int(blind), int(lost)), 1)]
    # 가장자리가 화면 밖이거나 가려서 못 본 것이면 길이 끝난 것이 아니다
    return spots[1:], bool(lost <= 3 and wide >= SMALL)


def _refine(eye, center, wide, ground, beyond=(False, False)):
    """걸어간 자리들을 고르게 다듬고 가장자리를 다시 잰다 → (가운데, 너비, 왼쪽·오른쪽 가장자리, 둘 다 잰 자리, 앞뒤 끝 너머로도 이어지는가)."""
    if len(center) < 14:
        return None
    ok = np.ones(len(center), bool)
    for turn in range(3):
        center = _soften(center, np.where(ok, 1., .1), 3.)
        wide = np.maximum(_soften(wide, np.where(ok, 1., .1), 3.), 2.)  # 가운데와 같은 세기로: 좁아지는 길에서 둘이 어긋나지 않는다
        t = np.gradient(center, axis=0)
        t /= np.maximum(np.hypot(*t.T), 1e-9)[:, None]
        left, right, gone = np.full(len(center), np.nan), np.full(len(center), np.nan), np.zeros(len(center), bool)
        begin = len(center) // 2
        for order in (range(begin, len(center)), range(begin, -1, -1)):
            color = ground
            for i in order:
                (a, b), shown, seen = _measure(eye, center[i], t[i], wide[i], color, .12)
                left[i], right[i], gone[i] = a or np.nan, b or np.nan, (shown[0] and not a) or (shown[1] and not b)
                color = .8 * color + .2 * seen
        has = np.isfinite(left), np.isfinite(right)
        ok = has[0] & has[1]
        if ok.sum() < 8:
            return None
        wide = np.where(ok, (np.nan_to_num(left) + np.nan_to_num(right)) / 2, wide)
        begun = center
        shift = np.where(ok, (right - left) / 2, np.where(has[1], right - wide, np.where(has[0], wide - left, 0)))
        center = center + np.stack([-t[:, 1], t[:, 0]], 1) * shift[:, None]
        if turn == 2:
            much = np.where(ok, 1., np.where(has[0] | has[1], .5, .02))
            center, wide = _soften(center, much, 2.), np.maximum(_soften(wide, much, 2.), 2.)
    # 앞뒤 끝에서 가장자리를 못 잰 꼬리는 버린다. 멀리서는 차에 가려 한쪽만 보이기도 한다: 그 한쪽으로 잇는다
    solid = np.flatnonzero(np.convolve(has[0] | has[1], np.ones(5), "same") >= 4)
    if len(solid) < 6:
        return None
    keep = slice(max(solid[0] - 1, 0), solid[-1] + 2)
    # 버린 꼬리에서 가장자리가 보일 자리인데 없으면 길이 끝난 것이고, 화면 밖이거나 가렸으면 이어지는 것이다
    open_ = tuple(bool(part.mean() < .5) if len(part) else more for part, more in zip((gone[:keep.start], gone[keep.stop:]), beyond))
    # 실제로 잰 가장자리 점(못 잰 곳은 nan)
    side = np.stack([-t[:, 1], t[:, 0]], 1)
    left, right = (base + side * far[:, None] for base, far in ((begun, -left), (begun, right)))
    return (*(m[keep] for m in (center, wide, left, right, ok)), open_)


def _beside(line, c, t):
    """땅 위의 가장자리 점들(못 잰 곳은 nan) → 가운데 길 자리마다의 옆 거리."""
    line = line[np.isfinite(line).all(1)]
    near = ((c[:, None] - line[None]) ** 2).sum(2)
    out = np.empty(len(c))
    for i, j in enumerate(near.argmin(1)):
        # 가까운 두 점을 이은 선과 그 자리의 옆 방향이 만나는 곳
        a, b = line[max(j - 1, 0)], line[min(j + 1, len(line) - 1)]
        d, n = b - a, np.array([t[i, 1], -t[i, 0]])
        cross = n[0] * d[1] - n[1] * d[0]
        out[i] = ((a - c[i])[0] * d[1] - (a - c[i])[1] * d[0]) / cross if abs(cross) > 1e-12 else np.nan
    return out


def _stand(center, left, right, ok, size):
    """가장자리 두 줄이 땅에서 어디나 같은 너비가 되는 지평선. (지평선, F, 기울기(도), 땅 위 반너비, 땅 위 가운데 길) 또는 None."""
    h, w = size
    middle, top, tall = w / 2, min(np.nanmin(left[:, 1]), np.nanmin(right[:, 1]), center[:, 1].min()), max(np.ptp(center[:, 1]), 1)
    best = None

    def ground(points, horizon, depth):
        down = points[:, 1] - horizon
        return np.stack([(points[:, 0] - middle) / down, depth / down], 1)

    def width(horizon, focal):
        depth = math.hypot(focal, h / 2 - horizon)
        a, b, c = (ground(p, horizon, depth) for p in (left, right, center))
        t = np.gradient(c, axis=0)
        t /= np.maximum(np.hypot(*t.T), 1e-12)[:, None]
        with np.errstate(all="ignore"):
            wide = np.abs(_beside(a, c, t) - _beside(b, c, t)) / 2
        good = ok & np.isfinite(wide) & (wide > 0)
        good[[0, -1]] = False
        if good.sum() < 8:
            return None
        logs = np.log(wide[good])
        half = float(np.exp(np.median(logs)))
        return float(np.sqrt(np.mean(np.minimum(np.abs(logs - np.median(logs)), .3) ** 2))), half, depth, c

    def look(horizons, focals):
        nonlocal best
        for horizon in horizons:
            for focal in focals:
                found = width(horizon, focal)
                if found and (best is None or found[0] + .006 * abs(math.log(focal / 1400)) < best[0]):
                    best = found[0] + .006 * abs(math.log(focal / 1400)), horizon, focal, found
    away = np.geomspace(.02, 12, 30) * tall
    look(top - away, (1000, 1400, 2000))
    if best is None:
        return None
    around = top - best[1]
    look(top - around * np.linspace(.8, 1.25, 11), (best[2] * .85, best[2], best[2] * 1.18))
    _, horizon, focal, (cost, half, depth, c) = best
    down = center[:, 1] - horizon
    if cost > .07 or down.max() < 1.25 * down.min():
        return None
    return horizon, depth, math.degrees(math.atan2(h / 2 - horizon, focal)), half, cost


def _plant(center, left, right, ok, stand, size):
    """가장자리 두 줄에서 같은 거리에 있는 땅 위의 가운데 길 → 화면 자리. 화면에서 잰 가운데(center)는 굽이에서 한쪽으로 쏠린다.
    땅에서 다듬다가 화면에서 터무니없는 자리로 튄 점은 뺀다(번호들도 돌려준다)."""
    horizon, depth, _, half, _ = stand
    a, b = (np.stack([(p[:, 0] - size[1] / 2), np.full(len(p), depth)], 1) / (p[:, 1] - horizon)[:, None] for p in (left, right))
    c, weight = (a + b) / 2, np.where(ok, 1., .05)
    c = _soften(np.where(np.isfinite(c), c, 0), np.where(ok, 1., 1e-6), 2.)
    seen = [np.convolve(np.isfinite(p[:, 0]), np.ones(3), "same") > 0 for p in (left, right)]
    for turn in range(5):
        t = np.gradient(_soften(c, weight, 1.5), axis=0)
        t /= np.maximum(np.hypot(*t.T), 1e-12)[:, None]
        with np.errstate(all="ignore"):
            one, two = _beside(a, c, t), _beside(b, c, t)
        has = [np.isfinite(m) & (np.abs(np.abs(m) / half - 1) < .5) & s for m, s in zip((one, two), seen)]
        good = has[0] & has[1] & (np.abs(np.abs(one - two) / 2 / half - 1) < .2)
        shift, much = np.where(good, (one + two) / 2, 0), np.where(good, 1., .02)
        if good.any():  # 한쪽만 보이는 곳은 거기서 반너비만큼 안쪽이 가운데다
            sign = np.sign(np.median((one - two)[good]))
            for m, h, other, way in ((one, has[0], has[1], sign), (two, has[1], has[0], -sign)):
                lone = h & ~other
                shift, much = np.where(lone, np.nan_to_num(m) - way * half, shift), np.where(lone, .5, much)
        weight = much
        c = _soften(c + np.stack([t[:, 1], -t[:, 0]], 1) * shift[:, None], weight, 1. if turn < 4 else 1.6)
    down, was = depth / np.maximum(c[:, 1], 1e-9), center[:, 1] - horizon
    good = np.flatnonzero((c[:, 1] > 0) & (down > .5 * was) & (down < 2 * was))
    return np.stack([size[1] / 2 + c[good, 0] * down[good], horizon + down[good]], 1), good


def _forward(line, step):
    """양 끝에서 다듬다가 되돌아간 점을 뺀 번호들: 한가운데에서 양쪽으로 늘 step 넘게 앞으로 가는 점만."""
    begin, out = len(line) // 2, [len(line) // 2]
    t = _unit(line[min(begin + 3, len(line) - 1)] - line[max(begin - 3, 0)])
    for way in (1, -1):
        last, ahead = begin, t * way
        for i in range(begin + way, len(line) if way > 0 else -1, way):
            gone = line[i] - line[last]
            if gone @ ahead > max(step, .5 * np.hypot(*gone)):
                ahead, last = _unit(.5 * ahead + .5 * _unit(gone)), i
                out.append(i)
    return np.sort(out)


def _build(eye, ground, center, wide, left, right, ok, open_):
    """잰 가장자리 → (Strip, 땅에서 잰 너비의 고르지 않은 정도). 말이 안 되는 길이면 Strip이 None."""
    h, w = size = eye.h, eye.w
    stand = _stand(center, left, right, ok, size)
    ends = []  # 화면 밖까지 곧게 잇는 점: (처음 쪽, 끝 쪽)
    if stand:
        horizon, depth, tilt, half, _ = stand
        middle, (center, sane) = w / 2, _plant(center, left, right, ok, stand, size)
        if len(center) < 8:
            return None, 0.
        wide, both = wide[sane], ok[sane]
        keep = _forward(np.stack([center[:, 0] - middle, np.full(len(center), depth)], 1) / (center[:, 1] - horizon)[:, None], .05 * half)
        center, wide, both = center[keep], wide[keep], np.flatnonzero(both[keep])
        # 가까운(넓은) 쪽 끝에서 가장자리를 한쪽만 본 점은 버리고 늘인다. 그 가운데는 짐작이라, 몇 px 차이가 화면 밖에서는 수백 px이 된다
        if len(both) >= 8:
            cut = slice(None, both[-1] + 1) if wide[-1] >= wide[0] else slice(both[0], None)
            center, wide = center[cut], wide[cut]
        to = lambda p: np.array([(p[0] - middle) / (p[1] - horizon), depth / (p[1] - horizon)])  # noqa: E731
        for first in (True, False):
            i, j = (0, min(8, len(center) - 1)) if first else (-1, max(-9, -len(center)))
            here, way = to(center[i]), _unit(to(center[i]) - to(center[j]))
            more = []
            for far in np.geomspace(.5, 24, 9) * half:
                p = here + way * far
                if p[1] <= 1e-6:
                    break
                down = depth / p[1]
                if not .5 * (center[i][1] - horizon) < down < 4 * (h - horizon):
                    break
                more.append((middle + p[0] * down, horizon + down, wide[i] * down / (center[i][1] - horizon)))
            ends.append(more)
    else:
        slope = np.gradient(wide, np.r_[0, np.cumsum(np.hypot(*np.diff(center, axis=0).T))])
        for first in (True, False):
            i, j = (0, min(8, len(center) - 1)) if first else (-1, max(-9, -len(center)))
            way, rate = _unit(center[i] - center[j]), (-1 if first else 1) * float(np.median(slope[:8] if first else slope[-8:]))
            if wide.max() < 1.3 * wide.min():
                rate = 0.
            ends.append([(*(center[i] + way * far), max(wide[i] + rate * far, .3 * wide[i])) for far in np.geomspace(.5, 12, 7) * wide[i]])
    pick = np.unique(np.round(np.linspace(0, len(center) - 1, min(40, len(center)))).astype(int))
    points = [*ends[0][::-1], *((*center[i], wide[i]) for i in pick), *ends[1]]
    where, width = np.array([p[:2] for p in points]), np.array([p[2] for p in points])
    if len(pick) < 4 or not np.isfinite(where).all() or np.abs(where).max() > 60 * max(w, h):
        return None, 0.
    if stand:
        path = Ground(where, width, w / 2, horizon, depth, tilt, half)
        line = path.s
    else:
        path = Flat(where, width, bool(wide.max() > 1.4 * wide.min()))
        line = path.u
    first, last = (int(((path.o[:, :2] - center[i]) ** 2).sum(1).argmin()) for i in (0, -1))
    # 화면 끝까지 잰 쪽은 그 너머로 나가도 된다. 가까운 쪽은 길이 넓어 가장자리가 화면 밖에 있을 뿐이니 곧게 이은 것을 믿는다
    rim = .04 * min(w, h)
    near = lambda p: not (rim < p[0] < w - rim and rim < p[1] < h - rim)  # noqa: E731
    wider = [wide[i] > 1.2 * wide[-1 - i] for i in (0, -1)]
    known = (-math.inf if near(center[0]) or open_[0] or wider[0] else float(line[first]),
             math.inf if near(center[-1]) or open_[1] or wider[1] else float(line[last]))
    return Strip(path, known, eye, ground), stand[4] if stand else .07 if path.oblique else .02


def _stations(path, size):
    """길을 따라 고르게 놓은 (가운데, 너비). 화면 안과 그 바로 밖까지."""
    u = np.arange(0, path.length, PACE)
    x, y, w = (np.interp(u, path.u, path.o[:, j]) for j in range(3))
    keep = (x > -.3 * w) & (x < size[1] + .3 * w) & (y > -.3 * w) & (y < size[0] + .3 * w) & (w > SMALL)
    return np.stack([x, y], 1)[keep], w[keep]


def trace(image, path, boxes):
    """그림에서 물체들이 선 도로를 찾는다. path는 적힌 길(앞뒤 방향을 아는 데만 쓴다). 믿을 수 없으면 path가 None인 Strip."""
    eye = _Eye(image, boxes)
    best = None
    order = sorted(boxes, key=lambda b: (b[0] < 2 or b[2] > eye.w - 2 or b[3] > eye.h - 2, -(b[2] - b[0]) * (b[3] - b[1])))
    tried = []
    for second, box in [(k, b) for k in (False, True) for b in order[:5]]:
        if second and best and best[2] > .7 * len(boxes):  # 가장 흔한 둘레색으로 찾았다
            break
        for center, t, wide, rate, ground in _starts(eye, path, box, second):
            # 앞서 따라가 본 길의 가운데에서 다시 시작하는 것은 건너뛴다
            if any((np.hypot(*(line - center).T) < .2 * wide).any() for line in tried):
                continue
            (back, before), (front, after) = (_march(eye, center, t, wide, rate, ground, way) for way in (-1, 1))
            spots = [*back[::-1], (center, wide), *front]
            tried.append(np.array([c for c, _ in spots]))
            found = _refine(eye, np.array([c for c, _ in spots]), np.array([w for _, w in spots]), ground, (before, after))
            if found is None or found[4].mean() < .4:
                continue
            strip, error = _build(eye, ground, *found)
            if strip is None:
                continue
            again = _refine(eye, *_stations(strip.path, (eye.h, eye.w)), ground)  # 찾은 길을 따라 한 번 더 재서 다듬는다
            if again is not None and again[4].mean() >= found[4].mean() - .1:
                finer, better = _build(eye, ground, *again)
                if finer is not None and better <= error + .005:
                    strip, error, found = finer, better, again
            # 물체들이 이 길 위에 서 있어야 한다(엉뚱한 바닥을 따라간 것이 아니다)
            on = sum(abs(seat(strip.path, foot(b))[1]) < 1.05 for b in boxes) * strip.prove(boxes)
            score = on + min(found[4].sum() / 200, .4) + .5 * (1 - min(error / .07, 1))
            if on and (best is None or score > best[0]):
                best = score, strip, on
        if best and best[0] > len(boxes) + .5:
            break
    if best is None or best[2] <= .7 * len(boxes):
        floors = [m for m in (_floor(eye, b) for b in boxes) if m is not None]
        return Strip(None, (0, 0), eye, np.median(floors, axis=0) if floors else None)
    return best[1]


# ---- 물체를 길에 태우기
def foot(box):
    """물체가 바닥에 닿는 자리(상자 아래쪽 가운데)."""
    x0, y0, x1, y1 = box
    return (x0 + x1) / 2, y1 - .05 * (y1 - y0)


def seat(path, point):
    return path.seat(*point) if isinstance(path, Ground) else path.project(*point)


def near(path, it):
    """물체가 얼마나 가까운가(클수록 가까움)."""
    return path.spot(*seat(path, foot(it["bounds"])))[2] if isinstance(path, Ground) else path.at(path.project(*it["center"])[0])[2]


def lean(path, a, a0, turn):
    """길이 a0에서 a로 굽을 때 물체 그림을 돌릴 각도. 위에서 볼수록 그대로, 낮게 볼수록 조금만."""
    bend = (a - a0 + math.pi) % (2 * math.pi) - math.pi
    if not getattr(path, "oblique", False):
        return (a - a0) if turn else 0.
    much = float(geom.smooth(20, 70, path.tilt)) if isinstance(path, Ground) else .15
    return bend * much if turn and much > .8 else max(min(bend * much, .2), -.2)


def ride(path, it, turn):
    """물체 하나를 길에 태운다 → 간 거리(반너비의 배수) → (가운데 x, y, 배율, 회전)."""
    cx, cy = it["center"]
    if not getattr(path, "oblique", False):
        u, v = path.project(cx, cy)
        x0, y0, w0, a0 = path.at(u)
        back = (x0 - math.sin(a0) * v * w0, y0 + math.cos(a0) * v * w0)  # 투영 오차만큼 되돌림

        def go(far):
            x, y, w, a = path.at(u + far)
            px, py = x - math.sin(a) * v * w, y + math.cos(a) * v * w
            return px + cx - back[0], py + cy - back[1], w / w0, lean(path, a, a0, turn)
        return go
    # 비스듬히 본 길에서는 물체의 키만큼 가운데가 바닥에서 떠 있다: 바닥에 닿는 자리를 태우고 가운데는 거기서 잰다
    fx, fy = foot(it["bounds"])
    u, v = seat(path, (fx, fy))

    def spot(far):
        if isinstance(path, Ground):
            return path.spot(u + far * path.pace, v)
        x, y, w, a = path.at(u + far)
        return x - math.sin(a) * v * w, y + math.cos(a) * v * w, w, a
    x0, y0, w0, a0 = spot(0)

    def go(far):
        x, y, w, a = spot(far)
        size, turned = w / w0, lean(path, a, a0, turn)
        dx, dy, cos, sin = (cx - fx) * size, (cy - fy) * size, math.cos(turned), math.sin(turned)
        return x + (fx - x0) * size + cos * dx - sin * dy, y + (fy - y0) * size + sin * dx + cos * dy, size, turned
    return go


def reach(it, effect):
    """장면의 처음과 끝에 원래 자리에서 가 있을 거리(반너비의 배수, 부호는 길의 방향)."""
    far = it["dir"] * effect["distance"] * 2 * effect["speed"]
    return -far * it["pass"], far * (1 - it["pass"])


def _wheels(it, placed, flat, out=.75):
    """옮긴 물체가 바닥에 닿는 두 자리. out: 가운데에서 바퀴까지(상자 너비 반의 배수)."""
    x, y, size, turned = placed
    x0, y0, x1, y1 = it["bounds"]
    cx, cy = it["center"]
    if flat:  # 위에서 본 물체는 몸통 가운데의 양옆
        cos, sin = math.cos(it["angle"]), math.sin(it["angle"])
        spots = [(-sin * it["across"] * k, cos * it["across"] * k) for k in (-.8, .8)]
    else:
        low = foot(it["bounds"])[1] - cy
        spots = [((x0 + x1) / 2 - cx + k * (x1 - x0) / 2, low) for k in (-out, out)]
    cos, sin = math.cos(turned), math.sin(turned)
    return [(x + size * (cos * dx - sin * dy), y + size * (sin * dx + cos * dy)) for dx, dy in spots]


def follow(strip, path, it, effect, count=33):
    """물체가 적은 거리를 가는 동안 [(간 거리, 두 바퀴의 가운데 자리, 옆자리, 배율, 가장자리를 잰 곳인가)]. 화면 밖은 뺀다."""
    go, flat, out = ride(path, it, effect["turn"]), not strip.path.oblique, []
    for far in np.linspace(*reach(it, effect), count):
        placed = go(far)
        spots = _wheels(it, placed, flat)
        x, y = np.mean(spots, axis=0)
        if 0 <= x < strip.w and 0 <= y < strip.h:
            seats = np.array([seat(strip.path, p) for p in spots])
            out.append((far, (x, y), seats[:, 1].mean(), placed[2], strip.beyond(seats[:, 0].mean()) <= .1))
    return out


def _settled(strip, path, items, effect):
    """적힌 길로 가도 차선을 지키고 크기가 원근과 맞는가."""
    for it in items:
        rows = follow(strip, path, it, effect)
        known = [row for row in rows if row[4]]
        if strip.path.oblique and len(known) < .5 * len(rows):  # 가장자리를 못 잰 멀리에서는 곧은지 모른다
            return False
        if any(abs(side - np.mean(_seats(strip, it))) > DRIFT for _, _, side, _, _ in known):
            return False
        if strip.path.oblique:  # 같은 자리까지 갔을 때의 크기를 견준다
            true, u0 = ride(strip.path, it, effect["turn"]), strip.stand(it)
            for far, spot, _, size, sure in (rows[:1] + rows[-1:]):
                fits = true((seat(strip.path, spot)[0] - u0) / getattr(strip.path, "pace", 1.))[2]
                if sure and abs(size / max(fits, 1e-3) - 1) > DRIFT:
                    return False
    return True


def _seats(strip, it):
    """원래 자리에서 바닥에 닿는 두 자리의 옆자리."""
    if strip.path is None:
        return [0., 0.]
    flat = not strip.path.oblique
    return [seat(strip.path, p)[1] for p in _wheels(it, (*it["center"], 1., 0.), flat)]


def _winds(strip, items, effect):
    """물체들이 가는 동안 길이 굽는가(비스듬히 본 길만): 간 길이 곧은 줄에서 길 반너비의 1/4 넘게 벗어난다."""
    path = strip.path
    if not path.oblique:
        return False
    for it in items:
        far = np.linspace(*reach(it, effect), 17)
        if isinstance(path, Ground):  # 땅 위에서 본다. 가장자리를 잰 데까지만
            u = np.clip(strip.stand(it) + path.pace * far, max(strip.known[0], 0), min(strip.known[1], path.s[-1]))
            spots, wide = np.stack([np.interp(u, path.s, path.c[:, j]) for j in (0, 1)], 1), path.half
        else:
            go = ride(path, it, False)
            spots, wide = np.array([go(f)[:2] for f in far]), path.at(strip.stand(it))[2]
        chord = spots[-1] - spots[0]
        if np.abs((spots - spots[0]) @ _side(_unit(chord))).max() > .25 * wide:
            return True
    return False


def _abreast(path):
    """화면과 나란히 곧게 가는 길인가(옆에서 본 움직임). 도로 띠를 따라가니 벗어날 길이 없다. 위에서 본 길은 turn이 true라 여기 오지 않는다."""
    o = path.o
    dx, dy = np.ptp(o[:, :2], axis=0)
    return bool(dy < .15 * dx and o[:, 2].max() < AWAY * o[:, 2].min())


def steer(canvas, path, effect, items):
    """적힌 길(travel_path까지 거친 것)과 물체들 → (쓸 길, 찾은 도로 또는 FREE(찾지 않음), 알릴 말 또는 '')."""
    road = effect.get("road")
    if road is False or road is None and not effect["turn"] and _abreast(path):  # 도로라고 적었으면 곧게 적은 길도 믿지 않고 찾아본다
        return path, FREE, ""
    strip = trace(canvas.image, path, [it["bounds"] for it in items])
    strip.away, strip.road = bool(path.o[:, 2].max() >= AWAY * path.o[:, 2].min()), bool(road)
    if strip.path is None:
        return path, strip, ""
    if isinstance(strip.path, Ground):
        strip.path.match([foot(it["bounds"]) for it in items])
    if not _winds(strip, items, effect) and _settled(strip, path, items, effect):
        return path, strip, ""
    return strip.path, strip, "적힌 길이 그림의 도로와 달라 도로에 맞춤"


def _sideways(path, it):
    """적힌 길이 물체가 선 자리에서 화면의 위아래보다 옆으로 가는가."""
    turned = path.at(path.project(*foot(it["bounds"]))[0])[3]
    return abs(math.cos(turned)) > abs(math.sin(turned))


def _clear(strip, path, it, effect, whole, limit, floor=None):
    """원래 자리에서 whole까지 가는 길 가운데 도로 안인 몫(0~limit). floor: 바닥색을 이것으로 보고 잰다."""
    go, steps, found = ride(path, it, effect["turn"]), 32, strip.path is not None
    flat = found and not strip.path.oblique
    if found:
        room = max(1 + EDGE, max(abs(v) for v in _seats(strip, it)) + EDGE)  # 처음부터 갓길에 걸친 것은 그만큼까지
        at0 = strip.path.heading(seat(strip.path, it["center"] if flat else foot(it["bounds"]))[0])
        stiff = not flat and (strip.path.tilt < 60 or not effect["turn"])
        ahead = LEAP if path is strip.path else math.inf  # 적힌 길을 그대로 쓰는 곧은 길은 끝까지 곧다고 본다
        # 화면을 비스듬히 가로지르는 차는 상자의 한 모서리가 차 밖, 도로 밖에 놓인다: 거기 색은 처음부터 바닥색이 아니다. 다른 쪽으로 본다
        inside = [abs(v) <= 1 for v in _seats(strip, it)] if path is strip.path and not flat else [True]
    (x0, _, x1, _), (_, y0, _, y1) = it["bounds"], _around(it["bounds"])
    ground = strip.ground
    # 양옆의 색이 갈리면 어느 쪽이 도로인지 모른다: 어느 쪽이 도로여도 벗어나지 않는 데까지만.
    # 멀어지거나 다가오는 길을 위아래로 가면 양옆은 차선 밖이라 바깥 차로에서는 갈리는 것이 당연하다. 가로로 갈 때만(양옆이 곧 앞뒤) 본다
    if not found and floor is None and (not strip.away or _sideways(path, it)) and (sides := strip.split(it)):
        return min(_clear(strip, path, it, effect, whole, limit, one) for one in sides)
    if not found and strip.away and strip.strange(it):  # 선 자리부터 바닥색이 아니면 바닥색을 잘못 안 것이다
        ground = None
    elif not found and not strip.away:  # 줄이지 않고 보내니 딛고 선 바닥색부터 바로 안다
        ground = strip.stands(it)  # 모르면 None: 둘레에서 잘못 뽑힌 색으로 세우지 않는다
    ground = ground if floor is None else floor
    sure, wrong = 0, 0
    for n in range(1, steps + 1):
        placed = go(n / steps * limit * whole)
        spots = _wheels(it, placed, flat, .75 if found else 1.)  # 도로를 모르면 여유를 둔다
        if all(not (0 <= px < strip.w and 0 <= py < strip.h) for px, py in spots):
            return limit
        if found:
            seats = [seat(strip.path, p) for p in spots]
            u = (seats[0][0] + seats[1][0]) / 2
            if (max(abs(v) for _, v in seats) > room or stiff and abs(strip.path.heading(u) - at0) > BEND
                    or strip.beyond(u) > ahead or not strip.sound[0] <= u <= strip.sound[1]):
                return (n - 1) / steps * limit
        if found and any(inside) and not all(inside):
            spots = [p for p, on in zip(spots, inside) if on]
        paved = strip.paved(it, spots, placed[2], ground)
        wrong = wrong + 1 if paved is False else 0
        if wrong == 2:  # 얼룩 하나는 넘어간다. 가려서 모르던 데부터 이미 벗어났을 수 있어 확실한 데까지 물러난다
            return sure / steps * limit
        still = sure == n - 1 and all(x0 - 2 < px < x1 + 2 and y0 < py < y1 for px, py in spots)  # 아직 제자리: 선 자리가 도로면 여기도 도로다
        sure = n if paved or still else sure
    return limit  # 가려서 끝내 못 본 곳(앞차가 서 있는 자리)은 막힌 것이 아니다


def leash(strip, path, items, effect):
    """물체마다 장면 처음과 끝에 가 있을 거리(처음, 끝. 0, 0이면 세워 둠)와 알릴 말들. 장면 내내 바닥에 닿는 자리가 도로 안인 데까지만 보낸다.
    앞이 막히면 그만큼 뒤에서 오게(또는 거꾸로) 구간을 옮기고, 그래도 모자라면 거리를 줄인다."""
    if strip == BROKEN:
        return [tuple(UNSURE * far for far in reach(it, effect)) for it in items], []
    if strip == FREE or strip.path is None and not (strip.away or strip.road):  # 벗어날 길이 없거나, 위에서 본 것인데 도로를 못 찾음: 적은 만큼
        return [reach(it, effect) for it in items], []
    lost = strip.path is None
    # 땅을 못 찾은 비스듬한 길도 믿음이 덜하다
    limit = UNSURE if strip.away and (lost or strip.path.oblique and not isinstance(strip.path, Ground)) else 1.
    # 너비가 고른데 도로라고 적힌 것은 줄이지 않고 바닥색만 본다(반으로 하면 옆모습이 다시 줄어든다). 양옆이 다 보이는데 색이 갈리면 어느 쪽이 도로인지 모른다
    if lost and any(strip.split(it) for it in items):
        limit = UNSURE
    full = [it["dir"] * effect["distance"] * 2 * effect["speed"] for it in items]
    free = [[_clear(strip, path, it, effect, way * far, limit) for way in (-1, 1)] for it, far in zip(items, full)]
    # 도로를 모르면 줄도 모른다: 같은 쪽으로 가는 것은 모두 한 줄로 본다
    sides = [(0., 1.) if lost else (float(np.mean(rest)), abs(rest[1] - rest[0]) / 2) for rest in (_seats(strip, it) for it in items)]
    beside = lambda i, j: abs(sides[i][0] - sides[j][0]) < sides[i][1] + sides[j][1]  # noqa: E731
    # 굽은 길에서 가장자리를 잰 데 바깥에 선 것은 차선을 알 수 없다: 세워 둔다
    held = {i for i, it in enumerate(items) if path is strip.path and strip.outside(it) > LEAP}
    vague = set(held)
    for _ in items:
        out, alone = _spans(strip, path, items, full, free, held, vague, beside, limit)
        more = {i for i, much in enumerate(alone) if much < STUCK} - held
        if lost or not more:
            break
        held |= more  # 갈 곳이 없어 선 것도 다른 것에게는 막힌 자리다
    notes = ["도로를 알아보지 못해 " + ("거리를 줄임" if limit < 1 else "적은 거리로 보내며 바닥색만 확인함")] if lost else []
    cut, still = sum(0 < a + b < .99 * limit for a, b in out), sum(a + b == 0 for a, b in out)
    if cut or limit < 1 and not lost:
        notes.append(f"도로를 벗어나기 전까지만 가게 {cut or len(items) - still}개의 거리를 줄임")
    if still:
        notes.append(f"도로 안에서 갈 곳이 없어 {still}개를 세워 둠")
    return [(-a * far, b * far) for (a, b), far in zip(out, full)], notes


def _spans(strip, path, items, full, free, held, vague, beside, limit):
    """물체마다 (뒤로, 앞으로) 갈 몫과, 저 혼자라면 갈 몫. held는 세워 둔 것, vague는 그 가운데 어느 차선인지 모르는 것."""
    room = [[0., 0.] if i in held else list(way) for i, way in enumerate(free)]
    for i in held:
        for j, it in enumerate(items):
            if j not in held and (beside(i, j) or i in vague and it["dir"] == items[i]["dir"]):
                apart = (strip.stand(items[i]) - strip.stand(it)) * it["dir"]
                far = max(abs(apart) - 1.2, 0) / max(abs(full[j]) * getattr(path, "pace", 1.), 1e-6)
                room[j][int(apart > 0)] = min(room[j][int(apart > 0)], far)
    # 같은 줄에서 같은 쪽으로 가는 것끼리는 간격이 그대로여야 앞차를 들이받지 않는다
    line = [[j for j, b in enumerate(items) if i == j or not {i, j} & held and a["dir"] == b["dir"] and beside(i, j)] for i, a in enumerate(items)]
    for _ in items:
        line = [sorted({k for j in some for k in line[j]}) for some in line]
    def fit(it, some):
        back, front = (min(room[j][k] for j in some) for k in (0, 1))
        here = it["pass"]
        a, b = min(back, here * limit), min(front, (1 - here) * limit)
        if 0 < here < 1:  # 화면 끝에 잘린 물체(0, 1)는 잘린 쪽이 드러나 옮기지 않는다
            a = min(back, limit - b)
            b = min(front, limit - a)
        return a, b
    out = [fit(it, some) for some, it in zip(line, items)]
    much = [min(sum(out[j]) for j in some) for some in line]
    return [(a * k / max(a + b, 1e-9), b * k / max(a + b, 1e-9)) if k >= STUCK else (0., 0.) for (a, b), k in zip(out, much)], [sum(fit(it, [i])) for i, it in enumerate(items)]
