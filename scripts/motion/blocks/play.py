"""장면 설명 + 초 → 시각마다의 몸짓과 물건 자리.

    show = Show(clean, seconds)     # 자리를 정하고 행동을 차례로 풀어 시간표를 짠다. 할 수 없는 일이면 SceneError
    kit = show.kit(t)               # 그 시각의 조각 전부

세 층으로 쌓는다: 이동(walk.Trip: 몸의 자리와 디딘 발) → 자세(서기·앉기·눕기 사이를 섞음) → 겹치는 몸짓(먹기·물기·바라보기·꼬리…, 저마다 부드러운 세기).
층마다 0에서 자라 0으로 돌아가므로 이어지는 곳에서 튀지 않는다.
"""

from bisect import insort
from dataclasses import dataclass, field
import math

import numpy as np

from . import actors, deeds, flow, foods, moon, pools, props, scene, sets, solid, walk
from .change import ONE, ZERO, Change, climb
from .deeds import Deeds
from .scene import BEASTS, SceneError
from .solid import Kit, chain, ease, heading, move, put, rise, turn, wrap

FRONT = -math.pi / 2
COLUMN, ROW = {"left": -1.2, "right": 1.2}, {"back": -1.3, "front": 1.0}
WAYS = {"front": FRONT, "back": math.pi / 2, "left": math.pi, "right": 0.0}
AROUND = (0, .7, -.7, 1.3, -1.3, 1.9, -1.9, 2.6, -2.6, math.pi)
ONE_HAND = ("broom", "stick", "back_scratcher", "ladle", "spatula", "pestle")  # 자루를 쥐는 도구
LOW = .03  # 이보다 높은 곳(방석·침대·소파)에서는 내려오는 동작을 따로 한다(m)
BLEND = .35  # 몸짓이 자라고 스러지는 시간(초)


@dataclass
class Item:
    """물건 하나. rest는 놓인 자리(parent가 있으면 그것을 따라간다). holds는 (시각, 든 이 또는 None, 놓을 자리)."""
    spec: dict
    kit: Kit
    low: np.ndarray
    high: np.ndarray
    top: float
    parent: str = ""
    rest: np.ndarray = None
    holds: list = field(default_factory=list)
    change: Change = None  # 시간에 따라 바뀌는 것
    parts: list = field(default_factory=list)  # build의 조각마다의 Change 또는 None(바뀌는 조각이 하나라도 있을 때만)
    grip: float = None  # 가운데가 아닌 데를 쥐는 것(면이 걸린 젓가락)

    @property
    def middle(self):
        if self.grip is not None:
            return self.grip
        return (self.high[1] + max(self.low[1], 0)) / 2

    @property
    def wide(self):
        """너비의 절반. 몸보다 넓으면 두 손으로 든다. 자루가 있는 도구는 끝이 넓어도 한 손으로 쥔다."""
        return 0.0 if self.spec["kind"] in ONE_HAND else (self.high[2] - self.low[2]) / 2


@dataclass
class Role:
    """인물 하나의 시간표."""
    spec: dict
    body: actors.Actor
    x: float = 0.0
    z: float = 0.0
    yaw: float = 0.0
    lift: float = 0.0
    pose: str = "stand"
    seat: str = ""
    begin: tuple = ()
    trips: list = field(default_factory=list)
    slides: list = field(default_factory=list)  # (t0, t1, 앞 자리, 뒤 자리, 뛰어오르는 높이) 자리 = (x, z, 각도, 높이)
    poses: list = field(default_factory=list)  # (t0, t1, 관절 값)
    first: dict = None
    looks: list = field(default_factory=list)  # (시각, 볼 것)
    moods: list = field(default_factory=list)  # (시각, 끝 또는 inf, 표정 값)
    overlays: list = field(default_factory=list)  # (이름, t0, t1, 값들)
    free: float = 0.0  # 몸을 쓰는 일이 끝나는 시각
    seed: int = 0
    last: str = ""  # 바로 앞의 몸 쓰는 행동
    went: tuple = ("", 1.0)  # 마지막 walk의 자리(acts[n])와 간 비율
    hid: float = 0.0  # 이때까지 문 뒤에 있어 보이지 않는다
    loud: bool = False  # 2판: 말할 때 입을 크게 벌린다
    climb: tuple = ()  # 사다리에 오른 (때, 처음 높이, 옮겨 타는 시간, 사다리)
    rides: list = field(default_factory=list)  # [탄 때, 내린 때, 탄 것, 그것의 처음 자리의 역행렬]. 타고 있는 동안 자리는 그것을 따라간다

    @property
    def beast(self):
        return self.spec["kind"] in BEASTS


def lerp(a, b, k):
    return a + (b - a) * k


def mix(p, q, k):
    """자세 둘을 섞는다. q에 있는 것만."""
    if k <= 0:
        return p
    return {**p, **{n: lerp(p[n], v, k) for n, v in q.items()}}


def envelope(t, t0, t1, grow=BLEND, fade=BLEND):
    span = (t1 - t0) / 2
    return rise(t0, t0 + min(grow, span), t) * (1 - rise(t1 - min(fade, span), t1, t))


