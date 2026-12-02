"""결과 확인: Aside가 그 계정의 무신사 체험단 응모 내역을 읽기만 해서 당첨/미당첨을 앱에 반영한다. docs/tasks/trials-after.md.

- 화면용: POST /api/trials/checks, GET /api/trials/checks/current, POST /api/trials/checks/{id}/cancel
- 연결기용(Bearer TRIAL_AGENT_TOKEN): POST /api/trials/agent/checks/claim, {id}/check, {id}/result, {id}/fail

서버는 무신사에 접속하지 않는다. 연결기가 읽어 온 줄(체험단 번호·이름·결과)을 신청함의 체험단에 맞춰 반영한다.
반영 규칙: trial_id → event_id(source_key) → 제목 정확 일치 순으로 맞추고, selected/not_selected는 그 체험단이
applied일 때만 상태를 바꾼다(사용자가 이미 바꾼 상태는 그대로). 맞춘 체험단에는 확인 시각과 본 문구를 남긴다.

계정별(docs/tasks/accounts.md): 계정마다 끝나지 않은 확인 작업은 하나. claim 응답의 aside_profile은 작업 주인의 프로필이고,
주인에게 프로필이 없으면 실행하지 않고 실패로 닫는다. 연결기(체험단 줄마다 하나, docs/tasks/aside-lanes.md)는 신청·고르기 작업을 먼저, 확인 작업은 그다음에 맡는다.

하루 한 번 자동: 연결기가 확인 작업을 받으러 올 때(claim) 계정마다 조건을 보고 daily 작업을 만든다(ensure_daily).

읽는 방식(mode, 2026-11-17 사용자 결정): 기본 incremental은 신청함 중 발표일이 지났거나(오늘 포함) 모르는 것만 대상으로 넘기고,
Aside는 당첨·종료 탭만 위에서부터 읽는다(신청 탭은 읽지 않음). 당첨 탭 카드는 후기 마감(review_due)을 읽으려고 모든 mode에서
이미 아는 카드여도 돌려준다(2026-11-27, docs/tasks/musinsa-trial-review.md). 종료 탭은 발표일 순서가 아니라서 발표일을 아는 대상을
다 찾을 때까지(상한 안) 읽고, 다 찾은 뒤에만 앱이 이미 아는 카드(known)를 연달아 3장 만나면 멈춘다(2026-11-19 check-7 수정).
그래도 신청함에 남은 발표일 아는 대상은 결과 메시지에 '못 찾음 N개(#…)'로 남기고 다음 확인에서 다시 찾는다.
대상이 없으면 작업을 만들지 않는다. full은 예전처럼 세 탭을 끝까지 읽어 앱 밖 신청까지 가져온다(개수가 어긋날 때).
sync(차이만 맞추기, 2026-11-26 사용자 요청): 개수가 어긋날 때 full 대신 먼저 쓴다. claim 때 앱의 탭별 개수와 탭별 신청 번호
목록을 넘기고, Aside는 무신사 숫자가 앱보다 큰 탭만 위에서부터 읽어 앱 번호 목록에 없는 카드를 차이만큼 찾으면 멈춘다.
전체 숫자도 무신사 < 앱이면 작은 탭을 끝까지 읽어 못 본 앱 번호(not_seen)를 돌려준다(자동으로 바꾸지 않고 메시지로만).
그날 줄을 다 읽지 않으므로 '남은 것끼리 잇기'(_pair_by_elimination)는 쓰지 않는다. 예전 연결기는 모르는 mode를 full처럼
읽으므로(결과에 read_mode가 없음) 그 결과는 세 탭을 다 읽은 것으로 보고 full처럼 반영한다.
mode·대상 번호는 작업 result에 남긴다(DB 칸을 늘리지 않음).
당첨 카드 정보 채우기(2026-11-27, 인계 기록 18-6): 발표가 지난 신청이 없어도 당첨·받음 카드에 무신사 후기 마감이나 상품 사진
주소(goods_img)가 비어 있으면 incremental 작업을 만든다(수동·하루 한 번 모두). 이때 대상 신청 목록은 비어 있고(win_only),
Aside는 탭 숫자와 당첨 탭만 읽는다.
보안 확인(Cloudflare '사람인지 확인'·캡차)에 막힌 실패는 로그인 풀림으로 처리하지 않고, 사용자가 서버 Aside 브라우저에서 직접
체크하도록 안내한다(CHALLENGE_MESSAGE). 우회는 하지 않는다. 막힌 동안(blocked.py) 하루 한 번 자동 확인을 만들지 않고, 메일은
막힘이 시작될 때 한 번만. 사용자가 체크를 통과하고 [체크 통과했어요](로그인 확인 작업)를 누르면 막힘이 풀리고 다음 claim에서
밀린 결과 확인을 24시간을 기다리지 않고 만든다(2026-11-27 사용자 결정).
"""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.auth import current_user
from app.db import get_session
from app.trials import blocked, dedupe
from app.agent_common import NO_PROFILE, authenticate_agent, enabled, now, online, owner_profile
from app.timeutil import kst_date as _kst_day
from app.trials.executions import IN_AGENT
from app.trials.picks import _event_id, _one_line
from app.trials.schemas import (
    KST, MAX_OPTIONS_CHARS, _utc, loose_title, musinsa_product_url, parse_announce, parse_review_due,
)

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials/checks", tags=["trial-checks"])
agent_router = APIRouter(prefix="/api/trials/agent/checks", tags=["trial-agent"], dependencies=[Depends(authenticate_agent)])

ACTIVE = ("queued", "running")
RESULTS = ("selected", "not_selected", "pending", "unknown")
RESULT_LABELS = {"selected": "당첨", "not_selected": "미당첨", "pending": "발표 전", "unknown": "확인 못 함"}
MAX_TRIALS = 200  # claim 때 넘기는 신청함 체험단 수 상한(최근 신청 순)
MAX_ITEMS_IN = 1000  # 응모 내역 줄 수 상한(2026-11-25 300→1000: admin 316·seul 357줄이 돼 오래된 줄이 잘림, 인계 기록 17-6)
DAILY_INTERVAL = timedelta(hours=24)
# 연결기 시간 제한 15분 + 여유. 이 시간 안에 결과가 없으면 실패로 정리한다(연결기가 꺼졌을 때 다음 확인을 막지 않게)
STALE_SECONDS = 50 * 60  # 연결기 full 시간 제한 40분(빈 계정 처음 가져오기: 신청 137+종료 73장)보다 넉넉히
BUSY_MESSAGE = "이미 결과를 확인하는 중이에요. 끝나거나 중단한 뒤 다시 눌러 주세요"
MODES = ("incremental", "full", "sync")
SYNC_MODE = "sync"
NOT_SEEN_SHOWN = 10  # sync 결과 메시지·메일에 번호로 보여 줄 '앱에만 있는 카드' 수
# [다시 로그인했어요]: 무신사 로그인만 확인하는 1분짜리 작업(읽기만). 결과 확인 작업 표를 trigger="login"으로 같이 쓴다
LOGIN_TRIGGER = "login"
LOGIN_MODE = "login"
MAX_KNOWN = 60  # incremental: Aside에게 넘기는 '이미 반영된 것'(최근 것부터) 수
MAX_KNOWN_FULL = 300  # full: 결과를 아는 앱 카드도 넘겨 같은 카드를 다시 만들지 않게(T-full)
MISSING_SHOWN = 10  # incremental 결과 메시지에 번호로 보여 줄 '못 찾음' 대상 수
AFTER_STATUSES = (models.TRIAL_SELECTED, models.TRIAL_NOT_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED)
WIN_FILL_STATUSES = (models.TRIAL_SELECTED, models.TRIAL_RECEIVED)  # 후기 마감·사진 주소를 채울 당첨 카드
CHALLENGE_MESSAGE = ("무신사 보안 확인(사람인지 확인)에 막혔어요. 서버 노트북의 Aside 브라우저(그 계정 프로필)에서 "
                     "무신사 체험단 내역을 열어 체크를 직접 누른 뒤 체험단 화면의 [체크 통과했어요]를 눌러 주세요.")
# 로그인 확인([체크 통과했어요]·[다시 로그인했어요])이 아직 보안 확인 화면을 본 경우. 로그인 풀림이 아니고 메일도 없다
LOGIN_CHALLENGE_MESSAGE = "아직 보안 확인 화면이에요. 서버 Aside 브라우저에서 체크를 누른 뒤 다시 눌러 주세요"
# Aside 메모·연결기 실패 문구에서 보안 확인 화면을 알아보는 말(blocked_reason이 없는 예전 연결기 답도 알아본다)
CHALLENGE_RE = re.compile(r"cloudflare|captcha|challenge|turnstile|사람인지|보안\s*확인|로봇이\s*아닙니다|캡차|캡챠", re.I)


def output(check: models.TrialCheck) -> dict:
    def moment(value):
        return _utc(value).isoformat() if value else None
    return {
        "id": check.id, "status": check.status, "trigger": check.trigger, "message": check.message,
        "found": check.found, "updated": check.updated, "result": check.result or {},
        # 이번 확인에서 당첨·미당첨으로 바꾼 체험단 수, 못 맞춘 줄 수
        "selected": int((check.result or {}).get("to_selected", 0)),
        "not_selected": int((check.result or {}).get("to_not_selected", 0)),
        "unmatched": int((check.result or {}).get("unmatched", 0)),
        "aside_session": check.aside_session, "started_at": moment(check.started_at),
        "finished_at": moment(check.finished_at), "created_at": moment(check.created_at),
        "updated_at": moment(check.updated_at),
    }


def _finish(check: models.TrialCheck, status: str, message: str) -> None:
    check.status, check.active_slot, check.message, check.finished_at = status, None, message, now()


