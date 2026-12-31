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


def nearest(xs, ys, x, y):
    """점(x, y)마다 줄 (xs, ys)에서 가장 가까운 점의 번호."""
    best, index = np.full(x.shape, np.inf, "f4"), np.zeros(x.shape, np.int32)
    for i, (a, b) in enumerate(zip(xs, ys)):
        d = (x - a) ** 2 + (y - b) ** 2
        near = d < best
        best[near] = d[near]
        index[near] = i
    return index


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

    def lanes(self, x, y):
        """점들 → (길을 따라 잰 거리, 옆자리). 차선·가장자리는 옆자리가 어디나 같은 줄이다."""
        x, y = np.asarray(x, "f4"), np.asarray(y, "f4")
        index = nearest(self.o[:, 0], self.o[:, 1], x, y)
        dx, dy, t, w = x - self.o[index, 0], y - self.o[index, 1], self.t[index], self.o[index, 2]
        u = self.u[index] + (dx * t[..., 0] + dy * t[..., 1]) / w
        x0, y0, w, a = self.at(u)  # 너비와 방향은 표본점이 아니라 그 자리의 것으로(표본점마다 톱니가 생기지 않게)
        return u, (-(x - x0) * np.sin(a) + (y - y0) * np.cos(a)) / w

    def places(self, u, v):
        """lanes의 거꾸로: (거리, 옆자리) → 화면의 (x, y)."""
        x, y, w, a = self.at(u)
        return x - np.sin(a) * v * w, y + np.cos(a) * v * w

    def lane_field(self, width, height, step):
        """칸마다 (거리, 옆자리). 멀리서는 옆자리 대신 길까지의 거리."""
        field = self.field(width, height, step)
        return field[..., 0], field[..., 1]

    def lane(self, it):
        """물체가 선 (거리, 옆자리, 거기서 길 반너비 px)."""
        at, side = self.project(*it["center"])
        return at, side, self.at(at)[2]

    @property
    def span(self):
        return self.length

    def _nearest(self, width, height, step):
        """칸마다 가장 가까운 길 위의 점: (번호, 그 점에서 잰 dx, dy, 거리²)."""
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
        return index, xx - self.o[index, 0], yy - self.o[index, 1], best

    def stream_field(self, width, height, step=FIELD_STEP):
        """칸마다 [길을 따라 잰 거리(px), V, 접선 x, 접선 y]. 관 속처럼 너비가 바뀌어도 빠르기가 같아야 하는 것에 쓴다."""
        index, dx, dy, _ = self._nearest(width, height, step)
        t, w = self.t[index], self.o[index, 2]
        along = np.r_[0, np.cumsum(np.linalg.norm(np.diff(self.o[:, :2], axis=0), axis=1))]
        u = along[index] + np.clip(dx * t[..., 0] + dy * t[..., 1], -1.5 * w, 1.5 * w)
        return np.dstack([u, (-dx * t[..., 1] + dy * t[..., 0]) / w, t]).astype("f4"), float(along[-1])

    def field(self, width, height, step=FIELD_STEP):
        """칸마다 [U, V, 방향, 길까지 거리(반너비 배수)]. 멀리서는 V 대신 거리를 넣어 엉뚱한 곳에 물이 생기지 않게 한다."""
        index, dx, dy, best = self._nearest(width, height, step)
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


# ---- 앞 그림과 뒤 그림
SAME = 18  # 두 그림의 색이 이보다 다르면(0~255) 바뀐 곳
GROW, FILL = 48, .04  # 레시피의 자리보다 이만큼(px)까지는 바뀐 곳을 따라 넓힌다 · 이보다 작은(그림 비율) 구멍은 메운다


def match_tone(front, after):
    """뒤 그림 전체가 조금 밝거나 어둡게 그려졌으면 앞 그림에 맞춘다: 안 바뀐 곳의 색 차이(가운데값)만큼만, 아주 크면 손대지 않는다."""
    gap = front[::4, ::4].astype("f4") - after[::4, ::4]
    still = np.abs(gap).max(2) < 32
    if still.mean() < .2:
        return after
    shift = np.median(gap[still], axis=0)
    if np.abs(shift).max() < 1.5 or np.abs(shift).max() > 24:
        return after
    return np.clip(after + shift, 0, 255).astype(np.uint8)


def changed(front, after):
    """두 그림이 실제로 다른 곳(0·1). 점 잡음은 버리고 안쪽의 작은 구멍은 메운다."""
    h, w = front.shape[:2]
    size = (w // 2, h // 2)
    a, b = (cv2.GaussianBlur(cv2.resize(m, size, interpolation=cv2.INTER_AREA), (0, 0), 1.5).astype("f4") for m in (front, after))
    out = (np.abs(a - b).max(2) > SAME).astype(np.uint8)
    out = cv2.morphologyEx(out, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    out = cv2.morphologyEx(out, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    for value, limit in ((1, .0003), (0, FILL)):  # 작은 얼룩은 지우고, 작은 구멍은 메운다
        count, labels, stats, _ = cv2.connectedComponentsWithStats((out == value).astype(np.uint8), connectivity=4)
        small = np.r_[False, stats[1:, cv2.CC_STAT_AREA] < limit * out.size]
        out[small[labels]] = 1 - value
    return cv2.resize(out, (w, h), interpolation=cv2.INTER_NEAREST)


def reveal_mask(canvas, after, effect):
    """뒤 그림을 보일 자리(0~1). 레시피의 자리는 눈대중이라 가위로 쓰지 않는다: 조금 넓힌 자리 안에서 실제로 바뀐 곳만 골라,
    물체가 polygon에 잘려 토막 나지 않고 바뀌지 않은 바탕은 앞 그림 그대로 남는다."""
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))
    out = cv2.GaussianBlur(cv2.dilate(changed(canvas.image, after), disc).astype("f4"), (0, 0), 4)
    if "polygon" in effect or "box" in effect:
        place = (_part(canvas, {k: effect[k] for k in ("polygon", "box") if k in effect}, .3) > .5).astype(np.uint8)
        wide = cv2.dilate(place, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * GROW + 1,) * 2))
        out *= cv2.GaussianBlur(wide.astype("f4"), (0, 0), 14)
    for item in effect.get("behind", ()):
        out *= 1 - _part(canvas, item, 2.0)
    return out


def recipe_path(canvas, points):
    return Path([(*canvas.pt(p), max(canvas.dx(p[2]) / 2, 1.0)) for p in points])


