"""든 것의 끝으로 천장·벽·바닥 치기(strike). Show가 deeds를 거쳐 물려받는다.

닿는 자리에서부터 거꾸로 푼다: 도구를 그 각도로 돌렸을 때 쥔 데서 면 쪽으로 가장 멀리 나온 조각까지의 길이를 재고(solid.support), 그만큼 떨어진 곳에 손을 둔다.
그래서 도구의 길이나 모양이 무엇이든 칠 때마다 끝이 면에 꼭 닿는다(뚫지도 뜨지도 않는다).
천장은 이 행동이 있는 장면에서만 CEILING까지 낮추고(sets.Stage.lower), 그래도 손이 모자라면 디딤대에 올라선다.
"""

import math

import numpy as np

from . import props, scene, tree, wares
from .chores import Chores
from .solid import CLOTH, GLOW, GRAIN, MATTE, METAL, VAPOR, BALL, Kit, chain, heading, move, put, rgb, rise, shade, support, swing, turn, wrap

FRONT = -math.pi / 2
CEILING = 2.12  # 천장을 치는 장면의 천장 높이(m). 문틀(1.91)과 창문(2.08)이 들어간다
HIGHEST = 1.23  # 크기 1인 사람이 팔을 들어 쥔 손의 가장 높은 자리
HEAD = 1.4  # 크기 1인 사람의 키
# 도구의 꼬리와 치는 끝(제자리 좌표), 쥘 수 있는 몫(꼬리 0 ~ 끝 1)
TOOLS = {"broom": ((0, 0, 0), (0, 1.217, 0), (.24, .8)), "stick": ((0, 0, 0), (0, 1.22, 0), (.12, .8)), "back_scratcher": ((0, 0, 0), (.01, .585, 0), (.14, .6)),
         "ladle": ((0, 0, 0), (.012, .55, 0), (.13, .55)), "spatula": ((0, 0, 0), (.004, .54, 0), (.13, .55)), "pestle": ((0, 0, 0), (0, wares.PESTLE, 0), (.3, .7)), "umbrella": ((-.17, .87, 0), (-.05, .01, 0), (.1, .4))}
SHIFTS = ((0, 0), (.35, 0), (-.35, 0), (0, .4), (.4, .4), (-.4, .4), (.55, 0), (-.55, 0), (.75, .2), (-.75, .2), (0, .8), (.8, .7), (-.8, .7), (1.2, .3), (-1.2, .3))  # 비켜서 볼 자리(m)
LONG = .8  # 이보다 긴 것은 두 손으로 쥐고, 바닥은 세워 쥔 채 아래 끝으로 친다
AWAY = {"ceiling": .14, "wall": .15, "floor": .16}  # 치려고 물러나는 거리(m)
BEAT, REST = .42, .95  # 횟수를 적지 않으면 쿵쿵쿵 셋마다 한 번 쉰다
TOUCH = .022  # 닿은 채 머무는 시간의 절반(초). 초당 30장에서도 닿은 그림이 한 장은 나온다
LAMPLESS = ("room", "shop", "kitchen", "bathroom")  # 천장에 등이 없는 곳: 흔들리는 등을 하나 단다


def frame(up, ahead):
    """up을 y축, ahead 쪽을 x축으로 하는 회전."""
    y = np.asarray(up, float) / np.linalg.norm(up)
    x = np.asarray(ahead, float) - y * (y @ ahead)
    x /= np.linalg.norm(x)
    return np.stack([x, y, np.cross(x, y)], 1)


def tool(item):
    """물건을 도구로 쥘 때의 (꼬리, 끝, 쥘 수 있는 몫). 모르는 것은 가장 긴 쪽으로 쥔다."""
    size = item.spec["size"]
    if item.spec["kind"] in TOOLS:
        a, b, span = TOOLS[item.spec["kind"]]
        return np.array(a, float) * size, np.array(b, float) * size, span
    half, middle = (item.high - item.low) / 2, (item.high + item.low) / 2
    axis = 1 if half[1] >= .9 * half.max() else int(np.argmax(half))
    arm = np.eye(3)[axis] * half[axis]
    return middle - arm, middle + arm, (.12, .6) if half[axis] > 2.5 * np.sort(half)[1] else (.5, .5)


