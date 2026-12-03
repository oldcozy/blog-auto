"""신청 계획과 PC 연결기(scripts/trial_agent.py, Aside CLI) 사이의 큐. 대상 사이트의 세션이나 API를 사용하지 않는다.

계정별(docs/tasks/accounts.md): 계정마다 끝나지 않은 묶음은 하나((owner_id, active_slot) 유일). 연결기는 체험단 줄(trials)마다
하나만 실행하고(docs/tasks/aside-lanes.md), 대기 묶음은 먼저 만든 것부터 맡는다. claim 응답에 작업 주인의 Aside 프로필(aside_profile)을 넣고,
주인에게 프로필이 없으면 그 묶음은 실행하지 않고 닫는다(다른 사람 무신사 계정으로 신청되는 사고 방지).
"""

import hmac
import logging
import re
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm.exc import StaleDataError

from app import logins, models
# 연결기 공통(인증·연결 상태·주인 프로필)은 agent_common으로 옮겼다(2026-12-02). 이름은 여기서도 그대로 쓴다
from app.agent_common import NO_PROFILE, ONLINE_SECONDS, authenticate_agent, enabled, now, online, owner_profile  # noqa: F401
from app.auth import current_user
from app.config import get_settings
from app.db import get_session
from app import agent_claims as claim_keys
from app.trials import pause as trial_pause  # 아래 연결기 경로 함수 pause와 이름이 겹친다
from app.trials import settings as trial_settings
from app.trials.schemas import _utc, parse_announce

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials/executions", tags=["trial-executions"])
agent_router = APIRouter(prefix="/api/trials/agent", tags=["trial-agent"], dependencies=[Depends(authenticate_agent)])
FINAL = {"completed", "cancelled", "preflight_failed"}
MAX_EXECUTION_ITEMS = 100
SUPPORTED_URL = re.compile(r"https://www\.musinsa\.com/preuser/events/[0-9]{1,18}$")
IN_AGENT = ("starting", "running")  # 연결기가 맡아 실행 중인 상태(동시에 하나만)
# 무신사 체험단 신청이 앱 전용이 돼(2026-11-25, 인계 기록 17-6) 웹 실제 신청은 설정 TRIAL_WEB_APPLY로 꺼 둔다
APP_ONLY_MESSAGE = ("무신사 체험단 신청은 무신사 앱에서만 돼요. 후보의 [무신사에서 열기]로 신청하고 "
                    "[앱에서 신청함]을 눌러 주세요")
# 무신사 로그인이 풀린 동안(service_logins, docs/tasks/login-state.md) 신청 시작을 막는 안내
LOGIN_LOST_MESSAGE = ("무신사 로그인이 풀렸어요. Aside에서 이 계정 프로필로 무신사에 다시 로그인한 뒤 "
                      "체험단 화면의 [다시 로그인했어요]를 눌러 주세요")
# Aside가 로그인 화면·본인 인증에서 멈춘 것으로 보는 신청 결과 문구(blocked일 때만 본다)
LOGIN_BLOCKED_RE = re.compile(r"로그인|본인\s*인증")
# 연결기의 시작 전 점검 문구(scripts/trial_agent.py LOGIN_LOST). login 칸이 없는 예전 연결기용
PREFLIGHT_LOGIN_LOST = "무신사 로그인 풀림"
_SESSION_TAIL = re.compile(r"\s*·\s*Aside 세션 ([A-Za-z0-9_.:-]{1,80})\s*$")


def commit(session):
    try:
        session.commit()
    except (StaleDataError, IntegrityError):
        session.rollback()
        raise HTTPException(409, "진행 상태가 바뀌었어요. 다시 누르지 말고 상태를 확인해 주세요") from None


def web_apply():
    return get_settings().trial_web_apply


