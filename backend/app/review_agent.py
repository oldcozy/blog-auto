"""상품 후기 등록 작업(연결기용, docs/tasks/product-reviews.md, 2026-11-17부터 후기 담당).

사용자가 [이대로 등록]한 후기(status=approved)를 PC 연결기(scripts/trial_agent.py)가 맡아, 작업 주인의 Aside 프로필로
쇼핑몰(지금은 쿠팡)에 등록하고 결과를 보고한다. 사용자 쪽 API(/api/reviews)는 블로그 담당의 app/reviews.py.

- 인증은 체험단 연결기와 같은 토큰(TRIAL_AGENT_TOKEN). 연결기가 연결돼 있어야(heartbeat) 작업을 준다.
- Aside는 한 대: 다른 Aside 작업(체험단 신청·고르기·결과 확인, 다른 후기)이 실행 중이거나 신청이 기다리면 주지 않는다.
- 주인에게 Aside 프로필이 없으면 실행하지 않고 실패로 닫는다(다른 사람 쇼핑몰 계정으로 등록되는 사고 방지).
- 등록 완료를 확인하지 못하면 needs_review로 두고 다시 맡기지 않는다(중복 등록 방지).
- 가져오기(review_syncs): 쇼핑몰의 '리뷰 쓸 수 있는 상품' 목록을 Aside가 읽기만 하고, 서버가 새 상품만 todo 후기로 만든다.
  사용자 API /api/reviews/syncs*(sync_router)와 연결기 /api/reviews/agent/syncs/*.
- 다른 구매자 리뷰(peer_reviews, DB 0027): 가져오기 결과를 받은 뒤 아직 안 읽은 쿠팡 후기(todo·draft, 상품 번호를 아는 것)
  최대 5개 상품을 연결기에 알려 주고(peer_targets), 연결기가 상품 페이지의 베스트 리뷰를 읽기만 해서 /syncs/{id}/peers로 보낸다.
  그동안 가져오기는 running(메시지 끝 PEER_READING)이고, 실패·시간 초과여도 목록 결과는 그대로 done으로 닫는다.

main.py 연결: sync_router와 router를 후기 사용자 라우터(/api/reviews/{id})보다 먼저 붙인다.
"""

import hmac
import logging
import re
import secrets
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import images, models
from app.auth import current_user
from app.db import get_session
from app.trials.executions import IN_AGENT, NO_PROFILE, authenticate_agent, online, owner_profile
from app.trials.executions import now
from app.trials.schemas import KST, _utc

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/reviews/agent", tags=["review-agent"])
sync_router = APIRouter(prefix="/api/reviews/syncs", tags=["review-syncs"])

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


def sync_running_clause():
    """다른 Aside 작업이 지켜야 할 조건: 후기 가져오기가 실행 중."""
    return exists().where(models.ReviewSync.status == "running")


