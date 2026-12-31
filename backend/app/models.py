from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db import Base

# 글의 진행 상태
QUEUED = "queued"  # 초안 생성 대기
GENERATING = "generating"  # 워커가 초안 작성 중
DRAFT = "draft"  # 초안 완성, 검토 대기
FAILED = "failed"  # 초안 생성 실패
APPROVED = "approved"  # 사용자가 승인, 네이버에 올릴 차례
PUBLISHED = "published"  # 네이버에 올림

# 꾸미기 스타일
STYLE_NAVER = "naver"  # 가운데 짧은 줄, 이모지, 강조 문장 등 네이버 블로그식 꾸미기
STYLE_PLAIN = "plain"  # 소제목과 문단 위주, 꾸미기 최소
STYLE_REVIEW = "review"  # 맛집 리뷰형: 전체 가운데 정렬, 제목·정보 블록, 색 강조, 별점, 해시태그
DECOR_STYLES = (STYLE_NAVER, STYLE_PLAIN, STYLE_REVIEW)
# 참고 블로그 컨셉: "ref:<reference_styles.id>", 여러 개 중 글마다 하나를 고르는 "ref:<id>,<id>,..."(2~5개),
# 예전 글의 "ref:auto"(등록된 참고 글 전체에서 하나)
REF_AUTO = "ref:auto"
MAX_REF_IDS = 5
DECOR_STYLE_PATTERN = r"ref:(auto|\d{1,9}(,\d{1,9}){0,4})"
DECOR_STYLE_ERROR = (
    "컨셉은 naver, plain, review, 참고 글 ref:<번호> 또는 ref:<번호>,<번호>,...(2~5개, 중복 없이), ref:auto 중 하나입니다"
)
DECOR_STYLE_MAX_LEN = 60  # "ref:" + 9자리 번호 5개 + 쉼표 4개 = 53


def reference_ids(value: str) -> list[int] | None:
    """참고 블로그 컨셉의 번호 목록. "ref:3" → [3], "ref:3,7" → [3, 7]. "ref:auto"나 다른 컨셉 → None."""
    if not value.startswith("ref:") or value == REF_AUTO:
        return None
    return [int(part) for part in value[4:].split(",")]


