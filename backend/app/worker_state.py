"""워커 상태 기록(worker_state 테이블의 한 줄, id=1).

워커는 beat()로 살아 있음과 하는 일을 남기고, /api/status는 read()로 화면에 보여준다.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import models
from app.db import SessionLocal

logger = logging.getLogger("worker")

ROW_ID = 1
# 마지막 기록이 이 시간(초) 안이면 워커가 살아 있다고 본다. 워커는 이보다 자주 beat()를 불러야 한다
ALIVE_SECONDS = 30
STATES = (models.WORKER_IDLE, models.WORKER_WORKING, models.WORKER_PAUSED)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    # SQLite는 시간대 정보를 버리므로 UTC로 간주한다
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def beat(state: str, message: str = "", post_id: int | None = None) -> None:
    """워커 상태를 기록한다. 실패해도 예외를 던지지 않는다(워커 루프가 멈추면 안 된다)."""
    try:
        with SessionLocal() as session:
            row = session.get(models.WorkerState, ROW_ID)
            if row is None:
                row = models.WorkerState(id=ROW_ID)
                session.add(row)
            row.state = state
            row.message = message or ""
            row.post_id = post_id
            row.last_seen_at = _now()
            session.commit()
    except Exception:
        logger.exception("worker state update failed", extra={"stage": "heartbeat"})


def read(session: Session) -> dict:
    """화면에 보여줄 워커 상태. 기록이 없으면 alive False, state "unknown"."""
    row = session.get(models.WorkerState, ROW_ID)
    if row is None:
        return {"alive": False, "state": "unknown", "message": "", "post_id": None, "last_seen_at": None}
    last_seen = _as_utc(row.last_seen_at)
    age = (_now() - last_seen).total_seconds()
    return {
        "alive": age <= ALIVE_SECONDS,
        "state": row.state,
        "message": row.message or "",
        "post_id": row.post_id,
        "last_seen_at": last_seen.isoformat(),
    }
