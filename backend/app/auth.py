"""계정 로그인과 서명 쿠키, 현재 사용자, 계정 관리 API(docs/tasks/accounts.md). 인증 판단은 백엔드에서만 한다.

모드
- 로그인: 실제 계정이 하나라도 있으면 아이디·비밀번호로 로그인해야 한다.
- 첫 관리자 필요: 계정이 없고 APP_PASSWORD가 설정되어 있으면 모든 API를 막고 `setup_required`를 알린다.
  예전의 APP_PASSWORD 단일 비밀번호 로그인은 없앴다(서버에서 `python -m app.users create ... --admin`).
- 잠금 해제(개발·테스트): 계정도 APP_PASSWORD도 없으면 자동으로 만든 기본 사용자(users.LOCAL_USERNAME) 하나로 동작한다.

쿠키: "v1.<user id>.<발급>.<만료>.<난수>.<서명>". 서명 키는 SESSION_SECRET과 그 계정의 비밀번호 해시로 만들므로
비밀번호를 바꾸면 그 계정의 기존 세션이 모두 무효가 된다. 사용 중지 계정은 쿠키가 있어도 막는다.
"""

import hashlib
import hmac
import logging
import secrets
import time
from collections import deque
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import models, users
from app.config import get_settings
from app.db import SessionLocal, get_session

COOKIE_NAME = "blog_auto_session"
COOKIE_VERSION = "v1"
FAILURE_LIMIT = 5  # 접속자+아이디별, FAILURE_WINDOW초 안
IP_FAILURE_LIMIT = 20  # 접속자별
GLOBAL_FAILURE_LIMIT = 100  # 전체(여러 곳에서 한꺼번에 두드릴 때의 비상 제한)
FAILURE_WINDOW = 60
_failures: dict[str, deque[float]] = {}  # "접속자|아이디" 또는 "접속자" → 실패 시각
_global_failures: deque[float] = deque()
_failure_lock = Lock()
CF_IP_HEADER = "cf-connecting-ip"
logger = logging.getLogger("app")
router = APIRouter(prefix="/api")

SETUP_MESSAGE = ("아직 계정이 없어요. 서버에서 첫 관리자를 만들어 주세요: "
                 "docker compose exec backend python -m app.users create --username <아이디> --display-name <이름> --admin")
SECRET_MESSAGE = "서버의 SESSION_SECRET을 32바이트 이상으로 설정해야 로그인할 수 있어요"


def reset_failures() -> None:
    with _failure_lock:
        _failures.clear()
        _global_failures.clear()


def via_cloudflare(request: Request) -> bool:
    """Cloudflare Tunnel로 바깥에서 들어온 요청인가(TRUST_CF_CONNECTING_IP=true일 때만 판단)."""
    return get_settings().trust_cf_connecting_ip and bool(request.headers.get(CF_IP_HEADER, "").strip())


def client_ip(request: Request) -> str:
    """로그인 제한에 쓸 접속자. 터널 뒤에서는 Cloudflare가 덮어쓰는 Cf-Connecting-Ip, 아니면 직접 연결한 곳
    (프런트 컨테이너를 거치므로 보통 모두 같은 값 = 예전의 '전체' 제한과 같다)."""
    if via_cloudflare(request):
        return request.headers[CF_IP_HEADER].strip()[:64]
    return request.client.host if request.client else "-"


def _failure_keys(ip: str, username: str) -> list[str]:
    return [f"{ip}|{username}", ip]


def check_failure_limit(ip: str, username: str) -> None:
    """실패가 너무 많으면 429. 접속자+아이디 5회, 접속자 20회, 전체 100회(분당)."""
    with _failure_lock:
        now = time.monotonic()
        _prune(_global_failures, now)
        for key in list(_failures):
            _prune(_failures[key], now)
            if not _failures[key]:
                del _failures[key]
        pair, mine = (_failures.get(key, ()) for key in _failure_keys(ip, username))
        if len(pair) >= FAILURE_LIMIT or len(mine) >= IP_FAILURE_LIMIT or len(_global_failures) >= GLOBAL_FAILURE_LIMIT:
            logger.warning("로그인 시도 제한", extra={"stage": "auth"})
            raise HTTPException(429, "잠시 후 다시 시도해 주세요", headers={"Retry-After": str(FAILURE_WINDOW)})


def record_failure(ip: str, username: str) -> None:
    with _failure_lock:
        now = time.monotonic()
        for key in _failure_keys(ip, username):
            _failures.setdefault(key, deque()).append(now)
        _global_failures.append(now)


def clear_failures(ip: str, username: str) -> None:
    with _failure_lock:
        _failures.pop(f"{ip}|{username}", None)


# ---------------------------------------------------------------- 쿠키

def _secret_ok() -> bool:
    return len(get_settings().session_secret.encode()) >= 32


def _signature(user: models.User, payload: str) -> str:
    key = hmac.digest(get_settings().session_secret.encode(), b"user-session:" + user.password_hash.encode(), "sha256")
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def create_session(user: models.User) -> str:
    now = int(time.time())
    payload = f"{COOKIE_VERSION}.{user.id}.{now}.{now + get_settings().session_days * 86400}.{secrets.token_hex(16)}"
    return f"{payload}.{_signature(user, payload)}"


