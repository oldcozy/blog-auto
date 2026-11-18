"""계정: 비밀번호 해시, 아이디 규칙, 첫 관리자와 기존 데이터 옮기기, 관리 명령(docs/tasks/accounts.md).

명령(Docker: `docker compose exec backend python -m app.users ...`):

    python -m app.users create --username <id> --display-name <이름> --admin   # 비밀번호는 표준 입력으로
    python -m app.users list
    python -m app.users set-password --username <id>
    python -m app.users set-aside-profile --username <id> --profile <Aside 프로필 id>   # 빈 값이면 연결 해제

비밀번호는 화면에 찍지 않는다. 터미널이면 두 번 묻고, 아니면(`--password-stdin` 또는 파이프) 표준 입력 첫 줄을 읽는다.
첫 계정은 관리자여야 하고, 그때 주인이 없는 기존 데이터(마이그레이션 0021 이전 것)와 잠금 해제 모드의 기본 사용자 데이터를
모두 그 관리자 것으로 옮긴다.
"""

import argparse
import getpass
import hashlib
import hmac
import re
import secrets
import sys

from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app import models

USERNAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_]{2,29}")
USERNAME_RULE = "아이디는 영문 소문자·숫자·밑줄 3~30자로, 소문자나 숫자로 시작해야 해요"
MIN_PASSWORD = 1  # 길이 제한 없음(사용자 결정 2026-11-16). 빈 비밀번호만 막는다
MAX_PASSWORD = 4096  # 요청 본문 상한과 같음
MAX_DISPLAY_NAME = 50
ASIDE_PROFILE_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
ASIDE_PROFILE_RULE = "Aside 프로필 id는 영문·숫자·_.:- 1~100자예요(aside host profiles의 PROFILE 값)"
# 잠금 해제 모드(APP_PASSWORD도 계정도 없음)에서 자동으로 만드는 기본 사용자. 밑줄로 시작해 실제 아이디와 겹치지 않는다
LOCAL_USERNAME = "_local"
LOCAL_DISPLAY_NAME = "나"

_N, _R, _P = 2**14, 8, 1
_DUMMY_HASH: str | None = None

# 계정 단위 유일 제약이 걸린 칸. 옮길 때 받는 쪽에 같은 값이 있으면 그 행은 옮기지 않는다(제약 위반 방지)
_UNIQUE_KEYS: dict[type, tuple[str, ...]] = {
    models.ReferenceStyle: ("url",),
    models.Trial: ("source", "source_key"),
    models.InstaBrand: (),
    models.TrialSettings: (),
    models.TrialPick: ("active_slot",),
    models.TrialExecution: ("active_slot",),
    models.TrialCheck: ("active_slot",),
    models.TrialSeen: ("source", "source_key"),
    models.ReviewSettings: (),
    models.ProductReview: ("platform", "source_key"),
    models.ReviewSync: ("active_slot",),
}


