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


# 덮어쓰기 방지: 화면이 글을 불러올 때 받은 updated_at(PostOut의 문자열 그대로).
# 주어졌는데 글의 지금 updated_at과 다르면 409. 비우면 검사하지 않는다.
# PostUpdate, RevisionIn, MemoUpdate, RestoreIn의 base_updated_at이 이것이다.


class PostUpdate(BaseModel):
    title: str | None = Field(None, max_length=300)  # posts.title 길이
    body: str | None = None
    tags: list[str] | None = None
    base_updated_at: str | None = Field(None, max_length=64)


class RevisionIn(BaseModel):
    instruction: str = Field(min_length=1, max_length=2000)
    # 비우면 글 전체, 아니면 본문에서 고칠 부분(블록)의 원문 그대로
    target: str = Field("", max_length=20000)
    base_updated_at: str | None = Field(None, max_length=64)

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
    base_updated_at: str | None = Field(None, max_length=64)


class RestoreIn(BaseModel):
    base_updated_at: str | None = Field(None, max_length=64)


class VersionSummary(BaseModel):
    """버전 목록 한 줄. preview는 본문 앞 80자(서식 표시 그대로)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    reason: str
    created_at: datetime
    title: str
    body: str = Field("", exclude=True)

    @computed_field
    @property
    def preview(self) -> str:
        return self.body[:80]

    @field_serializer("created_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reason: str
    created_at: datetime
    title: str
    body: str
    tags: list[str]

    @field_serializer("created_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)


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


# ---- 인스타 카드뉴스 모음 (docs/tasks/insta-cards.md) ----

MAX_COLLECTION_POSTS = 8


class CollectionCreate(BaseModel):
    title: str = Field(max_length=100)  # collections.title 길이
    post_ids: list[int] = Field(min_length=1, max_length=MAX_COLLECTION_POSTS)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("모음 주제를 적어 주세요")
        return value.strip()


# 카드 문구. 글자 수 기준(kicker 12, title 16, subtitle 24, line 24, menu 20, outro.line 24)은
# 화면과 AI가 맞추는 권장값이고, 저장 제한은 AI가 조금 넘겨 쓴 문구를 그대로 저장할 수 있게 넉넉히 둔다.
_CARD_TEXT_MAX = 80


class CardCover(BaseModel):
    kicker: str = Field("", max_length=_CARD_TEXT_MAX)
    title: str = Field("", max_length=_CARD_TEXT_MAX)
    subtitle: str = Field("", max_length=_CARD_TEXT_MAX)


class CardItem(BaseModel):
    post_id: int
    line: str = Field("", max_length=_CARD_TEXT_MAX)
    menu: str = Field("", max_length=_CARD_TEXT_MAX)


class CardOutro(BaseModel):
    line: str = Field("", max_length=_CARD_TEXT_MAX)
    show: bool = True


class CardsIn(BaseModel):
    cover: CardCover = Field(default_factory=CardCover)
    items: list[CardItem] = Field(default_factory=list, max_length=MAX_COLLECTION_POSTS)
    outro: CardOutro = Field(default_factory=CardOutro)


class CollectionItemIn(BaseModel):
    post_id: int
    photo_id: int | None = None


class CollectionUpdate(BaseModel):
    title: str | None = Field(None, max_length=100)
    cards: CardsIn | None = None
    caption: str | None = Field(None, max_length=2200)  # 인스타 캡션 최대 길이
    hashtags: list[str] | None = Field(None, max_length=30)
    # 새 순서. 모음에 든 글 전부를 한 번씩(빼거나 더할 수 없음). photo_id를 비우면 그 글의 첫 사진
    items: list[CollectionItemIn] | None = Field(None, min_length=1, max_length=MAX_COLLECTION_POSTS)
    base_updated_at: str | None = Field(None, max_length=64)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("모음 주제를 적어 주세요")
        return value.strip() if value is not None else None

    @field_validator("hashtags")
    @classmethod
    def _hashtags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for tag in value:
            tag = tag.strip().lstrip("#").strip()
            if len(tag) > 50:
                raise ValueError("해시태그 하나는 50자까지 쓸 수 있습니다")
            if tag and tag not in cleaned:
                cleaned.append(tag)
        return cleaned


class CollectionRegenerateIn(BaseModel):
    base_updated_at: str | None = Field(None, max_length=64)


class CardRenderIn(BaseModel):
    style: str = Field("random", max_length=40)  # GET /api/cards/styles의 id 또는 "random"
    previous_style: str = Field("", max_length=40)  # 랜덤일 때 피할 직전 스타일
    seed: int | None = None


class CollectionPhotoOut(BaseModel):
    id: int
    url: str


class CollectionItemOut(BaseModel):
    post_id: int
    position: int
    photo_id: int | None
    store_name: str
    place: str
    rating_taste: int
    store_address: str
    photos: list[CollectionPhotoOut]  # 그 글의 사진 전부(카드 사진 고르기용)


class CollectionOut(BaseModel):
    id: int
    title: str
    status: str
    error: str
    cards: dict
    caption: str
    hashtags: list[str]
    card_style: str
    card_count: int = 0  # 마지막으로 만든 카드 이미지 수(저장된 card-*.jpg 개수). 없으면 0
    created_at: datetime
    updated_at: datetime
    items: list[CollectionItemOut]

    @field_serializer("created_at", "updated_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)

    @classmethod
    def from_model(cls, collection, card_count: int = 0) -> "CollectionOut":
        return cls(
            card_count=card_count,
            id=collection.id,
            title=collection.title,
            status=collection.status,
            error=collection.error or "",
            cards=collection.cards or {},
            caption=collection.caption or "",
            hashtags=list(collection.hashtags or []),
            card_style=collection.card_style or "",
            created_at=collection.created_at,
            updated_at=collection.updated_at,
            items=[
                CollectionItemOut(
                    post_id=item.post_id,
                    position=item.position,
                    photo_id=item.photo_id,
                    store_name=item.post.store_name,
                    place=item.post.place,
                    rating_taste=item.post.rating_taste,
                    store_address=item.post.store_address,
                    photos=[CollectionPhotoOut(id=p.id, url=f"/api/photos/{p.id}") for p in item.post.photos],
                )
                for item in collection.items
            ],
        )
