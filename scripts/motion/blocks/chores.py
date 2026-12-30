"""절구 찧기(pound)·사다리 오르기(climb)와 붙잡기(steady)·초인종 누르기(knock의 to가 doorbell). Show가 strikes를 거쳐 물려받는다.

셋 다 닿는 자리에서부터 거꾸로 푼다. 찧기: 공이의 가장 낮은 점을 반죽 겉에 놓고 손을 자루에 맞춘다. 오르기: 손과 발은 가로대의 자리에 붙어 있다가
한 번에 두 칸씩 옮겨 짚고, 몸은 그 사이를 고르게 올라간다. 누르기: 편 손가락의 끝을 단추 겉에 놓고 손을 뒤로 물린다.
"""

import math

import numpy as np

from . import actors, moon, scene, wares
from .solid import Kit, chain, heading, put, rise, support, turn, wrap

FRONT = -math.pi / 2
POUND, HOLD, LIFT = .74, .12, .17  # 찧는 사이(초), 반죽에 닿아 누르는 시간(초), 들어 올리는 높이(크기 1에서 m)
APART = .062  # 치는 자리가 절구 가운데에서 찧는 이 쪽으로 떨어진 거리. 둘이 찧어도 공이끼리 부딪히지 않는다
ASLANT = .38, .6  # 공이가 옆으로 기운 각도: 어른과 토끼, 아이(공이가 키에 견주어 길어 얼굴을 더 비켜야 한다)
BESIDE = .17  # 공이가 찧는 이의 한가운데에서 옆으로 비켜 선 거리(크기 1에서)
SHOULDER, APART_HANDS = .98, .17  # 공이를 든 윗손의 높이(크기 1에서)와 두 손 사이(공이 길이의 몫)
CLIMB, STANCE = .44, .62  # 오르는 빠르기(m/s), 손발 하나가 한 바퀴 가운데 가로대에 붙어 있는 몫
OFF = .27  # 오르는 몸과 사다리 사이(크기 1에서)
MOUNT = .5  # 땅에서 사다리로 옮겨 타는 시간(초)
SOLE = .07  # 발바닥에서 가로대를 딛는 데(발의 가운데에서 앞으로)
TURNED = 1.05  # 오르는 사람이 카메라에서 돌아선 각도: 옆얼굴이 보인다
PRESS = .2  # 단추를 누르고 있는 시간(초)


def pressed(hits, t, down=.06, stay=HOLD, back=.33):
    """그때 눌린 정도(0~1)."""
    return max((rise(h, h + down, t) * (1 - rise(h + stay, h + stay + back, t)) for h in hits if h <= t), default=0.0)


