"""메타(그래프 API) 호출의 바탕. 로그인 방식(meta_login.py)과 상관없이 같이 쓴다. 여기서 나가는 오류에는 주소·본문·비밀값을 담지 않고 번호만 담는다.

토큰은 되도록 Authorization 머리글로 보낸다. 문서가 주소에 넣으라는 것(code 바꾸기, 토큰 살피기)만 params로 넘기고, 그 주소는 로그에 남기지 않는다.
근거(2026-12-31 확인): developers.facebook.com의 graph-api/guides/error-handling, instagram-platform/content-publishing(10-20).
"""

import logging
from typing import Any

import httpx

from app.config import get_settings

TIMEOUT = httpx.Timeout(30.0, connect=15.0)
TEMPORARY = {1, 2, 4, 17, 341}  # 문서가 "기다렸다 다시"라고 적은 번호
LOGIN_OVER = {102, 190}  # 토큰이 끝났거나 거둬졌다
NO_PERMISSION = {10, *range(200, 300)}  # 권한이 없거나 거둬졌다

# httpx는 부른 주소를 통째로 로그에 남긴다(앱 시크릿·code가 들어 있다). DEBUG에서는 httpcore가 머리글까지 남긴다
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class MetaError(Exception):
    """reason은 "번호" 또는 "번호_세부번호", 번호가 없으면 http_상태나 오류 종류 이름뿐이다."""

    def __init__(self, reason: str = "", code: int = 0, status: int = 0):
        super().__init__(reason)
        self.reason, self.code, self.status = reason, code, status


class Unreachable(MetaError):
    """응답이 없거나 메타가 잠시 바쁘다: 결과를 모른다."""


class ConnectionLost(MetaError):
    """연결이 끝났거나 권한을 거뒀다: 사용자가 다시 연결해야 한다."""


class AppRejected(MetaError):
    """앱 ID·앱 시크릿이 틀렸다."""


class Refused(MetaError):
    """메타가 분명히 거절했다."""


def _number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _raise(response: httpx.Response, body: Any) -> None:
    error = body.get("error") if isinstance(body, dict) else None
    error = error if isinstance(error, dict) else {}
    code, sub, status = _number(error.get("code")), _number(error.get("error_subcode")), response.status_code
    reason = f"{code}_{sub}" if code and sub else str(code) if code else f"http_{status}"
    kind = Refused
    if code in LOGIN_OVER or code in NO_PERMISSION:
        kind = ConnectionLost
    elif status >= 500 or status in (408, 429) or code in TEMPORARY or error.get("is_transient") is True:
        kind = Unreachable
    raise kind(reason, code, status)


def call(method: str, path: str, *, token: str = "", params: dict | None = None) -> Any:
    """그래프 API를 한 번 부르고 답(JSON)을 돌려준다. 실패는 모두 MetaError."""
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
            response = client.request(method, f"{get_settings().meta_graph_base.rstrip('/')}/{path}", params=params,
                                      headers={"Authorization": f"Bearer {token}"} if token else None)
    except httpx.HTTPError as exc:
        raise Unreachable(type(exc).__name__) from None
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code != 200 or isinstance(body, dict) and "error" in body:
        _raise(response, body)
    if body is None:
        raise Unreachable("bad_body")
    return body


def read(path: str, *, token: str = "", params: dict | None = None) -> dict:
    """읽기. 답이 묶음(dict)이 아니면 모르는 답으로 본다."""
    body = call("GET", path, token=token, params=params)
    if not isinstance(body, dict):
        raise Unreachable("bad_body")
    return body
