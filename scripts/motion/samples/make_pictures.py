"""견본 레시피를 그려 볼 연습 그림을 코드로 만든다(저작권 걱정 없는 그림. 실제 숏폼 그림은 저장소에 없다).

    python make_pictures.py <폴더>    → road_rain.jpg · asphalt.jpg · seep.jpg · drain.jpg (1080×1920)와 같은 이름의 .depth.npy
                                   pump.jpg · pump.after.jpg (겉이 닫힌 펌프와 속이 보이는 펌프: 앞 그림과 뒤 그림)
깊이도 그릴 때 아는 값이라 같이 만든다(깊이 모델 없이 시험하려고).
"""

from pathlib import Path
import sys

import cv2
import numpy as np

W, H = 1080, 1920
YY, XX = np.mgrid[0:H, 0:W].astype("f4")
rng = np.random.default_rng(5)


def noise(scale_x, scale_y=None, octaves=5):
    out, amp, total = np.zeros((H, W), "f4"), 1.0, 0.0
    sx, sy = scale_x, scale_y or scale_x
    for _ in range(octaves):
        gh, gw = max(2, int(H / sy) + 2), max(2, int(W / sx) + 2)
        out += amp * cv2.resize(rng.random((gh, gw)).astype("f4"), (W, H), interpolation=cv2.INTER_CUBIC)
        total += amp
        amp, sx, sy = amp * .55, max(sx / 2, 1.2), max(sy / 2, 1.2)
    return out / total


def rgb(r, g, b):
    return np.float32([b, g, r])


def paint(img, mask, color):
    m = mask[..., None] if mask.ndim == 2 else mask
    img[:] = img * (1 - m) + color * m


def band(value, lo, hi, soft=2.0):
    return np.clip((value - lo) / soft, 0, 1) * np.clip((hi - value) / soft, 0, 1)


def poly(points, blur=1.0):
    m = np.zeros((H, W), np.uint8)
    cv2.fillPoly(m, [np.int32(points)], 255, cv2.LINE_AA)
    return cv2.GaussianBlur(m, (0, 0), blur).astype("f4") / 255


def stones(img, mask, count, size, tones, squash=.8, seed=1, size_of=None):
    """빛이 왼쪽 위에서 오는 돌. 큰 것부터 깔고 작은 것으로 틈을 메운다."""
    r = np.random.default_rng(seed)
    ys, xs = np.where(mask > .5)
    spots = r.integers(0, len(ys), count)
    radii = np.sort(r.uniform(size[0], size[1], count))[::-1]
    for i, radius in zip(spots, radii):
        cx, cy = float(xs[i]), float(ys[i])
        if size_of:
            radius *= size_of(cx, cy)
        radius = max(radius, 1.5)
        n = 11
        a = np.linspace(0, 2 * np.pi, n, endpoint=False) + r.uniform(0, 1)
        k = radius * r.uniform(.78, 1.12, n)
        turn = r.uniform(-.5, .5)
        px, py = np.cos(a) * k, np.sin(a) * k * squash
        pts = np.stack([cx + px * np.cos(turn) - py * np.sin(turn), cy + px * np.sin(turn) + py * np.cos(turn)], 1)
        x0, y0, x1, y1 = [int(v) for v in (max(cx - radius * 1.5, 0), max(cy - radius * 1.5, 0), min(cx + radius * 1.5, W), min(cy + radius * 1.5, H))]
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        m = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(m, [np.int32((pts - [x0, y0]) * 8)], 255, cv2.LINE_AA, 3)
        inner = cv2.GaussianBlur(m, (0, 0), max(radius * .16, .6)).astype("f4") / 255
        yy, xx = np.mgrid[y0:y1, x0:x1].astype("f4")
        light = .62 + .42 * np.clip((-(xx - cx) * .45 - (yy - cy) * .85) / radius, -1, 1)
        tone = tones[r.integers(len(tones))] * r.uniform(.82, 1.14)
        color = tone * light[..., None] * (.55 + .5 * inner[..., None]) + r.normal(0, 5, (*m.shape, 1))
        sh = np.zeros_like(m)
        cv2.fillPoly(sh, [np.int32((pts - [x0 - radius * .1, y0 - radius * .22]) * 8)], 255, cv2.LINE_AA, 3)
        sh = cv2.GaussianBlur(sh, (0, 0), max(radius * .12, .6)).astype("f4")[..., None] / 255
        roi = img[y0:y1, x0:x1]
        roi[:] = roi * (1 - .55 * sh)
        a_ = (m.astype("f4") / 255)[..., None]
        roi[:] = roi * (1 - a_) + color * a_


