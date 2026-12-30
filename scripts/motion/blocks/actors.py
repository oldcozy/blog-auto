"""인물의 뼈대와 생김새. 네 발(Beast: 강아지·고양이)과 두 발(Person: 어른·아이, 그 뼈대를 물려받은 Rabbit: 토끼)로 나눈다.

모두 제 자리(발밑 가운데가 0, 앞이 +x)에서 크기 1로 그리고 마지막에 크기와 자리를 준다. 자세 하나는 관절 값의 사전(pose)이고,
이름난 자세(서기·앉기·눕기)는 POSTURES에, 시간에 따라 섞는 일은 play.py에 있다. 다른 네 발 동물은 SHAPES에 치수 한 벌을 더하면 된다.
"""

import math

import numpy as np

from . import solid
from .solid import CLOTH, DENIM, FUR, GLAZE, HAIR, KNIT, MATTE, METAL, SKIN, Kit, chain, move, put, rgb, rise, shade, turn

DARK = "#2b1d1a"
# 표정(scene.MOODS): brow 눈썹 올림 · frown 눈썹을 안쪽으로 모아 내림(음수면 걱정스레 안쪽이 들림) · lid 눈꺼풀 내림 · grin 입꼬리(음수면 처짐) · gape 벌린 입 · wide 커진 눈
CALM = {"brow": 0.0, "frown": 0.0, "lid": 0.0, "grin": 0.0, "gape": 0.0, "wide": 0.0}
MOODS = {"calm": {}, "serious": {"frown": .55, "grin": -.3, "lid": .16, "brow": -.35}, "worry": {"frown": -1.0, "grin": -.85, "brow": .25}, "surprise": {"brow": 1.3, "wide": .9, "gape": .42},
         "sleepy": {"lid": .56, "brow": .35, "frown": -.3, "grin": -.1}, "smile": {"grin": 1.0, "brow": .25}, "angry": {"frown": 1.25, "grin": -1.0, "lid": .2, "brow": -.75}}
FINGER = .125  # 편 집게손가락의 끝이 손 가운데에서 떨어진 거리(크기 1에서)
FACE = {"brow": 0.0, "frown": 0.0, "lid": 0.0, "grin": 0.0}  # 자세(REST)에 들어가는 표정 값


def joint(a, b, l1, l2, hint):
    """a에서 b까지 두 마디로 이을 때 가운데 관절의 자리. hint 쪽으로 꺾인다. 닿지 않으면 곧게 편다."""
    d = b - a
    size = float(np.linalg.norm(d))
    if size < 1e-6:
        return a + np.asarray(hint, float) * l1
    way, k = d / size, min(size, (l1 + l2) * .9999)
    along = (l1 * l1 - l2 * l2 + k * k) / (2 * k) * (size / k)
    hint = np.asarray(hint, float) - way * float(np.dot(hint, way))
    n = np.linalg.norm(hint)
    return a + way * along + (hint / n if n > 1e-6 else hint) * math.sqrt(max(l1 * l1 - min(along, l1) ** 2, 0))


def lines(kit, points, r, color, mat=MATTE):
    for a, b in zip(points, points[1:]):
        kit.limb(a, b, r, color, mat)


class Actor:
    """공통: 크기, 이름난 자세, 얼굴 부품."""

    def __init__(self, spec):
        self.spec, self.size = spec, self.SIZE.get(spec["kind"], 1.0) * spec.get("size", 1.0)

    def base(self, name):
        """이름난 자세의 관절 값(복사본)."""
        out = {**self.REST, **self.POSTURES[name]}
        if self.spec.get("old") and name in ("stand", "sit", "chair"):  # 등이 조금 굽었다
            out["pitch"] -= .1
            out["neck"] += .06
        return {k: np.array(v, float) if isinstance(v, (list, tuple)) else v for k, v in out.items()}

    def draw(self, kit, m, pose):
        own = Kit()
        self.build(own, pose)
        kit.join(own, m, self.size)

    def eye(self, kit, m, z, high, wide, pose, skin, mat):
        """눈 하나. 놀라면 커지고, 기쁘면 웃는 눈(^), 감으면 줄이 된다. 졸리거나 화나면 살빛 눈꺼풀이 위에서 덮는다."""
        side, happy, open_ = math.copysign(1, z), pose["happy"], pose["blink"]
        if happy > .5 or open_ < .25:
            arch = .55 * high if happy > .5 else -.25 * high
            lines(kit, [put(m, (0, -arch * .5, z - wide * 1.15)), put(m, (.004, arch, z)), put(m, (0, -arch * .5, z + wide * 1.15))], .3 * wide, rgb(DARK))
            return
        k = 1 + .32 * min(pose["wide"], 1.2)
        kit.ball(m @ move(0, 0, z), (.014, high * open_ * k, wide * k), rgb(DARK), GLAZE)
        kit.ball(m @ move(.0115, high * .34 * open_, z - side * wide * .22), (.0055, high * .3 * open_, wide * .32), rgb("white"))
        if pose["lid"] > .04:
            low = high * (1 - 2 * pose["lid"])
            lid = chain(m, move(-.001, low, z), turn("x", -side * .3 * max(pose["frown"], 0)), move(0, high * .55, 0))
            kit.box(lid, (.0185, high * .55, wide * 1.3), skin, min(high * .3, .008), mat)
            kit.limb(put(lid, (.0165, -high * .55, -wide)), put(lid, (.0165, -high * .55, wide)), .0032, rgb(DARK))


# ---------------------------------------------------------------- 네 발
SHAPES = {
    "dog": {"body": (.25, .135, .13), "leg": .3, "skull": (.15, .138, .155), "muzzle": (.08, .058, .078), "muzzle_at": (.185, -.02), "tail": (.1, .09, .07), "tail_r": .043,
            "limb": .054, "paw": (.066, .04, .056), "neck": .16, "neck_r": .098},
    "cat": {"body": (.235, .115, .11), "leg": .27, "skull": (.138, .125, .152), "muzzle": (.045, .042, .068), "muzzle_at": (.165, -.03), "tail": (.13, .13, .13), "tail_r": .031,
            "limb": .044, "paw": (.055, .034, .046), "neck": .14, "neck_r": .08}}


