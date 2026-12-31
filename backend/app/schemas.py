from datetime import datetime, timezone
from typing import Annotated, Literal


from pydantic import (
    BaseModel, ConfigDict, Field, StringConstraints, computed_field, field_serializer, field_validator, model_validator,
)


def _as_utc_iso(value: datetime) -> str:
    # SQLite는 시간대 정보를 버리므로 UTC로 간주한다
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def photo_url(photo_id: int, blur_faces: bool) -> str:
    """사진 주소. 모자이크를 켜고 끄면 주소가 바뀌어 브라우저 캐시에 남은 다른 쪽 사진이 보이지 않는다."""
    return f"/api/photos/{photo_id}?v=blur" if blur_faces else f"/api/photos/{photo_id}"


class PhotoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int
    caption: str
    note: str
    width: int
    height: int
    blur_faces: bool = False
    faces_found: int | None = None  # 모자이크를 만들 때 찾은 얼굴 수. 아직 안 만들었으면 null, 0이면 못 찾음

    @computed_field
    @property
    def url(self) -> str:
        return photo_url(self.id, self.blur_faces)


MAX_EXTRA_REQUEST_CHARS = 1000  # 기타 추가 요청 최대 글자 수


class OwnerOut(BaseModel):
    """글·카드뉴스의 주인(작성자). 주인이 없는 옛 행이면 응답의 owner가 null."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    display_name: str


class PostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner: OwnerOut | None = None
    # 지금 사용자가 고칠 수 있는지(내 글이면 true). 다른 사람 글은 보기만
    can_edit: bool = True
    status: str
    place: str
    impression: str
    highlights: str
    direction: str
    decor_style: str
    reference_title: str
    extra_request: str
    visit: str
    downside: str
    parking: str
    payment: str  # "" | own(내돈내산) | sponsored(협찬)
    trial_linked: bool = False  # 체험단과 연결된 글이면 true(결제는 늘 협찬, 화면이 칸을 잠근다). posts_api._get_post가 채운다
    store_name: str
    store_address: str
    store_phone: str
    store_hours: str
    store_transit: str
    store_parking: str
    title: str
    body: str
    tags: list[str]
    revision_instruction: str
    revision_target: str
    blog_url: str = ""  # 네이버 블로그 글 주소(클립 설명란에 들어간다). 없으면 빈 문자열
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


class PostListOut(BaseModel):
    """글 목록 한 줄(GET /api/posts). 목록 화면(app/blog)과 카드뉴스 글 고르기(app/collections/new)가 쓰는 칸만.

    본문 전체 대신 body_preview(앞부분 원문, ai.base.body_head)를 준다. 목록 화면은 이것을 가게 정보 칸과 함께
    bodyForPaste로 다듬어 앞 140자를 보인다. 목록은 작성 중인 글이 있으면 4초마다 다시 받으므로 가볍게 둔다.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    owner: OwnerOut | None = None
    can_edit: bool = True
    status: str
    place: str
    decor_style: str
    store_name: str
    store_address: str
    store_phone: str
    store_hours: str
    store_transit: str
    store_parking: str
    title: str
    tags: list[str]
    revision_instruction: str  # 작성 중 줄에 "수정 요청 반영 중: …"으로 보인다
    error: str
    created_at: datetime
    updated_at: datetime
    photos: list[PhotoOut]
    body: str = Field("", exclude=True)  # body_preview 계산용, 응답에는 넣지 않는다

    @computed_field
    @property
    def body_preview(self) -> str:
        from app.ai.base import body_head

        return body_head(self.body)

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
    extra_request: str | None = Field(None, max_length=MAX_EXTRA_REQUEST_CHARS)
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


def _text(limit: int | None = None):
    """메모 글자 칸. limit이 있으면 그 글자 수까지(posts 열 길이)."""
    return Annotated[str, StringConstraints(max_length=limit)] if limit else str


