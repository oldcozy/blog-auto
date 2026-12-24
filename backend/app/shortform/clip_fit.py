"""올린 영상 조각을 장면 길이에 맞추기(이슈 #149): 빨리 감기가 아니라 말과 화면의 호흡을 맞춘다.

차례: ① 재생 속도를 SLOW~FAST배 안에서 고르게 바꿔 처음부터 끝까지 보인다 ② 그래도 길면 거의 안 움직이는 구간을 덜어 낸다(이어 붙인 자리가
튀면 그 구간은 두고 다른 곳에서) ③ 그래도 남으면 끝을 자른다. 짧으면 마지막 화면에서 멈춘다 ④ 화면이 가장 크게 바뀌는 때가 강조 낱말과 많이
어긋나면 앞뒤 속도를 같은 범위 안에서 다르게 해 당긴다. 순간이 뚜렷하지 않거나 낱말 시각이 없으면 고르게만 맞춘다.

결과는 매듭 목록 ((원본 초, 화면 초), ...)이다. 화면 초가 같은 두 매듭 사이는 덜어 낸 구간이다. ffmpeg 필터는 clips.render.retime_filter.
늘 올린 원본에서 새로 계산하고 원본 파일은 바꾸지 않는다. 화면을 재는 데는 작은 흑백 화면만 쓴다(60초 조각도 5MB 안팎)."""

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.clips import media, voice as clip_voice
from app.clips import render as clip_render
from app.clips import scenes as limits
from app.config import get_settings

logger = logging.getLogger("worker")

SLOW, FAST = 0.85, 1.25  # 이보다 느리거나 빠르면 늘어지거나 빨리 감기처럼 보인다
SAME = 0.1  # 길이 차이가 이 안이면 그대로 둔다(초)
NOTE_LEAST = 0.05  # 이보다 짧게 잘리거나 멈추는 것은 알리지 않는다(초)
RATE, SMALL = 10, (54, 96)  # 화면 변화를 재는 간격(초당 장)과 크기
CELLS = (6, 8)  # 작은 물건만 움직여도 알게 나눠 보는 칸(가로, 세로 점)
STILL, STILL_CELL = 0.6, 3.0  # 이웃 화면 차이(밝기 0~255, 전체 평균·가장 큰 칸)가 이보다 작으면 멈춘 것
JUMP, JUMP_CELL = 1.5, 6.0  # 이어 붙인 앞뒤 화면 차이가 이보다 크면 튄다
MAX_CUTS = 40  # 덜어 내는 구간은 이만큼까지: 아주 많으면(97개쯤부터) ffmpeg가 필터의 식을 거부한다(#145)
KEEP = 0.3  # 멈춘 구간도 이만큼은 남긴다(초)
MOMENT_LEAST = 2.0  # 순간으로 볼 가장 작은 변화(0.3초 평균)
MOMENT_TIMES, MOMENT_RIVAL = 2.5, 0.75  # 보통 때의 몇 배여야 하는가, 떨어진 다른 변화가 이 비율을 넘으면 뚜렷하지 않다
OFF, GAIN = 0.4, 0.15  # 이만큼 어긋나면 당긴다, 이만큼도 나아지지 않으면 두고 고르게 맞춘다(초)
RAMP = 0.3  # 속도가 바뀌는 동안(초)
EDGE = 0.3  # 순간이 조각 맨 앞뒤 이만큼 안이면 당기지 않는다(초)


@dataclass(frozen=True)
class Fit:
    knots: tuple = ()  # 비면 원래 속도 그대로
    speed: float = 1.0  # 고른 속도
    cut: float = 0.0  # 덜어 낸 멈춘 구간(원본 초)
    trimmed: float = 0.0  # 잘린 끝(원본 초)
    freeze: float = 0.0  # 마지막 화면에서 멈춘 시간(화면 초)
    moment: tuple = ()  # 당겼으면 (낱말 때, 고르게 맞췄을 때의 순간, 당긴 뒤의 순간), 장면 안 초
    failed: bool = False  # 맞추려다 영상 만들기가 실패해 원래 속도로 넣었다

    def as_dict(self) -> dict:
        return {"speed": round(self.speed, 3), "cut": round(self.cut, 2), "trimmed": round(self.trimmed, 2),
                "freeze": round(self.freeze, 2), "moment": [round(at, 2) for at in self.moment], **({"failed": True} if self.failed else {})}


