"""체험단과 블로그 글의 연결(docs/tasks/trials-after.md). 블로그 쪽(posts_api, worker)은 이 함수들만 부른다.

체험단 상태 흐름의 일부다: 글을 올림 완료로 표시하면 연결된 체험단이 '글 씀'(TRIAL_POSTED)이 된다.
체험단 상태·post_id·source의 뜻이 바뀌면 블로그 파일이 아니라 여기를 고친다.
"""
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import models

TRIAL_NOTICE_KEY = "제품을 무상으로 제공받아"  # 이미 들어 있는지 볼 때 쓰는 문구
SPONSOR_NOTICE_KEY = "업체로부터 무상으로 제공받아"  # 체험단이 아닌 협찬 글의 문구(음식·서비스도 있어 '제품을'을 뺀다)


def trial_for_upload(session: Session, trial_id: str | None, owner_id: int) -> models.Trial | None:
    """업로드 때 연결할 체험단을 잠가 읽는다. 내 체험단만: 없거나 남의 것이면 404. 비어 있으면 None."""
    if trial_id is None or not trial_id.strip():
        return None
    if not trial_id.strip().isdigit():
        raise HTTPException(422, "체험단 번호가 올바르지 않습니다")
    trial = session.get(models.Trial, int(trial_id.strip()), with_for_update=True)
    if trial is None or trial.owner_id != owner_id:
        raise HTTPException(404, "체험단을 찾지 못했어요")
    return trial


def link_post(trial: models.Trial | None, post: models.Post) -> None:
    """체험단에 새 글을 연결한다(post.id가 있어야 한다). 체험단 글의 결제는 늘 협찬으로 저장한다(화면도 칸을 잠근다)."""
    if trial is not None:
        trial.post_id = post.id
        post.payment = models.PAYMENT_SPONSORED


def is_trial_post(session: Session, post_id: int) -> bool:
    return _linked_trial(session, post_id) is not None


def on_post_published(session: Session, post: models.Post) -> None:
    """글을 올림 완료로 표시하면 연결된 체험단은 글 씀(posted)으로."""
    session.execute(
        update(models.Trial)
        .where(models.Trial.post_id == post.id, models.Trial.owner_id == post.owner_id,
               models.Trial.status != models.TRIAL_POSTED)
        .values(status=models.TRIAL_POSTED)
        .execution_options(synchronize_session=False)
    )


def on_post_deleted(session: Session, post_id: int) -> None:
    """글을 지우면 연결된 체험단에서 글을 뗀다(SQLite는 외래 키 SET NULL을 강제하지 않는다). 체험단 상태는 그대로."""
    session.execute(
        update(models.Trial).where(models.Trial.post_id == post_id).values(post_id=None)
        .execution_options(synchronize_session=False)
    )


def _linked_trial(session: Session, post_id: int) -> models.Trial | None:
    return session.scalars(select(models.Trial).where(models.Trial.post_id == post_id)).first()


def payment_for_post(session: Session, post_id: int) -> str:
    """지시문에 넣을 결제 값. 체험단과 연결된 글은 고른 값과 상관없이 협찬이다('내돈내산'과 제공 문구가 한 글에 나오지 않게)."""
    if _linked_trial(session, post_id) is not None:
        return models.PAYMENT_SPONSORED
    return session.scalar(select(models.Post.payment).where(models.Post.id == post_id)) or ""


def notice_for_post(session: Session, post_id: int, body: str, previous: str | None = None) -> str:
    """체험단과 연결된 글이면 본문 끝에 제품 제공 문구를 붙인다(이미 있으면 그대로). 사용자 결정 2026-11-16.

    체험단 연결은 없지만 메모의 결제를 '협찬'으로 고른 글도 같은 자리·모양으로 붙인다(2026-12-27, 이슈 #157).
    previous는 수정 요청 전의 본문이다. 협찬 문구를 사용자가 직접 고쳤거나(원고료 등) 뺐으면 다시 붙이지 않는다.
    """
    if TRIAL_NOTICE_KEY in body:
        return body
    trial = _linked_trial(session, post_id)
    if trial is not None:
        where = "무신사 체험단" if trial.source == models.TRIAL_SOURCE_MUSINSA else "체험단"
        notice = f"> 이 글은 {where}으로 {TRIAL_NOTICE_KEY} 직접 사용해 보고 솔직하게 작성한 후기입니다."
    elif payment_for_post(session, post_id) == models.PAYMENT_SPONSORED:
        if SPONSOR_NOTICE_KEY in body or (previous is not None and SPONSOR_NOTICE_KEY not in previous):
            return body
        notice = f"> 이 글은 {SPONSOR_NOTICE_KEY} 솔직하게 작성한 후기입니다."
    else:
        return body
    return "\n\n".join([body.rstrip(), "---", notice])