class Beast(Actor):
    SIZE = {"dog": 1.0, "cat": .82}
    # 발은 앞왼·앞오·뒤왼·뒤오(왼쪽 = -z). 높이는 발바닥
    REST = {"x": 0.0, "y": .375, "pitch": 0.0, "roll": 0.0, "feet": [(.17, 0, -.085), (.17, 0, .085), (-.18, 0, -.085), (-.18, 0, .085)], "toe": [0.0] * 4,
            "neck": .95, "neck_yaw": 0.0, "head": 0.0, "head_yaw": 0.0, "head_roll": 0.0, "jaw": .0, "tail": .9, "tail_yaw": 0.0, "ear": 0.0,
            "blink": 1.0, "happy": 0.0, "wide": 0.0, "breath": 0.0, "flap": 0.0, "press": [0.0] * 4, **FACE}  # flap: 귀가 뒤로 날리는 만큼, press: 발에 무게가 실린 만큼
    POSTURES = {
        "stand": {},
        "sit": {"x": -.05, "y": .285, "pitch": .72, "feet": [(.13, 0, -.075), (.13, 0, .075), (-.07, 0, -.15), (-.07, 0, .15)], "neck": 1.15, "tail": .1},
        "lie": {"y": .15, "pitch": .05, "feet": [(.35, 0, -.09), (.35, 0, .09), (-.1, 0, -.17), (-.1, 0, .17)], "neck": .9, "tail": .15},
        "sleep": {"y": .145, "pitch": -.03, "feet": [(.36, 0, -.1), (.36, 0, .1), (-.1, 0, -.17), (-.1, 0, .17)], "neck": -.12, "head": -.06, "tail": .05, "blink": 0.0, "ear": -.1}}
    MOUTH = (-.004, -.044)  # 주둥이 끝에서 윗입술과 아래턱 사이. 문 물건은 뒤쪽이 여기 걸린다(play._held)
    STRIDE, WALK, RUN = .5, .75, 2.1  # 한 바퀴에 가는 거리, 편한 걸음·가장 빠른 뜀(크기 1에서 m/s)
    PHASES, RUN_PHASES = (0.0, .5, .75, .25), (0.0, .5, .5, 0.0)
    WIDTH, REACH = .2, .56  # 옆으로 비켜야 하는 반폭, 입이 닿게 설 때 몸 가운데에서 입까지

    def __init__(self, spec):
        super().__init__(spec)
        self.shape = SHAPES[spec["kind"]]

    def frames(self, p):
        """몸통·목 끝(머리) 자리."""
        s = self.shape
        body = chain(move(p["x"], p["y"], 0), turn("z", p["pitch"]), turn("x", p["roll"]))
        low = put(body, (s["body"][0] * .74, s["body"][1] * .42, 0))
        a, y = p["neck"], p["neck_yaw"]
        top = low + s["neck"] * np.array([math.cos(a) * math.cos(y), math.sin(a), -math.cos(a) * math.sin(y)])
        head = chain(move(*top), turn("y", p["head_yaw"]), turn("z", p["head"]), turn("x", p["head_roll"]))
        return body, low, head

    def mouth(self, p):
        s = self.shape
        return put(self.frames(p)[2], (s["muzzle_at"][0] + s["muzzle"][0] + self.MOUTH[0], s["muzzle_at"][1] + self.MOUTH[1], 0))

    def build(self, kit, p):
        s, spec = self.shape, self.spec
        fur, belly = rgb(spec["color"]), rgb(spec["belly"])
        deep, cat = shade(fur, .72), spec["kind"] == "cat"
        body, low, head = self.frames(p)
        bx, by, bz = s["body"]
        kit.part = "body"
        k = 1 + .026 * p["breath"]
        kit.box(body, (bx, by * k, bz * k), fur, by * .97, FUR)
        kit.ball(body @ move(bx * .5, .012, 0), (bx * .6, by * 1.17 * k, bz * 1.16 * k), fur, FUR)
        kit.ball(body @ move(-bx * .55, .004, 0), (bx * .58, by * 1.12, bz * 1.17), fur, FUR)
        kit.ball(body @ move(bx * .1, -by * .42, 0), (bx * .8, by * .74, bz * .86), belly, FUR)
        kit.ball(body @ move(bx * .82, -by * .02, 0), (bx * .38, by * .92, bz * .8), belly, FUR)
        if spec["pattern"] == "patch":
            kit.ball(body @ move(-bx * .3, by * .45, bz * .3), (bx * .42, by * .72, bz * .9), deep, FUR)
        elif spec["pattern"] == "stripes":
            for i in range(4):
                kit.box(body @ move(bx * (.42 - .36 * i), by * .62, 0), (.017, by * .56, bz * .93), deep, .016, FUR)
        # 다리
        for i, foot in enumerate(p["feet"]):
            front, side = i < 2, -1 if i % 2 == 0 else 1
            hip = put(body, (bx * (.58 if front else -.62), -by * .25, side * bz * .62))
            ankle = np.asarray(foot, float) + (0, s["paw"][1] * 1.1, 0)
            length = s["leg"] * .53
            knee = joint(hip, ankle, length, length, (-1, .1, side * .12) if front else (1, .25, side * .35))
            r = s["limb"]
            knee[1] = max(knee[1], r * 1.1)  # 엎드려도 무릎이 바닥 밑으로 가지 않게
            if not front:
                kit.ball(chain(move(*(hip * .7 + knee * .3)), turn("z", p["pitch"])), (.092, .105, .06), fur, FUR)
            kit.limb(hip, knee, r * 1.12, fur, FUR)
            kit.limb(knee, ankle, r * .92, fur if spec["socks"] == spec["color"] else shade(fur, 1.0), FUR)
            flat = p["press"][i]  # 디딘 순간 살짝 눌려 퍼진다
            px, py, pz = s["paw"][0] * (1 + .09 * flat), s["paw"][1] * (1 - .2 * flat), s["paw"][2] * (1 + .1 * flat)
            pad = chain(move(*foot), turn("z", p["toe"][i]), move(.022, py, 0))
            kit.box(pad, (px, py, pz), rgb(spec["socks"]), py * .96, FUR)
        # 꼬리: 세 마디가 차례로 휜다
        at, a, y = put(body, (-bx * .98, by * .35, 0)), p["tail"], p["tail_yaw"]
        for i, size in enumerate(s["tail"]):
            way = np.array([-math.cos(a) * math.cos(y), math.sin(a), math.cos(a) * math.sin(y) + .75 * math.sin(y) * abs(math.sin(a))])
            end = at + way / np.linalg.norm(way) * size
            end[1] = max(end[1], s["tail_r"])
            kit.limb(at, end, s["tail_r"] * (1.05 - .1 * i), belly if i == 2 else fur, FUR)
            at, a, y = end, a + (.5 * min(max(a + .7, 0), 1) if not cat else (.55, -.5, 0)[i]), y * 1.25
        # 목과 목걸이
        kit.part = "head"
        top = put(head, (0, 0, 0))
        kit.limb(low, top, s["neck_r"], fur, FUR)
        if spec["collar"]:
            m, _ = solid.between(low + (top - low) * .1, low + (top - low) * .62)
            band = s["neck_r"] * 1.13
            kit.rod(m, band, band, .021, rgb(spec["collar"]), r=.012, mat=CLOTH)
            # 인식표는 목 앞쪽 아래에 달린다
            front = m[:3, :3].T @ np.cross(top - low, (math.sin(p["neck_yaw"]), 0, math.cos(p["neck_yaw"])))
            front[1] = 0
            front = put(m, front / max(np.linalg.norm(front), 1e-6) * (band + .012))
            swing = p.get("tag", 0.0)
            tag = chain(move(*front), turn("y", p["neck_yaw"]), turn("x", swing), move(.004, -.036, 0), turn("z", math.pi / 2 - .15))
            kit.part = "tag"
            kit.rod(tag, .031, .031, .007, rgb("gold"), r=.005, mat=METAL)
            kit.part = "head"
        # 머리
        sx, sy, sz = s["skull"]
        skull = head @ move(.045, .055, 0)
        kit.box(skull, (sx, sy, sz), fur, sy * .9, FUR)
        for side in (-1, 1):
            kit.ball(skull @ move(.045, -.05, side * sz * .58), (.092, .078, .072), fur, FUR)
        if spec["pattern"] == "patch":
            kit.ball(skull @ move(sx * .62, .036, sz * .47), (.06, .066, .062), deep, FUR)
        elif spec["pattern"] == "stripes":
            for z in (-.045, 0, .045):
                kit.box(skull @ move(sx * .35, sy * .84, z), (.055, .022, .011), deep, .01, FUR)
        mx, my, mz = s["muzzle"]
        ax, ay = s["muzzle_at"]
        nose = head @ move(ax, ay + .02, 0)
        kit.box(nose, (mx, my * .82, mz), belly, my * .8, FUR)
        kit.ball(nose @ move(mx * .93, my * .55, 0), (.022, .019, .029) if not cat else (.013, .011, .017), rgb(DARK if not cat else "pink"), GLAZE)
        jaw = chain(head, move(ax - mx * .55, ay - my * .35, 0), turn("z", -p["jaw"]))
        kit.box(jaw @ move(mx * .72, -.012, 0), (mx * .8, .021, mz * .74), belly, .02, FUR)
        if p["jaw"] > .12:
            kit.box(jaw @ move(mx * .82, .011, 0), (mx * .62, .009, mz * .44), rgb("coral"), .008)
        for side in (-1, 1):
            face = chain(skull, move(sx * .94, .032, side * sz * .47), turn("y", -side * .22))
            self.eye(kit, face, 0.0, .031 if not cat else .034, .0215 if not cat else .026, p, fur, FUR)
            if abs(p["frown"]) > .2:  # 짐승의 눈썹
                kit.box(chain(face, move(.004, .046 - .008 * p["frown"], 0), turn("x", side * (.05 - .5 * p["frown"]))), (.007, .006, .024), rgb(DARK), .005)
            if not cat:
                kit.ball(face @ move(-.027 - .009 * p["wide"], .058 + .012 * p["wide"], 0), (.013, .011, .022), belly, FUR)
            kit.ball(skull @ move(sx * .8, -.038, side * sz * .78), (.022, .016, .024), rgb("pink"), FUR)
            self.ear(kit, skull, side, p, fur, deep)

    def ear(self, kit, skull, side, p, fur, deep):
        sx, sy, sz = self.shape["skull"]
        if self.spec["ears"] == "floppy":
            m = chain(skull, move(-.012, sy * .8, side * sz * .8), turn("x", -side * (.38 + 1.1 * p["ear"])), turn("z", .1 - p["flap"]))
            kit.box(m @ move(0, -.078, side * .02), (.054, .096, .03), deep, .029, FUR)
        else:
            m = chain(skull, move(-.01, sy * .78, side * sz * .56), turn("x", side * (.3 - .5 * min(p["ear"], 0))), turn("z", -.12 + .7 * min(p["ear"], 0) + .4 * p["flap"]))
            kit.rod(m @ move(0, .06, 0), .066, .008, .075, fur, r=.02, mat=FUR)
            kit.rod(m @ move(.027, .052, 0), .042, .005, .055, rgb("pink"), r=.012, mat=FUR)


