"""완성본 검수(이슈 #147): 영상이 다 되면 1초 간격 그림과 자막 시간표를 Claude가 보고 글과 화면이 어긋난 장면을 최대 3개 알린다.

심한 것(글과 화면이 반대, 말한 일이 안 보임)은 스스로 한 바퀴만 고친다(이슈 #160, self_fix). 그 밖의 것과 고칠 수 없는 것은 알리기만 하고, 화면의
[이 장면 다시]가 기존 다시 그리기로 이어진다. 결과는 options["final_review"]에 두고, 새 영상이
나오면 새로 본다. 소리만 다시 섞은 영상은 화면이 같으니 앞의 결과를 그대로 둔다. 보지 못해도 영상은 그대로 완성이다.

영상을 늦추지 않는다(#145): 영상 걸음(jobs.RenderStep)은 영상을 먼저 저장해 보이고 볼 것만 적어 둔다(mark, options["final_check"]). 검수는 그 뒤
워커의 따로 된 일(process_next)이다. 보다가 워커가 죽어도 영상은 남고, 다시 켜지면 한 번 더 본다(TRIES_MAX번까지). 보는 사이 돌아가거나
새 영상이 나오면 결과를 버린다."""

import contextlib
import logging
import shutil
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app import models
from app.ai import picture_check as critic
from app.ai.pictures import pack
from app.clips import media
from app.clips import render as clip_render
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import opening, picture_review, sound

logger = logging.getLogger("worker")

KEY = "final_review"
TODO_KEY = "final_check"  # options: 아직 보지 않은 영상 {video, tries}
TRIES_MAX = 2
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
    """1초 간격 그림표들. 칸 왼쪽 위에 초와 장면 번호를 적는다. starts는 (장면 시작 초, 장면 번호) 차례대로."""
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
        made.append(pack(image))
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


def run(data, relative: str, ask=None, judging: dict | None = None) -> dict | None:
    """{items: [{n, at, why, kind, by, fix}], checked: bool, opening}. 꺼져 있으면 None. 절대 던지지 않는다. judging(self_fix.judging)이 있으면 고치기 전
    영상과 견준 결과(judged: {new, why}, 못 견줬으면 None)도."""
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
        sheets, table = _sheets(relative, starts), table_of(data, seconds, chunks)
        judged = critic.better(_sheets(judging["before"], starts), sheets, table, judging["fixed"], ask) if judging else None
        dolls = any(visual.kind == models.SF_ASSET_DOLL for visual in data.visuals.values())
        items = critic.mismatches(sheets, table, [n for _, n in starts], ask, **({"doll": True} if dolls else {}))
    except Exception as exc:  # 알림은 덤이다
        logger.warning(f"shortform final check skipped: {exc}", extra=log)
        return {"items": [], "checked": False, "opening": first}
    logger.info(f"shortform final check in {time.monotonic() - started:.1f}s: {[item['n'] for item in items]}", extra=log)
    return {"items": items, "checked": True, "opening": first, **({"judged": judged} if judging else {})}


def _sheets(relative: str, starts: list[tuple[float, int]]) -> list[bytes]:
    with tempfile.TemporaryDirectory(prefix="shortform-check-") as tmp:
        return sheets_of(Path(get_settings().upload_dir) / relative, starts, Path(tmp))


def mark(sf: models.Shortform, remix: bool = False) -> None:
    """새 영상(sf.video_path)을 저장하는 커밋에서 부른다: 예전 결과를 지우고 볼 것으로 적는다. 소리만 다시 섞었으면 화면이 같아 결과를 두고,
    아직 못 본 것이었으면 새 파일을 보게 한다."""
    options = dict(sf.options or {})
    waiting = options.pop(TODO_KEY, None)
    if not remix:
        options.pop(KEY, None)
    if waiting if remix else picture_review.on():
        options[TODO_KEY] = {"video": sf.video_path, "tries": 0}
    sf.options = options


def _pending(sf: models.Shortform) -> dict:
    found = (sf.options or {}).get(TODO_KEY)
    return found if isinstance(found, dict) and found.get("video") and found["video"] == sf.video_path else {}


def waiting(sf: models.Shortform) -> bool:
    """지금 영상을 볼 차례가 남아 있는가."""
    return bool(_pending(sf))


