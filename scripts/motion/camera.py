"""카메라 식. 셰이더와 같은 식을 CPU에서도 계산해, 그림 밖(늘어진 가장자리)이 보이지 않을 만큼만 미리 확대한다."""


def ease(kind, x):
    x = min(max(x, 0.0), 1.0)
    s = x * x * (3 - 2 * x)
    return {"linear": x, "inout": s, "in": x * x, "out": 1 - (1 - x) ** 2}.get(kind, .5 * (x + s))


def state(camera, t):
    """장면 안 위치 t(0~1) → (다가감 z, 창 이동 x·y, 사용자 확대)."""
    e = ease(camera["ease"], (t - camera["start"]) / (camera["end"] - camera["start"]))
    push = camera["push"]
    z = push * e if push >= 0 else -push * (1 - e)  # 물러남 = 다가간 채 시작해 뒤로
    z0, z1 = camera["zoom"]
    return z, camera["pan"][0] * (e - .5), camera["pan"][1] * (e - .5), z0 * (z1 / z0) ** e


def view(camera, t, base):
    """셰이더에 넣을 값: z, 총 확대 B, 고정점 f(화면), 중심 C(그림), 시차 이동 mv."""
    z, px, py, zoom = state(camera, t)
    fx, fy = camera["focus"][0] - .5, camera["focus"][1] - .5
    b = base * zoom
    return {"z": z, "B": b, "f": (fx, fy), "C": (.5 + fx * (1 - 1 / b) + px, .5 + fy * (1 - 1 / b) + py),
            "mv": (-px * .8, -py * .8)}


def place(v, s, q=.5):
    """그림 좌표 s(0~1) → 화면 좌표(0~1). v는 view의 값, q는 그 자리의 깊이. 셰이더 cam()의 거꾸로."""
    return tuple(((s[i] - v["C"][i]) * v["B"] - v["f"][i]) * (1 + v["z"] * q) + v["f"][i] + v["mv"][i] * (q - .4) + .5 for i in (0, 1))


def spot(v, p, q=.5):
    """화면 좌표 p(0~1) → 그림 좌표(0~1)."""
    return tuple(((p[i] - .5 - v["f"][i] - v["mv"][i] * (q - .4)) / (1 + v["z"] * q) + v["f"][i]) / v["B"] + v["C"][i] for i in (0, 1))


def reach(camera, base, depths=(0., .5, 1.)):
    """그림 가장자리를 얼마나 넘는지(0 이하면 안전)."""
    worst = -1.
    for i in range(17):
        v = view(camera, i / 16, base)
        for q in depths:
            for axis in (0, 1):
                for p in (-.5, .5):
                    s = ((p - v["f"][axis] - v["mv"][axis] * (q - .4)) / (1 + v["z"] * q) + v["f"][axis]) / v["B"] + v["C"][axis]
                    worst = max(worst, abs(s - .5) - .5)
    return worst


def base_zoom(camera, margin=.004):
    lo, hi = 1.0, 2.5
    if reach(camera, lo) <= -margin:
        return lo
    for _ in range(24):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if reach(camera, mid) <= -margin else (mid, hi)
    return hi