# ---------------------------------------------------------------- 두 발
def lying(p):
    """얼마나 누웠는가(0~1). 눕고 일어나는 동안 머리·손의 셈이 한순간에 바뀌지 않게 이어 준다."""
    return rise(.35, 1.45, p["pitch"])


class Person(Actor):
    SIZE = {"adult": 1.0, "child": .7}
    HEADS = {"adult": 1.0, "child": 1.24}
    HEIGHT = 1.4  # 크기 1일 때 바닥에서 머리끝까지
    REST = {"x": 0.0, "y": .622, "pitch": 0.0, "roll": 0.0, "twist": 0.0, "feet": [(0, 0, -.085), (0, 0, .085)], "toe": [0.0] * 2,
            "hands": [(.05, .575, -.27), (.05, .575, .27)], "neck": 0.0, "neck_yaw": 0.0, "head": 0.0, "head_yaw": 0.0, "head_roll": 0.0, "jaw": 0.0,
            "blink": 1.0, "happy": 0.0, "wide": 0.0, "breath": 0.0, "flap": 0.0, "sway": 0.0, "press": [0.0] * 2, **FACE}  # flap·sway: 머리카락이 뒤·옆으로 날리는 만큼
    POSTURES = {
        "stand": {},
        "sit": {"y": .11, "pitch": .06, "feet": [(.5, 0, -.12), (.5, 0, .12)], "hands": [(.2, .2, -.2), (.2, .2, .2)]},
        "chair": {"y": .5, "pitch": .05, "feet": [(.36, 0, -.1), (.36, 0, .1)], "hands": [(.24, .6, -.13), (.24, .6, .13)]},
        "lie": {"x": -.1, "y": .13, "pitch": 1.5, "feet": [(.47, 0, -.09), (.47, 0, .09)], "hands": [(-.12, .06, -.28), (-.12, .06, .28)]},
        "sleep": {"x": -.1, "y": .13, "pitch": 1.5, "feet": [(.47, 0, -.09), (.47, 0, .09)], "hands": [(-.2, .27, -.05), (-.2, .27, .05)], "blink": 0.0}}
    STRIDE, WALK, RUN = .78, .95, 2.9
    PHASES = RUN_PHASES = (0.0, .5)
    WIDTH, REACH = .27, .42
    THIGH, SHIN, UPPER, FORE = .29, .28, .195, .185

    def frames(self, p):
        body = chain(move(p["x"], p["y"], 0), turn("y", p["twist"]), turn("z", p["pitch"]), turn("x", p["roll"]))
        low = put(body, (0, .385, 0))
        lean, flat = p["pitch"] * .25 + p["neck"], lying(p)  # 몸을 숙여도 얼굴은 앞을 본다. 누우면 몸을 따른다
        lean += (p["pitch"] - lean) * flat
        head = chain(move(*low), turn("y", p["head_yaw"]), turn("z", lean + p["head"]), turn("x", p["head_roll"]))
        return body, low, head

    def shoulder(self, body, side):
        return put(body, (0, .312, side * .15))

    def mouth(self, p):
        k = self.HEADS[self.spec["kind"]]
        return put(self.frames(p)[2], (.2 * k, .1 * k, 0))

    def build(self, kit, p):
        spec, k = self.spec, self.HEADS[self.spec["kind"]]
        skin, top, bottom, shoes, hair = (rgb(spec[n]) for n in ("skin", "top", "bottom", "shoes", "hair_color"))
        old = spec.get("old", False)
        brows = rgb(spec["brows"]) if spec.get("brows") else rgb("white") if old else shade(hair, .8)
        body, low, head = self.frames(p)
        kit.part = "body"
        breath = 1 + .028 * p["breath"]
        kit.box(body @ move(0, .015, 0), (.108, .09, .142), bottom, .085, DENIM)
        kit.box(body @ move(0, .2, 0), (.115 * breath, .185, .155), top, .1, KNIT)
        kit.ball(body @ move(.02, .12, 0), (.118, .13, .152), top, KNIT)
        kit.rod(body @ move(0, .372, 0), .078, .066, .018, shade(top, .85), r=.012, mat=KNIT)
        if spec["apron"]:
            kit.box(body @ move(.079, .11, 0), (.066, .17, .125), rgb(spec["apron"]), .05, CLOTH)  # 배가 앞치마를 뚫고 나오지 않을 만큼 앞에
        self.dressed(kit, body, top)
        for i, foot in enumerate(p["feet"]):
            side = -1 if i == 0 else 1
            hip, ankle = put(body, (0, 0, side * .078)), np.asarray(foot, float) + (0, .075, 0)
            knee = self.knee(p, hip, ankle, side)
            knee[1] = max(knee[1], .08)
            kit.part = "leg"
            kit.limb(hip, knee, .076, bottom, DENIM)
            kit.limb(knee, ankle, .066, bottom, DENIM)
            kit.box(chain(move(*foot), turn("z", p["toe"][i]), move(.042, .044, 0)), (.108, .044, .062), shoes, .042)
        kit.part, outfit = "arm", spec.get("outfit", "plain")
        for i, hand in enumerate(p["hands"]):
            side = -1 if i == 0 else 1
            shoulder, hand = self.shoulder(body, side), np.asarray(hand, float)
            elbow = joint(shoulder, hand, self.UPPER, self.FORE, (-.7, -.5, side * .6))
            kit.limb(put(body, (0, .285, side * .075)), shoulder, .066, top, KNIT)  # 목에서 어깨로 흐르는 선(어깨가 공처럼 솟지 않게)
            kit.limb(shoulder, elbow, .054, top, KNIT)
            cuff = elbow + (hand - elbow) * (.72 if spec["sleeves"] == "long" else .12)
            kit.limb(elbow, cuff, .05, top, KNIT)
            if outfit in ("suit", "pajamas") and spec["sleeves"] == "long":  # 소매 끝
                far = cuff + (hand - elbow) / max(np.linalg.norm(hand - elbow), 1e-6) * .028
                kit.limb(cuff, far, .043, rgb("white") if outfit == "suit" else shade(top, 1.45), CLOTH)
            kit.limb(elbow, hand, .037, skin, SKIN)
            self.mitten(kit, elbow, hand, side, skin)
            self.finger(kit, p, i, elbow, hand, skin, SKIN)
        # 머리
        kit.part = "head"
        kit.limb(put(body, (0, .35, 0)), put(head, (0, .05, 0)), .05, skin, SKIN)
        c = chain(head, move(.012 * k, .168 * k, 0))
        kit.box(c, (.142 * k, .15 * k, .155 * k), skin, .125 * k, SKIN)
        for side in (-1, 1):
            kit.ball(c @ move(.055 * k, -.055 * k, side * .066 * k), (.085 * k, .078 * k, .08 * k), skin, SKIN)
            kit.ball(c @ move(-.01 * k, -.02 * k, side * .158 * k), (.025 * k, .034 * k, .018 * k), skin, SKIN)
            face = chain(c, move(.139 * k, .0, side * .062 * k), turn("y", -side * .2))
            self.eye(kit, face, 0.0, .027 * k, .0165 * k, p, skin, SKIN)
            lift = .012 * p["wide"] + .005 * p["happy"] + (.009 * p["brow"] - .006 * abs(p["frown"])) * k
            thick = 1 + .35 * min(abs(p["frown"]), 1) + (.45 if old else 0)
            kit.box(chain(face, move(.0, .05 * k + lift, -side * .004 * k * max(p["frown"], 0)), turn("x", side * (.12 - .5 * p["frown"]))), (.007 * (1.5 if old else 1), .0065 * k * thick, .023 * k), brows, .006)
            kit.ball(c @ move(.133 * k, -.05 * k, side * .088 * k), (.012 * k, .017 * k, .023 * k), shade(rgb("coral") * .5 + skin * .5, 1.0))
        kit.ball(c @ move(.146 * k, -.022 * k, 0), (.014 * k, .013 * k, .015 * k), shade(skin, .9), SKIN)
        # 입: 담담하면 곧은 줄, 웃으면 입꼬리가 오르고 언짢으면 처진다. 말하느라 벌려도 입꼬리는 그대로다
        curl, red = .0055 * p["happy"] + .009 * p["grin"], rgb("#a8433c")
        w = (.024 + .012 * max(p["happy"], .7 * abs(p["grin"]))) * k
        if p["jaw"] > .1:
            kit.ball(c @ move(.139 * k, -.074 * k, 0), (.012 * k, (.008 + .05 * p["jaw"]) * k, .022 * k), red)
            if abs(p["grin"]) > .15:
                for side in (-1, 1):
                    kit.limb(put(c, (.1425 * k, -.074 * k, side * .017 * k)), put(c, (.139 * k, -.074 * k + 1.9 * curl * k, side * (w + .004 * k))), .0034 * k, red)
        else:
            lines(kit, [put(c, (.141 * k, (-.0715 + curl) * k, -w)), put(c, (.1455 * k, (-.0715 - curl) * k, 0)), put(c, (.141 * k, (-.0715 + curl) * k, w))], .0042 * k, red)
        if old:
            for side in (-1, 1):  # 팔자 주름·눈가 주름·이마 주름
                kit.limb(put(c, (.142 * k, -.034 * k, side * .037 * k)), put(c, (.133 * k, -.071 * k, side * .055 * k)), .0032 * k, shade(skin, .72), SKIN)
                for up in (-.012, .008):
                    kit.limb(put(c, (.128 * k, (-.004 + up * .6) * k, side * .092 * k)), put(c, (.112 * k, (-.004 + up * 1.9) * k, side * .113 * k)), .0026 * k, shade(skin, .74), SKIN)
        self.beard(kit, c, k, hair, p)
        if spec["glasses"]:
            for side in (-1, 1):
                m = chain(c, move(.156 * k, .0, side * .062 * k), turn("y", -side * .2))
                ring = [put(m, (0, .04 * k * math.sin(w * math.pi / 5), .04 * k * math.cos(w * math.pi / 5))) for w in range(11)]
                lines(kit, ring, .0045, rgb(DARK))
            kit.limb(put(c, (.158 * k, .004, -.022 * k)), put(c, (.158 * k, .004, .022 * k)), .004, rgb(DARK))
        self.flow = p["flap"], p["sway"]
        begin = len(kit.rows)
        self.hair(kit, c, k, hair)
        if spec.get("helmet"):
            inside = [i for i in range(begin, len(kit.rows)) if (c[:3, 1] @ (np.array(kit.rows[i][12:15]) - c[:3, 3])) > .055 * k]  # 안전모 안의 머리카락은 뺀다
            for i in reversed(inside):
                del kit.rows[i], kit.owners[i], kit.parts[i]
            hat = rgb(spec["helmet"])
            kit.ball(c @ move(-.012 * k, .098 * k, 0), (.182 * k, .118 * k, .188 * k), hat, GLAZE)
            kit.rod(c @ move(.006 * k, .092 * k, 0), .205 * k, .2 * k, .009 * k, shade(hat, .9), r=.008, mat=GLAZE)
            for z in (-.05, 0, .05):
                kit.box(c @ move(-.012 * k, .16 * k, z * k), (.115 * k, .057 * k, .009 * k), shade(hat, 1.2), .008, GLAZE)
            for side in (-1, 1):
                lines(kit, [put(c, (.03 * k, .08 * k, side * .168 * k)), put(c, (.045 * k, -.06 * k, side * .148 * k)), put(c, (.075 * k, -.142 * k, side * .05 * k)), put(c, (.08 * k, -.148 * k, 0))], .006 * k, rgb("dark gray"))

    def knee(self, p, hip, ankle, side):
        """무릎의 자리. 사다리에서는(p["splay"]) 앞이 아니라 옆으로 벌려 가로대를 뚫지 않는다."""
        wide = p.get("splay", 0.0)
        return joint(hip, ankle, self.THIGH, self.SHIN, (1 - 1.35 * wide, .35, side * (.08 + .92 * wide)) if wide else (1, .35, side * .08))

    def elbow(self, body, hand, side):
        shoulder = self.shoulder(body, side)
        return joint(shoulder, np.asarray(hand, float), self.UPPER, self.FORE, (-.7, -.5, side * .6))

    @staticmethod
    def finger(kit, p, i, elbow, hand, skin, mat):
        """누르느라 편 집게손가락(p["point"]: (어느 손, 편 정도)). 끝은 팔을 따라 손에서 FINGER만큼 앞이다."""
        which, out = p.get("point", (None, 0))
        if which != i or out < .05:
            return
        along = (hand - elbow) / max(np.linalg.norm(hand - elbow), 1e-6)
        kit.limb(hand + along * .03, hand + along * (.03 + (FINGER - .03 - .0155) * out), .0155, skin, mat)

    def beard(self, kit, c, k, hair, p):
        """수염: 콧수염·턱수염·덥수룩한 수염."""
        style = self.spec.get("beard", "none")
        if style == "none":
            return
        color = rgb(self.spec["beard_color"]) if self.spec.get("beard_color") else shade(hair, 1.05)
        down = -.03 * p["jaw"]
        for side in (-1, 1):
            m = chain(c, move(.146 * k, -.049 * k, side * .023 * k), turn("x", side * .32))
            kit.box(m, (.014 * k, .0105 * k, .027 * k), color, .009 * k, HAIR)
        if style in ("goatee", "full"):
            kit.ball(c @ move(.118 * k, (-.128 + down) * k, 0), (.036 * k, .034 * k, .045 * k), color, HAIR)
            kit.rod(chain(c, move(.112 * k, (-.17 + down) * k, 0), turn("z", .1)), .008 * k, .038 * k, .04 * k, color, r=.006, mat=HAIR)
        if style == "full":
            for side in (-1, 1):  # 턱에서 귀밑까지 이어진다
                way = [(.112, -.13, .02, .04), (.092, -.122, .072, .04), (.05, -.1, .118, .037), (.012, -.05, .143, .031), (-.004, .0, .15, .024)]
                for (x, y, z, r), (x1, y1, z1, _) in zip(way, way[1:]):
                    kit.limb(put(c, (x * k, (y + down * .6) * k, side * z * k)), put(c, (x1 * k, (y1 + down * .3) * k, side * z1 * k)), r * k, color, HAIR)

    @staticmethod
    def belly(y, z):
        """몸통 앞면(둥근 상자와 배)의 x."""
        ball = 1 - ((y - .12) / .13) ** 2 - (z / .152) ** 2
        over = math.hypot(max(abs(y - .2) - .085, 0), max(abs(z) - .055, 0))
        return max(.02 + .118 * math.sqrt(max(ball, 0)), .015 + math.sqrt(max(.01 - over * over, 0)))

    def dressed(self, kit, body, top):
        """정장·잠옷·사원증: 몸통에 덧대는 것."""
        spec, outfit = self.spec, self.spec.get("outfit", "plain")
        if outfit == "suit":
            white, tie = rgb("white"), rgb(spec.get("tie", "red"))
            kit.box(chain(body, move(.092, .29, 0), turn("z", .1)), (.026, .085, .05), white, .02, CLOTH)
            for side in (-1, 1):
                kit.box(chain(body, move(.112, .262, side * .05), turn("x", side * .3), turn("z", .08)), (.013, .1, .021), np.minimum(top * 1.7 + .004, 1), .01, KNIT)  # 깃
                kit.box(chain(body, move(.085, .372, side * .03), turn("x", side * .5)), (.022, .02, .03), white, .012, CLOTH)
            kit.box(chain(body, move(.119, .345, 0), turn("z", .15)), (.01, .016, .016), tie, .008, CLOTH)
            kit.rod(chain(body, move(.125, .255, 0), turn("z", .06)), .02, .011, .078, tie, r=.006, mat=CLOTH)
            for y in (.13, .075):
                kit.ball(body @ move(.139, y, .012), .0085, shade(top, .5), GLAZE)
        elif outfit == "pajamas":
            pale = shade(top, 1.45)
            for z in (-.105, -.063, .063, .105):  # 몸의 앞면을 따라 내려오는 세로 줄무늬
                lines(kit, [put(body, (self.belly(y, z) - .003, y, z)) for y in (.02, .1, .2, .29)], .0085, pale, KNIT)
            for side in (-1, 1):
                kit.box(chain(body, move(.088, .352, side * .042), turn("x", side * .62), turn("z", .3)), (.016, .017, .045), pale, .013, KNIT)
            for y in (.09, .17, .25):
                kit.ball(body @ move(.137, y, 0), .0105, rgb("white"), GLAZE)
        if spec.get("badge"):
            cord = rgb("blue")
            for side in (-1, 1):
                lines(kit, [put(body, (.04, .385, side * .066)), put(body, (.122, .27, side * .036)), put(body, (.142, .165, side * .006))], .0055, cord, CLOTH)
            card = chain(body, move(.146, .115, 0), turn("z", .03))
            kit.box(card, (.006, .052, .037), rgb("white"), .005, GLAZE)
            kit.box(card @ move(.004, .036, 0), (.004, .011, .034), cord, .003, GLAZE)
            kit.ball(card @ move(.006, .008, 0), (.003, .013, .011), rgb("sand"))
            kit.box(card @ move(.004, -.017, 0), (.004, .009, .017), rgb("sky"), .004)

    @staticmethod
    def mitten(kit, elbow, hand, side, skin, mat=SKIN):
        """엄지가 보이는 벙어리장갑 손. 손바닥은 팔을 따라 뻗고 엄지는 앞·위·안쪽으로 벌어진다."""
        along = (hand - elbow) / max(np.linalg.norm(hand - elbow), 1e-6)
        out = np.array([.75, .55, -.45 * side])
        out = out - along * float(out @ along)
        if np.linalg.norm(out) < .2:
            out = np.array([0, .6, -side]) - along * float(np.array([0, .6, -side]) @ along)
        out /= np.linalg.norm(out)
        m = np.eye(4)
        m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = out, along, np.cross(out, along), hand
        kit.box(m @ move(0, .008, 0), (.045, .058, .034), skin, .0335, mat)
        kit.limb(put(m, (.02, -.018, 0)), put(m, (.062, .022, 0)), .0195, skin, mat)

    def hair(self, kit, c, k, color):
        style = self.spec["hair"]
        if style == "none":
            return
        if style in ("perm", "chignon"):
            self.granny(kit, c, k, color, style)
            return
        kit.box(c @ move(-.03 * k, .083 * k, 0), (.137 * k, .088 * k, .166 * k), color, .08 * k, HAIR)
        kit.box(c @ move(-.082 * k, .0, 0), (.085 * k, .138 * k, .163 * k), color, .078 * k, HAIR)
        kit.box(chain(c, move(.105 * k, .118 * k, .02 * k), turn("x", .1), turn("z", -.25)), (.05 * k, .036 * k, .13 * k), color, .034 * k, HAIR)
        if style == "long":
            c = chain(c, move(-.06 * k, .06 * k, 0), turn("z", -self.flow[0]), turn("x", self.flow[1]), move(.06 * k, -.06 * k, 0))  # 정수리에 매달려 늦게 따라온다
            kit.box(c @ move(-.09 * k, -.115 * k, 0), (.07 * k, .17 * k, .16 * k), color, .065 * k, HAIR)
            for side in (-1, 1):
                kit.box(c @ move(-.05 * k, -.06 * k, side * .148 * k), (.05 * k, .14 * k, .03 * k), color, .028 * k, HAIR)
        elif style == "bun":
            kit.ball(c @ move(-.1 * k, .19 * k, 0), .07 * k, color, HAIR)
        elif style == "tails":
            for side in (-1, 1):
                kit.ball(c @ move(-.05 * k, .02 * k, side * .185 * k), .035 * k, rgb("red"))
                kit.box(chain(c, move(-.05 * k, .02 * k, side * .185 * k), turn("z", -1.3 * self.flow[0]), turn("x", 1.3 * self.flow[1] - side * .22), move(-.005 * k, -.095 * k, side * .03 * k)), (.04 * k, .095 * k, .038 * k), color, .036 * k, HAIR)
        elif style == "cap":
            kit.rod(c @ move(-.01 * k, .13 * k, 0), .172 * k, .13 * k, .05 * k, rgb(self.spec["cap"]), r=.03, mat=CLOTH)
            kit.box(c @ move(.17 * k, .092 * k, 0), (.075 * k, .012 * k, .1 * k), rgb(self.spec["cap"]), .011, CLOTH)


    @staticmethod
    def granny(kit, c, k, color, style):
        """뽀글 파마와 쪽진 머리."""
        kit.box(c @ move(-.036 * k, .078 * k, 0), (.128 * k, .084 * k, .16 * k), color, .078 * k, HAIR)
        kit.box(c @ move(-.082 * k, .0, 0), (.08 * k, .12 * k, .155 * k), color, .074 * k, HAIR)
        if style == "chignon":
            for side in (-1, 1):  # 가운데 가르마로 빗어 넘긴 앞머리
                kit.ball(chain(c, move(.052 * k, .108 * k, side * .076 * k), turn("x", side * .62), turn("y", side * .3)), (.09 * k, .044 * k, .09 * k), color, HAIR)
            kit.ball(c @ move(-.178 * k, -.052 * k, 0), (.055 * k, .062 * k, .072 * k), color, HAIR)
            kit.limb(put(c, (-.185 * k, -.052 * k, -.16 * k)), put(c, (-.185 * k, -.044 * k, .13 * k)), .009 * k, rgb("silver"), METAL)
            kit.ball(c @ move(-.185 * k, -.043 * k, .14 * k), .018 * k, rgb("teal"), GLAZE)
            return
        for i in range(30):  # 뽀글뽀글한 뭉치를 머리 둘레에 고르게(얼굴 앞은 비운다)
            y, w = 1 - 1.42 * (i + .5) / 30, i * 2.39996
            r = math.sqrt(max(1 - y * y, 0))
            x, z = r * math.cos(w), r * math.sin(w)
            if x > .45 and y < .52:
                continue
            kit.ball(c @ move((-.012 + .142 * x) * k, (.03 + .158 * y) * k, .162 * z * k), .054 * k * (1 + .12 * math.sin(i * 2.1)), shade(color, .93 + .05 * (i % 3)), HAIR)


