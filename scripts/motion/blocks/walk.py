"""걸음: 길을 정하고(장애물을 비켜), 간 거리로 발 디딤을 셈한다. 디딘 발은 땅에 박혀 있고 몸이 그 위를 지나가므로 미끄러지지 않는다."""

from dataclasses import dataclass
import math

import numpy as np

from .solid import ease, heading, wrap

STEP = 1 / 120  # 길을 재는 시간 간격(초)
TURN_RATE, TURN_MOST = 3.4, 7.0  # 제자리에서 도는 빠르기와, 시간이 모자라도 넘지 않는 빠르기(라디안/초)
SHUFFLE, BACK = .55, 1.1  # 이보다 가까우면(크기 1에서 m) 몸을 돌리지 않고 옆걸음·뒷걸음, 많이 돌아야 하면 BACK까지도


def push_out(points, blocks, room):
    """점들을 막힌 네모들 밖으로. blocks: (가운데 x·z, 각도, 반 길이 x·z(제 방향))."""
    out = points.copy()
    for (cx, cz, yaw, hx, hz) in blocks:
        c, s = math.cos(yaw), math.sin(yaw)
        d = out - (cx, cz)
        u, v = d[:, 0] * c - d[:, 1] * s, d[:, 0] * s + d[:, 1] * c
        inside = (np.abs(u) < hx + room) & (np.abs(v) < hz + room)
        du, dv = hx + room - np.abs(u), hz + room - np.abs(v)
        side = inside & (du < dv)
        u = np.where(side, np.where(u < 0, -1, 1) * (hx + room), u)
        v = np.where(inside & ~side, np.where(v < 0, -1, 1) * (hz + room), v)
        out = np.stack([cx + u * c + v * s, cz - u * s + v * c], 1)
    return out


def route(start, goal, via, blocks, room, roam):
    """시작 → 거쳐 갈 곳 → 끝을 부드럽게 잇고 막힌 곳을 비켜 가는 길(점 81개)."""
    stops = [np.asarray(p, float) for p in (start, *via, goal)]
    lengths = np.cumsum([0, *(np.linalg.norm(b - a) for a, b in zip(stops, stops[1:]))])
    if lengths[-1] < 1e-6:
        return np.repeat(stops[0][None], 2, 0)
    at = np.linspace(0, lengths[-1], 81)
    line = np.stack([np.interp(at, lengths, [p[k] for p in stops]) for k in (0, 1)], 1)
    if len(stops) == 2:
        # 옆으로 살짝 휘어 막대처럼 곧지 않게
        d = stops[1] - stops[0]
        side = np.array([-d[1], d[0]]) * (.07 if d[0] * stops[0][1] < d[1] * stops[0][0] else -.07)
        line = line + np.sin(np.linspace(0, math.pi, 81))[:, None] * side
    held = {0: stops[0], 80: stops[-1], **{int(np.argmin(np.abs(at - lengths[i + 1]))): p for i, p in enumerate(via)}}
    for round_ in range(90):
        smooth = line.copy()
        smooth[1:-1] = (line[:-2] + 2 * line[1:-1] + line[2:]) / 4
        line = push_out(smooth, blocks, room * 1.12) if round_ < 74 else smooth  # 끝에는 모서리에서 꺾인 데를 편다
        line = np.clip(line, (roam[0], roam[1]), (roam[2], roam[3]))
        for i, p in held.items():
            line[i] = p
    return line


