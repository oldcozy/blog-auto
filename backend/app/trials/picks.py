"""AI 고르기: Aside가 취향 문구로 무신사 체험단 목록에서 후보를 고른다(신청하지 않음). docs/tasks/trials-agent.md.

- 화면용: POST /api/trials/picks, GET /api/trials/picks/current, POST /api/trials/picks/{id}/cancel,
  DELETE /api/trials/picks/recent-prompts(최근 취향 문구 하나 지우기)
- 연결기용(Bearer TRIAL_AGENT_TOKEN): POST /api/trials/agent/picks/claim, {id}/check, {id}/result, {id}/fail

서버는 무신사에 직접 접속하지 않는다. 연결기가 Aside로 훑고 고른 결과(번호·이름·이유·옵션)만 받아 후보로 저장한다.
이미 신청했거나 선정 이후인 것, 사용자가 후보에서 뺀 것(관심 없음)은 ① 작업을 줄 때 제외 번호로 넘기고
② 결과를 받을 때 한 번 더 거른다. 설정의 제외 조건(exclude_criteria)은 지시문에 넣고, 쉼표·줄바꿈으로 나눈 낱말이
상품명·브랜드에 있으면 결과를 받을 때 앱이 뺀다(docs/tasks/trials-exclude.md). ③ 신청 단계의 "이미 신청" 처리는 executions.py 그대로다.

계정별(docs/tasks/accounts.md): 고르기 작업·후보·제외 번호·최근 취향 문구는 작업 주인 기준이다. 계정마다 진행 중 작업은 하나,
연결기는 체험단 줄(trials)마다 하나만 맡는다(먼저 만든 것부터, docs/tasks/aside-lanes.md). claim 응답의 aside_profile은 작업 주인의 Aside 프로필이고,
주인에게 프로필이 없으면 실행하지 않고 실패로 닫는다.
"""

import hmac
import logging
import re
import urllib.parse
from datetime import datetime, time, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, exists, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app import logins, models
from app.auth import current_user
from app.db import get_session
from app import agent_claims as claim_keys
from app.trials import blocked, daily, pause
from app.trials import settings as trial_settings
from app.agent_common import NO_PROFILE, authenticate_agent, enabled, now, online, owner_profile
from app.trials.executions import web_apply
from app.trials.schemas import KST, _utc, loose_title, parse_announce

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials/picks", tags=["trial-picks"])
agent_router = APIRouter(prefix="/api/trials/agent/picks", tags=["trial-agent"], dependencies=[Depends(authenticate_agent)])

LIST_URL = "https://www.musinsa.com/preuser/main"
MUSINSA_EVENT_URL = "https://www.musinsa.com/preuser/events/{}"
MUSINSA_HOSTS = ("www.musinsa.com", "m.musinsa.com", "musinsa.com")
_MUSINSA_EVENT = re.compile(r"/preuser/events/(\d{1,18})(?:/|$)")
_EVENT_ID = re.compile(r"\d{1,18}")
_DEADLINE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")

# 다음 고르기에서 빼는 상태(사용자 결정 2026-11-16): 신청 진행·신청함·선정 이후·관심 없음
EXCLUDED_STATUSES = (
    models.TRIAL_APPLYING, models.TRIAL_APPLIED, models.TRIAL_SELECTED, models.TRIAL_NOT_SELECTED,
    models.TRIAL_RECEIVED, models.TRIAL_POSTED, models.TRIAL_SKIPPED,
)
ACTIVE = ("queued", "running")
# 무신사 체험단 신청이 앱 전용(2026-11-25, 인계 기록 17-6): 웹 신청이 꺼져 있으면 자동 고르기 메일 끝에 붙이는 안내
APP_APPLY_HINT = "마음에 드는 후보는 무신사 앱에서 신청하고, 써봄 후보 카드의 [앱에서 신청함]을 눌러 주세요."
APPLY_RUNNING = ("queued", "starting", "running")  # 새로 고르기를 막는 내 신청 작업 상태
MAX_PROMPT_CHARS = 2000
MAX_COUNT = 150  # 한 번에 고를 후보 수 상한(2026-11-16 사용자 결정)
MAX_CANDIDATES_IN = 300
# 지시문에 넣는 제외 번호 수 상한(Windows 명령줄 길이). 넘으면 최근 것부터
MAX_HINT_IDS = 1500
# 연결기가 맡은 뒤 이 시간 안에 결과가 없으면 실패로 정리한다(연결기가 꺼졌을 때 다음 고르기를 막지 않게).
# 연결기의 고르기 최대 제한(60분, trial_agent.parse_timeout·scaled_pick_timeout) + 10분. 같으면 결과 직전에 버려진다(T10)
MAX_PICK_TIMEOUT_SECONDS = 60 * 60
STALE_SECONDS = MAX_PICK_TIMEOUT_SECONDS + 10 * 60


