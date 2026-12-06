"""음악 박자 찾기와 장면 전환 맞추기(편집 효과 '박자 맞춤 컷').

무거운 음악 라이브러리 없이: ffmpeg로 음악을 11025Hz 모노로 풀고, numpy로 짧은 구간(약 23ms)마다 소리 세기를 재서
세기가 갑자기 커지는 곳(onset)을 박자로 본다. 장면 경계를 ±0.3초 안의 가장 가까운 박자로 옮긴다(전체 길이는 그대로).
"""

from pathlib import Path

RATE = 11025
HOP = 256  # 약 23ms
WINDOW = 0.3  # 경계를 옮길 수 있는 거리(초)
MIN_SCENE = 1.0  # 옮긴 뒤에도 장면은 이 길이 이상
MIN_GAP = 0.2  # 박자 사이 최소 간격


def onsets(ffmpeg: str, music: Path, seconds: float, raw: Path) -> list[float]:
    """음악 앞 seconds초의 박자 시각들(초). 읽지 못하면 빈 목록(박자 맞춤 없이 만든다)."""
    import numpy as np

    from app.clips import render

    cmd = [*render.ffmpeg_head(ffmpeg), "-t", f"{seconds:.2f}", "-i", str(music), "-vn", "-ac", "1", "-ar", str(RATE),
           "-f", "s16le", str(raw)]
    proc = render.run_measured(cmd, 120)
    if proc.returncode != 0 or not raw.is_file():
        return []
    try:
        samples = np.fromfile(raw, dtype=np.int16).astype(np.float32) / 32768.0
    finally:
        raw.unlink(missing_ok=True)
    return find_onsets(samples)


def find_onsets(samples, rate: int = RATE) -> list[float]:
    """소리 세기(로그)가 갑자기 커지는 곳. 평균 + 표준편차 0.8배를 넘는 봉우리만."""
    import numpy as np

    count = len(samples) // HOP
    if count < 4:
        return []
    frames = samples[: count * HOP].reshape(count, HOP)
    energy = np.log1p(100 * np.sqrt((frames ** 2).mean(axis=1)))
    rise = np.maximum(np.diff(energy, prepend=energy[0]), 0)
    rise = np.convolve(rise, np.ones(3) / 3, mode="same")
    limit = rise.mean() + 0.8 * rise.std()
    times: list[float] = []
    for i in range(1, count - 1):
        if rise[i] > limit and rise[i] >= rise[i - 1] and rise[i] >= rise[i + 1]:
            at = i * HOP / rate
            if not times or at - times[-1] >= MIN_GAP:
                times.append(round(at, 3))
    return times


def snap(seconds: list[float], beats: list[float], window: float = WINDOW, least: float = MIN_SCENE) -> list[float]:
    """장면 길이들의 경계를 가까운 박자로 옮긴 새 길이들. 마지막 끝(전체 길이)은 그대로."""
    if not beats or len(seconds) < 2:
        return list(seconds)
    bounds, at = [], 0.0
    for value in seconds:
        at += value
        bounds.append(at)
    total = bounds[-1]
    moved, before = [], 0.0
    for index, bound in enumerate(bounds[:-1]):
        after = bounds[index + 1]
        near = [b for b in beats if abs(b - bound) <= window and b - before >= least and after - b >= least]
        new = min(near, key=lambda b: abs(b - bound)) if near else bound
        moved.append(new)
        before = new
    edges = [0.0, *moved, total]
    return [round(edges[i + 1] - edges[i], 3) for i in range(len(seconds))]
