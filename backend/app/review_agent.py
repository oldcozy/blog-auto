"""상품 후기 등록 작업(연결기용, docs/tasks/product-reviews.md, 2026-11-17부터 후기 담당).

사용자가 [이대로 등록]한 후기(status=approved)를 PC 연결기(scripts/trial_agent.py)가 맡아, 작업 주인의 Aside 프로필로
쇼핑몰(지금은 쿠팡)에 등록하고 결과를 보고한다. 사용자 쪽 API(/api/reviews)는 블로그 담당의 app/reviews.py.

- 인증은 체험단 연결기와 같은 토큰(TRIAL_AGENT_TOKEN). 연결기가 연결돼 있어야(heartbeat) 작업을 준다.
- Aside 작업은 줄마다 하나(docs/tasks/aside-lanes.md): 후기 줄(등록·가져오기)에서 다른 작업이 실행 중이면 주지 않는다.
  체험단 줄(신청·고르기·결과 확인)과는 동시에 돈다.
- 주인에게 Aside 프로필이 없으면 실행하지 않고 실패로 닫는다(다른 사람 쇼핑몰 계정으로 등록되는 사고 방지).
- 등록 완료를 확인하지 못하면 needs_review로 두고 다시 맡기지 않는다(중복 등록 방지).
- 가져오기(review_syncs): 쇼핑몰의 '리뷰 쓸 수 있는 상품' 목록을 Aside가 읽기만 하고, 서버가 새 상품만 todo 후기로 만든다.
  사용자 API /api/reviews/syncs*(sync_router)와 연결기 /api/reviews/agent/syncs/*.
- 다른 구매자 리뷰(peer_reviews, DB 0027): 가져오기 결과를 받은 뒤 아직 안 읽은 쿠팡 후기(todo·draft, 상품 번호를 아는 것)
  최대 5개 상품을 연결기에 알려 주고(peer_targets), 연결기가 상품 페이지의 베스트 리뷰를 읽기만 해서 /syncs/{id}/peers로 보낸다.
  그동안 가져오기는 running(메시지 끝 PEER_READING)이고, 실패·시간 초과여도 목록 결과는 그대로 done으로 닫는다.
- 하루 한 번 자동 가져오기(docs/tasks/review-daily-sync.md, DB 0029): 가져오기 claim 때 ensure_daily_sync가 계정마다
  조건을 보고 trigger="daily" 가져오기를 만든다(한국 시간 DAILY_SYNC_HOUR 이후, 그날 가져오기가 없을 때). PC 예약 작업은 쓰지 않는다.
- 목록에서 사라짐(missing_since): 연결기가 목록을 끝까지 읽었다고(complete) 보고했을 때만, 등록 전 후기 중 목록에 없는 것을 표시한다.

main.py 연결: sync_router와 router를 후기 사용자 라우터(/api/reviews/{id})보다 먼저 붙인다.
"""

import hmac
import logging
import re
import secrets
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import images, logins, models
from app.auth import current_user
from app.db import get_session
from app.trials.executions import NO_PROFILE, authenticate_agent, online, owner_profile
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
def claim(session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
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
            "found": sync.found, "added": sync.added, "trigger": sync.trigger or "manual",
            "created_at": day(sync.created_at),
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
        models.ProductReview.missing_since.is_(None),  # 목록에서 사라진 상품은 읽지 않는다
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
                if sync.trigger == "daily":
                    _notify_daily_failure(session, sync, "PC 실행기 응답 없음")
            changed = True
    if changed:
        session.commit()


DAILY_SYNC_HOUR = 10  # 한국 시간 이 시각 이후에 그날 자동 가져오기를 만든다(체험단 자동 고르기 9시와 겹치지 않게, BACKLOG T11)
DAILY_SYNC_MESSAGE = "하루 한 번 자동 가져오기를 기다리는 중이에요"
# [다시 로그인했어요]가 만드는 가벼운 확인 작업(리뷰관리 화면이 로그인 상태로 열리는지 읽기만)
LOGIN_CHECK = "login_check"
LOGIN_CHECK_MESSAGE = "쿠팡 로그인을 확인하는 중이에요(리뷰관리 화면을 읽기만 해요)"


def kst_day(at: datetime) -> date:
    return _utc(at).astimezone(KST).date()


def _kst_at(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour, 0), tzinfo=KST).astimezone(timezone.utc)