def vanishing(image, path):
    """원근이 있는 곧은 길의 선(차선·연석·난간)이 모이는 점. 길의 좁은 끝 너머에서 찾고, 뚜렷하지 않으면 None."""
    k = .5
    gray = cv2.cvtColor(cv2.resize(image, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    found = cv2.createLineSegmentDetector().detect(gray)[0]
    if found is None:
        return None
    lines = found.reshape(-1, 4) / k
    size = np.hypot(lines[:, 2] - lines[:, 0], lines[:, 3] - lines[:, 1])
    keep = np.argsort(-size)[:160]
    lines, size = lines[keep], size[keep]
    mid = (lines[:, :2] + lines[:, 2:]) / 2
    far, near = (path.o[n, :2] for n in ((0, -1) if path.o[0, 2] < path.o[-1, 2] else (-1, 0)))
    long_ = float(np.hypot(*(near - far)))
    axis = (near - far) / long_
    along, side = (mid - far) @ axis, np.abs((mid - far) @ [-axis[1], axis[0]])
    way = (lines[:, 2:] - lines[:, :2]) / size[:, None]
    # 길 둘레에서 길 쪽으로 뻗은 선만(차의 가로선·지평선은 빼고)
    use = (size > 30) & (along > 0) & (side < .3 * long_ + .7 * along) & (np.abs(way @ axis) > .34)
    mid, way, size = mid[use], way[use], np.minimum(size[use], .3 * long_)
    if len(mid) < 3:
        return None
    a, b = np.triu_indices(len(mid), 1)
    cross = way[a, 0] * way[b, 1] - way[a, 1] * way[b, 0]
    a, b, cross = (m[np.abs(cross) > .12] for m in (a, b, cross))
    gap = mid[b] - mid[a]
    spots = mid[a] + way[a] * ((gap[:, 0] * way[b, 1] - gap[:, 1] * way[b, 0]) / cross)[:, None]
    ahead, aside = (spots - far) @ axis, np.abs((spots - far) @ [-axis[1], axis[0]])
    spots = spots[(ahead < .12 * long_) & (ahead > -.6 * long_) & (aside < .15 * long_)][:6000]
    best, score, turns = None, 0, np.degrees(np.arctan2(way[:, 1], way[:, 0]))
    for spot in spots:
        to = mid - spot
        off = np.abs(to[:, 0] * way[:, 1] - to[:, 1] * way[:, 0]) / np.maximum(np.hypot(*to.T), 1)
        mine = off < .02
        lean = turns[mine] % 180
        lean = np.abs((lean[:, None] - lean[None] + 90) % 180 - 90) if mine.sum() < 60 else np.float32([[90]])
        total = float(size[mine].sum())
        if total > score and lean.max() > 12:  # 서로 다른 방향의 선이 함께 가리켜야 점이다
            best, score = mine, total
    if best is None or score < .5 * long_:
        return None
    # 그 점을 가리킨 선들로 다시 잰다
    normal = np.stack([-way[best][:, 1], way[best][:, 0]], 1) * size[best][:, None]
    return np.linalg.lstsq(normal, (normal * mid[best]).sum(1), rcond=None)[0]


def travel_path(canvas, points):
    """물체를 옮길 길. 레시피의 너비는 눈대중이라 원근과 어긋난다: 차의 크기와 빠르기가 따로 놀고, 도로와 풀밭을 가르는 옆자리(V)도 틀어진다.
    곧고 한쪽으로 좁아지는 길이면 그림의 차선·연석이 모이는 점을 찾아(없으면 적은 너비를 곧게 맞춰) 너비가 거기까지의 거리에 비례하게
    고치고, 화면 밖까지 이어 차가 나가면서도 같은 비율로 커지고 작아지게 한다. 굽은 길과 너비가 고른 길(위에서 본 도로)은 그대로."""
    path = recipe_path(canvas, points)
    o = path.o
    chord = o[-1, :2] - o[0, :2]
    long_ = float(np.hypot(*chord))
    bend = np.abs((o[:, :2] - o[0, :2]) @ [-chord[1], chord[0]]).max() / max(long_, 1)
    if long_ < 40 or bend > .04 * long_ or o[:, 2].max() < 1.4 * o[:, 2].min():
        return path
    if o[0, 2] > o[-1, 2]:  # 언제나 먼 쪽에서 가까운 쪽으로 잰다
        o = o[::-1]
    axis = (o[-1, :2] - o[0, :2]) / long_
    along = (o[:, :2] - o[0, :2]) @ axis
    point = vanishing(canvas.image, path)
    if point is None:
        slope, base = np.polyfit(along, o[:, 2], 1)
        start = -base / slope if slope > 1e-4 else -1e9
        if not -3 * long_ < start < .1 * long_:
            return path
        point = o[0, :2] + axis * min(start, -.02 * long_)
    middle = o[len(o) // 2:, :2].mean(0)  # 가까운 쪽이 눈대중에 덜 흔들린다
    axis = (middle - point) / max(float(np.hypot(*(middle - point))), 1)
    away = (o[:, :2] - point) @ axis
    rate = float(np.median((o[:, 2] / np.maximum(away, 1))[away > .3 * away.max()]))
    lo, hi = max(.6 * away.min(), .04 * away.max()), 1.5 * away.max()
    spots = [(*(point + axis * s), rate * s) for s in np.geomspace(lo, hi, 12)]
    return Path(spots if path.o[0, 2] < path.o[-1, 2] else spots[::-1])


def to_byte(mask):
    return (np.clip(mask, 0, 1) * 255 + .5).astype(np.uint8)


# ---- 물체 오리기
def fill_holes(image, hole, road=None, beyond=None):
    """빈자리를 둘레의 평균색으로 채우고 결(잡음)을 얹는다. inpaint는 번진 자국이 보여 쓰지 않는다.
    road(0~1)를 주면, 도로에 닿은 빈자리는 도로로 확인된 곳의 색과 결만 쓴다(보도 블록이 도로에 옮겨 심기지 않게).
    연석에 걸친 빈자리는 도로와 도로 밖(beyond)으로 나눠, 도로 밖은 도로가 아닌 곳의 색으로 메운다."""
    solid = (hole > 0).astype(np.uint8)
    if not solid.any():
        return image.copy()
    f = image.astype("f4")
    count, labels, stats, _ = cv2.connectedComponentsWithStats(solid)
    if beyond is not None:
        outside = (solid > 0) & beyond
        for i in range(1, count):
            mine = labels == i
            both = mine & outside, mine & ~outside
            # 가장자리의 가는 띠는 나누지 않는다. 큰 차 옆의 풀밭 조각은 몫이 작아도 도로색으로 메우면 길이 불룩해 보인다
            if min(m.sum() for m in both) > .03 * mine.sum() or min(cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 3).max() for m in both) > 8:
                x, y, w, h = cv2.boundingRect(both[0].astype(np.uint8))
                labels[both[0]] = count
                stats[i, :4] = cv2.boundingRect(both[1].astype(np.uint8))
                stats, count = np.vstack([stats, [x, y, w, h, both[0].sum()]]), count + 1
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
        paved, beside = None, False
        if road is not None:
            where = road[y0:y1, x0:x1]
            beside = beyond is not None and beyond[y0:y1, x0:x1][mine > 0].mean() > .5  # 도로 밖 조각
            paved = (where < .1 if beside else where > .9) & (cv2.dilate(here, np.ones((7, 7), np.uint8)) == 0)
        if paved is not None and (ring & paved).sum() > max(40, .3 * ring.sum()):
            ring = ring & paved
        else:
            paved = None
        mid = np.median(calm[ring], axis=0)
        spread = max(12.0, 3 * float(np.median(np.abs(calm[ring] - mid))))
        ok = ((np.abs(calm - mid).max(axis=2) < spread * 1.6) & (cv2.dilate(here, np.ones((7, 7), np.uint8)) == 0)).astype("f4")
        if paved is not None:
            ok *= paved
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
        if beyond is not None and not beside:  # 도로 조각의 가장자리 번짐이 연석·보도를 도로색으로 덮지 않게
            soft[beyond[y0:y1, x0:x1] & (here == 0)] = 0
        out[y0:y1, x0:x1] = out[y0:y1, x0:x1] * (1 - soft) + fill * soft
    return np.clip(out, 0, 255).astype(np.uint8)


def _spread(value, weight, sigma):
    """weight가 있는 곳의 값을 둘레로 번지게 한 평균(정규화한 흐림)."""
    value, size = value * weight[..., None], weight.shape[::-1]
    step = min(int(sigma / 5), min(size) // 8)  # 넓게 흐릴 때는 줄여서: 결과는 같고 몇십 배 빠르다
    if step > 1:
        small = size[0] // step, size[1] // step
        value, weight = (cv2.resize(m, small, interpolation=cv2.INTER_AREA) for m in (value, weight))
        sigma /= step
    out = [cv2.GaussianBlur(m, (0, 0), sigma) for m in (value, weight)]
    if step > 1:
        out = [cv2.resize(m, size, interpolation=cv2.INTER_LINEAR) for m in out]
    return out[0], out[1][..., None]


def _smear(value, weight, sigmas):
    num, den = 0, 0
    for sigma, part in zip(sigmas, (1., .01, .0001)):
        n, d = _spread(value, weight, sigma)
        num, den = num + part * n, den + part * d
    return num / (den + 1e-9)


def level(depth, body):
    """떠난 물체의 깊이를 둘레의 바닥 깊이로 고른다. 두면 카메라가 다가갈 때 빈 도로가 물체 모양으로 볼록하고, 그 위를 지나는 차가 휜다."""
    size = depth.shape[1], depth.shape[0]
    gone = cv2.resize((body > 0).astype(np.uint8), size, interpolation=cv2.INTER_AREA)
    gone = cv2.dilate(gone, np.ones((9, 9), np.uint8))  # 깊이는 물체보다 조금 넓게 번져 있다
    if not gone.any() or gone.all():
        return depth
    # 같은 높이의 바닥은 깊이가 비슷하니 옆에서 먼저 가져온다
    fill, seen = np.zeros_like(depth), np.zeros_like(depth)
    for wide, tall, part in ((4, 1, 1.), (16, 2, .02), (64, 8, .0004), (max(size), max(size), 1e-7)):
        fill += part * cv2.GaussianBlur(depth * (1 - gone), (0, 0), sigmaX=wide, sigmaY=tall)
        seen += part * cv2.GaussianBlur((1 - gone).astype("f4"), (0, 0), sigmaX=wide, sigmaY=tall)
    soft = cv2.GaussianBlur(gone.astype("f4"), (0, 0), 1)
    fill = np.where(gone > 0, fill / np.maximum(seen, 1e-12), depth)
    return (cv2.GaussianBlur(fill, (0, 0), 2) * soft + fill * (1 - soft)).astype("f4")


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


def turn(dx, dy, angle):
    """화면의 (dx, dy) → 가는 방향으로 본 (앞뒤, 옆)."""
    cos, sin = math.cos(angle), math.sin(angle)
    return dx * cos + dy * sin, -dx * sin + dy * cos


class Road:
    """물체들이 지나는 길의 바닥. 빛·그림자는 여기로 확인된 곳에서만 지우고 옮긴다(보도·나무·연석은 건드리지 않는다)."""
    STEP = 4

    def __init__(self, image, path, items, body, trust=None):
        """trust: 그림에서 찾은 길이면 그림의 도로와 맞는 구간(거리), 적힌 길이면 None. 그 밖에서는 길이 밭으로 나가기도 해, 거기 색을 도로색으로 배우지 않는다."""
        self.path, self.trust, self.traced = path, trust, trust is not None
        self.shape = image.shape[1], image.shape[0]
        H, W = image.shape[:2]
        u, v = path.lane_field(W, H, self.STEP)
        self.small = u.shape[1], u.shape[0]
        side = cv2.GaussianBlur(v, (0, 0), 3)
        self.lean = np.degrees(np.arctan2(np.gradient(side, axis=1), -np.gradient(side, axis=0)))
        calm = self._calm(image)
        free = cv2.resize(cv2.dilate((body > 0).astype(np.uint8), np.ones((9, 9), np.uint8)), self.small, interpolation=cv2.INTER_NEAREST) == 0
        band = np.zeros(u.shape, bool)
        for it in items:
            _, side, wide = path.lane(it)
            band |= np.abs(v - side) < it["across"] / wide
        self.band = band
        self.body = max((4 * it["ahead"] * it["across"] for it in items), default=0) / self.STEP ** 2  # 가장 큰 물체의 넓이
        use = band & free & (u > -.5) & (u < path.span + .5)
        lo, hi = trust or (-math.inf, math.inf)
        sure = (u > lo) & (u < hi)
        if (use & sure).sum() < 40:
            sure[:] = True
        use &= sure
        self.color = None
        if use.sum() < 40:
            return
        # 길을 따라가며 가장 흔한 색: 차선·그림자·전조등은 적어서 가운데 값에 끼어들지 못한다
        spots, colors = [], []
        us, px = u[use], calm[use]
        for at in np.arange(us.min(), us.max() + .5, .5):
            near = np.abs(us - at) < 1.2
            if near.sum() >= 40:
                spots.append(at)
                colors.append(np.median(px[near], axis=0))
        if not spots:
            spots, colors = [0.0], [np.median(px, axis=0)]
        colors = np.float32(colors)
        self.color = np.dstack([np.interp(u, spots, colors[:, j]) for j in range(3)]).astype("f4") + 1
        # 빛·그림자에 가려 색으로 알 수 없는 곳은, 같은 옆자리(V)의 앞뒤가 도로였는지로 짐작한다. 연석은 길과 나란하다
        clear, near = free & sure, free & sure
        driven = np.full(150, .5, "f4")  # 옆자리(V)마다의 짐작: 차가 서 있는 줄은 도로다
        yy, xx = np.mgrid[0:u.shape[0], 0:u.shape[1]].astype("f4") * self.STEP
        for it in items:
            dx, dy = xx - it["center"][0], yy - it["center"][1]
            along, side = (np.abs(m) for m in turn(dx, dy, it["angle"]))
            clear &= ~((along < it["ahead"] + 3 * it["across"]) & (side < 1.6 * it["across"]))
            near &= ~((along < it["ahead"] + .7 * it["across"]) & (side < 1.2 * it["across"]))
            _, middle, wide = path.lane(it)
            wide = .8 * it["across"] / wide
            driven[max(int((middle - wide + 3) * 25), 0):max(int((middle + wide + 3) * 25) + 1, 0)] = 1
        # 그늘진 도로도 도로다(색조는 같고 어둡기만 하다)
        ratio = calm / self.color
        level = ratio.mean(2)
        shaded = (level > .4) & (level < 1) & (np.abs(ratio - level[..., None]).max(2) < .1 * level)
        same = self._with_lines(self.alike(calm, self.color) | shaded | ~free, calm) & free
        rows = np.clip(((u - u.min()) * 4).astype(int), 0, 799)
        cols = np.clip(((v + 3) * 25).astype(int), 0, 149)
        size = (int(rows.max()) + 1, 150)
        # 한 줄에 차가 잇달아 있으면 멀찍이 비켜선 곳이 하나도 없다. 그런 줄은 차 바로 옆까지, 그것도 없으면 driven으로 안다
        total, good = (sum(part * np.bincount((rows * 150 + cols)[pick & seen], minlength=size[0] * 150) for pick, part in ((clear, 1), (near, .02)))
                       .reshape(size).astype("f4") for seen in (np.ones(same.shape, bool), same))
        reach = 4 * 2.5 * float(np.median([2 * it["ahead"] / path.lane(it)[2] for it in items]))
        blur = lambda a: cv2.GaussianBlur(a, (0, 0), sigmaX=.8, sigmaY=max(reach, 1))  # noqa: E731
        good, every = blur(good) + 2e-4 * driven, blur(total) + 2e-4
        if self.traced:  # 그림에서 잰 길은 옆자리를 믿을 수 있다. 가까이에 본 곳이 없으면 멀리서라도 본 것으로 안다
            seen = [np.bincount(cols[(clear | near) & m], minlength=150) for m in (same, np.ones(same.shape, bool))]
            some = seen[1] > 0
            good, every = good + 2e-3 * some * seen[0] / np.maximum(seen[1], 1), every + 2e-3 * some
        chance = good / every
        # 양옆이 도로인 좁은 줄은 차선이다. 도로 밖으로 두면 차에 가렸던 자리가 연석·잔디 색으로 메워진다
        chance = cv2.morphologyEx(chance.astype("f4"), cv2.MORPH_CLOSE, np.ones((1, 7), np.uint8))
        chance = chance[rows, cols].astype("f4")
        if self.traced:
            # 가려서 길을 조금 틀리게 쟀으면 옆자리의 짐작도 틀린다. 눈에 보이는 도로(그늘까지)는 도로와 이어져 있으면 그대로 믿는다
            seen = self._with_lines(same | free & (level > .3) & (level < 1) & (np.abs(ratio - level[..., None]).max(2) < .1 * level), calm) & free & (np.abs(v) < 1.2)
            _, marks = cv2.connectedComponents(seen.astype(np.uint8), connectivity=4)
            solid = np.unique(marks[seen & (chance > .9) & (np.abs(v) < .8)])
            chance = np.where(np.isin(marks, solid[solid > 0]), np.maximum(chance, .9), chance)
        self.chance = cv2.GaussianBlur(chance, (0, 0), 1)

    def way(self, x, y):
        """그 자리에서 길이 뻗은 방향(도): 같은 옆자리(V)를 따라가는 쪽. 멀리서 모이는 차선은 자리마다 방향이 다르다."""
        i, j = (int(np.clip(v / self.STEP, 1, n - 2)) for v, n in ((y, self.small[1]), (x, self.small[0])))
        return float(self.lean[i, j])

    def _calm(self, image):
        return cv2.GaussianBlur(cv2.resize(image, self.small, interpolation=cv2.INTER_AREA).astype("f4"), (0, 0), 1)

    def _with_lines(self, solid, calm):
        """도로 사이에 낀 하얗거나 노란 선도 도로로 친다(잎·보도 틈은 색으로 걸러진다)."""
        blue, green, red = (calm[..., j] / self.color[..., j] for j in range(3))
        line = (red + green > 2) & (red > green - .08) & (green > blue - .08)
        return (solid > 0) | (cv2.morphologyEx(solid.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8)) > 0) & line

    @staticmethod
    def alike(value, ground, light=.16, tint=.13):
        """바닥색과 같은 색인가: 밝기와 색조를 따로 본다."""
        ratio = value / ground
        level = ratio.mean(2)
        return (np.abs(level - 1) < light) & (np.abs(ratio - level[..., None]).max(2) < tint * np.maximum(level, .3))

    def beyond(self):
        """앞뒤로 보아 도로가 아닌 곳(원래 크기). 물체에 가려진 자리까지 짐작한다."""
        return cv2.resize(self.chance, self.shape, interpolation=cv2.INTER_LINEAR) < .35

    def _surface(self, image, ground, unknown, gap, both):
        """도로 바닥인 곳(그늘진 곳과, 양옆이 도로인 하얗거나 노란 줄까지. 도로는 가장자리 선 바깥 갓길까지다)."""
        image, ground = cv2.GaussianBlur(image, (0, 0), 1.5).astype("f4"), np.maximum(ground, 1)
        ratio = image / ground
        level = ratio.mean(2)
        floor = self.alike(image, ground) | (level > .4) & (level < 1) & (np.abs(ratio - level[..., None]).max(2) < .1 * level)
        blue, green, red = (ratio[..., j] for j in range(3))
        paint = (red + green > 2) & (red > green - .08) & (green > blue - .08)
        return floor | (cv2.morphologyEx((floor | unknown).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((_odd(gap) if both else 1, _odd(gap)), np.uint8)) > 0) & paint

    def mend(self, beyond, plate, hole):
        """물체에 가린 도로 끝을 빈자리 앞뒤에서 본 도로 끝에 맞춰 잇는다(beyond를 고친다). 가려서 길을 몇 px 틀리게 재면 거기서 도로가 불룩하거나 패인다."""
        color = cv2.resize(self.color, self.shape, interpolation=cv2.INTER_LINEAR)
        for mine, _ in _holes(hole):
            view = _Straight(self.path, mine, hole)
            if view.empty:
                continue
            out = float(np.mean((view.u < self.trust[0]) | (view.u > self.trust[1])))
            if out > .02:
                # 차 너머에서 길을 못 쟀으면 옆자리를 믿을 수 없다: 빈자리 둘레를 돌며 도로가 끝나고 시작하는 두 자리를 곧게 이어 가른다
                x, y, w, h = cv2.boundingRect(mine)
                pad = int(.2 * max(w, h)) + 20
                y0, x0 = max(y - pad, 0), max(x - pad, 0)
                cut = np.s_[y0:y + h + pad, x0:x + w + pad]
                floor = self._surface(plate[cut], color[cut], hole[cut] > 0, .12 * max(w, h), True)
                rim = cv2.dilate(mine[cut], cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
                around = max(cv2.findContours(rim, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=len)[:, 0]
                road = floor[around[:, 1], around[:, 0]].astype("f4")
                n = _odd(.03 * len(road), 5)
                road = np.convolve(np.r_[road[-n:], road, road[:n]], np.ones(n) / n, "same")[n:-n] > .5  # 얼룩 하나에 갈리지 않게
                turns = np.flatnonzero(road != np.roll(road, 1))
                if len(turns) == 2:
                    a, b = turns
                    outside = np.zeros(rim.shape, np.uint8)
                    cv2.fillPoly(outside, [around[a:b] if not road[a] else np.r_[around[b:], around[:a]]], 1)
                    beyond[cut] = np.where(mine[cut] > 0, outside > 0, beyond[cut])
                continue
            floor = self._surface(view.flat(plate), view.flat(color), view.closed, .16 * view.px, False)
            for side in (-1, 1):
                edge, reach = view.column(side), max(.3 * view.px, 6)
                a, b = int(max(round(edge - reach), 0)), int(min(round(edge + reach) + 1, view.size[0]))
                if b - a < 8 or not view.gap[:, a:b].any():
                    continue
                part, shut = floor[:, a:b][:, ::side], view.closed[:, a:b]
                wide = part.shape[1]
                # 안쪽이 도로이고 바깥이 아니게 가장 잘 가르는 자리
                inside = np.c_[np.zeros(len(part)), np.cumsum(part, 1)]
                score = inside + (wide - np.arange(wide + 1)) - (inside[:, -1:] - inside)
                cut = score.argmax(1)
                good = ~shut.any(1) & (score.max(1) > .9 * wide) & (cut > 2) & (cut < wide - 2)
                at = a + cut if side > 0 else b - cut
                rows = np.flatnonzero(view.gap[:, a:b].any(1))
                ends = []
                for some in (np.flatnonzero(good & (np.arange(len(good)) < rows[0]))[-50:], np.flatnonzero(good & (np.arange(len(good)) > rows[-1]))[:50]):
                    if len(some) >= 12:
                        k, c = np.polyfit(some, at[some], 1)
                        ends.append((some[-1] if some[-1] < rows[0] else some[0], k, c))
                if len(ends) < 2:
                    continue
                (r0, k0, c0), (r1, k1, c1) = ends
                line = _curve(r0, k0 * r0 + c0, k0, r1, k1 * r1 + c1, k1, np.arange(view.size[1]))
                off = ((np.arange(view.size[0])[None] - line[:, None]) * side > 0).astype("f4")
                fixed = view.back(off) > .5
                pick = (np.abs(view.v - side) < .45) & (mine[view.ys, view.xs] > 0)
                beyond[view.ys[pick], view.xs[pick]] = fixed[pick]

    def likely(self):
        """앞뒤로 보아 도로인 곳(원래 크기)."""
        return cv2.resize(self.chance, self.shape, interpolation=cv2.INTER_LINEAR) > .75

    def _unpaint(self, image, alpha):
        """물체에 붙어 함께 오려진 차선 조각을 떼어 낸다: 도로 위에서 길 방향으로 뻗은, 도로보다 밝고 가는 조각."""
        ys, xs = np.where(alpha)
        if not len(xs):
            return alpha
        cut = np.s_[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        solid = np.pad((alpha[cut] > 0).astype(np.uint8), 1)
        size = math.sqrt(solid.sum())
        core = cv2.morphologyEx(solid, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(.16 * size),) * 2))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(((solid > 0) & (core == 0)).astype(np.uint8)[1:-1, 1:-1])
        out = alpha
        for n in range(1, count):
            if stats[n, 4] < 20 or math.hypot(stats[n, 2], stats[n, 3]) < .22 * size:
                continue
            py, px = np.where(labels == n)
            values, vectors = np.linalg.eigh(np.cov(np.stack([px, py]).astype("f8")))
            if values[1] < 9 * max(values[0], .3):
                continue
            x, y = xs.min() + px, ys.min() + py
            lean = abs(math.degrees(math.atan2(vectors[1, 1], vectors[0, 1])) - self.way(x.mean(), y.mean())) % 180
            i, j = (np.clip(v / self.STEP, 0, m - 1).astype(int) for v, m in ((y, self.small[1]), (x, self.small[0])))
            tone = np.median(image[y, x] / np.maximum(self.color[i, j], 1), axis=0)
            if min(lean, 180 - lean) < WAY and np.median(self.chance[i, j]) > .55 and tone.max() > 1.25:
                out = alpha.copy() if out is alpha else out
                out[y, x] = 0
        # 많이 떼어졌으면 차선이 아니라 물체다(길 방향으로 놓인 파이프·막대·빛줄기)
        return out if (out > 0).sum() >= .5 * len(xs) else alpha

    def trim(self, image, alpha):
        """물체에 딸려 온 차선 조각과 보도·연석·잔디(길 밖이면서 바로 옆의 길 밖 바닥과 색이 같은 곳)를 떼어 낸다."""
        self.scraps = np.zeros(alpha.shape, np.uint8)
        if self.color is None:
            return alpha
        alpha = self._unpaint(image, alpha)
        calm = self._calm(image)
        mine = cv2.resize(alpha, self.small, interpolation=cv2.INTER_AREA) > 100
        off = self.chance < .35
        around = off & (cv2.dilate(mine.astype(np.uint8), np.ones((5, 5), np.uint8)) == 0)
        if not (mine & off).any() or around.sum() < 20:
            return alpha
        size = max(2.0, .1 * math.sqrt(mine.sum()))
        same = mine & off & self.alike(calm, _smear(calm, around.astype("f4"), (size, 3 * size, 9 * size)) + 1, .22, .16)
        same = cv2.morphologyEx(same.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        if not 0 < same.sum() < .35 * mine.sum():  # 많이 잘려 나가면 물체의 색이 바닥과 비슷한 것이다
            return alpha
        kept = ((alpha > 0) & (cv2.resize(same.astype("f4"), self.shape, interpolation=cv2.INTER_LINEAR) < .5)).astype(np.uint8)
        kept = cv2.morphologyEx(kept, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(size * 2),) * 2))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(kept)
        if count < 2:
            return alpha
        fit = alpha * (labels == 1 + stats[1:, 4].argmax())
        # 떼어 내다 떨어진 바퀴 같은 조각은 떠난 자리에 남지 않게 메운다
        rest = (alpha > 0) & (fit == 0) & (cv2.resize(same.astype("f4"), self.shape, interpolation=cv2.INTER_LINEAR) < .5)
        self.scraps = cv2.dilate(rest.astype(np.uint8), np.ones((7, 7), np.uint8))
        return fit

    def mask(self, plate, hole):
        """빛·그림자를 걷어 낸 그림에서 바닥으로 확인된 곳 0~1(원래 크기). 차선은 안에 넣고 가장자리는 안쪽으로 흐린다."""
        calm = self._calm(plate)
        gap = cv2.resize((hole > 0).astype(np.uint8), self.small, interpolation=cv2.INTER_NEAREST) > 0
        same = self.alike(calm, self.color) & ~gap
        if (same & self.band).sum() > 40:  # 길 옆으로 가며 밝기가 조금씩 달라지는 것까지 따라간다
            size = max(self.small) * .03
            same = self.alike(calm, _smear(calm, same.astype("f4"), (size, 4 * size, 16 * size)) + 1) & ~gap
        kernel = lambda n: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n))  # noqa: E731
        solid = cv2.morphologyEx(same.astype(np.uint8), cv2.MORPH_OPEN, kernel(3))
        solid |= (gap & self.band & (self.chance > .5)).astype(np.uint8)  # 차가 연석을 물고 있던 자리는 도로가 아니다
        solid = self._with_lines(solid, calm).astype(np.uint8)
        solid = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, kernel(3))
        count, labels = cv2.connectedComponents(solid)
        on = [n for n in set(np.unique(labels[self.band])) - {0}]
        solid = np.isin(labels, on).astype(np.uint8)
        # 도로 안의 작은 구멍(그림자 끝에서 빛깔이 조금 어긋난 곳)은 도로다. 두면 지나가는 차의 그림자가 거기서 이가 빠진다
        count, labels, stats, _ = cv2.connectedComponentsWithStats(1 - solid)
        solid |= np.isin(labels, [n for n in range(1, count) if stats[n, 4] < .05 * self.body and self.chance[labels == n].min() > .9]).astype(np.uint8)
        edge = np.pad(solid, 1, mode="edge")  # 화면 끝은 가장자리로 치지 않는다
        inner = cv2.erode(edge, kernel(5))[1:-1, 1:-1].astype("f4")
        return np.clip(cv2.resize(cv2.GaussianBlur(inner, (0, 0), .8), self.shape, interpolation=cv2.INTER_LINEAR), 0, 1)


