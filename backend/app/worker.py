"""백그라운드 워커: 대기 중인 글을 하나씩 꺼내 AI 초안을 만든다. 대기 글이 없으면 대기 모음의 카드 문구를 만든다.

별도 큐 서버 없이 posts, collections 테이블의 status 를 대기열로 쓴다.
"""

import logging
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone

from sqlalchemy import func, select, update

from app import images, logins, models, worker_state
from app.ai import (
    AIAuthError,
    AIError,
    AIQuotaError,
    CollectionDraft,
    CollectionRequest,
    CollectionStore,
    Draft,
    Memo,
    Ratings,
    Revision,
    StoreInfo,
    get_provider,
)
from app.ai import codex_login
from app.ai.base import finish_collection, fix_title, plain_body, strip_hashtag_marker
from app.cards import short_area
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.insta_brand import BRAND_HASHTAGS_MAX, CAPTION_LIMIT, apply_brand, get_brand  # noqa: F401 (worker.apply_brand 이름 유지)
from app.logging_config import setup_logging

POLL_SECONDS = 3
# 워커 상태 기록 간격. worker_state.ALIVE_SECONDS(30초)보다 충분히 짧아야 한다
BEAT_SECONDS = 10
# 로그인 만료, 사용 한도 초과 때 대기열을 쉬는 시간(초). 테스트에서 줄일 수 있게 모듈 값으로 둔다
AUTH_PAUSE_SECONDS = 60
QUOTA_PAUSE_SECONDS = 300
QUOTA_PAUSE_MAX_SECONDS = 8 * 24 * 3600  # 한도가 풀리는 시각을 잘못 읽어도 이보다 오래 쉬지 않는다

settings = get_settings()
logger = logging.getLogger("worker")


def recover_interrupted() -> None:
    """워커가 작성 도중 죽었던 글과 모음을 다시 대기열로 돌린다. (워커는 1개만 실행한다)"""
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



TRIAL_NOTICE_KEY = "제품을 무상으로 제공받아"  # 이미 들어 있는지 볼 때 쓰는 문구


def _with_trial_notice(session, post: models.Post, body: str) -> str:
    """체험단과 연결된 글이면 본문 끝에 제품 제공 문구를 붙인다(이미 있으면 그대로). 사용자 결정 2026-11-16."""
    trial = session.scalars(select(models.Trial).where(models.Trial.post_id == post.id)).first()
    if trial is None or TRIAL_NOTICE_KEY in body:
        return body
    where = "무신사 체험단" if trial.source == models.TRIAL_SOURCE_MUSINSA else "체험단"
    notice = f"> 이 글은 {where}으로 {TRIAL_NOTICE_KEY} 직접 사용해 보고 솔직하게 작성한 후기입니다."
    return "\n\n".join([body.rstrip(), "---", notice])

REFERENCE_TITLE_MAX = 200  # posts.reference_title 길이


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


def _friendly(exc: Exception) -> str:
    """화면에 보일 오류 문구. AIError는 이미 쉬운 문구로 만들어져 있다."""
    if isinstance(exc, AIError):
        return str(exc)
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
    """긴 AI 호출 동안 별도 스레드에서 주기적으로 '작성 중'을 기록해 워커가 살아 있는 것으로 보이게 한다."""

    def __init__(self, post_id: int | None, message: str = ""):
        self.post_id = post_id
        self.message = message
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="heartbeat", daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(BEAT_SECONDS):
            worker_state.beat(models.WORKER_WORKING, self.message, post_id=self.post_id)

    def __enter__(self) -> "_Heartbeat":
        worker_state.beat(models.WORKER_WORKING, self.message, post_id=self.post_id)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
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


def _pause(seconds: float, message: str) -> None:
    """대기열을 잠시 멈춘다. 기다리는 동안에도 상태를 기록해 화면에 '일시 정지'로 보이게 한다.

    관리자가 앱 화면에서 Codex에 다시 로그인하면(codex_login.LOGIN_DONE) 바로 깨어나 이어 간다.
    """
    deadline = time.monotonic() + seconds
    codex_login.LOGIN_DONE.clear()
    while True:
        worker_state.beat(models.WORKER_PAUSED, message)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        if codex_login.LOGIN_DONE.wait(min(BEAT_SECONDS, remaining)):
            codex_login.LOGIN_DONE.clear()
            logger.info("pause ended early: codex login renewed", extra={"stage": "codex_login"})
            return