def auto_sync_on(session: Session, owner_id: int) -> bool:
    """계정의 자동 가져오기 설정. 설정 행이 없으면 켜짐."""
    value = session.scalar(select(models.ReviewSettings.auto_sync).where(models.ReviewSettings.owner_id == owner_id))
    return True if value is None else bool(value)


def _synced_today(session: Session, owner_id: int, current: datetime) -> bool:
    """오늘(한국 날짜) 0시 이후 시작된 가져오기가 있는지(수동·자동, 성공·실패 상관없이)."""
    return session.scalar(select(models.ReviewSync.id).where(
        models.ReviewSync.owner_id == owner_id, models.ReviewSync.created_at >= _kst_at(kst_day(current), 0),
        models.ReviewSync.trigger != LOGIN_CHECK,  # 로그인 확인 작업은 '오늘 가져오기'로 세지 않는다
    ).limit(1)) is not None


def _ever_synced(session: Session, owner_id: int, platform: str = "coupang") -> bool:
    return session.scalar(select(models.ReviewSync.id).where(
        models.ReviewSync.owner_id == owner_id, models.ReviewSync.platform == platform,
        models.ReviewSync.trigger != LOGIN_CHECK).limit(1)) is not None


def next_daily_sync_at(session: Session, user: models.User) -> datetime | None:
    """다음 자동 가져오기 시각. 자동 가져오기를 하지 않는 계정이면 None. 시각이 지났으면 PC가 켜지는 대로 만든다."""
    if not user.aside_profile or user.disabled or not auto_sync_on(session, user.id) or not _ever_synced(session, user.id):
        return None
    if logins.is_lost(session, user.id, logins.COUPANG):  # 다시 로그인할 때까지 자동 가져오기를 만들지 않는다
        return None
    current = now()
    today = kst_day(current)
    if _synced_today(session, user.id, current):
        return _kst_at(today + timedelta(days=1), DAILY_SYNC_HOUR)
    return _kst_at(today, DAILY_SYNC_HOUR)


def ensure_daily_sync(session: Session) -> int:
    """하루 한 번 자동 가져오기를 만든다(가져오기 claim 때). 만든 수.

    조건(계정마다): Aside 프로필 + 사용 중 계정 + 자동 가져오기 켜짐(설정 행이 없으면 켜짐) + 쿠팡 가져오기를 한 번이라도 함
    (쿠팡 로그인이 없는 계정에서 매일 실패하지 않게) + 끝나지 않은 가져오기 없음 + 한국 시간 DAILY_SYNC_HOUR 이후 +
    오늘 시작된 가져오기 없음(실패·멈춤도 그날은 다시 만들지 않는다).
    """
    current = now()
    if current < _kst_at(kst_day(current), DAILY_SYNC_HOUR):
        return 0
    created = 0
    for user in session.scalars(select(models.User).where(
        models.User.aside_profile.is_not(None), models.User.aside_profile != "", models.User.disabled.is_(False),
    )).all():
        if not auto_sync_on(session, user.id) or not _ever_synced(session, user.id):
            continue
        if logins.is_lost(session, user.id, logins.COUPANG):  # 로그인이 풀린 동안은 만들지 않는다(헛도는 Aside 실행 방지)
            continue
        if session.scalar(select(models.ReviewSync.id).where(
            models.ReviewSync.owner_id == user.id, models.ReviewSync.active_slot == 1,
        )):
            continue
        if _synced_today(session, user.id, current):
            continue
        # 기록 시각도 판단과 같은 now()로(모델 기본값은 실제 시각이라 가짜 시계·시각 차이로 '오늘 이미 돎'이 어긋난다)
        session.add(models.ReviewSync(owner_id=user.id, platform="coupang", trigger="daily", status="queued",
                                      active_slot=1, message=DAILY_SYNC_MESSAGE, created_at=current, updated_at=current))
        try:
            session.commit()
        except IntegrityError:  # 사용자가 같은 때 [쿠팡에서 가져오기]를 눌렀다
            session.rollback()
            continue
        created += 1
        logger.info("review daily sync queued", extra={"job_id": f"review-sync-user-{user.id}", "stage": "sync_daily"})
    return created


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
    started = now()  # 하루 한 번 판단(_synced_today)과 같은 시계로 기록
    sync = models.ReviewSync(owner_id=user.id, platform=(data or SyncStartInput()).platform, status="queued",
                             active_slot=1, message="PC 실행기가 맡기를 기다려요", created_at=started, updated_at=started)
    session.add(sync)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "이미 가져오는 중이에요") from None
    session.refresh(sync)
    return {"sync": sync_output(sync)}