def expire_stale(session: Session) -> None:
    changed = False
    for check in session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.active_slot == 1, models.TrialCheck.status == "running",
    )):
        started = check.started_at or check.updated_at
        if (now() - _utc(started)).total_seconds() >= STALE_SECONDS:
            _finish(check, "failed", "PC 실행기가 결과를 보내지 않아 멈췄어요. 연결기를 확인하고 다시 확인해 주세요")
            logger.warning("trial check stale", extra={"job_id": f"check-{check.id}", "stage": "check_stale"})
            changed = True
    if changed:
        session.commit()


def applied_trials(session: Session, owner_id: int | None, *where) -> list[models.Trial]:
    """확인 대상: 그 주인의 신청함(applied) 전부(where로 더 거름), 최대 MAX_TRIALS개. 신청 번호를 아직 모르는 카드 먼저(아는
    카드는 서버가 번호로 맞추므로 Aside 목록 한도에 걸려 빠져도 된다, 인계 기록 18), 그 안에서 최근 신청 순."""
    return list(session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.status == models.TRIAL_APPLIED, *where,
    ).order_by(models.Trial.history_id != "", models.Trial.applied_at.is_(None), models.Trial.applied_at.desc(), models.Trial.id.desc())
        .limit(MAX_TRIALS)))


def due_trials(session: Session, owner_id: int | None, at: datetime | None = None) -> list[models.Trial]:
    """incremental 확인 대상: 신청함 중 발표일이 지났거나(오늘 포함, 한국 날짜) 발표일을 모르는 것.

    발표일 조건을 DB에서 먼저 건다(한도 MAX_TRIALS를 넘는 신청함에서 '번호 모르는 카드 먼저' 정렬에 밀려 오늘 발표 카드가
    잘리지 않게. 2026-11-26 admin 신청함 234장: 오늘 발표 7장이 228~234번째라 '발표 완료된 신청이 없어요'가 남)."""
    tomorrow = _kst_day(at or now()) + timedelta(days=1)
    end = datetime.combine(tomorrow, datetime.min.time(), KST).astimezone(timezone.utc)
    return applied_trials(session, owner_id, models.Trial.announce_at.is_(None) | (models.Trial.announce_at < end))


def win_gaps(session: Session, owner_id: int | None) -> list[models.Trial]:
    """정보가 빈 당첨 카드: 무신사 체험단 중 당첨·받음이고 후기 마감(review_due_at)이나 상품 사진 주소(goods_img)가 빈 것.
    결과 확인이 당첨 탭에서 채운다(docs/tasks/musinsa-trial-review.md)."""
    return [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        models.Trial.status.in_(WIN_FILL_STATUSES),
    ).order_by(models.Trial.id)) if t.review_due_at is None or not musinsa_product_url(t.image_url)]


def earliest_announce(session: Session, owner_id: int | None) -> datetime | None:
    """신청함에서 가장 이른 발표일(발표일 아는 것만)."""
    return session.scalar(select(func.min(models.Trial.announce_at)).where(
        models.Trial.owner_id == owner_id, models.Trial.status == models.TRIAL_APPLIED,
    ))


def known_rows(session: Session, owner_id: int | None, limit: int = MAX_KNOWN, unlinked_first: bool = False) -> list[dict]:
    """앱이 이미 결과를 아는 카드(선정 이후·미선정), 최근에 바뀐 것부터 limit개. 응모 내역 카드와 맞출 값만.
    unlinked_first(full): 신청 번호를 아직 모르는 카드 먼저(아는 카드는 서버가 번호로 맞추므로 한도에 걸려 빠져도 된다)."""
    order = (models.Trial.history_id != "",) if unlinked_first else ()
    rows = []
    for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.status.in_(AFTER_STATUSES),
    ).order_by(*order, models.Trial.updated_at.desc(), models.Trial.id.desc()).limit(limit)):
        history = _history_of(t)
        rows.append({"trial_id": t.id, "history_id": history, "title": t.title, "option": t.options or "",
                     "applied_date": _kst_day(t.applied_at).isoformat() if t.applied_at else ""})
    return rows


def _history_of(t: models.Trial) -> str:
    """카드의 신청 번호. 칸이 비었으면 예전 방식(가져온 카드의 history-<번호> 키, 응모 내역 주소)에서 읽는다."""
    if t.history_id:
        return t.history_id
    if t.source_key.startswith("history-") and t.source_key[8:].isdigit():
        return t.source_key[8:]
    if "/preuser/history/" in (t.url or ""):
        tail = t.url.rsplit("/", 1)[-1]
        return tail if tail.isdigit() else ""
    return ""


def sync_rows(session: Session, owner_id: int | None) -> dict:
    """sync(차이만 맞추기) 때 연결기에 넘길 것(claim 때 새로 계산):
    - app_counts: 무신사 탭과 같은 묶음으로 센 앱 개수(전체·신청·당첨·종료).
    - app_history: 탭별로 앱이 아는 신청 번호 목록(번호 순). 450개×10자 정도라 명령줄 한도 안에 든다.
    - unlinked: 신청 번호를 모르는 카드(trial_id·탭·신청일·상품명). 지금은 두 계정 모두 0장."""
    history: dict[str, list[str]] = {}
    unlinked: list[dict] = []
    for tab, statuses in APP_GROUPS.items():
        numbers: list[str] = []
        for t in session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.status.in_(statuses),
        ).order_by(models.Trial.applied_at.desc(), models.Trial.id.desc())):
            number = _history_of(t)
            if number:
                numbers.append(number)
            else:
                unlinked.append({"trial_id": t.id, "tab": tab, "title": t.title,
                                 "applied_date": _kst_day(t.applied_at).isoformat() if t.applied_at else ""})
        history[tab] = sorted(set(numbers), key=lambda n: (len(n), n), reverse=True)
    return {"app_counts": app_counts(session, owner_id), "app_history": history, "unlinked": unlinked}


def _auto_check_on(session: Session, owner_id: int) -> bool:
    value = session.scalar(select(models.TrialSettings.auto_check).where(models.TrialSettings.owner_id == owner_id))
    return True if value is None else bool(value)


def _daily_due(session: Session, owner_id: int, at: datetime) -> datetime | None:
    """그 계정의 다음 자동 확인 시각(이미 됐으면 at 이전 값). 자동 확인 대상이 아니면 None.

    조건: 확인할 대상(발표일이 지났거나 오늘이거나 모르는 신청, 또는 정보가 빈 당첨 카드)이 1개 이상이고,
    마지막 확인 작업(수동 포함)이 24시간 전. 대상이 없으면 가장 이른 발표일(한국 날짜 0시)부터. 신청함도 비었으면 None.
    """
    if not due_trials(session, owner_id, at) and not win_gaps(session, owner_id):
        if not session.scalar(select(models.Trial.id).where(
            models.Trial.owner_id == owner_id, models.Trial.status == models.TRIAL_APPLIED,
        ).limit(1)):
            return None
        first = earliest_announce(session, owner_id)
        if first is None:
            return None
        return datetime.combine(_kst_day(first), datetime.min.time(), tzinfo=KST)
    last = session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == owner_id, models.TrialCheck.trigger != LOGIN_TRIGGER,
    ).order_by(models.TrialCheck.id.desc()).limit(1)).first()
    if last is None:
        return at
    if last.status == "failed":
        # 실패한 뒤 무신사 로그인이 다시 확인됐으면([다시 로그인했어요]) 24시간을 기다리지 않고 바로(T3)
        row = logins.get(session, owner_id, logins.MUSINSA)
        ended = _utc(last.finished_at or last.updated_at)
        if row is not None and row.state == models.LOGIN_OK and row.changed_at and _utc(row.changed_at) > ended:
            return at
        # 보안 확인에 막혀 실패했는데 그 뒤 막힘이 풀렸으면([체크 통과했어요] 등) 밀린 확인을 바로
        if isinstance(last.result, dict) and last.result.get("challenge") and not blocked.is_blocked(session, owner_id):
            return at
    return _utc(last.created_at) + DAILY_INTERVAL


def next_daily_at(session: Session, user: models.User) -> datetime | None:
    if not user.aside_profile or user.disabled or not _auto_check_on(session, user.id):
        return None
    if logins.is_lost(session, user.id, logins.MUSINSA):
        return None  # 로그인이 풀린 동안 멈춤
    if blocked.is_blocked(session, user.id):
        return None  # 보안 확인에 막힌 동안 쉼(매일 Cloudflare를 두드리지 않게)
    current = now()
    due = _daily_due(session, user.id, current)
    return None if due is None else max(due, current)


def ensure_daily(session: Session) -> int:
    """하루 한 번 자동 확인 작업을 만든다(연결기 claim 때). 만든 수."""
    current = now()
    created = 0
    for user in session.scalars(select(models.User).where(
        models.User.aside_profile.is_not(None), models.User.aside_profile != "", models.User.disabled.is_(False),
    )).all():
        if not _auto_check_on(session, user.id):
            continue
        if logins.is_lost(session, user.id, logins.MUSINSA):
            continue  # 무신사 로그인이 풀린 동안 자동 확인을 만들지 않는다(docs/tasks/login-state.md)
        if blocked.is_blocked(session, user.id):
            continue  # 보안 확인에 막힌 동안도 쉰다([체크 통과했어요]로 풀리면 다음 claim에 바로)
        if session.scalar(select(models.TrialCheck.id).where(
            models.TrialCheck.owner_id == user.id, models.TrialCheck.active_slot == 1,
        )):
            continue
        due = _daily_due(session, user.id, current)
        if due is None or due > current:
            continue
        if not due_trials(session, user.id, current) and not win_gaps(session, user.id):
            continue  # 발표가 지난 신청도 정보가 빈 당첨 카드도 없으면 Aside를 돌리지 않는다
        # 24시간 간격(_daily_due)과 같은 시계로 기록한다
        session.add(models.TrialCheck(owner_id=user.id, status="queued", trigger="daily", active_slot=1,
                                      created_at=current, updated_at=current,
                                      message="하루 한 번 자동 확인을 기다리는 중이에요", result={"mode": "incremental"}))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            continue
        created += 1
        logger.info("trial daily check queued", extra={"job_id": f"check-user-{user.id}", "stage": "check_daily"})
    return created