def expire_unstarted(session):
    """착수하지 않은 전달만 만료한다. 실제 진행 작업은 재배정·재실행하지 않는다."""
    changed = False
    for job in session.scalars(select(models.TrialExecution).where(
        models.TrialExecution.active_slot == 1, models.TrialExecution.status.in_(("starting", "running")),
    ).with_for_update()):
        if job.started_at or any(i["status"] != "pending" for i in job.items):
            continue
        dispatched_at = job.claimed_at or job.updated_at  # 이전 연결기가 맡은 작업도 보수적으로 중단
        if (now() - _utc(dispatched_at)).total_seconds() >= get_settings().trial_agent_start_timeout_seconds:
            job.status = "needs_review"
            job.message = "에이전트가 시작하지 않음: 제한 시간 안에 착수하지 않아 중단했어요. 재실행하지 않고 작업을 종료해 주세요"
            logger.warning("trial agent did not start", extra={"job_id": job.id, "stage": "start_timeout"})
            changed = True
    if changed:
        commit(session)


RETRYABLE = ("unknown", "blocked", "failed")  # 사용자가 "다시 시도"로 골라 이어서 할 수 있는 항목 결과
RESUMABLE = ("needs_review", "cancelled", "completed", "preflight_failed")
APPLICABLE = ("new", "planned", "failed")  # 신청할 수 있는 상품 상태


def output(job):
    items = job.items or []
    return {
        "id": job.id, "status": job.status, "items": job.items,
        # 이어서 하기(resume)용: 아직 안 한 상품 수와 다시 시도할 수 있는 상품
        "remaining": sum(1 for i in items if i.get("status") == "pending"),
        "retryable": [{"trial_id": i.get("trial_id"), "title": i.get("title", ""), "status": i.get("status"),
                       "detail": i.get("detail", "")} for i in items if i.get("status") in RETRYABLE],
        "cancel_requested": job.cancel_requested, "message": job.message,
        "delay_min_seconds": job.delay_min_seconds, "delay_max_seconds": job.delay_max_seconds,
        "apply_consent": job.apply_consent, "delivery_request": job.delivery_request,
        "option_criteria": job.option_criteria or "",
        "claimed_at": _utc(job.claimed_at).isoformat() if job.claimed_at else None,
        "started_at": _utc(job.started_at).isoformat() if job.started_at else None,
        "created_at": _utc(job.created_at).isoformat(), "updated_at": _utc(job.updated_at).isoformat(),
    }


def policy(job):
    """에이전트에 항목과 함께 넘기는 사용자 설정 스냅숏(지시가 아닌 데이터)."""
    return {"apply_consent": bool(job.apply_consent), "delivery_request": job.delivery_request or "",
            "option_criteria": job.option_criteria or ""}


def get_job(session, job_id, lock=False):
    job = session.get(models.TrialExecution, job_id, with_for_update=lock)
    if job is None:
        raise HTTPException(404, "신청 작업을 찾지 못했어요")
    return job


def user_job(session, job_id, user, lock=False):
    """화면용: 내 작업만. 다른 사람 것은 404."""
    job = session.get(models.TrialExecution, job_id, with_for_update=lock)
    if job is None or job.owner_id != user.id:
        raise HTTPException(404, "신청 작업을 찾지 못했어요")
    return job


def owned_job(session, job_id, claim_token):
    expire_unstarted(session)
    job = get_job(session, job_id, lock=True)
    if not job.claim_token or not hmac.compare_digest(job.claim_token, claim_token):
        raise HTTPException(409, "이 실행기가 맡은 작업이 아니에요")
    return job


def option_of(trial):
    """신청할 때 고를 옵션 문구: 후보에 저장된 옵션(AI가 제안, 사용자가 고칠 수 있음). 비면 신청하지 않는다."""
    return " ".join((trial.options or "").split()) if trial else ""


def close(job, status, message):
    job.status, job.active_slot, job.message = status, None, message


def close_reviewed(job, message):
    """확인 필요(needs_review) 작업을 닫는다. 결과를 모르는 실행 중 항목은 unknown으로 남긴다."""
    job.cancel_requested = True
    job.items = [{**i, "status": "unknown"} if i["status"] == "running" else dict(i) for i in job.items]
    close(job, "cancelled", message)


def is_expired(trial):
    """신청 마감이 지났는지. 한 번 지나면 계속 지난 상태다(멱등 비교에 쓴다)."""
    return trial.apply_end is not None and _utc(trial.apply_end) <= now()