class Rabbit(Person):
    """두 발로 서서 손을 쓰는 토끼. 뼈대와 자세·걸음은 사람과 같아 사람이 하는 일을 모두 한다. 귀는 머리(part "head")에 들어 카메라가 자르지 않는다."""
    SIZE, HEADS, HEIGHT = {"rabbit": .86}, {"rabbit": 1.2}, 1.8
    EAR = .29  # 귀 길이

    def build(self, kit, p):
        spec, k = self.spec, self.HEADS["rabbit"]
        fur = rgb(spec["color"])
        pale, deep, pink = np.minimum(fur * .45 + rgb("white") * .6, 1), shade(fur, .8), rgb("pink")
        body, low, head = self.frames(p)
        kit.part = "body"
        breath = 1 + .028 * p["breath"]
        kit.box(body @ move(0, .02, 0), (.118, .1, .15), fur, .095, FUR)
        kit.box(body @ move(0, .2, 0), (.112 * breath, .185, .148), fur, .1, FUR)
        kit.ball(body @ move(.028, .1, 0), (.122, .14, .15), fur, FUR)
        kit.ball(body @ move(.052, .13, 0), (.106, .13, .105), pale, FUR)
        kit.ball(body @ move(-.135, .015, 0), (.068, .064, .066), pale, FUR)  # 짧은 꼬리
        if spec["top"]:
            top = rgb(spec["top"])
            kit.box(body @ move(-.012, .235, 0), (.118 * breath, .14, .162), top, .095, KNIT)  # 앞이 트인 조끼
            for side in (-1, 1):
                kit.box(chain(body, move(.092, .225, side * .098), turn("x", side * .1)), (.034, .13, .05), top, .03, KNIT)
        if spec["apron"]:
            cloth = rgb(spec["apron"])
            kit.box(body @ move(.064, .08, 0), (.1, .165, .142), cloth, .085, CLOTH)
            kit.box(body @ move(.082, .255, 0), (.05, .085, .085), cloth, .045, CLOTH)
            for side in (-1, 1):
                kit.limb(put(body, (.12, .325, side * .062)), put(body, (.03, .375, side * .07)), .011, shade(cloth, .85), CLOTH)
            kit.rod(body @ move(0, .15, 0), .163, .16, .014, shade(cloth, .85), r=.01, mat=CLOTH)
        for i, foot in enumerate(p["feet"]):
            side = -1 if i == 0 else 1
            hip, ankle = put(body, (0, 0, side * .078)), np.asarray(foot, float) + (0, .07, 0)
            knee = self.knee(p, hip, ankle, side)
            knee[1] = max(knee[1], .08)
            kit.part = "leg"
            kit.limb(hip, knee, .082, fur, FUR)
            kit.limb(knee, ankle, .062, fur, FUR)
            pad = chain(move(*foot), turn("z", p["toe"][i]))
            kit.box(pad @ move(.052, .04, 0), (.128, .04, .06), pale, .039, FUR)  # 길쭉한 발
            for z in (-.022, .022):
                kit.limb(put(pad, (.15, .055, z)), put(pad, (.172, .036, z)), .0045, deep, FUR)
        kit.part = "arm"
        for i, hand in enumerate(p["hands"]):
            side = -1 if i == 0 else 1
            shoulder, hand = self.shoulder(body, side), np.asarray(hand, float)
            elbow = self.elbow(body, hand, side)
            kit.limb(put(body, (0, .285, side * .075)), shoulder, .064, fur, FUR)
            kit.limb(shoulder, elbow, .052, fur, FUR)
            kit.limb(elbow, hand, .044, fur, FUR)
            self.mitten(kit, elbow, hand, side, pale, FUR)
            self.finger(kit, p, i, elbow, hand, pale, FUR)
        kit.part = "head"
        kit.limb(put(body, (0, .35, 0)), put(head, (0, .05, 0)), .078, fur, FUR)
        c = chain(head, move(.012 * k, .168 * k, 0))
        kit.box(c, (.136 * k, .138 * k, .15 * k), fur, .125 * k, FUR)
        curl = .0055 * p["happy"] + .009 * p["grin"]
        for side in (-1, 1):
            kit.ball(c @ move(.045 * k, -.06 * k, side * .075 * k), (.09 * k, .078 * k, .085 * k), fur, FUR)
            face = chain(c, move(.131 * k, .012 * k, side * .07 * k), turn("y", -side * .26))
            self.eye(kit, face, 0.0, .033 * k, .022 * k, p, fur, FUR)
            lift = .012 * p["wide"] + .005 * p["happy"] + (.009 * p["brow"] - .006 * abs(p["frown"])) * k
            kit.box(chain(face, move(.004, .062 * k + lift, -side * .004 * k * max(p["frown"], 0)), turn("x", side * (.12 - .5 * p["frown"]))), (.008, .0065 * k * (1 + .35 * min(abs(p["frown"]), 1)), .021 * k), rgb(DARK) * .6 + deep * .3, .006)
            kit.ball(c @ move(.112 * k, -.045 * k, side * .108 * k), (.016 * k, .018 * k, .024 * k), pink * .7 + fur * .3, FUR)
            kit.ball(c @ move(.136 * k, (-.052 + .5 * curl) * k, side * .029 * k), (.034 * k, .028 * k, .036 * k), pale, FUR)  # 볼록한 윗입술
            for up in (-.008, .012):  # 수염
                kit.limb(put(c, (.15 * k, (-.05 + up) * k, side * .056 * k)), put(c, (.128 * k, (-.052 + 2.6 * up + 2 * curl) * k, side * .165 * k)), .0022 * k, shade(fur, .55))
        kit.ball(c @ move(.168 * k, -.026 * k, 0), (.013 * k, .012 * k, .018 * k), rgb("#e8788a"), GLAZE)
        open_ = max(p["jaw"], 0)
        # 아래턱은 말하는 만큼 내려가고, 앞니 둘은 늘 보인다
        kit.ball(c @ move(.112 * k, (-.09 - .05 * open_) * k, 0), (.04 * k, .026 * k, .046 * k), pale, FUR)
        if open_ > .06:
            kit.ball(c @ move(.136 * k, (-.08 - .026 * open_) * k, 0), (.018 * k, (.012 + .042 * open_) * k, .03 * k), rgb("#a8433c"))
        for side in (-1, 1):
            kit.box(c @ move(.16 * k, -.088 * k, side * .0105 * k), (.006 * k, .0165 * k, .0095 * k), rgb("white") * 1.05, .004 * k, GLAZE)
        self.flow = p["flap"], p["sway"]
        perk = .16 * p["wide"] + .12 * p["happy"] - .3 * max(p["lid"], 0) - .25 * max(-p["grin"], 0)
        for side in (-1, 1):
            m = chain(c, move(-.03 * k, .105 * k, side * .066 * k), turn("x", side * (.17 - .3 * perk) + 1.1 * self.flow[1]), turn("z", .16 - .5 * perk - 1.1 * self.flow[0]))
            self.ear(kit, m, side, fur, pink)
        if spec["headband"]:
            band = rgb(spec["headband"])
            kit.rod(chain(c, move(0, .1 * k, 0), turn("z", .04)), .141 * k, .12 * k, .019 * k, band, r=.012, mat=CLOTH)
            knot = put(c, (-.138 * k, .095 * k, .02 * k))  # 뒤로 묶은 매듭과 끈
            kit.ball(move(*knot), .026 * k, shade(band, .9), CLOTH)
            for z in (-.03, .035):
                kit.limb(knot, put(c, ((-.215 - .1 * p["flap"]) * k, (.0 + .02 * (z > 0)) * k, (.02 + 1.6 * z) * k)), .0125 * k, band, CLOTH)
        if spec["glasses"]:
            for side in (-1, 1):
                m = chain(c, move(.158 * k, .012 * k, side * .07 * k), turn("y", -side * .26))
                lines(kit, [put(m, (0, .046 * k * math.sin(w * math.pi / 5), .046 * k * math.cos(w * math.pi / 5))) for w in range(11)], .0045, rgb(DARK))

    def ear(self, kit, m, side, fur, pink):
        """긴 귀 하나. bent면 화면의 오른쪽 귀가 가운데에서 앞으로 접힌다."""
        half, k = self.EAR / 2, self.HEADS["rabbit"]
        bent = self.spec["ears"] == "bent" and side < 0
        reach = half * (.66 if bent else 1)
        for color, wide, x, deep in ((fur, .058, 0, .03), (pink * .85 + fur * .15, .036, .0125, .021)):
            kit.ball(m @ move(x * k, reach * k, 0), (deep * k, reach * 1.08 * k * (1 if not x else .86), wide * k), color, FUR)
            if bent:
                fold = chain(m, move(.012 * k, 1.9 * reach * k, 0), turn("z", -2.35), move(0, (half - .5 * reach) * k, 0))
                kit.ball(fold @ move(-x * k, 0, 0), (deep * k, (half - .3 * reach) * k * (1 if not x else .82), wide * k), color, FUR)


KINDS = {"dog": Beast, "cat": Beast, "adult": Person, "child": Person, "rabbit": Rabbit}


def make(spec):
    return KINDS[spec["kind"]](spec)