def _one_line(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else ("" if value is None or isinstance(value, (dict, list)) else str(value))
    return " ".join(text.split())[:limit]


def _image_url(raw: Any) -> str:
    """http(s) 이미지 주소만 남긴다("//"로 시작하면 https). 아니면 빈 값."""
    value = raw.strip() if isinstance(raw, str) else ""
    if value.startswith("//"):
        value = "https:" + value
    if not value.lower().startswith(("http://", "https://")) or any(ch.isspace() for ch in value):
        return ""
    return value if len(value) <= 1000 else ""


def _event_from_url(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    try:
        parts = urllib.parse.urlsplit(raw.strip())
    except ValueError:
        return ""
    if (parts.hostname or "").lower() not in MUSINSA_HOSTS:
        return ""
    match = _MUSINSA_EVENT.search(parts.path)
    return str(int(match.group(1))) if match else ""


def _event_id(raw: dict) -> str:
    """후보의 체험단 번호. event_id(숫자 글자 또는 정수) 우선, 없으면 url에서. 둘이 다르면 틀린 후보("")."""
    value = raw.get("event_id")
    if isinstance(value, bool):
        value = None
    if isinstance(value, int):
        value = str(value)
    event = str(int(value.strip())) if isinstance(value, str) and _EVENT_ID.fullmatch(value.strip()) else ""
    from_url = _event_from_url(raw.get("url"))
    if event and from_url and event != from_url:
        return ""
    return event or from_url


def _deadline(raw: Any) -> datetime | None:
    """"YYYY-MM-DD"(한국 날짜) → 그날 23:59:59 KST. 못 읽으면 None."""
    match = _DEADLINE.search(raw) if isinstance(raw, str) else None
    if not match:
        return None
    try:
        day = datetime(int(match.group(1)), int(match.group(2)), int(match.group(3))).date()
    except ValueError:
        return None
    return datetime.combine(day, time(23, 59, 59), tzinfo=KST).astimezone(timezone.utc)


def output(pick: models.TrialPick) -> dict:
    return {
        "id": pick.id, "prompt": pick.prompt, "max_count": pick.max_count, "status": pick.status,
        "trigger": pick.trigger or "manual",
        "message": pick.message, "result": pick.result or {}, "aside_session": pick.aside_session,
        "claimed_at": _utc(pick.claimed_at).isoformat() if pick.claimed_at else None,
        "created_at": _utc(pick.created_at).isoformat(), "updated_at": _utc(pick.updated_at).isoformat(),
    }


def known_event_ids(session: Session, owner_id: int | None) -> list[str]:
    """지시문에 넣을 제외 번호(그 계정 것만): 이미 신청·선정 이후·관심 없음과, 이미 후보 목록에 있는 무신사 체험단(최근 것부터)."""
    rows = session.execute(
        select(models.Trial.source_key, models.Trial.status)
        .where(models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA)
        .order_by(models.Trial.id.desc())
    ).all()
    # 제외 상태가 잘리지 않게 먼저 넣는다
    excluded = [key for key, status in rows if status in EXCLUDED_STATUSES]
    others = [key for key, status in rows if status not in EXCLUDED_STATUSES]
    return list(dict.fromkeys(excluded + others))[:MAX_HINT_IDS]


def notify_daily(session: Session, pick: models.TrialPick) -> None:
    """자동(daily) 고르기가 끝나면 그 계정에 한 번 알린다(성공은 '신규 N건 중 M건…', 실패는 이유). 수동 고르기는 알리지 않는다.
    끝날 때(done·failed로 바뀔 때) 한 번만 부른다. 알림 실패는 작업에 영향이 없다(logins.notify_user)."""
    if pick.trigger != "daily":
        return
    if pick.status == "done":
        # 제목은 첫 줄('어제 이후 새로 올라온 체험단 N건 · 그중 M건 골랐어요'), 예전 문구는 첫 ' · ' 앞까지
        head = (pick.message or "").split(" · Aside 메모:")[0]
        first = head.split("\n")[0] if "\n" in head else head.split(" · ")[0]
        if isinstance(pick.result, dict) and pick.result.get("baseline") and isinstance(pick.result.get("added_new"), int):
            first = headline(pick.result, "")[0]
        subject = "체험단 자동 고르기 · " + (first or "끝났어요")
        text = "하루 한 번 자동 고르기가 끝났어요.\n" + (pick.message or "")
        if not web_apply():
            text += "\n\n" + APP_APPLY_HINT
    else:
        subject = "체험단 자동 고르기 실패"
        text = "하루 한 번 자동 고르기가 실패했어요.\n" + (pick.message or "")
    logins.notify_user(session, pick.owner_id, subject[:200], text, href="/trials?tab=candidates")


def expire_stale(session: Session) -> None:
    changed: list[models.TrialPick] = []
    for pick in session.scalars(select(models.TrialPick).where(
        models.TrialPick.active_slot == 1, models.TrialPick.status == "running",
    )):
        started = pick.claimed_at or pick.updated_at
        if (now() - _utc(started)).total_seconds() >= STALE_SECONDS:
            pick.status, pick.active_slot = "failed", None
            pick.updated_at = daily.now()  # 실패 시각(daily.retry_at)
            pick.message = "PC 실행기가 결과를 보내지 않아 멈췄어요. 연결기를 확인하고 다시 고르게 해 주세요"
            logger.warning("trial pick stale", extra={"job_id": f"pick-{pick.id}", "stage": "pick_stale"})
            changed.append(pick)
    if changed:
        session.commit()
        for pick in changed:
            notify_daily(session, pick)


def _get(session: Session, pick_id: int, user: models.User | None = None) -> models.TrialPick:
    """user가 주어지면(화면용) 내 작업만. 다른 사람 것은 404."""
    pick = session.get(models.TrialPick, pick_id, with_for_update=True)
    if pick is None or (user is not None and pick.owner_id != user.id):
        raise HTTPException(404, "고르기 작업을 찾지 못했어요")
    return pick


def _owned(session: Session, pick_id: int, claim_token: str) -> models.TrialPick:
    pick = _get(session, pick_id)
    if not pick.claim_token or not hmac.compare_digest(pick.claim_token, claim_token):
        raise HTTPException(409, "이 실행기가 맡은 고르기 작업이 아니에요")
    return pick


# ---------------------------------------------------------------- 화면용

class PickIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    max_count: int = Field(default=MAX_COUNT, ge=1, le=MAX_COUNT)  # 기본 150(2026-11-17 사용자 결정)

    @field_validator("prompt")
    @classmethod
    def _prompt(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("취향 문구를 적어 주세요")
        return value


@router.post("", status_code=201)
def create_pick(data: PickIn, session: Session = Depends(get_session),
                user: models.User = Depends(current_user)) -> dict:
    pause.refuse_if_paused()  # 체험단 잠시 멈춤(app/trials/pause.py)
    expire_stale(session)
    if session.scalars(select(models.TrialPick.id).where(
        models.TrialPick.owner_id == user.id, models.TrialPick.active_slot == 1,
    )).first():
        raise HTTPException(409, "이미 고르는 중이에요. 끝나거나 중단한 뒤 다시 눌러 주세요")
    # 내 신청 작업이 PC에 넘어가 기다리거나 진행 중이면 새로 고르기를 받지 않는다(같은 줄에서 신청이 먼저라
    # 고르기가 한참 뒤에야 돌고, 그사이 다시 누르게 된다). 확인 필요(needs_review)는 사람 확인을 기다리는 것이라 막지 않는다.
    # 하루 한 번 자동 고르기(daily.ensure_daily_pick)는 연결기가 신청 다음 차례로 처리하므로 막지 않는다.
    if session.scalars(select(models.TrialExecution.id).where(
        models.TrialExecution.owner_id == user.id, models.TrialExecution.active_slot == 1,
        models.TrialExecution.status.in_(APPLY_RUNNING),
    )).first():
        raise HTTPException(409, "신청이 진행 중이에요. 신청이 끝나면 다시 골라 주세요")
    if not user.aside_profile:
        raise HTTPException(409, NO_PROFILE)
    if not online(session):
        raise HTTPException(503, "PC 실행기가 연결되지 않았어요. PC에서 실행기를 먼저 켜 주세요")
    # 만든 시각은 하루 묶음(daily.news·오늘 이미 골랐나)과 같은 시계로 남긴다(모델 기본값은 실제 시각이라
    # 가짜 시계 테스트가 실제 날짜에 따라 깨졌다)
    created = daily.now()
    pick = models.TrialPick(owner_id=user.id, prompt=data.prompt, max_count=data.max_count, status="queued",
                            active_slot=1, message="PC 실행기에 전달하는 중이에요", result={},
                            created_at=created, updated_at=created)
    session.add(pick)
    trial_settings.remember_prompt(trial_settings.get_row(session, user.id, lock=True), data.prompt)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "이미 고르는 중이에요. 끝나거나 중단한 뒤 다시 눌러 주세요") from None
    logger.info("trial pick queued", extra={"job_id": f"pick-{pick.id}", "stage": "pick_queued"})
    return output(pick)


@router.get("/current")
def current_pick(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    expire_stale(session)
    pick = session.scalars(select(models.TrialPick).where(models.TrialPick.owner_id == user.id)
                           .order_by(models.TrialPick.id.desc())).first()
    row = trial_settings.get_row(session, user.id)
    session.commit()
    recent = [p for p in (row.recent_prompts or []) if isinstance(p, str)]
    return {"enabled": enabled(), "connected": online(session), "pick": output(pick) if pick else None,
            "recent_prompts": recent, "max_count": MAX_COUNT, "has_aside_profile": bool(user.aside_profile)}


class ForgetPromptIn(BaseModel):
    prompt: str = Field(max_length=MAX_PROMPT_CHARS)


@router.delete("/recent-prompts")
def forget_recent_prompt(data: ForgetPromptIn, session: Session = Depends(get_session),
                         user: models.User = Depends(current_user)) -> dict:
    """최근 취향 문구 하나 지우기(내 기록만, 글자 그대로 같은 것). 없는 문구면 그대로 둔다."""
    row = trial_settings.get_row(session, user.id, lock=True)
    trial_settings.forget_prompt(row, data.prompt)
    session.commit()
    return {"recent_prompts": [p for p in (row.recent_prompts or []) if isinstance(p, str)]}


@router.post("/{pick_id}/cancel")
def cancel_pick(pick_id: int, session: Session = Depends(get_session),
                user: models.User = Depends(current_user)) -> dict:
    pick = _get(session, pick_id, user)
    if pick.status in ACTIVE:
        running = pick.status == "running"
        pick.status, pick.active_slot = "cancelled", None
        pick.message = ("중단했어요. Aside가 이미 훑는 중이면 PC에서 끝날 때까지 돌 수 있지만 결과는 저장하지 않아요"
                        if running else "중단했어요")
        session.commit()
        logger.info("trial pick cancelled", extra={"job_id": f"pick-{pick.id}", "stage": "pick_cancel"})
    return output(pick)


# ---------------------------------------------------------------- 연결기용

class OwnedInput(BaseModel):
    claim_token: str = Field(min_length=64, max_length=64)


class ResultInput(OwnedInput):
    # 항목 형식은 하나씩 검사해 틀린 것만 센다(요청 전체를 거절하지 않음)
    candidates: list[Any] = Field(default_factory=list, max_length=MAX_CANDIDATES_IN)
    session_id: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=2000)
    # Aside가 훑어본 체험단 수(같은 체험단은 한 번). 모르면 None
    scanned: int | None = Field(default=None, ge=0, le=100000)
    # Aside가 목록에서 본 체험단 번호 전부(후보로 고르지 않은 것도). 매일 소식의 '새로 올라온 수'에 쓴다
    scanned_ids: list[Any] = Field(default_factory=list, max_length=daily.MAX_SCANNED_IDS)
    # 목록 화면에서 본 무신사 로그인 상태(T2). 모르면 None(예전 연결기)
    logged_in: bool | None = None


class FailInput(OwnedInput):
    detail: str = Field(default="", max_length=2000)
    session_id: str = Field(default="", max_length=80)
    # 보안 확인(Cloudflare '사람인지 확인'·캡차)에서 멈췄으면 True(지시문 답 blocked_reason "challenge").
    # 로그인 풀림이 아니고, 1시간 뒤 다시 하기도 없다. 막힘이 시작될 때만 메일 한 번(blocked.py)
    challenge: bool = False


# 고르기가 보안 확인에 막혔을 때 화면 메시지(체험단 화면의 안내 띠와 같은 내용)
CHALLENGE_PICK_MESSAGE = ("고르지 못했어요: 무신사 보안 확인(사람인지 확인)에 막혔어요. 서버 노트북의 Aside 브라우저(이 계정 프로필)에서 "
                          "체크를 직접 누른 뒤 체험단 화면의 [체크 통과했어요]를 눌러 주세요.")


@agent_router.post("/claim", dependencies=[Depends(authenticate_agent)])
def claim_pick(data: claim_keys.ClaimInput | None = None, session: Session = Depends(get_session)) -> dict:
    from app.trials.checks import expire_stale as expire_stale_checks  # 순환 import 방지

    expire_stale(session)
    expire_stale_checks(session)
    if not online(session):
        raise HTTPException(409, "새 PC 실행기의 연결을 먼저 확인해 주세요")
    request_id = claim_keys.request_of(data)
    token = claim_keys.token_for("pick", request_id)
    if request_id:
        # 대답을 잃고 다시 보낸 claim(같은 번호): 그 번호로 맡긴 고르기가 아직 진행 중이면 같은 작업을 다시 준다
        again = session.scalars(select(models.TrialPick).where(
            models.TrialPick.claim_token == token, models.TrialPick.status == "running")).first()
        if again is not None:
            logger.info("trial pick claim resent", extra={"job_id": f"pick-{again.id}", "stage": "pick_claim"})
            return _claim_body(session, again, token, owner_profile(session, again.owner_id))
    if pause.paused():
        return {"pick": None}  # 잠시 멈춤: 대기 작업은 그대로 두고 내주지 않는다(풀면 이어 감)
    daily.ensure_daily_pick(session)
    # 줄마다 하나(docs/tasks/aside-lanes.md): 체험단 줄에서 이미 훑는 작업(결과 확인 포함)이 있으면 주지 않는다.
    # 대기 작업은 먼저 만든 것부터. 후기 줄 작업은 보지 않는다.
    other = aliased(models.TrialPick)
    busy = exists().where(other.status == "running") | exists().where(models.TrialCheck.status == "running")
    while True:
        if session.scalar(select(busy)):
            return {"pick": None}
        pick = session.scalars(select(models.TrialPick).where(
            models.TrialPick.active_slot == 1, models.TrialPick.status == "queued",
        ).order_by(  # 수동 고르기 먼저, 그다음 하루 한 번 자동 고르기
            case((models.TrialPick.trigger == "daily", 1), else_=0), models.TrialPick.id)).first()
        if pick is None:
            return {"pick": None}
        profile = owner_profile(session, pick.owner_id)
        if profile:
            break
        pick.status, pick.active_slot = "failed", None
        pick.message = "고르지 못했어요: " + NO_PROFILE
        session.commit()
        logger.warning("trial pick without aside profile", extra={"job_id": f"pick-{pick.id}", "stage": "pick_claim"})
    # 조건부 UPDATE로 두 실행기가 같은 작업을 맡지 못하게 한다.
    changed = session.execute(update(models.TrialPick).where(
        models.TrialPick.id == pick.id, models.TrialPick.status == "queued", ~busy,
    ).values(status="running", claim_token=token, claimed_at=now(), updated_at=now(),
             message="Aside가 체험단 목록을 훑고 있어요").execution_options(synchronize_session=False))
    session.commit()
    if not changed.rowcount:
        return {"pick": None}
    session.refresh(pick)
    logger.info("trial pick claimed", extra={"job_id": f"pick-{pick.id}", "stage": "pick_claim"})
    return _claim_body(session, pick, token, profile)


def _claim_body(session: Session, pick: models.TrialPick, token: str, profile: str) -> dict:
    row = trial_settings.get_row(session, pick.owner_id)
    criteria = (row.option_criteria or "").strip()
    exclude = (row.exclude_criteria or "").strip()
    session.commit()
    return {"pick": {"id": pick.id, "prompt": pick.prompt, "max_count": pick.max_count, "list_url": LIST_URL,
                     "exclude_event_ids": known_event_ids(session, pick.owner_id), "option_criteria": criteria,
                     "exclude_criteria": exclude},
            "claim_token": token, "aside_profile": profile}


@agent_router.post("/{pick_id}/check", dependencies=[Depends(authenticate_agent)])
def check_pick(pick_id: int, data: OwnedInput, session: Session = Depends(get_session)) -> dict:
    expire_stale(session)
    pick = _owned(session, pick_id, data.claim_token)
    return {"status": pick.status, "cancelled": pick.status == "cancelled"}


def _fill(trial: models.Trial, title: str, brand: str, image_url: str, reason: str, option: str,
          deadline: datetime | None) -> None:
    """이미 있는 후보는 비어 있는 칸만 채운다(사용자가 고친 옵션·상태·메모는 건드리지 않는다)."""
    if brand and not trial.brand:
        trial.brand = brand
    if image_url and not trial.image_url:
        trial.image_url = image_url
    if reason and not trial.pick_reason:
        trial.pick_reason = reason
    if option and not trial.options and trial.status in (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_FAILED):
        trial.options = option
    if deadline and trial.apply_end is None:
        trial.apply_end = deadline
    if title and not (trial.title or "").strip():
        trial.title = title


def _matches(words: list[str], title: str, brand: str) -> bool:
    """제외 낱말이 상품명이나 브랜드에 들어 있는지(대소문자·띄어쓰기 무시). 둘을 이어 붙여 걸리지 않게 따로 본다."""
    targets = (trial_settings.normalize(title), trial_settings.normalize(brand))
    return any(word in target for word in words for target in targets)


# 앱 밖 신청을 상품명으로 거를 때 보는 상태: 신청 중이거나 당첨된 것. 미선정은 같은 상품이 다시 열리면 또 신청할 수 있게 뺀다
OUTSIDE_BLOCKING = (models.TRIAL_APPLIED, models.TRIAL_APPLYING, models.TRIAL_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED)


def _outside_titles(session: Session, owner_id: int | None) -> set[str]:
    """T-history: 응모 내역에서 가져온 카드(source_key 'history-…')는 체험단 번호를 모른다(응모 내역에 번호가 없음, 2026-11-19
    화면 조사 A16). 그래서 제외 번호로는 못 거르고, 신청 중·당첨인 그 카드들의 느슨한 상품명으로 거른다."""
    rows = session.scalars(select(models.Trial.title).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        models.Trial.source_key.like("history-%"), models.Trial.status.in_(OUTSIDE_BLOCKING),
    ))
    return {key for key in (loose_title(t) for t in rows) if key}


def ingest(session: Session, pick: models.TrialPick, candidates: list[Any]) -> dict:
    """후보를 거르고 trials에 넣는다. 돌려주는 값은 개수 요약."""
    summary = {"added": 0, "excluded": 0, "duplicates": 0, "invalid": 0, "over": 0}
    seen: set[str] = set()
    # 제외 조건의 낱말이 상품명·브랜드에 있으면 넣지 않는다(문장형 조건은 AI가 고를 때 판단)
    words = trial_settings.exclude_words(trial_settings.get_row(session, pick.owner_id).exclude_criteria)
    outside = _outside_titles(session, pick.owner_id)
    for raw in candidates:
        if not isinstance(raw, dict):
            summary["invalid"] += 1
            continue
        event = _event_id(raw)
        title = _one_line(raw.get("title"), 300)
        if not event or not title:
            summary["invalid"] += 1
            continue
        if event in seen:
            summary["duplicates"] += 1
            continue
        seen.add(event)
        url = MUSINSA_EVENT_URL.format(event)
        brand = _one_line(raw.get("brand"), 200)
        if words and _matches(words, title, brand):
            summary["excluded"] += 1
            continue
        image_url = _image_url(raw.get("image_url"))
        reason = _one_line(raw.get("reason"), 500)
        option = _one_line(raw.get("option"), 300)
        deadline = _deadline(raw.get("deadline"))
        announce = parse_announce(raw.get("announce_at"))
        trial = session.scalars(select(models.Trial).where(models.Trial.owner_id == pick.owner_id, or_(
            (models.Trial.source == models.TRIAL_SOURCE_MUSINSA) & (models.Trial.source_key == event),
            models.Trial.url == url,
        )).order_by(models.Trial.id).with_for_update()).first()
        if trial is not None and announce is not None:
            trial.announce_at = announce  # 발표일은 새로 본 값으로(빈 값으로는 덮지 않는다)
        if trial is not None and trial.status in EXCLUDED_STATUSES:
            summary["excluded"] += 1
            continue
        if trial is None and loose_title(title) in outside:
            summary["excluded"] += 1  # 앱 밖에서 이미 신청한 체험단(응모 내역에서 가져온 카드와 상품명이 같음)
            continue
        if trial is not None:
            _fill(trial, title, brand, image_url, reason, option, deadline)
            summary["duplicates"] += 1
            continue
        if summary["added"] >= pick.max_count:
            summary["over"] += 1
            continue
        session.add(models.Trial(
            owner_id=pick.owner_id, source=models.TRIAL_SOURCE_MUSINSA, source_key=event, url=url, title=title, brand=brand,
            image_url=image_url, option_hint="", apply_end=deadline, announce_at=announce,
            status=models.TRIAL_NEW, options=option,
            note="", last_error="", pick_id=pick.id, pick_reason=reason,
        ))
        session.flush()
        summary["added"] += 1
    return summary


def since_label(since: datetime | None, at: datetime) -> str:
    """'새로 올라온' 기준 시점 문구. 앞선 기록 고르기가 어제면 '어제 이후', 같은 날이면 '앞선 고르기(HH:MM) 이후',
    하루 이상 건너뛰었으면 '마지막 고르기(M/D) 이후'. 모르면 '지난 기록 이후'."""
    if since is None:
        return "지난 기록 이후"
    local, today = _utc(since).astimezone(KST), _utc(at).astimezone(KST).date()
    gap = (today - local.date()).days
    if gap == 1:
        return "어제 이후"
    if gap <= 0:
        return f"앞선 고르기({local:%H:%M}) 이후"
    return f"마지막 고르기({local.month}/{local.day}) 이후"


def headline(summary: dict, since: str) -> tuple[str, str]:
    """신규를 센 고르기의 두 줄(2026-11-19 사용자 요청). 첫 기록 날은 한 줄."""
    # 열려 있는 전체: Aside가 센 수와 본 번호 수(목록에서 빠뜨린 고른 후보 포함) 중 큰 것
    counts = [v for v in (summary.get("scanned"), summary.get("seen_total")) if isinstance(v, int) and not isinstance(v, bool)]
    total = max(counts) if counts else summary.get("new", 0)
    if summary.get("baseline"):
        return f"처음 기록이라 새로 올라온 수는 내일부터 나와요 · 열려 있는 전체 {total}건 중 {summary['added']}건 골랐어요", ""
    return (f"{since} 새로 올라온 체험단 {summary.get('new', 0)}건 · 그중 {summary['added_new']}건 골랐어요",
            f"(열려 있는 전체 {total}건 · 오늘 후보로 담은 것 {summary['added']}건)")


def summary_message(summary: dict, note: str, at: datetime | None = None) -> str:
    """고르기 완료 문구. 신규 수(added_new)를 센 고르기는 두 줄
    '어제 이후 새로 올라온 체험단 N건 · 그중 M건 골랐어요' / '(열려 있는 전체 X건 · 오늘 후보로 담은 것 Y건)'.
    기준 시점은 summary['since_at'](앞선 기록 고르기 시각)로 정한다(since_label). 예전 고르기(added_new 없음)는 예전 문구."""
    scanned = summary.get("scanned")
    counted = isinstance(summary.get("added_new"), int)
    if counted:
        since = summary.get("since_at")
        since_at = datetime.fromisoformat(since) if isinstance(since, str) and since else None
        first, second = headline(summary, since_label(since_at, at or daily.now()))
        parts = [first + ("\n" + second if second else "")]
    elif isinstance(scanned, int):
        parts = [f"전체 {scanned}개 중 {summary['added']}개를 후보로 추가했어요"]
    else:
        parts = [f"후보 {summary['added']}개를 추가했어요"]
    labels = (("excluded", "이미 신청·제외 조건·관심 없음이라 뺀 것"), ("duplicates", "이미 목록에 있던 것"),
              ("invalid", "형식이 틀려 버린 것"), ("over", "최대 개수를 넘어 버린 것"))
    parts += [f"{label} {summary[key]}개" for key, label in labels if summary.get(key)]
    if isinstance(summary.get("new"), int) and not counted:
        parts.append(f"처음 기록: 열려 있던 체험단 {summary['new']}개" if summary.get("baseline")
                     else f"새로 본 체험단 {summary['new']}개")
    message = " · ".join(parts)
    if note:
        message += f" · Aside 메모: {note}"
    return message[:2000]


def _last_recorded_pick_at(session: Session, pick: models.TrialPick) -> datetime | None:
    """이 고르기보다 앞서 끝난, 본 번호를 기록한 고르기의 만든 시각(최근 것). 없으면 None."""
    for row in session.scalars(select(models.TrialPick).where(
        models.TrialPick.owner_id == pick.owner_id, models.TrialPick.id < pick.id, models.TrialPick.status == "done",
    ).order_by(models.TrialPick.id.desc()).limit(50)):
        result = row.result if isinstance(row.result, dict) else {}
        if result.get("seen_recorded") or isinstance(result.get("new"), int):
            return row.created_at
    return None


@agent_router.post("/{pick_id}/result", dependencies=[Depends(authenticate_agent)])
def submit_result(pick_id: int, data: ResultInput, session: Session = Depends(get_session)) -> dict:
    pick = _owned(session, pick_id, data.claim_token)
    if pick.status == "cancelled":
        return {"accepted": False, "pick": output(pick)}
    if pick.status == "done" or (pick.status == "failed" and (pick.result or {}).get("nothing_read")):
        return {"accepted": True, "pick": output(pick)}  # 응답 유실로 다시 보낸 결과
    if pick.status != "running":
        raise HTTPException(409, "이미 끝난 고르기 작업이에요")
    ids = daily.clean_ids(data.scanned_ids)
    if not data.candidates and not ids and not data.scanned:
        return _finish_nothing_read(session, pick, data)
    summary = ingest(session, pick, data.candidates)
    if data.scanned is not None:
        summary["scanned"] = data.scanned
    elif ids:
        summary["scanned"] = len(ids)
    if ids:
        # '새로 올라온' 기준 시점: 이 계정의 앞선 기록 고르기(본 번호를 보낸 것)
        since = _last_recorded_pick_at(session, pick)
        if since is not None:
            summary["since_at"] = _utc(since).isoformat()
        # 고른 후보도 본 것이다(목록에서 빠뜨렸어도)
        picked = [str(t) for t in session.scalars(select(models.Trial.source_key).where(models.Trial.pick_id == pick.id))]
        ids = daily.clean_ids(ids + picked)
        new_keys: set[str] = set()
        new, first_ever = daily.record_seen(session, pick.owner_id, ids, new_keys)
        summary["new"], summary["seen_total"] = new, len(ids)
        # 이번에 추가한 후보(이 고르기가 만든 체험단) 중 이번에 처음 본 것. 신규 판단은 new와 같은 기준(trial_seen)
        summary["added_new"] = sum(1 for key in daily.clean_ids(picked) if key in new_keys)
        summary["seen_recorded"] = True  # 매일 소식: 이 고르기로 본 번호를 기록함(없으면 그날 '새로 올라온 수'는 기록 전)
        if first_ever:
            summary["baseline"] = True
    if data.logged_in is not None:
        summary["logged_in"] = data.logged_in
    pick.status, pick.active_slot, pick.result = "done", None, summary
    pick.updated_at = daily.now()  # 끝난 시각: 보안 확인 막힘(blocked.py)이 실패 시각과 같은 시계로 비교한다
    pick.aside_session = _one_line(data.session_id, 80)
    pick.message = summary_message(summary, _one_line(data.note, 300), pick.created_at)
    if data.logged_in is False:
        pick.message = (pick.message + " · 무신사 로그인이 풀려 있었어요(목록은 로그인 없이 읽음)")[:2000]
    logins.report(session, pick.owner_id, logins.MUSINSA, data.logged_in,
                  "고르기 목록 화면: " + ("로그인 표시 있음" if data.logged_in else "로그인 버튼 보임") if data.logged_in is not None else "")
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "후보를 저장하는 중에 다른 변경과 겹쳤어요. 다시 보내 주세요") from None
    logger.info("trial pick done: %d added", summary["added"], extra={"job_id": f"pick-{pick.id}", "stage": "pick_result"})
    notify_daily(session, pick)
    return {"accepted": True, "pick": output(pick)}


