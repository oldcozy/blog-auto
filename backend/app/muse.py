"""뮤즈로 영상 만들기 1단계: 사용자가 고른 완성 글만 Meta Muse가 주기적으로 읽어 가는 읽기 전용 피드(docs/tasks/muse-feed.md).

- 로그인 필요(일반 인증): 글을 뮤즈로 보내기·취소·다시 보내기, 피드 열쇠 만들기·바꾸기·끄기.
- 로그인 쿠키 없이 여는 경로는 넷(main.py 미들웨어 예외 = is_public_path):
  `GET /api/muse/feed`(정확히 이 경로), `GET /api/muse/media/{p|v}{id}.{만료 unix}.{서명}`,
  `POST /api/muse/results`(정확히 이 경로, 2단계 결과 받기는 muse_results.py).
  `GET /api/muse/status/{status_id}`(그 아래 한 단계만, 열쇠 없이 {version, pending}만 내는 가벼운 확인).
  상태 주소 밖의 셋은 `Authorization: Bearer <열쇠>` 헤더가 필요하다(Cloudflare를 거치지 않는 Tailscale 안쪽 주소도 있으므로 이게 진짜 문).
  헤더 없음·형식 틀림·틀린 열쇠·꺼진 열쇠는 모두 같은 401, 미디어 서명·만료·취소·종류 바꿔치기는 모두 같은 404.
- 열쇠 원문은 만들 때 한 번만 보여 주고 sha256 hex만 저장한다.
- 공개 경로는 열쇠마다 칸을 따로 센다: 피드 분당 30, 미디어 300, 결과 10(틀린 열쇠는 공통 칸 30. 메모리, 백엔드 프로세스 1개).
- 3단계(app/muse_spec.py): 클립에서 [뮤즈에게 맡기기]로 만든 요청은 장면표·디자인을 spec으로 굳히고, 피드 항목에 follow·caption·
  scenes·fonts·samples 등을 더한다. 미디어 종류에 견본(s 제목·t 자막)과 글꼴(f·g, id = 요청 id)을 더하고, v는 spec 장면이 쓰는
  클립 소재 사진(처리본)도 낸다. 서명·Bearer·주인·취소·열쇠 바꾸기 규칙은 p·v와 같다.
- 로그에 미디어 서명이 남지 않게 logging_config.py가 경로를 가린다. Authorization 헤더는 어디에도 남기지 않는다.
"""

import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models, muse_spec
from app.ai.base import plain_body, strip_hashtag_marker
from app.auth import current_user
from app.config import get_settings
from app.db import get_session
from app.images import FaceBlurError, display_path

logger = logging.getLogger("app")
router = APIRouter(prefix="/api")

FEED_PATH = "/api/muse/feed"  # 정확히 이 경로만 공개
MEDIA_PREFIX = "/api/muse/media/"  # 이 접두사 아래만 공개
RESULTS_PATH = "/api/muse/results"  # 정확히 이 경로만 공개(POST, 2단계 결과 받기)
STATUS_PREFIX = "/api/muse/status/"  # 이 아래 한 단계만 공개(열쇠 없는 상태 주소)
STATUS_IP_LIMIT = 120  # 상태 주소: IP마다 분당
STATUS_ALL_LIMIT = 600  # 상태 주소: 전체 분당(헤더 위조로 IP 칸을 바꿔도 못 넘게)
MEDIA_TTL = 48 * 3600  # 미디어 서명 주소 유효 시간(초)
RATE_LIMIT = 30  # 피드: 열쇠마다 RATE_WINDOW초 안(틀린 열쇠의 공통 칸도 이 한도)
MEDIA_RATE_LIMIT = 300  # 미디어: 열쇠마다 따로(사진 많은 글도 피드 한 번 뒤 다 받게)
RATE_WINDOW = 60
COMMON_BUCKET = "-"  # 헤더가 없거나 틀린 열쇠가 같이 쓰는 칸
NOTE_MAX = 200
SENDABLE = (models.APPROVED, models.PUBLISHED)  # 완성된 글만 뮤즈로 보낸다
PUBLIC_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
NOT_FOUND = "Not Found"
UNAUTHORIZED = "Unauthorized"
OTHERS_FORBIDDEN = "다른 사람 글은 뮤즈로 보낼 수 없어요"
KIND_PHOTO, KIND_VIDEO = "p", "v"  # 글 사진 / 클립 소재(영상, 3단계부터 장면에 쓴 클립 소재 사진도)
SPEC_KINDS = (*muse_spec.SAMPLE_KINDS, *muse_spec.FONT_KINDS)  # 3단계: 견본 s·t(12-12 끝 강조 u), 글꼴 f·g(id = 요청 id, spec 있는 요청만)
_SIGNED = re.compile(r"([pvstufgw])(\d{1,12})\.(\d{1,12})\.([0-9a-f]{64})")
_BEARER = re.compile(r"Bearer ([A-Za-z0-9_-]{20,200})")
_STATUS_ID = re.compile(r"[A-Za-z0-9_-]{20,200}")
_INLINE_MARKERS = re.compile(r"\[(?:사진\d{1,3}|가게정보|지도|해시태그)\]")

_hits: dict[str, deque[float]] = {}
_hits_lock = Lock()
_SWEEP_EVERY = 60  # 빈 칸 치우기는 가끔만(부를 때마다 모든 칸을 돌지 않는다)
_last_sweep = 0.0


def is_public_path(path: str) -> bool:
    """로그인 쿠키 없이 넘기는 경로인가(main.py 미들웨어). 열쇠는 각 경로에서 확인한다."""
    if path.startswith(STATUS_PREFIX):
        rest = path[len(STATUS_PREFIX):]
        return bool(rest) and "/" not in rest
    return path in (FEED_PATH, RESULTS_PATH) or path.startswith(MEDIA_PREFIX)


# ---------------------------------------------------------------- 요청 제한

def reset_limits() -> None:
    with _hits_lock:
        _hits.clear()


def _sweep(now: float) -> None:
    """창이 지난 기록만 남은 칸을 지운다(_hits_lock 안에서, _SWEEP_EVERY초에 한 번)."""
    global _last_sweep
    if now - _last_sweep < _SWEEP_EVERY:
        return
    _last_sweep = now
    for key in list(_hits):
        entries = _hits[key]
        if not entries or entries[-1] <= now - RATE_WINDOW:
            del _hits[key]


