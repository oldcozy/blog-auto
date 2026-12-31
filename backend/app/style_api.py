"""말투 샘플(코드 이름은 style sample)·참고 블로그 API."""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, references
from app.ai.base import plain_body
from app.auth import current_user
from app.db import get_session
from app.posts_api import OTHERS_READ_ONLY
from app.routes_common import logger
from app.schemas import PostStyleSampleOut, ReferenceIn, ReferenceOut, StyleSampleIn, StyleSampleOut
from app.trials.post_link import SPONSOR_NOTICE_KEY, TRIAL_NOTICE_KEY


MAX_STYLE_SAMPLES = 5
MIN_STYLE_SAMPLE_CHARS = 100
STYLE_SAMPLES_FULL = f"말투 샘플은 {MAX_STYLE_SAMPLES}편까지예요. 하나를 빼면 넣을 수 있어요."


router = APIRouter(prefix="/api")

# trials/post_link.py의 notice_for_post가 글 끝에 붙이는 줄 그대로만. 사용자가 적거나 고친 문장은 남긴다
_APP_NOTICE = re.compile(
    rf"> 이 글은 (?:(?:무신사 )?체험단으로 {TRIAL_NOTICE_KEY} 직접 사용해 보고|{SPONSOR_NOTICE_KEY}) 솔직하게 작성한 후기입니다\."
)


