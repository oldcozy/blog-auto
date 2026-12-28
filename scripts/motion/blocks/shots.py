"""카메라: "강아지를 온몸, 따라가며" → 시각마다 보는 눈(View). 대상의 실제 크기와 움직임으로 거리를 셈하고, 가려지거나 등을 보이는 쪽은 피한다.

자막 띠(화면 높이 50~65%)를 주인공이 덮지 않게, 얼굴·입·손과 다루는 물건은 그 위(KEY)에 담는다. 서 있는 사람의 다리는 띠 아래까지 내려와도 된다(LEGS).
"""

from dataclasses import dataclass
import math

import numpy as np

from . import tree
from .paint import View
from .solid import bounds, rise

WIDE = 9 / 16
TOP, KEY, LEGS = .085, .487, .69  # 화면 높이의 비율: 위 끝, 자막 띠의 윗선, 다리가 내려와도 되는 데
SIDE = .9  # 화면 너비 가운데 대상이 쓰는 몫
TURN = {"front": 0, "front left": -36, "front right": 36, "left": -72, "right": 72}
RAISE = {"low": 4, "eye": 13, "high": 29, "top": 60}
FOCAL = {"all": 2.2, "full": 2.3, "knee": 2.5, "face": 2.8, "detail": 2.9}
ROOMY = {"all": 1.02, "full": 1.1, "knee": 1.04, "face": 1.12, "detail": 1.25}
NEAREST = .75
GRID = .05  # 대상의 자리를 재는 간격(초)


@dataclass
class Shot:
    t0: float
    t1: float
    times: np.ndarray
    path: np.ndarray  # 시각마다 보는 점
    turn: float
    raise_: float
    far: float
    focal: float
    lens: tuple
    move: str
    swing: float

    def view(self, t):
        u = min(max((t - self.t0) / max(self.t1 - self.t0, 1e-6), 0), 1)
        k = u * .7 + .3 * rise(0, 1, u)
        far = self.far * {"in": 1.13 - .13 * k, "out": 1 + .15 * k, "follow": 1.05 - .05 * k}.get(self.move, 1.0)
        a = math.radians(self.turn + (self.swing * (k - .5) if self.move == "orbit" else 0))
        e = math.radians(self.raise_)
        aim = np.array([np.interp(t, self.times, self.path[:, i]) for i in range(3)])
        return View.toward(aim + far * np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)]), aim, self.focal, self.lens)