def _allow(bucket: str, limit: int = RATE_LIMIT) -> bool:
    """이 칸의 요청을 하나 센다. 지난 RATE_WINDOW초에 limit번을 넘으면 False."""
    with _hits_lock:
        now = time.monotonic()
        _sweep(now)
        entries = _hits.setdefault(bucket, deque())
        while entries and entries[0] <= now - RATE_WINDOW:
            entries.popleft()
        if len(entries) >= limit:
            return False
        entries.append(now)
        return True


def _limited() -> JSONResponse:
    return JSONResponse({"detail": "잠시 후 다시 시도해 주세요"}, status_code=429,
                        headers={**PUBLIC_HEADERS, "Retry-After": str(RATE_WINDOW)})


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": NOT_FOUND}, status_code=404, headers=PUBLIC_HEADERS)


def _unauthorized() -> JSONResponse:
    return JSONResponse({"detail": UNAUTHORIZED}, status_code=401,
                        headers={**PUBLIC_HEADERS, "WWW-Authenticate": "Bearer"})


# ---------------------------------------------------------------- 열쇠·서명

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _secret_ok() -> bool:
    return len(get_settings().session_secret.encode()) >= 32


def _media_signature(token_hash: str, kind: str, media_id: int, expires: int) -> str:
    # 키는 SESSION_SECRET에서 "muse-media" 용도로 만들고 열쇠 해시를 섞는다(열쇠를 바꾸면 옛 주소도 막힌다).
    # 서명 대상에 종류(p|v)를 넣어 사진 서명으로 영상을(또는 반대로) 열 수 없다
    key = hmac.digest(get_settings().session_secret.encode(), b"muse-media:" + token_hash.encode(), "sha256")
    return hmac.new(key, f"{kind}{media_id}.{expires}".encode(), hashlib.sha256).hexdigest()


def signed_media_path(token_hash: str, kind: str, media_id: int, now: float | None = None) -> str:
    expires = int(now if now is not None else time.time()) + MEDIA_TTL
    return f"{MEDIA_PREFIX}{kind}{media_id}.{expires}.{_media_signature(token_hash, kind, media_id, expires)}"


def _active_token(session: Session, token_hash: str) -> models.MuseFeedToken | None:
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.token_hash == token_hash))
    if row is None or not row.enabled or not hmac.compare_digest(row.token_hash, token_hash):
        return None
    user = session.get(models.User, row.user_id)
    if user is None or user.disabled:
        return None
    return row


def _bearer_row(request: Request, session: Session) -> models.MuseFeedToken | None:
    """Authorization: Bearer <열쇠>가 켜진 열쇠면 그 행, 아니면 None(어떤 이유든 구별하지 않는다)."""
    match = _BEARER.fullmatch(request.headers.get("authorization", ""))
    if match is None:
        return None
    return _active_token(session, hash_token(match[1]))


# ---------------------------------------------------------------- 본문을 일반 글로

