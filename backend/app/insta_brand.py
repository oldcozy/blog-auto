"""인스타 카드 브랜드 설정(insta_brand, 계정마다 한 줄) 읽기·쓰기와 회차 배정.

행이 없으면 기본값으로 본다. 워커는 get_brand(모음 주인)로 고정 해시태그와 캡션 끝 문구를 읽는다.
"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models

FIELDS = ("handle", "accent", "default_style", "next_issue", "fixed_hashtags", "caption_footer")


def default_brand() -> dict:
    return {
        "handle": "",
        "accent": models.DEFAULT_ACCENT,
        "default_style": models.DEFAULT_CARD_STYLE,
        "next_issue": 1,
        "fixed_hashtags": [],
        "caption_footer": "",
    }


def _as_dict(row: models.InstaBrand) -> dict:
    return {
        "handle": row.handle or "",
        "accent": row.accent or models.DEFAULT_ACCENT,
        "default_style": row.default_style or models.DEFAULT_CARD_STYLE,
        "next_issue": row.next_issue or 1,
        "fixed_hashtags": list(row.fixed_hashtags or []),
        "caption_footer": row.caption_footer or "",
    }


def _row(session: Session, owner_id: int | None, *, lock: bool = False) -> models.InstaBrand | None:
    query = select(models.InstaBrand).where(models.InstaBrand.owner_id == owner_id)
    if lock:
        query = query.with_for_update()
    return session.scalars(query.execution_options(populate_existing=lock)).first()


def get_brand(session: Session, owner_id: int | None) -> dict:
    """그 계정의 브랜드 설정 dict(FIELDS). 행이 없으면(또는 주인 없음) 기본값. 잠그지 않는다."""
    row = _row(session, owner_id) if owner_id is not None else None
    return _as_dict(row) if row is not None else default_brand()


def _locked_row(session: Session, owner_id: int) -> models.InstaBrand:
    """그 계정의 브랜드 행을 잠가 읽는다(Postgres FOR UPDATE). 없으면 기본값으로 만든다.

    둘이 동시에 처음 만들려 하면 한쪽은 owner_id 유일 제약에 걸리므로 저장점으로 되돌리고 다시 읽는다.
    """
    row = _row(session, owner_id, lock=True)
    if row is not None:
        return row
    try:
        with session.begin_nested():
            session.add(models.InstaBrand(owner_id=owner_id, **default_brand()))
    except IntegrityError:
        pass
    row = _row(session, owner_id, lock=True)
    assert row is not None
    return row


def save_brand(session: Session, owner_id: int, values: dict) -> dict:
    """전체 덮어쓰기(값 검증은 schemas.InstaBrandIn이 한다). 커밋은 부르는 쪽이."""
    row = _locked_row(session, owner_id)
    for key in FIELDS:
        setattr(row, key, values[key])
    session.flush()
    return _as_dict(row)


def take_issue(session: Session, owner_id: int) -> int:
    """다음 회차를 받아 가고 next_issue를 1 올린다. 행을 잠가 동시에 만들어도 번호가 겹치지 않는다.

    부르는 쪽의 트랜잭션에서 모음 생성과 함께 커밋한다.
    """
    row = _locked_row(session, owner_id)
    issue = row.next_issue or 1
    row.next_issue = issue + 1
    session.flush()
    return issue


BRAND_HASHTAGS_MAX = 30  # 인스타 해시태그 한도
CAPTION_LIMIT = 2200  # 인스타 캡션 한도


def apply_brand(caption: str, hashtags: list[str], brand: dict) -> tuple[str, list[str]]:
    """브랜드 고정 해시태그를 AI 해시태그 앞에 합치고(중복 제거, 30개 이내),
    캡션 끝 고정 문구가 있으면 빈 줄 하나 두고 붙인다(넘치면 AI 캡션 쪽을 줄인다)."""
    tags: list[str] = []
    for tag in list(brand.get("fixed_hashtags") or []) + list(hashtags or []):
        tag = "".join(str(tag).split()).lstrip("#")
        if tag and tag not in tags:
            tags.append(tag)
    caption = (caption or "").strip()
    footer = (brand.get("caption_footer") or "").strip()
    if footer:
        room = max(0, CAPTION_LIMIT - len(footer) - 2)
        caption = f"{caption[:room].rstrip()}\n\n{footer}" if caption else footer
    return caption, tags[:BRAND_HASHTAGS_MAX]