def can_apply(trial):
    """신청 전이고 마감 전인 무신사 체험단인지."""
    return trial.status in APPLICABLE and not is_expired(trial) and bool(SUPPORTED_URL.fullmatch(trial.url or ""))


def only_expired(trial):
    """마감만 지났고 나머지(상태·주소)는 신청할 수 있는 후보인지. 이런 것은 요청 전체를 막지 않고 뺀다."""
    return trial.status in APPLICABLE and is_expired(trial) and bool(SUPPORTED_URL.fullmatch(trial.url or ""))


def expired_message(count):
    return f"마감이 지난 {count}개는 빼고 신청해요" if count else ""


def same_start(session, existing, data, user):
    """같은 요청 번호로 다시 보낸 신청인지. 작업에서 뺀(마감 지난) 상품은 요청 ids에만 있으므로,
    작업 상품 순서가 요청 순서와 같고 빠진 상품이 모두 마감이 지난 내 상품이면 같은 요청으로 본다."""
    if (existing.owner_id != user.id or existing.delay_min_seconds != data.delay_min_seconds
            or existing.delay_max_seconds != data.delay_max_seconds):
        return False
    job_ids = [item["trial_id"] for item in existing.items]
    kept = set(job_ids)
    if [i for i in data.ids if i in kept] != job_ids:
        return False
    for trial_id in data.ids:
        if trial_id in kept:
            continue
        trial = session.get(models.Trial, trial_id)
        if trial is None or trial.owner_id != user.id or not is_expired(trial):
            return False
    return True


def check_can_start(session, user, exclude_job_id=None):
    """새 신청 작업을 만들 수 있는지(start·resume 공통). 지금 설정 행과 옵션 고르는 기준을 돌려준다."""
    expire_unstarted(session)
    if not user.aside_profile:
        raise HTTPException(409, NO_PROFILE)
    if logins.is_lost(session, user.id, logins.MUSINSA):
        raise HTTPException(409, LOGIN_LOST_MESSAGE)
    if not online(session):
        raise HTTPException(503, "PC 실행기가 연결되지 않았어요. PC에서 실행기를 먼저 켜 주세요")
    active = select(models.TrialExecution.id).where(
        models.TrialExecution.owner_id == user.id, models.TrialExecution.active_slot == 1)
    if exclude_job_id is not None:
        active = active.where(models.TrialExecution.id != exclude_job_id)
    if session.scalars(active).first():
        raise HTTPException(409, "진행 중이거나 확인이 필요한 신청 작업이 있어요")
    setting = trial_settings.get_row(session, user.id)
    return setting, (setting.option_criteria or "").strip()


def new_item(trial, criteria):
    """작업 항목 하나. 옵션도 기준도 없으면 422."""
    option = option_of(trial)
    if not option and not criteria:  # 옵션 고르는 기준이 있으면 빈 옵션은 기준으로 판단(사용자 결정)
        raise HTTPException(422, f"#{trial.id} {trial.title}: 고를 옵션이나 옵션 고르는 기준을 적어야 신청할 수 있어요")
    return {"trial_id": trial.id, "title": trial.title, "url": trial.url,
            "option": option, "previous_status": trial.status,
            "status": "pending", "detail": "", "evidence": ""}


def add_job(session, job_id, user, items, setting, criteria, delay_min, delay_max, message=""):
    job = models.TrialExecution(id=job_id, owner_id=user.id, active_slot=1, items=items, status="queued",
                                delay_min_seconds=delay_min, delay_max_seconds=delay_max,
                                apply_consent=setting.apply_consent, delivery_request=setting.delivery_request,
                                option_criteria=criteria, message=message)
    session.add(job)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "다른 신청 요청과 겹쳤어요. 진행 상태를 확인해 주세요") from None
    logger.info("trial execution queued", extra={"job_id": job.id, "stage": "queued"})
    return job


