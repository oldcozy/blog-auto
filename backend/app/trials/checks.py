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

import hmac
import logging
import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.auth import current_user
from app.db import get_session
from app import agent_claims as claim_keys
from app.trials import blocked, check_common, pause
from app.agent_common import NO_PROFILE, authenticate_agent, enabled, online, owner_profile
from app.timeutil import kst_date as _kst_day
from app.trials.executions import IN_AGENT
from app.trials.picks import _one_line
from app.trials.schemas import _utc

# 2026-12-02 이 파일을 넷으로 나눴다(동작 그대로). 옮긴 이름은 예전 경로(`checks.이름`)로도 쓸 수 있게 다시 내보낸다.
# 시계는 check_common.now() 한 곳이다. 여기의 `now`는 예전 이름일 뿐이라 바꿔 끼워도 효과가 없다(check_common.now를 바꾼다).
# 마찬가지로 옮긴 함수가 읽는 상수(MAX_TRIALS 등)를 바꿔 끼울 때는 그 함수가 있는 모듈의 것을 바꾼다.
from app.trials.check_common import now  # noqa: F401
from app.trials.check_common import (  # noqa: F401
    MODES, SYNC_MODE, LOGIN_TRIGGER, LOGIN_MODE, AFTER_STATUSES, _mode,
)
from app.trials.history_match import (  # noqa: F401
    RESULTS, RESULT_LABELS, _norm, HISTORY_URL, IMPORT_STATUS, _history_key, _numbered_key, _history_number,
    _linked_elsewhere, _key_family, _free_key, _import, _match, _loose_match, TITLE_OPEN, _applied_day,
    FUZZY_STATUSES, _fuzzy_matches, _unique_best, CANDIDATE_STATUSES, _candidate_matches, _adopt_candidate,
    _free_cards, _pair_by_elimination, _settle_orphans, ingest, _fill_from_win,
)
from app.trials.check_report import (  # noqa: F401
    NOT_SEEN_SHOWN, MISSING_SHOWN, TAB_NAMES, APP_GROUPS, app_counts, compare_line, _not_seen_text,
    summary_message, _mismatch_key, _mismatch_mail, _read_tabs, _not_seen,
)
from app.trials.check_schedule import (  # noqa: F401
    MAX_TRIALS, DAILY_INTERVAL, MAX_KNOWN, WIN_FILL_STATUSES, applied_trials, due_trials, win_gaps,
    earliest_announce, known_rows, _history_of, sync_rows, _auto_check_on, _daily_due, next_daily_at,
    ensure_daily, catchup_jobs,
)

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials/checks", tags=["trial-checks"])
agent_router = APIRouter(prefix="/api/trials/agent/checks", tags=["trial-agent"], dependencies=[Depends(authenticate_agent)])

ACTIVE = ("queued", "running")
MAX_ITEMS_IN = 1000  # 응모 내역 줄 수 상한(2026-11-25 300→1000: admin 316·seul 357줄이 돼 오래된 줄이 잘림, 인계 기록 17-6)
# 연결기 시간 제한 15분 + 여유. 이 시간 안에 결과가 없으면 실패로 정리한다(연결기가 꺼졌을 때 다음 확인을 막지 않게)
STALE_SECONDS = 50 * 60  # 연결기 full 시간 제한 40분(빈 계정 처음 가져오기: 신청 137+종료 73장)보다 넉넉히
BUSY_MESSAGE = "이미 결과를 확인하는 중이에요. 끝나거나 중단한 뒤 다시 눌러 주세요"
MAX_KNOWN_FULL = 300  # full: 결과를 아는 앱 카드도 넘겨 같은 카드를 다시 만들지 않게(T-full)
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
    check.status, check.active_slot, check.message, check.finished_at = status, None, message, check_common.now()