def process_post() -> bool:
    """대기 글 하나를 처리한다. 처리할 글이 없으면 False."""
    post_id = _claim_next()
    if post_id is None:
        return False
    try:
        return _write_post(post_id)
    except Exception as exc:
        # 준비·저장 단계의 예상 못 한 오류(얼굴 가릴 사진의 원본이 없음, 저장 순간 DB 끊김 등).
        # AI 호출 오류는 _write_post 안에서 처리한다. 여기서 안 잡으면 글이 '작성 중'에 갇힌다(리팩토링 점검 1절 4번)
        _close_crashed_post(post_id, exc)
        return True


def _close_crashed_post(post_id: int, exc: Exception) -> None:
    log = {"job_id": post_id, "stage": "generate"}
    logger.error("post job crashed", exc_info=exc, extra=log)
    try:
        with SessionLocal() as session:
            post = _still_generating(session, post_id, log)
            if post is None:
                return
            message = _friendly(exc)
            if post.revision_instruction:
                _finish_revision(post, models.DRAFT, f"수정 요청을 처리하지 못했습니다: {message}")
            elif post.body.strip():
                _finish_revision(post, models.DRAFT, f"다시 쓰기를 하지 못했습니다: {message}")
            else:
                post.status = models.FAILED
                post.error = message
            session.commit()
    except Exception:
        # DB가 끊겨 실패로도 못 닫았다: 빈 차례의 recover_interrupted가 대기열로 돌린다
        logger.exception("could not close crashed post", extra=log)