def speed_for(length: float, wanted: float) -> float:
    return min(FAST, max(SLOW, length / wanted)) if wanted > 0 else 1.0


# ---------- 재기 ----------

def frame_span(path: Path, seconds: float) -> tuple[float, float]:
    """(첫 화면에서 마지막 화면까지의 초, 화면 한 장의 초). 소리가 더 긴 파일도 화면만 센다. 못 재면 길이와 30fps로 어림한다."""
    try:
        proc = subprocess.run(
            [media.ffprobe_bin() or "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=60)
        times = [float(line.split(",")[0]) for line in proc.stdout.splitlines() if line and line[0] in "-0123456789"]
        if proc.returncode == 0 and len(times) > 1:
            span = max(times) - min(times)
            return span, span / (len(times) - 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return max(0.0, seconds - 1 / clip_render.FPS), 1 / clip_render.FPS


def look_at(path: Path) -> np.ndarray:
    """조각의 작은 흑백 화면들(초당 RATE장). 못 읽으면 OSError."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        raise OSError("no ffmpeg")
    try:
        proc = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "2", "-i", str(path), "-an", "-vf",
             f"setpts=PTS-STARTPTS,fps={RATE},scale={SMALL[0]}:{SMALL[1]}:flags=area,format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=120)
    except subprocess.SubprocessError as exc:
        raise OSError(str(exc)) from exc
    size = SMALL[0] * SMALL[1]
    count = len(proc.stdout) // size
    if proc.returncode != 0 or count < 2:
        raise OSError(proc.stderr.decode("utf-8", "replace").strip()[-300:] or "no frames")
    return np.frombuffer(proc.stdout[:count * size], dtype=np.uint8).reshape(count, SMALL[1], SMALL[0])


def _apart(one: np.ndarray, two: np.ndarray) -> tuple[float, float]:
    """두 화면의 차이(전체 평균, 가장 많이 바뀐 칸의 평균)."""
    gap = np.abs(one.astype(np.int16) - two.astype(np.int16)).astype(np.float32)
    cells = gap.reshape(SMALL[1] // CELLS[1], CELLS[1], SMALL[0] // CELLS[0], CELLS[0]).mean(axis=(1, 3))
    return float(gap.mean()), float(cells.max())


def changes(seen: np.ndarray) -> list[tuple[float, float]]:
    return [_apart(seen[k], seen[k + 1]) for k in range(len(seen) - 1)]


def moment_of(moved: list[tuple[float, float]]) -> float | None:
    """화면이 가장 크게 바뀌는 때(원본 초). 내내 고르게 흐르거나 비슷한 순간이 또 있으면 None."""
    if len(moved) < 5:
        return None
    level = np.array([mean for mean, _ in moved])
    around = np.convolve(level, np.ones(3) / 3, mode="same")
    peak = int(around.argmax())
    far = np.abs(np.arange(len(around)) - peak) > 0.5 * RATE
    if around[peak] < MOMENT_LEAST or around[peak] < MOMENT_TIMES * float(np.median(around)):
        return None
    if far.any() and float(around[far].max()) > MOMENT_RIVAL * around[peak]:
        return None
    near = range(max(0, peak - 1), min(len(level), peak + 2))
    return float(sum((k + 1) * level[k] for k in near) / sum(level[k] for k in near)) / RATE


def still_cuts(seen: np.ndarray, moved: list[tuple[float, float]], need: float) -> list[tuple[float, float]]:
    """need초만큼 덜어 낼 멈춘 구간들 [(시작, 끝)](원본 초, 시각 차례). 긴 구간부터 가운데를 덜고 앞뒤는 남긴다."""
    runs, start = [], None
    for k, (mean, cell) in enumerate([*moved, (np.inf, np.inf)]):
        if mean < STILL and cell < STILL_CELL:
            start = k if start is None else start
        elif start is not None:
            runs.append((start, k))
            start = None
    cuts = []
    for first, last in sorted(runs, key=lambda run: run[0] - run[1]):
        size = min((last - first) / RATE - KEEP, need)
        if size < 1 / clip_render.FPS:
            continue
        middle = (first + last) / 2 / RATE
        begin, end = middle - size / 2, middle + size / 2
        mean, cell = _apart(seen[int(begin * RATE)], seen[min(len(seen) - 1, int(np.ceil(end * RATE)))])
        if mean > JUMP or cell > JUMP_CELL:
            continue
        cuts.append((begin, end))
        need -= size
        if need < 1e-6 or len(cuts) >= MAX_CUTS:
            break
    return sorted(cuts)


def cue_times(scenes: list[dict], words: list | None, voice_seconds: float, starts: list[float]) -> list[float | None]:
    """장면마다 강조 낱말(==…==, 없으면 마지막 낱말)이 말해지기 시작하는 때(장면 안 초). 실제로 알아들은 낱말이 아니면 None."""
    tokens, owner = [], []
    for index, scene in enumerate(scenes):
        for chunk in limits.chunk_words(str(scene.get("text") or "")):
            tokens += chunk
            owner += [index] * len(chunk)
    found: list[float | None] = [None] * len(scenes)
    if not words or not tokens:
        return found
    times, ratio = clip_voice._token_times(tokens, words, voice_seconds)
    if ratio < clip_voice.MATCH_MIN:
        return found
    for index in range(len(scenes)):
        mine = [k for k, scene in enumerate(owner) if scene == index]
        if not mine:
            continue
        key = next((k for k in mine if "==" in tokens[k]), mine[-1])
        at = times[key][0]
        if any(abs(float(word[1]) - at) <= 0.15 or float(word[1]) <= at < float(word[2]) for word in words):
            found[index] = at - starts[index]
    return found


# ---------- 맞추기 ----------

def _pull(moment: float, length: float, wanted: float, cue: float) -> float | None:
    """순간을 낱말 쪽으로 당긴 화면 초. 범위 안에서 갈 수 있는 데까지 가고, 거의 나아지지 않으면 None."""
    low = max(moment / FAST, wanted - (length - moment) / SLOW)
    high = min(moment / SLOW, wanted - (length - moment) / FAST)
    even = moment * wanted / length
    if abs(even - cue) <= OFF or low > high:
        return None
    at = min(high, max(low, cue))
    if abs(even - cue) - abs(at - cue) < GAIN or not RAMP / 2 < at < wanted - RAMP / 2:
        return None
    return at


def _curve(moment: float, at: float, length: float, wanted: float) -> list[tuple[float, float]]:
    """앞은 moment/at배, 뒤는 나머지 속도. at을 가운데로 RAMP초 동안 속도를 잇는다. 매듭 (남긴 원본 초, 화면 초)."""
    before, after = moment / at, (length - moment) / (wanted - at)
    begin = at - RAMP / 2
    steps = [RAMP * k / 6 for k in range(7)]
    return [(0.0, 0.0), *((before * (begin + x) + (after - before) * x * x / (2 * RAMP), begin + x) for x in steps), (length, wanted)]


def _with_cuts(knots: list[tuple[float, float]], cuts: list[tuple[float, float]]) -> tuple:
    """남긴 시각의 매듭 → 원본 시각의 매듭(덜어 낸 구간은 화면 초가 같은 두 매듭)."""
    kept, out = [k for k, _ in knots], [o for _, o in knots]
    points, gone = list(knots), 0.0
    marks = []
    for begin, end in cuts:
        at = begin - gone
        screen = float(np.interp(at, kept, out))
        marks.append((at, screen, begin, end))
        gone += end - begin
    made = [(at, screen, None) for at, screen in points] + [(at, screen, (begin, end)) for at, screen, begin, end in marks]
    result, gone = [], 0.0
    for at, screen, cut in sorted(made, key=lambda item: (item[0], item[2] is not None)):
        result.append((round(at + gone, 5), round(screen, 5)))
        if cut:
            gone += cut[1] - cut[0]
            result.append((round(cut[1], 5), round(screen, 5)))
    return tuple(result)


def fit(span: float, frame: float, frames: int, seen: np.ndarray | None = None, cue: float | None = None) -> Fit:
    """span(첫 화면~마지막 화면 초)·frame(한 장의 초)인 조각을 화면 frames장에 맞춘다. seen이 없으면 고르게만 맞춘다."""
    wanted = (frames - 1) / clip_render.FPS  # 마지막 화면이 놓일 때
    if span <= 0 or wanted <= 0 or abs(span + frame - frames / clip_render.FPS) <= SAME + 0.005:  # 화면 한 장보다 작은 어림 오차는 봐준다
        return Fit()
    moved = changes(seen) if seen is not None else []
    cuts = still_cuts(seen, moved, span - FAST * wanted) if moved and span > FAST * wanted else []
    cut = sum(end - begin for begin, end in cuts)
    length = span - cut
    speed = speed_for(length, wanted)
    used = min(length, speed * wanted)
    trimmed, freeze = max(0.0, length - used), max(0.0, wanted - used / speed)
    knots, pulled = [(0.0, 0.0), (used, used / speed)], ()
    if moved and cue is not None and trimmed < 1e-6 and freeze < 1e-6:
        moment = moment_of(moved)
        if moment is not None and EDGE < moment < span - EDGE:
            moment -= sum(min(end, moment) - begin for begin, end in cuts if begin < moment)
            at = _pull(moment, length, wanted, cue)
            if at is not None:
                knots, pulled = _curve(moment, at, length, wanted), (cue, moment / speed, at)
    return Fit(_with_cuts(knots, cuts), speed, cut, trimmed, freeze, pulled)


def of_clip(path: Path, duration: float, seconds: float, cue: float | None, log: dict) -> Fit:
    """조각 파일을 장면 길이에 맞춘 결과. 화면을 재지 못하면 고르게만 맞춘다."""
    frames = clip_render.scene_frames(seconds)
    span, frame = frame_span(path, duration)
    seen = None
    if abs(span + frame - frames / clip_render.FPS) > SAME:
        try:
            seen = look_at(path)
        except OSError as exc:
            logger.warning(f"shortform clip not measured, fitting evenly: {exc}", extra=log)
    return fit(span, frame, frames, seen, cue)


def plain(path: Path, duration: float, seconds: float) -> Fit:
    """맞추지 않고 원래 속도로 넣는다(맞춘 필터가 실패했을 때): 길면 끝이 잘리고 짧으면 마지막 화면에서 멈춘다."""
    span, frame = frame_span(path, duration)
    gap = span + frame - clip_render.scene_frames(seconds) / clip_render.FPS
    return Fit(trimmed=max(0.0, gap), freeze=max(0.0, -gap), failed=True)


def note(n: int, trimmed: float, freeze: float) -> str:
    """영상을 만든 뒤: 끝이 잘렸거나 멈춘 장면만 한 문장."""
    if trimmed >= NOTE_LEAST:
        return f"장면 {n}: 영상 조각이 길어 끝 {trimmed:.1f}초가 잘려요. 짧은 조각을 올리거나 목소리를 느리게 해 보세요"
    if freeze >= NOTE_LEAST:
        return f"장면 {n}: 영상 조각이 짧아 마지막 화면에서 {freeze:.1f}초 멈춰요. 더 긴 조각을 올리면 자연스러워요"
    return ""
