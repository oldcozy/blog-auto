"""--selftest용: 그래픽 이름·ffmpeg를 확인하고 시험 그림을 만든다. python -m motion.probe <그림.png>"""

import json
import subprocess
import sys

import cv2
import numpy as np

from . import engine, geom, system


def real_exe():
    """지금 돌고 있는 진짜 실행 파일(Windows). venv의 python.exe가 원본 파이썬을 다시 띄우는 실행기일 수 있어 직접 묻는다."""
    if not system.WINDOWS:
        return ""
    import ctypes
    path = ctypes.create_unicode_buffer(32768)
    ctypes.windll.kernel32.GetModuleFileNameW(None, path, len(path))
    return path.value


def picture():
    """흙·돌·물길이 있는 시험 그림(1080×1920)."""
    h, w = 1920, 1080
    ground = np.dstack([geom.blobs(w, h, 26, i) for i in (1, 2, 3)]).astype("f4")
    out = np.float32([62, 92, 128]) * (.55 + .7 * ground)
    out[:560] = np.float32([210, 188, 160]) * (.85 + .2 * ground[:560])
    cv2.polylines(out, [np.int32([(80, 620), (300, 820), (460, 1100), (640, 1500), (900, 1920)])], False, (70, 64, 52), 130, cv2.LINE_AA)
    return np.clip(out, 0, 255).astype(np.uint8)


def main(path):
    cv2.imencode(".png", picture())[1].tofile(path)
    ctx = engine.open_context()
    exe = engine.ffmpeg_exe()
    try:
        done = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30, **system.popen_flags())
        ok = "libx264" in done.stdout
        text = f"{'됨' if ok else 'libx264가 없음'} · {exe}"
    except (OSError, subprocess.SubprocessError) as exc:
        ok, text = False, f"안 됨: {exc}"
    print(json.dumps({"renderer": engine.renderer_name(ctx), "version": ctx.info.get("GL_VERSION", "?"), "ffmpeg": text, "ffmpeg_ok": ok,
                      "exe": real_exe()}, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1])
