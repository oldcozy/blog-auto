"""문체 샘플·참고 블로그 API."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, references
from app.auth import current_user
from app.db import get_session
from app.routes_common import logger
from app.schemas import ReferenceIn, ReferenceOut, StyleSampleIn, StyleSampleOut


MAX_STYLE_SAMPLES = 5
MIN_STYLE_SAMPLE_CHARS = 100


router = APIRouter(prefix="/api")


@router.get("/style-samples", response_model=list[StyleSampleOut])
def list_style_samples(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[models.StyleSample]:
    return list(session.scalars(
        select(models.StyleSample).where(models.StyleSample.owner_id == user.id).order_by(models.StyleSample.id)
    ))


@router.post("/style-samples", status_code=201, response_model=StyleSampleOut)
def create_style_sample(sample: StyleSampleIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.StyleSample:
    """사용자가 직접 쓴 글을 문체 샘플로 저장한다. 이후 만드는 초안부터 반영된다."""
    if len(sample.body) < MIN_STYLE_SAMPLE_CHARS:
        raise HTTPException(400, f"말투를 알 수 있도록 {MIN_STYLE_SAMPLE_CHARS}자 이상 넣어 주세요")
    count = len(session.scalars(select(models.StyleSample.id).where(models.StyleSample.owner_id == user.id)).all())
    if count >= MAX_STYLE_SAMPLES:
        raise HTTPException(400, f"문체 샘플은 {MAX_STYLE_SAMPLES}편까지 저장할 수 있습니다. 하나를 지운 뒤 추가하세요")
    row = models.StyleSample(owner_id=user.id, title=sample.title, body=sample.body)
    session.add(row)
    session.commit()
    return row


@router.delete("/style-samples/{sample_id}", status_code=204)
def delete_style_sample(sample_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    row = session.get(models.StyleSample, sample_id)
    if row is None or row.owner_id != user.id:
        raise HTTPException(404, "문체 샘플을 찾을 수 없습니다")
    session.delete(row)
    session.commit()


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