def body_text(body: str) -> str:
    """본문 서식 표시(## · [사진N] · [가게정보] · [지도] · ::: · ** · == · {색:…} · >)를 걷어 낸 일반 글."""
    text = plain_body(strip_hashtag_marker(body or ""), len(body or "") + 1)
    lines = [" ".join(_INLINE_MARKERS.sub(" ", line).split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


# ---------------------------------------------------------------- 글에 붙은 영상

def post_videos(session: Session, post: models.Post) -> list[models.ClipMedia]:
    """이 글의 클립(클립 주인 = 글 주인)에 올린 영상 중 변환이 끝난 것. 같은 파일은 한 번만, 올린 순서대로.

    처리본(`filename`, clips/media.py가 -map_metadata -1로 위치 정보 등을 지운 것)만 쓰고 원본(`source`)은 쓰지 않는다."""
    if post.owner_id is None:
        return []
    rows = session.scalars(
        select(models.ClipMedia).join(models.Clip, models.Clip.id == models.ClipMedia.clip_id)
        .where(models.Clip.post_id == post.id, models.Clip.owner_id == post.owner_id,
               models.ClipMedia.kind == "video", models.ClipMedia.status == models.MEDIA_READY,
               models.ClipMedia.filename != "")
        .order_by(models.ClipMedia.id)
    )
    seen: set[str] = set()
    result = []
    for item in rows:
        if item.filename in seen:
            continue
        seen.add(item.filename)
        result.append(item)
    return result


# ---------------------------------------------------------------- 공개 경로(로그인 쿠키 없음, Bearer 필요)

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite는 시간대를 버린다(저장은 UTC)
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _base_url(request: Request) -> str:
    return (get_settings().public_base_url.strip() or str(request.base_url)).rstrip("/")


@router.get("/muse/feed")
def muse_feed(request: Request, session: Session = Depends(get_session)):
    """이 열쇠 계정의 완성 글(approved·published)에 걸린 waiting 요청만 내보내고 taken으로 바꾼다."""
    row = _bearer_row(request, session)
    if not (_allow(f"feed:{row.token_hash}") if row is not None else _allow(COMMON_BUCKET)):
        return _limited()
    if row is None:
        return _unauthorized()
    if not _secret_ok():
        logger.warning("SESSION_SECRET이 짧아 뮤즈 피드를 낼 수 없음", extra={"stage": "muse_feed"})
        return _unauthorized()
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
        if item.shortform_id is not None:  # 숏폼 목소리 요청(12-21 #95)·목소리 먼저(12-23 #122): 글이 없다
            if muse_spec.is_narration(item.spec):
                entry = _narration().feed_entry(session, item, owner_id)  # 낡았으면 취소로 바꾸고 None
            else:
                entry = _shortform_entry(session, item, owner_id, base, row.token_hash)
            if entry is None:  # 영상이 준비되지 않았으면 이번에는 빼고 waiting 그대로 둔다
                continue
            items.append(entry)
            item.status = models.MUSE_TAKEN
            item.taken_at = now
            continue
        post = session.get(models.Post, item.post_id) if item.post_id is not None else None
        if post is None or post.owner_id != owner_id:  # 글 주인 = 열쇠 주인을 한 번 더 확인
            continue
        if post.status not in SENDABLE:  # 완성 글이 아니면 이번에는 빼고 waiting 그대로 둔다
            continue
        voice_request = muse_spec.kind_of(item.spec) == muse_spec.KIND_VOICE
        media = [] if voice_request else [{"kind": "photo", "url": base + signed_media_path(row.token_hash, KIND_PHOTO, photo.id),
                  "seconds": 0} for photo in post.photos]
        if not voice_request:
            media += [{"kind": "video", "url": base + signed_media_path(row.token_hash, KIND_VIDEO, video.id),
                       "seconds": round(float(video.seconds or 0), 2)} for video in post_videos(session, post)]
        entry = {
            "id": item.id,
            "title": post.title or "",
            "body_text": body_text(post.body),
            "place": post.place or "",
            "store_name": post.store_name or "",
            "store_address": post.store_address or "",
            "media": media,
            "request_note": item.note or "",
            "created_at": _iso(item.created_at),
        }
        if voice_request:  # 목소리 입히기: 써봄 영상 하나와 대본·장면 시간만(그림·자막은 바꾸지 않는다)
            entry.update(muse_spec.voice_feed_fields(
                item.spec, item.id,
                lambda kind, media_id: base + signed_media_path(row.token_hash, kind, media_id)))
        elif isinstance(item.spec, dict):  # 3단계: 클립에서 맡긴 요청은 굳힌 장면표·디자인을 그대로 따르게
            entry.update(muse_spec.feed_fields(
                item.spec, item.id,
                lambda kind, media_id: base + signed_media_path(row.token_hash, kind, media_id)))
        items.append(entry)
        item.status = models.MUSE_TAKEN
        item.taken_at = now
    row.last_read_at = now
    session.commit()
    logger.info(f"muse feed {len(items)} items", extra={"stage": "muse_feed"})
    return JSONResponse({"items": items}, headers=PUBLIC_HEADERS)


def _narration():
    """숏폼 목소리 먼저 모듈(app/shortform/narration.py가 이 모듈을 불러오므로 쓸 때 부른다)."""
    from app.shortform import narration

    return narration


def _shortform_ready(session: Session, item: models.MuseRequest, owner_id: int) -> models.Shortform | None:
    """숏폼 목소리 요청의 숏폼: 열쇠 주인 것이고, 완성 영상이 있고(목소리 없이), 요청한 뒤 영상을 다시 만들지 않았을 때만."""
    if item.shortform_id is None or not muse_spec.is_shortform(item.spec) or muse_spec.is_narration(item.spec):
        return None
    sf = session.get(models.Shortform, item.shortform_id)
    if sf is None or sf.owner_id != owner_id or muse_spec.shortform_voice_refusal(sf):
        return None
    if sf.video_path != (item.spec.get("video_stamp") or ""):
        return None
    return sf


def _shortform_entry(session: Session, item: models.MuseRequest, owner_id: int, base: str, token_hash: str) -> dict | None:
    """피드의 숏폼 목소리 항목: 기본 9칸(글 칸은 숏폼 제목·대본으로, 가게 칸은 비움) + 목소리 칸 + source."""
    sf = _shortform_ready(session, item, owner_id)
    if sf is None:
        return None
    entry = {
        "id": item.id,
        "title": sf.title or sf.topic or "",
        "body_text": str(item.spec.get("script") or ""),
        "place": "",
        "store_name": "",
        "store_address": "",
        "media": [],
        "request_note": item.note or "",
        "created_at": _iso(item.created_at),
    }
    entry.update(muse_spec.voice_feed_fields(
        item.spec, item.id, lambda kind, media_id: base + signed_media_path(token_hash, kind, media_id)))
    return entry


def _media_post(session: Session, kind: str, media_id: int, owner_id: int):
    """(글, 사진 또는 영상 행). 열쇠 주인의 것이 아니거나 조건이 안 맞으면 None."""
    if kind == KIND_PHOTO:
        photo = session.get(models.Photo, media_id)
        post = session.get(models.Post, photo.post_id) if photo is not None else None
        if post is None or post.owner_id != owner_id:
            return None
        return post, photo
    video = session.get(models.ClipMedia, media_id)
    clip = session.get(models.Clip, video.clip_id) if video is not None else None
    post = session.get(models.Post, clip.post_id) if clip is not None and clip.post_id is not None else None
    if post is None or post.owner_id != owner_id:
        return None
    if any(item.id == video.id for item in post_videos(session, post)):  # 주인·종류·변환 끝·중복 규칙 그대로
        return post, video
    # 3단계: 장면에 쓴 클립 소재 사진은 그 글의 열린 요청 spec이 가리킬 때만(처리본 filename만, 같은 주인 클립)
    if (video.kind == "photo" and video.status == models.MEDIA_READY and video.filename
            and clip.owner_id == post.owner_id and video.id in _spec_media_ids(session, post)):
        return post, video
    return None


def _spec_media_ids(session: Session, post: models.Post) -> set[int]:
    ids: set[int] = set()
    for spec in session.scalars(select(models.MuseRequest.spec).where(
            models.MuseRequest.post_id == post.id, models.MuseRequest.owner_id == post.owner_id,
            models.MuseRequest.status.in_(models.MUSE_OPEN))):
        ids |= muse_spec.media_refs(spec)
    return ids


def _voice_video(session: Session, request_id: int, owner_id: int):
    """목소리 요청의 써봄 완성 영상(w): 열쇠 주인의 열린 voice 요청이고 글이 완성 상태이며 영상을 다시 만들지 않았을 때만. 아니면 404."""
    item = session.get(models.MuseRequest, request_id)
    if item is None or item.owner_id != owner_id or item.status not in models.MUSE_OPEN:
        return _not_found()
    if muse_spec.kind_of(item.spec) != muse_spec.KIND_VOICE:
        return _not_found()
    if item.shortform_id is not None:  # 숏폼 목소리 요청(12-21 #95)
        sf = _shortform_ready(session, item, owner_id)
        return _send_video(sf.video_path) if sf is not None else _not_found()
    post = session.get(models.Post, item.post_id) if item.post_id is not None else None
    clip = session.get(models.Clip, item.clip_id) if item.clip_id else None
    if post is None or post.owner_id != owner_id or post.status not in SENDABLE:
        return _not_found()
    if clip is None or clip.owner_id != owner_id or not clip.video_path or clip.status != models.CLIP_DONE:
        return _not_found()
    if (clip.rendered_at.isoformat() if clip.rendered_at else "") != (item.spec.get("video_stamp") or ""):
        return _not_found()
    return _send_video(clip.video_path)


def _send_video(relative: str):
    """업로드 폴더 안의 완성 MP4(밖을 가리키거나 없으면 404)."""
    root = Path(get_settings().upload_dir)
    path = (root / relative).resolve()
    if not relative or not path.is_relative_to(root.resolve()) or not path.is_file():
        return _not_found()
    return FileResponse(path, media_type="video/mp4", headers=PUBLIC_HEADERS)


def _spec_media(session: Session, kind: str, request_id: int, owner_id: int):
    """견본(s·t)·글꼴(f·g): 열쇠 주인의 열린 요청이고 spec이 있고 글이 완성 상태일 때만. 아니면 404."""
    item = session.get(models.MuseRequest, request_id)
    if item is None or item.owner_id != owner_id or item.status not in models.MUSE_OPEN:
        return _not_found()
    if not isinstance(item.spec, dict) or not item.spec.get("scenes"):
        return _not_found()
    if muse_spec.kind_of(item.spec) != muse_spec.KIND_CLIP:  # 목소리 요청(voice·narration)에는 견본·글꼴이 없다
        return _not_found()
    post = session.get(models.Post, item.post_id)
    if post is None or post.owner_id != owner_id or post.status not in SENDABLE:
        return _not_found()
    if kind in muse_spec.FONT_KINDS:
        found = muse_spec.font_for(item.spec, kind)
        if found is None:
            return _not_found()
        return FileResponse(found[0], media_type=found[1], headers=PUBLIC_HEADERS)
    clip = session.get(models.Clip, item.clip_id) if item.clip_id else None
    clip_media = {media.id: media for media in clip.media} if clip is not None and clip.owner_id == owner_id else {}
    before = [photo.faces_found for photo in post.photos]
    try:
        path = muse_spec.sample_file(item, post, clip_media, kind)
        if [photo.faces_found for photo in post.photos] != before:
            session.commit()  # 얼굴 가림 파일을 이때 만들었으면 기록(안 하면 다음 요청이 다시 만들어 지문이 바뀐다)
    except muse_spec.SampleUnavailable:  # 최근 실패를 기억하는 동안: 그리지 않고 로그도 남기지 않는다
        logger.debug("muse sample skipped", extra={"job_id": item.id, "stage": "muse_sample"})
        return JSONResponse({"detail": "견본을 준비하지 못했어요"}, status_code=503, headers=PUBLIC_HEADERS)
    except (OSError, ValueError, FaceBlurError):
        logger.exception("muse sample failed", extra={"job_id": item.id, "stage": "muse_sample"})
        return JSONResponse({"detail": "견본을 준비하지 못했어요"}, status_code=503, headers=PUBLIC_HEADERS)
    return FileResponse(path, media_type="image/png", headers=PUBLIC_HEADERS)


@router.get("/muse/media/{signed}")
def muse_media(signed: str, request: Request, session: Session = Depends(get_session)):
    """서명 주소의 사진(p)·영상(v). Bearer 열쇠와 서명이 둘 다 맞아야 한다.

    사진은 모자이크·EXIF 제거된 파일(display_path), 영상은 변환이 끝난 처리본(filename)만 낸다."""
    row = _bearer_row(request, session)
    if not (_allow(f"media:{row.token_hash}", MEDIA_RATE_LIMIT) if row is not None else _allow(COMMON_BUCKET)):
        return _limited()
    if row is None or not _secret_ok():
        return _unauthorized()
    match = _SIGNED.fullmatch(signed)
    if match is None:
        return _not_found()
    kind, media_id, expires, signature = match[1], int(match[2]), int(match[3]), match[4]
    now = time.time()
    if not hmac.compare_digest(signature, _media_signature(row.token_hash, kind, media_id, expires)):
        return _not_found()
    if not (now < expires <= now + MEDIA_TTL + 60):
        return _not_found()
    if kind == muse_spec.VIDEO_KIND:
        return _voice_video(session, media_id, row.user_id)
    if kind in SPEC_KINDS:
        return _spec_media(session, kind, media_id, row.user_id)
    found = _media_post(session, kind, media_id, row.user_id)
    if found is None:
        return _not_found()
    post, media = found
    if post.status not in SENDABLE:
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
    root = Path(get_settings().upload_dir)
    if kind == KIND_VIDEO:
        path = (root / media.filename).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            return _not_found()
        return FileResponse(path, media_type="image/jpeg" if media.kind == "photo" else "video/mp4",
                            headers=PUBLIC_HEADERS)
    if not (root / media.filename).is_file():
        return _not_found()
    before = media.faces_found
    try:
        path = display_path(media, root)
    except FaceBlurError:
        logger.exception("face blur failed", extra={"job_id": post.id, "stage": "muse_media"})
        return JSONResponse({"detail": "사진을 준비하지 못했어요"}, status_code=503, headers=PUBLIC_HEADERS)
    if media.faces_found != before:
        session.commit()
    return FileResponse(path, media_type="image/jpeg", headers=PUBLIC_HEADERS)


# ---------------------------------------------------------------- 상태 주소(열쇠 없음)

def _client_ip(request: Request) -> str:
    """한도용 IP 칸: CF-Connecting-IP(없으면 접속 주소). IPv6는 /64로 묶어 한 칸."""
    raw = (request.headers.get("cf-connecting-ip") or "").strip()[:64] or (
        request.client.host if request.client else "-")
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return raw
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def bump_version(session: Session, user_id: int) -> None:
    """요청을 새로 보내거나 다시 보낼 때: 그 계정의 상태 버전을 1 올린다(커밋은 부르는 쪽이)."""
    row = session.scalar(select(models.MuseStatus).where(models.MuseStatus.user_id == user_id).with_for_update())
    if row is None:
        session.add(models.MuseStatus(user_id=user_id, version=1))
    else:
        row.version = (row.version or 0) + 1


@router.get("/muse/status/{status_id}")
def muse_status(status_id: str, request: Request, session: Session = Depends(get_session)):
    """{version, pending}만. 뮤즈의 가벼운 확인 스크립트가 30초~1분마다 보고, 바뀔 때만 피드를 읽는다.

    한도: IP 칸(분당 120)은 모든 요청, 전체 칸(분당 600)은 맞는 id 요청만 센다(모르는 id를 쏟아부어 남의 확인을 막지 못하게)."""
    if not _allow(f"status-ip:{_client_ip(request)}", STATUS_IP_LIMIT):
        return _limited()
    if _STATUS_ID.fullmatch(status_id) is None:
        return _not_found()
    status_hash = hash_token(status_id)
    row = session.scalar(select(models.MuseStatus).where(models.MuseStatus.status_hash == status_hash))
    if row is None or not hmac.compare_digest(row.status_hash or "", status_hash):
        return _not_found()
    if not _allow("status-all", STATUS_ALL_LIMIT):
        return _limited()
    user = session.get(models.User, row.user_id)
    if user is None or user.disabled:
        return _not_found()
    pending = session.scalar(select(func.count()).select_from(models.MuseRequest).where(
        models.MuseRequest.owner_id == row.user_id, models.MuseRequest.status == models.MUSE_WAITING)) or 0
    return JSONResponse({"version": int(row.version or 0), "pending": int(pending)}, headers=PUBLIC_HEADERS)


# ---------------------------------------------------------------- 로그인 필요

class MuseSend(BaseModel):
    note: str = Field(default="", max_length=NOTE_MAX)


def result_view(row: models.MuseResult) -> dict:
    """뮤즈 결과 영상 하나(파일 경로는 내지 않는다. 보기·내려받기는 GET /api/muse/results/{id}/file)."""
    return {"id": row.id, "variant": row.variant, "seconds": row.seconds, "size_bytes": row.size_bytes,
            "width": row.width, "height": row.height, "updated_at": _iso(row.updated_at)}


def request_view(item: models.MuseRequest | None, *, post_title: str | None = None) -> dict | None:
    if item is None:
        return None
    view = {"id": item.id, "post_id": item.post_id, "status": item.status, "note": item.note or "",
            "clip_id": item.clip_id, "shortform_id": item.shortform_id, "has_spec": isinstance(item.spec, dict),
            "kind": muse_spec.kind_of(item.spec), "voice": (item.spec or {}).get("voice") or "",
            "subs_only": isinstance(item.spec, dict) and item.spec.get("outputs") == muse_spec.OUTPUTS, "notes": item.notes or "",
            "created_at": _iso(item.created_at), "taken_at": _iso(item.taken_at), "updated_at": _iso(item.updated_at),
            "results": [result_view(row) for row in sorted(
                item.results, key=lambda row: models.MUSE_VARIANTS.index(row.variant))]}
    if post_title is not None:
        view["post_title"] = post_title
    return view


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
    """자기 글만, 완성 글(approved·published)이고 본문이 있어야 한다. 이미 대기 중이거나 가져간 요청이 있으면 409."""
    post = _own_post(session, post_id, user, lock=True)  # 글 행을 잠가 같은 글 두 번 보내기를 막는다(Postgres)
    if post.status not in SENDABLE:
        raise HTTPException(400, "승인했거나 올린 글만 뮤즈로 보낼 수 있어요")
    if not (post.body or "").strip():
        raise HTTPException(400, "본문이 있는 글만 뮤즈로 보낼 수 있어요")
    if _open_request(session, post.id) is not None:
        raise HTTPException(409, "이미 뮤즈로 보낸 글이에요")
    item = models.MuseRequest(post_id=post.id, owner_id=user.id, status=models.MUSE_WAITING,
                              note=data.note.strip()[:NOTE_MAX])
    session.add(item)
    bump_version(session, user.id)
    session.commit()
    logger.info("muse request created", extra={"job_id": post.id, "stage": "muse"})
    return {"request": request_view(item)}


NOT_CONNECTED = "뮤즈 연결 안 됨 — 계정 화면에서 열쇠를 만들어 주세요"


def connected(session: Session, user_id: int) -> bool:
    """켜진 피드 열쇠가 있는가(없으면 뮤즈가 읽어 갈 수 없다)."""
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == user_id))
    return bool(row and row.enabled)


