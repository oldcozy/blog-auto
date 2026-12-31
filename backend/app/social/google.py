"""구글·유튜브 호출. 여기서 나가는 오류에는 주소·본문·비밀값을 담지 않고 까닭 이름(reason)만 담는다.

근거(2026-12-31 확인): developers.google.com의 oauth2/web-server(12-10), youtube/v3의 videos.insert·videos(12-03),
using_resumable_upload_protocol(12-03). 이어 올리기 주소 하나는 영상 하나만 만든다.
"""

import base64
import hashlib
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

import httpx

from app.config import get_settings

SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly")
TIMEOUT = httpx.Timeout(30.0, connect=15.0)
SEND_TIMEOUT = httpx.Timeout(120.0, connect=15.0)
PARTS = "snippet,status,paidProductPlacementDetails"
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{5,30}$")
BUSY_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "userRequestsExceedRateLimit", "quotaExceeded", "backendError",
                "internalError", "processingFailure"}

# httpx는 부른 주소를 통째로 로그에 남긴다(이어 올리기 주소가 들어 있다). DEBUG에서는 httpcore가 머리글까지 남긴다
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class GoogleError(Exception):
    """reason은 구글이 준 짧은 이름(영문)뿐이다."""

    def __init__(self, reason: str = ""):
        super().__init__(reason)
        self.reason = reason


class Unreachable(GoogleError):
    """응답이 없거나 구글이 잠시 바쁘다: 결과를 모른다."""


class ConnectionLost(GoogleError):
    """사용자가 권한을 거뒀거나 연결이 끝났다."""


class AppRejected(GoogleError):
    """Client ID·Client secret이 틀렸다."""


class Refused(GoogleError):
    """구글이 분명히 거절했다."""


@dataclass
class Outcome:
    """이어 올리기 주소에 보낸 요청 하나의 결과.

    done(영상이 생김) | more(offset부터 이어 보냄) | gone(주소 만료) | refused(분명한 거절, 영상 없음)
    | auth(열쇠를 새로 받아 다시) | unsure(모름: 올라갔는지 확인부터)
    """

    kind: str
    offset: int = 0
    reason: str = ""
    video: dict = field(default_factory=dict)


def _call(method: str, url: str, *, timeout=TIMEOUT, **options) -> httpx.Response:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            return client.request(method, url, **options)
    except httpx.HTTPError as exc:
        raise Unreachable(type(exc).__name__) from None


def _body(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _short(value) -> str:
    text = str(value or "")
    return text if re.fullmatch(r"[A-Za-z_]{1,60}", text) else ""


def _reason(response: httpx.Response) -> str:
    error = _body(response).get("error")
    if isinstance(error, dict):
        first = next((e for e in error.get("errors") or [] if isinstance(e, dict)), {})
        return _short(first.get("reason")) or _short(error.get("status")) or f"http_{response.status_code}"
    return _short(error) or f"http_{response.status_code}"


def _busy(response: httpx.Response) -> bool:
    return response.status_code >= 500 or response.status_code in (408, 429)


# ---------- 연결 ----------

def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def consent_url(client_id: str, redirect_uri: str, state: str, verifier: str) -> str:
    return get_settings().google_auth_url + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": " ".join(SCOPES),
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge(verifier), "code_challenge_method": "S256",
    })


def _token(data: dict) -> dict:
    response = _call("POST", get_settings().google_token_url, data=data)
    if _busy(response):
        raise Unreachable(f"http_{response.status_code}")
    body = _body(response)
    if response.status_code == 200 and isinstance(body.get("access_token"), str):
        return body
    reason = _reason(response)
    if reason == "invalid_grant":
        raise ConnectionLost(reason)
    if reason in ("invalid_client", "unauthorized_client"):
        raise AppRejected(reason)
    raise Refused(reason)


def exchange(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str) -> dict:
    return _token({"grant_type": "authorization_code", "client_id": client_id, "client_secret": client_secret, "code": code,
                   "code_verifier": verifier, "redirect_uri": redirect_uri})


def access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    return _token({"grant_type": "refresh_token", "client_id": client_id, "client_secret": client_secret,
                   "refresh_token": refresh_token})["access_token"]


def revoke(token: str) -> bool:
    """구글에서 권한을 거둔다. 이미 거둬졌으면(400) 그것도 된 것이다."""
    try:
        response = _call("POST", get_settings().google_revoke_url, data={"token": token})
    except Unreachable:
        return False
    return response.status_code == 200 or (response.status_code == 400 and _reason(response) == "invalid_token")


# ---------- 유튜브 읽기 ----------

def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _raise(response: httpx.Response) -> None:
    reason = _reason(response)
    if _busy(response) or reason in BUSY_REASONS:
        raise Unreachable(reason)
    if response.status_code == 401 and reason != "youtubeSignupRequired" or reason == "insufficientPermissions":
        raise ConnectionLost(reason)
    raise Refused(reason)


