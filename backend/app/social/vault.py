"""비밀값(구글 Client secret, 연결 열쇠, 이어 올리기 주소)을 DB에 넣기 전에 암호화한다.

열쇠는 SESSION_SECRET에서 이 용도로만 따로 만든다(HKDF-SHA256). 로그인 쿠키 서명과 같은 값을 그대로 쓰지 않는다.
SESSION_SECRET을 바꾸면 예전 값은 풀 수 없다: Locked를 받은 쪽이 "다시 연결"로 안내한다.
"""

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import get_settings

SECRET_MIN = 32
PREFIX = "v1."
NOT_READY = "서버의 SESSION_SECRET이 없거나 짧아(32바이트 이상 필요) 연결 정보를 안전하게 저장할 수 없어요. 서버 설정을 먼저 고쳐 주세요"


class Locked(Exception):
    """풀 수 없는 값(열쇠가 바뀌었거나 값이 상함). 값은 담지 않는다."""


def ready() -> bool:
    return len(get_settings().session_secret.encode()) >= SECRET_MIN


def _key() -> bytes:
    if not ready():
        raise Locked("SESSION_SECRET이 없거나 짧음")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"sseobom/social/v1").derive(
        get_settings().session_secret.encode())


def seal(value: str, purpose: str) -> str:
    """purpose는 값의 자리(예: "account:3:youtube"). 다른 자리에 옮겨 붙인 값은 풀리지 않는다."""
    nonce = os.urandom(12)
    return PREFIX + base64.urlsafe_b64encode(nonce + AESGCM(_key()).encrypt(nonce, value.encode(), purpose.encode())).decode()


def unseal(sealed: str, purpose: str) -> str:
    if not sealed.startswith(PREFIX):
        raise Locked("모르는 꼴")
    try:
        raw = base64.urlsafe_b64decode(sealed[len(PREFIX):])
        return AESGCM(_key()).decrypt(raw[:12], raw[12:], purpose.encode()).decode()
    except (InvalidTag, ValueError):
        raise Locked("열쇠가 다르거나 값이 상함") from None