def entrust_clip(session: Session, clip: models.Clip, user: models.User, note: str = "") -> models.MuseRequest:
    """3단계 [뮤즈에게 맡기기]: 지금 클립의 장면표·디자인을 spec으로 굳혀 새 요청을 만든다(커밋까지).

    같은 클립의 아직 안 가져간(waiting) 요청이 있으면 그것을 취소하고 새 spec으로 다시 낸다.
    뮤즈가 가져간(taken) 요청이나 다른 클립·예전 방식의 열린 요청이 있으면 409(한 글에 열린 요청은 하나)."""
    if clip.post_id is None or session.get(models.Post, clip.post_id) is None:
        raise HTTPException(409, "글이 지워져서 뮤즈에게 맡길 수 없어요")
    post = _own_post(session, clip.post_id, user, lock=True)
    if post.status not in SENDABLE:
        raise HTTPException(400, "승인했거나 올린 글만 뮤즈에게 맡길 수 있어요")
    if not (post.body or "").strip():
        raise HTTPException(400, "본문이 있는 글만 뮤즈에게 맡길 수 있어요")
    if not connected(session, user.id):
        raise HTTPException(409, NOT_CONNECTED)
    try:
        spec = muse_spec.build(clip, post, clip.music.title if clip.music else "")
    except muse_spec.SpecError as error:
        raise HTTPException(400, str(error)) from None
    current = _open_request(session, post.id)
    if current is not None:
        if current.clip_id != clip.id:
            raise HTTPException(409, "이 글은 이미 뮤즈로 보낸 요청이 있어요. 클립 목록의 뮤즈 요청에서 취소한 뒤 맡겨 주세요")
        if current.status != models.MUSE_WAITING:
            raise HTTPException(409, "뮤즈가 이 클립을 만드는 중이에요. 결과가 오거나 취소한 뒤 다시 맡겨 주세요")
        current.status = models.MUSE_CANCELLED  # 아직 안 가져갔으니 새 장면표로 바꿔 낸다
    item = models.MuseRequest(post_id=post.id, owner_id=user.id, status=models.MUSE_WAITING,
                              note=(note or "").strip()[:NOTE_MAX], clip_id=clip.id, spec=spec)
    session.add(item)
    bump_version(session, user.id)
    session.commit()
    logger.info("muse clip entrusted", extra={"job_id": f"clip-{clip.id}", "stage": "muse"})
    return item


