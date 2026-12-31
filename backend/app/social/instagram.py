"""메타 앱 값(관리자)과 인스타 연결(사용자마다 하나). 유튜브(accounts.py)와 같은 표·같은 규칙이고, 메타에 묻는 일은 meta_login.py가 한다.

여기에는 올리는 코드가 없다(ig_runner.py). 메타에는 연결할 때, 하루 한 번(읽기만), 끊을 때만 간다.
"""

import logging
import re
from dataclasses import dataclass, field

from sqlalchemy import update
from sqlalchemy.orm import Session

from app import models
from app.social import accounts, meta, vault
from app.social import meta_login as login
from app.social.accounts import AccountError
from app.timeutil import as_utc, now

PLATFORM = models.SOCIAL_INSTAGRAM
RECONNECT = "인스타 연결이 풀렸어요. 다시 연결해 주세요"
logger = logging.getLogger("app")


def _log(stage: str, user_id: int, **more) -> dict:
    return {**accounts.log(stage, user_id, PLATFORM), **more}


# ---------- 메타 앱 값 ----------

def app_values(session: Session) -> login.App | None:
    """없거나 풀 수 없으면 None."""
    values, row = accounts.app_values(session, PLATFORM), accounts.app_row(session, PLATFORM)
    return login.App(*values, row.config_id) if values and row and row.config_id else None


def clean_app(client_id, client_secret, config_id) -> tuple[str, str, str]:
    client_id, client_secret, config_id = (str(v or "").strip() for v in (client_id, client_secret, config_id))
    if not re.fullmatch(r"[0-9]{5,30}", client_id):
        raise AccountError("앱 ID를 확인해 주세요. 숫자로만 된 값이에요")
    if not re.fullmatch(r"[A-Za-z0-9]{16,200}", client_secret):
        raise AccountError("앱 시크릿을 확인해 주세요. 메타 화면에서 [Show]를 눌러 나온 값을 빈칸 없이 붙여 넣어 주세요")
    if not re.fullmatch(r"[0-9]{5,30}", config_id):
        raise AccountError("구성 ID를 확인해 주세요. 숫자로만 된 값이에요")
    if config_id == client_id:
        raise AccountError("앱 ID와 구성 ID에 같은 값을 넣었어요. 구성 ID는 Configurations 화면에 있어요")
    return client_id, client_secret, config_id


def save_app(session: Session, client_id: str, client_secret: str, config_id: str) -> None:
    accounts.save_app(session, client_id, client_secret, config_id, PLATFORM)


# ---------- 연결 ----------

def view(session: Session, user: models.User) -> dict:
    row, app = accounts.account(session, user.id, PLATFORM), accounts.app_row(session, PLATFORM)
    ready = app_values(session) is not None
    state = accounts.state_of(session, row)
    on = row if row and state != models.SOCIAL_NONE else None
    problem = accounts.server_problem()
    if not problem and not ready:
        problem = ("저장한 앱 시크릿을 읽을 수 없어요. 다시 넣어 주세요" if app is not None and user.is_admin
                   else "메타 앱 값을 넣으면 연결할 수 있어요" if user.is_admin else "관리자가 메타 앱 값을 먼저 넣어야 해요")
    return {
        "state": state, "channel_title": on.channel_title if on else "",
        "connected_at": as_utc(on.connected_at) if on else None, "checked_at": as_utc(on.checked_at) if on else None,
        "expires_at": as_utc(on.token_expires_at) if on and state == models.SOCIAL_CONNECTED else None,
        "problem": problem, "app_saved": ready, "can_edit_app": user.is_admin,
        "client_id": app.client_id if app is not None and user.is_admin else "",
        "config_id": app.config_id if app is not None and user.is_admin else "",
        "redirect_uri": accounts.redirect_uri(PLATFORM) if user.is_admin else "", "public_origin": accounts.public_origin(),
    }


def begin(session: Session, user_id: int) -> str:
    """페이스북 화면으로 보낼 주소. PKCE 대신 state와 서버만 아는 앱 시크릿으로 막는다."""
    if problem := accounts.server_problem():
        raise AccountError(problem)
    app = app_values(session)
    if app is None:
        raise AccountError("메타 앱 값을 먼저 넣어 주세요")
    if accounts.busy_uploads(session, user_id, PLATFORM):
        raise AccountError("올리는 중인 영상이 있어요. 끝난 뒤 다시 연결해 주세요")
    row = accounts.account(session, user_id, PLATFORM)
    again = row is not None and row.status != models.SOCIAL_NONE
    return login.consent_url(app, accounts.redirect_uri(PLATFORM), accounts.open_state(session, user_id, platform=PLATFORM), again)


