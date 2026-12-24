"""속이 드러나는 장면의 뒤 그림(이슈 #140): 앞 그림을 Codex에 넣어 앞쪽 껍데기만 자른 그림을 받고, 자리를 확인한다.

자리 확인(fit): 뒤 그림을 앞 그림과 같은 크기로 두고, 바뀐 곳 바깥(배경·손)이 앞 그림과 맞는지 잰다. 조금 밀리거나 커졌으면
이동·확대로 맞춰 저장하고, 많이 다르면 한 번 더 만든다. 그래도 안 되면 뒤 그림 없이 간다(편을 막지 않는다).

재는 법: 두 그림을 폭 270으로 줄여 흐리게 한 뒤 칸(10px)마다 색 차이를 본다. 가장 큰 바뀐 칸 덩어리가 '드러난 속'이고, 그 밖에 바뀐
칸이 많거나(어긋나면 윤곽을 따라 가는 띠가 생긴다) 화면 가장자리가 바뀌었으면 어긋난 그림이다. 맞추기 값은 특징점(ORB)으로 구하고,
맞춘 것이 더 나을 때만 쓴다. 특징점이 맞춰 줄 범위보다 많이 움직였다고 하면 그것만으로 어긋난 그림이다.
기준값은 코드로 만든 그림으로 정했다. 실제 그림은 `python -m app.shortform.after`로 재 볼 수 있다(맨 아래).
"""

import io
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.ai.base import AIError
from app.shortform import providers

logger = logging.getLogger("worker")

TRIES = 2  # 많이 다르면 한 번 더
WORK_W = 270
CELL = 10
CHANGED = 20.0  # 칸 평균 색 차이(0~255)가 이보다 크면 바뀐 칸
OUTSIDE_MAX = 0.06  # 드러난 속 바깥에서 바뀐 칸의 비율 상한
EDGE_CELLS, EDGE_MAX = 2, 0.2  # 화면 가장자리 칸 수와, 그 가운데 바뀐 칸의 비율 상한(배경은 그대로여야 한다)
CHANGE_MIN, CHANGE_MAX = 0.01, 0.75  # 드러난 속이 화면에서 차지하는 비율
SHIFT_MAX = 0.06  # 맞춰 줄 이동(폭 대비)
SCALE_MAX = 0.08  # 맞춰 줄 확대·축소
ROTATE_MAX = 0.02  # 라디안(약 1도). 넘으면 이동·확대로 맞출 수 없는 그림
PAIRS_MIN = 12  # 맞추기 값을 믿을 특징점 짝 수

NOT_ALIGNED = "속 그림이 앞 그림과 자리가 맞지 않았어요"
NO_CHANGE = "속 그림에 속이 드러나지 않았어요"
ALL_CHANGED = "속 그림이 앞 그림과 너무 달랐어요"


@dataclass(frozen=True)
class Fit:
    ok: bool
    reason: str = ""
    data: bytes = b""  # 자리를 맞춘 PNG(앞 그림과 같은 크기)
    size: tuple[int, int] = (0, 0)
    measured: dict = field(default_factory=dict)  # 기록용: changed·outside·edge(비율), far, dx·dy(px), scale


@dataclass(frozen=True)
class AfterResult:
    fit: Fit
    spent: providers.ImageResult | None = None  # 부른 만큼의 값(실패해도 적는다). 한 번도 그리지 못했으면 None


def _small(rgb: np.ndarray) -> np.ndarray:
    height = round(rgb.shape[0] * WORK_W / rgb.shape[1])
    return cv2.GaussianBlur(cv2.resize(rgb, (WORK_W, height), interpolation=cv2.INTER_AREA), (0, 0), 1.5).astype(np.float32)