def _get(session: Session, check_id: int, user: models.User | None = None) -> models.TrialCheck:
    """user가 주어지면(화면용) 내 작업만. 다른 사람 것은 404."""
    check = session.get(models.TrialCheck, check_id, with_for_update=True)
    if check is None or (user is not None and check.owner_id != user.id):
        raise HTTPException(404, "결과 확인 작업을 찾지 못했어요")
    return check


def _owned(session: Session, check_id: int, claim_token: str) -> models.TrialCheck:
    check = _get(session, check_id)
    if not check.claim_token or not hmac.compare_digest(check.claim_token, claim_token):
        raise HTTPException(409, "이 실행기가 맡은 결과 확인 작업이 아니에요")
    return check


# ---------------------------------------------------------------- 화면용

class CreateInput(BaseModel):
    # incremental(기본): 발표 지난 것만, 당첨·종료 탭만. sync: 개수가 다른 탭만 차이만큼(차이만 맞추기).
    # full: 세 탭 끝까지(차이만 맞추기로도 안 맞을 때 전체 다시 맞추기, 처음 가져오기)
    mode: str = Field(default="incremental", pattern="^(incremental|full|sync)$")


def _day_label(value: datetime) -> str:
    day = _kst_day(value)
    return f"{day.month}/{day.day}"


@router.post("", status_code=201)
def create_check(data: CreateInput | None = None, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> dict:
    mode = data.mode if data else "incremental"
    expire_stale(session)
    if session.scalars(select(models.TrialCheck.id).where(
        models.TrialCheck.owner_id == user.id, models.TrialCheck.active_slot == 1,
    )).first():
        raise HTTPException(409, BUSY_MESSAGE)
    if not user.aside_profile:
        raise HTTPException(409, NO_PROFILE)
    # full은 신청함이 비어 있어도 시작한다: 빈 계정(서버 이전·앱 밖 신청)에서 응모 내역을 처음 가져오는 길.
    # incremental도 정보가 빈 당첨 카드가 있으면 당첨 탭만 읽으러 시작한다(win_only, 대상 신청 없음)
    if mode == "incremental" and not due_trials(session, user.id) and win_gaps(session, user.id):
        pass
    elif mode == "incremental" and not session.scalars(select(models.Trial.id).where(
        models.Trial.owner_id == user.id, models.Trial.status == models.TRIAL_APPLIED,
    )).first():
        raise HTTPException(409, "신청완료 탭에 결과를 확인할 체험단이 없어요")
    elif mode == "incremental" and not due_trials(session, user.id):
        # 대상이 없으면 Aside를 돌리지 않고 바로 알려 준다
        first = earliest_announce(session, user.id)
        tail = f"(가장 빠른 발표 {_day_label(first)})" if first else ""
        raise HTTPException(409, f"발표 완료된 신청이 없어요{tail}")
    if not online(session):
        raise HTTPException(503, "PC 실행기가 연결되지 않았어요. PC에서 실행기를 먼저 켜 주세요")
    current = now()
    check = models.TrialCheck(owner_id=user.id, status="queued", trigger="manual", active_slot=1,
                              created_at=current, updated_at=current,
                              message="PC 실행기에 전달하는 중이에요", result={"mode": mode})
    session.add(check)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, BUSY_MESSAGE) from None
    logger.info("trial check queued", extra={"job_id": f"check-{check.id}", "stage": "check_queued"})
    return output(check)


@router.get("/current")
def current_check(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    expire_stale(session)
    check = session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == user.id, models.TrialCheck.trigger != LOGIN_TRIGGER,
    ).order_by(models.TrialCheck.id.desc())).first()
    due = next_daily_at(session, user)
    return {"enabled": enabled(), "connected": online(session), "check": output(check) if check else None,
            "has_aside_profile": bool(user.aside_profile), "auto_check": _auto_check_on(session, user.id),
            "next_daily_at": due.isoformat() if due else None,
            # 화면의 [무신사 신청 내역 가져오기]: 체험단 기록이 하나도 없는 계정(서버 이전 직후 등)
            "trial_count": session.scalar(select(func.count(models.Trial.id)).where(
                models.Trial.owner_id == user.id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA)) or 0}


