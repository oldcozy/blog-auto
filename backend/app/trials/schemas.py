"""체험단 API 입출력 형식(docs/tasks/trials.md, trials-2.md의 계약)."""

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
MAX_IMPORT_ITEMS = 500
MAX_BULK_IDS = 500
# 규칙 목록 하나의 항목 수와 항목 글자 수
MAX_RULE_ITEMS = 30
MAX_RULE_ITEM_CHARS = 50
# 종류(app/trials/rules.py의 CATEGORIES와 같아야 한다)
CATEGORY_VALUES = ("top", "bottom", "shoes", "outer", "bag", "acc", "beauty", "etc")
VERDICT_VALUES = ("recommend", "check", "exclude")
# 일괄 상태 변경으로 오갈 수 있는 상태
BULK_STATUSES = (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_SKIPPED)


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

    # 규칙으로 읽을 때 계산하는 값(DB에 없음). app/trials/rules.py의 annotate가 채운다
    category: str = "etc"
    planned_option: str = ""
    verdict: str = "check"
    verdict_reason: str = ""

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
    instruction: str  # 넣을 상품이 하나도 없으면 ""
    trials: list[TrialOut]  # 지시문에 넣은(신청 중으로 바꾼) 체험단
    skipped_ids: list[int]  # 옵션 확인이 필요해 지시문에서 뺀 체험단(상태는 그대로)


class ResultsIn(BaseModel):
    text: str = Field(max_length=MAX_RESULTS_CHARS)


class ResultsOut(BaseModel):
    updated: list[TrialOut]
    unmatched: list[str]


class ResultIn(BaseModel):
    ok: bool
    error: str = Field("", max_length=MAX_NOTE_CHARS)


def _clean_list(value: object) -> list[str]:
    """앞뒤 공백을 지우고 빈 항목과 중복(대소문자 무시)을 뺀다. 개수·글자 수가 넘으면 오류."""
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        raise ValueError("목록이어야 해요")
    if len(value) > MAX_RULE_ITEMS:
        raise ValueError(f"항목은 {MAX_RULE_ITEMS}개까지 넣을 수 있어요")
    items: list[str] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str):
            raise ValueError("글자만 넣을 수 있어요")
        item = " ".join(raw.split())
        if len(item) > MAX_RULE_ITEM_CHARS:
            raise ValueError(f"항목 하나는 {MAX_RULE_ITEM_CHARS}자까지예요")
        if item and item.casefold() not in seen:
            seen.add(item.casefold())
            items.append(item)
    return items


class TrialSizeRules(BaseModel):
    """종류별 사이즈 우선순위(앞이 먼저). 아우터는 top을 쓴다."""

    model_config = ConfigDict(extra="ignore")

    top: list[str] = []
    bottom: list[str] = []
    shoes: list[str] = []

    @field_validator("top", "bottom", "shoes", mode="before")
    @classmethod
    def _clean(cls, value: object) -> list[str]:
        return _clean_list(value)


class TrialRules(BaseModel):
    """분류·옵션 규칙(trial_settings.rules). 모르는 키는 무시한다."""

    model_config = ConfigDict(extra="ignore")

    sizes: TrialSizeRules = Field(default_factory=TrialSizeRules)
    colors: list[str] = []
    include_keywords: list[str] = []
    exclude_keywords: list[str] = []
    like_brands: list[str] = []
    exclude_brands: list[str] = []
    exclude_categories: list[str] = []

    @field_validator("sizes", mode="before")
    @classmethod
    def _sizes(cls, value: object) -> object:
        return {} if value is None else value

    @field_validator(
        "colors", "include_keywords", "exclude_keywords", "like_brands", "exclude_brands", mode="before"
    )
    @classmethod
    def _clean(cls, value: object) -> list[str]:
        return _clean_list(value)

    @field_validator("exclude_categories", mode="before")
    @classmethod
    def _categories(cls, value: object) -> list[str]:
        items = [item.lower() for item in _clean_list(value)]
        unknown = [item for item in items if item not in CATEGORY_VALUES]
        if unknown:
            raise ValueError(f"종류는 {', '.join(CATEGORY_VALUES)} 중에서 골라요: {', '.join(unknown)}")
        return list(dict.fromkeys(items))


class TrialSettingsIn(BaseModel):
    default_options: str | None = Field(None, max_length=MAX_OPTIONS_CHARS)
    rules: TrialRules | None = None  # 보내면 통째로 바꾼다
    auto_refresh: bool | None = None
    refresh_minutes: int | None = Field(None, ge=models.MIN_TRIAL_REFRESH_MINUTES, le=7 * 24 * 60)
    apply_consent: bool | None = None  # 에이전트 신청 시 필수 동의 대행
    delivery_request: str | None = Field(None, max_length=100)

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

    default_options: str
    rules: TrialRules
    auto_refresh: bool
    refresh_minutes: int
    last_refreshed_at: datetime | None
    last_refresh_error: str
    apply_consent: bool
    delivery_request: str

    @field_validator("rules", mode="before")
    @classmethod
    def _stored_rules(cls, value: object) -> object:
        # 저장된 값이 깨졌거나 비어 있으면 규칙 없음으로 본다
        try:
            return TrialRules.model_validate(value or {})
        except ValueError:
            return TrialRules()

    @field_serializer("last_refreshed_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return None if value is None else _utc(value).isoformat()


class RefreshOut(BaseModel):
    added: int
    error: str


class ImportItem(BaseModel):
    """가져올 체험단 하나. 형식이 틀려도 요청 전체를 거절하지 않고 그 항목만 errors로 돌려준다."""

    url: str = Field(max_length=5000)
    title: str = Field("", max_length=5000)
    brand: str = Field("", max_length=1000)
    image_url: str = Field("", max_length=5000)

    @field_validator("title", "brand", "image_url", mode="before")
    @classmethod
    def _none_is_empty(cls, value: object) -> object:
        return "" if value is None else value


class ImportIn(BaseModel):
    items: list[ImportItem] = Field(min_length=1, max_length=MAX_IMPORT_ITEMS)


class ImportOut(BaseModel):
    added: int
    updated: int
    skipped: int
    errors: list[str]


class BulkIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=MAX_BULK_IDS)
    status: str

    @field_validator("ids")
    @classmethod
    def _unique(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))

    @field_validator("status")
    @classmethod
    def _bulk_status(cls, value: str) -> str:
        if value not in BULK_STATUSES:
            raise ValueError(f"한꺼번에 바꿀 수 있는 상태는 {', '.join(BULK_STATUSES)}예요")
        return value


class BulkOut(BaseModel):
    updated: list[TrialOut]
