"""목소리 빠르기 맞추기(이슈 #147): 받은 목소리(뮤즈·올린 것)를 높낮이는 그대로 두고 쇼츠에 맞는 빠르기로 고친다.

1. 말 사이의 긴 쉼을 줄인다(문장 사이 0.3초, 장면이 바뀌는 자리·물음표 뒤는 조금 길게). 짧은 쉼은 늘리지 않는다. 쉬는 자리는 인식 시각이
   아니라 실제 소리 크기로 찾고, 말 앞뒤에 여유를 남겨 낱말이 잘리지 않게 한다.
2. 혼자 빠르거나 느린 장면만 0.85~1.2배로 나머지에 맞춘다.
3. 전체를 쉼까지 넣어 초당 5.5음절(보통)이 되게 0.9~1.3배로 맞춘다(ffmpeg atempo).
원본은 지우지 않고 options["voice"]["raw"]{path, seconds, words}에 둔다: 빠르기를 바꾸면 늘 원본에서 다시 만든다(되풀이해 나빠지지 않게).
맞춘 소리는 voice_path·voice_seconds·voice_words에 두므로 장면 길이·자막·소리 넣기는 모두 맞춘 뒤의 시각을 쓴다.
"""

import logging
import shutil
import subprocess
import uuid
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app import models, muse_spec
from app.clips import scenes as clip_scenes
from app.clips import voice as clip_voice
from app.config import get_settings
from app.shortform import voice

logger = logging.getLogger("worker")

KEY = "voice_pace"  # shortforms.options: 고른 빠르기(목소리를 바꿔도 남는다)
RAW = "raw"  # options["voice"]의 자리: 받은 그대로의 소리
INFO = "pace"  # options["voice"]의 자리: 맞춘 결과 {speed, tempo, rate, raw_rate, raw_seconds, scenes, note}
SPEEDS = {"slow": "느리게", "normal": "보통", "fast": "빠르게"}
RATES = {"slow": 4.8, "normal": 5.5, "fast": 6.2}  # 쉼을 포함한 초당 음절
TEMPO = (0.9, 1.3)
SCENE_TEMPO = (0.85, 1.2)
SCENE_ODD = 0.13  # 장면 빠르기가 가운뎃값에서 이만큼 넘게 다르면 그 장면을 맞춘다
SCENE_SYLLABLES = 8  # 이보다 짧은 장면은 빠르기를 믿을 만하게 재지 못한다

RATE, CHANNELS = 48000, 2
HOP = RATE // 100  # 소리 크기를 재는 칸(10ms)
PAUSE = {"scene": 0.42, "question": 0.42, "sentence": 0.30, "middle": 0.25}
PAUSE_LEAST = 0.20  # 이보다 짧은 조용함은 쉼으로 보지 않는다(받침·파열음 앞 조용함)
HEAD, TAIL = 0.10, 0.30  # 첫 말 앞·마지막 말 뒤에 남기는 조용함
MARGIN = 0.10  # 말 앞뒤에 적어도 이만큼은 남긴다
NEAR = 0.4  # 인식 시각이 실제와 어긋나는 정도(초)
FADE = RATE // 200  # 이은 자리의 딸깍 소리를 막는 5ms


class PaceError(Exception):
    """맞추지 못했다: 받은 그대로 쓴다."""


@dataclass
class Piece:
    """원본의 한 토막(표본 번호)과 배율."""
    start: int
    end: int
    tempo: float = 1.0


@dataclass
class Paced:
    seconds: float
    words: list | None
    info: dict = field(default_factory=dict)


# ---------- 소리 읽고 쓰기 ----------