def _compare(front: np.ndarray, after: np.ndarray) -> tuple[float, float, float]:
    """(드러난 속이 차지하는 비율, 그 바깥에서 바뀐 칸의 비율, 화면 가장자리에서 바뀐 칸의 비율). 두 그림은 _small을 거친 것."""
    diff = np.abs(front - after).mean(axis=2)
    rows, cols = diff.shape[0] // CELL, diff.shape[1] // CELL
    cells = diff[:rows * CELL, :cols * CELL].reshape(rows, CELL, cols, CELL).mean(axis=(1, 3)) > CHANGED
    edge = np.ones_like(cells)
    edge[EDGE_CELLS:-EDGE_CELLS, EDGE_CELLS:-EDGE_CELLS] = False
    at_edge = float(cells[edge].mean())
    three = np.ones((3, 3), np.uint8)
    solid = cv2.morphologyEx(cells.astype(np.uint8), cv2.MORPH_OPEN, three)  # 가는 띠를 뺀 덩어리
    near = cv2.dilate(solid, three)  # 조금 떨어진 덩어리는 같은 속으로 본다
    _, labels = cv2.connectedComponents(near, connectivity=8)
    counts = np.bincount(labels[solid > 0], minlength=2)
    if counts.sum() == 0:
        return 0.0, float(cells.mean()), at_edge
    part = ((labels == int(counts[1:].argmax()) + 1) & (solid > 0)).astype(np.uint8)
    inside = cv2.dilate(part, three) > 0
    return float((cells & inside).mean()), float((cells & ~inside).sum() / max(1, (~inside).sum())), at_edge