def _cookie_user_id(token: str) -> int | None:
    """서명 검사 전 쿠키 모양만 본다."""
    if not token or len(token) > 300:
        return None
    parts = token.split(".")
    if len(parts) != 6 or parts[0] != COOKIE_VERSION or not parts[1].isdigit():
        return None
    return int(parts[1])


def _valid_cookie(user: models.User, token: str) -> bool:
    try:
        version, uid, issued, expires, nonce, signature = token.split(".")
        payload = f"{version}.{uid}.{issued}.{expires}.{nonce}"
        now = time.time()
        return (
            hmac.compare_digest(signature, _signature(user, payload))
            and int(issued) <= now < int(expires)
            and 0 < int(expires) - int(issued) <= get_settings().session_days * 86400
        )
    except (ValueError, TypeError):
        return False


def set_cookie(response: Response, user: models.User) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME, create_session(user), max_age=settings.session_days * 86400,
        httponly=True, secure=settings.session_cookie_secure, samesite="lax", path="/",
    )


# ---------------------------------------------------------------- 현재 사용자

def mode(session: Session) -> str:
    """"login" | "setup"(첫 관리자 필요) | "open"(잠금 해제)."""
    if users.real_user_count(session):
        return "login"
    return "setup" if get_settings().app_password else "open"


def resolve_user(session: Session, request: Request) -> models.User | None:
    """요청의 사용자. 없거나 쿠키가 틀리면 None. 잠금 해제 모드면 기본 사용자."""
    current = mode(session)
    if current == "open":
        return users.local_user(session)
    if current == "setup" or not _secret_ok():
        return None
    token = request.cookies.get(COOKIE_NAME, "")
    user_id = _cookie_user_id(token)
    if user_id is None:
        return None
    user = session.get(models.User, user_id)
    if not users.is_real(user) or user.disabled or not _valid_cookie(user, token):
        return None
    return user


def request_user_id(request: Request) -> int | None:
    """미들웨어용(자체 DB 세션). 확인한 사용자 id를 돌려준다."""
    with SessionLocal() as session:
        user = resolve_user(session, request)
        return user.id if user else None


def current_user(request: Request, session: Session = Depends(get_session)) -> models.User:
    """모든 화면용 API의 현재 사용자(미들웨어가 확인한 id를 이 요청의 세션으로 읽는다)."""
    user_id = getattr(request.state, "user_id", None)
    user = session.get(models.User, user_id) if user_id is not None else resolve_user(session, request)
    if user is None or user.disabled:
        raise HTTPException(401, "로그인이 필요합니다")
    return user


def admin_user(user: models.User = Depends(current_user)) -> models.User:
    if not user.is_admin:
        raise HTTPException(403, "관리자만 할 수 있어요")
    return user


# ---------------------------------------------------------------- 로그인

class LoginInput(BaseModel):
    username: str = Field(default="", max_length=100)
    password: str = Field(max_length=4096)


def _session_body(session: Session, user: models.User | None) -> dict:
    current = mode(session)
    return {
        "authenticated": user is not None,
        "locked": current != "open",
        "setup_required": current == "setup",
        "user": users.public(user) if user else None,
    }


def _prune(entries: deque[float], now: float) -> None:
    while entries and entries[0] <= now - FAILURE_WINDOW:
        entries.popleft()


@router.get("/session")
def session_info(request: Request, response: Response, session: Session = Depends(get_session)) -> dict:
    """{authenticated, locked, setup_required, user: {id, username, display_name, is_admin, has_aside_profile} | null}"""
    response.headers["Cache-Control"] = "no-store"
    return _session_body(session, resolve_user(session, request))