class MemoFields(BaseModel):
    """글 메모 칸(업로드 Form과 MemoUpdate가 같이 쓴다). 칸·길이 제한은 여기 한 곳에만 적는다.

    칸을 늘리면 여기와 models.Post(열), ai/base.post_to_memo(지시문에 넣기)를 고친다.
    컨셉(decor_style)은 여기서 검사하지 않는다: 업로드는 posts_api가 한국어 문구 하나로 알리고, MemoUpdate는 아래에서 검사한다.
    """

    place: _text(200) = ""
    impression: _text() = ""
    highlights: _text() = ""
    direction: _text() = ""
    decor_style: str = "plain"  # models.STYLE_PLAIN. 참고 블로그를 고르지 않으면 담백하게(2026-12-14)
    extra_request: _text(MAX_EXTRA_REQUEST_CHARS) = ""
    visit: _text(200) = ""
    downside: _text(1000) = ""
    parking: _text(300) = ""
    payment: Literal["", "own", "sponsored"] = ""  # models.PAYMENT_*
    store_name: _text(200) = ""
    store_address: _text(300) = ""
    store_phone: _text(50) = ""
    store_hours: _text(500) = ""
    store_transit: _text(300) = ""
    store_parking: _text(300) = ""

    def post_values(self) -> dict:
        """새 글(models.Post)에 넣을 값. 글자는 앞뒤 공백을 뗀다(컨셉은 검사한 값 그대로)."""
        return {
            name: value.strip() if isinstance(value, str) and name != "decor_style" else value
            for name, value in self.model_dump().items()
        }


class MemoUpdate(MemoFields):
    """메모 고쳐서 다시 쓰기. 보낸 칸만 바꾼다(model_dump(exclude_unset=True)). null로 보낸 칸은 보내지 않은 것으로 본다."""

    # naver | plain | review | ref:<id> | ref:<id>,<id>,...(2~5개, 중복 없음) | ref:auto.
    # 정규식 ^(naver|plain|review|ref:(auto|\d{1,9}(,\d{1,9}){0,4}))$ + 중복 검사는 아래 _decor_style(한국어 오류 문구)
    decor_style: str = Field("plain", max_length=60)
    base_updated_at: str | None = Field(None, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def _drop_nulls(cls, data):
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if value is not None or key == "base_updated_at"}
        return data

    @field_validator("decor_style")
    @classmethod
    def _decor_style(cls, value: str) -> str:
        from app.models import DECOR_STYLE_ERROR, is_valid_decor_style

        if not is_valid_decor_style(value):
            raise ValueError(DECOR_STYLE_ERROR)
        return value


class StoreUpdate(BaseModel):
    """초안이 나온 뒤 가게 정보만 고치기(PUT /posts/{id}/store). AI를 다시 돌리지 않고 [가게정보] 상자에 바로 반영된다.

    보낸 칸만 바꾼다. 길이 제한은 MemoFields와 같다.
    """

    store_name: _text(200) | None = None
    store_address: _text(300) | None = None
    store_phone: _text(50) | None = None
    store_hours: _text(500) | None = None
    store_transit: _text(300) | None = None
    store_parking: _text(300) | None = None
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


class ProofSuggestionOut(BaseModel):
    """검토 제안 하나. original을 suggestion으로 바꾸자는 것. applied는 반영했는지."""

    id: int
    field: Literal["title", "body"]
    kind: str
    original: str
    suggestion: str
    reason: str = ""
    applied: bool = False