def is_valid_decor_style(value: str) -> bool:
    import re

    if value in DECOR_STYLES:
        return True
    if re.fullmatch(DECOR_STYLE_PATTERN, value) is None:
        return False
    ids = reference_ids(value)
    return ids is None or len(set(ids)) == len(ids)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """앱 계정(docs/tasks/accounts.md). 첫 계정은 관리자이고 관리자가 다른 계정을 만든다.

    password_hash가 빈 행은 잠금 해제 모드(APP_PASSWORD도 계정도 없음, 개발·테스트)에서 자동으로 만드는
    기본 사용자(LOCAL_USERNAME)뿐이다. 이 행으로는 로그인할 수 없고 계정 목록에도 나오지 않는다.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(30), unique=True)
    display_name: Mapped[str] = mapped_column(String(50), default="")
    # "scrypt$n$r$p$salt_hex$hash_hex"(app/users.py). 바뀌면 그 계정의 기존 로그인 쿠키가 무효가 된다
    password_hash: Mapped[str] = mapped_column(String(300), default="")
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    # Aside 브라우저 프로필 id(`aside host profiles`의 PROFILE). 없으면 체험단 신청·고르기를 실행하지 않는다
    aside_profile: Mapped[str | None] = mapped_column(String(100), nullable=True)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    # 이 계정의 알림 받을 메일(로그인 풀림·자동 작업 결과). 비면 공용 NOTIFY_EMAIL_TO
    notify_email: Mapped[str] = mapped_column(String(254), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


LOGIN_OK = "ok"
LOGIN_LOST = "lost"
LOGIN_UNKNOWN = "unknown"


class ServiceLogin(Base):
    """서비스 로그인 상태(docs/tasks/login-state.md). 무신사·쿠팡은 계정별, Codex는 앱 전체(owner_id NULL).

    계정별 데이터지만 앱 전체 행이 있어 OWNED_MODELS에 넣지 않는다(첫 관리자에게 옮기지 않음). 계정을 지우면 함께 지운다.
    """

    __tablename__ = "service_logins"
    __table_args__ = (UniqueConstraint("owner_id", "service", name="uq_service_logins_owner_service"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_service_logins_owner_id", ondelete="CASCADE"), index=True, nullable=True
    )
    service: Mapped[str] = mapped_column(String(20))  # musinsa | coupang | codex
    state: Mapped[str] = mapped_column(String(12), default=LOGIN_UNKNOWN, server_default=LOGIN_UNKNOWN)
    detail: Mapped[str] = mapped_column(Text, default="", server_default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notify_count: Mapped[int] = mapped_column(default=0, server_default="0")


# 글 메모의 결제 칸(posts.payment). 빈 값은 '선택 안 함'
PAYMENT_OWN = "own"  # 내돈내산
PAYMENT_SPONSORED = "sponsored"  # 협찬


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_posts_owner_id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=QUEUED, index=True)

    # 사용자가 입력한 메모
    place: Mapped[str] = mapped_column(String(200), default="")
    impression: Mapped[str] = mapped_column(Text, default="")
    highlights: Mapped[str] = mapped_column(Text, default="")
    direction: Mapped[str] = mapped_column(Text, default="")
    decor_style: Mapped[str] = mapped_column(String(DECOR_STYLE_MAX_LEN), default=STYLE_NAVER)
    # 참고 블로그 컨셉으로 쓸 때 실제로 고른 참고 글 제목(ref:auto면 무작위로 고른 것). 아니면 빈 문자열
    reference_title: Mapped[str] = mapped_column(String(200), default="")
    # 기타 추가 요청(선택, 1000자까지). 분량·말투·구성·강조 같은 요청을 AI 지시문의 [추가 요청] 칸에 넣는다
    extra_request: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 직접 겪은 것(선택, 리비전 0051, 이슈 #157). 비우면 지시문에 넣지 않는다
    visit: Mapped[str] = mapped_column(String(200), default="", server_default="")  # 방문 시간·인원
    downside: Mapped[str] = mapped_column(Text, default="", server_default="")  # 아쉬운 점
    # 주차 메모. 가게 정보 상자의 store_parking과 따로 둔다(그 칸을 채우면 상자에 그대로 찍히고 AI가 찾은 값이 안 들어간다)
    parking: Mapped[str] = mapped_column(String(300), default="", server_default="")
    payment: Mapped[str] = mapped_column(String(20), default="", server_default="")  # "" | PAYMENT_OWN | PAYMENT_SPONSORED

    # 가게 정보(선택). 본문의 [가게정보] 자리에 정보 상자로 들어간다. AI가 지어내지 않도록 사용자가 적은 값만 쓴다
    store_name: Mapped[str] = mapped_column(String(200), default="")
    store_address: Mapped[str] = mapped_column(String(300), default="")
    store_phone: Mapped[str] = mapped_column(String(50), default="")
    store_hours: Mapped[str] = mapped_column(Text, default="")
    store_transit: Mapped[str] = mapped_column(String(300), default="")  # 지하철, 버스 등 찾아가는 길
    store_parking: Mapped[str] = mapped_column(String(300), default="")

    # 네이버에 올린 이 글의 주소(사용자가 붙여 넣음, 없으면 빈 값). 클립 설명란에 블로그 링크로 쓴다(2026-12-08)
    blog_url: Mapped[str] = mapped_column(String(500), default="", server_default="")

    # 별점 칸(rating_taste·value·mood·access)은 2026-12-14에 없앴다(리비전 0045, 사용자 결정)

    # AI가 만들고 사용자가 고치는 결과
    title: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)

    # 수정 요청(워커가 처리할 때까지 보관). target이 비어 있으면 글 전체, 아니면 본문의 그 부분만 고친다
    revision_instruction: Mapped[str] = mapped_column(Text, default="")
    revision_target: Mapped[str] = mapped_column(Text, default="")
    # 바로 앞 버전(되돌리기용). 수정 요청이나 다시 쓰기 직전의 제목, 본문, 태그
    prev_title: Mapped[str] = mapped_column(String(300), default="")
    prev_body: Mapped[str] = mapped_column(Text, default="")
    prev_tags: Mapped[list[str]] = mapped_column(JSON, default=list)

    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    owner: Mapped[User | None] = relationship()
    photos: Mapped[list["Photo"]] = relationship(
        back_populates="post", order_by="Photo.position", cascade="all, delete-orphan"
    )
    # 글을 지우면 버전 기록도 함께 지운다(SQLite는 외래 키 CASCADE를 강제하지 않으므로 ORM에서도 지운다)
    versions: Mapped[list["PostVersion"]] = relationship(
        back_populates="post", order_by="PostVersion.id", cascade="all, delete-orphan"
    )
    # 글을 지우면 그 글이 든 모음 항목도 지운다(위와 같은 이유로 ORM에서도 지운다)
    collection_items: Mapped[list["CollectionItem"]] = relationship(
        back_populates="post", cascade="all, delete-orphan"
    )
    # 맞춤법·표현 검토(글을 지우면 같이 지운다)
    proofreads: Mapped[list["PostProofread"]] = relationship(
        back_populates="post", order_by="PostProofread.id", cascade="all, delete-orphan"
    )
    # 뮤즈 요청(docs/tasks/muse-feed.md). 글을 지우면 같이 지운다(SQLite 때문에 ORM에서도)
    muse_requests: Mapped[list["MuseRequest"]] = relationship(
        back_populates="post", order_by="MuseRequest.id", cascade="all, delete-orphan"
    )


# 맞춤법·표현 검토 상태(docs/tasks/proofread.md)
PROOF_QUEUED = "queued"
PROOF_RUNNING = "running"
PROOF_DONE = "done"
PROOF_FAILED = "failed"


class PostProofread(Base):
    """초안(사용자가 고친 뒤 포함)의 맞춤법·띄어쓰기·표현 검토. 글의 상태·updated_at은 건드리지 않는다.

    워커가 queued를 하나씩 처리한다. title/body는 요청할 때 글의 내용(검토 기준), suggestions는
    [{id, field: title|body, kind, original, suggestion, reason, applied}] 목록. 반영은 사용자가 고른 것만.
    """

    __tablename__ = "post_proofreads"

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default=PROOF_QUEUED, index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    suggestions: Mapped[list[dict]] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    post: Mapped[Post] = relationship(back_populates="proofreads")


# 가게 정보 AI 찾기(이슈 #34) 상태: 맞춤법 검토와 같은 대기열 꼴
STORE_QUEUED = "queued"
STORE_RUNNING = "running"
STORE_DONE = "done"
STORE_FAILED = "failed"


class StoreLookupJob(Base):
    """가게 하나의 영업시간·주차·교통·메뉴·가격을 AI가 웹 검색으로 찾아 둔 후보(docs/tasks/store-lookup.md).

    새 글(아직 글 없음)에서도 쓰므로 owner_id 기준이고 post_id는 있을 때만. result는
    {hours|parking|transit: {found, value, source, date}, menus: [{name, price, source, date}]}이고
    출처 링크 없는 값은 담지 않는다(app/store_lookup.finish_find). 글에 넣는 것은 사용자가 체크한 것만.
    """

    __tablename__ = "store_lookups"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=STORE_QUEUED, index=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class PostVersion(Base):
    """글의 이전 버전(제목, 본문, 태그). 직접 수정, 다시 쓰기, 수정 요청, 되돌리기 직전 내용을 남긴다."""

    __tablename__ = "post_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    post: Mapped[Post] = relationship(back_populates="versions")


class StyleSample(Base):
    """사용자가 직접 쓴 글. 초안을 쓸 때 말투를 따라 하도록 지시문에 넣는다."""

    __tablename__ = "style_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_style_samples_owner_id"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]  # 1부터 시작. 본문의 [사진N]과 대응한다
    filename: Mapped[str] = mapped_column(String(300))  # 업로드 폴더 기준 상대 경로
    original_name: Mapped[str] = mapped_column(String(300), default="")
    width: Mapped[int]
    height: Mapped[int]
    caption: Mapped[str] = mapped_column(Text, default="")
    # 사용자가 올릴 때 적은 사진별 한 줄 메모. 초안 지시문에 들어간다.
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 얼굴 모자이크. 켜면 앱의 모든 곳이 모자이크 파일(images.display_path)을 쓴다. 원본은 그대로 둔다
    blur_faces: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    # 모자이크를 만들 때 찾은 얼굴 수. 아직 만들지 않았으면 None
    faces_found: Mapped[int | None] = mapped_column(nullable=True)

    post: Mapped[Post] = relationship(back_populates="photos")


class ReferenceStyle(Base):
    """참고 블로그 글의 구성 뼈대(문장은 저장하지 않음). 컨셉 'ref:<id>'로 골라 쓴다."""

    __tablename__ = "reference_styles"
    # 같은 글은 계정마다 한 번씩 등록할 수 있다
    __table_args__ = (UniqueConstraint("owner_id", "url", name="uq_reference_styles_owner_url"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_reference_styles_owner_id"), nullable=True, index=True
    )
    url: Mapped[str] = mapped_column(String(300))
    title: Mapped[str] = mapped_column(String(200), default="")
    skeleton: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# 워커 상태
WORKER_IDLE = "idle"  # 대기 글을 기다리는 중
WORKER_WORKING = "working"  # 글을 쓰는 중
WORKER_PAUSED = "paused"  # 대기열 일시 정지(로그인 만료, 한도 초과 등)


class WorkerState(Base):
    """워커의 마지막 활동(한 줄, id=1). 워커가 주기적으로 갱신하고 /api/status가 읽는다."""

    __tablename__ = "worker_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    state: Mapped[str] = mapped_column(String(20), default=WORKER_IDLE, server_default=WORKER_IDLE)
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 작성 중인 글 번호(없으면 NULL). 글이 지워져도 기록은 남도록 외래 키로 묶지 않는다
    post_id: Mapped[int | None] = mapped_column(nullable=True)


class Collection(Base):
    """인스타 카드뉴스 모음. 기존 글(가게 1곳 = 글 1편) 여러 개를 묶어 카드와 캡션을 만든다.

    status는 posts와 같은 뜻(queued → generating → draft 또는 failed). 승인 단계는 없고,
    카드를 만든 초안을 인스타에 올린 뒤 published(올림 완료)로 표시한다. published에서는 고치지 못한다.
    cards 형식은 docs/tasks/insta-cards.md의 "cards JSON 형식"(비어 있으면 {}).
    """

    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_collections_owner_id"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(100), default="")  # 사용자가 적은 주제
    status: Mapped[str] = mapped_column(String(20), default=QUEUED, index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    cards: Mapped[dict] = mapped_column(JSON, default=dict)
    caption: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[list[str]] = mapped_column(JSON, default=list)  # '#' 없이
    card_style: Mapped[str] = mapped_column(String(40), default="")  # 마지막으로 만든 카드 스타일
    # 카드를 만들 때의 내용으로 만든 값(비면 아직 안 만듦). 지금 내용과 다르면 '예전 카드'. 렌더는 updated_at을 바꾸지 않는다
    cards_signature: Mapped[str] = mapped_column(String(64), default="", server_default="")
    cards_rendered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cards_count: Mapped[int] = mapped_column(default=0, server_default="0")  # 만든 카드 장수
    # 회차. 만들 때 insta_brand.next_issue를 받는다. 비면 카드에 회차를 찍지 않는다
    issue: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    owner: Mapped[User | None] = relationship()
    items: Mapped[list["CollectionItem"]] = relationship(
        back_populates="collection", order_by="CollectionItem.position", cascade="all, delete-orphan"
    )


class CollectionItem(Base):
    """모음에 든 글 하나(가게 하나). position 순서로 카드가 나온다."""

    __tablename__ = "collection_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]  # 1부터
    # 카드에 쓸 사진(photos.id). 비면 그 글의 첫 사진
    photo_id: Mapped[int | None] = mapped_column(nullable=True)
    # 메뉴 사진(photos.id, 그 글의 사진 최대 3장, 메인과 겹치지 않음). 매거진 사진 스타일에서 쓴다
    extra_photo_ids: Mapped[list[int]] = mapped_column(JSON, default=list, server_default="[]")

    collection: Mapped[Collection] = relationship(back_populates="items")
    post: Mapped[Post] = relationship(back_populates="collection_items")


DEFAULT_ACCENT = "#F5BA28"  # 머스터드
DEFAULT_CARD_STYLE = "magazine"


class InstaBrand(Base):
    """인스타 카드 브랜드 설정. 계정마다 한 줄(owner_id 유일). 행이 없으면 기본값(app/insta_brand.py)."""

    __tablename__ = "insta_brand"
    __table_args__ = (UniqueConstraint("owner_id", name="uq_insta_brand_owner_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_insta_brand_owner_id"), nullable=True, index=True
    )
    handle: Mapped[str] = mapped_column(String(40), default="", server_default="")  # 비면 카드에 안 찍힘
    accent: Mapped[str] = mapped_column(String(7), default=DEFAULT_ACCENT, server_default=DEFAULT_ACCENT)
    default_style: Mapped[str] = mapped_column(
        String(40), default=DEFAULT_CARD_STYLE, server_default=DEFAULT_CARD_STYLE
    )
    next_issue: Mapped[int] = mapped_column(default=1, server_default="1")
    fixed_hashtags: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # '#' 없이
    caption_footer: Mapped[str] = mapped_column(Text, default="", server_default="")


# ---- 체험단 (docs/tasks/trials.md) ----

# 체험단 진행 상태
TRIAL_NEW = "new"  # 새로 올라옴
TRIAL_PLANNED = "planned"  # 신청 예정
TRIAL_APPLYING = "applying"  # 신청 진행 중(에이전트가 신청 중이거나 결과 확인 전)
TRIAL_APPLIED = "applied"  # 신청함
TRIAL_FAILED = "failed"  # 신청 실패
TRIAL_SELECTED = "selected"  # 선정
TRIAL_NOT_SELECTED = "not_selected"  # 미선정
TRIAL_RECEIVED = "received"  # 받음
TRIAL_POSTED = "posted"  # 글 씀
TRIAL_SKIPPED = "skipped"  # 관심 없음
TRIAL_STATUSES = (
    TRIAL_NEW, TRIAL_PLANNED, TRIAL_APPLYING, TRIAL_APPLIED, TRIAL_FAILED,
    TRIAL_SELECTED, TRIAL_NOT_SELECTED, TRIAL_RECEIVED, TRIAL_POSTED, TRIAL_SKIPPED,
)
TRIAL_SOURCE_MANUAL = "manual"  # 링크로 직접 등록(2026-11-16 기능 삭제, 예전 행만 남을 수 있음)
TRIAL_SOURCE_MUSINSA = "musinsa"  # 무신사 체험단(source_key는 이벤트 번호). 서버가 무신사를 읽지는 않는다


class Trial(Base):
    """체험단 상품 하나. Aside가 취향 문구로 고른 후보로 들어온다(trial_picks, source=musinsa).

    실제 신청은 사용자가 직접 로그인한 Aside가 한다(scripts/trial_agent.py). 서버는 대상 사이트를 읽지 않고 로그인 세션을 쓰지 않는다.
    """

    __tablename__ = "trials"
    # 같은 체험단은 계정마다 따로 둔다(후보·신청 기록·관심 없음이 계정별)
    __table_args__ = (UniqueConstraint("owner_id", "source", "source_key", name="uq_trials_owner_source_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_trials_owner_id"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(30), default=TRIAL_SOURCE_MANUAL)
    # 출처 안에서의 고유값(상품/캠페인 id, manual은 정규화한 URL. 200자를 넘으면 해시)
    source_key: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(1000))
    title: Mapped[str] = mapped_column(String(300), default="")
    brand: Mapped[str] = mapped_column(String(200), default="", server_default="")
    image_url: Mapped[str] = mapped_column(String(1000), default="", server_default="")  # 외부 주소, 받아 저장하지 않음
    option_hint: Mapped[str] = mapped_column(Text, default="", server_default="")  # 출처에서 읽은 선택 항목 설명
    apply_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    apply_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    announce_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=TRIAL_NEW, server_default=TRIAL_NEW, index=True)
    # 신청할 때 고를 옵션과 우선순위(자유 형식). Aside가 고를 때 제안하고 사용자가 고칠 수 있다. 비면 신청하지 않는다
    options: Mapped[str] = mapped_column(Text, default="", server_default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    last_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 이 체험단으로 쓴 블로그 글(다음 작업). 글을 지우면 NULL
    post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id", ondelete="SET NULL"), nullable=True)
    # 이 후보를 고른 AI 고르기 작업과 고른 이유(docs/tasks/trials-agent.md). 작업 기록을 지우면 NULL
    pick_id: Mapped[int | None] = mapped_column(
        ForeignKey("trial_picks.id", ondelete="SET NULL", name="fk_trials_pick_id"), nullable=True
    )
    pick_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 에이전트의 마지막 신청 결과(report 때마다 덮어씀). status는 applied/already/failed/skipped/blocked/unknown,
    # detail은 옵션·동의·패널티·이유 요약, session은 Aside 세션 id. 아직 없으면 빈 값/NULL
    last_result_status: Mapped[str] = mapped_column(String(16), default="", server_default="")
    last_result_detail: Mapped[str] = mapped_column(Text, default="", server_default="")
    last_result_session: Mapped[str] = mapped_column(String(80), default="", server_default="")
    last_result_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 선정 이후(docs/tasks/trials-after.md): 받은 날(후기 마감 = 받은 날 + 10일, 저장하지 않고 계산),
    # 마지막 결과 확인 시각과 그때 응모 내역 화면에서 본 문구 요약
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 무신사 응모 내역 신청 번호(/preuser/history/<번호>). 결과 확인이 한 번 맞추면 남겨 다음부터 번호로 바로 맞춘다
    # (2026-11-25: 신청함이 늘어 Aside에 넘기는 목록에서 오래된 카드가 빠지자 이름이 다른 12장을 새로 가져옴, 인계 기록 18)
    history_id: Mapped[str] = mapped_column(String(20), default="", server_default="", index=True)
    # 무신사가 응모 내역 당첨 카드에 보여 준 후기 마감('26.12.07까지 후기 등록 필수', 2026-11-27 확인).
    # 결과 확인이 읽어 채우고(announce_at처럼 한국 날짜 정오로 저장), 있으면 받은 날 + 10일 계산보다 먼저 쓴다
    # (docs/tasks/musinsa-trial-review.md)
    review_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    # 연결한 블로그 글(TrialOut.post). 글을 지우면 trials/post_link.on_post_deleted가 post_id를 비운다(블로그 쪽은 그 함수만 부른다)
    post: Mapped[Post | None] = relationship(foreign_keys=[post_id])


MAX_RECENT_PROMPTS = 8
MAX_OPTION_CRITERIA = 2000
MAX_EXCLUDE_CRITERIA = 1000

DEFAULT_DELIVERY_REQUEST = "문 앞에 놔주세요"  # 무신사 배송 요청 항목 문구 그대로(2026-11-16)
# DB 열의 server_default는 Alembic 0018에 만든 값 그대로 둔다(새 마이그레이션 없이). 새 행은 ORM default를 쓴다.
DELIVERY_REQUEST_SERVER_DEFAULT = "문앞에 놔주세요"


class TrialSettings(Base):
    """체험단 설정. 계정마다 한 줄(owner_id 유일). 행이 없으면 기본값(app/trials/settings.py)."""

    __tablename__ = "trial_settings"
    __table_args__ = (UniqueConstraint("owner_id", name="uq_trial_settings_owner_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_trial_settings_owner_id"), nullable=True, index=True
    )
    # 최근에 쓴 취향 문구(앞이 최근, 최대 MAX_RECENT_PROMPTS개). AI 고르기 화면에서 불러온다
    recent_prompts: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    # 에이전트 신청 시 필수 동의 대행(사용자가 켬, 기본 꺼짐)과 배송 요청사항(docs/tasks/trials-agent.md)
    apply_consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    delivery_request: Mapped[str] = mapped_column(
        String(100), default=DEFAULT_DELIVERY_REQUEST, server_default=DELIVERY_REQUEST_SERVER_DEFAULT
    )
    # 옵션 고르는 기준(자유 문장, 최대 MAX_OPTION_CRITERIA자). Aside가 고를 때 후보 옵션을 정하고,
    # 신청 때 카드 옵션이 없거나 맞는 것이 없으면 이 기준으로 고른다(2026-11-16 사용자 결정)
    option_criteria: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 제외 조건(자유 글, 최대 MAX_EXCLUDE_CRITERIA자). AI 고르기 지시문에 넣고, 쉼표·줄바꿈으로 나눈 낱말은
    # 결과를 받을 때 상품명·브랜드로 한 번 더 거른다(docs/tasks/trials-exclude.md)
    exclude_criteria: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 하루 한 번 결과 자동 확인(app/trials/checks.py, 기본 켜짐)
    auto_check: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    # 하루 한 번 자동 고르기(매일 체험단 소식, docs/tasks/trials-daily.md, 기본 켜짐)와 그때 쓸 취향 문구(비면 최근 문구)
    auto_pick: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    auto_pick_prompt: Mapped[str] = mapped_column(Text, default="", server_default="")


class TrialExecution(Base):
    """사용자가 승인한 신청 묶음. (owner_id, active_slot=1) 유일 제약으로 계정마다 끝나지 않은 묶음을 하나로 막는다.

    연결기(Aside 한 대)는 한 번에 한 묶음만 실행한다(claim이 starting/running 묶음이 있으면 주지 않음).
    """

    __tablename__ = "trial_executions"
    __table_args__ = (UniqueConstraint("owner_id", "active_slot", name="uq_trial_executions_owner_slot"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_trial_executions_owner_id"), nullable=True, index=True
    )
    active_slot: Mapped[int | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    items: Mapped[list[dict]] = mapped_column(JSON)
    delay_min_seconds: Mapped[int] = mapped_column(default=5, server_default="5")
    delay_max_seconds: Mapped[int] = mapped_column(default=10, server_default="10")
    # 작업 생성 시 설정값 스냅숏. 이후 설정을 바꿔도 이 작업에는 적용하지 않는다.
    apply_consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    delivery_request: Mapped[str] = mapped_column(String(100), default="", server_default="")
    option_criteria: Mapped[str] = mapped_column(Text, default="", server_default="")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    message: Mapped[str] = mapped_column(Text, default="")
    # claim 후 실행기 인증값. API 응답이나 로그에 포함하지 않는다.
    claim_token: Mapped[str] = mapped_column(String(64), default="")
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": version}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class TrialPick(Base):
    """AI 고르기 작업 하나: Aside가 무신사 체험단 목록에서 취향에 맞는 후보를 고른다(신청하지 않음).

    (owner_id, active_slot=1) 유일 제약으로 계정마다 하나만 진행한다. status: queued → running → done/failed/cancelled.
    """

    __tablename__ = "trial_picks"
    __table_args__ = (UniqueConstraint("owner_id", "active_slot", name="uq_trial_picks_owner_slot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    # 주인 계정(users.id). 마이그레이션 직후 기존 행은 비어 있고, 첫 관리자를 만들 때 그 관리자 것으로 옮긴다
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_trial_picks_owner_id"), nullable=True, index=True
    )
    prompt: Mapped[str] = mapped_column(Text)
    max_count: Mapped[int] = mapped_column(default=30)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    # manual(버튼) / daily(하루 한 번 자동, 매일 체험단 소식)
    trigger: Mapped[str] = mapped_column(String(10), default="manual", server_default="manual")
    active_slot: Mapped[int | None] = mapped_column(nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 결과 요약 숫자(added, excluded, duplicates, invalid, over, scanned, 매일 소식의 new 등)
    result: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    aside_session: Mapped[str] = mapped_column(String(80), default="", server_default="")
    # claim 후 실행기 인증값. API 응답이나 로그에 포함하지 않는다.
    claim_token: Mapped[str] = mapped_column(String(64), default="", server_default="")
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class TrialCheck(Base):
    """결과 확인 작업 하나: Aside가 그 계정의 무신사 체험단 응모 내역을 읽기만 해서 당첨/미당첨을 반영한다.

    (owner_id, active_slot=1) 유일 제약으로 계정마다 끝나지 않은 작업은 하나. status: queued → running → done/failed/cancelled.
    trigger: manual(버튼) / daily(하루 한 번 자동). docs/tasks/trials-after.md.
    """

    __tablename__ = "trial_checks"
    __table_args__ = (UniqueConstraint("owner_id", "active_slot", name="uq_trial_checks_owner_slot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_trial_checks_owner_id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="queued")
    trigger: Mapped[str] = mapped_column(String(10), default="manual")
    active_slot: Mapped[int | None] = mapped_column(nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    found: Mapped[int] = mapped_column(default=0, server_default="0")  # 응모 내역에서 읽은 줄 수
    updated: Mapped[int] = mapped_column(default=0, server_default="0")  # 상태를 바꾼 체험단 수
    # 결과 요약 숫자(selected, not_selected, pending, unknown, unmatched, invalid)
    result: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    aside_session: Mapped[str] = mapped_column(String(80), default="", server_default="")
    # claim 후 실행기 인증값. API 응답이나 로그에 포함하지 않는다.
    claim_token: Mapped[str] = mapped_column(String(64), default="", server_default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class TrialSeen(Base):
    """계정마다 Aside가 무신사 목록에서 본 체험단(번호)과 처음 본 때. 매일 '새로 올라온 체험단 수'를 센다.

    고르기 결과를 받을 때 훑은 번호(scanned_ids)로 채운다. (owner_id, source, source_key) 유일.
    """

    __tablename__ = "trial_seen"
    __table_args__ = (UniqueConstraint("owner_id", "source", "source_key", name="uq_trial_seen_owner_source_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_trial_seen_owner_id"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(30))
    source_key: Mapped[str] = mapped_column(String(200))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TrialAgentConnection(Base):
    __tablename__ = "trial_agent_connection"
    id: Mapped[int] = mapped_column(primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    protocol_version: Mapped[int] = mapped_column(default=1, server_default="1")


# 계정별 데이터가 든 테이블(owner_id). photos·post_versions·collection_items는 부모를 따라간다.
# worker_state, trial_agent_connection은 전역이다.

# ---------------------------------------------------------------- 상품 후기(쿠팡·무신사, docs/tasks/product-reviews.md)

REVIEW_PLATFORMS = ("coupang", "musinsa")
# 후기 상태: 작성할 상품(todo: 쇼핑몰에서 가져온 리뷰 작성 가능 상품, 아직 초안 없음) → 작성(draft) → 첨삭 중(polishing) → 확인 대기(polished) → 등록 대기(approved) → 등록 중(posting)
# → 등록 완료(posted) / 첨삭 실패·등록 실패(failed) / 확인 필요(needs_review: 등록됐는지 모름, 다시 누르지 않음)
REVIEW_STATUSES = ("todo", "draft", "polishing", "polished", "approved", "posting", "posted", "failed", "needs_review")


class ProductReview(Base):
    """쇼핑몰 상품 후기 하나. 사용자가 초안·사진을 올리면 앱이 첨삭하고, 사용자가 확인하면 PC의 Aside가 그 계정으로 등록한다.

    kind: purchase(내가 산 물건) / trial(체험단 상품, trial_id 연결). 등록 작업은 이 행의 status와 claim_* 칸으로 처리한다.
    """

    __tablename__ = "product_reviews"
    # 쇼핑몰에서 가져온 상품은 (owner_id, platform, source_key)로 한 번만(직접 만든 후기는 source_key가 비어 있음)
    __table_args__ = (UniqueConstraint("owner_id", "platform", "source_key", name="uq_product_reviews_owner_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_product_reviews_owner_id"), nullable=True, index=True
    )
    platform: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20), default="purchase", server_default="purchase")
    trial_id: Mapped[int | None] = mapped_column(
        ForeignKey("trials.id", name="fk_product_reviews_trial_id", ondelete="SET NULL"), nullable=True
    )
    product_url: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    # 쇼핑몰 가져오기(2026-11-17, DB 0026): 쇼핑몰 안의 고유값(쿠팡은 completedOrderVendorItemId), 리뷰 작성 화면 주소, 상품 이미지 주소
    source_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    review_url: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    image_url: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    product_name: Mapped[str] = mapped_column(String(300), default="", server_default="")
    option_text: Mapped[str] = mapped_column(String(300), default="", server_default="")
    purchased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rating: Mapped[int | None] = mapped_column(nullable=True)  # 1~5
    # 쇼핑몰 문항 답(사이즈 체감 등)과 빠른 체크. 형식은 기능 담당이 정한다
    answers: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    # 그 상품의 다른 구매자 리뷰(Aside가 읽기만 함) [{"rating", "text", "option"}]. 첨삭이 말투·분량·자주 나오는 항목만 참고
    peer_reviews: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    peer_reviews_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 상품 페이지를 읽은 때
    # 상품 페이지의 상품 정보 요약(판매자 설명: 특징·소재·크기·구성). 첨삭은 상품 정보 → 사용자 입력 순으로 읽고 쓴다
    product_info: Mapped[str] = mapped_column(Text, default="", server_default="")
    draft: Mapped[str] = mapped_column(Text, default="", server_default="")  # 사용자가 쓴 초안
    polished: Mapped[str] = mapped_column(Text, default="", server_default="")  # AI 첨삭 결과
    final_text: Mapped[str] = mapped_column(Text, default="", server_default="")  # 사용자가 확인한 등록용 글
    title: Mapped[str] = mapped_column(String(200), default="", server_default="")  # 제목 칸이 있는 쇼핑몰용
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft", index=True)
    error: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 등록 작업(연결기): 실행기 인증값과 결과. 인증값은 API 응답·로그에 넣지 않는다
    claim_token: Mapped[str] = mapped_column(String(64), default="", server_default="")
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    aside_session: Mapped[str] = mapped_column(String(80), default="", server_default="")
    post_detail: Mapped[str] = mapped_column(Text, default="", server_default="")  # 등록 확인 근거·Aside 메모 요약
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 가져오기 목록(리뷰 쓸 수 있는 상품)에서 사라진 때. 기간 지남 또는 다른 곳에서 이미 씀(구분 못 함). 다시 보이면 비운다
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    photos: Mapped[list["ProductReviewPhoto"]] = relationship(
        back_populates="review", cascade="all, delete-orphan", order_by="ProductReviewPhoto.position"
    )


class ProductReviewPhoto(Base):
    """후기 사진. 업로드와 같은 전처리(회전 보정·리사이즈·EXIF/GPS 제거)를 거친 파일."""

    __tablename__ = "product_review_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(
        ForeignKey("product_reviews.id", name="fk_product_review_photos_review_id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    filename: Mapped[str] = mapped_column(String(300))  # 업로드 폴더 기준 상대 경로
    original_name: Mapped[str] = mapped_column(String(300), default="", server_default="")
    width: Mapped[int] = mapped_column(default=0, server_default="0")
    height: Mapped[int] = mapped_column(default=0, server_default="0")
    blur_faces: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())

    review: Mapped[ProductReview] = relationship(back_populates="photos")


class ReviewSync(Base):
    """쇼핑몰 '리뷰 쓸 수 있는 상품' 가져오기 작업 하나. Aside가 목록을 읽기만 하고, 서버가 새 상품만 todo 후기로 만든다.

    (owner_id, active_slot=1) 유일 제약으로 계정마다 끝나지 않은 작업은 하나. status: queued → running → done/failed/cancelled.
    """

    __tablename__ = "review_syncs"
    __table_args__ = (UniqueConstraint("owner_id", "active_slot", name="uq_review_syncs_owner_slot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_review_syncs_owner_id"), nullable=True, index=True
    )
    platform: Mapped[str] = mapped_column(String(20), default="coupang", server_default="coupang")
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    active_slot: Mapped[int | None] = mapped_column(nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    found: Mapped[int] = mapped_column(default=0, server_default="0")  # 목록에서 읽은 상품 수
    added: Mapped[int] = mapped_column(default=0, server_default="0")  # 새로 만든 todo 후기 수
    trigger: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")  # manual | daily
    aside_session: Mapped[str] = mapped_column(String(80), default="", server_default="")
    # claim 후 실행기 인증값. API 응답이나 로그에 포함하지 않는다.
    claim_token: Mapped[str] = mapped_column(String(64), default="", server_default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class ReviewSettings(Base):
    """계정마다 한 줄: 후기에 넣을 내 체형 정보(선택). 무신사 후기 등 사이즈 문항에 쓴다."""

    __tablename__ = "review_settings"
    __table_args__ = (UniqueConstraint("owner_id", name="uq_review_settings_owner_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_review_settings_owner_id"), nullable=True, index=True
    )
    height_cm: Mapped[int | None] = mapped_column(nullable=True)
    weight_kg: Mapped[int | None] = mapped_column(nullable=True)
    usual_size: Mapped[str] = mapped_column(String(200), default="", server_default="")
    auto_sync: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())  # 하루 한 번 자동 가져오기


# 클립(세로 짧은 영상, docs/tasks/clips.md) 상태. *_queued/*ing는 워커 대기열
CLIP_NEW = "new"  # 대본 없음
CLIP_SCRIPT_QUEUED = "script_queued"  # 대본 만들기 대기
CLIP_SCRIPTING = "scripting"  # 워커가 Claude로 대본을 쓰는 중
CLIP_READY = "ready"  # 장면 표 있음(영상 없음, 또는 영상을 만든 뒤 고쳐서 예전 영상)
CLIP_RENDER_QUEUED = "render_queued"  # 영상 만들기 대기
CLIP_RENDERING = "rendering"  # 워커가 ffmpeg로 영상을 만드는 중
CLIP_DONE = "done"  # 지금 장면 표·음악으로 만든 영상 있음
CLIP_FAILED = "failed"  # 첫 대본 만들기 실패(장면 표 없음)
CLIP_STATUSES = (
    CLIP_NEW, CLIP_SCRIPT_QUEUED, CLIP_SCRIPTING, CLIP_READY, CLIP_RENDER_QUEUED, CLIP_RENDERING, CLIP_DONE, CLIP_FAILED,
)
CLIP_WORKING = (CLIP_SCRIPT_QUEUED, CLIP_SCRIPTING, CLIP_RENDER_QUEUED, CLIP_RENDERING)
# 영상 스타일(2026-12-04 사용자 결정). 1단계 영상은 basic, 예전 클립도 basic
CLIP_STYLE_BASIC = "basic"  # 기본: 천천히 확대·이동, 아래쪽 자막 상자
CLIP_STYLE_SHORTS = "shorts"  # 숏폼 자막형: 빠른 컷·펀치인, 크고 굵은 자막이 구절씩, 강조 단어 색
CLIP_STYLE_INFO = "info"  # 정보형: 위 제목 띠 고정, 가운데 사진, 아래 자막, 마지막은 가게 정보 카드
CLIP_STYLE_STORY = "story"  # 해설형(6단계): 인트로 카드 + 해설에 맞춘 짧은 자막 + 가게 정보 아우트로. 화면이 새 클립에 먼저 고른다
CLIP_STYLES = (CLIP_STYLE_BASIC, CLIP_STYLE_SHORTS, CLIP_STYLE_INFO, CLIP_STYLE_STORY)
# 소리(5단계, 2026-12-04 사용자 결정): 클립마다 고른다. 나중에 '해설 음성'이 층으로 더해질 수 있다(render.final_command)
CLIP_SOUND_MUSIC = "music"  # 음악만(음악을 안 골랐으면 무음)
CLIP_SOUND_MIX = "mix"  # 현장 소리 + 음악(음악은 작게)
CLIP_SOUND_LIVE = "live"  # 현장 소리만
CLIP_SOUNDS = (CLIP_SOUND_MUSIC, CLIP_SOUND_MIX, CLIP_SOUND_LIVE)
# 클립에 직접 올린 소재(영상·세로 원본 사진, app/clips/media.py)
MEDIA_VIDEO = "video"
MEDIA_PHOTO = "photo"
MEDIA_QUEUED = "queued"  # 영상: 워커 변환 대기(원본 파일이 source에 있음)
MEDIA_CONVERTING = "converting"  # 워커가 ffmpeg로 바꾸는 중
MEDIA_READY = "ready"  # 장면에 쓸 수 있음(사진은 올리자마자)
MEDIA_FAILED = "failed"  # 변환 실패(원본은 지움. 지우고 다시 올린다)


class ClipMusic(Base):
    """계정별 배경 음악(사용자가 올린 파일만, 앱에 음악을 넣어 두지 않는다). 파일은 업로드 볼륨 clip_music/ 아래."""

    __tablename__ = "clip_music"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_clip_music_owner_id"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")
    filename: Mapped[str] = mapped_column(String(300))  # 업로드 폴더 기준 상대 경로
    original_name: Mapped[str] = mapped_column(String(300), default="")
    size_bytes: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


CLIP_MAKER_SSEOBOM = "sseobom"
CLIP_MAKER_MUSE = "muse"
CLIP_MAKERS = (CLIP_MAKER_SSEOBOM, CLIP_MAKER_MUSE)


class Clip(Base):
    """블로그 글 하나로 만드는 세로 영상(1080×1920 MP4).

    scenes: [{"photo": 사진 번호(글의 [사진N], 1부터), "text": 자막, "seconds": 길이}] 순서대로. 직접 올린 소재를 쓰는 장면은
    "photo" 대신 {"media": clip_media.id, "start": 영상 시작 초}. 첫 장면은 멈추게 하는 한 문장,
    마지막 장면은 가게 이름·지역(+ '자세한 후기는 블로그에서'). 글을 지워도 클립과 영상은 남는다(post_id가 비거나 없는 글을 가리킴).
    """

    __tablename__ = "clips"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_clips_owner_id"), nullable=True, index=True
    )
    post_id: Mapped[int | None] = mapped_column(
        ForeignKey("posts.id", name="fk_clips_post_id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=CLIP_NEW, index=True)
    style: Mapped[str] = mapped_column(String(20), default=CLIP_STYLE_BASIC, server_default=CLIP_STYLE_BASIC)
    # 만들 곳(뮤즈 3단계, docs/tasks/muse-feed.md): sseobom = 써봄 워커가 영상 만들기, muse = 장면표·디자인을 굳혀 뮤즈에게 맡기기
    maker: Mapped[str] = mapped_column(String(10), default=CLIP_MAKER_SSEOBOM, server_default=CLIP_MAKER_SSEOBOM)
    # 정보형 위 제목 띠의 큰 줄(AI가 대본과 함께 만들고 사람이 고친다). 다른 스타일에서는 쓰지 않는다
    headline: Mapped[str] = mapped_column(String(100), default="", server_default="")
    sound: Mapped[str] = mapped_column(String(10), default=CLIP_SOUND_MUSIC, server_default=CLIP_SOUND_MUSIC)
    # 목소리(6단계 추가 4): 사용자가 CapCut·녹음으로 만든 해설 소리를 올리면 워커가 낱말 시간을 찾고, 영상 만들기가
    # 자막 덩어리·장면 전환을 그 시간에 맞춘다(app/clips/voice.py). 클립당 하나
    voice_status: Mapped[str] = mapped_column(String(12), default="", server_default="")  # ''|queued|working|ready|failed
    voice_source: Mapped[str] = mapped_column(String(300), default="", server_default="")  # 올린 원본(처리하면 지움)
    voice_file: Mapped[str] = mapped_column(String(300), default="", server_default="")  # 뽑은 소리(m4a)
    voice_name: Mapped[str] = mapped_column(String(300), default="", server_default="")  # 올린 파일 이름
    voice_seconds: Mapped[float] = mapped_column(default=0.0, server_default="0")
    voice_words: Mapped[list | None] = mapped_column(JSON, nullable=True)  # 인식한 낱말 [[글자, 시작, 끝]](시간만 쓴다)
    voice_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 편집 효과(app/clips/effects.py): 고른 강도 묶음과 바꾼 효과만. 없으면 해설형 '보통', 다른 스타일 '끔'
    effects: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    scenes: Mapped[list[dict]] = mapped_column(JSON, default=list)
    # 대본 기획: 이해·기획안 3개·고른 번호·이유·본 기획 이름(docs/tasks/clips.md '기획'). 예전 클립은 NULL(화면은 기획 칸을 숨김).
    # 'request'는 API가 남기고 워커가 읽는 다시 만들기 요청(고른 기획 또는 피할 목록)
    plan: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)
    caption: Mapped[str] = mapped_column(Text, default="")  # 올릴 때 쓸 설명글
    hashtags: Mapped[list[str]] = mapped_column(JSON, default=list)  # '#' 없이
    music_id: Mapped[int | None] = mapped_column(
        ForeignKey("clip_music.id", name="fk_clips_music_id", ondelete="SET NULL"), nullable=True
    )
    video_path: Mapped[str] = mapped_column(String(300), default="")  # 업로드 폴더 기준. 마지막 영상 하나만 남긴다
    video_seconds: Mapped[float] = mapped_column(default=0.0)
    video_bytes: Mapped[int] = mapped_column(default=0)
    rendered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    # 덮어쓰기 방지(글과 같은 방식). 워커가 상태만 바꿀 때도 바뀐다
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    owner: Mapped[User | None] = relationship()
    post: Mapped[Post | None] = relationship()
    music: Mapped[ClipMusic | None] = relationship()
    # 직접 올린 소재. 클립을 지우면 함께 지운다(파일은 clips/<id>/ 폴더째 API가 지움)
    media: Mapped[list["ClipMedia"]] = relationship(
        back_populates="clip", order_by="ClipMedia.id", cascade="all, delete-orphan", passive_deletes=True,
    )


class ClipMedia(Base):
    """클립에 직접 올린 소재(5단계, docs/tasks/clips.md '직접 찍은 영상'): 휴대폰 영상 또는 세로 원본 사진.

    영상은 워커가 앞 60초까지 1080 폭·H.264·30fps로 바꾸고(HDR은 SDR로, 위치 등 메타데이터는 지움) 원본(source)을 지운다.
    장면은 {"media": 이 id, "start": 시작 초}로 가리킨다. 주인은 클립의 주인이다(owner_id를 따로 두지 않는다).
    """

    __tablename__ = "clip_media"

    id: Mapped[int] = mapped_column(primary_key=True)
    clip_id: Mapped[int] = mapped_column(
        ForeignKey("clips.id", name="fk_clip_media_clip_id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))  # video | photo
    status: Mapped[str] = mapped_column(String(12), default=MEDIA_QUEUED, index=True)
    original_name: Mapped[str] = mapped_column(String(300), default="")
    source: Mapped[str] = mapped_column(String(300), default="")  # 변환 전 원본(업로드 폴더 기준). 변환이 끝나면 비운다
    filename: Mapped[str] = mapped_column(String(300), default="")  # 장면에 쓰는 파일(영상 mp4·사진 jpg)
    thumb: Mapped[str] = mapped_column(String(300), default="")  # 작은 그림(jpg)
    size_bytes: Mapped[int] = mapped_column(default=0)  # 올린 원본 크기
    seconds: Mapped[float] = mapped_column(default=0.0)  # 바꾼 영상 길이(60초까지). 사진은 0
    width: Mapped[int] = mapped_column(default=0)
    height: Mapped[int] = mapped_column(default=0)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    note: Mapped[str] = mapped_column(Text, default="")  # 사용자가 적은 메모(AI는 영상을 못 보므로 이걸로 고른다)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    clip: Mapped[Clip] = relationship(back_populates="media")


# 뮤즈 요청 상태(docs/tasks/muse-feed.md). 한 글에 waiting/taken은 하나만(app/muse.py가 막는다)
MUSE_WAITING = "waiting"  # 뮤즈가 아직 안 가져감(피드에 나온다)
MUSE_TAKEN = "taken"  # 피드로 내보냄
MUSE_DONE = "done"  # 뮤즈가 만든 영상을 받음(2단계, POST /api/muse/results)
MUSE_CANCELLED = "cancelled"
MUSE_OPEN = (MUSE_WAITING, MUSE_TAKEN)
# 숏폼 목소리 먼저(12-23 #122, spec kind=narration)만 쓰는 두 상태: 결과를 받아 검사를 기다림 / 워커가 검사하는 중.
# 검사가 끝나면 done(받아들임·사람 확인)이나 cancelled(낡음). 다른 요청 종류는 예전처럼 taken → done이다
MUSE_RECEIVED = "received"
MUSE_CHECKING = "checking"


class MuseRequest(Base):
    """사용자가 고른 글을 Meta Muse(사용자의 개인 AI 에이전트)가 읽어 가도록 내놓은 요청(docs/tasks/muse-feed.md)."""

    __tablename__ = "muse_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 숏폼 목소리 요청(12-21 #95)은 글이 없다: post_id가 비고 shortform_id가 찬다. 그 밖의 요청은 post_id가 있다
    post_id: Mapped[int | None] = mapped_column(
        ForeignKey("posts.id", name="fk_muse_requests_post_id", ondelete="CASCADE"), nullable=True, index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_muse_requests_owner_id", ondelete="CASCADE"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(12), default=MUSE_WAITING, index=True)
    note: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # 3단계: 클립에서 [뮤즈에게 맡기기]로 만든 요청은 그 클립과 그 순간의 장면표·디자인(spec, app/muse_spec.py)을 굳혀 둔다.
    # 예전 요청(글에서 바로 보낸 것)은 둘 다 비어 있고 피드에도 예전 모양 그대로 나간다
    clip_id: Mapped[int | None] = mapped_column(
        ForeignKey("clips.id", name="fk_muse_requests_clip_id", ondelete="SET NULL"), nullable=True, index=True
    )
    # 숏폼 목소리 입히기(12-21 #95): 숏폼 한 편의 완성 영상에 목소리를 입히는 요청(spec kind=voice). 숏폼을 지우면 함께 지운다
    shortform_id: Mapped[int | None] = mapped_column(
        ForeignKey("shortforms.id", name="fk_muse_requests_shortform_id", ondelete="CASCADE"), nullable=True, index=True
    )
    spec: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")  # 뮤즈가 결과와 함께 알려 준 바꾼 점(최근 것)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    post: Mapped[Post | None] = relationship(back_populates="muse_requests")
    results: Mapped[list["MuseResult"]] = relationship(
        back_populates="request", order_by="MuseResult.variant", cascade="all, delete-orphan"
    )


# 뮤즈 결과: 자막 있음 / 없음(예전) / 목소리 입힌 판(kind=voice 요청) / 숏폼 목소리 먼저의 소리 파일(kind=narration, #122)
MUSE_VARIANTS = ("with_subs", "no_subs", "with_voice", "narration")


class MuseResult(Base):
    """뮤즈가 만들어 돌려준 영상 한 개(요청마다 variant별 하나, docs/tasks/muse-feed.md 2단계).

    파일은 업로드 폴더 기준 muse/<request_id>/<variant>-<무작위>.mp4. 같은 칸을 다시 받으면 행을 바꾸고 옛 파일을 지운다."""

    __tablename__ = "muse_results"
    __table_args__ = (UniqueConstraint("request_id", "variant", name="uq_muse_results_request_variant"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("muse_requests.id", name="fk_muse_results_request_id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_muse_results_owner_id", ondelete="CASCADE"), nullable=True, index=True
    )
    variant: Mapped[str] = mapped_column(String(12))
    filename: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(default=0)
    seconds: Mapped[float] = mapped_column(default=0.0)
    width: Mapped[int] = mapped_column(default=0)
    height: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    request: Mapped[MuseRequest] = relationship(back_populates="results")


class MuseFeedToken(Base):
    """계정당 하나인 뮤즈 피드 열쇠. 원문은 만들 때 한 번만 보여 주고 sha256 hex만 저장한다."""

    __tablename__ = "muse_feed_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", name="fk_muse_feed_tokens_user_id", ondelete="CASCADE"), unique=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MuseStatus(Base):
    """계정당 하나: 뮤즈 상태 주소(GET /api/muse/status/{status_id}, 열쇠 없이 여는 가벼운 확인)와 요청 버전.

    status_id 원문은 만들 때 한 번만 보여 주고 sha256 hex만 저장한다(열쇠와 별개). version은 요청을 새로 보내거나
    다시 보낼 때마다 1 오른다. 계정을 지우면 함께 지운다."""

    __tablename__ = "muse_status"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", name="fk_muse_status_user_id", ondelete="CASCADE"), unique=True
    )
    status_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    version: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)



# ---------- 숏폼(AI가 주제를 내는 세로 영상, docs/tasks/shortform-design.md 3-3·3-4) ----------
# 상태 칸이 대기열이다(클립처럼). *_queued는 워커가 집을 차례, *_working(조사·대본·검증·영상은 -ing)은 워커가 하는 중,
# *_wait·*_review는 사람 차례. 사람 승인 세 곳: ① topic_wait ② script_review ③ final_review.
# 상태 바꾸기 규칙(어디서 어디로 갈 수 있는지, 돈 드는 상태의 승인 ② 조건)은 app/shortform/states.py.
SF_TOPIC_QUEUED = "topic_queued"  # AI가 주제 후보 5개를 낼 차례
SF_TOPIC_WORKING = "topic_working"
SF_TOPIC_WAIT = "topic_wait"  # 사람①: AI 후보에서 고르거나 직접 쓴다(기본 길은 만들 때 바로 [시작])
SF_RESEARCH_QUEUED = "research_queued"  # 조사: 출처 달린 사실 목록
SF_RESEARCHING = "researching"
SF_SCRIPT_QUEUED = "script_queued"  # 대본: 사실 목록 안에서만
SF_SCRIPTING = "scripting"
SF_CHECK_QUEUED = "check_queued"  # 검증: 출처 열어 보기 + 코드 대조 + 다른 모델
SF_CHECKING = "checking"
SF_SCRIPT_REVIEW = "script_review"  # 사람②: 대본·사실 승인(이 뒤부터 돈이 들 수 있다)
SF_ASSETS_QUEUED = "assets_queued"  # 장면 그림을 한 장씩(shortform_assets의 queued가 실제 줄)
SF_ASSETS_WORKING = "assets_working"
SF_VOICE_WAIT = "voice_wait"  # 사람: 그림 훑어보기·바꾸기 + 목소리 고르기 → [영상 만들기]
SF_VOICE_QUEUED = "voice_queued"  # 목소리(올린 파일 처리 또는 AI 음성) + 자막 시간 맞추기
SF_VOICE_WORKING = "voice_working"
SF_RENDER_QUEUED = "render_queued"  # 영상 만들기(ffmpeg)
SF_RENDERING = "rendering"
SF_FINAL_REVIEW = "final_review"  # 사람③: 완성 영상 확인
SF_APPROVED = "approved"  # 내려받기·설명란 복사가 열린다
SF_CANCELLED = "cancelled"  # 그만둠(다시 열지 않는다)
SF_STATUSES = (
    SF_TOPIC_QUEUED, SF_TOPIC_WORKING, SF_TOPIC_WAIT, SF_RESEARCH_QUEUED, SF_RESEARCHING, SF_SCRIPT_QUEUED,
    SF_SCRIPTING, SF_CHECK_QUEUED, SF_CHECKING, SF_SCRIPT_REVIEW, SF_ASSETS_QUEUED, SF_ASSETS_WORKING, SF_VOICE_WAIT,
    SF_VOICE_QUEUED, SF_VOICE_WORKING, SF_RENDER_QUEUED, SF_RENDERING, SF_FINAL_REVIEW, SF_APPROVED, SF_CANCELLED,
)
# 장면 그림·영상 조각(shortform_assets)
SF_ASSET_GEN_IMAGE = "gen_image"  # AI 그림(그림 제공자가 none이면 만들 수 없다)
SF_ASSET_UPLOAD = "upload"  # 사용자가 올린 그림(Gemini 앱 등에서 손으로 만든 것, 12-21 결정)
SF_ASSET_CARD = "card"  # 써봄이 그리는 글자·숫자 카드
# 사용자가 올린 영상 조각(Flow·학생 AI Pro의 Omni Flash 등에서 장면별로 만든 것, 12-21 사용자 결정: 1단계 화면은 생성 영상 중심).
# seconds(길이)가 있어야 쓸 수 있다. 영상 만들기는 clips/render.py의 영상 장면 처리(video_chain)를 다시 쓴다(이슈 #5)
SF_ASSET_UPLOAD_VIDEO = "upload_video"
SF_ASSET_KINDS = (SF_ASSET_UPLOAD_VIDEO, SF_ASSET_UPLOAD, SF_ASSET_CARD, SF_ASSET_GEN_IMAGE)  # 2단계: gen_video, photo(자료 사진)
# 움직이는 인형 장면(이슈 #179): prompt는 장면 설명(블록 장면 JSON), path는 프로그램이 그린 한 장. 대본이 고르는 종류가 아니라 그림 느낌이
# 정하는 것이라 SF_ASSET_KINDS에는 넣지 않는다
SF_ASSET_DOLL = "doll"
SF_ASSET_VIDEO_KINDS = (SF_ASSET_UPLOAD_VIDEO,)
# 사용자가 올리는 것(승인 ② 때 줄을 만들지 않고, 올릴 때 생긴다)
SF_ASSET_USER_KINDS = (SF_ASSET_UPLOAD_VIDEO, SF_ASSET_UPLOAD)
# 속이 드러나는 장면의 두 번째 그림(이슈 #140): 앞 그림(gen_image)과 같은 구도에서 껍데기만 자른 것. 장면에 '붙은 그림'이 아니라 앞 그림에
# 딸린 줄이라 SF_ASSET_KINDS(장면 그림 종류)에는 넣지 않는다. 앞 그림을 바꾸면 버린다
SF_ASSET_GEN_AFTER = "gen_after"
SF_ASSET_QUEUED = "queued"
SF_ASSET_WORKING = "working"
SF_ASSET_DONE = "done"
SF_ASSET_FAILED = "failed"
SF_ASSET_REJECTED = "rejected"  # 사람이 버림(다른 그림으로 바꿈)


# 워커를 기다리는 상태(app/shortform/states.py QUEUED와 같다. states가 이 파일을 불러 여기에 둔다)
SF_QUEUED_STATUSES = (SF_TOPIC_QUEUED, SF_RESEARCH_QUEUED, SF_SCRIPT_QUEUED, SF_CHECK_QUEUED, SF_ASSETS_QUEUED,
                      SF_VOICE_QUEUED, SF_RENDER_QUEUED)


class Shortform(Base):
    """숏폼 영상 한 편(블로그 글과 상관없음). 블로그 클립(clips)과 표·API를 나눈다(설계 3-2).

    JSON 칸의 꼴(설계 3-3): candidates = 주제 후보 [{title, angle, summary, facts}],
    research = {"sources": [...], "claims": [...]}, scenes = [{n, text, claim_ids, visual: {kind, prompt}, seconds}],
    options = 자막 모양·목소리 방식 등(칸을 늘리지 않으려고 JSON). 승인 세 번은 *_approved_at 시각으로 남긴다.
    주제는 분야를 정하지 않는다(12-21 사용자 결정): 기본 길은 사용자가 주제 한 줄을 넣고 [시작](= 승인 ①) → 바로 조사.
    visual.kind는 upload_video(올린 영상 조각, 1단계 중심)·upload(올린 그림)·card(글자 카드)·gen_image(AI 그림, 제공자 필요).
    """

    __tablename__ = "shortforms"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_shortforms_owner_id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=SF_TOPIC_QUEUED, index=True)
    error: Mapped[str] = mapped_column(Text, default="")  # 실패 까닭(사람이 읽는 말). 다음 걸음이 잘 되면 지운다
    seed: Mapped[str] = mapped_column(String(200), default="")  # 사용자가 넣은 주제 한 줄(기본 길) 또는 후보를 받을 방향
    candidates: Mapped[list | None] = mapped_column(JSON, nullable=True)
    topic: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(100), default="")
    angle: Mapped[str] = mapped_column(String(20), default="")  # 제목 유형(분야와 상관없음): myth·fact·why·how (app/ai/shortform.py ANGLES)
    target_seconds: Mapped[int] = mapped_column(default=60)
    research: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    scenes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    options: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    voice_path: Mapped[str] = mapped_column(String(300), default="")  # 업로드 폴더 기준
    voice_seconds: Mapped[float] = mapped_column(default=0.0)
    voice_words: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [[글자, 시작, 끝]] 클립과 같은 꼴
    video_path: Mapped[str] = mapped_column(String(300), default="")
    video_seconds: Mapped[float] = mapped_column(default=0.0)
    description: Mapped[str] = mapped_column(Text, default="")  # 설명란(출처·AI 표시 포함, 이슈 #7)
    topic_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    script_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    final_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_estimate_krw: Mapped[int] = mapped_column(default=0)  # 승인 ② 때 보여 준 예상 값
    cost_usd: Mapped[float] = mapped_column(default=0.0)  # 실제 쓴 값(ai_usage 합계를 같이 올린다)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    # 덮어쓰기 방지(글·클립과 같은 방식). 워커가 상태만 바꿀 때도 바뀐다
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    # 지금 대기 상태가 된 시각 = 워커 줄의 차례(이슈 #154). updated_at은 대기 중에 사람이 고쳐도 바뀌어 따로 둔다
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=_now, nullable=True)

    @validates("status")
    def _stamp_queued(self, _key: str, value: str) -> str:
        """대기 상태에 새로 들어설 때마다 줄 맨 뒤에 선다(같은 상태를 다시 넣으면 그대로)."""
        if value in SF_QUEUED_STATUSES and value != self.status:
            self.queued_at = _now()
        return value

    owner: Mapped[User | None] = relationship()
    assets: Mapped[list["ShortformAsset"]] = relationship(
        back_populates="shortform", order_by="ShortformAsset.id", cascade="all, delete-orphan", passive_deletes=True,
    )


class ShortformAsset(Base):
    """숏폼 장면에 쓰는 그림 또는 영상 조각(한 줄이 곧 대기열). 주인은 숏폼의 주인이다(owner_id를 따로 두지 않는다).

    한 장면에 살아 있는 것(rejected가 아닌 것)은 하나다(그림이든 영상 조각이든). 바꾸면 예전 것은 rejected로 남긴다(비용 기록과 짝을 맞추려고).
    뒤 그림(gen_after)은 앞 그림에 딸린 줄로 따로 하나 더 있을 수 있다(jobs.live_afters).
    """

    __tablename__ = "shortform_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    shortform_id: Mapped[int] = mapped_column(
        ForeignKey("shortforms.id", name="fk_shortform_assets_shortform_id", ondelete="CASCADE"), index=True
    )
    scene_no: Mapped[int] = mapped_column()  # 장면 번호(scenes[].n, 1부터)
    kind: Mapped[str] = mapped_column(String(12))  # upload_video | upload | card | gen_image (SF_ASSET_KINDS) | gen_after
    status: Mapped[str] = mapped_column(String(12), default=SF_ASSET_QUEUED, index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(20), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    prompt: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str] = mapped_column(String(300), default="")  # 업로드 폴더 기준. 글자 카드는 영상 만들 때 그리면 비어 있다
    seconds: Mapped[float] = mapped_column(default=0.0)  # 영상 조각(upload_video)의 길이. 영상 조각은 0이면 쓸 수 없다
    op_id: Mapped[str] = mapped_column(String(200), default="")  # 바깥 서비스 작업 번호(2단계 생성 영상)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    ai_generated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    license: Mapped[str] = mapped_column(String(100), default="")
    attribution: Mapped[str] = mapped_column(String(300), default="")
    source_url: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    shortform: Mapped[Shortform] = relationship(back_populates="assets")


class AiUsage(Base):
    """돈 드는 바깥 AI 호출 기록(그림·음성 등). 월 상한과 화면의 '이번 달 쓴 돈'은 이 표의 합계로 센다(app/shortform/budget.py).

    구독(Codex·Claude Code)으로 돈 없이 부른 것은 적지 않는다. ref_id는 기능별 행 id(숏폼이면 shortforms.id, 외래 키 없음).
    """

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_ai_usage_owner_id"), nullable=True, index=True
    )
    feature: Mapped[str] = mapped_column(String(20), default="shortform")
    ref_id: Mapped[int | None] = mapped_column(nullable=True)
    provider: Mapped[str] = mapped_column(String(20), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    unit: Mapped[str] = mapped_column(String(20), default="")  # image | audio_second | video_second ...
    quantity: Mapped[float] = mapped_column(default=0.0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)

# ---------- 숏폼 움직임(이슈 #128, docs/tasks/shortform-motion.md) ----------
# 장면 한 줄의 차례: plan(워커: Claude가 레시피) → preview_queued → preview_running(노트북 프로그램) → review(워커: Claude가 시험
# 그림을 봄) → (고치면 다시 preview_queued) → final_queued → final_running(노트북) → done. 안 되면 failed(지금의 확대 방식)
MOTION_PLAN = "plan"
MOTION_PREVIEW_QUEUED = "preview_queued"
MOTION_PREVIEW_RUNNING = "preview_running"
MOTION_REVIEW = "review"
MOTION_FINAL_QUEUED = "final_queued"
MOTION_FINAL_RUNNING = "final_running"
MOTION_DONE = "done"
MOTION_FAILED = "failed"
MOTION_OFF = "off"  # 사용자가 [움직임 빼기]
MOTION_QUEUED = (MOTION_PREVIEW_QUEUED, MOTION_FINAL_QUEUED)
MOTION_RUNNING = (MOTION_PREVIEW_RUNNING, MOTION_FINAL_RUNNING)
MOTION_ENDED = (MOTION_DONE, MOTION_FAILED, MOTION_OFF)
MOTION_LEVEL_RECIPE = "recipe"  # Claude가 쓴 레시피 그대로
MOTION_LEVEL_FRONT = "front"  # 뒤 그림(속)이 안 어울려 앞 그림만으로 다시 쓴 레시피
MOTION_LEVEL_CORE = "core"  # 여러 번 고쳐도 어색해 핵심 움직임 하나만 남긴 레시피(이슈 #160)
MOTION_LEVEL_REDRAW = "redraw"  # 그것도 안 돼 그림을 움직임에 맞게 새로 그리기를 기다림(status는 plan)
MOTION_LEVEL_REDRAWN = "redrawn"  # 새로 그린 그림에 핵심 움직임 하나만 넣은 레시피
MOTION_LEVEL_CAMERA = "camera"  # 효과 없이 입체감·카메라만
# 움직이는 인형(이슈 #179, app/shortform/doll.py): 한 줄이 plan(Claude가 장면 설명) → preview(한 장) → final(장면 영상). level은 어디까지 할지.
# recipe는 {"blocks": 장면 설명, "seed": 씨앗값}, best는 걸린 시간, history는 거절된 설명과 까닭
MOTION_LEVEL_DOLL_STILL = "doll-still"  # 그림 단계: 한 장까지만
MOTION_LEVEL_DOLL_DRAFT = "doll-draft"  # 저화질 장면 영상
MOTION_LEVEL_DOLL_HIGH = "doll-high"  # 고화질 장면 영상
MOTION_LEVELS_DOLL = (MOTION_LEVEL_DOLL_STILL, MOTION_LEVEL_DOLL_DRAFT, MOTION_LEVEL_DOLL_HIGH)


class ShortformMotionRun(Base):
    """[영상 만들기] 한 번의 움직임 걸음. 열려 있는(finished_at이 빈) 동안 그 숏폼은 render_queued에 머물고 워커가 렌더를 집지 않는다."""

    __tablename__ = "shortform_motion_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    shortform_id: Mapped[int] = mapped_column(
        ForeignKey("shortforms.id", name="fk_shortform_motion_runs_shortform_id", ondelete="CASCADE"), index=True
    )
    note: Mapped[str] = mapped_column(Text, default="")  # 움직임을 넣지 못한 까닭(프로그램 꺼짐 등, 사람이 읽는 말)
    faults: Mapped[int] = mapped_column(default=0)  # 프로그램 탓 실패 수(그래픽 고장이면 빨리 포기)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class ShortformMotion(Base):
    """장면 하나의 움직임(한 줄이 곧 대기열이고 노트북 프로그램에 주는 일). 그림이 같으면(source_path) 다음 번에 이어 쓴다."""

    __tablename__ = "shortform_motions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("shortform_motion_runs.id", name="fk_shortform_motions_run_id", ondelete="CASCADE"), index=True
    )
    shortform_id: Mapped[int] = mapped_column(
        ForeignKey("shortforms.id", name="fk_shortform_motions_shortform_id", ondelete="CASCADE"), index=True
    )
    scene_no: Mapped[int] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default=MOTION_PLAN, index=True)
    level: Mapped[str] = mapped_column(String(10), default=MOTION_LEVEL_RECIPE)
    source_path: Mapped[str] = mapped_column(String(300), default="")  # 움직일 그림(업로드 폴더 기준, 카드면 배경 그림). 뒤 그림이 있으면 "앞|뒤@내용 표시"
    card: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())  # 글자 카드의 배경(어둡게 해서 준다)
    seconds: Mapped[float] = mapped_column(default=0.0)
    text: Mapped[str] = mapped_column(Text, default="")  # 장면 글(프롬프트용 사본)
    picture: Mapped[str] = mapped_column(Text, default="")  # Claude가 적은 그림 설명(견본을 고를 때 쓴다)
    recipe: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    recipe_hash: Mapped[str] = mapped_column(String(40), default="")
    best: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {recipe, score} 지금까지 가장 나은 것
    history: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [{recipe, problems}] 나빴던 레시피와 까닭
    attempts: Mapped[int] = mapped_column(default=0)  # Claude가 본 시험 그림 수(최대 3)
    asks: Mapped[int] = mapped_column(default=0)  # 이번 차례에 Claude를 부른 횟수(부르기 전에 센다)
    tries: Mapped[int] = mapped_column(default=0)  # 이번 그리기를 프로그램에 준 횟수
    preview_path: Mapped[str] = mapped_column(String(300), default="")
    path: Mapped[str] = mapped_column(String(300), default="")  # 최종 장면 영상
    error: Mapped[str] = mapped_column(Text, default="")
    claim_token: Mapped[str] = mapped_column(String(64), default="", index=True)
    done_token: Mapped[str] = mapped_column(String(64), default="")  # 마지막으로 받은 결과의 표시(같은 결과 두 번은 한 번만)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 맡은 프로그램의 마지막 연락
    preview_seconds: Mapped[float] = mapped_column(default=0.0)  # 시험 그림·최종을 그리는 데 걸린 시간(남은 시간 어림)
    final_seconds: Mapped[float] = mapped_column(default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class ShortformMotionSample(Base):
    """통과한 레시피(good)와 사용자가 뺀 레시피(good=False)의 견본. 다음 편 프롬프트에 비슷한 것 몇 개를 넣는다. 숏폼을 지워도 남는다."""

    __tablename__ = "shortform_motion_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_hash: Mapped[str] = mapped_column(String(40), index=True)
    picture: Mapped[str] = mapped_column(Text, default="")  # Claude가 적은 그림 설명
    effects: Mapped[str] = mapped_column(String(200), default="")
    recipe: Mapped[dict] = mapped_column(JSON)
    good: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MotionAgentConnection(Base):
    """노트북 움직임 프로그램(scripts/motion_agent.py)의 연결 기록 한 줄(id=1). 체험단 연결기와 따로."""

    __tablename__ = "motion_agent_connection"

    id: Mapped[int] = mapped_column(primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)  # 일을 받을 수 있는 상태의 마지막 연락
    waiting_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 메모리가 모자라 쉰다는 마지막 연락
    version: Mapped[str] = mapped_column(String(40), default="")


# ---------- 바깥에 올리기(이슈 #226, docs/tasks/shortform-upload.md) ----------
SOCIAL_YOUTUBE = "youtube"  # 올릴 곳
SOCIAL_INSTAGRAM = "instagram"  # 연결만(이슈 #262, docs/tasks/instagram-upload.md). 올리기는 다음 배정
SOCIAL_CONNECTED = "connected"
SOCIAL_LOST = "lost"  # 연결이 풀림: 사용자가 다시 연결해야 한다
SOCIAL_NONE = "none"  # 연결한 적이 없거나(연결하러 간 동안) 끊은 것

UPLOAD_DRAFT = "draft"  # 올릴 글만 고쳐 둠
UPLOAD_QUEUED = "queued"  # 사용자가 마지막 확인에서 눌렀다
UPLOAD_UPLOADING = "uploading"  # 워커가 보내는 중
UPLOAD_CHECKING = "checking"  # 응답을 못 받아 올라갔는지 확인하는 중(다시 올리지 않는다)
UPLOAD_UNKNOWN = "unknown"  # 끝내 알 수 없음: 사용자가 유튜브를 본다(앱은 다시 올리지 않는다)
UPLOAD_DONE = "done"
UPLOAD_FAILED = "failed"  # 올라간 것이 없다고 확인된 것만 여기로 온다
UPLOAD_ACTIVE = (UPLOAD_QUEUED, UPLOAD_UPLOADING, UPLOAD_CHECKING)
UPLOAD_EDITABLE = (UPLOAD_DRAFT, UPLOAD_FAILED)


class SocialApp(Base):
    """올릴 곳의 앱 값(구글 앱의 Client ID·Client secret, 메타 앱의 앱 ID·앱 시크릿). 앱 전체에 올릴 곳마다 하나, 관리자만 바꾼다."""

    __tablename__ = "social_apps"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(20), unique=True)
    client_id: Mapped[str] = mapped_column(String(300), default="")
    client_secret_enc: Mapped[str] = mapped_column(Text, default="")  # 암호화(app/social/vault.py)
    config_id: Mapped[str] = mapped_column(String(100), default="", server_default="")  # 메타 로그인의 구성 ID(비밀 아님)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class SocialAccount(Base):
    """계정 연결: 사용자마다, 올릴 곳마다 하나. 이름이 _enc로 끝나는 칸은 암호화한 값이다."""

    __tablename__ = "social_accounts"
    __table_args__ = (UniqueConstraint("user_id", "platform", name="uq_social_accounts_user_platform"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", name="fk_social_accounts_user_id", ondelete="CASCADE"))
    platform: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=SOCIAL_NONE)
    channel_id: Mapped[str] = mapped_column(String(100), default="")
    channel_title: Mapped[str] = mapped_column(String(200), default="")
    token_enc: Mapped[str] = mapped_column(Text, default="")
    scopes: Mapped[str] = mapped_column(Text, default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 연결이 살아 있다고 마지막으로 확인한 때
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 연결이 끝나는 날(인스타). 없으면 null
    # 연결하러 간 동안의 표시(한 번만 쓰고 지운다). state는 해시만 둔다
    state_hash: Mapped[str] = mapped_column(String(64), default="")
    verifier_enc: Mapped[str] = mapped_column(Text, default="")
    state_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ShortformUpload(Base):
    """숏폼 한 편을 한 곳에 올린 기록(편마다, 올릴 곳마다 하나: 같은 편이 두 번 올라가지 않게)."""

    __tablename__ = "shortform_uploads"
    __table_args__ = (UniqueConstraint("shortform_id", "platform", name="uq_shortform_uploads_shortform_platform"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    shortform_id: Mapped[int] = mapped_column(
        ForeignKey("shortforms.id", name="fk_shortform_uploads_shortform_id", ondelete="CASCADE")
    )
    platform: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=UPLOAD_DRAFT, index=True)
    version: Mapped[int] = mapped_column(default=1)  # 올릴 글을 고칠 때마다 1씩(다른 탭이 먼저 고쳤는지)
    title: Mapped[str] = mapped_column(Text, default="")  # 한도를 넘긴 글도 잃지 않게 그대로 둔다(올릴 때 막는다)
    description: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(Text, default="")  # 적은 그대로
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())  # AI로 만든 영상 표시
    # 누른 순간에 굳힌 것: 이 영상을 이 채널에만 올린다
    video_path: Mapped[str] = mapped_column(String(300), default="")
    video_size: Mapped[int] = mapped_column(default=0)
    channel_id: Mapped[str] = mapped_column(String(100), default="")
    channel_title: Mapped[str] = mapped_column(String(200), default="")
    session_enc: Mapped[str] = mapped_column(Text, default="")  # 이어 올리기 주소(암호화). 끝나면 지운다
    sent_bytes: Mapped[int] = mapped_column(default=0)
    final_sent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())  # 마지막 조각을 보냈다(보내기 직전에 적는다)
    remote_id: Mapped[str] = mapped_column(String(100), default="")
    url: Mapped[str] = mapped_column(String(300), default="")
    visibility: Mapped[str] = mapped_column(String(20), default="")  # 올린 뒤 유튜브에서 읽은 공개 상태(비면 아직 모름)
    error: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(String(20), default="")  # 실패 뒤 할 일: reconnect | retry
    checks: Mapped[int] = mapped_column(default=0)
    checking_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    beat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 마지막으로 조각을 보낸 때
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


OWNED_MODELS = (
    Post, StyleSample, ReferenceStyle, Collection, InstaBrand, Trial, TrialSettings, TrialPick, TrialExecution,
    TrialCheck, TrialSeen, ProductReview, ReviewSettings, ReviewSync, ClipMusic, Clip, MuseRequest,
    MuseResult, Shortform, AiUsage,
)
