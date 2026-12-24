"""완성본의 첫 3초(이슈 #147): 넘기지 않을 까닭이 있는지. 막지 않고 알리기만 한다(final_review.run이 함께 부른다).

- stillness: 첫 1초 동안 화면이 얼마나 바뀌는지 코드로 잰다(자막 띠는 빼고. 자막만 바뀌는 것은 화면이 바뀐 것이 아니다).
- sheet: 0·0.5·1·2·3초 화면 다섯 칸. Claude에게 "넘기지 않을 까닭이 있는가"를 묻는다(app/ai/picture_check.opening)."""

import io
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.clips import render as clip_render
from app.clips.style_explain import CAPTION_BAND, CAPTION_CENTER
from app.config import get_settings
from app.shortform import sound

TIMES = (0.0, 0.5, 1.0, 2.0, 3.0)
CELL = (324, 576)
SMALL = (108, 192)
STEP = 10  # 첫 1초를 재는 초당 화면 수
STILL_BELOW = 3.0  # 첫 화면과의 밝기 차이 평균(0~255)이 끝까지 이보다 작으면 거의 안 바뀐 것


def frames(video: Path, size: tuple[int, int], rate: float, seconds: float, timeout: float = 60) -> np.ndarray:
    """처음 seconds초의 화면들(장, 세로, 가로, RGB)."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        raise sound.SoundError("no ffmpeg")
    proc = subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-t", f"{seconds + 0.2:.2f}", "-i", str(video), "-an", "-vf",
         f"fps={rate:g}:start_time=0:round=up,scale={size[0]}:{size[1]}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, timeout=timeout)
    whole = size[0] * size[1] * 3
    count = len(proc.stdout) // whole
    if proc.returncode != 0 or not count:
        raise OSError(proc.stderr.decode("utf-8", "replace").strip()[-300:] or "no frames")
    return np.frombuffer(proc.stdout[:count * whole], dtype=np.uint8).reshape(count, size[1], size[0], 3)


def change(video: Path) -> float:
    """첫 1초에 첫 화면에서 가장 많이 달라진 정도(밝기 차이 평균, 자막 띠 빼고)."""
    seen = frames(video, SMALL, STEP, 1.0)[:STEP + 1].astype(np.float32).mean(axis=3)
    scale = SMALL[1] / clip_render.HEIGHT
    top, bottom = round((CAPTION_CENTER - CAPTION_BAND / 2) * scale), round((CAPTION_CENTER + CAPTION_BAND / 2) * scale)
    seen = np.delete(seen, slice(top, bottom), axis=1)
    return float(max((np.abs(one - seen[0]).mean() for one in seen[1:]), default=0.0))


def sheet(video: Path) -> bytes:
    """0·0.5·1·2·3초 화면을 옆으로 붙인 JPEG(칸 왼쪽 위에 초)."""
    seen = frames(video, CELL, 2, TIMES[-1])
    font = ImageFont.load_default(34)
    canvas = Image.new("RGB", (CELL[0] * len(TIMES), CELL[1]))
    for index, at in enumerate(TIMES):
        canvas.paste(Image.fromarray(seen[min(round(at * 2), len(seen) - 1)]), (index * CELL[0], 0))
        ImageDraw.Draw(canvas).text((index * CELL[0] + 8, 6), f"{at:g}s", font=font, fill=(255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0))
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=85)
    return out.getvalue()
