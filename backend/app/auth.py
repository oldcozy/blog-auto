"""개인용 비밀번호 잠금과 서명 쿠키. 인증 판단은 백엔드에서만 한다."""

import hashlib
import hmac
import logging
import secrets
import time
from collections import deque
from threading import Lock

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.config import get_settings

COOKIE_NAME = "blog_auto_session"
FAILURE_LIMIT = 5
FAILURE_WINDOW = 60
_failures: deque[float] = deque()
_failure_lock = Lock()
logger = logging.getLogger("app")
router = APIRouter(prefix="/api")


def _signature(payload: str) -> str:
    settings = get_settings()
    # 비밀번호를 바꾸면 이전 세션도 무효화한다.
    key = hmac.digest(settings.session_secret.encode(), settings.app_password.encode(), "sha256")
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def create_session() -> str:
    now = int(time.time())
    payload = f"{now}.{now + get_settings().session_days * 86400}.{secrets.token_hex(16)}"
    return f"{payload}.{_signature(payload)}"


def authenticated(request: Request) -> bool:
    if not get_settings().app_password:
        return True
    token = request.cookies.get(COOKIE_NAME, "")
    if len(token) > 256:
        return False
    try:
        issued, expires, nonce, signature = token.split(".")
        payload = f"{issued}.{expires}.{nonce}"
        now = time.time()
        return (
            hmac.compare_digest(signature, _signature(payload))
            and int(issued) <= now < int(expires)
            and 0 < int(expires) - int(issued) <= get_settings().session_days * 86400
        )
    except (ValueError, TypeError):
        return False


class LoginInput(BaseModel):
    password: str = Field(max_length=4096)


@router.get("/session")
def session(request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"authenticated": authenticated(request), "locked": bool(get_settings().app_password)}


@router.post("/login")
def login(data: LoginInput, response: Response) -> dict:
    settings = get_settings()
    response.headers["Cache-Control"] = "no-store"
    if not settings.app_password:
        return {"authenticated": True, "locked": False}
    # 한 사람용 서비스이므로 전체 로그인 실패를 제한한다. 프록시 헤더를 신뢰하지 않는다.
    with _failure_lock:
        now = time.monotonic()
        while _failures and _failures[0] <= now - FAILURE_WINDOW:
            _failures.popleft()
        if len(_failures) >= FAILURE_LIMIT:
            logger.warning("로그인 시도 제한", extra={"stage": "auth"})
            raise HTTPException(429, "잠시 후 다시 시도해 주세요", headers={"Retry-After": str(FAILURE_WINDOW)})
        if not hmac.compare_digest(data.password.encode(), settings.app_password.encode()):
            _failures.append(now)
            logger.warning("로그인 실패", extra={"stage": "auth"})
            raise HTTPException(401, "비밀번호가 맞지 않습니다")
        _failures.clear()
    response.set_cookie(
        COOKIE_NAME, create_session(), max_age=settings.session_days * 86400,
        httponly=True, secure=settings.session_cookie_secure, samesite="lax", path="/",
    )
    return {"authenticated": True, "locked": True}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True,
                           secure=get_settings().session_cookie_secure, samesite="lax")
    return {"authenticated": not bool(get_settings().app_password)}