def _write_post(post_id: int) -> bool:
    log = {"job_id": post_id, "stage": "generate"}
    logger.info("generation started", extra=log)
    started = time.monotonic()

    # 1) 필요한 값만 읽고 세션을 닫는다. 긴 AI 호출 동안 트랜잭션을 열어 두지 않고,
    #    호출 뒤에는 글을 새로 읽어 그사이 취소·삭제됐는지 확인한다.
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        if post is None:
            return True
        memo = Memo(
            place=post.place,
            impression=post.impression,
            highlights=post.highlights,
            direction=post.direction,
            photo_notes=[photo.note for photo in post.photos],
            decor_style=post.decor_style,
            store=StoreInfo(
                post.store_name, post.store_address, post.store_phone, post.store_hours,
                post.store_transit, post.store_parking,
            ),
            ratings=Ratings(post.rating_taste, post.rating_value, post.rating_mood, post.rating_access),
            extra_request=post.extra_request or "",
        )
        ref = _pick_reference(
            session, post.decor_style, post.reference_title if post.revision_instruction else "", log, post.owner_id
        )
        memo.reference_skeleton = ref.skeleton if ref else ""
        ref_title = (ref.title if ref else "")[:REFERENCE_TITLE_MAX]
        # 얼굴 모자이크를 켠 사진은 모자이크 파일을 보낸다(앱의 다른 곳과 같은 사진)
        photo_paths = [images.display_path(photo) for photo in post.photos]
        # 문체 샘플은 글 주인의 것만(계정별)
        style_samples = list(session.scalars(
            select(models.StyleSample.body)
            .where(models.StyleSample.owner_id == post.owner_id)
            .order_by(models.StyleSample.id)
        ))
        revision = (
            Revision(
                instruction=post.revision_instruction,
                current=Draft(post.title, post.body, list(post.tags or []), [p.caption for p in post.photos]),
                target=post.revision_target,
            )
            if post.revision_instruction
            else None
        )
        # display_path가 모자이크를 새로 만들었으면 찾은 얼굴 수(faces_found)를 남긴다
        session.commit()
    if revision:
        log["stage"] = "revise"

    # 2) AI 호출
    draft: Draft | None = None
    failure: Exception | None = None
    with _Heartbeat(post_id):
        try:
            provider = get_provider()
            if revision:
                draft = provider.revise(memo, photo_paths, style_samples, revision)
            else:
                draft = provider.generate(memo, photo_paths, style_samples)
        except Exception as exc:
            failure = exc

    # 3) 결과 쓰기
    pause: tuple[float, str] | None = None
    with SessionLocal() as session:
        post = _still_generating(session, post_id, log)
        if post is None:
            return True
        if isinstance(failure, (AIAuthError, AIQuotaError)):
            # 글 탓이 아니므로 실패로 만들지 않는다. 요청 내용(수정 요청 등)은 그대로 둔 채 대기열로 돌리고 쉰다.
            post.status = models.QUEUED
            post.error = str(failure)
            wait = _pause_seconds(failure)
            pause = (wait, str(failure))
            logger.warning("%s paused for %ss: %s", log["stage"], wait, type(failure).__name__, extra=log)
        elif failure is not None:
            message = _friendly(failure)
            if revision:
                # 수정 요청이 실패하면 지금 초안은 그대로 두고 오류만 알린다
                _finish_revision(post, models.DRAFT, f"수정 요청을 처리하지 못했습니다: {message}")
            elif post.body.strip():
                # 메모 고쳐서 다시 쓰기가 실패해도 기존 초안(제목, 본문, 태그)은 남긴다
                _finish_revision(post, models.DRAFT, f"다시 쓰기를 하지 못했습니다: {message}")
            else:
                post.status = models.FAILED
                post.error = message
            if isinstance(failure, AIError):
                logger.error("%s failed: %s", log["stage"], failure, extra=log)
            else:
                logger.error("%s crashed", log["stage"], exc_info=failure, extra=log)
        elif revision and not revision.whole:
            replacement = draft.body.strip()
            if revision.target not in post.body or not replacement:
                _finish_revision(post, models.DRAFT, "고칠 부분을 본문에서 찾지 못해 반영하지 못했습니다. 다시 요청해 주세요.")
                logger.error("revision target missing", extra=log)
            else:
                body = strip_hashtag_marker(post.body.replace(revision.target, strip_hashtag_marker(replacement), 1))
                post.body = _with_trial_notice(session, post, _with_all_photo_markers(body, len(post.photos)))
                _finish_revision(post, models.DRAFT, "")
        else:
            post.title = fix_title(draft.title, memo)
            post.body = _with_trial_notice(session, post, _with_all_photo_markers(strip_hashtag_marker(draft.body), len(post.photos)))
            post.reference_title = ref_title
            post.tags = draft.tags
            if len(draft.captions) == len(post.photos):
                for photo, caption in zip(post.photos, draft.captions):
                    photo.caption = caption
            _finish_revision(post, models.DRAFT, "")
        session.commit()

    if pause:
        _pause(*pause)
    elif failure is None:
        logger.info("%s finished in %.0fs", log["stage"], time.monotonic() - started, extra=log)
    return True


def process_one() -> bool:
    """대기 글을 먼저, 없으면 맞춤법·표현 검토, 첨삭 대기 후기, 그다음 대기 모음을 하나 처리한다. 처리할 것이 없으면 False."""
    return process_post() or process_proofread() or process_review() or process_collection()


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


def process_proofread() -> bool:
    """검토 대기 하나를 처리한다. 없으면 False. 글(status·updated_at)은 바꾸지 않고 제안만 남긴다."""
    from app.ai.proofread import ProofreadRequest

    job_id = _claim_next_proofread()
    if job_id is None:
        return False
    try:
        return _run_proofread(job_id, ProofreadRequest)
    except Exception as exc:
        _close_crashed_proofread(job_id, exc)  # 준비·저장 단계 오류로 '검토 중'에 갇히지 않게
        return True


