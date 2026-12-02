import hashlib
import json
import logging
import shutil
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import delete, func, select, true, update
from sqlalchemy.orm import Session, selectinload
from pydantic import BaseModel, Field

from app import insta_brand, models, references, worker_state
from app.ai import codex_login
from app.auth import admin_user, current_user
from app.cards import STYLES as CARD_STYLES
from app.cards import CardDeck, CardError, CardStore, render_cards, short_area
from app.config import get_settings
from app.cover import STYLE_GROUPS as COVER_STYLE_GROUPS
from app.cover import STYLES as COVER_STYLES
from app.cover import ANCHORS as COVER_ANCHORS
from app.cover import MOVES as COVER_MOVES
from app.cover import CoverError, CoverFontError, render_cover
from app.db import check_db, get_session
from app.images import FaceBlurError, InvalidImage, display_path, ensure_blurred, make_blurred, process_image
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
    MemoUpdate,
    PhotoOut,
    PhotoUpdate,
    PostOut,
    PostUpdate,
    ProofreadApplyIn,
    ProofreadOut,
    ReferenceIn,
    ReferenceOut,
    RestoreIn,
    RevisionIn,
    StyleSampleIn,
    StyleSampleOut,
    VersionOut,
    VersionSummary,
)
from app.schemas import MAX_MENU_PHOTOS

MAX_PHOTOS = 20
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PHOTO_NOTE_CHARS = 300
MAX_EXTRA_REQUEST_CHARS = 1000
MAX_STYLE_SAMPLES = 5
MIN_STYLE_SAMPLE_CHARS = 100

settings = get_settings()
logger = logging.getLogger("app")
router = APIRouter(prefix="/api")


def _upload_root() -> Path:
    return Path(settings.upload_dir)


OTHERS_READ_ONLY = "다른 사람 글은 볼 수만 있어요"


def _get_post(post_id: int, session: Session, user: models.User, *, lock: bool = False,
              write: bool = True) -> models.Post:
    """글을 읽는다. lock=True면 커밋까지 행을 잠가(Postgres) 워커가 그사이 대기 글을 집어가지 못하게 한다.

    다른 사람 글은 보기(write=False)만 된다. 바꾸려 하면 403.
    """
    post = session.get(models.Post, post_id, with_for_update=lock)
    if post is None:
        raise HTTPException(404, "글을 찾을 수 없습니다")
    if write and post.owner_id != user.id:
        raise HTTPException(403, OTHERS_READ_ONLY)
    post.can_edit = post.owner_id == user.id  # PostOut.can_edit
    return post


def _scope_filter(model, scope: str, user: models.User):
    """목록 나누기: all = 모두(다른 사람 것은 보기만), mine = 내 것, others = 다른 사람 것(주인 없는 옛 행 포함)."""
    if scope == "all":
        return true()
    if scope == "others":
        return (model.owner_id != user.id) | model.owner_id.is_(None)
    return model.owner_id == user.id


STATUS_LABELS = {
    models.QUEUED: "대기 중",
    models.GENERATING: "작성 중",
    models.DRAFT: "초안",
    models.FAILED: "실패",
    models.APPROVED: "승인됨",
    models.PUBLISHED: "올림 완료",
}

CANCELLED_MESSAGE = "작성을 취소했습니다"


def _require_status(post: models.Post, *allowed: str) -> None:
    if post.status not in allowed:
        label = STATUS_LABELS.get(post.status, post.status)
        raise HTTPException(409, f"지금 상태({label})에서는 할 수 없는 작업입니다")


STALE_MESSAGE = "다른 곳에서 먼저 고쳤어요. 새로 불러온 뒤 다시 해 주세요"
# 브라우저(JS Date)를 거치며 마이크로초가 밀리초로 잘려도 같은 값으로 본다
_STALE_TOLERANCE = timedelta(milliseconds=1)


def _as_utc(value: datetime) -> datetime:
    # SQLite는 시간대 정보를 버리므로 시간대 없는 값은 UTC로 간주한다(schemas._as_utc_iso와 같은 규칙)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _check_not_stale(post: models.Post, base_updated_at: str | None) -> None:
    """덮어쓰기 방지. 화면이 불러온 뒤 글이 바뀌었으면 409. 값이 없으면 검사하지 않는다(하위 호환).

    문자열이 아니라 시각으로 비교해 시간대 표기(Z, +00:00, +09:00), 마이크로초 자릿수 차이로 오탐하지 않는다.
    """
    if base_updated_at is None or not base_updated_at.strip():
        return
    try:
        base = datetime.fromisoformat(base_updated_at.strip())
    except ValueError:
        raise HTTPException(422, "base_updated_at 형식이 올바르지 않습니다")
    if abs(_as_utc(base) - _as_utc(post.updated_at)) >= _STALE_TOLERANCE:
        raise HTTPException(409, STALE_MESSAGE)


MAX_VERSIONS = 20  # 글당 남기는 버전 수
VERSION_DIRECT_EDIT = "직접 수정 전"
VERSION_REGENERATE = "다시 쓰기 전"
VERSION_REVISE = "수정 요청 전"
VERSION_RESTORE = "되돌리기 전"


def _content(title: str, body: str, tags) -> tuple[str, str, list[str]]:
    return title or "", body or "", list(tags or [])


def _record_version(session: Session, post: models.Post, reason: str) -> None:
    """지금 제목, 본문, 태그를 버전으로 남긴다.

    본문이 없으면(초안 전) 남기지 않는다. 직전 버전과 같으면 남기지 않는다. 글당 최근 MAX_VERSIONS개만 둔다.
    """
    if not post.body:
        return
    current = _content(post.title, post.body, post.tags)
    latest = session.scalars(
        select(models.PostVersion)
        .where(models.PostVersion.post_id == post.id)
        .order_by(models.PostVersion.id.desc())
        .limit(1)
    ).first()
    if latest is not None and _content(latest.title, latest.body, latest.tags) == current:
        return
    title, body, tags = current
    session.add(models.PostVersion(post_id=post.id, title=title, body=body, tags=tags, reason=reason))
    session.flush()
    old_ids = session.scalars(
        select(models.PostVersion.id)
        .where(models.PostVersion.post_id == post.id)
        .order_by(models.PostVersion.id.desc())
        .offset(MAX_VERSIONS)
    ).all()
    if old_ids:
        session.execute(delete(models.PostVersion).where(models.PostVersion.id.in_(old_ids)))