@sync_router.post("/login-check", status_code=201)
def start_login_check(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """[다시 로그인했어요]: 리뷰관리 화면이 로그인 상태로 열리는지 읽기만 하는 짧은 작업을 만든다(login-state.md 후기 3).
    확인되면 멈춘 등록을 이어 가고, 오늘 자동 가져오기가 아직이면 바로 만든다."""
    expire_stale_syncs(session)
    if not owner_profile(session, user.id):
        raise HTTPException(409, NO_PROFILE)
    active = session.scalars(select(models.ReviewSync).where(
        models.ReviewSync.owner_id == user.id, models.ReviewSync.active_slot == 1)).first()
    if active is not None:
        raise HTTPException(409, "이미 쿠팡 작업이 진행 중이에요. 끝나면 로그인 상태도 함께 확인돼요")
    started = now()
    sync = models.ReviewSync(owner_id=user.id, platform="coupang", trigger=LOGIN_CHECK, status="queued",
                             active_slot=1, message=LOGIN_CHECK_MESSAGE, created_at=started, updated_at=started)
    session.add(sync)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "이미 쿠팡 작업이 진행 중이에요") from None
    session.refresh(sync)
    return {"sync": sync_output(sync)}


@sync_router.get("/current")
def current_sync(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    expire_stale_syncs(session)
    sync = session.scalars(select(models.ReviewSync).where(models.ReviewSync.owner_id == user.id)
                           .order_by(models.ReviewSync.id.desc())).first()
    due = next_daily_sync_at(session, user)
    return {"sync": sync_output(sync), "connected": online(session),
            "has_aside_profile": bool(owner_profile(session, user.id)),
            "auto_sync": auto_sync_on(session, user.id), "daily_sync_hour": DAILY_SYNC_HOUR,
            "next_daily_at": due.isoformat() if due else None,
            # 쿠팡 로그인 상태(ok/lost/unknown, service_logins). lost면 자동 가져오기·등록이 멈춰 있다
            "coupang_login": _login_state(session, user.id)}


def _login_state(session: Session, owner_id: int) -> str:
    row = logins.get(session, owner_id, logins.COUPANG)
    return row.state if row is not None else models.LOGIN_UNKNOWN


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
    if sync.trigger == LOGIN_CHECK:
        return {"sync": {"id": sync.id, "platform": sync.platform, "check": True, "known_keys": []},
                "claim_token": token, "aside_profile": profile}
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
    # [리뷰 작성] 버튼 data-reference의 다른 값(2026-11-17). 서버가 review_url·product_url을 만든다(숫자·날짜만 받음)
    product_id: str = Field(default="", max_length=40)
    vendor_item_id: str = Field(default="", max_length=40)
    delivery_date: str = Field(default="", max_length=20)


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


# 예전(DB 0029 전) 방식: 목록에서 사라진 todo를 failed + 이 문구로 표시했다. 지금은 missing_since로 표시하고,
# 이 문구의 후기는 다음 판정 때 todo + missing_since로 옮기거나, 다시 보이면 todo로 되돌린다
VANISHED = "쿠팡 리뷰 작성 목록에서 사라졌어요(작성 기간이 지났거나 이미 작성됨)"
# 사라짐을 판정하는 등록 전 상태. 등록 대기·등록 중·등록됨·실패·확인 필요처럼 이미 진행한 것은 건드리지 않는다
MISSING_STATUSES = ("todo", "draft", "polishing", "polished")


def _with_deadline(answers, deadline: str) -> dict:
    value = dict(answers) if isinstance(answers, dict) else {}
    deadline = " ".join(deadline.split())[:60]
    if deadline:
        value["deadline"] = deadline
    else:
        value.pop("deadline", None)
    return value


ITEM_NUMBER = re.compile(r"[0-9]{1,20}")
ISO_DAY = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}")


