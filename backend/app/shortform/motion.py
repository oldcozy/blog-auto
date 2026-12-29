"""숏폼 움직임 걸음(이슈 #128, docs/tasks/shortform-motion.md): 목소리를 맞춘 뒤 렌더 앞에서 장면마다 멈춘 그림을 움직이는 영상으로.

대기열은 shortform_motions 한 줄 한 줄이다(차례는 app/models.py MOTION_*). 숏폼 상태는 늘리지 않고 render_queued에 머문다: 목소리·그림
바꾸기·되돌리기·그만두기·지우기를 막거나 여는 규칙(states·assets·narration)이 render_queued를 이미 다루고, 코드를 되돌려도
옛 워커가 그대로 집어 확대 방식으로 만든다. 걸음이 열려 있는 동안(ShortformMotionRun.finished_at이 빈 동안) jobs.claim_next가 그 편의
렌더를 집지 않는다.

- 워커(process_next): Claude 호출(레시피 쓰기·시험 그림 보기) 한 묶음씩. 그리기를 기다리며 멈추지 않는다.
- 노트북 프로그램(motion_agent_api.py): 시험 그림·최종 장면 영상 하나씩 가져가 그린다.
- 낡은 결과: 숏폼이 render_queued가 아니거나 걸음이 닫혔거나 맡김 표시(claim_token)가 다르면 버린다. 새 걸음을 열면 앞의 걸음은 닫힌다.
- 속이 드러나는 장면(이슈 #141): assets.after_picture가 주는 뒤 그림이 있으면 앞·뒤를 함께 Claude와 프로그램에 준다. 어느 짝으로 만들었는지는
  source_path에 "앞|뒤@내용 표시"로 적는다(DB 칸을 늘리지 않는다. 짝이 바뀌면 다른 그림으로 본다).
- 안 될 때(이슈 #160): (뒤 그림이 있으면 앞 그림만으로 다시 → ) 레시피 세 번 → 핵심 움직임 하나만 남겨 두 번(level core) → 그 움직임에 맞게 그림을 한 번
  다시 그려 두 번(level redraw → redrawn) → 입체감·카메라만(level camera) → 지금의 확대 방식(failed). 프로그램·Claude가 멈췄거나 시간이 넘은 것은 핵심만으로
  나아질 일이 아니라 바로 카메라로 간다. 다시 그리는 장면 수는 한 편 상한(redraws)을, 시간은 걸음의 상한(_budget)을 지킨다. 걸음은 언제나 끝나고 영상은 언제나 완성된다.
- 장면의 움직임 목표(visual.change)가 있으면 레시피·채점의 첫째 기준이고, 카메라뿐인 답은 실패로 본다.
- 움직이는 인형 편(이슈 #179)의 줄(level이 models.MOTION_LEVELS_DOLL)은 표·맡기기·받기만 함께 쓰고 나머지는 doll.py가 한다.
- 잠그는 차례는 언제나 숏폼 → 걸음·장면 줄(API·워커 같음).
"""

import hashlib
import io
import logging
import re
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from app import drawing, models
from app.agent_common import ONLINE_SECONDS, enabled
from app.ai import claude_code
from app.ai import motion as writer
from app.clips import motion_recipe as recipes
from app.clips.render import FPS, HEIGHT, PORTRAIT_MAX_RATIO, WIDTH
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import cards, jobs, look
from app.timeutil import as_utc, now

logger = logging.getLogger("worker")
M = models

OPTION_KEY = "motion"  # shortforms.options: [그림에 움직임 넣기]를 켰는지(다음 편의 기본값)
FOLDER = "motion"  # shortforms/<id>/motion/
LEASE_SECONDS = 120  # 맡은 프로그램이 이만큼 연락이 없으면 다시 대기로
JOB_MAX_SECONDS = 1200  # 연락은 되지만 이만큼 지나도 끝나지 않는 일은 실패로
GIVE_UP_SECONDS = 240  # 프로그램이 이만큼 꺼져 있으면 기다리지 않고 확대 방식으로(잠깐 다시 켜는 것은 기다린다)
DEPLOY_SILENCE = 900  # 서버를 다시 켠 바로 뒤라도 이만큼 조용했으면 원래 꺼져 있던 것이다
HARD_EXTRA_SECONDS = 900  # 시간 상한(config) 뒤 카메라만으로 마무리할 여유
OTHERS_JOB_SECONDS = 2400  # 다른 편의 일 하나가 붙들 수 있는 시간(doll.JOB_MAX_SECONDS)
ATTEMPTS_MAX = 3  # 시험 그림을 보고 고치는 횟수
AGAIN_FROM = 1  # 한 단계 내려가 다시 정한 장면은 이만큼 본 것으로 세어 시작한다(두 번까지만 더 본다)
REDRAW_UNTIL = 0.7  # 걸음 시간의 이만큼이 지났으면 그림을 새로 그리지 않는다(그린 뒤 움직임을 정하고 그릴 시간이 남아야 한다)
ASKS_MAX = 2  # 답이 이상하거나 Claude가 멈췄을 때 같은 차례를 다시 묻는 횟수
TRIES_MAX = 3  # 같은 그림을 프로그램에 다시 주는 횟수
REVIEW_WAIT_SECONDS = 90  # 시험 그림이 묶음(writer.BATCH)만큼 모이길 기다리는 시간
SOURCE_SIDE = 2880  # 프로그램에 주는 그림의 긴 변(렌더의 준비 크기와 같다)
PICTURE_ERRORS = (*drawing.PHOTO_ERRORS, SyntaxError, ValueError)  # 깨진 PNG는 Pillow가 SyntaxError를 내기도 한다
SHEETS = ((WIDTH * 2, HEIGHT), (WIDTH * 2, HEIGHT + WIDTH))  # 시험 그림의 크기: 여덟 칸, 또는 그 아래에 확대한 여덟 칸(엔진 4부터)
SAMPLES_GOOD, SAMPLES_BAD, SAMPLES_KEEP = 3, 2, 300
ORPHAN_SECONDS = 3600
CLEAN_EVERY = 600
GUESS_PREVIEW, GUESS_FINAL, GUESS_ASK = 15.0, 60.0, 60.0  # 걸린 시간 기록이 없을 때 어림(초)

FAULTS_MAX = 5  # 한 걸음에서 받은 결과가 하나도 없이 프로그램 탓 실패가 이만큼이면 그래픽 고장으로 보고 그만둔다
OFFLINE_NOTE = "움직임 프로그램이 꺼져 있어 확대 방식으로 만들었어요"
MEMORY_NOTE = "노트북 메모리가 모자라 확대 방식으로 만들었어요"
BROKEN_NOTE = "노트북 그래픽에 문제가 있어 확대 방식으로 만들었어요"
DRAW_NOTE = "노트북이 이 장면을 그리지 못했어요"  # 자세한 오류는 로그에
FRONT_NOTE = "속이 드러나는 움직임이 어색해 앞 그림만 움직였어요"
TIME_NOTE = "정해 둔 시간이 넘어 남은 장면은 확대 방식으로 만들었어요"
_started = time.monotonic()  # 서버를 다시 켠 바로 뒤에는 프로그램의 마지막 연락이 오래돼 보인다


def _log(row_or_id, stage: str) -> dict:
    shortform_id = getattr(row_or_id, "shortform_id", row_or_id)
    return {"job_id": f"shortform-{shortform_id}", "stage": stage}


def folder(shortform_id: int) -> Path:
    return jobs.shortform_dir(shortform_id) / FOLDER


def absolute(relative: str) -> Path:
    return Path(get_settings().upload_dir) / relative


# ---------- 프로그램 연결 ----------

def touch(session: Session, version: str = "", waiting: bool = False) -> None:
    """프로그램의 연락을 적는다(커밋까지). 처음 두 요청이 겹쳐도 하나만 남는다. waiting(메모리가 모자라 일을 받지 않음)은 따로 적는다:
    last_seen_at을 그대로 둬 꺼진 것과 똑같이 오래 기다리지 않고, 화면에는 까닭을 다르게 보여 준다."""
    row = session.get(M.MotionAgentConnection, 1)
    if row is None:
        seen = now() - timedelta(days=1) if waiting else now()
        session.add(M.MotionAgentConnection(id=1, last_seen_at=seen, waiting_at=now() if waiting else None, version=version))
        try:
            session.commit()
            return
        except IntegrityError:
            session.rollback()
            row = session.get(M.MotionAgentConnection, 1)
    if waiting:
        row.waiting_at = now()
    else:
        row.last_seen_at, row.waiting_at = now(), None
    if version:
        row.version = version
    session.commit()


def _silent_seconds(session: Session) -> float:
    row = session.get(M.MotionAgentConnection, 1, populate_existing=True)
    return (now() - as_utc(row.last_seen_at)).total_seconds() if row else float("inf")


def agent_state(session: Session) -> str:
    """화면에 보일 프로그램 상태: "on" | "memory"(켜져 있지만 메모리가 모자라 기다림) | "off"."""
    if not enabled():
        return "off"
    silent = _silent_seconds(session)
    row = session.get(M.MotionAgentConnection, 1)
    if row is not None and row.waiting_at is not None and (now() - as_utc(row.waiting_at)).total_seconds() < ONLINE_SECONDS:
        return "memory"
    return "on" if silent < ONLINE_SECONDS else "off"


def _engine(session: Session) -> int:
    """지금 프로그램의 엔진 번호(모르면 0). 앱과 프로그램이 따로 다시 켜지므로 새 효과는 이것을 보고 맡긴다."""
    return _version(session, 0)


def blocks_version(session: Session) -> int:
    """지금 프로그램의 블록 장면(움직이는 인형, 이슈 #179) 엔진 번호. 알리지 않는 예전 프로그램이면 0."""
    return _version(session, 1)


def version_text(engine: str, blocks: str) -> str:
    """연결 줄의 version에 적는 글: "엔진" 또는 "엔진 블록"(DB 칸을 늘리지 않는다)."""
    return " ".join(part[:19] for part in (engine.strip() or "0", blocks.strip()) if part) if blocks.strip() else engine


def _version(session: Session, at: int) -> int:
    row = session.get(M.MotionAgentConnection, 1)
    parts = row.version.split() if row is not None else []
    return int(parts[at]) if len(parts) > at and parts[at].isascii() and parts[at].isdigit() else 0


def _unknown_effects(session: Session, row: models.ShortformMotion) -> frozenset:
    """이 장면에 쓸 수 없는 효과: 프로그램이 아직 모르는 것, 뒤 그림이 없을 때의 reveal."""
    engine = _engine(session)
    return frozenset(kind for kind, since in recipes.SINCE.items() if engine < since or (kind == "reveal" and not after_of(row)))


def online(session: Session) -> bool:
    return agent_state(session) == "on"


def _off_note(session: Session) -> str:
    return MEMORY_NOTE if agent_state(session) == "memory" else OFFLINE_NOTE