VOICE_OPEN_CONFLICT = "뮤즈가 이 클립으로 만드는 중이에요. 결과가 오거나 취소한 뒤 다시 맡겨 주세요"


def recorded_voice_reason(clip: models.Clip) -> str:
    """5·6단계로 녹음한 목소리가 들어 있으면 막는 까닭(없으면 빈 글)."""
    if clip.voice_status == "ready":
        return "녹음한 목소리가 들어 있어 목소리를 더 입힐 수 없어요. 목소리 없이 다시 만든 뒤 맡겨 주세요"
    return ""


def last_voice(session: Session, user_id: int) -> str:
    """내 가장 최근 목소리 요청의 voice(없으면 기본값). DB 칸 없이 spec JSON에서 읽는다."""
    for spec in session.scalars(select(models.MuseRequest.spec).where(models.MuseRequest.owner_id == user_id)
                                .order_by(models.MuseRequest.id.desc()).limit(50)):
        if (muse_spec.kind_of(spec) == muse_spec.KIND_VOICE and not muse_spec.is_shortform(spec)  # 숏폼에서 고른 것은 클립에 새지 않는다
                and spec.get("voice") in muse_spec.VOICES):
            return spec["voice"]
    return muse_spec.DEFAULT_VOICE


def shortform_default_voice(session: Session, sf: models.Shortform) -> str:
    """숏폼 목소리 기본값: 이 편에 이미 맡긴 요청이 있으면 그 목소리(이름이 안 적힌 옛 요청은 SHORTFORM_LEGACY_VOICE),
    없으면 SHORTFORM_DEFAULT_VOICE(클립·다른 숏폼에서 고른 지난 목소리는 보지 않는다)."""
    latest = session.scalar(select(models.MuseRequest.spec).where(models.MuseRequest.shortform_id == sf.id)
                            .order_by(models.MuseRequest.id.desc()).limit(1))
    if isinstance(latest, dict):
        voice = latest.get("voice") or muse_spec.SHORTFORM_LEGACY_VOICE
        if voice in muse_spec.SHORTFORM_VOICES:
            return voice
    return muse_spec.SHORTFORM_DEFAULT_VOICE


