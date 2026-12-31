"""구글 앱 값(관리자)과 유튜브 연결(사용자마다 하나). 비밀값은 vault로 암호화해 DB에만 두고 화면에는 "저장됨"만 알린다.

platform을 받는 함수는 DB만 다루며 인스타(instagram.py)도 함께 쓴다. 적지 않으면 유튜브다.
"""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.social import google, vault
from app.timeutil import as_utc, now

PLATFORM = models.SOCIAL_YOUTUBE
STATE_TTL = timedelta(minutes=10)
RECONNECT = "유튜브 연결이 풀렸어요. 다시 연결해 주세요"
APP_WRONG = "구글이 Client ID나 Client secret을 받아 주지 않아요. 관리자가 계정 연결 화면에서 다시 넣어 주세요"
logger = logging.getLogger("app")


class AccountError(Exception):
    """할 수 없는 까닭(사람이 읽는 말)."""


def log(stage: str, user_id: int | None = None, platform: str = PLATFORM) -> dict:
    return {"stage": f"social_{stage}", "service": platform, "owner_id": user_id}


# ---------- 돌아올 주소 ----------

def public_origin() -> str:
    """PUBLIC_BASE_URL의 앞부분. 요청 머리글(Host 등)은 믿지 않는다. 쓸 수 없는 값이면 빈 문자열."""
    url = urlsplit(get_settings().public_base_url.strip())
    local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
    if not url.hostname or "@" in url.netloc or not (url.scheme == "https" or local):
        return ""
    return f"{url.scheme}://{url.netloc}"


def redirect_uri(platform: str = PLATFORM) -> str:
    origin = public_origin()
    return f"{origin}/api/social/{platform}/callback" if origin else ""


def server_problem() -> str:
    if not vault.ready():
        return vault.NOT_READY
    if not public_origin():
        return "서버에 앱 주소(PUBLIC_BASE_URL)가 없어 연결할 수 없어요. https로 시작하는 주소를 서버 설정에 먼저 넣어 주세요"
    return ""


# ---------- 앱 값 ----------

def app_row(session: Session, platform: str = PLATFORM) -> models.SocialApp | None:
    return session.scalar(select(models.SocialApp).where(models.SocialApp.platform == platform))


def app_values(session: Session, platform: str = PLATFORM) -> tuple[str, str] | None:
    """(Client ID, Client secret). 없거나 풀 수 없으면 None."""
    row = app_row(session, platform)
    if row is None or not row.client_id or not row.client_secret_enc:
        return None
    try:
        return row.client_id, vault.unseal(row.client_secret_enc, f"app:{platform}")
    except vault.Locked:
        return None


