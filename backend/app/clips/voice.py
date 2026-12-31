"""목소리(6단계 추가 4, docs/tasks/clips.md '목소리'): 사용자가 먼저 만든 해설 소리에 자막·장면을 맞춘다.

1. 사용자가 써봄의 대본을 복사해 CapCut '텍스트 음성 변환'(또는 휴대폰 녹음)으로 목소리를 만들어 올린다(클립당 하나)
2. 워커가 소리를 뽑고(m4a 48kHz 스테레오, 영상이면 소리만), 음성 인식으로 낱말 시간을 찾는다(recognize)
   - faster-whisper(CPU, int8, 언어 ko)를 **따로 띄운 파이썬 프로세스**에서 돌린다: 끝나면 프로세스째 사라져 모델 메모리를
     모두 돌려준 뒤 ffmpeg가 돈다(인식과 ffmpeg를 동시에 돌리지 않는다. 워커 한도 1GB)
   - 인식 글자는 시간만 쓰고 자막은 대본 글자를 쓴다
3. 영상 만들기 직전에 지금 장면 표의 대본과 인식 낱말을 맞춰(align) 장면 길이·자막 덩어리 시간을 정한다(대본을 고쳐도 다시 인식하지 않음)
   - 맞춘 글자가 적거나 인식기가 없으면 목소리 길이에 음절 비례로 나누고 approx=True('타이밍을 대략 맞췄어요')
"""

import difflib
import json
import logging
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.clips import scenes as limits
from app.config import get_settings

logger = logging.getLogger("worker")

VOICE_EXTENSIONS = {".mp4", ".mov", ".m4v", ".m4a", ".mp3", ".wav", ".aac"}
MAX_MB = 95  # 5단계 소재와 같은 기준(Cloudflare 요청당 100MB)
MAX_SECONDS = 90.0
MATCH_MIN = 0.4  # 대본 글자 가운데 이만큼 이상 맞아야 인식 시간을 쓴다
DEFAULT_MODEL = "base"  # base(약 150MB) / small(약 500MB). 설정 clip_whisper_model이 있으면 그 값
CHUNK = 1024 * 1024
KEPT_OLD = "새 목소리를 쓰지 못해 앞 목소리를 그대로 써요"  # voice_error의 앞머리(ready인데 다시 올리기가 실패함)
SCENE_LEAD = 0.08  # 장면은 첫 낱말보다 조금 먼저 바뀐다
MIN_SCENE = 0.5


class VoiceError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def voice_dir(clip_id: int) -> str:
    return f"clips/{clip_id}/voice"


def looks_like(ext: str, head: bytes) -> bool:
    if ext in (".mp4", ".mov", ".m4v", ".m4a"):
        return len(head) >= 8 and head[4:8] in (b"ftyp", b"wide", b"free", b"mdat", b"moov", b"skip")
    if ext == ".mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    if ext == ".aac":
        return len(head) > 1 and head[0] == 0xFF and (head[1] & 0xF0) == 0xF0
    return head[:4] == b"RIFF" and head[8:12] == b"WAVE"


def save(stream, original_name: str, clip_id: int, root: Path, max_bytes: int) -> tuple[str, int]:
    """올린 목소리 파일을 원본 그대로 저장하고 (업로드 폴더 기준 경로, 크기)."""
    ext = Path(original_name or "").suffix.lower()
    if ext not in VOICE_EXTENSIONS:
        raise VoiceError("목소리는 mp4·mov 영상이나 m4a·mp3·wav 소리 파일로 올려 주세요.", 415)
    relative = f"{voice_dir(clip_id)}/src-{uuid.uuid4().hex}{ext}"
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    size, head = 0, b""
    try:
        with open(target, "wb") as out:
            while chunk := stream.read(CHUNK):
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                size += len(chunk)
                if size > max_bytes:
                    raise VoiceError(f"파일 하나는 {max_bytes // (1024 * 1024)}MB까지 올릴 수 있어요.", 413)
                out.write(chunk)
        if size == 0:
            raise VoiceError("빈 파일이에요.")
        if not looks_like(ext, head):
            raise VoiceError("소리 파일이 아니거나 이름과 형식이 달라요.", 415)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return relative, size


def name_file(source: Path) -> Path:
    """다시 올린 파일의 이름을 처리될 때까지 적어 두는 곳(원본 옆). voice_name은 그동안 앞 목소리 것이다."""
    return source.with_name(source.name + ".name")


def pending_name(root: Path, source_relative: str) -> str:
    """처리를 기다리는 새 파일의 이름. 없으면 빈 값(처음 올린 것은 voice_name이 곧 그 이름)."""
    if not source_relative:
        return ""
    try:
        return name_file(root / source_relative).read_text(encoding="utf-8")
    except OSError:
        return ""


def drop_source(root: Path, source_relative: str) -> None:
    if source_relative:
        (root / source_relative).unlink(missing_ok=True)
        name_file(root / source_relative).unlink(missing_ok=True)