@router.post("/{check_id}/cancel")
def cancel_check(check_id: int, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> dict:
    check = _get(session, check_id, user)
    if check.status in ACTIVE:
        running = check.status == "running"
        _finish(check, "cancelled", "중단했어요. Aside가 이미 읽는 중이면 PC에서 끝날 때까지 돌 수 있지만 결과는 반영하지 않아요"
                if running else "중단했어요")
        session.commit()
        logger.info("trial check cancelled", extra={"job_id": f"check-{check.id}", "stage": "check_cancel"})
    return output(check)


# ---------------------------------------------------------------- 연결기용

class OwnedInput(BaseModel):
    claim_token: str = Field(min_length=64, max_length=64)


class ResultInput(OwnedInput):
    # 줄 형식은 하나씩 검사해 틀린 것만 센다(요청 전체를 거절하지 않음)
    items: list[Any] = Field(default_factory=list, max_length=MAX_ITEMS_IN)
    message: str = Field(default="", max_length=2000)
    session_id: str = Field(default="", max_length=80)
    # 무신사 응모 내역 위 탭 숫자(전체·신청·당첨·종료). 앱 개수와 맞춰 보여 준다
    tab_counts: dict[str, int] = Field(default_factory=dict)
    # 로그인 확인 작업(mode login)의 답. 결과 확인은 응모 내역을 읽었으면 로그인된 것이라 보내지 않아도 된다
    logged_in: bool | None = None
    # 연결기가 실제로 읽은 방식("sync"면 차이만 읽음). 예전 연결기는 보내지 않는다(sync 작업도 full처럼 읽음)
    read_mode: str = Field(default="", max_length=20)
    # sync: 끝까지 읽은 탭에서 못 본 앱 신청 번호(앱에만 있는 카드). 자동으로 바꾸지 않고 메시지로만 보인다
    not_seen: list[Any] = Field(default_factory=list, max_length=MAX_ITEMS_IN)


class FailInput(OwnedInput):
    message: str = Field(default="", max_length=2000)
    session_id: str = Field(default="", max_length=80)
    # 로그인 화면·본인 인증에서 멈췄으면 False(연결기). 실행 실패·답 해석 실패는 None
    login: bool | None = None
    # 보안 확인(Cloudflare '사람인지 확인'·캡차)에서 멈췄으면 True. 로그인 풀림이 아니다(로그인 상태를 바꾸지 않음)
    challenge: bool = False


def _busy(session: Session) -> bool:
    """줄마다 하나(docs/tasks/aside-lanes.md): 체험단 줄의 다른 작업이 실행 중이거나, 먼저 할 신청·고르기 작업이
    기다리면 확인 작업을 주지 않는다. 후기 줄(후기 등록·가져오기)은 따로 돌므로 보지 않는다."""
    return bool(session.scalar(select(
        exists().where(models.TrialCheck.status == "running")
        | exists().where(models.TrialPick.status.in_(ACTIVE))
        | exists().where(models.TrialExecution.status.in_((*IN_AGENT, "queued")))
    )))


def _mode(check: models.TrialCheck) -> str:
    if check.trigger == LOGIN_TRIGGER:
        return LOGIN_MODE
    mode = (check.result or {}).get("mode")
    return mode if mode in MODES else "full"  # 예전 작업(mode 없음)은 예전 방식


def _trial_rows(session: Session, owner_id: int | None, mode: str = "full") -> list[dict]:
    def day(value):
        return _utc(value).isoformat() if value else None
    trials = due_trials(session, owner_id) if mode == "incremental" else applied_trials(session, owner_id)
    return [{"id": t.id, "source_key": t.source_key, "title": t.title, "url": t.url,
             "applied_at": day(t.applied_at), "announce_at": day(t.announce_at)}
            for t in trials]


@agent_router.post("/claim", dependencies=[Depends(authenticate_agent)])
def claim_check(session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    ensure_daily(session)
    while True:
        if _busy(session):
            return {"check": None}
        check = session.scalars(select(models.TrialCheck).where(
            models.TrialCheck.active_slot == 1, models.TrialCheck.status == "queued",
        ).order_by(models.TrialCheck.id)).first()
        if check is None:
            return {"check": None}
        profile = owner_profile(session, check.owner_id)
        if profile:
            break
        _finish(check, "failed", "확인하지 못했어요: " + NO_PROFILE)
        session.commit()
        logger.warning("trial check without aside profile", extra={"job_id": f"check-{check.id}", "stage": "check_claim"})
    token = secrets.token_hex(32)
    # 조건부 UPDATE로 두 실행기가 같은 작업을 맡지 못하게 한다.
    other = select(models.TrialCheck.id).where(models.TrialCheck.status == "running").exists()
    changed = session.execute(update(models.TrialCheck).where(
        models.TrialCheck.id == check.id, models.TrialCheck.status == "queued", ~other,
    ).values(status="running", claim_token=token, started_at=now(), updated_at=now(),
             message="Aside가 응모 내역을 읽고 있어요").execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"check": None}
    session.refresh(check)
    logger.info("trial check claimed", extra={"job_id": f"check-{check.id}", "stage": "check_claim"})
    mode = _mode(check)
    if mode == LOGIN_MODE:
        return {"check": {"id": check.id, "trigger": check.trigger, "mode": mode, "aside_profile": profile,
                          "trials": [], "known": []},
                "claim_token": token, "aside_profile": profile}
    # sync도 trials·known을 full처럼 넘긴다: 모르는 mode를 받은 예전 연결기는 full처럼 읽는다
    trials = _trial_rows(session, check.owner_id, "full" if mode == SYNC_MODE else mode)
    # full도 결과를 아는 앱 카드를 넘긴다: 예전에는 신청함만 넘겨 이미 미당첨인 카드를 못 맞추고 다시 만들었다(T-full, seul 26개)
    known = (known_rows(session, check.owner_id) if mode == "incremental"
             else known_rows(session, check.owner_id, MAX_KNOWN_FULL, unlinked_first=True))
    # 발표가 지난 신청이 없는 incremental은 정보가 빈 당첨 카드 때문에 만든 작업: 당첨 탭만 읽는다
    win_only = mode == "incremental" and not trials
    # 결과 메시지의 '발표 지난 N개'·'아직 발표 전'을 세려고 넘긴 대상 번호를 남긴다
    check.result = {**(check.result or {}), "mode": mode, "target_ids": [t["id"] for t in trials], "win_only": win_only}
    session.commit()
    body = {"id": check.id, "trigger": check.trigger, "mode": mode, "aside_profile": profile,
            "trials": trials, "known": known, "win_only": win_only}
    if mode == SYNC_MODE:
        body.update(sync_rows(session, check.owner_id))
    return {"check": body, "claim_token": token, "aside_profile": profile}


@agent_router.post("/{check_id}/check", dependencies=[Depends(authenticate_agent)])
def poll_check(check_id: int, data: OwnedInput, session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    check = _owned(session, check_id, data.claim_token)
    return {"status": check.status, "cancelled": check.status == "cancelled"}


def _norm(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


HISTORY_URL = "https://www.musinsa.com/preuser/history"
# 응모 내역에서 가져온 줄의 탭 → 앱 상태(앱 밖에서 신청한 것도 앱 개수를 무신사와 맞추려고 가져온다)
IMPORT_STATUS = {"selected": models.TRIAL_SELECTED, "not_selected": models.TRIAL_NOT_SELECTED,
                 "pending": models.TRIAL_APPLIED}


def _history_key(raw: dict) -> str:
    """응모 내역 줄의 고유값: 신청 번호(/preuser/history/<번호>)가 있으면 그것, 없으면 신청일+상품명."""
    history = str(raw.get("history_id") or "").strip()
    if history.isdigit():
        return f"history-{history}"
    title = _norm(raw.get("title"))
    if not title:
        return ""
    day = str(raw.get("applied_date") or "").strip()[:10]
    digest = hashlib.sha1(title.encode()).hexdigest()[:12]
    return f"history-{day}-{digest}"


def _numbered_key(key: str) -> bool:
    """신청 번호로 만든 키(history-<번호>)는 줄마다 달라 겹치지 않는다. 신청일+상품명 키만 겹칠 수 있다."""
    return key.removeprefix("history-").isdigit()


def _history_number(raw: dict) -> str:
    """응모 내역 줄의 신청 번호(숫자만). 없으면 빈 값."""
    history = str(raw.get("history_id") or "").strip()
    return history if history.isdigit() and len(history) <= 20 else ""


def _linked_elsewhere(trial: models.Trial, number: str) -> bool:
    """이 카드가 이미 다른 신청 번호의 응모 내역 줄과 이어져 있는지(그러면 이 줄의 짝이 아니다)."""
    return bool(number and trial.history_id and trial.history_id != number)


def _key_family(session: Session, owner_id: int | None, key: str) -> list[models.Trial]:
    """같은 신청일+상품명 키의 카드들: 첫 줄은 예전과 같은 키, 같은 날 같은 상품의 둘째 줄부터 '<키>-2', '<키>-3'…
    (11-19 admin: 같은 날 같은 상품 두 줄이 한 키로 합쳐져 210줄 → 209개). 만든 순서대로."""
    rows = session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        (models.Trial.source_key == key) | models.Trial.source_key.like(key + "-%"),
    ).order_by(models.Trial.id).with_for_update()).all()
    return [t for t in rows if t.source_key == key or re.fullmatch(re.escape(key) + r"-\d+", t.source_key)]


def _free_key(session: Session, owner_id: int | None, key: str) -> str:
    """새로 가져올 줄의 키: 예전 키가 비어 있으면 그대로, 아니면 비어 있는 '<키>-N'(N≥2)."""
    if _numbered_key(key):
        return key
    taken = {t.source_key for t in _key_family(session, owner_id, key)}
    if key not in taken:
        return key
    n = 2
    while f"{key}-{n}" in taken:
        n += 1
    return f"{key}-{n}"


def _import(session: Session, owner_id: int | None, raw: dict, result: str) -> models.Trial | None:
    """앱에 없던 응모 내역 줄을 체험단으로 만든다. 발표 결과를 모르는 줄은 가져오지 않는다."""
    status = IMPORT_STATUS.get(result)
    key = _history_key(raw)
    title = _one_line(raw.get("title"), 300)
    if status is None or not key or not title:
        return None
    key = _free_key(session, owner_id, key)
    history = str(raw.get("history_id") or "").strip()
    applied = parse_announce(raw.get("applied_date")) if raw.get("applied_date") else None
    trial = models.Trial(
        owner_id=owner_id, source=models.TRIAL_SOURCE_MUSINSA, source_key=key[:200],
        url=f"{HISTORY_URL}/{history}" if history.isdigit() else HISTORY_URL,
        title=title, options=_one_line(raw.get("option"), 200), status=status, history_id=_history_number(raw),
        applied_at=applied or now(), announce_at=parse_announce(raw.get("announce_at")),
        note="무신사 응모 내역에서 가져옴(앱 밖에서 신청)",
    )
    session.add(trial)
    session.flush()
    return trial


def _match(session: Session, owner_id: int | None, raw: dict, used: set[int] | None = None) -> models.Trial | None:
    """신청 번호(전에 맞춘 카드의 history_id) → trial_id → event_id(source_key) → 응모 내역 고유값(가져온 줄) → 제목 정확 일치 순.
    그 주인의 체험단만. 다른 신청 번호와 이미 이어진 카드는 이 줄의 짝으로 고르지 않는다.

    used: 이번 확인에서 이미 다른 줄에 맞춘 카드 번호. 신청일+상품명 키·제목으로 맞출 때는 이 카드를 건너뛴다
    (같은 날 같은 상품 두 줄이 한 카드에 붙지 않게)."""
    used = used if used is not None else set()
    # 신청 번호를 이미 아는 카드(전에 맞춘 카드, 인계 기록 18)가 가장 확실하다. Aside에 넘기는 목록에서 빠진 카드도 맞는다
    number = _history_number(raw)
    if number:
        trial = session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.history_id == number,
        ).order_by(models.Trial.id).with_for_update()).first()
        if trial is not None:
            return trial
    trial_id = raw.get("trial_id")
    if isinstance(trial_id, str) and trial_id.strip().isdigit():
        trial_id = int(trial_id.strip())
    if isinstance(trial_id, int) and not isinstance(trial_id, bool):
        trial = session.get(models.Trial, trial_id, with_for_update=True)
        if trial is not None and trial.owner_id == owner_id and not _linked_elsewhere(trial, number):
            return trial
    event = _event_id(raw)
    if event:
        trial = session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
            models.Trial.source_key == event,
        ).with_for_update()).first()
        if trial is not None and not _linked_elsewhere(trial, number):
            return trial
    key = _history_key(raw)
    if key and _numbered_key(key):
        trial = session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
            models.Trial.source_key == key,
        ).with_for_update()).first()
        if trial is not None:
            return trial
    elif key:
        # 같은 키 묶음(<키>, <키>-2…) 중 이번에 아직 안 맞춘 카드. 결과가 같은 상태인 카드를 먼저
        family = [t for t in _key_family(session, owner_id, key) if t.id not in used]
        status = IMPORT_STATUS.get(raw.get("result"))
        trial = next((t for t in family if t.status == status), family[0] if family else None)
        if trial is not None:
            return trial
    title = _norm(raw.get("title"))
    if not title:
        return None
    same = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.title == title,
    ).order_by(models.Trial.id.desc()).with_for_update()) if t.id not in used and not _linked_elsewhere(t, number)]
    day = _applied_day(raw.get("applied_date"))
    if day is not None:
        # 신청일을 알면 그날 신청한 것만(같은 상품이 다시 열린 체험단의 응모가 예전 회차 카드에 붙지 않게, T8).
        # 신청일 기록이 없는 것은 아직 결과 전(신청함·확인 중)일 때만
        for trial in same:
            if trial.applied_at is not None and _kst_day(trial.applied_at) == day:
                return trial
        found = next((t for t in same if t.applied_at is None and t.status in TITLE_OPEN), None)
        return found if found is not None else _loose_match(session, owner_id, raw, day, used)
    # 신청일을 모르면 결과 전(신청함·확인 중)을 먼저, 그다음 최근 것(예전과 같음)
    return next((t for t in same if t.status in TITLE_OPEN), same[0] if same else None)


def _loose_match(session: Session, owner_id: int | None, raw: dict, day, used: set[int] = frozenset()) -> models.Trial | None:
    """정확한 제목이 없을 때 마지막 맞추기: 신청일이 같은 날이고 느슨한 제목이 같은 무신사 체험단 하나(T-full).
    둘 이상이면 옵션까지 같은 것 하나만. 그래도 애매하면 맞추지 않는다(다른 카드에 붙이는 것보다 가져오기가 낫다)."""
    title = loose_title(raw.get("title"))
    if not title:
        return None
    start = datetime.combine(day, datetime.min.time(), KST).astimezone(timezone.utc)
    rows = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        models.Trial.applied_at >= start - timedelta(hours=1), models.Trial.applied_at < start + timedelta(days=1, hours=1),
    ).with_for_update()) if t.applied_at is not None and _kst_day(t.applied_at) == day and loose_title(t.title) == title
            and not _linked_elsewhere(t, _history_number(raw))]
    if len(rows) > 1:
        option = loose_title(raw.get("option"))
        rows = [t for t in rows if option and loose_title(t.options) == option]
    # 애매함은 이번에 맞춘 카드까지 넣어 판단하고, 이미 다른 줄에 맞춘 카드에는 붙이지 않는다
    rows = [t for t in rows if t.id not in used]
    return rows[0] if len(rows) == 1 else None


TITLE_OPEN = (models.TRIAL_APPLIED, models.TRIAL_APPLYING)


