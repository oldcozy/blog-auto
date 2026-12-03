"""가져오기(review_syncs) 공통: 상태 닫기, 오래된 작업 정리, 다른 구매자 리뷰 단계(app/review_agent.py에서 옮김, 2026-12-02).

사용자용 가져오기 API(syncs_api.py), 연결기 API(agent_api.py), 하루 한 번 자동(daily.py)이 같이 쓴다.
시각은 app.reviews.clock의 시계를 쓴다.
"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.agent_common import NO_PROFILE, owner_profile
from app.reviews.clock import now
from app.reviews.coupang import product_id
from app.reviews.rules import PEER_PLATFORMS, SYNC_PLATFORMS  # noqa: F401  (가져오기·다른 구매자 리뷰를 할 줄 아는 쇼핑몰)
from app.timeutil import as_utc as _utc

SYNC_STALE_SECONDS = 15 * 60  # 연결기 시간 제한 10분(+30초)보다 넉넉히
FINAL_SYNC = ("done", "failed", "cancelled")
# 다른 구매자 리뷰 읽기(첨삭 말투 참고용, 2026-11-17)
PEER_READING = " · 다른 구매자 리뷰 읽는 중"
PEER_TARGETS_MAX = 5  # 한 번에 읽을 상품 수
PEER_REVIEWS_MAX = 5  # 상품당 리뷰 수
PEER_TEXT_MAX = 1000
PEER_STATUSES = ("todo", "draft", "polished")  # 아직 등록 전이라 첨삭에 쓸 수 있는 후기
# 예전(DB 0029 전) 방식: 목록에서 사라진 todo를 failed + 이 문구로 표시했다. 지금은 missing_since로 표시하고,
# 이 문구의 후기는 다음 판정 때 todo + missing_since로 옮기거나, 다시 보이면 todo로 되돌린다
VANISHED = "쿠팡 리뷰 작성 목록에서 사라졌어요(작성 기간이 지났거나 이미 작성됨)"
# 사라짐을 판정하는 등록 전 상태. 등록 대기·등록 중·등록됨·실패·확인 필요처럼 이미 진행한 것은 건드리지 않는다
MISSING_STATUSES = ("todo", "draft", "polishing", "polished")


def sync_output(sync: models.ReviewSync | None) -> dict | None:
    if sync is None:
        return None

    def day(value):
        return _utc(value).isoformat() if value else None
    return {"id": sync.id, "platform": sync.platform, "status": sync.status, "message": sync.message or "",
            "found": sync.found, "added": sync.added, "trigger": sync.trigger or "manual",
            # 목록은 반영했고 다른 구매자 리뷰를 읽는 중(화면이 message 글자를 비교하지 않게)
            "peer_stage": in_peer_stage(sync),
            "created_at": day(sync.created_at),
            "started_at": day(sync.started_at), "finished_at": day(sync.finished_at)}


def is_vanished(review: models.ProductReview) -> bool:
    """화면의 '기간 지남': 쇼핑몰 목록에서 사라진 등록 전 후기(missing_since), 또는 예전(DB 0029 전) 방식으로
    사라짐 표시된 후기(failed + VANISHED 문구. 다음 가져오기가 missing_since로 옮긴다)."""
    if review.status == "failed" and (review.error or "").strip() == VANISHED:
        return True
    return review.missing_since is not None and review.status in MISSING_STATUSES


def _new_sync(owner_id: int, trigger: str, message: str, platform: str = SYNC_PLATFORMS[0]) -> models.ReviewSync:
    """대기 중인 가져오기 작업 하나(아직 session에 넣지 않음). 수동·하루 한 번 자동·로그인 확인이 모두 이것으로 만든다.
    기록 시각은 판단(오늘 이미 돌았는지)과 같은 시계 now()로 적는다(모델 기본값은 실제 시각이라 가짜 시계·시각 차이로
    '오늘 이미 돎'이 어긋난다). active_slot=1: 계정마다 끝나지 않은 작업은 하나뿐(DB 유일 조건)."""
    at = now()
    return models.ReviewSync(owner_id=owner_id, platform=platform, trigger=trigger, status="queued", active_slot=1,
                             message=message, created_at=at, updated_at=at)


# [다시 로그인했어요]가 만드는 가벼운 확인 작업(리뷰관리 화면이 로그인 상태로 열리는지 읽기만)
LOGIN_CHECK = "login_check"
LOGIN_CHECK_MESSAGE = "쿠팡 로그인을 확인하는 중이에요(리뷰관리 화면을 읽기만 해요)"
SYNC_QUEUED_MESSAGE = "PC 실행기가 맡기를 기다려요"
SYNC_BUSY_MESSAGE = "이미 가져오는 중이에요"


class SyncRefused(Exception):
    """사용자가 누른 가져오기를 만들 수 없다(Aside 프로필이 없거나, 이 계정의 끝나지 않은 작업이 이미 있다).
    message는 화면에 그대로 보여 줄 문구. 라우트는 409로 바꿔 돌려준다."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def start_user_sync(session: Session, owner_id: int, *, trigger: str = "manual", message: str = SYNC_QUEUED_MESSAGE,
                    platform: str = SYNC_PLATFORMS[0], busy: str = SYNC_BUSY_MESSAGE,
                    raced: str | None = None) -> models.ReviewSync:
    """사용자가 누른 가져오기 작업을 만들어 커밋한다([쿠팡에서 가져오기], [다시 로그인했어요], [다른 구매자 리뷰 다시 읽기]).
    만들 수 없으면 SyncRefused. busy는 끝나지 않은 작업이 보일 때, raced는 만드는 순간 다른 요청이 먼저 만들었을 때의
    문구(없으면 busy와 같다). 하루 한 번 자동은 daily.py가 조건을 따로 보고 _new_sync로 만든다."""
    expire_stale_syncs(session)
    if not owner_profile(session, owner_id):
        raise SyncRefused(NO_PROFILE)
    active = session.scalars(select(models.ReviewSync).where(
        models.ReviewSync.owner_id == owner_id, models.ReviewSync.active_slot == 1)).first()
    if active is not None:
        raise SyncRefused(busy)
    sync = _new_sync(owner_id, trigger, message, platform=platform)
    session.add(sync)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise SyncRefused(raced or busy) from None
    session.refresh(sync)
    return sync


