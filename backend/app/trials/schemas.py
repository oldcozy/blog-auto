"""체험단 API 입출력 형식(docs/tasks/trials.md, trials-agent.md의 계약)."""

import re
from datetime import date, datetime, time, timedelta, timezone

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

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


_GOODS_IMG = re.compile(r"/goods_img/\d{8}/(\d{1,12})/")


def musinsa_product_url(image_url: str | None) -> str:
    """무신사 상품 이미지 주소의 goods_img/<날짜 8자리>/<상품 번호>/에서 상품 페이지 주소를 만든다. 아니면 "".
    서버는 무신사 페이지를 읽지 않는다(docs/tasks/musinsa-trial-review.md)."""
    found = _GOODS_IMG.search(image_url or "")
    return f"https://www.musinsa.com/products/{found.group(1)}" if found else ""


REVIEW_DAYS = 10  # 무신사 규칙: 받은 날부터 10일 안에 후기(docs/tasks/trials-after.md)


def kst_date(value: datetime) -> date:
    return _utc(value).astimezone(KST).date()


def kst_noon(day: date) -> datetime:
    """날짜만 있는 값은 그날 한국 정오(UTC 03:00)로 저장한다. 시간대가 어긋나도 날짜가 바뀌지 않게."""
    return datetime.combine(day, time(12, 0), tzinfo=KST).astimezone(timezone.utc)


_FULL_DATE = re.compile(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})")
_SHORT_DATE = re.compile(r"(?<!\d)(\d{1,2})\s*[-./월]\s*(\d{1,2})(?!\d)")
# 무신사 화면의 두 자리 연도(2026-11-19 화면 조사: 상세 "당첨자 발표 26.11.27 (금) 예정", 모집기간 "26.11.19 (목) - 26.11.25 (수)")
_YY_DATE = re.compile(r"(?<!\d)(\d{2})\.\s*(\d{1,2})\.\s*(\d{1,2})(?!\d)")


def parse_announce(raw: object, ref: datetime | None = None) -> datetime | None:
    """발표일 글자 → 그날 한국 정오(UTC). "YYYY-MM-DD"(., /, 년월일도), 연도 없는 "MM-DD"·"11/24"·"11월 24일"을 받는다.

    연도가 없으면 ref(기본 지금) 한국 날짜 기준으로 다가오는 날짜(오늘 포함)로 본다: 지났으면 다음 해.
    못 읽거나 없는 날짜면 None.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()[:100]
    match = _FULL_DATE.search(text)
    if match:
        try:
            return kst_noon(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            return None
    match = _YY_DATE.search(text)
    if match:
        try:
            return kst_noon(date(2000 + int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            return None
    match = _SHORT_DATE.search(text)
    if not match:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    today = kst_date(ref or datetime.now(timezone.utc))
    for year in range(today.year, today.year + 9):  # 2월 29일은 오늘 이후 첫 윤년까지
        try:
            candidate = date(year, month, day)
        except ValueError:
            if (month, day) == (2, 29):
                continue
            return None
        if candidate >= today:
            return kst_noon(candidate)
    return None


def parse_review_due(raw: object, ref: datetime | None = None) -> datetime | None:
    """무신사 당첨 카드의 후기 마감('26.12.07까지 후기 등록 필수') → 그날 한국 정오(UTC).

    "YY.MM.DD"·"YYYY-MM-DD"·연도 없는 "MM.DD"(ref 한국 날짜 기준 가장 가까운 앞날, 오늘 포함. 연말이면 다음 해)를 받는다.
    못 읽으면 None(docs/tasks/musinsa-trial-review.md)."""
    return parse_announce(raw, ref)


def review_due_date(review_due_at: datetime | None, received_at: datetime | None) -> date | None:
    """후기 마감 한국 날짜: 무신사가 보여 준 마감(review_due_at)이 있으면 그것, 없으면 받은 날 + 10일, 둘 다 없으면 None."""
    if review_due_at is not None:
        return kst_date(review_due_at)
    if received_at is not None:
        return kst_date(received_at) + timedelta(days=REVIEW_DAYS)
    return None


_DAY_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def parse_moment(value: str) -> datetime | None:
    """"YYYY-MM-DD" → 그날 한국 정오, ISO 시각("2026-11-16T10:00:00+09:00") → 그 시각(시간대 없으면 UTC). 못 읽으면 None."""
    value = value.strip()
    try:
        if _DAY_ONLY.fullmatch(value):
            return kst_noon(date.fromisoformat(value))
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _utc(moment)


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
    # 선정 이후(docs/tasks/trials-after.md)
    received_at: datetime | None = None
    result_checked_at: datetime | None = None
    result_note: str = ""
    post: "TrialPostOut | None" = None
    # 무신사 당첨 카드의 후기 마감(결과 확인이 채움). 있으면 review_due가 받은 날 + 10일보다 먼저 쓴다
    review_due_at: datetime | None = None
    # 이 체험단에 연결된 상품 후기(product_reviews.trial_id) 중 가장 최근 것. 없으면 null
    review: "TrialReviewOut | None" = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def days_left(self) -> int | None:
        return days_left(self.apply_end)

    @computed_field
    @property
    def announce_days_left(self) -> int | None:
        """발표일까지 남은 날(한국 날짜). 오늘 0, 지나면 음수, 모르면 null."""
        return days_left(self.announce_at)

    @model_validator(mode="wrap")
    @classmethod
    def _with_review(cls, value: Any, handler):
        """ORM 체험단이면 연결된 후기를 붙인다. 목록은 attach_reviews가 미리 한 번에 읽어 둔다(_review_info)."""
        out = handler(value)
        if isinstance(value, models.Trial) and out.review is None:
            info = value.__dict__.get("_review_info", _MISSING)
            if info is _MISSING:
                info = latest_reviews(object_session(value), [value.id]).get(value.id) if object_session(value) else None
            out.review = TrialReviewOut(**info) if info else None
        return out

    @computed_field
    @property
    def review_due(self) -> str | None:
        """후기 마감 날짜 "YYYY-MM-DD": 무신사가 보여 준 마감, 없으면 받은 한국 날짜 + 10일. 둘 다 없으면 null."""
        due = review_due_date(self.review_due_at, self.received_at)
        return due.isoformat() if due else None

    @computed_field
    @property
    def review_days_left(self) -> int | None:
        """후기 마감까지 남은 날. 마감일이 오늘이면 0, 지나면 음수, 마감을 모르면 null."""
        due = review_due_date(self.review_due_at, self.received_at)
        return None if due is None else (due - kst_date(datetime.now(timezone.utc))).days

    @field_serializer("apply_start", "apply_end", "announce_at", "applied_at", "last_result_at", "received_at",
                      "review_due_at", "result_checked_at", "created_at", "updated_at")
    def _as_utc(self, value: datetime | None) -> str | None:
        return None if value is None else _utc(value).isoformat()


class TrialPostOut(BaseModel):
    """체험단에 연결한 블로그 글."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    status: str


