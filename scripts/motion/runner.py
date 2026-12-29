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
LOW_FREE = 400  # 그리는 중 노트북 전체 여유가 이 아래로 떨어지면 멈춘다
DEPTH_LIMIT = 90
DEPTH_KEEP = 60  # 남겨 두는 깊이 파일 수(한 편 14장 × 네 편쯤)
STALL = 60  # 이 시간(초) 동안 한 프레임도 못 그리면 멈춘 것으로 본다


class JobError(RuntimeError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


class LowMemory(JobError):
    """노트북 전체의 여유 메모리가 바닥났다. 입체감을 빼고 이어 그려도 마찬가지라 일을 멈춘다."""


class Cancelled(RuntimeError):
    """앱이 이 일을 거둬 갔다."""


def time_limit(kind, frames):
    """그리기 제한(초). GTX 1050에서 한 프레임 1초를 넘기면 쓸 수 없는 레시피로 본다."""
    return 90 if kind == "preview" else min(60 + frames * 1.2, 420)


def blocks_limit(kind, frames):
    """블록 장면의 제한(초). 픽셀마다 빛을 셈해 그림 장면보다 오래 걸린다."""
    return min(120 + frames * 8, 1800) if kind == "final" else 120


def _env():
    env = dict(os.environ, PYTHONPATH=str(SCRIPTS), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    env.update(OMP_NUM_THREADS="3", OPENBLAS_NUM_THREADS="2")  # numpy·OpenCV가 스레드마다 메모리를 잡지 않게
    return env


def _finish(process, others):
    """남은 것을 끈다. others(진짜 파이썬·ffmpeg)는 시작한 때까지 같은 그 프로세스일 때만: 번호는 다른 프로그램이 다시 쓸 수 있다."""
    if process.poll() is None:
        process.kill()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        pass
    for pid, birth in others.items():
        system.stop(pid, birth)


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
    peak, last, others, drawing = 0, {}, {}, False
    low = 0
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
                drawing = drawing or "done" in record
                if "watch" in record:  # 그리는 쪽이 알려 준 (번호, 시작한 때): 자기 자신과 ffmpeg
                    pid, birth = record["watch"]
                    others[pid] = birth
                    if "done" not in record and "ok" not in record and len(record) == 1:
                        continue
                limit += record.get("rested", 0)  # 식히느라 쉰 시간은 제한에서 뺀다
                if on_line:
                    on_line(record)
            if ended:
                readers[1].join(2)
                return process.returncode, last, " ".join(tail)[-500:], peak
            peak = max(peak, system.used_mb(process.pid) + sum(system.used_mb(pid) for pid, birth in others.items()
                                                               if pid != process.pid and birth and system.born(pid) == birth))
            now = time.monotonic()
            free = system.free_mb()
            low = low + 1 if free is not None and free < LOW_FREE else 0
            if low >= 5:  # 1초쯤 이어질 때만(잠깐 출렁인 것은 넘긴다)
                raise LowMemory("memory", f"노트북의 여유 메모리가 {free}MB뿐이라 멈췄어요({peak}MB 쓰는 중)")
            if peak > MEMORY_STOP:
                raise JobError("memory", f"메모리를 {peak}MB까지 써서 멈췄어요")
            if now - begun > limit:
                raise JobError("slow", f"{int(limit)}초 안에 끝내지 못했어요")
            if drawing and now - moved > STALL:  # 준비(물체 오리기·컴파일)는 말없이 걸릴 수 있어 전체 제한만 본다
                raise JobError("slow", f"{STALL}초 동안 한 프레임도 그리지 못했어요")
            if cancelled and cancelled():
                raise Cancelled()
            time.sleep(.2)
    finally:
        _finish(process, others)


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
    except LowMemory:
        raise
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
    """일 하나를 끝까지: 깊이(앞 그림 것 하나로 뒤 그림까지) → 그리기. job["after_file"]은 받아 둔 뒤 그림. 결과 dict(renderer·frames·fps·recipe_hash·warnings·prepare·draw·peak_mb)."""
    if job.get("blocks"):
        return draw_blocks(job, out, on_progress, cancelled, note, limit)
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
    spec = {**{k: job[k] for k in ("seconds", "width", "height", "fps", "kind")}, "recipe": clean, "limit": limit,
            "image": str(image), "after": str(job["after_file"]) if job.get("after_file") else None,
            "closeup": bool(job.get("closeup")), "out": str(out), "depth": str(depth) if depth else None}
    return _child(spec, out, limit + 30, on_progress, cancelled, note, peak)


def draw_blocks(job, out, on_progress=None, cancelled=None, note=None, limit=None):
    """블록 장면(그림 없이 설명만으로). job["blocks"]가 장면 설명이고 kind에는 still(그림 한 장)도 된다. 
    quality(draft·normal·fine)와 seed(작은 흔들림의 씨앗값)는 앱이 정한다. 같은 설명·초·seed면 크기와 품질이 달라도 같은 순간의 구도가 같다. 돌려주는 값은 draw와 같다."""
    from .blocks import scene
    try:
        clean = scene.normalize(job["blocks"])
        frames = scene.frame_count(job["seconds"], job["fps"])
    except scene.SceneError as exc:
        raise JobError("recipe", str(exc)) from None
    if cancelled and cancelled():
        raise Cancelled()
    limit = limit or blocks_limit(job["kind"], frames)
    spec = {**{k: job[k] for k in ("seconds", "width", "height", "fps", "kind")}, "blocks": clean, "quality": job.get("quality"), "seed": job.get("seed") or 0,
            "limit": limit, "out": str(out)}
    return _child(spec, out, limit + 60, on_progress, cancelled, note)


def _child(job, out, limit, on_progress, cancelled, note, peak=0):
    """그리는 프로세스를 띄워 끝까지 지켜본다."""
    spec = Path(str(out) + ".job.json")
    spec.write_text(json.dumps(job), encoding="utf-8")

    def on_line(record):
        if on_progress and "done" in record:
            on_progress(record["done"], record["total"])
    try:
        code, last, tail, used = run([sys.executable, "-m", "motion.child", str(spec)], limit, on_line, cancelled)
    finally:
        for left in (spec, Path(str(out) + ".part")):
            try:
                left.unlink(missing_ok=True)
            except OSError:
                pass  # 백신 등이 잡고 있으면 둔다(다음에 켤 때 지운다). 여기서 터지면 진짜 까닭을 덮는다
    peak = max(peak, used)
    if last.get("ok") is False:
        raise JobError(last.get("code", "engine"), last.get("detail", "그리지 못했어요"))
    if code != 0 or not last.get("ok") or not Path(out).is_file():
        raise JobError("engine", f"그리는 프로세스가 갑자기 끝났어요(코드 {code}) {tail}")
    if peak > MEMORY_GOAL and note:
        note("메모리를 목표보다 많이 씀", peak_mb=peak, goal_mb=MEMORY_GOAL)
    return {**{k: last[k] for k in ("renderer", "frames", "seconds", "fps", "recipe_hash", "warnings")}, "prepare": last.get("prepare", 0), "draw": last.get("draw", 0), "peak_mb": peak}