def entrust_voice(session: Session, clip: models.Clip, user: models.User, voice: str, note: str = "") -> models.MuseRequest:
    """[뮤즈에게 목소리 입히기]: 완성된 써봄 영상과 대본·장면 시간을 굳혀 kind=voice 요청을 만든다(커밋까지).

    같은 클립의 아직 안 가져간 voice 요청은 취소하고 새로 낸다. 그 밖의 열린 요청(가져감, 다른 클립, 자막 요청)이 있으면 409."""
    if clip.post_id is None or session.get(models.Post, clip.post_id) is None:
        raise HTTPException(409, "글이 지워져서 뮤즈에게 맡길 수 없어요")
    post = _own_post(session, clip.post_id, user, lock=True)
    if post.status not in SENDABLE:
        raise HTTPException(400, "승인했거나 올린 글만 뮤즈에게 맡길 수 있어요")
    if not connected(session, user.id):
        raise HTTPException(409, NOT_CONNECTED)
    reason = recorded_voice_reason(clip)
    if reason:
        raise HTTPException(409, reason)
    try:
        spec = muse_spec.build_voice(clip, voice)
    except muse_spec.SpecError as error:
        raise HTTPException(400, str(error)) from None
    current = _open_request(session, post.id)
    if current is not None:
        if current.clip_id != clip.id or muse_spec.kind_of(current.spec) != muse_spec.KIND_VOICE:
            raise HTTPException(409, "이 글은 이미 뮤즈로 보낸 요청이 있어요. 클립 목록의 뮤즈 요청에서 취소한 뒤 맡겨 주세요")
        if current.status != models.MUSE_WAITING:
            raise HTTPException(409, VOICE_OPEN_CONFLICT)
        current.status = models.MUSE_CANCELLED
    item = models.MuseRequest(post_id=post.id, owner_id=user.id, status=models.MUSE_WAITING,
                              note=(note or "").strip()[:NOTE_MAX], clip_id=clip.id, spec=spec)
    session.add(item)
    bump_version(session, user.id)
    session.commit()
    logger.info("muse voice entrusted", extra={"job_id": f"clip-{clip.id}", "stage": "muse"})
    return item


# ---------------------------------------------------------------- 숏폼 목소리(12-21 #95)

SHORTFORM_STALE = "영상을 다시 만들었거나 목소리를 넣어 이 요청의 영상을 뮤즈가 받을 수 없어요. 새로 맡겨 주세요"


NARRATION_OPEN = "뮤즈에게 맡긴 목소리 요청이 열려 있어요. 그림·목소리 탭에서 취소한 뒤 맡겨 주세요"


def _open_shortform_request(session: Session, shortform_id: int) -> models.MuseRequest | None:
    """이 편의 열린 요청(한 편에 하나). 목소리 먼저(#122)는 받아서 검사하는 동안(received·checking)도 열린 것으로 본다."""
    return session.scalar(select(models.MuseRequest).where(
        models.MuseRequest.shortform_id == shortform_id,
        models.MuseRequest.status.in_((*models.MUSE_OPEN, models.MUSE_RECEIVED, models.MUSE_CHECKING))).limit(1))


