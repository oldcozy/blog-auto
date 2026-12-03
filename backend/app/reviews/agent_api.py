"""상품 후기 등록·가져오기 작업(연결기용 API /api/reviews/agent/*, docs/tasks/product-reviews.md, 2026-11-17부터 후기 담당).

사용자가 [이대로 등록]한 후기(status=approved)를 PC 연결기(scripts/trial_agent.py)가 맡아, 작업 주인의 Aside 프로필로
쇼핑몰(지금은 쿠팡)에 등록하고 결과를 보고한다. 사용자 쪽 API(/api/reviews)는 app/reviews/api.py.

- 인증은 체험단 연결기와 같은 토큰(TRIAL_AGENT_TOKEN). 연결기가 연결돼 있어야(heartbeat) 작업을 준다.
- Aside 작업은 줄마다 하나(docs/tasks/aside-lanes.md): 후기 줄(등록·가져오기)에서 다른 작업이 실행 중이면 주지 않는다.
  체험단 줄(신청·고르기·결과 확인)과는 동시에 돈다.
- 주인에게 Aside 프로필이 없으면 실행하지 않고 실패로 닫는다(다른 사람 쇼핑몰 계정으로 등록되는 사고 방지).
- 등록 완료를 확인하지 못하면 needs_review로 두고 다시 맡기지 않는다(중복 등록 방지).
- 가져오기(review_syncs): 쇼핑몰의 '리뷰 쓸 수 있는 상품' 목록을 Aside가 읽기만 하고, 서버가 새 상품만 todo 후기로 만든다.
  사용자 API /api/reviews/syncs*(syncs_api.py의 sync_router)와 연결기 /api/reviews/agent/syncs/*.
- 다른 구매자 리뷰(peer_reviews, DB 0027): 가져오기 결과를 받은 뒤 아직 안 읽은 쿠팡 후기(todo·draft, 상품 번호를 아는 것)
  최대 5개 상품을 연결기에 알려 주고(peer_targets), 연결기가 상품 페이지의 베스트 리뷰를 읽기만 해서 /syncs/{id}/peers로 보낸다.
  그동안 가져오기는 running(메시지 끝 PEER_READING)이고, 실패·시간 초과여도 목록 결과는 그대로 done으로 닫는다.
- 하루 한 번 자동 가져오기(docs/tasks/review-daily-sync.md, DB 0029): 가져오기 claim 때 ensure_daily_sync(daily.py)가 계정마다
  조건을 보고 trigger="daily" 가져오기를 만든다(한국 시간 DAILY_SYNC_HOUR 이후, 그날 가져오기가 없을 때). PC 예약 작업은 쓰지 않는다.
- claim 번호(request_id, 2026-12-03, app/agent_claims.py): 연결기가 대답을 잃고 같은 번호로 claim을 다시 보내면 그 번호로
  맡긴 작업이 아직 연결기 몫(등록 posting, 가져오기 running)일 때 같은 작업·같은 표시를 다시 준다. 번호가 없으면 예전처럼.
- 목록에서 사라짐(missing_since): 연결기가 목록을 끝까지 읽었다고(complete) 보고했을 때만, 등록 전 후기 중 목록에 없는 것을 표시한다.

2026-12-02 app/review_agent.py에서 옮김. 가져오기 공통은 syncs.py, 쿠팡 주소·키 해석은 coupang.py, 시계는 clock.py.
main.py 연결: sync_router와 router를 후기 사용자 라우터(/api/reviews/{id})보다 먼저 붙인다.
"""

import hmac
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import agent_claims, images, logins, models
from app.agent_common import NO_PROFILE, authenticate_agent, online, owner_profile
from app.db import get_session
from app.reviews import photos
from app.reviews.clock import now
from app.reviews.coupang import COUPANG_REVIEW_URL, SYNC_KEY, SyncItem, coupang_urls
from app.reviews.daily import _resume_today, ensure_daily_sync
from app.reviews.rules import AGENT_PLATFORMS
from app.reviews.syncs import (
    LOGIN_CHECK, MISSING_STATUSES, PEER_READING, PEER_REVIEWS_MAX, PEER_TARGETS_MAX, PEER_TEXT_MAX, SYNC_PLATFORMS,
    VANISHED,
    _finish_peer_stage, _finish_sync, _notify_daily_failure, expire_stale_syncs, in_peer_stage, peer_targets,
)
from app.timeutil import KST, as_utc as _utc

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/reviews/agent", tags=["review-agent"], dependencies=[Depends(authenticate_agent)])