class Show(Deeds):
    def __init__(self, clean, seconds, seed=0):
        """seed: 숨·눈 깜박임·물결의 어느 때에서 시작할지. 같은 설명이라도 씨앗값이 다르면 작은 흔들림만 달라진다.
        풀 수 없으면 까닭이 무엇이든 SceneError로 알린다(그리다가 죽지 않게 여러 때를 미리 풀어 본다)."""
        try:
            self.drift = (int(seed) * .7548776662) % 1 * 40 if seed else 0.0
            self._build(clean, seconds)
            for t in self._moments():
                self.kit(t, static=False)
        except (SceneError, MemoryError):
            raise
        except Exception as exc:
            raise SceneError([scene.trouble(exc)]) from exc

    def _moments(self):
        """미리 풀어 볼 때: 고르게 열둘과, 몸짓마다의 가운데와 물건을 주고받는 때."""
        out = set(np.linspace(0, self.seconds, 12))
        out |= {(t0 + t1) / 2 for r in self.roles.values() for do, t0, t1, _ in r.overlays if do not in SIMPLE}
        out |= {at + d for i in self.items.values() for at, _, _ in i.holds for d in (-.05, .05)}
        return sorted(t for t in out if 0 <= t <= self.seconds)[:60]

    def _build(self, clean, seconds):
        self.scene, self.seconds = clean, float(seconds)
        self.stage = sets.make(clean["set"])
        self.time, self.warnings, self.problems = clean["set"]["time"], [], []
        self.items, self.roles, self._memo, self._kept = {}, {}, {}, {}
        self._busy, self._fixed, self._late, self._passed = set(), [], [], []
        self.fresh = clean["version"] > 1  # 1판의 설명은 예전 구도와 모양 그대로
        self._gather = {2: .7, 3: .48, 4: .54, 5: .6}.get(len(clean["cast"]), 1.0) if self.fresh else 1.0  # 여럿이면 이름난 자리를 가운데로 모은다(한 사람 한 사람이 크게 보이게)
        self._held_first = set()  # 처음부터 쥐고 있어 하지 않는 grab과 그리로 가는 walk(acts의 번호)
        rows = {row["id"]: row for row in clean["things"] + clean["cast"]}
        self._clock = 0.0  # 지금 시간표에 끼우고 있는 행동의 때(움직이는 물건의 자리를 물을 때)
        self._slots = self._share(rows)
        self._prepare()
        self._ready()
        self._roof()
        for name in rows:
            self._place(name, rows)
        self._turn_late(rows)
        self._take()
        self._land(rows)
        self._changes(rows)
        self._board()
        self._decorate()
        self._act(clean["acts"])
        self._check_hands()
        self._settle_pools()
        if self.problems:  # 시간이 모자랐던 것도 함께 알려야 같은 잘못을 되풀이하지 않는다
            raise SceneError(self.problems + [f"(알림) {w}" for w in self.warnings])
        self.static = self._static()

    # ---------------------------------------------------------------- 자리
    def _share(self, rows):
        """같은 것 위에 여럿이면 너비를 나눠 가진다: 이름 → -1~1."""
        groups, out = {}, {}
        for name, row in rows.items():
            at = row["at"]
            if isinstance(at, dict) and ("on" in at or "in" in at):
                groups.setdefault(at.get("on") or at.get("in"), []).append((name, at.get("side")))
        for act in self.scene["acts"]:
            if act.get("on"):
                group = groups.setdefault(act["on"], [])
                if act["who"] not in [n for n, _ in group]:
                    group.append((act["who"], None))
        for group in groups.values():
            group.sort(key=lambda g: {"left": -1, "right": 1}.get(g[1], 0))
            for i, (name, side) in enumerate(group):
                apart = len(group) == 1 or [s for _, s in group] == ["left", "right"]  # 저마다 쪽을 적었으면 그 끝에 놓는다
                out[name] = {"left": -.75, "right": .75}.get(side, 0.0) if apart else 2 * (i + .5) / len(group) - 1
        return out

    def _place(self, name, rows):
        if name in self.items or name in self.roles:
            return
        row, at = rows[name], rows[name]["at"]
        if name in self._answers:
            self._place(self._answers[name], rows)
        if isinstance(at, dict):
            self._place(next(at[k] for k in ("by", "on", "in") if k in at), rows)
        if row["face"] in rows and name not in self._busy:  # 볼 것을 먼저 놓는다(서로 맞물려 있으면 나중에 _turn_late가 돌린다)
            self._busy.add(name)
            self._place(row["face"], rows)
        if name in self.items or name in self.roles:
            return
        (self._actor if row["kind"] in scene.CAST else self._thing)(row)

    def _grid(self, at, wide=1.0):
        if isinstance(at, (list, tuple)):
            return np.array(at, float)
        words = at.split()
        return np.array([sum(COLUMN.get(w, 0) for w in words) * wide, sum(ROW.get(w, 0) for w in words)])

    def _thing(self, row):
        if row["kind"] == "ladder" and self.scene["set"]["kind"] == "moon":  # 달 위에는 다 올라온 윗끝만 솟아 있다
            row = {**row, "tall": 1.0}
        kit = props.make(row, self.time, pool=pools.of(row.get("fill"), row.get("topping")) if self.fresh and "in" in scene.features(row) else None, lid=row["id"] not in self._opened)
        low, high = props.extent(kit)
        item = Item(row, kit, low, high, props.surface(row, high))
        if row["kind"] == "pestle" or row["kind"] in props.GRIP and row.get("fill") == "noodles":
            item.grip = props.GRIP[row["kind"]] * row["size"]
        at, has = row["at"], scene.features(row)
        y, parent = row.get("lift", 0.0), ""
        if isinstance(at, dict) and ("on" in at or "in" in at):
            parent = at.get("on") or at.get("in")
            if parent in self.roles:  # 머리에서 나는 김처럼 사람에게 붙은 흐르는 것
                item.parent, item.rest = parent, move(0, y, 0)
                self.items[row["id"]] = item
                return
            base, slot = self.items[parent], self._slots.get(row["id"], 0.0)
            wide = (base.high[2] - base.low[2]) / 2 * (.62 if "on" in at else .3)
            m = base.rest if not base.parent else self.item(parent, 0)
            yaw = self._face(row, m[0, 3], m[2, 3])
            deep = {"front": .4, "back": -.4}.get(at.get("side"), .08) * base.high[0] if "on" in at else 0
            # 화면의 왼쪽·오른쪽 차례로 놓이게
            flip = 1 if (m[:3, :3] @ [0, 0, 1])[0] >= 0 else -1
            turned = 0.0 if yaw is None else wrap(yaw - math.atan2(-m[2, 0], m[0, 0]))
            item.parent, item.rest = parent, chain(move(deep, base.top + y, slot * wide * flip), turn("y", turned))
            if row["kind"] == "stream" and "on" in at and base.spec["kind"] in props.SPOUT:  # 수도꼭지·샤워기에서 나오는 물
                item.rest = move(*(np.array(props.SPOUT[base.spec["kind"]]) * base.spec["size"] + (0, y, 0)))
            elif "in" in at and "flow" not in has:
                item.rest[1, 3] += self._buoy(base, item, y)
            self.items[row["id"]] = item
            return
        if "wall" in has:
            x = self._grid(at)[0] if not isinstance(at, dict) else self._centre(at["by"])[0] + {"left": -1, "right": 1}.get(at.get("side"), 0) * 1.1
            z, yaw = self.stage.back + .045, FRONT
            if self._bells.get(row["id"]) and isinstance(at, dict):  # 초인종은 문틀 바로 옆
                x, z = self._centre(at["by"])[0] + {"left": -1, "right": 1}.get(at.get("side"), 1) * .66, self.stage.back
            elif row["id"] in self._bells:
                z = self.stage.back
            if row["id"] in self._bells:
                y += self._low_bell(row)
            elif row["kind"] == "door":
                self._shelter(float(x))
        elif isinstance(at, dict):
            x, z, facing = self._beside(at, (high[0], (high[2] - low[2]) / 2), row["id"])
            yaw = self._face(row, x, z) if row["kind"] != "ladder" else self._stand_ladder(x)
            yaw = yaw if yaw is not None else facing if "flat" not in has else FRONT
        else:
            x, z = self._grid(at, 1.15)
            if "seat" in has or row["kind"] in ("shelf", "fridge", "counter", "tv"):
                z -= .35 if z < 0 else 0  # 큰 가구는 벽 쪽으로
            yaw = self._face(row, x, z) if row["kind"] != "ladder" else self._stand_ladder(x)
            if yaw is None:
                yaw = FRONT if abs(x) < .3 or "seat" not in has else FRONT - math.copysign(.6, x)
        if self.stage.inside and "wall" not in has:  # 벽을 뚫지 않게
            half = max(abs(high[0]), abs(low[0])) * abs(math.sin(yaw)) + high[2] * abs(math.cos(yaw))
            if half < 1.8:
                z = max(z, self.stage.back + .04 + half)
            else:  # 방보다 깊은 것을 앞으로 밀면 카메라 뒤로 넘어간다
                self.warnings.append(f"'{row['id']}'이(가) 방보다 깊어요({half * 2:.1f}m). 방을 채우는 물이나 국물은 set.flood로 적어 주세요")
        item.rest = chain(move(x, y, z), turn("y", yaw))
        self.items[row["id"]] = item

    @staticmethod
    def _buoy(base, item, lift):
        """국물·물이 담긴 그릇에 넣은 것이 겉 아래로 사라지지 않게 띄워 올릴 만큼. 이미 겉으로 나와 있으면 0."""
        if base.spec.get("fill") not in foods.LIQUID or base.spec["kind"] not in props.LIQUID_TOP:
            return 0.0
        over = base.top + lift + item.high[1] - props.LIQUID_TOP[base.spec["kind"]] * base.spec["size"]
        want = min(.45 * float(item.high[1]), .03)
        return want - over if over < .006 else 0.0

    def _land(self, rows):
        """잡거나 먹거나 손을 뻗을 물건이 받칠 곳 없이 떠 있으면 바로 아래나 가까운 탁자, 없으면 바닥에 내려놓는다. 0초에 잡는 것이 그 사람 앞에 떠 있으면 처음부터 쥐고 있다.
        스스로 날아오거나 떨어지는 것(moves의 to·shift), 흔들리거나 나중에 나타나는 것(sway·show), 벽에 붙은 것과 손만 뻗는 단추·벽시계는 그대로 둔다."""
        self._bring()
        held, wanted = {a["what"] for a in self.scene["acts"] if a.get("what")}, set()
        for act in self.scene["acts"]:
            to = act.get("to") if act["do"] in ("reach", "pet") else None
            if act["do"] in scene.HANDLES:
                wanted.add(scene.named(act["to"]))
            wanted |= {act.get("what"), to.get("by") or to.get("on") or to.get("in") if isinstance(to, dict) else to if isinstance(to, str) else None}
        for name, item in self.items.items():
            row, has = item.spec, scene.features(item.spec)
            if name not in wanted or item.holds or not row.get("lift") or "small" not in has or item.parent in self.roles or row.get("show") or any({"to", "shift"} & set(m) for m in row.get("moves", [])):
                continue
            m = self.item(name, 0)
            x, y, z = m[:3, 3]
            y += min(float(item.low[1]), 0.0)
            under = [(top, other) for other, base in self.items.items() if other != name and base.parent != name and "flow" not in scene.features(base.spec)
                     for top in [_height(base.kit.array(), self.item(other, 0), x, z)] if top is not None and top < y + .06]
            top, base = max(under, default=(0.0, ""))
            if y - top < .06 or self._in_hand(name):  # 받치는 것이 있다
                continue
            if row.get("sway") or self._on_wall(item) or name not in held and row["kind"] in ("build", "clock"):
                continue
            if (not base or top < .15) and self._in_hand(name, True):  # 옆 받침으로 옮기면 들고 있던 사람이 거기까지 걸어간다
                continue
            if not base or top < .15:  # 바로 아래가 바닥이면 가까운 탁자를 찾는다
                near = []
                for other, table in self.items.items():
                    kind = scene.features(table.spec)
                    built = table.spec["kind"] == "build"  # 지어 만든 탁자·가스레인지
                    if other == name or "on" not in kind or "small" in kind and not built or table.parent or self._goes(other):
                        continue
                    t = self.item(other, 0)
                    local = np.linalg.inv(t) @ (x, 0, z, 1)
                    edge = np.clip(local[[0, 2]], np.maximum(table.low[[0, 2]] * .72, -9), table.high[[0, 2]] * .72)
                    spot = put(t, (edge[0], table.top, edge[1]))
                    if built:
                        spot[1] = _height(table.kit.array(), t, spot[0], spot[2]) or 0.0
                        if not .25 < spot[1] < y + .06 or min(table.high[[0, 2]] - table.low[[0, 2]]) < .2:
                            continue
                    near.append((math.hypot(spot[0] - x, spot[2] - z), spot, other))
                near = [n for n in near if n[0] < .75]
                if near:
                    _, (x, top, z), base = min(near, key=lambda n: n[0])
            x, z = self._aside(name, base, x, top, z)
            item.spec = {k: v for k, v in row.items() if k not in ("lift", "moves")}
            pours = self._pour(name, row.get("moves", []), m[:3, 3] - (x, top, z))
            if pours:
                item.spec["moves"] = pours
            yaw = math.atan2(-m[2, 0], m[0, 0])
            item.parent, item.rest = "", chain(move(x, top, z), turn("y", yaw))
            if base and not pours and self._moves_later(base):
                item.parent, item.rest = base, np.linalg.inv(self.item(base, 0)) @ item.rest
            self._memo.clear()
            self.warnings.append(f"'{name}'이(가) 받칠 곳 없이 공중에 떠 있어 {f"'{base}' 위" if base else '바닥'}에 내려놓았어요{"(reach하는 동안만 들어 기울여요)" if pours else ""}. 들고 있게 하려면 grab을, 둥둥 뜬 것이면 sway float을 적어 주세요")

    def _aside(self, name, base, x, y, z):
        """(x, y, z)에 내려놓으려는 것이 이미 놓인 것과 겹치면 받침(base, 없으면 바닥) 위에서 옆으로 비킨 자리(x, z)."""
        wide, others = float(max(self.items[name].high[[0, 2]])), []
        for other, item in self.items.items():
            p = self.item(other, 0)[:3, 3]
            if other not in (name, base) and not item.holds and "small" in scene.features(item.spec) and abs(p[1] - y) < .1:
                others.append((p[0], p[2], .9 * (wide + float(max(item.high[[0, 2]])))))

        def over(px, pz):
            return sum(max(need - math.hypot(px - a, pz - b), 0) for a, b, need in others)
        if over(x, z) < .02:
            return x, z
        spots, table = [(over(x, z), x, z)], self.items.get(base)
        m = self.item(base, 0) if table else np.eye(4)
        for far in np.arange(.08, .73, .08):
            for way in np.arange(0, 2 * math.pi, math.pi / 6):
                px, pz = x + far * math.cos(way), z + far * math.sin(way)
                if table:
                    local = (np.linalg.inv(m) @ (px, 0, pz, 1))[[0, 2]]
                    high = _height(table.kit.array(), m, px, pz)
                    if (local < table.low[[0, 2]] * .8).any() or (local > table.high[[0, 2]] * .8).any() or high is None or abs(high - y) > .03:
                        continue
                spots.append((over(px, pz) + .15 * far, px, pz))
        return min(spots)[1:]

    def _on_wall(self, item):
        """뒤 벽이나 (방 안이면) 옆 벽에 붙어 있는가: 초인종, 엘리베이터 단추."""
        low, high = props.extent(item.kit)
        corners = [put(item.rest, (x, 0, z)) for x in (low[0], high[0]) for z in (low[2], high[2])]
        left, back, right, _ = self.stage.roam
        return min(c[2] for c in corners) < back or self.stage.inside and (min(c[0] for c in corners) < left or max(c[0] for c in corners) > right)

    def _in_hand(self, name, later=False):
        """0초 무렵에 집는 것이 그 사람 앞에 떠 있으면(이미 들고 있다는 뜻) 처음부터 쥐게 한다. later면 나중에 집는다고 적었어도, 그때까지 다른 데로 가거나
        다른 것을 다루지 않으면 마찬가지로 본다(그 물건 곁으로 가는 걸음은 집으러 가는 것이다)."""
        first = min((n for n, a in enumerate(self.scene["acts"]) if a.get("what") == name), key=lambda n: (self.scene["acts"][n]["start"], n), default=None)
        act = self.scene["acts"][first] if first is not None else {}
        if act.get("do") != "grab" or act["start"] * self.seconds > .35 and (not later or any(
                a is not act and a["who"] == act["who"] and scene.ACTS[a["do"]][4] and a["do"] != "turn" and not (a["do"] in ("walk", "run") and scene.named(a["to"]) == name) and a["start"] <= act["start"] for a in self.scene["acts"])) or any(who == act["who"] for *_, who, _, _ in self._passed):
            return False
        role, item = self.roles[act["who"]], self.items[name]
        c, size = self._centre(name, 0), role.body.size
        gap = math.hypot(c[0] - role.x, c[2] - role.z) - max(item.high[0], item.high[2])
        if gap > .75 * size or not .1 * size < c[1] - role.lift < 1.5 * size:
            return False
        item.spec = {k: v for k, v in item.spec.items() if k != "lift"}
        self._held_first.add(first)
        self._held_first |= {n for n, a in enumerate(self.scene["acts"]) if a["who"] == act["who"] and a["do"] in ("walk", "run") and scene.named(a["to"]) == name and a["start"] <= act["start"]}  # 이미 쥔 것에게 걸어가지 않는다
        self._pass(-1.0, "grab", f"acts[{first}](grab)", act["who"], name, act["who"])
        return True

    def _pour(self, name, moves, up):
        """떠 있던 자리에서 기울여 붓던 병처럼, 사람이 손을 뻗고(reach) 있고 도는(turn) 것이면 손이 닿은 동안만 그 자리(up만큼 옮긴 곳)로 들었다가
        바로 세워 내려놓는다. 아니면 빈 목록."""
        def aimed(to):
            return to == name or isinstance(to, dict) and name in (to.get("by"), to.get("on"), to.get("in"))
        held = [(a["start"], a.get("end") or 1.0) for a in self.scene["acts"] if a["do"] == "reach" and aimed(a["to"]) and self.roles[a["who"]].spec["kind"] not in BEASTS]
        turns = [m for m in moves if "turn" in m]
        if len(held) != 1 or not turns or any(a.get("what") == name for a in self.scene["acts"]):
            return []
        start, end = held[0]
        start, end = start + .3 / self.seconds, min(end, 1.0) - .15 / self.seconds
        quick = .4 / self.seconds
        if end - start < 3 * quick:
            return []
        out = [{"start": start, "end": start + quick, "pace": "soft", "shift": [float(v) for v in up]}]
        for m in turns:
            a = min(max(m["start"], start), end - 1.5 * quick)
            out.append({**m, "start": a, "end": min(max(m["end"], a + quick), end - .5 * quick)})
        return [*out, {"start": end - quick, "end": end, "pace": "soft", "shift": [0.0, 0.0, 0.0]}, {"start": end - quick, "end": end - .2 * quick, "pace": "soft", "turn": [0.0, 0.0, 0.0]}]

    def _moves_later(self, name):
        """스스로 움직이거나 누가 집어 가는 물건인가."""
        spec = self.items[name].spec
        return bool(spec.get("moves") or spec.get("sway")) or any(a.get("what") == name and a["do"] == "grab" for a in self.scene["acts"])

    def _face(self, row, x, z):
        """적어 둔 보는 쪽의 각도. 없거나 볼 것이 아직 놓이지 않았으면 None."""
        face = row["face"]
        if face is None or face in WAYS:
            return WAYS.get(face)
        if face not in self.items and face not in self.roles:
            self._late.append(row["id"])
            return None
        there = self._centre(face)
        yaw = heading(there[0] - x, there[2] - z)
        return self._shown(yaw, x) if row["kind"] in scene.PEOPLE else yaw

    def _turn_late(self, rows):
        """놓을 때는 볼 것이 없던 것들을 이제 그쪽으로 돌린다."""
        for name in self._late:
            if name in self.roles:
                role = self.roles[name]
                role.yaw = self._face(rows[name], role.x, role.z)
                role.begin = (role.x, role.z, role.yaw, role.lift)
            elif not self.items[name].parent:
                item = self.items[name]
                x, _, z = item.rest[:3, 3]
                item.rest = chain(move(*item.rest[:3, 3]), turn("y", self._face(rows[name], x, z)))

    def _when(self, name):
        """자리를 물을 때: 스스로 움직이는 물건은 지금 끼우고 있는 행동의 때, 나머지는 처음."""
        return self._clock if self._goes(name) else 0

    def _goes(self, name):
        """스스로(또는 받치는 것이) 움직이는 물건인가."""
        while name in self.items:
            if self.items[name].change:
                return True
            name = self.items[name].parent
        return False

    def _changes(self, rows):
        """시간에 따라 바뀌는 물건과 조각의 Change를 만든다. moves의 to는 옮길 만큼으로 푼다."""
        made = {}
        for name, item in self.items.items():
            row = item.spec
            if row.get("moves") or row.get("sway") or row.get("show") and "flow" not in scene.features(row):
                goals = {i: self._goal(name, m["to"]) for i, m in enumerate(row.get("moves", [])) if "to" in m}
                made[name] = Change(row, self.seconds, item.low, item.high, self.drift + 1.7 * len(made), goals.items())
            if any(k in part for part in row.get("parts", []) for k in ("moves", "sway", "show")):
                halves = item.kit.array()[:, [3, 7, 11]]  # 조각 하나가 한 줄이다
                item.parts = [Change(part, self.seconds, -half, half, self.drift + .9 * i) if {"moves", "sway", "show"} & set(part) else None for i, (part, half) in enumerate(zip(row["parts"], halves))]
        for name, change in made.items():  # 다 풀고 나서 단다(자리를 묻는 동안은 모두 처음 자리에 있게)
            self.items[name].change = change
            if self.items[name].spec.get("moves") and self.items[name].parent in self.roles:
                self.warnings.append(f"'{name}'은(는) 인물에게 붙어 있어 그 인물을 따라다녀요")

    def _goal(self, name, to):
        """moves의 to → 처음 자리에서 옮길 만큼(오른쪽·위·앞)."""
        item, start = self.items[name], self.item(name, 0)[:3, 3]
        if isinstance(to, dict) and ("on" in to or "in" in to):
            base = to.get("on") or to.get("in")
            return put(self.item(base, 0), (0, self.items[base].top, 0)) - start if base in self.items else put(self.root_matrix(self.roles[base], 0), (0, 0, 0)) - start
        if isinstance(to, dict):
            x, z, _ = self._beside(to, (item.high[0], (item.high[2] - item.low[2]) / 2), name)
        else:
            x, z = self._grid(to, 1.15)
        return np.array([x, 0, z]) - start

    def water(self, t):
        """그 시각의 물 높이(없으면 0)."""
        flood = self.scene["set"].get("flood")
        if not flood:
            return 0.0
        return lerp(flood["from"], flood["height"], rise(flood["start"] * self.seconds, flood["end"] * self.seconds, t))

    def _board(self):
        """움직이는 물건 위의 인물은 그것을 타고 있다."""
        for role in self.roles.values():
            at = role.spec["at"]
            name = (at.get("on") or at.get("in")) if isinstance(at, dict) else None
            if name in self.items and self._goes(name):
                self._ride(role, -math.inf, name, 0.0)

    def _ride(self, role, start, name, at):
        """at때의 자리에 맞춰 탄다. 처음부터 탄 것은 기울지 않은 갑판에 선 것으로 본다."""
        deck = self.deck(name, at)
        if start == -math.inf:
            deck = chain(move(*deck[:3, 3]), turn("y", math.atan2(-deck[2, 0], deck[0, 0])))
        role.rides.append([start, math.inf, name, np.linalg.inv(deck)])

    def aboard(self, role, t=math.inf):
        """그때 타고 있는 것의 이름. 없으면 빈 말. t를 안 주면 시간표를 짜는 지금."""
        return next((name for a, b, name, _ in role.rides if (b == math.inf if t == math.inf else a <= t < b)), "")

    def deck(self, name, t):
        """그 물건의 윗면을 따라가는 자리(부풀면 함께 오른다)."""
        item, m = self.items[name], self.item(name, t)
        state = self._state(name, t)
        return m if state is None else m @ move(0, float(item.top * (state.grow[1] - 1) + state.off[1]), 0)

    def _state(self, name, t):
        """그 시각의 변화(Change.State). 바뀌지 않는 물건이면 None."""
        item = self.items[name]
        if item.change is None:
            return None
        key = ("state", name, round(t, 5))
        if key not in self._memo:
            calm = 1.0
            if item.holds:
                calm = 1 - rise(item.holds[0][0] - .3, item.holds[0][0], t)
            if item.change.sway[0] == "float" and "flood" in self.scene["set"] and not item.parent:
                calm *= .15 + .85 * rise(-.02, .08, self.water(t) - self._draft(item) - item.rest[1, 3])
            self._memo[key] = item.change.at(t, calm)
        return self._memo[key]

    @staticmethod
    def _draft(item):
        """물에 떴을 때 잠기는 깊이."""
        return (.11 if item.spec["kind"] == "boat" else min(.3 * float(item.high[1]), .12)) * (item.spec["size"] if item.spec["kind"] == "boat" else 1)

    def _centre(self, name, t=None):
        """그것의 가운데(세계 좌표)."""
        if name in self.items:
            item = self.items[name]
            t = t if t is not None else self._when(name)
            state = self._state(name, t)
            return put(self.item(name, t), (0, item.middle, 0) if state is None else np.array([0, item.middle, 0]) * state.grow + state.off)
        role = self.roles[name]
        return np.array([role.x, role.lift + role.body.size * .4, role.z])

    def _size(self, name, way):
        """그것의 가운데에서 way(세계 각도) 쪽으로 몸이 뻗은 길이."""
        if name in self.items:
            item = self.items[name]
            m = self.item(name, self._when(name))
            local = wrap(way - math.atan2(-m[2, 0], m[0, 0]))
            hx, hz = max(item.high[0], -item.low[0]), max(item.high[2], -item.low[2])
            c, s = abs(math.cos(local)), abs(math.sin(local))
            return min(hx / max(c, 1e-6), hz / max(s, 1e-6))
        role = self.roles[name]
        local = abs(wrap(way - role.yaw))
        front, side = (.42, .2) if role.beast else ({"stand": .2, "sit": .6, "chair": .5}.get(role.pose, .55), .28)
        return role.body.size * lerp(front, side, min(local, math.pi - local) / (math.pi / 2))

    def _beside(self, at, half, me, reach=None):
        """그것의 곁에 설 자리: (x, z, 그것을 보는 각도). 막혀 있으면 둘레를 돌며 빈 곳을 찾는다."""
        name, side = at["by"], at.get("side")
        c = self._centre(name)
        if side:
            base = WAYS[side]
        elif name in self.roles:
            base = self.roles[name].yaw
            if abs(wrap(base - FRONT)) < .75:  # 카메라를 보고 있으면 앞을 막지 않게 옆 앞쪽으로(오던 쪽에서)
                mine = self.roles.get(me)
                right = (mine.x if mine and mine.begin else self._hint(me, c[0])) >= c[0]
                base = FRONT + (1.05 if right else -1.05)
        else:
            m = self.item(name, self._when(name))
            base = math.atan2(-m[2, 0], m[0, 0]) if "seat" in scene.features(self.items[name].spec) or self.items[name].high[2] > .4 else None
            if base is None:  # 작은 물건은 방 가운데 쪽에서, 몸이 옆으로 보이게
                base = 0.0 if c[0] <= .3 else math.pi
                base += -.35 if base == 0 else .35
        best = None
        for off in AROUND:
            way = base + off
            far = reach if reach else self._size(name, way) + half[0] + at.get("gap", .1)
            x, z = c[0] + far * math.cos(way), c[2] - far * math.sin(way)
            bad = self._crowd(x, z, half[1], {me, name}) + abs(off) * .15 + (0 if side else self._backing(me, x, z, c))
            if best is None or bad < best[0] - 1e-9:
                best = bad, x, z, way + math.pi
        yaw = wrap(best[3])
        return best[1], best[2], self._shown(yaw, best[1]) if self._person(me) else yaw

    def _backing(self, me, x, z, aim):
        """2판: (x, z)에 서서 aim을 다루면 카메라에 등을 보이는 정도(그 앞을 가로막기도 한다)."""
        far = math.hypot(x - aim[0], z - aim[2])
        return 1.1 * max((z - aim[2]) / max(far, 1e-6) - .15, 0) if self.fresh and self._person(me) else 0.0

    def _person(self, name):
        return any(row["id"] == name and row["kind"] in scene.PEOPLE for row in self.scene["cast"])

    def _hint(self, me, x):
        """아직 자리가 없는 인물·물건이 설 쪽: 화면 가운데 쪽."""
        return x + (1 if x <= .2 else -1)

    def _crowd(self, x, z, room, but):
        """그 자리가 얼마나 막혔는가(0=비었음)."""
        roam, bad = self.stage.roam, 0.0
        bad += 4 * (max(roam[0] - x, 0) + max(x - roam[2], 0) + max(roam[1] - z, 0) + max(z - roam[3], 0))
        for block in self._blocks(but):
            moved = walk.push_out(np.array([[x, z]]), [block], room)[0]
            bad += 3 * float(np.hypot(*(moved - (x, z))))
        for name, role in self.roles.items():
            if name not in but:
                bad += 3 * max(0, room + role.body.WIDTH * role.body.size * 1.25 - math.hypot(role.x - x, role.z - z))
        return bad

    def _blocks(self, but=()):
        """바닥에 있는 것들이 막는 네모."""
        out = []
        for name, item in self.items.items():
            has = scene.features(item.spec)
            if name in but or item.parent or {"flat", "wall", "flow"} & set(has) or item.holds or item.spec.get("lift", 0) > 1.5:
                continue
            m = item.rest if item.change is None else self.item(name, self._clock)
            c = put(m, ((item.high[0] + item.low[0]) / 2, 0, (item.high[2] + item.low[2]) / 2))
            half = (item.high - item.low) / 2
            if item.spec["kind"] in ("tree", "street_lamp", "lamp", "pine"):
                half = np.minimum(half, .18)
            out.append((c[0], c[2], math.atan2(-m[2, 0], m[0, 0]), half[0], half[2]))
        return out + self._fixed + ([self._hut] if self._hut else [])

    def _actor(self, row):
        body = actors.make(row)
        role = Role(row, body, seed=len(self.roles) + 1, loud=self.fresh)
        at = row["at"]
        self.roles[row["id"]] = role
        half = (.42 if role.beast else .22) * body.size, body.WIDTH * body.size
        ask = row["pose"]
        aim = next((a for a in self.scene["acts"] if a["who"] == row["id"] and scene.ACTS[a["do"]][4]), None)
        role.pose = ask
        if isinstance(at, dict) and ("on" in at or "in" in at):
            if "in" in at:
                at = {"on": at["in"]}
            has = scene.features(self.items[at["on"]].spec)
            if not role.beast and "seat" in has and ask == "stand":
                role.pose = ask = "sit"
            role.x, role.z, role.yaw, role.lift, role.pose = self._seat(role, at["on"], ask)
            role.seat = at["on"] if "seat" in has or role.lift > LOW else ""
        elif isinstance(at, dict):
            name = at["by"]
            reach = self._reach(role, name) if aim and aim.get("what") in (name, *[n for n, i in self.items.items() if i.parent == name]) and aim["do"] in ("eat", "grab") else None
            role.x, role.z, role.yaw = self._beside(at, half, row["id"], reach)
        else:
            role.x, role.z = self._stand_at(at, row["id"], half[1])
            role.yaw = FRONT + (.5 if role.x <= 0 else -.5)
        self._line_up(role)
        face = self._face(row, role.x, role.z)
        if face is not None:
            role.yaw = face
        elif self.new and any(a["who"] == row["id"] and a["do"] in ("look", "surprise") and a.get("to") == "moon" for a in self.scene["acts"]):  # 뒤에 뜬 달을 올려다볼 사람은 옆으로 선다
            role.yaw = FRONT + (1.5 if role.x <= 0 else -1.5)
        if row["id"] in self._answers:
            self._behind(role)
        role.begin = (role.x, role.z, role.yaw, role.lift)
        role.first = self._posture(role, role.pose)

    def _stand_at(self, at, me, room):
        """이름난 자리에 선 사람의 (x, z). 여럿이면 가운데로 모으되, 가구에 걸리면 비켜설 만큼만 도로 벌린다."""
        if self._gather == 1 or isinstance(at, (list, tuple)):
            return self._grid(at)
        best = None
        for k in np.linspace(self._gather, 1.0, 6):
            spot = self._grid(at) * (k, lerp(1.0, k, .7))
            bad = self._crowd(*spot, room, {me}) + .12 * (k - self._gather)
            if best is None or bad < best[0]:
                best = bad, spot
        return best[1]

    def _shown(self, yaw, x, side=0, most=1.13):
        """2판: 물건 쪽으로 돌아서도 얼굴이 보이게, 뒤 벽을 보는 각도를 옆모습 조금 뒤까지로 막는다(손은 허리를 돌려 닿는다). side: 물건이 몸의 어느 쪽인지 정해 둘 때 1이면 왼쪽."""
        if not self.fresh:
            return yaw
        back = wrap(yaw - math.pi / 2)
        if abs(back) >= most:
            return yaw
        way = side or (1 if back > .12 else -1 if back < -.12 else 1 if x > 0 else -1)
        return wrap(math.pi / 2 + way * most)

    def _seat(self, role, name, ask):
        """앉거나 엎드릴 자리: (x, z, 각도, 바닥 높이, 자세 이름)."""
        item, size = self.items[name], role.body.size
        m = self.item(name, self._when(name))
        yaw, slot = math.atan2(-m[2, 0], m[0, 0]), self._slots.get(role.spec["id"], 0.0)
        flip = 1 if (m[:3, :3] @ [0, 0, 1])[0] >= 0 else -1
        ground = m[1, 3] if self._goes(name) or item.spec.get("lift") else 0.0
        back, wide = props.SEATS.get(item.spec["kind"], (0, (item.high[2] - item.low[2]) * .6))
        spot = [back, item.top, slot * wide / 2 * item.spec["size"] * flip]
        pose, lift = ask, item.top + ground
        if not role.beast and ask == "sit" and "seat" in scene.features(item.spec):
            pose, lift = "chair", ground
            spot[0] = back - .02
            if item.spec["kind"] == "bed":  # 침대는 옆에 걸터앉는다
                spot, yaw = [.2, item.top, .5 * item.spec["size"]], yaw - math.pi / 2
        elif not role.beast and ask in ("lie", "sleep"):
            spot[0] = 0
            if item.spec["kind"] == "sofa":
                yaw, spot[2] = yaw - math.pi / 2 * flip, 0
        elif role.beast and item.spec["kind"] == "sofa":
            yaw -= .5 * flip
        x, _, z = put(m, spot)
        return x, z, wrap(yaw), lift, pose

    def _posture(self, role, name, seat=None):
        """이름난 자세의 관절 값. 의자에 앉을 때는 앉는 높이에 맞춘다."""
        p = role.body.base(name)
        if name == "chair":
            top = self.items[seat or role.seat].top / role.body.size
            p["y"] = top + .085
            foot = max(p["y"] - .27 - .085, 0)
            p["feet"] = np.array([(.35, foot, -.095), (.35, foot, .095)])
            p["hands"] = np.array([(.23, p["y"] + .1, -.12), (.23, p["y"] + .1, .12)])
        return p

    def _decorate(self):
        """딸린 장식: 이야기의 물건·인물과 겹치면 뺀다."""
        taken = [(b[0], b[1], math.hypot(b[3], b[4])) for b in self._blocks()] + [(r.x, r.z, .35 * r.body.size) for r in self.roles.values()]
        big = [b for b in self._blocks() if max(b[3], b[4]) > 1.6]  # 방을 채우는 것까지 동그라미로 보면 벽 장식이 모두 빠진다
        taken = [(b[0], b[1], math.hypot(b[3], b[4])) for b in self._blocks() if b not in big] + taken[len(self._blocks()):]
        taken += [(i.rest[0, 3], i.rest[2, 3], .55) for i in self.items.values() if not i.parent and "wall" in scene.features(i.spec)]
        flat = any("flat" in scene.features(i.spec) for i in self.items.values())
        self._fixed, fixed = [], []
        for spec, at, yaw in self._chosen(taken):
            x, z = at
            has = scene.THINGS[spec["kind"]][3].split()
            z = self.stage.back + .045 if z is None else z
            kit = props.make(spec, self.time)
            low, high = props.extent(kit)
            r = math.hypot(high[0], high[2]) * .8
            if "chosen" in spec:
                pass
            elif "flat" in has:
                if flat:
                    continue
            elif "wall" in has and any(abs(x - a) < c + .5 and b < self.stage.back + 1 and c > .75 for a, b, c in taken) or any(math.hypot(x - a, z - b) < r + c for a, b, c in taken) or "wall" not in has and any(
                    float(np.hypot(*(walk.push_out(np.array([[x, z]]), [b], r)[0] - (x, z)))) > .05 for b in big):
                continue
            m = chain(move(x, spec.get("up", 0.0), z), turn("y", yaw))
            kit.owner = "set"
            kit.owners = [""] * len(kit)
            self.stage.kit.join(kit, m)
            if not {"flat", "wall"} & set(has) and "up" not in spec:
                half = (high - low) / 2 if spec["kind"] not in ("tree", "street_lamp", "lamp", "pine") else np.full(3, .2)
                fixed.append((x, z, yaw, half[0], half[2]))
        self._fixed = fixed

    def _chosen(self, taken):
        """놓을 장식. 자리가 하나뿐인 처음 세트의 것은 _decorate가 거르고, 자리 목록이 있는 것(places.py)은 여기서 빈 자리를 고른다.
        이야기에 같은 물건이 있으면 빼고, 같은 group(책상과 의자)은 하나라도 놓지 못하면 함께 뺀다."""
        out, gone, used = [], set(), {i.spec["kind"] for i in self.items.values()}
        goals = [tuple(self._grid(v)) for a in self.scene["acts"] if a["do"] in ("walk", "run") for v in (a["to"], *a.get("via", ())) if not isinstance(v, dict) and not (isinstance(v, str) and v in {**self.items, **self.roles})]
        busy = [b for b in self._blocks()] + [(r.x, r.z, 0.0, .3 * r.body.size, .3 * r.body.size) for r in self.roles.values()] + [(x, z, 0.0, .28, .28) for x, z in goals]
        busy += [(self.items[a["to"]].rest[0, 3], self.items[a["to"]].rest[2, 3] + .5, 0.0, .8, .5) for a in self.scene["acts"] if a["do"] == "knock"]  # 두드리고 나오는 문 앞을 비운다
        busy += [(side * self.stage.roam[2], .3, 0.0, 1.3, 1.5) for a in self.scene["acts"] if a["do"] == "strike" and "wall" in a["to"] for side in {"left wall": (-1,), "right wall": (1,)}.get(a["to"], (-1, 1))]  # 치는 벽 앞도
        walls = [(i.rest[0, 3], (i.high[2] - i.low[2]) / 2) for i in self.items.values() if not i.parent and "wall" in scene.features(i.spec)]
        flats = [(i.rest[0, 3], i.rest[2, 3], 0.0, i.high[0], i.high[2]) for i in self.items.values() if not i.parent and "flat" in scene.features(i.spec)]
        for spec, spots, yaw in self.stage.decor:
            if isinstance(spots, tuple):
                out.append((spec, spots, yaw))
                continue
            has, group = scene.THINGS[spec["kind"]][3].split(), spec.get("group")
            low, high = props.extent(props.make(spec, self.time))
            middle, half = (low + high) / 2, (high - low) / 2
            found = None
            for x, z in spots if spec["kind"] not in used or spec["kind"] in ("plant", "box", "cup", "bottle") else ():
                if "wall" in has:
                    tall = [b for b in busy if low[1] < 1.2 and b[1] < self.stage.back + .9 or math.hypot(b[3], b[4]) > 1.6]
                    if all(abs(x - a) > half[2] + w + .04 for a, w in walls) and not any(_meet(b, (x, self.stage.back + .1, yaw, .08, half[2])) for b in tall):
                        found = x, z
                else:
                    c = put(turn("y", yaw), (middle[0], 0, middle[2]))
                    mine = (x + c[0], z + c[2], yaw, half[0] + .03, half[2] + .03)
                    if not any(_meet(b, mine) for b in (flats if "flat" in has else busy)):
                        found = x, z
                if found:
                    break
            if found is None and group:
                gone.add(group)
            elif found:
                out.append(({**spec, "chosen": True}, found, yaw))
        return [o for o in out if o[0].get("group") not in gone or o[0].get("group") is None]

    # ---------------------------------------------------------------- 행동 → 시간표
    def _act(self, acts):
        numbered = sorted(((n, a) for n, a in enumerate(acts) if n not in self._held_first), key=lambda p: (p[1]["start"], p[0]))
        for n, act in numbered:
            role, do = self.roles[act["who"]], act["do"]
            text, _, _, _, body, usual = scene.ACTS[do]
            where = f"acts[{n}]({do})"
            t0 = act["start"] * self.seconds
            later = [a["start"] * self.seconds for _, a in numbered if a["who"] == act["who"] and scene.ACTS[a["do"]][4] and a["start"] > act["start"]] if body else []
            t1 = act["end"] * self.seconds if act.get("end") is not None else min([self.seconds, *later]) if usual is None else t0 + usual
            if body:
                if role.free > t0 + .02:
                    self.warnings.append(f"{where}: 앞의 행동이 끝난 {role.free / self.seconds:.2f}부터 시작해요")
                    t0 = role.free
                t1 = max(t1, t0 + min(.35, usual or .35))
                if t0 > self.seconds - .05:
                    self.warnings.append(f"{where}: 남은 시간이 없어 뺐어요")
                    continue
                role.free = t1
            self._memo.clear()
            self._kept.clear()
            self._clock = min(t1 if do in ("walk", "run", "sit", "lie", "sleep") else t0, self.seconds)
            self._do(do, where, role, act, t0, t1, [a for _, a in numbered if a["who"] == act["who"] and scene.ACTS[a["do"]][4] and a["start"] >= act["start"] and a is not act])
            if body:
                role.last = do
        self._clock = 0.0
        self._memo.clear()
        self._kept.clear()

    def _pass(self, at, kind, where, who, what, to=None, down=None):
        """물건이 손을 바꾼다. 행동이 밀릴 수 있어 적힌 차례가 아니라 시각 차례로 끼운다."""
        insort(self.items[what].holds, (at, to, down), key=lambda h: h[0])
        self._passed.append((at, len(self._passed), kind, where, who, what, to))

    def _check_hands(self):
        """밀린 행동 때문에 같은 때 둘이 들거나, 없는 것을 내려놓게 되지 않았는지 시각 차례로 따라가 본다."""
        holder, hand = {}, {}
        tip = "앞의 행동이 밀려 차례가 어긋났어요. start를 늦추거나 앞의 행동을 줄여 주세요"
        for _, _, kind, where, who, what, to in sorted(self._passed):
            if kind == "grab" and holder.get(what) not in (None, who):
                self.problems.append(f"{where}: 그때는 {holder[what]}가 아직 '{what}'을(를) 들고 있어요. {tip}")
            elif kind == "grab" and hand.get(who) not in (None, what):
                self.problems.append(f"{where}: 그때는 {who}가 아직 '{hand[who]}'을(를) 들고 있어요. {tip}")
            elif kind != "grab" and holder.get(what) != who:
                self.problems.append(f"{where}: 그때는 {who}가 '{what}'을(를) 들고 있지 않아요. {tip}")
            elif kind == "give" and hand.get(to):
                self.problems.append(f"{where}: 그때는 {to}가 아직 '{hand[to]}'을(를) 들고 있어요. {tip}")
            else:
                if holder.get(what):
                    hand[holder[what]] = None
                holder[what] = to
                if to:
                    hand[to] = what
                continue
            return

    def _do(self, do, where, role, act, t0, t1, later):
        if do in ("walk", "run"):
            self._travel(where, role, act, t0, t1, later, do == "run")
        elif do == "turn":
            if self.aboard(role):  # 타고 있으면 내리지 않고 그 자리에서 돈다
                yaw = self._real(role, t0)[2]
                here = (role.x, role.z, role.yaw, role.lift)
                role.yaw = wrap(role.yaw + wrap(self._way(role, act["to"], t0) - yaw))
                role.slides.append((t0, t1, here, (role.x, role.z, role.yaw, role.lift), 0.0))
                return
            begin = self._up(role, t0, t1)
            goal = self._way(role, act["to"], t0)
            self._go(where, role, begin, t1, (role.x, role.z, goal))
        elif do in ("stand", "sit", "lie", "sleep"):
            self._settle(where, role, do, act.get("on"), t0, t1)
        elif do == "look":
            role.looks.append((t0, act["to"]))
        elif do in ("eat", "grab", "drop", "give"):
            self._handle(do, where, role, act, t0, t1)
        elif do in ("pour", "add", "stack", "knock", "strike", "pound", "climb", "steady"):
            getattr(self, "_do_" + do)(where, role, act, t0, t1)
        elif do in ("reach", "pet"):
            if do == "pet":
                t0 = self._closer(where, role, act["to"], t0, t1)
            role.overlays.append((do, t0, t1, {"to": act["to"]}))
            if not isinstance(act["to"], str) or act["to"] not in scene.SPOTS:
                role.looks.append((t0, act["to"]))
        elif do == "feel":
            role.moods.append((t0, t1 if act.get("end") is not None else math.inf, {**actors.CALM, **actors.MOODS[act["mood"]]}))
        else:
            if do == "surprise" and act.get("to"):
                role.looks.append((t0, act["to"]))
            role.overlays.append((do, t0, t1, {}))

    def _way(self, role, to, t):
        """to 쪽을 보는 각도."""
        if to == "camera":
            return FRONT
        if isinstance(to, str) and to in WAYS:
            return WAYS[to]
        aim = self._aim(to, t, role.spec["id"])
        x, z, yaw, _ = self._real(role, t)
        return yaw if aim is None else heading(aim[0] - x, aim[2] - z) if role.beast else self._shown(heading(aim[0] - x, aim[2] - z), x)

    def _real(self, role, t):
        """시간표를 짜는 지금의 (x, z, 각도, 높이). 타고 있으면 그때의 세계 자리."""
        return self.root(role, t)[:4] if self.aboard(role) else (role.x, role.z, role.yaw, role.lift)

    def _pose_to(self, role, name, t0, t1, seat=None):
        role.poses.append((t0, t1, self._posture(role, name, seat)))
        role.pose = name

    @staticmethod
    def _hop(lift):
        return min(.04 + .5 * lift, .14) if lift > LOW else 0.0

    def _up(self, role, t0, t1):
        """걷거나 돌기 전에 일어선다. 올라앉아 있었으면 먼저 내려온다. 돌려주는 값: 움직이기 시작할 수 있는 시각."""
        seat = self.aboard(role)
        if seat:  # 내린다: 여기부터는 세계의 자리로 셈한다
            role.x, role.z, role.yaw, role.lift = self.root(role, t0)[:4]
            role.rides[-1][1] = t0
            role.seat = role.seat or seat
        if role.seat:
            item = self.items[role.seat]
            m = self.item(role.seat, self._when(role.seat) and t0)
            front = math.atan2(-m[2, 0], m[0, 0]) if role.beast else role.yaw
            far = .36 * role.body.size if role.pose == "chair" else item.high[0] + .3 * role.body.size
            end = min(t0 + .55, lerp(t0, t1, .45))
            here = (role.x, role.z, role.yaw, role.lift)
            role.x, role.z, role.yaw, role.lift = role.x + far * math.cos(front), role.z - far * math.sin(front), front if role.beast else role.yaw, 0.0
            role.slides.append((t0, end, here, (role.x, role.z, role.yaw, 0.0), self._hop(here[3])))
            self._pose_to(role, "stand", t0, end)
            role.seat = ""
            return end
        if role.pose != "stand":
            end = min(t0 + (.9 if not role.beast and role.pose in ("lie", "sleep") else .45), lerp(t0, t1, .4))
            self._pose_to(role, "stand", t0, end)
            return end
        return t0

    def _go(self, where, role, t0, t1, goal, via=(), run=False, but=()):
        """goal(x, z, 각도)까지. 가는 동안의 자리를 role.trips에 담는다."""
        blocks = [b for b in self._blocks(but)]
        blocks += [(r.x, r.z, r.yaw, .3 * r.body.size, .2 * r.body.size) for n, r in self.roles.items() if r is not role and n not in but and not r.seat]
        # 끝이나 시작을 품은 네모는 빼지 않으면 길이 튄다
        room = role.body.WIDTH * role.body.size
        ends = [np.array([[role.x, role.z]]), np.array([[goal[0], goal[1]]])]
        blocks = [b for b in blocks if all(np.allclose(walk.push_out(p, [b], room * .6), p) for p in ends)]
        made, share = walk.trip(role.body, t0, t1, (role.x, role.z, role.yaw), goal, via, blocks, self.stage.roam, run)
        if share < .97:
            self.warnings.append(f"{where}: 시간이 모자라 {share * 100:.0f}%만 가요. end를 늦추거나 더 가까운 곳으로 보내 주세요")
        elif goal[2] is not None and abs(wrap(goal[2] - made.track[-1, 2])) > .35:
            self.warnings.append(f"{where}: 시간이 모자라 다 돌지 못해요. end를 늦춰 주세요")
        role.went = where, share
        role.trips.append(made)
        role.lift = 0.0
        role.x, role.z, role.yaw = made.track[-1, 0], made.track[-1, 1], wrap(made.track[-1, 2])
        return made

    def _travel(self, where, role, act, t0, t1, later, run):
        begin = self._up(role, t0, t1)
        me, to = role.spec["id"], act["to"]
        half = (.42 if role.beast else .22) * role.body.size, role.body.WIDTH * role.body.size
        after = later[0] if later else {}
        name = to.get("by") or to.get("on") or to.get("in") if isinstance(to, dict) else None
        aim = after.get("what") if after.get("do") in ("eat", "grab") else after.get("to") if after.get("do") in ("drop", "give", "pour", "add", "stack") else None
        aim = aim.get("by") or aim.get("on") or aim.get("in") if isinstance(aim, dict) else aim
        family = {name, *(n for n, i in self.items.items() if i.parent == name)}
        seat = after.get("on") if after.get("do") in ("sit", "lie", "sleep") else None
        seat = seat or (to["on"] if isinstance(to, dict) and "on" in to and "seat" in scene.features(self.items[to["on"]].spec) else None)
        if seat and (name in (seat, None)):
            goal = self._before_seat(role, seat)
            but = (seat,)
        elif name and "on" in to and self._goes(name) and self.aboard(role) == name:
            self.warnings.append(f"{where}: {me}는 이미 '{name}'에 타고 있어요")
            return
        elif name and "on" in to and self._goes(name):  # 탈것에 오른다
            goal = self._before_seat(role, name)
            split = lerp(begin, t1, .7)
            self._go(where, role, begin, split, goal, run=run, but=(name,))
            self._get_on(role, name, "stand", split, t1)
            return
        elif name and "on" in to and "flat" in scene.features(self.items[name].spec):
            c = self._centre(name)
            goal, but = (c[0], c[2], self._way(role, name, t0)), (name,)
        elif name and after.get("do") == "knock" and after["to"] == name:
            goal, but = self._doorstep(role, name)[0], (name,)
        elif name:
            reach = self._reach(role, aim) if aim in family and aim is not None and not self._huge(name) else None
            goal = self._beside({"by": name, **{k: to[k] for k in ("side", "gap") if k in to}}, half, me, reach)
            but = (name,)
        else:
            x, z = self._grid(to)
            if self._gather != 1 and not isinstance(to, (list, tuple)):
                x, z = self._stand_at(to, me, half[1])
            goal, but = (x, z, None), ()
        if act.get("face"):
            face = act["face"]
            goal = (goal[0], goal[1], WAYS[face] if face in WAYS else self._toward(role, face, goal[0], goal[1]))
        elif goal[2] is None:
            goal = (goal[0], goal[1], heading(goal[0] - role.x, goal[1] - role.z) if math.hypot(goal[0] - role.x, goal[1] - role.z) > .05 else role.yaw)
        via = [self._grid(v) if not isinstance(v, dict) else np.array(self._beside({"by": v.get("by") or v.get("on") or v.get("in")}, half, me)[:2]) for v in act.get("via", [])]
        self._go(where, role, begin, t1, goal, via, run, but)

    def _toward(self, role, name, x, z):
        """(x, z)에 선 role이 그것을 다루거나 볼 때의 각도."""
        c = self._centre(name)
        yaw = heading(c[0] - x, c[2] - z)
        return yaw if role.beast else self._shown(yaw, x)

    def _before_seat(self, role, seat):
        x, z, yaw, _, pose = self._seat(role, seat, "sit")
        far = .36 * role.body.size if pose == "chair" else self.items[seat].high[0] + .32 * role.body.size
        return x + far * math.cos(yaw), z - far * math.sin(yaw), yaw if pose == "chair" else wrap(yaw + math.pi)

    def _settle(self, where, role, ask, on, t0, t1):
        if ask == "stand":
            boat = self.aboard(role)
            if boat and "seat" not in scene.features(self.items[boat].spec):  # 배에서는 내리지 않고 그 자리에서 일어선다
                self._pose_to(role, "stand", t0, t1)
                return
            self._up(role, t0, t1)
            return
        if on and on != role.seat and on != self.aboard(role):
            begin = self._up(role, t0, t1)
            ready = self._before_seat(role, on)
            gap = math.hypot(ready[0] - role.x, ready[1] - role.z)
            if gap > .12 or abs(wrap(ready[2] - role.yaw)) > .3:
                split = lerp(begin, t1, .5)
                need = gap / (role.body.RUN * role.body.size)
                if need > split - begin:
                    self._far(where, role, on, on, gap)
                    return
                begin = min(self._go(where, role, begin, split, ready, but=(on,)).t1, split)
            self._get_on(role, on, ask, begin, t1)
            return
        self._pose_to(role, "chair" if ask == "sit" and role.pose == "chair" else ask, t0, t1, role.seat)

    def _get_on(self, role, on, ask, t0, t1):
        """t0~t1 동안 on 위로 올라간다. 움직이는 것이면 그때부터 타고 간다."""
        x, z, yaw, lift, pose = self._seat(role, on, ask)
        here = (role.x, role.z, role.yaw, role.lift)
        role.slides.append((t0, t1, here, (x, z, role.yaw + wrap(yaw - role.yaw), lift), self._hop(lift)))
        role.x, role.z, role.yaw, role.lift, role.seat = x, z, yaw, lift, on
        self._pose_to(role, pose, t0, t1, on)
        if self._goes(on):
            self._ride(role, t1, on, min(t1, self.seconds))

    # ---- 물건 다루기
    def _reach(self, role, name):
        """그것을 물거나 집을 때 몸 가운데와 그것 사이의 거리."""
        size = role.body.size
        if name in self.roles:
            other = self.roles[name]
            return (.38 if role.beast else .42) * size + (.5 if other.beast else .32) * other.body.size + (.12 if other.pose in ("chair", "sit") else 0)
        item = self.items[self._root(name)] if name in self.items else None
        if role.beast:
            return role.body.REACH * size
        half = min(max(item.high[0], .05), .4) if item else .05
        return max(half + .2 * size, .36 * size)

    def _root(self, name):
        while self.items[name].parent in self.items and not self.items[name].holds:  # 집어 옮긴 것은 이제 담겨 있지 않다
            name = self.items[name].parent
        return name

    def _huge(self, name):
        """바닥에 선 채로 가운데까지 손이 닿지 않는 큰 물건인가."""
        return name in self.items and not self.items[name].parent and min(self.items[name].high[0], self.items[name].high[2]) > .45

    def _far(self, where, role, name, base, gap):
        """닿지 않을 만큼 멀다. 앞에 이미 walk가 있으면 또 넣으라고 하지 않는다."""
        me, (walked, share) = role.spec["id"], role.went
        text = f"{where}: {me}가 '{name}'에서 {gap:.1f}m 떨어져 있어요. "
        if walked and share < .97:
            text += f"앞의 {walked}가 시간이 모자라 {share * 100:.0f}%만 갔어요. walk를 더 넣지 말고 그 walk의 end를 늦추거나 더 가까운 곳에서 시작하게 해 주세요"
        elif role.last in ("walk", "run"):
            text += f"앞의 {walked}가 다른 곳으로 가요. 그 to를 {{\"by\":\"{base}\"}}로 바꿔 주세요"
        else:
            text += f"앞에 {{\"who\":\"{me}\",\"do\":\"walk\",\"to\":{{\"by\":\"{base}\"}}}}를 넣어 주세요"
        self.problems.append(text)

    def _near(self, where, role, name, t0, t1, eat=False):
        """다룰 것이 닿는 곳에 서게 한다. 조금 모자라면 다가서고, 멀면 고칠 점으로 알린다."""
        c = self._centre(name, t0)
        x, z, yaw, _ = self._real(role, t0)
        want, gap = self._reach(role, name), math.hypot(c[0] - x, c[2] - z)
        if self._huge(name):  # 물탱크처럼 큰 것은 그 안으로 걸어 들어가지 않고 가장자리에 선다
            want = self._size(name, heading(x - c[0], z - c[2])) + .22 * role.body.size
        off = abs(wrap((heading(c[0] - x, c[2] - z) if role.beast else self._shown(heading(c[0] - x, c[2] - z), x)) - yaw))
        if eat and not role.beast and role.pose in ("chair", "sit"):  # 앉아 먹던 사람은 앉은 채로, 보던 쪽을 보고 먹는다
            if gap > 1.15 * role.body.size:
                self.warnings.append(f"{where}: {role.spec['id']}가 앉은 자리에서 '{name}'까지 {gap:.1f}m라 손이 닿지 않아요. 바로 앞 탁자에 놓아 주세요")
            return t0
        if self.aboard(role) and gap < want * 1.6:
            return t0
        if role.pose in ("chair", "sit", "lie") and gap < want * 1.5 and (not role.beast or gap > want * .7) or want * .82 < gap < want * 1.14 and off < .45:
            return t0
        base = name if name in self.roles else self._root(name)
        begin = self._up(role, t0, t1)
        half = (.42 if role.beast else .22) * role.body.size, role.body.WIDTH * role.body.size
        way = heading(role.x - c[0], role.z - c[2])
        x, z = c[0] + want * math.cos(way), c[2] - want * math.sin(way)
        if self._crowd(x, z, half[1], {role.spec["id"], base}) > .05:
            x, z, _ = self._beside({"by": base}, half, role.spec["id"], want)
        far, split = math.hypot(x - role.x, z - role.z), lerp(begin, t1, .45)
        if far > role.body.RUN * .75 * role.body.size * (split - begin) + .08:
            self._far(where, role, name, base, gap)
            return t0
        return min(self._go(where, role, begin, split, (x, z, heading(c[0] - x, c[2] - z) if role.beast else self._shown(heading(c[0] - x, c[2] - z), x)), but=(base,)).t1, split)

    def _closer(self, where, role, name, t0, t1):
        """쓰다듬을 것이 팔에 편히 닿게 먼저 다가간다: 바닥에 앉았으면 몸을 돌려 옮겨 앉고, 서 있으면 걸어간다. 쓰다듬기 시작할 때를 돌려준다."""
        size, aim = role.body.size, self._aim(name, min(t0 + .5, self.seconds), role.spec["id"])
        if aim is None or role.seat or self.aboard(role) or role.pose in ("lie", "sleep"):
            return t0
        dx, dz = aim[0] - role.x, aim[2] - role.z
        gap, off = max(math.hypot(dx, dz), 1e-6), wrap(heading(dx, dz) - role.yaw)
        want, end = .48 * size, min(t0 + .7, lerp(t0, t1, .4))
        if role.pose == "sit":
            spare = min(max(gap - want, 0), .9 * size)
            if name in self.roles:  # 상대의 몸을 밀고 들어가지 않게
                other = self.roles[name]
                room = math.hypot(other.x - role.x, other.z - role.z) - (role.body.WIDTH * size + other.body.WIDTH * other.body.size) * .85
                spare = max(min(spare, room if room > 0 else spare * .4), 0)
            cushions = [i for i in self.items.values() if not i.parent and not i.holds and i.high[1] > .06 and {"seat", "flat"} & set(scene.features(i.spec))]
            pads = [(*put(i.rest, (i.low + i.high) / 2)[[0, 2]], math.atan2(-i.rest[2, 0], i.rest[0, 0]), *((i.high - i.low) / 2)[[0, 2]]) for i in cushions]
            for _ in range(12):  # 가구나 방석 속으로 파고들지도 않게(가장자리에 걸터앉는 데까지)
                x, z = role.x + dx / gap * spare, role.z + dz / gap * spare
                deep = max((float(np.hypot(*(walk.push_out(np.array([[x, z]]), [pad], .12 * size)[0] - (x, z)))) for pad in pads), default=0)
                if deep <= .24 and self._crowd(x, z, .16 * size, {role.spec["id"], name}) <= .06:
                    break
                spare *= .8
            else:
                spare = 0.0
            yaw = role.yaw + min(max(off * .6, -.8), .8)
            if spare > .03 or abs(yaw - role.yaw) > .1:
                here = (role.x, role.z, role.yaw, role.lift)
                role.x, role.z, role.yaw = role.x + dx / gap * spare, role.z + dz / gap * spare, wrap(yaw)
                role.slides.append((t0, end, here, (role.x, role.z, role.yaw, role.lift), .02))
                return lerp(t0, end, .7)
        elif gap > .5 * size or abs(off) > .8:
            far = max(gap - .46 * size, 0)
            if far > role.body.RUN * .75 * size * (end - t0) + .08:
                self.warnings.append(f"{where}: {role.spec['id']}가 '{name}'에서 {gap:.1f}m 떨어져 있어 손이 닿지 않아요. 앞에 walk를 넣어 주세요")
                return t0
            self._go(where, role, t0, end, (role.x + dx / gap * far, role.z + dz / gap * far, heading(dx, dz)), but=(name,))
            return end
        return t0

    @staticmethod
    def _contact(t0, t1, share):
        """입이나 손이 닿는 때와 몸을 다시 세우는 때. 고개를 튕기듯 들지 않게 내리고 드는 데 저마다 시간을 준다."""
        at = max(lerp(t0, t1, share), min(t0 + .4, t1 - .1))
        return at, max(t1, at + .5)

    def _rug(self, spot):
        """그 자리에 깔린 것(깔개·방석)의 높이."""
        return max((i.top for i in self.items.values() if "flat" in scene.features(i.spec) and not i.parent and math.hypot(i.rest[0, 3] - spot[0], i.rest[2, 3] - spot[2]) < i.high[2]), default=0.0)

    def _handle(self, do, where, role, act, t0, t1):
        what, me = act.get("what"), role.spec["id"]
        carried = self._holder(what, t0) == me
        target = act.get("to")
        target = target.get("on") or target.get("in") if isinstance(target, dict) else target
        for name in (what, target):
            who, which = self._carrier(name, t0) if isinstance(name, str) and name in self.items else (None, None)
            if who == me and (which != name or name == target):
                self.problems.append(f"{where}: {me}가 '{which}'을(를) 든 채로는 {'그 안의 ' if which != name else ''}'{name}'을(를) 다룰 수 없어요. 먼저 '{which}'을(를) drop으로 내려놓게 해 주세요")
                return
        if do == "eat":
            if not carried:
                t0 = self._near(where, role, what, t0, t1, True)
            seated = not role.beast and role.pose in ("chair", "sit")
            role.overlays.append(("eat", t0, t1, {"what": what, "held": bool(carried), "seated": seated}))
        elif do == "grab" and carried:
            self.warnings.append(f"{where}: {me}가 이미 '{what}'을(를) 들고 있어 넘어가요")
        elif do == "grab":
            t0 = self._near(where, role, what, t0, t1)
            at, t1 = self._contact(t0, t1, .55)
            role.overlays.append(("grab", t0, t1, {"what": what, "at": at}))
            self._pass(at, "grab", where, me, what, me)
        elif do == "drop":
            to = act.get("to")
            item = self.items[what]
            if isinstance(to, dict) and ("on" in to or "in" in to) or isinstance(to, str) and to in self.items:
                name = to if isinstance(to, str) else to.get("on") or to.get("in")
                if isinstance(to, str) and not {"on", "in"} & set(scene.features(self.items[name].spec)):
                    spot, name = None, None
                else:
                    t0 = self._near(where, role, name, t0, t1)
                    spot = put(self.item(name, lerp(t0, t1, .5)), (0, self.items[name].top, 0))
                    if self._huge(name):  # 큰 것에는 손이 닿는 가장자리 쪽에 놓는다
                        x, z = self._real(role, t0)[:2]
                        far = math.hypot(x - spot[0], z - spot[2])
                        k = max(far - .52 * role.body.size, 0) / max(far, 1e-6)
                        spot = spot + np.array([x - spot[0], 0, z - spot[2]]) * k
                    if isinstance(to, dict) and "in" in to:  # 국물에 넣은 것은 겉에 뜬다
                        spot = spot + (0, self._buoy(self.items[name], item, 0.0), 0)
            elif isinstance(to, list):  # 바닥의 자리: 거기까지 가서 놓는다
                spot, name = np.array([to[0], 0.0, to[1]]), None
                t0 = self._reach_for(where, role, None, spot, t0, t1)
                if t0 is None:
                    return
                spot[1] = self._rug(spot)
            else:
                spot = name = None
            if spot is None:
                size = role.body.size
                far = {"chair": .62, "sit": .62}.get(role.pose, role.body.REACH if role.beast else .36) * size
                x, z, yaw, lift = self._real(role, self._contact(t0, t1, .5)[0])
                name = self.aboard(role) or None  # 배에서 내려놓은 것은 배에 실려 간다
                floor = lift if name or not role.seat else 0.0
                spot = np.array([x + far * math.cos(yaw), floor, z - far * math.sin(yaw)])
                spot[1] = max(spot[1], self._rug(spot))
            at, t1 = self._contact(t0, t1, .5)
            role.overlays.append(("drop", t0, t1, {"what": what, "at": at, "spot": spot + (0, item.middle, 0)}))
            self._pass(at, "drop", where, me, what, None, (spot, name))
        else:
            other = self.roles[act["to"]]
            t0 = self._near(where, role, act["to"], t0, t1)
            at = lerp(t0, t1, .6)
            role.overlays.append(("give", t0, t1, {"what": what, "at": at, "to": act["to"]}))
            other.overlays.append(("take", max(t0, at - .5), min(at + .5, self.seconds + .5), {"what": what, "at": at, "from": me}))
            other.looks.append((max(t0 - .1, 0), me))
            self._pass(at, "give", where, me, what, act["to"])

    # ---------------------------------------------------------------- 시각마다
    def root(self, role, t):
        """몸의 자리: (x, z, 각도, 높이, 지금의 이동 또는 None)."""
        now = self._planned(role, t)
        high = self.climbed(role, t)
        if high is not None:
            return *now[:3], high, None
        if role.rides and self.aboard(role, t):
            m = self._carried(role, t, now)
            return m[0, 3], m[2, 3], now[2] + wrap(math.atan2(-m[2, 0], m[0, 0]) - now[2]), m[1, 3], now[4]
        return now

    def _planned(self, role, t):
        """타고 있는 것을 셈하기 앞의 자리."""
        now = (*role.begin, None)
        for t0, move_ in sorted([(m.t0, m) for m in role.trips] + [(m[0], m) for m in role.slides], key=lambda m: m[0]):
            if t < t0:
                break
            if isinstance(move_, walk.Trip):
                x, z, yaw, _ = move_.at(min(t, move_.t1))
                now = x, z, yaw, now[3] * (1 - rise(t0, t0 + .25, t)), move_ if t < move_.t1 else None
                continue
            _, t1, a, b, hop = move_
            k = rise(t0, t1, t)
            y = lerp(a[3], b[3], ease(min(k * 1.5, 1)) if b[3] > a[3] else ease(max(k * 1.5 - .5, 0))) + hop * math.sin(math.pi * k)
            now = lerp(a[0], b[0], k), lerp(a[1], b[1], k), a[2] + wrap(b[2] - a[2]) * k, y, None
        return now

    def _carried(self, role, t, now):
        """타고 있는 인물의 뿌리 행렬: 갑판을 따라가며 함께 기운다. 내리기 앞에는 기울기를 편다."""
        _, end, name, back = next(r for r in role.rides if r[0] <= t < r[1])
        m = chain(self.deck(name, min(max(t, 0.0), self.seconds)), back, move(now[0], now[3], now[1]), turn("y", now[2]))
        k = rise(end - .3, end, t) if end < math.inf else 0.0
        if k > 0:
            up = lerp(m[:3, 1], np.array([0.0, 1, 0]), k)
            up = up / np.linalg.norm(up)
            side = np.cross(m[:3, 0], up)
            side /= np.linalg.norm(side)
            m[:3, 0], m[:3, 1], m[:3, 2] = np.cross(up, side), up, side
        return m

    def root_matrix(self, role, t):
        """몸의 뿌리 행렬."""
        x, z, yaw, lift, _ = self.root(role, t)
        if role.rides and self.aboard(role, t):
            return self._carried(role, t, self._planned(role, t))
        return chain(move(x, lift, z), turn("y", yaw))

    def _solo(self, role, t):
        """바라보기·닿기 앞까지의 자세(남의 몸에 기대지 않는 것). (뿌리 행렬, 관절 값, 이동)."""
        key = ("solo", role.spec["id"], round(t, 5))
        if key in self._memo:
            return self._memo[key]
        x, z, yaw, lift, trip = self.root(role, t)
        size, p = role.body.size, dict(role.first)
        for t0, t1, goal in role.poses:
            if t <= t0:
                break
            k = rise(t0, t1, t)
            old = p["feet"]
            p = mix(p, goal, k)
            if k < 1:  # 발을 끌지 않고 살짝 들어 옮긴다
                far = np.linalg.norm(goal["feet"] - old, axis=1)
                p["feet"] = p["feet"] + np.stack([far * 0, np.minimum(far * .35, .05) * math.sin(math.pi * k), far * 0], 1)
        root = self.root_matrix(role, t)
        if trip:
            w = trip.pace(t) * rise(trip.t0, trip.t0 + .12, t) * (1 - rise(trip.t1 - .12, trip.t1, t))
            phase = trip.at(t)[3] * math.tau
            back, run = np.linalg.inv(root), 1.0 if trip.run else 0.0
            feet, toes, p["press"] = [], [], np.zeros(len(p["feet"]))
            for i in range(len(p["feet"])):
                fx, fz, _, up, u = trip.foot(i, t)
                feet.append(put(back, (fx, lift + up, fz)) / size)
                toes.append(-.55 * math.sin(math.tau * u) * (1 if role.beast else .8) if up > 0 else 0.0)
                p["press"][i] = w * min(trip.foot(i, max(t - .07, trip.t0))[3] / .03, 1) if up <= 0 else 0.0  # 막 디딘 발
            p["feet"], p["toe"] = np.array(feet), np.array(toes)
            p["flap"] += w * (.07 + .12 * run) * math.sin(2 * phase - .9)  # 귀·머리카락은 몸보다 반 박자 늦게 출렁인다
            if role.beast:
                p["y"] += w * (-.02 + (.014 + .03 * run) * math.cos(2 * phase) - .005 * math.cos(4 * phase))
                p["pitch"] += w * (.02 + .07 * run) * math.sin(phase * (1 if run else 2) + .6)
                p["roll"] += w * .035 * math.sin(phase)
                p["neck"] += w * (.05 * math.sin(2 * phase + .4) - .08 * run)
                p["ear"] += w * (.14 + .28 * run) * math.sin(2 * phase - .5)
                p["tail"] += .25 * w
                p["tail_yaw"] += w * .22 * math.sin(phase)
            else:
                # 디딘 다리가 펴지는 만큼 허리가 오르내린다(무릎을 굽힌 채 걷지 않게)
                leg = (role.body.THIGH + role.body.SHIN) * .985
                tops = [.075 + f[1] + math.sqrt(max(leg * leg - min(abs(f[0] - p["x"]), .4) ** 2, 0)) for f in p["feet"]]
                high = -math.log(sum(math.exp(-60 * v) for v in tops)) / 60 - .035 * run * (1 + math.cos(2 * phase))
                p["y"] = lerp(p["y"], min(high, .63), w)
                p["pitch"] -= w * (.05 + .13 * run)
                p["roll"] += w * .03 * math.sin(phase)
                swing = w * (.13 + .1 * run) * math.sin(phase)
                p["hands"] = p["hands"] + np.array([(-swing, .03 * run + abs(swing) * .2, 0), (swing, .03 * run + abs(swing) * .2, 0)]) * (1 - actors.lying(p))
        self._alive(role, p, t)
        self._mood(role, p, t)
        for name, t0, t1, _ in role.overlays:
            if t0 <= t <= t1 and name in SIMPLE:
                p = SIMPLE[name](role, p, t - t0, t1 - t0, envelope(t, t0, t1), t)
        self._memo[key] = root, p, trip
        return self._memo[key]

    @staticmethod
    def _mood(role, p, t):
        """그 시각의 표정을 자세에 더한다. 0초의 표정은 처음부터 지어져 있고, 다음 표정까지 남는다."""
        now = actors.CALM
        for t0, t1, face in role.moods:
            k = rise(t0, t0 + BLEND, t) if t0 > 0 else 1.0
            back = rise(t1, t1 + BLEND, t) if t1 < math.inf else 0.0
            now = {n: lerp(lerp(v, face[n], k), 0.0, back) if t >= t0 else v for n, v in now.items()}
        if now is actors.CALM:
            return
        for n in ("brow", "frown", "lid", "grin", "wide"):
            p[n] = p[n] + now[n]
        p["jaw"] = p["jaw"] + now["gape"] * (.45 if role.beast else 1)
        if role.beast:  # 짐승은 귀와 꼬리로도 드러난다
            p["ear"] += .4 * max(now["brow"], 0) - .4 * abs(min(now["frown"], 0)) - .35 * max(now["frown"], 0)
            p["tail"] += -.6 * max(-now["grin"], 0) + .3 * max(now["grin"], 0)

    def _alive(self, role, p, t):
        """가만히 있어도 살아 있게: 숨, 눈 깜박임, 작은 흔들림, 멈추고 앉을 때 눌렸다 돌아오기, 늦게 따라오는 귀·꼬리·머리카락."""
        s, size, asleep, now = role.seed, role.body.size, p["blink"] == 0, t
        t = t + self.drift
        p["breath"] = p["breath"] + (2.2 * math.sin(t * 1.7 + s) if asleep else math.sin(t * 2.4 + s))
        beat = (t + s * .83) % (2.6 + .37 * s)
        if beat < .16:
            p["blink"] = p["blink"] * abs(1 - 2 * beat / .16)
        elif s % 2 and .3 < beat < .44:  # 가끔 두 번 깜박인다
            p["blink"] = p["blink"] * abs(1 - 2 * (beat - .3) / .14)
        # 자리 잡은 뒤 한 번 눌렸다 돌아온다
        t = now
        ends = [(b, min(abs(goal["y"] - before) / .15, 1)) for (_, b, goal), before in zip(role.poses, [role.first["y"], *(g["y"] for _, _, g in role.poses)])]
        ends += [(m.t1, .4) for m in role.trips] + [(m[1], min(m[4] * 12, 1)) for m in role.slides]
        press = sum(k * math.exp(-6.5 * (t - b + .1)) * math.sin(13 * (t - b + .1)) for b, k in ends if 0 < t - b + .1 < 1)
        p["y"] -= .03 * press * (1 if p["y"] > .2 else .65)
        p["breath"] += 1.6 * press
        # 몸이 빨라지거나 느려지면 매달린 것은 뒤처졌다가 출렁이며 따라온다(용수철에 매단 추)
        step = .06
        way = [self.root(role, max(t - step * i, 0.0)) for i in range(11)]
        fast = [((a[0] - b[0]) / step / size, (a[1] - b[1]) / step / size, wrap(a[2] - b[2]) / step, (a[3] - b[3]) / step / size) for a, b in zip(way, way[1:])]
        c, n = math.cos(way[0][2]), math.sin(way[0][2])
        ahead = side = spin = up = 0.0
        for i, (a, b) in enumerate(zip(fast, fast[1:])):
            late = step * (i + .5)
            k = math.exp(-5 * late) * math.sin(12 * late)
            x, z = a[0] - b[0], a[1] - b[1]
            ahead, side, spin, up = ahead + k * (x * c - z * n), side + k * (x * n + z * c), spin + k * (a[2] - b[2]), up + k * (a[3] - b[3])
        ahead, side, up = (min(max(v, -1.2), 1.2) for v in (ahead, side, up))
        spin = min(max(spin, -2.5), 2.5)
        calm, t = .4 if asleep else 1.0, now + self.drift
        p["flap"] += min(max(.6 * ahead - .25 * up, -.45), .5)
        if role.beast:
            dog = role.spec["kind"] == "dog"
            p["tail_yaw"] += (1.0 if dog else .6) * .16 * math.sin(t * (3.2 if dog else 1.3) + s) * (0 if asleep else 1) - .16 * spin
            p["tail"] += .25 * up - .2 * ahead
            p["ear"] += .3 * up + .1 * abs(spin)
            twitch = (t + s * 1.7) % (3.3 + .41 * s)
            if twitch < .3:  # 귀를 쫑긋
                p["ear"] += calm * .14 * math.sin(twitch / .3 * math.tau) * math.sin(twitch / .3 * math.pi)
            p["head_yaw"] += calm * .022 * math.sin(t * .9 + s * 2.1)
            p["head_roll"] += calm * .014 * math.sin(t * .7 + s)
            p["neck"] += calm * .012 * math.sin(t * 2.4 + s - .5)
            p["tag"] = .5 * side + .35 * ahead
        else:
            p["sway"] += min(max(.12 * spin + .3 * side, -.4), .4) + .012 * math.sin(t * 1.1 + s)
            up = 1 - actors.lying(p)
            p["roll"] += up * .008 * math.sin(t * .85 + s)
            p["twist"] += up * .018 * math.sin(t * .6 + s * 1.3)
            p["head_yaw"] += calm * .025 * math.sin(t * .75 + s * 2.1)
            p["head_roll"] += calm * .012 * math.sin(t * .65 + s)
            p["hands"] = p["hands"] + np.array([(.004 * math.sin(t * 1.3 + s), .005 * math.sin(t * 2.4 + s - .6), 0), (.004 * math.sin(t * 1.2 + s + 2), .005 * math.sin(t * 2.4 + s - .6), 0)])

    def _aim(self, to, t, me=None):
        """바라보거나 손을 뻗을 점(세계 좌표). 인물은 얼굴, 물건은 가운데."""
        if to == "camera":
            return np.array([0.0, 1.1, 6.0])
        if to == "ahead":  # 사다리를 오르는 사람의 눈길: 가는 쪽 위
            root = self.root_matrix(self.roles[me], t)
            return put(root, np.array([1.0, 1.75, 0]) * self.roles[me].body.size)
        if to == "moon" and "moon" not in self.items and "moon" not in self.roles:
            return np.mean(moon.bounds(self.scene["set"]["moon"])[:12], 0)
        name = to if isinstance(to, str) and (to in self.items or to in self.roles) else next((to[k] for k in ("by", "on", "in") if k in to), None) if isinstance(to, dict) else None
        if name is None:
            x, z = self._grid(to, 2.0)
            return np.array([x, .5, z])
        if name in self.items:
            who, which = self._carrier(name, t)
            if not who:
                return self._centre(name, t)
            if who == me and (which == name or self.roles[me].beast):
                return None
            # 든 이의 마지막 자세를 물으면 그 사람의 눈길이 다시 여기를 물어 끝나지 않는다. 바라보기 앞까지의 자세로 셈한다
            inside, up = np.eye(4), name
            while up != which:
                inside, up = self.items[up].rest @ inside, self.items[up].parent
            return put(self._held(which, who, t, False) @ inside, (0, self.items[name].middle, 0))
        role = self.roles[name]
        root, p, _ = self._solo(role, t)
        return put(root, put(role.body.frames(p)[2], (.12, .08, 0)) * role.body.size)

    def _holder(self, name, t):
        who = None
        for at, holder, _ in self.items[name].holds:
            if t >= at:
                who = holder
        return who

    def _carrier(self, name, t):
        """그것을, 또는 그것이 담긴 것을 든 이와 든 물건. 아무도 안 들었으면 (None, None)."""
        while name:
            who, item = self._holder(name, t), self.items[name]
            if who:
                return who, name
            name = "" if any(at <= t for at, _, _ in item.holds) or item.parent in self.roles else item.parent
        return None, None

    def pose(self, name, t):
        """마지막 자세: (뿌리 행렬, 관절 값)."""
        key = ("pose", name, round(t, 5))
        if key in self._memo:
            return self._memo[key]
        role = self.roles[name]
        root, p, _ = self._solo(role, t)
        p = self._gaze(role, root, p, t)
        for what, item in self.items.items():  # 들고 있으면 드는 자세
            k = 0.0
            for i, (at, who, _) in enumerate(item.holds):
                if who == name:  # 받은 뒤 자라고, 놓은 뒤 스러진다
                    gone = item.holds[i + 1][0] if i + 1 < len(item.holds) else math.inf
                    k = max(k, rise(at, at + .35, t) * (1 - rise(gone, gone + .4, t)))
            if k > 0:
                p = self._carry(role, p, item, k)
        for do, t0, t1, more in role.overlays:
            if t0 <= t <= t1 and do not in SIMPLE:
                p = getattr(self, "_" + do + "_pose")(role, root, p, t, t0, t1, more)
        if not role.beast and p["pitch"] > 1:  # 누웠으면 머리가 바닥 밑으로 젖혀지지 않게
            p = {**p, "pitch": min(p["pitch"], 1.5), "head": p["head"] - max(p["head"], 0.0) * actors.lying(p)}
        self._memo[key] = root, p
        return self._memo[key]

    def _gaze(self, role, root, p, t):
        angles, keys = (0.0, 0.0), [k for k in role.looks if k[0] <= t]
        busy = max((envelope(t, a, b) * (.35 if more.get("seated") else 1) for do, a, b, more in role.overlays if do in ("eat", "grab", "drop") and a <= t <= b), default=0.0)
        keys = sorted(keys, key=lambda k: k[0])[-5:]
        for i, (at, to) in enumerate(keys):
            if i + 1 < len(keys) and keys[i + 1][0] + .9 < t:
                continue
            aim = self._aim(to, t, role.spec["id"])
            if aim is None:
                continue
            here = put(root, role.body.frames(p)[2][:3, 3] * role.body.size)
            d = root[:3, :3].T @ (aim - here)
            most = 1.25 if role.beast else 1.15
            way, flat = math.atan2(-d[2], d[0]), math.hypot(d[0], d[2])
            # 바로 뒤에서는 왼쪽·오른쪽이 뒤바뀌므로, 뒤로 갈수록 고개를 앞으로 되돌린다(홱 꺾이지 않게). 바로 위아래에 있을 때도
            seen = (1 - rise(1.9, 3.0, abs(way))) * rise(0, .15, flat)
            yaw = min(max(way, -most), most) * seen
            if self.fresh and not role.beast:
                yaw = self._turned(root, yaw)
            pitch = min(max(math.atan2(d[1] - .05, flat), -.32 if role.loud and not role.beast else -.75), .75 if role.beast else .55) * rise(.04, .3, flat)
            k = rise(at, at + .38 + .16 * abs(yaw - angles[0]), t)
            angles = lerp(angles[0], yaw, k), lerp(angles[1], pitch, k)
        k = 1 - busy
        yaw, pitch = angles[0] * k, angles[1] * k
        if role.beast:
            return {**p, "neck_yaw": p["neck_yaw"] + yaw * .5, "head_yaw": p["head_yaw"] + yaw, "head": p["head"] + pitch * .8, "neck": p["neck"] + pitch * .25}
        up = 1 - actors.lying(p)
        return {**p, "head_yaw": p["head_yaw"] + yaw * .82 * up, "twist": p["twist"] + yaw * .22 * up, "head": p["head"] + pitch * (.3 + .7 * up)}

    @staticmethod
    def _turned(root, yaw):
        """2판: 얼굴이 보이게 비껴 선 몸(_shown)에서 고개가 뒤 벽 쪽으로 몸보다 더 돌아가지 않게 막은 고개의 각도."""
        body = wrap(math.atan2(-root[2, 0], root[0, 0]) - math.pi / 2)  # 0이면 뒤 벽을 본다
        side, far = math.copysign(1, body), min(abs(body), 1.4)
        kept = max(side * yaw, far - abs(body)) * side
        return lerp(yaw, kept, rise(.6, 1.1, abs(body)))

    # ---- 닿는 몸짓
    def _bow(self, role, root, p, target):
        """네 발이 입을 target(세계 좌표)에 대는 관절 값. 목·머리·몸을 조금씩 고쳐 가며 맞춘다."""
        local = put(np.linalg.inv(root), target) / role.body.size
        names = ("neck", "head", "pitch", "head_yaw", "x")
        now = np.array([p["neck"], p["head"], p["pitch"], p["head_yaw"], p["x"]], float)
        down = local[1] < p["y"]
        like = np.array([-.5 if down else .7, -.75 if down else 0, p["pitch"] - (.24 if down and p["pitch"] < .4 else 0), 0.0, p["x"]])
        soft = np.array([.02, .03, .10, .02, .9])
        now[:3] = like[:3]
        body = role.body
        bx, by = body.shape["body"][:2]

        def miss(v):
            q = {**p, **dict(zip(names, v)), "neck_yaw": v[3] * .6}
            low = max(.12 - body.frames(q)[2][1, 3], 0) if local[1] > 0 else 0  # 머리가 바닥을 파고들지 않게
            trunk = body.frames(q)[0]
            sunk = max(max(-put(trunk, (side * bx, -by, 0))[1] for side in (-1, 1)), 0)  # 엎드린 채 먹어도 몸통이 바닥에 묻히지 않게
            return np.concatenate([(body.mouth(q) - local) * 6, (v - like) * soft, [low * 5, sunk * 5]])
        for _ in range(14):
            r = miss(now)
            grid = np.stack([(miss(now + np.eye(5)[i] * 1e-4) - r) / 1e-4 for i in range(5)], 1)
            step = np.linalg.lstsq(grid.T @ grid + np.eye(5) * 1e-3, -grid.T @ r, rcond=None)[0]
            now = now + np.clip(step, -.35, .35)
        now[:4] = np.clip(now[:4], (-1.25, -1.5, like[2] - .5, -1.2), (1.35, .7, like[2] + .5, 1.2))
        return {**dict(zip(names, now)), "neck_yaw": now[3] * .6, "head_roll": 0.0}

    def _bowed(self, role, root, p, target, tag):
        """같은 몸짓 안에서는 한 번만 푼다(목표가 멈춰 있을 때)."""
        key = ("bow", role.spec["id"], tag, *np.round(target, 3))
        if key not in self._kept:
            self._kept[key] = self._bow(role, root, {**role.body.base(role_pose(role, tag[1])), **{k: p[k] for k in ("y",)}}, target)
        return self._kept[key]

    def _arm(self, role, root, p, i, target, k, bend=True, around=True, most=1.0):
        """두 발의 손 i를 target(세계 좌표)에 댄다. 멀면 몸을 숙이고, 낮으면 무릎을 굽힌다. most: 숙이는 정도의 한도(0~1)."""
        local = put(np.linalg.inv(root), target) / role.body.size
        side = -1 if i == 0 else 1
        want, body = {}, role.body
        reach = (body.UPPER + body.FORE) * .97

        def short(q):
            return float(np.linalg.norm(body.shoulder(body.frames(q)[0], side) - local)) - reach
        flat = actors.lying(p)  # 누워서는 숙이지 못한다(눕고 일어나는 동안 이어지게)
        if bend and flat < 1 and short(p) > 0:
            standing = rise(.42, .56, p["y"]) * (1 - rise(.2, .32, abs(p["feet"][0][0])))  # 서 있는 정도
            low = standing * (1 - rise(.35, .6, local[1]))  # 낮은 것이면 무릎도 굽힌다
            way = min(max(math.atan2(-local[2], max(local[0], .02)), -1.25), 1.25) if around else p["twist"]  # 옆에 있으면 허리를 돌려 그쪽으로 숙인다

            def lean(u):
                return {"twist": lerp(p["twist"], way * (1 if most == 1 else .6), min(u * 2.5, 1)), "pitch": p["pitch"] - (.72 + .23 * standing) * u, "x": p["x"] - .1 * u * standing,
                        "y": p["y"] - .3 * max(u - .1, 0) * low}
            steps = max(int(20 * most), 1)
            gaps = [short(p)] + [short({**p, **lean(n / 20)}) for n in range(1, steps + 1)]
            n = next((n for n in range(1, steps + 1) if gaps[n] <= 0), None)
            # 딱 닿는 만큼만(칸칸이 끊기지 않게 사이를 잰다). 끝내 닿지 않으면 가장 가까워지는 만큼
            u = (n - gaps[n] / (gaps[n] - gaps[n - 1])) / 20 if n else int(np.argmin(gaps)) / 20
            want = lean(u * (1 - flat))
        q = {**p, **want}
        shoulder = body.shoulder(body.frames(q)[0], side)
        d = local - shoulder
        far = np.linalg.norm(d)
        hands = np.array(p["hands"], float)
        hands[i] = shoulder + d * min(1, reach * 1.02 / max(far, 1e-6))
        return mix(p, {**want, "hands": hands}, k)

    def _hand(self, role, root, target):
        """가까운 쪽 손(0=왼, 1=오른). 가운데면 오른손."""
        return 0 if put(np.linalg.inv(root), target)[2] < -.06 * role.body.size else 1

    def _carry(self, role, p, item, k):
        if role.beast:
            return {**p, "jaw": max(p["jaw"], min(.12 + 3.2 * (item.high[1] - item.low[1]) / role.body.size, .5) * k), "neck": p["neck"] + .06 * k}
        half = item.wide / role.body.size
        y = p["y"] + .2 + .1 * actors.lying(p)
        hands = np.array(p["hands"], float)
        if half > .09:
            hands[0], hands[1] = (.3, y, -half - .02), (.3, y, half + .02)
        else:
            hands[1] = (.27, y + .04, .13)
        return mix(p, {"hands": hands}, k)

    @staticmethod
    def _bite(item, size):
        """입에 문 물건의 가운데가 입에서 앞으로 나오는 거리."""
        return max(max(item.high[0], -item.low[0]) - .11 * size, -.017 * size)

    def _held(self, name, who, t, final=True):
        """who가 든 물건의 자리."""
        role, item = self.roles[who], self.items[name]
        root, p = self.pose(who, t) if final else self._solo(role, t)[:2]
        size = role.body.size
        if role.beast:
            head = root @ chain(role.body.frames(p)[2])
            # 물건의 뒤쪽이 입 안에 물리고 앞쪽은 밖으로 나온다
            spot = put(root, role.body.mouth(p) * size) + head[:3, 0] * self._bite(item, size)
            yaw = math.atan2(-head[2, 0], head[0, 0])
        else:
            if not final:
                p = self._carry(role, p, item, 1)
            half = item.wide / size
            two = half > .09
            hand = (np.asarray(p["hands"][0]) + p["hands"][1]) / 2 if two else np.asarray(p["hands"][1])
            if two and self._knocking(who, t):  # 한 손으로 두드리는 동안은 다른 손에 든다
                hand = np.asarray(p["hands"][1]) - (0, 0, half + .02)
            spot = put(root, hand * size) + root[:3, :3] @ np.array([.03, .02, 0]) * size
            yaw = math.atan2(-root[2, 0], root[0, 0])
        at = max(a for a, h, _ in item.holds if h == who and a <= t + 1e-9) if any(h == who and a <= t + 1e-9 for a, h, _ in item.holds) else t
        k = rise(at, at + .3, t)
        if k < 1:
            before = self._before(name, at)
            old = math.atan2(-before[2, 0], before[0, 0])
            yaw = old + wrap(yaw - old) * k
            spot = lerp(put(before, (0, item.middle, 0)), spot, rise(at, at + .12, t))
        wielded = None if role.beast else self._wielded(name, who, t, spot, yaw)
        if wielded is not None:
            return wielded
        pouring = None if role.beast else self._pouring(who, name, t)
        if pouring:  # 받는 것 쪽으로 돌려 기울인다
            tip, lift, more = pouring
            rim = self.rim(more["into"], t)
            yaw = yaw + wrap(heading(rim[0] - root[0, 3], rim[2] - root[2, 3]) - yaw) * lift
            return chain(move(*spot), turn("y", yaw), turn("z", -self.spout(name)[1] * tip), move(0, -item.middle, 0))
        return chain(move(*spot), turn("y", yaw), move(0, -item.middle, 0))

    def _before(self, name, at):
        """집기 바로 앞의 자리."""
        key = ("before", name, round(at, 5))
        if key not in self._kept:
            self._kept[key] = self.item(name, at - 1e-4)
        return self._kept[key]

    def item(self, name, t):
        """물건의 자리(행렬)."""
        key = ("item", name, round(t, 5))
        if key in self._memo:
            return self._memo[key]
        item, now = self.items[name], None
        for at, who, down in item.holds:
            if t < at:
                break
            now = (at, who, down)
        if now is None:
            out = self._resting(name, item, t)
        elif now[1]:
            out = self._held(name, now[1], t)
        else:
            at, _, (spot, onto) = now
            start = self._before(name, at)
            u = t - at
            if name in self._adds and self._adds[name][0] == at and u < deeds.FALL:
                self._memo[key] = self._sinking(name, start, u, at)[0]
                return self._memo[key]
            if (name, at) in self._rests:
                self._memo[key] = self._lay(name, item, start, self._rests[name, at], u, onto, at)
                return self._memo[key]
            k = rise(0, .16, u)
            y = max(spot[1], start[1, 3] - 4.9 * u * u)
            out = start.copy()
            out[:3, 3] = lerp(start[0, 3], spot[0], k), y, lerp(start[2, 3], spot[2], k)
            if onto and (self._goes(onto) or self._taken(onto, at, t)):  # 움직이거나 누가 들고 가는 것 위에 놓았으면 실려 간다
                out = self.deck(onto, t) @ np.linalg.inv(self.deck(onto, at)) @ out
        self._memo[key] = out
        return out

    def _lay(self, name, item, start, final, u, onto, at):
        """더미의 제자리로 눕히며 내려놓는다."""
        k, middle = rise(0, .2, u), (0, item.middle, 0)
        turned = np.linalg.inv(start)[:3, :3] @ final[:3, :3]
        angle = math.acos(min(max((np.trace(turned) - 1) / 2, -1), 1))
        axis = np.array([turned[2, 1] - turned[1, 2], turned[0, 2] - turned[2, 0], turned[1, 0] - turned[0, 1]])
        axis = axis / max(np.linalg.norm(axis), 1e-9)
        cross = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        part = np.eye(4)
        part[:3, :3] = np.eye(3) + math.sin(angle * k) * cross + (1 - math.cos(angle * k)) * cross @ cross
        out = start.copy()
        out[:3, 3] = 0
        out = chain(move(*lerp(put(start, middle), put(final, middle), k)), out, part, move(0, -item.middle, 0)) if k < 1 else final
        if onto and (self._goes(onto) or self._taken(onto, at, at + u)):
            out = self.deck(onto, at + u) @ np.linalg.inv(self.deck(onto, at)) @ out
        return out

    def _top_at(self, name, x, z):
        """물건의 (x, z)에서 가장 높은 겉(세계 좌표). 거기에 없으면 None."""
        return _height(self.items[name].kit.array(), self.item(name, 0), x, z)

    def _taken(self, name, since, t):
        """since 뒤로 누가 그것을(또는 그것이 얹힌 것을) 집었는가."""
        while name in self.items:
            if any(since < at <= t for at, _, _ in self.items[name].holds):
                return True
            name = self.items[name].parent
        return False

    def _resting(self, name, item, t):
        """아무도 들지 않은 물건의 자리: 받치는 것을 따라가고, 적힌 대로 옮기고 돌고 흔들린다."""
        if item.parent in self.roles:
            role = self.roles[item.parent]
            root, p, _ = self._solo(role, t)
            head = role.body.frames(p)[2]
            spot = role.body.mouth(p) if item.spec["kind"] == "stream" else put(head, (.02, .2, 0) if role.beast else (0, .34, 0))
            out = chain(move(*put(root, spot * role.body.size)), turn("y", self.root(role, t)[2]), item.rest)
        elif item.parent:
            state, rest = self._state(item.parent, t), item.rest
            if state is not None and not state.plain:
                rest = rest.copy()
                rest[:3, 3] = rest[:3, 3] * state.grow + state.off
            out = self.item(item.parent, t) @ rest
        else:
            out = item.rest
        state = self._state(name, t)
        if state is None:
            return out
        up = climb(self.water(t), self._draft(item) + item.rest[1, 3] + state.shift[1]) if item.change.sway[0] == "float" and "flood" in self.scene["set"] and not item.parent else 0.0
        return chain(move(state.shift[0], state.shift[1] + up + state.bob, state.shift[2]), out, state.turn)

    def _eat_pose(self, role, root, p, t, t0, t1, more):
        w, u = envelope(t, t0, t1, .4, .4), t - t0
        chew = max(math.sin(u * 13), 0)
        if more["held"]:
            if role.beast:
                return {**p, "jaw": p["jaw"] + .2 * w * chew, "head": p["head"] + w * (.05 * math.sin(u * 13) - .12)}
            mouth = put(root, role.body.mouth(p) * role.body.size) - root[:3, :3] @ np.array([.0, .05, 0]) * role.body.size
            bite = .5 - .5 * math.cos(u * math.tau / 1.3)
            p = self._arm(role, root, p, 1, mouth, w * (.35 + .65 * bite))
            return {**p, "jaw": p["jaw"] + w * (.35 * bite + .18 * chew)}
        item = self.items[more["what"]]
        m = self.item(more["what"], t)
        top = put(m, (0, item.top if "in" in scene.features(item.spec) else item.middle, 0))
        if role.beast:
            q = self._bowed(role, root, p, top + (0, .05, 0), ("eat", t0))
            p = mix(p, q, w)
            return {**p, "neck": p["neck"] + w * .06 * math.sin(u * 6.5), "head": p["head"] + w * .05 * math.sin(u * 13 + 1), "jaw": p["jaw"] + w * (.08 + .3 * chew), "tag": w * .6 * math.sin(u * 13),
                    "tail_yaw": p["tail_yaw"] + w * .25 * math.sin(u * 9)}
        i = self._hand(role, root, top)
        cycle = .5 - .5 * math.cos(u * math.tau / 1.4)
        mouth = put(root, role.body.mouth(p) * role.body.size) - root[:3, :3] @ np.array([.0, .04, 0]) * role.body.size
        p = self._arm(role, root, p, i, lerp(top + (0, .06, 0), mouth, cycle), w, most=.5 if more["seated"] else 1.0)
        return {**p, "jaw": p["jaw"] + w * .3 * max(cycle - .6, 0) * 2.5 + w * .12 * chew * (cycle < .6), "head": p["head"] - .15 * w}

    def _touch(self, role, root, p, spot, w, tag):
        if role.beast:
            return mix(p, self._bowed(role, root, p, spot, tag), w)
        return self._arm(role, root, p, 1, spot - root[:3, :3] @ np.array([.03, .02, 0]) * role.body.size, w)

    def _two(self, role, root, p, spot, item, w):
        """두 손으로 드는 큰 물건."""
        half = item.wide + .02 * role.body.size
        side = root[:3, :3] @ np.array([0, 0, 1.0])
        p = self._arm(role, root, p, 0, spot - side * half, w, around=False)
        return self._arm(role, root, p, 1, spot + side * half, w, bend=False)

    def _grab_pose(self, role, root, p, t, t0, t1, more):
        item, at = self.items[more["what"]], more["at"]
        spot = put(self._before(more["what"], at), (0, item.middle, 0))
        w = rise(t0, at, t) if t < at else 1 - rise(at + .06, t1, t)
        big = not role.beast and item.wide / role.body.size > .09
        p = self._two(role, root, p, spot, item, w) if big else self._touch(role, root, p, spot, w, ("grab", t0))
        if role.beast and t < at + .1:
            p = {**p, "jaw": max(p["jaw"], .5 * w * (1 - rise(at - .05, at + .1, t)))}
        return p

    def _drop_pose(self, role, root, p, t, t0, t1, more):
        item, at = self.items[more["what"]], more["at"]
        w = rise(t0, at, t) if t < at else 1 - rise(at + .1, t1, t)
        big = not role.beast and item.wide / role.body.size > .09
        spot = more["spot"] + (0, .012, 0)
        p = self._two(role, root, p, spot, item, w) if big else self._touch(role, root, p, spot, w, ("drop", t0))
        if role.beast and t >= at:
            p = {**p, "jaw": max(p["jaw"], .4 * w)}
        return p

    def _meet(self, giver, taker, t):
        """건네는 자리: 받는 쪽이 동물이면 그 입, 사람이면 둘 사이."""
        root, p = self._solo(taker, t)[:2]
        if taker.beast:
            return put(root, taker.body.mouth(p) * taker.body.size)
        mine = self._solo(giver, t)
        chest = put(root, np.array([.33, p["y"] + .2, .1]) * taker.body.size)
        if giver.beast:
            mouth = put(mine[0], giver.body.mouth(mine[1]) * giver.body.size)
            return lerp(chest, mouth, .7)
        other = put(mine[0], np.array([.33, mine[1]["y"] + .2, .1]) * giver.body.size)
        return (chest + other) / 2

    def _give_pose(self, role, root, p, t, t0, t1, more):
        w = rise(t0, more["at"] - .1, t) * (1 - rise(more["at"] + .1, t1, t))
        spot = self._meet(role, self.roles[more["to"]], min(t, more["at"]))
        if role.beast:
            return mix(p, self._bow(role, root, p, spot), w)
        item = self.items[more["what"]]
        big = item.wide / role.body.size > .09
        return self._two(role, root, p, spot, item, w) if big else self._touch(role, root, p, spot, w, ("give", t0))

    def _take_pose(self, role, root, p, t, t0, t1, more):
        w = rise(t0, more["at"], t) * (1 - rise(more["at"] + .1, t1, t))
        if role.beast:
            return {**p, "jaw": max(p["jaw"], .45 * w * (t < more["at"] + .05))}
        return self._arm(role, root, p, 1, self._meet(self.roles[more["from"]], role, min(t, more["at"])), w)

    def _reach_pose(self, role, root, p, t, t0, t1, more):
        aim, w = self._aim(more["to"], t, role.spec["id"]), envelope(t, t0, t1, .45, .45)
        if aim is None:
            return p
        if role.beast:
            local = put(np.linalg.inv(root), aim) / role.body.size
            feet = np.array(p["feet"], float)
            way = local / max(np.linalg.norm(local), 1e-6)
            feet[1] = lerp(feet[1], np.array([.2, .2, .07]) + way * .2 + (0, .02 * math.sin(t * 7), 0), w)
            return {**p, "feet": feet}
        side = self._hand(role, root, aim)
        here = put(root, role.body.shoulder(role.body.frames(p)[0], -1 if side == 0 else 1) * role.body.size)
        d = aim - here
        far, most = np.linalg.norm(d), .4 * role.body.size
        return self._arm(role, root, p, side, here + d * min(1, most / max(far, 1e-6)), w)

    def _pet_pose(self, role, root, p, t, t0, t1, more):
        name = more["to"]
        w = envelope(t, t0, t1, .45, .45)
        if name in self.roles:
            other = self.roles[name]
            m, q = self._solo(other, t)[:2]
            top = put(other.body.frames(q)[2], (.02, .21, 0) if other.beast else (0, .36, 0))
            aim = put(m, top * other.body.size) + m[:3, :3] @ np.array([.05 * math.sin(t * 6), 0, 0])
        else:
            aim = self._aim(more["to"], t, role.spec["id"])
            if aim is None:
                return p
        aim = aim + (0, .03 * role.body.size, 0)
        return self._arm(role, root, p, self._hand(role, root, aim), aim, w, most=.42)

    # ---------------------------------------------------------------- 조각으로
    def _level(self, name, t):
        """그릇에 남은 것(먹은 만큼 줄어든다)."""
        gone = 0.0
        for role in self.roles.values():
            for do, t0, t1, more in role.overlays:
                if do == "eat" and more["what"] == name and not more["held"]:
                    gone += .45 * rise(t0, t1, t)
        return max(1 - gone, .15)

    def _moving(self, name):
        item = self.items[name]
        if item.change or item.parts or name in self._stages or name in self._doors or name in self._pounds or name in self._pushes or item.parent in self.roles or "flow" in scene.features(item.spec):
            return True
        return bool(item.holds) or bool(item.parent and self._moving(item.parent)) or any(do == "eat" and more["what"] == name for r in self.roles.values() for do, _, _, more in r.overlays)

    def _static(self):
        kit = Kit()
        kit.rows, kit.owners, kit.parts = (list(v) for v in (self.stage.kit.rows, self.stage.kit.owners, self.stage.kit.parts))
        self._hollow = {name: self._doorway(kit, name) for name in self._doors}
        self._stool(kit)
        self.live = [n for n in self.items if self._moving(n)]
        for name, item in self.items.items():
            if name not in self.live:
                kit.join(item.kit, self.item(name, 0))
        return kit

    def kit(self, t, static=True):
        """그 시각의 조각 전부(static=False면 움직이는 것만)."""
        t = min(max(t, 0.0), self.seconds)
        self._memo.clear()
        kit = Kit()
        if static:
            kit.rows, kit.owners, kit.parts = list(self.static.rows), list(self.static.owners), list(self.static.parts)
        bodies = {}
        for name, role in self.roles.items():
            root, p = self.pose(name, t)
            bodies[name] = Kit()
            bodies[name].owner = name
            if self.unseen(name, t):
                continue
            role.body.draw(bodies[name], root, p)
        for name in self.live:
            item, level = self.items[name], self._level(name, t)
            if "flow" in scene.features(item.spec):
                self._flow(kit, name, item, t, bodies)
                continue
            left = self._shrunk(name, t)
            if left < .02 or self.unseen(name, t):
                continue
            made, state = self._made(name, item, level, t), self._state(name, t)
            if state is not None and state.seen < .01:
                continue
            if item.parts or state is not None and not state.plain:
                made = self._changed(made, item, state, t)
            kit.join(made, self.item(name, t), left)
        self.pouring(kit, t)
        self.shaking(kit, t)
        for kit.owner, body in bodies.items():
            kit.join(body, np.eye(4))
        kit.owner = ""
        flood = self.scene["set"].get("flood")
        if flood:
            kit.owner = "set"
            sets.water(kit, self.water(t), flood, t + self.drift)
            kit.owner = ""
        return kit

    def _made(self, name, item, level, t):
        """그 시각의 모습으로 제자리에서 만든 것: 먹은 만큼 줄고, 담긴 것이 바뀌고, 문이 열린다."""
        if name in self._doors:
            return props.make(item.spec, self.time, open_=self.door(name, t), hollow=self._hollow.get(name))
        if name in self._pounds or name in self._pushes:
            return props.make(item.spec, self.time, press=self._press_of(name, t))
        if name in self._stages or level != 1 and self.fresh and "in" in scene.features(item.spec):
            return props.make(item.spec, self.time, pool=self.pool(name, t), lid=name not in self._opened)
        return item.kit if level == 1 else props.make(item.spec, self.time, level)

    def _changed(self, made, item, state, t):
        """제자리에서 커지고 바뀐 조각들."""
        rows, out = made.array(), Kit()
        keep = np.ones(len(rows), bool)
        for i, change in enumerate(item.parts):
            if change is None:
                continue
            now = change.at(t)
            keep[i] = now.seen >= .01
            if keep[i]:
                rows[i] = solid.changed(rows[i], now, item.spec["size"])
        if state is not None and not state.plain:
            rows = solid.stretch(rows, state.grow, state.off)
        out.rows = rows[keep].tolist()
        out.owners, out.parts = [o for o, k in zip(made.owners, keep) if k], [p for p, k in zip(made.parts, keep) if k]
        return out

    def _flow(self, kit, name, item, t, bodies):
        """물줄기·연기·불의 그 시각 조각들."""
        spec, state, m = item.spec, self._state(name, t), self.item(name, t)
        size = spec["size"] * (1.0 if state is None else float(state.grow.mean()))
        a, b = spec.get("show", (0, 1))
        span = (a * self.seconds if a > 0 else -math.inf, b * self.seconds if b < 1 else math.inf)
        phase = self.drift + 3.1 * list(self.items).index(name)
        kit.owner = name
        if spec["kind"] == "smoke":
            (flow.steam if self.fresh else flow.smoke)(kit, m, size, spec["color"], spec["accent"], t, span, phase)
        elif spec["kind"] == "fire":
            flow.fire(kit, m, size, spec["color"], spec["accent"], t, Change(spec, self.seconds, item.low, item.high).there(t), phase)
        else:
            end, floor = self._landing(spec, m[:3, 3], t, max(span[0], 0.0))
            flat = math.hypot(end[0] - m[0, 3], end[2] - m[2, 3])
            arc = spec.get("arc", .18 * flat)
            flow.stream(kit, m[:3, 3], end, arc, size, spec["color"], spec["accent"], t, span, phase, floor, self._crash(item, m[:3, 3], end, arc, size, bodies, t))

    def _crash(self, item, a, b, arc, size, bodies, t):
        """물줄기가 인물의 머리나 몸통에 부딪히면 (닿는 s, 갈라져 흘러내리는 길들). 아니면 None."""
        best = None
        for name, body in bodies.items():
            if name == item.parent:
                continue
            rows = body.array()[np.isin(body.parts, ("head", "body"))]
            s = flow.crash(a, b, arc, rows)
            if s is not None and (best is None or s < best[0]):
                best = s, name, rows
        if best is None:
            return None
        s, name, rows = best
        role, hit = self.roles[name], flow.lerp_drop(a, b, s, arc)
        yaw, big = self.root(role, t)[2], role.body.size
        middle = rows[:, 12:15].mean(0)
        ways = []
        for off in (1.0, -1.1, 1.6, -1.75, 2.3, -2.5):  # 얼굴 앞은 비운다
            way = yaw + off
            out = np.array([math.cos(way), 0, -math.sin(way)])
            if hit[1] > middle[1] + .15 * big:  # 머리: 모난 머리의 겉에 붙어 내려온다
                edge = .17 / max(abs(math.cos(off)), abs(math.sin(off)))
                wide = [(edge * .7, .004), (edge, -.03), (edge + .016, -.1), (edge + .012, -.2), (max(edge, .2), -.3)]
            else:
                wide = [(.05, 0), (.11, -.05), (.14, -.14), (.15, -.24)]
            ways.append([hit, *(np.array([lerp(hit[0], middle[0], .5), max(hit[1] + down * big, b[1]), lerp(hit[2], middle[2], .5)]) + out * far * big for far, down in wide)])
        return s, ways

    def _landing(self, spec, start, t, begun=0.0):
        """물줄기가 떨어지는 점과 그곳이 마른 바닥인지. 인물을 겨누면 물이 나오기 시작한 때의 자리로 곧게 흘러 머리를 따라 휘지 않는다."""
        to, water = spec.get("to"), self.water(t)
        if isinstance(to, dict):
            key = next(k for k in ("on", "in", "by") if k in to)
            name = to[key]
            if name in self.roles:
                role = self.roles[name]
                root, p, _ = self._solo(role, begun)
                head = put(root, put(role.body.frames(p)[2], (.05 if role.beast else 0, .12, 0)) * role.body.size)
                flat, floor = math.hypot(head[0] - start[0], head[2] - start[2]), max(water, .004)
                if flat < .15 * role.body.size or start[1] <= head[1] + .1:  # 바로 위면 곧장 아래로, 옆에서 쏘면 그 점으로
                    return (np.array([start[0], floor, start[2]]), water < .01) if start[1] > head[1] else (head, False)
                over = math.sqrt((start[1] - floor) / (start[1] - head[1]))  # 비켜서면 그대로 지나 바닥에 떨어지게 같은 길을 늘인다
                return np.array([start[0] + (head[0] - start[0]) * over, floor, start[2] + (head[2] - start[2]) * over]), water < .01
            if key != "by":
                item = self.items[name]
                return put(self.deck(name, t), (0, item.top, 0)), False
            c = self._centre(name, t)
            x, z = c[0] + {"left": -.4, "right": .4}.get(to.get("side"), 0), c[2] + {"front": .4, "back": -.4}.get(to.get("side"), 0)
        elif to is None:
            x, z = start[0], start[2]
            under = spec["at"].get("on") if isinstance(spec["at"], dict) else None
            if under in self.items and self.items[under].spec["kind"] in ("sink", "washbasin"):  # 수도꼭지 물은 그 통에 떨어진다
                return np.array([x, start[1] - .28 * self.items[under].spec["size"], z]), False
        else:
            x, z = self._grid(to)
        return np.array([x, max(water, .004), z]), water < .01


