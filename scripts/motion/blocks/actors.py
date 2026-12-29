"""인물의 뼈대와 생김새. 네 발(Beast: 강아지·고양이)과 두 발(Person: 어른·아이)로 나눈다.

모두 제 자리(발밑 가운데가 0, 앞이 +x)에서 크기 1로 그리고 마지막에 크기와 자리를 준다. 자세 하나는 관절 값의 사전(pose)이고,
이름난 자세(서기·앉기·눕기)는 POSTURES에, 시간에 따라 섞는 일은 play.py에 있다. 다른 네 발 동물은 SHAPES에 치수 한 벌을 더하면 된다.
"""

import math

import numpy as np

from . import solid
from .solid import CLOTH, DENIM, FUR, GLAZE, HAIR, KNIT, MATTE, METAL, SKIN, Kit, chain, move, put, rgb, rise, shade, turn

DARK = "#2b1d1a"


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
        return {k: np.array(v, float) if isinstance(v, (list, tuple)) else v for k, v in out.items()}

    def draw(self, kit, m, pose):
        own = Kit()
        self.build(own, pose)
        kit.join(own, m, self.size)

    def eye(self, kit, m, z, high, wide, pose):
        """눈 하나. 놀라면 커지고, 기쁘면 웃는 눈(^), 감으면 줄이 된다."""
        side, happy, open_ = math.copysign(1, z), pose["happy"], pose["blink"]
        if happy > .5 or open_ < .25:
            arch = .55 * high if happy > .5 else -.25 * high
            lines(kit, [put(m, (0, -arch * .5, z - wide * 1.15)), put(m, (.004, arch, z)), put(m, (0, -arch * .5, z + wide * 1.15))], .3 * wide, rgb(DARK))
            return
        k = 1 + .32 * pose["wide"]
        kit.ball(m @ move(0, 0, z), (.014, high * open_ * k, wide * k), rgb(DARK), GLAZE)
        kit.ball(m @ move(.0115, high * .34 * open_, z - side * wide * .22), (.0055, high * .3 * open_, wide * .32), rgb("white"))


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
            "blink": 1.0, "happy": 0.0, "wide": 0.0, "breath": 0.0, "flap": 0.0, "press": [0.0] * 4}  # flap: 귀가 뒤로 날리는 만큼, press: 발에 무게가 실린 만큼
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
            self.eye(kit, face, 0.0, .031 if not cat else .034, .0215 if not cat else .026, p)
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
    REST = {"x": 0.0, "y": .622, "pitch": 0.0, "roll": 0.0, "twist": 0.0, "feet": [(0, 0, -.085), (0, 0, .085)], "toe": [0.0] * 2,
            "hands": [(.05, .575, -.27), (.05, .575, .27)], "neck": 0.0, "neck_yaw": 0.0, "head": 0.0, "head_yaw": 0.0, "head_roll": 0.0, "jaw": 0.0,
            "blink": 1.0, "happy": 0.0, "wide": 0.0, "breath": 0.0, "flap": 0.0, "sway": 0.0, "press": [0.0] * 2}  # flap·sway: 머리카락이 뒤·옆으로 날리는 만큼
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
        body, low, head = self.frames(p)
        kit.part = "body"
        breath = 1 + .028 * p["breath"]
        kit.box(body @ move(0, .015, 0), (.108, .09, .142), bottom, .085, DENIM)
        kit.box(body @ move(0, .2, 0), (.115 * breath, .185, .155), top, .1, KNIT)
        kit.ball(body @ move(.02, .12, 0), (.118, .13, .152), top, KNIT)
        kit.rod(body @ move(0, .372, 0), .078, .066, .018, shade(top, .85), r=.012, mat=KNIT)
        if spec["apron"]:
            kit.box(body @ move(.062, .11, 0), (.066, .17, .125), rgb(spec["apron"]), .05, CLOTH)
        for i, foot in enumerate(p["feet"]):
            side = -1 if i == 0 else 1
            hip, ankle = put(body, (0, 0, side * .078)), np.asarray(foot, float) + (0, .075, 0)
            knee = joint(hip, ankle, self.THIGH, self.SHIN, (1, .35, side * .08))
            knee[1] = max(knee[1], .08)
            kit.part = "leg"
            kit.limb(hip, knee, .076, bottom, DENIM)
            kit.limb(knee, ankle, .066, bottom, DENIM)
            kit.box(chain(move(*foot), turn("z", p["toe"][i]), move(.042, .044, 0)), (.108, .044, .062), shoes, .042)
        kit.part = "arm"
        for i, hand in enumerate(p["hands"]):
            side = -1 if i == 0 else 1
            shoulder, hand = self.shoulder(body, side), np.asarray(hand, float)
            elbow = joint(shoulder, hand, self.UPPER, self.FORE, (-.7, -.5, side * .6))
            kit.limb(put(body, (0, .285, side * .075)), shoulder, .066, top, KNIT)  # 목에서 어깨로 흐르는 선(어깨가 공처럼 솟지 않게)
            kit.limb(shoulder, elbow, .054, top, KNIT)
            cuff = elbow + (hand - elbow) * (.72 if spec["sleeves"] == "long" else .12)
            kit.limb(elbow, cuff, .05, top, KNIT)
            kit.limb(elbow, hand, .037, skin, SKIN)
            self.mitten(kit, elbow, hand, side, skin)
        # 머리
        kit.part = "head"
        kit.limb(put(body, (0, .35, 0)), put(head, (0, .05, 0)), .05, skin, SKIN)
        c = chain(head, move(.012 * k, .168 * k, 0))
        kit.box(c, (.142 * k, .15 * k, .155 * k), skin, .125 * k, SKIN)
        for side in (-1, 1):
            kit.ball(c @ move(.055 * k, -.055 * k, side * .066 * k), (.085 * k, .078 * k, .08 * k), skin, SKIN)
            kit.ball(c @ move(-.01 * k, -.02 * k, side * .158 * k), (.025 * k, .034 * k, .018 * k), skin, SKIN)
            face = chain(c, move(.139 * k, .0, side * .062 * k), turn("y", -side * .2))
            self.eye(kit, face, 0.0, .027 * k, .0165 * k, p)
            lift = .012 * p["wide"] + .005 * p["happy"]
            kit.box(chain(face, move(.0, .05 * k + lift, 0), turn("x", side * .12)), (.007, .0065 * k, .023 * k), shade(hair, .8), .006)
            kit.ball(c @ move(.133 * k, -.05 * k, side * .088 * k), (.012 * k, .017 * k, .023 * k), shade(rgb("coral") * .5 + skin * .5, 1.0))
        kit.ball(c @ move(.146 * k, -.022 * k, 0), (.014 * k, .013 * k, .015 * k), shade(skin, .9), SKIN)
        if p["jaw"] > .1:
            kit.ball(c @ move(.139 * k, -.074 * k, 0), (.012 * k, (.008 + .05 * p["jaw"]) * k, .022 * k), rgb("#a8433c"))
        else:
            w = (.024 + .012 * p["happy"]) * k
            lines(kit, [put(c, (.141 * k, -.066 * k, -w)), put(c, (.1455 * k, -.077 * k, 0)), put(c, (.141 * k, -.066 * k, w))], .0042 * k, rgb("#a8433c"))
        if spec["glasses"]:
            for side in (-1, 1):
                m = chain(c, move(.156 * k, .0, side * .062 * k), turn("y", -side * .2))
                ring = [put(m, (0, .04 * k * math.sin(w * math.pi / 5), .04 * k * math.cos(w * math.pi / 5))) for w in range(11)]
                lines(kit, ring, .0045, rgb(DARK))
            kit.limb(put(c, (.158 * k, .004, -.022 * k)), put(c, (.158 * k, .004, .022 * k)), .004, rgb(DARK))
        self.flow = p["flap"], p["sway"]
        self.hair(kit, c, k, hair)

    @staticmethod
    def mitten(kit, elbow, hand, side, skin):
        """엄지가 보이는 벙어리장갑 손. 손바닥은 팔을 따라 뻗고 엄지는 앞·위·안쪽으로 벌어진다."""
        along = (hand - elbow) / max(np.linalg.norm(hand - elbow), 1e-6)
        out = np.array([.75, .55, -.45 * side])
        out = out - along * float(out @ along)
        if np.linalg.norm(out) < .2:
            out = np.array([0, .6, -side]) - along * float(np.array([0, .6, -side]) @ along)
        out /= np.linalg.norm(out)
        m = np.eye(4)
        m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = out, along, np.cross(out, along), hand
        kit.box(m @ move(0, .008, 0), (.045, .058, .034), skin, .0335, SKIN)
        kit.limb(put(m, (.02, -.018, 0)), put(m, (.062, .022, 0)), .0195, skin, SKIN)

    def hair(self, kit, c, k, color):
        style = self.spec["hair"]
        if style == "none":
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


KINDS = {"dog": Beast, "cat": Beast, "adult": Person, "child": Person}


def make(spec):
    return KINDS[spec["kind"]](spec)
