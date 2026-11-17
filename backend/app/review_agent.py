"""상품 후기 등록 작업(연결기용, docs/tasks/product-reviews.md '체험단 담당').

사용자가 [이대로 등록]한 후기(status=approved)를 PC 연결기(scripts/trial_agent.py)가 맡아, 작업 주인의 Aside 프로필로
쇼핑몰(지금은 쿠팡)에 등록하고 결과를 보고한다. 사용자 쪽 API(/api/reviews)는 블로그 담당의 app/reviews.py.

- 인증은 체험단 연결기와 같은 토큰(TRIAL_AGENT_TOKEN). 연결기가 연결돼 있어야(heartbeat) 작업을 준다.
- Aside는 한 대: 다른 Aside 작업(체험단 신청·고르기·결과 확인, 다른 후기)이 실행 중이거나 신청이 기다리면 주지 않는다.
- 주인에게 Aside 프로필이 없으면 실행하지 않고 실패로 닫는다(다른 사람 쇼핑몰 계정으로 등록되는 사고 방지).
- 등록 완료를 확인하지 못하면 needs_review로 두고 다시 맡기지 않는다(중복 등록 방지).
"""

import hmac
import logging
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from app import images, models
from app.db import get_session
from app.trials.executions import IN_AGENT, NO_PROFILE, authenticate_agent, online, owner_profile
from app.trials.executions import now
from app.trials.schemas import _utc

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/reviews/agent", tags=["review-agent"])

PLATFORMS = ("coupang",)  # 연결기가 등록할 줄 아는 쇼핑몰. 무신사는 2단계(그때까지 approved로 기다림)
# 연결기의 aside 시간 제한은 10분(+30초). 그보다 넉넉히 지나도 결과가 없으면 등록 여부를 모르는 것으로 둔다
STALE_SECONDS = 20 * 60
STALE_MESSAGE = "등록됐는지 확인하지 못했어요(PC 실행기 응답 없음). 쇼핑몰에서 직접 확인해 주세요. 앱이 다시 등록하지 않아요"
UNKNOWN_MESSAGE = "등록됐는지 확인하지 못했어요. 쇼핑몰의 내 리뷰에서 직접 확인해 주세요. 앱이 다시 등록하지 않아요"


def photo_path(review_id: int, photo_id: int) -> str:
    return f"/api/reviews/agent/{review_id}/photos/{photo_id}"


def expire_stale(session: Session) -> None:
    """연결기가 맡은 뒤 오래 결과가 없는 등록은 needs_review로(다시 맡기지 않는다)."""
    limit = now() - timedelta(seconds=STALE_SECONDS)
    changed = False
    for review in session.scalars(select(models.ProductReview).where(models.ProductReview.status == "posting")):
        if review.claimed_at is None or _utc(review.claimed_at) < limit:
            review.status, review.error = "needs_review", STALE_MESSAGE
            logger.warning("review post timed out", extra={"job_id": f"review-{review.id}", "stage": "review_stale"})
            changed = True
    if changed:
        session.commit()


def posting_clause():
    """다른 Aside 작업이 지켜야 할 조건: 후기 등록이 실행 중."""
    return exists().where(models.ProductReview.status == "posting")


def waiting_clause():
    """결과 확인이 양보할 조건: 연결기가 맡을 수 있는 등록 대기 후기(작업 순서: 신청 → 후기 → 고르기 → 결과 확인)."""
    return exists().where(models.ProductReview.status == "approved", models.ProductReview.platform.in_(PLATFORMS))


def busy_clause():
    """Aside 한 대: 다른 작업이 실행 중이거나 먼저 할 신청이 기다리면 후기 등록을 주지 않는다."""
    return (posting_clause()
            | exists().where(models.TrialExecution.status.in_((*IN_AGENT, "queued")))
            | exists().where(models.TrialPick.status == "running")
            | exists().where(models.TrialCheck.status == "running"))


def job_data(review: models.ProductReview) -> dict:
    """연결기에 넘기는 후기 내용(지시가 아닌 데이터). 사진은 토큰으로 내려받는 주소만."""
    return {
        "id": review.id, "platform": review.platform, "kind": review.kind,
        "product_url": review.product_url or "", "product_name": review.product_name or "",
        "option_text": review.option_text or "", "rating": review.rating,
        "answers": review.answers if isinstance(review.answers, dict) else {},
        "final_text": review.final_text or "", "title": review.title or "",
        "photos": [{"id": p.id, "url": photo_path(review.id, p.id)} for p in review.photos],
    }


def owned_review(session: Session, review_id: int, claim_token: str) -> models.ProductReview:
    review = session.get(models.ProductReview, review_id, with_for_update=True)
    if review is None:
        raise HTTPException(404, "후기를 찾지 못했어요")
    if not review.claim_token or not claim_token or not hmac.compare_digest(review.claim_token, claim_token):
        raise HTTPException(409, "이 실행기가 맡은 후기가 아니에요")
    return review