def _expected(session: Session) -> bool:
    """꺼진 것으로 보고 바로 확대 방식으로 갈지, 기다려 볼지. 잠깐 조용한 것(배포로 서버가 다시 뜨는 동안, 연락 한두 번 놓침)은 켜진
    것으로 본다. 정말 꺼졌으면 sweep이 GIVE_UP_SECONDS 뒤에 마무리한다."""
    silent = _silent_seconds(session)
    if silent > DEPLOY_SILENCE:
        return False
    return enabled() and min(silent, time.monotonic() - _started) <= GIVE_UP_SECONDS


# ---------- 켜기·끄기 ----------

def is_on(sf: models.Shortform) -> bool:
    if look.is_doll(sf):  # 인형 장면은 움직임을 끌 수 없다(멈춘 그림이 따로 없다)
        return True
    return (sf.options or {}).get(OPTION_KEY) is True


def default_on(session: Session, sf: models.Shortform) -> bool:
    """[그림에 움직임 넣기]의 처음 값: 이 편에서 고른 것, 없으면 주인이 최근 편에서 고른 것, 그것도 없으면 켬."""
    if isinstance((sf.options or {}).get(OPTION_KEY), bool):
        return sf.options[OPTION_KEY]
    for options in session.scalars(select(M.Shortform.options).where(M.Shortform.owner_id == sf.owner_id)
                                   .order_by(M.Shortform.id.desc()).limit(50)):
        if isinstance(options, dict) and isinstance(options.get(OPTION_KEY), bool):
            return options[OPTION_KEY]
    return True


# ---------- 장면 그림 ----------

def scene_source(sf: models.Shortform, asset: models.ShortformAsset | None) -> tuple[str, bool]:
    """장면에서 움직일 그림 (업로드 폴더 기준 경로, 글자 카드 배경인지). 움직일 것이 없으면 ("", …): 올린 영상 조각, 배경 없는 글자 카드."""
    if asset is None or asset.kind in M.SF_ASSET_VIDEO_KINDS:
        return "", False
    if asset.kind == M.SF_ASSET_CARD:
        return jobs.card_background(sf, asset), True
    return asset.path, False


def after_ref(session: Session, sf: models.Shortform, n: int, source: str) -> str:
    """장면의 뒤 그림 "경로@내용 표시"(업로드 폴더 기준). 없거나 앞 그림과 크기가 다르면 "". 무슨 일이 있어도 편을 막지 않는다."""
    from app.shortform import assets  # assets → jobs → motion 순환 피하기

    find = getattr(assets, "after_picture", None)  # 짝 이슈(#140)가 만든다
    if find is None or not source:
        return ""
    try:
        path = find(session, sf, n)
        if path is None:
            return ""
        root = Path(get_settings().upload_dir).resolve()
        path = (root / path).resolve()
        relative = path.relative_to(root).as_posix()
        with Image.open(path) as after, Image.open(absolute(source)) as front:
            if after.size != front.size:
                logger.warning(f"after picture size differs (scene {n})", extra=_log(sf.id, "shortform_motion"))
                return ""
        ref = f"{relative}@{hashlib.sha256(path.read_bytes()).hexdigest()[:8]}"
        return ref if "|" not in ref and len(source) + 1 + len(ref) <= 300 else ""
    except Exception as exc:  # 약속한 함수의 어떤 오류든 뒤 그림이 없는 것으로
        logger.warning(f"after picture unusable (scene {n}): {type(exc).__name__}: {exc}", extra=_log(sf.id, "shortform_motion"))
        return ""


def _pair(source: str, after: str) -> str:
    return f"{source}|{after}" if after else source


def front_of(row: models.ShortformMotion) -> str:
    return row.source_path.partition("|")[0]


def after_of(row: models.ShortformMotion) -> str:
    """이 장면이 쓰는 뒤 그림(업로드 폴더 기준). 없거나 앞 그림만으로 물러났으면 ""."""
    return "" if row.level == M.MOTION_LEVEL_FRONT else row.source_path.partition("|")[2].rpartition("@")[0]


def _usable(relative: str, card: bool) -> bool:
    """세로 그림인지. 가로로 넓은 그림은 지금처럼 옆으로 훑는 것이 나아 넣지 않는다(카드 배경은 원래 가운데를 잘라 쓴다)."""
    try:
        with Image.open(absolute(relative)) as image:
            w, h = image.size
            if image.getexif().get(0x0112) in (5, 6, 7, 8):
                w, h = h, w
    except PICTURE_ERRORS:
        return False
    return card or w / h <= PORTRAIT_MAX_RATIO


def source_jpeg(relative: str, card: bool) -> bytes:
    """프로그램과 Claude에 주는 그림(JPEG): 방향을 바로잡고 9:16으로 가운데를 자른다(렌더 prepare_photo와 같은 자리). 카드 배경은 영상에
    쓰는 것처럼 어둡게. 열 수 없으면 PICTURE_ERRORS."""
    path = absolute(relative)
    if card:
        image = cards.backdrop(path)
    else:
        image = drawing.open_photo(path, SOURCE_SIDE)
        w, h = image.size
        size = (round(h * WIDTH / HEIGHT), h) if w / h > WIDTH / HEIGHT else (w, round(w * HEIGHT / WIDTH))
        image = ImageOps.fit(image, size, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=94)
    return buffer.getvalue()


# ---------- 걸음 열기·닫기 ----------

def open_run(session: Session, shortform_id: int) -> models.ShortformMotionRun | None:
    return session.scalars(select(M.ShortformMotionRun).where(
        M.ShortformMotionRun.shortform_id == shortform_id, M.ShortformMotionRun.finished_at.is_(None))
        .order_by(M.ShortformMotionRun.id.desc()).limit(1)).first()


def latest_run(session: Session, shortform_id: int) -> models.ShortformMotionRun | None:
    return session.scalars(select(M.ShortformMotionRun).where(M.ShortformMotionRun.shortform_id == shortform_id)
                           .order_by(M.ShortformMotionRun.id.desc()).limit(1)).first()


def rows_of(session: Session, run_id: int) -> list[models.ShortformMotion]:
    return list(session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.run_id == run_id)
                                .order_by(M.ShortformMotion.scene_no).execution_options(populate_existing=True)))


def waiting():
    """렌더를 아직 집으면 안 되는 편(jobs.claim_next의 조건): 움직임 걸음이 열려 있다."""
    oldest = now() - timedelta(seconds=_budget() + HARD_EXTRA_SECONDS + OTHERS_JOB_SECONDS + 600)  # sweep이 못 닫아도 영상은 언젠가 만든다
    # 인형 편은 프로그램이 켜질 때까지 기다린다(그림으로 대신하지 않는다)
    dolls = select(M.ShortformMotion.id).where(M.ShortformMotion.run_id == M.ShortformMotionRun.id,
                                               M.ShortformMotion.level.in_(M.MOTION_LEVELS_DOLL)).exists()
    return select(M.ShortformMotionRun.id).where(M.ShortformMotionRun.shortform_id == M.Shortform.id,
                                                 M.ShortformMotionRun.finished_at.is_(None),
                                                 or_(M.ShortformMotionRun.started_at > oldest, dolls)).exists()


def _budget() -> int:
    return get_settings().shortform_motion_budget_minutes * 60


def _release(row: models.ShortformMotion) -> None:
    """맡긴 일을 거둔다. 프로그램은 한 번에 하나만 그리므로, 그동안 차례를 기다린 다른 편의 시계는 그만큼 뒤로 민다(#185)."""
    session = object_session(row)
    if row.claimed_at is not None and session is not None:
        claimed, until = as_utc(row.claimed_at), now()
        _lock_clocks(session)
        for other in session.scalars(select(M.ShortformMotionRun).where(
                M.ShortformMotionRun.id != row.run_id, M.ShortformMotionRun.finished_at.is_(None)).order_by(M.ShortformMotionRun.id)
                .with_for_update().execution_options(populate_existing=True)):
            since = as_utc(other.started_at)
            other.started_at = since + max(until - max(claimed, since), timedelta(0))
    row.claim_token, row.claimed_at, row.lease_at = "", None, None


def _lock_clocks(session: Session) -> None:
    """열린 걸음의 줄을 모두 번호 순서로 잠근다. 남의 시계를 미는 곳은 여러 줄을 잠그므로, 제 걸음을 먼저 고쳐 쥔 채 앞 번호를 기다리면
    서로 물린다(#193). 그래서 아직 적지 않은 변경을 내보내지 않고(no_autoflush) 잠그기부터 한다."""
    with session.no_autoflush:
        session.execute(select(M.ShortformMotionRun.id).where(M.ShortformMotionRun.finished_at.is_(None))
                        .order_by(M.ShortformMotionRun.id).with_for_update()).all()


def _others_job(run_id: int):
    """다른 편의 일을 프로그램이 맡은 때(없으면 None)를 찾는 문장."""
    return select(func.min(M.ShortformMotion.claimed_at)).where(M.ShortformMotion.run_id != run_id, M.ShortformMotion.status.in_(M.MOTION_RUNNING))


def _elapsed(session: Session, run: models.ShortformMotionRun) -> float:
    """이 걸음이 쓴 시간(초). 프로그램이 다른 편을 그리던 시간은 뺀다: 끝난 일의 몫은 _release가 started_at에 더해 두었고, 지금 도는 일의 몫은
    여기서 뺀다. 맡은 때를 먼저 읽는다(그 사이 일이 끝나도 시간을 더 세는 쪽으로 틀리지 않게)."""
    busy = session.scalar(_others_job(run.id))
    since = as_utc(session.scalar(select(M.ShortformMotionRun.started_at).where(M.ShortformMotionRun.id == run.id)))
    return max(((as_utc(busy) if busy else now()) - since).total_seconds(), 0.0)


def _clocks(session: Session, run_id: int) -> dict[int, float]:
    """열려 있는 다른 걸음들이 지금까지 쓴 시간."""
    others = session.scalars(select(M.ShortformMotionRun).where(M.ShortformMotionRun.id != run_id, M.ShortformMotionRun.finished_at.is_(None))).all()
    return {run.id: _elapsed(session, run) for run in others}


def _hold_clocks(session: Session, run_id: int, before: dict[int, float]) -> None:
    """워커(Claude)도 한 번에 한 편만 본다. run_id의 편을 보는 동안 차례를 기다린 다른 편의 시계를 before에 멈춰 둔다(#186). 그새 연 걸음은 0부터.
    프로그램이 그리던 시간은 _elapsed에서 이미 빠져 있어 두 번 빼지 않는다."""
    for run in session.scalars(select(M.ShortformMotionRun).where(M.ShortformMotionRun.id != run_id, M.ShortformMotionRun.finished_at.is_(None))
                               .order_by(M.ShortformMotionRun.id).with_for_update().execution_options(populate_existing=True)).all():
        grown = _elapsed(session, run) - before.get(run.id, 0.0)
        run.started_at = as_utc(run.started_at) + timedelta(seconds=max(grown, 0.0))
    session.commit()


