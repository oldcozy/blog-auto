"""숏폼 비용 상한(설계 3-7·4절, 9절 '비용 폭주').

- 월 상한: 이번 달(한국 날짜) ai_usage 합계 + 이번에 쓸 값이 SHORTFORM_MONTHLY_BUDGET_KRW를 넘으면 돈 드는 호출을 하지 않는다.
  상한은 앱 전체(바깥 키·결제가 하나라서). 숏폼을 지워도 ai_usage는 남는다(이미 쓴 돈).
- 하루 편 수 상한: 오늘(한국 날짜) 새로 시작한 숏폼이 SHORTFORM_DAILY_MAX 이상이면 새로 시작하지 못한다(회사 구독 한도 보호,
  앱 전체). 그만둔 편도, 지운 편도 센다(이미 AI를 불렀다, #84). 지운 편은 ai_usage에 남은 줄(ref_id)로 센다. 돈 든 줄이 없던
  편은 지울 때 0원 표시 줄(unit=DELETED_UNIT, created_at = 그 편을 만든 시각)을 하나 남긴다.
- 상한 확인과 그 결과로 하는 일(새 편 만들기, 돈 드는 호출 앞 확인)은 lock()으로 줄 세운다(#84). 두 요청이 동시에 확인하고
  둘 다 넘어가는 일을 막는다. Postgres는 트랜잭션 잠금(advisory xact lock, 커밋·되돌리기에 풀림), SQLite(개발·시험)는
  같은 프로세스 안 잠금을 트랜잭션이 끝날 때 푼다.
- 비용 상한은 두 겹이다: 이 코드의 월 상한 + 바깥 서비스(구글 프로젝트)의 지출 한도(사용자가 건다, #67 infra 검토).
1단계는 그림·음성 제공자가 기본 none이라 실제로는 0원이다(12-21 사용자 결정). 코드는 두고 기본 꺼짐.
"""

import threading
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.timeutil import KST, as_utc, now as _now


DELETED_UNIT = "deleted_start"  # 지운 숏폼 표시 줄(0원). 하루 편 수에 센다
LOCK_KEY = 84_2026_1221  # Postgres advisory lock 번호(숏폼 상한)
LOCK_WAIT_SECONDS = 30
_local_lock = threading.Lock()  # 다른 스레드에서 풀 수 있어야 한다(요청 끝 세션 닫기)
_HELD = "shortform_budget_lock"
_LISTENING = "shortform_budget_listening"


class BudgetError(Exception):
    """월 상한에 걸림(사람이 읽는 말)."""


class DailyLimitError(Exception):
    """하루 편 수 상한에 걸림(사람이 읽는 말)."""


class LockBusy(Exception):
    """상한 잠금을 오래 기다림(사람이 읽는 말). API는 503."""


def _kst_start(day) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=KST)


def month_start(when: datetime | None = None) -> datetime:
    """그 시각이 속한 한국 달의 1일 0시(UTC로)."""
    local = as_utc(when or _now()).astimezone(KST)
    return _kst_start(local.date().replace(day=1)).astimezone(timezone.utc)


def day_start(when: datetime | None = None) -> datetime:
    """그 시각이 속한 한국 날짜의 0시(UTC로)."""
    local = as_utc(when or _now()).astimezone(KST)
    return _kst_start(local.date()).astimezone(timezone.utc)


def usd_to_krw(usd: float) -> int:
    return int(round(usd * get_settings().shortform_usd_krw))


def month_spent_usd(session: Session, when: datetime | None = None, owner_id: int | None = None) -> float:
    """이번 달 ai_usage 합계(달러). owner_id를 주면 그 계정 것만(화면 표시용), 없으면 앱 전체(상한 계산)."""
    start = month_start(when)
    end = _kst_start((start.astimezone(KST).date() + timedelta(days=32)).replace(day=1))
    query = select(func.coalesce(func.sum(models.AiUsage.cost_usd), 0.0)).where(
        models.AiUsage.created_at >= start, models.AiUsage.created_at < end,
    )
    if owner_id is not None:
        query = query.where(models.AiUsage.owner_id == owner_id)
    return float(session.scalar(query) or 0.0)


def month_spent_krw(session: Session, when: datetime | None = None, owner_id: int | None = None) -> int:
    return usd_to_krw(month_spent_usd(session, when, owner_id))


def budget_krw() -> int:
    return get_settings().shortform_monthly_budget_krw


def budget_left_krw(session: Session, when: datetime | None = None) -> int:
    return max(0, budget_krw() - month_spent_krw(session, when))


def spend_reason(session: Session, usd: float, when: datetime | None = None) -> str:
    """usd를 더 써도 되면 빈 문자열, 안 되면 까닭. 0원짜리는 언제나 된다."""
    if usd <= 0:
        return ""
    spent = month_spent_krw(session, when)
    cost = usd_to_krw(usd)
    limit = budget_krw()
    if spent + cost > limit:
        return (f"이번 달 숏폼 상한({limit:,}원)을 넘어요. 지금까지 {spent:,}원, 이번에 약 {cost:,}원. "
                "올린 그림·글자 카드·목소리 파일은 돈 없이 쓸 수 있어요.")
    return ""