def _query_value(url: str, name: str) -> str:
    values = parse_qs(urlsplit(url).query).get(name) or [""]
    return values[0].strip()


def coupang_urls(key: str, item: SyncItem) -> tuple[str, str]:
    """(review_url, product_url). Aside가 준 리뷰 작성 화면 주소가 있으면 그대로 쓰고, 없으면 data-reference 값
    (completedOrderVendorItemId=key, productId, deliveryDate, vendorItemId)이 모두 맞는 형식일 때만 만든다.
    상품 페이지 주소는 productId만 있으면 만든다(vendorItemId는 있으면 붙인다)."""
    given = item.review_url.strip()
    given = given if COUPANG_REVIEW_URL.fullmatch(given) else ""
    pid = item.product_id.strip() or (_query_value(given, "productId") if given else "")
    vid = item.vendor_item_id.strip() or (_query_value(given, "vendorItemId") if given else "")
    day = item.delivery_date.strip()
    pid = pid if ITEM_NUMBER.fullmatch(pid) else ""
    vid = vid if ITEM_NUMBER.fullmatch(vid) else ""
    try:
        day = day if ISO_DAY.fullmatch(day) and date.fromisoformat(day) else ""
    except ValueError:
        day = ""
    review_url = given
    if not review_url and SYNC_KEY.fullmatch(key) and pid and vid and day:
        review_url = ("https://my.coupang.com/productreview/register?"
                      + urlencode({"completedOrderVendorItemId": key, "productId": pid, "deliveryDate": day, "vendorItemId": vid}))
    product_url = ""
    if pid:
        product_url = f"https://www.coupang.com/vp/products/{pid}" + (f"?vendorItemId={vid}" if vid else "")
    return review_url, product_url


def _option(item: SyncItem) -> str:
    option = " ".join(item.option_text.split())
    if item.quantity and item.quantity > 1:
        option = f"{option}, {item.quantity}개" if option else f"{item.quantity}개"
    return option[:300]