def busy_clause():
    """Aside 한 대: 다른 작업이 실행 중이거나 먼저 할 신청이 기다리면 후기 등록을 주지 않는다."""
    return (posting_clause() | sync_running_clause()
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
        "review_url": review.review_url or "",  # 가져온 상품이면 리뷰 작성 화면 주소(연결기가 그 주소로 바로 감)
        # 가져온 상품의 쿠팡 completedOrderVendorItemId(리뷰 작성 버튼의 data-reference)와 배송일. 주소가 없을 때 버튼을 찾는 데 쓴다
        "source_key": review.source_key or "",
        "delivered_at": _utc(review.delivered_at).astimezone(KST).date().isoformat() if review.delivered_at else "",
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
    if not review.review_url:  # 작성 화면에 들어갔으면 그 주소를 남긴다(evidence)
        found_url = COUPANG_REVIEW_URL.search(data.evidence)
        if found_url:
            review.review_url = found_url.group(0)[:1000]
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


# ------------------------------------------------------------ 가져오기: 쇼핑몰의 '리뷰 쓸 수 있는 상품' → todo 후기

SYNC_PLATFORMS = ("coupang",)
SYNC_STALE_SECONDS = 15 * 60  # 연결기 시간 제한 10분(+30초)보다 넉넉히
KNOWN_KEYS_LIMIT = 200
MAX_SYNC_ITEMS = 300
SYNC_KEY = re.compile(r"[0-9]{1,30}")  # 쿠팡 completedOrderVendorItemId
COUPANG_REVIEW_URL = re.compile(r"https://my\.coupang\.com/productreview/register\?[^\s<>\"']{1,900}")
IMAGE_URL = re.compile(r"https://[^\s<>\"']{1,990}")
FINAL_SYNC = ("done", "failed", "cancelled")
# 다른 구매자 리뷰 읽기(첨삭 말투 참고용, 2026-11-17)
PEER_READING = " · 다른 구매자 리뷰 읽는 중"
PEER_TARGETS_MAX = 5  # 한 번에 읽을 상품 수
PEER_REVIEWS_MAX = 5  # 상품당 리뷰 수
PEER_TEXT_MAX = 1000
PEER_STATUSES = ("todo", "draft", "polished")  # 아직 등록 전이라 첨삭에 쓸 수 있는 후기
COUPANG_PRODUCT_ID = re.compile(r"coupang\.com/vp/products/([0-9]{1,20})")
REVIEW_URL_PRODUCT_ID = re.compile(r"[?&]productId=([0-9]{1,20})(?:&|$)")


def sync_output(sync: models.ReviewSync | None) -> dict | None:
    if sync is None:
        return None

    def day(value):
        return _utc(value).isoformat() if value else None
    return {"id": sync.id, "platform": sync.platform, "status": sync.status, "message": sync.message or "",
            "found": sync.found, "added": sync.added, "created_at": day(sync.created_at),
            "started_at": day(sync.started_at), "finished_at": day(sync.finished_at)}


def _finish_sync(sync: models.ReviewSync, status: str, message: str) -> None:
    sync.status, sync.message, sync.active_slot, sync.finished_at = status, message[:2000], None, now()


def in_peer_stage(sync: models.ReviewSync) -> bool:
    """목록 결과는 반영했고 다른 구매자 리뷰를 읽는 중인지."""
    return sync.status == "running" and (sync.message or "").endswith(PEER_READING)


def _finish_peer_stage(sync: models.ReviewSync, tail: str) -> None:
    """다른 구매자 리뷰 단계를 닫는다. 목록 결과는 이미 반영했으므로 실패여도 done."""
    base = (sync.message or "")[: -len(PEER_READING)] if in_peer_stage(sync) else (sync.message or "")
    _finish_sync(sync, "done", base + tail)


def product_id(review: models.ProductReview) -> str:
    """쿠팡 상품 번호(상품 링크 또는 리뷰 작성 화면 주소의 productId). 모르면 빈 값."""
    match = COUPANG_PRODUCT_ID.search(review.product_url or "") or REVIEW_URL_PRODUCT_ID.search(review.review_url or "")
    return match.group(1) if match else ""


def peer_targets(session: Session, owner_id: int | None, platform: str) -> list[dict]:
    """다른 구매자 리뷰를 아직 안 읽은 후기(최근에 바뀐 것부터, 상품 번호를 아는 것만) 최대 PEER_TARGETS_MAX개.
    후기 화면의 [다른 구매자 리뷰 다시 읽기]는 peer_reviews_at을 비우고 updated_at을 바꿔 맨 앞에 온다."""
    if platform != "coupang":
        return []
    rows = session.scalars(select(models.ProductReview).where(
        models.ProductReview.owner_id == owner_id, models.ProductReview.platform == platform,
        models.ProductReview.status.in_(PEER_STATUSES), models.ProductReview.peer_reviews_at.is_(None),
    ).order_by(models.ProductReview.updated_at.desc(), models.ProductReview.id.desc()).limit(100))
    out, seen = [], set()
    for review in rows:
        pid = product_id(review)
        if not pid or pid in seen:
            continue
        seen.add(pid)
        out.append({"review_id": review.id, "product_id": pid, "product_name": review.product_name[:300],
                    "option_text": review.option_text[:300]})
        if len(out) >= PEER_TARGETS_MAX:
            break
    return out


def expire_stale_syncs(session: Session) -> None:
    """맡은 뒤 오래 결과가 없는 가져오기는 실패로(읽기만 하는 작업이라 다시 눌러도 된다)."""
    limit = now() - timedelta(seconds=SYNC_STALE_SECONDS)
    changed = False
    for sync in session.scalars(select(models.ReviewSync).where(models.ReviewSync.status == "running")):
        if sync.started_at is None or _utc(sync.started_at) < limit:
            if in_peer_stage(sync):  # 목록은 이미 반영했다
                _finish_peer_stage(sync, " · 다른 구매자 리뷰는 읽지 못했어요(PC 실행기 응답 없음)")
            else:
                _finish_sync(sync, "failed", "가져오지 못했어요: PC 실행기 응답 없음. 다시 눌러 주세요")
            changed = True
    if changed:
        session.commit()


class SyncStartInput(BaseModel):
    platform: Literal["coupang"] = "coupang"


@sync_router.post("", status_code=201)
def start_sync(data: SyncStartInput | None = None, session: Session = Depends(get_session),
               user: models.User = Depends(current_user)) -> dict:
    expire_stale_syncs(session)
    if not owner_profile(session, user.id):
        raise HTTPException(409, NO_PROFILE)
    active = session.scalars(select(models.ReviewSync).where(
        models.ReviewSync.owner_id == user.id, models.ReviewSync.active_slot == 1)).first()
    if active is not None:
        raise HTTPException(409, "이미 가져오는 중이에요")
    sync = models.ReviewSync(owner_id=user.id, platform=(data or SyncStartInput()).platform, status="queued",
                             active_slot=1, message="PC 실행기가 맡기를 기다려요")
    session.add(sync)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "이미 가져오는 중이에요") from None
    session.refresh(sync)
    return {"sync": sync_output(sync)}