def leaves(img, mask, count, size, seed=2):
    r = np.random.default_rng(seed)
    ys, xs = np.where(mask > .5)
    for i in r.integers(0, len(ys), count):
        x, y, s = float(xs[i]), float(ys[i]), r.uniform(*size)
        g = r.uniform(.5, 1.15)
        color = (float(48 * g), float((118 + r.uniform(-18, 30)) * g), float((62 + r.uniform(-14, 34)) * g))
        cv2.ellipse(img, ((x, y), (s, s * .42), float(r.uniform(-75, 75))), color, -1, cv2.LINE_AA)


def grass(img, base, height, count, seed=3):
    r = np.random.default_rng(seed)
    for _ in range(count):
        x = r.uniform(-10, W + 10)
        y = base(x) + r.uniform(-4, 14)
        tip = (x + r.uniform(-22, 22), y - r.uniform(.4, 1) * height)
        g = r.uniform(.55, 1.2)
        cv2.line(img, (int(x), int(y)), (int(tip[0]), int(tip[1])), (42 * g, 128 * g, 72 * g), int(r.integers(2, 5)), cv2.LINE_AA)


def asphalt(level=70, coarse=6, spread=26):
    base = level + (noise(60) - .5) * 28 + (noise(coarse, octaves=2) - .5) * spread * 2.2 + rng.normal(0, 5, (H, W))
    return np.dstack([base * 1.03, base, base * .98]).astype("f4")


def road_rain():
    """비 오는 도로 가장자리: 왼쪽 위에서 내려온 도랑 물이 가운데 아래 하수구로."""
    img = np.zeros((H, W, 3), "f4")
    sky = np.clip(YY / 560, 0, 1)[..., None]
    img[:] = rgb(96, 106, 116) * (1 - sky) + rgb(150, 156, 160) * sky + ((noise(260) - .5) * 40)[..., None]
    trees = np.clip((YY - (330 + 120 * (noise(120)[0:1] - .3))) / 14, 0, 1) * np.clip((640 - YY) / 10, 0, 1)
    paint(img, trees, rgb(40, 58, 40) * (.7 + .8 * noise(26)[..., None]))
    leaves(img, trees * (YY < 600), 2600, (10, 26))
    # 도로: 멀수록 밝은 하늘이 비친다
    road = np.clip((YY - 620) / 6, 0, 1)
    wet = asphalt(66, 7, 20) + (np.clip(1 - (YY - 620) / 620, 0, 1) ** 1.6 * 74)[..., None] + ((noise(150, 26) - .5) * 44)[..., None]
    paint(img, road, wet)
    line = poly([(700, 640), (716, 640), (1010, 1400), (930, 1400)])
    paint(img, line * (.55 + .4 * noise(12)), rgb(206, 208, 206))
    # 연석(왼쪽 아래)과 보도
    curb_top = 700 + (XX + 20) * 1.02
    paint(img, np.clip((YY - curb_top) / 3, 0, 1) * (XX < 760), rgb(150, 148, 143) * (.72 + .5 * noise(9)[..., None]))
    walk = np.clip((YY - (curb_top + 150)) / 3, 0, 1) * (XX < 800)
    tiles = (((XX + YY * .35) % 150 < 5) | ((YY - XX * .62) % 118 < 5)).astype("f4")
    paint(img, walk, rgb(128, 122, 114) * (.75 + .45 * noise(14)[..., None]) * (1 - .4 * tiles[..., None]))
    face = band(YY - curb_top, 96, 152, 4) * (XX < 780)
    paint(img, face * .55, rgb(70, 68, 66))
    # 하수구
    frame = poly([(470, 1250), (830, 1250), (880, 1440), (500, 1440)])
    paint(img, frame, rgb(112, 112, 114) * (.7 + .5 * noise(7)[..., None]))
    for i in range(8):
        a = i / 8
        x0, x1 = 492 + a * 330, 492 + a * 330 + 22
        b0, b1 = 522 + a * 346, 522 + a * 346 + 25
        paint(img, poly([(x0, 1272), (x1, 1272), (b1, 1420), (b0, 1420)], .8), rgb(12, 14, 17))
    # 도랑 자리의 젖은 어둠
    low = poly([(60, 700), (150, 690), (640, 1250), (510, 1270)], 14)
    paint(img, low * .45, rgb(46, 52, 58))
    bottom = np.clip((YY - 1440) / 5, 0, 1) * np.clip((XX - 470 - (YY - 1440) * .4) / 5, 0, 1)
    paint(img, bottom, asphalt(58, 7, 22))
    depth = np.clip((YY - 560) / (H - 560), 0, 1) ** .8 * .92 + .05
    depth = np.maximum(depth, trees * .12)
    return img, depth


