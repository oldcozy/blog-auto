"""뮤즈로 영상 만들기 1단계: 사용자가 고른 글만 Meta Muse가 주기적으로 읽어 가는 읽기 전용 피드(docs/tasks/muse-feed.md).

- 로그인 필요(일반 인증): 글을 뮤즈로 보내기·취소·다시 보내기, 피드 열쇠 만들기·바꾸기·끄기.
- 로그인 없이 여는 경로는 딱 둘(main.py 미들웨어 예외 = PUBLIC_PREFIXES):
  `GET /api/muse/feed/{열쇠}`, `GET /api/muse/photo/{사진 id}.{만료 unix}.{서명}`.
- 열쇠 원문은 만들 때 한 번만 보여 주고 sha256 hex만 저장한다. 끄거나 바꾼 열쇠·없는 열쇠·틀린 서명은 모두 같은 404.
- 두 공개 경로는 열쇠(틀린 열쇠는 공통 칸)마다 분당 30번까지(메모리, 백엔드 프로세스 1개).
- 로그에 열쇠·서명이 남지 않게 logging_config.py가 경로를 가린다.
"""

import hashlib
import hmac
import logging
import re
import secrets
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.ai.base import plain_body, strip_hashtag_marker
from app.auth import current_user
from app.config import get_settings
from app.db import get_session
from app.images import FaceBlurError, display_path

logger = logging.getLogger("app")
router = APIRouter(prefix="/api")

FEED_PREFIX = "/api/muse/feed/"
PHOTO_PREFIX = "/api/muse/photo/"
PUBLIC_PREFIXES = (FEED_PREFIX, PHOTO_PREFIX)  # 미들웨어가 로그인 없이 넘기는 접두사(이 둘뿐)
PHOTO_TTL = 48 * 3600  # 사진 서명 주소 유효 시간(초)
RATE_LIMIT = 30  # 열쇠마다 RATE_WINDOW초 안
RATE_WINDOW = 60
COMMON_BUCKET = "-"  # 틀린 열쇠·틀린 서명이 같이 쓰는 칸
NOTE_MAX = 200
PUBLIC_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
NOT_FOUND = "Not Found"
OTHERS_FORBIDDEN = "다른 사람 글은 뮤즈로 보낼 수 없어요"
_SIGNED = re.compile(r"(\d{1,12})\.(\d{1,12})\.([0-9a-f]{64})")
_INLINE_MARKERS = re.compile(r"\[(?:사진\d{1,3}|가게정보|지도|해시태그)\]")

_hits: dict[str, deque[float]] = {}
_hits_lock = Lock()


# ---------------------------------------------------------------- 요청 제한

def reset_limits() -> None:
    with _hits_lock:
        _hits.clear()


def _allow(bucket: str) -> bool:
    """이 칸의 요청을 하나 센다. 지난 RATE_WINDOW초에 RATE_LIMIT번을 넘으면 False."""
    with _hits_lock:
        now = time.monotonic()
        for key in list(_hits):
            entries = _hits[key]
            while entries and entries[0] <= now - RATE_WINDOW:
                entries.popleft()
            if not entries:
                del _hits[key]
        entries = _hits.setdefault(bucket, deque())
        if len(entries) >= RATE_LIMIT:
            return False
        entries.append(now)
        return True


def _limited() -> JSONResponse:
    return JSONResponse({"detail": "잠시 후 다시 시도해 주세요"}, status_code=429,
                        headers={**PUBLIC_HEADERS, "Retry-After": str(RATE_WINDOW)})


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": NOT_FOUND}, status_code=404, headers=PUBLIC_HEADERS)


# ---------------------------------------------------------------- 열쇠·서명

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _secret_ok() -> bool:
    return len(get_settings().session_secret.encode()) >= 32


def _photo_signature(token_hash: str, photo_id: int, expires: int) -> str:
    # 키는 SESSION_SECRET에서 "muse-photo" 용도로 만들고 열쇠 해시를 섞는다(열쇠를 바꾸면 옛 사진 주소도 막힌다)
    key = hmac.digest(get_settings().session_secret.encode(), b"muse-photo:" + token_hash.encode(), "sha256")
    return hmac.new(key, f"{photo_id}.{expires}".encode(), hashlib.sha256).hexdigest()


def signed_photo_path(token_hash: str, photo_id: int, now: float | None = None) -> str:
    expires = int(now if now is not None else time.time()) + PHOTO_TTL
    return f"{PHOTO_PREFIX}{photo_id}.{expires}.{_photo_signature(token_hash, photo_id, expires)}"


def _active_token(session: Session, token_hash: str) -> models.MuseFeedToken | None:
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.token_hash == token_hash))
    if row is None or not row.enabled:
        return None
    user = session.get(models.User, row.user_id)
    if user is None or user.disabled:
        return None
    return row


# ---------------------------------------------------------------- 본문을 일반 글로

