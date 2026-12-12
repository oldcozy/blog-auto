import json
import logging
import re
import sys
from datetime import datetime, timezone

# 로그 호출 시 extra={"job_id": ..., "stage": ...} 로 넘기면 JSON에 함께 기록된다.
# service·state·previous·owner_id는 로그인 상태 로그(app.logins), error는 알림 실패 로그가 쓴다(2026-12-02: 빠져 있어 버려졌다)
EXTRA_FIELDS = ("job_id", "stage", "reference_id", "service", "state", "previous", "owner_id", "error")


# 뮤즈 미디어 서명이 경로에 들어 있으므로 로그 어디에도 그대로 남기지 않는다(docs/tasks/muse-feed.md).
# 상태 주소(/api/muse/status/<id>)도 id가 곧 비밀이라 가린다. 결과 경로(/api/muse/results 아래·뒤 물음표)도 규칙을 맞춰 가린다(경로 자체엔 비밀이 없다).
# 뮤즈 열쇠는 Authorization 헤더로만 오고, 헤더·올린 파일 이름·내용은 어떤 로그에도 남기지 않는다
_MUSE_SECRET_PATH = re.compile(r"(/api/muse/media/|/api/muse/status/|/api/muse/results/|/api/muse/results\?)[^\s\"'<>]*")


def redact(text: str) -> str:
    """`/api/muse/media/<서명>`을 `/api/muse/media/***`로, `/api/muse/results/<…>`를 `/api/muse/results/***`로."""
    return _MUSE_SECRET_PATH.sub(r"\1***", text)


class RedactFilter(logging.Filter):
    """메시지(uvicorn.access의 경로 인자 포함)에서 뮤즈 미디어 서명을 가린다."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        masked = redact(message)
        if masked != message:
            record.msg, record.args = masked, None
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        for field in EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                entry[field] = value
        if record.exc_info:
            entry["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    """모든 로그를 표준 출력에 JSON 한 줄로 남긴다 (서버의 로그 수집기가 그대로 가져간다)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # uvicorn 자체 로그도 같은 형식으로 통일
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
