"""백그라운드 워커: 대기 중인 글을 하나씩 꺼내 AI 초안을 만든다. 대기 글이 없으면 대기 모음의 카드 문구를 만든다.

별도 큐 서버 없이 posts, collections 테이블의 status 를 대기열로 쓴다.
숏폼이 Claude에게 묻는 것은 옆 줄(app/shortform/side.py)에서 겹친다. SHORTFORM_ASKS=1이면 모두 한 줄(process_one)이다.
"""

import logging
import threading
import time
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app import images, logins, models, turns, worker_state
from app.ai import (
    AIAuthError,
    AIError,
    AIQuotaError,
    CollectionDraft,
    CollectionRequest,
    CollectionStore,
    Draft,
    Revision,
    get_provider,
)
from app.ai import codex_login
from app.ai.base import Memo, finish_collection, fix_title, plain_body, post_to_memo, strip_hashtag_marker
from app.cards import short_area
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.insta_brand import BRAND_HASHTAGS_MAX, CAPTION_LIMIT, apply_brand, get_brand  # noqa: F401 (worker.apply_brand 이름 유지)
from app.logging_config import setup_logging
from app.social import logs as social_logs
from app.social.runner import UploadRunner
from app.trials.post_link import TRIAL_NOTICE_KEY, notice_for_post, payment_for_post  # noqa: F401 (worker.TRIAL_NOTICE_KEY 이름 유지)

POLL_SECONDS = 3
# 워커 상태 기록 간격. worker_state.ALIVE_SECONDS(30초)보다 충분히 짧아야 한다
BEAT_SECONDS = 10
# 로그인 만료, 사용 한도 초과 때 대기열을 쉬는 시간(초). 테스트에서 줄일 수 있게 모듈 값으로 둔다
AUTH_PAUSE_SECONDS = 60
QUOTA_PAUSE_SECONDS = 300
QUOTA_PAUSE_MAX_SECONDS = 8 * 24 * 3600  # 한도가 풀리는 시각을 잘못 읽어도 이보다 오래 쉬지 않는다

settings = get_settings()
logger = logging.getLogger("worker")


def recover_interrupted(shortforms: bool = True) -> None:
    """워커가 작성 도중 죽었던 글과 모음을 다시 대기열로 돌린다. (워커는 1개만 실행한다)
    shortforms=False: 옆 줄(app/shortform/side.py)이 숏폼을 하는 중일 수 있어 숏폼은 두고."""
    with SessionLocal() as session:
        for model, name in ((models.Post, "post"), (models.Collection, "collection")):
            result = session.execute(
                update(model).where(model.status == models.GENERATING).values(status=models.QUEUED)
            )
            if result.rowcount:
                logger.info("requeued %d interrupted %s(s)", result.rowcount, name)
        result = session.execute(
            update(models.PostProofread)
            .where(models.PostProofread.status == models.PROOF_RUNNING)
            .values(status=models.PROOF_QUEUED)
        )
        if result.rowcount:
            logger.info("requeued %d interrupted proofread(s)", result.rowcount)
        result = session.execute(
            update(models.StoreLookupJob)
            .where(models.StoreLookupJob.status == models.STORE_RUNNING)
            .values(status=models.STORE_QUEUED)
        )
        if result.rowcount:
            logger.info("requeued %d interrupted store lookup(s)", result.rowcount)
        _recover_clips(session)
        if shortforms:
            _recover_shortforms(session)
        session.commit()