@router.post("/login")
def login(data: LoginInput, request: Request, response: Response, session: Session = Depends(get_session)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    current = mode(session)
    if current == "open":
        return _session_body(session, users.local_user(session))
    if current == "setup":
        raise HTTPException(503, SETUP_MESSAGE)
    if not _secret_ok():
        raise HTTPException(503, SECRET_MESSAGE)
    username = data.username.strip().lower()
    # 접속자+아이디·접속자·전체 실패 제한(M12). 접속자는 터널 뒤에서만 Cloudflare 헤더를 믿는다(client_ip)
    ip = client_ip(request)
    check_failure_limit(ip, username)
    user = users.find(session, username) if username else None
    ok = False
    if users.is_real(user):
        ok = users.verify_password(data.password, user.password_hash) and not user.disabled
    else:
        users.dummy_verify(data.password)
    if not ok:
        record_failure(ip, username)
        logger.warning("로그인 실패", extra={"stage": "auth"})
        raise HTTPException(401, "아이디나 비밀번호가 맞지 않습니다")
    clear_failures(ip, username)
    set_cookie(response, user)
    logger.info("로그인", extra={"stage": "auth"})
    return _session_body(session, user)


@router.post("/logout")
def logout(response: Response, session: Session = Depends(get_session)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True,
                           secure=get_settings().session_cookie_secure, samesite="lax")
    return {"authenticated": mode(session) == "open"}


# ---------------------------------------------------------------- 계정 관리

class UserCreate(BaseModel):
    username: str = Field(max_length=100)
    display_name: str = Field(max_length=100)
    password: str = Field(max_length=4096)
    is_admin: bool = False
    aside_profile: str | None = Field(default=None, max_length=200)


class UserPatch(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)
    password: str | None = Field(default=None, max_length=4096)  # 비밀번호 재설정(그 계정의 기존 로그인은 풀림)
    aside_profile: str | None = Field(default=None, max_length=200)  # 빈 문자열이면 연결 해제
    disabled: bool | None = None
    is_admin: bool | None = None
    notify_email: str | None = Field(default=None, max_length=300)  # 빈 문자열이면 공용 주소


class MePatch(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)
    notify_email: str | None = Field(default=None, max_length=300)
    current_password: str | None = Field(default=None, max_length=4096)
    new_password: str | None = Field(default=None, max_length=4096)


def _user_error(exc: users.UserError) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("/users")
def list_users(_: models.User = Depends(admin_user), session: Session = Depends(get_session)) -> list[dict]:
    """[{id, username, display_name, is_admin, has_aside_profile, aside_profile, disabled, created_at, updated_at}]"""
    return [users.admin_view(user) for user in session.scalars(users.real_users_query().order_by(models.User.id))]


@router.post("/users", status_code=201)
def create_user(data: UserCreate, _: models.User = Depends(admin_user),
                session: Session = Depends(get_session)) -> dict:
    if mode(session) != "login":
        raise HTTPException(409, "첫 관리자는 서버 명령으로 만들어 주세요: python -m app.users create ... --admin")
    try:
        user = users.create_user(session, username=data.username, display_name=data.display_name,
                                 password=data.password, is_admin=data.is_admin, aside_profile=data.aside_profile)
    except users.UserError as exc:
        session.rollback()
        if "이미 있는" in str(exc):
            raise HTTPException(409, str(exc)) from None
        raise _user_error(exc) from None
    logger.info("계정 만듦", extra={"stage": "auth"})
    return users.admin_view(user)


@router.patch("/users/{user_id}")
def update_user(user_id: int, data: UserPatch, response: Response, admin: models.User = Depends(admin_user),
                session: Session = Depends(get_session)) -> dict:
    user = session.get(models.User, user_id)
    if not users.is_real(user):
        raise HTTPException(404, "계정을 찾지 못했어요")
    if user.id == admin.id and data.is_admin is False:
        raise HTTPException(409, "자기 자신의 관리자 권한은 해제할 수 없어요")
    if user.id == admin.id and data.disabled:
        raise HTTPException(409, "자기 자신은 사용 중지할 수 없어요")
    try:
        if data.display_name is not None:
            user.display_name = users.clean_display_name(data.display_name)
        if data.password is not None:
            users.set_password(session, user, data.password)
        if data.aside_profile is not None:
            user.aside_profile = users.clean_aside_profile(data.aside_profile)
        if data.notify_email is not None:
            user.notify_email = users.clean_notify_email(data.notify_email)
    except users.UserError as exc:
        session.rollback()
        raise _user_error(exc) from None
    if data.disabled is not None:
        user.disabled = data.disabled
    if data.is_admin is not None:
        user.is_admin = data.is_admin
    session.commit()
    if user.id == admin.id and data.password is not None:
        # 관리 화면에서 자기 비밀번호를 새로 정해도 이 기기는 로그인 유지(서명이 비밀번호 해시를 따르므로 쿠키를 다시 준다)
        set_cookie(response, user)
    logger.info("계정 고침", extra={"stage": "auth"})
    return users.admin_view(user)


@router.patch("/me")
def update_me(data: MePatch, request: Request, response: Response, user: models.User = Depends(current_user),
              session: Session = Depends(get_session)) -> dict:
    """내 이름·비밀번호 바꾸기. 비밀번호는 현재 비밀번호를 확인한다. 바꾸면 다른 기기의 로그인은 풀리고 이 기기는 유지."""
    response.headers["Cache-Control"] = "no-store"
    try:
        if data.display_name is not None:
            user.display_name = users.clean_display_name(data.display_name)
        if data.notify_email is not None:
            user.notify_email = users.clean_notify_email(data.notify_email)
        if data.new_password is not None:
            if not users.is_real(user):
                raise HTTPException(409, "잠금 해제 모드에서는 비밀번호를 바꿀 수 없어요")
            # 현재 비밀번호 확인도 로그인과 같은 실패 제한을 받는다(M12)
            ip = client_ip(request)
            check_failure_limit(ip, user.username)
            if not users.verify_password(data.current_password or "", user.password_hash):
                record_failure(ip, user.username)
                raise HTTPException(403, "현재 비밀번호가 맞지 않아요")
            users.set_password(session, user, data.new_password)
    except users.UserError as exc:
        session.rollback()
        raise _user_error(exc) from None
    except HTTPException:
        session.rollback()
        raise
    session.commit()
    if data.new_password is not None:
        set_cookie(response, user)
    return users.public(user)
