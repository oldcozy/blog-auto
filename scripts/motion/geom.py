"""레시피의 자리(그림 기준 0~1)를 그리는 화면(canvas) 픽셀의 길·마스크로 바꾼다. numpy·OpenCV만 쓰고 GL은 모른다."""

import math

import cv2
import numpy as np

REF = 1080  # 셰이더 안의 모든 길이는 폭 1080 기준 픽셀이다(출력 크기와 상관없이 같은 그림이 되게)
FIELD_STEP = 4


class Canvas:
    """원본 그림을 출력 비율로 가운데 잘라 폭 1080으로 맞춘 판. 레시피 좌표는 원본 기준이라 여기서 옮긴다."""

    def __init__(self, image, width, height):
        h, w = image.shape[:2]
        self.w, self.h = REF, int(round(REF * height / width / 2)) * 2
        scale = max(self.w / w, self.h / h)
        self.scale_x, self.scale_y = w * scale, h * scale  # 원본 전체가 이 크기로 놓인다
        self.x0, self.y0 = (self.scale_x - self.w) / 2, (self.scale_y - self.h) / 2
        matrix = np.float32([[scale, 0, (scale - 1) / 2 - self.x0], [0, scale, (scale - 1) / 2 - self.y0]])
        if scale < 1:  # 줄일 때는 먼저 면적 평균으로(자글거림 방지)
            small = cv2.resize(image, (max(1, round(self.scale_x)), max(1, round(self.scale_y))), interpolation=cv2.INTER_AREA)
            y, x = int(round(self.y0)), int(round(self.x0))
            y, x = min(y, small.shape[0] - self.h), min(x, small.shape[1] - self.w)
            self.image = small[max(y, 0):max(y, 0) + self.h, max(x, 0):max(x, 0) + self.w].copy()
        else:
            self.image = cv2.warpAffine(image, matrix, (self.w, self.h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        if self.image.shape[:2] != (self.h, self.w):
            self.image = cv2.resize(self.image, (self.w, self.h), interpolation=cv2.INTER_AREA)

    def pt(self, p):
        return p[0] * self.scale_x - self.x0, p[1] * self.scale_y - self.y0

    def dx(self, v):
        return v * self.scale_x

    def dy(self, v):
        return v * self.scale_y

    def box(self, b):
        return (*self.pt(b[:2]), *self.pt(b[2:]))


class Path:
    """부드러운 길(Catmull-Rom). U = 길을 따라 잰 거리(그 자리 반너비를 1로), V = 옆으로 잰 거리(반너비를 1로)."""

    def __init__(self, points, steps=40):
        p = np.array(points, float)
        n = len(p)
        q = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
        out = []
        for i in range(n - 1):
            a, b, c, d = q[i:i + 4]
            for k in np.linspace(0, 1, steps, endpoint=i == n - 2):
                out.append(.5 * (2 * b + (c - a) * k + (2 * a - 5 * b + 4 * c - d) * k * k + (3 * b - a - 3 * c + d) * k ** 3))
        o = np.array(out)
        o[:, 2] = np.clip(o[:, 2], p[:, 2].min(), p[:, 2].max())  # 곡선이 넘쳐 너비가 0이나 음수가 되지 않게
        seg = np.linalg.norm(np.diff(o[:, :2], axis=0), axis=1)
        self.o = o
        self.u = np.r_[0, np.cumsum(seg / ((o[1:, 2] + o[:-1, 2]) / 2))]
        tangent = np.gradient(o[:, :2], axis=0)
        self.t = tangent / np.maximum(np.linalg.norm(tangent, axis=1), 1e-6)[:, None]
        self.angle = np.unwrap(np.arctan2(self.t[:, 1], self.t[:, 0]))
        self.length = float(self.u[-1])

    def at(self, u):
        """U → (x, y, 반너비, 각도). 끝을 넘으면 끝의 방향으로 곧게 이어 간다."""
        c = np.clip(u, 0, self.length)
        x, y, w, a = (np.interp(c, self.u, v) for v in (self.o[:, 0], self.o[:, 1], self.o[:, 2], self.angle))
        over = (u - c) * w
        return x + np.cos(a) * over, y + np.sin(a) * over, w, a

    def project(self, x, y):
        """점 → (U, V)."""
        i = int(np.argmin((self.o[:, 0] - x) ** 2 + (self.o[:, 1] - y) ** 2))
        dx, dy = x - self.o[i, 0], y - self.o[i, 1]
        w, (tx, ty) = self.o[i, 2], self.t[i]
        return float(self.u[i] + (dx * tx + dy * ty) / w), float((-dx * ty + dy * tx) / w)

    def field(self, width, height, step=FIELD_STEP):
        """칸마다 [U, V, 방향, 길까지 거리(반너비 배수)]. 멀리서는 V 대신 거리를 넣어 엉뚱한 곳에 물이 생기지 않게 한다."""
        yy, xx = np.mgrid[0:height:step, 0:width:step].astype("f4")
        yy += (step - 1) / 2
        xx += (step - 1) / 2
        best = np.full(yy.shape, 1e12, "f4")
        index = np.zeros(yy.shape, np.int32)
        for i, (x, y, _) in enumerate(self.o):
            d = (xx - x) ** 2 + (yy - y) ** 2
            near = d < best
            best[near] = d[near]
            index[near] = i
        dx, dy = xx - self.o[index, 0], yy - self.o[index, 1]
        t, w = self.t[index], self.o[index, 2]
        u = self.u[index] + np.clip((dx * t[..., 0] + dy * t[..., 1]) / w, -1.5, 1.5)
        v = (-dx * t[..., 1] + dy * t[..., 0]) / w
        far = np.sqrt(best) / w
        v = np.where(far > 3, np.where(v < 0, -far, far), v)
        return np.dstack([u, v, self.angle[index], far]).astype("f4")


def smooth(lo, hi, x):
    k = np.clip((x - lo) / max(hi - lo, 1e-6), 0, 1)
    return k * k * (3 - 2 * k)


def blobs(width, height, size, seed=4):
    """부드러운 얼룩 0~1(언제나 같은 모양)."""
    rng = np.random.default_rng(seed)
    out = 0
    for part, scale in ((.65, 1), (.35, .4)):
        grid = rng.random((int(height / (size * scale)) + 3, int(width / (size * scale)) + 3)).astype("f4")
        out = out + part * cv2.resize(grid, (width, height), interpolation=cv2.INTER_CUBIC)
    return np.clip((out - .15) / .7, 0, 1)


def color_mask(image, rule):
    """밝기·채도·색상 범위 → 0~1. 점 잡음에 흔들리지 않게 살짝 흐린 그림에서 잰다."""
    f = cv2.GaussianBlur(image, (0, 0), 1.6).astype("f4") / 255
    soft = rule.get("soft", .06)
    out = np.ones(image.shape[:2], "f4")

    def band(value, lo, hi):
        low = smooth(lo - soft, lo + soft, value) if lo > 0 else 1.0
        high = 1 - smooth(hi - soft, hi + soft, value) if hi < 1 else 1.0
        return low * high
    if "light" in rule:
        out *= band(f @ np.float32([.114, .587, .299]), *rule["light"])
    if "sat" in rule or "hue" in rule:
        hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
        if "sat" in rule:
            out *= band(hsv[..., 1], *rule["sat"])
        if "hue" in rule:
            lo, hi = rule["hue"]
            span = (hi - lo) % 360 or 360
            off = (hsv[..., 0] - lo - span / 2 + 180) % 360 - 180
            # 채도가 거의 없으면 색상은 뜻이 없다(회색이 빨강으로 잡히지 않게)
            out *= (1 - smooth(span / 2, span / 2 + soft * 180, np.abs(off))) * smooth(.04, .12, hsv[..., 1])
    return out


def _part(canvas, src, feather):
    out = np.ones((canvas.h, canvas.w), "f4")
    shapes = []
    if "box" in src:
        x0, y0, x1, y1 = canvas.box(src["box"])
        shapes.append(np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]))
    if "polygon" in src:
        shapes.append(np.float32([canvas.pt(p) for p in src["polygon"]]))
    for shape in shapes:
        m = np.zeros((canvas.h, canvas.w), np.uint8)
        cv2.fillPoly(m, [np.round(shape * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
        out *= cv2.GaussianBlur(m, (0, 0), feather).astype("f4") / 255 if feather > .3 else m.astype("f4") / 255
    if "color" in src:
        out *= color_mask(canvas.image, src["color"])
    return out


def region(canvas, effect, feather=6.0, path=None):
    """효과의 자리 → 0~1 마스크. 여러 자리는 겹치는 곳만, behind는 뺀다. path를 주면 길 안쪽도 자리로 친다."""
    out = _part(canvas, effect, feather)
    if path is not None:
        line = np.zeros((canvas.h, canvas.w), np.uint8)
        for a, b in zip(path.o, path.o[1:]):
            cv2.line(line, tuple(int(round(v)) for v in a[:2]), tuple(int(round(v)) for v in b[:2]), 255,
                     max(1, int(round(a[2] + b[2]))), cv2.LINE_AA)
        out *= cv2.GaussianBlur(line, (0, 0), max(1.0, feather)).astype("f4") / 255
    for item in effect.get("behind", ()):
        out *= 1 - _part(canvas, item, 2.0)
    return out


def recipe_path(canvas, points):
    return Path([(*canvas.pt(p), max(canvas.dx(p[2]) / 2, 1.0)) for p in points])


def to_byte(mask):
    return (np.clip(mask, 0, 1) * 255 + .5).astype(np.uint8)


# ---- 물체 오리기
def fill_holes(image, hole):
    """빈자리를 둘레의 평균색으로 채우고 결(잡음)을 얹는다. inpaint는 번진 자국이 보여 쓰지 않는다."""
    solid = (hole > 0).astype(np.uint8)
    if not solid.any():
        return image.copy()
    f = image.astype("f4")
    count, labels, stats, _ = cv2.connectedComponentsWithStats(solid)
    out = f.copy()
    rng = np.random.default_rng(3)
    for i in range(1, count):
        x, y, w, h = stats[i, :4]
        pad = int(max(w, h) * .6) + 24
        x0, y0, x1, y1 = max(x - pad, 0), max(y - pad, 0), min(x + w + pad, image.shape[1]), min(y + h + pad, image.shape[0])
        roi, here = f[y0:y1, x0:x1], solid[y0:y1, x0:x1]
        mine = (labels[y0:y1, x0:x1] == i).astype(np.uint8)
        ring = (cv2.dilate(mine, np.ones((25, 25), np.uint8)) > 0) & (cv2.dilate(here, np.ones((7, 7), np.uint8)) == 0)
        if ring.sum() < 40:
            ring = here == 0
        if not ring.any():
            continue
        # 둘레에서 가장 흔한 바닥색과 비슷한 곳만 쓴다(차선·연석·옆 물체의 색이 번지지 않게)
        calm = cv2.GaussianBlur(roi, (0, 0), 3)
        mid = np.median(calm[ring], axis=0)
        spread = max(12.0, 3 * float(np.median(np.abs(calm[ring] - mid))))
        ok = ((np.abs(calm - mid).max(axis=2) < spread * 1.6) & (cv2.dilate(here, np.ones((7, 7), np.uint8)) == 0)).astype("f4")
        if ok.sum() < 40:
            ok = (here == 0).astype("f4")
        # 평균색은 줄인 그림에서 잰다: 큰 빈자리에서 흐림 폭이 수백 픽셀이 되면 몇 분씩 걸린다
        k = min(1.0, 160 / max(roi.shape[:2]))
        small = (max(2, round(roi.shape[1] * k)), max(2, round(roi.shape[0] * k)))
        color = cv2.resize(roi * ok[..., None], small, interpolation=cv2.INTER_AREA)
        weight = cv2.resize(ok, small, interpolation=cv2.INTER_AREA)
        size = max(w, h) * k
        num, den = 0, 0
        for sigma, part in ((size * .10 + 1.5, 1.), (size * .3 + 3, .02), (size + 6, .0004)):
            num = num + part * cv2.GaussianBlur(color, (0, 0), sigma)
            den = den + part * cv2.GaussianBlur(weight, (0, 0), sigma)
        fill = cv2.resize(num / (den[..., None] + 1e-9), (roi.shape[1], roi.shape[0]), interpolation=cv2.INTER_CUBIC)
        fill += _texture(roi, ok, mine, w, h, rng)
        soft = cv2.GaussianBlur(cv2.dilate(mine, np.ones((3, 3), np.uint8)).astype("f4"), (0, 0), 1.6)[..., None]
        out[y0:y1, x0:x1] = out[y0:y1, x0:x1] * (1 - soft) + fill * soft
    return np.clip(out, 0, 255).astype(np.uint8)


def _spread(value, weight, sigma):
    """weight가 있는 곳의 값을 둘레로 번지게 한 평균(정규화한 흐림)."""
    w = cv2.GaussianBlur(weight, (0, 0), sigma)
    return cv2.GaussianBlur(value * weight[..., None], (0, 0), sigma), w[..., None]


def _smear(value, weight, sigmas):
    num, den = 0, 0
    for sigma, part in zip(sigmas, (1., .01, .0001)):
        n, d = _spread(value, weight, sigma)
        num, den = num + part * n, den + part * d
    return num / (den + 1e-9)


def _odd(value, low=3):
    return max(int(value) | 1, low)


def clusters(boxes):
    """서로 가까운 물체끼리 묶은 번호 목록. 그림자·빛이 겹치는 이웃은 같이 재야 사이에 자국이 남지 않는다."""
    groups = []
    for i, a in enumerate(boxes):
        near = []
        for g in groups:
            for j in g:
                b = boxes[j]
                reach = .9 * max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
                if max(a[0], b[0]) - min(a[2], b[2]) < reach and max(a[1], b[1]) - min(a[3], b[3]) < reach:
                    near.append(g)
                    break
        groups = [g for g in groups if g not in near] + [sum(near, []) + [i]]
    return groups


def halo(image, bodies):
    """물체가 바닥에 드리운 그림자와 전조등 빛: 바닥색의 몇 배인가(색마다). 떠난 자리는 이 배율로 나누고, 간 자리에는 곱한다.
    그러면 바닥의 결과 차선은 그 자리에 남고 그림자·빛만 물체를 따라간다.

    bodies: 가까이 있는 물체들의 알파. 돌려주는 것: (조각의 자리 x0·y0·x1·y1, 배율 float 배열, 나누는 것으로는 안 돼 메울 곳,
    둘레의 바닥색, 물체마다의 몫 0~1) 또는 바닥을 알아볼 수 없으면 None."""
    body = np.maximum.reduce(bodies)
    ys, xs = np.where(body > 0)
    if not len(xs):
        return None
    H, W = body.shape
    spans = [np.where(b > 0) for b in bodies]
    size = float(np.median([max(np.ptp(x), np.ptp(y)) + 1 for y, x in spans if len(x)]))
    pad = int(size * 1.1) + 20
    X0, Y0, X1, Y1 = max(xs.min() - pad, 0), max(ys.min() - pad, 0), min(xs.max() + pad, W), min(ys.max() + pad, H)
    k = min(1.0, CUT_MAX / (3.2 * size), 1000 / max(X1 - X0, Y1 - Y0))
    shape = max(int((X1 - X0) * k), 8), max(int((Y1 - Y0) * k), 8)
    img = cv2.resize(image[Y0:Y1, X0:X1], shape, interpolation=cv2.INTER_AREA).astype("f4")
    grow = np.ones((3, 3), np.uint8)
    shrink = lambda m: cv2.resize((m[Y0:Y1, X0:X1] > 0).astype("f4"), shape, interpolation=cv2.INTER_AREA) > .2  # noqa: E731
    b = cv2.dilate(shrink(body).astype(np.uint8), grow) > 0
    s = size * k
    far = cv2.distanceTransform((~b).astype(np.uint8), cv2.DIST_L2, 5)
    # 바닥: 물체에서 조금 떨어진 띠에서 가장 흔한 색
    ring = far > .4 * s
    if ring.sum() < 60:
        return None
    calm = cv2.GaussianBlur(img, (0, 0), max(1.2, .02 * s))
    mid = np.median(calm[ring], axis=0)
    wide = max(14.0, 4 * float(np.median(np.abs(calm[ring] - mid))))
    floor = ring & (np.abs(calm - mid).max(2) < wide)
    if floor.sum() < 60:
        return None
    # 차선처럼 가늘고 또렷한 선은 배율을 잴 때 빼 둔다(전조등 빛은 넓게 번져 있어 여기 걸리지 않는다)
    gray = cv2.GaussianBlur(img, (0, 0), 1.2) @ np.float32([.114, .587, .299])
    top = gray - cv2.morphologyEx(gray, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(s * .09, 7),) * 2))
    lines = cv2.dilate((top > max(14.0, 2.5 * float(np.percentile(top[floor], 90)))).astype(np.uint8), grow) > 0
    ground = _smear(img, floor.astype("f4"), (.35 * s, .8 * s, 2 * s)) + 1
    seen = (~b & ~lines).astype("f4")
    near = max(1.5, .03 * s)
    ratio = (_smear(img, seen, (near, 3 * near, .5 * s)) + 1) / ground
    light = ratio.mean(2)
    noise = float(np.percentile(np.abs(light[floor] - 1), 90))
    odd = (np.abs(light - 1) > min(max(1.5 * noise, .03), .12)) & ~b & (far < 1.05 * s)
    keep = np.zeros(b.shape, bool)
    count, labels = cv2.connectedComponents(odd.astype(np.uint8))
    touching = set(np.unique(labels[(far < .4 * s) & odd])) - {0}  # 전조등 빛은 차에서 조금 떨어져 비친다
    edge = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])))
    for n in touching:
        part = labels == n
        # 조각 끝까지 이어진 것은 그림자가 아니라 잔디·연석 같은 다른 바닥일 수 있어 바로 곁만
        keep |= part & (far < .2 * s) if n in edge else part
    soft = cv2.dilate((keep | b).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(s * .1),) * 2)).astype("f4")
    soft = cv2.GaussianBlur(soft, (0, 0), max(1.2, .03 * s))
    soft[:, [0, -1]] = 0  # 조각 끝은 반드시 1배(이웃 조각이 비치거나 네모 자국이 남지 않게)
    soft[[0, -1]] = 0
    ratio = np.clip(1 + (ratio - 1) * soft[..., None], .3, 3)
    after = cv2.GaussianBlur(img / ratio, (0, 0), 1) / ground
    deep = keep & ((light < .42) | (light > 2.4))  # 너무 어둡거나 하얗게 날아가 결이 남지 않은 곳
    rest = np.abs(after.mean(2) - 1)
    deep |= (rest > max(.22, 2 * float(np.percentile(rest[floor], 98)))) & (far < .1 * s + 2) & ~lines & ~b & (soft > .5)  # 오리다 남은 조각
    deep = cv2.morphologyEx(deep.astype(np.uint8), cv2.MORPH_OPEN, grow)  # 바닥의 결에서 생긴 티끌은 뺀다
    full = X1 - X0, Y1 - Y0
    ratio = cv2.resize(ratio, full, interpolation=cv2.INTER_LINEAR)
    ratio[:, [0, -1]] = 1
    ratio[[0, -1]] = 1
    deep = cv2.resize(cv2.dilate(deep, grow), full, interpolation=cv2.INTER_NEAREST)
    ground = cv2.resize(ground, full, interpolation=cv2.INTER_LINEAR)
    # 겹친 그림자·빛은 가까운 물체일수록 많이 가져간다
    pull = [np.exp(-cv2.distanceTransform((~shrink(m)).astype(np.uint8), cv2.DIST_L2, 5) / (.06 * s + 1)) + 1e-12 for m in bodies]
    total = sum(pull)
    shares = [cv2.resize(p / total, full, interpolation=cv2.INTER_LINEAR) for p in pull]
    return (int(X0), int(Y0), int(X1), int(Y1)), ratio, deep, ground, shares