class StartInput(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=MAX_EXECUTION_ITEMS)
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    pilot_confirmed: bool = False
    delay_min_seconds: int = Field(default=1, ge=1, le=300)
    delay_max_seconds: int = Field(default=5, ge=1, le=300)

    @model_validator(mode="after")
    def interval(self):
        if self.delay_max_seconds < self.delay_min_seconds:
            raise ValueError("최대 대기 시간은 최소 대기 시간보다 짧을 수 없어요")
        return self

    @field_validator("ids")
    @classmethod
    def unique(cls, value):
        if any(i <= 0 for i in value):
            raise ValueError("상품 번호가 올바르지 않아요")
        return list(dict.fromkeys(value))


class OwnedInput(BaseModel):
    claim_token: str = Field(min_length=64, max_length=64)


class NextInput(OwnedInput):
    # 연결기가 next 요청마다 만든 번호(재시도·다음 주소로 넘어가도 같음). 대답을 잃고 다시 보낸 next에 같은 상품을 다시 준다
    request_id: str = Field(default="", pattern=r"^([0-9a-f]{32})?$")


class ReportInput(OwnedInput):
    trial_id: int
    status: str = Field(pattern=r"^(applied|already|failed|skipped|blocked|unknown)$")
    detail: str = Field(default="", max_length=1000)
    evidence: str = Field(default="", max_length=1000)
    # 상세 페이지에서 본 당첨자 발표일("YYYY-MM-DD", 연도 없는 "MM-DD"도). 있으면 trial.announce_at에 저장
    announce_at: str | None = Field(default=None, max_length=40)


def queue_ahead(session, job):
    """이 대기 작업보다 먼저 연결기가 처리할 다른 계정 작업 수(실행 중 + 먼저 만든 대기)."""
    if job is None or job.status != "queued":
        return 0
    return len(session.scalars(select(models.TrialExecution.id).where(
        models.TrialExecution.id != job.id,
        (models.TrialExecution.status.in_(IN_AGENT))
        | ((models.TrialExecution.status == "queued") & (models.TrialExecution.created_at < job.created_at)),
    )).all())