def hold_clock(session: Session, run_id: int, before: float) -> float:
    """물을 것이 있는데 차례가 오지 않은 걸음 하나의 시계를 before에 멈춰 둔다(#193, 겹쳐 물을 때의 _hold_clocks). 지금까지 쓴 시간을 돌려준다.
    걸음마다 따로 커밋해 한 번에 한 줄만 잠근다."""
    run = session.get(M.ShortformMotionRun, run_id, with_for_update=True, populate_existing=True)
    if run is None or run.finished_at is not None:
        session.commit()
        return before
    grown = max(_elapsed(session, run) - before, 0.0)
    run.started_at = as_utc(run.started_at) + timedelta(seconds=grown)
    session.commit()
    return before


def elapsed(session: Session, run_id: int) -> float:
    run = session.get(M.ShortformMotionRun, run_id)
    return _elapsed(session, run) if run is not None else 0.0


def _fail(row: models.ShortformMotion, reason: str) -> None:
    """이 장면은 지금의 확대 방식으로."""
    _release(row)
    row.status, row.error = M.MOTION_FAILED, reason


_CORE_LEVELS = (M.MOTION_LEVEL_CORE, M.MOTION_LEVEL_REDRAWN)  # 핵심 움직임 하나만 남기는 차례


def _set_recipe(row: models.ShortformMotion, recipe: dict, status: str) -> None:
    row.recipe, row.recipe_hash = recipe, recipes.recipe_hash(recipe)
    if not writer.moves(recipe):
        row.level = M.MOTION_LEVEL_CAMERA
    elif row.level not in (M.MOTION_LEVEL_FRONT, *_CORE_LEVELS):
        row.level = M.MOTION_LEVEL_RECIPE
    row.status, row.tries, row.asks = status, 0, 0


def _plan_again(row: models.ShortformMotion, level: str, history: list) -> None:
    """level 차례로 레시피부터 다시 정한다. 시간이 크게 늘지 않게 시험은 두 번까지만."""
    row.level, row.status, row.tries, row.asks = level, M.MOTION_PLAN, 0, 0
    row.attempts, row.best, row.history, row.recipe, row.recipe_hash, row.error = AGAIN_FROM, None, history, None, "", ""


def fall(row: models.ShortformMotion, reason: str, hurry: bool = False, awkward: bool = False) -> None:
    """한 단계 내려간다: 속이 드러나는 레시피 → 앞 그림만으로 다시 → (awkward: 움직임이 어색해서면) 핵심 하나만 → 그림을 새로 그려 핵심 하나만 →
    입체감·카메라만 → 확대 방식. hurry(시간이 넘음)면 다시 묻지 않는다. 그림을 새로 그릴 수 있는지는 _redraw가 본다."""
    _release(row)
    if not hurry and row.level == M.MOTION_LEVEL_RECIPE and after_of(row):
        _plan_again(row, M.MOTION_LEVEL_FRONT, [])  # 뒤 그림을 놓고 다시 정한다. 앞의 까닭·점수는 뒤 그림 것이라 비운다
        return
    if not hurry and awkward and row.level in (M.MOTION_LEVEL_RECIPE, M.MOTION_LEVEL_FRONT):
        _plan_again(row, M.MOTION_LEVEL_CORE, row.history or [])
        return
    if not hurry and awkward and row.level == M.MOTION_LEVEL_CORE:
        _plan_again(row, M.MOTION_LEVEL_REDRAW, row.history or [])
        return
    if row.level == M.MOTION_LEVEL_CAMERA:
        _fail(row, reason)
        return
    _set_recipe(row, writer.camera_only(row.recipe), M.MOTION_FINAL_QUEUED)
    row.error = reason


def _settle(session: Session, run: models.ShortformMotionRun) -> None:
    """모든 장면이 끝났으면 걸음을 닫는다(워커가 렌더를 집을 수 있게)."""
    session.flush()
    left = session.scalar(select(func.count()).select_from(M.ShortformMotion).where(
        M.ShortformMotion.run_id == run.id, M.ShortformMotion.status.not_in(M.MOTION_ENDED)))
    if not left and run.finished_at is None:
        run.finished_at = now()
        logger.info("shortform motion finished", extra=_log(run, "shortform_motion"))
        rows = rows_of(session, run.id)
        if any(row.level in M.MOTION_LEVELS_DOLL for row in rows):
            from app.shortform import doll

            doll.settled(session, session.get(M.Shortform, run.shortform_id), run, rows)


def close(session: Session, run: models.ShortformMotionRun, reason: str) -> None:
    """걸음을 그만둔다(되돌림·그만둠·새 걸음). 하던 장면은 실패로 두고 늦은 결과는 버린다."""
    for row in rows_of(session, run.id):
        if row.status not in M.MOTION_ENDED:
            _fail(row, reason)
    run.finished_at = now()


def _old_engine(row: models.ShortformMotion) -> bool:
    """예전 엔진으로 그린 장면인가. 해시에 엔진 번호가 들어 있어, 같은 레시피인데 해시가 다르면 엔진이 바뀐 것이다."""
    try:
        return recipes.recipe_hash(row.recipe) != row.recipe_hash
    except recipes.RecipeError:  # 지금 엔진이 받지 않는 레시피
        return True


def begin(session: Session, sf: models.Shortform, only: set[int] | None = None) -> models.ShortformMotionRun | None:
    """장면 길이가 정해진 뒤(목소리 걸음의 끝, 또는 [움직임 다시]) 움직임 걸음을 연다. sf는 잠근 행, 커밋은 부르는 쪽.
    그림과 쓰임(그림 장면인지 글자 카드 배경인지. 카드는 같은 그림을 어둡게 쓴다)이 같은 장면은 이어 쓴다: 길이(프레임 수)도 같으면 만든 영상 그대로, 길이만 바뀌었으면 통과한 레시피로 최종만 다시 그린다.
    예전 모양(LOOK)으로 그렸거나 고치다 못해 카메라만으로 끝난 장면은 처음부터 다시 정한다. 프로그램이 꺼져 있으면 다시 못 만드니 있는 것을 쓴다.
    only(영상 확인에서 고른 장면)를 주면 그 밖의 장면은 새로 시도하지 않는다(앞에서 안 된 장면은 확대 방식 그대로)."""
    if look.is_doll(sf):
        from app.shortform import doll

        return doll.begin(session, sf)
    for old in session.scalars(select(M.ShortformMotionRun).where(
            M.ShortformMotionRun.shortform_id == sf.id, M.ShortformMotionRun.finished_at.is_(None))):
        close(session, old, "영상을 다시 만들어 그만뒀어요")
    if not is_on(sf):
        return None
    kept: dict[tuple[str, bool], models.ShortformMotion] = {}  # (그림, 카드인지) → 가장 최근에 끝난(또는 뺀) 줄
    last: dict[tuple[str, bool], models.ShortformMotion] = {}
    newest: dict[tuple[str, bool], models.ShortformMotion] = {}  # (앞 그림, 카드인지) → 가장 최근 줄(뒤 그림이 무엇이었든)
    shut: dict[tuple[str, bool], models.ShortformMotion] = {}  # (앞 그림, 카드인지) → 뒤 그림이 있었지만 드러내지 않은 가장 최근의 끝난 줄
    reveals = _engine(session) >= recipes.SINCE["reveal"]
    session.flush()
    for row in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id)
                               .order_by(M.ShortformMotion.id.desc())):
        last.setdefault((row.source_path, row.card), row)
        newest.setdefault((front_of(row), row.card), row)
        if row.status in (M.MOTION_DONE, M.MOTION_OFF):
            kept.setdefault((row.source_path, row.card), row)
        if row.status == M.MOTION_DONE and "|" in row.source_path and not _opens(row.recipe):
            shut.setdefault((front_of(row), row.card), row)
    run = M.ShortformMotionRun(shortform_id=sf.id, started_at=now())
    session.add(run)
    session.flush()
    alive = _expected(session)
    live = jobs.live_assets(sf)
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        source, card = scene_source(sf, live.get(n))
        if not source or not _usable(source, card):
            continue
        seconds = float(scene.get("seconds") or 0)
        if not recipes.SECONDS[0] <= seconds <= recipes.SECONDS[1]:  # 약속한 장면 길이 밖(보통은 없다)
            continue
        front, pair = source, _pair(source, "" if card else after_ref(session, sf, n, source))
        source = pair if reveals or (pair, card) in kept else front  # 예전 프로그램이면 뒤 그림을 맡기지 않되, 이미 만든 것은 쓴다
        old, before = kept.get((source, card)), newest.get((front, card))
        if old is None and before is not None and before.status == M.MOTION_OFF:
            old = before  # 뒤 그림이 바뀌거나 없어져도 사용자가 뺀 장면은 뺀 채로
        elif old is None and (front, card) in shut:
            old = shut[front, card]  # 뒤 그림을 두고도 쓰지 않은 움직임: 뒤 그림이 바뀌거나 빠져도 화면은 같다(finished_scenes의 same과 같은 기준, #145)
        elif old is None and (not alive or (only is not None and n not in only)) and (front, card) in kept:
            source, old = front, kept[front, card]  # 뒤 그림이 새로 생겼지만 지금 다시 만들 수 없음: 앞 그림만으로 만든 것을 쓴다
        row = M.ShortformMotion(run_id=run.id, shortform_id=sf.id, scene_no=n, source_path=source, card=card, seconds=seconds,
                                text=str(scene.get("text") or ""), status=M.MOTION_PLAN)
        if old is not None and old.status == M.MOTION_DONE and only is None and alive and (_old_engine(old) or gave_up(old)):
            row.history = [] if _old_engine(old) else old.history  # 예전 엔진에서 나온 문제는 지금 것에 맞지 않는다
        elif old is not None:
            row.recipe, row.recipe_hash, row.level, row.picture = old.recipe, old.recipe_hash, old.level, old.picture
            row.history, row.error = old.history, old.error
            if old.status == M.MOTION_OFF:
                row.status = M.MOTION_OFF
            elif recipes.frame_count(old.seconds, FPS) == recipes.frame_count(seconds, FPS) and old.path and absolute(old.path).is_file():
                row.status, row.path = M.MOTION_DONE, old.path
            else:
                row.status = M.MOTION_FINAL_QUEUED
        elif before is not None:
            row.history = last[source, card].history if (source, card) in last else []
            if only is not None and n not in only:
                _fail(row, before.error)
        if not alive and row.status not in M.MOTION_ENDED:
            run.note = _off_note(session)
            _fail(row, run.note)
        session.add(row)
    _settle(session, run)
    return run


# ---------- 정리(워커가 줄마다, 그리고 프로그램이 일을 가져갈 때) ----------

