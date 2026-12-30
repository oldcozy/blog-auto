"""카메라: "강아지를 온몸, 따라가며" → 시각마다 보는 눈(View). 대상의 실제 크기와 움직임으로 거리를 셈하고, 가려지거나 등을 보이는 쪽은 피한다.

휴대폰으로 보는 세로 화면이라 주인공이 크게 차도록 다가간다(FILL). 자막 띠(화면 높이 50~65%)에는 얼굴과 지금 하는 일(입·손·물건)만 걸리지 않으면
되고(KEY), 몸통·다리·바닥에 놓인 것은 띠 뒤로 내려와도 된다(BODY). 카메라는 인물의 눈높이쯤에 둔다.
"""

from dataclasses import dataclass, field
import math

import numpy as np

from . import moon, props, tree
from .paint import View
from .scene import THINGS, SceneError
from .solid import NEAR, ROW, VAPOR, Kit, bounds, chain, move, put, rise, turn

WIDE = 9 / 16
TOP, KEY, BODY = .075, .492, .84  # 화면 높이의 비율: 위 끝, 자막 띠의 윗선, 몸이 내려와도 되는 데
FILL = {"sky": (.96, .58), "climb": (.96, .8), "roof": (.84, .765), "group": (.95, .74), "all": (.84, .72), "full": (.84, .6), "knee": (.86, .8), "face": (.84, .8), "detail": (.9, .8)}  # 대상이 화면의 너비·높이에서 차지하는 몫. 먼저 닿는 쪽까지 다가간다
TURN = {"front": 0, "front left": -36, "front right": 36, "left": -72, "right": 72}
RAISE = {"low": 2, "eye": None, "high": 29, "top": 60}  # 내려다보는 각도. eye는 눈높이에서 셈한다
LEVEL = 4, 13  # 눈높이일 때의 각도 한도
FOCAL = {"sky": 1.75, "climb": 1.75, "roof": 2.1, "group": 2.2, "all": 2.2, "full": 2.3, "knee": 2.5, "face": 2.8, "detail": 2.9}
ROOMY = {"sky": 1.0, "climb": 1.0, "roof": 1.0, "group": 1.0, "all": 1.0, "full": 1.0, "knee": 1.0, "face": 1.12, "detail": 1.25}  # 하나만 찍을 때 둘레에 두는 여유
NEAREST = .75
MIDDLE = .5  # 여럿일 때 그 가운데가 놓이는 높이(화면 높이의 비율)
PESTLED = 13  # 절구를 찧는 컷은 반죽이 보일 만큼만 내려다본다
CRESCENT = .035  # 큰 달을 함께 담는 컷에서 달의 윗끝이 화면 위에서 떨어지는 몫
INTO = 22  # 붓고 넣는 컷은 그릇 안이 보이게 이만큼 내려다본다
FACED, HIDDEN = .4, 3.6  # 2판: 얼굴이 카메라 쪽으로 이만큼(cos)은 돌아와야 하고, 모자라면 이 세기로 피한다
ROOF_UP = -4  # 천장을 치는 컷: 바닥부터 천장까지 담고, 천장이 보이게 살짝 올려다본다
ZOOM = .35  # 거리와 높이를 고쳐 가는 느긋함(초)
NEARER = .35  # 가까이 갈 수 있는 쪽을 고르는 정도
WORK = ("eat", "grab", "drop", "give", "pour", "knock", "strike", "pound", "press", "reach", "pet", "talk")
HANDS = ("pour", "knock", "strike", "pound", "press", "eat", "grab", "drop", "give", "take", "reach", "pet", "wave")
EMPTY, BARE, FRONT_TOP = .68, .58, .71  # 대상이 이보다 위에서 끝나면 아래가 빈 것으로 보고 구석에 무언가를 걸친다(BARE보다 위면 양쪽에). 그것의 꼭대기는 자막 띠 아래
# 세트마다 앞에 걸치는 것: (물건, 빛깔, 제 키에서 화면에 보이는 몫). 첫째는 잎처럼 솟는 것, 둘째는 낮은 것
FRONTS = {"room": (("plant", None, .62), ("ball", "mint", .8)), "shop": (("plant", None, .62), ("basket", None, .9)), "yard": (("bush", None, .8), ("flower", "yellow", .9)),
          "field": (("bush", None, .8), ("flower", "pink", .9)), "street": (("plant", None, .62),),
          "rooftop": (("plant", "#b8542f", .62), ("bucket", None, .9)), "hallway": (("plant", None, .62), ("umbrella", "yellow", .4)), "bathroom": (("plant", "white", .62), ("bucket", "sky", .9)), "kitchen": (("plant", None, .62), ("basket", None, .9)),
          "office": (("plant", "white", .62), ("box", None, .8)), "meeting": (("plant", "white", .62),), "alley": (("plant", "#b8542f", .62), ("box", None, .8))}
SMALL, WIDE_ENOUGH, SMALL_MOST = .3, .5, .5  # 주인공의 키가 화면 높이의 이만큼이 안 되고 너비도 절반이 안 되면 작은 것. 장면의 절반 넘게 그러면 알린다
LEAN = .4  # 방의 끝을 넘은 카메라를 되돌리는 한도(m)
GRID = .05  # 대상의 자리를 재는 간격(초)


