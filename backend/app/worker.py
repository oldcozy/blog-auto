"""백그라운드 워커: 대기 중인 글을 하나씩 꺼내 AI 초안을 만든다.

별도 큐 서버 없이 posts 테이블의 status 를 대기열로 쓴다.
"""

import logging
import time
from pathlib import Path

from sqlalchemy import func, select, update

from app import models
from app.ai import AIError, Draft, Memo, Ratings, Revision, StoreInfo, get_provider
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.logging_config import setup_logging

POLL_SECONDS = 3

settings = get_settings()
logger = logging.getLogger("worker")


def recover_interrupted() -> None:
    """워커가 작성 도중 죽었던 글을 다시 대기열로 돌린다. (워커는 1개만 실행한다)"""
    with SessionLocal() as session:
        result = session.execute(
            update(models.Post).where(models.Post.status == models.GENERATING).values(status=models.QUEUED)
        )
        session.commit()
        if result.rowcount:
            logger.info("requeued %d interrupted post(s)", result.rowcount)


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


REFERENCE_TITLE_MAX = 200  # posts.reference_title 길이


def _pick_reference(session, decor_style: str, current_title: str, log: dict) -> models.ReferenceStyle | None:
    """컨셉이 참고 블로그(ref:<id> / ref:auto)면 쓸 참고 글을 고른다. 없으면 None(기본 꾸미기로 씀).

    ref:auto에서 current_title(수정 요청 때 지금 초안이 따른 참고 글)이 주어지면 같은 글을 다시 쓴다.
    """
    if not decor_style.startswith("ref:"):
        return None
    ref = None
    if decor_style == models.REF_AUTO:
        if current_title:
            ref = session.scalars(
                select(models.ReferenceStyle).where(models.ReferenceStyle.title == current_title).limit(1)
            ).first()
        if ref is None:
            # 글마다 다른 참고 글을 써서 글들이 비슷해지지 않게 한다
            ref = session.scalars(select(models.ReferenceStyle).order_by(func.random()).limit(1)).first()
    else:
        ref = session.get(models.ReferenceStyle, int(decor_style.split(":", 1)[1]))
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


def process_one() -> bool:
    """대기 글 하나를 처리한다. 처리할 글이 없으면 False."""
    post_id = _claim_next()
    if post_id is None:
        return False

    log = {"job_id": post_id, "stage": "generate"}
    logger.info("generation started", extra=log)
    started = time.monotonic()

    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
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
        )
        ref = _pick_reference(session, post.decor_style, post.reference_title if post.revision_instruction else "", log)
        memo.reference_skeleton = ref.skeleton if ref else ""
        photo_paths = [Path(settings.upload_dir) / photo.filename for photo in post.photos]
        style_samples = list(session.scalars(select(models.StyleSample.body).order_by(models.StyleSample.id)))
        revision = (
            Revision(
                instruction=post.revision_instruction,
                current=Draft(post.title, post.body, list(post.tags or []), [p.caption for p in post.photos]),
                target=post.revision_target,
            )
            if post.revision_instruction
            else None
        )
        if revision:
            log["stage"] = "revise"
        try:
            provider = get_provider()
            if revision:
                draft = provider.revise(memo, photo_paths, style_samples, revision)
            else:
                draft = provider.generate(memo, photo_paths, style_samples)
        except Exception as exc:
            message = str(exc) if isinstance(exc, AIError) else f"예상하지 못한 오류: {exc}"
            if revision:
                # 수정 요청이 실패하면 지금 초안은 그대로 두고 오류만 알린다
                _finish_revision(post, models.DRAFT, f"수정 요청을 처리하지 못했습니다: {message}")
            else:
                post.status = models.FAILED
                post.error = message
            session.commit()
            if isinstance(exc, AIError):
                logger.error("%s failed: %s", log["stage"], exc, extra=log)
            else:
                logger.exception("%s crashed", log["stage"], extra=log)
            return True

        if revision and not revision.whole:
            replacement = draft.body.strip()
            if revision.target not in post.body or not replacement:
                _finish_revision(post, models.DRAFT, "고칠 부분을 본문에서 찾지 못해 반영하지 못했습니다. 다시 요청해 주세요.")
                session.commit()
                logger.error("revision target missing", extra=log)
                return True
            post.body = _with_all_photo_markers(post.body.replace(revision.target, replacement, 1), len(post.photos))
        else:
            post.title = draft.title
            post.body = _with_all_photo_markers(draft.body, len(post.photos))
            post.reference_title = (ref.title if ref else "")[:REFERENCE_TITLE_MAX]
            post.tags = draft.tags
            if len(draft.captions) == len(post.photos):
                for photo, caption in zip(post.photos, draft.captions):
                    photo.caption = caption
        _finish_revision(post, models.DRAFT, "")
        session.commit()

    logger.info("%s finished in %.0fs", log["stage"], time.monotonic() - started, extra=log)
    return True


def main() -> None:
    setup_logging(settings.log_level)
    init_db()
    recover_interrupted()
    logger.info("worker started (provider=%s)", settings.ai_provider)
    while True:
        try:
            if not process_one():
                time.sleep(POLL_SECONDS)
        except Exception:
            # DB 일시 장애 등. 잠시 쉬고 계속한다.
            logger.exception("worker loop error")
            time.sleep(POLL_SECONDS * 5)


if __name__ == "__main__":
    main()