def mix(p, q, k):
    """자세 둘을 섞는다."""
    return q if k >= 1 else {**p, **{n: p[n] + (np.asarray(v) - p[n]) * k for n, v in q.items() if v is not p[n]}}


class Strikes(Chores):
    def _roof(self):
        """천장을 치는 장면이면 천장을 손이 닿을 높이로 낮춘다. 키 큰 사람이나 세워 둔 것보다 낮아지지는 않는다."""
        self._stools, self._hits, self._lamp = [], [], None
        if not any(a["do"] == "strike" and a["to"] == "ceiling" for a in self.scene["acts"]):
            return
        tops = [HEAD * row["size"] + .12 for row in self.scene["cast"] if row["kind"] in scene.PEOPLE]
        for row in self.scene["things"]:
            has = scene.features(row)
            if "flow" not in has and "small" not in has and not isinstance(row["at"], dict):
                tops.append(float(props.extent(props.make(row, self.time))[1][1]) + row.get("lift", 0.0) + .05)
        self.stage.lower(max([CEILING, *tops]), self.scene["set"]["kind"] != "elevator")

    # ---------------------------------------------------------------- 칠 자리
    def _around(self, t):
        """도구가 닿을 수 있는 것들: 세트와 놓여 있는 물건."""
        kit = Kit()
        kit.rows = list(self.stage.kit.rows)
        for name, item in self.items.items():
            if not item.holds and "flow" not in scene.features(item.spec):
                kit.join(item.kit, self.item(name, t))
        return kit.array()

    @staticmethod
    def _flat(rows, spot, way):
        """spot에서 way 쪽으로 가장 먼저 닿는 면까지의 거리. 둘레까지 고르지 않으면(등·물건의 모서리) None."""
        side = np.eye(3)[[i for i in range(3) if abs(way[i]) < .5]] * .05
        starts = [spot, *(spot + s for s in side), *(spot - s for s in side)]
        far = np.array([tree.cast(rows, s, way)[0][0] for s in starts])
        return float(far[0]) if np.isfinite(far).all() and np.ptp(far) < .012 else None

    def _grips(self, item, face, size):
        """(쥘 자리들, 치는 끝 쪽 방향, 도구 길이). 제자리 좌표."""
        a, b, (low, high) = tool(item)
        long_ = float(np.linalg.norm(b - a))
        if face == "floor" and long_ > LONG and b[1] > a[1]:  # 긴 것은 뒤집지 않고 세워 쥔 채 아래 끝으로
            a, b, low, high = b, a, 1 - high, 1 - low
        return [a + (b - a) * s for s in np.linspace(low, high, 9)], (b - a) / long_, long_

    def _plan(self, item, grip, axis, way, ahead, normal):
        """도구를 way로 겨눌 때의 회전과, 쥔 데서 면 쪽으로 나온 길이."""
        ref = np.array([1.0, 0, 0]) if abs(axis[0]) < .8 else np.array([0, 1.0, 0])
        made, turned = Kit(), frame(way, ahead) @ frame(axis, ref).T
        m = np.eye(4)
        m[:3, :3] = turned
        made.join(item.kit, m @ move(*-grip))
        return turned, support(made.array(), normal)

    def _do_strike(self, where, role, act, t0, t1):
        item, me, size = self.items[act["what"]], role.spec["id"], role.body.size
        face = "wall" if "wall" in act["to"] else act["to"]
        new = not (role.trips or role.slides or role.poses or role.rides or role.seat or role.lift) and role.pose == "stand" and all(do in scene.ACTS and not scene.ACTS[do][4] for do, *_ in role.overlays)
        begin = t0 if new else self._up(role, t0, t1)
        rows = self._around(begin)
        x, z, yaw, _ = self._real(role, begin)
        if face == "ceiling" and max(self._plan(item, grip, axis, (0, 1, 0), (1, 0, 0), np.array([0, 1.0, 0]))[1] for grips, axis, _ in [self._grips(item, face, size)] for grip in grips) < (role.body.HEIGHT + .04 - HIGHEST) * size:
            self.problems.append(f"{where}: '{act['what']}'은(는) 짧아서 머리가 먼저 천장에 닿아요. what을 broom(빗자루)·stick(긴 막대)·back_scratcher(효자손)·ladle(국자)·spatula(뒤집개)처럼 긴 것으로 바꿔 주세요")
            return
        found = None
        for dx, dz in SHIFTS if face != "wall" else SHIFTS[:1]:  # 선 자리에 등이나 가구가 걸리면 한두 걸음 비켜선다
            if (dx or dz) and self._crowd(x + dx, z + dz, .3 * size, {me}) > .05:
                continue
            one = self._reachable(role, item, rows, act["to"], x + dx, z + dz, yaw)
            found = found or one
            if one and (not one[1] or self._crowd(x + dx, z + dz, .3 * size, {me}) < .05 and (new or self._untrod(role, x + dx, z + dz))):  # 디딤대가 가구나 걸어온 길에 걸리지 않는 자리
                found = one
                break
        if found is None:
            self.problems.append(f"{where}: {act['to']}을(를) 칠 빈자리가 없어요. {me}를 가구에서 떨어진 가운데 쪽으로 옮겨 주세요")
            return
        (x, z, yaw), lift, more = found
        far = math.hypot(x - role.x, z - role.z)
        if new:  # 처음 하는 일이면 그 자리에서 시작한다
            if far > 1.6:
                self.warnings.append(f"{where}: {me}는 치는 벽 앞에서부터 시작해요")
            role.x, role.z, role.yaw, role.lift = x, z, yaw, lift
            role.begin = (x, z, yaw, lift)
        elif lift:  # 디딤대 곁까지 가서 올라선다
            near = min(.5 * size / max(far, 1e-6), 1.0)
            side = (x + (role.x - x) * near, z + (role.z - z) * near)
            if math.hypot(side[0] - role.x, side[1] - role.z) > .06:
                begin = self._go(where, role, begin, max(begin + .4, min(begin + .4 + far / (role.body.RUN * .6 * size), self.seconds - 1.5)), (*side, heading(x - role.x, z - role.z))).t1
            role.slides.append((begin, begin + .6, (role.x, role.z, role.yaw, 0.0), (x, z, yaw, lift), .1))
            begin, role.x, role.z, role.yaw, role.lift = begin + .6, x, z, yaw, lift
        else:
            if far > .06 or abs(wrap(yaw - role.yaw)) > .1:
                for share in (.6, .4):
                    begin = self._go(where, role, begin, max(begin + .4, min(begin + .4 + far / (role.body.RUN * share * size), self.seconds - 1.0)), (x, z, yaw)).t1
                    far = math.hypot(x - role.x, z - role.z)
                    if far < .06:
                        break
                if far > .06 and face == "wall":
                    self.problems.append(f"{where}: {me}가 벽까지 갈 시간이 모자라요. 벽 가까이(at을 right나 left로)에서 시작하거나 앞의 행동을 줄여 주세요")
                    return
                found = self._reachable(role, item, rows, act["to"], role.x, role.z, role.yaw, True)
                if found is None:
                    self.problems.append(f"{where}: {act['to']}을(를) 칠 빈자리가 없어요. {me}를 가구에서 떨어진 가운데 쪽으로 옮겨 주세요")
                    return
                _, lift, more = found
                if lift:  # 선 자리에서 재 보니 조금 모자라면 발밑에 놓는다
                    role.slides.append((begin, begin + .5, (role.x, role.z, role.yaw, 0.0), (role.x, role.z, role.yaw, lift), .06))
                    begin, role.lift = begin + .5, lift
        if lift:
            self._stools.append((role.x, role.z, role.yaw, lift, size))
            self._fixed = [*self._fixed, (role.x, role.z, role.yaw, .24 * size, .27 * size)]
        if more["low"] and role.pose != "sit":  # 아주 짧은 것으로 바닥을 치려면 앉는다
            if new:
                role.pose, role.first = "sit", self._posture(role, "sit")
            else:
                self._pose_to(role, "sit", begin, begin + .45)
                begin += .45
        ready = new and begin <= .3 * self.seconds  # 곧 칠 것이면 처음부터 겨누고 있다
        hits = self._beats(begin + (.3 if ready else .7), t1, act.get("times"))
        begin = 0.0 if ready else begin
        t1 = max(t1, hits[-1] + .35)
        self._in_time(where, hits[-1])
        role.overlays.append(("strike", begin, t1, {**more, "what": act["what"], "face": face, "hits": hits, "ready": ready}))
        role.free = max(role.free, t1)
        self._hits += [(t, more["spot"], more["normal"], n) for n, t in enumerate(hits) if t <= self.seconds]
        if face == "ceiling" and self._lamp is None and self.scene["set"]["kind"] in LAMPLESS and self.scene["set"]["decor"]:
            self._lamp = self._hang(more["spot"])

    @staticmethod
    def _untrod(role, x, z):
        """그 사람이 지금 서 있거나 지나온 자리가 아닌가."""
        spots = np.concatenate([np.array([[role.x, role.z], role.begin[:2]]), *(trip.track[:, :2] for trip in role.trips)])
        return float(np.hypot(*(spots - (x, z)).T).min()) > .42 * role.body.size

    def _reachable(self, role, item, rows, to, x, z, yaw, stay=False):
        """그 자리에서 칠 수 있으면 (설 자리, 디딤대 높이, 몸짓의 값들). stay면 걸어가 멈춘 자리에서 다시 푼다."""
        if "wall" in to:
            found = self._at_wall(role, item, rows, to, x, z, stay)
        else:
            found = (self._above if to == "ceiling" else self._below)(role, item, rows, x, z, yaw, stay)
        if found is None:
            return None
        spot, lift, more = found
        more = {"long": False, "low": False, "left": False, **more, "lift": lift}
        for _ in range(2):  # 정말 닿는 점에서 면까지를 다시 재어 맞춘다
            tip = self._tip(item, more["grip"], more["turned"], more["hand"], more["normal"])
            back = more["normal"] * .3
            far = tree.cast(rows, tip - back, more["normal"])[0][0]
            if np.isfinite(far) and abs(far - .3) < .06:
                more["hand"] = more["hand"] + more["normal"] * (far - .3)
        more["spot"] = self._tip(item, more["grip"], more["turned"], more["hand"], more["normal"])
        return spot, lift, more

    def _beats(self, first, t1, times):
        """치는 때들."""
        last = max(min(t1, self.seconds) - .3, first)
        if times:
            gap = min(max((last - first) / max(times - 1, 1), .3), .75)
            return [first + gap * n for n in range(times)]
        out = [first]
        while out[-1] + (gap := REST if len(out) % 3 == 0 else BEAT) <= last:
            out.append(out[-1] + gap)
        return out

    @staticmethod
    def _open(yaw, most=.6):
        """얼굴이 카메라 쪽으로 남게 돌아선 각도의 한도."""
        return wrap(FRONT + min(max(wrap(yaw - FRONT), -most), most))

    def _above(self, role, item, rows, x, z, yaw, stay=False):
        """천장: 선 자리에서 팔을 들어 도구 끝을 댄다. 모자라면 디딤대만큼 올라선다."""
        size, up = role.body.size, np.array([0, 1.0, 0])
        yaw = yaw if stay else self._open(yaw)
        turned = turn("y", yaw)[:3, :3]
        ahead, side = turned[:, 0], turned[:, 2]
        grips, axis, long_ = self._grips(item, "ceiling", size)
        big = item.wide / size > .09
        reach, easy, across, best = (1.0, .95, 0.0, None) if big else (HIGHEST, 1.18, .27, None)
        for a, b in ((.05, .1), (.14, .1), (-.06, .2), (.05, .3), (.3, .1), (-.2, .1), (.2, .35), (-.2, .35)):
            way = up + ahead * a + side * b
            way /= np.linalg.norm(way)
            here = np.array([x, 0, z]) + (ahead * (.24 if big else .16) + side * across) * size
            top = self._flat(rows, here + (0, role.body.HEIGHT * size * .9, 0) + way * .6 * [1, 0, 1], up)
            if top is None:
                continue
            top += role.body.HEIGHT * size * .9
            plans = [(grip, *self._plan(item, grip, axis, way, ahead, up)) for grip in grips]
            fit = [p for p in plans if top - p[2] <= reach * size]
            grip, turned_, tall = min(fit, key=lambda p: abs(top - p[2] - easy * size)) if fit else max(plans, key=lambda p: p[2])
            hand = top - tall
            lift = 0.0 if fit else min(max(hand - easy * size, .1), max(top - (role.body.HEIGHT + .03) * size, hand - reach * size))
            if best is not None and lift > best[1] - .03:
                continue
            spot = here + (0, hand, 0)
            best = (x, z, yaw), lift, {"grip": grip, "turned": turned_, "hand": spot, "normal": up, "long": long_ > LONG, "axis": axis, "big": big}
            if not lift:
                break
        return best

    def _at_wall(self, role, item, rows, to, x, z, stay=False):
        """옆벽: 벽에서 도구 길이만큼 떨어져 비껴 선다(옆모습으로 얼굴·벽·닿는 자리가 함께 보인다)."""
        size, best = role.body.size, None
        sides = [1 if to == "right wall" else -1] if to != "wall" else [1, -1] if not stay else [1 if x > 0 else -1]
        grips, axis, long_ = self._grips(item, "wall", size)
        big = item.wide / size > .09
        for sign in sides:
            normal, yaw = np.array([sign, 0.0, 0.0]), FRONT + (math.pi / 2 - .5 if sign > 0 else -math.pi / 2 + .5 if big else -.45)  # 왼벽은 오른손이 벽 쪽이라 몸을 카메라 쪽으로 더 연다
            way = np.array([sign, .14, .04])
            way /= np.linalg.norm(way)
            plans = [(grip, *self._plan(item, grip, axis, way, normal * 0 + (0, 1.0, 0), normal)) for grip in grips]
            grip, turned_, tall = min(plans, key=lambda p: abs(p[2] - .95))
            aside = 0.0 if big else (.27 if sign > 0 else .2) * size  # 든 손(오른손) 쪽으로 비켜 자루가 몸을 지나지 않게
            wide = item.wide + .02 * size - .15 * size
            ahead = .3 * size if not big else max(math.sqrt(max((.35 * size) ** 2 - wide ** 2, 0)) * .9, .16 * size)  # 두 손이 닿을 만큼 가까이
            for off in (0, .35, -.35, .7, -.7, 1.1, -1.1, 1.6, -1.6) if not stay else (0,):
                for high in (.92, .82, 1.02, .72, 1.12):
                    z_, y = z + off, high * size
                    far = self._flat(rows, np.array([0.0, y + .14 * tall, z_ + aside]), normal)
                    if far is None or far < self._side(rows, z_, sign) - .1:
                        continue
                    hand = np.array([sign * (far - tall), y, z_ + aside])
                    x_ = hand[0] - sign * ahead
                    path = sum(self._crowd(sign * min(abs(x_) + step, self.stage.roam[2]), z_ + near, .12, {role.spec["id"]}) for step in (.35, .8) for near in (.1, .6))  # 자루가 지나는 데와 그 앞(카메라 쪽)이 비었는가
                    bad = self._crowd(x_, z_, role.body.WIDTH * size, {role.spec["id"]}) + path + .3 * abs(off) + .25 * math.hypot(x_ - x, 0) - .1 * (sign > 0) + .5 * abs(high - .92)
                    if best is None or bad < best[0]:
                        best = bad, (x_, z_, wrap(yaw)), 0.0, {"grip": grip, "turned": turned_, "hand": hand, "normal": normal, "long": long_ > LONG, "axis": axis, "big": big, "left": sign < 0 and not big}
        return best and best[1:]

    @staticmethod
    def _side(rows, z, sign):
        """그 z에서 옆벽까지의 거리(손잡이·가구를 뺀 가장 먼 것)."""
        far = [tree.cast(rows, np.array([0.0, y, z]), np.array([sign, 0.0, 0.0]))[0][0] for y in (.55, .8, 1.1, 1.4, 1.75)]
        return max((f for f in far if np.isfinite(f)), default=math.inf)

    def _below(self, role, item, rows, x, z, yaw, stay=False):
        """바닥: 긴 것은 세워 쥐고, 짧은 것은 몸을 숙여 끝으로 친다."""
        size, down = role.body.size, np.array([0, -1.0, 0])
        yaw = yaw if stay else self._open(yaw, .9)
        turned = turn("y", yaw)[:3, :3]
        ahead, side = turned[:, 0], turned[:, 2]
        grips, axis, long_ = self._grips(item, "floor", size)
        big = item.wide / size > .09
        lift = self._real(role, 0)[3]
        for a, b in (((.3, -.22), (.5, -.2), (.15, -.3), (.1, .1), (.6, .2)) if long_ > LONG else ((.3, .12), (.5, .12), (.15, .3), (.3, .5), (.1, .1), (.7, .3), (.3, -.2))):
            way = down + ahead * a + side * b
            way /= np.linalg.norm(way)
            plans = [(grip, *self._plan(item, grip, axis, way, ahead, down)) for grip in grips]
            grip, turned_, tall = min(plans, key=lambda p: abs(p[2] - .74 * size))
            low = tall < .34 * size
            here = np.array([x, 0, z]) + (ahead * .3 + side * (0 if big else .3 if long_ > LONG or low else .17)) * size
            fall = self._flat(rows, here + way * tall * [1, 0, 1] + (0, 1.0, 0), down)
            if fall is None or 1 - fall > .12 + lift:
                continue
            hand = here + (0, 1 - fall + tall, 0)
            return (x, z, yaw), role.lift, {"grip": grip, "turned": turned_, "hand": hand, "normal": down, "long": long_ > LONG, "axis": axis, "big": big, "low": low}
        return None

    @staticmethod
    def _tip(item, grip, turned, hand, normal):
        """면에 닿는 점."""
        m = np.eye(4)
        m[:3, :3], m[:3, 3] = turned, hand - turned @ grip
        made = Kit()
        made.join(item.kit, m)
        return support(made.array(), normal, True)

    # ---------------------------------------------------------------- 그 시각의 몸짓
    @staticmethod
    def _away_by(more, t):
        """그때 끝이 면에서 떨어진 거리(m). 칠 때(hits)는 0."""
        hits, most = more["hits"], AWAY[more["face"]]
        before = max((h for h in hits if h <= t), default=None)
        after = min((h for h in hits if h > t), default=None)
        gap = after - before if before is not None and after is not None else 1.0
        up = 1.0 if before is None else rise(before + TOUCH, before + TOUCH + min(.24, .5 * gap), t)
        down = 0.0 if after is None else rise(after - min(.16, .42 * gap), after - TOUCH, t)
        return most * up * (1 - down)

    def _striking(self, who, name, t):
        """who가 name으로 치는 중이면 (치는 자세가 된 정도 0~1, 값들)."""
        for do, t0, t1, more in self.roles[who].overlays:
            if do == "strike" and more["what"] == name and t0 <= t <= t1:
                k = 1.0 if more["ready"] else rise(t0, t0 + .5, t)
                return k * (1.0 if t1 > self.seconds - .05 else 1 - rise(max(t1 - .35, more["hits"][-1] + .05), t1, t)), more
        return None

    def _strike_pose(self, role, root, p, t, t0, t1, more):
        k, _ = self._striking(role.spec["id"], more["what"], t)
        size, item = role.body.size, self.items[more["what"]]
        spot = more["hand"] - more["normal"] * self._away_by(more, t)
        hold = spot - root[:3, :3] @ np.array([.03, .02, 0]) * size
        if more["big"]:
            return self._two(role, root, p, hold, item, k)
        q = self._arm(role, root, p, 1, hold, 1)
        for _ in range(3):  # 숙인 만큼을 칸칸이 재어 생긴 틈을 마저 메운다
            if np.linalg.norm(put(root, q["hands"][1] * size) - hold) < .0005:
                break
            q = self._arm(role, root, q, 1, hold, 1)
        q = mix(p, q, k)
        if more["long"]:  # 다른 손으로 자루의 가까운 데를 함께 쥔다
            shoulder = put(root, role.body.shoulder(role.body.frames(q)[0], -1) * size)
            way, tail, tip = more["turned"] @ more["axis"], *(float((v - more["grip"]) @ more["axis"]) for v in self._ends(item, more["axis"]))
            s = float((shoulder - spot) @ way)
            s = min(max(s, tail + .08), -.13 * size) if s < 0 and tail + .08 < -.13 * size else min(max(s, .13 * size), tip - .12)
            other = spot + way * s
            if np.linalg.norm(other - shoulder) < (role.body.UPPER + role.body.FORE) * .98 * size:
                q = self._arm(role, root, q, 0, other, k, bend=False)
        if more.get("left"):  # 벽을 본다
            q = {**q, "head_yaw": q["head_yaw"] * (1 - k) - .75 * k}
        if more["face"] == "ceiling":
            q = {**q, "head": q["head"] + .22 * k}
        return q

    @staticmethod
    def _ends(item, axis):
        a, b, _ = tool(item)
        return (a, b) if (b - a) @ axis > 0 else (b, a)

    def _wielded(self, name, who, t, spot, yaw):
        """치는 동안 든 도구의 자리. 치는 중이 아니면 None."""
        pounding = self._pounding(who, name, t)
        if pounding and pounding[0] > 0:
            k, made = pounding[0], self._pestle(pounding[1], t)
            out, middle = np.eye(4), np.array([0, self.items[name].middle, 0])
            out[:3, :3] = swing(turn("y", yaw)[:3, :3], made[:3, :3], k)
            out[:3, 3] = spot * (1 - k) + put(made, middle) * k - out[:3, :3] @ middle
            return out
        now = self._striking(who, name, t)
        if not now or now[0] <= 0:
            return None
        k, more = now
        if more["big"]:  # 두 손으로 드는 것은 손이 아니라 닿는 자리에 맞춘다
            spot = spot * (1 - k) + (more["hand"] - more["normal"] * self._away_by(more, t)) * k
        out = np.eye(4)
        out[:3, :3] = swing(turn("y", yaw)[:3, :3], more["turned"], k)
        grip = np.array([0, self.items[name].middle, 0]) * (1 - k) + more["grip"] * k
        out[:3, 3] = spot - out[:3, :3] @ grip
        return out

    # ---------------------------------------------------------------- 둘레의 반응
    def _stool(self, kit):
        """디딤대: 손이 닿지 않는 사람의 발밑에 처음부터 놓여 있다."""
        for x, z, yaw, tall, size in self._stools:
            m, half = chain(move(x, 0, z), turn("y", yaw)), (.21 * size, .25 * size)
            kit.owner = "set"
            kit.box(m @ move(0, tall - .022, 0), (half[0], .022, half[1]), rgb("sand"), .016, GRAIN)
            for a in (-1, 1):
                for b in (-1, 1):
                    kit.limb(put(m, (a * half[0] * 1.02, .02, b * half[1] * .98)), put(m, (a * half[0] * .78, tall - .04, b * half[1] * .8)), .02, shade(rgb("sand"), .82), GRAIN)
            if tall > .3:
                for a in (-1, 1):
                    kit.limb(put(m, (a * half[0] * .92, tall * .42, -half[1] * .9)), put(m, (a * half[0] * .92, tall * .42, half[1] * .9)), .013, shade(rgb("sand"), .75), GRAIN)
            kit.owner = ""

    def _hang(self, spot):
        """흔들릴 등을 달 천장의 점: 치는 자리 가까이, 사람 머리와 도구를 비켜서 뒤쪽에."""
        left, _, right, _ = self.stage.roam
        best = None
        for dx in (.8, -.8, 1.05, -1.05, 1.3, -1.3):
            for dz in (-.6, -.9, -.3):
                x, z = spot[0] + dx, spot[2] + dz
                near = min([math.hypot(x - r.x, z - r.z) for r in self.roles.values()])
                bad = max(.75 - near, 0) * 4 + max(left - x, 0) + max(x - right, 0) + max(self.stage.back + .35 - z, 0) * 4 + .2 * abs(dx)
                if best is None or bad < best[0]:
                    best = bad, np.array([x, spot[1], z])
        return best[1]

    def shaking(self, kit, t):
        """칠 때마다 떨어지는 먼지와 흔들리는 등."""
        kit.owner = "set"
        for at, spot, normal, n in self._hits:
            u = t - at
            if 0 <= u < .8:
                self._dust(kit, spot, normal, u, n)
        if self._lamp is not None:
            a = sum(.13 * (-1) ** n * math.exp(-2.2 * (t - at)) * math.sin(7.5 * (t - at)) for at, _, _, n in self._hits if t > at)
            m = chain(move(*self._lamp), turn("z", min(max(a, -.2), .2)))
            kit.rod(m @ move(0, -.012, 0), .05, .05, .012, rgb("white"), r=.006, mat=MATTE)
            kit.limb(put(m, (0, -.02, 0)), put(m, (0, -.16, 0)), .006, rgb("dark gray"), METAL)
            kit.rod(m @ move(0, -.215, 0), .15, .05, .06, rgb("yellow"), r=.012, mat=CLOTH)
            kit.ball(m @ move(0, -.275, 0), .05, rgb("#fff0c8") * 1.6, GLOW)
        kit.owner = ""

    @staticmethod
    def _dust(kit, spot, normal, u, n):
        """먼지: 부스러기 몇 알이 떨어지고 뿌연 것이 조금 퍼진다."""
        wall, roof = abs(normal[0]) > .5, normal[1] > .5  # normal은 면을 향한다
        grain, haze = (rgb("#7a6550"), rgb("#6b5a49")) if roof else (rgb("#d8cfc0"), rgb("#efe8dc"))  # 천장은 밝으니 먼지를 짙게
        a, b = (np.array([0, 1.0, 0]), np.array([0, 0, 1.0])) if wall else (np.array([1.0, 0, 0]), np.array([0, 0, 1.0]))
        for j in range(8):
            w, out = j * 2.4 + n * 1.3, .035 + .03 * (j % 3)
            here = spot - normal * (.012 + .1 * u * (1 + j % 2)) + (a * math.cos(w) + b * math.sin(w)) * out * (1 + 2.2 * u)
            here = here + (0, (.9 * u if normal[1] < -.5 else 0) - 2.4 * u * u, 0)
            left = (1 - u / .8) ** .6
            if here[1] > .006:
                kit.ball(move(*here), (.006 + .0035 * (j % 3)) * left, grain, MATTE)
        for j in range(4):
            w, f = j * 1.57 + n, u / .8
            r = .03 + .07 * f
            here = spot - normal * (r + .02) + (a * math.cos(w) + b * math.sin(w)) * (.04 + .13 * f)
            dense = .5 * min(f * 9, 1) * (1 - f) ** 1.3
            if dense > .02:
                kit.add(BALL, move(*here), (r, r, r), haze, VAPOR, (dense, (j * 13 + n * 7) % 97, 0, 0))