def _get(token: str, what: str, **params) -> dict:
    response = _call("GET", f"{get_settings().youtube_api_base.rstrip('/')}/youtube/v3/{what}", params=params,
                     headers=_bearer(token))
    if response.status_code != 200:
        _raise(response)
    body = _body(response)
    if not isinstance(body.get("items", []), list) or not body:
        raise Unreachable("bad_body")
    return body


def my_channel(token: str) -> dict | None:
    """{id, title, uploads}. 채널이 없는 계정이면 None."""
    items = _get(token, "channels", part="snippet,contentDetails", mine="true").get("items") or []
    if not items or not items[0].get("id"):
        return None
    item = items[0]
    return {"id": str(item["id"]), "title": str((item.get("snippet") or {}).get("title") or "")[:200],
            "uploads": str(((item.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads") or "")}


def recent_uploads(token: str, playlist: str, page: str = "") -> tuple[list[dict], str]:
    """내 업로드 목록 한 쪽. ([{id, title, description, at}], 다음 쪽 표시)."""
    params = {"part": "snippet,contentDetails", "playlistId": playlist, "maxResults": 50}
    if page:
        params["pageToken"] = page
    body = _get(token, "playlistItems", **params)
    found = []
    for item in body.get("items") or []:
        snippet = item.get("snippet") or {}
        found.append({"id": str((item.get("contentDetails") or {}).get("videoId") or ""), "title": str(snippet.get("title") or ""),
                      "description": str(snippet.get("description") or ""), "at": str(snippet.get("publishedAt") or "")})
    return found, str(body.get("nextPageToken") or "")


def video_status(token: str, video_id: str) -> dict | None:
    """올린 영상의 status 칸(privacyStatus·uploadStatus·rejectionReason 등). 유튜브에 없으면 None."""
    items = _get(token, "videos", part="status", id=video_id).get("items") or []
    return dict(items[0].get("status") or {}) if items else None


# ---------- 올리기(이어 올리기 방식) ----------

def _our_google(url: str) -> bool:
    """이어 올리기 주소에는 열쇠를 붙여 보내므로 구글 주소가 맞는지 본다."""
    try:
        got, base = urlsplit(url), urlsplit(get_settings().youtube_api_base)
    except ValueError:
        return False
    if (got.scheme, got.netloc) == (base.scheme, base.netloc):
        return True
    return got.scheme == "https" and (got.hostname or "").endswith(".googleapis.com")


def open_session(token: str, title: str, description: str, synthetic: bool, size: int) -> str:
    """이어 올리기 주소를 받는다. 이것만으로는 영상이 생기지 않는다(파일을 끝까지 보내야 생긴다)."""
    body = {
        "snippet": {"title": title, "description": description},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": synthetic},
        "paidProductPlacementDetails": {"hasPaidProductPlacement": False},
    }
    response = _call("POST", f"{get_settings().youtube_api_base.rstrip('/')}/upload/youtube/v3/videos",
                     params={"uploadType": "resumable", "part": PARTS}, json=body,
                     headers={**_bearer(token), "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
    if response.status_code != 200:
        reason = _reason(response)
        if reason == "quotaExceeded":  # 하루 한도는 기다려도 오늘은 안 풀린다
            raise Refused(reason)
        _raise(response)
    url = response.headers.get("location", "")
    if not _our_google(url):
        raise Refused("bad_session")
    return url


def _outcome(response: httpx.Response) -> Outcome:
    code = response.status_code
    if code in (200, 201):
        video = _body(response)
        if VIDEO_ID.match(str(video.get("id") or "")):
            return Outcome("done", video=video)
        return Outcome("unsure", reason="bad_body")
    if code == 308:
        got = re.fullmatch(r"(?:bytes=)?0-(\d+)", response.headers.get("range", "").strip())
        return Outcome("more", offset=int(got.group(1)) + 1 if got else 0)
    reason = _reason(response)
    if code in (404, 410):
        return Outcome("gone", reason=reason)
    if code == 401:
        return Outcome("auth", reason=reason)
    if _busy(response) or reason in BUSY_REASONS or not 400 <= code < 500:
        return Outcome("unsure", reason=reason)
    return Outcome("refused", reason=reason)


def send(token: str, url: str, data: bytes, start: int, total: int) -> Outcome:
    try:
        return _outcome(_call("PUT", url, content=data, timeout=SEND_TIMEOUT, headers={
            **_bearer(token), "Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{start + len(data) - 1}/{total}"}))
    except Unreachable as exc:
        return Outcome("unsure", reason=exc.reason)


def ask_session(token: str, url: str, total: int) -> Outcome:
    """이어 올리기 주소에 어디까지 받았는지 묻는다. 이미 끝났으면 처음 응답(영상 번호)이 다시 온다."""
    try:
        return _outcome(_call("PUT", url, content=b"", headers={**_bearer(token), "Content-Range": f"bytes */{total}"}))
    except Unreachable as exc:
        return Outcome("unsure", reason=exc.reason)
