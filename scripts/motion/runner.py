"""깊이 계산과 그리기를 따로 띄운 프로세스로 돌리고 시간·메모리를 지킨다. 표준 라이브러리만 쓴다.

쉬는 동안 이 프로그램은 numpy도 GL도 올리지 않아 메모리를 거의 쓰지 않는다. 그리는 프로세스가 어떻게 죽어도
(그래픽 드라이버 멈춤, 메모리 부족) 프로그램은 살아서 까닭을 앱에 알린다.
"""

import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from . import system

SCRIPTS = Path(__file__).resolve().parents[1]
MEMORY_GOAL = 1000  # 그릴 때 ffmpeg까지 합쳐 이 안쪽이 목표(MB). 넘으면 기록에 남긴다
MEMORY_STOP = 1400  # 이만큼 쓰면 노트북을 지키려고 멈춘다
NEED_FREE = 1100  # 시작 전에 이만큼은 비어 있어야 한다
DEPTH_LIMIT = 90
DEPTH_KEEP = 60  # 남겨 두는 깊이 파일 수(한 편 14장 × 네 편쯤)
STALL = 60  # 이 시간(초) 동안 한 프레임도 못 그리면 멈춘 것으로 본다


class JobError(RuntimeError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


class Cancelled(RuntimeError):
    """앱이 이 일을 거둬 갔다."""


def time_limit(kind, frames):
    """그리기 제한(초). GTX 1050에서 한 프레임 1초를 넘기면 쓸 수 없는 레시피로 본다."""
    return 90 if kind == "preview" else min(60 + frames * 1.2, 420)


def _env():
    env = dict(os.environ, PYTHONPATH=str(SCRIPTS), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    env.update(OMP_NUM_THREADS="3", OPENBLAS_NUM_THREADS="2")  # numpy·OpenCV가 스레드마다 메모리를 잡지 않게
    return env


def _kill(process, extra=()):
    if process.poll() is None:
        process.kill()
    for pid in extra:  # 그리는 프로세스가 띄운 ffmpeg. 보통은 입력이 끊겨 스스로 끝난다
        if pid and system.used_mb(pid):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        pass


def run(argv, limit, on_line=None, cancelled=None):
    """프로세스 하나를 지켜본다. (종료 코드, 마지막 JSON, 오류 꼬리, 최고 메모리 MB)."""
    process = subprocess.Popen(argv, cwd=SCRIPTS, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **system.popen_flags())
    lines, tail = queue.Queue(), []

    def read_out():
        for line in process.stdout:
            lines.put(line)

    def read_err():
        for line in process.stderr:
            tail.append(line.rstrip())
            del tail[:-15]
    readers = [threading.Thread(target=f, daemon=True) for f in (read_out, read_err)]
    for reader in readers:
        reader.start()
    begun = moved = time.monotonic()
    peak, last, helper = 0, {}, 0
    try:
        while True:
            ended = process.poll() is not None
            if ended:
                readers[0].join(5)
            while not lines.empty():
                try:
                    record = json.loads(lines.get())
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                last, moved = record, time.monotonic()
                helper = record.get("ffmpeg") or helper
                if on_line:
                    on_line(record)
            if ended:
                readers[1].join(2)
                return process.returncode, last, " ".join(tail)[-500:], peak
            peak = max(peak, system.used_mb(process.pid) + (system.used_mb(helper) if helper else 0))
            now = time.monotonic()
            if peak > MEMORY_STOP:
                raise JobError("memory", f"메모리를 {peak}MB까지 써서 멈췄어요")
            if now - begun > limit:
                raise JobError("slow", f"{int(limit)}초 안에 끝내지 못했어요")
            if now - moved > min(STALL, limit):
                raise JobError("slow", f"{STALL}초 동안 한 프레임도 그리지 못했어요")
            if cancelled and cancelled():
                raise Cancelled()
            time.sleep(.2)
    finally:
        _kill(process, (helper,))


def depth_file(image, folder, model, note=None):
    """그림의 깊이 파일. 같은 그림이면 전에 잰 것을 쓴다. 못 재면 None(입체감 없이 그린다)."""
    if not model or not Path(model).is_file():
        return None, 0
    digest = hashlib.sha256(Path(image).read_bytes()).hexdigest()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{digest}.npy"
    if out.exists():
        os.utime(out)
        return out, 0
    try:
        code, _, tail, peak = run([sys.executable, "-m", "motion.depth", str(image), str(out), "--model", str(model)], DEPTH_LIMIT)
    except JobError as exc:
        code, tail, peak = 1, str(exc), 0
    if code != 0 or not out.exists():
        if note:
            note("깊이를 재지 못함 · 입체감 없이 그림", error=tail[-300:])
        return None, peak
    # 오래된 것부터 지운다(이 폴더에 내가 만든 이름의 파일만)
    mine = sorted((p for p in folder.glob("*.npy") if len(p.stem) == 64), key=lambda p: p.stat().st_mtime)
    for old in mine[:-DEPTH_KEEP]:
        old.unlink(missing_ok=True)
    return out, peak


def draw(job, image, out, state, model, on_progress=None, cancelled=None, note=None, limit=None):
    """일 하나를 끝까지: 깊이 → 그리기. 결과 dict(renderer·frames·fps·recipe_hash·warnings·peak_mb)."""
    from . import recipe
    try:
        clean = recipe.normalize(job["recipe"])
        frames = recipe.frame_count(job["seconds"], job["fps"])
    except recipe.RecipeError as exc:
        raise JobError("recipe", str(exc)) from None
    peak, depth = 0, None
    if clean["parallax"] > 0 or any(e["type"] == "focus" for e in clean["effects"]):
        depth, peak = depth_file(image, Path(state) / "depth", model, note)
    if cancelled and cancelled():
        raise Cancelled()
    limit = limit or time_limit(job["kind"], frames)
    spec = Path(str(out) + ".job.json")
    spec.write_text(json.dumps({**{k: job[k] for k in ("seconds", "width", "height", "fps", "kind")}, "recipe": clean, "limit": limit,
                                "image": str(image), "out": str(out), "depth": str(depth) if depth else None}), encoding="utf-8")

    def on_line(record):
        if on_progress and "done" in record:
            on_progress(record["done"], record["total"])
    try:
        code, last, tail, used = run([sys.executable, "-m", "motion.child", str(spec)], limit + 30, on_line, cancelled)
    finally:
        spec.unlink(missing_ok=True)
        Path(str(out) + ".part").unlink(missing_ok=True)
    peak = max(peak, used)
    if last.get("ok") is False:
        raise JobError(last.get("code", "engine"), last.get("detail", "그리지 못했어요"))
    if code != 0 or not last.get("ok") or not Path(out).is_file():
        raise JobError("engine", f"그리는 프로세스가 갑자기 끝났어요(코드 {code}) {tail}")
    if peak > MEMORY_GOAL and note:
        note("메모리를 목표보다 많이 씀", peak_mb=peak, goal_mb=MEMORY_GOAL)
    return {**{k: last[k] for k in ("renderer", "frames", "seconds", "fps", "recipe_hash", "warnings")}, "peak_mb": peak}