def entrust_shortform_voice(session: Session, sf: models.Shortform, user: models.User, voice: str,
                            note: str = "") -> models.MuseRequest:
    """숏폼 [뮤즈에게 목소리 입히기]: 목소리 없이 만든 완성 영상과 대본·장면 시간을 굳혀 kind=voice 요청을 만든다(커밋까지).
    클립 entrust_voice와 같은 규칙: 아직 안 가져간 요청은 취소하고 새로 내고, 가져간 요청이 있으면 409. 숏폼 상태는 바꾸지 않는다."""
    if sf.owner_id != user.id:
        raise HTTPException(403, "다른 사람 숏폼은 볼 수만 있어요")
    if not connected(session, user.id):
        raise HTTPException(409, NOT_CONNECTED)
    try:
        spec = muse_spec.build_shortform_voice(sf, voice)
    except muse_spec.SpecError as error:
        status = 400 if str(error).startswith("모르는") else 409
        raise HTTPException(status, str(error)) from None
    from app.shortform import narration

    stale_files = narration.close_stale(session, sf)  # 완성했거나 대본을 고쳐 낡은 목소리 먼저 요청(#122)은 막지 않게 닫는다
    current = _open_shortform_request(session, sf.id)
    if current is not None:
        if muse_spec.is_narration(current.spec):
            raise HTTPException(409, NARRATION_OPEN)
        if current.status != models.MUSE_WAITING:
            raise HTTPException(409, "뮤즈가 이 숏폼으로 만드는 중이에요. 결과가 오거나 취소한 뒤 다시 맡겨 주세요")
        current.status = models.MUSE_CANCELLED
    item = models.MuseRequest(post_id=None, shortform_id=sf.id, owner_id=user.id, status=models.MUSE_WAITING,
                              note=(note or "").strip()[:NOTE_MAX], spec=spec)
    session.add(item)
    bump_version(session, user.id)
    session.commit()
    narration.unlink(stale_files)
    logger.info("muse shortform voice entrusted", extra={"job_id": f"shortform-{sf.id}", "stage": "muse"})
    return item


def expire_shortform_voice(session: Session, sf: models.Shortform) -> list[int]:
    """새 영상(sf.video_path)을 저장하는 트랜잭션에서 부른다(#126, 커밋은 부르는 쪽). 예전 영상으로 만든 목소리 요청은 취소로
    닫아 늦게 온 결과를 받지 않고, 받아 둔 목소리 판 행을 지운다. 목소리 먼저(#122) 요청은 건드리지 않는다.
    커밋한 뒤 remove_request_disk로 파일을 지울 요청 id들을 돌려준다."""
    items = session.scalars(select(models.MuseRequest).where(models.MuseRequest.shortform_id == sf.id)
                            .with_for_update().execution_options(populate_existing=True)).all()
    stale = [item for item in items if _is_voice(item) and (item.spec or {}).get("video_stamp") != sf.video_path]
    removed, changed = [], False
    for item in stale:
        if item.status != models.MUSE_CANCELLED:
            item.status, changed = models.MUSE_CANCELLED, True
        if item.results:
            item.results.clear()
            removed.append(item.id)
    if (changed or removed) and sf.owner_id is not None:
        bump_version(session, sf.owner_id)
    return removed


def shortform_voice_view(session: Session, sf: models.Shortform) -> dict:
    """숏폼 화면의 뮤즈 목소리 칸: {request(가장 최근 요청, 취소 포함), result(결과가 있는 가장 최근 요청), stale(최근 요청의 영상이
    지금 영상과 다름 → 뮤즈가 받을 수 없다), result_stale(받은 목소리 판이 지금 영상보다 먼저 만든 영상 기준),
    blocked(맡길 수 없는 까닭), last(지난번 고른 목소리)}."""
    rows = [item for item in session.scalars(select(models.MuseRequest).where(models.MuseRequest.shortform_id == sf.id)
                                             .order_by(models.MuseRequest.id.desc()).limit(50))
            if _is_voice(item)]  # 목소리 먼저(#122) 요청은 따로 보인다(narration.view)
    latest = rows[0] if rows else None
    if (latest is not None and latest.status == models.MUSE_CANCELLED
            and (latest.spec or {}).get("video_stamp") != sf.video_path):
        latest = None  # 예전 영상의 닫힌 요청은 "취소했어요"로 남기지 않는다(#126, 고른 목소리는 last가 기억한다)
    with_result = next((item for item in rows if item.results), None)
    stale = bool(latest is not None and latest.status in models.MUSE_OPEN
                 and _shortform_ready(session, latest, sf.owner_id) is None)
    result_stale = bool(with_result is not None and (with_result.spec or {}).get("video_stamp") != sf.video_path)
    return {"request": request_view(latest), "result": request_view(with_result), "stale": stale, "result_stale": result_stale,
            "blocked": muse_spec.shortform_voice_refusal(sf),
            "last": shortform_default_voice(session, sf)}


def shortform_requests(session: Session, shortform_id: int) -> list[models.MuseRequest]:
    """숏폼을 지우기 전에: 그 숏폼의 뮤즈 요청들(drop_requests·remove_request_disk로 결과 파일까지 지운다)."""
    return list(session.scalars(select(models.MuseRequest).where(models.MuseRequest.shortform_id == shortform_id)
                                .with_for_update()))


def drop_requests(session: Session, items: list[models.MuseRequest], user_id: int) -> list[int]:
    """요청들을 지운다(뮤즈 지우기·클립 지우기 공용, 커밋은 부르는 쪽). 지운 요청 id들.

    대기·가져감이면 먼저 취소로 바꾼 같은 트랜잭션에서 행과 결과 행(ORM cascade)을 지운다.
    파일은 커밋이 끝난 뒤 remove_request_disk로 지운다(커밋이 실패하면 파일은 남는다)."""
    opened = [item for item in items if item.status in models.MUSE_OPEN]
    for item in opened:
        item.status = models.MUSE_CANCELLED
    if opened:
        session.flush()
    ids = [item.id for item in items]
    for item in items:
        session.delete(item)
    if ids:
        bump_version(session, user_id)
    return ids


def remove_request_disk(request_ids: list[int]) -> None:
    """커밋 뒤: 지운 요청들의 muse/<id>/ 폴더(결과 영상·견본·임시 파일)를 지운다(업로드 폴더 안일 때만)."""
    muse_results.remove_request_files(request_ids)
    for request_id in request_ids:
        muse_spec.remove_samples(request_id)


def _is_voice(item: models.MuseRequest) -> bool:
    return muse_spec.kind_of(item.spec) == muse_spec.KIND_VOICE


def clip_requests(session: Session, clip_ids: list[int], *, voice: bool = False) -> dict[int, dict]:
    """클립마다 가장 최근 뮤즈 요청(취소 포함, 클립 화면·목록의 진행 상태). voice=True면 목소리 요청만, 아니면 그 밖의 요청."""
    if not clip_ids:
        return {}
    latest: dict[int, dict] = {}
    for item in session.scalars(select(models.MuseRequest).where(models.MuseRequest.clip_id.in_(clip_ids))
                                .order_by(models.MuseRequest.id.desc())):
        if _is_voice(item) == voice:
            latest.setdefault(item.clip_id, request_view(item))
    return latest


