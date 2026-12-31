"""메타 로그인 방식: 로그인 주소, code→토큰, 토큰 살피기, 계정 찾기, 끊기. **로그인 방식을 바꿀 때 이 파일만 갈아 끼운다.**

지금 방식은 A: 페이스북 로그인(Facebook Login for Business) + 인스타 계정에 연결한 페이스북 페이지 하나.
막히면 C(통합 로그인)로 바꾼다. 바깥이 부르는 것은 App·Link·NotLinked와 consent_url·link·look·revoke·posting_token뿐이고,
secret은 이 파일만 아는 글자 덩어리다(바깥에서는 암호화해 저장했다가 그대로 돌려준다).

근거(2026-12-31 확인, developers.facebook.com): facebook-login/guides/advanced/manual-flow(06-30), facebook-login-for-business(11-19),
guides/access-tokens/get-long-lived(06-30), auth-vs-data(06-30), guides/permissions/request-revoke(03-03), graph-api/reference/debug_token,
instagram-api-with-facebook-login/get-started(06-30).
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlencode

from app.config import get_settings
from app.social import meta

SCOPES = ("instagram_basic", "instagram_content_publish", "pages_show_list", "pages_read_engagement")
PAGES_MAX = 100
WRONG_APP = {1, 101}  # code를 바꿀 때 앱 값이 틀리면 오는 번호. 문서에는 없어 실제 메타에서 확인하지 못했다


@dataclass(frozen=True)
class App:
    id: str
    secret: str = field(repr=False)
    config_id: str

    @property
    def token(self) -> str:
        return f"{self.id}|{self.secret}"


@dataclass(frozen=True)
class Link:
    """찾은 인스타 계정과 그 계정을 쓸 열쇠."""

    secret: str = field(repr=False)
    account_id: str
    name: str
    scopes: tuple[str, ...]
    expires_at: datetime | None


class NotLinked(Exception):
    """메타와는 이어졌지만 쓸 인스타 계정을 정할 수 없다. result: scope | nopage | nolink | many"""

    def __init__(self, result: str):
        super().__init__(result)
        self.result = result


def consent_url(app: App, redirect_uri: str, state: str, again: bool) -> str:
    """again: 이미 연결했던 사람. 자료 접근 기한(90일)은 다시 허락을 받아야 늘어난다."""
    query = {"client_id": app.id, "redirect_uri": redirect_uri, "response_type": "code", "config_id": app.config_id, "state": state}
    if again:
        query["auth_type"] = "reauthorize"
    return get_settings().meta_auth_url + "?" + urlencode(query)


def _token(app: App, **params) -> str:
    try:
        body = meta.read("oauth/access_token", params={"client_id": app.id, "client_secret": app.secret, **params})
    except meta.MetaError as exc:
        if exc.code in WRONG_APP and 400 <= exc.status < 500:
            raise meta.AppRejected(exc.reason, exc.code, exc.status) from None
        raise
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise meta.Unreachable("bad_body")
    return token


def _inspect(app: App, token: str) -> dict:
    """토큰이 살아 있는지, 누구 것이고 무엇을 허락했는지, 언제 끝나는지. 끝난 토큰이면 ConnectionLost."""
    try:
        data = meta.read("debug_token", token=app.token, params={"input_token": token}).get("data")
    except meta.ConnectionLost as exc:  # 이 호출의 열쇠는 앱 값이다: 거절돼도 사용자의 연결이 끝난 것이 아니다
        raise meta.AppRejected(exc.reason, exc.code, exc.status) from None
    if not isinstance(data, dict) or not isinstance(data.get("is_valid"), bool):
        raise meta.Unreachable("bad_body")
    if not data["is_valid"]:
        raise meta.ConnectionLost("not_valid")
    if str(data.get("app_id") or "") != app.id:
        raise meta.Refused("other_app")
    return data


def _ends(data: dict) -> datetime | None:
    """토큰의 끝과 자료 접근 기한 가운데 이른 날. 둘 다 없으면(0은 끝이 없다는 뜻) None."""
    times = [data.get(key) for key in ("expires_at", "data_access_expires_at")]
    times = [t for t in times if isinstance(t, int) and t > 0]
    try:
        return datetime.fromtimestamp(min(times), timezone.utc) if times else None
    except (ValueError, OverflowError, OSError):
        return None


def _id(value) -> str:
    text = str(value or "")
    return text if re.fullmatch(r"[0-9]{1,40}", text) else ""


def _page(user_token: str) -> tuple[str, str, str]:
    """인스타 계정이 연결된 페이지 하나: (페이지 토큰, 페이지 id, 인스타 계정 id)."""
    pages = meta.read("me/accounts", token=user_token,
                      params={"fields": "id,access_token,instagram_business_account", "limit": PAGES_MAX}).get("data")
    if not isinstance(pages, list):
        raise meta.Unreachable("bad_body")
    if not pages:
        raise NotLinked("nopage")
    linked = [(page, page["instagram_business_account"]) for page in pages
              if isinstance(page, dict) and isinstance(page.get("instagram_business_account"), dict)]
    if not linked:
        raise NotLinked("nolink")
    if len(linked) > 1:
        raise NotLinked("many")
    page, instagram = linked[0]
    found = str(page.get("access_token") or ""), _id(page.get("id")), _id(instagram.get("id"))
    if not all(found):
        raise meta.Refused("bad_page")
    return found


def link(app: App, code: str, redirect_uri: str, keep: bool) -> Link:
    """code로 연결을 끝까지 만든다. MetaError나 NotLinked를 던질 수 있다.

    keep: 쓰던 연결이 있다. 권한을 거두면 그것까지 끊기니, 이번 것이 안 되면 거두지 않고 버리기만 한다.
    """
    # 짧은 토큰(몇 시간) → 긴 토큰(60일쯤) → 그것으로 받은 페이지 토큰은 끝나는 날이 없다. 페이지 토큰만 저장한다
    user_token = _token(app, grant_type="fb_exchange_token", fb_exchange_token=_token(app, code=code, redirect_uri=redirect_uri))
    data = _inspect(app, user_token)
    user_id, granted = _id(data.get("user_id")), {str(s) for s in data.get("scopes") or []}
    try:
        if not set(SCOPES) <= granted:
            raise NotLinked("scope")
        page_token, page_id, account_id = _page(user_token)
    except NotLinked:
        if not keep and user_id:  # 거둬야 다음에 페이지와 권한을 처음부터 다시 고를 수 있다
            _revoke(app, user_id)
        raise
    secret = json.dumps({"token": page_token, "page": page_id, "user": user_id})
    name, expires_at = look(app, secret, account_id)
    return Link(secret, account_id, name, tuple(sorted(granted)), expires_at)


def look(app: App, secret: str, account_id: str) -> tuple[str, datetime | None]:
    """연결이 살아 있는지 읽기만 한다: (@이름, 끝나는 날). 끝났으면 ConnectionLost."""
    token = _open(secret)["token"]
    expires_at = _ends(_inspect(app, token))
    name = meta.read(account_id, token=token, params={"fields": "username"}).get("username")
    if not isinstance(name, str) or not name:
        raise meta.Unreachable("bad_body")
    return f"@{name}"[:200], expires_at


def posting_token(secret: str) -> str:
    """올릴 때 쓸 토큰. 지금 방식은 저장해 둔 페이지 토큰 그대로다. 쓸 수 없으면 ConnectionLost."""
    return _open(secret)["token"]


def revoke(app: App, secret: str) -> bool:
    """메타에서 이 앱의 권한을 모두 거둔다. False면 거둬졌는지 확인하지 못했다."""
    user_id = _open(secret)["user"]
    return bool(user_id) and _revoke(app, user_id)


def _revoke(app: App, user_id: str) -> bool:
    try:
        body = meta.call("DELETE", f"{user_id}/permissions", token=app.token)
    except meta.MetaError:
        return False
    return body is True or isinstance(body, dict) and body.get("success") is True


def _open(secret: str) -> dict:
    try:
        data = json.loads(secret)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(isinstance(data.get(key), str) for key in ("token", "page", "user")):
        raise meta.ConnectionLost("bad_secret")  # 다른 로그인 방식으로 저장한 것: 다시 연결한다
    return data
