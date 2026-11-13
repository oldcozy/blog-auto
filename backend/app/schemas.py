from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer, field_validator


def _as_utc_iso(value: datetime) -> str:
    # SQLite는 시간대 정보를 버리므로 UTC로 간주한다
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class PhotoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int
    caption: str
    note: str
    width: int
    height: int

    @computed_field
    @property
    def url(self) -> str:
        return f"/api/photos/{self.id}"


class PostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    place: str
    impression: str
    highlights: str
    direction: str
    decor_style: str
    reference_title: str
    store_name: str
    store_address: str
    store_phone: str
    store_hours: str
    store_transit: str
    store_parking: str
    rating_taste: int
    rating_value: int
    rating_mood: int
    rating_access: int
    title: str
    body: str
    tags: list[str]
    revision_instruction: str
    revision_target: str
    prev_body: str = Field("", exclude=True)  # 되돌리기 가능 여부 계산용, 응답에는 넣지 않는다
    error: str
    created_at: datetime
    updated_at: datetime
    photos: list[PhotoOut]

    @computed_field
    @property
    def can_undo(self) -> bool:
        return bool(self.prev_body)

    @field_serializer("created_at", "updated_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)


class PostUpdate(BaseModel):
    title: str | None = Field(None, max_length=300)  # posts.title 길이
    body: str | None = None
    tags: list[str] | None = None


class RevisionIn(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    # 비우면 글 전체, 아니면 본문에서 고칠 부분(블록)의 원문 그대로
    target: str = Field("", max_length=20000)

    @field_validator("instruction")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("수정 요청을 적어 주세요")
        return value.strip()


class MemoUpdate(BaseModel):
    place: str | None = Field(None, max_length=200)  # posts.place 길이
    impression: str | None = None
    highlights: str | None = None
    direction: str | None = None
    decor_style: str | None = Field(None, pattern=r"^(naver|plain|review|ref:(auto|\d{1,9}))$")
    store_name: str | None = Field(None, max_length=200)
    store_address: str | None = Field(None, max_length=300)
    store_phone: str | None = Field(None, max_length=50)
    store_hours: str | None = Field(None, max_length=500)
    store_transit: str | None = Field(None, max_length=300)
    store_parking: str | None = Field(None, max_length=300)
    rating_taste: int | None = Field(None, ge=0, le=5)
    rating_value: int | None = Field(None, ge=0, le=5)
    rating_mood: int | None = Field(None, ge=0, le=5)
    rating_access: int | None = Field(None, ge=0, le=5)


class StyleSampleIn(BaseModel):
    title: str = Field("", max_length=200)
    body: str = Field(max_length=20000)

    @field_validator("title", "body")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class ReferenceIn(BaseModel):
    url: str = Field(min_length=10, max_length=500)


class ReferenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    title: str
    skeleton: str
    created_at: datetime

    @field_serializer("created_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)


class StyleSampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    body: str
    created_at: datetime

    @field_serializer("created_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)