def body_text(body: str) -> str:
    """본문 서식 표시(## · [사진N] · [가게정보] · [지도] · ::: · ** · == · {색:…} · >)를 걷어 낸 일반 글."""
    text = plain_body(strip_hashtag_marker(body or ""), len(body or "") + 1)
    lines = [" ".join(_INLINE_MARKERS.sub(" ", line).split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


# ---------------------------------------------------------------- 공개 경로(로그인 없음)

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite는 시간대를 버린다(저장은 UTC)
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _base_url(request: Request) -> str:
    return (get_settings().public_base_url.strip() or str(request.base_url)).rstrip("/")


@router.get("/muse/feed/{token}")
def muse_feed(token: str, request: Request, session: Session = Depends(get_session)):
    """이 열쇠 계정 글의 waiting 요청만 내보내고 taken으로 바꾼다. 다른 것은 아무것도 내지 않는다."""
    row = _active_token(session, hash_token(token)) if 20 <= len(token) <= 200 else None
    if not _allow(row.token_hash if row is not None else COMMON_BUCKET):
        return _limited()
    if row is None:
        return _not_found()
    if not _secret_ok():
        logger.warning("SESSION_SECRET이 짧아 뮤즈 피드를 낼 수 없음", extra={"stage": "muse_feed"})
        return _not_found()
    owner_id = row.user_id
    requests = list(session.scalars(
        select(models.MuseRequest)
        .where(models.MuseRequest.owner_id == owner_id, models.MuseRequest.status == models.MUSE_WAITING)
        .order_by(models.MuseRequest.id)
        .with_for_update()
    ))
    base = _base_url(request)
    now = _now()
    items = []
    for item in requests:
        post = session.get(models.Post, item.post_id)
        if post is None or post.owner_id != owner_id:  # 글 주인 = 열쇠 주인을 한 번 더 확인
            continue
        items.append({
            "id": item.id,
            "title": post.title or "",
            "body_text": body_text(post.body),
            "place": post.place or "",
            "store_name": post.store_name or "",
            "store_address": post.store_address or "",
            "photos": [{"url": base + signed_photo_path(row.token_hash, photo.id)} for photo in post.photos],
            "request_note": item.note or "",
            "created_at": _iso(item.created_at),
        })
        item.status = models.MUSE_TAKEN
        item.taken_at = now
    row.last_read_at = now
    session.commit()
    logger.info(f"muse feed {len(items)} items", extra={"stage": "muse_feed"})
    return JSONResponse({"items": items}, headers=PUBLIC_HEADERS)


@router.get("/muse/photo/{signed}")
def muse_photo(signed: str, session: Session = Depends(get_session)):
    """서명 주소의 사진. 모자이크·EXIF 제거된 파일(display_path)만 낸다. 무엇이 틀려도 같은 404."""
    match = _SIGNED.fullmatch(signed)
    if match is None:
        return _limited() if not _allow(COMMON_BUCKET) else _not_found()
    photo_id, expires, signature = int(match[1]), int(match[2]), match[3]
    photo = session.get(models.Photo, photo_id)
    post = session.get(models.Post, photo.post_id) if photo is not None else None
    row = None
    if post is not None and post.owner_id is not None and _secret_ok():
        candidate = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == post.owner_id))
        if candidate is not None and hmac.compare_digest(
                signature, _photo_signature(candidate.token_hash, photo_id, expires)):
            row = _active_token(session, candidate.token_hash)
    if not _allow(row.token_hash if row is not None else COMMON_BUCKET):
        return _limited()
    now = time.time()
    if row is None or not (now < expires <= now + PHOTO_TTL + 60):
        return _not_found()
    open_request = session.scalar(
        select(models.MuseRequest.id).where(
            models.MuseRequest.post_id == post.id,
            models.MuseRequest.owner_id == post.owner_id,
            models.MuseRequest.status.in_(models.MUSE_OPEN),
        ).limit(1)
    )
    if open_request is None:
        return _not_found()
    root = get_settings().upload_dir
    if not (Path(root) / photo.filename).is_file():
        return _not_found()
    before = photo.faces_found
    try:
        path = display_path(photo, Path(root))
    except FaceBlurError:
        logger.exception("face blur failed", extra={"job_id": post.id, "stage": "muse_photo"})
        return JSONResponse({"detail": "사진을 준비하지 못했어요"}, status_code=503, headers=PUBLIC_HEADERS)
    if photo.faces_found != before:
        session.commit()
    return FileResponse(path, media_type="image/jpeg", headers=PUBLIC_HEADERS)


# ---------------------------------------------------------------- 로그인 필요

class MuseSend(BaseModel):
    note: str = Field(default="", max_length=NOTE_MAX)


def request_view(item: models.MuseRequest | None) -> dict | None:
    if item is None:
        return None
    return {"id": item.id, "post_id": item.post_id, "status": item.status, "note": item.note or "",
            "created_at": _iso(item.created_at), "taken_at": _iso(item.taken_at), "updated_at": _iso(item.updated_at)}


def _own_post(session: Session, post_id: int, user: models.User, *, lock: bool = False) -> models.Post:
    post = session.get(models.Post, post_id, with_for_update=lock)
    if post is None:
        raise HTTPException(404, "글을 찾을 수 없습니다")
    if post.owner_id != user.id:
        raise HTTPException(403, OTHERS_FORBIDDEN)
    return post


