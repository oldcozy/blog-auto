"""블로그 글 API: 글·버전·검토(router), 사진·대표 이미지(media_router), 홈의 블로그 카드.

라우터가 둘인 것은 app/routes.py가 예전 등록 순서(글 → 문체·참고 블로그 → 사진·대표 이미지)를 지키려는 것이다.
"""
import shutil
import os
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload
from pydantic import BaseModel, ConfigDict, Field

from app import models
from app.auth import current_user
from app.blog_links import clean_blog_url
from app.cover import STYLE_GROUPS as COVER_STYLE_GROUPS
from app.cover import STYLES as COVER_STYLES
from app.cover import ANCHORS as COVER_ANCHORS
from app.cover import MOVES as COVER_MOVES
from app.cover import CoverError, CoverFontError, render_cover
from app.db import get_session
from app import muse_results, store_lookup
from app.once import Attempt, Once
from app.trials import post_link as trial_post_link
from app.images import FaceBlurError, ImageTooLarge, InvalidImage, display_path, ensure_blurred, make_blurred, process_image
from app.routes_common import (
    CANCELLED_MESSAGE,
    COVER_RANDOM,
    _RENDER_LOCK,
    _check_not_stale,
    _require_status,
    _scope_filter,
    _upload_root,
    logger,
    settings,
)
from app.schemas import (
    HomeStat,
    HomeSummary,
    HomeTodo,
    MemoFields,
    MemoUpdate,
    PhotoOut,
    PhotoUpdate,
    PostListOut,
    PostOut,
    PostUpdate,
    ProofreadApplyIn,
    ProofreadOut,
    RestoreIn,
    RevisionIn,
    StoreUpdate,
    VersionOut,
    VersionSummary,
)


MAX_PHOTOS = 20
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PHOTO_NOTE_CHARS = 300
MAX_REQUEST_ID_CHARS = 64
# 앞선 같은 요청을 기다리는 가장 긴 시간. 프런트가 백엔드를 기다리는 30초보다 짧아야 409가 화면에 닿는다
SAME_REQUEST_WAIT_SECONDS = 25
STILL_PROCESSING = "앞서 올린 것을 아직 처리하고 있어요. 잠시 뒤 다시 눌러 주세요."
_uploads = Once()  # (사용자 id, 요청 번호) → (글 번호, 만든 시각)


router = APIRouter(prefix="/api")
media_router = APIRouter(prefix="/api")  # 사진·대표 이미지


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
    post.trial_linked = trial_post_link.is_trial_post(session, post.id)  # PostOut.trial_linked
    return post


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


