from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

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
DECOR_STYLES = (STYLE_NAVER, STYLE_PLAIN)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default=QUEUED, index=True)

    # 사용자가 입력한 메모
    place: Mapped[str] = mapped_column(String(200), default="")
    impression: Mapped[str] = mapped_column(Text, default="")
    highlights: Mapped[str] = mapped_column(Text, default="")
    direction: Mapped[str] = mapped_column(Text, default="")
    decor_style: Mapped[str] = mapped_column(String(20), default=STYLE_NAVER)

    # 가게 정보(선택). 본문의 [가게정보] 자리에 정보 상자로 들어간다. AI가 지어내지 않도록 사용자가 적은 값만 쓴다
    store_name: Mapped[str] = mapped_column(String(200), default="")
    store_address: Mapped[str] = mapped_column(String(300), default="")
    store_phone: Mapped[str] = mapped_column(String(50), default="")
    store_hours: Mapped[str] = mapped_column(Text, default="")

    # AI가 만들고 사용자가 고치는 결과
    title: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)

    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    photos: Mapped[list["Photo"]] = relationship(
        back_populates="post", order_by="Photo.position", cascade="all, delete-orphan"
    )


class StyleSample(Base):
    """사용자가 직접 쓴 글. 초안을 쓸 때 말투를 따라 하도록 지시문에 넣는다."""

    __tablename__ = "style_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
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

    post: Mapped[Post] = relationship(back_populates="photos")