@dataclass
class Shot:
    t0: float
    t1: float
    times: np.ndarray
    path: np.ndarray  # 시각마다 보는 점
    turn: float
    raise_: float
    far: np.ndarray  # 시각마다 거리
    focal: float
    lens: np.ndarray  # 시각마다 화면 옮김
    focus: np.ndarray  # 시각마다 또렷한 끝: 보는 점보다 이만큼(m) 뒤까지
    move: str
    swing: float
    front: np.ndarray = field(default_factory=lambda: np.zeros((0, ROW)))  # 화면 아래 구석에 흐리게 걸치는 것의 조각

    def view(self, t):
        u = min(max((t - self.t0) / max(self.t1 - self.t0, 1e-6), 0), 1)
        k = u * .7 + .3 * rise(0, 1, u)
        far = np.interp(t, self.times, self.far) * {"in": 1.06 - .06 * k, "out": 1 + .12 * k}.get(self.move, 1.0)
        a = math.radians(self.turn + (self.swing * (k - .5) if self.move == "orbit" else 0))
        e = math.radians(self.raise_)
        aim = np.array([np.interp(t, self.times, self.path[:, i]) for i in range(3)])
        view = View.toward(aim + far * np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)]), aim, self.focal,
                           tuple(np.interp(t, self.times, self.lens[:, i]) for i in range(2)))
        view.focus = far + float(np.interp(t, self.times, self.focus))
        return view


