import json
import logging
import sys
from datetime import datetime, timezone

# 로그 호출 시 extra={"job_id": ..., "stage": ...} 로 넘기면 JSON에 함께 기록된다.
# service·state·previous·owner_id는 로그인 상태 로그(app.logins), error는 알림 실패 로그가 쓴다(2026-12-02: 빠져 있어 버려졌다)
EXTRA_FIELDS = ("job_id", "stage", "reference_id", "service", "state", "previous", "owner_id", "error")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                entry[field] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    """모든 로그를 표준 출력에 JSON 한 줄로 남긴다 (서버의 로그 수집기가 그대로 가져간다)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # uvicorn 자체 로그도 같은 형식으로 통일
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