def _finish_sync(sync: models.ReviewSync, status: str, message: str) -> None:
    sync.status, sync.message, sync.active_slot, sync.finished_at = status, message[:2000], None, now()


def in_peer_stage(sync: models.ReviewSync) -> bool:
    """목록 결과는 반영했고 다른 구매자 리뷰를 읽는 중인지."""
    return sync.status == "running" and (sync.message or "").endswith(PEER_READING)


def _finish_peer_stage(sync: models.ReviewSync, tail: str) -> None:
    """다른 구매자 리뷰 단계를 닫는다. 목록 결과는 이미 반영했으므로 실패여도 done."""
    base = (sync.message or "")[: -len(PEER_READING)] if in_peer_stage(sync) else (sync.message or "")
    _finish_sync(sync, "done", base + tail)


def peer_targets(session: Session, owner_id: int | None, platform: str) -> list[dict]:
    """다른 구매자 리뷰를 아직 안 읽은 후기(최근에 바뀐 것부터, 상품 번호를 아는 것만) 최대 PEER_TARGETS_MAX개.
    후기 화면의 [다른 구매자 리뷰 다시 읽기]는 peer_reviews_at을 비우고 updated_at을 바꿔 맨 앞에 온다."""
    if platform not in PEER_PLATFORMS:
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


def _notify_daily_failure(session: Session, sync: models.ReviewSync, reason: str) -> None:
    logins.notify_user(session, sync.owner_id, "쿠팡 리뷰 자동 가져오기를 하지 못했어요",
                       "하루 한 번 자동 가져오기가 실패했어요: " + reason[:300], href="/reviews")