@router.post("/posts", status_code=201, response_model=PostOut)
def create_post(
    memo: Annotated[MemoFields, Form()],
    photos: list[UploadFile] = File(...),
    notes: list[str] | None = Form(None),
    blur_faces: list[str] | None = Form(None),
    trial_id: str | None = Form(None, max_length=20),
    request_id: str | None = Form(None, max_length=MAX_REQUEST_ID_CHARS),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> models.Post:
    """사진과 메모를 받아 글을 만들고 초안 생성을 대기열에 넣는다. 가게 정보는 비워도 된다(나중에 PUT /posts/{id}/store).

    메모 칸(place, impression, store_* 등)은 Form 칸 그대로 보내고 MemoFields가 검사한다.

    notes는 사진별 한 줄 메모로, photos와 같은 순서·같은 개수로 보낸다. 빠지면 전부 빈 메모로 본다.
    blur_faces는 사진별 얼굴 모자이크 여부("0"/"1")로, notes와 같은 방식이다. 빠지면 전부 끔.
    request_id는 화면이 누를 때마다 새로 만드는 번호다. 같은 사람의 같은 번호를 또 받으면(브라우저의
    자동 다시 보내기) 새로 만들지 않고 처음 만든 글을 돌려준다.
    """
    if not models.is_valid_decor_style(memo.decor_style):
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

    def create() -> models.Post:
        return _save_post(memo, photos, notes, blur_flags, trial_id, session, user)

    if not request_id:
        return create()
    key = (user.id, request_id)
    while True:
        attempt, mine = _uploads.claim(key)
        if mine:
            break
        post = _post_of(key, attempt, session, user)
        if post is not None:
            return post
    try:
        post = create()
    except BaseException:
        _uploads.release(key, attempt)
        raise
    _uploads.finish(attempt, (post.id, _aware(post.created_at)))
    return post


def _post_of(key: tuple[int, str], attempt: Attempt, session: Session, user: models.User) -> models.Post | None:
    """같은 번호의 앞 요청이 만든 글. 앞 요청이 실패했거나 그 글을 지웠으면 번호를 풀고 None."""
    session.rollback()  # 기다리는 동안 DB 연결을 잡지 않고, 그 뒤에는 새로 읽는다
    if not attempt.done.wait(SAME_REQUEST_WAIT_SECONDS):
        raise HTTPException(409, STILL_PROCESSING)
    if attempt.result is not None:
        post_id, created_at = attempt.result
        post = session.get(models.Post, post_id)
        # 지운 번호를 새 글이 다시 쓰는 DB(SQLite)가 있어 만든 시각도 본다
        if post is not None and post.owner_id == user.id and _aware(post.created_at) == created_at:
            return _get_post(post_id, session, user)
    _uploads.release(key, attempt)
    return None


def _save_post(
    memo: MemoFields, photos: list[UploadFile], notes: list[str], blur_flags: list[bool],
    trial_id: str | None, session: Session, user: models.User,
) -> models.Post:
    """확인이 끝난 입력으로 글을 만든다."""
    trial = trial_post_link.trial_for_upload(session, trial_id, user.id)

    post = models.Post(owner_id=user.id, status=models.QUEUED, **memo.post_values())
    session.add(post)
    session.flush()  # id 확보
    trial_post_link.link_post(trial, post)
    post.trial_linked = trial is not None  # PostOut.trial_linked

    post_dir = _upload_root() / str(post.id)
    try:
        for position, (upload, note, blur) in enumerate(zip(photos, notes, blur_flags), start=1):
            data = upload.file.read(MAX_PHOTO_BYTES + 1)
            if len(data) > MAX_PHOTO_BYTES:
                raise HTTPException(413, f"{upload.filename}: 사진 한 장은 25MB까지 올릴 수 있습니다")
            relative = f"{post.id}/{position}.jpg"
            try:
                width, height = process_image(data, _upload_root() / relative, settings.max_image_px)
            except ImageTooLarge as exc:
                raise HTTPException(400, f"{upload.filename}: {exc}")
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


@router.get("/posts", response_model=list[PostListOut])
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


from app.timeutil import as_utc as _aware  # noqa: E402  (SQLite는 시간대 없는 값으로 돌려준다, 저장은 UTC)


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
    if post.trial_linked:
        post.payment = models.PAYMENT_SPONSORED  # 체험단 글은 늘 협찬(예전 글도 다시 쓸 때 맞춘다)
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
def undo(
    post_id: int, request: RestoreIn | None = None, session: Session = Depends(get_session), user: models.User = Depends(current_user)
) -> models.Post:
    """AI가 바꾸기 전 글(prev_*)로 되돌린다. 한 번 더 누르면 되돌리기 전으로 돌아간다(서로 바꾼다).

    그 사이 직접 고친 글이 없어지지 않게 지금 내용은 '되돌리기 전' 버전으로 남긴다.
    """
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT)
    _check_not_stale(post, request.base_updated_at if request else None)
    if not post.prev_body:
        raise HTTPException(409, "되돌릴 이전 버전이 없습니다")
    _record_version(session, post, VERSION_RESTORE)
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
    trial_post_link.on_post_published(session, post)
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


class BlogUrlIn(BaseModel):
    blog_url: str = Field(max_length=1000)