def paver():
    """아스팔트 까는 기계: 위쪽 기계 밑에서 뜨거운 아스팔트가 쏟아져 새 도로가 된다."""
    img = np.zeros((H, W, 3), "f4")
    img[:] = rgb(172, 186, 198) + ((noise(300) - .5) * 50)[..., None]
    paint(img, np.clip((YY - 250) / 5, 0, 1), rgb(126, 118, 104) * (.8 + .4 * noise(30)[..., None]))
    body = poly([(130, 190), (960, 190), (1000, 560), (90, 560)])
    paint(img, body, rgb(226, 160, 34) * (.82 + .2 * noise(200)[..., None]) * (1.12 - .35 * np.clip((YY - 190) / 370, 0, 1))[..., None])
    paint(img, poly([(170, 235), (920, 235), (935, 345), (155, 345)]), rgb(58, 60, 64) * (.8 + .4 * noise(40)[..., None]))
    for i in range(9):
        paint(img, poly([(195 + i * 82, 252), (245 + i * 82, 252), (247 + i * 82, 328), (192 + i * 82, 328)]), rgb(32, 33, 36))
    paint(img, poly([(70, 560), (1015, 560), (1035, 660), (50, 660)]), rgb(74, 76, 80) * (.75 + .5 * noise(18)[..., None]))
    for x in (90, 910):
        paint(img, poly([(x, 380), (x + 90, 380), (x + 100, 700), (x - 10, 700)]), rgb(38, 38, 40) * (.8 + .5 * noise(10)[..., None]))
    # 더미와 새 도로
    mat = np.clip((YY - 655 - 24 * np.sin(XX / 170)) / 6, 0, 1)
    paint(img, mat, asphalt(46, 9, 24))
    heap = (YY > 650) & (YY < 1080 - ((XX - 540) / 540) ** 2 * 190 + 30 * (noise(90) - .5))
    r = np.random.default_rng(8)
    tones = [rgb(74, 68, 64), rgb(58, 54, 52), rgb(92, 84, 76), rgb(44, 42, 42)]
    img[heap] = img[heap] * .6
    stones(img, heap, 5200, (6, 21), tones, .85, 9)
    rolled = (YY >= 1060) & (~heap)
    stones(img, rolled, 7000, (3, 9), tones, .7, 10, size_of=lambda x, y: .7 + (y - 1060) / 1100)
    edge = poly([(0, 760), (60, 760), (0, 1920)], 3)
    paint(img, edge, rgb(118, 104, 84) * (.7 + .6 * noise(12)[..., None]))
    del r
    depth = np.clip((YY - 500) / (H - 500), 0, 1) * .8 + .12
    depth = np.maximum(depth, body * .38)
    depth = depth + heap * .07
    return img, np.clip(depth, 0, 1)


def layers(img, edges, painters):
    for i, painter in enumerate(painters):
        lo = edges[i]
        hi = edges[i + 1] if i + 1 < len(edges) else np.full((H, W), H + 50, "f4")
        mask = band(YY, lo, hi, 3)
        painter(mask)


def wavy(y, amount=16, scale=170):
    return y + (noise(scale)[int(y) % H:int(y) % H + 1] - .5) * amount * 2


def soil(img, mask, color, grain=10, pebbles=0, seed=1):
    paint(img, mask, color * (.66 + .5 * noise(70)[..., None] + .35 * (noise(grain, octaves=2)[..., None] - .3)))
    if pebbles:
        stones(img, mask, pebbles, (4, 15), [color * 1.25, color * .8, rgb(150, 140, 126)], .8, seed)


