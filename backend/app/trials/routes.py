"""/api/trials: 체험단 목록, 상태·옵션 고치기, 결과 기록(결과 확인 전 상품), 설정, 후보 비우기.

후보는 AI 고르기(app/trials/picks.py)로 들어오고, 실제 신청(Aside)은 app/trials/executions.py가 한다.
로그인 잠금은 main.py의 미들웨어가 /api/* 전체에 건다. 체험단은 계정별로 완전히 나뉜다(다른 사람 것은 404).
고정 경로(settings, clear)는 /{trial_id} 경로보다 먼저 등록한다(trial_id가 int라 섞이지 않지만 순서도 지킨다).
2026-11-16에 지운 링크로 추가(POST /api/trials)·가져오기(/import)·일괄 상태(/bulk)·규칙 분류는 docs/tasks/trials-removed.md.
"""

import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.auth import current_user
from app.db import get_session
from app.trials import daily
from app.trials import settings as trial_settings
from app.schemas import HomeStat, HomeSummary, HomeTodo
from app.trials.schemas import (
    REVIEW_DAYS, ResultIn, TrialOut, TrialSettingsIn, TrialSettingsOut, TrialUpdate, _utc, days_left, kst_date, parse_moment,
)

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials", tags=["trials"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get(session: Session, trial_id: int, user: models.User, lock: bool = False) -> models.Trial:
    trial = session.get(models.Trial, trial_id, with_for_update=lock)
    if trial is None or trial.owner_id != user.id:
        raise HTTPException(404, "체험단을 찾지 못했어요")
    return trial


def _mark(trial: models.Trial, ok: bool, detail: str) -> None:
    if ok:
        trial.status = models.TRIAL_APPLIED
        trial.applied_at = _now()
        trial.last_error = ""
    else:
        trial.status = models.TRIAL_FAILED
        trial.last_error = detail.strip() or "신청하지 못했어요"