def _shift(front: np.ndarray, after: np.ndarray) -> tuple[np.ndarray | None, bool]:
    """(뒤 그림을 앞 그림 자리로 옮기는 2×3 행렬(이동·확대만), 많이 어긋났는지). 구할 수 없거나 맞춰 줄 범위를 넘으면 행렬은 None."""
    orb = cv2.ORB_create(3000, fastThreshold=7)
    side = 720 / front.shape[1]
    grays = [cv2.cvtColor(cv2.resize(x, None, fx=side, fy=side, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
             for x in (front, after)]
    (k1, d1), (k2, d2) = (orb.detectAndCompute(g, None) for g in grays)
    if d1 is None or d2 is None:
        return None, False
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(d2, d1)
    limit = 720 * (SHIFT_MAX + SCALE_MAX) * 1.5  # 멀리 떨어진 짝은 같은 자리일 수 없다
    pairs = [(k2[m.queryIdx].pt, k1[m.trainIdx].pt) for m in matches]
    pairs = [(a, b) for a, b in pairs if np.hypot(a[0] - b[0], a[1] - b[1]) <= limit]
    if len(pairs) < PAIRS_MIN:
        return None, False
    source, target = (np.float32([p[i] for p in pairs]) for i in (0, 1))
    matrix, used = cv2.estimateAffinePartial2D(source, target, method=cv2.RANSAC, ransacReprojThreshold=2.0, maxIters=4000)
    if matrix is None:
        return None, False
    sure = int(used.sum()) >= max(PAIRS_MIN, 0.3 * len(pairs))
    scale = float(np.hypot(matrix[0, 0], matrix[1, 0]))
    if abs(scale - 1) > SCALE_MAX or abs(float(np.arctan2(matrix[1, 0], matrix[0, 0]))) > ROTATE_MAX:
        return None, sure
    # 가운데에서 잰 이동(왼쪽 위 기준 값은 확대에 휩쓸린다)
    center = np.array([grays[0].shape[1] / 2, grays[0].shape[0] / 2])
    move = (matrix[:, :2] @ center + matrix[:, 2] - center) / side
    if max(abs(move)) > SHIFT_MAX * front.shape[1]:
        return None, sure
    middle = center / side
    return np.array([[scale, 0, middle[0] - scale * middle[0] + move[0]], [0, scale, middle[1] - scale * middle[1] + move[1]]]), False


def fit(front_path: Path, data: bytes) -> Fit:
    """뒤 그림(파일 내용)을 앞 그림 자리에 맞춘다. 못 여는 그림은 ok=False."""
    try:
        with Image.open(front_path) as image:
            front = np.asarray(image.convert("RGB"))
        with Image.open(io.BytesIO(data)) as image:
            image = image.convert("RGB")
            if image.size != (front.shape[1], front.shape[0]):
                image = image.resize((front.shape[1], front.shape[0]), Image.Resampling.LANCZOS)
            after = np.asarray(image)
    except Exception:
        return Fit(False, "그림 파일을 열 수 없었어요")
    size = (front.shape[1], front.shape[0])
    small = _small(front)
    best, moved = _compare(small, _small(after)), np.array([[1.0, 0, 0], [0, 1.0, 0]])
    matrix, far = _shift(front, after)
    if matrix is not None:
        warped = cv2.warpAffine(after, matrix, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        inside = cv2.warpAffine(np.full(after.shape[:2], 255, np.uint8), matrix, size, flags=cv2.INTER_NEAREST) > 0
        warped = np.where(inside[..., None], warped, front)  # 옮기며 빈 가장자리는 앞 그림으로
        score = _compare(small, _small(warped))
        if sum(score) < sum(best):  # 바뀐 칸이 줄 때만
            after, best, moved = warped, score, matrix
    changed, outside, at_edge = best
    center = (size[0] / 2, size[1] / 2)
    measured = {"changed": round(changed, 3), "outside": round(outside, 3), "edge": round(at_edge, 3), "far": far, "scale": round(float(moved[0, 0]), 4),
                "dx": round(float(moved[0, 0] * center[0] + moved[0, 2] - center[0]), 1),
                "dy": round(float(moved[1, 1] * center[1] + moved[1, 2] - center[1]), 1)}
    reason = (ALL_CHANGED if changed > CHANGE_MAX else NOT_ALIGNED if far or outside > OUTSIDE_MAX or at_edge > EDGE_MAX
              else NO_CHANGE if changed < CHANGE_MIN else "")
    if reason:
        return Fit(False, reason, size=size, measured=measured)
    out = io.BytesIO()
    Image.fromarray(after).save(out, "PNG")
    return Fit(True, data=out.getvalue(), size=size, measured=measured)


def make(front: Path, reveal: str, look: str, log: dict | None = None) -> AfterResult:
    """뒤 그림 한 장(많이 다르면 한 번 더). 던지지 않는다: 로그인·한도·시간 초과를 포함한 모든 실패는 까닭(fit.reason)으로 돌려준다.
    뒤 그림은 없어도 되는 것이라, 한도가 풀릴 때까지 편을 세워 두지 않는다."""
    spent = None
    result = Fit(False, "만들지 못했어요")
    for attempt in range(1, TRIES + 1):
        try:
            image = providers.make_after(front, reveal, look)
        except (AIError, providers.ProviderOff) as exc:
            logger.warning(f"shortform after picture failed (try {attempt}): {type(exc).__name__}: {exc}", extra=log or {})
            result = Fit(False, str(exc).split("[다시 그리기]")[0].strip())
            if type(exc) is not AIError:  # 로그인·한도·시간 초과는 바로 또 해도 같다
                break
            continue
        spent = image if spent is None else replace(image, cost_usd=spent.cost_usd + image.cost_usd,
                                                    quantity=spent.quantity + image.quantity)
        result = fit(front, image.data)
        logger.info(f"shortform after picture try {attempt}: {'ok' if result.ok else result.reason} {result.measured}", extra=log or {})
        if result.ok:
            break
    return AfterResult(result, spent)


def main(argv: list[str] | None = None) -> int:
    """실제 그림으로 재 보기(DB를 쓰지 않는다):
    python -m app.shortform.after make 앞.png "Inside, ..." 뒤.png [render3d]   # Codex로 만들고 맞춘 뒤 저장
    python -m app.shortform.after check 앞.png 뒤.png                           # 이미 있는 두 그림의 자리만 잰다"""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "check":
        result = fit(Path(args[1]), Path(args[2]).read_bytes())
    elif len(args) in (4, 5) and args[0] == "make":
        logging.basicConfig(level=logging.INFO)
        result = make(Path(args[1]), args[2], args[4] if len(args) == 5 else "photo").fit
        if result.ok:
            Path(args[3]).write_bytes(result.data)
    else:
        print(main.__doc__)
        return 2
    print("맞음" if result.ok else f"안 맞음: {result.reason}", result.measured)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