def seep():
    """갈라진 아스팔트 틈으로 물이 스며들어 흙 속에 빈 곳을 만드는 단면."""
    img = np.zeros((H, W, 3), "f4")
    img[:] = rgb(160, 172, 182) + ((noise(260) - .5) * 46)[..., None]
    e1, e2, e3 = wavy(300, 5), wavy(560, 12), wavy(860, 18)
    paint(img, np.clip((YY - 230) / 4, 0, 1), asphalt(88, 8, 20))
    layers(img, [e1, e2, e3], [
        lambda m: (paint(img, m, asphalt(44, 9, 22)), stones(img, m, 2300, (5, 15), [rgb(78, 76, 74), rgb(96, 92, 88), rgb(60, 58, 58)], .85, 21)),
        lambda m: (paint(img, m, rgb(96, 84, 70)), stones(img, m, 1500, (12, 34), [rgb(150, 138, 120), rgb(128, 118, 106), rgb(172, 158, 138)], .85, 22)),
        lambda m: soil(img, m, rgb(150, 100, 62), 9, 700, 23)])
    crack = [(560, 226), (548, 300), (572, 372), (540, 452), (560, 540), (536, 640), (548, 740), (530, 850), (540, 960), (545, 1040)]
    line = np.zeros((H, W), np.uint8)
    for i, (a, b) in enumerate(zip(crack, crack[1:])):
        cv2.line(line, a, b, 255, max(26 - i * 2, 11), cv2.LINE_AA)
    rough = np.clip((cv2.GaussianBlur(line, (0, 0), 5).astype("f4") / 255 + (noise(12, octaves=3) - .5) * .7 - .32) * 6, 0, 1)
    paint(img, rough, rgb(20, 16, 14))
    dx, dy = (XX - 545) / 215, (YY - 1165) / 150
    hollow = np.clip((1 - (dx * dx + dy * dy) + (noise(60) - .5) * .7) * 7, 0, 1)
    paint(img, hollow, rgb(38, 25, 18) * (.6 + .8 * noise(24)[..., None]))
    rim = np.clip((1.25 - (dx * dx + dy * dy) + (noise(60) - .5) * .7) * 5, 0, 1) * (1 - hollow)
    img *= (1 - .45 * rim)[..., None]
    pool = np.clip((1 - np.sqrt(((XX - 548) / 150) ** 2 + ((YY - 1262) / 34) ** 2)) * 9, 0, 1)
    paint(img, pool * .92, (rgb(70, 82, 90) + (np.clip((1262 - YY) / 40, -.4, 1) * 70)[..., None]))
    depth = .55 + .1 * (noise(120) - .5) - .38 * hollow - .2 * rough
    depth = np.where(YY < 300, .35, depth)
    return img, np.clip(depth, 0, 1)


def drain():
    """잔디 아래 배수층(자갈)을 따라 물이 오른쪽 배수관으로 빠지는 단면."""
    img = np.zeros((H, W, 3), "f4")
    img[:] = rgb(176, 202, 222) + ((noise(240) - .5) * 40)[..., None]
    bush = np.clip((YY - (250 + 150 * noise(160)[0:1])) / 10, 0, 1) * (YY < 480)
    paint(img, bush, rgb(52, 84, 44) * (.6 + .9 * noise(24)[..., None]))
    leaves(img, bush, 3000, (12, 30))
    e = [wavy(460, 8), wavy(700, 14), wavy(920, 14), wavy(1190, 16)]
    layers(img, e, [
        lambda m: soil(img, m, rgb(112, 76, 48), 9, 260, 31),
        lambda m: soil(img, m, rgb(196, 160, 108), 5, 120, 32),
        lambda m: (paint(img, m, rgb(30, 32, 36)), stones(img, m, 620, (24, 46), [rgb(168, 164, 158), rgb(140, 138, 134), rgb(190, 182, 172)], .86, 33)),
        lambda m: soil(img, m, rgb(120, 86, 60), 10, 420, 34)])
    grass(img, lambda x: 470, 74, 1500)
    # 오른쪽 배수관과 물받이
    pit = poly([(850, 1010), (1080, 1010), (1080, 1500), (870, 1500)], 1.5)
    paint(img, pit, rgb(34, 36, 40) * (.7 + .6 * noise(40)[..., None]))
    paint(img, poly([(838, 990), (1080, 990), (1080, 1022), (838, 1022)]), rgb(136, 136, 138) * (.7 + .5 * noise(10)[..., None]))
    paint(img, poly([(838, 990), (868, 990), (886, 1500), (856, 1500)]), rgb(150, 150, 152) * (.7 + .5 * noise(10)[..., None]))
    water = np.clip((YY - 1380) / 5, 0, 1) * pit * (XX > 884)
    paint(img, water, rgb(74, 98, 114) + (np.clip((1430 - YY) / 60, 0, 1) * 50)[..., None])
    depth = .5 + .12 * (noise(100) - .5) - .22 * pit
    depth = np.where(YY < 470, .22, depth)
    depth = np.maximum(depth, bush * .3)
    return img, np.clip(depth, 0, 1)


