"""인스타 카드뉴스 API: 모음, 카드 만들기, 브랜드 설정, 홈의 카드뉴스 카드(docs/tasks/insta-cards.md)."""
import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app import insta_brand, models
from app.auth import current_user
from app.cards import STYLES as CARD_STYLES
from app.cards import CardDeck, CardError, CardStore, render_cards, short_area
from app.cover import CoverFontError
from app.db import get_session
from app.images import FaceBlurError, display_path
from app.routes_common import (
    CANCELLED_MESSAGE,
    COVER_RANDOM,
    _RENDER_LOCK,
    _check_not_stale,
    _require_status,
    _scope_filter,
    _upload_root,
    _write_atomic,
    logger,
    settings,
)
from app.schemas import (
    CardRenderIn,
    CollectionCreate,
    CollectionOut,
    CollectionRegenerateIn,
    CollectionUpdate,
    HomeStat,
    HomeSummary,
    HomeTodo,
    InstaBrandIn,
    InstaBrandOut,
)
from app.schemas import MAX_MENU_PHOTOS


router = APIRouter(prefix="/api")


# ---- 인스타 카드뉴스 모음 (docs/tasks/insta-cards.md) ----

COLLECTIONS_DIR = "collections"  # 업로드 폴더 아래 collections/{id}/card-{index}.jpg


def _collection_dir(collection_id: int) -> Path:
    return _upload_root() / COLLECTIONS_DIR / str(collection_id)


def _card_count(collection_id: int) -> int:
    """마지막으로 만든 카드 수. 만들 때 남는 옛 파일을 지우므로 card-*.jpg 개수와 같다."""
    folder = _collection_dir(collection_id)
    return sum(1 for _ in folder.glob("card-*.jpg")) if folder.is_dir() else 0


def _collection_query():
    return select(models.Collection).options(
        selectinload(models.Collection.items)
        .selectinload(models.CollectionItem.post)
        .selectinload(models.Post.photos)
    )


def _get_collection(collection_id: int, session: Session, user: models.User, *, lock: bool = False,
                    write: bool = True) -> models.Collection:
    """모음을 읽는다. lock=True면 커밋까지 행을 잠근다(_get_post와 같은 이유). 다른 사람 것은 보기(write=False)만."""
    collection = session.get(models.Collection, collection_id, with_for_update=lock)
    if collection is None:
        raise HTTPException(404, "모음을 찾을 수 없습니다")
    if write and collection.owner_id != user.id:
        raise HTTPException(403, "다른 사람 카드뉴스는 볼 수만 있어요")
    return collection


@dataclass(frozen=True)
class _StorePick:
    """가게 카드 한 장에 그릴 것을 고른 결과(값만, 파일은 건드리지 않는다)."""

    post_id: int
    name: str
    area: str
    photo: models.Photo | None  # 메인 사진. 고른 사진이 없거나 지워졌으면 그 글의 첫 사진
    extra: list[models.Photo]  # 메뉴 사진(고른 순서, 최대 MAX_MENU_PHOTOS장)
    line: str
    menu: str
    labels: list[str]  # 메뉴 이름표(_menu_labels)


def _store_picks(collection: models.Collection) -> list[_StorePick]:
    """가게마다 카드에 그릴 이름·동네·메인 사진·메뉴 사진·문구·이름표를 고른다.

    카드 서명(_cards_signature)과 카드 입력(_card_deck)이 같이 쓴다. 한쪽만 다르게 고르면 '예전 카드' 판정이 틀린다.
    목록을 불러올 때마다 불리므로 여기서는 사진 파일을 열거나 얼굴 가리기 파일을 만들지 않는다(_card_photo는 _card_deck만).
    항목·글·사진이 읽혀 있어야 한다(_collection_query).
    """
    card_items = {
        item.get("post_id"): item for item in (collection.cards or {}).get("items") or [] if isinstance(item, dict)
    }
    picks = []
    for item in collection.items:
        post = item.post
        by_id = {p.id: p for p in post.photos}
        extra = [by_id[pid] for pid in (item.extra_photo_ids or []) if pid in by_id][:MAX_MENU_PHOTOS]
        card_item = card_items.get(post.id) or {}
        picks.append(_StorePick(
            post_id=post.id,
            name=_post_name(post),
            area=short_area(post.store_address),
            photo=by_id.get(item.photo_id) or (post.photos[0] if post.photos else None),
            extra=extra,
            line=str(card_item.get("line") or ""),
            menu=str(card_item.get("menu") or ""),
            labels=_menu_labels(card_item, extra),
        ))
    return picks