def _close_crashed_proofread(job_id: int, exc: Exception) -> None:
    log = {"job_id": f"proofread-{job_id}", "stage": "proofread"}
    logger.error("proofread job crashed", exc_info=exc, extra=log)
    try:
        with SessionLocal() as session:
            job = session.get(models.PostProofread, job_id, with_for_update=True, populate_existing=True)
            if job is None or job.status != models.PROOF_RUNNING:
                return
            job.status = models.PROOF_FAILED
            job.error = f"검토하지 못했어요. 글은 그대로예요. 예상하지 못한 오류예요. (원문: {exc})"
            session.commit()
    except Exception:
        logger.exception("could not close crashed proofread", extra=log)


def _run_proofread(job_id: int, ProofreadRequest) -> bool:
    log = {"job_id": f"proofread-{job_id}", "stage": "proofread"}
    logger.info("proofread started", extra=log)
    started = time.monotonic()
    with SessionLocal() as session:
        job = session.get(models.PostProofread, job_id)
        if job is None:
            return True
        post = job.post
        style_samples = list(session.scalars(
            select(models.StyleSample.body)
            .where(models.StyleSample.owner_id == post.owner_id)
            .order_by(models.StyleSample.id)
        ))
        post_id = post.id
        request = ProofreadRequest(title=job.title, body=job.body, place=post.place, style_samples=style_samples)

    failure: Exception | None = None
    suggestions = []
    with _Heartbeat(None, f"글 {post_id} 맞춤법·표현 검토 중"):
        try:
            suggestions = get_provider().proofread(request)
        except Exception as exc:
            failure = exc

    pause: tuple[float, str] | None = None
    with SessionLocal() as session:
        job = session.get(models.PostProofread, job_id, with_for_update=True, populate_existing=True)
        if job is None or job.status != models.PROOF_RUNNING:
            logger.info("proofread removed while running, result dropped", extra=log)
            return True
        if isinstance(failure, (AIAuthError, AIQuotaError)):
            # 글 탓이 아니므로 대기로 돌려 두고 쉰다
            job.status = models.PROOF_QUEUED
            job.error = str(failure)
            wait = _pause_seconds(failure)
            pause = (wait, str(failure))
            logger.warning("proofread paused for %ss: %s", wait, type(failure).__name__, extra=log)
        elif failure is not None:
            message = str(failure) if isinstance(failure, AIError) else f"예상하지 못한 오류예요. (원문: {failure})"
            job.status = models.PROOF_FAILED
            job.error = f"검토하지 못했어요. 글은 그대로예요. {message}"
            if isinstance(failure, AIError):
                logger.error("proofread failed: %s", failure, extra=log)
            else:
                logger.error("proofread crashed", exc_info=failure, extra=log)
        else:
            job.suggestions = [
                {"id": index, "field": s.field, "kind": s.kind, "original": s.original,
                 "suggestion": s.suggestion, "reason": s.reason, "applied": False}
                for index, s in enumerate(suggestions, start=1)
            ]
            job.status = models.PROOF_DONE
            job.error = ""
        session.commit()

    if pause:
        _pause(*pause)
    elif failure is None:
        logger.info("proofread finished in %.0fs (%d suggestions)", time.monotonic() - started, len(suggestions), extra=log)
    return True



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
                rating_taste=post.rating_taste,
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


def process_collection() -> bool:
    """대기 모음 하나의 카드 문구와 캡션을 만든다. 처리할 모음이 없으면 False."""
    collection_id = _claim_next_collection()
    if collection_id is None:
        return False
    try:
        return _write_collection(collection_id)
    except Exception as exc:
        _close_crashed_collection(collection_id, exc)  # 준비·저장 단계 오류로 '작성 중'에 갇히지 않게
        return True


def _close_crashed_collection(collection_id: int, exc: Exception) -> None:
    log = {"job_id": f"collection-{collection_id}", "stage": "collect"}
    logger.error("collection job crashed", exc_info=exc, extra=log)
    try:
        with SessionLocal() as session:
            collection = _collection_still_generating(session, collection_id, log)
            if collection is None:
                return
            message = _friendly(exc)
            if collection.cards:
                collection.status = models.DRAFT
                collection.error = f"문구를 다시 만들지 못했어요: {message}"
            else:
                collection.status = models.FAILED
                collection.error = message
            session.commit()
    except Exception:
        logger.exception("could not close crashed collection", extra=log)