def _meet(a, b):
    """바닥의 네모 둘((가운데 x·z, 각도, 반 길이 x·z))이 겹치는가."""
    d = np.array([b[0] - a[0], b[1] - a[1]])
    sides = [np.array([(math.cos(q[2]), -math.sin(q[2])), (math.sin(q[2]), math.cos(q[2]))]) for q in (a, b)]
    return all(abs(d @ axis) < sum(q[3] * abs(s[0] @ axis) + q[4] * abs(s[1] @ axis) for q, s in zip((a, b), sides)) for axis in (*sides[0], *sides[1]))


def _height(rows, m, x, z):
    """물건(제자리 조각들, 자리 m)의 (x, z)에서 가장 높은 겉. 거기에 없으면 None."""
    tops = []
    for row in rows:
        a = m[:3, :3] @ np.array([row[[0, 4, 8]], row[[1, 5, 9]], row[[2, 6, 10]]])  # 열이 조각의 축
        d, up, half = a.T @ (np.array([x, 0, z]) - put(m, row[12:15])), a[1], row[[3, 7, 11]]
        low, high = -math.inf, math.inf
        for v, u, h in zip(d, up, half):
            if abs(u) < 1e-6:
                low, high = (low, high) if abs(v) <= h else (1.0, -1.0)
            else:
                p, q = sorted(((-h - v) / u, (h - v) / u))
                low, high = max(low, p), min(high, q)
        if low <= high:
            tops.append(high)
    return max(tops) if tops else None