def _cards_signature(collection: models.Collection) -> str:
    """카드에 그리는 내용의 서명(BACKLOG C1). 표지·마무리 문구, 가게 순서, 가게 이름·동네, 메인·메뉴 사진,
    가게 한 줄·추천 메뉴·이름표, 회차, 스타일. 캡션·해시태그는 카드에 그리지 않으므로 넣지 않는다.
    항목·글·사진이 읽혀 있어야 한다(_collection_query)."""
    cards = collection.cards or {}
    cover = cards.get("cover") or {}
    items = [
        {
            "post": pick.post_id,
            "name": pick.name,
            "area": pick.area,
            # 별점은 2026-12-14에 없앴다. 별 없이 만든 카드의 서명이 바뀌지 않게 0으로 남긴다
            # (별을 그렸던 카드는 서명이 달라져 '예전 카드'로 보인다: 다시 만들면 별이 빠진다)
            "rating": 0,
            "photo": pick.photo.id if pick.photo else None,
            "blur": [bool(p.blur_faces) for p in ([pick.photo] if pick.photo else []) + pick.extra],
            "extra": [p.id for p in pick.extra],
            "line": pick.line,
            "menu": pick.menu,
            "labels": pick.labels,
        }
        for pick in _store_picks(collection)
    ]
    payload = {
        "style": collection.card_style or "",
        "title": str(cover.get("title") or collection.title or ""),
        "kicker": str(cover.get("kicker") or ""),
        "subtitle": str(cover.get("subtitle") or ""),
        "outro": cards.get("outro") or {},
        "issue": collection.issue,
        "items": items,
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cards_state(collection: models.Collection) -> tuple[int, bool, bool]:
    """(카드 장수, 예전 카드인지, 서명 있음). 서명 없이 예전에 만든 카드는 파일 수로 세고 예전인지 판단하지 않는다."""
    if collection.cards_signature:
        return collection.cards_count, _cards_signature(collection) != collection.cards_signature, True
    return _card_count(collection.id), False, False


def _collection_out(session: Session, collection_id: int, user: models.User) -> CollectionOut:
    session.expire_all()  # 커밋 뒤 항목, 글, 사진을 새로 읽는다
    collection = session.scalars(_collection_query().where(models.Collection.id == collection_id)).one()
    return CollectionOut.from_model(collection, _cards_state(collection), user.id)


def _post_name(post: models.Post) -> str:
    return (post.store_name or "").strip() or (post.place or "").strip()


def _collection_log(collection_id: int, stage: str) -> dict:
    return {"job_id": f"collection-{collection_id}", "stage": stage}


@router.post("/collections", status_code=201, response_model=CollectionOut)
def create_collection(data: CollectionCreate, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> CollectionOut:
    """글 여러 개(1~8개, 이 순서대로)를 묶어 모음을 만들고 문구 생성을 대기열에 넣는다."""
    if len(set(data.post_ids)) != len(data.post_ids):
        raise HTTPException(422, "같은 글을 두 번 넣을 수 없습니다")
    posts = {
        post.id: post
        for post in session.scalars(
            select(models.Post).options(selectinload(models.Post.photos)).where(models.Post.id.in_(data.post_ids))
        )
    }
    for post_id in data.post_ids:
        post = posts.get(post_id)
        if post is None:
            raise HTTPException(422, f"{post_id}번 글을 찾을 수 없습니다. 목록을 새로고침해 주세요")
        if post.owner_id != user.id:
            raise HTTPException(403, f"{post_id}번 글은 다른 사람 글이라 카드뉴스에 넣을 수 없어요")
        if not post.photos:
            raise HTTPException(400, f"{post_id}번 글에 사진이 없어 카드를 만들 수 없습니다")
        if not _post_name(post):
            raise HTTPException(400, f"{post_id}번 글에 가게 이름이나 장소가 없어요. 글에서 먼저 적어 주세요")
    # 회차: 브랜드 행을 잠그고 받아 가므로 동시에 만들어도 번호가 겹치지 않는다(모음 생성과 같은 트랜잭션)
    issue = insta_brand.take_issue(session, user.id)
    collection = models.Collection(owner_id=user.id, title=data.title, status=models.QUEUED, issue=issue)
    collection.items = [
        models.CollectionItem(post_id=post_id, position=position)
        for position, post_id in enumerate(data.post_ids, start=1)
    ]
    session.add(collection)
    session.commit()
    logger.info("collection created", extra=_collection_log(collection.id, "upload"))
    return _collection_out(session, collection.id, user)


@router.get("/collections", response_model=list[CollectionOut])
def list_collections(
    scope: Literal["all", "mine", "others"] = "mine",
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> list[CollectionOut]:
    """카드뉴스 목록. scope=mine(기본) 내 것, all 모두, others 다른 사람 것(남의 것은 보기만)."""
    query = (
        _collection_query().options(selectinload(models.Collection.owner))
        .where(_scope_filter(models.Collection, scope, user)).order_by(models.Collection.id.desc())
    )
    return [CollectionOut.from_model(c, _cards_state(c), user.id) for c in session.scalars(query)]


HOME_CARDS_TODO_LIMIT = 5
HOME_STALE_DAYS = 14


def _collection_name(collection: models.Collection) -> str:
    return (collection.title or "").strip() or f"카드뉴스 {collection.id}번"


@router.get("/home/cards", response_model=HomeSummary)
def home_cards(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> HomeSummary:
    """홈 '카드뉴스' 요약(docs/tasks/home.md). 로그인한 사용자 자기 것만.

    stats: 완성(draft) · 올림 완료(published) · 쓰는 중(queued/generating), 누르면 그 탭을 연 목록.
    todos: 실패(priority 15, 다시 만들기)가 먼저, 완성됐는데 아직 안 올렸고 14일 안에 손댄 것(priority 25), 각각 최근 것부터, 합쳐 최대 5개.
    """
    rows = session.execute(
        select(models.Collection.status, func.count())
        .where(models.Collection.owner_id == user.id).group_by(models.Collection.status)
    ).all()
    counts = {status: count for status, count in rows}
    stats = [
        HomeStat(key="done", label="완성", value=counts.get(models.DRAFT, 0), href="/collections?tab=done"),
        HomeStat(key="published", label="올림 완료", value=counts.get(models.PUBLISHED, 0),
                 href="/collections?tab=published"),
        HomeStat(key="working", label="쓰는 중",
                 value=counts.get(models.QUEUED, 0) + counts.get(models.GENERATING, 0), href="/collections?tab=working"),
    ]
    todos: list[HomeTodo] = []
    stale_before = datetime.now(timezone.utc) - timedelta(days=HOME_STALE_DAYS)
    for status in (models.FAILED, models.DRAFT):
        query = (
            select(models.Collection)
            .where(models.Collection.owner_id == user.id, models.Collection.status == status,
                   # 실패는 그대로, 올리기는 14일 넘게 손대지 않았으면 뺀다
                   *([models.Collection.updated_at >= stale_before] if status == models.DRAFT else []))
            .order_by(models.Collection.updated_at.desc(), models.Collection.id.desc())
            .limit(HOME_CARDS_TODO_LIMIT - len(todos))
        )
        for collection in session.scalars(query):
            name = _collection_name(collection)
            if status == models.FAILED:
                error = (collection.error or "").strip()
                detail = error.splitlines()[0][:60] if error else "카드 문구를 만들지 못했어요"
                todos.append(HomeTodo(key=f"collection-{collection.id}", title=f"{name} 다시 만들기", detail=detail,
                                      href=f"/collections/{collection.id}", action="다시 만들기", priority=15))
            else:
                todos.append(HomeTodo(key=f"collection-{collection.id}", title=f"{name} 인스타에 올리기",
                                      detail="카드뉴스가 완성됐어요", href=f"/collections/{collection.id}",
                                      action="올리러 가기", priority=25))
    return HomeSummary(stats=stats, todos=todos, updated_at=datetime.now(timezone.utc))


@router.get("/collections/{collection_id}", response_model=CollectionOut)
def get_collection(collection_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> CollectionOut:
    _get_collection(collection_id, session, user, write=False)
    return _collection_out(session, collection_id, user)


@router.patch("/collections/{collection_id}", response_model=CollectionOut)
def update_collection(
    collection_id: int, changes: CollectionUpdate, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> CollectionOut:
    """주제, 카드 문구, 캡션, 해시태그, 가게 순서와 카드 사진을 고친다(초안에서만)."""
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.DRAFT)
    _check_not_stale(collection, changes.base_updated_at)
    items = {item.post_id: item for item in collection.items}

    if changes.items is not None:
        new_ids = [item.post_id for item in changes.items]
        if len(set(new_ids)) != len(new_ids) or set(new_ids) != set(items):
            raise HTTPException(422, "가게 순서에는 모음에 든 글을 빠짐없이 한 번씩 넣어 주세요")
        extras: dict[int, list[int]] = {}
        for change in changes.items:
            post = items[change.post_id].post
            photo_ids = [photo.id for photo in post.photos]
            if change.photo_id is not None and change.photo_id not in photo_ids:
                raise HTTPException(422, f"{change.post_id}번 글의 사진만 고를 수 있습니다")
            main = change.photo_id if change.photo_id is not None else (photo_ids[0] if photo_ids else None)
            if change.extra_photo_ids is None:
                # 보내지 않으면 그대로 두되, 지워진 사진과 새 메인 사진은 뺀다
                kept = items[change.post_id].extra_photo_ids or []
                extras[change.post_id] = [pid for pid in kept if pid in photo_ids and pid != main]
                continue
            extra = change.extra_photo_ids
            if len(extra) > MAX_MENU_PHOTOS:
                raise HTTPException(422, f"메뉴 사진은 가게마다 {MAX_MENU_PHOTOS}장까지 고를 수 있습니다")
            if len(set(extra)) != len(extra):
                raise HTTPException(422, "같은 메뉴 사진을 두 번 고를 수 없습니다")
            if not set(extra) <= set(photo_ids):
                raise HTTPException(422, f"{change.post_id}번 글의 사진만 고를 수 있습니다")
            if main in extra:
                raise HTTPException(422, "카드 메인 사진은 메뉴 사진으로 다시 고를 수 없습니다")
            extras[change.post_id] = list(extra)
        for position, change in enumerate(changes.items, start=1):
            items[change.post_id].position = position
            items[change.post_id].photo_id = change.photo_id
            items[change.post_id].extra_photo_ids = extras[change.post_id]
    if changes.cards is not None:
        card_ids = [card.post_id for card in changes.cards.items]
        if len(set(card_ids)) != len(card_ids) or not set(card_ids) <= set(items):
            raise HTTPException(422, "카드 문구에는 모음에 든 글만 한 번씩 넣어 주세요")
        # menu_labels를 보내지 않은 항목에는 키를 남기지 않는다(렌더링 때 사진별 메모를 쓴다)
        collection.cards = changes.cards.model_dump(exclude_none=True)
    if "issue" in changes.model_fields_set:
        collection.issue = changes.issue
    if changes.title is not None:
        collection.title = changes.title
    if changes.caption is not None:
        collection.caption = changes.caption
    if changes.hashtags is not None:
        collection.hashtags = changes.hashtags
    collection.error = ""
    # 항목(순서, 사진)만 바뀌어도 모음의 updated_at이 바뀌어야 덮어쓰기 방지가 동작한다
    collection.updated_at = datetime.now(timezone.utc)
    session.commit()
    return _collection_out(session, collection_id, user)


@router.post("/collections/{collection_id}/regenerate", response_model=CollectionOut)
def regenerate_collection(
    collection_id: int, request: CollectionRegenerateIn | None = None, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> CollectionOut:
    """카드 문구와 캡션을 다시 만든다(초안이나 실패에서). 기존 문구는 워커가 덮어쓴다."""
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.DRAFT, models.FAILED)
    _check_not_stale(collection, request.base_updated_at if request else None)
    if not collection.items:
        raise HTTPException(409, "모음에 남은 글이 없습니다. 새 모음을 만들어 주세요")
    collection.status = models.QUEUED
    collection.error = ""
    session.commit()
    logger.info("collection queued", extra=_collection_log(collection_id, "regenerate"))
    return _collection_out(session, collection_id, user)


@router.post("/collections/{collection_id}/cancel", response_model=CollectionOut)
def cancel_collection(collection_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> CollectionOut:
    """대기 중이거나 작성 중인 모음의 작성을 취소한다. 문구가 이미 있으면 초안으로, 없으면 실패로 둔다.

    워커가 이미 쓰고 있어도 상태는 바로 바꾼다(글 취소와 같은 규칙).
    """
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.QUEUED, models.GENERATING)
    collection.status = models.DRAFT if collection.cards else models.FAILED
    collection.error = CANCELLED_MESSAGE
    session.commit()
    logger.info("collection cancelled", extra=_collection_log(collection_id, "cancel"))
    return _collection_out(session, collection_id, user)


def _blank_cards(collection: models.Collection) -> dict:
    """AI 없이 직접 쓸 빈 문구. 표지 제목은 모음 주제, 가게마다 한 줄·추천 메뉴는 비움, 마무리 카드는 켬."""
    return {
        "cover": {"kicker": "", "title": collection.title or "", "subtitle": ""},
        "items": [{"post_id": item.post_id, "line": "", "menu": ""} for item in collection.items],
        "outro": {"line": "", "show": True},
    }


@router.post("/collections/{collection_id}/manual", response_model=CollectionOut)
def write_collection_manually(
    collection_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> CollectionOut:
    """AI 없이 직접 쓰기(BACKLOG C3, docs/tasks/login-state.md). Codex가 풀렸거나 문구 만들기가 실패해
    대기·작성 중·실패에 머문 모음을 초안으로 바꾼다. 문구가 이미 있으면(다시 만들기 대기) 그대로, 없으면 빈 문구.
    빈 캡션에도 브랜드 고정 해시태그·끝 문구는 붙인다. 작성 중이던 AI 결과는 워커가 상태를 보고 버린다."""
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.QUEUED, models.GENERATING, models.FAILED)
    if not collection.items:
        raise HTTPException(409, "모음에 남은 글이 없습니다. 새 모음을 만들어 주세요")
    if not collection.cards:
        collection.cards = _blank_cards(collection)
        collection.caption, collection.hashtags = insta_brand.apply_brand(
            "", [], insta_brand.get_brand(session, collection.owner_id)
        )
    collection.status = models.DRAFT
    collection.error = ""
    session.commit()
    logger.info("collection written manually", extra=_collection_log(collection_id, "manual"))
    return _collection_out(session, collection_id, user)


NO_CARDS_MESSAGE = "카드를 먼저 만들어 주세요"
STALE_CARDS_MESSAGE = "카드를 만든 뒤 내용이 바뀌었어요. 카드를 다시 만들어 주세요"


@router.post("/collections/{collection_id}/publish", response_model=CollectionOut)
def publish_collection(collection_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> CollectionOut:
    """인스타에 올린 뒤 사용자가 올림 완료로 표시한다. 지금 내용으로 만든 카드가 있는 초안에서만. 이후에는 고치지 못한다."""
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.DRAFT)
    collection = session.scalars(_collection_query().where(models.Collection.id == collection_id)).one()
    count, stale, _ = _cards_state(collection)
    if count == 0:
        raise HTTPException(409, NO_CARDS_MESSAGE)
    if stale:
        raise HTTPException(409, STALE_CARDS_MESSAGE)
    collection.status = models.PUBLISHED
    session.commit()
    logger.info("collection published", extra=_collection_log(collection_id, "publish"))
    return _collection_out(session, collection_id, user)


@router.post("/collections/{collection_id}/unpublish", response_model=CollectionOut)
def unpublish_collection(collection_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> CollectionOut:
    """올림 완료 표시를 취소하고 초안으로 되돌린다(잘못 눌렀을 때, 고쳐서 다시 올릴 때)."""
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.PUBLISHED)
    collection.status = models.DRAFT
    session.commit()
    logger.info("collection unpublished", extra=_collection_log(collection_id, "publish"))
    return _collection_out(session, collection_id, user)


@router.delete("/collections/{collection_id}", status_code=204)
def delete_collection(collection_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    """모음과 카드 이미지를 지운다. 묶인 글은 그대로 둔다. 작성 중이면 먼저 취소해야 한다."""
    collection = _get_collection(collection_id, session, user, lock=True)
    _require_status(collection, models.QUEUED, models.DRAFT, models.FAILED, models.PUBLISHED)
    session.delete(collection)
    session.commit()
    shutil.rmtree(_collection_dir(collection_id), ignore_errors=True)


@router.get("/cards/styles")
def card_styles() -> list[dict]:
    """카드뉴스 스타일 목록. 맨 앞은 랜덤."""
    return [{"id": COVER_RANDOM, "label": "랜덤"}] + [
        {"id": style_id, "label": label} for style_id, label in CARD_STYLES.items()
    ]


def _hex_rgb(value: str) -> tuple[int, int, int] | None:
    value = (value or "").strip().lstrip("#")
    if len(value) != 6:
        return None
    try:
        return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))
    except ValueError:
        return None


def _menu_labels(card_item: dict, extra_photos: list[models.Photo]) -> list[str]:
    """메뉴 이름표. cards 항목의 menu_labels가 있으면 그것, 없으면 메뉴 사진의 사진별 메모
    (빈 메모도 ""로 자리를 지켜 순서를 맞춘다), 메모가 다 비었으면 빈 목록(렌더러가 추천 메뉴를 나눠 씀)."""
    labels = card_item.get("menu_labels")
    if isinstance(labels, list):
        return [str(label or "") for label in labels][:MAX_MENU_PHOTOS]
    notes = [(photo.note or "").strip() for photo in extra_photos]
    return notes if any(notes) else []


def _card_photo(photo: models.Photo) -> Path:
    """카드에 쓸 사진 파일. 얼굴 모자이크가 켜져 있으면 모자이크 파일(images.display_path).

    원본이 없으면 예전처럼 없는 경로를 그대로 넘긴다(렌더러가 처리). 찾은 얼굴 수는 부르는 쪽 커밋에 함께 저장된다.
    """
    if not (_upload_root() / photo.filename).is_file():
        return _upload_root() / photo.filename
    try:
        return display_path(photo, _upload_root())
    except FaceBlurError as exc:
        logger.exception("face blur failed", extra={"job_id": photo.post_id, "stage": "blur"})
        raise HTTPException(500, str(exc)) from exc


def _card_deck(collection: models.Collection, brand: dict | None = None) -> CardDeck:
    """모음을 렌더러 입력으로 바꾼다. 가게 이름, 동네는 글에 사용자가 적은 값에서 가져온다.

    brand(insta_brand.get_brand)의 handle, accent와 모음의 회차(issue)도 넣는다.
    """
    brand = brand or insta_brand.default_brand()
    stores = [
        CardStore(
            photo=_card_photo(pick.photo) if pick.photo else None,
            name=pick.name,
            area=pick.area,
            post_id=pick.post_id,
            extra_photos=[_card_photo(p) for p in pick.extra],
            menu_labels=pick.labels,
        )
        for pick in _store_picks(collection)
    ]
    deck = CardDeck.from_cards(collection.cards or {}, stores, fallback_title=collection.title)
    deck.handle = brand.get("handle") or ""
    deck.issue = str(collection.issue) if collection.issue else ""
    deck.accent = _hex_rgb(brand.get("accent") or "")
    return deck


@router.post("/collections/{collection_id}/render")
def render_collection_cards(
    collection_id: int, body: CardRenderIn | None = None, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> dict:
    """카드 이미지(표지, 가게마다 1장, 마무리)를 만들어 collections/{id}/card-{index}.jpg로 저장한다(초안에서만)."""
    body = body or CardRenderIn()
    collection = _get_collection(collection_id, session, user)
    _require_status(collection, models.DRAFT)
    collection = session.scalars(_collection_query().where(models.Collection.id == collection_id)).one()
    brand = insta_brand.get_brand(session, user.id)
    # 스타일을 보내지 않으면 브랜드 기본 스타일(그 스타일이 없어졌으면 랜덤). "random"이면 랜덤
    style = body.style or brand["default_style"]
    if style != COVER_RANDOM and style not in CARD_STYLES and not body.style:
        style = COVER_RANDOM
    context = _collection_log(collection_id, "cards")
    logger.info("카드 생성 시작", extra=context)
    try:
        with _RENDER_LOCK:
            cards, used_style = render_cards(
                _card_deck(collection, brand), style=style, previous_style=body.previous_style, seed=body.seed,
                font_path=settings.cover_font_path,
            )
    except CoverFontError as exc:
        logger.warning("카드 글꼴 설정 오류", extra=context)
        raise HTTPException(503, str(exc)) from exc
    except CardError as exc:
        logger.warning("카드 생성 불가", extra=context)
        raise HTTPException(422, str(exc)) from exc

    folder = _collection_dir(collection_id)
    folder.mkdir(parents=True, exist_ok=True)
    keep = {f"card-{index}.jpg" for index in range(len(cards))}
    for old in folder.glob("card-*.jpg"):
        if old.name not in keep:
            old.unlink(missing_ok=True)
    result = []
    for index, (kind, data) in enumerate(cards):
        path = folder / f"card-{index}.jpg"
        _write_atomic(path, data)
        result.append({
            "index": index,
            "kind": kind,
            "url": f"/api/collections/{collection_id}/cards/{index}?v={path.stat().st_mtime_ns}",
        })
    # 만든 때의 내용으로 서명·장수를 남긴다(BACKLOG C1·C2). 카드 만들기는 수정이 아니므로 updated_at은 그대로 둔다
    # (다른 기기의 저장이 덮어쓰기 방지 409에 걸리지 않게). ORM 대입은 onupdate가 updated_at을 바꾸므로 직접 갱신한다.
    collection.card_style = used_style
    signature = _cards_signature(collection)
    session.expire(collection, ["card_style"])
    session.execute(
        update(models.Collection)
        .where(models.Collection.id == collection_id)
        .values(
            card_style=used_style,
            cards_signature=signature,
            cards_rendered_at=datetime.now(timezone.utc),
            cards_count=len(cards),
            updated_at=models.Collection.updated_at,
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()
    logger.info("카드 생성 완료", extra=context)
    return {"cards": result, "style": used_style, "style_label": CARD_STYLES.get(used_style, used_style)}


@router.get("/collections/{collection_id}/cards/{index}")
def get_card(collection_id: int, index: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    _get_collection(collection_id, session, user, write=False)
    path = _collection_dir(collection_id) / f"card-{index}.jpg"
    if index < 0 or not path.is_file():
        raise HTTPException(404, "카드 이미지가 없습니다. 먼저 카드를 만들어 주세요.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


# ---- 인스타 브랜드 설정 (docs/tasks/insta-cards.md 2차) ----


@router.get("/insta/brand", response_model=InstaBrandOut)
def get_insta_brand(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> InstaBrandOut:
    """브랜드 설정(계정 이름, 포인트 색, 기본 카드 스타일, 다음 회차, 고정 해시태그, 캡션 끝 문구). 없으면 기본값."""
    return InstaBrandOut(**insta_brand.get_brand(session, user.id))


@router.put("/insta/brand", response_model=InstaBrandOut)
def put_insta_brand(data: InstaBrandIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> InstaBrandOut:
    """브랜드 설정 전체를 저장한다(부분 수정 아님)."""
    saved = insta_brand.save_brand(session, user.id, data.model_dump())
    session.commit()
    logger.info("insta brand saved", extra={"job_id": "insta-brand", "stage": "settings"})
    return InstaBrandOut(**saved)
