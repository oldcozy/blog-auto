"""로그에서 구글·메타가 돌려보낸 code·state, 이어 올리기 주소, 메타 호출 주소의 비밀값을 가린다(접속 기록에는 주소가 통째로 찍힌다)."""

import logging
import re

_CALLBACK = re.compile(r"(/api/social/[a-z]+/callback\?)[^\s\"'<>]*")
_SESSION = re.compile(r"(upload_id=)[^\s\"'<>&]*")
_META = re.compile(r"((?:access_token|input_token|fb_exchange_token|client_secret)=)[^\s\"'<>&]*")


def redact(text: str) -> str:
    for secret in (_CALLBACK, _SESSION, _META):
        text = secret.sub(r"\1***", text)
    return text


class SocialFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        masked = redact(message)
        if masked != message:
            record.msg, record.args = masked, None
        return True


def install() -> None:
    """setup_logging 뒤에 부른다. 모든 로그가 지나는 root 처리기에 단다."""
    for handler in logging.getLogger().handlers:
        if not any(isinstance(one, SocialFilter) for one in handler.filters):
            handler.addFilter(SocialFilter())