def role_pose(role, t):
    """그 시각에 자리 잡은 이름난 자세."""
    name = role.spec["pose"]
    for t0, _, goal in role.poses:
        if t0 <= t:
            name = next((n for n in ("sit", "lie", "sleep", "stand") if abs(role.body.base(n)["y"] - goal["y"]) < 1e-6), "stand")
    return name if name in role.body.POSTURES else "stand"


# ---------------------------------------------------------------- 혼자 하는 몸짓: (인물, 자세, 지난 초, 길이, 세기, 시각) → 자세
def _tilt(role, p, u, d, w, t):
    return {**p, "head_roll": p["head_roll"] + .38 * w * (1 if role.seed % 2 else -1), **({"ear": p["ear"] + .25 * w} if role.beast else {})}


def _nod(role, p, u, d, w, t):
    return {**p, "head": p["head"] - w * .22 * (.5 - .5 * math.cos(u * 9))}


def _shake(role, p, u, d, w, t):
    return {**p, "head_yaw": p["head_yaw"] + w * .35 * math.sin(u * 10), **({"ear": p["ear"] + w * .3 * math.sin(u * 10)} if role.beast else {})}


def _talk(role, p, u, d, w, t):
    open_ = max(math.sin(u * (9 if role.beast else 14)), 0) * (.6 + .4 * math.sin(u * 3.1))
    return {**p, "jaw": p["jaw"] + w * (.5 if role.beast or role.loud else .3) * open_, "head": p["head"] + w * (.12 if role.beast else .04) * open_}