# ---------- 워커: 소리 뽑기와 인식 ----------

@dataclass
class VoiceResult:
    seconds: float
    words: list | None  # [[글자, 시작, 끝]]. 인식기가 없거나 실패하면 None(대략 맞춤)
    note: str  # 화면에 보일 한 줄(인식기 없음 등). 정상이면 빈 값
    elapsed_extract: float
    elapsed_recognize: float
    peak_mb: float  # 인식 프로세스 최대 메모리(MB)
    model: str


def extract_commands(ffmpeg: str, src: Path, m4a: Path, wav: Path, max_seconds: float = MAX_SECONDS) -> list[list[str]]:
    """(섞을 소리 m4a 48kHz 스테레오, 인식용 wav 16kHz 모노). 앞 max_seconds까지, 메타데이터는 지운다."""
    head = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-t", f"{max_seconds:g}",
            "-vn", "-map", "0:a:0", "-map_metadata", "-1"]
    return [
        [*head, "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", "-f", "mp4", str(m4a)],
        [*head, "-c:a", "pcm_s16le", "-ar", "16000", "-ac", "1", str(wav)],
    ]


def _duration(path: Path) -> float:
    from app.clips import media

    return media.probe(path).seconds


def model_name() -> str:
    return get_settings().clip_whisper_model or DEFAULT_MODEL


def model_root() -> Path:
    """모델 파일은 처음 쓸 때 받아 둔다(이미지를 키우지 않는다). 기본은 업로드 볼륨(컨테이너를 새로 만들어도 남는다)."""
    settings = get_settings()
    return Path(settings.clip_whisper_dir) if settings.clip_whisper_dir else Path(settings.upload_dir) / "models" / "whisper"


def recognize(wav: Path, timeout: float) -> tuple[list | None, str, float]:
    """(낱말들 또는 None, 알림 한 줄, 최대 메모리 MB). 가짜 제공자는 인식하지 않는다(대략 맞춤)."""
    if get_settings().ai_provider == "fake":
        return None, "", 0.0
    cmd = [sys.executable, "-m", "app.clips.whisper_words", str(wav), model_name(), str(model_root())]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", cwd=Path(__file__).resolve().parents[2])
    except OSError:
        return None, "음성 인식을 시작하지 못해 타이밍을 대략 맞췄어요.", 0.0
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return None, "음성 인식이 오래 걸려 타이밍을 대략 맞췄어요.", 0.0
    if proc.returncode == 3:
        return None, "서버에 음성 인식이 아직 없어 타이밍을 대략 맞췄어요(서버 이미지를 새로 만들면 정확해져요).", 0.0
    if proc.returncode != 0:
        logger.warning("voice recognize failed: %s", " ".join((err or "").split())[-300:])
        return None, "음성 인식에 실패해 타이밍을 대략 맞췄어요.", 0.0
    try:
        data = json.loads(out or "{}")
        words = [[str(w[0]), float(w[1]), float(w[2])] for w in data.get("words", []) if len(w) == 3]
    except (ValueError, TypeError, AttributeError):
        return None, "음성 인식 결과를 읽지 못해 타이밍을 대략 맞췄어요.", 0.0
    return words, "", float(data.get("peak_mb") or 0)