def _latest(session: Session, post_id: int) -> models.MuseRequest | None:
    return session.scalar(select(models.MuseRequest).where(models.MuseRequest.post_id == post_id)
                          .order_by(models.MuseRequest.id.desc()).limit(1))


def _open_request(session: Session, post_id: int) -> models.MuseRequest | None:
    return session.scalar(select(models.MuseRequest).where(
        models.MuseRequest.post_id == post_id, models.MuseRequest.status.in_(models.MUSE_OPEN)).limit(1))


@router.get("/posts/{post_id}/muse")
def get_post_muse(post_id: int, user: models.User = Depends(current_user),
                  session: Session = Depends(get_session)) -> dict:
    """{request: {id, post_id, status, note, created_at, taken_at, updated_at} | null} — 이 글의 가장 최근 요청."""
    _own_post(session, post_id, user)
    return {"request": request_view(_latest(session, post_id))}


@router.post("/posts/{post_id}/muse", status_code=201)
def send_post_to_muse(post_id: int, data: MuseSend, user: models.User = Depends(current_user),
                      session: Session = Depends(get_session)) -> dict:
    """자기 글만, 본문이 있어야 한다. 이미 대기 중이거나 가져간 요청이 있으면 409."""
    post = _own_post(session, post_id, user, lock=True)  # 글 행을 잠가 같은 글 두 번 보내기를 막는다(Postgres)
    if not (post.body or "").strip():
        raise HTTPException(400, "본문이 있는 글만 뮤즈로 보낼 수 있어요")
    if _open_request(session, post.id) is not None:
        raise HTTPException(409, "이미 뮤즈로 보낸 글이에요")
    item = models.MuseRequest(post_id=post.id, owner_id=user.id, status=models.MUSE_WAITING,
                              note=data.note.strip()[:NOTE_MAX])
    session.add(item)
    session.commit()
    logger.info("muse request created", extra={"job_id": post.id, "stage": "muse"})
    return {"request": request_view(item)}


def _own_request(session: Session, request_id: int, user: models.User) -> models.MuseRequest:
    item = session.get(models.MuseRequest, request_id, with_for_update=True)
    if item is None:
        raise HTTPException(404, "요청을 찾을 수 없습니다")
    if item.owner_id != user.id:
        raise HTTPException(403, OTHERS_FORBIDDEN)
    return item


@router.post("/muse/requests/{request_id}/cancel")
def cancel_request(request_id: int, user: models.User = Depends(current_user),
                   session: Session = Depends(get_session)) -> dict:
    item = _own_request(session, request_id, user)
    if item.status not in models.MUSE_OPEN:
        raise HTTPException(409, "대기 중이거나 가져간 요청만 취소할 수 있어요")
    item.status = models.MUSE_CANCELLED
    session.commit()
    return {"request": request_view(item)}


@router.post("/muse/requests/{request_id}/resend")
def resend_request(request_id: int, user: models.User = Depends(current_user),
                   session: Session = Depends(get_session)) -> dict:
    """뮤즈가 가져간 요청(taken)을 다시 대기(waiting)로 돌린다."""
    item = _own_request(session, request_id, user)
    if item.status != models.MUSE_TAKEN:
        raise HTTPException(409, "뮤즈가 가져간 요청만 다시 보낼 수 있어요")
    item.status = models.MUSE_WAITING
    item.taken_at = None
    session.commit()
    return {"request": request_view(item)}


def _token_view(row: models.MuseFeedToken | None) -> dict:
    return {"exists": row is not None, "enabled": bool(row and row.enabled),
            "created_at": _iso(row.created_at) if row else None,
            "last_read_at": _iso(row.last_read_at) if row else None}


def _no_store(body: dict, status_code: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status_code, headers={"Cache-Control": "no-store"})


@router.get("/muse/token")
def get_token(user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    """{exists, enabled, created_at, last_read_at}. 열쇠 원문은 다시 보여 주지 않는다(보려면 바꾸기)."""
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == user.id))
    return _no_store(_token_view(row))


@router.post("/muse/token")
def create_token(user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    """새 열쇠 만들기(있으면 바꾸기: 옛 열쇠와 옛 사진 주소는 바로 막힌다). 원문은 이 응답에서 한 번만 준다."""
    token = secrets.token_urlsafe(32)
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == user.id)
                         .with_for_update())
    if row is None:
        row = models.MuseFeedToken(user_id=user.id, token_hash=hash_token(token), enabled=True)
        session.add(row)
    else:
        row.token_hash = hash_token(token)
        row.enabled = True
        row.created_at = _now()
        row.last_read_at = None
    session.commit()
    logger.info("muse token set", extra={"stage": "muse"})
    return _no_store({**_token_view(row), "token": token, "feed_path": FEED_PREFIX + token})


@router.delete("/muse/token")
def disable_token(user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    """열쇠 끄기. 피드·사진 주소가 모두 404가 된다(다시 쓰려면 새로 만들기)."""
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == user.id))
    if row is not None and row.enabled:
        row.enabled = False
        session.commit()
        logger.info("muse token disabled", extra={"stage": "muse"})
    return _no_store(_token_view(row))