def _wag(role, p, u, d, w, t):
    return {**p, "tail_yaw": p["tail_yaw"] + w * .8 * math.sin(u * 13), "tail": p["tail"] + .2 * w, "roll": p["roll"] + w * .03 * math.sin(u * 13 + .8)}


def _surprise(role, p, u, d, w, t):
    jump, stay = math.exp(-((u - .13) / .09) ** 2), rise(0, .12, u) * (1 - rise(d - min(.35, d / 3), d, u))
    if role.beast:
        return {**p, "wide": p["wide"] + stay, "ear": p["ear"] + .55 * stay, "y": p["y"] + .035 * jump, "pitch": p["pitch"] + .1 * stay, "neck": p["neck"] + .22 * stay, "x": p["x"] - .035 * stay,
                "head": p["head"] + .06 * stay, "jaw": p["jaw"] + .16 * stay, "tail": p["tail"] + .4 * stay, "blink": lerp(p["blink"], 1.0, stay)}
    hands = np.array(p["hands"], float)
    hands = lerp(hands, np.array([(.2, p["y"] + .33, -.15), (.2, p["y"] + .33, .15)]), .85 * stay * (1 - actors.lying(p)))
    return {**p, "wide": p["wide"] + stay, "jaw": p["jaw"] + .5 * stay, "pitch": p["pitch"] + .1 * stay, "y": p["y"] + .012 * jump, "hands": hands, "blink": lerp(p["blink"], 1.0, stay)}