class Chores:
    def _prepare(self):
        """행동을 풀기 앞의 채비: 초인종마다의 문, 처음부터 사다리에 올라 있을 사람들, 달 위와 옥상의 문 달린 집."""
        clean, self._bells, self._pounds, self._pushes, self._ropes, self._helpers, self._queue, self._hut = self.scene, {}, {}, {}, {}, {}, 0, None
        self.new = int(scene.engine(clean)) >= 6  # 여섯째 엔진의 것을 쓰는 장면
        doors = [t["id"] for t in clean["things"] if t["kind"] == "door"]
        for thing in clean["things"]:
            if thing["kind"] == "doorbell":
                by = scene.named(thing["at"]) if isinstance(thing["at"], dict) else None
                self._bells[thing["id"]] = by if by in doors else doors[0] if doors else None
        first = {}
        for act in clean["acts"]:
            if scene.ACTS[act["do"]][4] and (act["who"] not in first or act["start"] < first[act["who"]]["start"]):
                first[act["who"]] = act
        for act in clean["acts"]:
            if act["do"] == "climb" and first[act["who"]] is act and act["start"] * self.seconds <= .5:
                self._ropes.setdefault(act["to"], []).append(act["who"])
        if self.new and doors and clean["set"]["kind"] in moon.HUT and clean["set"]["kind"] == "rooftop":
            self.stage.back = -1.5  # 난간보다 앞에 계단참을 세우고, 사람은 그 앞에만 선다
            left, _, right, front = self.stage.roam
            self.stage.roam = left, self.stage.back + .3, right, front

    def _bring(self):
        """문 뒤에 있다가 나올 사람이 맨 먼저 쥐는 것은 쥔 채로 나온다."""
        for n, act in enumerate(self.scene["acts"]) if self.new else ():
            who, what = act["who"], act.get("what")
            if act["do"] == "grab" and who in self._answers and not self.items[what].holds and not any(a is not act and a["who"] == who and scene.ACTS[a["do"]][4] and a["start"] < act["start"] for a in self.scene["acts"]):
                self._held_first.add(n)
                self._pass(-1.0, "grab", f"acts[{n}](grab)", who, what, who)

    def _line_up(self, role):
        """남이 초인종을 누르는 동안 곁에 있는 사람은 문과 카메라 사이를 비우고 누르는 이의 뒤에 줄을 선다."""
        me = role.spec["id"]
        bell = next((a["to"] for a in self.scene["acts"] if a["do"] == "knock" and a["to"] in self._bells and me not in (a["who"], a.get("answer"))), None)
        if bell is None or not isinstance(role.spec["at"], str) or role.spec["at"] not in scene.SPOTS or any(a["who"] == me and scene.ACTS[a["do"]][4] for a in self.scene["acts"]):
            return
        x, door = self.items[bell].rest[0, 3], self._bells[bell]
        side = -1 if door and x < self.items[door].rest[0, 3] else 1
        self._queue += 1
        role.x, role.z, role.yaw = x + side * (.38 + .56 * self._queue), self.stage.back + .5 + .3 * self._queue, FRONT - side * 1.0

    def _shelter(self, x):
        """달 위나 옥상에 문을 두면 그 문이 달린 작은 집을 함께 세운다."""
        kind = self.scene["set"]["kind"]
        if self.new and self._hut is None and kind in moon.HUT:
            self.stage.kit.owner = "set"
            self._hut = moon.hut(self.stage.kit, kind, x, self.stage.back)

    def _press_of(self, name, t):
        """절구의 반죽이나 초인종의 단추가 그때 눌린 정도."""
        if name in self._pounds:
            return pressed(self._pounds[name], t)
        return pressed(self._pushes[name], t, .07, PRESS, .12) if name in self._pushes else 0.0

    # ---------------------------------------------------------------- 찧기
    def _dough(self, name, t, who=None):
        """절구 안 반죽에서 (who가) 치는 자리의 겉(세계 좌표)."""
        size = self.items[name].spec["size"]
        top = wares.DOUGH - wares.SQUASH * self._press_of(name, t)
        m = self.item(name, t)
        if not who:
            return put(m, (0, top * size, 0))
        # 저마다 제 쪽 반죽을 친다(손이 닿고, 둘이 찧어도 공이끼리 부딪히지 않게)
        way = np.array([self.roles[who].x - m[0, 3], 0, self.roles[who].z - m[2, 3]])
        low, flat = wares.LUMP
        return put(m, (0, (low + (top - low) * math.sqrt(1 - (APART / flat) ** 2)) * size, 0)) + way / np.linalg.norm(way) * APART * size

    def _do_pound(self, where, role, act, t0, t1):
        what, to, size = act["what"], act["to"], role.body.size
        if self._blocked(where, role.spec["id"], (to,), t0):
            return
        mortar, others = self.items[to], self._pounds.setdefault(to, [])
        c, new = self.item(to, 0)[:3, 3], self._fresh_start(role)
        both = len({a["who"] for a in self.scene["acts"] if a["do"] == "pound" and a["to"] == to}) > 1
        far = .225 * mortar.spec["size"] + .15 * size
        best = None
        for off in ((1.35, -1.35, 0) if both else (1.2, -1.2, .95, -.95, 1.45, -1.45)):  # 절구 뒤쪽에 비껴 서서 얼굴과 절구 안이 함께 보이게
            yaw = self._open(math.pi / 2 + off + math.pi, 1.15)
            # 공이는 얼굴 바로 앞이 아니라 카메라에서 먼 쪽 어깨 앞에 세운다
            x, _, z = c - turn("y", yaw)[:3, :3] @ np.array([far, 0, -BESIDE * size * math.copysign(1, math.cos(yaw))])
            bad = self._crowd(x, z, role.body.WIDTH * size, {role.spec["id"], to}) + .3 * abs(abs(off) - (1.35 if both else 1.2)) + .15 * math.hypot(x - role.x, z - role.z)
            if best is None or bad < best[0]:
                best = bad, float(x), float(z), yaw
        _, x, z, yaw = best
        begin = self._arrive(where, role, to, (x, z, yaw), t0, t1, new)
        if begin is None:
            return
        ready = new and begin <= .3 * self.seconds
        shift = .5 * POUND if others else 0.0  # 둘이 한 절구를 찧으면 번갈아 친다
        first = begin + (.32 if ready else .8) + shift
        last = max(min(t1, self.seconds) - .3, first)
        count = act.get("times") or int((last - first) / POUND) + 1
        gap = min(max((last - first) / max(count - 1, 1), .5), POUND) if act.get("times") else POUND
        hits = [first + gap * n for n in range(count)]
        t1 = max(t1, hits[-1] + .4)
        self._in_time(where, hits[0])
        others += hits
        begin = 0.0 if ready else begin
        role.overlays.append(("pound", begin, t1, {"what": what, "into": to, "who": role.spec["id"], "hits": hits, "ready": ready, "yaw": yaw}))
        role.looks.append((begin, to))
        role.free = max(role.free, t1)

    @staticmethod
    def _fresh_start(role):
        """아직 몸 쓰는 일을 하지 않아 시작 자리를 옮겨도 되는가."""
        return not (role.trips or role.slides or role.poses or role.rides or role.seat or role.lift or role.hid) and role.pose == "stand" and all(do in scene.ACTS and not scene.ACTS[do][4] for do, *_ in role.overlays)

    def _arrive(self, where, role, name, goal, t0, t1, new):
        """goal(x, z, 각도)에 선다. 처음 하는 일이면 거기서 시작하고, 아니면 걸어간다. 못 가면 None."""
        if new:
            role.x, role.z, role.yaw = float(goal[0]), float(goal[1]), goal[2]
            role.begin = (role.x, role.z, role.yaw, role.lift)
            self._memo.clear()
            return t0
        begin, size = self._up(role, t0, t1), role.body.size
        far = math.hypot(goal[0] - role.x, goal[1] - role.z)
        if far > .05 or abs(wrap(goal[2] - role.yaw)) > .1:
            for share in (.6, .4):
                begin = self._go(where, role, begin, max(begin + .4, min(begin + .4 + far / (role.body.RUN * share * size), self.seconds - .8)), goal, but=(name,)).t1
                far = math.hypot(goal[0] - role.x, goal[1] - role.z)
                if far < .05:
                    break
        if far > .12:
            self._far(where, role, name, name, far)
            return None
        return begin

    @staticmethod
    def _lifted(hits, t):
        """그때 공이 끝이 반죽 겉에서 떨어진 몫(0~1). 칠 때부터 HOLD초는 0."""
        before = max((h for h in hits if h <= t), default=None)
        after = min((h for h in hits if h > t), default=None)
        gap = after - before if before is not None and after is not None else 1.0
        up = 1.0 if before is None else rise(before + HOLD, before + HOLD + min(.36, .5 * gap), t)
        return up * (1 - (0.0 if after is None else rise(after - .2, after, t) ** 1.6))

    def _pounding(self, who, name, t):
        """who가 name으로 찧는 중이면 (찧는 자세가 된 정도 0~1, 값들)."""
        for do, t0, t1, more in self.roles[who].overlays:
            if do == "pound" and more["what"] == name and t0 <= t <= t1:
                k = 1.0 if more["ready"] else rise(t0, t0 + .5, t)
                return k * (1.0 if t1 > self.seconds - .05 else 1 - rise(max(t1 - .3, more["hits"][-1] + HOLD), t1, t)), more
        return None

    def _pestle(self, more, t):
        """찧는 동안 공이의 자리: 가장 낮은 점이 반죽의 겉(또는 그 위로 들어 올린 높이)에 온다. 윗끝은 얼굴을 비켜 카메라에서 먼 쪽으로 기운다."""
        item, up = self.items[more["what"]], self._lifted(more["hits"], t)
        spot = self._dough(more["into"], t, more["who"]) + (0, LIFT * self.roles[more["who"]].body.size * up, 0)
        m = chain(turn("x", -ASLANT[self.roles[more["who"]].body.size < .8]), turn("y", more["yaw"]))
        made = Kit()
        made.join(item.kit, m)
        low = support(made.array(), np.array([0, -1.0, 0]), True)
        m[:3, 3] = spot - low
        return m

    def _pound_pose(self, role, root, p, t, t0, t1, more):
        k, _ = self._pounding(role.spec["id"], more["what"], t)
        m, size, up = self._pestle(more, t), role.body.size, self._lifted(more["hits"], t)
        # 윗손은 들어 올렸을 때 어깨쯤에 오게 쥔다(키가 작으면 낮게)
        rest, long_ = self._dough(more["into"], t0, more["who"])[1] + LIFT * size, wares.PESTLE * self.items[more["what"]].spec["size"]
        high = min(max((SHOULDER * size - rest) / long_, .37), .7)
        q = self._both(role, root, {**p, "y": p["y"] - .03 * (1 - up)}, [put(m, (0, s * long_, 0)) for s in (high, high - APART_HANDS)])
        q["head"] = q["head"] + .1 * up
        return actors_mix(p, q, k)

    @staticmethod
    def _both(role, root, p, spots):
        """두 손(왼, 오른)이 저마다 spots(세계 좌표)를 쥔 자세. 두 손이 다 닿을 만큼만 허리를 숙인다."""
        body, back = role.body, np.linalg.inv(root)
        goals, reach = [put(back, s) / body.size for s in spots], (body.UPPER + body.FORE) * .985

        middle = sum(goals) / 2
        way = min(max(math.atan2(-middle[2], max(middle[0], .1)), -.8), .8)

        def lean(u):
            return {**p, "twist": p["twist"] + .5 * way, "pitch": p["pitch"] - .8 * u, "x": p["x"] - .04 * u}

        def short(u):
            frame = body.frames(lean(u))[0]
            return max(float(np.linalg.norm(body.shoulder(frame, side) - goal)) for side, goal in zip((-1, 1), goals)) - reach
        steps = np.linspace(0, 1, 26)
        gaps = [short(u) for u in steps]
        n = next((n for n, gap in enumerate(gaps) if gap <= 0), None)
        u = float(steps[int(np.argmin(gaps))]) if n is None else 0.0 if n == 0 else float(steps[n] - gaps[n] / (gaps[n] - gaps[n - 1]) * (steps[n] - steps[n - 1]))
        q, hands = lean(u), []
        for side, goal in zip((-1, 1), goals):
            shoulder = body.shoulder(body.frames(q)[0], side)
            hands.append(shoulder + (goal - shoulder) * min(1, reach * 1.01 / max(float(np.linalg.norm(goal - shoulder)), 1e-6)))
        return {**q, "hands": np.array(hands)}

    # ---------------------------------------------------------------- 사다리
    def _stand_ladder(self, x):
        """사다리의 각도: 오르는 사람의 옆얼굴이 카메라에 보이게 돌려 세운다."""
        return wrap(FRONT + (TURNED if x < -.5 else -TURNED) + math.pi)

    def _do_climb(self, where, role, act, t0, t1):
        name, me, size = act["to"], role.spec["id"], role.body.size
        if role.climb:
            self.warnings.append(f"{where}: {me}는 이미 사다리에 올라 있어요")
            return
        m, on = self.item(name, 0), self._ropes.get(name, [])
        spot = put(m, (OFF * size, 0, 0))
        goal = float(spot[0]), float(spot[2]), wrap(math.atan2(-m[2, 0], m[0, 0]) + math.pi)
        rows = self._helpers.setdefault(("climb", name), [])
        if me in on:  # 처음부터 오르는 중: 먼저 적은 사람이 위
            below = [self._size_of(n) for n in on[on.index(me) + 1:]]
            high = 2.1 * wares.RUNG * self.items[name].spec["size"] + sum(1.5 * s + .1 for s in below)
            begin, role.x, role.z, role.yaw = 0.0, *goal
            role.begin, mount = (role.x, role.z, role.yaw, 0.0), 0.0
            self._memo.clear()
        else:
            self._start_near(where, role, goal[0], goal[1], role.body.RUN * .4 * size * max(t1 - t0 - 1.2, .8))
            begin = self._arrive(where, role, name, goal, t0, t1, False)
            if begin is None:
                return
            if rows:  # 앞사람의 발이 내 손이 닿을 데를 지날 때까지 기다린다
                begin = max(begin, *(b + max(1.5 * size + .1 - h, 0) / CLIMB for b, h in rows))
            high, mount = 0.0, MOUNT
            self._in_time(where, begin + MOUNT)
        rows.append((begin, high))
        role.climb = begin, high, mount, name
        role.overlays.append(("climb", begin, math.inf, {"to": name}))
        role.looks.append((begin, "ahead"))
        role.free = max(role.free, t1)

    def _size_of(self, name):
        """장면에 적힌 사람의 크기(몸을 만들기 앞에도 안다)."""
        return actors.KINDS[(row := next(r for r in self.scene["cast"] if r["id"] == name))["kind"]].SIZE[row["kind"]] * row["size"]

    def climbed(self, role, t):
        """그때 발이 있는 높이(m). 사다리에 오르기 앞이면 None."""
        if not role.climb or t < role.climb[0]:
            return None
        begin, high, mount, name = role.climb
        u = t - begin
        slow = max(u - mount * .5, 0) ** 2 / (2 * .3) if mount and u < mount * .5 + .3 else u - (mount * .5 + .15 if mount else 0)  # 옮겨 타며 천천히 떠난다
        most = float(self.items[name].high[1]) - 1.6 * role.body.size
        return min(high + CLIMB * max(slow, 0.0), most)

    @staticmethod
    def rung(h, step, middle, side):
        """발 높이가 h일 때 손발 하나의 (짚은 가로대의 차례, 옮겨 짚는 몫 0~1). middle: 붙어 있는 동안의 가운데가 발 높이에서 몇 칸 위인가, side: 0이나 1(번갈아)."""
        c = h / (2 * step) + (middle - side + STANCE) / 2
        n = math.floor(c)
        return 2 * n + side, max(c - n - STANCE, 0) / (1 - STANCE)

    def _climb_pose(self, role, root, p, t, t0, t1, more):
        """손과 발이 가로대를 짚은 자세."""
        begin, _, mount, name = role.climb
        size, item, h = role.body.size, self.items[name], self.climbed(role, t)
        step, m, back = wares.RUNG * item.spec["size"], self.item(name, t), np.linalg.inv(root)
        travel = step * STANCE / size
        y = .075 + math.sqrt((role.body.THIGH + role.body.SHIN) ** 2 * .98 - (OFF - SOLE) ** 2) - travel
        q = {**p, "x": 0.0, "y": y, "pitch": -.06 + .02 * math.sin(math.pi * h / step), "twist": .05 * math.sin(math.pi * h / step), "roll": 0.0, "splay": 1.0, "toe": np.zeros(2)}
        reach = math.floor(.97 * size / step)  # 손은 어깨보다 조금 위의 가로대를 잡는다
        feet, hands = [], []
        for i in (0, 1):
            z = -1 if i == 0 else 1
            at, k = self.rung(h, step, 0, i)
            high = max(at, 0) * step, max(at + 2, 0) * step
            up = high[0] + (high[1] - high[0]) * rise(0, 1, k) + (.0145 * item.spec["size"] if at > 0 or k > .5 else 0.0)
            feet.append(put(back, put(m, ((SOLE + .1 * math.sin(math.pi * k)) * size, up, -z * .1 * size))) / size)
            at, k = self.rung(h, step, reach, (reach + i + 1) % 2)
            up = (at + 2 * rise(0, 1, k)) * step
            hands.append(put(back, put(m, ((.02 + .08 * math.sin(math.pi * k)) * size, up, -z * .125 * size))) / size)
        q["feet"], q["hands"] = np.array(feet), np.array(hands)
        w = rise(begin, begin + mount, t) if mount else 1.0
        return {**actors_mix(p, q, w), "splay": w}

    def _do_steady(self, where, role, act, t0, t1):
        name, me, size = act["to"], role.spec["id"], role.body.size
        m, held = self.item(name, 0), self._helpers.setdefault(name, [])
        far = 1 if m[2, 2] < 0 else -1  # 화면에서 먼 쪽의 기둥
        slots = [((-.36 * size, far * .04), ((0, wares.RAIL), (0, -wares.RAIL))), ((-.05 * size, far * (wares.RAIL + .33 * size)), ((0, far * wares.RAIL),) * 2)]
        if len(held) >= len(slots):
            self.warnings.append(f"{where}: 사다리를 붙잡을 자리는 둘까지라 {me}는 곁에 서 있어요")
            return
        (x, z), rails = slots[len(held)]
        spot, aim = put(m, (x, 0, z)), put(m, (0, 0, rails[0][1] + rails[1][1]))
        yaw = self._open(heading(aim[0] - spot[0], aim[2] - spot[2]), 1.13)
        begin = self._arrive(where, role, name, (float(spot[0]), float(spot[2]), yaw), t0, t1, self._fresh_start(role) and t0 <= .5)
        if begin is None:
            return
        held.append(me)
        role.overlays.append(("steady", 0.0 if begin == t0 and t0 <= .5 else begin, t1 if act.get("end") is not None else self.seconds + 1, {"to": name, "rails": rails, "ready": begin == t0 and t0 <= .5}))
        role.free = max(role.free, t1)

    def _steady_pose(self, role, root, p, t, t0, t1, more):
        w = (1.0 if more["ready"] else rise(t0, t0 + .4, t)) * (1 - rise(t1 - .35, t1, t))
        m, size = self.item(more["to"], t), role.body.size
        same = more["rails"][0] == more["rails"][1]
        spots = [put(m, (x, (1.02 - .2 * same * n) * size, z)) for n, (x, z) in enumerate(more["rails"])]
        side = [float((put(np.linalg.inv(root), s))[2]) for s in spots]
        order = (1, 0) if side[0] > side[1] or same else (0, 1)  # 가까운 쪽 손으로 저마다
        q = self._both(role, root, p, [spots[n] for n in np.argsort(order)])
        return actors_mix(p, q, w)

    # ---------------------------------------------------------------- 초인종
    def _low_bell(self, row):
        """아이가 누를 초인종은 손이 닿을 만큼 낮게 단다(내린 만큼, 0 이하)."""
        sizes = [self._size_of(a["who"]) for a in self.scene["acts"] if a["do"] == "knock" and a["to"] == row["id"]]
        return min(1.15 * min(sizes, default=1.0) - wares.BUTTON[1] * row["size"], 0.0)

    def _button(self, bell, t):
        """단추 겉의 한가운데(세계 좌표)."""
        out, y = wares.BUTTON
        return put(self.item(bell, t), np.array([out - .011 * self._press_of(bell, t), y, 0]) * self.items[bell].spec["size"])

    def _press_pose(self, role, root, p, t, t0, t1, more):
        """편 손가락의 끝을 단추에 댄다."""
        w, size, hits = rise(t0, t0 + .32, t) * (1 - rise(t1 - .3, t1, t)), role.body.size, more["hits"]
        off = min((max(h - t, 0) / .16 if t < h else max(t - h - PRESS, 0) / .16 for h in hits), default=1.0)
        tip = self._button(more["bell"], t) + (0, 0, .085 * rise(0, 1, off))
        i, spot, q = more["hand"], tip + (0, 0, actors.FINGER * size), p
        for _ in range(6):
            q = self._arm(role, root, q, i, spot, 1, most=.3)
            hand = np.asarray(q["hands"][i], float)
            elbow = role.body.elbow(role.body.frames(q)[0], hand, -1 if i == 0 else 1)
            along = root[:3, :3] @ ((hand - elbow) / max(np.linalg.norm(hand - elbow), 1e-6))
            spot = tip - along * actors.FINGER * size
        q = self._arm(role, root, q, i, spot, 1, bend=False)
        return {**actors_mix(p, q, w), "point": (i, w)}


def actors_mix(p, q, k):
    """자세 둘을 섞는다(q에만 있는 값은 그대로)."""
    if k >= 1:
        return q
    return {**p, **{n: p[n] + (np.asarray(v) - p[n]) * k if n in p and n != "point" else v for n, v in q.items() if n not in p or v is not p[n]}}

