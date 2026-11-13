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
    store_name: str
    store_address: str
    store_phone: str
    store_hours: str
    title: str
    body: str
    tags: list[str]
    error: str
    created_at: datetime
    updated_at: datetime
    photos: list[PhotoOut]

    @field_serializer("created_at", "updated_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)


class PostUpdate(BaseModel):
    title: str | None = None
    body: str | None = None
    tags: list[str] | None = None


class MemoUpdate(BaseModel):
    place: str | None = None
    impression: str | None = None
    highlights: str | None = None
    direction: str | None = None
    decor_style: Literal["naver", "plain"] | None = None
    store_name: str | None = Field(None, max_length=200)
    store_address: str | None = Field(None, max_length=300)
    store_phone: str | None = Field(None, max_length=50)
    store_hours: str | None = Field(None, max_length=500)


class StyleSampleIn(BaseModel):
    title: str = Field("", max_length=200)
    body: str = Field(max_length=20000)

    @field_validator("title", "body")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class StyleSampleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    body: str
    created_at: datetime

    @field_serializer("created_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)