def _write_collection(collection_id: int) -> bool:
    log = {"job_id": f"collection-{collection_id}", "stage": "collect"}
    logger.info("collection started", extra=log)
    started = time.monotonic()
    with SessionLocal() as session:
        collection = session.get(models.Collection, collection_id)
        if collection is None:
            return True
        request = _collection_request(session, collection)

    result: CollectionDraft | None = None
    failure: Exception | None = None
    if not request.stores:
        failure = AIError("모음에 남은 글이 없어요. 글을 다시 골라 새 모음을 만들어 주세요.")
    else:
        with _Heartbeat(None, f"모음 {collection_id} 문구 작성 중"):
            try:
                result = finish_collection_draft(get_provider().collect(request), request)
            except Exception as exc:
                failure = exc

    pause: tuple[float, str] | None = None
    with SessionLocal() as session:
        collection = _collection_still_generating(session, collection_id, log)
        if collection is None:
            return True
        if isinstance(failure, (AIAuthError, AIQuotaError)):
            collection.status = models.QUEUED
            collection.error = str(failure)
            wait = _pause_seconds(failure)
            pause = (wait, str(failure))
            logger.warning("collect paused for %ss: %s", wait, type(failure).__name__, extra=log)
        elif failure is not None:
            message = _friendly(failure)
            if collection.cards:
                # 다시 만들기가 실패해도 지금 문구는 남긴다
                collection.status = models.DRAFT
                collection.error = f"문구를 다시 만들지 못했어요: {message}"
            else:
                collection.status = models.FAILED
                collection.error = message
            if isinstance(failure, AIError):
                logger.error("collect failed: %s", failure, extra=log)
            else:
                logger.error("collect crashed", exc_info=failure, extra=log)
        else:
            caption, hashtags = apply_brand(result.caption, result.hashtags, get_brand(session, collection.owner_id))
            collection.cards = result.cards
            collection.caption = caption
            collection.hashtags = hashtags
            collection.status = models.DRAFT
            collection.error = ""
        session.commit()

    if pause:
        _pause(*pause)
    elif failure is None:
        logger.info("collect finished in %.0fs", time.monotonic() - started, extra=log)
    return True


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


def process_review() -> bool:
    """첨삭 대기 후기 하나를 첨삭한다. 없으면 False. 실패하면 failed + error(초안은 그대로)."""
    from app import reviews as review_api
    from app.ai.reviews import finish_review, is_short, review_length

    review_id = _next_polishing_review()
    if review_id is None:
        return False
    log = {"job_id": f"review-{review_id}", "stage": "polish"}
    logger.info("review polish started", extra=log)
    started = time.monotonic()
    with SessionLocal() as session:
        review = session.get(models.ProductReview, review_id)
        if review is None:
            return True
        request = review_api.polish_request(session, review)
        photo_paths: list = []
        failure: Exception | None = None
        try:
            # 얼굴 가리기를 켠 사진은 모자이크 파일을 보낸다(앱의 다른 곳과 같은 사진)
            photo_paths = [review_api.photo_path(photo) for photo in review.photos]
        except Exception as exc:
            failure = exc

    result = None
    if failure is None:
        with _Heartbeat(None, f"후기 {review_id} 첨삭 중"):
            try:
                provider = get_provider()
                result = finish_review(provider.polish_review(request, photo_paths), request)
                if is_short(result.text, request):
                    # 700자(무신사 체험단은 200자) 미만이면 직전 결과를 보여 주고 한 번만 늘려 달라고 한다. 그래도 짧으면 긴 쪽을 쓴다
                    # (화면이 '초안을 조금 더 적으면 길어져요'를 보여 준다)
                    logger.info("polish too short (%d), retrying once", review_length(result.text, request), extra=log)
                    retry = replace(request, short_result=result.text)
                    longer = finish_review(provider.polish_review(retry, photo_paths), request)
                    if review_length(longer.text, request) > review_length(result.text, request):
                        result = longer
            except Exception as exc:
                failure = exc

    pause: tuple[float, str] | None = None
    with SessionLocal() as session:
        review = session.get(models.ProductReview, review_id, with_for_update=True, populate_existing=True)
        if review is None or review.status != "polishing":
            # 첨삭 중에 지웠거나 취소했으면 결과를 버린다
            logger.info("review changed while polishing, result dropped", extra=log)
            return True
        # 취소 뒤 입력(초안·별점·만족도·팁·상품 정보 등 지시문에 들어가는 것 전부)을 고쳐 다시 요청했으면 지금 결과는
        # 옛 입력으로 만든 것이다. 버리고 polishing으로 둔다 → 다음 차례에 새 입력으로 다시 첨삭한다
        stale = review_api.polish_request(session, review) != request
        if isinstance(failure, (AIAuthError, AIQuotaError)):
            # 후기 탓이 아니므로 첨삭 대기로 둔 채 쉰다
            review.error = str(failure)
            wait = _pause_seconds(failure)
            pause = (wait, str(failure))
            logger.warning("polish paused for %ss: %s", wait, type(failure).__name__, extra=log)
        elif stale:
            logger.info("review input changed while polishing, result dropped and queued again", extra=log)
            return True
        elif failure is not None:
            message = str(failure) if isinstance(failure, AIError) else f"예상하지 못한 오류예요. (원문: {failure})"
            review.status = "failed"
            review.error = f"첨삭하지 못했어요. 초안은 그대로 있어요. {message}"
            if isinstance(failure, AIError):
                logger.error("polish failed: %s", failure, extra=log)
            else:
                logger.error("polish crashed", exc_info=failure, extra=log)
        else:
            review.polished = result.text
            review.final_text = result.text  # 확인 화면에서 고칠 등록용 글의 시작점
            review.title = result.title
            review.status = "polished"
            review.error = ""
        session.commit()

    if pause:
        _pause(*pause)
    elif failure is None:
        logger.info("polish finished in %.0fs", time.monotonic() - started, extra=log)
    return True