def _applied_day(raw: Any):
    """응모 내역 카드의 신청일("YYYY-MM-DD") → 날짜. 못 읽으면 None."""
    try:
        return datetime.strptime(str(raw or "").strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


# 제목 닮음으로 맞출 때 응모 내역 결과별로 허용하는 앱 카드 상태(다른 결과를 이미 가진 카드에는 붙이지 않는다)
# ('신청 진행 중' 카드는 결과 반영 규칙(ingest)이 상태를 바꾸지 않으므로 후보에서 뺀다. 그런 카드는 dedupe.py로 정리)
FUZZY_STATUSES = {
    "pending": (models.TRIAL_APPLIED,),
    "not_selected": (models.TRIAL_APPLIED, models.TRIAL_NOT_SELECTED),
    "selected": (models.TRIAL_APPLIED, models.TRIAL_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED),
}


def _fuzzy_matches(session: Session, owner_id: int | None, rows: list[dict], used: set[int]) -> dict[int, models.Trial]:
    """정확히 못 맞춘 줄 → 앱으로 신청한 카드(체험단 번호 키), 제목 닮음으로(2026-11-25, 인계 기록 17-6).

    응모 내역 제목은 브랜드가 빠지거나 모델 번호·[꾸밈]이 붙어 앱 카드 제목과 글자가 달라 예전에는 새 카드로 가져와
    중복이 생겼다(11-25 seul 28·admin 7). 중복 정리(`dedupe.py`)와 같은 기준: 같은 신청일(한국 날짜), 닮음 MIN_SCORE 이상,
    2등보다 MARGIN 이상 앞서고 그 카드에도 이 줄이 1등(다른 줄이 MARGIN 안으로 따라오지 않음). 이번 확인에서 이미 맞춘 카드,
    응모 내역에서 가져온 카드(history-)는 후보가 아니다. 애매하면 맞추지 않는다(가져오기가 다른 카드에 붙이는 것보다 낫다).
    돌려주는 값: rows의 번호 → 카드."""
    cards = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        ~models.Trial.source_key.startswith(dedupe.HISTORY_PREFIX),
        models.Trial.history_id == "",  # 이미 다른 응모 내역 줄과 이어진 카드는 닮음 후보가 아니다
    ).with_for_update()) if t.id not in used]
    scores: dict[int, list[tuple[float, models.Trial]]] = {}
    for index, raw in enumerate(rows):
        day, allowed = _applied_day(raw.get("applied_date")), FUZZY_STATUSES.get(raw.get("result"), ())
        title = _norm(raw.get("title"))
        if day is None or not title or not allowed:
            continue
        same_day = [t for t in cards if t.status in allowed and t.applied_at is not None and _kst_day(t.applied_at) == day]
        found = sorted(((dedupe.score(title, t.title), t) for t in same_day), key=lambda x: -x[0])
        if found:
            scores[index] = found
    return _unique_best(scores)


def _unique_best(scores: dict[int, list[tuple[float, models.Trial]]]) -> dict[int, models.Trial]:
    """줄마다 닮음 순 카드 목록 → 확실한 짝만: 1등이 MIN_SCORE 이상, 2등보다 MARGIN 이상 앞서고, 그 카드에 다른 줄이
    MARGIN 안으로 따라오지 않는 것(`dedupe.py`와 같은 엄격함)."""
    matched: dict[int, models.Trial] = {}
    taken: set[int] = set()
    for index, found in scores.items():
        top, trial = found[0]
        second = found[1][0] if len(found) > 1 else 0.0
        if top < dedupe.MIN_SCORE or top - second < dedupe.MARGIN or trial.id in taken:
            continue
        rivals = [s for other, f in scores.items() if other != index for s, t in f if t.id == trial.id]
        if any(s > top - dedupe.MARGIN for s in rivals):
            continue
        matched[index] = trial
        taken.add(trial.id)
    return matched


# [앱에서 신청함]을 깜빡했을 수 있는 카드: 후보·신청 예정·신청 실패(이 카드들에 [앱에서 신청함] 버튼이 있다)
CANDIDATE_STATUSES = (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_FAILED)


def _candidate_matches(session: Session, owner_id: int | None, rows: list[dict], used: set[int]) -> dict[int, models.Trial]:
    """남은 줄 → [앱에서 신청함]을 안 누른 후보 카드, 제목 닮음으로(2026-11-25 A안, 무신사 신청이 앱 전용).

    후보에는 신청일이 없으므로 같은 신청일 대신: 카드가 응모 내역 신청일(한국 날짜) 이전에 만들어졌고, 마감을 알면 마감이
    신청일보다 앞서지 않은 것만(같은 상품이 다시 열린 회차의 새 후보에 예전 응모가 붙지 않게). 엄격함은 `_fuzzy_matches`와 같다."""
    cards = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        models.Trial.status.in_(CANDIDATE_STATUSES),
        ~models.Trial.source_key.startswith(dedupe.HISTORY_PREFIX),
        models.Trial.history_id == "",  # 이미 다른 응모 내역 줄과 이어진 카드는 닮음 후보가 아니다
    ).with_for_update()) if t.id not in used]
    if not cards:
        return {}
    scores: dict[int, list[tuple[float, models.Trial]]] = {}
    for index, raw in enumerate(rows):
        day, title = _applied_day(raw.get("applied_date")), _norm(raw.get("title"))
        if day is None or not title or raw.get("result") not in FUZZY_STATUSES:
            continue
        fits = [t for t in cards if _kst_day(t.created_at) <= day
                and (t.apply_end is None or _kst_day(t.apply_end) >= day)]
        found = sorted(((dedupe.score(title, t.title), t) for t in fits), key=lambda x: -x[0])
        if found:
            scores[index] = found
    return _unique_best(scores)


def _adopt_candidate(trial: models.Trial, raw: dict) -> None:
    """후보 카드를 응모 내역 줄의 신청으로: 신청함 + 응모 내역의 신청일(결과는 ingest가 이어서 반영)."""
    trial.status = models.TRIAL_APPLIED
    trial.applied_at = parse_announce(raw.get("applied_date")) or now()
    note = "무신사 앱에서 신청(결과 확인이 응모 내역으로 신청함 표시)"
    if note not in (trial.note or ""):
        trial.note = ((trial.note or "").rstrip() + "\n" + note).strip()


def _free_cards(session: Session, owner_id: int | None) -> list[models.Trial]:
    """신청 번호를 아직 모르는(history_id 빈 칸) 앱 카드: 응모 내역의 어느 줄과도 아직 이어지지 않은 신청."""
    return list(session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        ~models.Trial.source_key.startswith(dedupe.HISTORY_PREFIX),
        models.Trial.history_id == "", models.Trial.applied_at.is_not(None),
        models.Trial.status.in_((models.TRIAL_APPLIED, *AFTER_STATUSES)),
    ).order_by(models.Trial.id)))


def _pair_by_elimination(orphans: list[dict], free: list[models.Trial]) -> dict[int, models.Trial]:
    """full 전용: 날마다 못 맞춘 줄 수와 남은 카드 수가 같으면 그날은 남은 것끼리 짝이다(세 탭을 끝까지 읽었으므로).
    줄·카드가 여럿이면 제목 닮음 높은 순으로 하나씩 잇는다(결과가 맞지 않는 상태의 카드와는 잇지 않는다).
    돌려주는 값: orphans의 번호 → 카드."""
    rows_by_day: dict[Any, list[int]] = {}
    for index, raw in enumerate(orphans):
        day = _applied_day(raw.get("applied_date"))
        if day is not None:
            rows_by_day.setdefault(day, []).append(index)
    plan: dict[int, models.Trial] = {}
    for day, indexes in rows_by_day.items():
        cards = [t for t in free if _kst_day(t.applied_at) == day]
        if len(cards) != len(indexes):
            continue
        pairs = sorted(((dedupe.score(_norm(orphans[i].get("title")), t.title), i, t) for i in indexes for t in cards
                        if t.status in FUZZY_STATUSES.get(orphans[i].get("result"), ())),
                       key=lambda x: (-x[0], x[1], x[2].id))
        taken: set[int] = set()
        for _, index, trial in pairs:
            if index not in plan and trial.id not in taken:
                plan[index] = trial
                taken.add(trial.id)
    return plan


def _settle_orphans(session: Session, check: models.TrialCheck, orphans: list[dict], used: set[int],
                    summary: dict, read_all: bool = False) -> list[tuple[dict, models.Trial]]:
    """어떤 방법으로도 못 맞춘 줄 처리. 원칙: 앱에 같은 날 짝이 될 수 있는 카드가 남아 있으면 새 카드를 만들지 않는다.

    중복이 반복된 원인(인계 기록 18, 2026-11-25 admin 12장·11-26 seul 59장·admin 2장): 응모 내역 제목은 영어·다른
    표기라(`Throat Latch Trench Coat` ↔ `스루우 래치 트렌치 코트`) Aside가 trial_id를 주지 않으면 서버의 닮음 맞추기도
    자주 실패하는데, Aside가 받는 앱 카드 목록은 한도(incremental 60장, 명령줄 길이)로 잘리고, 못 맞춘 줄은 무조건
    '앱에 없던 카드'로 만들었다. 이제 같은 날 아직 번호가 없는(=짝을 못 찾은) 앱 카드가 있으면:
    - full(세 탭을 끝까지 읽음)에서 그날 못 맞춘 줄 수와 남은 카드 수가 같으면 남은 것끼리 잇는다(`_pair_by_elimination`).
    - 그 밖에는 새 카드를 만들지 않고 미룬다(held). 결과 메시지·개수 불일치 메일로 드러나고 `dedupe.py --pair`로 잇는다.
    같은 날 남은 카드가 없을 때만 앱 밖에서 신청한 것으로 보고 가져온다.
    read_all: 세 탭을 끝까지 읽은 결과(full, 예전 연결기가 full처럼 읽은 sync). 그때만 남은 것끼리 잇는다
    (sync는 차이만 읽어 그날 줄이 다 오지 않는다)."""
    free = [t for t in _free_cards(session, check.owner_id) if t.id not in used]
    plan = _pair_by_elimination(orphans, free) if read_all else {}
    out: list[tuple[dict, models.Trial]] = []
    for index, raw in enumerate(orphans):
        # 앞에서 가져온 줄과 같은 신청 번호가 또 오면 그 카드에 붙인다(같은 키로 두 번 만들지 않게)
        trial = _match(session, check.owner_id, raw, used)
        if trial is None and (trial := plan.get(index)) is not None and trial.id not in used:
            summary["paired"] += 1
        elif trial is None:
            day, allowed = _applied_day(raw.get("applied_date")), FUZZY_STATUSES.get(raw.get("result"), ())
            if day is not None and any(t.id not in used and t.status in allowed and _kst_day(t.applied_at) == day
                                       for t in free):
                summary["held"] += 1
                continue
            trial = _import(session, check.owner_id, raw, raw["result"])
            if trial is None:
                summary["unmatched"] += 1
                continue
            summary["imported"] += 1
        used.add(trial.id)
        out.append((raw, trial))
    return out


