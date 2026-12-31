"""로그에서 구글이 돌려보낸 code·state와 이어 올리기 주소를 가린다(uvicorn 접속 기록에는 주소가 통째로 찍힌다)."""

import logging
import re

_CALLBACK = re.compile(r"(/api/social/[a-z]+/callback\?)[^\s\"'<>]*")
_SESSION = re.compile(r"(upload_id=)[^\s\"'<>&]*")


def redact(text: str) -> str:
    return _SESSION.sub(r"\1***", _CALLBACK.sub(r"\1***", text))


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
