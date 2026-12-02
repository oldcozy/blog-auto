"""시간 도우미(공통). 앱의 시각은 모두 UTC로 저장하고, 날짜를 셀 때만 한국 시간으로 바꾼다.

2026-12-02 리팩토링: 같은 함수가 모듈마다 따로 있던 것(now, _utc, _as_utc, _aware, kst_day, kst_date, KST)을 여기로 모았다.
예전 이름은 각 모듈에 그대로 남아 있다(이 모듈의 것을 가리킨다). 이 모듈은 app의 다른 모듈을 가져오지 않는다(어디서든 가져다 쓸 수 있게).

테스트가 가짜 시각을 넣는 곳(기능마다 한 곳): 체험단 고르기·소식은 `trials.daily.now`, 결과 확인은 `trials.check_common.now`,
후기 연결기·가져오기는 `reviews.clock.source`. 한 곳으로 합치는 일은 아직 하지 않았다(docs/audit/refactor-2026-12-02.md).
"""

from datetime import date, datetime, timedelta, timezone

# 날짜(마감 D-day, 하루 한 번 작업)는 한국 날짜로 센다. 한국은 일광 절약 시간이 없어 +9 고정
KST = timezone(timedelta(hours=9))


def now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    """SQLite는 시간대 정보를 버리므로 시간대 없는 값은 UTC로 본다. None은 None."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def kst_date(value: datetime) -> date:
    """그 시각의 한국 날짜."""
    return as_utc(value).astimezone(KST).date()