@router.get("")
def status(session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    """내 최근 신청 작업과 연결 상태. queue_ahead: 내 대기 작업 앞에 있는 다른 작업 수."""
    expire_unstarted(session)
    job = session.scalars(select(models.TrialExecution).where(models.TrialExecution.owner_id == user.id)
                          .order_by(models.TrialExecution.created_at.desc())).first()
    # paused: 체험단 잠시 멈춤(app/trials/pause.py). 화면은 멈춤 여부를 이 응답 하나로만 본다
    return {"enabled": enabled(), "web_apply": web_apply(), "paused": trial_pause.paused(), "connected": online(session),
            "execution": output(job) if job else None,
            "max_items": MAX_EXECUTION_ITEMS, "has_aside_profile": bool(user.aside_profile),
            "queue_ahead": queue_ahead(session, job)}


@router.post("", status_code=201)
def start(data: StartInput, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    existing = session.get(models.TrialExecution, data.request_id)
    if existing:
        if not same_start(session, existing, data, user):
            raise HTTPException(409, "같은 요청 번호로 다른 상품을 신청할 수 없어요")
        return output(existing)
    trial_pause.refuse_if_paused()
    if not web_apply():
        raise HTTPException(409, APP_ONLY_MESSAGE)
    if not data.pilot_confirmed:
        raise HTTPException(422, "실제 신청 대상과 옵션을 확인하고 동의해 주세요")
    setting, criteria = check_can_start(session, user)
    items, expired = [], 0
    for trial_id in data.ids:
        trial = session.get(models.Trial, trial_id, with_for_update=True)
        if trial is None or trial.owner_id != user.id:
            raise HTTPException(404, f"#{trial_id} 상품이 없어요")
        if only_expired(trial):
            # 화면을 켜 둔 사이 마감이 지난 후보 하나 때문에 나머지 신청까지 막지 않는다
            expired += 1
            continue
        if not can_apply(trial):
            raise HTTPException(422, f"#{trial_id}: 신청 전이고 마감 전인 무신사 체험단만 실행할 수 있어요")
        items.append(new_item(trial, criteria))
    if not items:
        raise HTTPException(422, "고른 상품이 모두 신청 마감이 지났어요")
    job = add_job(session, data.request_id, user, items, setting, criteria,
                  data.delay_min_seconds, data.delay_max_seconds, expired_message(expired))
    return output(job)


class ResumeInput(BaseModel):
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    retry_ids: list[int] = Field(default_factory=list, max_length=MAX_EXECUTION_ITEMS)
    pilot_confirmed: bool = False

    @field_validator("retry_ids")
    @classmethod
    def unique(cls, value):
        return list(dict.fromkeys(value))


@router.post("/{job_id}/resume", status_code=201)
def resume(job_id: str, data: ResumeInput, session: Session = Depends(get_session),
           user: models.User = Depends(current_user)):
    """멈춘 작업의 남은 상품(pending)과 사용자가 고른 다시 시도 상품으로 새 작업을 만든다(docs/tasks/trials-resume.md).
    설정은 지금 설정을 새로 읽고, 대기 시간은 예전 작업 값을 쓴다."""
    existing = session.get(models.TrialExecution, data.request_id)
    if existing:  # 응답 유실로 같은 요청을 다시 보낸 경우
        if existing.owner_id != user.id or existing.id == job_id:
            raise HTTPException(409, "같은 요청 번호로 다른 작업을 만들 수 없어요")
        return output(existing)
    trial_pause.refuse_if_paused()
    if not web_apply():
        raise HTTPException(409, APP_ONLY_MESSAGE)
    if not data.pilot_confirmed:
        raise HTTPException(422, "실제 신청 대상과 옵션을 확인하고 동의해 주세요")
    expire_unstarted(session)
    old = user_job(session, job_id, user, lock=True)
    if old.status not in RESUMABLE:
        raise HTTPException(409, "진행 중인 작업은 이어서 할 수 없어요")
    setting, criteria = check_can_start(session, user, exclude_job_id=old.id)
    # needs_review의 실행 중 항목은 닫을 때 unknown이 되므로 미리 그렇게 본다
    old_items = [{**i, "status": "unknown"} if old.status == "needs_review" and i["status"] == "running" else i
                 for i in old.items]
    retryable = {i["trial_id"] for i in old_items if i["status"] in RETRYABLE}
    if any(trial_id not in retryable for trial_id in data.retry_ids):
        raise HTTPException(422, "다시 시도할 수 없는 상품이 들어 있어요")
    retry = set(data.retry_ids)
    # start와 같은 규칙: 마감이 지난 상품은 빼고 나머지로 만든다. 이어서 하기는 이미 신청된 상품 등도 빼고 알린다
    items, dropped, expired = [], 0, 0
    for old_item in old_items:
        trial_id = old_item["trial_id"]
        if old_item["status"] != "pending" and trial_id not in retry:
            continue
        trial = session.get(models.Trial, trial_id, with_for_update=True)
        if trial is None or trial.owner_id != user.id:
            dropped += 1
            continue
        if trial_id in retry and trial.status == "applying":
            # 사용자가 신청되지 않았음을 확인하고 다시 시도를 고른 상품
            trial.status = old_item.get("previous_status") or "new"
        if not can_apply(trial):
            if only_expired(trial):
                expired += 1
            else:
                dropped += 1
            continue
        items.append(new_item(trial, criteria))
    if not items:
        if expired and not dropped:
            raise HTTPException(422, "이어서 할 상품이 모두 신청 마감이 지났어요")
        raise HTTPException(422, "이어서 할 상품이 없어요")
    if old.status == "needs_review":
        close_reviewed(old, "이어서 신청하려고 작업을 종료했어요. 결과가 불명확한 상품은 신청 확인 중으로 남겨 두었어요")
        session.flush()  # 계정당 진행 작업 하나(active_slot) 제약: 예전 작업을 먼저 비운다
    message = " · ".join(filter(None, [expired_message(expired),
                                       f"{dropped}개는 이미 신청했거나 신청할 수 없어 뺐어요" if dropped else ""]))
    job = add_job(session, data.request_id, user, items, setting, criteria,
                  old.delay_min_seconds, old.delay_max_seconds, message)
    logger.info("trial execution resumed from %s", old.id, extra={"job_id": job.id, "stage": "resume"})
    return output(job)


@router.post("/{job_id}/cancel")
def cancel(job_id: str, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    job = user_job(session, job_id, user, lock=True)
    if job.status not in FINAL:
        job.cancel_requested = True
        if job.status == "needs_review":
            close_reviewed(job, "작업을 종료했어요. 결과가 불명확한 상품은 신청 확인 중으로 남겨 두었어요")
        elif any(i["status"] == "running" for i in job.items):
            job.message = "중단을 요청했어요. 이미 누른 신청은 취소되지 않으며 현재 상품 결과를 확인해야 해요"
        else:
            close(job, "cancelled", "남은 상품의 신청을 중단했어요")
    commit(session)
    return output(job)


class HeartbeatInput(BaseModel):
    protocol_version: Literal[2]


@agent_router.post("/heartbeat", dependencies=[Depends(authenticate_agent)])
def heartbeat(data: HeartbeatInput, session: Session = Depends(get_session)):
    expire_unstarted(session)
    row = session.get(models.TrialAgentConnection, 1)
    if row is None:
        session.add(models.TrialAgentConnection(id=1, last_seen_at=now(), protocol_version=2))
    else:
        row.last_seen_at = now()
        row.protocol_version = 2
    session.commit()
    return {"ok": True}


@agent_router.post("/claim", dependencies=[Depends(authenticate_agent)])
def claim(data: claim_keys.ClaimInput | None = None, session: Session = Depends(get_session)):
    # 조건부 UPDATE로 SQLite에서도 두 실행기가 같은 작업을 맡지 못하게 한다.
    from app.trials.checks import expire_stale as expire_stale_checks  # 순환 import 방지

    expire_unstarted(session)
    expire_stale_checks(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    request_id = claim_keys.request_of(data)
    token = claim_keys.token_for("execution", request_id)
    if request_id:
        # 대답을 잃고 다시 보낸 claim(같은 번호): 그 번호로 맡긴 작업이 아직 연결기 몫이면 같은 작업을 다시 준다
        again = session.scalars(select(models.TrialExecution).where(
            models.TrialExecution.claim_token == token, models.TrialExecution.status.in_(IN_AGENT))).first()
        if again is not None:
            logger.info("trial execution claim resent", extra={"job_id": again.id, "stage": "claim"})
            return {"execution": output(again), "claim_token": token, "aside_profile": owner_profile(session, again.owner_id)}
    if trial_pause.paused():
        # 잠시 멈춤: 대기 묶음은 닫지 않고(웹 신청 꺼짐 정리도 하지 않음) 그대로 둔다. 풀면 이어 간다
        return {"execution": None}
    # 줄마다 하나(docs/tasks/aside-lanes.md): 체험단 줄에서 이미 맡아 실행 중인 묶음이 있으면 주지 않는다.
    # 대기 묶음은 먼저 만든 것부터. 결과 확인 작업이 체험단 줄을 쓰는 중이어도 기다린다(trial_checks).
    # 후기 줄(후기 등록·가져오기)은 따로 돌므로 보지 않는다.
    other = aliased(models.TrialExecution)
    busy = exists().where(other.status.in_(IN_AGENT)) | exists().where(models.TrialCheck.status == "running")
    while True:
        if session.scalar(select(busy)):
            return {"execution": None}
        job = session.scalars(select(models.TrialExecution).where(
            models.TrialExecution.active_slot == 1, models.TrialExecution.status == "queued",
        ).order_by(models.TrialExecution.created_at, models.TrialExecution.id)).first()
        if job is None:
            return {"execution": None}
        if not web_apply():
            # 웹 신청을 끄기 전에 만든 대기 묶음은 실행하지 않고 닫는다(상품은 대기 유지)
            close(job, "preflight_failed", "시작 전 점검 실패(상품은 대기 유지): " + APP_ONLY_MESSAGE)
            commit(session)
            logger.info("trial execution closed: web apply off", extra={"job_id": job.id, "stage": "claim"})
            continue
        profile = owner_profile(session, job.owner_id)
        if profile:
            break
        # 주인에게 Aside 프로필이 없으면 실행하지 않고 닫는다(상품은 대기 유지). 다음 작업으로
        close(job, "preflight_failed", "시작 전 점검 실패(상품은 대기 유지): " + NO_PROFILE)
        commit(session)
        logger.warning("trial execution without aside profile", extra={"job_id": job.id, "stage": "claim"})
    changed = session.execute(update(models.TrialExecution).where(
        models.TrialExecution.id == job.id, models.TrialExecution.status == "queued", ~busy,
    ).values(status="starting", claim_token=token, claimed_at=now(), version=models.TrialExecution.version + 1)
        .execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"execution": None}
    session.refresh(job)
    return {"execution": output(job), "claim_token": token, "aside_profile": profile}


@agent_router.post("/{job_id}/next", dependencies=[Depends(authenticate_agent)])
def next_item(job_id: str, data: NextInput, session: Session = Depends(get_session)):
    job = owned_job(session, job_id, data.claim_token)
    if job.status not in ("starting", "running"):
        return {"item": None, "execution": output(job), "policy": policy(job)}
    running = next((i for i in job.items if i["status"] == "running"), None)
    if running is not None and data.request_id and running.get("request_id") == data.request_id:
        # 대답을 잃고 다시 보낸 같은 next: 이미 내준 상품을 다시 준다(아직 누르기 전이다)
        return {"item": running, "execution": output(job), "policy": policy(job)}
    if running is not None:
        raise HTTPException(409, "이전 상품 결과가 미확인이에요. 재신청하지 말고 결과를 기록해 주세요")
    if job.cancel_requested:
        close(job, "cancelled", "중단했어요")
        commit(session)
        return {"item": None, "execution": output(job), "policy": policy(job)}
    items = [dict(i) for i in job.items]
    item = next((i for i in items if i["status"] == "pending"), None)
    if item is None:
        close(job, "completed", "모든 상품을 처리했어요")
    else:
        # 과거 작업의 성공·선정 상태나 바뀐 옵션을 덮어쓰지 않는다.
        trial = session.get(models.Trial, item["trial_id"], with_for_update=True)
        if (trial is None or trial.status not in ("new", "planned", "failed")
                or option_of(trial) != item["option"] or trial.url != item["url"]
                or (trial.apply_end is not None and _utc(trial.apply_end) <= now())):
            job.status, job.message = "needs_review", "상품 상태·옵션·기간이 바뀌었어요. 신청하지 않고 중단했어요"
            item = None
        else:
            item["status"] = "running"
            if data.request_id:
                item["request_id"] = data.request_id
            job.status = "running"
            if job.started_at is None:
                # 연결기는 시작 전 점검(로그인 확인)이 통과해야 첫 상품을 받으러 온다
                logins.report(session, job.owner_id, logins.MUSINSA, True, "신청 시작 전 점검 통과")
            job.started_at = job.started_at or now()
            trial.status = "applying"
    job.items = items
    commit(session)
    return {"item": item, "execution": output(job), "policy": policy(job)}


@agent_router.post("/{job_id}/check", dependencies=[Depends(authenticate_agent)])
def check(job_id: str, data: OwnedInput, session: Session = Depends(get_session)):
    job = owned_job(session, job_id, data.claim_token)
    current = next((i for i in job.items if i["status"] == "running"), None)
    if current and job.status == "running" and not job.cancel_requested:
        trial = session.get(models.Trial, current["trial_id"])
        if (trial is None or trial.status != "applying"
                or option_of(trial) != current["option"] or trial.url != current["url"]
                or (trial.apply_end is not None and _utc(trial.apply_end) <= now())):
            job.status, job.message = "needs_review", "신청 직전 상품 상태·옵션·기간이 바뀌어 멈췄어요"
            commit(session)
    return output(job)


@agent_router.post("/{job_id}/report", dependencies=[Depends(authenticate_agent)])
def report(job_id: str, data: ReportInput, session: Session = Depends(get_session)):
    job = owned_job(session, job_id, data.claim_token)
    items = [dict(i) for i in job.items]
    item = next((i for i in items if i["trial_id"] == data.trial_id), None)
    if item is None:
        raise HTTPException(422, "이 작업에 없는 상품이에요")
    # 네트워크 응답 유실 시 같은 결과만 재전송 가능. 다시 클릭하지 않는다.
    if item["status"] == data.status and item["detail"] == data.detail and item["evidence"] == data.evidence:
        return output(job)
    if job.status != "running" or item["status"] != "running":
        raise HTTPException(409, "이미 처리했거나 시작하지 않은 상품이에요")
    if data.status in ("applied", "already") and not data.evidence.strip():
        raise HTTPException(422, "신청 완료 화면이나 내역의 확인 근거가 필요해요")
    item.update(status=data.status, detail=data.detail, evidence=data.evidence)
    job.items = items
    trial = session.get(models.Trial, data.trial_id, with_for_update=True)
    if trial is not None:
        record_last_result(trial, data.status, data.detail)
        announce = parse_announce(data.announce_at)
        if announce is not None:
            trial.announce_at = announce
    if trial and trial.status in ("new", "planned", "failed", "applying"):
        if data.status in ("applied", "already"):
            trial.status, trial.applied_at, trial.last_error = "applied", now(), ""
        elif data.status == "failed":
            trial.status, trial.last_error = "failed", data.detail
        elif data.status == "skipped":
            trial.status = item["previous_status"]
    if data.status in ("applied", "already"):
        logins.report(session, job.owner_id, logins.MUSINSA, True, "신청 완료 화면 확인")
    elif data.status == "blocked" and LOGIN_BLOCKED_RE.search(data.detail or ""):
        logins.report(session, job.owner_id, logins.MUSINSA, False, "신청 중 로그인 화면: " + data.detail[:300])
    if data.status in ("blocked", "unknown"):
        job.status, job.message = "needs_review", data.detail or "현재 상품 결과를 확인한 뒤 중단해 주세요"
    elif job.cancel_requested:
        close(job, "cancelled", "현재 상품 결과를 기록하고 나머지는 중단했어요")
    elif all(i["status"] != "pending" for i in items):
        close(job, "completed", "모든 상품을 처리했어요")
    commit(session)
    logger.info("trial item reported: %s", data.status, extra={"job_id": job.id, "stage": "report"})
    return output(job)


def record_last_result(trial, status, detail):
    """체험단 카드에 보여 줄 마지막 신청 결과(한 줄 요약). detail 끝의 "· Aside 세션 <id>"는 session으로 떼어 둔다."""
    detail = " ".join((detail or "").split())
    match = _SESSION_TAIL.search(detail)
    trial.last_result_session = match.group(1) if match else ""
    trial.last_result_detail = (detail[:match.start()] if match else detail).strip()[:1000]
    trial.last_result_status = status
    trial.last_result_at = now()


class StopInput(OwnedInput):
    detail: str = Field(max_length=6000)
    # 시작 전 점검: Aside가 logged_in=false로 답했으면 False(로그인 풀림). 실행 실패·답 해석 실패는 None
    login: bool | None = None


@agent_router.post("/{job_id}/preflight-failed", dependencies=[Depends(authenticate_agent)])
def preflight_failed(job_id: str, data: StopInput, session: Session = Depends(get_session)):
    job = owned_job(session, job_id, data.claim_token)
    if job.status == "preflight_failed":
        return output(job)
    if job.status not in ("starting", "needs_review") or job.started_at or any(i["status"] != "pending" for i in job.items):
        raise HTTPException(409, "이미 상품을 받은 작업은 시작 전 점검 실패로 종료할 수 없어요")
    login = data.login
    if login is None and PREFLIGHT_LOGIN_LOST in data.detail:
        login = False  # 예전 연결기(login 칸 없음)
    if login is False:
        logins.report(session, job.owner_id, logins.MUSINSA, False, data.detail[:300])
    elif login is None:
        logins.report(session, job.owner_id, logins.MUSINSA, None)
    close(job, "preflight_failed", "시작 전 점검 실패(상품은 대기 유지): " + data.detail)
    commit(session)
    return output(job)


@agent_router.post("/{job_id}/pause", dependencies=[Depends(authenticate_agent)])
def pause(job_id: str, data: StopInput, session: Session = Depends(get_session)):
    job = owned_job(session, job_id, data.claim_token)
    if job.status not in FINAL:
        job.status, job.message = "needs_review", data.detail
    commit(session)
    return output(job)
