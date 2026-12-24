"""속이 드러나는 장면의 뒤 그림(이슈 #140): 앞 그림을 Codex에 넣어 앞쪽 껍데기만 자른 그림을 받고, 자리를 확인한다.

자리 확인(fit): 뒤 그림을 앞 그림과 같은 크기로 두고, 바뀐 곳 바깥(배경·손)이 앞 그림과 맞는지 잰다. 조금 밀리거나 커졌으면
이동·확대로 맞춰 저장하고, 많이 다르면 한 번 더 만든다. 그래도 안 되면 뒤 그림 없이 간다(편을 막지 않는다).

재는 법:
1. 윤곽선(_align): 앞 그림의 윤곽선 점들이 뒤 그림의 윤곽선에 가장 잘 얹히는 이동·확대를 찾는다. 드러난 속에서는 윤곽선이 사라지지만
   어디에 두어도 똑같이 사라지므로 답을 흔들지 않는다. 매끈한 물체 하나뿐인 그림(3D 느낌)에서도 된다.
2. 색(_changes): 맞춘 뒤 폭 270으로 줄여 칸(10px)마다 색 차이를 본다. 가장 큰 바뀐 칸 덩어리가 '드러난 속'이다. 그 밖에 바뀐 칸이 많거나,
   드러난 속 바깥의 윤곽선이 뒤 그림에 남아 있지 않으면 어긋난 그림이다. 윤곽선이 거의 없어 잴 수 없어도 어긋난 것으로 본다.
기준값은 코드로 만든 그림으로 정했다. 실제 그림은 `python -m app.shortform.after`로 재 볼 수 있다(맨 아래).
"""

import io
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.ai.base import AIAuthError, AIError, AIQuotaError
from app.shortform import providers

logger = logging.getLogger("worker")

TRIES = 2  # 많이 다르면 한 번 더
WORK_W = 270
CELL = 10
CHANGED = 20.0  # 칸 평균 색 차이(0~255)가 이보다 크면 바뀐 칸
OUTSIDE_MAX = 0.06  # 드러난 속 바깥에서 바뀐 칸의 비율 상한
CHANGE_MIN, CHANGE_MAX = 0.01, 0.75  # 드러난 속이 화면에서 차지하는 비율
SHIFT_MAX = 0.06  # 맞춰 줄 이동(폭 대비)
SCALE_MAX = 0.08  # 맞춰 줄 확대·축소
LOOK_SHIFT, LOOK_SCALE = 0.12, 0.16  # 찾아보는 범위(맞춰 줄 범위보다 넓게: 많이 어긋난 것을 알아보려고)
POINTS_MAX, POINTS_MIN = 2500, 60  # 윤곽선 점 수(너무 적으면 잴 수 없다)
NEAR = 3.0  # 폭 540에서 이만큼(px) 안이면 같은 윤곽선
KEPT_MIN = 0.7  # 드러난 속 바깥의 앞 그림 윤곽선 가운데 뒤 그림에도 있어야 하는 비율

NOT_ALIGNED = "속 그림이 앞 그림과 자리가 맞지 않았어요"
NO_CHANGE = "속 그림에 속이 드러나지 않았어요"
ALL_CHANGED = "속 그림이 앞 그림과 너무 달랐어요"


@dataclass(frozen=True)
class Fit:
    ok: bool
    reason: str = ""
    data: bytes = b""  # 자리를 맞춘 PNG(앞 그림과 같은 크기)
    size: tuple[int, int] = (0, 0)
    measured: dict = field(default_factory=dict)  # 기록용: changed·outside·kept(비율), dx·dy(px), scale


@dataclass(frozen=True)
class AfterResult:
    fit: Fit
    spent: providers.ImageResult | None = None  # 부른 만큼의 값(실패해도 적는다). 한 번도 그리지 못했으면 None
    blocked: bool = False  # 로그인·한도 오류: 이 편의 남은 뒤 그림도 지금은 해 봐야 안 된다


def _resize(rgb: np.ndarray, width: int) -> np.ndarray:
    return cv2.resize(rgb, (width, round(rgb.shape[0] * width / rgb.shape[1])), interpolation=cv2.INTER_AREA)


def _outline(rgb: np.ndarray, width: int) -> np.ndarray:
    """윤곽선 그림(0/255)."""
    gray = cv2.GaussianBlur(cv2.cvtColor(_resize(rgb, width), cv2.COLOR_RGB2GRAY), (0, 0), 1.2)
    return cv2.Canny(gray, 12, 36)


