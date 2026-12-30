"""행동 하나로 적는 큰 일: 붓기(pour)·넣기(add)·쌓기(stack)·문 두드리기(knock). Show가 물려받는다. 천장·벽·바닥 치기(strike)는 strikes.py.

시간표를 짤 때 _do_<이름>이 몸짓(role.overlays)과 물건의 자리(holds)를 정하고, 담긴 것이 바뀌는 때(_events)와 흐르는 것(_streams)을 적어 둔다.
그릴 때는 pool()이 그 시각에 담긴 모습을, pouring()이 떨어지는 것의 조각을 준다. 물줄기는 언제나 든 것의 입에서 나와 받는 것 안에 떨어진다.
"""

from dataclasses import replace
import math

import numpy as np

from . import flow, foods, pools, scene, walk
from .solid import BOX, Kit, chain, heading, move, put, rgb, rise, turn, wrap
from .strikes import Strikes

FRONT = -math.pi / 2
RIM = {"bowl": .13, "cup": .13, "pot": .2, "basket": .2, "bucket": .26, "bathtub": .52, "water_tank": 1.32, "box": .35}  # 받는 것의 가장자리 높이
SPOUTS = {"bottle": (0, .33), "can": (.03, .14), "cup": (.058, .13), "pot": (.18, .2), "bowl": (.2, .13), "bucket": (.15, .26), "basket": (.19, .2), "box": (.2, .34), "bag": (0, .42), "ramen_bag": (0, .3), "soup_packet": (.06, .012), "kimchi_box": (.11, .15)}  # 붓는 입: 앞, 높이
TILTS = {"bottle": 1.95, "can": 1.9, "bag": 2.1, "ramen_bag": 2.25, "soup_packet": 1.35, "cup": 1.75}  # 다 기울인 각도
THICK = {"bottle": .42, "can": .4, "cup": .4, "soup_packet": .3}  # 물줄기의 굵기
FALL = .42  # 놓은 것이 안으로 들어가는 데 걸리는 초
LIES = {"ramen_bag": .15}  # 눕혀 쌓는 것: 세웠을 때의 가운데 높이