def expire_stale(session: Session) -> None:
    changed = False
    for check in session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.active_slot == 1, models.TrialCheck.status == "running",
    )):
        started = check.started_at or check.updated_at
        if (check_common.now() - _utc(started)).total_seconds() >= STALE_SECONDS:
            _finish(check, "failed", "PC 실행기가 결과를 보내지 않아 멈췄어요. 연결기를 확인하고 다시 확인해 주세요")
            logger.warning("trial check stale", extra={"job_id": f"check-{check.id}", "stage": "check_stale"})
            changed = True
    if changed:
        session.commit()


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
    pause.refuse_if_paused()  # 체험단 잠시 멈춤(app/trials/pause.py). 관리 명령 start_for도 여기서 거절된다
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
    current = check_common.now()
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
    # 연결기가 도중에 꺼졌다가 다시 켜져서 닫는 것이면 True(scripts/trial_agent.py recover_reads). 자동 확인이면 한 번 바로 다시 만든다
    restarted: bool = False


def _busy(session: Session) -> bool:
    """줄마다 하나(docs/tasks/aside-lanes.md): 체험단 줄의 다른 작업이 실행 중이거나, 먼저 할 신청·고르기 작업이
    기다리면 확인 작업을 주지 않는다. 후기 줄(후기 등록·가져오기)은 따로 돌므로 보지 않는다."""
    return bool(session.scalar(select(
        exists().where(models.TrialCheck.status == "running")
        | exists().where(models.TrialPick.status.in_(ACTIVE))
        | exists().where(models.TrialExecution.status.in_((*IN_AGENT, "queued")))
    )))


def _trial_rows(session: Session, owner_id: int | None, mode: str = "full") -> list[dict]:
    def day(value):
        return _utc(value).isoformat() if value else None
    trials = due_trials(session, owner_id) if mode == "incremental" else applied_trials(session, owner_id)
    return [{"id": t.id, "source_key": t.source_key, "title": t.title, "url": t.url,
             "applied_at": day(t.applied_at), "announce_at": day(t.announce_at)}
            for t in trials]


@agent_router.post("/claim", dependencies=[Depends(authenticate_agent)])
def claim_check(data: claim_keys.ClaimInput | None = None, session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    request_id = claim_keys.request_of(data)
    token = claim_keys.token_for("check", request_id)
    if request_id:
        # 대답을 잃고 다시 보낸 claim(같은 번호): 그 번호로 맡긴 확인 작업이 아직 진행 중이면 같은 작업을 다시 준다
        again = session.scalars(select(models.TrialCheck).where(
            models.TrialCheck.claim_token == token, models.TrialCheck.status == "running")).first()
        if again is not None:
            logger.info("trial check claim resent", extra={"job_id": f"check-{again.id}", "stage": "check_claim"})
            return _claim_body(session, again, token, owner_profile(session, again.owner_id))
    if pause.paused():
        return {"check": None}  # 잠시 멈춤: 결과 확인·로그인 확인 대기 작업은 그대로 두고 내주지 않는다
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
    # 조건부 UPDATE로 두 실행기가 같은 작업을 맡지 못하게 한다.
    other = select(models.TrialCheck.id).where(models.TrialCheck.status == "running").exists()
    changed = session.execute(update(models.TrialCheck).where(
        models.TrialCheck.id == check.id, models.TrialCheck.status == "queued", ~other,
    ).values(status="running", claim_token=token, started_at=check_common.now(), updated_at=check_common.now(),
             message="Aside가 응모 내역을 읽고 있어요").execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"check": None}
    session.refresh(check)
    logger.info("trial check claimed", extra={"job_id": f"check-{check.id}", "stage": "check_claim"})
    return _claim_body(session, check, token, profile)


def _claim_body(session: Session, check: models.TrialCheck, token: str, profile: str) -> dict:
    """claim 대답. 다시 보낸 claim(같은 번호)에도 같은 규칙으로 다시 만든다(대상 목록은 그때의 앱 상태)."""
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
            if data.restarted:
                check.result = {**(check.result or {}), "restarted": True}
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
    pause.refuse_if_paused()  # [체크 통과했어요]도 이 요청이다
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
    current = check_common.now()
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
