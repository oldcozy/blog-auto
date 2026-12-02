"""하루 한 번 자동 가져오기(docs/tasks/review-daily-sync.md, DB 0029. app/review_agent.py에서 옮김, 2026-12-02).

가져오기 claim 때 ensure_daily_sync가 계정마다 조건을 보고 trigger="daily" 가져오기를 만든다(한국 시간 DAILY_SYNC_HOUR 이후,
그날 가져오기가 없을 때). PC 예약 작업은 쓰지 않는다. 로그인이 돌아오면 _resume_today가 오늘 것을 이어 만든다.
시각은 app.reviews.clock의 시계를 쓴다.
"""

import logging
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.reviews.clock import now
from app.reviews.syncs import LOGIN_CHECK
from app.timeutil import KST, kst_date as kst_day

logger = logging.getLogger("app")

DAILY_SYNC_HOUR = 10  # 한국 시간 이 시각 이후에 그날 자동 가져오기를 만든다(체험단 자동 고르기 9시와 겹치지 않게, BACKLOG T11)
DAILY_SYNC_MESSAGE = "하루 한 번 자동 가져오기를 기다리는 중이에요"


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