def finish_collection_draft(draft: CollectionDraft, request: CollectionRequest) -> CollectionDraft:
    """어떤 제공자가 돌려주든 계약 형식과 글자 수를 한 번 더 맞춘다."""
    raw = {"cards": draft.cards, "caption": draft.caption, "hashtags": draft.hashtags}
    return finish_collection(raw, request)


REMINDER_SECONDS = 600


def _codex_login_renewed() -> None:
    from app.ai.codex import report_login

    report_login(True, "관리자가 앱 화면에서 Codex에 다시 로그인했어요.")


def main() -> None:
    setup_logging(settings.log_level)
    init_db()
    recover_interrupted()
    # 앱 화면에서 Codex 다시 로그인(기기 코드). 글쓰기·쉬는 시간과 따로 돈다
    codex_login.LoginRunner(on_success=_codex_login_renewed).start()
    logger.info("worker started (provider=%s)", settings.ai_provider)
    last_idle_beat = float("-inf")
    last_reminder = float("-inf")
    while True:
        try:
            if time.monotonic() - last_reminder >= REMINDER_SECONDS:
                # 로그인이 풀린 채 하루가 지난 것에 한 번 더 알린다(docs/tasks/login-state.md, 메인 공통)
                last_reminder = time.monotonic()
                with SessionLocal() as session:
                    logins.send_reminders(session)
            if process_one():
                last_idle_beat = float("-inf")  # 일을 마치면 다음 빈 차례에 바로 '대기 중'을 기록한다
                continue
            if time.monotonic() - last_idle_beat >= BEAT_SECONDS:
                # 할 일이 없는데 '작성 중'으로 남은 것은 갇힌 것이다(워커는 1개): 저장 순간 DB가 끊겨 실패로도
                # 못 닫은 경우. 시작할 때처럼 대기열로 돌려 다시 한다
                recover_interrupted()
                worker_state.beat(models.WORKER_IDLE)
                last_idle_beat = time.monotonic()
            time.sleep(POLL_SECONDS)
        except Exception:
            # DB 일시 장애 등. 잠시 쉬고 계속한다.
            logger.exception("worker loop error")
            time.sleep(POLL_SECONDS * 5)


if __name__ == "__main__":
    main()