@router.get("", response_model=list[TrialOut])
def list_trials(
    status: str | None = Query(None, description="쉼표로 구분한 상태. 생략하면 skipped 빼고 전부"),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> list[models.Trial]:
    query = select(models.Trial).where(models.Trial.owner_id == user.id)
    if status:
        wanted = [part.strip() for part in status.split(",") if part.strip()]
        unknown = [part for part in wanted if part not in models.TRIAL_STATUSES]
        if unknown:
            raise HTTPException(422, f"모르는 상태예요: {', '.join(unknown)}")
        query = query.where(models.Trial.status.in_(wanted))
    else:
        query = query.where(models.Trial.status != models.TRIAL_SKIPPED)
    # 마감 빠른 순(마감 모름은 뒤), 같으면 최근 등록 먼저
    query = query.order_by(models.Trial.apply_end.is_(None), models.Trial.apply_end, models.Trial.id.desc())
    return list(session.scalars(query.options(selectinload(models.Trial.post))))


@router.get("/settings", response_model=TrialSettingsOut)
def get_settings(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.TrialSettings:
    row = trial_settings.get_row(session, user.id)
    session.commit()
    return row


@router.put("/settings", response_model=TrialSettingsOut)
def put_settings(data: TrialSettingsIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.TrialSettings:
    row = trial_settings.get_row(session, user.id, lock=True)
    if data.apply_consent is not None:
        row.apply_consent = data.apply_consent
    if data.delivery_request is not None:
        row.delivery_request = data.delivery_request
    if data.option_criteria is not None:
        row.option_criteria = data.option_criteria
    if data.exclude_criteria is not None:
        row.exclude_criteria = data.exclude_criteria
    if data.auto_check is not None:
        row.auto_check = data.auto_check
    if data.auto_pick is not None:
        row.auto_pick = data.auto_pick
    if data.auto_pick_prompt is not None:
        row.auto_pick_prompt = data.auto_pick_prompt
    session.commit()
    return row


@router.get("/daily")
def daily_news(days: int = Query(7, ge=1, le=daily.MAX_DAYS), session: Session = Depends(get_session),
               user: models.User = Depends(current_user)) -> dict:
    """매일 체험단 소식: 날짜별(한국 날짜) 새로 올라온 수·AI가 고른 수와 자동 고르기 상태(docs/tasks/trials-daily.md)."""
    return daily.news(session, user, days)


# 한꺼번에 지울 수 있는 상태: 신청 전 후보만. 관심 없음(skipped)은 다음 고르기에서 빼려고 남긴다.
# 신청함·선정 이후 기록도 남긴다
CLEARABLE = (models.TRIAL_NEW, models.TRIAL_PLANNED)


@router.post("/clear")
def clear_unapplied(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """후보 목록 비우기: 신청 전 후보(new, planned)를 모두 지운다.

    관심 없음·신청 기록(신청 중·신청함·실패·선정 이후)은 남긴다. 진행 중인 실제 신청 묶음에 들어 있는 상품도 남긴다.
    지운 뒤 다시 고르면 같은 상품이 후보로 다시 들어올 수 있다.
    """
    busy: set[int] = set()
    for job in session.scalars(select(models.TrialExecution).where(
        models.TrialExecution.owner_id == user.id, models.TrialExecution.active_slot == 1,
    )):
        busy.update(int(item["trial_id"]) for item in job.items or [])
    targets = list(session.scalars(select(models.Trial).where(
        models.Trial.owner_id == user.id, models.Trial.status.in_(CLEARABLE),
    )))
    deleted = 0
    for trial in targets:
        if trial.id in busy:
            continue
        session.delete(trial)
        deleted += 1
    session.commit()
    kept = session.scalar(select(func.count()).select_from(models.Trial).where(models.Trial.owner_id == user.id)) or 0
    logger.info("trials cleared: %d deleted", deleted, extra={"stage": "trials"})
    return {"deleted": deleted, "kept": kept}


@router.get("/{trial_id}", response_model=TrialOut)
def get_trial(trial_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Trial:
    """체험단 하나(새 글 화면의 ?trial= 등). 내 것만, 아니면 404."""
    return _get(session, trial_id, user)


@router.patch("/{trial_id}", response_model=TrialOut)
def update_trial(trial_id: int, changes: TrialUpdate, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Trial:
    trial = _get(session, trial_id, user, lock=True)
    if changes.title is not None:
        trial.title = changes.title.strip()
    if changes.options is not None:
        trial.options = changes.options.strip()
    if changes.note is not None:
        trial.note = changes.note.strip()
    if changes.status is not None and changes.status != trial.status:
        trial.status = changes.status
        if changes.status == models.TRIAL_APPLIED and trial.applied_at is None:
            trial.applied_at = _now()
        # 받음으로 바꾸면 받은 날을 오늘로(이미 있으면 둔다). 이전 상태로 되돌려도 받은 날은 남긴다
        if changes.status == models.TRIAL_RECEIVED and trial.received_at is None:
            trial.received_at = _now()
    if "received_at" in changes.model_fields_set:
        trial.received_at = parse_moment(changes.received_at) if changes.received_at is not None else None
    if "post_id" in changes.model_fields_set:
        if changes.post_id is not None:
            post = session.get(models.Post, changes.post_id)
            if post is None or post.owner_id != user.id:
                raise HTTPException(404, "연결할 글을 찾지 못했어요")
        trial.post_id = changes.post_id
    session.commit()
    return trial


@router.delete("/{trial_id}", status_code=204)
def delete_trial(trial_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    session.delete(_get(session, trial_id, user, lock=True))
    session.commit()


@router.post("/{trial_id}/result", response_model=TrialOut)
def mark_result(trial_id: int, data: ResultIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Trial:
    """신청 결과를 손으로 표시한다(카드의 신청됨/실패 버튼: 에이전트 결과 미확인 상품을 사용자가 확인한 뒤)."""
    trial = _get(session, trial_id, user, lock=True)
    _mark(trial, data.ok, data.error)
    session.commit()
    return trial


# ---------------------------------------------------------------- 홈 '한눈에 보기' (docs/tasks/home.md)

home_router = APIRouter(prefix="/api/home", tags=["home"])

REVIEW_SOON_DAYS = 5  # 후기 마감이 이 날 안으로 남으면 '오늘 할 일'
# Aside가 로그인 화면에서 멈춘 것으로 보는 메시지(연결기 문구: "무신사 로그인 확인 실패", "로그인·인증 확인 필요" 등).
# 화면 맨 위 상태 줄(TrialStatusStrip)과 같은 규칙
LOGIN_RE = re.compile(r"로그인|본인\s*인증")
# 신청의 시작 전 점검은 Aside가 logged_in=false로 답했을 때만 이 문구를 남긴다(연결기 LOGIN_LOST).
# 시간 초과·크레딧 부족·답 해석 실패는 로그인 풀림이 아니다(T4)
PREFLIGHT_LOGIN_LOST = "무신사 로그인 풀림"
LOGIN_RECENT = timedelta(days=3)


def execution_login_lost(status: str, message: str) -> bool:
    if status == "preflight_failed":
        return PREFLIGHT_LOGIN_LOST in (message or "")
    return status == "needs_review" and bool(LOGIN_RE.search(message or ""))


def _count(session: Session, owner_id: int, *statuses: str) -> int:
    return session.scalar(select(func.count()).select_from(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.status.in_(statuses))) or 0


def _login_lost(session: Session, owner_id: int) -> bool:
    """마지막으로 끝난 작업(신청·고르기·결과 확인 중 가장 최근)이 로그인 화면이라 멈췄는지. 진행 중 작업이 있으면 False."""
    execution = session.scalars(select(models.TrialExecution).where(models.TrialExecution.owner_id == owner_id)
                                .order_by(models.TrialExecution.created_at.desc()).limit(1)).first()
    pick = session.scalars(select(models.TrialPick).where(models.TrialPick.owner_id == owner_id)
                           .order_by(models.TrialPick.id.desc()).limit(1)).first()
    check = session.scalars(select(models.TrialCheck).where(models.TrialCheck.owner_id == owner_id)
                            .order_by(models.TrialCheck.id.desc()).limit(1)).first()
    if (execution and execution.status in ("queued", "starting", "running")) or \
            (pick and pick.status in ("queued", "running")) or (check and check.status in ("queued", "running")):
        return False
    finished = []
    if execution:
        finished.append((execution.updated_at, execution_login_lost(execution.status, execution.message)))
    if pick:
        finished.append((pick.updated_at, pick.status in ("failed", "done") and not (pick.result or {}).get("added")
                         and bool(LOGIN_RE.search(pick.message or ""))))
    if check:
        finished.append((check.finished_at or check.updated_at, check.status == "failed"
                         and bool(LOGIN_RE.search(check.message or ""))))
    if not finished:
        return False
    at, login = max(finished, key=lambda pair: _utc(pair[0]))
    return login and _now() - _utc(at) < LOGIN_RECENT


# 홈 '오늘 새로'가 숫자가 아닐 때 숫자 아래 보이는 말(HomeStat.note)(체험단 화면 매일 소식 오늘 줄과 같은 말)
NEW_TODAY_NOTES = {"baseline": "처음 기록", "scanning": "훑는 중", "not_scanned": "아직 안 훑음", "not_recorded": "기록 전"}


def new_today_stat(today: dict) -> tuple[int | None, str | None]:
    """홈 '오늘 새로' (값, 설명 note). 오늘(한국 날짜) trial_seen에 처음 기록된 체험단 번호 수.

    숫자가 아닌 경우(값 None, 이유는 note로 숫자 아래 작게):
    - 첫 기록인 날: 열려 있던 체험단을 처음 다 기록한 것이라 '새로 올라온' 수가 아니다 → '오늘 새로 · 처음 기록'
    - 오늘 고르기가 아직 안 돎 → '아직 안 훑음', 도는 중 → '훑는 중'
    - 돌았지만 본 번호를 안 보낸 예전 연결기 → '기록 전'
    """
    if today.get("baseline"):
        note = "baseline"
    elif today.get("recorded"):
        return today["new"], None
    elif today.get("status") in ("queued", "running"):
        note = "scanning"
    elif not today.get("pick_ids"):
        note = "not_scanned"
    else:
        note = "not_recorded"
    return None, NEW_TODAY_NOTES[note]


@home_router.get("/trials", response_model=HomeSummary)
def home_trials(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> HomeSummary:
    """홈 체험단 카드: 오늘 새로 올라옴(매일 소식, 기록 전이면 null) · AI Pick · 신청완료 · 선정결과(체험단 화면 탭 이름·개수와 같게), 그리고 오늘 할 일."""
    new_today, new_note = new_today_stat(daily.news(session, user, 1)["today"])
    stats = [
        HomeStat(key="new_today", label="오늘 새로", value=new_today, href="/trials?tab=candidates", note=new_note),
        HomeStat(key="candidates", label="AI Pick", value=_count(session, user.id, models.TRIAL_NEW, models.TRIAL_PLANNED),
                 href="/trials?tab=candidates"),
        # 신청완료 탭 = 신청 진행·확인 중 + 신청함 + 신청 실패(화면 tabOf와 같게)
        HomeStat(key="applied", label="신청완료",
                 value=_count(session, user.id, models.TRIAL_APPLYING, models.TRIAL_APPLIED, models.TRIAL_FAILED),
                 href="/trials?tab=applied"),
        # 선정결과 탭 = 선정 · 받음 · 글 씀 · 미선정
        HomeStat(key="after", label="선정결과",
                 value=_count(session, user.id, models.TRIAL_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED,
                              models.TRIAL_NOT_SELECTED),
                 href="/trials?tab=after"),
    ]

    todos: list[HomeTodo] = []
    if _login_lost(session, user.id):
        todos.append(HomeTodo(key="trials-login", title="Aside 무신사 로그인이 풀렸어요",
                              detail="Aside 브라우저에서 다시 로그인(자동 로그인 체크)한 뒤 다시 시도해 주세요",
                              href="/trials", action="확인하기", priority=5))
    for trial in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == user.id, models.Trial.status == models.TRIAL_RECEIVED,
        models.Trial.received_at.is_not(None),
    )):
        left = (kst_date(trial.received_at) + timedelta(days=REVIEW_DAYS) - kst_date(_now())).days
        if left > REVIEW_SOON_DAYS:
            continue
        todos.append(HomeTodo(
            key=f"trial-review-{trial.id}", title=f"{trial.title} 후기",
            detail="후기 마감이 지났어요" if left < 0 else ("오늘 후기 마감" if left == 0 else f"후기 마감 {left}일 남음"),
            href=f"/new?trial={trial.id}", action="글 쓰기", due_days=left, priority=max(0, min(9, left)),
        ))
    announced = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == user.id, models.Trial.status == models.TRIAL_APPLIED,
        models.Trial.announce_at.is_not(None),
    )) if (days_left(t.announce_at) or 0) <= 0]
    if announced:
        todos.append(HomeTodo(key="trials-announced", title=f"발표 완료 {len(announced)}개 결과 확인",
                              detail="Aside가 무신사 응모 내역을 읽어 당첨·미당첨을 표시해요",
                              href="/trials?tab=applied", action="결과 확인", priority=12))
    todos.sort(key=lambda t: (t.priority, t.due_days if t.due_days is not None else 99))
    return HomeSummary(stats=stats, todos=todos[:5], updated_at=_now())