@router.get("/style-samples", response_model=list[StyleSampleOut])
def list_style_samples(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[models.StyleSample]:
    return list(session.scalars(
        select(models.StyleSample).where(models.StyleSample.owner_id == user.id).order_by(models.StyleSample.id)
    ))


@router.post("/style-samples", status_code=201, response_model=StyleSampleOut)
def create_style_sample(sample: StyleSampleIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.StyleSample:
    """사용자가 직접 쓴 글을 말투 샘플로 저장한다. 이후 만드는 초안부터 반영된다."""
    if len(sample.body) < MIN_STYLE_SAMPLE_CHARS:
        raise HTTPException(400, f"말투를 알 수 있도록 {MIN_STYLE_SAMPLE_CHARS}자 이상 넣어 주세요")
    if _samples_full(session, user):
        raise HTTPException(400, STYLE_SAMPLES_FULL)
    row = models.StyleSample(owner_id=user.id, title=sample.title, body=sample.body)
    session.add(row)
    session.commit()
    return row


@router.delete("/style-samples/{sample_id}", status_code=204)
def delete_style_sample(sample_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    row = session.get(models.StyleSample, sample_id)
    if row is None or row.owner_id != user.id:
        raise HTTPException(404, "말투 샘플을 찾을 수 없습니다")
    session.delete(row)
    session.commit()


def _samples_full(session: Session, user: models.User) -> bool:
    ids = session.scalars(select(models.StyleSample.id).where(models.StyleSample.owner_id == user.id)).all()
    return len(ids) >= MAX_STYLE_SAMPLES


def _own_post(post_id: int, session: Session, user: models.User, *, lock: bool = False) -> models.Post:
    post = session.get(models.Post, post_id, with_for_update=lock)
    if post is None:
        raise HTTPException(404, "글을 찾을 수 없습니다")
    if post.owner_id != user.id:
        raise HTTPException(403, OTHERS_READ_ONLY)
    return post


def _sample_text(post: models.Post) -> str:
    """저장된 글에서 서식·사진·가게 정보 표시와 앱이 붙인 제공 안내를 뺀 글자 전부. 문단 사이에는 빈 줄 하나를 남긴다."""
    lines = (raw.strip() for raw in (post.body or "").splitlines())
    paragraphs = "\n".join(line for line in lines if not _APP_NOTICE.fullmatch(line)).split("\n\n")
    plain = (plain_body(part, len(part)) for part in paragraphs)  # 기본 limit은 카드뉴스용이라 글 길이를 준다
    return "\n\n".join(part for part in plain if part)


def _post_sample_state(session: Session, user: models.User, post: models.Post) -> PostStyleSampleOut:
    """넣었는지는 내 샘플 가운데 내용이 같은 것이 있는지로 안다(따로 적어 두지 않음)."""
    text = _sample_text(post)
    body = post.body or ""
    # 빈 줄과 제공 안내를 함께 넣던 때(2026-12-31, PR #242)의 샘플도 넣은 것으로 본다
    sample_id = session.scalars(select(models.StyleSample.id).where(
        models.StyleSample.owner_id == user.id, models.StyleSample.body.in_([text, plain_body(body, len(body))])
    ).order_by(models.StyleSample.id)).first()
    blocked = ""
    if sample_id is None:
        if len(text) < MIN_STYLE_SAMPLE_CHARS:
            blocked = "short"
        elif _samples_full(session, user):
            blocked = "full"
    return PostStyleSampleOut(sample_id=sample_id, blocked=blocked)


@router.get("/style-samples/post/{post_id}", response_model=PostStyleSampleOut)
def get_post_style_sample(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> PostStyleSampleOut:
    return _post_sample_state(session, user, _own_post(post_id, session, user))


@router.post("/style-samples/post/{post_id}", response_model=PostStyleSampleOut)
def add_post_style_sample(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> PostStyleSampleOut:
    """네이버에 올린 내 글을 말투 샘플로 넣는다. 이미 넣었으면 그대로 둔다. 빼기는 DELETE /style-samples/{id}."""
    # 글 행을 잠가 같은 글을 동시에 두 번 눌러도 하나만 생기게 한다
    post = _own_post(post_id, session, user, lock=True)
    if post.status != models.PUBLISHED:
        raise HTTPException(409, "네이버에 올린 글만 말투 샘플에 넣을 수 있어요.")
    state = _post_sample_state(session, user, post)
    if state.sample_id is not None:
        return state
    if state.blocked == "short":
        raise HTTPException(400, f"글이 짧아서 넣을 수 없어요. 글자가 {MIN_STYLE_SAMPLE_CHARS}자 이상이어야 해요.")
    if state.blocked == "full":
        raise HTTPException(400, STYLE_SAMPLES_FULL)
    row = models.StyleSample(owner_id=user.id, title=(post.title or "")[:200], body=_sample_text(post))
    session.add(row)
    session.commit()
    return PostStyleSampleOut(sample_id=row.id, blocked="")


MAX_REFERENCES = 10


@router.get("/references", response_model=list[ReferenceOut])
def list_references(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[models.ReferenceStyle]:
    return list(session.scalars(
        select(models.ReferenceStyle).where(models.ReferenceStyle.owner_id == user.id).order_by(models.ReferenceStyle.id)
    ))


@router.post("/references", status_code=201, response_model=ReferenceOut)
def create_reference(data: ReferenceIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.ReferenceStyle:
    """공개 네이버 블로그 글을 읽어 구성 뼈대만 저장한다(문장은 저장하지 않음)."""
    count = len(session.scalars(
        select(models.ReferenceStyle.id).where(models.ReferenceStyle.owner_id == user.id)
    ).all())
    if count >= MAX_REFERENCES:
        raise HTTPException(400, f"참고 블로그는 {MAX_REFERENCES}개까지 등록할 수 있습니다")
    try:
        ref = references.fetch(data.url)
    except references.ReferenceError_ as exc:
        raise HTTPException(400, str(exc))
    if len(ref.url) > 300:  # reference_styles.url 길이
        raise HTTPException(400, "글 주소가 너무 깁니다. 다른 글 주소를 넣어 주세요")
    if session.scalars(select(models.ReferenceStyle).where(
        models.ReferenceStyle.owner_id == user.id, models.ReferenceStyle.url == ref.url
    )).first():
        raise HTTPException(409, "이미 등록한 글입니다")
    item = models.ReferenceStyle(owner_id=user.id, url=ref.url, title=ref.title[:200], skeleton=ref.skeleton)
    session.add(item)
    session.commit()
    logger.info("reference added", extra={"stage": "reference"})
    return item


@router.delete("/references/{reference_id}", status_code=204)
def delete_reference(reference_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    item = session.get(models.ReferenceStyle, reference_id)
    if item is None or item.owner_id != user.id:
        raise HTTPException(404, "참고 블로그를 찾을 수 없습니다")
    session.delete(item)
    session.commit()