class Deeds(Strikes):
    def _ready(self):
        """행동을 풀기 앞의 채비: 적지 않은 집기를 채우고, 뚜껑을 열 것과 문 뒤에 숨길 사람을 찾는다(자리를 정하기 전에 부른다)."""
        self._events, self._streams, self._adds, self._doors, self._rests, self._piles, self._stages = {}, [], {}, {}, {}, {}, {}
        acts = self.scene["acts"]
        self._opened = {a["to"] for a in acts if a["do"] in ("pour", "add")}
        self._answers = {}
        for act in acts:
            if act["do"] == "knock" and act.get("answer"):
                self._answers.setdefault(act["answer"], self._bells.get(act["to"], act["to"]))

    def _take(self):
        """붓고 넣고 쌓을 것을 집었다고 적지 않았으면 처음부터 들고 있다(scene.held와 같은 규칙)."""
        order, done = sorted(enumerate(self.scene["acts"]), key=lambda p: (p[1]["start"], p[0])), []
        for n, act in order:
            if act["do"] in scene.HANDLES and not any(a.get("what") == act["what"] or a["who"] == act["who"] and a["do"] in ("grab", "drop", "give", *scene.HANDLES) for a in done):
                item = self.items[act["what"]]
                item.spec = {k: v for k, v in item.spec.items() if k not in ("lift", "moves", "sway", "show")}
                self._pass(-1.0, "grab", f"acts[{n}]({act['do']})", act["who"], act["what"], act["who"])
            done.append(act)

    # ---------------------------------------------------------------- 시간표
    def _blocked(self, where, me, names, t):
        """제가 든 것이나 그 안의 것을 받는 쪽으로 쓰려는가."""
        for name in names:
            who, which = self._carrier(name, t) if name in self.items else (None, None)
            if who == me:
                self.problems.append(f"{where}: {me}가 '{which}'을(를) 든 채로는 '{name}'에 할 수 없어요. '{name}'을(를) 탁자나 바닥에 놓아 주세요")
                return True
        return False

    def _come(self, where, role, name, t0, t1):
        """그것 곁으로 간다. 갈 수 없으면 None(고칠 점은 적어 두었다)."""
        c = self._centre(name, t0)
        t1 = self._time_to(role, t0, t1, math.hypot(c[0] - role.x, c[2] - role.z) - .3, .45)
        self._start_near(where, role, c[0], c[2], role.body.RUN * .69 * role.body.size * .45 * (t1 - t0) + (self._size(name, 0) if self._huge(name) else .35))
        before = len(self.problems)
        begin = self._near(where, role, name, t0, t1)
        return None if len(self.problems) > before else begin

    def _time_to(self, role, t0, t1, far, share):
        """far(m)만큼 걸어가 할 시간이 모자라면 끝을 늦춘다. share: 그 길이에서 걷는 데 쓰는 몫."""
        return max(t1, min(t0 + max(far, 0) / (role.body.RUN * .7 * role.body.size) / share, self.seconds - .1))

    def _start_near(self, where, role, x, z, far):
        """처음 하는 일인데 시간 안에 갈 수 없이 멀면(한 번에 갈 수 있는 거리 far) 그 사람을 (x, z)에 더 가까운 데서 시작하게 한다."""
        gap = math.hypot(role.x - x, role.z - z)
        if gap <= far or role.trips or role.rides or role.seat or role.poses or role.pose != "stand" or role.spec["id"] in self._answers or role.lift:
            return
        way, half = heading(role.x - x, role.z - z), role.body.WIDTH * role.body.size
        spots = [(x + far * math.cos(way + a), z - far * math.sin(way + a), abs(a)) for a in (0, .35, -.35, .7, -.7, 1.1, -1.1)]
        px, pz, _ = min(spots, key=lambda s: self._crowd(s[0], s[1], half, {role.spec["id"]}) + .2 * s[2])
        role.x, role.z = float(px), float(pz)
        role.begin = (role.x, role.z, role.yaw, role.lift)
        self._memo.clear()
        self.warnings.append(f"{where}: {role.spec['id']}가 멀리 있어 더 가까운 곳에서부터 시작해요")

    def _in_time(self, where, at):
        if at > self.seconds - .25:
            self.warnings.append(f"{where}: 시간이 모자라 다 보이지 않아요. start를 당기거나 앞의 행동을 줄여 주세요")

    def _do_pour(self, where, role, act, t0, t1):
        what, to, me = act["what"], act["to"], role.spec["id"]
        if self._blocked(where, me, (to,), t0):
            return
        begin = self._come(where, role, to, t0, t1)
        if begin is None:
            return
        t1 = max(t1, begin + 1.5)
        long_ = t1 - begin
        up, stop = begin + min(.5, .24 * long_), t1 - min(.65, .27 * long_)
        tip = up + min(.35, .16 * long_)
        self._in_time(where, tip + .3)
        kind, own = self.items[what].spec["kind"], self.items[what].spec.get("fill", "none")
        fill = act.get("fill") or (own if own != "none" else scene.POURS.get(kind, "water"))
        role.overlays.append(("pour", begin, t1, {"what": what, "into": to, "up": up, "tip": tip, "stop": stop}))
        role.looks.append((begin, to))
        role.free = max(role.free, t1)
        chunk = fill in ("noodles", "kimchi")
        self._streams.append({"what": what, "to": to, "fill": fill, "span": (tip, stop), "chunk": chunk})
        self._events.setdefault(to, []).append((tip + .28, tip + .28 + max(.8, .4 * long_) if chunk else stop + .2, fill, act.get("makes"), "pour"))
        self._events.setdefault(what, []).append((tip, stop, fill, None, "drain"))

    def _do_add(self, where, role, act, t0, t1):
        what, to, me = act["what"], act["to"], role.spec["id"]
        if self._blocked(where, me, (to,), t0):
            return
        begin = self._come(where, role, to, t0, t1)
        if begin is None:
            return
        item, base = self.items[what], self.items[to]
        at, t1 = self._contact(begin, t1, .55)
        self._in_time(where, at + .3)
        kind = item.spec["kind"]
        brings = "noodles" if kind == "chopsticks" and item.spec.get("fill") == "noodles" else scene.MIXES.get(kind)
        gone = bool(act.get("makes") or brings) and "in" in scene.features(base.spec)
        rim = self.rim(to, at)
        x, z = self._real(role, begin)[:2]
        far = math.hypot(x - rim[0], z - rim[2])
        lean = max(far - .5 * role.body.size, 0) / max(far, 1e-6)  # 큰 통이면 손이 닿는 가장자리 위에서 놓는다
        hand = rim + np.array([x - rim[0], 0, z - rim[2]]) * lean + (0, max(item.middle - item.low[1], .03) + .05, 0)
        spot = put(self.item(to, at), (0, base.top, 0))
        spot = spot + (0, self._buoy(base, item, 0.0), 0)
        role.overlays.append(("drop", begin, t1, {"what": what, "at": at, "spot": hand, "into": to}))
        role.looks.append((begin, to))
        role.free = max(role.free, t1)
        self._pass(at, "drop", where, me, what, None, (spot, to))
        self._adds[what] = (at, to, gone)
        if gone:
            self._events.setdefault(to, []).append((at + .8 * FALL, at + .8 * FALL + 1.0, brings or "none", act.get("makes"), "add"))

    def _do_stack(self, where, role, act, t0, t1):
        what, to, me = act["what"], act["to"], role.spec["id"]
        name = to if isinstance(to, str) and to in self.items else to["on"] if isinstance(to, dict) and to.get("on") in self.items else None
        if name and self._blocked(where, me, (name,), t0):
            return
        final = self._slot(what, to, name, t0)
        item = self.items[what]
        centre = put(final, (0, item.middle, 0))
        begin = self._reach_for(where, role, name, centre, t0, t1)
        if begin is None:
            return
        at, t1 = self._contact(begin, t1, .55)
        pile = self._piles[self._pile_key(to)]
        if pile["last"] is not None and at < pile["last"] + .18:  # 아래 것이 놓인 뒤에 얹는다
            at = pile["last"] + .18
            t1 = max(t1, at + .45)
        pile["last"] = at
        self._in_time(where, at)
        role.overlays.append(("drop", begin, t1, {"what": what, "at": at, "spot": centre + (0, .03, 0)}))
        role.looks.append((begin, what))
        role.free = max(role.free, t1)
        self._rests[what, at] = final
        self._pass(at, "drop", where, me, what, None, (final[:3, 3], name))

    @staticmethod
    def _pile_key(to):
        return repr(to)

    def _slot(self, what, to, name, t):
        """더미의 다음 자리(물건의 자리 행렬). 아래 줄부터 피라미드로 쌓는다."""
        item, key = self.items[what], self._pile_key(to)
        lies = LIES.get(item.spec["kind"])
        low, high = item.low, item.high
        wide, thick = float(high[2] - low[2]), float(high[0] - low[0]) if lies else float(high[1] - max(low[1], 0))
        if key not in self._piles:
            most, skip = 3, 0
            if name:
                base = self.items[name]
                m = self.item(name, t)
                carries = {"on", "flat"} & set(scene.features(base.spec))
                yaw = math.atan2(-m[2, 0], m[0, 0])
                if not carries:  # 첫 봉지 곁에 이어 쌓는다
                    skip, ground = 1, float(m[1, 3])
                else:
                    ground = float(m[1, 3]) + base.top
                    most = max(int((base.high[2] - base.low[2]) * .92 / max(wide, .02)), 1)
                frame = chain(move(m[0, 3], ground, m[2, 3]), turn("y", yaw))
            else:
                x, z = self._grid(to, 1.0) if not isinstance(to, dict) else self._centre(to.get("by"))[[0, 2]] + (.7, .2)
                frame = chain(move(x, 0, z), turn("y", FRONT))
            count = skip + sum(1 for a in self.scene["acts"] if a["do"] == "stack" and self._pile_key(a["to"]) == key)
            row = next(n for n in range(1, 41) if n * (n + 1) / 2 >= count)
            self._piles[key] = {"frame": frame, "row": min(row, most), "next": skip, "tops": {}, "last": None}
        pile = self._piles[key]
        index, layer, row = pile["next"], 0, pile["row"]
        pile["next"] += 1
        while index >= row:
            index, layer, row = index - row, layer + 1, max(row - 1, 1)
        side = (index - (row - 1) / 2) * wide * 1.03
        ground = 0.0
        for (x0, x1), top in pile["tops"].items():  # 겹치는 아래 것의 꼭대기
            if x0 < side + wide * .4 and x1 > side - wide * .4:
                ground = max(ground, top)
        if not layer:
            ground = max(ground, self._bump(name, pile["frame"], side))
        pile["tops"][side - wide / 2, side + wide / 2] = ground + thick
        n = pile["next"]
        spot = chain(pile["frame"], move(.02 * math.sin(n * 2.1), ground, side), turn("y", .1 * math.sin(n * 1.7)))
        if lies:  # 등을 대고 눕는다: 앞면이 위로
            return chain(spot, move(lies, -float(low[0]), 0), turn("z", math.pi / 2))
        return chain(spot, move(0, -float(max(low[1], 0)), 0))

    def _bump(self, name, frame, side):
        """그 자리에 이미 놓여 있는 것(이나 지은 더미)의 높이."""
        x, y, z = put(frame, (0, 0, side))
        tops = [0.0]
        for other, item in self.items.items():
            if (other == name and item.spec["kind"] == "build" or name and item.parent == name and not item.holds) and "flow" not in scene.features(item.spec):
                top = self._top_at(other, x, z)
                if top is not None:
                    tops.append(top - y)
        return max(tops) if name else 0.0

    def _reach_for(self, where, role, name, spot, t0, t1):
        """탁자나 바닥의 한 점에 손이 닿는 곳으로 간다. 시작할 수 있는 때, 갈 수 없으면 None."""
        x, z, yaw, _ = self._real(role, t0)
        size, base = role.body.size, self.items.get(name)
        gap = math.hypot(spot[0] - x, spot[2] - z)
        want = arm = (role.body.REACH if role.beast else .46) * size  # 짐승은 입으로 놓는다
        way = heading(x - spot[0], z - spot[2])
        if base is not None and not base.parent and "small" not in scene.features(base.spec):  # 탁자 가장자리에 선다
            c = self.item(name, t0)[:3, 3]
            if math.hypot(x - c[0], z - c[2]) > 1e-3:
                way = heading(x - c[0], z - c[2])
            want = max(want, self._size(name, way) + .2 * size)
        shown = (lambda way, x: way) if role.beast else self._shown
        off = abs(wrap(shown(heading(spot[0] - x, spot[2] - z), x) - yaw))
        if self.aboard(role) or role.pose in ("chair", "sit") and gap < .8 * size or want * .8 < gap < want * 1.15 and off < .5:
            return t0
        begin = self._up(role, t0, t1)
        t1 = self._time_to(role, begin, t1, gap, .5)
        self._start_near(where, role, spot[0], spot[2], role.body.RUN * .69 * size * .5 * (t1 - begin) + .4)
        x, z = role.x, role.z
        me, half = role.spec["id"], role.body.WIDTH * size
        best = None
        for turned in (0, .5, -.5, 1.0, -1.0, 1.6, -1.6, 2.3, -2.3, math.pi):
            far = max(arm, self._size(name, way + turned) + .2 * size) if want > arm else want
            px, pz = spot[0] + far * math.cos(way + turned), spot[2] - far * math.sin(way + turned)
            bad = self._crowd(px, pz, half, {me, name}) + self._backing(me, px, pz, spot) + .2 * abs(turned) + .1 * math.hypot(px - x, pz - z)
            if best is None or bad < best[0]:
                best = bad, px, pz
        _, px, pz = best
        far, split = math.hypot(px - x, pz - z), begin + (t1 - begin) * .5
        if far > role.body.RUN * .75 * size * (split - begin) + .08:
            self._far(where, role, name or "center", name or "center", gap)
            return None
        return min(self._go(where, role, begin, split, (px, pz, shown(heading(spot[0] - px, spot[2] - pz), px)), but=(name,) if name else ()).t1, split)

    # ---- 문
    def _behind(self, role):
        """문을 열어 줄 사람의 처음 자리: 안으로 열리는 문짝(경첩은 화면 오른쪽)이 스치지 않을 만큼 뒤. 문이 열릴 때까지 보이지 않는다."""
        m = self.items[self._answers[role.spec["id"]]].rest
        role.x, role.z, role.yaw, role.pose, role.hid = float(m[0, 3]) - .16, float(m[2, 3]) - .86, FRONT, "stand", math.inf
        act = next(a for a in self.scene["acts"] if a["do"] == "knock" and a.get("answer") == role.spec["id"])
        role.free = (act.get("end") or min(act["start"] + scene.ACTS["knock"][5] / self.seconds, 1.0)) * self.seconds

    def _doorstep(self, role, door):
        """두드리는 사람이 설 자리(x, z, 각도)와 쪽: 문 옆으로 비켜서서 얼굴이 보이게. 초인종이면 문에서 먼 쪽에 선다."""
        m, size = self.items[door].rest, role.body.size
        if self._bells.get(door):
            side = 1 if m[0, 3] >= self.items[self._bells[door]].rest[0, 3] else -1
            x, z = float(m[0, 3]) + side * (.06 + .2 * size), float(m[2, 3]) + .1 + .36 * size
            return (x, z, self._shown(heading(m[0, 3] - x, m[2, 3] - z), x, side, 1.62)), side
        side = 1 if role.x >= m[0, 3] else -1
        if not self.stage.roam[0] <= m[0, 3] + side * .6 <= self.stage.roam[2]:
            side = -side
        x, z = float(m[0, 3]) + side * (.26 + .24 * size), float(m[2, 3]) + .1 + .32 * size
        return (x, z, self._shown(heading(m[0, 3] - x, m[2, 3] - z), x, side, 1.62)), side

    def _do_knock(self, where, role, act, t0, t1):
        door, me = act["to"], role.spec["id"]
        bell = door if door in self._bells else None
        (goal, side), size = self._doorstep(role, door), role.body.size
        begin = self._up(role, t0, t1)
        self._start_near(where, role, goal[0], goal[1], max(role.body.RUN * .6 * size * (self.seconds - 1.9 - begin), .3))
        far = math.hypot(goal[0] - role.x, goal[1] - role.z)
        split = max(begin + (t1 - begin) * .42, min(begin + max(.35 + far / (role.body.RUN * .6 * role.body.size), 1.3 if bell else 0), self.seconds - 1.9))  # 멀면 걷는 데 더 쓴다
        if far > .1 or abs(wrap(goal[2] - role.yaw)) > .3:
            if far > role.body.RUN * .75 * role.body.size * (split - begin) + .08:
                self._far(where, role, door, door, far)
                return
            begin = min(self._go(where, role, begin, split, goal, but=(door,)).t1, split)
        t1 = max(t1, begin + 2.0)
        m = self.items[door].rest
        spot = np.array([m[0, 3] + side * .24, 1.0 * size, m[2, 3] + .03])
        other = self.roles.get(act.get("answer"))
        if other is not None and other.hid != math.inf:
            self.warnings.append(f"{where}: {act['answer']}는 이미 문 밖에 나와 있어요")
            other = None
        long_ = t1 - begin
        end = begin + max(.5 * long_, 1.25) if other is not None else t1
        if bell:
            hits = [begin + .62] if long_ < 2.6 or other is not None else [begin + .62, begin + 1.25]
            root = self.root_matrix(role, begin)
            role.overlays.append(("press", begin, end + .15, {"bell": bell, "hits": hits, "hand": self._hand(role, root, self._button(bell, begin))}))
            self._pushes[bell] = self._pushes.get(bell, []) + hits
        else:
            role.overlays.append(("knock", begin, end + .15, {"spot": spot, "side": side}))
        role.looks.append((begin, door))
        role.free = max(role.free, t1)
        if other is None:
            return
        door = self._bells.get(door, door)
        m = self.items[door].rest
        opens = end + .05
        self._in_time(where, opens + .3)
        self._doors[door] = (opens, opens + .45)
        other.hid = opens
        # 마주 볼 때 얼굴이 뒤로 돌아가지 않게, 나온 사람은 두드린 사람보다 앞으로 나오지 않고 두드린 사람은 옆으로 한 걸음 비켜 준다
        out = (float(m[0, 3]) - side * .04, min(float(m[2, 3]) + .2 + .44 * other.body.size, max(role.z, float(m[2, 3]) + .42) - .08), FRONT + side * .8)
        left, _, right, _ = self.stage.roam
        aside = min(max(role.x + side * .14, left), right), max(role.z, float(m[2, 3]) + .42)
        made, _ = walk.trip(other.body, opens + .28, max(t1, opens + 1.0), (other.x, other.z, other.yaw), out, roam=(-99, -99, 99, 99))
        other.trips.append(made)
        other.x, other.z, other.yaw = out
        other.free = max(made.t1, t1)
        other.looks.append((opens, me))
        role.looks.append((opens + .1, act["answer"]))
        self._go(where, role, opens + .25, opens + .85, (*aside, self._shown(heading(out[0] - aside[0], out[1] - aside[1]), aside[0], side, 2.0 if bell else 1.62)), but=(door, act["answer"]))

    def door(self, name, t):
        """문이 열린 정도(0~1). 두드려 여는 문이 아니면 None."""
        if name not in self._doors:
            return None
        return max(rise(*self._doors[name], t), float(self.items[name].spec.get("open", 0)))

    def _doorway(self, kit, name):
        """사람이 나올 문 뒤의 벽을 문틀만큼 뚫는다(조각의 차례는 그대로 두고 남는 토막은 뒤에 붙인다). 문보다 높은 벽이 있었으면 "room"(뒤에 어두운 칸), 아니면 "frame"."""
        m, size = self.items[name].rest, self.items[name].spec["size"]
        x, z, half, tall, wall = float(m[0, 3]), float(m[2, 3]), .43 * size, 1.84 * size, False
        for i in range(len(self.stage.kit.rows)):
            row = np.array(kit.rows[i])
            c, h, turned = row[12:15], row[[3, 7, 11]], row[[0, 1, 2, 4, 5, 6, 8, 9, 10]]
            if int(row[15]) % 8 != BOX or np.abs(turned - np.eye(3).ravel()).max() > 1e-6:
                continue
            low, high = c - h, c + h
            if high[1] < .01 or low[1] > tall or high[0] < x - half or low[0] > x + half or high[2] < z - 1.3 * size or low[2] > z - .005:
                continue
            wall = wall or high[1] > tall and low[0] < x - half and high[0] > x + half
            pieces = [((low[0], low[1]), (x - half, high[1])), ((x + half, low[1]), (high[0], high[1])), ((max(low[0], x - half), max(tall, low[1])), (min(high[0], x + half), high[1]))]
            made = []
            for (x0, y0), (x1, y1) in pieces:
                if x1 - x0 > .004 and y1 - y0 > .004:
                    one = row.copy()
                    one[[12, 13]], one[[3, 7]] = ((x0 + x1) / 2, (y0 + y1) / 2), ((x1 - x0) / 2, (y1 - y0) / 2)
                    one[20] = min(one[20], one[[3, 7, 11]].min() * .999)
                    made.append(tuple(one))
            kit.rows[i] = made[0] if made else tuple(np.where(np.arange(len(row)) == 13, -50.0, row))  # 다 뚫렸으면 땅 밑으로
            kit.rows += made[1:]
            kit.owners += [kit.owners[i]] * len(made[1:])
            kit.parts += [kit.parts[i]] * len(made[1:])
        return "room" if wall else "frame"

    def unseen(self, name, t):
        """문 뒤에 있어 아직 보이지 않는가(그 사람이 든 물건도)."""
        if name in self.roles:
            return t < self.roles[name].hid
        who, _ = self._carrier(name, t)
        return who is not None and t < self.roles[who].hid

    # ---------------------------------------------------------------- 담긴 것
    def _settle_pools(self):
        """담긴 것이 바뀌는 차례를 정한다: 이름 → [처음 모습, (시작, 끝, 뒤의 모습)…]."""
        for name, events in self._events.items():
            spec = self.items[name].spec
            if spec["kind"] not in (*pools.INSIDE, "bathtub"):
                continue
            events = sorted(events, key=lambda e: (e[0], e[1]))
            now = pools.of(spec.get("fill"), spec.get("topping"))
            _, _, brings, makes, how = events[0]
            now = (now if now != pools.Pool() else pools.of(brings)) if how == "drain" else pools.first(now, brings, makes)
            wet = sum(1 for e in events if e[4] != "drain" and (pools.of(e[2]).liquid or e[3] and pools.of(e[3]).liquid))
            out, last = [now], -math.inf
            for a, b, brings, makes, how in events:
                a = max(a, last)
                if how == "drain":
                    now = replace(now, level=0.0, heap=0.0, topping=())
                else:
                    liquid = pools.of(brings).liquid or makes and pools.of(makes).liquid
                    now = pools.after(now, brings, makes, 1 / max(wet, 1) if liquid else 1.0)
                    wet -= bool(liquid)
                last = max(b, a + .2)
                out.append((a, last, now))
            self._stages[name] = out

    def pool(self, name, t):
        """그 시각에 담긴 모습. 1판의 설명이고 바뀌지도 않으면 None(예전 모양으로 그린다)."""
        spec = self.items[name].spec
        if name not in self._stages and not self.fresh or "in" not in scene.features(spec):
            return None
        now = pools.of(spec.get("fill"), spec.get("topping"))
        if name in self._stages:
            now, *rows = self._stages[name]
            for a, b, then in rows:
                if t <= a:
                    break
                now = pools.blend(now, then, min((t - a) / (b - a), 1.0))
        left = self._level(name, t)
        return now if left == 1 else replace(now, level=now.level * left, heap=now.heap * left)

    # ---------------------------------------------------------------- 붓는 자세와 물줄기
    def rim(self, name, t):
        """받는 것의 가장자리 한가운데(세계 좌표)."""
        item = self.items[name]
        return put(self.item(name, t), (0, RIM[item.spec["kind"]] * item.spec["size"] if item.spec["kind"] in RIM else item.high[1] if "in" in scene.features(item.spec) else item.top, 0))

    def _pouring(self, who, name, t):
        """who가 name을 붓는 중이면 (기울인 정도 0~1, 들어 올린 정도 0~1, 몸짓의 값들)."""
        for do, t0, t1, more in self.roles[who].overlays:
            if do == "pour" and more["what"] == name and t0 <= t <= t1:
                return (rise(more["up"] - .12, more["tip"], t) * (1 - rise(more["stop"], more["stop"] + .32, t)), rise(t0, more["up"], t) * (1 - rise(more["stop"] + .15, t1, t)), more)
        return None

    def spout(self, name):
        """붓는 입의 자리(제자리 좌표)와 다 기울인 각도."""
        item = self.items[name]
        kind, size = item.spec["kind"], item.spec["size"]
        x, y = SPOUTS.get(kind, (float(item.high[0]) / size, float(item.high[1]) / size))
        return np.array([x, y, 0.0]) * size, TILTS.get(kind, 1.45)

    def _pour_pose(self, role, root, p, t, t0, t1, more):
        """붓는 입이 받는 것 바로 위에 오도록 손을 든다."""
        item, rim = self.items[more["what"]], self.rim(more["into"], t)
        tip, lift, _ = self._pouring(role.spec["id"], more["what"], t)
        mouth, most = self.spout(more["what"])
        yaw = heading(rim[0] - root[0, 3], rim[2] - root[2, 3])
        away = chain(turn("y", yaw), turn("z", -most))[:3, :3] @ (mouth - (0, item.middle, 0))
        ahead = np.array([math.cos(yaw), 0, -math.sin(yaw)])
        inner = self._inner(more["into"])
        spot = rim - ahead * .3 * inner + (0, .05 + .02 * item.spec["size"], 0) - away
        spot = spot + (0, .12 * float(item.high[1]) * (1 - tip), 0)
        big = item.wide / role.body.size > .09
        return self._two(role, root, p, spot, item, lift) if big else self._touch(role, root, p, spot, lift, ("pour", t0))

    def _inner(self, name):
        """받는 것의 안쪽 반지름."""
        item = self.items[name]
        kind, size = item.spec["kind"], item.spec["size"]
        return pools.INSIDE[kind][3] * size if kind in pools.INSIDE else .8 * float(min(item.high[0], item.high[2]))

    def _landing_in(self, name, start, t):
        """start에서 나온 것이 떨어지는 점: 받는 것 안의 겉."""
        item, m = self.items[name], self.item(name, t)
        pool, c = self.pool(name, t) or pools.of(item.spec.get("fill")), m[:3, 3]
        inside = item.spec["kind"] in (*pools.INSIDE, "bathtub")
        y = pools.height(item.spec, pool) if inside else item.top
        d = np.array([start[0] - c[0], start[2] - c[2]])
        far, most = float(np.hypot(*d)), .5 * self._inner(name)
        d = d * min(1, most / max(far, 1e-6))
        if item.spec["kind"] == "build":
            top = self._top_at(name, c[0] + d[0], c[2] + d[1])
            return np.array([c[0] + d[0], top if top is not None else m[1, 3] + y, c[2] + d[1]])
        return np.array([c[0] + d[0], m[1, 3] + y + .004, c[2] + d[1]])

    def pouring(self, kit, t):
        """쏟아지는 것과 튀는 방울의 그 시각 조각들."""
        for n, one in enumerate(self._streams):
            a, b = one["span"]
            if not a <= t <= b + 1.2:
                continue
            what, to, fill = one["what"], one["to"], one["fill"]
            when = min(t, b)
            start, end = put(self.item(what, when), self.spout(what)[0]), self._landing_in(to, put(self.item(what, when), self.spout(what)[0]), t)
            rim, size = self.rim(to, t), self.items[what].spec["size"]
            outside = math.hypot(start[0] - rim[0], start[2] - rim[2]) > .9 * self._inner(to)
            arc = max(rim[1] + .06 - start[1], 0) + .05 if outside else .015  # 가장자리 밖에서 부으면 넘어 들어가게 솟는다
            kit.owner = what
            kind = self.items[what].spec["kind"]
            if one["chunk"]:
                self._chunks(kit, fill, 1 if kind == "ramen_bag" else 3, start, end, arc, t, a, b, size)
            elif fill in ("kibble", "rice"):
                flow.grains(kit, start, end, arc, .02, pools.COLORS[fill], t, (a, b))
            elif kind == "soup_packet":
                flow.grains(kit, start, end, arc, .009, pools.COLORS[fill], t, (a, b))
            else:
                flow.stream(kit, start, end, arc, THICK.get(kind, .75) * size ** .5 * min(self._inner(to) / .14, 1), pools.COLORS[fill], "white" if fill == "water" else pools.COLORS[fill], t, (a, b), self.drift + n, False,
                            most=max(.85 * self._inner(to) - math.hypot(end[0] - rim[0], end[2] - rim[2]), .01))
        for what, (at, to, gone) in self._adds.items():
            pool = self.pool(to, t)
            if gone and pool is not None and pool.liquid and 0 <= t - at - .8 * FALL < .6:
                m, item = self.item(to, t), self.items[to]
                kit.owner = to
                flow.splash(kit, put(m, (0, pools.height(item.spec, pool), 0)), t - at - .8 * FALL, min(self._inner(to), .3), pools.color(pool))
        kit.owner = ""

    def _chunks(self, kit, fill, count, start, end, arc, t, a, b, size):
        """덩어리로 떨어지는 것: 면 덩어리, 김치."""
        took = .2 + .24 * float(np.linalg.norm(end - start))
        for i in range(count):
            s = (t - a - i * (b - a) / count) / took
            if not 0 <= s < 1:
                continue
            made = Kit()
            made.owner = kit.owner
            if fill == "noodles":
                foods.block(made, -.03, 1.0)
            else:
                foods.kimchi(made, 0, 0, 0, 1.2, 4)
            kit.join(made, chain(move(*flow.lerp_drop(start, end, s, arc)), turn("y", i * 1.9 + .4), turn("z", 1.2 - 1.2 * s)), size * (1 if count == 1 else .7) * (1 - .4 * rise(.8, 1, s)))

    def _sinking(self, name, start, u, at):
        """안에 넣은 것의 놓은 뒤 자리: 가장자리를 넘어 안으로 떨어진다. (행렬, 줄어든 정도 0~1)."""
        _, to, gone = self._adds[name]
        item, base, s = self.items[name], self.items[to], min(u / FALL, 1.0)
        m, rim = self.item(to, at + u), self.rim(to, at + u)
        spec = base.spec
        pool = self.pool(to, at + u)
        inside = pools.height(spec, pool) if pool is not None and spec["kind"] in (*pools.INSIDE, "bathtub") else base.top
        end = put(m, (0, inside - .6 * float(item.high[1]), 0)) if gone else put(m, (0, base.top, 0)) + (0, self._buoy(base, item, 0.0), 0)
        begin = start[:3, 3]
        over = max(rim[1] + .05 - begin[1], 0) + .03
        out = start.copy()
        out[:3, 3] = begin[0] + (end[0] - begin[0]) * s, begin[1] + (end[1] - begin[1]) * s * s + over * 4 * s * (1 - s) ** 1.5, begin[2] + (end[2] - begin[2]) * s
        return out, 1 - rise(.55, 1.0, s) if gone else 1.0

    def _shrunk(self, name, t):
        """넣어서 사라지는 것의 남은 크기(0이면 없다)."""
        if name in self._adds:
            at, _, gone = self._adds[name]
            if gone and t > at:
                return 1 - rise(.55, 1.0, (t - at) / FALL)
        return 1.0

    # ---- 두드리기
    def _knock_pose(self, role, root, p, t, t0, t1, more):
        """주먹으로 문을 똑똑똑: 문에 닿았다 떨어지기를 되풀이한다."""
        w, u = rise(t0, t0 + .28, t) * (1 - rise(t1 - .25, t1, t)), t - t0
        beat = (u * 3.4) % 4  # 세 번 두드리고 한 박자 쉰다
        away = .085 if beat > 3 else .085 * abs(math.cos(math.pi * beat)) ** .7
        spot = more["spot"] + (0, 0, .05 + away)
        busy = self._holds_big(role, t)
        hand = 1 if busy is None and not any(self._holder(n, t) == role.spec["id"] for n in self.items) else 0
        if busy is None and hand == 1:
            hand = self._hand(role, root, spot)
        return self._arm(role, root, p, hand, spot, w, most=.25)

    def _holds_big(self, role, t):
        """두 손으로 든 물건의 이름."""
        return next((n for n, i in self.items.items() if self._holder(n, t) == role.spec["id"] and i.wide / role.body.size > .09), None)

    def _knocking(self, who, t):
        return any(do in ("knock", "press") and t0 <= t <= t1 for do, t0, t1, _ in self.roles[who].overlays)