class TrialReviewOut(BaseModel):
    """체험단에 연결한 상품 후기(무신사 체험단 후기). 후기 쪽 테이블을 읽기만 한다."""

    id: int
    status: str


_MISSING = object()


def latest_reviews(session: Session | None, trial_ids: list[int]) -> dict[int, dict]:
    """체험단 번호 → 연결된 product_reviews 중 가장 최근 것(updated_at, 같으면 id 큰 것)의 {id, status}."""
    if session is None or not trial_ids:
        return {}
    found: dict[int, dict] = {}
    rows = session.execute(select(models.ProductReview.trial_id, models.ProductReview.id, models.ProductReview.status).where(
        models.ProductReview.trial_id.in_(trial_ids),
    ).order_by(models.ProductReview.updated_at.desc(), models.ProductReview.id.desc()))
    for trial_id, review_id, status in rows:
        found.setdefault(trial_id, {"id": review_id, "status": status})
    return found


def attach_reviews(session: Session, trials: list[models.Trial]) -> list[models.Trial]:
    """목록 응답용: 연결된 후기를 한 번에 읽어 각 체험단에 붙여 둔다(체험단마다 따로 읽지 않게)."""
    found = latest_reviews(session, [t.id for t in trials])
    for trial in trials:
        trial.__dict__["_review_info"] = found.get(trial.id)
    return trials


TrialOut.model_rebuild()


class TrialUpdate(BaseModel):
    title: str | None = Field(None, max_length=300)
    options: str | None = Field(None, max_length=MAX_OPTIONS_CHARS)
    note: str | None = Field(None, max_length=MAX_NOTE_CHARS)
    status: str | None = None
    # 받은 날: "YYYY-MM-DD"(그날 한국 정오로 저장) 또는 ISO 시각. null이면 지운다(보낸 경우에만 바꾼다)
    received_at: str | None = Field(None, max_length=40)
    # 연결할 내 글 번호. null이면 떼기(보낸 경우에만 바꾼다)
    post_id: int | None = None

    @field_validator("received_at")
    @classmethod
    def _received_at(cls, value: str | None) -> str | None:
        if value is not None and parse_moment(value) is None:
            raise ValueError("받은 날은 YYYY-MM-DD 형식으로 적어 주세요")
        return value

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


MAX_PICK_PROMPT_CHARS = 2000  # picks.MAX_PROMPT_CHARS와 같게


class TrialSettingsIn(BaseModel):
    apply_consent: bool | None = None  # 에이전트 신청 시 필수 동의 대행
    delivery_request: str | None = Field(None, max_length=100)
    # 옵션 고르는 기준(빈 문자열이면 없음). 앞뒤 공백만 지운다
    option_criteria: str | None = Field(None, max_length=models.MAX_OPTION_CRITERIA)
    # 제외 조건(빈 문자열이면 없음). 앞뒤 공백만 지운다
    exclude_criteria: str | None = Field(None, max_length=models.MAX_EXCLUDE_CRITERIA)
    auto_check: bool | None = None  # 하루 한 번 결과 자동 확인
    auto_pick: bool | None = None  # 하루 한 번 자동 고르기(매일 체험단 소식)
    # 자동 고르기 취향 문구(비우면 최근 취향 문구). 길이는 고르기 취향 문구와 같게
    auto_pick_prompt: str | None = Field(None, max_length=MAX_PICK_PROMPT_CHARS)

    @field_validator("option_criteria", "exclude_criteria", "auto_pick_prompt")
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
    exclude_criteria: str = ""
    auto_check: bool = True
    auto_pick: bool = True
    auto_pick_prompt: str = ""


_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】")
# 목록 카드 상품명 끝의 모집 안내(2026-11-19 화면 조사: '… 체험단 30명 모집')
_RECRUIT = re.compile(r"체험단\s*\d+\s*명\s*모집\s*$")


def loose_title(value: object) -> str:
    """제목 비교용: 괄호·대괄호 문구, 끝의 '체험단 N명 모집', 띄어쓰기·대소문자를 뺀 것.
    응모 내역에는 체험단 번호가 없어서(2026-11-19 화면 조사 A16) 앱 밖 신청은 상품명으로만 맞출 수 있다."""
    text = _RECRUIT.sub("", _BRACKETS.sub("", str(value or "")).strip())
    return re.sub(r"\s+", "", text).lower()
