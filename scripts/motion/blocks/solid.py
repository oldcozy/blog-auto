"""조각(둥근 상자·공·기둥·그릇)과 자리 행렬, 빛깔. 장면의 모든 것은 이 네 가지 조각을 쌓아 만든다.

행렬은 4×4(왼쪽에서 곱함), 길이는 m, x=오른쪽 · y=위 · z=화면 앞(카메라 쪽). 인물·물건의 앞은 제 +x 쪽이다.
"""

import math

import numpy as np

BOX, BALL, ROD, TUB = 0, 1, 2, 3
# 겉감: 셰이더(glsl.py의 skin·colour)가 아는 번호. WOOD·GRASS·TILE·ROAD는 바닥, CLOTH 뒤는 천·깔개·나무 가구·살·뜨개옷·바지·머리카락·유약(반들반들)·잎·먹이·물결치는 물·연기.
# WALLTILE 뒤는 욕실 벽 타일·벽돌·먼 건물(창문이 줄지어 있고 extra의 둘째 값만큼 불이 켜진다)·라면 면발·비쳐 보이는 김(VAPOR: 광선이 부딪히지 않고 마무리에서 얹는다. extra의 첫 값이 짙기)
MATTE, WOOD, METAL, FUR, GLOW, GRASS, TILE, ROAD, CLOTH, PILE, GRAIN, SKIN, KNIT, DENIM, HAIR, GLAZE, LEAF, CRUMB, WATER, PUFF, WALLTILE, BRICK, CITY, NOODLE, VAPOR = range(25)
GHOST, NEAR = 1, 2  # GHOST: 카메라에만 보이고 빛은 막지 않는 조각(카메라 쪽 벽·천장). NEAR: 화면 앞에 흐리게 걸치는 것
ROW = 24  # 조각 하나를 담는 숫자 수(RGBA 여섯 칸)

# 이름으로 부르는 빛깔(글로 쓰기 쉽게). 그 밖은 "#rrggbb"
COLORS = {
    "white": "#fbf6ec", "cream": "#fbe6c4", "beige": "#e6c9a0", "sand": "#dcb27c", "brown": "#9a6238", "dark brown": "#5f3a22", "black": "#3a3231",
    "gray": "#a9a7a4", "light gray": "#d5d2cc", "dark gray": "#66656a", "silver": "#bcc8d2", "gold": "#ffc93c",
    "red": "#e2483d", "orange": "#e8984a", "yellow": "#f8cf57", "green": "#5bb062", "dark green": "#3c8a50", "mint": "#9fdcc0", "teal": "#4f9d8f",
    "sky": "#9ed8f5", "blue": "#4a7fd0", "navy": "#34477c", "purple": "#9674c8", "lavender": "#cdb9ec", "pink": "#f6aab4", "coral": "#ef8468"}


def rgb(name):
    """빛깔 이름이나 #rrggbb → 빛 세기(선형) 세 값."""
    text = COLORS.get(name, name)
    return np.array([(int(text[i:i + 2], 16) / 255) ** 2.2 for i in (1, 3, 5)])


def shade(color, k):
    """밝기만 k배(1보다 크면 흰색 쪽으로)."""
    color = np.asarray(color, float)
    return color * k if k <= 1 else color + (1 - color) * (k - 1)


def move(x=0.0, y=0.0, z=0.0):
    m = np.eye(4)
    m[:3, 3] = x, y, z
    return m


def turn(axis, a):
    """axis 'x'·'y'·'z' 둘레로 a(라디안). y는 위에서 볼 때 왼쪽으로, z는 앞(+x)이 들리는 쪽이 더하기."""
    c, s, m = math.cos(a), math.sin(a), np.eye(4)
    i, j = {"x": (1, 2), "y": (2, 0), "z": (0, 1)}[axis]
    m[i, i], m[j, j], m[j, i], m[i, j] = c, c, s, -s
    return m


def chain(*parts):
    out = parts[0]
    for part in parts[1:]:
        out = out @ part
    return out


def put(m, p):
    return m[:3, :3] @ np.asarray(p, float) + m[:3, 3]