def process(src: Path, m4a: Path, timeout: float, max_seconds: float = MAX_SECONDS) -> VoiceResult:
    """소리를 뽑고 인식한다. 원본은 부르는 쪽이 지운다. 뽑기에 실패하면 VoiceError. max_seconds는 숏폼만 더 길게 준다."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        raise VoiceError("서버에 ffmpeg가 없어 목소리를 쓸 수 없어요.")
    wav = m4a.with_suffix(".wav")
    m4a.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    try:
        for cmd in extract_commands(ffmpeg, src, m4a, wav, max_seconds):
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
            if proc.returncode != 0:
                tail = " ".join((proc.stderr or "").split())[-200:]
                raise VoiceError(f"목소리 파일에서 소리를 뽑지 못했어요. 소리가 든 파일인지 확인해 주세요. (원문: {tail})")
        seconds = _duration(m4a)
        extracted = time.monotonic()
        words, note, peak = recognize(wav, timeout)
    except subprocess.TimeoutExpired:
        raise VoiceError("목소리 처리가 너무 오래 걸렸어요. 더 짧게 올려 주세요.")
    finally:
        wav.unlink(missing_ok=True)
    return VoiceResult(seconds=round(min(seconds, max_seconds), 2), words=words, note=note,
                       elapsed_extract=extracted - started, elapsed_recognize=time.monotonic() - extracted,
                       peak_mb=peak, model=model_name())


# ---------- 대본과 맞추기 ----------

@dataclass
class Timing:
    seconds: list[float]  # 장면 길이(목소리에 맞춤)
    chunks: list[list[tuple[float, float, str]]]  # 장면마다 자막 덩어리(장면 안 시각)
    approx: bool
    matched: float = 0.0  # 맞춘 대본 글자 비율
    total: float = field(default=0.0)


def _norm(char: str) -> str:
    return char.lower() if char.isalnum() else ""


def _token_times(tokens: list[str], words: list | None, voice_seconds: float) -> tuple[list[tuple[float, float]], float]:
    """대본 낱말마다 (시작, 끝)과 맞춘 글자 비율. 못 맞춘 낱말은 앞뒤 사이를 음절 비례로 채운다."""
    script, owner = [], []
    for index, token in enumerate(tokens):
        for char in token:
            if _norm(char):
                script.append(_norm(char))
                owner.append(index)
    heard, times = [], []  # 인식 글자와 (글자 시작, 글자 끝): 낱말 시간을 글자 수로 나눈다
    for text, start, end in words or []:
        chars = [_norm(c) for c in str(text) if _norm(c)]
        for k, char in enumerate(chars):
            heard.append(char)
            times.append((start + (end - start) * k / len(chars), start + (end - start) * (k + 1) / len(chars)))
    found: dict[int, list[tuple[float, float]]] = {}
    matched = 0
    if script and heard:
        blocks = difflib.SequenceMatcher(None, script, heard, autojunk=False).get_matching_blocks()
        for a, b, size in blocks:
            for k in range(size):
                found.setdefault(owner[a + k], []).append(times[b + k])
            matched += size
    ratio = matched / len(script) if script else 0.0
    weights = [max(limits.syllables(token), 1.0) for token in tokens]
    if ratio < MATCH_MIN:  # 대략: 목소리 길이에 음절 비례
        span = max(voice_seconds - 0.2, 0.5)
        result, at = [], 0.1
        for weight in weights:
            length = span * weight / sum(weights)
            result.append((at, at + length))
            at += length
        return result, ratio
    known = {i: (min(s for s, _ in t), max(e for _, e in t)) for i, t in found.items()}
    result: list[tuple[float, float]] = []
    i = 0
    while i < len(tokens):
        if i in known:
            result.append(known[i])
            i += 1
            continue
        j = i
        while j < len(tokens) and j not in known:
            j += 1
        left = result[-1][1] if result else 0.05
        right = known[j][0] if j < len(tokens) else max(voice_seconds - 0.05, left + 0.1)
        gap = [weights[k] for k in range(i, j)]
        at = left
        for k, weight in zip(range(i, j), gap):
            length = max(right - left, 0.0) * weight / sum(gap)
            result.append((at, at + length))
            at += length
        i = j
    return result, ratio


def align(texts: list[str], words: list | None, voice_seconds: float) -> Timing:
    """장면 대본들과 인식 낱말 → 장면 길이·자막 덩어리 시간. 첫 장면은 0초부터, 마지막 장면은 목소리 끝 + 여유까지."""
    groups = [limits.chunk_words(text) for text in texts]
    tokens, where = [], []  # 낱말과 (장면, 덩어리)
    for scene, chunks in enumerate(groups):
        for number, chunk in enumerate(chunks):
            for word in chunk:
                tokens.append(word)
                where.append((scene, number))
    times, ratio = _token_times(tokens, words, voice_seconds)
    approx = ratio < MATCH_MIN
    starts: list[float | None] = [None] * len(texts)
    for (scene, _), (start, _) in zip(where, times):
        if starts[scene] is None:
            starts[scene] = start
    bounds = [0.0]
    for scene in range(1, len(texts)):
        at = starts[scene]
        at = bounds[-1] + MIN_SCENE if at is None else max(at - SCENE_LEAD, bounds[-1] + MIN_SCENE)
        bounds.append(at)
    last_word = max((end for _, end in times), default=0.0)
    end = max(voice_seconds, last_word) + 0.5
    if len(texts) > 1:
        end = max(end, bounds[-1] + limits.LAST_SECONDS_MIN)
    else:
        end = max(end, MIN_SCENE)
    bounds.append(end)
    seconds = [round(bounds[i + 1] - bounds[i], 3) for i in range(len(texts))]
    chunks: list[list[tuple[float, float, str]]] = [[] for _ in texts]
    for scene, words_in in enumerate(groups):
        scene_start = bounds[scene]
        positions = [k for k, (s, _) in enumerate(where) if s == scene]
        firsts = {}
        for k in positions:
            firsts.setdefault(where[k][1], times[k][0])
        for number, chunk in enumerate(words_in):
            start = max(firsts.get(number, scene_start) - scene_start, 0.0)
            nxt = firsts.get(number + 1)
            stop = (nxt - scene_start) if nxt is not None else seconds[scene] - 0.05
            chunks[scene].append((round(start, 3), round(max(stop, start + 0.2), 3), " ".join(chunk)))
    return Timing(seconds=seconds, chunks=chunks, approx=approx, matched=round(ratio, 3), total=round(end, 3))