def finish(session: Session, user_id: int, state: str, code: str, error: str) -> str:
    """메타가 돌려보낸 것을 받아 연결을 저장한다. 화면에 알릴 결과 이름을 돌려준다(code·state는 어디에도 남기지 않는다)."""
    if accounts.take_state(session, user_id, state, PLATFORM) is None:
        return "expired"
    if error or not code:
        return "denied" if error == "access_denied" else "failed"
    app = app_values(session)
    if app is None or accounts.server_problem():
        return "app"
    row = accounts.account(session, user_id, PLATFORM)
    if row is None:
        return "failed"
    try:
        got = login.link(app, code, accounts.redirect_uri(PLATFORM), keep=bool(row.token_enc))
    except login.NotLinked as exc:
        logger.info("social connect not finished", extra=_log("connect", user_id, error=exc.result))
        return exc.result
    except meta.MetaError as exc:
        logger.warning("social connect refused", extra=_log("connect", user_id, error=exc.reason))
        return "app" if isinstance(exc, meta.AppRejected) else "network" if isinstance(exc, meta.Unreachable) else "failed"
    at = now()
    saved = _change(session, row.id, token_enc=vault.seal(got.secret, accounts.purpose(row, "token")), scopes=" ".join(got.scopes),
                    channel_id=got.account_id, channel_title=got.name, status=models.SOCIAL_CONNECTED,
                    token_expires_at=got.expires_at, connected_at=at, checked_at=at)
    if not saved:  # 그사이 [연결 끊기]를 눌렀다
        return "failed"
    logger.info("social connected", extra=_log("connect", user_id))
    return "connected"


def _change(session: Session, row_id: int, *where, **values) -> bool:
    done = session.execute(update(models.SocialAccount).where(models.SocialAccount.id == row_id, *where)
                           .values(**values).execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()
    return done.rowcount == 1


def disconnect(session: Session, user_id: int) -> bool:
    """메타에서 권한을 거두고 저장한 것을 지운다. 메타가 답하지 않아도 우리 것은 지운다(False면 메타 쪽은 직접 확인)."""
    if accounts.busy_uploads(session, user_id, PLATFORM):
        raise AccountError("올리는 중인 영상이 있어요. 끝난 뒤 끊어 주세요")
    row = accounts.account(session, user_id, PLATFORM)
    if row is None:
        return True
    had, secret, app = bool(row.token_enc), accounts.refresh_token(row), app_values(session)
    session.delete(row)
    session.commit()
    try:
        revoked = login.revoke(app, secret) if app and secret else not had
    except meta.ConnectionLost:
        revoked = False
    logger.info("social disconnected", extra=_log("disconnect", user_id, state="revoked" if revoked else "local_only"))
    return revoked


def mark_lost(session: Session, user_id: int, row_id: int, same, reason: str) -> None:
    """메타가 연결이 끝났다고 했다: 쓸모없어진 열쇠도 지운다. same(물을 때 쓴 열쇠)과 다르면 그사이 다시 연결한 것이라 두고 간다."""
    if _change(session, row_id, same, status=models.SOCIAL_LOST, token_enc="", token_expires_at=None):
        logger.warning("social connection lost", extra=_log("lost", user_id, error=reason))


@dataclass
class Key:
    """올리는 동안 쓰는 연결 하나. 토큰은 저장하지도 찍지도 않는다."""

    account_id: str
    token: str = field(repr=False)
    row_id: int
    sealed: str = field(repr=False)


def key(session: Session, user_id: int) -> Key:
    """지금 연결의 열쇠. 연결이 없거나 풀렸으면 ConnectionLost(메타에 묻지 않는다)."""
    row = accounts.account(session, user_id, PLATFORM)
    if accounts.state_of(session, row) != models.SOCIAL_CONNECTED:
        raise meta.ConnectionLost("no_token")
    return Key(row.channel_id, login.posting_token(accounts.refresh_token(row)), row.id, row.token_enc)


def key_lost(session: Session, user_id: int, used: Key, reason: str) -> None:
    mark_lost(session, user_id, used.row_id, models.SocialAccount.token_enc == used.sealed, reason)


def check(session: Session, user_id: int) -> None:
    """하루 한 번: 연결이 살아 있는지, 이름과 끝나는 날이 무엇인지 읽기만 한다. 끝나는 날은 사용자가 다시 연결해야만 늘어난다."""
    row, app = accounts.account(session, user_id, PLATFORM), app_values(session)
    if row is None or app is None:  # 앱 값이 없으면 물을 수 없다. 연결이 끝났다는 뜻은 아니다
        return
    # 묻는 사이 사용자가 다시 연결했으면 새 연결을 건드리지 않는다
    same = models.SocialAccount.token_enc == row.token_enc
    row_id, secret = row.id, accounts.refresh_token(row)
    try:
        if not secret:
            raise meta.ConnectionLost("no_token")
        name, expires_at = login.look(app, secret, row.channel_id)
    except meta.ConnectionLost as exc:
        mark_lost(session, user_id, row_id, same, exc.reason)
    except meta.MetaError as exc:
        logger.info("social check postponed", extra=_log("check", user_id, error=exc.reason))
    else:
        _change(session, row_id, same, channel_title=name, token_expires_at=expires_at, checked_at=now())
