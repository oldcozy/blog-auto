"""숏폼 비용 상한(설계 3-7·4절, 9절 '비용 폭주').

- 월 상한: 이번 달(한국 날짜) ai_usage 합계 + 이번에 쓸 값이 SHORTFORM_MONTHLY_BUDGET_KRW를 넘으면 돈 드는 호출을 하지 않는다.
  상한은 앱 전체(바깥 키·결제가 하나라서). 숏폼을 지워도 ai_usage는 남는다(이미 쓴 돈).
- 하루 편 수 상한: 오늘(한국 날짜) 새로 시작한 숏폼이 SHORTFORM_DAILY_MAX 이상이면 새로 시작하지 못한다(회사 구독 한도 보호,
  앱 전체). 그만둔 편도 센다(이미 AI를 불렀다).
- 비용 상한은 두 겹이다: 이 코드의 월 상한 + 바깥 서비스(구글 프로젝트)의 지출 한도(사용자가 건다, #67 infra 검토).
1단계는 그림·음성 제공자가 기본 none이라 실제로는 0원이다(12-21 사용자 결정). 코드는 두고 기본 꺼짐.
"""

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.timeutil import KST, as_utc, now as _now


class BudgetError(Exception):
    """월 상한에 걸림(사람이 읽는 말)."""


class DailyLimitError(Exception):
    """하루 편 수 상한에 걸림(사람이 읽는 말)."""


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
    """오늘(한국 날짜) 새로 시작한 숏폼 수. owner_id가 없으면 앱 전체."""
    start = day_start(when)
    query = select(func.count()).select_from(models.Shortform).where(
        models.Shortform.created_at >= start, models.Shortform.created_at < start + timedelta(days=1),
    )
    if owner_id is not None:
        query = query.where(models.Shortform.owner_id == owner_id)
    return int(session.scalar(query) or 0)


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