@dataclass
class Trip:
    """한 번의 이동. at(t) → 자리 x·z·각도·위상, foot(i, t) → 발의 세계 자리와 뜬 높이."""
    t0: float
    t1: float
    track: np.ndarray  # 시각마다 x, z, 각도, 위상
    steps: list  # 발마다 [(디딘 위상, 뗀 위상, x, z, 각도)]
    lift: float
    run: bool
    speed: float

    def at(self, t):
        i = min(max((t - self.t0) / STEP, 0), len(self.track) - 1.000001)
        k = int(i)
        a, b = self.track[k], self.track[min(k + 1, len(self.track) - 1)]
        return a + (b - a) * (i - k)

    def pace(self, t):
        """지금 얼마나 활발히 걷는가(0~1)."""
        a, b = self.at(t - .04)[3], self.at(t + .04)[3]
        return min((b - a) / .08 / max(self.peak, 1e-6), 1.0)

    def __post_init__(self):
        d = np.diff(self.track[:, 3]) / STEP
        self.peak = float(d.max()) if len(d) else 1.0

    def foot(self, i, t):
        """(x, z, 각도, 바닥에서 뜬 높이, 뜬 정도 0~1)."""
        phase, steps = self.at(t)[3], self.steps[i]
        for (_, off, *a), (on, _, *b) in zip(steps, steps[1:]):
            if phase < on:
                if phase <= off:
                    return (*a, 0.0, 0.0)
                u = (phase - off) / max(on - off, 1e-6)
                k = ease(u)
                return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + wrap(b[2] - a[2]) * k, self.lift * math.sin(math.pi * u), u
        return (*steps[-1][2:], 0.0, 0.0)