def _ffmpeg(args: list[str], data: bytes | None = None) -> bytes:
    binary = shutil.which(get_settings().ffmpeg_bin)
    if binary is None:
        raise PaceError("no ffmpeg")
    try:
        proc = subprocess.run([binary, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, timeout=120,
                              **({"input": data} if data is not None else {"stdin": subprocess.DEVNULL}))
    except (OSError, subprocess.SubprocessError) as exc:
        raise PaceError(str(exc)) from exc
    if proc.returncode != 0:
        raise PaceError(proc.stderr.decode("utf-8", "replace").strip()[-300:])
    return proc.stdout


_PCM = ["-f", "s16le", "-ar", str(RATE), "-ac", str(CHANNELS)]


def read(path: Path) -> np.ndarray:
    raw = _ffmpeg(["-i", str(path), "-vn", "-t", f"{voice.MAX_SECONDS:g}", *_PCM, "-"])
    sound = np.frombuffer(raw, dtype=np.int16).reshape(-1, CHANNELS)
    if len(sound) < RATE // 2:
        raise PaceError("too short")
    return sound


def _stretch(sound: np.ndarray, tempo: float) -> np.ndarray:
    """높낮이는 그대로, 길이만 1/tempo로. 길이는 정확히 맞춘다."""
    length = round(len(sound) / tempo)
    if abs(tempo - 1.0) < 0.005:
        length = len(sound)
        made = sound
    else:
        raw = _ffmpeg([*_PCM, "-i", "-", "-af", f"atempo={tempo:.4f}", *_PCM, "-"], sound.tobytes())
        made = np.frombuffer(raw, dtype=np.int16).reshape(-1, CHANNELS)
    out = np.zeros((length, CHANNELS), dtype=np.int16)
    out[:min(length, len(made))] = made[:length]
    return out


# ---------- 쉬는 자리 ----------

def quiet_spans(sound: np.ndarray) -> list[tuple[int, int]]:
    """조용한 토막(표본 번호). 문턱은 말소리 크기에 맞춘다(작게 녹음한 목소리·잡음이 깔린 녹음)."""
    count = len(sound) // HOP
    mono = sound[:count * HOP].astype(np.float32).mean(axis=1).reshape(count, HOP)
    level = 20 * np.log10(np.sqrt((mono ** 2).mean(axis=1)) / 32768 + 1e-6)
    quiet = level < max(float(np.percentile(level, 90)) - 32.0, -55.0)
    edges = np.flatnonzero(np.diff(np.concatenate(([0], quiet.astype(np.int8), [0]))))
    spans = [(int(a) * HOP, int(b) * HOP) for a, b in zip(edges[::2], edges[1::2])]
    return [(a, b if b < count * HOP else len(sound)) for a, b in spans if b - a >= PAUSE_LEAST * RATE]


def _pause_kind(at: float, tokens: list[str], owner: list[int], times: list[tuple[float, float]]) -> str:
    """이 시각의 쉼이 어떤 자리인가. 인식 시각은 낱말 하나쯤 어긋나므로 가까운 경계 가운데 가장 센 것으로 본다."""
    near = [i for i in range(len(tokens) - 1) if times[i][1] - NEAR <= at <= times[i + 1][0] + NEAR]
    if any(owner[i] != owner[i + 1] for i in near):
        return "scene"
    if any(tokens[i].endswith("?") for i in near):
        return "question"
    return "sentence" if any(tokens[i].endswith((".", "!", "…")) for i in near) else "middle"


def _scene_cuts(count: int, owner: list[int], times: list[tuple[float, float]], quiet: list[tuple[int, int]], sound: np.ndarray) -> list[int]:
    """장면이 바뀌는 표본 번호들(count-1개). 가까운 쉼의 가운데, 쉼이 없으면 그 근처에서 가장 조용한 곳."""
    cuts = []
    for scene in range(1, count):
        before = [t for t, o in zip(times, owner) if o < scene]
        after = [t for t, o in zip(times, owner) if o >= scene]
        at = (before[-1][1] + after[0][0]) / 2 if before and after else (0.0 if after else len(sound) / RATE)
        near = [(abs((a + b) / 2 / RATE - at), (a + b) // 2) for a, b in quiet if a / RATE - NEAR <= at <= b / RATE + NEAR]
        if near:
            cut = min(near)[1]
        else:
            low, high = max(int((at - 0.15) * RATE), 0), min(int((at + 0.15) * RATE), len(sound))
            blocks = np.abs(sound[low:high].astype(np.float32)).mean(axis=1)
            blocks = blocks[:len(blocks) // HOP * HOP].reshape(-1, HOP).mean(axis=1)
            cut = low + int(blocks.argmin()) * HOP if len(blocks) else low
        cuts.append(max(cut, cuts[-1] if cuts else 0))
    return cuts


# ---------- 정하기 ----------

def plan(texts: list[str], words: list | None, sound: np.ndarray, speed: str, steady: bool = False) -> tuple[list[Piece], dict]:
    """남길 토막들과 배율. steady면(배경음이 섞인 목소리) 쉼·장면을 건드리지 않고 전체 배율만."""
    total = len(sound)
    syllables = sum(muse_spec.reading_syllables(text) for text in texts)
    tokens, owner = [], []
    for index, text in enumerate(texts):
        for word in (word for chunk in clip_scenes.chunk_words(text) for word in chunk):
            tokens.append(word)
            owner.append(index)
    times, matched = clip_voice._token_times(tokens, words, total / RATE) if tokens else ([], 0.0)
    known = bool(words) and matched >= voice.WARN_BELOW  # 대본과 다른 말이면 장면·음절 수를 믿지 않는다
    info: dict = {"speed": speed, "raw_seconds": round(total / RATE, 2), "scenes": {}}
    ratio = RATES[speed] / RATES["normal"]
    if words is not None and not known:
        info.update(tempo=round(ratio, 3), note="대본과 많이 달라 빠르기를 재지 못했어요")
        return [Piece(0, total, ratio)], info
    if syllables <= 0:
        raise PaceError("no script")
    info["raw_rate"] = round(syllables / (total / RATE), 2)
    if steady:
        tempo = min(max(RATES[speed] / info["raw_rate"], TEMPO[0]), TEMPO[1])
        info["tempo"] = round(tempo, 3)
        return [Piece(0, total, tempo)], info

    quiet = quiet_spans(sound)
    if quiet == [(0, total)]:
        raise PaceError("silent")
    cuts = [0, *(_scene_cuts(len(texts), owner, times, quiet, sound) if known else []), total]
    # 장면마다 말하는 빠르기(쉼 빼고). 가운뎃값에서 많이 벗어난 장면만 맞춘다
    factor = [1.0] * (len(cuts) - 1)
    spoken = [b - a - sum(max(min(b, stop) - max(a, start), 0) for start, stop in quiet) for a, b in zip(cuts, cuts[1:])]
    if known:
        rates = {i: muse_spec.reading_syllables(text) * RATE / spoken[i] for i, text in enumerate(texts)
                 if muse_spec.reading_syllables(text) >= SCENE_SYLLABLES and spoken[i] > 0.3 * RATE}
        middle = float(np.median(list(rates.values()))) if len(rates) >= 3 else 0.0
        for i, rate in rates.items():
            if middle and abs(rate / middle - 1) > SCENE_ODD:
                factor[i] = min(max(middle / rate, SCENE_TEMPO[0]), SCENE_TEMPO[1])
                info["scenes"][str(i)] = round(factor[i], 3)
    # 쉼: 맞춘 뒤의 길이로 정한다(배율 전 길이 = 길이 × 배율)
    pauses = []
    for start, stop in quiet:
        length = (stop - start) / RATE
        if start == 0 or stop == total:
            keep = min(length, HEAD if start == 0 else TAIL)
        else:
            kind = _pause_kind((start + stop) / 2 / RATE, tokens, owner, times) if known else "sentence"
            keep = min(length, PAUSE[kind])
        pauses.append((start, stop, keep))
    talk = sum(length / scale for length, scale in zip(spoken, factor)) / RATE
    room = syllables / RATES[speed] - sum(keep for _, _, keep in pauses)
    wanted = talk / room if room > 0 else TEMPO[1] + 1
    tempo = min(max(wanted, TEMPO[0]), TEMPO[1])
    info["tempo"] = round(tempo, 3)
    if abs(wanted - tempo) > 0.02:  # 이보다 더 바꾸면 어색해 한계까지만. 단추를 눌러도 그대로일 수 있어 화면에 알린다
        info["limited"] = "fast" if wanted > tempo else "slow"

    def scale_at(at: int) -> float:
        return tempo * factor[min(max(bisect_right(cuts, at) - 1, 0), len(factor) - 1)]

    # 지울 토막: 쉼의 가운데(말끝 여운이 남게 앞쪽을 더 남긴다)
    drops = []
    for start, stop, keep in pauses:
        kept = min(round(keep * scale_at((start + stop) // 2) * RATE), stop - start)
        if start == 0:
            drops.append((0, stop - max(kept, min(round(MARGIN * RATE), stop))))
        elif stop == total:
            drops.append((start + kept, total))
        elif stop - start - kept > HOP:
            left = max(round(kept * 0.6), min(round(MARGIN * RATE), kept // 2))
            drops.append((start + left, stop - (kept - left)))
    marks = sorted({0, total, *cuts, *(edge for drop in drops for edge in drop)})
    pieces: list[Piece] = []
    for start, stop in zip(marks, marks[1:]):
        if stop <= start or any(a <= start and stop <= b for a, b in drops):
            continue
        scale = scale_at((start + stop) // 2)
        if pieces and pieces[-1].end == start and abs(pieces[-1].tempo - scale) < 1e-6:
            pieces[-1].end = stop
        else:
            pieces.append(Piece(start, stop, scale))
    return pieces, info


def render(sound: np.ndarray, pieces: list[Piece]) -> tuple[np.ndarray, list[tuple[int, int, int, float]]]:
    """토막을 이어 새 소리로. (소리, [(원본 시작, 원본 끝, 새 시작, 배율)]). 배율이 같은 이웃은 한 번에 늘린다."""
    ramp = np.linspace(0, 1, FADE, dtype=np.float32)[:, None]
    made, table, at, index = [], [], 0, 0
    while index < len(pieces):
        same = [pieces[index]]
        while index + len(same) < len(pieces) and abs(pieces[index + len(same)].tempo - same[0].tempo) < 1e-6:
            same.append(pieces[index + len(same)])
        parts, offset = [], 0
        for piece in same:
            part = sound[piece.start:piece.end].copy()
            if len(part) > 2 * FADE:
                if piece.start > 0:
                    part[:FADE] = (part[:FADE] * ramp).astype(np.int16)
                if piece.end < len(sound):
                    part[-FADE:] = (part[-FADE:] * ramp[::-1]).astype(np.int16)
            parts.append(part)
            table.append((piece.start, piece.end, at + round(offset / piece.tempo), piece.tempo))
            offset += len(part)
        made.append(_stretch(np.concatenate(parts), same[0].tempo))
        at += len(made[-1])
        index += len(same)
    if not made:
        raise PaceError("nothing left")
    return np.concatenate(made), table


def moved(at: float, table: list[tuple[int, int, int, float]]) -> float:
    """원본 시각(초) → 맞춘 소리의 시각. 지운 쉼 안의 시각은 그 뒤 토막의 처음."""
    sample = at * RATE
    for start, end, new, tempo in table:
        if sample <= end:
            return (new + max(sample - start, 0) / tempo) / RATE
    start, end, new, tempo = table[-1]
    return (new + (end - start) / tempo) / RATE


def fit(source: Path, target: Path, texts: list[str], words: list | None, speed: str = "normal", steady: bool = False) -> Paced:
    """원본 소리 파일 → 맞춘 소리 파일(m4a). 맞추지 못하면 PaceError(만들다 만 파일은 지운다)."""
    sound = read(source)
    pieces, info = plan(texts, words, sound, speed, steady)
    made, table = render(sound, pieces)
    try:
        _ffmpeg([*_PCM, "-i", "-", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-f", "mp4", str(target)], made.tobytes())
    except PaceError:
        target.unlink(missing_ok=True)
        raise
    seconds = len(made) / RATE
    if "raw_rate" in info:
        info["rate"] = round(info["raw_rate"] * info["raw_seconds"] / seconds, 2)
    fresh = None if words is None else [[w[0], round(moved(float(w[1]), table), 3), round(moved(float(w[2]), table), 3), *w[3:]] for w in words]
    return Paced(round(seconds, 3), fresh, info)


# ---------- 숏폼에 ----------

def speed_of(sf: models.Shortform) -> str:
    found = (sf.options or {}).get(KEY)
    return found if found in SPEEDS else "normal"


def raw_path(options: dict) -> str:
    return str((options.get(RAW) or {}).get("path") or "")


@dataclass
class Source:
    """맞출 원본(세션 없이 쓰는 사본)."""
    path: str
    seconds: float
    words: list | None
    texts: list[str]
    speed: str
    steady: bool = False


def source_of(sf: models.Shortform, speed: str) -> Source | None:
    """지금 목소리의 원본. 이 기능 전에 꽂은 목소리는 지금 소리가 원본이다. AI 음성·목소리 없음이면 None."""
    options = dict((sf.options or {}).get("voice") or {})
    if not sf.voice_path or options.get("mode") != "upload":
        return None
    raw = options.get(RAW) or {}
    path = str(raw.get("path") or "")
    found = (path, float(raw.get("seconds") or 0), raw.get("words")) if path else (sf.voice_path, sf.voice_seconds, sf.voice_words)
    return Source(*found, voice.texts(sf.scenes), speed, bool(options.get("with_sound")))


def make(source: Source, log: dict) -> tuple[str, Paced]:
    """맞춘 소리를 원본 옆에 만든다. (업로드 폴더 기준 경로, 결과). 못 하면 PaceError."""
    root = Path(get_settings().upload_dir)
    target = (root / source.path).with_name(f"paced-{uuid.uuid4().hex}.m4a")
    made = fit(root / source.path, target, source.texts, source.words, source.speed, source.steady)
    logger.info(f"shortform voice paced {source.speed}: {source.seconds:.1f}s -> {made.seconds:.1f}s, tempo {made.info.get('tempo')}", extra=log)
    return target.relative_to(root).as_posix(), made


def view(sf: models.Shortform) -> dict | None:
    """목소리 재생기 아래 단추에 쓸 것. 목소리 파일을 올렸거나 뮤즈 목소리일 때만."""
    options = dict((sf.options or {}).get("voice") or {})
    if options.get("mode") != "upload" or not (sf.voice_path or options.get("source")):
        return None
    info = options.get(INFO) or None
    # 이 기능 전에 꽂은 목소리(info 없음)는 아직 아무 빠르기도 아니다: 누르면 그때 맞춘다
    return {"speed": speed_of(sf) if info or not sf.voice_path else "", "made": info, "speeds": [{"key": k, "text": t} for k, t in SPEEDS.items()]}