def _write(session: Session, sf: models.Shortform, **values) -> None:
    """options만 고친다(None이면 지운다). 덮어쓰기 방지 시각은 그대로: 검수 때문에 사람이 누른 것이 409가 되지 않게."""
    options = {k: v for k, v in {**(sf.options or {}), **values}.items() if v is not None}
    session.execute(update(models.Shortform).where(models.Shortform.id == sf.id)
                    .values(options=options, updated_at=models.Shortform.updated_at).execution_options(synchronize_session=False))
    session.commit()


def anything() -> bool:
    """볼 것이나 스스로 고칠 것이 있는가(옆 줄이 스레드를 띄우기 전에 본다)."""
    from app.shortform import self_fix

    with SessionLocal() as session:
        return session.scalar(select(models.Shortform.id).where(models.Shortform.status == models.SF_FINAL_REVIEW, or_(
            models.Shortform.options[(TODO_KEY, "video")].as_string().is_not(None),
            models.Shortform.options[(self_fix.KEY, "state")].as_string() == self_fix.TODO)).limit(1)) is not None


def process_next(beat=None, ask=None) -> bool:
    """아직 보지 않은 완성 영상 하나를 본다. 볼 것이 없으면 찾아 둔 심한 어긋남을 고친다(self_fix). 할 일이 없으면 False. beat(문구)는 부르는 동안 켜 둘 심장박동, ask는 시험용."""
    from app.shortform import jobs, self_fix

    with SessionLocal() as session:
        found = session.scalars(select(models.Shortform.id).where(
            models.Shortform.status == models.SF_FINAL_REVIEW, models.Shortform.options[(TODO_KEY, "video")].as_string().is_not(None))
            .order_by(models.Shortform.id).limit(1)).first()
        sf = session.get(models.Shortform, found, with_for_update=True, populate_existing=True) if found else None
        if sf is None or sf.status != models.SF_FINAL_REVIEW:
            session.commit()
            return found is not None or self_fix.process_next(beat, ask)
        todo, judging = _pending(sf), self_fix.judging(sf)
        if not todo or int(todo.get("tries") or 0) >= TRIES_MAX or not picture_review.on():
            if judging:  # 끝내 견주지 못했다: 본 적 있는 예전 영상으로
                self_fix.finish(session, sf, None, [])
            _write(session, sf, **{TODO_KEY: None})
            return True
        relative = todo["video"]
        data = jobs.RenderStep.job_of(session, sf)
        _write(session, sf, **{TODO_KEY: {**todo, "tries": int(todo.get("tries") or 0) + 1}})  # 보다가 죽어도 끝없이 되풀이하지 않게
    with beat(f"숏폼 {data.shortform_id} 완성 영상 검수 중") if beat else contextlib.nullcontext():
        checked = run(data, relative, ask, judging)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, data.shortform_id, with_for_update=True, populate_existing=True)
        if sf is not None and _pending(sf):
            keep = checked if sf.status == models.SF_FINAL_REVIEW else None
            if keep and judging:
                judged = keep.pop("judged", None)
                if judged is None and int(_pending(sf).get("tries") or 0) < TRIES_MAX:
                    session.commit()  # 한 번 더 견줘 본다
                    return True
                if self_fix.finish(session, sf, judged, keep["items"]) == self_fix.OLD:
                    _write(session, sf, **{TODO_KEY: None})  # 앞의 검수 결과도 함께 돌아왔다
                    return True
            fixing = self_fix.plan(sf, keep["items"]) if keep else None
            _write(session, sf, **{TODO_KEY: None if keep else (sf.options or {}).get(TODO_KEY), **({KEY: keep} if keep else {}),
                                   **({self_fix.KEY: fixing} if fixing else {})})
        else:
            session.commit()
            logger.info("shortform changed while checking the final video, result dropped",
                        extra={"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_final_check"})
    return True


def view(sf: models.Shortform) -> dict | None:
    """영상 확인에서 보일 것. 지금 영상의 결과가 아니면 None. 아직 보는 중이면 checking. 스스로 고치는 중이거나 고쳤으면 fix(self_fix.view)."""
    from app.shortform import self_fix

    fix = self_fix.view(sf)
    more = {"fix": fix} if fix else {}
    if not sf.video_path or sf.status != models.SF_FINAL_REVIEW:
        return {"items": [], "checked": False, "opening": None, **more} if fix and fix["state"] == self_fix.MAKING else None
    found = (sf.options or {}).get(KEY)
    if _pending(sf):
        return {"items": [], "checked": False, "opening": None, "checking": True, **more}
    return {**found, "items": [{key: item[key] for key in ("n", "at", "why")} for item in found.get("items") or []], **more} if isinstance(found, dict) else None