class Camera:
    def __init__(self, show):
        self.show, self.warnings, self._sky, self._heaven = show, [], None, None
        plan = show.scene["camera"]
        if show.fresh:
            plan = [self._chosen(shot, shot["start"] * show.seconds, after["start"] * show.seconds if after else show.seconds) for shot, after in zip(plan, [*plan[1:], None])]
        ends = [s["start"] * show.seconds for s in plan[1:]] + [show.seconds]
        flood = show.scene["set"].get("flood")
        self.flooded = bool(flood) and max(flood["height"], flood["from"]) > .02
        self.shots = [self._solve(i, shot, shot["start"] * show.seconds, end) for i, (shot, end) in enumerate(zip(plan, ends)) if end - shot["start"] * show.seconds > .05]
        self._outside()

    def _chosen(self, shot, t0, t1):
        """2판에서 비워 둔 크기와 높이를 고른다. 적은 것은 그대로 둔다."""
        self._heaven = None
        if self.show.scene["set"].get("moon") and (shot["size"] == "auto" or "moon" in shot["look"]):
            shot = self._under_moon(shot, t0, t1)
        people = [n for n in shot["look"] if n in self.show.roles]
        doing = [(do, a, b) for n in people for do, a, b, _ in self.show.roles[n].overlays if a < t1 and b > t0]
        size, height = shot["size"], shot["height"]
        if any(do == "strike" and more["face"] == "ceiling" and a < t1 and b > t0 for n in people for do, a, b, more in self.show.roles[n].overlays):
            if isinstance(height, str) and height in ("high", "top") or not isinstance(height, str) and height > 12:  # 위에서 내려다보면 천장이 사라진다
                self.warnings.append("camera: 천장을 치는 컷이라 위에서 내려다보지 않고 천장이 보이게 찍어요")
            return {**shot, "size": "roof" if size == "auto" and len(people) < 2 else "group" if size == "auto" else size, "height": ROOF_UP}
        if size == "auto":
            walks = any(trip.t0 < t1 and trip.t1 > t0 for n in people for trip in self.show.roles[n].trips)
            size = "group" if len(people) > 1 else "knee" if people and not walks and any(do in ("pour", "add") for do, _, _ in doing) else "all" if len(shot["look"]) > 1 else "full"
        if height == "auto":
            height = PESTLED if any(do == "pound" for do, _, _ in doing) else INTO if any(do == "pour" or do == "drop" and "into" in more for n in people for do, a, b, more in self.show.roles[n].overlays if a < t1 and b > t0) else "eye"
        return {**shot, "size": size, "height": height}

    def _under_moon(self, shot, t0, t1):
        """큰 달이 뜬 장면: 사람들과 달을 한 화면에 담는다. 여럿이 사다리를 오르면 아래의 둘을 따라 올라간다."""
        show, look = self.show, [n for n in shot["look"] if n in self.show.items or n in self.show.roles]
        climbing = [n for n in look if n in show.roles and show.climbed(show.roles[n], (t0 + t1) / 2) is not None]
        shot = {**shot, "look": look, "sky": True}
        if len(climbing) > 1:
            low = sorted(climbing, key=lambda n: show.climbed(show.roles[n], (t0 + t1) / 2))[:2]
            shot.update(look=low, size="climb")
        elif climbing:
            shot["look"] = climbing + [n for n in look if n not in climbing and any(do == "talk" and a < t1 and b > t0 for do, a, b, _ in show.roles[n].overlays)] if all(n in show.roles for n in look) else climbing
        if shot["size"] == "auto":
            shot["size"] = "sky" if look else "all"
        if shot["height"] == "auto":
            shot["height"] = "eye"
        return shot

    def _now(self, t):
        now = self.shots[0]
        for shot in self.shots:
            if t >= shot.t0 - 1e-6:
                now = shot
        return now

    def view(self, t):
        view = self._now(t).view(t)
        left, right, front, top = self.show.stage.limit
        eye = np.clip(view.eye, [left + .02, -9, -9], [right - .02, top - .02, front - .02])  # 대상을 따라가다 벽을 넘지 않게 조금(LEAN) 당긴다
        eye = view.eye + np.clip(eye - view.eye, -LEAN, LEAN)
        if self.flooded:
            eye[1] = max(eye[1], self.show.water(t) + .12)  # 물속으로 들어가지 않게
        if np.array_equal(eye, view.eye):
            return view
        near = View.toward(eye, view.eye + view.ahead * (view.focus or 1), view.focal, view.lens)
        near.focus = view.focus
        return near

    def _outside(self):
        """한 번도 화면에 나오지 않거나 내내 물에 잠긴 것, 주인공이 너무 작은 것을 알린다(말없이 넘어가지 않게)."""
        show, seen, sunk, shown = self.show, set(), set(), set()
        still = show.static.array()
        owners = np.array(show.static.owners)
        names = [*show.items, *show.roles]
        heroes, sizes, times = self._heroes(), [], np.linspace(0, show.seconds, 13)
        for t in times:
            view, kit, water = self.view(t), show.kit(t, static=False), show.water(t) if self.flooded else -1
            rows = np.concatenate([still[np.isin(owners, names)], kit.array()])
            whose = np.array([o for o in owners if o in show.items] + kit.owners)
            spot, z = view.spot(rows[:, 12:15])
            inside = (z > .05) & (spot > 0).all(1) & (spot < 1).all(1)
            high = bounds(rows)[1][:, 1]
            shares = [(self._share(view, rows[whose == name]), min(show.roles[name].body.size, 1) if show.fresh else 1) for name in heroes]
            sizes.append(max(((tall / k, wide) for (tall, wide), k in shares), default=(0, 0)))  # 2판: 아이는 어른보다 작게 나오는 것이 맞다
            for name in names:
                mine = whose == name
                if mine.any():
                    shown.add(name)
                    if high[mine].max() > water:
                        sunk.add(name)
                    if inside[mine].any():
                        seen.add(name)
        for name in names:
            if name in shown and name not in seen:
                self.warnings.append(f"'{name}'이(가) 화면에 한 번도 나오지 않아요(화면 밖이나 카메라 뒤). 자리를 가운데 쪽으로 옮기거나 camera의 look에 넣어 주세요")
            elif name in shown and name not in sunk:
                self.warnings.append(f"'{name}'이(가) 내내 물에 잠겨 보이지 않아요. flood의 height를 낮추거나 배·탁자 위에 올려 주세요")

        tiny = [tall for tall, wide in sizes if 0 < tall < SMALL and wide < WIDE_ENOUGH]
        if len(tiny) > len(times) * SMALL_MOST:
            self.warnings.append(f"주인공({', '.join(heroes)})이 장면의 {len(tiny) / len(times) * 100:.0f}% 동안 너무 작아요(화면 높이의 {np.median(tiny) * 100:.0f}%). "
                                 + ("camera의 size는 비워 두고 look에 주인공만 넣거나, 여럿이면 가까이 모아 주세요" if show.fresh else "camera의 look에 주인공만 넣고 size를 knee로 하거나, 여럿이면 가까이 모아 주세요"))

    def _heroes(self):
        """이 장면의 주인공: 말하는 이, 없으면 무언가 하는 이(보기만 하는 것은 빼고), 없으면 나오는 이 모두."""
        acts = [act for act in self.show.scene["acts"] if act["who"] in self.show.roles]
        for chosen in ([a["who"] for a in acts if a["do"] == "talk"], [a["who"] for a in acts if a["do"] != "look"], self.show.roles):
            if chosen:
                return list(dict.fromkeys(chosen))
        return []

    @staticmethod
    def _share(view, rows):
        """조각들이 화면에서 차지하는 (높이, 너비)의 비율. 화면 밖으로 나간 부분은 빼고."""
        low, high = bounds(rows)
        corners = np.concatenate([np.stack([(low, high)[i][:, 0], (low, high)[j][:, 1], (low, high)[k][:, 2]], 1) for i in (0, 1) for j in (0, 1) for k in (0, 1)])
        spot, z = view.spot(corners)
        spot = np.clip(spot[z > .05], 0, 1)
        if not len(spot):
            return 0.0, 0.0
        wide, tall = spot.max(0) - spot.min(0)
        return (float(tall), float(wide)) if wide > 0 else (0.0, 0.0)

    def front(self, t):
        """그 시각에 화면 앞에 흐리게 걸치는 것의 조각들."""
        return self._now(t).front

    # ---- 대상
    def _handled(self, name, t, held=True):
        """그 인물이 지금 다루거나(held=True면 들고만 있어도) 있는 물건."""
        show, out = self.show, set()
        if name in show.roles:
            for do, t0, t1, more in show.roles[name].overlays:
                if "what" in more and t0 - .1 <= t <= t1 + .1:
                    out.add(more["what"])
                if "into" in more and t0 - .8 <= t and not any(t1 <= trip.t0 <= t for trip in show.roles[name].trips):  # 붓고 넣은 뒤에도 자리를 뜨기 전에는 받는 것을 함께 담는다
                    out.add(more["into"])
                    if show.items[more["into"]].parent in show.roles:
                        out.discard(more["into"])
            if held:
                out |= {n for n in show.items if show._holder(n, t) == name}
        return out

    def _points(self, shot, t):
        """찍을 것의 점들과, 저마다 자막 띠에 걸리면 안 되는 것(얼굴·하는 일)인지."""
        show, size = self.show, shot["size"]
        if not shot["look"]:  # 달만 찍는다
            points = moon.bounds(show.scene["set"]["moon"], True)
            return points, np.zeros(len(points), bool)
        top = max((n for n in shot["look"] if n in show.roles), key=lambda n: show.climbed(show.roles[n], t) or 0, default=None) if size == "climb" else None
        kit = show.kit(t, static=False)
        rows, owners, parts = kit.array(), np.array(kit.owners), np.array(kit.parts)
        points, keys, still = [], [], show.static

        def add(chosen, key=True):
            low, high = bounds(chosen)
            points.append(np.stack([np.stack([(low, high)[i][:, 0], (low, high)[j][:, 1], (low, high)[k][:, 2]], 1) for i in (0, 1) for j in (0, 1) for k in (0, 1)]).reshape(-1, 3))
            keys.extend([key] * len(points[-1]))

        def thing(name, key):
            add(rows[owners == name] if name in show.live else np.array([r for r, o in zip(still.rows, still.owners) if o == name]), key)
        busy = {n for who in shot["look"] for n in self._handled(who, t)}
        for name in shot["look"]:
            if name in show.items:
                if name not in busy:
                    thing(name, len(shot["look"]) == 1)
                continue
            if show.unseen(name, t):  # 문 뒤에 있는 동안은 그 문을 담는다
                thing(show._answers[name], False)
                continue
            mine, role = owners == name, show.roles[name]
            hands = any(do in HANDS and t0 <= t <= t1 for do, t0, t1, _ in role.overlays)
            if size == "detail":
                add(rows[mine & (parts == ("head" if role.beast or not hands else "arm"))])
            else:
                add(rows[mine & (parts == "head")], top in (None, name))
            if size in ("group", "all", "full", "knee", "roof", "sky", "climb"):
                add(rows[mine & (parts == "body")], False)
                if (parts[mine] == "arm").any():
                    add(rows[mine & (parts == "arm")], hands and size not in ("roof", "climb"))
                if size != "knee" and (parts[mine] == "leg").any():
                    add(rows[mine & (parts == "leg")], False)
        pounded = {n for who in shot["look"] if who in show.roles for do, t0, t1, more in show.roles[who].overlays if do == "pound" and t0 <= t <= t1 for n in (more["what"], more["into"])}
        for name in busy if size != "face" else self._doing(shot, t):
            # 2판: 받는 큰 통이나 여럿이 들고만 있는 것까지 자막 위로 올리면 아래가 휑하다
            low = size == "roof" or name in pounded or show.fresh and (name in show._opened or size == "group" and name not in self._doing(shot, t))
            thing(name, not low and (name in self._doing(shot, t) or show._holder(name, t) is not None))
        for name in shot["look"]:  # 치는 자리와 그 둘레의 면
            for do, t0, t1, more in show.roles[name].overlays if name in show.roles and size not in ("face", "detail") else ():
                if do == "press":  # 누르는 단추와 그 문. 달려가는 동안에도 문이 함께 보인다
                    spot = show._button(more["bell"], t)
                    points.append(spot + [(x, y, 0) for x in (-.1, .1) for y in (-.12, .12)])
                    keys.extend([t0 <= t <= t1] * 4)
                    if show._bells[more["bell"]]:  # 문은 초인종 쪽 반만 담아 사람이 작아지지 않게
                        m = show.item(show._bells[more["bell"]], t)
                        points.append(np.array([(m[0, 3] + x, y, m[2, 3]) for x in (0, .5 * np.sign(spot[0] - m[0, 3])) for y in (.1, 1.5)]))
                        keys.extend([False] * 4)
                if do == "pound" and t0 <= t <= t1:  # 공이가 닿는 반죽
                    points.append(show._dough(more["into"], t) + [(x, 0, z) for x in (-.14, .14) for z in (-.14, .14)])
                    keys.extend([True] * 4)
                if do == "strike" and t0 <= t <= t1:
                    near = np.array([(x, y, z) for x in (-.22, .22) for y in (-.1, .1) for z in (-.1, .1)]) * (1 - np.abs(more["normal"]))
                    points.append(more["spot"] + near + more["normal"] * .07)
                    keys.extend([more["face"] != "floor"] * len(points[-1]))
        if not sum(map(len, points)):  # 아직 피어오르지 않은 김처럼 조각이 없는 것
            points.append(np.stack([show._centre(n, t) + (x, y, z) for n in shot["look"] for x in (-.15, .15) for y in (0, .5) for z in (-.15, .15)]))
            keys.extend([False] * len(points[-1]))
        return np.concatenate(points), np.array(keys)

    def _doing(self, shot, t):
        return {n for who in shot["look"] for n in self._handled(who, t, False)}

    # ---- 자리 잡기
    def _solve(self, index, shot, t0, t1):
        times = np.arange(t0, t1 + GRID, GRID)
        seen = [(t, *self._points(shot, t)) for t in np.linspace(t0, t1, max(9, int((t1 - t0) / .25)))]
        at = np.array([t for t, _, _ in seen])
        spots = np.array([(p.min(0) + p.max(0)) / 2 for _, p, _ in seen])  # 때마다 찍을 것의 가운데
        close = shot["size"] in ("face", "detail")
        rising = any(n in self.show.roles and self.show.climbed(self.show.roles[n], t1) is not None for n in shot["look"])
        if not close and not rising:  # 온몸은 위아래로 따라다니지 않는다(뛸 때 화면이 출렁이지 않게)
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
        self._heaven = moon.bounds(self.show.scene["set"]["moon"]) if shot.get("sky") and shot["look"] else None
        self._sky = None if self._heaven is None else self._heaven - way.mean(0)
        near = np.concatenate([p - [np.interp(t, times, way[:, i]) for i in range(3)] for t, p, _ in seen])
        keys = np.concatenate([k for _, _, k in seen])
        middle = (near.min(0) + near.max(0)) / 2
        level = np.mean([self._eyes(shot, t) for t in at]) - way[:, 1].mean() - middle[1]  # 보는 점에서 눈높이까지
        auto = shot["from"] == "auto"
        best = None
        for most in (30.0, 120.0):  # 전봇대처럼 아주 큰 것은 그래도 담기지 않을 때만 더 물러선다
            for off in ((0, 18, -18, 36, -36, 54, -54, *((72, -72) if self.show.fresh else ())) if auto else (0, 12, -12, 24, -24)):
                for up in (0, 5) if shot.get("sky") else (0, 9, 20, 32) if self.flooded else (0, 9, 20):
                    turn, made, raise_ = TURN.get(shot["from"], 0) + off, None, RAISE.get(shot["height"], shot["height"])
                    if raise_ is None and self._heaven is not None:  # 달을 함께 담을 때는 낮은 데서 곧게 본다
                        raise_ = 0
                    for _ in range(3 if raise_ is None else 1):  # 거리에 따라 눈높이의 각도가 달라진다
                        lean = raise_ if raise_ is not None else min(max(math.degrees(math.asin(min(max(level / (made[0] if made else 3.0), -.9), .9))), LEVEL[0] if shot["look"] else -40), LEVEL[1])
                        lean = min(lean + up, 80)
                        made = self._fit(near, keys, middle, turn, lean, shot["size"], len(shot["look"]) > 1, most) or made
                    if made is None:
                        continue
                    far, lens, focal = made
                    trial = Shot(t0, t1, times, way + middle, turn, lean, np.full(len(times), far), focal, np.tile(lens, (len(times), 1)), np.zeros(len(times)), move,
                                 22.0 if roam < 1 else 14.0)
                    bad = self._trouble(shot, trial, seen) + abs(off) * (.006 if auto else .012) + up * .008 + far * (NEARER if auto else .05)
                    faces = self._faces(shot, trial, seen) if self.show.fresh else 0.0
                    if best is None or bad + faces < best[0]:
                        best = bad + faces, trial, faces
            if best is not None:
                break
        else:
            raise SceneError([f"camera[{index}]: 찍을 것이 너무 커서 화면에 담을 수 없어요. size를 줄이거나 다른 것을 look에 적어 주세요"])
        if best[0] - best[2] - best[1].far[0] * NEARER - self._away(best[1], seen) > 2.0:  # 방 밖으로 물러선 것만으로는 가려지지 않는다(그쪽 벽·천장은 그리지 않는다)
            self.warnings.append(f"camera[{index}]: 찍을 것이 무언가에 가려질 수 있어요. from이나 자리를 바꿔 주세요")
        trial = best[1] if move == "still" else self._follow(best[1], seen, middle, shot)
        # 찍는 것은 가장 뒤까지 또렷하게, 그 뒤부터 흐려지게
        back = [((points - trial.view(t).eye) @ trial.view(t).ahead).max() - trial.view(t).focus for t, points, _ in seen]
        trial.focus = self._calm(times, at, back, True) + .05
        if self._heaven is not None and self.show.scene["set"]["moon"] == "roof":  # 옥상에 얹힌 달까지 또렷하게
            trial.focus = trial.focus + 40.0
        trial.front = self._corner(trial, seen, index)
        return trial

    def _corner(self, trial, seen, index):
        """아래쪽이 비면 카메라 가까운 바닥에 화분 잎 같은 것을 놓아 구석을 채운다. 자막이나 대상을 가리면 놓지 않는다."""
        show, kit = self.show, Kit()
        kinds = FRONTS.get(show.scene["set"]["kind"]) if show.scene["set"]["decor"] else None
        lows = [trial.view(t).spot(points)[0][:, 1].max() for t, points, _ in seen]
        if not kinds or self.flooded or max(lows) > EMPTY:
            return kit.array()
        highest = float(trial.times[np.argmax(trial.lens[:, 1])])  # 화면이 가장 아래를 볼 때
        used = {i.spec["kind"] for i in show.items.values()}
        way = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(trial.path, axis=0), axis=1))])
        spots = np.interp(np.linspace(0, way[-1], 1 + int(way[-1] / .8)), way, trial.times) if way[-1] > .4 else [(trial.t0 + trial.t1) / 2]
        for n, t in enumerate(spots):
            for side, one in zip((-1, 1) if (index + n) % 2 == 0 else (1, -1), kinds[:2 if min(lows) < BARE else 1]):
                if one[0] in used:
                    continue
                # 카메라가 다가가거나 고개를 숙이면 화면에서 올라오므로, 컷 내내 자막 아래에 머무는 때와 크기를 찾는다
                tries = ((self._stand(trial.view(when), side, one, smaller, index + n) for smaller in (1, .8, .62) for when in (t, highest, trial.t0, trial.t1)))
                rows = next((rows for rows in tries if rows is not None and self._clear(trial, seen, rows, one is kinds[0], kit)), None)
                if rows is not None:
                    rows[:, 15] += 8 * NEAR
                    kit.rows.extend(rows.tolist())
        return kit.array()

    def _stand(self, view, side, what, smaller, turned):
        """그 눈으로 볼 때 화면 아래 구석(side: -1 왼쪽, 1 오른쪽)에 걸치게 바닥에 세운 물건의 조각들."""
        kind, color, part = what
        spec = {"id": "", "kind": kind, "size": 1.0, "color": color or THINGS[kind][1], "accent": THINGS[kind][2], "fill": "none", "open": 0.0}
        low, high = props.extent(props.make(spec, self.show.time))
        ray = view.ray(.5 + side * .42, 1.0)
        flat = math.hypot(ray[0], ray[2])
        if ray[1] > -.05:
            return None
        spot = view.eye - ray * view.eye[1] / ray[1]  # 화면 맨 아래가 닿는 바닥
        deep = float((spot - view.eye) @ view.ahead)
        tall, wide = (1 - FRONT_TOP) * 2 * deep / view.focal, .5 * WIDE * 2 * deep / view.focal  # 화면에서 차지할 높이와 너비의 한도(m)
        size = min(tall / (high[1] * part), wide / (high[2] - low[2]))
        # 밑동은 화면 밖(아래)으로 조금 내려가게 카메라 쪽으로 당긴다
        spot = spot - np.array([ray[0], 0, ray[2]]) / flat * min(high[1] * size * (1 - part) * flat / -ray[1], deep * .45)
        spec["size"] = float(np.clip(size * smaller, .2, 1.6))
        kit = Kit()
        kit.join(props.make(spec, self.show.time), chain(move(spot[0], 0, spot[2]), turn("y", 1.0 + 2.1 * turned)))
        return kit.array()

    @staticmethod
    def _clear(trial, seen, rows, rooted, kit):
        """컷이 이어지는 내내 자막 띠 아래에만 보이고, 대상이나 먼저 놓은 것(kit)과 부딪히지 않는가. rooted: 밑동(화분)은 화면에 나오면 안 된다."""
        low, high = bounds(rows)
        middle, wide = (low.min(0) + high.max(0)) / 2, float((high.max(0) - low.min(0))[[0, 2]].max()) / 2
        corners = np.concatenate([low, high, np.stack([low[:, 0], high[:, 1], high[:, 2]], 1), np.stack([high[:, 0], high[:, 1], low[:, 2]], 1)])
        if kit.rows and np.hypot(*(kit.array()[:, [12, 14]] - middle[[0, 2]]).T).min() < wide * 1.6:
            return False
        for t, points, _ in seen:
            view = trial.view(t)
            spot, z = view.spot(corners)
            inside = (z > .05) & (spot[:, 0] > -.1) & (spot[:, 0] < 1.1)
            if inside.any() and (spot[inside, 1].min() < EMPTY or rooted and spot[inside, 1].max() < 1.1) or z.max() > 0 and z.min() < .12:
                return False
            if np.hypot(*(points[:, [0, 2]] - middle[[0, 2]]).T).min() < wide + .05:
                return False
        return True

    @staticmethod
    def _calm(times, at, values, most):
        """때(at)마다의 값을 촘촘한 times로 잇는다: 앞뒤 ZOOM초 가운데 가장 큰 값을 따라가게(most) 한 뒤 부드럽게."""
        n = int(ZOOM / GRID)
        line = np.pad(np.interp(times, at, values), 4 * n, mode="edge")
        if most:
            line = np.max([line[i:len(line) - 2 * n + i] for i in range(2 * n + 1)], 0)
            line = np.pad(line, n, mode="edge")
        weight = np.exp(-.5 * (np.arange(-3 * n, 3 * n + 1) / n * 1.6) ** 2)
        return np.convolve(line, weight / weight.sum(), "same")[4 * n:4 * n + len(times)]

    def _follow(self, trial, seen, middle, shot):
        """때마다 알맞은 거리와 높이를 다시 셈해 천천히 따라간다(고개를 들면 다가가고, 멀리 걸으면 물러난다)."""
        fits, size = [], shot["size"]
        for t, points, keys in seen:
            here = np.array([np.interp(t, trial.times, trial.path[:, i]) for i in range(3)])
            self._sky = None if self._heaven is None else self._heaven - here + middle
            fits.append(self._fit(points - here + middle, keys, middle, trial.turn, trial.raise_, size, len(shot["look"]) > 1) or (trial.far[0], tuple(trial.lens[0]), trial.focal))
        at = np.array([t for t, _, _ in seen])
        far = np.minimum(np.array([f for f, _, _ in fits]), trial.far[0] * 1.15)
        trial.far = self._calm(trial.times, at, far, True)
        # 그 거리에서 다시: 얼굴과 하는 일이 자막에 걸리지 않는 가장 낮은 자리
        lens = []
        for (t, points, keys), old in zip(seen, fits):
            here = np.array([np.interp(t, trial.times, trial.path[:, i]) for i in range(3)])
            self._sky = None if self._heaven is None else self._heaven - here + middle
            lens.append(self._lens(points - here + middle, keys, middle, trial.turn, trial.raise_, size, np.interp(t, trial.times, trial.far)) or old[1])
        lens = np.array(lens)
        trial.lens = np.stack([self._calm(trial.times, at, lens[:, 0], False), self._calm(trial.times, at, lens[:, 1], True)], 1)
        return trial

    def _eyes(self, shot, t):
        """찍는 인물들의 눈높이(인물이 없으면 물건의 가운데)."""
        show = self.show
        out = []
        if not shot["look"]:
            return 1.7
        for name in shot["look"]:
            if name in show.roles:
                root, p = show.pose(name, t)
                out.append(put(root, show.roles[name].body.frames(p)[2][:3, 3] * show.roles[name].body.size)[1])
        return np.mean(out) if out else np.mean([show._centre(n, t)[1] for n in shot["look"]]) + .3

    def _lens(self, near, keys, middle, turn, raise_, size, far, strict=False):
        """그 거리에서 화면을 옮길 만큼(x, y). strict면 대상이 FILL보다 크거나 다 담기지 않을 때 None."""
        focal, a, e, (wide, tall) = FOCAL[size], math.radians(turn), math.radians(raise_), FILL[size]
        view = View.toward(middle + far * np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)]), middle, focal)
        spot, z = view.spot(near)
        if z.min() < .25:
            return None
        x, y = (spot[:, 0] - .5) * 2 * WIDE, (.5 - spot[:, 1]) * 2
        most = 1 - 2 * TOP - y.max()  # 이보다 올리면 위가 잘린다
        if self._sky is not None:  # 큰 달도 화면 안에
            far_ = view.spot(self._sky)[0]
            x = np.concatenate([x, (far_[:, 0] - .5) * 2 * WIDE])
            most = min(most, 1 - 2 * CRESCENT - float((.5 - far_[:, 1]).max() * 2))
        least = max(1 - 2 * BODY - y.min(), 1 - 2 * KEY - y[keys].min() if keys.any() else -9)  # 이보다 내리면 얼굴·하는 일이 자막에 걸린다
        if strict and (least > most or (x.max() - x.min()) / 2 > WIDE * wide or (y.max() - y.min()) / 2 > tall):
            return None
        if size == "group":  # 여럿은 너비에 먼저 닿아 작아진다. 위아래가 고르게 남도록 가운데보다 조금 위에 둔다
            return -(x.max() + x.min()) / 2, min(max(1 - 2 * MIDDLE - (y.max() + y.min()) / 2, least), max(most, least))
        return -(x.max() + x.min()) / 2, least + max(most - least, 0) * .1  # 되도록 내려 아래의 빈 바닥을 줄인다

    def _fit(self, near, keys, middle, turn, raise_, size, several=False, most=30.0):
        """대상이 화면을 알맞게 채우는 거리(FILL의 너비나 높이 가운데 먼저 닿는 쪽). (거리, 화면 옮김, 초점 거리)."""
        def lens(far):
            return self._lens(near, keys, middle, turn, raise_, size, far, True)
        low, high = .3, most
        if lens(high) is None:
            return None
        for _ in range(16):
            mid = (low + high) / 2
            low, high = (low, mid) if lens(mid) else (mid, high)
        far = max(high * (1.0 if several else ROOMY[size]), NEAREST)
        return far, lens(far) or lens(high), FOCAL[size]

    def _away(self, trial, seen):
        """카메라가 방 밖으로 나간 만큼."""
        (left, right, front, top), out = self.show.stage.limit, 0.0
        for t, _, _ in (seen[0], seen[len(seen) // 2], seen[-1]):
            x, y, z = trial.view(t).eye
            out += 1.5 * (max(left - x, 0) + max(x - right, 0) + max(z - front, 0) + max(y - top, 0)) / 3
        return out

    def _trouble(self, shot, trial, seen):
        """이 자리가 얼마나 나쁜가: 가려짐, 등만 보임, 방 밖."""
        show, bad = self.show, 0.0
        bad += self._away(trial, seen)
        for t, _, _ in (seen[0], seen[len(seen) // 2], seen[-1]):
            view = trial.view(t)
            bad += 6.0 * max(.12 - view.eye[1], 0) / 3
            kit = show.kit(t)
            rows, owners = kit.array(), np.array(kit.owners)
            mine = set(shot["look"]) | {h for n in shot["look"] for h in self._handled(n, t)}
            others = rows[~np.isin(owners, list(mine)) & (rows[:, 19] != VAPOR)]
            low, high = bounds(others)
            solid = others[:, 15] % 16 < 8
            bad += 4.0 * bool((solid & (low - .12 < view.eye).all(1) & (high + .12 > view.eye).all(1)).any())
            # 몸의 조각들 가운데로 광선을 쏜다
            aims = np.concatenate([np.zeros((0, 3)), *(rows[owners == n][:, 12:15] for n in shot["look"])])
            aims = aims[:: max(len(aims) // 24, 1)]
            ways = aims - view.eye
            if len(ways):
                hit, _ = tree.cast(others, view.eye, ways, ghosts=False)
                bad += 5.0 * float((hit < .97).mean()) / 3
            for name in shot["look"]:
                if name in show.roles and not show.unseen(name, t):
                    root, p = show.pose(name, t)
                    face = root[:3, :3] @ show.roles[name].body.frames(p)[2][:3, 0]
                    to = view.eye - root[:3, 3]
                    cos = float(face @ to) / max(np.linalg.norm(to), 1e-6)
                    bad += (1.6 * max(.25 - cos, 0) + .35 * max(cos - .93, 0) * 5) / 3 / len(shot["look"]) * (2 if shot["size"] in ("face", "detail") else 1)
        return bad

    def _faces(self, shot, trial, seen):
        """2판: 하는 일이 있는 사람의 얼굴이 카메라를 등진 정도. 일하는 한가운데를 가장 무겁게 본다."""
        show, bad, people = self.show, 0.0, [n for n in shot["look"] if n in self.show.roles]
        if not people:
            return 0.0

        def away(name, t):
            root, p = show.pose(name, t)
            to = trial.view(t).eye - root[:3, 3]
            return HIDDEN * max(FACED - float((root[:3, :3] @ show.roles[name].body.frames(p)[2][:3, 0]) @ to) / max(np.linalg.norm(to), 1e-6), 0)
        for t, _, _ in (seen[0], seen[len(seen) // 2], seen[-1]):
            bad += sum(away(n, t) for n in people if not show.unseen(n, t)) / 3 / len(people)
        doing = [(n, min(max((a + b) / 2, trial.t0), trial.t1)) for n in people for do, a, b, _ in show.roles[n].overlays if do in WORK and a < trial.t1 and b > trial.t0][:6]
        if any(do == "press" for n in people for do, *_ in show.roles[n].overlays):  # 초인종에 문을 열고 나온 사람의 얼굴도 누른 사람만큼 본다
            doing += [(n, (show.roles[n].hid + .9 + trial.t1) / 2) for n in people if trial.t0 < show.roles[n].hid + .9 < trial.t1 and n in show._answers] * max(len(doing), 1)
        return bad + sum(away(n, t) for n, t in doing) / max(len(doing), 1) + self._behind_arm(people, trial)

    def _behind_arm(self, people, trial):
        """도구를 치켜든 팔과 도구가 제 얼굴을 가리는 정도."""
        show, bad = self.show, 0.0
        for name in people:
            for do, t0, t1, more in show.roles[name].overlays:
                if do not in ("strike", "pound") or t0 >= trial.t1 or t1 <= trial.t0:
                    continue
                t = min(max(more["hits"][0], trial.t0), trial.t1)
                if do == "pound":  # 세워 든 공이가 얼굴 한가운데를 가리지 않게 마주 보지 않고 비스듬히 본다
                    root = show.pose(name, t)[0]
                    to = (trial.view(t).eye - root[:3, 3]) * (1, 0, 1)
                    bad += 9.0 * max(float(root[:3, 0] @ to) / float(np.linalg.norm(root[:3, 0]) * np.linalg.norm(to)) - .66, 0)
                    continue
                kit, (root, p), view = show.kit(t, static=False), show.pose(name, t), trial.view(t)
                rows, owners, parts = kit.array(), np.array(kit.owners), np.array(kit.parts)
                size, head = show.roles[name].body.size, root @ show.roles[name].body.frames(p)[2]
                head[:3, 3] = put(root, show.roles[name].body.frames(p)[2][:3, 3] * size)
                face = np.array([put(head, np.array([.16, y, z]) * size) for y in (.02, .12, .2) for z in (-.18, -.09, 0, .09, .18)])
                hit, _ = tree.cast(rows[(owners == name) & (parts == "arm") | (owners == more["what"])], view.eye, face - view.eye)
                bad += 5.0 * max(float((hit < 1).mean()) - .1, 0)  # 뺨 끝이 살짝 가리는 것은 괜찮다
        return bad
