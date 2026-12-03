"""결과 확인: 자동 일정(2026-12-02 checks.py에서 그대로 옮김). 확인할 대상 고르기, 하루 한 번 자동 작업 만들기,
연결기에 넘길 '이미 아는 카드'·탭별 번호 목록. 고르기의 하루 한 번 일정은 daily.py에 따로 있다.

예전 이름(`checks.ensure_daily`, `checks.due_trials` 등)은 checks가 다시 내보낸다.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.timeutil import kst_date as _kst_day
from app.trials import blocked, check_common, pause
from app.trials.check_common import AFTER_STATUSES, LOGIN_TRIGGER
from app.trials.check_report import APP_GROUPS, app_counts
from app.trials.schemas import KST, _utc, musinsa_product_url

logger = logging.getLogger("app")

MAX_TRIALS = 200  # claim 때 넘기는 신청함 체험단 수 상한(최근 신청 순)
DAILY_INTERVAL = timedelta(hours=24)
MAX_KNOWN = 60  # incremental: Aside에게 넘기는 '이미 반영된 것'(최근 것부터) 수
WIN_FILL_STATUSES = (models.TRIAL_SELECTED, models.TRIAL_RECEIVED)  # 후기 마감·사진 주소를 채울 당첨 카드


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
    tomorrow = _kst_day(at or check_common.now()) + timedelta(days=1)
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
    recent = session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == owner_id, models.TrialCheck.trigger != LOGIN_TRIGGER,
    ).order_by(models.TrialCheck.id.desc()).limit(2)).all()
    if not recent:
        return at
    last = recent[0]
    if last.status == "failed":
        # 자동 확인이 연결기가 다시 켜지는 바람에 닫혔으면 24시간을 기다리지 않고 한 번 바로 다시(2026-12-03).
        # 다시 만든 것도 같은 이유로 닫히면 그때는 24시간 뒤(연결기가 계속 죽는 동안 Aside를 되풀이해 돌리지 않게)
        if last.trigger == "daily" and _restarted(last) and not (len(recent) > 1 and _restarted(recent[1])):
            return at
        # 실패한 뒤 무신사 로그인이 다시 확인됐으면([다시 로그인했어요]) 24시간을 기다리지 않고 바로(T3)
        row = logins.get(session, owner_id, logins.MUSINSA)
        ended = _utc(last.finished_at or last.updated_at)
        if row is not None and row.state == models.LOGIN_OK and row.changed_at and _utc(row.changed_at) > ended:
            return at
        # 보안 확인에 막혀 실패했는데 그 뒤 막힘이 풀렸으면([체크 통과했어요] 등) 밀린 확인을 바로
        if isinstance(last.result, dict) and last.result.get("challenge") and not blocked.is_blocked(session, owner_id):
            return at
    return _utc(last.created_at) + DAILY_INTERVAL


def _restarted(check: models.TrialCheck) -> bool:
    """연결기가 다시 켜져서 실패로 닫힌 확인인지(checks.fail_check의 restarted)."""
    return check.status == "failed" and isinstance(check.result, dict) and bool(check.result.get("restarted"))


def auto_check_allowed(session: Session, user: models.User) -> bool:
    """이 계정에 지금 자동 결과 확인을 돌려도 되는가. 화면의 '다음 자동 확인 시각'(next_daily_at)과 실제로 만들기
    (ensure_daily)가 이 함수 하나로 판단한다(따로 적으면 화면과 실제가 어긋난다).

    조건: Aside 프로필 + 사용 중지 아님 + 자동 확인 켬 + 무신사 로그인이 풀리지 않음 + 보안 확인에 막히지 않음.
    """
    if pause.paused():
        return False  # 체험단 잠시 멈춤(app/trials/pause.py): 매일·밀린 일·재시작 뒤 확인을 조용히 만들지 않는다
    if not user.aside_profile or user.disabled or not _auto_check_on(session, user.id):
        return False
    if logins.is_lost(session, user.id, logins.MUSINSA):
        return False  # 로그인이 풀린 동안 멈춤(docs/tasks/login-state.md)
    # 보안 확인에 막힌 동안 쉼(매일 Cloudflare를 두드리지 않게. [체크 통과했어요]로 풀리면 다음 claim에 바로)
    return not blocked.is_blocked(session, user.id)


def next_daily_at(session: Session, user: models.User, current: datetime | None = None) -> datetime | None:
    """다음 자동 확인 시각(이미 됐으면 지금). 자동 확인을 하지 않는 계정이거나 확인할 것이 없으면 None."""
    if not auto_check_allowed(session, user):
        return None
    current = current or check_common.now()
    due = _daily_due(session, user.id, current)
    return None if due is None else max(due, current)


def ensure_daily(session: Session) -> int:
    """하루 한 번 자동 확인 작업을 만든다(연결기 claim 때). 만든 수.

    만드는 때: 화면에 보이는 다음 시각(next_daily_at, 계정 조건 auto_check_allowed 포함)이 지났고 진행 중 확인이 없을 때."""
    current = check_common.now()
    created = 0
    for user in session.scalars(select(models.User)).all():
        at = next_daily_at(session, user, current)
        if at is None or at > current:
            continue
        if session.scalar(select(models.TrialCheck.id).where(
            models.TrialCheck.owner_id == user.id, models.TrialCheck.active_slot == 1,
        )):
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


def catchup_jobs(session: Session, owner_id: int | None) -> list[str]:
    """로그인 확인이 통과한 뒤 다음 claim에서 바로 생길 자동 작업 이름(고르기 → 결과 확인 순서). 메시지용."""
    from app.trials import daily, settings as trial_settings  # daily → picks → checks 순환을 피한다

    user = session.get(models.User, owner_id) if owner_id is not None else None
    if user is None:
        return []
    current = check_common.now()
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