@router.post("/syncs/{sync_id}/result", dependencies=[Depends(authenticate_agent)])
def sync_result(sync_id: int, data: SyncResultInput, session: Session = Depends(get_session)) -> dict:
    sync = owned_sync(session, sync_id, data.claim_token)
    if sync.status != "running" or in_peer_stage(sync) or sync.trigger == LOGIN_CHECK:
        # 멈춘 작업이거나 같은 결과를 다시 보낸 경우(로그인 확인 작업은 /login으로만): 반영하지 않는다
        return {"accepted": False, "status": sync.status}
    logins.report(session, sync.owner_id, logins.COUPANG, True)  # 리뷰관리 목록을 읽었다 = 로그인 상태
    existing = {r.source_key: r for r in session.scalars(select(models.ProductReview).where(
        models.ProductReview.owner_id == sync.owner_id, models.ProductReview.platform == sync.platform,
        models.ProductReview.source_key.is_not(None)))}
    seen, added, skipped, revived, linked = set(), 0, 0, 0, 0
    for item in data.items:
        key = item.key.strip()
        if not SYNC_KEY.fullmatch(key) or key in seen:
            continue
        seen.add(key)
        old = existing.get(key)
        review_url, product_url = coupang_urls(key, item) if sync.platform == "coupang" else ("", "")
        if old is not None:  # 이미 있는 상품(등록했든 아니든)은 새로 만들지 않는다
            skipped += 1
            # 예전에 주소 없이 가져온 후기: 비어 있는 주소만 채운다(사용자가 넣은 주소는 그대로)
            filled = False
            if review_url and not old.review_url:
                old.review_url, filled = review_url, True
            if product_url and not old.product_url:
                old.product_url, filled = product_url, True
            linked += 1 if filled else 0
            if old.status not in ("posting", "posted"):
                old.answers = _with_deadline(old.answers, item.deadline)  # 기한은 최신 화면 값으로
            if old.status == "failed" and old.error == VANISHED:  # 예전 방식으로 사라졌다가 다시 나옴
                old.status, old.error = "todo", ""
                old.missing_since = None
                revived += 1
            elif old.missing_since is not None:  # 사라졌다가 다시 나옴(일부만 읽은 결과여도 보이면 비운다)
                old.missing_since = None
                revived += 1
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
            skipped += 1
            continue
        added += 1
    # '이미 있음'은 서버가 같은 key를 찾아 건너뛴 수만. key를 못 구해 빠진 것은 따로 센다
    missed = max(data.missed, (data.scanned or 0) - len(seen))
    found = len(seen) + missed
    # 목록에 나오지 않은 등록 전 후기: 목록을 끝까지 읽었다고 보고했을 때만 판정한다(일부만 읽고 잘못 표시하지 않게).
    # key를 못 구한 상품이 있거나 상한까지 받았으면 그중 하나일 수 있어 판정하지 않는다
    vanished = 0
    if data.complete and not missed and len(data.items) < MAX_SYNC_ITEMS:
        stamp = now()
        for key, old in existing.items():
            if key in seen or old.kind != "purchase":
                continue
            legacy = old.status == "failed" and old.error == VANISHED
            if legacy:
                old.status, old.error = "todo", ""
            elif old.status not in MISSING_STATUSES:
                continue
            if old.missing_since is None:
                old.missing_since = stamp
            vanished += 1
    message = f"새 상품 {added}개 가져옴 · 이미 있음 {skipped}개"
    if vanished:
        message += f" · 목록에서 사라짐 {vanished}개(작성 기간 지남 또는 이미 작성)"
    if revived:
        message += f" · 다시 나타난 {revived}개"
    if linked:
        message += f" · 상품 주소 채움 {linked}개"
    if missed:
        message += f" · 읽었지만 못 가져온 {missed}개"
    if data.note.strip():
        message += " · Aside 메모: " + " ".join(data.note.split())[:500]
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


def _notify_daily_failure(session: Session, sync: models.ReviewSync, reason: str) -> None:
    logins.notify_user(session, sync.owner_id, "쿠팡 리뷰 자동 가져오기를 하지 못했어요",
                       "하루 한 번 자동 가져오기가 실패했어요: " + reason[:300], href="/reviews")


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


def _resume_today(session: Session, owner_id: int | None) -> bool:
    """로그인이 돌아왔을 때 오늘 자동 가져오기를 이어 간다. 자동 시각이 지났고, 오늘 끝난(또는 진행 중인) 가져오기가
    없고(로그인 풀림으로 실패했거나 멈춰서 안 만들었음), 자동 가져오기 조건이 맞으면 바로 하나 만든다. 만들었으면 True."""
    if owner_id is None or not auto_sync_on(session, owner_id) or not _ever_synced(session, owner_id):
        return False
    current = now()
    if current < _kst_at(kst_day(current), DAILY_SYNC_HOUR):
        return False  # 아직 자동 시각 전: 시각이 되면 원래대로 만든다
    done_today = session.scalar(select(models.ReviewSync.id).where(
        models.ReviewSync.owner_id == owner_id, models.ReviewSync.created_at >= _kst_at(kst_day(current), 0),
        models.ReviewSync.trigger != LOGIN_CHECK, models.ReviewSync.status.in_(("queued", "running", "done")),
    ).limit(1))
    if done_today is not None:
        return False
    session.add(models.ReviewSync(owner_id=owner_id, platform="coupang", trigger="daily", status="queued",
                                  active_slot=1, message=DAILY_SYNC_MESSAGE, created_at=current, updated_at=current))
    return True