class Camera:
    def __init__(self, show):
        self.show, self.warnings = show, []
        plan = show.scene["camera"]
        ends = [s["start"] * show.seconds for s in plan[1:]] + [show.seconds]
        self.shots = [self._solve(i, shot, shot["start"] * show.seconds, end) for i, (shot, end) in enumerate(zip(plan, ends)) if end - shot["start"] * show.seconds > .05]

    def view(self, t):
        now = self.shots[0]
        for shot in self.shots:
            if t >= shot.t0 - 1e-6:
                now = shot
        return now.view(t)

    # ---- 대상
    def _handled(self, name, t):
        """그 인물이 지금 다루거나 든 물건."""
        show, out = self.show, set()
        if name in show.roles:
            for do, t0, t1, more in show.roles[name].overlays:
                if "what" in more and t0 - .1 <= t <= t1 + .1:
                    out.add(more["what"])
            out |= {n for n in show.items if show._holder(n, t) == name}
        return out

    def _points(self, shot, t):
        """찍을 것의 점들과, 다리(자막 띠 아래로 내려와도 되는 것)인지."""
        show, size = self.show, shot["size"]
        kit = show.kit(t, static=False)
        rows, owners, parts = kit.array(), np.array(kit.owners), np.array(kit.parts)
        points, legs = [], []

        def add(chosen, leg=False):
            low, high = bounds(chosen)
            low, high = low.min(0), high.max(0)
            points.extend([(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])])
            legs.extend([leg] * 8)
        for name in shot["look"]:
            if name in show.items:
                if name in show.live:
                    add(rows[owners == name])
                else:
                    own = show.static
                    add(np.array([r for r, o in zip(own.rows, own.owners) if o == name]))
                continue
            mine, beast = owners == name, show.roles[name].beast
            if size == "face":
                add(rows[mine & (parts == "head")])
                continue
            held = [n for n in self._handled(name, t)]
            if size == "detail":
                add(rows[mine & (parts == ("head" if beast or not held else "arm"))])
            elif beast:
                add(rows[mine] if size != "knee" else rows[mine & (parts == "head")])
                if size == "knee":
                    add(rows[mine & (parts == "body")], True)
            else:
                add(rows[mine & (parts != "leg")])
                if size != "knee":
                    add(rows[mine & (parts == "leg")], True)
            for other in held:
                if other in show.live:
                    add(rows[owners == other])
        return np.array(points), np.array(legs)

    # ---- 자리 잡기
    def _solve(self, index, shot, t0, t1):
        times = np.arange(t0, t1 + GRID, GRID)
        seen = [(t, *self._points(shot, t)) for t in np.linspace(t0, t1, max(9, int((t1 - t0) / .4)))]
        at = np.array([t for t, _, _ in seen])
        spots = np.array([(p.min(0) + p.max(0)) / 2 for _, p, _ in seen])  # 때마다 찍을 것의 가운데
        close = shot["size"] in ("face", "detail")
        if not close:  # 온몸은 위아래로 따라다니지 않는다(뛸 때 화면이 출렁이지 않게)
            spots[:, 1] = spots[:, 1].mean()
        roam = float(np.linalg.norm(spots.max(0) - spots.min(0)))
        move = shot["move"]
        if roam > (.08 if close else .35) and move != "still":
            way, n = np.stack([np.interp(times, at, spots[:, i]) for i in range(3)], 1), int((.18 if close else .35) / GRID)
            pad = np.pad(way, ((3 * n, 3 * n), (0, 0)), mode="edge")
            weight = np.exp(-.5 * (np.arange(-3 * n, 3 * n + 1) / n) ** 2)
            way = np.stack([np.convolve(pad[:, i], weight / weight.sum(), "valid") for i in range(3)], 1)
        else:
            way = np.repeat(((spots.min(0) + spots.max(0)) / 2)[None], len(times), 0)
        near = np.concatenate([p - [np.interp(t, times, way[:, i]) for i in range(3)] for t, p, _ in seen])
        legs = np.concatenate([g for _, _, g in seen])
        middle = (near.min(0) + near.max(0)) / 2
        lean = 9 if shot["size"] in ("face", "detail") and shot["height"] == "eye" else RAISE[shot["height"]]
        auto = shot["from"] == "auto"
        best = None
        for off in ((0, 18, -18, 36, -36, 54, -54) if auto else (0, 12, -12, 24, -24)):
            for up in (0, 9, 20):
                turn, raise_ = TURN.get(shot["from"], 0) + off, min(lean + up, 80)
                made = self._fit(near, legs, middle, turn, raise_, shot["size"])
                if made is None:
                    continue
                far, lens, focal = made
                trial = Shot(t0, t1, times, way + middle, turn, raise_, far, focal, lens, move,
                             22.0 if roam < 1 else 14.0)
                bad = self._trouble(shot, trial, seen) + abs(off) * (.006 if auto else .012) + up * .008 + far * (.13 if auto else .05)
                if best is None or bad < best[0]:
                    best = bad, trial
        if best[0] - best[1].far * .13 > 2.0:
            self.warnings.append(f"camera[{index}]: 찍을 것이 무언가에 가려질 수 있어요. from이나 자리를 바꿔 주세요")
        return best[1]

    def _fit(self, near, legs, middle, turn, raise_, size):
        """모두 담기는 가장 가까운 거리. (거리, 화면 옮김, 초점 거리)."""
        focal, a, e = FOCAL[size], math.radians(turn), math.radians(raise_)
        way = np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)])

        def lens(far):
            view = View.toward(middle + way * far, middle, focal)
            spot, z = view.spot(near)
            if z.min() < .25:
                return None
            x, y = (spot[:, 0] - .5) * 2 * WIDE, (.5 - spot[:, 1]) * 2
            if (x.max() - x.min()) / 2 > WIDE * SIDE:
                return None
            most, key = 1 - 2 * TOP - y.max(), 1 - 2 * KEY - y[~legs].min()
            least = max(key, 1 - 2 * LEGS - y[legs].min()) if legs.any() else key
            return None if least > most else (-(x.max() + x.min()) / 2, least + (most - least) * .14)  # 자막 바로 위에 앉혀 아래의 빈 바닥을 줄인다

        low, high = .3, 30.0
        if lens(high) is None:
            return None
        for _ in range(24):
            mid = (low + high) / 2
            low, high = (low, mid) if lens(mid) else (mid, high)
        far = max(high * ROOMY[size], NEAREST)
        return far, lens(far) or lens(high), focal

    def _trouble(self, shot, trial, seen):
        """이 자리가 얼마나 나쁜가: 가려짐, 등만 보임, 방 밖."""
        show, bad = self.show, 0.0
        left, right, front, top = show.stage.limit
        for t, points, legs in (seen[0], seen[len(seen) // 2], seen[-1]):
            view = trial.view(t)
            x, y, z = view.eye
            bad += 1.5 * (max(left - x, 0) + max(x - right, 0) + max(z - front, 0) + max(y - top, 0) + max(.12 - y, 0) * 4) / 3
            kit = show.kit(t)
            rows, owners = kit.array(), np.array(kit.owners)
            mine = set(shot["look"]) | {h for n in shot["look"] for h in self._handled(n, t)}
            others = rows[~np.isin(owners, list(mine))]
            low, high = bounds(others)
            solid = others[:, 15] < 8
            bad += 4.0 * bool((solid & (low - .12 < view.eye).all(1) & (high + .12 > view.eye).all(1)).any())
            # 몸의 조각들 가운데로 광선을 쏜다
            aims = np.concatenate([rows[owners == n][:, 12:15] for n in shot["look"]])
            aims = aims[:: max(len(aims) // 24, 1)]
            ways = aims - view.eye
            hit, _ = tree.cast(others, view.eye, ways, ghosts=False)
            bad += 5.0 * float((hit < .97).mean()) / 3
            for name in shot["look"]:
                if name in show.roles:
                    root, p = show.pose(name, t)
                    face = root[:3, :3] @ show.roles[name].body.frames(p)[2][:3, 0]
                    to = view.eye - root[:3, 3]
                    cos = float(face @ to) / max(np.linalg.norm(to), 1e-6)
                    bad += (1.6 * max(.25 - cos, 0) + .35 * max(cos - .93, 0) * 5) / 3 / len(shot["look"]) * (2 if shot["size"] in ("face", "detail") else 1)
        return bad