PLATFORMS = AGENT_PLATFORMS  # 연결기가 등록할 줄 아는 쇼핑몰(rules.py의 agent_post). 무신사는 2단계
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


def lost_owners():
    """쿠팡 로그인이 풀린 계정 id들(로그인 상태 묶음, docs/tasks/login-state.md). 이 계정의 등록은 '로그인 기다림'."""
    return select(models.ServiceLogin.owner_id).where(
        models.ServiceLogin.service == logins.COUPANG, models.ServiceLogin.state == models.LOGIN_LOST,
        models.ServiceLogin.owner_id.is_not(None))


def waiting_clause():
    """가져오기가 양보할 조건: 연결기가 맡을 수 있는 등록 대기 후기(후기 줄 안의 순서: 등록 → 가져오기).
    쿠팡 로그인이 풀린 계정의 후기는 맡지 않으므로 기다리게 하지 않는다."""
    return exists().where(models.ProductReview.status == "approved", models.ProductReview.platform.in_(PLATFORMS),
                          models.ProductReview.owner_id.not_in(lost_owners()))


def sync_running_clause():
    """다른 Aside 작업이 지켜야 할 조건: 후기 가져오기가 실행 중."""
    return exists().where(models.ReviewSync.status == "running")


def busy_clause():
    """Aside 작업은 줄마다 하나(docs/tasks/aside-lanes.md): 후기 줄(등록·가져오기)에서 다른 작업이 실행 중이면 주지 않는다.

    체험단 줄(신청·고르기·결과 확인)은 따로 돌므로 보지 않는다.
    """
    return posting_clause() | sync_running_clause()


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
def claim(data: agent_claims.ClaimInput | None = None, session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    request_id = agent_claims.request_of(data)
    token = agent_claims.token_for("review", request_id)
    if request_id:
        # 대답을 잃고 다시 보낸 claim(같은 번호): 그 번호로 맡긴 등록이 아직 진행 중이면 같은 작업을 다시 준다
        again = session.scalars(select(models.ProductReview).where(
            models.ProductReview.claim_token == token, models.ProductReview.status == "posting")).first()
        if again is not None:
            logger.info("review post claim resent", extra={"job_id": f"review-{again.id}", "stage": "review_claim"})
            return {"review": job_data(again), "claim_token": token, "aside_profile": owner_profile(session, again.owner_id)}
    busy = busy_clause()
    while True:
        if session.scalar(select(busy)):
            return {"review": None}
        # 쿠팡 로그인이 풀린 계정의 후기는 하나씩 실패시키지 않고 등록 대기로 둔다(R6, 다시 로그인하면 이어 감)
        review = session.scalars(select(models.ProductReview).where(
            models.ProductReview.status == "approved", models.ProductReview.platform.in_(PLATFORMS),
            models.ProductReview.owner_id.not_in(lost_owners()),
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
    if not (photos.upload_root() / item.filename).is_file():
        raise HTTPException(404, "사진 파일이 없어요")
    try:
        path = photos.photo_path(item)
    except images.FaceBlurError as exc:  # 가린 파일을 못 만들면 원본을 주지 않는다(연결기는 등록을 시작하지 않고 실패로 닫는다)
        raise HTTPException(500, str(exc)) from exc
    return FileResponse(path)


class OwnedInput(BaseModel):
    claim_token: str = Field(min_length=1, max_length=64)
    session_id: str = Field(default="", max_length=80)


LOGIN_WAIT_MESSAGE = "쿠팡 로그인을 기다려요. 다시 로그인한 뒤 [다시 로그인했어요]를 누르면 이어서 등록해요"


class ResultInput(OwnedInput):
    status: Literal["posted", "blocked", "not_found", "unknown"]
    # 로그인·본인 인증 화면 때문에 멈췄으면 false(연결기가 Aside 답의 login_required로 채움). 모르면 None
    login: bool | None = None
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
    if data.status == "blocked" and data.login is False:
        # 로그인 화면에서 멈췄다: [등록하기] 전이라 쓴 것이 없다. 실패로 두지 않고 등록 대기로 되돌린다(R6)
        logins.report(session, review.owner_id, logins.COUPANG, False, _detail("후기 등록 중 로그인 화면", data.note))
        review.status, review.error, review.claim_token, review.claimed_at = "approved", LOGIN_WAIT_MESSAGE, "", None
        review.post_detail = _detail(data.evidence, session_tail)
        session.commit()
        logger.warning("review post waits for coupang login", extra={"job_id": f"review-{review.id}", "stage": "review_result"})
        return {"accepted": True, "status": review.status}
    if data.status in ("posted", "not_found"):  # 쿠팡 화면을 로그인 상태로 봤다
        logins.report(session, review.owner_id, logins.COUPANG, True)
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

KNOWN_KEYS_LIMIT = 200
MAX_SYNC_ITEMS = 300
IMAGE_URL = re.compile(r"https://[^\s<>\"']{1,990}")


def known_keys(session: Session, owner_id: int | None, platform: str) -> list[str]:
    rows = session.scalars(select(models.ProductReview.source_key).where(
        models.ProductReview.owner_id == owner_id, models.ProductReview.platform == platform,
        models.ProductReview.source_key.is_not(None),
    ).order_by(models.ProductReview.created_at.desc(), models.ProductReview.id.desc()).limit(KNOWN_KEYS_LIMIT))
    return [k for k in rows if k]


def _sync_claim_body(session: Session, sync: models.ReviewSync, token: str, profile: str) -> dict:
    if sync.trigger == LOGIN_CHECK:
        return {"sync": {"id": sync.id, "platform": sync.platform, "check": True, "known_keys": []},
                "claim_token": token, "aside_profile": profile}
    return {"sync": {"id": sync.id, "platform": sync.platform,
                     "known_keys": known_keys(session, sync.owner_id, sync.platform)},
            "claim_token": token, "aside_profile": profile}


@router.post("/syncs/claim", dependencies=[Depends(authenticate_agent)])
def claim_sync(data: agent_claims.ClaimInput | None = None, session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    expire_stale_syncs(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    request_id = agent_claims.request_of(data)
    token = agent_claims.token_for("sync", request_id)
    if request_id:
        # 대답을 잃고 다시 보낸 claim(같은 번호): 그 번호로 맡긴 가져오기가 아직 목록 읽기 중이면 같은 작업을 다시 준다
        # (다른 구매자 리뷰 단계까지 갔으면 이미 결과를 받은 것이라 다시 주지 않는다)
        again = session.scalars(select(models.ReviewSync).where(
            models.ReviewSync.claim_token == token, models.ReviewSync.status == "running")).first()
        if again is not None and not in_peer_stage(again):
            logger.info("review sync claim resent", extra={"job_id": f"review-sync-{again.id}", "stage": "sync_claim"})
            return _sync_claim_body(session, again, token, owner_profile(session, again.owner_id))
    ensure_daily_sync(session)  # 하루 한 번 자동 가져오기(등록 대기 후기가 있으면 아래에서 그것 먼저)
    # 후기 줄 안의 순서: 등록 → 가져오기. 등록 대기 후기가 있으면 그것 먼저(체험단 줄은 보지 않음)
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
    changed = session.execute(update(models.ReviewSync).where(
        models.ReviewSync.id == sync.id, models.ReviewSync.status == "queued", ~busy,
    ).values(status="running", claim_token=token, started_at=now(), updated_at=now(),
             message="Aside가 리뷰 쓸 수 있는 상품을 읽고 있어요").execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"sync": None}
    session.refresh(sync)
    logger.info("review sync claimed", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_claim"})
    return _sync_claim_body(session, sync, token, profile)


def owned_sync(session: Session, sync_id: int, claim_token: str) -> models.ReviewSync:
    sync = session.get(models.ReviewSync, sync_id, with_for_update=True)
    if sync is None:
        raise HTTPException(404, "가져오기 작업을 찾지 못했어요")
    if not sync.claim_token or not claim_token or not hmac.compare_digest(sync.claim_token, claim_token):
        raise HTTPException(409, "이 실행기가 맡은 작업이 아니에요")
    return sync


class SyncResultInput(OwnedInput):
    items: list[SyncItem] = Field(default_factory=list, max_length=MAX_SYNC_ITEMS)
    scanned: int | None = Field(default=None, ge=0, le=100000)
    missed: int = Field(default=0, ge=0, le=100000)  # Aside가 읽었지만 key를 못 구해 빠진 상품 수(연결기가 셈)
    note: str = Field(default="", max_length=1000)
    # 연결기가 다른 구매자 리뷰 읽기를 할 줄 알면 true(예전 연결기는 보내지 않음 → 목록만 반영하고 닫음)
    peers: bool = False
    # 목록을 끝까지 읽었으면 true. 이때만 목록에 없는 후기를 '사라짐'(missing_since)으로 표시한다(없으면 false)
    complete: bool = False


def _delivered(value: str) -> datetime | None:
    try:
        day = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day, tzinfo=KST)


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


def _is_legacy_vanished(review: models.ProductReview) -> bool:
    """예전(DB 0029 전) 방식으로 '사라짐' 표시된 후기(failed + VANISHED 문구)."""
    return review.status == "failed" and review.error == VANISHED


@dataclass
class _Merged:
    """목록 합치기 결과. seen: 이번 목록에 나온 key, 나머지는 메시지에 쓰는 개수."""
    seen: set[str] = field(default_factory=set)
    added: int = 0
    skipped: int = 0
    revived: int = 0
    linked: int = 0


def _merge_items(session: Session, sync: models.ReviewSync, items: list[SyncItem],
                 existing: dict[str, models.ProductReview]) -> _Merged:
    """목록의 상품을 후기에 합친다. 새 상품은 todo 후기로 만들고, 이미 있는 상품은 빈 주소·기한만 채우고
    사라짐 표시가 있으면 지운다(다시 나타남)."""
    out = _Merged()
    for item in items:
        key = item.key.strip()
        if not SYNC_KEY.fullmatch(key) or key in out.seen:
            continue
        out.seen.add(key)
        old = existing.get(key)
        review_url, product_url = coupang_urls(key, item) if sync.platform == "coupang" else ("", "")
        if old is not None:  # 이미 있는 상품(등록했든 아니든)은 새로 만들지 않는다
            out.skipped += 1
            # 예전에 주소 없이 가져온 후기: 비어 있는 주소만 채운다(사용자가 넣은 주소는 그대로)
            filled = False
            if review_url and not old.review_url:
                old.review_url, filled = review_url, True
            if product_url and not old.product_url:
                old.product_url, filled = product_url, True
            out.linked += 1 if filled else 0
            if old.status not in ("posting", "posted"):
                old.answers = _with_deadline(old.answers, item.deadline)  # 기한은 최신 화면 값으로
            if _is_legacy_vanished(old):  # 예전 방식으로 사라졌다가 다시 나옴
                old.status, old.error = "todo", ""
                old.missing_since = None
                out.revived += 1
            elif old.missing_since is not None:  # 사라졌다가 다시 나옴(일부만 읽은 결과여도 보이면 비운다)
                old.missing_since = None
                out.revived += 1
            continue
        image_url = item.image_url.strip()
        review = models.ProductReview(
            owner_id=sync.owner_id, platform=sync.platform, kind="purchase", status="todo", source_key=key,
            product_name=" ".join(item.product_name.split())[:300], option_text=_option(item),
            delivered_at=_delivered(item.delivered_at),
            review_url=review_url, product_url=product_url,
            image_url=image_url if IMAGE_URL.fullmatch(image_url) else "",
            answers=_with_deadline({}, item.deadline))
        try:
            with session.begin_nested():
                session.add(review)
        except IntegrityError:  # 같은 상품을 사용자가 동시에 만든 경우
            out.skipped += 1
            continue
        out.added += 1
    return out


def _mark_missing(existing: dict[str, models.ProductReview], seen: set[str]) -> int:
    """목록에 나오지 않은 등록 전 구매 후기에 사라짐(missing_since)을 표시하고 그 수를 돌려준다(이미 표시된 것도 센다).
    목록을 끝까지 읽었을 때만 부른다. 예전 방식 표시(failed + VANISHED)는 todo + missing_since로 옮긴다."""
    stamp, count = now(), 0
    for key, old in existing.items():
        if key in seen or old.kind != "purchase":
            continue
        if _is_legacy_vanished(old):
            old.status, old.error = "todo", ""
        elif old.status not in MISSING_STATUSES:
            continue
        if old.missing_since is None:
            old.missing_since = stamp
        count += 1
    return count


def _summary(merged: _Merged, vanished: int, missed: int, note: str) -> str:
    """가져오기 결과 한 줄(화면의 가져오기 상태에 그대로 보인다)."""
    message = f"새 상품 {merged.added}개 가져옴 · 이미 있음 {merged.skipped}개"
    if vanished:
        message += f" · 목록에서 사라짐 {vanished}개(작성 기간 지남 또는 이미 작성)"
    if merged.revived:
        message += f" · 다시 나타난 {merged.revived}개"
    if merged.linked:
        message += f" · 상품 주소 채움 {merged.linked}개"
    if missed:
        message += f" · 읽었지만 못 가져온 {missed}개"
    if note.strip():
        message += " · Aside 메모: " + " ".join(note.split())[:500]
    return message


@router.post("/syncs/{sync_id}/result", dependencies=[Depends(authenticate_agent)])
def sync_result(sync_id: int, data: SyncResultInput, session: Session = Depends(get_session)) -> dict:
    sync = owned_sync(session, sync_id, data.claim_token)
    if sync.trigger != LOGIN_CHECK and (in_peer_stage(sync) or sync.status == "done"):
        # 대답을 잃고 같은 결과를 다시 보낸 경우(이 표시로 결과를 낸 곳은 여기뿐): 다시 반영하지 않고, 다른 구매자 리뷰를
        # 아직 읽는 중이면 그 대상을 다시 알려 줘 연결기가 이어 가게 한다
        targets = peer_targets(session, sync.owner_id, sync.platform) if in_peer_stage(sync) else []
        if in_peer_stage(sync) and not targets:
            _finish_peer_stage(sync, "")
            session.commit()
        return {"accepted": True, "resent": True, "status": sync.status, "added": sync.added, "found": sync.found,
                "vanished": 0, "peer_targets": targets}
    if sync.status != "running" or sync.trigger == LOGIN_CHECK:
        # 멈춘 작업이거나 같은 결과를 다시 보낸 경우(로그인 확인 작업은 /login으로만): 반영하지 않는다
        return {"accepted": False, "status": sync.status}
    logins.report(session, sync.owner_id, logins.COUPANG, True)  # 리뷰관리 목록을 읽었다 = 로그인 상태
    existing = {r.source_key: r for r in session.scalars(select(models.ProductReview).where(
        models.ProductReview.owner_id == sync.owner_id, models.ProductReview.platform == sync.platform,
        models.ProductReview.source_key.is_not(None)))}
    merged = _merge_items(session, sync, data.items, existing)
    added = merged.added
    # '이미 있음'은 서버가 같은 key를 찾아 건너뛴 수만. key를 못 구해 빠진 것은 따로 센다
    missed = max(data.missed, (data.scanned or 0) - len(merged.seen))
    found = len(merged.seen) + missed
    # 목록에 나오지 않은 등록 전 후기: 목록을 끝까지 읽었다고 보고했을 때만 판정한다(일부만 읽고 잘못 표시하지 않게).
    # key를 못 구한 상품이 있거나 상한까지 받았으면 그중 하나일 수 있어 판정하지 않는다
    vanished = 0
    if data.complete and not missed and len(data.items) < MAX_SYNC_ITEMS:
        vanished = _mark_missing(existing, merged.seen)
    message = _summary(merged, vanished, missed, data.note)
    sync.found, sync.added, sync.aside_session = found, added, data.session_id
    if sync.trigger == "daily" and added:  # 자동 가져오기에서 새로 쓸 상품이 생겼을 때 한 번
        logins.notify_user(session, sync.owner_id, f"쿠팡 리뷰 쓸 상품 {added}개가 새로 생겼어요",
                           f"하루 한 번 자동 가져오기에서 리뷰를 쓸 수 있는 쿠팡 상품 {added}개를 새로 가져왔어요.",
                           href="/reviews")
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
    # 상품 페이지에서 읽은 판매자 설명 요약(DB 0028). 이미지로만 된 설명이면 빈 값
    product_info: str = Field(default="", max_length=4000)
    reviews: list[PeerReview] = Field(default_factory=list, max_length=20)


class PeersInput(OwnedInput):
    products: list[PeerProduct] = Field(default_factory=list, max_length=PEER_TARGETS_MAX * 2)
    note: str = Field(default="", max_length=1000)


PRODUCT_INFO_MAX = 2000


def _clean_product_info(text: str) -> str:
    """줄바꿈은 살리고 줄마다 공백을 정리한다(빈 줄 제거), 최대 PRODUCT_INFO_MAX자."""
    lines = (" ".join(line.split()) for line in (text or "").splitlines())
    return "\n".join(line for line in lines if line)[:PRODUCT_INFO_MAX].strip()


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
    saved = infos = 0
    for product in data.products:
        review = session.get(models.ProductReview, product.review_id)
        if review is None or review.owner_id != sync.owner_id or review.platform != sync.platform:
            continue
        reviews = [c for c in (_clean_peer(r) for r in product.reviews) if c][:PEER_REVIEWS_MAX]
        # peer_reviews_at은 '상품 페이지를 읽은 때'. 리뷰가 없는 상품도 읽은 것으로(다시 묻지 않음)
        review.peer_reviews, review.peer_reviews_at = reviews, now()
        review.product_info = _clean_product_info(product.product_info)
        saved += 1 if reviews else 0
        infos += 1 if review.product_info else 0
    tail = f" · 다른 구매자 리뷰 {saved}개 상품 읽음 · 상품 정보 {infos}개 읽음"
    if data.note.strip():
        tail += " (" + " ".join(data.note.split())[:200] + ")"
    sync.aside_session = data.session_id or sync.aside_session
    _finish_peer_stage(sync, tail)
    session.commit()
    logger.info("review sync peers", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_peers", "saved": saved})
    return {"accepted": True, "status": sync.status, "saved": saved}


class SyncFailInput(OwnedInput):
    message: str = Field(default="", max_length=2000)
    # 로그인·본인 인증 화면 때문에 못 읽었으면 false. 실행 실패·시간 초과처럼 모르면 None
    login: bool | None = None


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
    reason = data.message.strip() or "PC 실행기 오류"
    if data.login is False:
        logins.report(session, sync.owner_id, logins.COUPANG, False, "쿠팡 리뷰관리에서 로그인 화면: " + reason[:300])
    if sync.trigger == LOGIN_CHECK:
        _finish_sync(sync, "failed", ("아직 쿠팡 로그인이 안 돼 있어요: " if data.login is False
                                      else "로그인을 확인하지 못했어요: ") + reason)
    else:
        _finish_sync(sync, "failed", "가져오지 못했어요: " + reason)
        if sync.trigger == "daily" and data.login is not False:  # 로그인 풀림은 로그인 알림이 따로 간다
            _notify_daily_failure(session, sync, reason)
    session.commit()
    logger.warning("review sync failed", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_fail",
                                                "login": data.login})
    return {"accepted": True, "status": sync.status}


# ------------------------------------------------------------ [다시 로그인했어요]: 가벼운 로그인 확인

class LoginInput(OwnedInput):
    logged_in: bool
    note: str = Field(default="", max_length=500)


@router.post("/syncs/{sync_id}/login", dependencies=[Depends(authenticate_agent)])
def sync_login(sync_id: int, data: LoginInput, session: Session = Depends(get_session)) -> dict:
    """로그인 확인 작업의 결과. 확인되면 멈췄던 등록은 claim이 다시 맡고, 오늘 자동 가져오기도 이어서 만든다."""
    sync = owned_sync(session, sync_id, data.claim_token)
    if sync.status != "running" or sync.trigger != LOGIN_CHECK:
        return {"accepted": False, "status": sync.status}
    sync.aside_session = data.session_id
    note = " ".join(data.note.split())[:300]
    logins.report(session, sync.owner_id, logins.COUPANG, data.logged_in, note)
    resumed = False
    if data.logged_in:
        _finish_sync(sync, "done", "쿠팡 로그인을 확인했어요. 멈춘 등록과 오늘 가져오기를 이어 가요")
        session.flush()
        resumed = _resume_today(session, sync.owner_id)
    else:
        _finish_sync(sync, "failed", "아직 쿠팡 로그인이 안 돼 있어요" + (f": {note}" if note else ""))
    session.commit()
    logger.info("review login check", extra={"job_id": f"review-sync-{sync.id}", "stage": "sync_login",
                                             "logged_in": data.logged_in, "resumed": resumed})
    return {"accepted": True, "status": sync.status, "resumed": resumed}