class UserError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류."""


# ---------------------------------------------------------------- 비밀번호

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32, maxmem=64 * 1024 * 1024)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """상수 시간 비교. 형식이 틀리거나 빈 해시(기본 사용자)는 같은 시간을 쓰고 False."""
    global _DUMMY_HASH
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            raise ValueError
        n, r, p = int(n), int(r), int(p)
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if not (2 <= n <= 2**20 and 1 <= r <= 32 and 1 <= p <= 16 and expected):
            raise ValueError
    except ValueError:
        if _DUMMY_HASH is None:
            _DUMMY_HASH = hash_password(secrets.token_hex(8))
        verify_password(password, _DUMMY_HASH)
        return False
    actual = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(expected),
                            maxmem=128 * 1024 * 1024)
    return hmac.compare_digest(actual, expected)


def dummy_verify(password: str) -> None:
    """없는 아이디로 로그인할 때도 같은 시간을 쓰게 한다."""
    verify_password(password, "")


# ---------------------------------------------------------------- 입력 검사

def clean_username(value: str) -> str:
    value = (value or "").strip()
    if not USERNAME_PATTERN.fullmatch(value):
        raise UserError(USERNAME_RULE)
    return value


def clean_display_name(value: str) -> str:
    value = " ".join((value or "").split())
    if not 1 <= len(value) <= MAX_DISPLAY_NAME:
        raise UserError(f"이름은 1~{MAX_DISPLAY_NAME}자로 적어 주세요")
    return value


def check_password(value: str) -> str:
    if not MIN_PASSWORD <= len(value or "") <= MAX_PASSWORD:
        raise UserError("비밀번호를 적어 주세요" if not value else f"비밀번호는 {MAX_PASSWORD}자 이하로 정해 주세요")
    return value


NOTIFY_EMAIL_PATTERN = re.compile(r"[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s.]{2,}")


def clean_notify_email(value: str | None) -> str:
    """알림 받을 메일. 빈 값이면 공용 주소를 쓴다."""
    value = (value or "").strip()
    if value and (len(value) > 254 or not NOTIFY_EMAIL_PATTERN.fullmatch(value)):
        raise UserError("메일 주소 형식이 맞지 않아요")
    return value


def clean_aside_profile(value: str | None) -> str | None:
    """빈 값이면 None(연결 해제)."""
    value = (value or "").strip()
    if not value:
        return None
    if not ASIDE_PROFILE_PATTERN.fullmatch(value):
        raise UserError(ASIDE_PROFILE_RULE)
    return value


# ---------------------------------------------------------------- 조회

def is_real(user: models.User | None) -> bool:
    """로그인할 수 있는 실제 계정(기본 사용자가 아님)."""
    return user is not None and bool(user.password_hash) and user.username != LOCAL_USERNAME


def real_users_query():
    return select(models.User).where(models.User.password_hash != "", models.User.username != LOCAL_USERNAME)


def real_user_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(real_users_query().subquery())) or 0


def find(session: Session, username: str) -> models.User | None:
    return session.scalars(select(models.User).where(models.User.username == (username or "").strip())).first()


# ---------------------------------------------------------------- 주인 옮기기

def adopt(session: Session, to_id: int, from_id: int | None = None) -> None:
    """from_id(없으면 주인이 비어 있는 행)의 계정별 데이터를 to_id 것으로 옮긴다. 커밋은 부르는 쪽이.

    받는 쪽에 같은 유일 값(같은 체험단·같은 참고 글·설정 1행·진행 중 작업)이 이미 있으면 그 행은 그대로 둔다.
    """
    for model in models.OWNED_MODELS:
        source = model.owner_id.is_(None) if from_id is None else model.owner_id == from_id
        statement = update(model).where(source)
        keys = _UNIQUE_KEYS.get(model)
        if keys is not None:
            other = aliased(model)
            clash = [other.owner_id == to_id] + [getattr(other, key) == getattr(model, key) for key in keys]
            statement = statement.where(~exists().where(*clash))
        session.execute(statement.values(owner_id=to_id).execution_options(synchronize_session=False))


def local_user(session: Session) -> models.User:
    """잠금 해제 모드의 기본 사용자. 없으면 만든다. 주인이 빈 데이터는 이 사용자 것으로 옮긴다. 커밋한다."""
    user = find(session, LOCAL_USERNAME)
    if user is None:
        user = models.User(username=LOCAL_USERNAME, display_name=LOCAL_DISPLAY_NAME, password_hash="", is_admin=True)
        session.add(user)
        try:
            session.flush()
        except IntegrityError:  # 동시에 두 요청이 만들면 한쪽은 유일 제약에 걸린다
            session.rollback()
            user = find(session, LOCAL_USERNAME)
            assert user is not None
    adopt(session, user.id)
    session.commit()
    return user


def create_user(session: Session, *, username: str, display_name: str, password: str, is_admin: bool = False,
                aside_profile: str | None = None) -> models.User:
    """계정을 만든다. 첫 계정은 관리자여야 하고, 그때 기존 데이터를 그 관리자 것으로 옮긴다. 커밋한다."""
    username = clean_username(username)
    display_name = clean_display_name(display_name)
    check_password(password)
    aside_profile = clean_aside_profile(aside_profile)
    first = real_user_count(session) == 0
    if first and not is_admin:
        raise UserError("첫 계정은 관리자로 만들어야 해요(--admin)")
    if find(session, username) is not None:
        raise UserError("이미 있는 아이디예요")
    user = models.User(username=username, display_name=display_name, password_hash=hash_password(password),
                       is_admin=is_admin, aside_profile=aside_profile, disabled=False)
    session.add(user)
    session.flush()
    if first:
        local = find(session, LOCAL_USERNAME)
        if local is not None:
            adopt(session, user.id, local.id)
        adopt(session, user.id)
        if local is not None:
            session.delete(local)
    session.commit()
    return user


def set_password(session: Session, user: models.User, password: str) -> None:
    """비밀번호를 바꾼다(그 계정의 기존 로그인은 모두 풀린다). 커밋은 부르는 쪽이."""
    user.password_hash = hash_password(check_password(password))


def public(user: models.User) -> dict:
    """세션 응답용(GET /api/session의 user)."""
    return {"id": user.id, "username": user.username, "display_name": user.display_name,
            "is_admin": bool(user.is_admin), "has_aside_profile": bool(user.aside_profile),
            "notify_email": user.notify_email or ""}


def admin_view(user: models.User) -> dict:
    """관리자 화면용(GET /api/users)."""
    from app.schemas import _as_utc_iso

    return {**public(user), "aside_profile": user.aside_profile or "", "disabled": bool(user.disabled),
            "created_at": _as_utc_iso(user.created_at), "updated_at": _as_utc_iso(user.updated_at)}


# ---------------------------------------------------------------- 명령

def _read_password(args) -> str:
    if args.password_stdin or not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("비밀번호: ")
    if getpass.getpass("비밀번호 다시: ") != first:
        raise UserError("두 비밀번호가 달라요")
    return first


def _require(session: Session, username: str) -> models.User:
    user = find(session, username)
    if not is_real(user):
        raise UserError("그 아이디의 계정이 없어요")
    return user


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.users", description="blog-auto 계정 관리")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="계정 만들기(첫 계정은 --admin)")
    create.add_argument("--username", required=True)
    create.add_argument("--display-name", required=True)
    create.add_argument("--admin", action="store_true")
    create.add_argument("--aside-profile", default="")
    create.add_argument("--password-stdin", action="store_true", help="표준 입력 첫 줄을 비밀번호로")
    sub.add_parser("list", help="계정 목록")
    reset = sub.add_parser("set-password", help="비밀번호 바꾸기(기존 로그인은 풀림)")
    reset.add_argument("--username", required=True)
    reset.add_argument("--password-stdin", action="store_true")
    profile = sub.add_parser("set-aside-profile", help="Aside 프로필 연결(빈 값이면 해제)")
    profile.add_argument("--username", required=True)
    profile.add_argument("--profile", required=True)
    args = parser.parse_args(argv)

    from app.config import get_settings
    from app.db import SessionLocal, init_db

    init_db()
    try:
        with SessionLocal() as session:
            if args.command == "create":
                password = _read_password(args)
                first = real_user_count(session) == 0
                user = create_user(session, username=args.username, display_name=args.display_name,
                                   password=password, is_admin=args.admin, aside_profile=args.aside_profile)
                print(f"계정을 만들었어요: {user.username} ({'관리자' if user.is_admin else '일반'})")
                if first:
                    print("기존 데이터를 이 계정 것으로 옮겼어요")
                if len(get_settings().session_secret.encode()) < 32:
                    print("주의: SESSION_SECRET이 32바이트보다 짧아 로그인할 수 없어요. .env에 설정하고 다시 시작하세요")
            elif args.command == "list":
                for user in session.scalars(real_users_query().order_by(models.User.id)):
                    flags = [label for flag, label in ((user.is_admin, "관리자"), (user.disabled, "사용 중지")) if flag]
                    print(f"{user.id}\t{user.username}\t{user.display_name}\t"
                          f"Aside 프로필: {user.aside_profile or '(없음)'}\t{' '.join(flags)}")
            elif args.command == "set-password":
                user = _require(session, args.username)
                set_password(session, user, _read_password(args))
                session.commit()
                print(f"{user.username}의 비밀번호를 바꿨어요. 기존 로그인은 풀려요")
            elif args.command == "set-aside-profile":
                user = _require(session, args.username)
                user.aside_profile = clean_aside_profile(args.profile)
                session.commit()
                print(f"{user.username}의 Aside 프로필: {user.aside_profile or '(연결 해제)'}")
    except UserError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