def clip_result_requests(session: Session, clip_ids: list[int], *, voice: bool = False) -> dict[int, dict]:
    """클립마다 결과 영상이 있는 가장 최근 요청(읽기 전용, 목록의 써봄/뮤즈 비교). 취소·결과 없는 요청은 건너뛴다."""
    if not clip_ids:
        return {}
    latest: dict[int, dict] = {}
    for item in session.scalars(select(models.MuseRequest).where(models.MuseRequest.clip_id.in_(clip_ids))
                                .order_by(models.MuseRequest.id.desc())):
        if item.clip_id not in latest and item.results and _is_voice(item) == voice:
            latest[item.clip_id] = request_view(item)
    return latest


LISTED = (models.MUSE_WAITING, models.MUSE_TAKEN, models.MUSE_DONE)
LIST_MAX = 100


@router.get("/muse/requests")
def list_requests(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """{requests: [...]} — 내 요청(대기·가져감·완료, 최근 것부터) + 글 제목 + 결과. 취소한 것은 빼고 낸다."""
    rows = session.execute(
        select(models.MuseRequest, models.Post.title)
        .join(models.Post, models.Post.id == models.MuseRequest.post_id)
        .where(models.MuseRequest.owner_id == user.id, models.Post.owner_id == user.id,
               models.MuseRequest.status.in_(LISTED))
        .order_by(models.MuseRequest.id.desc())
        .limit(LIST_MAX)
    ).all()
    return {"requests": [request_view(item, post_title=title or "") for item, title in rows]}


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
    """뮤즈가 가져갔거나(taken) 결과를 돌려준(done) 요청을 다시 대기(waiting)로 돌린다. 받은 결과는 그대로 둔다."""
    item = _own_request(session, request_id, user)
    if muse_spec.is_narration(item.spec):  # 굳힌 대본이 낡았을 수 있고 검사 차례도 있어 새로 맡긴다
        raise HTTPException(409, "이 목소리 요청은 숏폼 화면의 [뮤즈에게 맡기기]를 써 주세요")
    if item.status not in (models.MUSE_TAKEN, models.MUSE_DONE):
        raise HTTPException(409, "뮤즈가 가져갔거나 완료한 요청만 다시 보낼 수 있어요")
    other = (_open_shortform_request(session, item.shortform_id) if item.shortform_id is not None
             else _open_request(session, item.post_id))
    if other is not None and other.id != item.id:
        raise HTTPException(409, "이 글은 이미 뮤즈로 보낸 요청이 있어요")
    if item.shortform_id is not None and _shortform_ready(session, item, user.id) is None:
        raise HTTPException(409, SHORTFORM_STALE)
    item.status = models.MUSE_WAITING
    item.taken_at = None
    bump_version(session, user.id)
    session.commit()
    return {"request": request_view(item)}


@router.delete("/muse/requests/{request_id}", status_code=204)
def delete_request(request_id: int, user: models.User = Depends(current_user),
                   session: Session = Depends(get_session)) -> Response:
    """뮤즈 요청 지우기(주인만, 남의 것·없는 것은 404). 대기·가져감이면 먼저 취소로 바꾼 같은 트랜잭션에서 행과 결과 행을 지운다.

    커밋이 끝난 뒤에 muse/<id>/ 폴더(결과 영상·견본·임시 파일)를 지운다(업로드 폴더 안일 때만)."""
    item = session.get(models.MuseRequest, request_id, with_for_update=True)
    if item is None or item.owner_id != user.id:
        raise HTTPException(404, "요청을 찾을 수 없습니다")
    ids = drop_requests(session, [item], user.id)
    session.commit()
    remove_request_disk(ids)
    logger.info("muse request deleted", extra={"job_id": request_id, "stage": "muse"})
    return Response(status_code=204)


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
    """새 열쇠 만들기(있으면 바꾸기: 옛 열쇠와 옛 미디어 주소는 바로 막힌다). 원문은 이 응답에서 한 번만 준다."""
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
    return _no_store({**_token_view(row), "token": token, "feed_path": FEED_PATH})


@router.delete("/muse/token")
def disable_token(user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    """열쇠 끄기. 피드·미디어 주소가 모두 401이 된다(다시 쓰려면 새로 만들기)."""
    row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == user.id))
    if row is not None and row.enabled:
        row.enabled = False
        session.commit()
        logger.info("muse token disabled", extra={"stage": "muse"})
    return _no_store(_token_view(row))


# ---------------------------------------------------------------- 상태 주소 관리(로그인 필요)

def _status_view(row: models.MuseStatus | None) -> dict:
    return {"exists": bool(row and row.status_hash), "created_at": _iso(row.created_at) if row else None}


@router.get("/muse/status-id")
def get_status_id(user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    """{exists, created_at}. 상태 주소 원문은 다시 보여 주지 않는다(보려면 새로 만들기)."""
    row = session.scalar(select(models.MuseStatus).where(models.MuseStatus.user_id == user.id))
    return _no_store(_status_view(row))


@router.post("/muse/status-id")
def create_status_id(user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    """상태 주소 만들기·새로 만들기(옛 주소는 바로 404). 열쇠와 따로 동작한다. 원문은 이 응답에서 한 번만."""
    status_id = secrets.token_urlsafe(32)
    row = session.scalar(select(models.MuseStatus).where(models.MuseStatus.user_id == user.id).with_for_update())
    if row is None:
        row = models.MuseStatus(user_id=user.id, version=0)
        session.add(row)
    row.status_hash = hash_token(status_id)
    row.created_at = _now()
    session.commit()
    logger.info("muse status id set", extra={"stage": "muse"})
    return _no_store({**_status_view(row), "status_id": status_id, "status_path": STATUS_PREFIX + status_id})


# 2단계 결과 받기(POST /api/muse/results, GET /api/muse/results/{id}/file). muse_results가 이 모듈을 쓰므로 맨 끝에서 붙인다
from app import muse_results  # noqa: E402

router.include_router(muse_results.router)
