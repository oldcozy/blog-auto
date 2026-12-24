"""완성본 검수(이슈 #147): 영상이 다 되면 1초 간격 그림과 자막 시간표를 Claude가 보고 글과 화면이 어긋난 장면을 최대 3개 알린다.

알리기만 한다(저절로 다시 만들지 않는다). 화면의 [이 장면 다시]가 기존 다시 그리기로 이어진다. 결과는 options["final_review"]에 두고, 새 영상이
나오면 새로 본다. 소리만 다시 섞은 영상은 화면이 같으니 앞의 결과를 그대로 둔다. 보지 못해도 영상은 그대로 완성이다."""

import io
import logging
import shutil
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app import models
from app.ai import picture_check as critic
from app.clips import media
from app.clips import render as clip_render
from app.config import get_settings
from app.shortform import opening, picture_review, sound

logger = logging.getLogger("worker")

KEY = "final_review"
CELL = (216, 384)
COLUMNS, ROWS = 5, 4  # 한 장에 20초. 60초면 세 장


def table_of(data, seconds: list[float], chunks: list) -> list[tuple[float, float, int, str]]:
    """자막 시간표: (시작, 끝, 장면 번호, 글). 렌더러처럼 프레임 수로 장면 시작을 센다."""
    rows, frames = [], 0
    for index, (scene, length, lines) in enumerate(zip(data.scenes, seconds, chunks), start=1):
        start = frames / clip_render.FPS
        frames += clip_render.scene_frames(length)
        rows += [(start + a, start + b, int(scene.get("n") or index), text.replace("==", "")) for a, b, text in lines]
    return rows


def sheets_of(video: Path, starts: list[tuple[float, int]], workdir: Path, timeout: float = 120) -> list[bytes]:
    """1초 간격 그림표들(JPEG). 칸 왼쪽 위에 초와 장면 번호를 적는다. starts는 (장면 시작 초, 장면 번호) 차례대로."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        raise sound.SoundError("no ffmpeg")
    proc = clip_render.run_measured(
        [*clip_render.ffmpeg_head(ffmpeg), "-i", str(video), "-an", "-vf",
         f"fps=1:start_time=0:round=up,scale={CELL[0]}:{CELL[1]},tile={COLUMNS}x{ROWS}", "-q:v", "4", str(workdir / "sheet-%02d.jpg")], timeout)
    if proc.returncode != 0:
        raise OSError((proc.stderr or "").strip()[-300:])
    font = ImageFont.load_default(26)
    made = []
    total = media.probe(video).seconds
    for page, path in enumerate(sorted(workdir.glob("sheet-*.jpg"))):
        with Image.open(path) as opened:
            image = opened.convert("RGB")
        draw = ImageDraw.Draw(image)
        for cell in range(COLUMNS * ROWS):
            at = page * COLUMNS * ROWS + cell
            if at >= total:
                break
            n = next((number for start, number in reversed(starts) if start <= at + 0.02), starts[0][1])
            draw.text(((cell % COLUMNS) * CELL[0] + 8, (cell // COLUMNS) * CELL[1] + 6), f"{at}s #{n}", font=font, fill=(255, 255, 255),
                      stroke_width=3, stroke_fill=(0, 0, 0))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=82)
        made.append(out.getvalue())
    if not made:
        raise OSError("no frames")
    return made


def _opening(data, video: Path, log: dict, ask=None) -> dict:
    """첫 3초: {still(첫 1초에 화면이 거의 안 바뀜, 못 재면 None), stay(넘기지 않을 까닭이 있는가, 못 물으면 None), why}."""
    found: dict = {"still": None, "stay": None, "why": ""}
    try:
        moved = opening.change(video)
        found["still"] = moved < opening.STILL_BELOW
        logger.info(f"shortform opening change {moved:.1f}", extra=log)
        line = " ".join(str(scene.get("text") or "") for scene in data.scenes[:2]).replace("==", "")
        found.update(critic.opening(opening.sheet(video), line, ask))
    except Exception as exc:  # 알림은 덤이다
        logger.warning(f"shortform opening check skipped: {exc}", extra=log)
    return found


def run(data, relative: str, ask=None) -> dict | None:
    """{items: [{n, at, why}], checked: bool, opening}. 꺼져 있으면 None. 절대 던지지 않는다."""
    if not picture_review.on():
        return None
    from app.shortform import render

    log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_final_check"}
    started = time.monotonic()
    first = _opening(data, Path(get_settings().upload_dir) / relative, log, ask)
    try:
        _, voice_seconds = render._voice(data)
        seconds, chunks = render.timing(data, voice_seconds)
        starts, frames = [], 0
        for index, (scene, length) in enumerate(zip(data.scenes, seconds), start=1):
            starts.append((frames / clip_render.FPS, int(scene.get("n") or index)))
            frames += clip_render.scene_frames(length)
        with tempfile.TemporaryDirectory(prefix="shortform-check-") as tmp:
            sheets = sheets_of(Path(get_settings().upload_dir) / relative, starts, Path(tmp))
        items = critic.mismatches(sheets, table_of(data, seconds, chunks), [n for _, n in starts], ask)
    except Exception as exc:  # 알림은 덤이다
        logger.warning(f"shortform final check skipped: {exc}", extra=log)
        return {"items": [], "checked": False, "opening": first}
    logger.info(f"shortform final check in {time.monotonic() - started:.1f}s: {[item['n'] for item in items]}", extra=log)
    return {"items": items, "checked": True, "opening": first}


def view(sf: models.Shortform) -> dict | None:
    """영상 확인에서 보일 것. 지금 영상의 결과가 아니면 None."""
    found = (sf.options or {}).get(KEY)
    return dict(found) if isinstance(found, dict) and sf.video_path and sf.status == models.SF_FINAL_REVIEW else None