class ProofreadOut(BaseModel):
    """맞춤법·표현 검토(docs/tasks/proofread.md). status: queued → running → done | failed."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    post_id: int
    status: str
    title: str  # 검토한 때의 제목·본문(글이 그 뒤 바뀌었는지 화면이 비교한다)
    body: str
    suggestions: list[ProofSuggestionOut]
    error: str
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)


class ProofreadApplyIn(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=100)
    base_updated_at: str | None = Field(None, max_length=64)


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


class PostStyleSampleOut(BaseModel):
    """올린 글 하나가 말투 샘플에 들어 있는지. blocked는 아직 안 넣었고 넣을 수 없는 까닭."""

    sample_id: int | None
    blocked: Literal["", "short", "full"]


# ---- 인스타 카드뉴스 모음 (docs/tasks/insta-cards.md) ----

MAX_COLLECTION_POSTS = 8


def clean_hashtags(value: list[str]) -> list[str]:
    """'#'과 앞뒤 공백을 떼고 빈 것과 중복을 뺀다. 하나가 50자를 넘으면 오류."""
    cleaned: list[str] = []
    for tag in value:
        tag = tag.strip().lstrip("#").strip()
        if len(tag) > 50:
            raise ValueError("해시태그 하나는 50자까지 쓸 수 있습니다")
        if tag and tag not in cleaned:
            cleaned.append(tag)
    return cleaned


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


MAX_MENU_PHOTOS = 3  # 가게마다 메뉴 사진(extra_photo_ids)과 이름표(menu_labels) 최대 수
MENU_LABEL_MAX = 12


class CardItem(BaseModel):
    post_id: int
    line: str = Field("", max_length=_CARD_TEXT_MAX)
    menu: str = Field("", max_length=_CARD_TEXT_MAX)
    # 메뉴 사진 이름표(메뉴 사진 순서와 짝). 보내지 않으면(None) 저장하지 않고, 렌더링 때 사진별 메모를 쓴다
    menu_labels: list[str] | None = None

    @field_validator("menu_labels")
    @classmethod
    def _menu_labels(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) > MAX_MENU_PHOTOS:
            raise ValueError(f"메뉴 이름표는 {MAX_MENU_PHOTOS}개까지 적을 수 있습니다")
        labels = [label.strip() for label in value]
        if any(len(label) > MENU_LABEL_MAX for label in labels):
            raise ValueError(f"메뉴 이름표는 {MENU_LABEL_MAX}자까지 적을 수 있습니다")
        return labels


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
    # 메뉴 사진(그 글의 사진, 최대 3장, 중복·메인과 같은 사진 금지. 검사는 routes). 보내지 않으면 그대로 둔다
    extra_photo_ids: list[int] | None = Field(None, max_length=20)


class CollectionUpdate(BaseModel):
    title: str | None = Field(None, max_length=100)
    cards: CardsIn | None = None
    caption: str | None = Field(None, max_length=2200)  # 인스타 캡션 최대 길이
    hashtags: list[str] | None = Field(None, max_length=30)
    # 새 순서. 모음에 든 글 전부를 한 번씩(빼거나 더할 수 없음). photo_id를 비우면 그 글의 첫 사진
    items: list[CollectionItemIn] | None = Field(None, min_length=1, max_length=MAX_COLLECTION_POSTS)
    # 회차. 1 이상, null이면 회차를 지운다. 보내지 않으면 그대로(model_fields_set으로 구분)
    issue: int | None = Field(None, ge=1, le=99999)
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
        return None if value is None else clean_hashtags(value)


class CollectionRegenerateIn(BaseModel):
    base_updated_at: str | None = Field(None, max_length=64)


class CardRenderIn(BaseModel):
    # GET /api/cards/styles의 id 또는 "random". 비우면(기본) 브랜드 기본 스타일
    style: str = Field("", max_length=40)
    previous_style: str = Field("", max_length=40)  # 랜덤일 때 피할 직전 스타일
    seed: int | None = None


class CollectionPhotoOut(BaseModel):
    id: int
    url: str
    note: str  # 사진별 메모(메뉴 이름표 미리 채우기용)


class CollectionItemOut(BaseModel):
    post_id: int
    position: int
    photo_id: int | None
    extra_photo_ids: list[int]  # 메뉴 사진(순서대로, 최대 3장)
    store_name: str
    place: str
    store_address: str
    area: str = ""  # 카드에 찍히는 동네(cards.short_area). 화면은 주소를 따로 해석하지 않고 이 값을 보여 준다
    photos: list[CollectionPhotoOut]  # 그 글의 사진 전부(카드 사진 고르기용)


class CollectionOut(BaseModel):
    id: int
    owner: OwnerOut | None = None
    can_edit: bool = True  # 내 카드뉴스면 true. 다른 사람 것은 보기만
    title: str
    status: str
    error: str
    cards: dict
    caption: str
    hashtags: list[str]
    card_style: str
    issue: int | None  # 회차. 비면 카드에 회차를 찍지 않는다
    # 마지막으로 만든 카드(BACKLOG C1·C2). 화면은 기기 기록 대신 이것만 본다.
    cards_count: int = 0  # 만든 카드 장수(서명 없는 예전 카드는 card-*.jpg 파일 수). 없으면 0
    cards_stale: bool = False  # 카드를 만든 뒤 카드에 그리는 내용(문구·순서·사진·마무리·회차)이 바뀜
    cards_signed: bool = False  # 서명이 있어 예전 카드인지 알 수 있음(false = 서명 전에 만든 예전 카드이거나 카드 없음)
    cards_rendered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    items: list[CollectionItemOut]

    @field_serializer("created_at", "updated_at")
    def _as_utc(self, value: datetime) -> str:
        return _as_utc_iso(value)

    @field_serializer("cards_rendered_at")
    def _rendered_utc(self, value: datetime | None) -> str | None:
        return _as_utc_iso(value) if value else None

    @classmethod
    def from_model(cls, collection, cards_state: tuple[int, bool, bool] = (0, False, False),
                   user_id: int | None = None) -> "CollectionOut":
        """cards_state = (장수, 예전 카드인지, 서명 있음). collections_api._cards_state가 만든다."""
        from app.cards import short_area  # cards가 이 파일의 상수를 가져다 쓰므로 여기서 가져온다(순환 방지)

        owner = collection.owner
        cards_count, cards_stale, cards_signed = cards_state
        return cls(
            cards_count=cards_count,
            cards_stale=cards_stale,
            cards_signed=cards_signed,
            cards_rendered_at=collection.cards_rendered_at,
            id=collection.id,
            owner=OwnerOut(id=owner.id, display_name=owner.display_name) if owner else None,
            can_edit=user_id is not None and collection.owner_id == user_id,
            title=collection.title,
            status=collection.status,
            error=collection.error or "",
            cards=collection.cards or {},
            caption=collection.caption or "",
            hashtags=list(collection.hashtags or []),
            card_style=collection.card_style or "",
            issue=collection.issue,
            created_at=collection.created_at,
            updated_at=collection.updated_at,
            items=[
                CollectionItemOut(
                    post_id=item.post_id,
                    position=item.position,
                    photo_id=item.photo_id,
                    extra_photo_ids=list(item.extra_photo_ids or []),
                    store_name=item.post.store_name,
                    place=item.post.place,
                    store_address=item.post.store_address,
                    area=short_area(item.post.store_address),
                    photos=[
                        CollectionPhotoOut(id=p.id, url=photo_url(p.id, bool(p.blur_faces)), note=p.note or "")
                        for p in item.post.photos
                    ],
                )
                for item in collection.items
            ],
        )


# ---- 인스타 브랜드 설정 (docs/tasks/insta-cards.md 2차) ----

MAX_BRAND_HASHTAGS = 10


class InstaBrandIn(BaseModel):
    """PUT /api/insta/brand. 부분 수정이 아니라 전체를 보낸다."""

    handle: str = Field("", max_length=40)  # 예 "@yourmagazine". 비면 카드에 안 찍힘
    accent: str = Field("#F5BA28")
    default_style: str = Field("magazine", max_length=40)
    next_issue: int = Field(1, ge=1, le=99999)
    fixed_hashtags: list[str] = Field(default_factory=list, max_length=30)
    caption_footer: str = Field("", max_length=500)

    @field_validator("handle", "caption_footer")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("accent")
    @classmethod
    def _accent(cls, value: str) -> str:
        import re

        value = value.strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise ValueError("포인트 색은 #RRGGBB 형식으로 적어 주세요")
        return value.upper()

    @field_validator("default_style")
    @classmethod
    def _style(cls, value: str) -> str:
        from app.cards import STYLES

        if value not in STYLES:
            raise ValueError("알 수 없는 카드 스타일입니다")
        return value

    @field_validator("fixed_hashtags")
    @classmethod
    def _hashtags(cls, value: list[str]) -> list[str]:
        cleaned = clean_hashtags(value)
        if len(cleaned) > MAX_BRAND_HASHTAGS:
            raise ValueError(f"고정 해시태그는 {MAX_BRAND_HASHTAGS}개까지 넣을 수 있습니다")
        return cleaned


class InstaBrandOut(BaseModel):
    handle: str
    accent: str
    default_style: str
    next_issue: int
    fixed_hashtags: list[str]
    caption_footer: str


# ---- 사진 하나 고치기 (docs/tasks/post-options.md 3번) ----


class PhotoUpdate(BaseModel):
    """PATCH /api/posts/{id}/photos/{photo_id}. 켜면 그때 모자이크 파일을 만든다(이미 있으면 재사용)."""

    blur_faces: bool


# ---------------------------------------------------------------- 홈 한눈에 보기(docs/tasks/home.md)
# 기능마다 GET /api/home/<기능>이 이 모양으로 자기 요약을 돌려준다. 화면(홈)은 메인이 한 곳에서 그린다.

class HomeStat(BaseModel):
    """요약 카드의 숫자 하나. value가 None이면 화면은 '–'."""

    key: str
    label: str
    value: int | None = None
    href: str | None = None
    note: str | None = None  # 숫자 아래 작은 설명(예: '처음 기록', '아직 안 훑음')


class HomeTodo(BaseModel):
    """오늘 할 일 한 줄. priority가 작을수록 위(마감 임박 0~9, 확인 필요 10~19, 그 밖 20~)."""

    key: str
    title: str
    detail: str = ""
    href: str
    action: str
    due_days: int | None = None
    priority: int = 20


class HomeSummary(BaseModel):
    stats: list[HomeStat] = Field(default_factory=list)
    todos: list[HomeTodo] = Field(default_factory=list, max_length=5)
    updated_at: datetime | None = None