def _age(moment) -> float:
    """지난 시간(초). 서버를 다시 켠 바로 뒤에는 켜진 시간까지만 센다(꺼져 있던 동안을 '연락 없음'으로 세지 않게)."""
    if moment is None:
        return 0.0
    return min((now() - as_utc(moment)).total_seconds(), time.monotonic() - _started)


def _retry(row: models.ShortformMotion, reason: str) -> None:
    """프로그램 탓의 실패·끊김: 같은 일을 다시 대기로, TRIES_MAX번이면 한 단계 내려간다."""
    if row.tries >= TRIES_MAX:
        fall(row, reason)
        return
    _release(row)
    row.status = M.MOTION_PREVIEW_QUEUED if row.status == M.MOTION_PREVIEW_RUNNING else M.MOTION_FINAL_QUEUED


def _machine_fault(session: Session, run: models.ShortformMotionRun) -> bool:
    """프로그램 탓 실패를 하나 센다. 받은 결과가 하나도 없이 FAULTS_MAX번이면 그래픽 고장으로 보고 남은 장면을 바로 확대 방식으로(True).
    하나라도 그렸으면 장면마다의 횟수 제한에 맡긴다."""
    _lock_clocks(session)
    run.faults += 1
    rows = rows_of(session, run.id)
    if run.faults < FAULTS_MAX or any(row.done_token for row in rows):
        return False
    for row in rows:
        if row.status not in M.MOTION_ENDED:
            _fail(row, "노트북 그래픽에 문제가 있었어요")
    run.note = BROKEN_NOTE
    logger.warning(f"motion given up: {run.faults} program failures and no result", extra=_log(run, "shortform_motion"))
    return True


def sweep(session: Session) -> None:
    """열린 걸음마다: 숏폼이 떠났으면 닫고, 끊긴 일은 다시 대기로, 프로그램이 오래 꺼졌거나 시간이 넘으면 마무리한다(걸음마다 커밋)."""
    budget = _budget()
    ids = list(session.execute(select(M.ShortformMotionRun.id, M.ShortformMotionRun.shortform_id)
                               .where(M.ShortformMotionRun.finished_at.is_(None)).order_by(M.ShortformMotionRun.id)))
    session.commit()
    for run_id, shortform_id in ids:
        sf = session.get(M.Shortform, shortform_id, with_for_update=True, populate_existing=True)
        run = session.get(M.ShortformMotionRun, run_id, populate_existing=True)
        if run is None or run.finished_at is not None:
            session.commit()
            continue
        if any(row.level in M.MOTION_LEVELS_DOLL for row in rows_of(session, run.id)):
            from app.shortform import doll

            doll.sweep_run(session, sf, run, rows_of(session, run.id))
            session.commit()
            continue
        if sf is None or sf.status != M.SF_RENDER_QUEUED:
            close(session, run, "그사이 숏폼이 바뀌어 그만뒀어요")
            session.commit()
            continue
        silent = min(_silent_seconds(session), time.monotonic() - _started)
        elapsed = _elapsed(session, run)
        for row in rows_of(session, run.id):
            if row.status in M.MOTION_ENDED:
                continue
            if silent > GIVE_UP_SECONDS:
                _fail(row, _off_note(session))
                run.note = ("노트북 메모리가 모자라 남은 장면은 확대 방식으로 만들었어요" if agent_state(session) == "memory"
                            else "움직임 프로그램이 도중에 꺼져 남은 장면은 확대 방식으로 만들었어요")
            elif elapsed > budget + HARD_EXTRA_SECONDS:
                _fail(row, "시간이 넘었어요")
                run.note = TIME_NOTE
            elif elapsed > budget and row.level != M.MOTION_LEVEL_CAMERA \
                    and row.status not in (M.MOTION_FINAL_QUEUED, M.MOTION_FINAL_RUNNING):
                fall(row, "시간이 넘어 입체감·카메라만 넣었어요", hurry=True)
            elif row.status in M.MOTION_RUNNING and _age(row.claimed_at) > JOB_MAX_SECONDS:
                fall(row, "그리는 데 너무 오래 걸렸어요")
            elif row.status in M.MOTION_RUNNING and _age(row.lease_at) > LEASE_SECONDS:
                logger.warning("motion job lost contact, queued again", extra=_log(row, "shortform_motion"))
                _retry(row, "움직임 프로그램의 연락이 끊겼어요")
        _settle(session, run)
        session.commit()


# ---------- 프로그램에 주고받기(motion_agent_api.py가 부른다) ----------

def _live_job(session: Session, job_id: int, token: str) -> models.ShortformMotion | None:
    """지금도 필요한, 이 표시로 맡긴 일이면 숏폼을 잠그고 돌려준다. 아니면 None(그사이 바뀜·그만둠·다시 맡김)."""
    shortform_id = session.scalar(select(M.ShortformMotion.shortform_id).where(M.ShortformMotion.id == job_id))
    if shortform_id is None or not token:
        return None
    sf = session.get(M.Shortform, shortform_id, with_for_update=True, populate_existing=True)
    row = session.get(M.ShortformMotion, job_id, populate_existing=True)
    if row is None or not _needed(sf, row) or row.claim_token != token or row.status not in M.MOTION_RUNNING:
        return None
    run = session.get(M.ShortformMotionRun, row.run_id, populate_existing=True)
    return row if run is not None and run.finished_at is None else None


def _is_doll(row: models.ShortformMotion) -> bool:
    return row.level in M.MOTION_LEVELS_DOLL


def _needed(sf: models.Shortform | None, row: models.ShortformMotion) -> bool:
    """이 줄의 그리기가 지금 숏폼 상태에서 필요한가(인형 편의 한 장은 그림 단계에서 그린다)."""
    if _is_doll(row):
        from app.shortform import doll

        return doll.wants(sf, row)
    return sf is not None and sf.status == M.SF_RENDER_QUEUED


def _opens(recipe: dict | None) -> bool:
    return any(effect.get("type") == "reveal" for effect in (recipe or {}).get("effects") or [])


def job_out(row: models.ShortformMotion) -> dict:
    """프로그램에 주는 일. width·height는 한 프레임의 크기(시험 그림은 540×960 여덟 칸을 붙인 한 장). after(뒤 그림도 받아 갈 것)와
    closeup(확대한 칸도 그릴 것)은 엔진 4부터 읽고, 예전 프로그램은 모르는 값이라 지나친다."""
    if _is_doll(row):
        from app.shortform import doll

        return doll.job_out(row)
    preview = row.status == M.MOTION_PREVIEW_RUNNING
    return {"id": row.id, "kind": "preview" if preview else "final", "scene": row.scene_no,
            "width": WIDTH // 2 if preview else WIDTH, "height": HEIGHT // 2 if preview else HEIGHT, "fps": FPS,
            "seconds": row.seconds, "recipe": row.recipe, "after": _opens(row.recipe) and bool(after_of(row)), "closeup": preview}


def claim(session: Session, token: str) -> dict | None:
    """대기하는 일 하나를 맡긴다(시험 그림 먼저: Claude가 볼 것을 빨리 만든다). 같은 표시로 이미 맡긴 일이 있으면 그것을 다시 준다.
    맡기기는 연결 줄을 잠가 한 번에 하나씩: 대답을 못 받은 프로그램이 다른 주소로 같은 claim을 다시 보내 겹쳐도 일은 하나만 나간다
    (잠그는 차례는 연결 → 숏폼. 연결 줄을 잠근 채 숏폼을 기다리는 곳은 여기뿐이고, 숏폼을 잠근 채 연결 줄을 바꾸는 곳은 없다)."""
    sweep(session)
    order = (M.ShortformMotion.status != M.MOTION_PREVIEW_QUEUED, M.ShortformMotion.run_id, M.ShortformMotion.scene_no)
    ids = list(session.execute(select(M.ShortformMotion.id, M.ShortformMotion.shortform_id).join(
        M.ShortformMotionRun, M.ShortformMotionRun.id == M.ShortformMotion.run_id).where(
        M.ShortformMotion.status.in_(M.MOTION_QUEUED), M.ShortformMotionRun.finished_at.is_(None)).order_by(*order)))
    session.commit()
    for row_id, shortform_id in [(None, None), *ids]:  # 대기하는 일이 없어도 앞서 맡긴 것은 찾아본다
        session.get(M.MotionAgentConnection, 1, with_for_update=True, populate_existing=True)
        again = session.scalars(select(M.ShortformMotion).where(
            M.ShortformMotion.claim_token == token, M.ShortformMotion.status.in_(M.MOTION_RUNNING))
            .execution_options(populate_existing=True)).first()
        if again is not None:
            job = job_out(again)
            session.commit()
            return job
        if row_id is None:
            session.commit()
            continue
        sf = session.get(M.Shortform, shortform_id, with_for_update=True, populate_existing=True)
        row = session.get(M.ShortformMotion, row_id, populate_existing=True)
        if row is None or not _needed(sf, row) or row.status not in M.MOTION_QUEUED:
            session.commit()
            continue
        if _is_doll(row):
            from app.shortform import doll

            if blocks_version(session) < doll.NEEDS_BLOCKS:  # 예전 프로그램: 새 것이 켜질 때까지 기다린다
                session.commit()
                continue
        elif recipes.needs_engine(row.recipe) > _engine(session):  # 그사이 프로그램이 예전 것으로 돌아감: 새 효과를 그릴 수 없다
            fall(row, DRAW_NOTE)
            _settle(session, session.get(M.ShortformMotionRun, row.run_id))
            session.commit()
            continue
        row.status = M.MOTION_PREVIEW_RUNNING if row.status == M.MOTION_PREVIEW_QUEUED else M.MOTION_FINAL_RUNNING
        row.claim_token, row.claimed_at, row.lease_at = token, now(), now()
        row.tries += 1
        session.commit()
        logger.info(f"motion job claimed (scene {row.scene_no}, {row.status}, try {row.tries})", extra=_log(row, "shortform_motion"))
        return job_out(row)
    return None


def renew(session: Session, job_id: int, token: str) -> bool:
    """맡은 일의 연락. 아직 필요한 일이면 True."""
    row = _live_job(session, job_id, token)
    if row is not None:
        row.lease_at = now()
    session.commit()
    return row is not None