def ingest(session: Session, check: models.TrialCheck, items: list[Any], read_all: bool | None = None) -> dict:
    """읽어 온 줄을 체험단에 반영한다. 돌려주는 값은 개수 요약.

    1차: 정확히 맞출 수 있는 줄(trial_id·체험단 번호·신청 번호·제목). 2차: 남은 줄을 제목 닮음으로 앱 카드에 맞추고
    (`_fuzzy_matches`), 후보 카드에 맞추고, 그래도 없으면 `_settle_orphans`(같은 날 남은 카드가 없을 때만 가져옴).
    1차를 먼저 끝내야 정확한 짝이 있는 카드를 닮음이 가로채지 않는다.
    read_all: 세 탭을 끝까지 읽었는지(없으면 작업 mode가 full인지로 정한다)."""
    if read_all is None:
        read_all = _mode(check) == "full"
    summary = {"selected": 0, "not_selected": 0, "pending": 0, "unknown": 0, "unmatched": 0, "invalid": 0, "updated": 0,
               "to_selected": 0, "to_not_selected": 0, "imported": 0, "fuzzy": 0,
               "from_candidate": 0, "held": 0, "paired": 0, "win_read": 0, "due_filled": 0, "image_filled": 0}
    checked_at = now()
    used: set[int] = set()  # 이번 확인에서 이미 맞춘 카드(같은 날 같은 상품 두 줄을 한 카드에 붙이지 않게)
    matched: list[tuple[dict, models.Trial]] = []
    left: list[dict] = []
    for raw in items:
        if not isinstance(raw, dict) or raw.get("result") not in RESULTS:
            summary["invalid"] += 1
            continue
        trial = _match(session, check.owner_id, raw, used)
        if trial is None:
            left.append(raw)
            continue
        used.add(trial.id)
        matched.append((raw, trial))
    fuzzy = _fuzzy_matches(session, check.owner_id, left, used)
    used |= {t.id for t in fuzzy.values()}  # 남은 줄의 다시 맞추기·가져오기가 닮음으로 맞춘 카드에 붙지 않게
    rest = [i for i in range(len(left)) if i not in fuzzy]
    found = _candidate_matches(session, check.owner_id, [left[i] for i in rest], used)
    candidates = {rest[i]: t for i, t in found.items()}
    used |= {t.id for t in candidates.values()}
    orphans: list[dict] = []
    for index, raw in enumerate(left):
        trial = fuzzy.get(index)
        if trial is not None:
            summary["fuzzy"] += 1
        elif (trial := candidates.get(index)) is not None:
            _adopt_candidate(trial, raw)
            summary["from_candidate"] += 1
        else:
            orphans.append(raw)
            continue
        matched.append((raw, trial))
    matched += _settle_orphans(session, check, orphans, used, summary, read_all)
    linked = {t.history_id for _, t in matched if t.history_id}
    for raw, trial in matched:
        result = raw["result"]
        summary[result] += 1
        # 맞춘 카드에 신청 번호를 남겨 다음 확인부터 번호로 바로 맞춘다(인계 기록 18). 이미 다른 번호가 있으면 그대로
        number = _history_number(raw)
        if number and not trial.history_id and number not in linked:
            trial.history_id = number
            linked.add(number)
        # 응모 내역 카드의 발표일로 빈 발표일만 채운다(이미 있으면 그대로)
        if trial.announce_at is None:
            announce = parse_announce(raw.get("announce_at"))
            if announce is not None:
                trial.announce_at = announce
        # 당첨 카드의 후기 마감('26.12.07까지 후기 등록 필수'). 읽은 값이 있을 때만 바꾸고 빈 값으로 덮지 않는다
        # (docs/tasks/musinsa-trial-review.md). 연도 없는 날짜는 확인 시각 기준 가장 가까운 앞날
        review_due = parse_review_due(raw.get("review_due"), checked_at)
        if review_due is not None:
            if trial.review_due_at is None:
                summary["due_filled"] += 1
            trial.review_due_at = review_due
        if raw.get("tab") == "당첨" and result == "selected":
            summary["win_read"] += 1
            if _fill_from_win(trial, raw):
                summary["image_filled"] += 1
        if result in ("selected", "not_selected") and trial.status == models.TRIAL_APPLIED:
            trial.status = models.TRIAL_SELECTED if result == "selected" else models.TRIAL_NOT_SELECTED
            summary["updated"] += 1
            summary["to_" + result] += 1
        trial.result_checked_at = checked_at
        trial.result_note = _one_line(raw.get("note"), 500) or RESULT_LABELS[result]
    return summary


def _fill_from_win(trial: models.Trial, raw: dict) -> bool:
    """당첨 탭 카드에서 상품 이미지와 무신사가 정한 옵션을 채운다(docs/tasks/musinsa-trial-review.md).
    이미지는 상품 번호를 알 수 있는 goods_img 주소일 때만, 지금 값이 비었거나 goods_img가 아닐 때만 바꾼다.
    옵션은 당첨이 정해졌으니 신청 우선순위 문구 대신 실제 옵션으로 바꾼다. 빈 값으로는 덮지 않는다.
    사진 주소를 새로 채웠으면 True."""
    image = str(raw.get("image_url") or "").strip()
    filled = False
    if (len(image) <= 1000 and image.startswith("https://") and musinsa_product_url(image)
            and not musinsa_product_url(trial.image_url)):
        trial.image_url = image
        filled = True
    option = _one_line(raw.get("option"), MAX_OPTIONS_CHARS)
    if option:
        trial.options = option
    return filled


TAB_NAMES = ("전체", "신청", "당첨", "종료")
APP_GROUPS = {"신청": (models.TRIAL_APPLIED, "applying"),
              "당첨": (models.TRIAL_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED),
              "종료": (models.TRIAL_NOT_SELECTED,)}


def app_counts(session: Session, owner_id: int | None) -> dict[str, int]:
    """무신사 탭과 같은 묶음으로 센 앱 개수(신청함 / 선정 이후 / 미선정)."""
    counts = {}
    for name, statuses in APP_GROUPS.items():
        counts[name] = session.scalar(select(func.count()).select_from(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.status.in_(statuses))) or 0
    counts["전체"] = sum(counts.values())
    return counts


def compare_line(musinsa: dict, app: dict) -> str:
    if not musinsa:
        return ""
    pairs = [f"{name} {musinsa.get(name, '?')}/{app.get(name, 0)}" for name in TAB_NAMES]
    same = all(musinsa.get(name) == app.get(name) for name in TAB_NAMES if name in musinsa)
    return "무신사/앱 개수: " + " · ".join(pairs) + (" (일치)" if same else " (다름)")


def _not_seen_text(rows: list[dict]) -> str:
    shown = ", ".join(f"#{r['id']}({r['history_id']})" for r in rows[:NOT_SEEN_SHOWN])
    return shown + (" 등" if len(rows) > NOT_SEEN_SHOWN else "")


