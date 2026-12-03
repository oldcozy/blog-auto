"""/api/trials: 체험단 목록, 상태·옵션 고치기, 결과 기록(결과 확인 전 상품), 설정, 후보 비우기.

후보는 AI 고르기(app/trials/picks.py)로 들어오고, 실제 신청(Aside)은 app/trials/executions.py가 한다.
로그인 잠금은 main.py의 미들웨어가 /api/* 전체에 건다. 체험단은 계정별로 완전히 나뉜다(다른 사람 것은 404).
고정 경로(settings, clear)는 /{trial_id} 경로보다 먼저 등록한다(trial_id가 int라 섞이지 않지만 순서도 지킨다).
2026-11-16에 지운 링크로 추가(POST /api/trials)·가져오기(/import)·일괄 상태(/bulk)·규칙 분류는 docs/tasks/trials-removed.md.
"""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.auth import current_user
from app.db import get_session
from app.timeutil import now as _now
from app.trials import blocked, daily, pause
from app.trials import settings as trial_settings
from app.schemas import HomeStat, HomeSummary, HomeTodo
from app.trials.schemas import (
    ResultIn, TrialOut, TrialSettingsIn, TrialSettingsOut, TrialUpdate, _utc, attach_reviews, days_left, kst_date, parse_moment, review_due_date,
)

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials", tags=["trials"])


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
    return attach_reviews(session, list(session.scalars(query.options(selectinload(models.Trial.post)))))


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
        before = trial.status
        trial.status = changes.status
        # 후보·실패에서 [앱에서 신청함]으로 바꾸면 신청일은 오늘(예전 실패 시도의 날짜가 남아 있어도). 결과 확인이
        # 응모 내역의 신청일로 카드를 맞추기 때문(인계 기록 17-6). 결과 표시 취소(선정→신청함)는 날짜를 그대로 둔다
        fresh = before in (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_FAILED, models.TRIAL_SKIPPED)
        if changes.status == models.TRIAL_APPLIED and (trial.applied_at is None or fresh):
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
# 무신사 로그인 풀림은 service_logins(app/logins.py)가 정하고 홈의 빨간 안내 줄은 메인이 그린다(docs/tasks/login-state.md).
# 예전의 '최근 작업 메시지에 로그인 글자' 짐작(T9·T13)은 없앴다.


def _count(session: Session, owner_id: int, *statuses: str) -> int:
    return session.scalar(select(func.count()).select_from(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.status.in_(statuses))) or 0


# 홈 '오늘 새로'가 숫자가 아닐 때 숫자 아래 보이는 말(HomeStat.note)(체험단 화면 매일 소식 오늘 줄과 같은 말)
NEW_TODAY_NOTES = {"baseline": "처음 기록", "scanning": "훑는 중", "not_scanned": "아직 안 훑음", "not_recorded": "기록 전",
                   "paused": "잠시 멈춤"}


def new_today_stat(today: dict) -> tuple[int | None, str | None]:
    """홈 '오늘 새로' (값, 설명 note). 오늘(한국 날짜) trial_seen에 처음 기록된 체험단 번호 수.

    숫자가 아닌 경우(값 None, 이유는 note로 숫자 아래 작게):
    - 첫 기록인 날: 열려 있던 체험단을 처음 다 기록한 것이라 '새로 올라온' 수가 아니다 → '오늘 새로 · 처음 기록'
    - 오늘 고르기가 아직 안 돎 → '아직 안 훑음', 도는 중 → '훑는 중'
    - 돌았지만 본 번호를 안 보낸 예전 연결기 → '기록 전'
    - 체험단 잠시 멈춤(app/trials/pause.py)인데 오늘 센 것이 없음 → '잠시 멈춤'
    """
    if pause.paused() and not today.get("recorded"):
        note = "paused"
    elif today.get("baseline"):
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
    # 받음 카드, 그리고 무신사가 후기 마감을 보여 준 선정 카드(받기 전에도 마감이 정해져 있다)
    for trial in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == user.id,
        ((models.Trial.status == models.TRIAL_RECEIVED)
         & (models.Trial.received_at.is_not(None) | models.Trial.review_due_at.is_not(None)))
        | ((models.Trial.status == models.TRIAL_SELECTED) & models.Trial.review_due_at.is_not(None)),
    )):
        due = review_due_date(trial.review_due_at, trial.received_at)
        left = (due - kst_date(_now())).days
        if left > REVIEW_SOON_DAYS:
            continue
        todos.append(HomeTodo(
            key=f"trial-review-{trial.id}", title=f"{trial.title} 후기",
            detail="후기 마감이 지났어요" if left < 0 else ("오늘 후기 마감" if left == 0 else f"후기 마감 {left}일 남음"),
            # 무신사 후기가 주 작업(카드의 [무신사 후기 쓰기], docs/tasks/musinsa-trial-review.md)
            href="/trials?tab=after", action="후기 쓰기", due_days=left, priority=max(0, min(9, left)),
        ))
    announced = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == user.id, models.Trial.status == models.TRIAL_APPLIED,
        models.Trial.announce_at.is_not(None),
    )) if (days_left(t.announce_at) or 0) <= 0]
    if announced and pause.paused():
        # 체험단 잠시 멈춤: 결과 확인을 하지 않으니 당첨 알림 → [선정됐어요]로 안내(체험단 화면 맨 위 안내와 같은 말)
        todos.append(HomeTodo(key="trials-announced", title=f"발표 완료 {len(announced)}개 · 당첨 알림 확인",
                              detail="체험단은 잠시 멈췄어요. 무신사 당첨 알림을 받은 카드는 [선정됐어요]를 눌러 주세요",
                              href="/trials?tab=applied", action="보기", priority=12))
    elif announced and blocked.is_blocked(session, user.id):
        # 보안 확인에 막혀 자동 확인을 쉬는 동안은 [결과 확인]을 재촉하지 않고 당첨 알림 → [선정됐어요]로 안내(미선정은 맞추지 않아도 됨)
        todos.append(HomeTodo(key="trials-announced", title=f"발표 완료 {len(announced)}개 · 당첨 알림 확인",
                              detail="무신사 보안 확인에 막혀 자동 확인을 쉬어요. 당첨 알림을 받은 카드는 [선정됐어요]를 눌러 주세요",
                              href="/trials?tab=applied", action="보기", priority=12))
    elif announced:
        todos.append(HomeTodo(key="trials-announced", title=f"발표 완료 {len(announced)}개 결과 확인",
                              detail="Aside가 무신사 응모 내역을 읽어 당첨·미당첨을 표시해요",
                              href="/trials?tab=applied", action="결과 확인", priority=12))
    todos.sort(key=lambda t: (t.priority, t.due_days if t.due_days is not None else 99))
    return HomeSummary(stats=stats, todos=todos[:5], updated_at=_now())