def _joy(role, p, u, d, w, t):
    hop = w * abs(math.sin(u * 7.5))
    tall = rise(.75, .97, p["y"] / role.body.REST["y"])  # 서 있는 정도
    out = {**p, "happy": p["happy"] + w, "y": p["y"] + (.012 + .023 * tall) * hop, "head_roll": p["head_roll"] + .1 * w * math.sin(u * 3.75)}
    if role.beast:
        return {**out, "jaw": p["jaw"] + .24 * w, "tail_yaw": p["tail_yaw"] + w * .8 * math.sin(u * 14), "ear": p["ear"] + .2 * w * math.sin(u * 15), "neck": p["neck"] + .08 * w}
    hands = np.array(p["hands"], float)
    # 서 있으면 두 손을 번쩍, 앉아 있으면 가슴 앞에서 손뼉(옆에서 봐도 얼굴을 가리지 않게)
    apart = .05 + .07 * abs(math.sin(u * 9))
    clap, cheer = (np.array([(x, y, -z), (x, y, z)]) for x, y, z in ((.27, p["y"] + .25, apart), (.13, p["y"] + .43 + .04 * hop, .31)))
    hands = lerp(hands, lerp(clap, cheer, tall), .9 * w * (1 - actors.lying(p)))
    return {**out, "hands": hands, "jaw": p["jaw"] + .16 * w}