def check_spend(session: Session, usd: float, when: datetime | None = None) -> None:
    reason = spend_reason(session, usd, when)
    if reason:
        raise BudgetError(reason)


def today_started(session: Session, when: datetime | None = None, owner_id: int | None = None) -> int:
    """오늘(한국 날짜) 새로 시작한 숏폼 수(지운 편 포함). owner_id가 없으면 앱 전체.

    지운 편: ai_usage에 줄이 남아 있는데 숏폼 표에는 없는 ref_id. 그 편의 가장 이른 줄(지울 때 남긴 표시 줄이면 만든 시각,
    돈 든 줄이면 처음 쓴 시각)이 오늘이면 센다."""
    start = day_start(when)
    end = start + timedelta(days=1)
    live = select(func.count()).select_from(models.Shortform).where(
        models.Shortform.created_at >= start, models.Shortform.created_at < end,
    )
    first = select(models.AiUsage.ref_id, func.min(models.AiUsage.created_at).label("first")).where(
        models.AiUsage.feature == "shortform", models.AiUsage.ref_id.is_not(None),
    )
    if owner_id is not None:
        live = live.where(models.Shortform.owner_id == owner_id)
        first = first.where(models.AiUsage.owner_id == owner_id)
    first = first.group_by(models.AiUsage.ref_id).subquery()
    # 지금 있는 숏폼 것은 빼되, 같은 번호를 나중에 다시 쓴 새 숏폼(SQLite)은 그 줄의 주인이 아니다(만든 시각이 더 늦다)
    owned = select(models.Shortform.id).where(models.Shortform.id == first.c.ref_id,
                                              models.Shortform.created_at <= first.c.first).exists()
    deleted = select(func.count()).select_from(first).where(first.c.first >= start, first.c.first < end, ~owned)
    return int(session.scalar(live) or 0) + int(session.scalar(deleted) or 0)


def start_reason(session: Session, when: datetime | None = None) -> str:
    limit = get_settings().shortform_daily_max
    if today_started(session, when) >= limit:
        return f"오늘은 숏폼을 {limit}편까지만 새로 시작할 수 있어요(회사 구독 한도 보호). 내일 다시 해 주세요."
    return ""


def check_start(session: Session, when: datetime | None = None) -> None:
    reason = start_reason(session, when)
    if reason:
        raise DailyLimitError(reason)


def record(session: Session, *, owner_id: int | None, ref_id: int | None, provider: str, model: str, unit: str,
           quantity: float, cost_usd: float, feature: str = "shortform") -> models.AiUsage:
    """돈 드는 호출 하나를 적는다(커밋은 부르는 쪽이). 0원이어도 적는다(몇 번 불렀는지 보려고)."""
    row = models.AiUsage(owner_id=owner_id, ref_id=ref_id, feature=feature, provider=provider, model=model,
                         unit=unit, quantity=quantity, cost_usd=cost_usd)
    session.add(row)
    return row


def record_deleted(session: Session, sf: models.Shortform) -> models.AiUsage | None:
    """숏폼을 지울 때, 그 편의 ai_usage 줄이 하나도 없으면 0원 표시 줄(unit=DELETED_UNIT, 만든 시각으로)을 남긴다.
    지운 뒤에도 하루 편 수에 남게(today_started). 이미 줄이 있으면 그 줄로 센다(커밋은 부르는 쪽이)."""
    has_usage = session.scalar(select(func.count()).select_from(models.AiUsage).where(
        models.AiUsage.feature == "shortform", models.AiUsage.ref_id == sf.id))
    if has_usage:
        return None
    row = record(session, owner_id=sf.owner_id, ref_id=sf.id, provider="sseobom", model="", unit=DELETED_UNIT,
                 quantity=1, cost_usd=0.0)
    row.created_at = sf.created_at or _now()
    return row


def lock(session: Session) -> None:
    """상한 확인·예약을 줄 세우는 잠금. 이 세션의 트랜잭션이 끝나면(커밋·되돌리기) 풀린다. 같은 세션에서 두 번 불러도 된다."""
    if session.info.get(_HELD):
        return
    if not session.info.get(_LISTENING):
        event.listen(session, "after_transaction_end", _release)
        session.info[_LISTENING] = True
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK_KEY})
        session.info[_HELD] = "pg"
        return
    if not _local_lock.acquire(timeout=LOCK_WAIT_SECONDS):
        raise LockBusy("다른 요청이 숏폼 상한을 확인하는 중이에요. 잠시 뒤 다시 해 주세요.")
    try:
        session.connection()  # 트랜잭션을 연다(끝날 때 잠금을 푼다)
    except BaseException:
        _local_lock.release()
        raise
    session.info[_HELD] = "local"


def _release(session: Session, transaction) -> None:
    if transaction.parent is not None:
        return
    held = session.info.pop(_HELD, None)
    if held == "local":
        _local_lock.release()  # Postgres 잠금은 트랜잭션이 끝나며 DB가 푼다
