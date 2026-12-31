"""메타(그래프 API) 호출의 바탕. 로그인 방식(meta_login.py)과 상관없이 같이 쓴다. 여기서 나가는 오류에는 주소·본문·비밀값을 담지 않고 번호만 담는다.

토큰은 되도록 Authorization 머리글로 보낸다. 문서가 주소에 넣으라는 것(code 바꾸기, 토큰 살피기)만 params로 넘기고, 그 주소는 로그에 남기지 않는다.
근거(2026-12-31 확인): developers.facebook.com의 graph-api/guides/error-handling, instagram-platform/content-publishing(10-20).
"""

import logging
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.config import get_settings

TIMEOUT = httpx.Timeout(30.0, connect=15.0)
SEND_TIMEOUT = httpx.Timeout(120.0, connect=15.0)
TEMPORARY = {-1, 1, 2, 4, 17, 341}  # 문서가 "기다렸다 다시"라고 적은 번호(-1은 인스타 서버 오류)
LOGIN_OVER = {102, 190}  # 토큰이 끝났거나 거둬졌다
NO_PERMISSION = {10, *range(200, 300)}  # 권한이 없거나 거둬졌다

# httpx는 부른 주소를 통째로 로그에 남긴다(앱 시크릿·code가 들어 있다). DEBUG에서는 httpcore가 머리글까지 남긴다
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class MetaError(Exception):
    """reason은 "번호" 또는 "번호_세부번호", 번호가 없으면 http_상태나 오류 종류 이름뿐이다."""

    def __init__(self, reason: str = "", code: int = 0, status: int = 0, sub: int = 0):
        super().__init__(reason)
        self.reason, self.code, self.status, self.sub = reason, code, status, sub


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
    raise kind(reason, code, status, sub)


def _upload_base() -> str:
    """영상 파일을 받는 곳. 그래프 API 주소에서 만든다(판 번호가 같고, 시험의 가짜 서버로도 함께 바뀐다)."""
    url = urlsplit(get_settings().meta_graph_base)
    host = "rupload.facebook.com" if url.netloc == "graph.facebook.com" else url.netloc
    return f"{url.scheme}://{host}/ig-api-upload{url.path.rstrip('/')}"


def _request(method: str, url: str, timeout: httpx.Timeout = TIMEOUT, **options) -> tuple[httpx.Response, Any]:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.request(method, url, **options)
    except httpx.HTTPError as exc:
        raise Unreachable(type(exc).__name__) from None
    try:
        return response, response.json()
    except ValueError:
        return response, None


def call(method: str, path: str, *, token: str = "", params: dict | None = None, data: dict | None = None) -> Any:
    """그래프 API를 한 번 부르고 답(JSON)을 돌려준다. 실패는 모두 MetaError. data는 본문(JSON)으로 보낸다."""
    response, body = _request(method, f"{get_settings().meta_graph_base.rstrip('/')}/{path}", params=params, json=data,
                              headers={"Authorization": f"Bearer {token}"} if token else None)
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


def send_file(name: str, token: str, pieces: Iterable[bytes], size: int) -> None:
    """만들어 둔 자리(컨테이너)에 영상을 흘려보낸다. 이것만으로는 공개되지 않는다. pieces가 던진 예외는 그대로 나간다."""
    response, body = _request("POST", f"{_upload_base()}/{name}", SEND_TIMEOUT, content=pieces, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size), "Content-Length": str(size),
        "Content-Type": "application/octet-stream"})
    if response.status_code == 200 and isinstance(body, dict) and body.get("success") is True:
        return
    info = body.get("debug_info") if isinstance(body, dict) else None
    if isinstance(info, dict):  # 이 호스트만 쓰는 오류 꼴. message는 담지 않는다
        kind = str(info.get("type") or "")
        raise Unreachable(kind if re.fullmatch(r"[A-Za-z]{1,60}", kind) else "send", status=response.status_code)
    if response.status_code == 200 and not (isinstance(body, dict) and "error" in body):
        raise Unreachable("bad_body")
    _raise(response, body)