def _points(outline: np.ndarray) -> np.ndarray:
    """윤곽선 점들(x, y). 많으면 고르게 솎는다."""
    ys, xs = np.nonzero(outline)
    step = max(1, len(xs) // POINTS_MAX)
    return np.stack([xs, ys], axis=1).astype(np.float32)[::step]


def _away(outline: np.ndarray, cap: float) -> np.ndarray:
    """자리마다 가장 가까운 윤곽선까지의 거리(cap까지)."""
    return np.minimum(cv2.distanceTransform(255 - outline, cv2.DIST_L2, 5), cap).astype(np.float32)


def _search(points: np.ndarray, away: np.ndarray, shifts_x, shifts_y, scales) -> tuple[float, float, float, float]:
    """앞 그림 점들을 뒤 그림 자리로 옮겨 볼 때 평균 거리가 가장 작은 (거리, dx, dy, scale). 확대는 가운데 기준."""
    height, width = away.shape
    center = np.array([width / 2, height / 2], np.float32)
    dx, dy = np.meshgrid(np.asarray(shifts_x, np.float32), np.asarray(shifts_y, np.float32))
    best = (float("inf"), 0.0, 0.0, 1.0)
    for scale in scales:
        moved = (points - center) * scale + center
        xs, ys = moved[:, 0, None] + dx.ravel(), moved[:, 1, None] + dy.ravel()
        # 화면 밖으로 나간 점은 가장 먼 값
        cost = cv2.remap(away, xs.astype(np.float32), ys.astype(np.float32), cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=float(away.max())).mean(axis=0)
        k = int(cost.argmin())
        if cost[k] < best[0]:
            best = (float(cost[k]), float(dx.ravel()[k]), float(dy.ravel()[k]), float(scale))
    return best


def _align(front: np.ndarray, after: np.ndarray) -> tuple[float, float, float] | None:
    """뒤 그림이 앞 그림에서 얼마나 옮겨지고(dx, dy: 폭 대비) 커졌는지(scale). 윤곽선이 거의 없으면 None."""
    points = _points(_outline(front, WORK_W))
    if len(points) < POINTS_MIN:
        return None
    away = _away(_outline(after, WORK_W), 6.0)
    reach = round(WORK_W * LOOK_SHIFT)
    shifts = np.arange(-reach, reach + 1, 2)
    still = _search(points, away, [0], [0], [1.0])
    found = _search(points[::3], away, shifts, shifts, np.arange(1 - LOOK_SCALE, 1 + LOOK_SCALE + 0.001, 0.02))
    found = (_search(points, away, [found[1]], [found[2]], [found[3]])[0], *found[1:])
    start = still if still[0] <= found[0] * 1.1 else found  # 거의 같으면 제자리
    # 폭 540에서 조금씩 다시
    fine_w = WORK_W * 2
    points, away = _points(_outline(front, fine_w)), _away(_outline(after, fine_w), 6.0)
    near = np.arange(-3, 3.1, 0.5)
    fine = _search(points, away, start[1] * 2 + near, start[2] * 2 + near, start[3] + np.arange(-0.012, 0.0121, 0.003))
    still = _search(points, away, [0], [0], [1.0])
    if still[0] <= fine[0] * 1.03 + 0.01:
        return 0.0, 0.0, 1.0
    return fine[1] / fine_w, fine[2] / fine_w, fine[3]


def _changes(front: np.ndarray, after: np.ndarray) -> tuple[float, float, np.ndarray]:
    """(드러난 속이 차지하는 비율, 그 바깥에서 바뀐 칸의 비율, 드러난 속 칸)."""
    small = [cv2.GaussianBlur(_resize(x, WORK_W), (0, 0), 1.5).astype(np.float32) for x in (front, after)]
    diff = np.abs(small[0] - small[1]).mean(axis=2)
    rows, cols = diff.shape[0] // CELL, diff.shape[1] // CELL
    cells = diff[:rows * CELL, :cols * CELL].reshape(rows, CELL, cols, CELL).mean(axis=(1, 3)) > CHANGED
    three = np.ones((3, 3), np.uint8)
    solid = cv2.morphologyEx(cells.astype(np.uint8), cv2.MORPH_OPEN, three) > 0  # 가는 띠를 뺀 덩어리
    count, labels = cv2.connectedComponents(cv2.dilate(solid.astype(np.uint8), three), connectivity=8)
    if count < 2:
        return 0.0, float(cells.mean()), np.zeros_like(cells)
    sizes = [int((solid & (labels == k)).sum()) for k in range(1, count)]
    main = int(np.argmax(sizes)) + 1
    spans = {k: [np.nonzero((labels == k).any(axis=axis))[0] for axis in (0, 1)] for k in range(1, count)}
    inside = np.zeros_like(cells)
    for k in range(1, count):
        # 옆이나 위아래로 나란한 덩어리(칸막이로 나뉜 두 창)는 같은 속으로 본다. 외딴 곳은 배경이 바뀐 것
        beside = any(np.isin(spans[k][axis], spans[main][axis]).mean() >= 0.5 for axis in (0, 1))
        if k == main or beside:
            inside |= solid & (labels == k)
    inside = cv2.dilate(inside.astype(np.uint8), three) > 0
    return float((cells & inside).mean()), float((cells & ~inside).sum() / max(1, (~inside).sum())), inside


def _kept(front: np.ndarray, after: np.ndarray, inside: np.ndarray) -> float:
    """드러난 속 바깥에서 앞 그림의 윤곽선이 뒤 그림에도 남아 있는 비율. 바깥에 윤곽선이 거의 없으면 0(잴 수 없음)."""
    width = WORK_W * 2
    points = _points(_outline(front, width))
    cell = np.minimum(points[:, ::-1] // (CELL * 2), np.array(inside.shape) - 1).astype(int)
    points = points[~inside[cell[:, 0], cell[:, 1]]].astype(int)
    if len(points) < POINTS_MIN:
        return 0.0
    return float((_away(_outline(after, width), 100.0)[points[:, 1], points[:, 0]] <= NEAR).mean())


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
    size = width, height = front.shape[1], front.shape[0]
    moved = _align(front, after)
    if moved is None:
        return Fit(False, NOT_ALIGNED, size=size)
    dx, dy, scale = moved[0] * width, moved[1] * width, moved[2]
    measured = {"dx": round(dx, 1), "dy": round(dy, 1), "scale": round(scale, 4)}
    if max(abs(moved[0]), abs(moved[1])) > SHIFT_MAX or abs(scale - 1) > SCALE_MAX:
        return Fit(False, NOT_ALIGNED, size=size, measured=measured)
    if (dx, dy, scale) != (0.0, 0.0, 1.0):
        # 앞 그림 자리 → 뒤 그림 자리(WARP_INVERSE_MAP). 옮기며 빈 가장자리는 앞 그림으로
        matrix = np.array([[scale, 0, width / 2 * (1 - scale) + dx], [0, scale, height / 2 * (1 - scale) + dy]])
        filled = cv2.warpAffine(np.full((height, width), 255, np.uint8), matrix, size, flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
        after = cv2.warpAffine(after, matrix, size, flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        after = np.where(filled[..., None] > 0, after, front)
    changed, outside, inside = _changes(front, after)
    kept = _kept(front, after, inside)
    measured |= {"changed": round(changed, 3), "outside": round(outside, 3), "kept": round(kept, 3)}
    reason = (ALL_CHANGED if changed > CHANGE_MAX else NOT_ALIGNED if outside > OUTSIDE_MAX or kept < KEPT_MIN
              else NO_CHANGE if changed < CHANGE_MIN else "")
    if reason:
        return Fit(False, reason, size=size, measured=measured)
    out = io.BytesIO()
    Image.fromarray(after).save(out, "PNG")
    return Fit(True, data=out.getvalue(), size=size, measured=measured)


def make(front: Path, reveal: str, look: str, log: dict | None = None) -> AfterResult:
    """뒤 그림 한 장(많이 다르면 한 번 더). 던지지 않는다: 로그인·한도·시간 초과를 포함한 모든 실패는 까닭(fit.reason)으로 돌려준다.
    뒤 그림은 없어도 되는 것이라, 한도가 풀릴 때까지 편을 세워 두지 않는다(나중에 [속 그림 다시]로 만든다)."""
    spent = None
    result = Fit(False, "만들지 못했어요")
    for attempt in range(1, TRIES + 1):
        try:
            image = providers.make_after(front, reveal, look)
        except (AIError, providers.ProviderOff) as exc:
            logger.warning(f"shortform after picture failed (try {attempt}): {type(exc).__name__}: {exc}", extra=log or {})
            result = Fit(False, str(exc).split("[다시 그리기]")[0].strip())
            if isinstance(exc, (AIAuthError, AIQuotaError)):
                return AfterResult(result, spent, blocked=True)
            if type(exc) is not AIError:  # 시간 초과·제공자 꺼짐은 바로 또 해도 같다
                break
            continue
        spent = image if spent is None else replace(image, cost_usd=spent.cost_usd + image.cost_usd,
                                                    quantity=spent.quantity + image.quantity)
        try:
            result = fit(front, image.data)
        except Exception:  # 재다가 난 오류도 뒤 그림 없이 가는 것으로
            logger.warning("shortform after picture check failed", exc_info=True, extra=log or {})
            result = Fit(False, "자리를 재지 못했어요")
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