def summary_message(summary: dict, found: int, note: str) -> str:
    sync = summary.get("mode") == SYNC_MODE and summary.get("read_mode") == SYNC_MODE
    if sync:
        read = summary.get("read_tabs") or {}
        parts = ["차이만 맞추기: " + (" · ".join(f"{tab} 탭 {n}장 읽음" for tab, n in read.items())
                                     if read else "다른 탭이 없어 읽지 않음")]
        parts += [f"당첨 {summary['to_selected']}", f"미당첨 {summary['to_not_selected']}"]
        labels = (("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    elif summary.get("mode") == "incremental" and summary.get("win_only"):
        parts = [f"당첨 카드 정보 확인: 당첨 {summary.get('win_read', 0)}장 읽음",
                 f"후기 마감 채움 {summary.get('due_filled', 0)}", f"사진 주소 채움 {summary.get('image_filled', 0)}"]
        labels = (("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    elif summary.get("mode") == "incremental":
        parts = [f"발표 완료 {summary.get('targets', 0)}개 확인", f"당첨 {summary['to_selected']}",
                 f"미당첨 {summary['to_not_selected']}", f"발표 대기 {summary.get('still_pending', 0)}"]
        missing = summary.get("missing_ids") or []
        if missing:
            shown = ", ".join(f"#{i}" for i in missing[:MISSING_SHOWN]) + (" 등" if len(missing) > MISSING_SHOWN else "")
            parts.append(f"못 찾음 {len(missing)}개({shown}, 다음 확인에서 다시 찾아요)")
        labels = (("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    else:
        head = "차이만 맞추기(예전 연결기라 세 탭을 모두 읽음): " if summary.get("mode") == SYNC_MODE else ""
        parts = [f"{head}응모 내역 {found}줄 확인", f"당첨 {summary['selected']}", f"미당첨 {summary['not_selected']}"]
        labels = (("pending", "발표 전"), ("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    parts += [f"{label} {summary[key]}" for key, label in labels if summary.get(key)]
    if summary.get("updated") and summary.get("mode") != "incremental":
        parts.append(f"상태 바꾼 체험단 {summary['updated']}개")
    if not summary.get("win_only"):
        if summary.get("due_filled"):
            parts.append(f"후기 마감 채움 {summary['due_filled']}")
        if summary.get("image_filled"):
            parts.append(f"사진 주소 채움 {summary['image_filled']}")
    if summary.get("fuzzy"):
        parts.append(f"제목이 닮아 앱 카드에 맞춤 {summary['fuzzy']}개")
    if summary.get("from_candidate"):
        parts.append(f"[앱에서 신청함]을 안 누른 후보 {summary['from_candidate']}개를 신청함으로 맞춤")
    if summary.get("imported"):
        parts.append(f"앱에 없던 {summary['imported']}개 가져옴")
    if summary.get("held"):
        parts.append(f"같은 날 아직 짝 없는 앱 카드가 있어 새로 만들지 않은 줄 {summary['held']}개(중복 방지)")
    if summary.get("paired"):
        parts.append(f"같은 날 남은 줄과 카드를 이어 맞춤 {summary['paired']}개")
    not_seen = summary.get("not_seen") or []
    if not_seen:
        parts.append(f"무신사에서 못 본 앱 카드 {len(not_seen)}장({_not_seen_text(not_seen)}, 자동으로 바꾸지 않음)")
    message = " · ".join(parts)
    compare = compare_line(summary.get("musinsa_counts") or {}, summary.get("app_counts") or {})
    if compare:
        message += " · " + compare
    if note:
        message += f" · Aside 메모: {note}"
    return message[:2000]


def _mismatch_key(summary: dict) -> str:
    """무신사/앱 탭 숫자가 다르면 그 차이를 나타내는 글자(같은 차이인지 비교용), 같거나 숫자가 없으면 ""."""
    musinsa, app = summary.get("musinsa_counts") or {}, summary.get("app_counts") or {}
    if not musinsa or all(musinsa.get(n) == app.get(n) for n in TAB_NAMES if n in musinsa):
        return ""
    return " ".join(f"{n}{musinsa.get(n, '?')}/{app.get(n, 0)}" for n in TAB_NAMES)


def _mismatch_mail(session: Session, check: models.TrialCheck, summary: dict) -> tuple[str, str] | None:
    """결과 확인 뒤 무신사/앱 개수가 다르면 그 계정에 메일 한 번. 같은 차이로는 하루(한국 날짜) 한 번만.
    보냈으면 summary['mismatch_mailed']에 차이를 남긴다(다음 확인이 같은 날 같은 차이면 보내지 않음)."""
    key = _mismatch_key(summary)
    if not key:
        return None
    today = _kst_day(now())
    for row in session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == check.owner_id, models.TrialCheck.id != check.id,
        models.TrialCheck.status == "done", models.TrialCheck.finished_at >= now() - timedelta(days=2),
    )):
        result = row.result if isinstance(row.result, dict) else {}
        if result.get("mismatch_mailed") == key and row.finished_at and _kst_day(row.finished_at) == today:
            return None
    summary["mismatch_mailed"] = key
    lines = [compare_line(summary.get("musinsa_counts") or {}, summary.get("app_counts") or {})]
    missing = summary.get("missing_ids") or []
    if missing:
        shown = ", ".join(f"#{i}" for i in missing[:MISSING_SHOWN]) + (" 등" if len(missing) > MISSING_SHOWN else "")
        lines.append(f"이번에 못 찾은 신청 {len(missing)}개({shown})는 다음 확인에서 다시 찾아요.")
    not_seen = summary.get("not_seen") or []
    if not_seen:
        lines.append(f"무신사 응모 내역에서 못 본 앱 카드 {len(not_seen)}장({_not_seen_text(not_seen)})은 "
                     "자동으로 바꾸지 않았어요. 중복이면 관리 명령(dedupe --pair)으로 정리해요.")
    if summary.get("mode") == SYNC_MODE:
        lines.append("차이만 맞추기로도 맞지 않았어요. 체험단 화면의 [전체 다시 맞추기]로 맞출 수 있어요"
                     "(세 탭을 끝까지 읽어 오래 걸려요).")
    else:
        lines.append("체험단 화면의 [차이만 맞추기]로 맞출 수 있어요(개수가 다른 탭만 차이만큼 읽어요). "
                     "그래도 다르면 [전체 다시 맞추기]가 보여요.")
    return "체험단 결과 확인 · 무신사와 앱의 개수가 달라요", "\n".join(lines)


def _read_tabs(items: list[Any]) -> dict[str, int]:
    """sync: 탭별로 읽어 온 줄 수(메시지 '신청 탭 2장 읽음'). 탭 순서는 무신사 화면 순서."""
    counts = {tab: 0 for tab in TAB_NAMES[1:]}
    for raw in items:
        if isinstance(raw, dict) and raw.get("tab") in counts:
            counts[raw["tab"]] += 1
    return {tab: n for tab, n in counts.items() if n}


def _not_seen(session: Session, owner_id: int | None, numbers: list[Any], items: list[Any]) -> list[dict]:
    """sync: 끝까지 읽은 탭에서 못 본 앱 신청 번호 → 그 주인의 카드(번호·trial_id). 다른 탭에서 읽어 온 번호와
    앱에 없는 번호는 뺀다. 자동으로 상태를 바꾸지 않는다(사람이 dedupe --pair로 정리)."""
    seen = {_history_number(raw) for raw in items if isinstance(raw, dict)}
    wanted = []
    for value in numbers:
        number = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
        if number.isdigit() and len(number) <= 20 and number not in seen and number not in wanted:
            wanted.append(number)
    if not wanted:
        return []
    rows = session.execute(select(models.Trial.id, models.Trial.history_id).where(
        models.Trial.owner_id == owner_id, models.Trial.history_id.in_(wanted),
    ).order_by(models.Trial.id)).all()
    return [{"id": row.id, "history_id": row.history_id} for row in rows]


@agent_router.post("/{check_id}/result", dependencies=[Depends(authenticate_agent)])
def submit_result(check_id: int, data: ResultInput, session: Session = Depends(get_session)) -> dict:
    check = _owned(session, check_id, data.claim_token)
    if check.status == "cancelled":
        return {"accepted": False, "check": output(check)}
    if check.status == "done" or (check.status == "failed" and (check.result or {}).get("nothing_read")):
        return {"accepted": True, "check": output(check)}  # 응답 유실로 다시 보낸 결과
    if check.status != "running":
        raise HTTPException(409, "이미 끝난 결과 확인 작업이에요")
    mode = _mode(check)
    if mode == LOGIN_MODE:
        return _finish_login_check(session, check, data)
    musinsa_counts = {name: int(value) for name, value in (data.tab_counts or {}).items()
                      if name in TAB_NAMES and isinstance(value, int) and 0 <= value < 100000}
    if not data.items and not musinsa_counts:
        return _finish_nothing_read(session, check, data)
    target_ids = [i for i in (check.result or {}).get("target_ids", []) if isinstance(i, int)]
    read_mode = data.read_mode if data.read_mode in MODES else ""
    # 세 탭을 끝까지 읽었는가: full, 또는 sync 작업을 예전 연결기가 full처럼 읽은 것(read_mode 없음)
    read_all = mode == "full" or (mode == SYNC_MODE and read_mode != SYNC_MODE)
    summary = ingest(session, check, data.items, read_all=read_all)
    session.flush()
    summary["mode"] = mode
    if mode == SYNC_MODE:
        summary["read_mode"] = read_mode or "full"
        summary["read_tabs"] = _read_tabs(data.items)
        summary["not_seen"] = _not_seen(session, check.owner_id, data.not_seen, data.items)
    if mode == "incremental":
        summary["win_only"] = bool((check.result or {}).get("win_only"))
        summary["targets"] = len(target_ids)
        # 그대로 신청함인 대상: 발표일을 아는 것은 '못 찾음'(읽은 범위에 없었음, 다음 확인에서 다시 찾음), 모르는 것은 '발표 대기'
        left = session.execute(select(models.Trial.id, models.Trial.announce_at).where(
            models.Trial.id.in_(target_ids or [-1]), models.Trial.status == models.TRIAL_APPLIED,
        ).order_by(models.Trial.id.desc())).all()
        summary["missing_ids"] = [row.id for row in left if row.announce_at is not None]
        summary["still_pending"] = len(left) - len(summary["missing_ids"])
    summary["musinsa_counts"] = musinsa_counts
    summary["app_counts"] = app_counts(session, check.owner_id)
    found = len(data.items) - summary["invalid"]
    mail = _mismatch_mail(session, check, summary)
    check.found, check.updated, check.result = found, summary["updated"], summary
    check.aside_session = _one_line(data.session_id, 80)
    _finish(check, "done", summary_message(summary, found, _one_line(data.message, 300)))
    logins.report(session, check.owner_id, logins.MUSINSA, True, "응모 내역을 읽음")
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "결과를 저장하는 중에 다른 변경과 겹쳤어요. 다시 보내 주세요") from None
    logger.info("trial check done: %d updated", summary["updated"],
                extra={"job_id": f"check-{check.id}", "stage": "check_result"})
    if mail:
        logins.notify_user(session, check.owner_id, mail[0], mail[1], href="/trials")
    return {"accepted": True, "check": output(check)}


NOTHING_READ_MESSAGE = "확인하지 못했어요: 응모 내역에서 아무것도 읽지 못했어요"


def _finish_nothing_read(session: Session, check: models.TrialCheck, data: "ResultInput") -> dict:
    """줄도 탭 숫자도 없는 '성공' 답은 실패로 닫는다(2026-12-02). 읽은 것이 없으니 로그인됨으로 기록하지 않고,
    done이 아니라서 보안 확인 막힘(blocked.last_success_at)도 풀지 않는다. 보안 확인 실패(result.challenge)는 아니다."""
    note = _one_line(data.message, 300)
    check.aside_session = _one_line(data.session_id, 80)
    check.result = {**(check.result or {}), "nothing_read": True}
    _finish(check, "failed", NOTHING_READ_MESSAGE + (f" · Aside 메모: {note}" if note else ""))
    logins.report(session, check.owner_id, logins.MUSINSA, None)
    session.commit()
    logger.warning("trial check read nothing", extra={"job_id": f"check-{check.id}", "stage": "check_result"})
    return {"accepted": True, "check": output(check)}


@agent_router.post("/{check_id}/fail", dependencies=[Depends(authenticate_agent)])
def fail_check(check_id: int, data: FailInput, session: Session = Depends(get_session)) -> dict:
    check = _owned(session, check_id, data.claim_token)
    mail = None
    if check.status in ACTIVE:
        check.aside_session = _one_line(data.session_id, 80)
        prefix = "로그인 확인 실패: " if check.trigger == LOGIN_TRIGGER else "확인하지 못했어요: "
        detail = _one_line(data.message, 1500) or "알 수 없는 오류"
        # 예전 연결기는 보안 확인도 '로그인·인증'(login=False)으로 보낸다: 문구로도 알아본다
        challenge = data.challenge or (data.login is not True and bool(CHALLENGE_RE.search(data.message or "")))
        if challenge:
            login_check = check.trigger == LOGIN_TRIGGER
            # 막힘이 새로 시작되면 메일 한 번(로그인 확인은 사용자가 화면 앞에 있으니 메일 없이 화면 메시지만)
            mail = blocked.starts_block(session, check.owner_id) and not login_check
            check.result = {**(check.result or {}), "challenge": True, **({"challenge_mailed": True} if mail else {})}
            _finish(check, "failed", (prefix + LOGIN_CHALLENGE_MESSAGE if login_check else prefix + CHALLENGE_MESSAGE)
                    + " · " + detail)
            # 로그인은 된 상태다(보안 확인 화면은 로그인 풀림이 아님): 로그인 상태는 확인 시각만 남기고 그대로
            logins.report(session, check.owner_id, logins.MUSINSA, None)
        else:
            _finish(check, "failed", prefix + detail)
            logins.report(session, check.owner_id, logins.MUSINSA, data.login, _one_line(data.message, 300))
        session.commit()
        logger.warning("trial check failed", extra={"job_id": f"check-{check.id}", "stage": "check_fail"})
    if mail:
        blocked.mail(session, check.owner_id)
    return {"check": output(check)}


def _finish_login_check(session: Session, check: models.TrialCheck, data: "ResultInput") -> dict:
    """로그인 확인 작업의 답. logged_in이 True면 상태를 풀고(그날 미뤄진 자동 고르기·결과 확인은 다음 claim에 바로 생긴다),
    아니면 풀린 채로 둔다."""
    note = _one_line(data.message, 300)
    check.aside_session = _one_line(data.session_id, 80)
    if data.logged_in is not True and CHALLENGE_RE.search(data.message or ""):
        # 예전 연결기는 보안 확인 화면도 logged_in=false로 답한다: 로그인 풀림으로 처리하지 않는다(막힘은 그대로)
        check.result = {**(check.result or {}), "logged_in": None, "challenge": True}
        _finish(check, "failed", "로그인 확인 실패: " + LOGIN_CHALLENGE_MESSAGE + (f" · {note}" if note else ""))
        logins.report(session, check.owner_id, logins.MUSINSA, None)
        session.commit()
        return {"accepted": True, "check": output(check)}
    check.result = {**(check.result or {}), "logged_in": data.logged_in}
    if data.logged_in:
        _finish(check, "done", "무신사 로그인이 확인됐어요" + (f" · {note}" if note else ""))
    else:
        _finish(check, "failed", "로그인 확인 실패: 아직 로그인 화면이에요" + (f" · {note}" if note else ""))
    logins.report(session, check.owner_id, logins.MUSINSA, data.logged_in, note or "로그인 확인 작업")
    if data.logged_in:
        session.flush()
        catchup = catchup_jobs(session, check.owner_id)
        if catchup:
            check.message = ("확인됐어요. 밀린 일을 이어서 돌려요: " + " · ".join(catchup))[:2000]
            check.result = {**check.result, "catchup": catchup}
    session.commit()
    logger.info("trial login check: %s", data.logged_in, extra={"job_id": f"check-{check.id}", "stage": "login_check"})
    return {"accepted": True, "check": output(check)}


def catchup_jobs(session: Session, owner_id: int | None) -> list[str]:
    """로그인 확인이 통과한 뒤 다음 claim에서 바로 생길 자동 작업 이름(고르기 → 결과 확인 순서). 메시지용."""
    from app.trials import daily, settings as trial_settings  # daily → picks → checks 순환을 피한다

    user = session.get(models.User, owner_id) if owner_id is not None else None
    if user is None:
        return []
    current = now()
    names = []
    pick_at = daily.next_daily_pick_at(session, user, trial_settings.get_row(session, user.id))
    if pick_at is not None and pick_at <= current and not session.scalar(select(models.TrialPick.id).where(
        models.TrialPick.owner_id == user.id, models.TrialPick.active_slot == 1,
    )):
        names.append("고르기")
    check_at = next_daily_at(session, user)
    if check_at is not None and check_at <= current and (due_trials(session, user.id, current) or win_gaps(session, user.id)):
        names.append("결과 확인")
    return names


# ---------------------------------------------------------------- [다시 로그인했어요] (docs/tasks/login-state.md)

def _latest_login_check(session: Session, owner_id: int) -> models.TrialCheck | None:
    return session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == owner_id, models.TrialCheck.trigger == LOGIN_TRIGGER,
    ).order_by(models.TrialCheck.id.desc()).limit(1)).first()


@router.get("/login")
def current_login_check(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """무신사 로그인 상태(service_logins)와 마지막 로그인 확인 작업. 체험단 화면 배너가 본다."""
    expire_stale(session)
    row = logins.get(session, user.id, logins.MUSINSA)
    check = _latest_login_check(session, user.id)
    return {"state": row.state if row else models.LOGIN_UNKNOWN, "detail": row.detail if row else "",
            "changed_at": _utc(row.changed_at).isoformat() if row and row.changed_at else None,
            "check": output(check) if check else None, "connected": online(session),
            "has_aside_profile": bool(user.aside_profile),
            # 보안 확인 막힘(blocked.py): 화면이 차분한 안내 띠와 [체크 통과했어요]를 보인다
            **blocked.view(session, user.id)}


@router.post("/login", status_code=201)
def request_login_check(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """[다시 로그인했어요]: Aside가 무신사 응모 내역 화면을 열어 로그인 여부만 확인한다(읽기만, 입력 없음)."""
    expire_stale(session)
    if not user.aside_profile:
        raise HTTPException(409, NO_PROFILE)
    active = session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == user.id, models.TrialCheck.active_slot == 1,
    )).first()
    if active is not None:
        if active.trigger == LOGIN_TRIGGER:
            return output(active)  # 이미 확인 중
        raise HTTPException(409, "결과 확인이 돌고 있어요. 끝나면 로그인 상태도 함께 확인돼요")
    if not online(session):
        raise HTTPException(503, "PC 실행기가 연결되지 않았어요. PC에서 실행기를 먼저 켜 주세요")
    current = now()
    check = models.TrialCheck(owner_id=user.id, status="queued", trigger=LOGIN_TRIGGER, active_slot=1,
                              created_at=current, updated_at=current,
                              message="Aside가 무신사 로그인을 확인하려고 기다리는 중이에요", result={"mode": LOGIN_MODE})
    session.add(check)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, BUSY_MESSAGE) from None
    logger.info("trial login check queued", extra={"job_id": f"check-{check.id}", "stage": "login_check_queued"})
    return output(check)


# ---------------------------------------------------------------- 관리 명령

def start_for(session: Session, username: str, mode: str) -> models.TrialCheck:
    """관리 명령용: 그 계정의 결과 확인 작업을 화면 [결과 확인]/[차이만 맞추기]/[전체 다시 맞추기]와 같은 검사로 만든다.
    거절하면 HTTPException(detail = 이유). 화면 검사에 더해 무신사 로그인이 풀렸거나 사용 중지 계정이면 거절한다."""
    from app.trials.executions import LOGIN_LOST_MESSAGE

    user = session.scalars(select(models.User).where(models.User.username == username)).first()
    if user is None:
        raise HTTPException(404, f"그 아이디의 계정이 없어요: {username}")
    if user.disabled:
        raise HTTPException(409, "사용 중지된 계정이에요")
    if not user.aside_profile:
        raise HTTPException(409, NO_PROFILE)
    if logins.is_lost(session, user.id, logins.MUSINSA):
        raise HTTPException(409, LOGIN_LOST_MESSAGE)
    created = create_check(CreateInput(mode=mode), session=session, user=user)
    return session.get(models.TrialCheck, created["id"])


def main(argv=None) -> int:
    """python -m app.trials.checks start --username <아이디> --mode incremental|sync|full
    만들면 작업 번호를 출력하고 0, 거절하면 이유를 출력하고 1."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="python -m app.trials.checks", description="체험단 결과 확인 관리 명령")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="계정의 결과 확인 작업 만들기(화면 버튼과 같은 검사)")
    start.add_argument("--username", required=True)
    start.add_argument("--mode", choices=MODES, default="incremental")
    args = parser.parse_args(argv)

    from app.db import SessionLocal, init_db

    init_db()
    with SessionLocal() as session:
        try:
            check = start_for(session, args.username, args.mode)
        except HTTPException as exc:
            print(f"거절: {exc.detail}", file=sys.stderr)
            return 1
        print(f"결과 확인 작업을 만들었어요: id={check.id} mode={args.mode} 계정={args.username}")
        print(check.id)
    return 0


if __name__ == "__main__":
    import sys as _sys

    _sys.stdout.reconfigure(encoding="utf-8")
    _sys.stderr.reconfigure(encoding="utf-8")
    _sys.exit(main())
