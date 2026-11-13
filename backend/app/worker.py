"""백그라운드 워커: 대기 중인 글을 하나씩 꺼내 AI 초안을 만든다.

별도 큐 서버 없이 posts 테이블의 status 를 대기열로 쓴다.
"""

import logging
import time
from pathlib import Path

from sqlalchemy import select, update

from app import models
from app.ai import AIError, Memo, StoreInfo, get_provider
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
            store=StoreInfo(post.store_name, post.store_address, post.store_phone, post.store_hours),
        )
        photo_paths = [Path(settings.upload_dir) / photo.filename for photo in post.photos]
        style_samples = list(session.scalars(select(models.StyleSample.body).order_by(models.StyleSample.id)))
        try:
            draft = get_provider().generate(memo, photo_paths, style_samples)
        except AIError as exc:
            post.status = models.FAILED
            post.error = str(exc)
            session.commit()
            logger.error("generation failed: %s", exc, extra=log)
            return True
        except Exception as exc:
            post.status = models.FAILED
            post.error = f"예상하지 못한 오류: {exc}"
            session.commit()
            logger.exception("generation crashed", extra=log)
            return True

        post.title = draft.title
        post.body = _with_all_photo_markers(draft.body, len(post.photos))
        post.tags = draft.tags
        for photo, caption in zip(post.photos, draft.captions):
            photo.caption = caption
        post.status = models.DRAFT
        post.error = ""
        session.commit()

    logger.info("generation finished in %.0fs", time.monotonic() - started, extra=log)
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