def trip(actor, t0, t1, start, goal, via=(), blocks=(), roam=(-9, -9, 9, 9), run=False):
    """start·goal: (x, z, 각도). 시간이 남으면 일찍 닿고, 모자라면 뛰고, 그래도 모자라면 덜 간다. (Trip, 간 비율)."""
    size, room = actor.size, actor.WIDTH * actor.size
    line = route(start[:2], goal[:2], [np.asarray(v, float) for v in via], blocks, room, roam)
    way = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))])
    long, share = float(way[-1]), 1.0
    lead = heading(*(line[min(4, len(line) - 1)] - line[0])) if long > .05 else goal[2]
    tail = heading(*(line[-1] - line[-min(5, len(line))])) if long > .05 else lead
    first, last = abs(wrap(lead - start[2])), abs(wrap(goal[2] - tail))
    before = first / TURN_RATE if first > .7 else 0.0
    after = last / TURN_RATE if last > .25 else 0.0
    direct = wrap(goal[2] - start[2])
    shuffle = long >= .05 and not len(via) and (long < SHUFFLE * size or long < BACK * size and first + last > abs(direct) + 2)
    if shuffle:
        before = after = 0.0
    elif long < .05:
        before, after = max(first / TURN_RATE, .3 if first > .05 else 0), 0.0
    whole = t1 - t0
    walk, most = actor.WALK * size, actor.RUN * size
    if before + after > whole * .55:
        k = whole * .55 / (before + after)
        before, after = before * k, after * k
    rest = max(whole - before - after, STEP)
    need = long / rest * 1.18  # 출발·도착에서 느려지는 몫
    if need > most and after:  # 다 못 갈 길이면 끝에서 돌 시간도 걷는 데 쓰고, 가던 쪽을 본 채 멈춘다
        after, rest = 0.0, max(whole - before, STEP)
        need = long / rest * 1.18
    if need > most:
        share = most / need
        long *= share
        need = most
    if run:
        need = max(need, walk * 1.75)
    need = max(need, walk * .8)
    calm = max(long * 1.18 / need, abs(direct) / TURN_RATE * 1.3 if shuffle else 0)
    rest = min(rest, calm) if long > .05 else STEP
    fast = run or need > walk * 1.45
    stride = actor.STRIDE * size * min(max(math.sqrt(need / walk), .75), 1.75) * (.7 if shuffle else 1)
    times = np.arange(0, before + rest + after + STEP, STEP)
    u = np.clip((times - before) / rest, 0, 1)
    soft = .18
    gone = np.where(u < soft, u * u / (2 * soft), np.where(u > 1 - soft, (1 - soft) - (1 - u) ** 2 / (2 * soft), u - soft / 2)) / (1 - soft) * long
    x, z = (np.interp(gone, way, line[:, k]) for k in (0, 1))
    if long > .05:
        ahead, behind = np.minimum(gone + .09 * size, long), np.maximum(gone - .09 * size, 0)
        dx, dz = (np.interp(ahead, way, line[:, k]) - np.interp(behind, way, line[:, k]) for k in (0, 1))
        yaw = np.unwrap(np.arctan2(-dz, dx))
        yaw += round((lead - yaw[0]) / math.tau) * math.tau
        n = int(.14 / STEP)  # 모퉁이에서 몸이 홱 돌지 않게
        weight = np.exp(-.5 * (np.arange(-3 * n, 3 * n + 1) / n) ** 2)
        yaw = np.convolve(np.pad(yaw, 3 * n, mode="edge"), weight / weight.sum(), "valid")
    else:
        yaw = np.full(len(times), goal[2])
    base = start[2]
    yaw = base + wrap(yaw[0] - base) + (yaw - yaw[0])
    if shuffle:  # 길 쪽으로 돌지 않고, 보던 쪽에서 볼 쪽으로 곧장
        yaw = base + direct * np.array([ease(v) for v in times / max(times[-1], STEP)])
    else:
        # 처음에는 서 있던 쪽에서 길 쪽으로, 끝에는 길 쪽에서 볼 쪽으로 돈다
        turning = before + min(.3, rest * .3)
        k = np.array([ease(v) for v in times / max(turning, STEP)])
        yaw = base + (yaw - base) * k
        closing, left = after + min(.4, rest * .3), wrap(goal[2] - yaw[-1]) if share > .97 else 0.0
        if abs(left) > 2.7 and left * (yaw[-1] - base) > 0:  # 거의 뒤돌 때는 온 쪽으로 되돌아 돈다(한 바퀴가 되지 않게)
            left -= math.copysign(math.tau, left)
        k = np.array([ease(v) for v in (times - (times[-1] - closing)) / max(closing, STEP)])
        yaw = yaw + left * k
    if np.abs(np.diff(yaw)).max(initial=0) > TURN_MOST * STEP:
        for i in range(1, len(yaw)):
            yaw[i] = yaw[i - 1] + min(max(yaw[i] - yaw[i - 1], -TURN_MOST * STEP), TURN_MOST * STEP)
    moved = np.concatenate([[0], np.cumsum(np.hypot(np.diff(x), np.diff(z)) + np.abs(np.diff(yaw)) * .16 * size)])
    track = np.stack([x, z, yaw, moved / stride], 1)
    phases, duty = (actor.RUN_PHASES, .44) if fast else (actor.PHASES, .62)
    end = track[-1, 3]
    steps = []
    for i, offset in enumerate(phases):
        def spot(phase):
            """그 위상일 때 몸이 있던 곳에서 이 발이 서는 자리."""
            px, pz, py = (np.interp(phase, track[:, 3], track[:, j]) for j in range(3))
            fx, _, fz = np.asarray(actor.base("stand")["feet"][i]) * size
            return px + fx * math.cos(py) + fz * math.sin(py), pz - fx * math.sin(py) + fz * math.cos(py), py
        near = duty / 2 + .1
        middles = [n + offset for n in range(-1, int(end) + 3) if near < n + offset < end - near]
        if middles:
            off = min(max(middles[0] + duty / 2 - 1, 0), duty / 2 + .05)
            on = max(min(middles[-1] - duty / 2 + 1, end), end - duty / 2 - .05)
        else:
            off, on = end * .5 * (offset % .5), end * (.6 + .4 * (offset % .5) * 2)
        steps.append([(-1, off, *spot(0)), *((m - duty / 2, m + duty / 2, *spot(m)) for m in middles), (on, 1e9, *spot(end))])
    out = Trip(t0, t0 + float(times[-1]), track, steps, (.075 if not fast else .11) * size * (1 if long > .05 else .5), fast, need)
    return out, share
