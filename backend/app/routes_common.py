"""여러 구역(글, 문체, 카드뉴스)이 같이 쓰는 도우미와 상수, 상태 확인 API, Codex 로그인 API.

경로는 app/routes.py가 묶는다. 구역 파일(posts_api, style_api, collections_api)은 이 파일만 가져다 쓰고
서로는 가져다 쓰지 않는다(순환 import 방지).
"""
import logging
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import true
from sqlalchemy.orm import Session
from pydantic import BaseModel

from app import models, worker_state
from app.ai import codex_login
from app.auth import admin_user, current_user
from app.config import get_settings
from app.db import check_db, get_session


settings = get_settings()
logger = logging.getLogger("app")
router = APIRouter(prefix="/api")


def _upload_root() -> Path:
    return Path(settings.upload_dir)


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


COVER_RANDOM = "random"


# 그림 만들기(대표 이미지·카드뉴스)는 한 번에 하나만. 사진을 원래 크기로 여러 장 메모리에 올리는 일이라
# 두 요청이 겹치면 서버 백엔드의 메모리 한도(1GB)에 닿을 수 있다(리팩토링 점검 1절 9번). 사용자는 2명이라 기다림은 짧다
_RENDER_LOCK = threading.BoundedSemaphore(1)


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
