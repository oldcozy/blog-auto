"""장면 설명 → 그림 한 장(still, jpg) 또는 장면 영상(final, mp4) 또는 시험 그림(preview, jpg: 여덟 때를 4×2로)."""

import math
from pathlib import Path
import time

import cv2
import numpy as np

from .. import engine, system
from ..engine import Info, RenderError
from . import scene as scenes
from .paint import Painter
from .play import Show
from .shots import Camera

PREVIEW_AT = (0, .14, .29, .43, .57, .71, .86, 1)
STILL_AT = .5
DRAFT = {"final": "normal", "preview": "draft", "still": "fine"}
HEAT_EVERY = 20  # 그리는 동안 이만큼(초)마다 그래픽 온도를 본다
HOT, COOL, COOL_MOST = 82, 76, 40  # 이보다 뜨거우면 식을 때까지 쉰다(한 번에 40초까지)


class Cooler:
    """긴 장면을 그리는 동안의 온도 쉼. 쉰 시간은 제한 시간에서 뺀다."""

    def __init__(self, tell=None):
        """tell(초): 쉴 때마다 부른다(지켜보는 runner도 그만큼 제한을 늘리고, 멈춘 것으로 보지 않게)."""
        self.seen, self.rested, self.tell = time.monotonic(), 0.0, tell

    def check(self):
        if time.monotonic() - self.seen < HEAT_EVERY:
            return
        self.seen = time.monotonic()
        heat = system.gpu_heat()
        if heat is None or heat < HOT:
            return
        begun = last = time.monotonic()
        while last - begun < COOL_MOST:
            time.sleep(4)
            cool = (system.gpu_heat() or 0) <= COOL
            now = time.monotonic()
            self.rested += now - last
            if self.tell:
                self.tell(round(now - last, 2))
            last = now
            if cool:
                break
        self.seen = last


def prepare(scene, seconds, seed=0):
    """검사 → 시간표 → 카메라. 설명이 틀리면 recipe 오류(고칠 점 목록)."""
    try:
        clean = scenes.normalize(scene)
        scenes.frame_count(seconds, 30)
        show = Show(clean, seconds, seed)
        camera = Camera(show)
    except scenes.SceneError as exc:
        raise RenderError("recipe", str(exc)) from None
    except MemoryError:
        raise
    except Exception as exc:
        raise RenderError("recipe", scenes.trouble(exc)) from exc
    return clean, show, camera


def moment(show, camera, t):
    """그 시각의 (조각들, 보는 눈). 풀지 못하면 그리는 쪽 고장이 아니라 장면 설명의 고칠 점으로 알린다."""
    try:
        view = camera.view(t)
        return np.concatenate([show.stage.seen(show.kit(t).array(), view.eye), camera.front(t)]), view
    except MemoryError:
        raise
    except Exception as exc:
        raise RenderError("recipe", scenes.trouble(exc)) from exc


def render(scene, seconds, w, h, fps, kind, out=None, limit=None, progress=None, ctx=None, quality=None, started=None, at=None, rested=None, seed=0):
    """scene: 장면 설명. at: still에서 그릴 때(0~1). seed: 작은 흔들림의 씨앗값(초안과 고화질이 같은 값을 쓴다). 돌려주는 값은 그림 엔진과 같은 Info."""
    begin = time.monotonic()
    if kind not in DRAFT:
        raise RenderError("engine", f"모르는 일 종류: {kind}")
    if not (64 <= w <= 2160 and 64 <= h <= 3840 and w % 2 == 0 and h % 2 == 0 and 1 <= fps <= 60):
        raise RenderError("engine", f"그릴 수 없는 크기·빠르기예요({w}x{h}, {fps})")
    clean, show, camera = prepare(scene, seconds, seed)
    frames = scenes.frame_count(seconds, fps)
    out = Path(out or f"scene.{'mp4' if kind == 'final' else 'jpg'}")
    ctx = ctx or engine.open_context()
    try:
        painter = Painter(ctx, w, h, quality or DRAFT[kind])
    except Exception as exc:
        raise RenderError("engine", "셰이더를 읽지 못했어요: " + engine._compile_error(exc)) from None
    times = [i / fps for i in range(frames)] if kind == "final" else [p * (frames - 1) / fps for p in (PREVIEW_AT if kind == "preview" else (STILL_AT if at is None else at,))]
    temp = out.with_name(out.name + ".part")
    encoder = engine._encoder(temp, w, h, fps) if kind == "final" else None
    if started:
        started({"renderer": engine.renderer_name(ctx), **({"watch": (encoder.pid, system.born(encoder.pid))} if encoder else {})})
    cooler, tiles, blank, drawing = Cooler(rested), [], 0, time.monotonic()
    ready = drawing - begin

    def left():
        return limit + cooler.rested - (time.monotonic() - begin) if limit else math.inf

    def check():
        if left() < 0:
            raise RenderError("slow", f"{int(limit)}초 안에 끝내지 못했어요")
    try:
        for n, t in enumerate(times):
            picture = painter.picture(*moment(show, camera, t), show.stage.light, check)
            if n % 8 == 0 or n == len(times) - 1:
                mean, spread, _ = engine.look(picture)
                blank += mean < 4 or mean > 252 or spread < 1.2
                if blank >= 2 or blank and len(times) == 1:
                    raise RenderError("blank", "화면이 검거나 희거나 한 색으로 나왔어요")
            if encoder:
                encoder.stdin.write(picture)
            else:
                tile = cv2.cvtColor(picture, cv2.COLOR_RGB2BGR)
                if kind == "preview":
                    engine._label(tile, f"{PREVIEW_AT[n] * 100:.0f}%")
                tiles.append(tile)
            if progress:
                progress(n + 1, len(times))
            cooler.check()
            if n >= 3 and limit:
                pace = (time.monotonic() - drawing - cooler.rested) / (n + 1)
                if pace * (len(times) - n - 1) > left() * 1.3:
                    raise RenderError("slow", f"너무 느려요: 한 프레임에 {pace:.2f}초, {len(times)}프레임")
        if encoder:
            encoder.stdin.close()
            message = encoder.stderr.read().decode("utf-8", "replace")
            if encoder.wait(timeout=120) != 0:
                raise RenderError("engine", "영상 저장 실패: " + message[-300:])
        else:
            sheet = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)])
            ok, data = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                raise RenderError("engine", "그림 저장 실패")
            data.tofile(str(temp))
        temp.replace(out)
    except (BrokenPipeError, OSError) as exc:
        message = encoder.stderr.read().decode("utf-8", "replace")[-300:] if encoder and encoder.poll() is not None else ""
        raise RenderError("engine", f"영상 저장 실패: {exc} {message}") from None
    finally:
        if encoder and encoder.poll() is None:
            encoder.kill()
            encoder.wait()
        if temp.exists():
            temp.unlink()
    spent = time.monotonic() - drawing - cooler.rested
    return Info(str(out), engine.renderer_name(ctx), len(times), round(time.monotonic() - begin, 2), round(len(times) / max(spent, 1e-6), 3), scenes.scene_hash(clean),
                show.warnings + camera.warnings, prepare=round(ready, 2), draw=round(spent, 2))