@router.get("/status")
def status(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """화면에 보여줄 연결 상태와 워커 상태."""
    try:
        check_db()
        db = "ok"
    except Exception:
        logger.exception("db check failed")
        db = "error"
    worker = {"alive": False, "state": "unknown", "message": "", "post_id": None, "last_seen_at": None}
    if db == "ok":  # DB가 내려가 있으면 연결 대기를 한 번 더 하지 않는다
        try:
            worker = worker_state.read(session)
        except Exception:
            logger.exception("worker state read failed")
    return {"backend": "ok", "db": db, "ai_provider": settings.ai_provider, "worker": worker}


class CodexLoginAction(BaseModel):
    action: Literal["start", "cancel"] = "start"


@router.get("/codex/login")
def codex_login_state(user: models.User = Depends(admin_user)) -> dict:
    """앱 화면에서 Codex 다시 로그인(기기 코드) 진행 상태. 관리자만. 코드·주소는 기다리는 중일 때만 준다."""
    return codex_login.view()


@router.post("/codex/login")
def codex_login_request(body: CodexLoginAction, user: models.User = Depends(admin_user)) -> dict:
    """관리자가 [Codex 다시 로그인]을 누름(start) 또는 취소(cancel). 워커가 몇 초 안에 실행한다."""
    codex_login.request(body.action, user.id)
    return codex_login.view()


@router.post("/posts", status_code=201, response_model=PostOut)
def create_post(
    photos: list[UploadFile] = File(...),
    place: str = Form("", max_length=200),
    impression: str = Form(""),
    highlights: str = Form(""),
    direction: str = Form(""),
    notes: list[str] | None = Form(None),
    decor_style: str = Form(models.STYLE_NAVER),
    extra_request: str = Form("", max_length=MAX_EXTRA_REQUEST_CHARS),
    blur_faces: list[str] | None = Form(None),
    store_name: str = Form("", max_length=200),
    store_address: str = Form("", max_length=300),
    store_phone: str = Form("", max_length=50),
    store_hours: str = Form("", max_length=500),
    store_transit: str = Form("", max_length=300),
    store_parking: str = Form("", max_length=300),
    rating_taste: int = Form(0, ge=0, le=5),
    rating_value: int = Form(0, ge=0, le=5),
    rating_mood: int = Form(0, ge=0, le=5),
    rating_access: int = Form(0, ge=0, le=5),
    trial_id: str | None = Form(None, max_length=20),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> models.Post:
    """사진과 메모를 받아 글을 만들고 초안 생성을 대기열에 넣는다.

    notes는 사진별 한 줄 메모로, photos와 같은 순서·같은 개수로 보낸다. 빠지면 전부 빈 메모로 본다.
    blur_faces는 사진별 얼굴 모자이크 여부("0"/"1")로, notes와 같은 방식이다. 빠지면 전부 끔.
    """
    if not models.is_valid_decor_style(decor_style):
        raise HTTPException(422, models.DECOR_STYLE_ERROR)
    if len(photos) > MAX_PHOTOS:
        raise HTTPException(400, f"사진은 한 번에 {MAX_PHOTOS}장까지 올릴 수 있습니다")
    if notes is None:
        notes = [""] * len(photos)
    if len(notes) != len(photos):
        raise HTTPException(422, f"사진별 메모 개수({len(notes)})가 사진 수({len(photos)})와 다릅니다")
    notes = [note.strip() for note in notes]
    if any(len(note) > MAX_PHOTO_NOTE_CHARS for note in notes):
        raise HTTPException(422, f"사진별 메모는 {MAX_PHOTO_NOTE_CHARS}자까지 쓸 수 있습니다")
    if blur_faces is None:
        blur_faces = ["0"] * len(photos)
    if len(blur_faces) != len(photos):
        raise HTTPException(422, f"얼굴 모자이크 개수({len(blur_faces)})가 사진 수({len(photos)})와 다릅니다")
    if any(flag.strip() not in ("0", "1") for flag in blur_faces):
        raise HTTPException(422, "얼굴 모자이크는 사진마다 0 또는 1로 보내 주세요")
    blur_flags = [flag.strip() == "1" for flag in blur_faces]
    # 체험단과 연결(docs/tasks/trials-after.md): 내 체험단만. 없거나 남의 것이면 404
    trial = None
    if trial_id is not None and trial_id.strip():
        if not trial_id.strip().isdigit():
            raise HTTPException(422, "체험단 번호가 올바르지 않습니다")
        trial = session.get(models.Trial, int(trial_id.strip()), with_for_update=True)
        if trial is None or trial.owner_id != user.id:
            raise HTTPException(404, "체험단을 찾지 못했어요")

    post = models.Post(
        owner_id=user.id,
        status=models.QUEUED,
        place=place.strip(),
        impression=impression.strip(),
        highlights=highlights.strip(),
        direction=direction.strip(),
        decor_style=decor_style,
        extra_request=extra_request.strip(),
        store_name=store_name.strip(),
        store_address=store_address.strip(),
        store_phone=store_phone.strip(),
        store_hours=store_hours.strip(),
        store_transit=store_transit.strip(),
        store_parking=store_parking.strip(),
        rating_taste=rating_taste,
        rating_value=rating_value,
        rating_mood=rating_mood,
        rating_access=rating_access,
    )
    session.add(post)
    session.flush()  # id 확보
    if trial is not None:
        trial.post_id = post.id

    post_dir = _upload_root() / str(post.id)
    try:
        for position, (upload, note, blur) in enumerate(zip(photos, notes, blur_flags), start=1):
            data = upload.file.read(MAX_PHOTO_BYTES + 1)
            if len(data) > MAX_PHOTO_BYTES:
                raise HTTPException(413, f"{upload.filename}: 사진 한 장은 25MB까지 올릴 수 있습니다")
            relative = f"{post.id}/{position}.jpg"
            try:
                width, height = process_image(data, _upload_root() / relative, settings.max_image_px)
            except InvalidImage:
                raise HTTPException(400, f"{upload.filename}: 이미지 파일이 아니거나 열 수 없습니다")
            post.photos.append(
                models.Photo(
                    position=position,
                    filename=relative,
                    original_name=(upload.filename or "")[:300],  # photos.original_name 길이
                    width=width,
                    height=height,
                    note=note,
                    blur_faces=blur,
                )
            )
            if blur:
                try:
                    ensure_blurred(post.photos[-1], _upload_root())
                except FaceBlurError as exc:
                    logger.exception("face blur failed", extra={"job_id": post.id, "stage": "upload"})
                    raise HTTPException(500, f"{upload.filename}: {exc}") from exc
        session.commit()
    except Exception:
        session.rollback()
        shutil.rmtree(post_dir, ignore_errors=True)
        raise

    logger.info("post created", extra={"job_id": post.id, "stage": "upload"})
    return post


@router.get("/posts", response_model=list[PostOut])
def list_posts(
    scope: Literal["all", "mine", "others"] = "mine",
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> list[models.Post]:
    """글 목록. scope=mine(기본) 내 글, all 모든 글, others 다른 사람 글(남의 글은 보기만, 응답의 owner·can_edit 참고)."""
    # 사진·작성자를 글마다 따로 불러오지 않도록 한 번에 읽는다(N+1 방지)
    query = (
        select(models.Post)
        .options(selectinload(models.Post.photos), selectinload(models.Post.owner))
        .where(_scope_filter(models.Post, scope, user))
        .order_by(models.Post.id.desc())
    )
    posts = list(session.scalars(query))
    for post in posts:
        post.can_edit = post.owner_id == user.id
    return posts


HOME_DRAFT_TODOS = 3  # 홈 '오늘 할 일'에 올릴 초안 확인 줄 수(최근 것부터)
HOME_PUBLISHED_DAYS = 7


def _home_post_name(post: models.Post) -> str:
    return (post.store_name or post.place or post.title or "제목 없는 글").strip()


def _aware(value: datetime) -> datetime:
    # SQLite는 시간대 없는 값으로 돌려준다(저장은 UTC)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@router.get("/home/blog", response_model=HomeSummary)
def home_blog(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> HomeSummary:
    """홈 '한눈에 보기'의 블로그 카드(docs/tasks/home.md). 로그인한 사용자 자기 글만 센다."""
    rows = session.execute(
        select(models.Post.id, models.Post.status, models.Post.updated_at,
               models.Post.store_name, models.Post.place, models.Post.title)
        .where(models.Post.owner_id == user.id)
        .order_by(models.Post.updated_at.desc(), models.Post.id.desc())
    ).all()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=HOME_PUBLISHED_DAYS)

    def count(*statuses: str) -> int:
        return sum(1 for row in rows if row.status in statuses)

    # 올린 날짜 칸이 따로 없어, 올림 완료 글의 마지막 변경 시각(올림 표시 시각)으로 센다
    published_week = sum(
        1 for row in rows if row.status == models.PUBLISHED and _aware(row.updated_at) >= since
    )
    stats = [
        HomeStat(key="drafts", label="확인할 초안", value=count(models.DRAFT), href="/blog?tab=todo&scope=mine"),
        HomeStat(key="approved", label="올릴 글", value=count(models.APPROVED), href="/blog?tab=todo&scope=mine"),
        HomeStat(key="published_week", label="이번 주 올림", value=published_week,
                 href="/blog?tab=published&scope=mine"),
        HomeStat(key="working", label="쓰는 중", value=count(models.QUEUED, models.GENERATING),
                 href="/blog?tab=working&scope=mine"),
    ]

    todos = [
        HomeTodo(key=f"post-{row.id}", title=f"{_home_post_name(row)} 다시 쓰기", detail="초안을 만들지 못했어요",
                 href=f"/posts/{row.id}", action="다시 쓰기", priority=15)
        for row in rows if row.status == models.FAILED
    ]
    drafts = [row for row in rows if row.status == models.DRAFT][:HOME_DRAFT_TODOS]
    todos += [
        HomeTodo(key=f"post-{row.id}", title=f"{_home_post_name(row)} 초안 확인", detail="초안이 다 됐어요",
                 href=f"/posts/{row.id}", action="확인하기", priority=20)
        for row in drafts
    ]
    todos.sort(key=lambda todo: todo.priority)  # 같은 우선순위 안에서는 최근 것부터(정렬 안정)
    return HomeSummary(stats=stats, todos=todos[:5], updated_at=now)


@router.get("/posts/{post_id}", response_model=PostOut)
def get_post(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    return _get_post(post_id, session, user, write=False)


@router.patch("/posts/{post_id}", response_model=PostOut)
def update_post(post_id: int, changes: PostUpdate, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """초안의 제목, 본문, 태그(와 기타 추가 요청)를 고친다. 저장하면 남아 있던 오류 문구(error)도 비운다."""
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT, models.APPROVED)
    _check_not_stale(post, changes.base_updated_at)
    updates = {
        field: value
        for field, value in changes.model_dump(exclude_unset=True, exclude={"base_updated_at"}).items()
        if value is not None
    }
    if "extra_request" in updates:
        updates["extra_request"] = updates["extra_request"].strip()
    before = _content(post.title, post.body, post.tags)
    after = _content(updates.get("title", post.title), updates.get("body", post.body), updates.get("tags", post.tags))
    if after != before:
        _record_version(session, post, VERSION_DIRECT_EDIT)
    for field, value in updates.items():
        setattr(post, field, value)
    post.error = ""
    session.commit()
    return post


@router.post("/posts/{post_id}/regenerate", response_model=PostOut)
def regenerate(post_id: int, memo: MemoUpdate | None = None, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """메모를 (선택적으로) 고친 뒤 초안을 다시 만든다. 기존 초안은 덮어쓴다."""
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT, models.FAILED)
    if memo:
        _check_not_stale(post, memo.base_updated_at)
        for field, value in memo.model_dump(exclude_unset=True, exclude={"base_updated_at"}).items():
            if value is not None:
                setattr(post, field, value.strip() if isinstance(value, str) else value)
    _record_version(session, post, VERSION_REGENERATE)
    _snapshot(post)
    post.revision_instruction = ""
    post.revision_target = ""
    post.status = models.QUEUED
    post.error = ""
    session.commit()
    return post


def _snapshot(post: models.Post) -> None:
    """되돌리기용으로 지금 제목, 본문, 태그를 보관한다. 본문이 없으면(초안 전) 보관하지 않는다."""
    if post.body:
        post.prev_title, post.prev_body, post.prev_tags = post.title, post.body, list(post.tags or [])


@router.post("/posts/{post_id}/revise", response_model=PostOut)
def revise(post_id: int, request: RevisionIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """수정 요청을 대기열에 넣는다. target이 있으면 본문의 그 부분만 고친다."""
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT)
    _check_not_stale(post, request.base_updated_at)
    if request.target.strip() and request.target.strip() not in post.body:
        raise HTTPException(409, "고칠 부분을 본문에서 찾을 수 없습니다. 화면을 새로고침한 뒤 다시 골라 주세요")
    _record_version(session, post, VERSION_REVISE)
    _snapshot(post)
    post.revision_instruction = request.instruction
    post.revision_target = request.target.strip()
    post.status = models.QUEUED
    post.error = ""
    session.commit()
    logger.info("revision queued", extra={"job_id": post.id, "stage": "revise"})
    return post


@router.post("/posts/{post_id}/undo", response_model=PostOut)
def undo(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """바로 앞 버전으로 되돌린다. 한 번 더 누르면 되돌리기 전으로 돌아간다(서로 바꾼다)."""
    post = _get_post(post_id, session, user)
    _require_status(post, models.DRAFT)
    if not post.prev_body:
        raise HTTPException(409, "되돌릴 이전 버전이 없습니다")
    post.title, post.prev_title = post.prev_title, post.title
    post.body, post.prev_body = post.prev_body, post.body
    post.tags, post.prev_tags = list(post.prev_tags or []), list(post.tags or [])
    session.commit()
    return post


def _get_version(post_id: int, version_id: int, session: Session) -> models.PostVersion:
    version = session.get(models.PostVersion, version_id)
    if version is None or version.post_id != post_id:
        raise HTTPException(404, "이전 버전을 찾을 수 없습니다")
    return version


@router.get("/posts/{post_id}/versions", response_model=list[VersionSummary])
def list_versions(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[models.PostVersion]:
    """이전 버전 목록(최신순)."""
    _get_post(post_id, session, user, write=False)
    query = (
        select(models.PostVersion)
        .where(models.PostVersion.post_id == post_id)
        .order_by(models.PostVersion.id.desc())
    )
    return list(session.scalars(query))


@router.get("/posts/{post_id}/versions/{version_id}", response_model=VersionOut)
def get_version(post_id: int, version_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.PostVersion:
    _get_post(post_id, session, user, write=False)
    return _get_version(post_id, version_id, session)


@router.post("/posts/{post_id}/versions/{version_id}/restore", response_model=PostOut)
def restore_version(
    post_id: int, version_id: int, request: RestoreIn | None = None, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> models.Post:
    """이전 버전의 제목, 본문, 태그로 되돌린다. 지금 내용은 '되돌리기 전' 버전으로 남긴다."""
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT)
    _check_not_stale(post, request.base_updated_at if request else None)
    version = _get_version(post_id, version_id, session)
    # 버전 수 제한으로 이 버전이 지워질 수 있으므로 내용을 먼저 꺼내 둔다
    title, body, tags = _content(version.title, version.body, version.tags)
    _record_version(session, post, VERSION_RESTORE)
    _snapshot(post)  # 바로 앞 버전 되돌리기(undo)로도 돌아갈 수 있게
    post.title, post.body, post.tags = title, body, tags
    post.error = ""
    session.commit()
    logger.info("version restored", extra={"job_id": post.id, "stage": "restore"})
    return post


@router.post("/posts/{post_id}/approve", response_model=PostOut)
def approve(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    post = _get_post(post_id, session, user)
    _require_status(post, models.DRAFT)
    post.status = models.APPROVED
    session.commit()
    logger.info("post approved", extra={"job_id": post.id, "stage": "approve"})
    return post


@router.post("/posts/{post_id}/unapprove", response_model=PostOut)
def unapprove(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """승인을 취소하고 초안 상태로 되돌린다."""
    post = _get_post(post_id, session, user)
    _require_status(post, models.APPROVED)
    post.status = models.DRAFT
    session.commit()
    return post


@router.post("/posts/{post_id}/published", response_model=PostOut)
def mark_published(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """네이버에 올린 뒤 사용자가 발행 완료로 표시한다."""
    post = _get_post(post_id, session, user)
    _require_status(post, models.APPROVED)
    post.status = models.PUBLISHED
    # 연결된 체험단은 글 씀(posted)으로
    session.execute(
        update(models.Trial)
        .where(models.Trial.post_id == post.id, models.Trial.owner_id == post.owner_id,
               models.Trial.status != models.TRIAL_POSTED)
        .values(status=models.TRIAL_POSTED)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    logger.info("post published", extra={"job_id": post.id, "stage": "publish"})
    return post


@router.post("/posts/{post_id}/unpublish", response_model=PostOut)
def unpublish(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """올림 완료 표시를 취소하고 승인 상태로 되돌린다(잘못 눌렀을 때, 다시 복사해 올릴 때)."""
    post = _get_post(post_id, session, user)
    _require_status(post, models.PUBLISHED)
    post.status = models.APPROVED
    session.commit()
    logger.info("post unpublished", extra={"job_id": post.id, "stage": "publish"})
    return post


@router.post("/posts/{post_id}/cancel", response_model=PostOut)
def cancel(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """대기 중이거나 작성 중인 글의 작성을 취소한다.

    이미 초안이 있으면(수정 요청, 다시 쓰기) 그 초안으로 돌아가고, 없으면 실패로 둔다.
    워커가 이미 쓰고 있어도 상태는 바로 바꾼다. 워커는 끝난 뒤 상태가 바뀐 것을 보고 결과를 버린다.
    """
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.QUEUED, models.GENERATING)
    post.status = models.DRAFT if post.body.strip() else models.FAILED
    post.error = CANCELLED_MESSAGE
    post.revision_instruction = ""
    post.revision_target = ""
    # 요청 때 보관한 이전 버전이 지금과 같으면 되돌려도 바뀌는 게 없으므로 비운다(can_undo false)
    if (post.prev_title, post.prev_body, list(post.prev_tags or [])) == (post.title, post.body, list(post.tags or [])):
        post.prev_title, post.prev_body, post.prev_tags = "", "", []
    session.commit()
    logger.info("generation cancelled", extra={"job_id": post.id, "stage": "cancel"})
    return post


@router.delete("/posts/{post_id}", status_code=204)
def delete_post(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    """글과 사진을 지운다. 작성 중인 글은 먼저 작성을 취소해야 한다.

    대기 중인 글은 지울 수 있다. 행을 잠근 채 상태를 확인하므로 워커가 그사이 집어가지 못한다.
    """
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.QUEUED, models.DRAFT, models.FAILED, models.APPROVED, models.PUBLISHED)
    # 연결된 체험단에서 글을 뗀다(SQLite는 외래 키 SET NULL을 강제하지 않는다)
    session.execute(
        update(models.Trial).where(models.Trial.post_id == post.id).values(post_id=None)
        .execution_options(synchronize_session=False)
    )
    session.delete(post)
    session.commit()
    shutil.rmtree(_upload_root() / str(post_id), ignore_errors=True)


# ---------- 맞춤법·표현 검토(docs/tasks/proofread.md) ----------

VERSION_PROOFREAD = "검토 반영 전"


def _latest_proofread(session: Session, post_id: int) -> models.PostProofread | None:
    return session.scalars(
        select(models.PostProofread)
        .where(models.PostProofread.post_id == post_id)
        .order_by(models.PostProofread.id.desc())
        .limit(1)
    ).first()


@router.get("/posts/{post_id}/proofread", response_model=ProofreadOut | None)
def get_proofread(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    """이 글의 마지막 검토(없으면 null). 글 주인만."""
    post = _get_post(post_id, session, user)
    return _latest_proofread(session, post.id)


@router.post("/posts/{post_id}/proofread", response_model=ProofreadOut)
def start_proofread(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.PostProofread:
    """지금 저장된 제목·본문으로 검토를 맡긴다. 이미 대기·검토 중이면 그것을 돌려준다. 예전 검토 결과는 지운다."""
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT, models.APPROVED)
    if not post.body.strip():
        raise HTTPException(409, "검토할 본문이 없어요")
    latest = _latest_proofread(session, post.id)
    if latest is not None and latest.status in (models.PROOF_QUEUED, models.PROOF_RUNNING):
        return latest
    session.execute(delete(models.PostProofread).where(models.PostProofread.post_id == post.id))
    job = models.PostProofread(post_id=post.id, title=post.title, body=post.body, suggestions=[])
    session.add(job)
    session.commit()
    return job


@router.post("/posts/{post_id}/proofread/apply", response_model=PostOut)
def apply_proofread(post_id: int, request: ProofreadApplyIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.Post:
    """고른 제안만 글에 넣는다. 원래 문구를 지금 글에서 찾지 못한 제안(그사이 고쳤거나 이미 반영)은 건너뛴다.
    반영 전 글은 버전 기록에 남고, [되돌리기]로도 돌아갈 수 있다."""
    from app.ai.proofread import apply_suggestions

    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT, models.APPROVED)
    _check_not_stale(post, request.base_updated_at)
    job = _latest_proofread(session, post.id)
    if job is None or job.status != models.PROOF_DONE:
        raise HTTPException(409, "반영할 검토 결과가 없어요. 다시 검토해 주세요")
    wanted = set(request.ids)
    chosen = [s for s in job.suggestions if s.get("id") in wanted and not s.get("applied")]
    title, title_ids = apply_suggestions(post.title, [(s["id"], s["original"], s["suggestion"]) for s in chosen if s["field"] == "title"])
    body, body_ids = apply_suggestions(post.body, [(s["id"], s["original"], s["suggestion"]) for s in chosen if s["field"] == "body"])
    applied = set(title_ids) | set(body_ids)
    if not applied:
        raise HTTPException(409, "고른 제안의 문구를 글에서 찾지 못했어요. 그사이 글이 바뀌었으면 다시 검토해 주세요")
    _record_version(session, post, VERSION_PROOFREAD)
    _snapshot(post)  # [되돌리기]가 그 앞 AI 수정 전이 아니라 검토 반영 전 글로 가게
    post.title = title[:300]
    post.body = body
    post.error = ""
    # JSON 칸은 새 목록으로 바꿔야 변경이 저장된다
    job.suggestions = [{**s, "applied": True} if s.get("id") in applied else s for s in job.suggestions]
    session.commit()
    return post


@router.get("/style-samples", response_model=list[StyleSampleOut])
def list_style_samples(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[models.StyleSample]:
    return list(session.scalars(
        select(models.StyleSample).where(models.StyleSample.owner_id == user.id).order_by(models.StyleSample.id)
    ))


@router.post("/style-samples", status_code=201, response_model=StyleSampleOut)
def create_style_sample(sample: StyleSampleIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.StyleSample:
    """사용자가 직접 쓴 글을 문체 샘플로 저장한다. 이후 만드는 초안부터 반영된다."""
    if len(sample.body) < MIN_STYLE_SAMPLE_CHARS:
        raise HTTPException(400, f"말투를 알 수 있도록 {MIN_STYLE_SAMPLE_CHARS}자 이상 넣어 주세요")
    count = len(session.scalars(select(models.StyleSample.id).where(models.StyleSample.owner_id == user.id)).all())
    if count >= MAX_STYLE_SAMPLES:
        raise HTTPException(400, f"문체 샘플은 {MAX_STYLE_SAMPLES}편까지 저장할 수 있습니다. 하나를 지운 뒤 추가하세요")
    row = models.StyleSample(owner_id=user.id, title=sample.title, body=sample.body)
    session.add(row)
    session.commit()
    return row


@router.delete("/style-samples/{sample_id}", status_code=204)
def delete_style_sample(sample_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    row = session.get(models.StyleSample, sample_id)
    if row is None or row.owner_id != user.id:
        raise HTTPException(404, "문체 샘플을 찾을 수 없습니다")
    session.delete(row)
    session.commit()


MAX_REFERENCES = 10


@router.get("/references", response_model=list[ReferenceOut])
def list_references(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[models.ReferenceStyle]:
    return list(session.scalars(
        select(models.ReferenceStyle).where(models.ReferenceStyle.owner_id == user.id).order_by(models.ReferenceStyle.id)
    ))


@router.post("/references", status_code=201, response_model=ReferenceOut)
def create_reference(data: ReferenceIn, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> models.ReferenceStyle:
    """공개 네이버 블로그 글을 읽어 구성 뼈대만 저장한다(문장은 저장하지 않음)."""
    count = len(session.scalars(
        select(models.ReferenceStyle.id).where(models.ReferenceStyle.owner_id == user.id)
    ).all())
    if count >= MAX_REFERENCES:
        raise HTTPException(400, f"참고 블로그는 {MAX_REFERENCES}개까지 등록할 수 있습니다")
    try:
        ref = references.fetch(data.url)
    except references.ReferenceError_ as exc:
        raise HTTPException(400, str(exc))
    if len(ref.url) > 300:  # reference_styles.url 길이
        raise HTTPException(400, "글 주소가 너무 깁니다. 다른 글 주소를 넣어 주세요")
    if session.scalars(select(models.ReferenceStyle).where(
        models.ReferenceStyle.owner_id == user.id, models.ReferenceStyle.url == ref.url
    )).first():
        raise HTTPException(409, "이미 등록한 글입니다")
    item = models.ReferenceStyle(owner_id=user.id, url=ref.url, title=ref.title[:200], skeleton=ref.skeleton)
    session.add(item)
    session.commit()
    logger.info("reference added", extra={"stage": "reference"})
    return item


@router.delete("/references/{reference_id}", status_code=204)
def delete_reference(reference_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    item = session.get(models.ReferenceStyle, reference_id)
    if item is None or item.owner_id != user.id:
        raise HTTPException(404, "참고 블로그를 찾을 수 없습니다")
    session.delete(item)
    session.commit()


@router.get("/photos/{photo_id}")
def get_photo(photo_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    # 다른 사람 글의 사진도 볼 수 있다(보기만). 모자이크 켠 사진은 모자이크 파일을 준다
    photo = session.get(models.Photo, photo_id)
    if photo is None:
        raise HTTPException(404, "사진을 찾을 수 없습니다")
    if not (_upload_root() / photo.filename).is_file():
        raise HTTPException(404, "사진 파일이 없습니다")
    # 얼굴 모자이크가 켜져 있으면 모자이크 파일(없으면 이때 만든다). 원본은 내보내지 않는다
    path = _photo_file(photo, session)
    return FileResponse(path, media_type="image/jpeg")


def _photo_file(photo: models.Photo, session: Session) -> Path:
    """보여 주거나 쓸 사진 파일(images.display_path). 모자이크를 이때 만들었으면 찾은 얼굴 수를 저장한다."""
    if not (_upload_root() / photo.filename).is_file():
        return _upload_root() / photo.filename  # 원본이 없으면 예전처럼(부르는 쪽이 없는 파일을 처리)
    before = photo.faces_found
    try:
        path = display_path(photo, _upload_root())
    except FaceBlurError as exc:
        logger.exception("face blur failed", extra={"job_id": photo.post_id, "stage": "blur"})
        raise HTTPException(500, str(exc)) from exc
    if photo.faces_found != before:
        session.commit()
    return path


@router.patch("/posts/{post_id}/photos/{photo_id}", response_model=PhotoOut)
def update_photo(
    post_id: int, photo_id: int, changes: PhotoUpdate, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> models.Photo:
    """사진 하나의 얼굴 모자이크를 켜고 끈다. 켜면 그때 모자이크 파일을 만든다(이미 있으면 재사용).

    끄면 원본을 쓰고 모자이크 파일은 남겨 둔다(다시 켤 때 재사용).
    """
    post = _get_post(post_id, session, user)
    photo = session.get(models.Photo, photo_id)
    if photo is None or photo.post_id != post.id:
        raise HTTPException(404, "사진을 찾을 수 없습니다")
    if changes.blur_faces:
        if not (_upload_root() / photo.filename).is_file():
            raise HTTPException(404, "사진 파일이 없습니다")
        try:
            ensure_blurred(photo, _upload_root())
        except FaceBlurError as exc:
            logger.exception("face blur failed", extra={"job_id": post.id, "stage": "blur"})
            raise HTTPException(500, str(exc)) from exc
    photo.blur_faces = changes.blur_faces
    session.commit()
    logger.info(
        f"photo {photo.id} blur {'on' if photo.blur_faces else 'off'}", extra={"job_id": post.id, "stage": "blur"}
    )
    return photo


class CoverRequest(BaseModel):
    photo_ids: list[int] = Field(default_factory=list, max_length=4)
    title: str = Field(default="", max_length=200)
    subtitle: str = Field(default="", max_length=100)
    # 꾸밈 스타일 id(GET /api/cover/styles) 또는 "random". 알 수 없는 값이면 422
    style: str = Field(default="random", max_length=40)
    # 랜덤일 때 바로 앞에 쓴 스타일은 피한다
    previous_style: str = Field(default="", max_length=40)
    seed: int | None = None
    # 무작위 값을 나눠 보낼 때: photo_seed는 사진 배치·자르기, decor_seed는 랜덤 스타일·꾸밈 색·변형. 없으면 seed 값
    photo_seed: int | None = None
    decor_seed: int | None = None
    # 꾸밈 위치(화면에서 끌어 놓은 곳): 꾸밈 가운데의 0~1 비율 좌표. 범위 밖이면 422, 화면 밖으로 넘치면 서버가 맞춘다
    position: "CoverPosition | None" = None
    # 틀이 정해진 스타일의 자리(GET /api/cover/styles의 anchors). 쓸 수 없는 자리면 422
    anchor: str | None = Field(default=None, max_length=20)


class CoverPosition(BaseModel):
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


CoverRequest.model_rebuild()

COVER_RANDOM = "random"


@router.get("/cover/styles")
def cover_styles() -> list[dict]:
    """대표 이미지 꾸밈 스타일 목록. 맨 앞은 랜덤. group은 화면 묶음(new 새 스타일, basic 기본 띠, classic 예전 꾸밈)."""
    groups = {style_id: group for group, ids in COVER_STYLE_GROUPS.items() for style_id in ids}
    return [{"id": COVER_RANDOM, "label": "랜덤"}] + [
        {
            "id": style_id, "label": label, "group": groups.get(style_id, "classic"),
            # 꾸밈 옮기기: free 아무 데나 / band 위아래로만 / corner 가까운 모서리 / anchor 정해진 자리(anchors) 중에서
            "move": COVER_MOVES[style_id], "anchors": list(COVER_ANCHORS.get(style_id, ())),
        }
        for style_id, label in COVER_STYLES.items()
    ]


def _cover_title(post: models.Post, title: str) -> str:
    title = title.strip() or (getattr(post, "store_name", "") or "").strip() or post.place.strip()
    if not title:
        raise HTTPException(422, "대표 이미지 제목을 입력해 주세요.")
    if len(title) > 200:
        raise HTTPException(422, "대표 이미지 제목은 200자까지 쓸 수 있습니다.")
    return title


# 그림 만들기(대표 이미지·카드뉴스)는 한 번에 하나만. 사진을 원래 크기로 여러 장 메모리에 올리는 일이라
# 두 요청이 겹치면 서버 백엔드의 메모리 한도(1GB)에 닿을 수 있다(리팩토링 점검 1절 9번). 사용자는 2명이라 기다림은 짧다
_RENDER_LOCK = threading.BoundedSemaphore(1)


def _render_cover(post_id: int, paths: list[Path], title: str, subtitle: str, style: str,
                  previous_style: str, seed: int | None, position: tuple[float, float] | None = None,
                  anchor: str | None = None, photo_seed: int | None = None, decor_seed: int | None = None) -> dict:
    """대표 이미지를 만들어 <글>/cover.jpg에 저장하고 화면에 줄 응답을 돌려준다."""
    context = {"job_id": post_id, "stage": "cover"}
    logger.info("대표 이미지 생성 시작", extra=context)
    try:
        with _RENDER_LOCK:
            result = render_cover(
                paths, title, subtitle, settings.cover_font_path,
                style=style, previous_style=previous_style, seed=seed, position=position, anchor=anchor,
                photo_seed=photo_seed, decor_seed=decor_seed,
            )
        data, used_style = result.data, result.style
    except CoverFontError as exc:
        logger.warning("대표 이미지 글꼴 설정 오류", extra=context)
        raise HTTPException(503, str(exc)) from exc
    except CoverError as exc:
        logger.warning("대표 이미지 생성 불가", extra=context)
        raise HTTPException(422, str(exc)) from exc
    path = _upload_root() / str(post_id) / "cover.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    # 읽는 도중 파일이 반쯤 바뀌지 않도록 같은 폴더에서 원자적으로 교체한다.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".jpg", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    logger.info("대표 이미지 생성 완료", extra=context)
    return {
        "url": f"/api/posts/{post_id}/cover?v={path.stat().st_mtime_ns}",
        "style": used_style,
        "style_label": COVER_STYLES.get(used_style, used_style),
        # 화면의 끌기 손잡이: 실제로 그린 꾸밈 영역(왼, 위, 오른, 아래 0~1 비율), 옮기는 방법, 쓴 자리
        "box": list(result.box) if result.box else None,
        "move": result.move,
        "anchor": result.anchor,
    }


@router.post("/posts/{post_id}/cover")
def make_cover(post_id: int, body: CoverRequest, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    post = _get_post(post_id, session, user)
    photos = {photo.id: photo for photo in post.photos}
    ids = body.photo_ids or [photo.id for photo in post.photos[:4]]
    if not ids:
        raise HTTPException(422, "대표 이미지를 만들 사진이 없습니다. 먼저 사진을 올려 주세요.")
    if len(set(ids)) != len(ids) or any(photo_id not in photos for photo_id in ids):
        raise HTTPException(422, "이 글의 사진만 중복 없이 선택해 주세요.")
    title = _cover_title(post, body.title)
    position = (body.position.x, body.position.y) if body.position else None
    return _render_cover(post_id, [_photo_file(photos[i], session) for i in ids], title, body.subtitle,
                         body.style, body.previous_style, body.seed, position, body.anchor,
                         body.photo_seed, body.decor_seed)


COVER_MAX_PHOTOS = 4


@router.post("/posts/{post_id}/cover/with-photos")
def make_cover_with_photos(
    post_id: int,
    slots: str = Form(..., max_length=500),
    extra: list[UploadFile] | None = File(None),
    extra_blur: list[str] | None = Form(None),
    title: str = Form("", max_length=200),
    subtitle: str = Form("", max_length=100),
    style: str = Form("random", max_length=40),
    previous_style: str = Form("", max_length=40),
    seed: int | None = Form(None),
    photo_seed: int | None = Form(None),
    decor_seed: int | None = Form(None),
    position_x: float | None = Form(None, ge=0, le=1),
    position_y: float | None = Form(None, ge=0, le=1),
    anchor: str | None = Form(None, max_length=20),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> dict:
    """글 사진과 기기에서 새로 고른 사진(extra)을 섞어 대표 이미지를 만든다.

    slots는 칸 순서대로 "p<사진 id>"(글 사진) 또는 "e<extra 번호>"(새 사진)를 쉼표로 이은 것(예: "p12,e0,p15").
    새 사진은 업로드와 같은 전처리(회전 보정, 리사이즈, 촬영 정보 제거)를 거쳐 임시 폴더에서만 쓰고 지운다.
    글 사진에 더하지 않고 DB에도 남기지 않는다. 다시 만들 때는 화면이 같은 파일을 다시 보낸다.
    extra_blur는 새 사진별 얼굴 모자이크("0"/"1"), 빠지면 전부 끔.
    """
    post = _get_post(post_id, session, user)
    photos = {photo.id: photo for photo in post.photos}
    extra = extra or []
    tokens = [token.strip() for token in slots.split(",") if token.strip()]
    if not 1 <= len(tokens) <= COVER_MAX_PHOTOS:
        raise HTTPException(422, "대표 이미지를 만들 사진을 1~4장 선택해 주세요.")
    if len(set(tokens)) != len(tokens):
        raise HTTPException(422, "같은 사진을 두 번 넣을 수 없어요.")
    order: list[tuple[str, int]] = []
    for token in tokens:
        kind, number = token[:1], token[1:]
        if kind not in ("p", "e") or not number.isdigit():
            raise HTTPException(422, "사진 순서가 올바르지 않습니다.")
        index = int(number)
        if kind == "p" and index not in photos:
            raise HTTPException(422, "이 글의 사진만 고를 수 있어요.")
        if kind == "e" and index >= len(extra):
            raise HTTPException(422, "보낸 새 사진 수와 순서가 맞지 않습니다.")
        order.append((kind, index))
    if len(extra) > COVER_MAX_PHOTOS:
        raise HTTPException(422, "새 사진은 4장까지 보낼 수 있어요.")
    blur_flags = [flag.strip() == "1" for flag in (extra_blur or ["0"] * len(extra))]
    if len(blur_flags) != len(extra) or any(flag.strip() not in ("0", "1") for flag in (extra_blur or [])):
        raise HTTPException(422, "새 사진의 얼굴 가리기 값이 사진 수와 맞지 않습니다.")
    cover_title = _cover_title(post, title)
    if (position_x is None) != (position_y is None):
        raise HTTPException(422, "꾸밈 위치는 x와 y를 함께 보내 주세요.")
    position = (position_x, position_y) if position_x is not None else None

    with tempfile.TemporaryDirectory(prefix="cover-extra-") as folder:
        extra_paths: dict[int, Path] = {}
        for index, (upload, blur) in enumerate(zip(extra, blur_flags)):
            if not any(kind == "e" and i == index for kind, i in order):
                continue  # 칸에 안 쓰는 새 사진은 처리하지 않는다
            data = upload.file.read(MAX_PHOTO_BYTES + 1)
            if len(data) > MAX_PHOTO_BYTES:
                raise HTTPException(413, f"{upload.filename}: 사진 한 장은 25MB까지 올릴 수 있습니다")
            path = Path(folder) / f"{index}.jpg"
            try:
                process_image(data, path, settings.max_image_px)
            except InvalidImage:
                raise HTTPException(400, f"{upload.filename}: 이미지 파일이 아니거나 열 수 없습니다")
            if blur:
                blurred = Path(folder) / f"{index}.blur.jpg"
                try:
                    make_blurred(path, blurred)
                except FaceBlurError as exc:
                    logger.exception("face blur failed", extra={"job_id": post_id, "stage": "cover"})
                    raise HTTPException(500, str(exc)) from exc
                path = blurred
            extra_paths[index] = path
        paths = [_photo_file(photos[i], session) if kind == "p" else extra_paths[i] for kind, i in order]
        return _render_cover(post_id, paths, cover_title, subtitle, style, previous_style, seed, position, anchor,
                             photo_seed, decor_seed)


@router.get("/posts/{post_id}/cover")
def get_cover(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    _get_post(post_id, session, user, write=False)
    path = _upload_root() / str(post_id) / "cover.jpg"
    if not path.is_file():
        raise HTTPException(404, "아직 대표 이미지가 없습니다. 먼저 만들어 주세요.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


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


def _cards_signature(collection: models.Collection) -> str:
    """카드에 그리는 내용의 서명(BACKLOG C1). 표지·마무리 문구, 가게 순서, 가게 이름·동네·별점, 메인·메뉴 사진,
    가게 한 줄·추천 메뉴·이름표, 회차, 스타일. 캡션·해시태그는 카드에 그리지 않으므로 넣지 않는다.
    항목·글·사진이 읽혀 있어야 한다(_collection_query)."""
    cards = collection.cards or {}
    card_items = {item.get("post_id"): item for item in cards.get("items") or [] if isinstance(item, dict)}
    cover = cards.get("cover") or {}
    items = []
    for item in collection.items:
        post = item.post
        by_id = {p.id: p for p in post.photos}
        main = item.photo_id if item.photo_id in by_id else (post.photos[0].id if post.photos else None)
        extra = [by_id[pid] for pid in (item.extra_photo_ids or []) if pid in by_id][:MAX_MENU_PHOTOS]
        card_item = card_items.get(post.id) or {}
        items.append({
            "post": post.id,
            "name": _post_name(post),
            "area": short_area(post.store_address),
            "rating": post.rating_taste,
            "photo": main,
            "blur": [bool(p.blur_faces) for p in ([by_id[main]] if main in by_id else []) + extra],
            "extra": [p.id for p in extra],
            "line": str(card_item.get("line") or ""),
            "menu": str(card_item.get("menu") or ""),
            "labels": _menu_labels(card_item, extra),
        })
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


def _collection_name(collection: models.Collection) -> str:
    return (collection.title or "").strip() or f"카드뉴스 {collection.id}번"


@router.get("/home/cards", response_model=HomeSummary)
def home_cards(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> HomeSummary:
    """홈 '카드뉴스' 요약(docs/tasks/home.md). 로그인한 사용자 자기 것만.

    stats: 완성(draft) · 올림 완료(published) · 쓰는 중(queued/generating), 누르면 그 탭을 연 목록.
    todos: 실패(priority 15, 다시 만들기)가 먼저, 완성됐는데 아직 안 올린 것(priority 25), 각각 최근 것부터, 합쳐 최대 5개.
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
    for status in (models.FAILED, models.DRAFT):
        query = (
            select(models.Collection)
            .where(models.Collection.owner_id == user.id, models.Collection.status == status)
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
    """모음을 렌더러 입력으로 바꾼다. 가게 이름, 동네, 별점은 글에 사용자가 적은 값에서 가져온다.

    brand(insta_brand.get_brand)의 handle, accent와 모음의 회차(issue)도 넣는다.
    """
    brand = brand or insta_brand.default_brand()
    card_items = {
        item.get("post_id"): item for item in (collection.cards or {}).get("items") or [] if isinstance(item, dict)
    }
    stores = []
    for item in collection.items:
        post = item.post
        by_id = {p.id: p for p in post.photos}
        photo = by_id.get(item.photo_id) or (post.photos[0] if post.photos else None)
        extra = [by_id[pid] for pid in (item.extra_photo_ids or []) if pid in by_id][:MAX_MENU_PHOTOS]
        stores.append(
            CardStore(
                photo=_card_photo(photo) if photo else None,
                name=_post_name(post),
                area=short_area(post.store_address),
                rating=post.rating_taste,
                post_id=post.id,
                extra_photos=[_card_photo(p) for p in extra],
                menu_labels=_menu_labels(card_items.get(post.id) or {}, extra),
            )
        )
    deck = CardDeck.from_cards(collection.cards or {}, stores, fallback_title=collection.title)
    deck.handle = brand.get("handle") or ""
    deck.issue = str(collection.issue) if collection.issue else ""
    deck.accent = _hex_rgb(brand.get("accent") or "")
    return deck


def _write_atomic(path: Path, data: bytes) -> None:
    """읽는 도중 파일이 반쯤 바뀌지 않도록 같은 폴더에서 원자적으로 교체한다."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".jpg", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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