def unlit(part, ratio, ground):
    """그림자·빛을 걷어 낸 바닥. 빛을 받아 하얗게 날아간 차선은 나누면 너무 어두워져, 더해진 만큼만 뺀다."""
    even = part / ratio
    less = ((ratio - 1) * ground).mean(2, keepdims=True)  # 색마다 따로 빼면 하얀 선이 푸르게 남는다
    over = (part / (ground * ratio)).mean(2, keepdims=True)
    # 빛을 받은 바닥보다도 밝은 곳 = 선. 하얗게 넘친 선은 그 차이가 작아 보이니 따로 본다
    bright = np.maximum(smooth(1.2, 1.5, over), smooth(225, 245, part.mean(2, keepdims=True)) * smooth(1.05, 1.15, over))
    return np.where(ratio.mean(2, keepdims=True) > 1, even + (np.maximum(even, part - less) - even) * bright, even)


def join_lines(plate, hole):
    """빈자리로 끊긴 차선 같은 선을 잇는다: 빈자리 양쪽에 같은 방향의 선이 있을 때만 그 사이를 양쪽 색으로 채운다."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats((hole > 0).astype(np.uint8))
    for n in range(1, count):
        x, y, w, h = stats[n, :4]
        pad = int(max(w, h) * .7) + 24
        x0, y0, x1, y1 = max(x - pad, 0), max(y - pad, 0), min(x + w + pad, plate.shape[1]), min(y + h + pad, plate.shape[0])
        roi, gap = plate[y0:y1, x0:x1].astype("f4"), labels[y0:y1, x0:x1] == n
        closed = hole[y0:y1, x0:x1] > 0
        gray = cv2.GaussianBlur(roi, (0, 0), 2) @ np.float32([.114, .587, .299])
        thick = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(min(max(w, h) * .3, 61), 9),) * 2)
        top = gray - cv2.morphologyEx(gray, cv2.MORPH_OPEN, thick)
        level = float(np.percentile(top[~closed], 75)) if (~closed).any() else 0
        line = ((top > max(min(14.0, .16 * float(np.median(gray)) + 3), 2.4 * level)) & ~closed).astype(np.uint8)
        # 결에서 생긴 부스러기는 빼고 길쭉한 덩어리만
        pieces, marks, sizes, _ = cv2.connectedComponentsWithStats(line)
        long_ = [m for m in range(1, pieces) if math.hypot(sizes[m, 2], sizes[m, 3]) > max(16, .12 * max(w, h))]
        line = np.isin(marks, long_).astype(np.uint8)
        found = cv2.HoughLinesP(line * 255, 1, np.pi / 720, 30, minLineLength=max(16, .12 * max(w, h)), maxLineGap=4)
        if found is None:
            continue
        # 선 덩어리마다 가장 잘 맞는 방향(두꺼운 선에서는 Hough보다 정확하다), 그다음 Hough가 찾은 것
        angles = []
        pieces, marks, sizes, _ = cv2.connectedComponentsWithStats(line)
        for m in sorted(range(1, pieces), key=lambda j: -sizes[j, 4])[:12]:
            py, px = np.where(marks == m)
            if len(px) < 40:
                continue
            values, vectors = np.linalg.eigh(np.cov(np.stack([px, py]).astype("f8")))
            if values[1] > 12 * max(values[0], .3):
                angles.append(math.degrees(math.atan2(vectors[1, 1], vectors[0, 1])) % 180)
        longest = sorted(found.reshape(-1, 4), key=lambda q: -math.hypot(q[2] - q[0], q[3] - q[1]))[:60]
        for ax, ay, bx, by in longest:
            turn = math.degrees(math.atan2(by - ay, bx - ax)) % 180
            if all(min(abs(turn - v), 180 - abs(turn - v)) > .7 for v in angles):
                angles.append(turn)
        grain = (roi - cv2.GaussianBlur(roi, (0, 0), 2)) * .6
        done = np.zeros(gap.shape, "f4")  # 먼저 이은(더 잘 맞는) 선 위에 다른 방향이 덧그리지 않게
        for turn in angles[:14]:
            _join(roi, gap, closed, line, turn, grain, done)
        plate[y0:y1, x0:x1] = np.clip(roi, 0, 255).astype(np.uint8)


def _line_end(pic, line, closed, x, at, way, reach):
    """기둥 x에서 빈자리 바로 바깥에 선이 있는지와 그 색. 바로 옆이 그림자에 흐려졌으면 두 칸 더 나가 본다."""
    first = None
    for step in range(3):
        near = at + way * step * reach
        rows = [y for y in range(near, near + way * reach, way) if 0 <= y < len(pic) and not closed[y, x]]
        if len(rows) < 8:
            break
        colour = np.median(pic[rows, x], axis=0)
        if line[rows, x].sum() >= .6 * len(rows):
            return True, colour
        first = colour if first is None else first
    return False, first


def _join(roi, gap, closed, line, turn, grain, done):
    """turn 방향의 선이 세로가 되게 돌려 놓고, 기둥마다 빈자리 위아래에 모두 선이 있으면 잇는다."""
    h, w = gap.shape
    side = int(math.hypot(h, w)) + 4
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), turn - 90, 1)
    matrix[:, 2] += side / 2 - w / 2, side / 2 - h / 2
    spin = lambda a, how: cv2.warpAffine(a, matrix, (side, side), flags=how)  # noqa: E731
    g, c, ln = (spin(a.astype(np.uint8), cv2.INTER_NEAREST) > 0 for a in (gap, closed, line))
    columns = np.where(g.any(0))[0]
    if not len(columns):
        return
    pic, reach = spin(roi, cv2.INTER_LINEAR), 22
    paint, mask = np.zeros_like(pic), np.zeros((side, side), "f4")
    ends = {}
    for x in columns:
        rows = np.where(g[:, x])[0]
        a, b = rows[0], rows[-1]
        ends[x] = a, b, *zip(*(_line_end(pic, ln, c, x, at, way, reach) for at, way in ((a - 3, -1), (b + 3, 1))))
    # 위아래에 모두 선이 있는 기둥이 씨앗. 그 옆 기둥(선의 흐린 가장자리)도 양 끝의 색 그대로 옮긴다
    seeds = [x for x, (_, _, on, _) in ends.items() if all(on)]
    for x in {x + d for x in seeds for d in range(-3, 4)}:
        if x not in ends:
            continue
        a, b, _, (top, low) = ends[x]
        if top is None or low is None or np.abs(top - low).max() > 90:
            continue
        mix = np.linspace(0, 1, b - a + 1, dtype="f4")[:, None]
        paint[a:b + 1, x] = top * (1 - mix) + low * mix
        mask[a:b + 1, x] = 1
    if not mask.any():
        return
    back = cv2.invertAffineTransform(matrix)
    away = lambda a: cv2.warpAffine(a, back, (w, h), flags=cv2.INTER_LINEAR)  # noqa: E731
    solid = away(mask)
    colour = away(paint) / np.maximum(solid, 1e-3)[..., None]
    alpha = (np.clip(solid * 1.5, 0, 1) * cv2.dilate(gap.astype(np.uint8), np.ones((3, 3), np.uint8)) * (1 - done))[..., None]
    done[:] = np.maximum(done, cv2.dilate(alpha[..., 0], np.ones((7, 7), np.uint8)))
    roi[:] = roi * (1 - alpha) + (colour + grain) * alpha


def _texture(roi, ok, mine, w, h, rng):
    """빈자리에 얹을 결. 바로 옆 바닥의 결을 옮겨 심고(잡음만 얹으면 매끈한 얼룩으로 보인다), 옆이 마땅찮으면 잡음으로."""
    weight = cv2.GaussianBlur(ok, (0, 0), 9)[..., None] + 1e-4
    detail = np.clip((roi - cv2.GaussianBlur(roi * ok[..., None], (0, 0), 9) / weight) * ok[..., None], -40, 40)
    H, W = mine.shape
    ys, xs = np.where(mine > 0)
    gx, gy = int(w * 1.1) + 6, int(h * 1.1) + 6
    done, out = np.zeros(mine.shape, bool), np.zeros_like(roi)
    shifts = [(0, gy), (0, -gy), (gx, 0), (-gx, 0), (gx, gy), (-gx, gy), (gx, -gy), (-gx, -gy)]
    scored = []
    for sx, sy in shifts:
        inside = (xs + sx >= 0) & (xs + sx < W) & (ys + sy >= 0) & (ys + sy < H)
        good = np.zeros(len(xs), bool)
        good[inside] = ok[ys[inside] + sy, xs[inside] + sx] > 0
        scored.append((good.mean(), sx, sy, good))
    for _, sx, sy, good in sorted(scored, key=lambda row: -row[0]):
        take = good & ~done[ys, xs]
        out[ys[take], xs[take]] = detail[ys[take] + sy, xs[take] + sx]
        done[ys[take], xs[take]] = True
    level = float(np.clip(np.std(detail[ok > 0]), 0, 14)) if (ok > 0).any() else 0.0
    grain = cv2.GaussianBlur(rng.normal(0, 1, mine.shape).astype("f4"), (0, 0), 1.1)
    noise = (grain / max(float(grain.std()), 1e-6) * level)[..., None]
    return np.where(done[..., None], out, noise)


CUT_MAX = 420  # 이보다 큰 조각은 줄여서 가른다. GrabCut이 큰 물체 하나에 6초, 작은 것 여럿이면 1분을 넘겼다


def cut_object(image, box):
    """상자 안의 물체를 오린다. (알파, 빈자리) — 둘 다 전체 크기 uint8. 바닥의 그림자·빛은 halo가 맡는다."""
    H, W = image.shape[:2]
    x0, y0, x1, y1 = box
    k = CUT_MAX / (max(x1 - x0, y1 - y0) * 2.1 + 32)  # _cut이 보는 조각의 크기
    if k >= .9:
        return _cut(image, box)
    pad = int(max(x1 - x0, y1 - y0) * .55) + 24
    X0, Y0, X1, Y1 = max(int(x0) - pad, 0), max(int(y0) - pad, 0), min(int(x1) + pad, W), min(int(y1) + pad, H)
    if X1 - X0 < 8 or Y1 - Y0 < 8:
        return _cut(image, box)
    small = cv2.resize(image[Y0:Y1, X0:X1], None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    out = []
    for part, full in zip(_cut(small, ((x0 - X0) * k, (y0 - Y0) * k, (x1 - X0) * k, (y1 - Y0) * k)), (255, 1)):
        smooth_ = cv2.GaussianBlur((part > 0).astype("f4"), (0, 0), .8)  # 키웠을 때 계단이 보이지 않게
        big = np.zeros((H, W), np.uint8)
        big[Y0:Y1, X0:X1] = (cv2.resize(smooth_, (X1 - X0, Y1 - Y0), interpolation=cv2.INTER_CUBIC) > .5) * np.uint8(full)
        out.append(big)
    return tuple(out)


def _cut(image, box):
    H, W = image.shape[:2]
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    pad = int(max(w, h) * .55) + 16
    X0, Y0, X1, Y1 = (int(v) for v in (max(x0 - pad, 0), max(y0 - pad, 0), min(x1 + pad, W), min(y1 + pad, H)))
    roi = image[Y0:Y1, X0:X1]
    rect = (max(int(x0) - X0, 1), max(int(y0) - Y0, 1), max(int(w), 2), max(int(h), 2))
    rect = (rect[0], rect[1], min(rect[2], roi.shape[1] - rect[0] - 1), min(rect[3], roi.shape[0] - rect[1] - 1))
    alpha, hole = np.zeros((H, W), np.uint8), np.zeros((H, W), np.uint8)
    if rect[2] < 2 or rect[3] < 2:
        return alpha, hole
    m = np.zeros(roi.shape[:2], np.uint8)
    try:
        # 난수 씨를 고정한다: 같은 그림·레시피면 시험 그림과 최종 영상의 오린 모양이 같아야 한다
        cv2.setRNGSeed(7)
        cv2.grabCut(roi, m, rect, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_RECT)
        m = ((m == 1) | (m == 3)).astype(np.uint8)
    except cv2.error:
        m[:] = 0
    if m.sum() < rect[2] * rect[3] * .12:  # 바닥과 색이 비슷해 못 가르면 상자 안쪽 타원으로
        m[:] = 0
        cv2.ellipse(m, ((rect[0] + rect[2] / 2, rect[1] + rect[3] / 2), (rect[2] * .92, rect[3] * .92), 0), 1, -1)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)))
    if count > 2:  # 가장 큰 덩어리와 그 1/6 이상만
        big = stats[1:, 4].max()
        m = np.isin(labels, [i for i in range(1, count) if stats[i, 4] >= big / 6]).astype(np.uint8)
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(m, contours, -1, 1, -1)  # 속이 빈 창문 등을 메운다
    body = cv2.dilate(m, np.ones((3, 3), np.uint8))
    alpha[Y0:Y1, X0:X1] = body * 255
    hole[Y0:Y1, X0:X1] = cv2.dilate(body, np.ones((7, 7), np.uint8))
    return alpha, hole
