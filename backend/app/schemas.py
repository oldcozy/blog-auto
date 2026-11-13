from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, computed_field, field_serializer


class PhotoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int
    caption: str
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
    title: str
    body: str
    tags: list[str]
    error: str
    created_at: datetime
    updated_at: datetime
    photos: list[PhotoOut]

    @field_serializer("created_at", "updated_at")
    def _as_utc(self, value: datetime) -> str:
        # SQLite는 시간대 정보를 버리므로 UTC로 간주한다
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()


class PostUpdate(BaseModel):
    title: str | None = None
    body: str | None = None
    tags: list[str] | None = None


class MemoUpdate(BaseModel):
    place: str | None = None
    impression: str | None = None
    highlights: str | None = None
    direction: str | None = None
