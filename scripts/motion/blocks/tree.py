"""조각을 상자 나무(BVH)로 묶고, 그래픽 없이 광선을 쏘아 본다(카메라 가림·시험에 쓴다).

나무는 깊이 먼저 줄 세우고 "빗나가면 건너뛸 자리"를 적어 두어 셰이더가 스택 없이 훑는다. 조각이 300개여도 광선 하나가 보는 것은 수십 개다.
"""

import numpy as np

from . import solid

LEAF = 2


def build(rows):
    """(마디 배열 n×8: 작은 점 xyz·건너뛸 자리·큰 점 xyz·(잎이면 첫 조각×8+개수, 아니면 -1), 조각의 새 차례)."""
    low, high = solid.bounds(rows)
    middle = (low + high) / 2
    nodes, order = [], []

    def grow(ids):
        here = len(nodes)
        a, b = low[ids].min(0), high[ids].max(0)
        nodes.append([*a, 0, *b, -1])
        if len(ids) <= LEAF:
            nodes[here][7] = len(order) * 8 + len(ids)
            order.extend(ids.tolist())
        else:
            best = None
            for axis in range(3):
                way = ids[np.argsort(middle[ids, axis], kind="stable")]
                l1, h1 = np.minimum.accumulate(low[way]), np.maximum.accumulate(high[way])
                l2, h2 = np.minimum.accumulate(low[way][::-1])[::-1], np.maximum.accumulate(high[way][::-1])[::-1]
                d1, d2 = h1[:-1] - l1[:-1], h2[1:] - l2[1:]
                count = np.arange(1, len(way))
                cost = _area(d1) * count + _area(d2) * (len(way) - count)
                k = int(np.argmin(cost))
                if best is None or cost[k] < best[0]:
                    best = cost[k], way, k + 1
            _, way, cut = best
            grow(way[:cut])
            grow(way[cut:])
        nodes[here][3] = len(nodes)
    if len(rows):
        grow(np.arange(len(rows)))
    return np.array(nodes, "f4").reshape(-1, 8), np.array(order, int)


def _area(d):
    return d[:, 0] * d[:, 1] + d[:, 1] * d[:, 2] + d[:, 2] * d[:, 0]


def cast(rows, origin, ways, ghosts=True):
    """광선들이 처음 닿는 (거리, 조각 번호). 안 닿으면 (inf, -1). 둥근 모서리는 상자로 본다(가림을 볼 때는 넉넉하다)."""
    ways = np.atleast_2d(np.asarray(ways, float))
    origin = np.broadcast_to(np.asarray(origin, float), ways.shape)
    if not ghosts:
        keep = np.flatnonzero(rows[:, 15].astype(int) // 8 % 2 == 0)
        t, hit = cast(rows[keep], origin, ways)
        return t, np.where(hit >= 0, keep[hit] if len(keep) else -1, -1)
    if not len(rows):
        return np.full(len(ways), np.inf), np.full(len(ways), -1)
    axes, half = rows[:, [0, 1, 2, 4, 5, 6, 8, 9, 10]].reshape(-1, 3, 3), rows[:, [3, 7, 11]]
    o = np.einsum("nij,rnj->rni", axes, origin[:, None] - rows[None, :, 12:15])
    d = np.einsum("nij,rj->rni", axes, ways)
    with np.errstate(all="ignore"):
        inv = 1 / np.where(np.abs(d) < 1e-12, 1e-12, d)
        near, far = -o * inv - np.abs(inv) * half, -o * inv + np.abs(inv) * half
        t0, t1 = near.max(2), far.min(2)
        # 공은 공으로
        q, e = o / half, d / half
        a, b, c = (e * e).sum(2), (q * e).sum(2), (q * q).sum(2) - 1
        s = b * b - a * c
        t2 = (-b - np.sqrt(np.maximum(s, 0))) / a
    ball = rows[:, 15].astype(int) % 8 == solid.BALL
    t = np.where(ball, np.where((s > 0) & (t2 > 1e-4), t2, np.inf), np.where((t0 <= t1) & (t0 > 1e-4), t0, np.inf))
    hit = t.argmin(1)
    best = t[np.arange(len(t)), hit]
    return best, np.where(np.isfinite(best), hit, -1)