def _stripe(bright, angle, long_, thick):
    """angle(도) 방향으로 long_ 넘게 곧게 이어지고 thick(차선)보다 굵은 밝은 곳."""
    size, step = bright.shape[::-1], 4
    small = cv2.resize(bright.astype(np.uint8) * 255, (max(size[0] // step, 1), max(size[1] // step, 1)), interpolation=cv2.INTER_AREA)
    small = cv2.morphologyEx((small > 127).astype(np.uint8), cv2.MORPH_OPEN, np.ones((max(round(thick / step), 1),) * 2, np.uint8))
    n = _odd(long_ / step, 9)
    out, mid = np.zeros_like(small), n // 2
    for a in np.radians(angle + np.arange(-9, 10, 3)):  # 레시피의 길 너비가 원근과 조금 달라도 찾게
        line = np.zeros((n, n), np.uint8)
        dx, dy = mid * math.cos(a), mid * math.sin(a)
        cv2.line(line, (round(mid - dx), round(mid - dy)), (round(mid + dx), round(mid + dy)), 1)
        out |= cv2.morphologyEx(small, cv2.MORPH_OPEN, line)
    return cv2.resize(out, size, interpolation=cv2.INTER_NEAREST) > 0


def halo(image, items, bodies, road):
    """물체가 바닥에 드리운 그림자와 전조등 빛: 바닥색의 몇 배인가(색마다). 떠난 자리는 이 배율로 나누고, 간 자리에는 곱한다.
    그러면 바닥의 결과 차선은 그 자리에 남고 그림자·빛만 물체를 따라간다.

    그림자 = 물체에 붙어 있고 색조가 바닥과 같은 어두운 곳. 빛 = 물체의 앞·뒤에 있고 테두리가 번진 밝은 곳.
    테두리가 또렷하거나(보도·연석) 옆에 있거나(가로수) 물체보다 크면 다른 바닥이라 그대로 둔다. 빛처럼 번졌는데 색이 이상하면
    지우기만 하고 옮기지 않는다(빛 없이 가는 차가 얼룩보다 낫다).

    items·bodies: 가까이 있는 물체들과 그 알파. 돌려주는 것: (조각의 자리 x0·y0·x1·y1, 지울 배율, 옮길 배율, 메울 곳, 바닥색,
    지워도 되는 곳 0~1, 물체마다의 몫 0~1) 또는 바닥을 알아볼 수 없으면 None."""
    body = np.maximum.reduce(bodies)
    ys, xs = np.where(body > 0)
    if not len(xs) or road.color is None:
        return None
    H, W = body.shape
    sizes = [max(it["bounds"][2] - it["bounds"][0], it["bounds"][3] - it["bounds"][1]) - 6 for it in items]
    size = float(np.median(sizes))
    pad = int((max(sizes) if road.traced else size) * 1.1) + 20  # 멀고 가까운 차가 한 무리면 큰 차의 그림자까지 담기게
    X0, Y0, X1, Y1 = max(xs.min() - pad, 0), max(ys.min() - pad, 0), min(xs.max() + pad, W), min(ys.max() + pad, H)
    k = min(1.0, CUT_MAX / (3.2 * size), 1000 / max(X1 - X0, Y1 - Y0))
    shape = max(int((X1 - X0) * k), 8), max(int((Y1 - Y0) * k), 8)
    img = cv2.resize(image[Y0:Y1, X0:X1], shape, interpolation=cv2.INTER_AREA).astype("f4")
    grow = np.ones((3, 3), np.uint8)
    ball = lambda n: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(n), _odd(n)))  # noqa: E731
    shrink = lambda m: cv2.resize((m[Y0:Y1, X0:X1] > 0).astype("f4"), shape, interpolation=cv2.INTER_AREA) > .2  # noqa: E731
    b = cv2.dilate(shrink(body).astype(np.uint8), grow) > 0
    s = size * k
    far = cv2.distanceTransform((~b).astype(np.uint8), cv2.DIST_L2, 5)
    calm = cv2.GaussianBlur(img, (0, 0), max(1.2, .02 * s))
    # 바닥색: 길에서 잰 색과 같은 곳만 골라 가까이서 다시 잰다
    yy, xx = np.mgrid[0:shape[1], 0:shape[0]].astype("f4")
    px, py = np.float32(X0 + (xx + .5) / k), np.float32(Y0 + (yy + .5) / k)
    base = cv2.remap(road.color, px / road.STEP - .5, py / road.STEP - .5, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    paved = cv2.remap(road.chance, px / road.STEP - .5, py / road.STEP - .5, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) > .55
    floor = (far > .4 * s) & road.alike(calm, base)
    ground = (_smear(img, floor.astype("f4"), (.35 * s, .8 * s, 2 * s)) + 1) if floor.sum() >= 60 else base
    # 차선처럼 가늘고 또렷한 선은 배율을 잴 때 빼 둔다. 노란 선은 밝기가 아니라 색으로 드러난다
    soft1 = cv2.GaussianBlur(img, (0, 0), 1.2)
    lines = np.zeros(b.shape, np.uint8)
    for value, least in ((soft1 @ np.float32([.114, .587, .299]), 14.0), (soft1[..., 2] - soft1[..., 0], 12.0)):
        top = value - cv2.morphologyEx(value, cv2.MORPH_OPEN, ball(max(s * .12, 7)))
        usual = float(np.percentile(top[floor], 90)) if floor.any() else 0
        lines |= (top > max(min(least, .3 * float(ground.mean())), 2.5 * usual)).astype(np.uint8)
    inside = cv2.morphologyEx(paved.astype(np.uint8), cv2.MORPH_CLOSE, ball(max(.3 * s, 9)))
    if road.traced:  # 도로 끝은 몇 px 어긋나게 재어진다: 그 바로 밖에 있는 가장자리 선도 선이다(길쭉한 것만. 풀밭의 모서리는 아니다)
        count, marks, stats, _ = cv2.connectedComponentsWithStats(lines)
        long_ = np.r_[False, np.hypot(stats[1:, 2], stats[1:, 3]) > .45 * s]
        inside |= cv2.dilate(inside, ball(max(.2 * s, 9))) & long_[marks]
    lines = (cv2.dilate(lines, grow) > 0) & (inside > 0)
    ratio = calm / ground
    light = ratio.mean(2)
    tint = np.abs(ratio - light[..., None]).max(2) / np.maximum(light, .3)
    noise = float(np.percentile(np.abs(light[floor] - 1), 90)) if floor.any() else .05
    least = min(max(1.5 * noise, .03), .12)
    # 또렷한 테두리: 전조등 빛은 서서히 번지고, 보도·연석은 한두 픽셀에서 바뀐다
    around = ball(max(.06 * s, 3))
    high = cv2.dilate(light, around)
    sharp = ((high - cv2.erode(light, around)) / (np.abs(high - 1) + .3) > .5) & (high > 1.1)
    sharp &= cv2.dilate(lines.astype(np.uint8), ball(max(.09 * s, 5))) == 0  # 차선의 테두리는 빛을 가르지 않는다
    glow = (light > 1 + least) & ~b & ~lines & ~sharp & paved
    dark = (light < 1 - least) & ~b & ~lines & (tint < .25) & paved
    black = .42
    if road.traced:  # 도로 끝에서 풀밭색이 섞인 가는 띠도 조금 어둡다. 그 띠로 이어진 그림자를 남의 것으로 보지 않게, 차 곁의 그림자만큼 어두운 곳과 그 테두리만 남긴다
        close = dark & (far < .3 * s) & (light < .85)
        if close.sum() > .01 * b.sum() / len(bodies):
            depth = float(np.median(light[close]))
            dark &= cv2.dilate((dark & (light < (1 + depth) / 2)).astype(np.uint8), ball(max(.12 * s, 7))) > 0
            if depth > .25:  # 고르게 짙은 그림자는 걷어 내면 된다. 메우면 그 위의 선까지 지워진다. 검정에 가까우면 결이 없어 메운다
                black = min(black, .75 * depth)
    # 차선에 끊긴 그림자·빛은 이어 준다
    span = ball(max(.2 * s, 7))
    glow, dark = (m | ((cv2.morphologyEx((m | b).astype(np.uint8), cv2.MORPH_CLOSE, span) > 0) & lines) for m in (glow, dark))
    move, wipe = np.zeros(b.shape, "f4"), np.zeros(b.shape, "f4")  # 옮길 곳, 지우기만 할 곳까지
    area = b.sum() / len(bodies)
    areas = [float(shrink(m).sum()) if road.traced else area for m in bodies]  # 크기가 다른 차들의 평균으로 재면 가까운 큰 차의 그림자를 남의 것으로 본다
    own = []  # 물체마다 제 그림자·빛
    shades = cv2.connectedComponentsWithStats(dark.astype(np.uint8))
    # 조각 밖으로 이어지는 어둠은 가로수 그늘 같은 것이다. 찾은 길에서 화면 끝에 닿은 것은 크기로만 가린다
    edges = [t for t, whole in ((shades[1][0], Y0 == 0), (shades[1][-1], Y1 == H), (shades[1][:, 0], X0 == 0), (shades[1][:, -1], X1 == W)) if not (whole and road.traced)]
    ends = set(np.unique(np.concatenate(edges))) if edges else set()
    bright = (light > 1 + max(least, .25)) & ~b
    clean = ~b & ~(cv2.dilate(lines.astype(np.uint8), around) > 0) & (far > .08 * s)
    for it, body_ in zip(items, areas):
        dx, dy = px - it["center"][0], py - it["center"][1]
        mine = np.zeros(b.shape, "f4")
        along, side = (np.abs(m) for m in turn(dx, dy, it["angle"]))
        A, B = it["ahead"], it["across"]  # 물체의 반길이·반너비
        close = 1 - smooth(1.5 * B, 2.1 * B, side)
        close *= 1 - smooth(1.6 * A + .3 * B, 2.1 * A + .4 * B, along)
        hug = cv2.distanceTransform((~((along < A * 1.05) & (side < B * 1.05) & b)).astype(np.uint8), cv2.DIST_L2, 5)
        for n in set(np.unique(shades[1][(hug < .15 * s) & dark])) - {0}:
            part = shades[1] == n
            # 옆으로 길게 진 그림자도 이 물체의 것이면 통째로 옮긴다. 폭을 정해 자르면 떠난 자리에 네모난 조각이 남는다
            long_ = np.percentile(along[part], 95) > 2 * A + 1.5 * B
            if n in ends or long_ or shades[2][n, 4] > (2.2 if road.traced else 1.6) * body_:  # 가로수 그늘처럼 제 것이 아닌 어둠과 이어짐: 닿은 곳만 옅어지며
                part = part * close * (1 - smooth(.3 * s, .6 * s, hug))
            move, wipe, mine = (np.maximum(m, part) for m in (move, wipe, mine))
        # 빛은 물체의 앞이나 뒤, 물체의 너비 안에만
        lane = (1 - smooth(1.15 * B, 1.5 * B, side)) * smooth(.75 * A, .95 * A, along) * (1 - smooth(A + 2.4 * B, A + 3 * B, along))
        count, marks, stats, _ = cv2.connectedComponentsWithStats((glow & (lane > .02)).astype(np.uint8))
        for n in set(np.unique(marks[(hug < .5 * s) & glow & (lane > .5)])) - {0}:
            part, count = marks == n, stats[n, 4]
            if count < 6 or count > 2 * area or (part & (lane > .3)).sum() < .6 * count:
                continue
            rim = (cv2.dilate(part.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & ~part & clean & (lane > .1)
            if rim.any() and sharp[rim].mean() > .4:
                continue
            cy, cx = (float(v.mean()) for v in np.where(part))
            stripe = _stripe(bright, road.way(X0 + cx / k, Y0 + cy / k), 4.4 * B * k, max(.07 * s, 3))
            if stripe[part].mean() > .55:  # 길을 따라 빛보다 길게 이어지는 밝은 띠(연석·보도)
                continue
            blue, green, red = np.median(ratio[part & (light > np.median(light[part]))], axis=0) if count > 20 else np.median(ratio[part], axis=0)
            lamp = green < red + .08 * light[part].mean() and (blue < green + .08 * light[part].mean() or np.median(tint[part]) < .2)
            wipe = np.maximum(wipe, part * lane)
            if lamp:
                move, mine = np.maximum(move, part * lane), np.maximum(mine, part * lane)
        own.append(mine)
    spill = _spill(img, calm, ground, paved, b, lines, move, light, far, s, area) if road.traced else None
    if spill is not None:
        cast, vague, land, aside = spill
        ground = np.where(aside[..., None], land, ground)
        move, wipe = np.maximum(move, cast), np.maximum(wipe, cast)
        for mine, it in zip(own, items):
            dx, dy = px - it["center"][0], py - it["center"][1]
            mine[:] = np.maximum(mine, cast * (np.hypot(dx, dy) < 3 * (it["ahead"] + it["across"])))
        paved = paved | (cast > .02)
        ratio = calm / ground
        light = ratio.mean(2)
    # 그림자와 빛이 맞닿아 어느 쪽도 아니게 된 가는 틈까지 한 번에 걷어 낸다
    rest = paved & ~b
    move, wipe = (np.maximum(m, cv2.morphologyEx(np.maximum(m, b), cv2.MORPH_CLOSE, ball(max(.26 * s, 5))) * rest) for m in (move, wipe))
    known = ~b & ~lines & (True if spill is None else ~vague) & ((wipe > .3) & paved | road.alike(calm, ground, .12, .12))
    other = ~b & ~lines & (wipe < .05) & ~road.alike(calm, ground, .2, .16)
    # 오리다 남은 작은 조각은 메우고, 큰 것(보도·잔디·나무)은 그대로 둔다
    bits = cv2.connectedComponentsWithStats(other.astype(np.uint8))
    tiny = np.isin(bits[1], [n for n in range(1, bits[0]) if bits[2][n, 4] < .015 * area]) & (far < .08 * s + 2)
    other &= ~tiny
    # 찾은 그림자·빛의 옅은 자락이 바닥색에 섞이지 않게 빼고 다시 잰다
    apart = floor & (cv2.dilate((wipe > .05).astype(np.uint8), ball(max(.3 * s, 3))) == 0)
    if apart.sum() >= max(60, .1 * floor.sum()):
        ground = _smear(img, apart.astype("f4"), (.35 * s, .8 * s, 2 * s)) + 1
        if spill is not None:
            ground = np.where(aside[..., None], land, ground)
    near = max(1.5, .03 * s)
    exact = (_smear(img, known.astype("f4"), (near, 3 * near, .5 * s)) + 1) / ground
    # 그림자의 또렷한 테두리를 흐리면 떠난 자리에 테두리를 따라 가는 선이 남는다. 계단은 두고 바닥의 결만 고른다
    crisp = np.where(known[..., None], (img + 1) / ground, exact).astype("f4")
    for _ in range(2):
        crisp = cv2.bilateralFilter(crisp, _odd(4 * near), max(.08, 2.5 * noise), max(1.6 * near, 2))
    # 결이 거친 바닥까지 다듬으면 결이 뭉개지니, 흐린 값과 크게 다른 테두리에서만 쓴다. 나누는 값이라 짙은 그림자일수록 작은 차이도 크게 드러난다
    edge = smooth(.01 + .3 * noise, .03 + .7 * noise, (np.abs(cv2.GaussianBlur(crisp - exact, (0, 0), 1)) / np.minimum(exact, 1)).max(2)) * (known & (wipe > .3))
    exact += (crisp - exact) * edge[..., None]
    ratios = []
    for part, most in ((wipe, 12), (move, 5)):
        soft = cv2.dilate(np.maximum(part, b), ball(s * .1))
        soft = cv2.GaussianBlur(soft.astype("f4"), (0, 0), max(1.2, .03 * s))
        soft[:, [0, -1]] = 0  # 조각 끝은 반드시 1배(이웃 조각이 비치거나 네모 자국이 남지 않게)
        soft[[0, -1]] = 0
        part = 1 + (exact - 1) * soft[..., None]
        ratios.append(np.maximum(1 + (part - 1) * np.minimum(1, most / np.maximum(part.max(2, keepdims=True) - 1, 1e-3)), .3))  # 색은 그대로 두고 세기만 줄인다
    deep = (wipe > .5) & ((light < black) | (light > 6)) | tiny  # 너무 어둡거나 하얗게 날아가 결이 남지 않은 곳
    # 바닥의 결에서 생긴 티끌은 뺀다. 물체에 붙은 가는 띠(바퀴 밑의 가장 검은 그림자)는 티끌이 아니다
    deep = cv2.morphologyEx((deep | b).astype(np.uint8), cv2.MORPH_OPEN, grow) & ~b
    may = 1 - cv2.GaussianBlur(cv2.dilate(other.astype(np.uint8), grow).astype("f4"), (0, 0), 1)
    full = X1 - X0, Y1 - Y0
    big = lambda m, how=cv2.INTER_LINEAR: cv2.resize(m, full, interpolation=how)  # noqa: E731
    # 그림자·빛은 제 물체를 따라간다. 겹친 곳은 가까운 물체일수록 많이 가져간다
    pull = [(np.exp(-cv2.distanceTransform((~shrink(m)).astype(np.uint8), cv2.DIST_L2, 5) / (.06 * s + 1)) + 1e-9)
            * (cv2.GaussianBlur(mine, (0, 0), max(.04 * s, 1)) + 1e-5) for m, mine in zip(bodies, own)]
    total = sum(pull)
    ratios = [big(m) for m in ratios]
    for m in ratios:
        m[:, [0, -1]] = 1
        m[[0, -1]] = 1
    return ((int(X0), int(Y0), int(X1), int(Y1)), *ratios, big(cv2.dilate(deep, grow), cv2.INTER_NEAREST), big(ground), big(may),
            [big(p / total) for p in pull])


def _spill(img, calm, ground, paved, b, lines, shade, light, far, s, area):
    """도로 위의 그림자(shade)가 가장자리를 넘어 갓길 밖·풀밭으로 이어진 몫: (0~1, 색이 섞여 배율을 잴 수 없는 곳, 바닥색, 그 바닥색을 쓸 곳) 또는 None.
    한 그림자는 어느 바닥에서나 같은 만큼 어둡다: 도로 밖 바닥이 고르고, 도로 위 그림자와 맞닿아 있고, 어두운 정도가 같은 곳만 그림자로 본다."""
    off = ~paved & ~b
    if off.sum() < 60:
        return None
    ball = lambda n: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(n), _odd(n)))  # noqa: E731
    rim = cv2.dilate(paved.astype(np.uint8), ball(max(.05 * s, 5))) > 0  # 도로 끝의 번진 띠는 색을 재는 데 쓰지 않는다
    beside = off & ~rim & ~lines & (far < 1.3 * s)
    if beside.sum() < 60:
        return None
    # 도로 밖 바닥색: 그림자가 넓어도 밝은 쪽이 바닥이다. 밝은 쪽이 고르지 않으면(나무·건물·보도 블록) 손대지 않는다
    some = calm[beside]
    level = some.mean(1)
    best = None
    for top in np.percentile(level, (50, 70, 85)):
        pick = np.median(some[np.abs(level - top) < .08 * top], axis=0) + 1
        ratio = (some + 1) / pick
        tone = ratio.mean(1)
        plain = np.abs(ratio - tone[:, None]).max(1) < .13 * np.maximum(tone, .3)
        shaded = plain & (tone > .22) & (tone < .84)
        lit, dim = float((plain & (np.abs(tone - 1) < .16)).mean()), float(shaded.mean())
        if lit > .25 and lit + dim > .8 and (best is None or lit + dim > best[0]):
            best = lit + dim, pick, float(np.median(tone[shaded])) if shaded.sum() > max(12, .004 * area) else None, dim
    if best is None:
        return None
    deep = best[2]
    dark = (shade > .5) & paved & ~b & ~lines & (light < .85)
    same = lambda: np.percentile(light[dark], 5) - .12 < deep < np.percentile(light[dark], 75) + .12  # noqa: E731
    if deep is None or best[3] < .04 and dark.sum() > .02 * area and not same():
        # 풀밭에는 거의 닿지 않고 갓길에만 걸쳤다: 풀밭에서 잰 것은 번진 테두리뿐이라 도로 위 그림자의 세기를 쓴다
        if dark.sum() < .02 * area:
            return None
        deep = max(float(np.median(light[dark])), .02)  # 완전한 검정이면 0이다: 아래에서 이 값으로 나눈다
    elif dark.sum() > .02 * area and not same():
        return None
    lit = off & ~rim & ~lines & Road.alike(calm + 1, best[1])
    if lit.sum() < 60:
        return None
    land = _smear(img, lit.astype("f4"), (.35 * s, .8 * s, 2 * s)) + 1
    # 도로 끝은 몇 px 어긋나게 재어진다: 도로 밖으로 친 곳도 색이 도로에 가까우면 도로 바닥이다
    miss = [np.minimum(np.abs(r - 1).max(2), np.abs(r / deep - 1).max(2)) for r in (calm / ground, calm / land)]
    base = np.where((off & (miss[1] < miss[0]))[..., None], land, ground)
    ratio = calm / base
    tone = ratio.mean(2)
    found = off & (np.abs(tone - deep) < .16) & (np.abs(ratio - tone[..., None]).max(2) < .3 * np.maximum(tone, .3))
    found = cv2.morphologyEx(found.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) > 0
    # 도로 위의 그림자와 이어진 것만. 둘 사이의 가장자리 선과 번진 띠는 건너뛴다
    near = cv2.dilate(((shade > .5) | b).astype(np.uint8), ball(max(.1 * s, 7))) > 0
    linked = cv2.morphologyEx(found.astype(np.uint8), cv2.MORPH_CLOSE, ball(max(.08 * s, 5)))  # 두 바닥의 색이 섞인 가는 띠를 건너
    count, marks, stats, _ = cv2.connectedComponentsWithStats(linked)
    ends = set(np.unique(np.r_[marks[0], marks[-1], marks[:, 0], marks[:, -1]]))
    keep = [n for n in set(np.unique(marks[near & found])) - {0} if n not in ends and max(.004 * area, 12) < stats[n, 4] < 2.5 * area]
    # 좁은 갓길에만 걸친 끝: 두 바닥의 색이 섞여 어느 쪽 배율로도 안 맞지만, 둘 가운데 어두운 쪽보다도 어둡다
    fringe = off & (cv2.dilate((shade > .5).astype(np.uint8), ball(max(.16 * s, 7))) > 0) \
        & (calm.mean(2) < .85 * np.minimum(ground.mean(2), land.mean(2)))
    if not keep and fringe.sum() < max(.004 * area, 12):
        return None
    cast = np.isin(marks, keep) & found | fringe
    # 옅게 번진 테두리까지. 두면 그림자가 있던 자리에 가는 윤곽이 남는다
    cast |= (cv2.dilate(cast.astype(np.uint8), ball(max(.16 * s, 7))) > 0) & off & (tone < .97) & (tone > deep - .16) \
        & (np.abs(ratio - tone[..., None]).max(2) < .3 * np.maximum(tone, .3))
    # 그림자끼리 잇는 사이(가장자리 선·번진 띠)도 그림자다
    every = cast | (shade > .5) | b
    joined = cv2.morphologyEx(every.astype(np.uint8), cv2.MORPH_CLOSE, ball(max(.14 * s, 7))) > 0
    vague = joined & ~every & (cv2.dilate(cast.astype(np.uint8), ball(max(.14 * s, 7))) > 0) & ~b | fringe & ~found
    cast |= vague
    zone = cv2.dilate(cast.astype(np.uint8), ball(max(.3 * s, 9))) > 0
    return cast.astype("f4"), vague, base.astype("f4"), off & zone


def unlit(part, ratio, ground):
    """그림자·빛을 걷어 낸 바닥. 빛을 받아 하얗게 날아간 차선은 나누면 너무 어두워져, 더해진 만큼만 뺀다."""
    even = part / ratio
    less = (ratio - 1) * ground
    # 하얗게 넘친 곳에서 색마다 따로 빼면 선이 푸르게 남는다
    less = np.where(part.max(2, keepdims=True) > 248, less.mean(2, keepdims=True), less)
    over = (part / (ground * ratio)).mean(2, keepdims=True)
    # 빛을 받은 바닥보다도 밝은 곳 = 선. 하얗게 넘친 선은 그 차이가 작아 보이니 따로 본다
    bright = np.maximum(smooth(1.2, 1.5, over), smooth(225, 245, part.mean(2, keepdims=True)) * smooth(1.05, 1.15, over))
    return np.where(ratio.mean(2, keepdims=True) > 1, even + (np.maximum(even, part - less) - even) * bright, even)


def settle(plate, image, road, likely=None):
    """고친 자리(메운 곳·그림자를 걷은 곳)의 밝기를 바로 바깥 도로에 맞춘다: 경계에서 어긋난 만큼을 안쪽으로 부드럽게 퍼뜨려 더한다.
    바깥이 가로수 그늘처럼 고르지 않아도 네모난 가장자리가 생기지 않는다. road(0~1): 바닥으로 확인된 곳.
    likely: 그늘져서 색으로는 모르지만 앞뒤로 보아 도로인 곳."""
    changed = cv2.GaussianBlur(np.abs(plate.astype("f4") - image).max(2), (0, 0), 1.5) > 1.5
    changed = cv2.morphologyEx(changed.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    changed = cv2.morphologyEx(changed, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(changed)
    for n in range(1, count):
        x, y, w, h, area = stats[n]
        if area < 200:
            continue
        near = min(max(.04 * max(w, h), 6.), 16.)
        pad = int(near * 4)
        cut = np.s_[max(y - pad, 0):y + h + pad, max(x - pad, 0):x + w + pad]
        mine, old, new = labels[cut] == n, image[cut].astype("f4"), plate[cut].astype("f4")
        within, beyond_ = (cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5) for m in (mine, ~mine))
        floor = road[cut] > .9 if likely is None else (road[cut] > .9) | likely[cut]
        out = floor & (changed[cut] == 0) & (beyond_ > 1.5) & (beyond_ < 2.5 * near)
        into = floor & mine & (within > 1.5) & (within < 2.5 * near)
        if out.sum() < 40 or into.sum() < 40:
            continue
        # 가는 조각은 앞에서 둘레에 맞춰 놓았고, 거의 안 바뀐 곳은 맞출 것이 없다
        if within.max() < near or np.percentile(np.abs(new - old).max(2)[mine], 95) < 8:
            continue
        for part, value in ((out, old), (into, new)):  # 차선은 번진 가장자리까지 빼고 잰다
            light = cv2.GaussianBlur(value, (0, 0), 1.5).mean(2)
            usual = float(np.median(light[part]))
            top = light - cv2.morphologyEx(light, cv2.MORPH_OPEN, np.ones((21, 21), np.uint8))
            rough = min(2.4 * float(np.percentile(top[part], 75)), .35 * usual)  # 거친 결은 선이 아니다
            lines = top > max(.16 * usual, 10, rough)
            part &= cv2.dilate(lines.astype(np.uint8), np.ones((9, 9), np.uint8)) == 0
            part &= (light > .45 * usual) & (light < 1.3 * usual)
            if part.any():  # 어두운 저녁에는 노란 선이 밝기로는 드러나지 않는다
                tone = cv2.GaussianBlur(value, (0, 0), 1.5) / (light[..., None] + 1)
                part &= np.abs(tone - np.median(tone[part], axis=0)).max(2) < .1
        gap, weight = 0, 1
        for part, value, sign in ((out, old, 1), (into, new, -1)):
            total, size = _spread(value, part.astype("f4"), near)
            gap, weight = gap + sign * total / (size + 1e-6), weight * np.minimum(size[..., 0] * 8, 1)
        weight = weight * (within < near) * (beyond_ < near)
        if weight.sum() < 20:
            continue
        shift = _smear(np.clip(gap, -45, 45), weight, (near, .2 * max(w, h), .6 * max(w, h)))
        level = shift.mean(2, keepdims=True)
        shift = level + np.clip(shift - level, -4, 4)  # 밝기를 맞추는 것이지 물들이는 것이 아니다
        soft = cv2.GaussianBlur(mine.astype("f4"), (0, 0), 1.2) * (road[cut] if likely is None else np.maximum(road[cut], likely[cut]))
        plate[cut] = np.clip(new + shift * soft[..., None] + .5, 0, 255).astype(np.uint8)


def touching(hole, body):
    """빈자리 가운데 body에 닿은 덩어리만."""
    _, labels = cv2.connectedComponents((hole > 0).astype(np.uint8))
    return (np.isin(labels, np.unique(labels[body])) & (hole > 0)).astype(np.uint8)


def _marks(roi, closed, paved, size):
    """차선 같은 가늘고 밝은 줄(0·1). size: 빈자리의 크기(px)."""
    gray = cv2.GaussianBlur(roi, (0, 0), 2) @ np.float32([.114, .587, .299])
    thick = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_odd(min(size * .3, 61), 9),) * 2)
    top = gray - cv2.morphologyEx(gray, cv2.MORPH_OPEN, thick)
    ground = ~closed if paved is None else ~closed & paved  # 옆 풀밭의 거친 결로 재면 도로의 가는 선을 놓친다
    level = float(np.percentile(top[ground], 75)) if ground.any() else 0
    line = ((top > max(min(14.0, .16 * float(np.median(gray)) + 3), 2.4 * level)) & ~closed).astype(np.uint8)
    if paved is not None:
        # 길 끝을 긋는 선은 바닥으로 확인된 곳 바로 밖에 있다. 대부분이 거기 걸친 덩어리만(보도의 줄눈은 잇지 않는다)
        beside = cv2.dilate(paved.astype(np.uint8), np.ones((25, 25), np.uint8))
        pieces, marks = cv2.connectedComponents(line)
        line &= (np.bincount(marks.ravel(), beside.ravel(), pieces) > .3 * np.bincount(marks.ravel(), minlength=pieces))[marks].astype(np.uint8)
    # 결에서 생긴 부스러기는 빼고 길쭉한 덩어리만
    pieces, marks, sizes, _ = cv2.connectedComponentsWithStats(line)
    long_ = [m for m in range(1, pieces) if math.hypot(sizes[m, 2], sizes[m, 3]) > max(16, .12 * size)]
    return np.isin(marks, long_).astype(np.uint8)


def _pieces(line, gap):
    """편 그림(길이 위아래로 뻗음)에서 빈자리에 닿아 끊긴 선: (빈자리 위의 것들, 아래의 것들). 저마다 (끝줄, 거기서의 가운데, 기울기, 굵기, 자리들)."""
    out = [], []
    count, labels, stats, _ = cv2.connectedComponentsWithStats(line)
    for n in range(1, count):
        x, y, w, h, _ = stats[n]
        if h < 16:
            continue
        mine = labels[y:y + h, x:x + w] == n
        size = mine.sum(1)
        rows = np.flatnonzero(size)
        middle = (mine * np.arange(w)).sum(1)[rows] / size[rows] + x
        for low in (0, 1):  # 0: 선의 아래 끝이 빈자리에 닿음, 1: 위 끝이 닿음
            order = rows[::-1] if low == 0 else rows
            at, end = middle[::-1] if low == 0 else middle, int(order[0]) + y
            c = int(round(at[0]))
            near = gap[max(end - 16 * low, 0):end + 16 * (1 - low) + 1, max(c - 4, 0):c + 5]
            if not near.any():
                continue
            some = slice(4, 64) if len(order) > 24 else slice(0, None)  # 빈자리 바로 곁은 메우며 번졌다
            slope, base = np.polyfit(order[some] + y, at[some], 1)
            spots = labels == n
            spots[:max(end - 64 * (1 - low), 0)] = False
            spots[end + 64 * low + 1:] = False
            out[low].append((end, slope * end + base, slope, float(np.median(size[order[some]])), spots))
    return out


def _bridge(pic, gap, line):
    """편 그림에서 빈자리로 끊긴 선을 두 끝의 자리와 기울기에 맞춘 곡선으로 잇는다 → (색, 덮은 몫).
    물체에 가려 길을 조금 틀리게 쟀어도 선이 꺾이지 않는다."""
    paint, mask = np.zeros_like(pic), np.zeros(gap.shape, "f4")
    tops, lows = _pieces(line, gap)
    pairs = []
    for i, (a, xa, ka, wa, _) in enumerate(tops):
        for j, (b, xb, kb, wb, _) in enumerate(lows):
            long_ = b - a
            if long_ < 2 or not .4 < wb / wa < 2.5 or abs(xb - xa) > max(math.tan(math.radians(WAY)) * long_, wa):
                continue
            off = abs(xb - xa - long_ * (ka + kb) / 2)  # 두 끝의 기울기가 서로를 가리키는가
            if off < max(.8 * wa, 5, .12 * long_):
                pairs.append((off, i, j))
    used = set(), set()
    columns = np.arange(gap.shape[1])[None]
    for _, i, j in sorted(pairs):
        if i in used[0] or j in used[1]:
            continue
        (a, xa, ka, wa, upper), (b, xb, kb, wb, lower) = tops[i], lows[j]
        colours, sizes = [], []
        for spots in (upper, lower):
            core = cv2.erode(spots.astype(np.uint8), np.ones((1, _odd(.4 * wa, 1)), np.uint8)) > 0
            colour = np.median(pic[core if core.sum() >= 8 else spots], axis=0)
            aside = (cv2.dilate(spots.astype(np.uint8), np.ones((1, _odd(3 * wa)), np.uint8)) > 0) & (cv2.dilate(line, np.ones((3, 5), np.uint8)) == 0) & ~gap
            aside &= pic.max(2) > 0
            if aside.sum() >= 20:  # 선은 흐린 그림에서 찾아 굵게 잡힌다: 바닥과 선의 가운데 밝기를 넘는 데까지가 선이다
                rise = colour - np.median(pic[aside], axis=0)
                full = (pic[spots] - (colour - rise)) @ rise / max(float(rise @ rise), 1)
                sizes.append(float(np.clip(full, 0, 1).sum()) / max(int(spots.any(1).sum()), 1))
            else:
                sizes.append(wa - 2)
            colours.append(colour)
        if np.abs(colours[0] - colours[1]).max() > 90:
            continue
        way = np.arange(a + 1, b)
        track = np.clip(np.round(_curve(a, xa, ka, b, xb, kb, way)).astype(int), 0, gap.shape[1] - 1)
        if gap[way, track].mean() < .6:  # 사이가 대부분 멀쩡한 바닥이면 끊긴 선이 아니다: 이으면 선이 두 겹이 된다
            continue
        used[0].add(i)
        used[1].add(j)
        rows = np.arange(max(a - 3, 0), min(b + 4, len(gap)))
        t, middle = np.clip((rows - a) / (b - a), 0, 1), _curve(a, xa, ka, b, xb, kb, rows)
        wide = sizes[0] + (sizes[1] - sizes[0]) * t
        part = np.clip(wide[:, None] / 2 + .5 - np.abs(columns - middle[:, None]), 0, 1).astype("f4")
        more = part > mask[rows]
        paint[rows] = np.where((cv2.dilate(part, np.ones((3, 5), np.uint8)) > 0)[..., None] & (more | (mask[rows] == 0))[..., None],
                               colours[0] + (colours[1] - colours[0]) * t[:, None, None], paint[rows])
        mask[rows] = np.maximum(mask[rows], part)
    return paint, mask * cv2.dilate(gap.astype(np.uint8), np.ones((9, 9), np.uint8))


class _Straight:
    """빈자리 하나와 그 둘레를, 길이 곧게 위아래로 뻗게 편 그림. 굽은 길의 선과 가장자리가 여기서는 거의 세로줄이다."""

    def __init__(self, path, mine, hole):
        """mine: 이 빈자리(0·1), hole: 모든 빈자리."""
        H, W = hole.shape
        x, y, w, h = cv2.boundingRect(mine)
        x0, y0 = max(x - 6, 0), max(y - 6, 0)
        ys, xs = np.where(cv2.dilate(mine[y0:y + h + 6, x0:x + w + 6], np.ones((9, 9), np.uint8)))
        u, v = path.lanes(xs + x0, ys + y0)
        near = np.abs(v) < 1.6
        self.empty = near.sum() < 60
        if self.empty:
            return
        self.ys, self.xs, self.u, self.v = ys[near] + y0, xs[near] + x0, u[near], v[near]
        lo, hi, self.left, self.right = self.u.min(), self.u.max(), self.v.min() - .2, self.v.max() + .2
        # 크기는 원래 그림과 비슷한 촘촘함으로
        steps = lambda a, b: float(np.hypot(*np.diff(np.stack(path.places(a, b)), axis=1)).sum())  # noqa: E731
        px = steps(np.full(9, (lo + hi) / 2), np.linspace(self.left, self.right, 9)) / (self.right - self.left)
        along = max(steps(np.linspace(lo, hi, 33), np.full(33, at)) for at in (self.left, (self.left + self.right) / 2, self.right)) / max(hi - lo, 1e-6)
        px = min(max(px, 1e-3), 1600 / (self.right - self.left))
        along = min(max(along, 1e-3), 1600 / max(hi - lo, 1e-6))
        self.lo, self.hi = lo - 110 / along, hi + 110 / along  # 빈자리 앞뒤로 110px
        self.px, self.size = px, (max(int((self.right - self.left) * px), 8), max(int((self.hi - self.lo) * along), 8))
        gu, gv = np.meshgrid(np.linspace(self.lo, self.hi, self.size[1]), np.linspace(self.left, self.right, self.size[0]), indexing="ij")
        self.mx, self.my = (np.clip(m, -1e4, 1e4).astype("f4") for m in path.places(gu, gv))
        self.gap = self.flat(mine, cv2.INTER_NEAREST) > 0
        self.closed = (self.flat((hole > 0).astype(np.uint8), cv2.INTER_NEAREST) > 0) | (self.mx < 0) | (self.my < 0) | (self.mx > W - 1) | (self.my > H - 1)

    def flat(self, image, how=cv2.INTER_LINEAR):
        return cv2.remap(image, self.mx, self.my, how, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

    def column(self, v):
        return (v - self.left) / (self.right - self.left) * (self.size[0] - 1)

    def back(self, picture):
        """편 그림의 값을 원래 그림의 자리(ys, xs)마다."""
        rows = (self.u - self.lo) / (self.hi - self.lo) * (self.size[1] - 1)
        wide = 1024  # 한 줄로 늘어놓으면 OpenCV가 받는 크기(32767)를 넘는다
        x, y = (np.resize(m.astype("f4"), (-(-len(m) // wide), wide)) for m in (self.column(self.v), rows))
        out = cv2.remap(picture, x, y, cv2.INTER_LINEAR)
        return out.reshape(-1, *picture.shape[2:])[:len(rows)]


def _holes(hole):
    count, labels, stats, _ = cv2.connectedComponentsWithStats((hole > 0).astype(np.uint8))
    for n in range(1, count):
        if stats[n, 4] >= 60:
            yield (labels == n).astype(np.uint8), max(stats[n, 2:4])


def _curve(a, xa, ka, b, xb, kb, rows):
    """(a줄, xa)에서 기울기 ka로 떠나 (b줄, xb)에 기울기 kb로 닿는 곡선 → 줄마다의 자리."""
    t, long_ = np.clip((rows - a) / (b - a), 0, 1), b - a
    return ((2 * t ** 3 - 3 * t ** 2 + 1) * xa + (t ** 3 - 2 * t ** 2 + t) * long_ * ka + (3 * t ** 2 - 2 * t ** 3) * xb + (t ** 3 - t ** 2) * long_ * kb)


def join_along(plate, hole, road, path):
    """그림에서 찾은 길(path)을 따라 빈자리로 끊긴 선을 잇는다. 굽은 길을 곧게 편 그림에서 이어, 선이 길이 휜 대로 놓인다."""
    for mine, size in _holes(hole):
        view = _Straight(path, mine, hole)
        if view.empty:
            continue
        roi = view.flat(plate).astype("f4")
        across = np.abs(np.linspace(view.left, view.right, view.size[0]))[None]
        line = _marks(roi, view.closed, (view.flat(road) > .5) | (across < 1.2) & ~view.closed, size)  # 가장자리 선은 바닥으로 확인된 곳에서 조금 떨어져 있기도 하다
        colour, alpha = _bridge(roi, view.gap, line)
        if not alpha.any():
            continue
        # 편 그림에서 그린 선만 제자리로 옮긴다. 결은 원래 자리의 것을 남긴다
        alpha, colour, ys, xs = view.back(alpha)[:, None], view.back(colour), view.ys, view.xs
        cut = np.s_[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        old = plate[cut].astype("f4")
        grain = (old - cv2.GaussianBlur(old, (0, 0), 2)) * .6
        spot = ys - ys.min(), xs - xs.min()
        plate[ys, xs] = np.clip(old[spot] * (1 - alpha) + (colour + grain[spot]) * alpha + .5, 0, 255).astype(np.uint8)


def join_lines(plate, hole, road=None, way=None):
    """빈자리로 끊긴 차선 같은 선을 잇는다: 빈자리 양쪽에 같은 방향·비슷한 굵기의 선이 있을 때만 그 사이를 양쪽 색으로 채운다.
    way(x, y): 그 자리에서 길이 뻗은 방향(도). 길과 어긋난 방향으로는 잇지 않고 도로색으로 둔다."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats((hole > 0).astype(np.uint8))
    for n in range(1, count):
        x, y, w, h = stats[n, :4]
        pad = int(max(w, h) * .7) + 24
        x0, y0, x1, y1 = max(x - pad, 0), max(y - pad, 0), min(x + w + pad, plate.shape[1]), min(y + h + pad, plate.shape[0])
        roi, gap = plate[y0:y1, x0:x1].astype("f4"), labels[y0:y1, x0:x1] == n
        closed = hole[y0:y1, x0:x1] > 0
        line = _marks(roi, closed, None if road is None else road[y0:y1, x0:x1] > .5, max(w, h))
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
            _join(roi, gap, closed, line, turn, grain, done, way and (lambda x, y, x0=x0, y0=y0: way(x + x0, y + y0)))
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


WAY = 25  # 이은 선이 길 방향과 이만큼(도)까지 달라도 된다. 레시피의 길 너비가 원근과 다르면 가장자리 차선이 이만큼 기운다


def _runs(on):
    """켜진 기둥이 이어진 구간 [(처음, 끝)]. 두 칸까지 끊긴 것은 이어진 것으로 본다."""
    out = []
    for x in sorted(on):
        if out and x - out[-1][1] <= 3:
            out[-1][1] = x
        else:
            out.append([x, x])
    return out


def _measure(pic, ln, run, edges, low):
    """빈자리 끝의 선 (왼쪽, 오른쪽, 잰 줄, 빈자리 끝줄, 색). 빈자리가 선을 비스듬히 자르면 끝에서는 가늘어 보이니, 온전해지는 데까지 나가서 잰다."""
    way = 1 if low else -1
    edge = max(edges) if low else min(edges)
    wide = run[1] - run[0] + 1
    lo, hi = max(run[0] - 2 * wide - 6, 0), run[1] + 2 * wide + 7
    start = edge + way * 5
    rows = [y for y in range(start, start + way * 90, way) if 0 <= y < len(ln)]
    part = ln[rows, lo:hi] if rows else np.zeros((0, 1), bool)
    good = part.any(1)
    if good.sum() < 8:
        return None
    count, labels = cv2.connectedComponents(part.astype(np.uint8))
    under = labels[:, max(run[0] - lo, 0):run[1] - lo + 1]
    mine = labels == np.bincount(under[under > 0]).argmax() if (under > 0).any() else part
    size = mine.sum(1)
    good = size >= max(.8 * np.percentile(size[size > 0], 90), 1)
    good &= np.cumsum(good) <= 30  # 온전한 줄 가운데 가까운 것만
    left, right = mine.argmax(1)[good], mine.shape[1] - 1 - mine[:, ::-1].argmax(1)[good]
    x0, x1 = lo + float(np.median(left)), lo + float(np.median(right))
    thin = min(2, .2 * (x1 - x0))  # 선은 흐린 그림에서 찾아 조금 굵게 잡혔다
    x0, x1 = x0 + thin, x1 - thin
    core = mine & good[:, None]
    inner = core & (cv2.erode(core.astype(np.uint8), np.ones((1, _odd(.4 * (x1 - x0), 1)), np.uint8)) > 0)  # 번진 가장자리는 빼고
    colour = np.median(pic[rows, lo:hi][inner if inner.sum() >= 8 else core], axis=0)
    # 선은 흐린 그림에서 찾아 가장자리가 밀려 있다. 원래 그림에서 바닥과 선의 가운데 밝기가 되는 곳을 다시 잰다
    near = pic[rows, lo:hi]
    aside = good[:, None] & ~(cv2.dilate(part.astype(np.uint8), np.ones((1, 5), np.uint8)) > 0) & (near.max(2) > 0)
    if aside.sum() >= 20:
        ground = np.median(near[aside], axis=0)
        rise = colour - ground
        full = (near - ground) @ rise / max(float(rise @ rise), 1) > .5
        full &= cv2.dilate(mine.astype(np.uint8), np.ones((1, 3), np.uint8)) > 0
        rows_ = good & full.any(1)
        if rows_.sum() >= 8:
            x0 = lo + float(np.median(full.argmax(1)[rows_]))
            x1 = lo + float(np.median(full.shape[1] - 1 - full[:, ::-1].argmax(1)[rows_]))
    return x0, x1, float(np.median(np.array(rows)[good])), edge, colour


def _join(roi, gap, closed, line, turn, grain, done, way=None):
    """turn 방향의 선이 세로가 되게 돌려 놓고, 빈자리 위의 선과 아래의 선을 짝지어 위 굵기에서 아래 굵기로 이어 그린다."""
    h, w = gap.shape
    side = int(math.hypot(h, w)) + 4
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), turn - 90, 1)
    matrix[:, 2] += side / 2 - w / 2, side / 2 - h / 2
    back = cv2.invertAffineTransform(matrix)
    spin = lambda a, how: cv2.warpAffine(a, matrix, (side, side), flags=how)  # noqa: E731
    g, c, ln = (spin(a.astype(np.uint8), cv2.INTER_NEAREST) > 0 for a in (gap, closed, line))
    columns = np.where(g.any(0))[0]
    if not len(columns):
        return
    pic, reach = spin(roi, cv2.INTER_LINEAR), 22
    ends = {}
    for x in columns:
        rows = np.where(g[:, x])[0]
        a, b = rows[0], rows[-1]
        ends[x] = a, b, *zip(*(_line_end(pic, ln, c, x, at, way_, reach) for at, way_ in ((a - 3, -1), (b + 3, 1))))
    tops, lows = (_runs([x for x, e in ends.items() if e[2][k]]) for k in (0, 1))
    paint, mask = np.zeros_like(pic), np.zeros((side, side), "f4")
    tops, lows = ([m for m in (_measure(pic, ln, run, [ends[x][k] for x in range(run[0], run[1] + 1) if x in ends], k) for run in runs) if m] for k, runs in ((0, tops), (1, lows)))
    taken = spin((done > .3).astype(np.uint8), cv2.INTER_NEAREST) > 0
    for x0, x1, a, top, upper in tops:
        wide = x1 - x0 + 1
        pairs = [(abs(low[0] + low[1] - x0 - x1) / 2, n) for n, low in enumerate(lows)]
        off, n = min(pairs, default=(1e9, 0))
        if off > max(.6 * wide, 4) or not .4 < (lows[n][1] - lows[n][0] + 1) / wide < 2.5:
            continue
        z0, z1, b, low, lower = lows[n]
        if np.abs(upper - lower).max() > 90 or low - top < 2:
            continue
        if way is not None:
            (ax, ay), (bx, by) = (back @ [x, y, 1] for x, y in (((x0 + x1) / 2, a), ((z0 + z1) / 2, b)))
            lean = abs(math.degrees(math.atan2(by - ay, bx - ax)) - way((ax + bx) / 2, (ay + by) / 2)) % 180
            if min(lean, 180 - lean) > WAY:
                continue
        one = np.zeros((side, side), np.uint8)
        cv2.fillPoly(one, [np.round(np.float32([[x0 - .5, a], [x1 + .5, a], [z1 + .5, b], [z0 - .5, b]]) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
        inside = (one > 128) & g
        if not inside.any() or taken[inside].mean() > .2:  # 더 잘 맞는 방향으로 이미 이은 선
            continue
        taken |= cv2.dilate(one, np.ones((9, 9), np.uint8)) > 0
        y0, y1 = max(int(a), 0), min(int(b) + 1, side)
        mix = np.clip((np.arange(y0, y1, dtype="f4") - top) / (low - top), 0, 1)[:, None, None]
        part = one[y0:y1].astype("f4") / 255
        paint[y0:y1] = np.where((cv2.dilate(part, np.ones((3, 3), np.uint8)) > 0)[..., None], upper * (1 - mix) + lower * mix, paint[y0:y1])
        mask[y0:y1] = np.maximum(mask[y0:y1], cv2.GaussianBlur(part, (0, 0), .7))
    if not mask.any():
        return
    away = lambda a: cv2.warpAffine(a, back, (w, h), flags=cv2.INTER_LINEAR)  # noqa: E731
    solid, known = away(mask), away((paint.max(2) > 0).astype("f4"))
    colour = away(paint) / np.maximum(known, 1e-3)[..., None]
    alpha = (solid * (known > .05) * cv2.dilate(gap.astype(np.uint8), np.ones((9, 9), np.uint8)) * (1 - done))[..., None]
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


def _tones(colours, count=6):
    """많이 쓰인 색 몇 가지(열은 파랑·초록·빨강)."""
    some = colours[::max(len(colours) // 4000, 1)]
    if len(some) < 10 * count:
        return some[:0]
    _, tag, tones = cv2.kmeans(some, count, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 12, 1.0), 1, cv2.KMEANS_PP_CENTERS)
    return tones[np.bincount(tag.ravel(), minlength=count) > .03 * len(some)]


def _outgrow(roi, m, rect):
    """상자가 물체보다 작으면 테두리가 바닥에 남아 네모난 윤곽이 보인다. 오린 물체가 상자 변에 길게 닿으면 그쪽으로 조금씩 넓히며 더 오린다."""
    x0, y0, x1, y1 = rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]
    H, W = m.shape
    step = max(3, round(.05 * max(rect[2:])))
    first = solid = (m == 1) | (m == 3)
    if solid.sum() < 60:
        return solid.astype(np.uint8)
    # 물체에 있는 색으로만 넓힌다. 차창처럼 둘레 바닥과 색이 같은 것은 빼야 옆의 도로·연석까지 물체로 삼지 않는다
    calm = cv2.GaussianBlur(roi, (0, 0), 1).astype("f4")
    core = cv2.erode(solid.astype(np.uint8), np.ones((2 * step + 1, 2 * step + 1), np.uint8)) > 0
    outside = np.ones(m.shape, bool)
    outside[max(y0 - step, 0):y1 + step, max(x0 - step, 0):x1 + step] = False
    floor = _tones(calm[outside])
    tones = [c for c in _tones(calm[core if core.sum() > .2 * solid.sum() else solid])
             if not len(floor) or np.abs(floor - c).max(1).min() > 9]
    if not tones:
        return solid.astype(np.uint8)
    akin = np.min([np.abs(calm - c).max(2) for c in tones], axis=0) < 40
    for _ in range(4):
        wide, tall = .3 * solid.any(0).sum(), .3 * solid.any(1).sum()
        cut = (solid[:, x0:x0 + step].any(1).sum() > tall, solid[y0:y0 + step].any(0).sum() > wide,
               solid[:, x1 - step:x1].any(1).sum() > tall, solid[y1 - step:y1].any(0).sum() > wide)
        more = max(x0 - step * cut[0], 1), max(y0 - step * cut[1], 1), min(x1 + step * cut[2], W - 1), min(y1 + step * cut[3], H - 1)
        if not solid.any() or more == (x0, y0, x1, y1):
            break
        new = np.zeros(m.shape, bool)
        new[more[1]:more[3], more[0]:more[2]] = True
        new[y0 + step * cut[1]:y1 - step * cut[3], x0 + step * cut[0]:x1 - step * cut[2]] = False
        # 바닥의 색을 다시 배운다: 처음에는 상자 밖으로 삐져나온 지붕까지 바닥으로 배웠다
        guess = np.full(m.shape, cv2.GC_BGD, np.uint8)
        guess[more[1]:more[3], more[0]:more[2]] = cv2.GC_PR_BGD
        guess[new | solid] = cv2.GC_PR_FGD
        cv2.grabCut(roi, guess, None, np.zeros((1, 65)), np.zeros((1, 65)), 2, cv2.GC_INIT_WITH_MASK)
        grown = solid | (((guess == 1) | (guess == 3)) & akin)
        done = grown.sum() < 1.01 * solid.sum()
        if grown.sum() > 1.6 * first.sum():  # 옆 물체나 바닥까지 번졌으면 앞의 것을 쓴다
            break
        solid, (x0, y0, x1, y1) = grown, more
        if done:
            break
    return solid.astype(np.uint8)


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
        models = np.zeros((1, 65)), np.zeros((1, 65))
        cv2.grabCut(roi, m, rect, *models, 4, cv2.GC_INIT_WITH_RECT)
        m = _outgrow(roi, m, rect)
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