@router.put("/posts/{post_id}/blog-url", response_model=PostOut)
def set_blog_url(post_id: int, data: BlogUrlIn, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> models.Post:
    """네이버에 올린 글의 주소를 저장한다(빈 값이면 지움). 본문이 아니라서 버전 기록·덮어쓰기 검사는 하지 않는다."""
    post = _get_post(post_id, session, user)
    _require_status(post, models.APPROVED, models.PUBLISHED)
    try:
        post.blog_url = clean_blog_url(data.blog_url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    post.updated_at = models._now()
    session.commit()
    return post


@router.put("/posts/{post_id}/store", response_model=PostOut)
def set_store(post_id: int, data: StoreUpdate, session: Session = Depends(get_session),
              user: models.User = Depends(current_user)) -> models.Post:
    """가게 정보만 고친다(2026-12-14, 이슈 #29). AI를 다시 돌리지 않고 본문의 [가게정보] 상자에 바로 반영된다.

    초안이 나온 뒤(초안·승인·올림)에만 된다. 쓰는 중에는 워커가 글을 덮어쓰므로 막는다. 제목·본문은 그대로라 버전 기록은 남기지 않는다.
    """
    post = _get_post(post_id, session, user, lock=True)
    _require_status(post, models.DRAFT, models.APPROVED, models.PUBLISHED)
    _check_not_stale(post, data.base_updated_at)
    changes = {
        field: value.strip()
        for field, value in data.model_dump(exclude_unset=True, exclude={"base_updated_at"}).items()
        if value is not None
    }
    for field, value in changes.items():
        setattr(post, field, value)
    post.updated_at = models._now()
    session.commit()
    logger.info("store info saved", extra={"job_id": post.id, "stage": "store"})
    return post


@router.get("/store-lookup/options")
def store_lookup_options(user: models.User = Depends(current_user)) -> dict:
    """화면이 [가게 찾기](네이버 API) 칸을 보일지 정한다. 키 값은 내보내지 않고 있음/없음만."""
    return {"naver_enabled": store_lookup.naver_search_enabled(settings.naver_search_client_id, settings.naver_search_client_secret)}


@router.get("/store-lookup")
def store_lookup_search(q: Annotated[str, Query(min_length=1, max_length=100)],
                        user: models.User = Depends(current_user)) -> list[dict]:
    """가게 찾기(이슈 #34): 네이버 공식 지역검색으로 후보 최대 5곳. 키가 없으면 503."""
    query = q.strip()
    if not query:
        raise HTTPException(422, "가게 이름을 적어 주세요")
    if not (settings.naver_search_client_id and settings.naver_search_client_secret):
        raise HTTPException(503, "네이버 검색 키가 없어요")
    try:
        return store_lookup.search_places(query, settings.naver_search_client_id, settings.naver_search_client_secret)
    except store_lookup.LookupError_ as error:
        raise HTTPException(502, str(error)) from None


class StorePasteIn(BaseModel):
    text: str = Field(max_length=store_lookup.MAX_PASTE_CHARS)


@router.post("/store-lookup/parse")
def store_lookup_parse(data: StorePasteIn, user: models.User = Depends(current_user)) -> dict:
    """플레이스에서 복사해 붙여 넣은 글자를 규칙으로 나눈다(AI 호출 없음)."""
    return store_lookup.parse_paste(data.text)


class StoreFindIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    address: str = Field("", max_length=200)
    post_id: int | None = None  # 글 화면에서 부를 때만(내 글이어야 한다). 새 글 화면은 없음


class StoreFindOut(BaseModel):
    """AI 찾기 결과 후보. status: queued → running → done | failed. result는 done일 때만 값이 있다."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    post_id: int | None
    status: str
    name: str
    address: str
    result: dict
    error: str


MAX_PENDING_FINDS = 3  # 한 사람이 동시에 맡길 수 있는 찾기 수(Codex 사용량·워커 부담)


@router.post("/store-lookup/find", response_model=StoreFindOut)
def store_find_start(data: StoreFindIn, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> models.StoreLookupJob:
    """영업시간·주차·교통·메뉴·가격 AI 찾기를 워커 대기열에 맡긴다(가게 1곳당 AI 1번). 같은 가게가 이미 대기·진행 중이면 그것을 돌려준다."""
    name = store_lookup.clean_text(data.name)
    address = store_lookup.clean_text(data.address)
    if not name:
        raise HTTPException(422, "가게 이름을 적어 주세요")
    if data.post_id is not None:
        _get_post(data.post_id, session, user)  # 남의 글이면 403, 없으면 404
    pending = list(session.scalars(
        select(models.StoreLookupJob).where(
            models.StoreLookupJob.owner_id == user.id,
            models.StoreLookupJob.status.in_((models.STORE_QUEUED, models.STORE_RUNNING)),
        ).order_by(models.StoreLookupJob.id)
    ))
    for job in pending:
        if job.name == name and job.address == address:
            return job
    if len(pending) >= MAX_PENDING_FINDS:
        raise HTTPException(429, "찾는 중인 가게가 많아요. 끝나면 다시 눌러 주세요")
    job = models.StoreLookupJob(owner_id=user.id, post_id=data.post_id, name=name, address=address, result={})
    session.add(job)
    session.commit()
    return job


@router.get("/store-lookup/find/{job_id}", response_model=StoreFindOut)
def store_find_get(job_id: int, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> models.StoreLookupJob:
    job = session.get(models.StoreLookupJob, job_id)
    if job is None:
        raise HTTPException(404, "찾기를 찾을 수 없어요")
    if job.owner_id != user.id:
        raise HTTPException(403, "내 찾기만 볼 수 있어요")
    return job


class StorePickedIn(BaseModel):
    menus: list[int] = Field(default_factory=list, max_length=store_lookup.MAX_MENUS)  # 찾은 결과 menus의 번호(0부터)


@router.put("/store-lookup/find/{job_id}/picked", response_model=StoreFindOut)
def store_find_pick(job_id: int, data: StorePickedIn, session: Session = Depends(get_session),
                    user: models.User = Depends(current_user)) -> models.StoreLookupJob:
    """글 화면에서 찾은 메뉴 중 체크한 것을 이 결과(result["picked"])에 남긴다. 다음 초안 때 '웹에서 찾은 메뉴(참고)'로 AI에 넘어가고 메모 '강조할 점'에는 붙지 않는다."""
    job = session.get(models.StoreLookupJob, job_id)
    if job is None:
        raise HTTPException(404, "찾기를 찾을 수 없어요")
    if job.owner_id != user.id:
        raise HTTPException(403, "내 찾기만 바꿀 수 있어요")
    if job.status != models.STORE_DONE:
        raise HTTPException(409, "끝난 찾기만 고를 수 있어요")
    menus = (job.result or {}).get("menus") or []
    picked = [{"name": menus[i]["name"], "price": menus[i].get("price", "")} for i in dict.fromkeys(data.menus) if 0 <= i < len(menus)]
    job.result = {**(job.result or {}), "picked": picked}  # 새 dict로 바꿔야 JSON 칸 변경이 저장된다
    session.commit()
    return job


@router.get("/decor-default")
def decor_default(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """새 글의 꾸미기 기본값(이슈 #46): 내가 지난번에 고른 꾸미기. 따로 저장하는 칸 없이 내 가장 최근 글의 꾸미기를 쓴다.

    참고 블로그는 지금도 내 것으로 남아 있는 것만 남기고, 없거나 예전 컨셉(naver·review)이면 담백하게(plain).
    """
    latest = session.scalars(
        select(models.Post.decor_style).where(models.Post.owner_id == user.id).order_by(models.Post.id.desc()).limit(1)
    ).first()
    style = "plain"
    ids = models.reference_ids(latest) if latest else None  # ref:auto·naver·review는 새로 고를 수 없어 담백하게
    if ids:
        alive = [rid for rid in ids if session.scalars(
            select(models.ReferenceStyle.id).where(models.ReferenceStyle.id == rid, models.ReferenceStyle.owner_id == user.id)
        ).first()]
        if alive:
            style = "ref:" + ",".join(str(rid) for rid in alive)
    return {"decor_style": style}


@router.get("/posts/{post_id}/store-lookup", response_model=StoreFindOut | None)
def post_store_lookup(post_id: int, session: Session = Depends(get_session),
                      user: models.User = Depends(current_user)) -> models.StoreLookupJob | None:
    """이 글에 묶인 가장 최근의 끝난 가게 찾기 결과(초안 때 자동으로 찾은 것 포함). 글 화면 가게 정보 카드가 출처 링크를 보여 준다. 없으면 null."""
    _get_post(post_id, session, user, write=False)
    return session.scalars(
        select(models.StoreLookupJob)
        .where(models.StoreLookupJob.post_id == post_id, models.StoreLookupJob.status == models.STORE_DONE)
        .order_by(models.StoreLookupJob.id.desc())
        .limit(1)
    ).first()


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
    trial_post_link.on_post_deleted(session, post.id)
    muse_requests = muse_results.request_ids_of_post(session, post.id)  # 뮤즈 결과 파일(muse/<요청 id>/)도 같이 지운다
    session.delete(post)
    session.commit()
    shutil.rmtree(_upload_root() / str(post_id), ignore_errors=True)
    muse_results.remove_request_files(muse_requests)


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


@media_router.get("/photos/{photo_id}")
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


@media_router.patch("/posts/{post_id}/photos/{photo_id}", response_model=PhotoOut)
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


@media_router.get("/cover/styles")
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


@media_router.post("/posts/{post_id}/cover")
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


@media_router.post("/posts/{post_id}/cover/with-photos")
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
            except ImageTooLarge as exc:
                raise HTTPException(400, f"{upload.filename}: {exc}")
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


@media_router.get("/posts/{post_id}/cover")
def get_cover(post_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    _get_post(post_id, session, user, write=False)
    path = _upload_root() / str(post_id) / "cover.jpg"
    if not path.is_file():
        raise HTTPException(404, "아직 대표 이미지가 없습니다. 먼저 만들어 주세요.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