def accept(session: Session, job_id: int, token: str, relative: str, skipped: tuple[str, ...] = (), notes: str = "",
           facts: dict | None = None) -> str:
    """받은 파일(업로드 폴더 기준)을 장면에 붙인다: "accepted" | "again"(이미 받은 결과) | "stale"(버림). 파일 지우기는 부르는 쪽이.
    skipped는 프로그램이 그 그림에서는 할 수 없어 건너뛴 효과. 최종 장면이면 레시피에서도 빼서 화면이 "속이 드러남"이라고 하지 않고,
    소리도 그 순간에 맞추지 않는다(#145). notes는 물체를 적은 만큼 보내지 못한 까닭(#171): 시험 그림을 볼 때까지 error에 두고 Claude에게 보인다.
    facts는 인형 장면을 그리는 데 걸린 시간과 알림(doll.accept)."""
    done = session.scalar(select(M.ShortformMotion.done_token).where(M.ShortformMotion.id == job_id))
    if token and done == token:
        session.commit()
        return "again"
    row = _live_job(session, job_id, token)
    if row is None:
        session.commit()
        return "stale"
    took = max((now() - as_utc(row.claimed_at)).total_seconds(), 0.0)
    if _is_doll(row):
        from app.shortform import doll

        doll.accept(session, session.get(M.Shortform, row.shortform_id), row, relative, took, facts or {})
    elif row.status == M.MOTION_PREVIEW_RUNNING:
        row.status, row.preview_path, row.preview_seconds, row.error = M.MOTION_REVIEW, relative, took, notes
    else:
        row.status, row.path, row.final_seconds = M.MOTION_DONE, relative, took
        if row.level != M.MOTION_LEVEL_CAMERA and row.error != SOSO_NOTE:
            row.error = FRONT_NOTE if row.level == M.MOTION_LEVEL_FRONT else ""
        if "reveal" in skipped and _opens(row.recipe):
            recipe = {**row.recipe, "effects": [e for e in row.recipe["effects"] if e.get("type") != "reveal"]}
            row.recipe, row.recipe_hash, row.error = recipe, recipes.recipe_hash(recipe), SKIPPED_NOTE
    row.done_token, row.tries = token, 0
    _release(row)
    _settle(session, session.get(M.ShortformMotionRun, row.run_id))
    session.commit()
    logger.info(f"motion result accepted (scene {row.scene_no}, {row.status}, {took:.0f}s)", extra=_log(row, "shortform_motion"))
    return "accepted"


def refuse(session: Session, job_id: int, token: str, message: str, program: bool, machine: bool = False) -> bool:
    """그리지 못함. program이면 같은 일을 다시, 아니면(레시피 탓) 시험 그림은 Claude가 고치게, 최종은 한 단계 내려간다.
    machine은 그래픽·메모리 고장일 수 있는 실패(느려서 못 그린 것 포함): 거듭되면 걸음을 그만둔다."""
    row = _live_job(session, job_id, token)
    if row is None:
        session.commit()
        return False
    message = " ".join(str(message or "").replace("\0", " ").split())[:6000 if _is_doll(row) else 600] or "이유를 모르는 오류"
    logger.warning(f"motion job failed (scene {row.scene_no}, {row.status}, {'program' if program else 'recipe'}): {message}",
                   extra=_log(row, "shortform_motion"))
    run = session.get(M.ShortformMotionRun, row.run_id)
    if _is_doll(row):  # 그림으로 대신할 수 없어 걸음째 포기하지 않는다. 장면마다의 횟수가 끝을 낸다
        from app.shortform import doll

        doll.refuse(session, row, program, message)
    elif machine and _machine_fault(session, run):
        pass
    elif program:
        _retry(row, DRAW_NOTE)
    elif row.status == M.MOTION_PREVIEW_RUNNING:
        _release(row)
        row.status, row.preview_path, row.error = M.MOTION_REVIEW, "", message
    else:
        fall(row, DRAW_NOTE, awkward=True)  # 레시피 탓: 더 단순한 것이면 그릴 수 있다
    _settle(session, run)
    session.commit()
    return True


# ---------- Claude 걸음(워커) ----------

def _pick(session: Session) -> tuple[str, int, list[int]] | None:
    """다음에 할 것 ("plan" | "review" | "redraw"(그림 새로 그리기), 걸음, 장면 줄들). 시험 그림은 묶음이 차거나, 더 올 것이 없거나, 오래 기다렸으면."""
    for run in session.scalars(select(M.ShortformMotionRun).where(M.ShortformMotionRun.finished_at.is_(None))
                               .order_by(M.ShortformMotionRun.id)):
        rows = rows_of(session, run.id)
        if rows and _is_doll(rows[0]):
            from app.shortform import doll

            if doll.to_write(rows):
                return "doll", run.id, []
            continue
        picked = _pick_from(rows, any(row.status in (M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING) for row in rows))
        if picked:
            return picked[0], run.id, [row.id for row in picked[1]]
    return None


def _pick_from(rows: list[models.ShortformMotion], coming: bool) -> tuple[str, list[models.ShortformMotion]] | None:
    """사진·3D 편 하나에서 다음에 할 것. coming: 볼 시험 그림이 더 올 것이다."""
    plans = [row for row in rows if row.status == M.MOTION_PLAN and row.level != M.MOTION_LEVEL_REDRAW]
    redraw = [row for row in rows if row.status == M.MOTION_PLAN and row.level == M.MOTION_LEVEL_REDRAW]
    reviews = [row for row in rows if row.status == M.MOTION_REVIEW]
    if len(reviews) < writer.BATCH and plans:
        return "plan", plans[: writer.BATCH]
    if reviews and (len(reviews) >= writer.BATCH or not coming
                    or max((now() - as_utc(row.updated_at)).total_seconds() for row in reviews) > REVIEW_WAIT_SECONDS):
        return "review", _review_batch(reviews)
    if redraw:  # 다른 장면이 프로그램을 기다리게 하지 않게 맨 뒤에. 한 번에 한 장
        return "redraw", redraw[:1]
    return None


# ---------- 겹쳐 묻기(이슈 #193, app/shortform/side.py) ----------

@dataclass(frozen=True)
class Pick:
    """지금 물을 수 있는 것 하나. what은 인형 편에서 할 일(doll._todo의 이름)."""
    kind: str  # "plan" | "review" | "redraw" | "doll"
    run_id: int
    shortform_id: int
    ids: tuple[int, ...]
    what: str = ""


def picks_beside(session: Session, busy: frozenset | set) -> list[Pick]:
    """열린 걸음마다 지금 물을 수 있는 것 하나씩. busy는 답을 기다리는 장면 줄이다.

    사진·3D 편: 이웃 장면의 카메라를 보고 다른 쪽으로 움직이게 정하므로(_item의 near), 답을 기다리는 장면의 바로 앞뒤는 그 답이 온 뒤에
    묻는다. 그래서 이웃한 두 장면은 지금처럼 언제나 같이 묻거나 나중 것이 앞의 것을 본다."""
    found = []
    for run in session.scalars(select(M.ShortformMotionRun).where(M.ShortformMotionRun.finished_at.is_(None))
                               .order_by(M.ShortformMotionRun.id)).all():
        rows = rows_of(session, run.id)
        if rows and _is_doll(rows[0]):
            from app.shortform import doll

            sf = session.get(M.Shortform, run.shortform_id, populate_existing=True)
            what, chosen = doll.todo_beside(sf, rows, busy) if doll.wants(sf, rows[0]) else ("", [])
            if what:
                found.append(Pick("doll", run.id, run.shortform_id, tuple(row.id for row in chosen), what))
            continue
        waiting_ = {row.scene_no for row in rows if row.id in busy}
        free = [row for row in rows if row.id not in busy and not {row.scene_no - 1, row.scene_no + 1} & waiting_]
        coming = any(row.status in (M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING) or row.id in busy and row.status == M.MOTION_PLAN
                     and row.level != M.MOTION_LEVEL_REDRAW for row in rows)
        picked = _pick_from(free, coming)
        if picked:
            found.append(Pick(picked[0], run.id, run.shortform_id, tuple(row.id for row in picked[1])))
    return found


AFTER_BATCH = 2
_after_slow = False  # 뒤 그림이 든 묶음의 채점이 제한 시간에 가까웠는가(워커를 다시 켜면 다시 잰다)


def _review_batch(reviews: list[models.ShortformMotion]) -> list[models.ShortformMotion]:
    """한 번에 채점할 장면들. 뒤 그림이 있는 장면은 그림이 일곱 장이라, 그런 묶음이 제한 시간에 가까웠던 뒤로는 둘씩 나눠 묻는다(#145)."""
    batch = reviews[: writer.BATCH]
    return batch[:AFTER_BATCH] if _after_slow and any(after_of(row) for row in batch) else batch


def _time_review(items: list, took: float) -> None:
    global _after_slow
    if any(item.after is not None for item in items) and len(items) > AFTER_BATCH and took >= writer.TIMEOUT * 0.7:
        _after_slow = True
        logger.warning(f"motion review with after pictures took {took:.0f}s, asking {AFTER_BATCH} scenes at a time from now on",
                       extra={"stage": "shortform_motion"})


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[가-힣A-Za-z]{2,}", str(text or ""))}


def samples_for(session: Session, texts: list[str]) -> dict:
    """장면 설명과 낱말이 겹치는 견본 몇 개(통과한 것·사용자가 뺀 것). 겹치는 것이 없으면 최근 통과한 것."""
    want = set().union(*map(_words, texts)) if texts else set()
    found: dict[str, list] = {"good": [], "bad": []}
    for sample in session.scalars(select(M.ShortformMotionSample).order_by(M.ShortformMotionSample.id.desc()).limit(SAMPLES_KEEP)):
        score = len({w for w in _words(sample.picture) if any(w[:2] == v[:2] for v in want)})
        found["good" if sample.good else "bad"].append((score, sample.id, {"picture": sample.picture, "recipe": sample.recipe}))
    good = sorted(found["good"], key=lambda s: (-s[0], -s[1]))[:SAMPLES_GOOD]
    bad = [s for s in sorted(found["bad"], key=lambda s: (-s[0], -s[1])) if s[0] > 0][:SAMPLES_BAD]
    return {"good": [s[2] for s in good], "bad": [s[2] for s in bad]}


def remember(session: Session, row: models.ShortformMotion, good: bool) -> None:
    """레시피를 견본으로 남긴다(같은 레시피는 한 줄, 뺀 것이 이긴다). 카메라만인 것은 배울 것이 없어 남기지 않는다."""
    if row.level == M.MOTION_LEVEL_CAMERA or not row.recipe:
        return
    same = session.scalars(select(M.ShortformMotionSample).where(M.ShortformMotionSample.recipe_hash == row.recipe_hash)).first()
    if same is not None:
        same.good = same.good and good
        return
    session.add(M.ShortformMotionSample(recipe_hash=row.recipe_hash, picture=row.picture or row.text, recipe=row.recipe, good=good,
                                        effects=", ".join(writer.labels(row.recipe))[:200]))
    session.flush()
    old = select(M.ShortformMotionSample.id).order_by(M.ShortformMotionSample.id.desc()).offset(SAMPLES_KEEP)
    session.execute(delete(M.ShortformMotionSample).where(M.ShortformMotionSample.id.in_(list(session.scalars(old)))))


