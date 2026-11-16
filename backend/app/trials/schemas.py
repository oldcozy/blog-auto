"""체험단 API 입출력 형식(docs/tasks/trials.md, trials-agent.md의 계약)."""

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer, field_validator

from app import models

# 마감 D-day는 한국 날짜로 센다(한국은 일광 절약 시간이 없어 +9 고정)
KST = timezone(timedelta(hours=9))

MAX_OPTIONS_CHARS = 500
MAX_NOTE_CHARS = 2000


def _utc(value: datetime) -> datetime:
    # SQLite는 시간대 정보를 버리므로 UTC로 간주한다
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def days_left(apply_end: datetime | None, now: datetime | None = None) -> int | None:
    """마감까지 남은 날(한국 날짜 기준). 오늘 마감이면 0, 지났으면 음수, 모르면 None."""
    if apply_end is None:
        return None
    now = now or datetime.now(timezone.utc)
    return (_utc(apply_end).astimezone(KST).date() - _utc(now).astimezone(KST).date()).days


class TrialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    source_key: str
    url: str
    title: str
    brand: str
    image_url: str
    option_hint: str
    apply_start: datetime | None
    apply_end: datetime | None
    announce_at: datetime | None
    status: str
    options: str
    note: str
    last_error: str
    applied_at: datetime | None
    post_id: int | None
    pick_id: int | None
    pick_reason: str
    # 에이전트의 마지막 신청 결과. status: applied/already/failed/skipped/blocked/unknown(없으면 ""),
    # detail: 옵션·동의·패널티·이유 요약, session: Aside 세션 id, at: 기록 시각(없으면 null)
    last_result_status: str = ""
    last_result_detail: str = ""
    last_result_session: str = ""
    last_result_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def days_left(self) -> int | None:
        return days_left(self.apply_end)

    @field_serializer("apply_start", "apply_end", "announce_at", "applied_at", "last_result_at", "created_at", "updated_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return None if value is None else _utc(value).isoformat()


class TrialUpdate(BaseModel):
    title: str | None = Field(None, max_length=300)
    options: str | None = Field(None, max_length=MAX_OPTIONS_CHARS)
    note: str | None = Field(None, max_length=MAX_NOTE_CHARS)
    status: str | None = None

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("제목을 비울 수 없어요")
        return value

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str | None) -> str | None:
        if value is not None and value not in models.TRIAL_STATUSES:
            raise ValueError(f"상태는 {', '.join(models.TRIAL_STATUSES)} 중 하나예요")
        return value


class ResultIn(BaseModel):
    """카드의 신청됨/실패 버튼(결과 확인 전 상품을 사용자가 확인하고 기록)."""

    ok: bool
    error: str = Field("", max_length=MAX_NOTE_CHARS)


class TrialSettingsIn(BaseModel):
    apply_consent: bool | None = None  # 에이전트 신청 시 필수 동의 대행
    delivery_request: str | None = Field(None, max_length=100)
    # 옵션 고르는 기준(빈 문자열이면 없음). 앞뒤 공백만 지운다
    option_criteria: str | None = Field(None, max_length=models.MAX_OPTION_CRITERIA)

    @field_validator("option_criteria")
    @classmethod
    def _option_criteria(cls, value: str | None) -> str | None:
        return None if value is None else value.strip()

    @field_validator("delivery_request")
    @classmethod
    def _delivery_request(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not 1 <= len(value) <= 100:
            raise ValueError("배송 요청사항은 1~100자로 적어 주세요")
        return value


class TrialSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    apply_consent: bool
    delivery_request: str
    option_criteria: str = ""