def clean_app(client_id, client_secret) -> tuple[str, str]:
    client_id, client_secret = str(client_id or "").strip(), str(client_secret or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{10,280}", client_id) or not client_id.endswith(".apps.googleusercontent.com"):
        raise AccountError("Client ID를 확인해 주세요. .apps.googleusercontent.com으로 끝나는 값이에요")
    if not re.fullmatch(r"[\x21-\x7e]{10,200}", client_secret):
        raise AccountError("Client secret을 확인해 주세요. 빈칸 없이 통째로 붙여 넣어 주세요")
    return client_id, client_secret


def save_app(session: Session, client_id: str, client_secret: str, config_id: str = "", platform: str = PLATFORM) -> None:
    if problem := server_problem():
        raise AccountError(problem)
    if busy_uploads(session, platform=platform):
        raise AccountError("올리는 중인 영상이 있어요. 끝난 뒤 바꿔 주세요")
    row = app_row(session, platform)
    if row is None:
        row = models.SocialApp(platform=platform)
        session.add(row)
    elif row.client_id != client_id:  # 다른 앱의 연결 열쇠는 쓸 수 없다
        session.execute(update(models.SocialAccount).where(models.SocialAccount.platform == platform,
                                                           models.SocialAccount.status == models.SOCIAL_CONNECTED)
                        .values(status=models.SOCIAL_LOST))
    row.client_id, row.client_secret_enc, row.config_id = client_id, vault.seal(client_secret, f"app:{platform}"), config_id
    session.commit()
    logger.info("social app saved", extra=log("app", platform=platform))


# ---------- 연결 ----------

def account(session: Session, user_id: int, platform: str = PLATFORM) -> models.SocialAccount | None:
    return session.scalar(select(models.SocialAccount).where(models.SocialAccount.user_id == user_id,
                                                             models.SocialAccount.platform == platform))


def busy_uploads(session: Session, user_id: int | None = None, platform: str = PLATFORM) -> bool:
    query = select(models.ShortformUpload.id).where(models.ShortformUpload.platform == platform,
                                                    models.ShortformUpload.status.in_(models.UPLOAD_ACTIVE))
    if user_id is not None:
        query = query.join(models.Shortform, models.Shortform.id == models.ShortformUpload.shortform_id).where(
            models.Shortform.owner_id == user_id)
    return session.scalar(query.limit(1)) is not None


def purpose(row: models.SocialAccount, what: str) -> str:
    return f"{what}:{row.user_id}:{row.platform}"


def refresh_token(row: models.SocialAccount) -> str:
    """저장한 연결 열쇠. 없거나 풀 수 없으면 빈 문자열(= 다시 연결)."""
    if not row.token_enc:
        return ""
    try:
        return vault.unseal(row.token_enc, purpose(row, "token"))
    except vault.Locked:
        return ""


def state_of(session: Session, row: models.SocialAccount | None) -> str:
    """none(연결 안 함) | connected | lost(다시 연결)."""
    if row is None or row.status == models.SOCIAL_NONE:
        return models.SOCIAL_NONE
    if row.status != models.SOCIAL_CONNECTED or not refresh_token(row):
        return models.SOCIAL_LOST
    return models.SOCIAL_CONNECTED


def view(session: Session, user: models.User) -> dict:
    row = account(session, user.id)
    app = app_row(session)
    ready = app_values(session) is not None
    state = state_of(session, row)
    problem = server_problem()
    if not problem and not ready:
        problem = ("저장한 Client secret을 읽을 수 없어요. 다시 넣어 주세요" if app is not None and user.is_admin
                   else "먼저 구글 앱 값을 넣어 주세요" if user.is_admin else "관리자가 구글 앱 값을 먼저 넣어야 해요")
    return {
        "state": state, "channel_title": row.channel_title if row and state != models.SOCIAL_NONE else "",
        "connected_at": as_utc(row.connected_at) if row and state != models.SOCIAL_NONE else None,
        "checked_at": as_utc(row.checked_at) if row and state != models.SOCIAL_NONE else None,
        "problem": problem, "app_saved": ready, "can_edit_app": user.is_admin,
        "client_id": app.client_id if app is not None and user.is_admin else "",
        "redirect_uri": redirect_uri() if user.is_admin else "", "public_origin": public_origin(),
    }


def _hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def open_state(session: Session, user_id: int, verifier: str = "", platform: str = PLATFORM) -> str:
    """연결을 시작한 표시를 남기고 그 값(state)을 돌려준다. 새로 누르면 예전 것은 못 쓴다."""
    row = account(session, user_id, platform)
    if row is None:
        row = models.SocialAccount(user_id=user_id, platform=platform)
        session.add(row)
    state = secrets.token_urlsafe(32)
    row.state_hash, row.state_expires_at = _hash(state), now() + STATE_TTL
    row.verifier_enc = vault.seal(verifier, purpose(row, "verifier")) if verifier else ""
    session.commit()
    return state


def begin(session: Session, user_id: int) -> str:
    """구글로 보낼 주소를 만든다. state는 이 사용자의 줄에 해시로만 남기고, 새로 누르면 예전 것은 못 쓴다."""
    if problem := server_problem():
        raise AccountError(problem)
    values = app_values(session)
    if values is None:
        raise AccountError("구글 앱 값을 먼저 넣어 주세요")
    if busy_uploads(session, user_id):
        raise AccountError("올리는 중인 영상이 있어요. 끝난 뒤 다시 연결해 주세요")
    verifier = secrets.token_urlsafe(64)
    state = open_state(session, user_id, verifier)
    return google.consent_url(values[0], redirect_uri(), state, verifier)


def take_state(session: Session, user_id: int, state: str, platform: str = PLATFORM) -> str | None:
    """이 사용자가 방금 시작한 연결이 맞으면 PKCE 값(쓰지 않는 곳은 빈 문자열)을 돌려주고 표시를 지운다(한 번만). 아니면 None."""
    row = account(session, user_id, platform)
    if row is None or not state or not row.state_hash or not hmac.compare_digest(row.state_hash, _hash(state)):
        return None
    fresh = row.state_expires_at is not None and now() <= as_utc(row.state_expires_at)
    sealed, place = row.verifier_enc, purpose(row, "verifier")
    taken = session.execute(
        update(models.SocialAccount).where(models.SocialAccount.id == row.id, models.SocialAccount.state_hash == row.state_hash)
        .values(state_hash="", verifier_enc="", state_expires_at=None).execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()
    if taken.rowcount != 1 or not fresh:  # 같은 것이 동시에 두 번 오면 하나만 이긴다
        return None
    if not sealed:
        return ""
    try:
        return vault.unseal(sealed, place)
    except vault.Locked:
        return None


def finish(session: Session, user_id: int, state: str, code: str, error: str) -> str:
    """구글이 돌려보낸 것을 받아 연결을 저장한다. 화면에 알릴 결과 이름을 돌려준다(code·state는 어디에도 남기지 않는다)."""
    verifier = take_state(session, user_id, state)
    if verifier is None:
        return "expired"
    if error or not code:
        return "denied" if error == "access_denied" else "failed"
    values = app_values(session)
    if values is None or server_problem():
        return "app"
    row = account(session, user_id)
    # 새로 받은 열쇠를 거두면 같은 구글 계정으로 해 둔 연결까지 끊긴다: 쓰던 연결이 있으면 거두지 않고 버리기만 한다
    keep = row is not None and bool(row.token_enc)
    try:
        got = google.exchange(*values, code, verifier, redirect_uri())
        token = got.get("refresh_token")
        granted = set(str(got.get("scope") or "").split())
        if not set(google.SCOPES) <= granted:
            if not keep:
                google.revoke(token or got["access_token"])
            return "scope"
        if not isinstance(token, str) or not token:
            return "failed"
        channel = google.my_channel(got["access_token"])
    except google.AppRejected:
        return "app"
    except google.Unreachable:
        return "network"
    except google.GoogleError as exc:
        logger.warning("social connect refused", extra={**log("connect", user_id), "error": exc.reason})
        return "nochannel" if exc.reason == "youtubeSignupRequired" else "failed"
    if channel is None:
        if not keep:
            google.revoke(token)
        return "nochannel"
    if row is None:
        return "failed"
    row.token_enc, row.scopes = vault.seal(token, purpose(row, "token")), " ".join(sorted(granted))
    row.channel_id, row.channel_title, row.status = channel["id"][:100], channel["title"], models.SOCIAL_CONNECTED
    row.connected_at = row.checked_at = now()
    session.commit()
    logger.info("social connected", extra=log("connect", user_id))
    return "connected"


def disconnect(session: Session, user_id: int) -> bool:
    """구글에 철회를 부르고 저장한 것을 모두 지운다. 구글이 답하지 않아도 우리 것은 지운다(False면 구글 쪽은 직접 확인)."""
    if busy_uploads(session, user_id):
        raise AccountError("올리는 중인 영상이 있어요. 끝난 뒤 끊어 주세요")
    row = account(session, user_id)
    if row is None:
        return True
    had, token = bool(row.token_enc), refresh_token(row)
    session.delete(row)
    # 끝내 모르는 편에 남아 있던 이어 올리기 주소도 지운다(다시 확인할 때는 내 업로드 목록으로 본다)
    mine = select(models.Shortform.id).where(models.Shortform.owner_id == user_id)
    session.execute(update(models.ShortformUpload).where(models.ShortformUpload.platform == PLATFORM,
                                                         models.ShortformUpload.shortform_id.in_(mine))
                    .values(session_enc="").execution_options(synchronize_session=False))
    session.commit()
    revoked = google.revoke(token) if token else not had
    logger.info("social disconnected", extra={**log("disconnect", user_id), "state": "revoked" if revoked else "local_only"})
    return revoked


def mark_lost(session: Session, user_id: int) -> None:
    """구글이 연결이 끝났다고 했다: 쓸모없어진 열쇠도 지운다."""
    row = account(session, user_id)
    if row is not None and row.status != models.SOCIAL_NONE:
        row.status, row.token_enc = models.SOCIAL_LOST, ""
        session.commit()
        logger.warning("social connection lost", extra=log("lost", user_id))


def access(session: Session, user_id: int) -> str:
    """지금 쓸 짧은 열쇠를 받는다(DB에 저장하지 않는다). google.GoogleError를 던질 수 있다."""
    row, values = account(session, user_id), app_values(session)
    if values is None:
        raise google.AppRejected("no_app")
    token = refresh_token(row) if row is not None and row.status == models.SOCIAL_CONNECTED else ""
    if not token:
        raise google.ConnectionLost("no_token")
    try:
        return google.access_token(*values, token)
    except google.ConnectionLost:
        mark_lost(session, user_id)
        raise


def check(session: Session, user_id: int) -> None:
    """연결이 살아 있는지 확인하고 채널 이름을 새로 읽는다(워커가 하루 한 번)."""
    try:
        channel = google.my_channel(access(session, user_id))
    except google.ConnectionLost:
        return mark_lost(session, user_id)
    except google.GoogleError as exc:
        logger.info("social check postponed", extra={**log("check", user_id), "error": exc.reason})
        return
    row = account(session, user_id)
    if row is None or channel is None:
        return
    if channel["id"] == row.channel_id:
        row.channel_title = channel["title"]
    row.checked_at = now()
    session.commit()