def forget(session: Session, row: models.ShortformMotion) -> None:
    """[움직임 다시]: 마음에 들지 않은 레시피를 좋은 견본에서 뺀다."""
    session.execute(delete(M.ShortformMotionSample).where(M.ShortformMotionSample.recipe_hash == row.recipe_hash,
                                                          M.ShortformMotionSample.good.is_(True)))


def _judge(session: Session, row: models.ShortformMotion, result: dict, goal: str = "") -> None:
    """시험 그림 판정을 적는다: 통과면 최종, 아니면 고친 레시피로 다시(ATTEMPTS_MAX번까지). goal은 이 장면의 움직임 목표."""
    row.attempts += 1
    if result["verdict"] == "ok":
        remember(session, row, good=True)
        _set_recipe(row, row.recipe, M.MOTION_FINAL_QUEUED)
        row.error = ""
        return
    if row.preview_path and result["score"] > float((row.best or {}).get("score") or -1):
        row.best = {"recipe": row.recipe, "score": result["score"]}
    row.history = [*(row.history or []), {"recipe": row.recipe, "problems": result["problems"] or row.error,
                                               **({"redraw": result["redraw"]} if result.get("redraw") else {})}][-4:]
    if row.attempts >= ATTEMPTS_MAX:
        _use_best(row, GAVE_UP_NOTE)
        return
    recipe = result["recipe"]
    if result["verdict"] == "drop" and _opens(row.recipe) and not _opens(recipe):  # 드러남이 안 어울림: 남은 조각 말고 앞 그림에 맞춰 다시
        fall(row, result["problems"])
        return
    if _too_little(row, recipe, goal):
        _use_best(row, GAVE_UP_NOTE)
        return
    _set_recipe(row, recipe, M.MOTION_PREVIEW_QUEUED if writer.moves(recipe) else M.MOTION_FINAL_QUEUED)
    row.error = result["problems"]


def _too_little(row: models.ShortformMotion, recipe: dict, goal: str) -> bool:
    """카메라뿐인 레시피인데 움직임이 있어야 하는 장면인가: 목표가 있거나, 핵심 하나만 남기는 차례."""
    return not writer.moves(recipe) and (bool(goal) or row.level in _CORE_LEVELS)


GAVE_UP_NOTE = "세 번 고쳐도 자연스럽지 않아 입체감·카메라만 넣었어요"  # 예전 편의 줄에도 적혀 있다
CORE_GAVE_UP = "핵심 움직임 하나만 남겨도 자연스럽지 않아 카메라만 움직였어요"
REDRAWN_GAVE_UP = "핵심 움직임만 남기고 그림까지 새로 그려도 자연스럽지 않아 카메라만 움직였어요"
LEVEL_NOTES = {  # 어느 단계에서 끝났는지(장면 영상이 된 줄에 보인다)
    M.MOTION_LEVEL_CORE: "여러 움직임이 어색해 핵심 움직임 하나만 넣었어요",
    M.MOTION_LEVEL_REDRAWN: "움직임이 잘 보이게 그림을 새로 그려 핵심 움직임만 넣었어요",
}
SKIPPED_NOTE = "앞뒤 그림이 다른 곳을 찾지 못해 속은 드러나지 않았어요"
SOSO_NOTE = "조금 아쉬운 곳이 있어요"  # 세 번 다 통과하지 못해 가장 나은 것(SCORE_PASS 이상)을 쓴 장면


def gave_up(row: models.ShortformMotion) -> bool:
    """고치다 못해 카메라만으로 끝난 장면인가(다음 [영상 만들기]에서 처음부터 다시 정한다)."""
    return row.level == M.MOTION_LEVEL_CAMERA and str(row.error or "").startswith((GAVE_UP_NOTE, CORE_GAVE_UP, REDRAWN_GAVE_UP))


def _use_best(row: models.ShortformMotion, reason: str) -> None:
    if float((row.best or {}).get("score") or 0) >= writer.SCORE_PASS:
        _set_recipe(row, row.best["recipe"], M.MOTION_FINAL_QUEUED)
        row.error = SOSO_NOTE
    else:
        fall(row, REDRAWN_GAVE_UP if row.level == M.MOTION_LEVEL_REDRAWN else reason, awkward=True)


def process_next(ask=None, beat=None) -> bool:
    """정리 한 번 + Claude 호출 한 묶음. 부른 것이 있으면 True. ask(parts) → 답(시험용). beat(문구)는 부르는 동안 켜 둘 심장박동."""
    with SessionLocal() as session:
        sweep(session)
        clean_disk(session)
        picked = _pick(session)
        if picked is None:
            return False
        before = _clocks(session, picked[1])
        session.commit()
    _work(*picked, ask, beat)
    with SessionLocal() as session:
        _hold_clocks(session, picked[1], before)
    return True


def work_beside(pick: Pick, ask=None, beat=None, refused=None) -> None:
    """picks_beside가 고른 것 하나를 한다. refused()는 Claude가 한도·로그인으로 거절했을 때 부른다(겹쳐 묻던 것이 모두 쉬게)."""
    _work(pick.kind, pick.run_id, list(pick.ids), ask, beat, pick.what, refused)


def _work(kind: str, run_id: int, ids: list[int], ask, beat, what: str = "", refused=None) -> bool:
    """고른 것 하나를 한다(걸음 하나의 장면 몇 개를 Claude에게 묻거나 그림을 새로 그린다)."""
    with SessionLocal() as session:
        if kind == "doll":
            from app.shortform import doll

            return doll.write_next(session, run_id, beat, ask, (what, ids) if what else None)
        if kind == "redraw":
            return _redraw(session, run_id, ids[0], beat)
        shortform_id = session.get(M.ShortformMotionRun, run_id).shortform_id
        sf = session.get(M.Shortform, shortform_id, with_for_update=True, populate_existing=True)
        rows = [session.get(M.ShortformMotion, i, populate_existing=True) for i in ids]
        status = M.MOTION_PLAN if kind == "plan" else M.MOTION_REVIEW
        rows = [row for row in rows if row is not None and row.status == status]
        if sf is None or sf.status != M.SF_RENDER_QUEUED or not rows:
            session.commit()
            return True
        shots = _visuals(sf)
        items = []
        cameras = {row.scene_no: row.recipe["camera"] for row in rows_of(session, run_id)
                   if (row.recipe or {}).get("camera") and row.status not in (M.MOTION_FAILED, M.MOTION_OFF)}
        for row in rows:
            row.asks += 1  # 부르기 전에 센다: 부르다 워커가 죽어도 끝없이 되풀이하지 않게
            if row.asks > ASKS_MAX:
                _give_up_asking(row, False)
                continue
            try:
                items.append(_item(kind, row, shots.get(row.scene_no) or {}, cameras, _unknown_effects(session, row)))
            except Exception as exc:  # 어떤 까닭이든 이 장면만 내려간다(여기서 던지면 센 횟수가 되돌려져 끝없이 되풀이한다)
                logger.warning(f"motion source unreadable (scene {row.scene_no}): {type(exc).__name__}: {exc}", extra=_log(row, "shortform_motion"))
                _fail(row, "그림을 열지 못했어요")
        samples = samples_for(session, [row.text + " " + str((shots.get(row.scene_no) or {}).get("prompt") or "") for row in rows])
        samples["owner"] = sf.owner_id  # 본보기는 이 편 주인이 기록한 것만(#145)
        _settle(session, session.get(M.ShortformMotionRun, run_id))
        session.commit()
    if not items:
        return True
    log = _log(shortform_id, f"shortform_motion_{kind}")
    started = time.monotonic()
    results, failure = {}, None
    try:
        with beat(f"숏폼 {shortform_id} 움직임 {'정하는' if kind == 'plan' else '보는'} 중") if beat else _nothing():
            results = writer.plan_recipes(items, samples, ask) if kind == "plan" else writer.review_previews(items, ask)
    except Exception as exc:  # 어떤 오류든 대기열을 멈추지 않는다
        failure = exc
        logger.warning(f"motion {kind} call failed: {type(exc).__name__}: {exc}", extra=log)
    if refused is not None and isinstance(failure, (claude_code.ClaudeLoginError, claude_code.ClaudeLimitError)):
        refused()
    if kind == "review":
        _time_review(items, time.monotonic() - started)
    _save(kind, run_id, shortform_id, [item.n for item in items], results, failure)
    logger.info(f"motion {kind} for scenes {[item.n for item in items]} in {time.monotonic() - started:.0f}s", extra=log)
    return True


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _item(kind: str, row: models.ShortformMotion, visual: dict, cameras: dict[int, dict], skip: frozenset = frozenset()):
    """cameras: 정해진 장면들의 카메라. 이웃 장면과 같은 쪽으로 움직이지 않게 앞뒤 것을 알려 준다."""
    near = {side: cameras[n] for side, n in (("앞", row.scene_no - 1), ("뒤", row.scene_no + 1)) if n in cameras}
    image, after = source_jpeg(front_of(row), row.card), None
    if after_of(row):
        try:
            after = source_jpeg(after_of(row), row.card)
        except PICTURE_ERRORS as exc:  # 뒤 그림이 그사이 없어짐: 앞 그림만으로
            logger.warning(f"after picture unreadable (scene {row.scene_no}): {type(exc).__name__}: {exc}", extra=_log(row, "shortform_motion"))
            skip = skip | {"reveal"}
    more = {"after": after, "reveal": str(visual.get("reveal") or "") if after else "", "skip": skip, "goal": goal_of(visual),
            "action": str(visual.get("action") or ""), "core": row.level in _CORE_LEVELS}
    if kind == "plan":
        return writer.PlanItem(row.scene_no, row.text, row.seconds, image, str(visual.get("shot") or ""), row.card,
                               list(row.history or []), row.error, near, **more)
    preview = None
    if row.preview_path:
        try:
            preview = absolute(row.preview_path).read_bytes()
        except OSError:
            row.error = "시험 그림 파일이 없어요"
    return writer.ReviewItem(row.scene_no, row.text, row.seconds, image, row.recipe or {}, preview, row.error if preview is None else "", row.card,
                             list(row.history or []), near, notes=row.error if preview is not None else "", **more)


def _give_up_asking(row: models.ShortformMotion, answered: bool) -> None:
    """물어도 쓸 답을 못 받음. answered(답은 왔는데 못 쓸 답)면 더 단순한 것을 물어보고, 부르다 멈춘 것이면 바로 카메라만."""
    reason = "움직임을 정하지 못해 입체감·카메라만 넣었어요"
    if row.status == M.MOTION_REVIEW and float((row.best or {}).get("score") or 0) >= writer.SCORE_PASS:
        _use_best(row, reason)
    else:
        fall(row, reason, awkward=answered)


def _visuals(sf: models.Shortform) -> dict[int, dict]:
    return {int(s.get("n") or i): (s.get("visual") or {}) for i, s in enumerate(sf.scenes or [], start=1)}