def _wary(role, p, u, d, w, t):
    if role.beast:
        low = w * min(max((p["y"] - role.body.base("lie")["y"]) / .15, 0), 1)  # 이미 엎드렸으면 더 낮추지 않는다
        return {**p, "y": p["y"] - .035 * low, "neck": p["neck"] - .42 * lerp(w, low, .6), "head": p["head"] + .1 * w, "ear": p["ear"] - .5 * w, "tail": p["tail"] - 1.5 * w, "x": p["x"] - .025 * w * (1 + .4 * math.sin(u * 2.2))}
    hands = np.array(p["hands"], float)
    hands = lerp(hands, np.array([(.19, p["y"] + .2, -.05), (.19, p["y"] + .2, .05)]), .8 * w * (1 - actors.lying(p)))
    return {**p, "pitch": p["pitch"] + .07 * w, "head": p["head"] - .12 * w, "hands": hands, "head_roll": p["head_roll"] + .06 * w * math.sin(u * 2)}


def _wave(role, p, u, d, w, t):
    hands = np.array(p["hands"], float)
    hands[1] = lerp(hands[1], np.array([.1, p["y"] + .5, .28 + .07 * math.sin(u * 10)]), w)
    return {**p, "hands": hands}


SIMPLE = {"tilt": _tilt, "nod": _nod, "shake": _shake, "talk": _talk, "wag": _wag, "surprise": _surprise, "joy": _joy, "wary": _wary, "wave": _wave}