def cars():
    """위에서 비스듬히 본 두 줄 도로와 차 넷(move 시험용)."""
    img = np.zeros((H, W, 3), "f4")
    img[:] = rgb(92, 122, 68) * (.7 + .6 * noise(20)[..., None])
    k = np.clip((YY - 200) / (H - 200), 0, 1)
    left, right = 440 - 420 * k, 640 + 420 * k
    paint(img, band(XX, left, right, 3) * (YY > 200), asphalt(84, 7, 16))
    paint(img, band(XX, 537 - 6 * k, 543 + 6 * k, 2) * (YY > 200) * (((YY / (40 + 150 * k)) % 1) < .55), rgb(230, 206, 120))
    paint(img, (YY < 200).astype("f4"), rgb(170, 196, 220) + ((noise(200) - .5) * 40)[..., None])
    spots = []
    for (y, side, color) in ((520, -1, rgb(190, 40, 36)), (980, 1, rgb(232, 232, 230)), (1180, -1, rgb(40, 78, 160)), (1560, 1, rgb(216, 170, 40))):
        q = (y - 200) / (H - 200)
        x, w = 540 + side * (50 + 215 * q), 44 + 170 * q
        h = w * .98
        paint(img, poly([(x - w * .52, y + h * .3), (x + w * .6, y + h * .3), (x + w * .66, y + h * .56), (x - w * .5, y + h * .56)], 5) * .6, rgb(22, 22, 24))
        paint(img, poly([(x - w * .5, y - h * .1), (x + w * .5, y - h * .1), (x + w * .5, y + h * .45), (x - w * .5, y + h * .45)], 1.5), color * .92)
        paint(img, poly([(x - w * .4, y - h * .48), (x + w * .4, y - h * .48), (x + w * .5, y), (x - w * .5, y)], 1.5), color)
        paint(img, poly([(x - w * .33, y - h * .4), (x + w * .33, y - h * .4), (x + w * .41, y - h * .05), (x - w * .41, y - h * .05)], 1), rgb(44, 54, 64))
        for s in (-1, 1):
            paint(img, poly([(x + s * w * .44, y + h * .38), (x + s * w * .28, y + h * .38), (x + s * w * .28, y + h * .55), (x + s * w * .44, y + h * .55)], 1), rgb(20, 20, 22))
            paint(img, poly([(x + s * w * .46, y + h * .1), (x + s * w * .32, y + h * .1), (x + s * w * .32, y + h * .22), (x + s * w * .46, y + h * .22)], 1), rgb(250, 240, 210) if side > 0 else rgb(240, 60, 50))
        spots.append([round((x - w * .56) / W, 4), round((y - h * .54) / H, 4), round((x + w * .56) / W, 4), round((y + h * .6) / H, 4)])
    return img, np.clip(k * .9 + .05, 0, 1), spots


HOSE = ((640, 1960), (640, 1560), (610, 1330), (470, 1190), (420, 1010), (500, 850), (640, 740), (650, 560), (650, 330))  # 관: 아래(상류) → 위


def _tube(points, width, blur=1.0):
    from motion import geom  # 엔진과 같은 곡선(관의 가운데 줄이 레시피의 path와 맞게)
    line = np.zeros((H, W), np.uint8)
    cv2.polylines(line, [np.int32(geom.Path([(*p, 10) for p in points]).o[:, :2])], False, 255, int(width), cv2.LINE_AA)
    return cv2.GaussianBlur(line, (0, 0), blur).astype("f4") / 255