def goal_of(visual: dict | None) -> str:
    """대본이 정한 움직임 목표(visual.change: 이 장면에서 무엇이 어떻게 바뀌는가). 없는 대본이면 ""(자막과 action으로 정한다)."""
    change = (visual or {}).get("change")
    return " ".join(change.split())[:300] if isinstance(change, str) else ""


# ---------- 그림을 움직임에 맞게 새로 그리기(이슈 #160) ----------

REDRAW_FIX = ("Keep the same subject, place, materials and colors, but recompose the picture so that this one movement can be animated cleanly: {goal}. "
              "The moving thing must be large, completely visible, not cut by the frame or hidden behind anything, clearly separated from a calm plain "
              "background, with free space in the direction it moves.")


def _redraw_fix(row: models.ShortformMotion, visual: dict) -> str:
    asked = next((str(old["redraw"]) for old in reversed(row.history or []) if old.get("redraw")), "")
    goal = goal_of(visual) or str(visual.get("action") or "") or " ".join(str(row.text or "").replace("==", "").split())
    return " ".join([REDRAW_FIX.format(goal=goal[:200]), asked]).strip()


def _redraw(session: Session, run_id: int, row_id: int, beat=None) -> bool:
    """핵심만 남겨도 어색한 장면의 그림을 그 움직임에 맞게 한 번 새로 그린다(그림 검수의 다시 그리기를 그대로 쓴다: 새것이 못하면 처음 그림을 둔다).
    그릴 수 없거나 새것을 쓰지 않으면 카메라만으로 내려간다. 언제나 True(할 일을 했다)."""
    from app.shortform import picture_review, redraws

    run = session.get(M.ShortformMotionRun, run_id)
    sf = session.get(M.Shortform, run.shortform_id, with_for_update=True, populate_existing=True)
    row = session.get(M.ShortformMotion, row_id, populate_existing=True)
    if sf is None or sf.status != M.SF_RENDER_QUEUED or row is None or row.status != M.MOTION_PLAN or row.level != M.MOTION_LEVEL_REDRAW:
        session.commit()
        return True
    n, log = row.scene_no, _log(row, "shortform_motion_redraw")
    late = _elapsed(session, run) > _budget() * REDRAW_UNTIL
    refused = "시간이 모자람" if late else "" if row.asks < 1 else "그리다 멈춤"
    refused = refused or redraws.refusal(session, sf, n, redraws.MOTION)
    if refused:
        logger.info(f"motion scene {n} not redrawn: {refused}", extra=log)
        fall(row, CORE_GAVE_UP)
        _settle(session, run)
        session.commit()
        return True
    row.asks += 1  # 그리기 전에 센다: 그리다 워커가 죽어도 되풀이하지 않게
    redraws.count(sf, redraws.MOTION, n)
    job = picture_review.redo_job(session, sf, jobs.live_assets(sf)[n], _redraw_fix(row, _visuals(sf).get(n) or {}),
                                  "이 구도에서는 움직임을 자연스럽게 넣지 못함")
    session.commit()
    with beat(f"숏폼 {sf.id} 장면 {n} 그림 새로 그리는 중") if beat else _nothing():
        result = picture_review.redraw(job)
    sf = session.get(M.Shortform, sf.id, with_for_update=True, populate_existing=True)
    row = session.get(M.ShortformMotion, row_id, populate_existing=True)
    run = session.get(M.ShortformMotionRun, run_id, populate_existing=True)
    if sf is None or sf.status != M.SF_RENDER_QUEUED or run is None or run.finished_at is not None or row is None \
            or row.status != M.MOTION_PLAN or row.level != M.MOTION_LEVEL_REDRAW:
        session.commit()
        logger.info("shortform changed while redrawing for motion, picture dropped", extra=log)
        return True
    if result.use_new and picture_review.save(session, sf, job, result):
        source, card = scene_source(sf, jobs.live_assets(sf)[n])
        row.source_path, row.card, row.picture = source, card, ""
        _plan_again(row, M.MOTION_LEVEL_REDRAWN, [])  # 앞의 까닭은 예전 그림 것이다
    else:
        fall(row, CORE_GAVE_UP)
    _settle(session, run)
    session.commit()
    return True


def _save(kind: str, run_id: int, shortform_id: int, numbers: list[int], results: dict, failure: Exception | None) -> None:
    status = M.MOTION_PLAN if kind == "plan" else M.MOTION_REVIEW
    with SessionLocal() as session:
        sf = session.get(M.Shortform, shortform_id, with_for_update=True, populate_existing=True)
        run = session.get(M.ShortformMotionRun, run_id, populate_existing=True)
        if sf is None or sf.status != M.SF_RENDER_QUEUED or run is None or run.finished_at is not None:
            session.commit()
            logger.info("shortform changed while asking for motion, result dropped", extra=_log(shortform_id, f"shortform_motion_{kind}"))
            return
        rows = [row for row in rows_of(session, run_id) if row.status == status]
        goals = {n: goal_of(visual) for n, visual in _visuals(sf).items()}
        previews = []
        if isinstance(failure, (claude_code.ClaudeLoginError, claude_code.ClaudeLimitError)):
            # 한도·로그인: 이 편의 아직 통과하지 못한 장면은 기다리지 않고 확대 방식으로(대기열은 멈추지 않는다)
            for row in rows_of(session, run_id):
                if row.status in (M.MOTION_PLAN, M.MOTION_REVIEW, M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING):
                    _fail(row, "Claude를 쓸 수 없었어요")
            run.note = f"{failure} 남은 장면은 확대 방식으로 만들었어요."
        else:
            for row in rows:
                if row.scene_no not in numbers:
                    continue
                result = results.get(row.scene_no)
                if not isinstance(result, dict):  # 오류이거나 이 장면 답을 쓸 수 없음: 한 번 더 묻고, 그래도 안 되면 내려간다
                    if kind == "plan":
                        row.error = result or ""
                    if row.asks >= ASKS_MAX:
                        _give_up_asking(row, failure is None)
                elif kind == "plan":
                    row.picture = result["picture"] or row.picture
                    recipe = result["recipe"]
                    if _too_little(row, recipe, goals.get(row.scene_no) or ""):
                        fall(row, REDRAWN_GAVE_UP if row.level == M.MOTION_LEVEL_REDRAWN else GAVE_UP_NOTE, awkward=True)
                    else:
                        _set_recipe(row, recipe, M.MOTION_PREVIEW_QUEUED if writer.moves(recipe) else M.MOTION_FINAL_QUEUED)
                        row.error = ""
                else:
                    _judge(session, row, result, goals.get(row.scene_no) or "")
                if row.preview_path and row.status != M.MOTION_REVIEW:
                    previews.append(row.preview_path)
                    row.preview_path = ""
        jobs.files_after_commit(session, stale=previews)
        _settle(session, run)
        session.commit()


# ---------- 영상에 넣기 ----------

def finished_scenes(session: Session, sf: models.Shortform) -> dict[int, tuple[str, float]]:
    """렌더에 넣을 장면 번호 → (장면 영상, 길이). 지금 붙은 그림(과 카드인지)으로 만든 것만."""
    run = latest_run(session, sf.id) if is_on(sf) else None
    if run is None:
        return {}
    live = jobs.live_assets(sf)
    if look.is_doll(sf):
        from app.shortform import doll

        return doll.finished(sf, rows_of(session, run.id))

    def same(row: models.ShortformMotion) -> bool:
        source, card = scene_source(sf, live.get(row.scene_no))
        if (source, card) != (front_of(row), row.card):
            return False
        return not _opens(row.recipe) or _pair(source, after_ref(session, sf, row.scene_no, source)) == row.source_path  # 뒤 그림을 뺐거나 바꿨으면 안 쓴다

    return {row.scene_no: (row.path, row.seconds) for row in rows_of(session, run.id)
            if row.status == M.MOTION_DONE and row.path and same(row)}


def finished_recipes(session: Session, sf: models.Shortform) -> dict[int, dict]:
    """장면 번호 → 다 그린 움직임의 레시피(소리를 화면의 순간에 맞추고, 본보기로 남길 때 쓴다. 이슈 #147)."""
    run = latest_run(session, sf.id) if is_on(sf) else None
    return {row.scene_no: row.recipe for row in (rows_of(session, run.id) if run else [])
            if row.status == M.MOTION_DONE and isinstance(row.recipe, dict) and not _is_doll(row)}


def rendered(session: Session, sf: models.Shortform, dropped: list[int], keep_old: bool = False) -> None:
    """영상이 저장된 뒤: 합치다 뺀 장면을 적고, 앞의 걸음과 이제 쓰지 않는 장면 영상·시험 그림을 지운다(파일은 커밋 뒤).
    keep_old(고친 영상을 예전 것과 견주는 중, self_fix)면 지우지 않고, 고른 뒤에 다시 부른다."""
    run = latest_run(session, sf.id) if OPTION_KEY in (getattr(sf, "options", None) or {}) or (getattr(sf, "assets", None) and look.has_dolls(sf)) else None
    if run is None:
        return
    if run.finished_at is None:  # sweep이 닫지 못한 채 렌더가 끝남(waiting의 마지막 안전장치)
        close(session, run, TIME_NOTE)
    current = rows_of(session, run.id)
    for row in current:
        if row.scene_no in dropped and row.status == M.MOTION_DONE:
            _fail(row, "영상에 합치지 못했어요")
    if keep_old:
        return
    keep = {row.path for row in current if row.status == M.MOTION_DONE}
    stale = set()
    for row in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id)):
        stale |= {row.path, row.preview_path} - keep
        if row.path not in keep:
            row.path = ""
        row.preview_path = ""
    session.flush()
    session.execute(delete(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id, M.ShortformMotion.run_id != run.id))
    session.execute(delete(M.ShortformMotionRun).where(M.ShortformMotionRun.shortform_id == sf.id, M.ShortformMotionRun.id != run.id))
    jobs.files_after_commit(session, stale=sorted(stale - {""}))


def drop_files(session: Session, sf: models.Shortform) -> list[str]:
    """다시 만들 일이 없는 편(최종 승인·그만둠)의 장면 영상. 커밋한 뒤 지울 파일을 돌려준다. 무엇이 들어갔는지 기록은 남긴다."""
    old = set()
    for row in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id)):
        old |= {row.path, row.preview_path}
        row.path = row.preview_path = ""
    return sorted(old - {""})


def mark(session: Session, sf: models.Shortform) -> dict:
    """[돌아가기 취소]가 되살릴 움직임: 마지막 걸음과 그 장면들의 상태(다시 만들기·빼기를 누르기 전, undo.keep). 장면 영상은 새 영상이
    저장될 때까지 남아 있다(rendered)."""
    run = latest_run(session, sf.id)
    if run is None:
        return {}
    return {"run": run.id, "rows": {str(row.id): [row.status, row.error] for row in rows_of(session, run.id)}}