@router.post("/claim", dependencies=[Depends(authenticate_agent)])
def claim(session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    busy = busy_clause()
    while True:
        if session.scalar(select(busy)):
            return {"review": None}
        review = session.scalars(select(models.ProductReview).where(
            models.ProductReview.status == "approved", models.ProductReview.platform.in_(PLATFORMS),
        ).order_by(models.ProductReview.updated_at, models.ProductReview.id)).first()
        if review is None:
            return {"review": None}
        profile = owner_profile(session, review.owner_id)
        if profile:
            break
        # 주인에게 Aside 프로필이 없으면 실행하지 않는다. 다음 후기로
        review.status, review.error = "failed", "등록하지 못했어요: " + NO_PROFILE
        session.commit()
        logger.warning("review post without aside profile", extra={"job_id": f"review-{review.id}", "stage": "review_claim"})
    token = secrets.token_hex(32)
    # 조건부 UPDATE로 두 실행기가 같은 후기를 맡지 못하게 한다
    changed = session.execute(update(models.ProductReview).where(
        models.ProductReview.id == review.id, models.ProductReview.status == "approved", ~busy,
    ).values(status="posting", claim_token=token, claimed_at=now(), updated_at=now(), error="", aside_session="",
             post_detail="").execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"review": None}
    session.refresh(review)
    logger.info("review post claimed", extra={"job_id": f"review-{review.id}", "stage": "review_claim"})
    return {"review": job_data(review), "claim_token": token, "aside_profile": profile}


@router.get("/{review_id}/photos/{photo_id}", dependencies=[Depends(authenticate_agent)])
def photo(review_id: int, photo_id: int, x_claim_token: str = Header(default=""),
          session: Session = Depends(get_session)):
    """맡은 후기(posting)의 사진만 내려준다. 얼굴 가리기를 켠 사진은 가린 파일."""
    review = owned_review(session, review_id, x_claim_token)
    if review.status != "posting":
        raise HTTPException(409, "등록 중인 후기가 아니에요")
    item = session.get(models.ProductReviewPhoto, photo_id)
    if item is None or item.review_id != review.id:
        raise HTTPException(404, "사진을 찾지 못했어요")
    path = images.display_path(item)
    if not path.is_file():
        raise HTTPException(404, "사진 파일이 없어요")
    return FileResponse(path)


class OwnedInput(BaseModel):
    claim_token: str = Field(min_length=1, max_length=64)
    session_id: str = Field(default="", max_length=80)


class ResultInput(OwnedInput):
    status: Literal["posted", "blocked", "not_found", "unknown"]
    evidence: str = Field(default="", max_length=500)
    product_name: str = Field(default="", max_length=300)
    note: str = Field(default="", max_length=1000)


class FailInput(OwnedInput):
    message: str = Field(default="", max_length=2000)
    # Aside를 이미 실행했으면 등록됐을 수도 있으니 실패가 아니라 needs_review로 둔다
    started: bool = False


def _detail(*parts: str) -> str:
    return " · ".join(p.strip() for p in parts if p and p.strip())[:2000]


@router.post("/{review_id}/result", dependencies=[Depends(authenticate_agent)])
def result(review_id: int, data: ResultInput, session: Session = Depends(get_session)) -> dict:
    review = owned_review(session, review_id, data.claim_token)
    if review.status != "posting":  # 응답이 유실돼 같은 결과를 다시 보낸 경우: 바꾸지 않는다
        return {"accepted": False, "status": review.status}
    review.aside_session = data.session_id
    session_tail = f"Aside 세션 {data.session_id}" if data.session_id else ""
    if data.status == "posted":
        review.status, review.error, review.posted_at = "posted", "", now()
        if not (review.product_name or "").strip() and data.product_name.strip():
            review.product_name = data.product_name.strip()[:300]
        review.post_detail = _detail(data.evidence, data.note, session_tail)
    elif data.status == "unknown":
        review.status, review.error = "needs_review", UNKNOWN_MESSAGE
        review.post_detail = _detail(data.evidence, data.note, session_tail)
    else:
        reason = ("쇼핑몰 화면에서 멈췄어요(로그인·보안 확인 등)" if data.status == "blocked"
                  else "리뷰를 쓸 수 있는 상품에서 찾지 못했어요")
        review.status, review.error = "failed", _detail(reason, data.note)
        review.post_detail = _detail(data.evidence, session_tail)
    session.commit()
    logger.info("review post result", extra={"job_id": f"review-{review.id}", "stage": "review_result",
                                              "result": data.status})
    return {"accepted": True, "status": review.status}


@router.post("/{review_id}/fail", dependencies=[Depends(authenticate_agent)])
def fail(review_id: int, data: FailInput, session: Session = Depends(get_session)) -> dict:
    review = owned_review(session, review_id, data.claim_token)
    if review.status != "posting":
        return {"accepted": False, "status": review.status}
    review.aside_session = data.session_id
    message = data.message.strip() or "PC 실행기 오류"
    if data.started:
        review.status, review.error = "needs_review", UNKNOWN_MESSAGE
        review.post_detail = _detail(message, f"Aside 세션 {data.session_id}" if data.session_id else "")
    else:
        review.status, review.error = "failed", "등록하지 못했어요: " + message[:1800]
    session.commit()
    logger.warning("review post failed", extra={"job_id": f"review-{review.id}", "stage": "review_fail",
                                                "started": data.started})
    return {"accepted": True, "status": review.status}