@sync_router.get("/current")
def current_sync(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    expire_stale_syncs(session)
    sync = session.scalars(select(models.ReviewSync).where(models.ReviewSync.owner_id == user.id)
                           .order_by(models.ReviewSync.id.desc())).first()
    return {"sync": sync_output(sync), "connected": online(session),
            "has_aside_profile": bool(owner_profile(session, user.id))}


@sync_router.post("/{sync_id}/cancel")
def cancel_sync(sync_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    sync = session.get(models.ReviewSync, sync_id, with_for_update=True)
    if sync is None or sync.owner_id != user.id:
        raise HTTPException(404, "가져오기 작업을 찾지 못했어요")
    if sync.status not in FINAL_SYNC:
        # 읽기만 하는 작업이라 실행 중이어도 멈춘 것으로 두고, 늦게 온 결과는 반영하지 않는다
        _finish_sync(sync, "cancelled", "가져오기를 멈췄어요")
        session.commit()
    return {"sync": sync_output(sync)}


def known_keys(session: Session, owner_id: int | None, platform: str) -> list[str]:
    rows = session.scalars(select(models.ProductReview.source_key).where(
        models.ProductReview.owner_id == owner_id, models.ProductReview.platform == platform,
        models.ProductReview.source_key.is_not(None),
    ).order_by(models.ProductReview.created_at.desc(), models.ProductReview.id.desc()).limit(KNOWN_KEYS_LIMIT))
    return [k for k in rows if k]


@router.post("/syncs/claim", dependencies=[Depends(authenticate_agent)])
def claim_sync(session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    expire_stale_syncs(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    # 순서: 신청 → 후기 등록 → 가져오기 → 고르기 → 결과 확인. 등록 대기 후기가 있으면 그것 먼저
    busy = busy_clause() | waiting_clause()
    while True:
        if session.scalar(select(busy)):
            return {"sync": None}
        sync = session.scalars(select(models.ReviewSync).where(
            models.ReviewSync.status == "queued", models.ReviewSync.platform.in_(SYNC_PLATFORMS),
        ).order_by(models.ReviewSync.id)).first()
        if sync is None:
            return {"sync": None}
        profile = owner_profile(session, sync.owner_id)
        if profile:
            break
        _finish_sync(sync, "failed", "가져오지 못했어요: " + NO_PROFILE)
        session.commit()
    token = secrets.token_hex(32)
    changed = session.execute(update(models.ReviewSync).where(
        models.ReviewSync.id == sync.id, models.ReviewSync.status == "queued", ~busy,
    ).values(status="running", claim_token=token, started_at=now(), updated_at=now(),
             message="Aside가 리뷰 쓸 수 있는 상품을 읽고 있어요").execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"sync": None}
    session.refresh(sync)
    logger.info("review sync claimed", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_claim"})
    return {"sync": {"id": sync.id, "platform": sync.platform,
                     "known_keys": known_keys(session, sync.owner_id, sync.platform)},
            "claim_token": token, "aside_profile": profile}


def owned_sync(session: Session, sync_id: int, claim_token: str) -> models.ReviewSync:
    sync = session.get(models.ReviewSync, sync_id, with_for_update=True)
    if sync is None:
        raise HTTPException(404, "가져오기 작업을 찾지 못했어요")
    if not sync.claim_token or not claim_token or not hmac.compare_digest(sync.claim_token, claim_token):
        raise HTTPException(409, "이 실행기가 맡은 작업이 아니에요")
    return sync


class SyncItem(BaseModel):
    key: str = Field(max_length=200)
    product_name: str = Field(default="", max_length=300)
    option_text: str = Field(default="", max_length=300)
    quantity: int | None = Field(default=None, ge=0, le=9999)
    delivered_at: str = Field(default="", max_length=20)
    review_url: str = Field(default="", max_length=1000)
    image_url: str = Field(default="", max_length=1000)
    # 카드의 리뷰 작성 기한·남은 기간(날짜면 YYYY-MM-DD, 아니면 화면 문구). 없으면 빈 값. answers["deadline"]에 둔다
    deadline: str = Field(default="", max_length=60)


class SyncResultInput(OwnedInput):
    items: list[SyncItem] = Field(default_factory=list, max_length=MAX_SYNC_ITEMS)
    scanned: int | None = Field(default=None, ge=0, le=100000)
    missed: int = Field(default=0, ge=0, le=100000)  # Aside가 읽었지만 key를 못 구해 빠진 상품 수(연결기가 셈)
    note: str = Field(default="", max_length=1000)
    # 연결기가 다른 구매자 리뷰 읽기를 할 줄 알면 true(예전 연결기는 보내지 않음 → 목록만 반영하고 닫음)
    peers: bool = False


def _delivered(value: str) -> datetime | None:
    try:
        day = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day, tzinfo=KST)


# 가져오기 때 목록에서 사라진 '작성할 상품'(todo). DB 변경 없이 failed + 이 문구로 표시하고, 다시 나타나면 todo로 되돌린다
VANISHED = "쿠팡 리뷰 작성 목록에서 사라졌어요(작성 기간이 지났거나 이미 작성됨)"
WRITING = ("draft", "polishing", "polished", "approved")  # 초안이 있는 상태: 건드리지 않고 경고만


def _with_deadline(answers, deadline: str) -> dict:
    value = dict(answers) if isinstance(answers, dict) else {}
    deadline = " ".join(deadline.split())[:60]
    if deadline:
        value["deadline"] = deadline
    else:
        value.pop("deadline", None)
    return value


def _option(item: SyncItem) -> str:
    option = " ".join(item.option_text.split())
    if item.quantity and item.quantity > 1:
        option = f"{option}, {item.quantity}개" if option else f"{item.quantity}개"
    return option[:300]


@router.post("/syncs/{sync_id}/result", dependencies=[Depends(authenticate_agent)])
def sync_result(sync_id: int, data: SyncResultInput, session: Session = Depends(get_session)) -> dict:
    sync = owned_sync(session, sync_id, data.claim_token)
    if sync.status != "running" or in_peer_stage(sync):  # 멈춘 작업이거나 같은 결과를 다시 보낸 경우: 반영하지 않는다
        return {"accepted": False, "status": sync.status}
    existing = {r.source_key: r for r in session.scalars(select(models.ProductReview).where(
        models.ProductReview.owner_id == sync.owner_id, models.ProductReview.platform == sync.platform,
        models.ProductReview.source_key.is_not(None)))}
    seen, added, skipped, revived = set(), 0, 0, 0
    for item in data.items:
        key = item.key.strip()
        if not SYNC_KEY.fullmatch(key) or key in seen:
            continue
        seen.add(key)
        old = existing.get(key)
        if old is not None:  # 이미 있는 상품(등록했든 아니든)은 새로 만들지 않는다
            skipped += 1
            if old.status not in ("posting", "posted"):
                old.answers = _with_deadline(old.answers, item.deadline)  # 기한은 최신 화면 값으로
            if old.status == "failed" and old.error == VANISHED:  # 지난번에 사라졌다가 다시 나옴
                old.status, old.error = "todo", ""
                revived += 1
            continue
        review_url = item.review_url.strip()
        image_url = item.image_url.strip()
        review = models.ProductReview(
            owner_id=sync.owner_id, platform=sync.platform, kind="purchase", status="todo", source_key=key,
            product_name=" ".join(item.product_name.split())[:300], option_text=_option(item),
            delivered_at=_delivered(item.delivered_at),
            review_url=review_url if COUPANG_REVIEW_URL.fullmatch(review_url) else "",
            image_url=image_url if IMAGE_URL.fullmatch(image_url) else "",
            answers=_with_deadline({}, item.deadline))
        try:
            with session.begin_nested():
                session.add(review)
        except IntegrityError:  # 같은 상품을 사용자가 동시에 만든 경우
            skipped += 1
            continue
        added += 1
    # '이미 있음'은 서버가 같은 key를 찾아 건너뛴 수만. key를 못 구해 빠진 것은 따로 센다
    missed = max(data.missed, (data.scanned or 0) - len(seen))
    found = len(seen) + missed
    # 목록에 다시 나오지 않은 기존 상품. key를 못 구한 상품이 있으면 그중 하나일 수 있어 판단하지 않는다
    vanished = writing = 0
    if not missed and len(data.items) < MAX_SYNC_ITEMS:
        for key, old in existing.items():
            if key in seen:
                continue
            if old.status == "todo":
                old.status, old.error = "failed", VANISHED
                vanished += 1
            elif old.status in WRITING:
                writing += 1
    message = f"새 상품 {added}개 가져옴 · 이미 있음 {skipped}개"
    if vanished:
        message += f" · 목록에서 사라진 {vanished}개(작성 기간 지남 또는 이미 작성)"
    if writing:
        message += f" · 작성 중인 {writing}개가 목록에 없어요(작성 기간 확인)"
    if revived:
        message += f" · 다시 나타난 {revived}개"
    if missed:
        message += f" · 읽었지만 못 가져온 {missed}개"
    if data.note.strip():
        message += " · Aside 메모: " + " ".join(data.note.split())[:500]
    sync.found, sync.added, sync.aside_session = found, added, data.session_id
    session.flush()
    targets = peer_targets(session, sync.owner_id, sync.platform) if data.peers else []
    if targets:
        # 이어서 다른 구매자 리뷰를 읽는다. 시간 제한은 이 단계부터 다시 센다
        sync.message, sync.started_at = (message + PEER_READING)[:2000], now()
    else:
        _finish_sync(sync, "done", message)
    session.commit()
    logger.info("review sync result", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_result",
                                             "found": found, "added": added, "vanished": vanished,
                                             "peer_targets": len(targets)})
    return {"accepted": True, "status": sync.status, "added": added, "found": found, "vanished": vanished,
            "peer_targets": targets}


class PeerReview(BaseModel):
    rating: int | None = Field(default=None, ge=1, le=5)
    text: str = Field(default="", max_length=5000)
    option: str = Field(default="", max_length=500)


class PeerProduct(BaseModel):
    review_id: int
    reviews: list[PeerReview] = Field(default_factory=list, max_length=20)


class PeersInput(OwnedInput):
    products: list[PeerProduct] = Field(default_factory=list, max_length=PEER_TARGETS_MAX * 2)
    note: str = Field(default="", max_length=1000)


def _clean_peer(item: PeerReview) -> dict | None:
    text = " ".join(item.text.split())[:PEER_TEXT_MAX]
    if not text:
        return None
    out = {"rating": item.rating, "text": text}
    option = " ".join(item.option.split())[:200]
    if option:
        out["option"] = option
    return out


@router.post("/syncs/{sync_id}/peers", dependencies=[Depends(authenticate_agent)])
def sync_peers(sync_id: int, data: PeersInput, session: Session = Depends(get_session)) -> dict:
    """다른 구매자 리뷰 결과. 이 계정·이 쇼핑몰의 후기에만 저장하고 가져오기를 done으로 닫는다."""
    sync = owned_sync(session, sync_id, data.claim_token)
    if not in_peer_stage(sync):
        return {"accepted": False, "status": sync.status}
    saved = 0
    for product in data.products:
        review = session.get(models.ProductReview, product.review_id)
        if review is None or review.owner_id != sync.owner_id or review.platform != sync.platform:
            continue
        reviews = [c for c in (_clean_peer(r) for r in product.reviews) if c][:PEER_REVIEWS_MAX]
        review.peer_reviews, review.peer_reviews_at = reviews, now()  # 리뷰가 없는 상품도 읽은 것으로(다시 묻지 않음)
        saved += 1 if reviews else 0
    tail = f" · 다른 구매자 리뷰 {saved}개 상품 읽음"
    if data.note.strip():
        tail += " (" + " ".join(data.note.split())[:200] + ")"
    sync.aside_session = data.session_id or sync.aside_session
    _finish_peer_stage(sync, tail)
    session.commit()
    logger.info("review sync peers", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_peers", "saved": saved})
    return {"accepted": True, "status": sync.status, "saved": saved}


class SyncFailInput(OwnedInput):
    message: str = Field(default="", max_length=2000)


@router.post("/syncs/{sync_id}/fail", dependencies=[Depends(authenticate_agent)])
def sync_fail(sync_id: int, data: SyncFailInput, session: Session = Depends(get_session)) -> dict:
    sync = owned_sync(session, sync_id, data.claim_token)
    if sync.status != "running":
        return {"accepted": False, "status": sync.status}
    sync.aside_session = data.session_id
    if in_peer_stage(sync):  # 목록은 이미 반영했다: 다른 구매자 리뷰만 못 읽은 것
        _finish_peer_stage(sync, " · 다른 구매자 리뷰는 읽지 못했어요: " + (data.message.strip() or "PC 실행기 오류")[:300])
        session.commit()
        return {"accepted": True, "status": sync.status}
    _finish_sync(sync, "failed", "가져오지 못했어요: " + (data.message.strip() or "PC 실행기 오류"))
    session.commit()
    logger.warning("review sync failed", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_fail"})
    return {"accepted": True, "status": sync.status}