def unmark(session: Session, sf: models.Shortform, found: dict) -> list[str]:
    """mark 때로: 그 뒤에 연 걸음을 지우고(늦은 결과는 버려진다) 바꾼 장면 상태를 되돌린다. 커밋한 뒤 지울 파일을 돌려준다."""
    since = int(found.get("run") or 0)
    states_then, keep, stale = found.get("rows") or {}, set(), set()
    for row in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id)
                               .execution_options(populate_existing=True)):
        if row.run_id > since:
            _release(row)
            stale |= {row.path, row.preview_path}
            continue
        if str(row.id) in states_then:
            row.status, row.error = states_then[str(row.id)]
        keep |= {row.path, row.preview_path}
    session.flush()
    session.execute(delete(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id, M.ShortformMotion.run_id > since))
    session.execute(delete(M.ShortformMotionRun).where(M.ShortformMotionRun.shortform_id == sf.id, M.ShortformMotionRun.id > since))
    return sorted(stale - keep - {""})


def forget_shortform(session: Session, shortform_id: int) -> None:
    """숏폼을 지울 때 움직임 줄도 지운다(Postgres는 외래 키가 지우지만 SQLite는 아니다). 파일은 숏폼 폴더째 지워진다."""
    for row in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == shortform_id, M.ShortformMotion.claimed_at.is_not(None))):
        _release(row)
    session.execute(delete(M.ShortformMotion).where(M.ShortformMotion.shortform_id == shortform_id))
    session.execute(delete(M.ShortformMotionRun).where(M.ShortformMotionRun.shortform_id == shortform_id))


def latest_rows(session: Session, sf: models.Shortform) -> dict[int, models.ShortformMotion]:
    run = latest_run(session, sf.id)
    return {row.scene_no: row for row in rows_of(session, run.id)} if run is not None else {}


def do_over(session: Session, sf: models.Shortform, problems: dict[int, str]) -> None:
    """이 장면들의 움직임을 다음 걸음(begin의 only)에서 다시 정하게 한다. problems는 장면 → 지금 것이 나쁜 까닭(다시 정할 때 보여 준다)."""
    rows = latest_rows(session, sf) if problems else {}
    for n, why in problems.items():
        row = rows[n]
        if row.status == M.MOTION_DONE and row.recipe:
            forget(session, row)
            row.history = [*(row.history or []), {"recipe": row.recipe, "problems": why}][-4:]
        _fail(row, "다시 만들기로 했어요")
    session.flush()


def change(session: Session, sf: models.Shortform, redo: list[int], off: list[int]) -> str:
    """영상 확인에서 [움직임 다시](redo)·[움직임 빼기](off)를 적는다. 할 수 없으면 까닭. 새 걸음은 부르는 쪽이 begin으로 연다."""
    if look.is_doll(sf):
        return "움직이는 인형 편이에요. 장면마다 [이 장면 다시 짜기]를 눌러 주세요"
    run = latest_run(session, sf.id)
    rows = {row.scene_no: row for row in rows_of(session, run.id)} if run is not None and is_on(sf) else {}
    if not redo and not off:
        return "바꿀 장면을 골라 주세요"
    if set(redo) & set(off):
        return "같은 장면을 다시 만들면서 뺄 수는 없어요"
    missing = [n for n in (*redo, *off) if n not in rows]
    if missing:
        return f"움직임을 넣을 수 없는 장면이에요: {', '.join(map(str, sorted(missing)))}"
    state = agent_state(session)
    if redo and state == "memory":
        return "노트북 메모리가 모자라 기다리는 중이에요. 잠시 뒤에 다시 눌러 주세요"
    if redo and state != "on":
        return "움직임 프로그램이 꺼져 있어 다시 만들 수 없어요. 노트북에서 켠 뒤 눌러 주세요"
    do_over(session, sf, dict.fromkeys(redo, "사용자가 완성 영상에서 보고 다시 만들어 달라고 함"))
    for n in off:
        remember(session, rows[n], good=False)
        rows[n].status = M.MOTION_OFF
    session.flush()
    return ""


# ---------- 디스크 ----------

_last_clean = float("-inf")


def clean_disk(session: Session, force: bool = False) -> int:
    """아무 줄도 가리키지 않는 오래된 파일(받다 만 것 등)을 지우고, 합계가 상한을 넘으면 오래된 편의 장면 영상부터 지운다."""
    global _last_clean
    if not force and time.monotonic() - _last_clean < CLEAN_EVERY:
        return 0
    _last_clean = time.monotonic()
    root = Path(get_settings().upload_dir)
    files = [path for path in (root / jobs.SHORTFORMS_DIR).glob(f"*/{FOLDER}/*") if path.is_file()]
    used = {relative: shortform_id for shortform_id, *paths in session.execute(
        select(M.ShortformMotion.shortform_id, M.ShortformMotion.path, M.ShortformMotion.preview_path)) for relative in paths if relative}
    removed, total, kept = [], 0, []
    for path in files:
        relative = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
        except OSError:
            continue
        if relative not in used and time.time() - stat.st_mtime > ORPHAN_SECONDS:
            removed.append(relative)
            continue
        total += stat.st_size
        kept.append((stat.st_mtime, stat.st_size, relative))
    session.commit()
    jobs.unlink_files(removed)
    limit = get_settings().shortform_motion_disk_mb * 1024 * 1024
    for _, size, relative in sorted(kept):
        if total <= limit:
            break
        if relative in used and _evict(session, used[relative], relative):
            total -= size
            removed.append(relative)
    return len(removed)


def _evict(session: Session, shortform_id: int, relative: str) -> bool:
    """장면 영상 하나를 지운다. 숏폼을 잠그고 다시 본다: 그사이 다시 만들기 시작했으면(새 줄이 이 파일을 이어 쓴다) 두고 간다."""
    sf = session.get(M.Shortform, shortform_id, with_for_update=True, populate_existing=True)
    if sf is not None and sf.status in (M.SF_RENDER_QUEUED, M.SF_RENDERING):
        session.commit()
        return False
    for row in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == shortform_id)
                               .execution_options(populate_existing=True)):
        row.path = "" if row.path == relative else row.path
        row.preview_path = "" if row.preview_path == relative else row.preview_path
    session.commit()
    jobs.unlink_files([relative])
    return True


# ---------- 화면 ----------

def _guess(session: Session, column) -> float:
    recent = list(session.scalars(select(column).where(column > 0).order_by(M.ShortformMotion.id.desc()).limit(20)))
    return sum(recent) / len(recent) if recent else 0.0


def _eta(session: Session, rows: list[models.ShortformMotion]) -> int:
    """남은 시간 어림(초): 남은 그리기(최근 평균)와 Claude 호출(묶음마다)을 더한다."""
    preview = _guess(session, M.ShortformMotion.preview_seconds) or GUESS_PREVIEW
    final = _guess(session, M.ShortformMotion.final_seconds) or GUESS_FINAL
    asks = total = 0.0
    for row in rows:
        if row.status in M.MOTION_ENDED:
            continue
        total += final
        if row.status in (M.MOTION_PLAN, M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING):
            total += preview
        asks += {M.MOTION_PLAN: 2, M.MOTION_PREVIEW_QUEUED: 1, M.MOTION_PREVIEW_RUNNING: 1, M.MOTION_REVIEW: 1}.get(row.status, 0)
    return round(total + asks / writer.BATCH * GUESS_ASK)


_STEP_LABELS = {
    M.MOTION_PLAN: "움직임 정하는 중", M.MOTION_PREVIEW_QUEUED: "시험 그림 차례 기다림", M.MOTION_PREVIEW_RUNNING: "시험 그림 그리는 중",
    M.MOTION_REVIEW: "시험 그림 보는 중", M.MOTION_FINAL_QUEUED: "장면 영상 차례 기다림", M.MOTION_FINAL_RUNNING: "장면 영상 그리는 중",
}


def _scene_view(row: models.ShortformMotion) -> dict:
    told = row.status == M.MOTION_FAILED or (row.status == M.MOTION_DONE and (row.level == M.MOTION_LEVEL_CAMERA or row.error in (SOSO_NOTE, FRONT_NOTE, SKIPPED_NOTE)))
    notes = [LEVEL_NOTES.get(row.level, "") if row.status == M.MOTION_DONE else "", row.error if told else ""]
    if row.status == M.MOTION_DONE:
        effects = writer.labels(row.recipe)
        label = " · ".join(effects) if effects else "입체감·카메라만"
    elif row.status == M.MOTION_OFF:
        label = "움직임 뺌"
    elif row.status == M.MOTION_FAILED:
        label = "확대 방식"
    elif row.status == M.MOTION_PLAN and row.level == M.MOTION_LEVEL_REDRAW:
        label = "움직임에 맞게 그림 새로 그리는 중"
    else:
        label = _STEP_LABELS[row.status]
    return {"n": row.scene_no, "state": row.status if row.status in M.MOTION_ENDED else "working", "label": label,
            "note": ". ".join(note for note in notes if note)}


def progress(session: Session, sf: models.Shortform) -> dict | None:
    """열린 걸음의 진행 {done, total, label}. 없으면 None(목록에도 쓴다)."""
    if sf.status not in (M.SF_RENDER_QUEUED, M.SF_ASSETS_QUEUED):
        return None
    run = open_run(session, sf.id)
    if run is None:
        return None
    found = list(session.execute(select(M.ShortformMotion.status, M.ShortformMotion.level).where(M.ShortformMotion.run_id == run.id)))
    counts = {"done": sum(status in M.MOTION_ENDED for status, _ in found), "total": len(found)}
    if any(level in M.MOTION_LEVELS_DOLL for _, level in found):  # 느낌은 걸음이 도는 중에도 바뀐다: 편이 아니라 줄로 가른다
        from app.shortform import doll

        return {**counts, "label": doll.label_of(rows_of(session, run.id))}
    return counts


def view(session: Session, sf: models.Shortform) -> dict:
    """한 편 화면의 움직임 칸."""
    run = latest_run(session, sf.id) if is_on(sf) else None
    rows = rows_of(session, run.id) if run is not None else []
    working = run is not None and run.finished_at is None and sf.status in (M.SF_RENDER_QUEUED, M.SF_ASSETS_QUEUED)
    state = agent_state(session)
    dolls = bool(rows) and _is_doll(rows[0])
    from app.shortform import doll

    return {
        "on": default_on(session, sf), "agent_online": state == "on", "agent_state": state, "working": working,
        "done": sum(row.status in M.MOTION_ENDED for row in rows), "total": len(rows),
        "eta_seconds": (doll.eta if dolls else _eta)(session, rows) if working else 0, "note": run.note if run is not None else "",
        "waiting_turn": working and not any(row.status in M.MOTION_RUNNING for row in rows) and session.scalar(_others_job(run.id)) is not None,
        "scenes": [doll.scene_view(row) if dolls else _scene_view(row) for row in rows], "doll": doll.view(session, sf),
    }
