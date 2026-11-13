"""백그라운드 워커.

1단계에서는 DB 연결을 확인하며 대기만 한다.
3단계에서 글 생성 작업을 DB에서 꺼내 처리하는 루프로 바꾼다.
"""

import logging
import time

from app.config import get_settings
from app.db import check_db
from app.logging_config import setup_logging

HEARTBEAT_SECONDS = 60

logger = logging.getLogger("worker")


def main() -> None:
    setup_logging(get_settings().log_level)
    logger.info("worker started")
    while True:
        try:
            check_db()
            logger.info("worker heartbeat: db ok")
        except Exception:
            logger.exception("worker heartbeat: db error")
        time.sleep(HEARTBEAT_SECONDS)


if __name__ == "__main__":
    main()