NOTHING_READ_MESSAGE = "고르지 못했어요: 목록에서 아무것도 읽지 못했어요"


def _finish_nothing_read(session: Session, pick: models.TrialPick, data: "ResultInput") -> dict:
    """후보도 본 번호도 훑은 수도 없는 '성공' 답은 일반 실패로 닫는다(2026-12-02). done이 아니라서 보안 확인 막힘
    (blocked.last_success_at)을 풀지 않는다. 보안 확인 실패(result.challenge)는 아니라 자동 고르기 알림·1시간 재시도는 그대로."""
    note = _one_line(data.note, 300)
    pick.status, pick.active_slot = "failed", None
    pick.updated_at = daily.now()
    pick.aside_session = _one_line(data.session_id, 80)
    pick.result = {**(pick.result or {}), "nothing_read": True}
    pick.message = (NOTHING_READ_MESSAGE + (f" · Aside 메모: {note}" if note else ""))[:2000]
    logins.report(session, pick.owner_id, logins.MUSINSA, None)
    session.commit()
    logger.warning("trial pick read nothing", extra={"job_id": f"pick-{pick.id}", "stage": "pick_result"})
    notify_daily(session, pick)
    return {"accepted": True, "pick": output(pick)}


@agent_router.post("/{pick_id}/fail", dependencies=[Depends(authenticate_agent)])
def fail_pick(pick_id: int, data: FailInput, session: Session = Depends(get_session)) -> dict:
    pick = _owned(session, pick_id, data.claim_token)
    if pick.status in ACTIVE:
        # 막힘이 새로 시작되는지는 이 작업을 닫기 전에 본다
        starts = data.challenge and blocked.starts_block(session, pick.owner_id)
        pick.status, pick.active_slot = "failed", None
        pick.updated_at = daily.now()  # 실패 시각: 자동 고르기 다시 하기(daily.retry_at)와 같은 시계
        pick.aside_session = _one_line(data.session_id, 80)
        detail = _one_line(data.detail, 1500) or "알 수 없는 오류"
        if data.challenge:
            pick.result = {**(pick.result or {}), "challenge": True, **({"challenge_mailed": True} if starts else {})}
            pick.message = (CHALLENGE_PICK_MESSAGE + " · " + detail)[:2000]
        else:
            pick.message = "고르지 못했어요: " + detail
        logins.report(session, pick.owner_id, logins.MUSINSA, None)  # 실행 실패·보안 확인은 로그인 판단 못 함
        session.commit()
        logger.warning("trial pick failed", extra={"job_id": f"pick-{pick.id}", "stage": "pick_fail"})
        if data.challenge:
            if starts:
                blocked.mail(session, pick.owner_id)  # 실패 알림(notify_daily) 대신 막힘 시작 메일 한 통
        else:
            notify_daily(session, pick)
    return {"pick": output(pick)}