def heading(dx, dz):
    """바닥에서 (dx, dz) 쪽을 보는 y 둘레 각도."""
    return math.atan2(-dz, dx)


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def rise(a, b, x):
    return ease((x - a) / (b - a)) if b > a else float(x >= b)


def between(a, b):
    """조각의 y축을 a → b에 맞추는 행렬(가운데는 두 점의 가운데)과 두 점 사이 거리."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = b - a
    size = float(np.linalg.norm(d))
    y = d / size if size > 1e-9 else np.array([0.0, 1, 0])
    side = np.array([0.0, 0, 1]) if abs(y[2]) < .9 else np.array([1.0, 0, 0])
    x = np.cross(y, side)
    x /= np.linalg.norm(x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, np.cross(x, y), (a + b) / 2
    return m, size


class Kit:
    """조각을 모으는 상자. owner(누구의 것)와 part(몸의 어디)는 카메라가 대상을 찾을 때 쓴다."""

    def __init__(self):
        self.rows, self.owners, self.parts = [], [], []
        self.owner = self.part = ""

    def add(self, kind, m, half, color, mat=MATTE, extra=(0, 0, 0, 0), flags=0):
        half = [max(float(v), 1e-4) for v in half]
        self.rows.append((m[0, 0], m[1, 0], m[2, 0], half[0], m[0, 1], m[1, 1], m[2, 1], half[1], m[0, 2], m[1, 2], m[2, 2], half[2],
                          m[0, 3], m[1, 3], m[2, 3], kind + 8 * flags, color[0], color[1], color[2], mat, *extra))
        self.owners.append(self.owner)
        self.parts.append(self.part)

    def box(self, m, half, color, r=.03, mat=MATTE, flags=0):
        """모서리가 반지름 r로 둥근 상자. half는 반 길이. r이 가장 짧은 반 길이와 같으면 알약 모양이 된다."""
        self.add(BOX, m, half, color, mat, (min(r, min(half) * .999), 0, 0, 0), flags)

    def ball(self, m, half, color, mat=MATTE, flags=0):
        half = (half,) * 3 if np.isscalar(half) else half
        self.add(BALL, m, half, color, mat, flags=flags)

    def rod(self, m, low, high, half, color, r=.012, mat=MATTE, flags=0):
        """y축 기둥: 아래 반지름 low, 위 반지름 high, 반 높이 half. high가 거의 0이면 고깔."""
        big = max(low, high)
        self.add(ROD, m, (big, half, big), color, mat, (r, low, high, 0), flags)

    def tub(self, m, low, high, half, color, wall=.02, r=.008, mat=MATTE, flags=0):
        """속이 빈 그릇(위가 열림). 바닥 두께도 wall."""
        big = max(low, high)
        self.add(TUB, m, (big, half, big), color, mat, (r, low, high, wall), flags)

    def limb(self, a, b, r, color, mat=MATTE, flat=1.0):
        """a에서 b까지 알약 모양 마디."""
        m, size = between(a, b)
        self.box(m, (r, size / 2 + r, r * flat), color, r * min(flat, 1), mat)

    def join(self, other, m, scale=1.0):
        """다른 상자에 제 크기 1로 만든 것을 scale배로 m 자리에 옮겨 담는다."""
        if not other.rows:
            return
        rows = other.array()
        rows[:, 12:15] = rows[:, 12:15] * scale @ m[:3, :3].T + m[:3, 3]
        for a in (0, 4, 8):
            rows[:, a:a + 3] = rows[:, a:a + 3] @ m[:3, :3].T
        rows[:, [3, 7, 11, 20, 21, 22, 23]] *= scale
        self.rows.extend(rows.tolist())
        self.owners.extend(self.owner or name for name in other.owners)
        self.parts.extend(other.parts)

    def array(self):
        return np.array(self.rows, float).reshape(-1, ROW)

    def __len__(self):
        return len(self.rows)


def stretch(rows, grow, off):
    """제자리에서 축마다 grow배로 늘이고 off만큼 옮긴다. 비스듬한 조각은 제 축의 길이만 바뀐다(찌그러지지 않는다)."""
    out = np.array(rows, float)
    long_ = np.stack([np.linalg.norm(out[:, a:a + 3] * grow, axis=1) for a in (0, 4, 8)], 1)
    round_ = np.isin(out[:, 15].astype(int) % 8, (ROD, TUB))
    wide = long_[:, [0, 2]].mean(1)
    long_[round_, 0] = long_[round_, 2] = wide[round_]
    out[:, 12:15] = out[:, 12:15] * grow + off
    out[:, [3, 7, 11]] *= long_
    out[:, 20] *= long_.min(1)
    out[:, 21:23] *= wide[:, None]
    out[:, 23] *= long_.min(1)
    return out


def changed(row, state, size=1.0):
    """조각 하나에 변화(change.State)를 준다: 조각의 제 축에서 늘이고, 제 가운데에서 돌리고, 옮긴다. size: 물건의 크기."""
    out = np.array(row, float)
    axes = out[[0, 1, 2, 4, 5, 6, 8, 9, 10]].reshape(3, 3).T  # 세로줄이 조각의 축
    kind, grow = int(out[15]) % 8, np.array(state.grow, float)
    if kind in (ROD, TUB):
        grow[0] = grow[2] = (grow[0] + grow[2]) / 2
    out[12:15] += axes @ state.off + size * np.array([state.shift[2], state.shift[1] + state.bob, -state.shift[0]])
    out[[0, 1, 2, 4, 5, 6, 8, 9, 10]] = (axes @ state.turn[:3, :3]).T.reshape(-1)
    out[[3, 7, 11]] *= grow
    out[21:23] *= grow[0]
    out[[20, 23]] *= grow.min()
    return out


def bounds(rows):
    """조각마다 세계 좌표 상자(가장 작은 점, 가장 큰 점)."""
    axes, half = rows[:, [0, 1, 2, 4, 5, 6, 8, 9, 10]].reshape(-1, 3, 3), rows[:, [3, 7, 11]]
    kind, r = rows[:, 15].astype(int) % 8, rows[:, 20]
    box = np.abs(axes * (half - r[:, None])[:, :, None]).sum(1) + r[:, None]
    ball = np.sqrt(((axes * half[:, :, None]) ** 2).sum(1))
    up = np.abs(axes[:, 1])
    rod = up * half[:, 1:2] + np.sqrt(np.maximum(1 - up ** 2, 0)) * half[:, :1]
    reach = np.where((kind == BOX)[:, None], box, np.where((kind == BALL)[:, None], ball, rod))
    centre = rows[:, 12:15]
    return centre - reach, centre + reach


def support(rows, way, spot=False):
    """조각들이 원점에서 way 쪽으로 가장 멀리 나온 길이. spot이면 그 점. 기둥·그릇은 두 끝의 동그라미로 잰다(bounds보다 꼭 맞다)."""
    best, at = -np.inf, None
    for row in rows:
        axes, half, c, kind, r = row[[0, 1, 2, 4, 5, 6, 8, 9, 10]].reshape(3, 3), row[[3, 7, 11]], row[12:15], int(row[15]) % 8, row[20]
        d = axes @ way
        if kind == BOX:
            p = c + (np.sign(np.round(d, 9)) * (half - r)) @ axes + way * r
        elif kind == BALL:
            p = c + (half * half * d / max(np.linalg.norm(half * d), 1e-9)) @ axes
        else:
            out = way - axes[1] * d[1]
            out = out / max(np.linalg.norm(out), 1e-9) if np.linalg.norm(out) > 1e-6 else out * 0
            p = max((c + s * half[1] * axes[1] + out * wide for s, wide in ((-1, row[21]), (1, row[22]))), key=lambda q: q @ way)
        if p @ way > best:
            best, at = float(p @ way), p
    return at if spot else best


def swing(a, b, k):
    """회전 a에서 b로 k만큼 돌린 회전(가장 짧은 길로)."""
    if k >= 1:
        return b
    r = b @ a.T
    angle = math.acos(min(max((np.trace(r) - 1) / 2, -1), 1))
    axis = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]])
    if angle < 1e-6 or np.linalg.norm(axis) < 1e-9:
        return a if k < .5 else b
    x, y, z = axis / np.linalg.norm(axis)
    skew, w = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]]), angle * k
    return (np.eye(3) + math.sin(w) * skew + (1 - math.cos(w)) * skew @ skew) @ a