def pump():
    """벽 앞의 회색 펌프 몸통과 옆에서 잡은 손. 뒤 그림은 몸통 앞판만 잘려 관과 노란 기름, 톱니가 보인다."""
    img = rgb(176, 184, 188) * (.86 + .2 * noise(420))[..., None] + ((noise(5, octaves=2) - .5) * 14)[..., None]
    paint(img, (YY > 1660).astype("f4"), rgb(120, 112, 104) * (.8 + .4 * noise(60))[..., None])
    for k, width, tone in ((0, 150, 70), (1, 118, 120), (2, 60, 150)):  # 몸통 위아래로 나온 바깥 관
        paint(img, _tube(((640, 1960), (640, 1500)), width) + _tube(((650, 520), (650, 330), (650, -40)), width), rgb(tone, tone + 4, tone + 8))
    body = poly([(210, 480), (870, 480), (900, 520), (900, 1560), (870, 1600), (210, 1600), (180, 1560), (180, 520)], 2)
    paint(img, cv2.GaussianBlur(np.roll(body, (26, 20), (0, 1)), (0, 0), 24) * .45, rgb(40, 40, 44))
    shell = (rgb(150, 40, 34) * (1.12 - .38 * np.abs(XX - 480) / 420)[..., None]) * (.94 + .12 * noise(200))[..., None]
    paint(img, body, shell)
    paint(img, poly([(300, 560), (780, 560), (780, 660), (300, 660)], 1.5), rgb(222, 224, 220))
    front = img.copy()
    # 속: 잘린 두께가 보이는 테두리, 어두운 안쪽, 톱니, 투명한 관과 노란 기름
    window = poly([(270, 700), (810, 700), (830, 720), (830, 1500), (810, 1520), (270, 1520), (250, 1500), (250, 720)], 1.5)
    inner = cv2.erode(window, np.ones((29, 29), np.uint8))
    paint(img, window, rgb(206, 120, 104))
    paint(img, inner, rgb(58, 62, 70) * (.7 + .5 * noise(260))[..., None])
    for cx, cy, r in ((690, 1240, 96), (660, 1010, 70)):
        turn, far = np.arctan2(YY - cy, XX - cx), np.hypot(XX - cx, YY - cy)
        paint(img, np.clip((r + 9 * np.sign(np.sin(turn * 14)) - far) / 2, 0, 1) * inner, rgb(150, 156, 164) * (1.1 - .5 * far / r)[..., None])
        paint(img, np.clip((r * .3 - far) / 2, 0, 1) * inner, rgb(70, 74, 80))
    paint(img, _tube(HOSE, 104) * inner, rgb(188, 200, 206))
    oil = _tube(HOSE, 80) * inner
    paint(img, oil, rgb(232, 172, 30) * (.72 + .5 * noise(46, 90))[..., None])
    paint(img, _tube([(x - 22, y) for x, y in HOSE], 9, 3) * oil * .55, rgb(255, 238, 180))
    for one in (front, img):  # 옆에서 잡은 손(두 그림에서 같다)
        paint(one, _tube(((1120, 1180), (980, 1150), (880, 1120)), 120, 2), rgb(214, 160, 130))
        for y in (1070, 1120, 1170, 1215):
            paint(one, _tube(((930, y), (850, y - 6), (800, y + 4)), 42, 2), rgb(224, 172, 142))
    return front, np.clip(.35 + .4 * body, 0, 1), {"after": img}


PICTURES = {"pump": pump, "road_rain": road_rain, "asphalt": paver, "seep": seep, "drain": drain, "cars": cars}


def make(folder, names=PICTURES):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        global rng
        rng = np.random.default_rng(5)
        img, depth, *extra = PICTURES[name]()
        cv2.imwrite(str(folder / f"{name}.jpg"), np.clip(cv2.GaussianBlur(img, (0, 0), .7), 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 90])
        np.save(folder / f"{name}.depth.npy", cv2.resize(depth.astype("f4"), (W // 4, H // 4), interpolation=cv2.INTER_AREA).astype("f2"))
        if extra and isinstance(extra[0], dict):
            cv2.imwrite(str(folder / f"{name}.after.jpg"), np.clip(cv2.GaussianBlur(extra[0]["after"], (0, 0), .7), 0, 255).astype(np.uint8),
                        [cv2.IMWRITE_JPEG_QUALITY, 90])
        elif extra:
            print(name, extra[0])


if __name__ == "__main__":
    make(sys.argv[1] if len(sys.argv) > 1 else ".")
