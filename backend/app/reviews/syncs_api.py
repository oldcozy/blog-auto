"""사용자용 가져오기 API(/api/reviews/syncs*, sync_router. app/review_agent.py에서 옮김, 2026-12-02).

[쿠팡에서 가져오기]·[다시 로그인했어요]가 가져오기 작업을 만들고, 화면이 지금 상태를 읽고 취소한다.
작업을 실제로 하는 쪽은 연결기 API(agent_api.py).

main.py 연결: 연결기 라우터 다음, 후기 사용자 라우터(/api/reviews/{id})보다 먼저 붙인다.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.agent_common import NO_PROFILE, online, owner_profile
from app.auth import current_user
from app.db import get_session
from app.reviews.clock import now
from app.reviews.daily import DAILY_SYNC_HOUR, auto_sync_on, next_daily_sync_at
from app.reviews.syncs import (
    FINAL_SYNC, LOGIN_CHECK, LOGIN_CHECK_MESSAGE, SYNC_PLATFORMS, _finish_sync, expire_stale_syncs, sync_output,
)

sync_router = APIRouter(prefix="/api/reviews/syncs", tags=["review-syncs"])


class SyncStartInput(BaseModel):
    platform: Literal[SYNC_PLATFORMS] = SYNC_PLATFORMS[0]  # 가져오기를 할 줄 아는 쇼핑몰(rules.py의 sync)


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