def _claim_next() -> int | None:
    """가장 오래된 대기 글을 '작성 중'으로 바꾸고 id를 돌려준다."""
    with SessionLocal() as session:
        post = session.scalars(
            select(models.Post)
            .where(models.Post.status == models.QUEUED)
            .order_by(models.Post.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if post is None:
            return None
        post.status = models.GENERATING
        session.commit()
        return post.id


def _with_all_photo_markers(body: str, photo_count: int) -> str:
    """AI가 빠뜨린 사진 자리 표시를 본문 끝에 덧붙여 모든 사진이 글에 들어가게 한다."""
    missing = [f"[사진{i}]" for i in range(1, photo_count + 1) if f"[사진{i}]" not in body]
    return body if not missing else body + "\n\n" + "\n\n".join(missing)


STORE_NOT_FOUND_NOTICE = "가게 정보를 못 찾았어요. 가게 정보 카드에서 다시 찾거나 직접 적어 주세요."
# AI 찾기 결과 칸 → Post.store_<attr> / StoreInfo.<attr>(지도는 칸이 없어 결과에만 둔다)
_STORE_FIELDS = {"address": "address", "phone": "phone", "hours": "hours", "transit": "transit", "parking": "parking"}

REFERENCE_TITLE_MAX = 200  # posts.reference_title 길이


def _picked_menus(session, post_id: int) -> list[dict]:
    """글 화면에서 직접 가게를 찾아 체크한 메뉴·가격(StoreLookupJob.result["picked"]). 없으면 빈 목록."""
    job = session.scalars(
        select(models.StoreLookupJob)
        .where(models.StoreLookupJob.post_id == post_id, models.StoreLookupJob.status == models.STORE_DONE)
        .order_by(models.StoreLookupJob.id.desc())
        .limit(1)
    ).first()
    picked = (job.result or {}).get("picked") if job else None
    return [{"name": m["name"], "price": m.get("price", "")} for m in (picked or []) if isinstance(m, dict) and m.get("name")]


def _pick_reference(
    session, decor_style: str, current_title: str, log: dict, owner_id: int | None = None
) -> models.ReferenceStyle | None:
    """컨셉이 참고 블로그(ref:<id> / ref:<id>,<id>,... / ref:auto)면 쓸 참고 글을 고른다.
    없으면 None(기본 꾸미기로 씀).

    여러 개(또는 auto, 곧 전부) 중에서는 남아 있는 글 하나를 무작위로 고른다. 글마다 다른 참고 글을 써서
    글들이 비슷해지지 않게 하려는 것. current_title(수정 요청 때 지금 초안이 따른 참고 글)이 후보에 있으면 그 글을 다시 쓴다.
    """
    if not decor_style.startswith("ref:"):
        return None
    spec = decor_style.split(":", 1)[1]
    ids = [int(part) for part in spec.split(",") if part.strip().isdigit()]
    ref = None
    if len(ids) == 1:
        ref = session.get(models.ReferenceStyle, ids[0])
        if ref is not None and ref.owner_id != owner_id:  # 참고 글은 계정별. 다른 사람 것은 쓰지 않는다
            ref = None
    elif ids or spec == "auto":
        pool = select(models.ReferenceStyle).where(models.ReferenceStyle.owner_id == owner_id)
        if ids:
            pool = pool.where(models.ReferenceStyle.id.in_(ids))
        if current_title:
            ref = session.scalars(pool.where(models.ReferenceStyle.title == current_title).limit(1)).first()
        if ref is None:
            ref = session.scalars(pool.order_by(func.random()).limit(1)).first()
    if ref is None:
        logger.warning("reference not found, using default decoration", extra=log)
        return None
    log["reference_id"] = ref.id
    # JSON 로그는 job_id, stage만 따로 남기므로 고른 참고 글 번호는 문구에 넣는다
    logger.info("reference %d chosen", ref.id, extra=log)
    return ref


def _finish_revision(post: models.Post, status: str, error: str) -> None:
    post.status = status
    post.error = error
    post.revision_instruction = ""
    post.revision_target = ""


# DB 오류의 원문(영어 SQL)은 화면에 보이지 않는다. 원문은 작업이 터진 것을 적는 로그(exc_info)에 남는다
DB_ERROR_MESSAGE = "저장하다가 끊겼어요. 다시 시도해 주세요."


def _friendly(exc: Exception) -> str:
    """화면에 보일 오류 문구. AIError는 이미 쉬운 문구로 만들어져 있다."""
    if isinstance(exc, AIError):
        return str(exc)
    if isinstance(exc, DBAPIError):
        return DB_ERROR_MESSAGE
    return f"예상하지 못한 오류로 글을 쓰지 못했어요. 다시 시도해 주세요. (원문: {exc})"


def _still_generating(session, post_id: int, log: dict) -> models.Post | None:
    """AI 호출이 끝난 뒤 글을 새로 읽는다. 그사이 취소(상태 변경)되거나 삭제됐으면 None.

    행을 잠가(Postgres) 결과를 쓰는 동안 취소 요청이 끼어들지 못하게 한다.
    """
    post = session.get(models.Post, post_id, with_for_update=True, populate_existing=True)
    if post is None:
        logger.info("post deleted while generating, result dropped", extra=log)
        return None
    if post.status != models.GENERATING:
        logger.info("post became %s while generating, result dropped", post.status, extra=log)
        return None
    return post


class _Heartbeat:
    """긴 AI 호출 동안 별도 스레드에서 주기적으로 '작성 중'을 기록해 워커가 살아 있는 것으로 보이게 한다.

    숏폼이 Claude에게 겹쳐 묻는 동안(#193)은 여럿이 함께 켜져 있다: 하는 일을 한 줄로 모아 적고, 하나라도 켜져 있으면 '대기'나 '일시 정지'로
    적지 않는다(배포가 이 기록을 보고 기다린다. app/ops.py)."""

    _lock = threading.Lock()
    _live: "list[_Heartbeat]" = []  # 켜진 차례대로

    def __init__(self, post_id: int | None, message: str = "", job: "_AIJob | None" = None):
        self.post_id = post_id
        self._message = message
        self._job = job  # 작업이 단계 문구(job.progress)를 바꾸면 그것을 기록한다
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="heartbeat", daemon=True)

    @property
    def message(self) -> str:
        return (self._job.progress if self._job is not None else "") or self._message

    @classmethod
    def _beat(cls) -> None:
        with cls._lock:
            if cls._live:
                worker_state.beat(models.WORKER_WORKING, " · ".join(dict.fromkeys(one.message for one in cls._live if one.message)),
                                  post_id=next((one.post_id for one in cls._live if one.post_id is not None), None))

    @classmethod
    def rest(cls, state: str, message: str = "") -> None:
        """하는 일이 없을 때의 상태(대기·일시 정지)를 적는다. 켜진 것이 있으면 적지 않는다."""
        with cls._lock:
            if not cls._live:
                worker_state.beat(state, message)

    def _run(self) -> None:
        while not self._stop.wait(BEAT_SECONDS):
            self._beat()

    def __enter__(self) -> "_Heartbeat":
        with self._lock:
            self._live.append(self)
        self._beat()
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        with self._lock:
            self._live.remove(self)
        self._stop.set()
        self._thread.join(timeout=BEAT_SECONDS)


def _pause_seconds(failure: Exception) -> float:
    """로그인·한도 오류 때 쉴 시간. 한도가 풀리는 시각을 알면 그때까지(BACKLOG B3, 너무 멀면 QUOTA_PAUSE_MAX_SECONDS)."""
    if isinstance(failure, AIAuthError):
        return AUTH_PAUSE_SECONDS
    retry_at = getattr(failure, "retry_at", None)
    if retry_at is None:
        return QUOTA_PAUSE_SECONDS
    remaining = (retry_at - datetime.now(timezone.utc)).total_seconds()
    return min(max(remaining, QUOTA_PAUSE_SECONDS), QUOTA_PAUSE_MAX_SECONDS)


REMINDER_SECONDS = 600
_last_reminder = float("-inf")


def _send_due_reminders() -> None:
    """로그인이 풀린 채 하루가 지난 것에 한 번 더 알린다(docs/tasks/login-state.md, 메인 공통). REMINDER_SECONDS마다 한 번만 본다."""
    global _last_reminder
    if time.monotonic() - _last_reminder < REMINDER_SECONDS:
        return
    _last_reminder = time.monotonic()
    with SessionLocal() as session:
        logins.send_reminders(session)


_on_pause = None  # 본 줄의 작업이 쉬어야 할 때 바로 쉬지 않고 부를 것(process_beside가 도는 동안)
_rested = float("-inf")  # 마지막으로 쉬고 난 때(time.monotonic)


def _pause(seconds: float, message: str) -> None:
    """대기열을 잠시 멈춘다. 기다리는 동안에도 상태를 기록해 화면에 '일시 정지'로 보이게 한다.

    관리자가 앱 화면에서 Codex에 다시 로그인하면(codex_login.LOGIN_DONE) 바로 깨어나 이어 간다.
    """
    global _rested
    deadline = time.monotonic() + seconds
    codex_login.LOGIN_DONE.clear()
    while True:
        _Heartbeat.rest(models.WORKER_PAUSED, message)
        try:
            # 한도 초과로 며칠을 쉬어도 무신사·쿠팡 로그인 풀림 재알림은 계속 돈다(리팩토링 점검 7번)
            _send_due_reminders()
        except Exception:
            logger.exception("reminder failed while paused", extra={"stage": "pause"})
        remaining, _rested = deadline - time.monotonic(), time.monotonic()
        if remaining <= 0:
            return
        if codex_login.LOGIN_DONE.wait(min(BEAT_SECONDS, remaining)):
            codex_login.LOGIN_DONE.clear()
            _rested = time.monotonic()
            logger.info("pause ended early: codex login renewed", extra={"stage": "codex_login"})
            return


# ---------- AI 작업 공통 틀 ----------
# 글 초안, 맞춤법·표현 검토, 카드 문구, 후기 첨삭이 같은 순서로 움직인다:
#   집기 → 입력 읽고 세션 닫기 → 심장박동 켜고 AI 호출 → 다시 잠그고 아직 진행 중인지 확인
#   → 로그인·한도 오류면 대기로 되돌리고 쉬기 / 오류면 실패 / 성공이면 저장.
# 순서, 오류 분류, 로그, 쉬기는 _run_ai_job이 맡는다. 무엇을 읽고 쓰는지, 실패했을 때 무엇을 남기는지는 작업별 _AIJob이 정한다.

class _AIJob:
    """AI 작업 하나. 작업별로 이 클래스를 이어받아 읽기·AI 호출·쓰기만 채운다."""

    name = ""  # 로그 문구에 쓰는 이름("<name> job crashed")
    stage = ""  # 로그의 stage이자 "<stage> paused/failed/crashed/finished" 문구
    started_message = ""
    stale_message = ""

    def __init__(self, row_id: int, job_id: int | str):
        self.row_id = row_id
        self.log: dict = {"job_id": job_id, "stage": self.stage}
        self.heartbeat: tuple[int | None, str] = (None, "")  # 워커 상태 기록에 남길 (글 id, 문구)
        # prepare가 AI를 부르기 전에 정한 실패. 있으면 AI 호출을 건너뛰고 AI 오류와 똑같이 처리한다
        self.failure: Exception | None = None
        # 작업이 AI 호출 안에서 단계를 바꿀 때 워커 상태 문구(예: "가게 정보 찾는 중…"). 비면 heartbeat 문구
        self.progress = ""
        self.outcome: Exception | None = None  # AI 호출이 어떻게 끝났나(성공이면 None)
        self.on_pause = None  # 로그인·한도로 쉬어야 할 때 부를 것(없으면 여기서 바로 쉰다). 옆 줄의 작업은 본 줄에 부탁한다
        self.memory = 0  # 호출하는 동안 쓰는 메모리(MB, turns.room). 0이면 맡지 않는다

    def prepare(self, session) -> bool:
        """AI 호출에 필요한 값만 읽어 둔다. 대상이 없어졌으면 False(할 일 없음)."""
        raise NotImplementedError

    def call(self):
        """AI를 부르고 결과를 돌려준다. 긴 호출이라 세션 없이 돈다."""
        raise NotImplementedError

    def locked(self, session, log: dict):
        """대상을 잠가(Postgres) 새로 읽는다. 그사이 취소·삭제됐으면 로그를 남기고 None(결과를 버린다)."""
        raise NotImplementedError

    def is_stale(self, session, row) -> bool:
        """AI 호출 사이에 입력이 바뀌어 결과를 버려야 하면 True. 대상은 대기 상태 그대로 둔다."""
        return False

    def requeue(self, row, failure: Exception) -> None:
        """로그인·한도 오류: 대상 탓이 아니므로 실패로 만들지 않고 대기로 되돌린다."""
        raise NotImplementedError

    def fail(self, row, failure: Exception) -> None:
        """실패를 적는다. 남길 것(기존 초안 등)과 문구는 작업마다 다르다."""
        raise NotImplementedError

    def save(self, session, row, result) -> None:
        raise NotImplementedError

    def committed(self) -> None:
        """save한 것이 DB에 확정된 뒤에 할 일. 저장이 실패하면 되돌릴 수 없는 일(예전 파일 지우기)은 여기서 한다."""

    def finished_message(self, seconds: float, result) -> str:
        return f"{self.log['stage']} finished in {seconds:.0f}s"


def _run_ai_job(job: _AIJob) -> bool:
    """집어 둔 작업 하나를 끝까지 처리한다. 늘 True(처리할 것이 있었다)."""
    log = job.log
    logger.info(job.started_message, extra=log)
    started = time.monotonic()

    # 1) 필요한 값만 읽고 세션을 닫는다. 긴 AI 호출 동안 트랜잭션을 열어 두지 않고,
    #    호출 뒤에는 대상을 새로 읽어 그사이 취소·삭제됐는지 확인한다.
    with SessionLocal() as session:
        if not job.prepare(session):
            return True
    stage = log["stage"]

    # 2) AI 호출
    result = None
    failure = job.failure
    if failure is None:
        with _Heartbeat(*job.heartbeat, job=job), turns.room(job.memory) if job.memory else nullcontext():
            try:
                result = job.call()
            except Exception as exc:
                failure = exc
    job.outcome = failure

    # 3) 결과 쓰기
    pause: tuple[float, str] | None = None
    saved = False
    with SessionLocal() as session:
        row = job.locked(session, log)
        if row is None:
            return True
        stale = job.is_stale(session, row)
        if isinstance(failure, (AIAuthError, AIQuotaError)):
            job.requeue(row, failure)
            wait = _pause_seconds(failure)
            pause = (wait, str(failure))
            logger.warning("%s paused for %ss: %s", stage, wait, type(failure).__name__, extra=log)
        elif stale:
            logger.info(job.stale_message, extra=log)
            return True
        elif failure is not None:
            job.fail(row, failure)
            if isinstance(failure, AIError):
                logger.error("%s failed: %s", stage, failure, extra=log)
            else:
                logger.error("%s crashed", stage, exc_info=failure, extra=log)
        else:
            job.save(session, row, result)
            saved = True
        session.commit()
    if saved:
        job.committed()

    if pause:
        (job.on_pause or _on_pause or _pause)(*pause)
    elif failure is None:
        logger.info(job.finished_message(time.monotonic() - started, result), extra=log)
    return True


def _run_guarded(job: _AIJob) -> bool:
    """_run_ai_job + 준비·저장 단계의 예상 못 한 오류(얼굴 가릴 사진의 원본이 없음, 저장 순간 DB 끊김 등) 닫기.

    AI 호출 오류는 _run_ai_job 안에서 처리한다. 여기서 안 잡으면 대상이 '작성 중'에 갇힌다(리팩토링 점검 1절 4번).
    """
    try:
        return _run_ai_job(job)
    except Exception as exc:
        _close_crashed(job, exc)
        return True


def _close_crashed(job: _AIJob, exc: Exception) -> None:
    log = {"job_id": job.log["job_id"], "stage": job.stage}
    logger.error("%s job crashed", job.name, exc_info=exc, extra=log)
    try:
        with SessionLocal() as session:
            row = job.locked(session, log)
            if row is None:
                return
            job.fail(row, exc)
            session.commit()
    except Exception:
        # DB가 끊겨 실패로도 못 닫았다: 빈 차례의 recover_interrupted가 대기열로 돌린다
        logger.exception("could not close crashed %s", job.name, extra=log)


def _unexpected(failure: Exception) -> str:
    """검토·후기 첨삭의 오류 문구 뒷부분. AIError는 이미 쉬운 문구로 만들어져 있다."""
    if isinstance(failure, DBAPIError):
        return DB_ERROR_MESSAGE
    return str(failure) if isinstance(failure, AIError) else f"예상하지 못한 오류예요. (원문: {failure})"


# ---------- 블로그 글 초안·수정 요청 ----------

class _PostJob(_AIJob):
    name = "post"
    stage = "generate"  # 수정 요청이면 prepare가 로그의 stage를 revise로 바꾼다
    started_message = "generation started"

    def __init__(self, post_id: int):
        super().__init__(post_id, post_id)
        self.heartbeat = (post_id, "")

    def prepare(self, session) -> bool:
        post = session.get(models.Post, self.row_id)
        if post is None:
            return False
        self.memo = post_to_memo(post)
        self.memo.payment = payment_for_post(session, post.id)
        ref = _pick_reference(
            session, post.decor_style, post.reference_title if post.revision_instruction else "", self.log, post.owner_id
        )
        self.memo.reference_skeleton = ref.skeleton if ref else ""
        self.ref_title = (ref.title if ref else "")[:REFERENCE_TITLE_MAX]
        # 얼굴 모자이크를 켠 사진은 모자이크 파일을 보낸다(앱의 다른 곳과 같은 사진)
        self.photo_paths = [images.display_path(photo) for photo in post.photos]
        # 문체 샘플은 글 주인의 것만(계정별)
        self.style_samples = list(session.scalars(
            select(models.StyleSample.body)
            .where(models.StyleSample.owner_id == post.owner_id)
            .order_by(models.StyleSample.id)
        ))
        self.revision = (
            Revision(
                instruction=post.revision_instruction,
                current=Draft(post.title, post.body, list(post.tags or []), [p.caption for p in post.photos]),
                target=post.revision_target,
            )
            if post.revision_instruction
            else None
        )
        # 처음 쓰는 초안이고 가게 이름이 있는데 가게 정보 칸이 비어 있으면 초안 전에 AI로 가게 정보를 찾는다(이슈 #46)
        self.lookup_request = None
        self.find_result: dict | None = None
        self.find_note = ""
        self.fill: dict[str, str] = {}
        self.picked_menus = _picked_menus(session, post.id)  # 글 화면에서 직접 찾아 체크한 메뉴(참고 메뉴 길)
        store_blank = not all((post.store_address, post.store_phone, post.store_hours, post.store_transit, post.store_parking))
        if not self.revision and not post.body.strip() and post.store_name.strip() and store_blank and get_settings().store_web_search:
            from app.store_lookup import FindRequest

            self.lookup_request = FindRequest(name=post.store_name.strip(), address=post.store_address.strip())
        # display_path가 모자이크를 새로 만들었으면 찾은 얼굴 수(faces_found)를 남긴다
        session.commit()
        if self.revision:
            self.log["stage"] = "revise"
        return True

    def call(self) -> Draft:
        provider = get_provider()
        if self.revision:
            return provider.revise(self.memo, self.photo_paths, self.style_samples, self.revision)
        memo = replace(self.memo, found_menus=self.picked_menus) if self.picked_menus else self.memo
        if self.lookup_request is not None:
            self.progress = "가게 정보 찾는 중…"
            worker_state.beat(models.WORKER_WORKING, self.progress, post_id=self.row_id)
            memo = self._find_store(provider)
            self.progress = "초안 쓰는 중…"
            worker_state.beat(models.WORKER_WORKING, self.progress, post_id=self.row_id)
        return provider.generate(memo, self.photo_paths, self.style_samples)

    def _find_store(self, provider) -> Memo:
        """가게 정보 찾기. 실패해도 초안은 만든다(로그인·한도 오류만 글 전체를 대기로 되돌린다). 찾은 값은 빈 칸에만 넣는다."""
        from app.store_lookup import finish_find

        try:
            found = finish_find(provider.find_store(self.lookup_request))  # 다시 정리해도 같다(출처 없는 값은 이미 버려짐)
            fill = {key: found[key]["value"] for key in _STORE_FIELDS if found[key]["found"]}
            menus = [{"name": item["name"], "price": item["price"]} for item in found["menus"]]
        except (AIAuthError, AIQuotaError):
            raise
        except Exception as exc:
            logger.warning("store lookup in draft failed, drafting without it: %s", exc, extra=self.log)
            self.find_note = STORE_NOT_FOUND_NOTICE
            return self.memo
        self.find_result = found
        self.fill = fill
        if not self.fill and not menus:
            self.find_note = STORE_NOT_FOUND_NOTICE
        store = self.memo.store
        filled = replace(store, **{
            attr: self.fill[key] for key, attr in _STORE_FIELDS.items()
            if key in self.fill and not getattr(store, attr).strip()
        })
        return replace(self.memo, store=filled, found_menus=menus)

    def locked(self, session, log: dict) -> models.Post | None:
        return _still_generating(session, self.row_id, log)

    def requeue(self, post: models.Post, failure: Exception) -> None:
        # 요청 내용(수정 요청 등)은 그대로 둔 채 대기열로 돌린다
        post.status = models.QUEUED
        post.error = str(failure)

    def fail(self, post: models.Post, failure: Exception) -> None:
        message = _friendly(failure)
        if post.revision_instruction:
            # 수정 요청이 실패하면 지금 초안은 그대로 두고 오류만 알린다
            _finish_revision(post, models.DRAFT, f"수정 요청을 처리하지 못했습니다: {message}")
        elif post.body.strip():
            # 메모 고쳐서 다시 쓰기가 실패해도 기존 초안(제목, 본문, 태그)은 남긴다
            _finish_revision(post, models.DRAFT, f"다시 쓰기를 하지 못했습니다: {message}")
        else:
            post.status = models.FAILED
            post.error = message

    def save(self, session, post: models.Post, draft: Draft) -> None:
        revision = self.revision
        if revision and not revision.whole:
            replacement = draft.body.strip()
            if revision.target not in post.body or not replacement:
                _finish_revision(post, models.DRAFT, "고칠 부분을 본문에서 찾지 못해 반영하지 못했습니다. 다시 요청해 주세요.")
                logger.error("revision target missing", extra=self.log)
            else:
                body = strip_hashtag_marker(post.body.replace(revision.target, strip_hashtag_marker(replacement), 1))
                post.body = notice_for_post(session, post.id, _with_all_photo_markers(body, len(post.photos)), previous=post.body)
                _finish_revision(post, models.DRAFT, "")
            return
        post.title = fix_title(draft.title, self.memo)
        post.body = notice_for_post(
            session, post.id, _with_all_photo_markers(strip_hashtag_marker(draft.body), len(post.photos)),
            previous=post.body if revision else None,
        )
        post.reference_title = self.ref_title
        post.tags = draft.tags
        if len(draft.captions) == len(post.photos):
            for photo, caption in zip(post.photos, draft.captions):
                photo.caption = caption
        if self.find_result is not None:
            # 찾은 값은 체크 없이 빈 칸에만. 사용자가 적은 칸(초안을 쓰는 사이 적은 것 포함)은 덮어쓰지 않는다
            for key, attr in _STORE_FIELDS.items():
                if key in self.fill and not (getattr(post, f"store_{attr}") or "").strip():
                    setattr(post, f"store_{attr}", self.fill[key])
            # 글 화면 가게 정보 카드가 출처 링크를 보여 주도록 찾은 결과를 남긴다
            session.add(models.StoreLookupJob(
                owner_id=post.owner_id, post_id=post.id, status=models.STORE_DONE, name=self.lookup_request.name[:100],
                address=self.lookup_request.address[:200], result=self.find_result,
            ))
        _finish_revision(post, models.DRAFT, self.find_note)


def process_post() -> bool:
    """대기 글 하나를 처리한다. 처리할 글이 없으면 False."""
    post_id = _claim_next()
    if post_id is None:
        return False
    return _run_guarded(_PostJob(post_id))


def process_first() -> bool:
    """숏폼이 아닌 일 하나(블로그 글이 맨 앞). 없으면 False."""
    return (process_post() or process_proofread() or process_store_lookup() or process_review() or process_collection()
            or process_clip())


def process_one() -> bool:
    """대기 글을 먼저, 없으면 맞춤법·표현 검토, 첨삭 대기 후기, 대기 모음, 대기 클립, 뮤즈가 준 숏폼 목소리 검사, 숏폼 움직임, 맨 끝에 숏폼 한 걸음을 처리한다.
    처리할 것이 없으면 False."""
    return (process_post() or process_proofread() or process_store_lookup() or process_review() or process_collection()
            or process_clip() or process_narration() or process_motion() or process_shortform() or process_final_check())


# ---------- 블로그 초안 맞춤법·표현 검토(docs/tasks/proofread.md) ----------

def _claim_next_proofread() -> int | None:
    with SessionLocal() as session:
        job = session.scalars(
            select(models.PostProofread)
            .where(models.PostProofread.status == models.PROOF_QUEUED)
            .order_by(models.PostProofread.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if job is None:
            return None
        job.status = models.PROOF_RUNNING
        session.commit()
        return job.id


class _ProofreadJob(_AIJob):
    """글(status·updated_at)은 바꾸지 않고 제안만 남긴다."""

    name = "proofread"
    stage = "proofread"
    started_message = "proofread started"

    def __init__(self, job_id: int):
        super().__init__(job_id, f"proofread-{job_id}")

    def prepare(self, session) -> bool:
        from app.ai.proofread import ProofreadRequest

        job = session.get(models.PostProofread, self.row_id)
        if job is None:
            return False
        post = job.post
        style_samples = list(session.scalars(
            select(models.StyleSample.body)
            .where(models.StyleSample.owner_id == post.owner_id)
            .order_by(models.StyleSample.id)
        ))
        self.heartbeat = (None, f"글 {post.id} 맞춤법·표현 검토 중")
        self.request = ProofreadRequest(title=job.title, body=job.body, place=post.place, style_samples=style_samples)
        return True

    def call(self) -> list:
        return get_provider().proofread(self.request)

    def locked(self, session, log: dict) -> models.PostProofread | None:
        job = session.get(models.PostProofread, self.row_id, with_for_update=True, populate_existing=True)
        if job is None or job.status != models.PROOF_RUNNING:
            logger.info("proofread removed while running, result dropped", extra=log)
            return None
        return job

    def requeue(self, job: models.PostProofread, failure: Exception) -> None:
        job.status = models.PROOF_QUEUED
        job.error = str(failure)

    def fail(self, job: models.PostProofread, failure: Exception) -> None:
        job.status = models.PROOF_FAILED
        job.error = f"검토하지 못했어요. 글은 그대로예요. {_unexpected(failure)}"

    def save(self, session, job: models.PostProofread, suggestions: list) -> None:
        job.suggestions = [
            {"id": index, "field": s.field, "kind": s.kind, "original": s.original,
             "suggestion": s.suggestion, "reason": s.reason, "applied": False}
            for index, s in enumerate(suggestions, start=1)
        ]
        job.status = models.PROOF_DONE
        job.error = ""

    def finished_message(self, seconds: float, suggestions: list) -> str:
        return f"proofread finished in {seconds:.0f}s ({len(suggestions)} suggestions)"


def process_proofread() -> bool:
    """검토 대기 하나를 처리한다. 없으면 False."""
    job_id = _claim_next_proofread()
    if job_id is None:
        return False
    return _run_guarded(_ProofreadJob(job_id))



# ---------- 가게 정보 AI 찾기(이슈 #34, docs/tasks/store-lookup.md) ----------

def _claim_next_store_lookup() -> int | None:
    with SessionLocal() as session:
        job = session.scalars(
            select(models.StoreLookupJob)
            .where(models.StoreLookupJob.status == models.STORE_QUEUED)
            .order_by(models.StoreLookupJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if job is None:
            return None
        job.status = models.STORE_RUNNING
        session.commit()
        return job.id


class _StoreLookupJob(_AIJob):
    """가게 1곳당 AI 호출 1번(웹 검색 켬). 결과는 후보로만 남기고 글은 건드리지 않는다."""

    name = "store lookup"
    stage = "store_lookup"
    started_message = "store lookup started"

    def __init__(self, job_id: int):
        super().__init__(job_id, f"store-lookup-{job_id}")

    def prepare(self, session) -> bool:
        from app.store_lookup import FindRequest

        job = session.get(models.StoreLookupJob, self.row_id)
        if job is None:
            return False
        self.heartbeat = (job.post_id, f"가게 정보 찾는 중: {job.name}")
        self.request = FindRequest(name=job.name, address=job.address)
        return True

    def call(self) -> dict:
        return get_provider().find_store(self.request)

    def locked(self, session, log: dict) -> models.StoreLookupJob | None:
        job = session.get(models.StoreLookupJob, self.row_id, with_for_update=True, populate_existing=True)
        if job is None or job.status != models.STORE_RUNNING:
            logger.info("store lookup removed while running, result dropped", extra=log)
            return None
        return job

    def requeue(self, job: models.StoreLookupJob, failure: Exception) -> None:
        job.status = models.STORE_QUEUED
        job.error = str(failure)

    def fail(self, job: models.StoreLookupJob, failure: Exception) -> None:
        job.status = models.STORE_FAILED
        job.error = f"찾지 못했어요. 칸에 직접 적어 주세요. {_unexpected(failure)}"

    def save(self, session, job: models.StoreLookupJob, result: dict) -> None:
        job.result = result
        job.status = models.STORE_DONE
        job.error = ""

    def finished_message(self, seconds: float, result: dict) -> str:
        found = sum(1 for key in ("address", "phone", "map", "hours", "parking", "transit") if result[key]["found"]) + len(result["menus"])
        return f"store lookup finished in {seconds:.0f}s ({found} items)"


def process_store_lookup() -> bool:
    """가게 찾기 대기 하나를 처리한다. 없으면 False."""
    job_id = _claim_next_store_lookup()
    if job_id is None:
        return False
    return _run_guarded(_StoreLookupJob(job_id))


# ---------- 인스타 카드뉴스 모음 ----------

def _claim_next_collection() -> int | None:
    """가장 오래된 대기 모음을 '작성 중'으로 바꾸고 id를 돌려준다."""
    with SessionLocal() as session:
        collection = session.scalars(
            select(models.Collection)
            .where(models.Collection.status == models.QUEUED)
            .order_by(models.Collection.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if collection is None:
            return None
        collection.status = models.GENERATING
        session.commit()
        return collection.id


def _collection_request(session, collection: models.Collection) -> CollectionRequest:
    """모음의 글들을 AI 입력으로 바꾼다. 사진은 넣지 않는다(글자만)."""
    stores = []
    items = session.scalars(
        select(models.CollectionItem)
        .where(models.CollectionItem.collection_id == collection.id)
        .order_by(models.CollectionItem.position)
    )
    for item in items:
        post = session.get(models.Post, item.post_id)
        if post is None:
            continue
        stores.append(
            CollectionStore(
                post_id=post.id,
                name=(post.store_name or post.place).strip(),
                area=short_area(post.store_address),
                impression=post.impression,
                highlights=post.highlights,
                photo_notes=[photo.note for photo in post.photos],
                body=plain_body(post.body),
            )
        )
    return CollectionRequest(title=collection.title, stores=stores)


def _collection_still_generating(session, collection_id: int, log: dict) -> models.Collection | None:
    collection = session.get(models.Collection, collection_id, with_for_update=True, populate_existing=True)
    if collection is None:
        logger.info("collection deleted while generating, result dropped", extra=log)
        return None
    if collection.status != models.GENERATING:
        logger.info("collection became %s while generating, result dropped", collection.status, extra=log)
        return None
    return collection


class _CollectionJob(_AIJob):
    name = "collection"
    stage = "collect"
    started_message = "collection started"

    def __init__(self, collection_id: int):
        super().__init__(collection_id, f"collection-{collection_id}")
        self.heartbeat = (None, f"모음 {collection_id} 문구 작성 중")

    def prepare(self, session) -> bool:
        collection = session.get(models.Collection, self.row_id)
        if collection is None:
            return False
        self.request = _collection_request(session, collection)
        if not self.request.stores:
            self.failure = AIError("모음에 남은 글이 없어요. 글을 다시 골라 새 모음을 만들어 주세요.")
        return True

    def call(self) -> CollectionDraft:
        return finish_collection_draft(get_provider().collect(self.request), self.request)

    def locked(self, session, log: dict) -> models.Collection | None:
        return _collection_still_generating(session, self.row_id, log)

    def requeue(self, collection: models.Collection, failure: Exception) -> None:
        collection.status = models.QUEUED
        collection.error = str(failure)

    def fail(self, collection: models.Collection, failure: Exception) -> None:
        message = _friendly(failure)
        if collection.cards:
            # 다시 만들기가 실패해도 지금 문구는 남긴다
            collection.status = models.DRAFT
            collection.error = f"문구를 다시 만들지 못했어요: {message}"
        else:
            collection.status = models.FAILED
            collection.error = message

    def save(self, session, collection: models.Collection, result: CollectionDraft) -> None:
        caption, hashtags = apply_brand(result.caption, result.hashtags, get_brand(session, collection.owner_id))
        collection.cards = result.cards
        collection.caption = caption
        collection.hashtags = hashtags
        collection.status = models.DRAFT
        collection.error = ""


def process_collection() -> bool:
    """대기 모음 하나의 카드 문구와 캡션을 만든다. 처리할 모음이 없으면 False."""
    collection_id = _claim_next_collection()
    if collection_id is None:
        return False
    return _run_guarded(_CollectionJob(collection_id))


# ---------- 상품 후기 첨삭(docs/tasks/product-reviews.md) ----------
# 후기는 status=polishing 자체가 대기열이다(워커 1개, 오래된 것부터). 중간에 죽어도 polishing으로 남아 다시 처리된다.

def _next_polishing_review() -> int | None:
    with SessionLocal() as session:
        return session.scalars(
            select(models.ProductReview.id)
            .where(models.ProductReview.status == "polishing")
            .order_by(models.ProductReview.id)
            .limit(1)
        ).first()


class _ReviewJob(_AIJob):
    """실패하면 failed + error(초안은 그대로)."""

    name = "review"
    stage = "polish"
    started_message = "review polish started"
    stale_message = "review input changed while polishing, result dropped and queued again"

    def __init__(self, review_id: int):
        super().__init__(review_id, f"review-{review_id}")
        self.heartbeat = (None, f"후기 {review_id} 첨삭 중")

    def prepare(self, session) -> bool:
        from app import reviews as review_api

        review = session.get(models.ProductReview, self.row_id)
        if review is None:
            return False
        self.request = review_api.polish_request(session, review)
        self.photo_paths: list = []
        try:
            # 얼굴 가리기를 켠 사진은 모자이크 파일을 보낸다(앱의 다른 곳과 같은 사진)
            self.photo_paths = [review_api.photo_path(photo) for photo in review.photos]
        except Exception as exc:
            self.failure = exc
        return True

    def call(self):
        from app.ai.reviews import finish_review, is_short, review_length

        request, photo_paths = self.request, self.photo_paths
        provider = get_provider()
        result = finish_review(provider.polish_review(request, photo_paths), request)
        if is_short(result.text, request):
            # 700자(무신사 체험단은 200자) 미만이면 직전 결과를 보여 주고 한 번만 늘려 달라고 한다. 그래도 짧으면 긴 쪽을 쓴다
            # (화면이 '초안을 조금 더 적으면 길어져요'를 보여 준다)
            logger.info("polish too short (%d), retrying once", review_length(result.text, request), extra=self.log)
            retry = replace(request, short_result=result.text)
            longer = finish_review(provider.polish_review(retry, photo_paths), request)
            if review_length(longer.text, request) > review_length(result.text, request):
                result = longer
        return result

    def locked(self, session, log: dict) -> models.ProductReview | None:
        review = session.get(models.ProductReview, self.row_id, with_for_update=True, populate_existing=True)
        if review is None or review.status != "polishing":
            # 첨삭 중에 지웠거나 취소했으면 결과를 버린다
            logger.info("review changed while polishing, result dropped", extra=log)
            return None
        return review

    def is_stale(self, session, review: models.ProductReview) -> bool:
        # 취소 뒤 입력(초안·별점·만족도·팁·상품 정보 등 지시문에 들어가는 것 전부)을 고쳐 다시 요청했으면 지금 결과는
        # 옛 입력으로 만든 것이다. 버리고 polishing으로 둔다 → 다음 차례에 새 입력으로 다시 첨삭한다
        from app import reviews as review_api

        return review_api.polish_request(session, review) != self.request

    def requeue(self, review: models.ProductReview, failure: Exception) -> None:
        # 후기는 status=polishing이 대기열이라 상태는 그대로 둔다
        review.error = str(failure)

    def fail(self, review: models.ProductReview, failure: Exception) -> None:
        review.status = "failed"
        review.error = f"첨삭하지 못했어요. 초안은 그대로 있어요. {_unexpected(failure)}"

    def save(self, session, review: models.ProductReview, result) -> None:
        review.polished = result.text
        review.final_text = result.text  # 확인 화면에서 고칠 등록용 글의 시작점
        review.title = result.title
        review.status = "polished"
        review.error = ""


REVIEW_CRASH_LIMIT = 3
# 후기 id → (준비·저장이 연달아 터진 횟수, 마지막 오류). 메모리에만 둔다: 워커가 다시 뜨면 처음부터 센다
_review_crashes: dict[int, tuple[int, Exception]] = {}


def _db_alive() -> bool:
    try:
        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def process_review() -> bool:
    """첨삭 대기 후기 하나를 첨삭한다. 없으면 False.

    준비·저장 단계 오류는 바로 닫지 않는다: polishing으로 남아 다음 차례에 다시 처리된다(잠깐 끊긴 것).
    같은 후기가 연달아 REVIEW_CRASH_LIMIT번 터지면 '실패'로 닫아 뒤의 일을 막지 않게 한다. DB가 내려가 있는 동안은 세지 않는다."""
    review_id = _next_polishing_review()
    if review_id is None:
        return False
    job = _ReviewJob(review_id)
    count = _review_crashes[review_id][0] if review_id in _review_crashes else 0
    if count < REVIEW_CRASH_LIMIT:
        try:
            _run_ai_job(job)
        except Exception as exc:
            if not _db_alive():
                raise
            _review_crashes[review_id] = (count + 1, exc)
            if count + 1 < REVIEW_CRASH_LIMIT:
                raise
        else:
            _review_crashes.pop(review_id, None)
            return True
    return _give_up_review(job, _review_crashes[review_id][1])


def _give_up_review(job: _ReviewJob, exc: Exception) -> bool:
    """계속 터지는 후기를 '실패'로 닫는다. 닫는 것마저 못 하면 False(AI는 다시 부르지 않고 뒤의 일로 넘어간다. 다음 차례에 다시 닫아 본다)."""
    log = {"job_id": job.log["job_id"], "stage": job.stage}
    logger.error("%s job crashed %d times, closing", job.name, REVIEW_CRASH_LIMIT, exc_info=exc, extra=log)
    try:
        with SessionLocal() as session:
            row = job.locked(session, log)
            if row is not None:
                job.fail(row, exc)
                session.commit()
    except Exception:
        logger.exception("could not close crashed %s", job.name, extra=log)
        return False
    _review_crashes.pop(job.row_id, None)
    return True


# ---------- 클립: 대본(Claude)·영상(ffmpeg) (docs/tasks/clips.md) ----------
# 상태 칸이 대기열이다: script_queued → scripting → ready / render_queued → rendering → done.
# Claude 로그인·한도 오류(ClaudeError)는 AIAuthError·AIQuotaError가 아니라서 대기열 전체를 쉬게 하지 않고 그 클립만 실패로 닫는다.

_CLIP_CLAIM = {models.CLIP_SCRIPT_QUEUED: models.CLIP_SCRIPTING, models.CLIP_RENDER_QUEUED: models.CLIP_RENDERING}


def _claim_next_clip() -> tuple[int, str] | None:
    """가장 오래된 대기 클립을 '하는 중'으로 바꾸고 (id, 새 상태)를 돌려준다."""
    with SessionLocal() as session:
        clip = session.scalars(
            select(models.Clip)
            .where(models.Clip.status.in_(list(_CLIP_CLAIM)))
            .order_by(models.Clip.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if clip is None:
            return None
        clip.status = _CLIP_CLAIM[clip.status]
        session.commit()
        return clip.id, clip.status


def _recover_clips(session) -> None:
    for running, queued in ((models.CLIP_SCRIPTING, models.CLIP_SCRIPT_QUEUED), (models.CLIP_RENDERING, models.CLIP_RENDER_QUEUED)):
        result = session.execute(update(models.Clip).where(models.Clip.status == running).values(status=queued))
        if result.rowcount:
            logger.info("requeued %d interrupted clip(s)", result.rowcount)
    result = session.execute(update(models.ClipMedia).where(models.ClipMedia.status == models.MEDIA_CONVERTING)
                             .values(status=models.MEDIA_QUEUED))
    if result.rowcount:
        logger.info("requeued %d interrupted clip media", result.rowcount)
    result = session.execute(update(models.Clip).where(models.Clip.voice_status == "working").values(voice_status="queued"))
    if result.rowcount:
        logger.info("requeued %d interrupted clip voice(s)", result.rowcount)


class _ClipJob(_AIJob):
    running = ""

    def __init__(self, clip_id: int):
        super().__init__(clip_id, f"clip-{clip_id}")

    def locked(self, session, log: dict) -> models.Clip | None:
        clip = session.get(models.Clip, self.row_id, with_for_update=True, populate_existing=True)
        if clip is None or clip.status != self.running:
            logger.info("clip changed while working, result dropped", extra=log)
            self.dropped()
            return None
        return clip

    def dropped(self) -> None:
        """결과를 버릴 때 치울 것(영상 임시 파일)."""

    def _post(self, session, clip: models.Clip) -> models.Post | None:
        post = session.get(models.Post, clip.post_id) if clip.post_id else None
        if post is None:
            self.failure = AIError("글이 지워져서 만들 수 없어요.")
        elif not post.photos:
            self.failure = AIError("글에 사진이 없어 클립을 만들 수 없어요.")
        return post


class _ClipScriptJob(_ClipJob):
    name = "clip script"
    stage = "clip_script"
    started_message = "clip script started"
    running = models.CLIP_SCRIPTING

    def prepare(self, session) -> bool:
        from app.clips import script

        clip = session.get(models.Clip, self.row_id)
        if clip is None:
            return False
        self.heartbeat = (None, f"클립 {clip.id} 대본 쓰는 중")
        post = self._post(session, clip)
        plan_request = (clip.plan or {}).get("request")  # 다시 만들기 요청(고른 기획 또는 피할 목록)
        self.request = (script.request_for(post, clip.style, plan_request, clip.media)
                        if post is not None and post.photos else None)
        return True

    def call(self):
        from app.clips import script

        return script.write_script(self.request)

    def requeue(self, clip: models.Clip, failure: Exception) -> None:
        clip.status = models.CLIP_SCRIPT_QUEUED
        clip.error = str(failure)

    def fail(self, clip: models.Clip, failure: Exception) -> None:
        message = _unexpected(failure)
        if clip.plan and "request" in clip.plan:  # 실패하면 지금 기획은 두고 요청만 지운다
            clip.plan = {key: value for key, value in clip.plan.items() if key != "request"}
        if clip.scenes:
            clip.status = models.CLIP_READY  # 다시 만들기가 실패해도 지금 장면 표는 남긴다
            clip.error = f"대본을 다시 만들지 못했어요. 지금 장면 표는 그대로예요. {message}"
        else:
            clip.status = models.CLIP_FAILED
            clip.error = f"대본을 만들지 못했어요. {message}"

    def save(self, session, clip: models.Clip, result) -> None:
        clip.scenes = result.scenes
        clip.caption = result.caption
        clip.hashtags = result.hashtags
        clip.plan = result.plan
        if result.headline:  # 정보형·쇼츠는 위 제목을 새로 받는다(빠졌거나 기본 스타일이면 지금 값을 둔다)
            clip.headline = result.headline
        # 7단계 '추가 3': 대본만 쓰고 끝낸다. 영상은 편집·목소리 뒤 사용자가 [영상 만들기]를 누를 때만 만든다
        clip.status = models.CLIP_READY  # 예전 영상이 있으면 새 대본보다 예전 것(영상 탭에 다시 만들기)
        clip.error = ""


class _ClipRenderJob(_ClipJob):
    name = "clip render"
    stage = "clip_render"
    started_message = "clip render started"
    running = models.CLIP_RENDERING

    def __init__(self, clip_id: int):
        super().__init__(clip_id)
        self.memory = 580
        self.output = None
        self.workdir = None
        self.final = self.final_capcut = None  # save가 정한 이번 영상
        self.sound = models.CLIP_SOUND_MUSIC
        self.scenes: list = []
        self.voice = None
        self.timing = None

    def prepare(self, session) -> bool:
        from pathlib import Path

        from app.clips import api as clip_api
        from app.clips.render import SceneInput

        clip = session.get(models.Clip, self.row_id)
        if clip is None:
            return False
        self.heartbeat = (None, f"클립 {clip.id} 영상 만드는 중")
        post = self._post(session, clip)
        folder = clip_api.clip_dir(clip.id)
        stamp = int(time.time() * 1000)
        self.output = folder / f"clip-{stamp}.mp4.part"
        self.capcut = folder / f"capcut-{stamp}.mp4.part"
        self.workdir = folder / f"work-{stamp}"
        self.scenes: list = []
        self.music = None
        self.look = None
        if self.failure is not None:
            return True
        root = Path(settings.upload_dir)
        by_position = {photo.position: photo for photo in post.photos}
        media = {item.id: item for item in clip.media}
        self.sound = clip.sound or models.CLIP_SOUND_MUSIC
        try:
            for scene in clip.scenes or []:
                media_id = scene.get("media")
                if media_id is not None:  # 직접 찍은 소재(5단계)
                    item = media.get(media_id)
                    if item is None or item.status != models.MEDIA_READY or not item.filename:
                        raise AIError("장면의 영상·사진이 없거나 아직 바꾸는 중이에요. 장면 표를 확인한 뒤 다시 만들어 주세요.")
                    video = item.kind == models.MEDIA_VIDEO
                    self.scenes.append(SceneInput(
                        photo=root / item.filename, text=str(scene.get("text") or ""), seconds=float(scene["seconds"]),
                        video=video, start=float(scene.get("start") or 0) if video else 0.0,
                        duration=float(item.seconds or 0), audio=bool(item.has_audio),
                        tall=render_is_tall(item.width, item.height),
                    ))
                    continue
                photo = by_position.get(int(scene.get("photo") or 0))
                if photo is None:
                    raise AIError(f"장면의 사진 {scene.get('photo')}번이 글에 없어요. 장면 표를 고친 뒤 다시 만들어 주세요.")
                # 얼굴 가리기를 켠 사진은 가린 사진(앱의 다른 곳과 같은 사진)
                path = images.display_path(photo, root)
                self.scenes.append(SceneInput(photo=path, text=str(scene.get("text") or ""), seconds=float(scene["seconds"])))
            if not self.scenes:
                raise AIError("장면이 없어 영상을 만들 수 없어요.")
            if clip.voice_status == "ready" and clip.voice_file and (root / clip.voice_file).is_file():
                # 목소리에 맞춰 장면 길이·자막 덩어리 시간을 정한다(6단계 추가 4)
                import dataclasses

                from app.clips import voice

                self.voice = root / clip.voice_file
                self.timing = voice.align([s.text for s in self.scenes], clip.voice_words, float(clip.voice_seconds or 0))
                self.scenes = [dataclasses.replace(s, seconds=max(seconds, 0.2), chunks=tuple(chunks))
                               for s, seconds, chunks in zip(self.scenes, self.timing.seconds, self.timing.chunks)]
            from app.clips import script

            from app.clips import effects

            self.look = effects.with_effects(script.look_for(post, clip.style, clip.headline),
                                             effects.resolve(clip.effects, clip.style or models.CLIP_STYLE_BASIC))
            if clip.music is not None and clip.music.owner_id == clip.owner_id:
                self.music = root / clip.music.filename
                if not self.music.is_file():
                    raise AIError("고른 음악 파일이 없어요. 다른 음악을 고르거나 '음악 없음'으로 다시 만들어 주세요.")
        except Exception as exc:
            self.failure = exc
        session.commit()  # display_path가 모자이크를 새로 만들었으면 찾은 얼굴 수를 남긴다
        return True

    def call(self):
        from app.clips import render

        self.output.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = render.render(self.scenes, self.music, self.output, self.workdir, self.look, self.sound, self.voice)
            if self.look is not None and self.look.style == models.CLIP_STYLE_STORY:
                # 해설형은 CapCut용(장면 자막 없는 영상, 카드 글자는 남김)도 같이 만든다(docs/tasks/clips.md 'CapCut용 받기')
                import dataclasses
                import shutil

                shutil.rmtree(self.workdir, ignore_errors=True)
                plain = render.render(self.scenes, self.music, self.capcut, self.workdir,
                                      dataclasses.replace(self.look, captions=False), self.sound, self.voice)
                result.elapsed += plain.elapsed
                result.peak_mb = max(result.peak_mb, plain.peak_mb)
            return result
        except render.RenderError as exc:
            raise AIError(str(exc)) from exc
        finally:
            import shutil

            shutil.rmtree(self.workdir, ignore_errors=True)

    def dropped(self) -> None:
        if self.output is not None:
            self.output.unlink(missing_ok=True)
        if getattr(self, "capcut", None) is not None:
            self.capcut.unlink(missing_ok=True)

    def requeue(self, clip: models.Clip, failure: Exception) -> None:
        clip.status = models.CLIP_RENDER_QUEUED
        clip.error = str(failure)

    def fail(self, clip: models.Clip, failure: Exception) -> None:
        self.dropped()
        clip.status = models.CLIP_READY
        clip.error = f"영상을 만들지 못했어요. {_unexpected(failure)}"

    def save(self, session, clip: models.Clip, result) -> None:
        import os

        final = self.output.with_suffix("")  # clip-<시각>.mp4
        os.replace(self.output, final)
        capcut = self.capcut.with_suffix("") if self.capcut.is_file() else None
        if capcut is not None:
            os.replace(self.capcut, capcut)
        self.final, self.final_capcut = final, capcut
        from app.clips.api import CLIPS_DIR

        clip.video_path = f"{CLIPS_DIR}/{clip.id}/{final.name}"
        clip.video_seconds = result.seconds
        clip.video_bytes = result.bytes
        clip.rendered_at = datetime.now(timezone.utc)
        clip.status = models.CLIP_DONE
        clip.error = ""

    def committed(self) -> None:
        # 클립마다 마지막 영상 하나만 남긴다(CapCut용은 해설형만). 확정 전에 지우면 저장이 끊겼을 때 예전 영상까지 잃는다
        for pattern, keep in (("clip-*.mp4", self.final), ("capcut-*.mp4", self.final_capcut)):
            for old in self.final.parent.glob(pattern):
                if old != keep:
                    try:
                        old.unlink(missing_ok=True)
                    except OSError:  # 저장은 끝났다: 다음에 완성될 때 치운다
                        logger.warning("old clip video not removed", exc_info=True, extra=self.log)

    def finished_message(self, seconds: float, result) -> str:
        style = self.look.style if self.look is not None else "basic"
        voice = "none" if self.timing is None else f"{'approx' if self.timing.approx else 'aligned'} {self.timing.matched:.2f}"
        return (f"clip render finished in {seconds:.0f}s (style {style}, sound {self.sound}, voice {voice}, "
                f"{sum(1 for s in self.scenes if s.video)} video scene(s), {result.seconds:.1f}s video, "
                f"{result.bytes // 1024}KB, ffmpeg peak {result.peak_mb:.0f}MB)")


def render_is_tall(width: int, height: int) -> bool:
    from app.clips.render import is_tall

    return is_tall(width, height)


# 직접 찍은 영상 바꾸기(5단계, app/clips/media.py): queued → converting → ready(실패면 failed). 원본은 끝나면 지운다

def _claim_next_media() -> int | None:
    with SessionLocal() as session:
        item = session.scalars(
            select(models.ClipMedia).where(models.ClipMedia.status == models.MEDIA_QUEUED)
            .order_by(models.ClipMedia.id).limit(1).with_for_update(skip_locked=True)
        ).first()
        if item is None:
            return None
        item.status = models.MEDIA_CONVERTING
        session.commit()
        return item.id


class _ClipMediaJob(_AIJob):
    name = "clip media"
    stage = "clip_media"
    started_message = "clip media convert started"

    def __init__(self, media_id: int):
        super().__init__(media_id, f"clip-media-{media_id}")
        self.memory = 580
        self.source = self.output = self.thumb = None

    def prepare(self, session) -> bool:
        from pathlib import Path

        item = session.get(models.ClipMedia, self.row_id)
        if item is None:
            return False
        self.log["job_id"] = f"clip-{item.clip_id}"
        self.heartbeat = (None, f"클립 {item.clip_id} 영상 바꾸는 중")
        root = Path(settings.upload_dir)
        stem = Path(item.source or f"m{item.id}").stem.replace("src-", "")
        self.source = root / item.source if item.source else None
        self.output = root / f"clips/{item.clip_id}/media/{stem}.mp4"
        self.thumb = root / f"clips/{item.clip_id}/media/{stem}.thumb.jpg"
        self.relative = (f"clips/{item.clip_id}/media/{stem}.mp4", f"clips/{item.clip_id}/media/{stem}.thumb.jpg")
        if self.source is None or not self.source.is_file():
            self.failure = AIError("올린 영상 파일이 없어요. 지우고 다시 올려 주세요.")
        return True

    def call(self):
        from app.clips import media

        try:
            return media.convert(self.source, self.output, self.thumb, settings.clip_render_timeout_seconds)
        except media.ConvertError as exc:
            raise AIError(str(exc)) from exc
        finally:
            if self.source is not None:
                self.source.unlink(missing_ok=True)  # 끝나면(실패해도) 원본을 지운다(위치 정보가 든 원본을 남기지 않게)

    def locked(self, session, log: dict):
        item = session.get(models.ClipMedia, self.row_id, with_for_update=True, populate_existing=True)
        if item is None or item.status != models.MEDIA_CONVERTING:
            logger.info("clip media removed while converting, result dropped", extra=log)
            self._drop()
            return None
        return item

    def _drop(self) -> None:
        for path in (self.output, self.thumb):
            if path is not None:
                path.unlink(missing_ok=True)

    def requeue(self, item, failure: Exception) -> None:
        item.status = models.MEDIA_QUEUED

    def fail(self, item, failure: Exception) -> None:
        self._drop()
        item.status = models.MEDIA_FAILED
        item.source = ""
        item.error = f"영상을 바꾸지 못했어요. {_unexpected(failure)}"

    def save(self, session, item, result) -> None:
        item.filename = self.relative[0]
        item.thumb = self.relative[1] if self.thumb.is_file() else ""
        item.source = ""
        item.seconds = result.seconds
        item.width, item.height = result.width, result.height
        item.has_audio = result.has_audio
        item.status = models.MEDIA_READY
        item.error = ""

    def finished_message(self, seconds: float, result) -> str:
        src = result.source
        origin = f"src {src.width}x{src.height} {src.fps:g}fps {src.codec or '?'} → " if src else ""
        return (f"clip media converted in {seconds:.0f}s ({result.seconds:.1f}s, {origin}{result.width}x{result.height}, "
                f"hdr {'yes' if result.hdr else 'no'}, ffmpeg peak {result.peak_mb:.0f}MB)")


# 목소리(6단계 추가 4, app/clips/voice.py): voice_status queued → working → ready(실패면 failed)

def _claim_next_voice() -> int | None:
    with SessionLocal() as session:
        clip = session.scalars(
            select(models.Clip).where(models.Clip.voice_status == "queued")
            .order_by(models.Clip.id).limit(1).with_for_update(skip_locked=True)
        ).first()
        if clip is None:
            return None
        clip.voice_status = "working"
        session.commit()
        return clip.id


class _ClipVoiceJob(_AIJob):
    name = "clip voice"
    stage = "clip_voice"
    started_message = "clip voice started"

    def __init__(self, clip_id: int):
        super().__init__(clip_id, f"clip-{clip_id}")
        self.memory = 420
        self.source = self.output = None
        self.source_rel = ""

    def prepare(self, session) -> bool:
        from pathlib import Path

        from app.clips import voice

        clip = session.get(models.Clip, self.row_id)
        if clip is None:
            return False
        self.heartbeat = (None, f"클립 {clip.id} 목소리 맞추는 중")
        root = Path(settings.upload_dir)
        self.source_rel = clip.voice_source
        self.source = root / clip.voice_source if clip.voice_source else None
        # 다시 올린 것이면 새 파일 이름은 확정될 때까지 원본 옆에 있다(voice_name은 앞 목소리 것)
        self.new_name = voice.pending_name(root, self.source_rel)
        self.relative = f"{voice.voice_dir(clip.id)}/voice-{int(time.time() * 1000)}.m4a"
        self.output = root / self.relative
        if self.source is None or not self.source.is_file():
            self.failure = AIError("올린 목소리 파일이 없어요. 다시 올려 주세요.")
        return True

    def call(self):
        from app.clips import voice

        try:
            return voice.process(self.source, self.output, settings.clip_voice_timeout_seconds)
        except voice.VoiceError as exc:
            raise AIError(str(exc)) from exc
        finally:
            self.source.unlink(missing_ok=True)  # 원본은 지운다(소리만 남김)
            voice.name_file(self.source).unlink(missing_ok=True)

    def locked(self, session, log: dict):
        clip = session.get(models.Clip, self.row_id, with_for_update=True, populate_existing=True)
        if clip is None or clip.voice_status != "working" or clip.voice_source != self.source_rel:
            logger.info("clip voice changed while working, result dropped", extra=log)
            if self.output is not None and (clip is None or clip.voice_file != self.relative):
                self.output.unlink(missing_ok=True)
            return None
        return clip

    def requeue(self, clip, failure: Exception) -> None:
        clip.voice_status = "queued"

    def fail(self, clip, failure: Exception) -> None:
        from pathlib import Path

        from app.clips import voice

        if self.output is not None:
            self.output.unlink(missing_ok=True)
        clip.voice_source = ""
        if clip.voice_file and (Path(settings.upload_dir) / clip.voice_file).is_file():
            clip.voice_status = "ready"  # 앞 목소리의 이름·길이·낱말 시간은 손대지 않았다
            clip.voice_error = f"{voice.KEPT_OLD}: {_unexpected(failure)}"
        else:
            clip.voice_status = "failed"
            clip.voice_error = f"목소리를 쓰지 못했어요. {_unexpected(failure)}"

    def save(self, session, clip, result) -> None:
        self.old = clip.voice_file
        clip.voice_name = self.new_name or clip.voice_name
        clip.voice_file = self.relative
        clip.voice_source = ""
        clip.voice_seconds = result.seconds
        clip.voice_words = result.words
        clip.voice_error = result.note
        clip.voice_status = "ready"
        if clip.status == models.CLIP_DONE:  # 7단계: 영상을 바로 다시 만들지 않는다. 만든 영상은 목소리 전 것(예전 영상)
            clip.status = models.CLIP_READY
        self.result = result

    def committed(self) -> None:
        from pathlib import Path

        if self.old and self.old != self.relative:  # 확정 전에 지우면 저장이 끊겼을 때 앞 목소리를 잃는다
            try:
                (Path(settings.upload_dir) / self.old).unlink(missing_ok=True)
            except OSError:
                logger.warning("old clip voice not removed", exc_info=True, extra=self.log)

    def finished_message(self, seconds: float, result) -> str:
        words = len(result.words) if result.words is not None else "none"
        return (f"clip voice finished in {seconds:.0f}s ({result.seconds:.1f}s voice, model {result.model}, "
                f"{words} words, extract {result.elapsed_extract:.1f}s, recognize {result.elapsed_recognize:.1f}s, "
                f"recognize peak {result.peak_mb:.0f}MB)")


def process_clip() -> bool:
    """올린 영상 바꾸기·목소리 맞추기를 먼저, 그다음 대기 클립 하나의 대본이나 영상을 만든다. 없으면 False."""
    media_id = _claim_next_media()
    if media_id is not None:
        return _run_guarded(_ClipMediaJob(media_id))
    voice_id = _claim_next_voice()
    if voice_id is not None:
        return _run_guarded(_ClipVoiceJob(voice_id))
    claimed = _claim_next_clip()
    if claimed is None:
        return False
    clip_id, status = claimed
    job = _ClipScriptJob(clip_id) if status == models.CLIP_SCRIPTING else _ClipRenderJob(clip_id)
    return _run_guarded(job)


# ---------- 숏폼: 주제·조사·대본·검증·그림·목소리·영상 (docs/tasks/shortform-design.md 3-4·3-6) ----------
# 상태 칸이 대기열이다(app/shortform/states.py). 줄의 맨 끝이고 한 번에 한 걸음만 한다(그림은 한 장씩).
# 걸음별 읽기·호출·쓰기는 app/shortform/jobs.py의 Step이 맡고, 순서·쉬기·결과 버리기는 _run_ai_job 그대로.

def _recover_shortforms(session) -> None:
    from app.shortform import jobs as shortform_jobs, narration

    shortform_jobs.recover(session)
    narration.recover(session)


class _ShortformJob(_AIJob):
    name = "shortform"
    stage = "shortform"
    started_message = "shortform step started"

    def __init__(self, shortform_id: int, running: str):
        from app.shortform import jobs as shortform_jobs

        super().__init__(shortform_id, f"shortform-{shortform_id}")
        self.running = running
        self.step = shortform_jobs.STEPS[running]
        self.memory = self.step.memory
        self.log["stage"] = f"shortform_{self.step.name}"
        self.data = None
        self.result = None
        self.uncharged = None  # 바로 적지 못한 돈 든 결과(charge 실패)

    def prepare(self, session) -> bool:
        from app.shortform import jobs as shortform_jobs, states as shortform_states

        sf = session.get(models.Shortform, self.row_id)
        if sf is None or sf.status != self.running:
            return False
        self.heartbeat = (None, f"숏폼 {sf.id} {shortform_states.label(self.running)}")
        try:
            self.data = self.step.prepare(session, sf)
        except shortform_jobs.StepRefused as exc:
            self.failure = exc
        return True

    def call(self):
        from app.shortform import jobs as shortform_jobs

        self.result = self.step.call(self.data)
        paid = self.step.paid(self.data, self.result)
        if paid is not None:
            # 돈 든 호출은 바로 따로 적는다(#84): 그사이 되돌리기·그만두기·지우기로 결과를 버리거나 저장하다 터져도 남게.
            # 적다가 터지면 로그만 남기고 결과는 그대로 쓴다(save에서 다시 적지는 않는다)
            try:
                shortform_jobs.charge(self.row_id, getattr(self.data, "owner_id", None), paid)
            except Exception:
                logger.exception("shortform usage not recorded, will record on save", extra=self.log)
                self.uncharged = paid  # 저장할 때 같은 트랜잭션에서 적는다(돈 기록을 잃지 않게)
        return self.result

    def locked(self, session, log: dict) -> models.Shortform | None:
        sf = session.get(models.Shortform, self.row_id, with_for_update=True, populate_existing=True)
        if sf is None or sf.status != self.running:
            logger.info("shortform changed while working, result dropped", extra=log)
            try:
                self.step.discard(self.data, self.result)  # 버린 결과의 파일(만든 영상 등)을 지운다
            except Exception:
                logger.exception("shortform dropped result not cleaned", extra=log)
            return None
        return sf

    def requeue(self, sf: models.Shortform, failure: Exception) -> None:
        from sqlalchemy.orm import object_session

        self.step.requeue(object_session(sf), sf, self.data, failure)

    def fail(self, sf: models.Shortform, failure: Exception) -> None:
        from sqlalchemy.orm import object_session

        self.step.fail(object_session(sf), sf, self.data, failure, _unexpected(failure))

    def save(self, session, sf: models.Shortform, result) -> None:
        from app.shortform import budget as shortform_budget

        if self.uncharged is not None:
            paid = self.uncharged
            shortform_budget.record(session, owner_id=sf.owner_id, ref_id=sf.id, provider=paid.provider, model=paid.model,
                                    unit=paid.unit, quantity=paid.quantity, cost_usd=paid.cost_usd)
            sf.cost_usd = round((sf.cost_usd or 0.0) + paid.cost_usd, 6)
        self.step.save(session, sf, self.data, result)


def process_narration() -> bool:
    """뮤즈가 돌려준 숏폼 목소리(목소리 먼저, #122) 하나를 검사한다. 없으면 False. 숏폼 상태와 상관없이 돈다
    (숏폼 걸음보다 먼저라 그림을 여러 장 그리는 동안에도 밀리지 않는다)."""
    from app.shortform import narration

    request_id = narration.claim_next()
    if request_id is None:
        return False
    from app.shortform import jobs as shortform_jobs

    with _Heartbeat(None, "숏폼 뮤즈 목소리 검사 중"), turns.room(shortform_jobs.VoiceStep.memory):
        narration.check_request(request_id)
    return True


def process_motion() -> bool:
    """숏폼 움직임(이슈 #128): 걸음 정리 + Claude에게 한 묶음(레시피 쓰기·시험 그림 보기). 물은 것이 없으면 False.
    그리기는 노트북 프로그램이 하므로 여기서 기다리지 않는다. 여기서 난 오류로 다른 줄을 멈추지 않는다."""
    from app.shortform import motion

    try:
        return motion.process_next(beat=lambda message: _Heartbeat(None, message))
    except Exception:
        logger.exception("shortform motion step failed", extra={"stage": "shortform_motion"})
        return False


def process_shortform() -> bool:
    """대기 숏폼 하나의 한 걸음을 처리한다. 없으면 False."""
    from app.shortform import jobs as shortform_jobs

    claimed = shortform_jobs.claim_next()
    if claimed is None:
        return False
    return _run_guarded(_ShortformJob(*claimed))


def process_final_check() -> bool:
    """이미 저장한 숏폼 영상의 완성본 검수(이슈 #145). 다른 일이 없을 때만 하고, 여기서 난 오류로 다른 줄을 멈추지 않는다."""
    from app.shortform import final_review

    try:
        return final_review.process_next(beat=lambda message: _Heartbeat(None, message))
    except Exception:
        logger.exception("shortform final check failed", extra={"stage": "shortform_final_check"})
        return False


# ---------- 숏폼이 Claude에게 겹쳐 물을 때의 본 줄(이슈 #193, app/shortform/side.py) ----------

def _side_step(claimed: tuple[int, str], on_pause) -> Exception | None:
    """옆 줄에서 숏폼 걸음 하나. AI 호출의 실패를 돌려준다(성공이면 None)."""
    job = _ShortformJob(*claimed)
    job.on_pause = on_pause
    _run_guarded(job)
    return job.outcome


def new_side(limit: int, **options):
    from app.shortform import side

    return side.Side(limit, beat=lambda message: _Heartbeat(None, message), run_step=_side_step, **options)


def process_beside(side) -> bool:
    """본 줄이 할 것 하나: 숏폼이 아닌 일(차례 그대로) → 뮤즈 목소리 검사 → 목소리 맞추기 → 영상 묶기. 없으면 False."""
    global _on_pause

    wanted = side.wanted_pause(_rested)
    if wanted:
        _pause(*wanted)
        return True
    _on_pause = side.want_pause  # turns.HEAVY를 쥔 채 쉬면 묶기가 그동안 멈추고 배포도 기다린다: 놓은 뒤 다음 차례에 쉰다
    try:
        return _beside(side)
    finally:
        _on_pause = None


def _beside(side) -> bool:
    from app.shortform import jobs as shortform_jobs

    with side.first():
        if process_first():
            return True
    with turns.HEAVY:
        if process_narration():
            return True
        claimed = shortform_jobs.claim_next(only=(models.SF_VOICE_QUEUED,))
        if claimed:
            return _run_guarded(_ShortformJob(*claimed))
    claimed = None if side.rendering else shortform_jobs.claim_next(only=(models.SF_RENDER_QUEUED,))
    if claimed:
        side.start_render(lambda: _side_step(claimed, side.want_pause))
    return bool(claimed)


def finish_collection_draft(draft: CollectionDraft, request: CollectionRequest) -> CollectionDraft:
    """어떤 제공자가 돌려주든 계약 형식과 글자 수를 한 번 더 맞춘다."""
    raw = {"cards": draft.cards, "caption": draft.caption, "hashtags": draft.hashtags}
    return finish_collection(raw, request)


def _codex_login_renewed() -> None:
    from app.ai.codex import report_login

    report_login(True, "관리자가 앱 화면에서 Codex에 다시 로그인했어요.")


def main() -> None:
    setup_logging(settings.log_level)
    init_db()
    recover_interrupted()
    # 앱 화면에서 Codex 다시 로그인(기기 코드). 글쓰기·쉬는 시간과 따로 돈다
    codex_login.LoginRunner(on_success=_codex_login_renewed).start()
    # 유튜브 올리기(#226). 사용자가 누른 것만 보내고, 글·영상 만드는 줄을 막지 않게 따로 돈다
    social_logs.install()
    UploadRunner().start()
    side = new_side(settings.shortform_asks).start() if settings.shortform_asks > 1 else None
    logger.info("worker started (provider=%s, shortform asks=%d)", settings.ai_provider, settings.shortform_asks)
    last_idle_beat = float("-inf")
    while True:
        try:
            _send_due_reminders()
            if process_one() if side is None else process_beside(side):
                last_idle_beat = float("-inf")  # 일을 마치면 다음 빈 차례에 바로 '대기 중'을 기록한다
                continue
            if time.monotonic() - last_idle_beat >= BEAT_SECONDS:
                # 할 일이 없는데 '작성 중'으로 남은 것은 갇힌 것이다(워커는 1개): 저장 순간 DB가 끊겨 실패로도
                # 못 닫은 경우. 시작할 때처럼 대기열로 돌려 다시 한다
                if side is None or not side.when_quiet(recover_interrupted):
                    recover_interrupted(shortforms=side is None)
                _Heartbeat.rest(models.WORKER_IDLE)
                last_idle_beat = time.monotonic()
            time.sleep(POLL_SECONDS)
        except Exception:
            # DB 일시 장애 등. 잠시 쉬고 계속한다.
            logger.exception("worker loop error")
            time.sleep(POLL_SECONDS * 5)


if __name__ == "__main__":
    main()
