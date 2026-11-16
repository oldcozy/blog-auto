"""체험단 API 입출력 형식(docs/tasks/trials.md의 계약)."""

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer, field_validator

from app import models

# 마감 D-day는 한국 날짜로 센다(한국은 일광 절약 시간이 없어 +9 고정)
KST = timezone(timedelta(hours=9))

MAX_URL_CHARS = 1000
MAX_OPTIONS_CHARS = 500
MAX_NOTE_CHARS = 2000
MAX_APPLY_IDS = 20
MAX_RESULTS_CHARS = 20000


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
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def days_left(self) -> int | None:
        return days_left(self.apply_end)

    @field_serializer("apply_start", "apply_end", "announce_at", "applied_at", "created_at", "updated_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return None if value is None else _utc(value).isoformat()


class TrialCreate(BaseModel):
    url: str = Field(min_length=1, max_length=MAX_URL_CHARS)
    title: str = Field("", max_length=300)
    options: str = Field("", max_length=MAX_OPTIONS_CHARS)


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


class ApplyIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=MAX_APPLY_IDS)

    @field_validator("ids")
    @classmethod
    def _unique(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))  # 같은 번호를 두 번 고르면 한 번으로


class ApplyOut(BaseModel):
    instruction: str
    trials: list[TrialOut]


class ResultsIn(BaseModel):
    text: str = Field(max_length=MAX_RESULTS_CHARS)


class ResultsOut(BaseModel):
    updated: list[TrialOut]
    unmatched: list[str]


class ResultIn(BaseModel):
    ok: bool
    error: str = Field("", max_length=MAX_NOTE_CHARS)


class TrialSettingsIn(BaseModel):
    default_options: str | None = Field(None, max_length=MAX_OPTIONS_CHARS)
    auto_refresh: bool | None = None
    refresh_minutes: int | None = Field(None, ge=models.MIN_TRIAL_REFRESH_MINUTES, le=7 * 24 * 60)


class TrialSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    default_options: str
    auto_refresh: bool
    refresh_minutes: int
    last_refreshed_at: datetime | None
    last_refresh_error: str

    @field_serializer("last_refreshed_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return None if value is None else _utc(value).isoformat()


class RefreshOut(BaseModel):
    added: int
    error: str
