"""워커가 멈추면 메일로 알린다(이슈 #273). 백엔드가 뒤에서 1분마다 워커 신호(worker_state)를 본다.

- 10분 넘게 끊기면 한 통, 다시 신호가 오면 한 통. 멈춰 있는 동안 되풀이하지 않는다. 받는 곳은 공용 알림 주소.
- 잘못 알리지 않게: 앱이 뜬 때, DB를 못 읽은 때, 확인이 한참 건너뛴 때(노트북 절전)부터는 10분을 새로 센다.
  신호가 한 번도 없었으면(새로 깐 곳) 보내지 않는다.
- '보냈음'은 메모리에만 둔다(백엔드를 다시 띄우면 한 통 더 갈 수 있다). 못 보낸 메일은 다음 확인 때 다시 보낸다.
"""

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from app import models, notify, worker_state
from app.db import SessionLocal
from app.timeutil import KST, as_utc, now

logger = logging.getLogger("app.worker_watch")

CHECK_SECONDS = 60
STALE_AFTER = timedelta(minutes=10)
SKIPPED_AFTER = timedelta(seconds=CHECK_SECONDS * 3)  # 확인 사이가 이보다 벌어지면 그동안 앱도 멈춰 있었다
THREAD_NAME = "worker-watch"


def _stopped_text(last_seen: datetime) -> str:
    at = last_seen.astimezone(KST)
    return "\n".join([
        f"{at.month}월 {at.day}일 {at:%H:%M}부터 글·영상을 만드는 프로그램(워커)이 멈춘 것 같아요.",
        "새 글과 영상이 만들어지지 않아요.",
        "맡겨 둔 일은 사라지지 않고, 다시 켜지면 이어서 해요.",
        '할 일: 노트북 cmd 창에서 wsl -d Ubuntu --cd /mnt/d/prod/app -- docker compose restart worker',
    ])


RECOVERED_TEXT = "글·영상을 만드는 프로그램(워커)이 다시 움직여요. 기다리던 일을 이어서 해요."


class Watch:
    """확인 한 번(check)마다 필요하면 메일 한 통을 보낸다. 시각은 시험이 넣을 수 있게 받는다."""

    def __init__(self, started_at: datetime | None = None):
        self._since = started_at or now()  # 이때보다 앞의 조용함은 세지 않는다
        self._checked_at = self._since
        self._alerted: datetime | None = None  # 멈췄다고 알린 때의 마지막 신호 시각

    def check(self, current: datetime | None = None) -> None:
        current = current or now()
        if current - self._checked_at > SKIPPED_AFTER:
            self._since = current
        self._checked_at = current
        try:
            with SessionLocal() as session:
                row = session.get(models.WorkerState, worker_state.ROW_ID)
                seen = as_utc(row.last_seen_at) if row else None
        except Exception:
            self._since = current
            logger.warning("워커 신호를 읽지 못했어요", exc_info=True, extra={"stage": "worker_watch"})
            return
        if seen is None:
            return
        if current - max(seen, self._since) > STALE_AFTER:
            if seen != self._alerted and notify.send(_stopped_text(seen), subject="글·영상 만들기가 멈췄어요"):
                self._alerted = seen
                logger.warning("워커가 멈춰 알림", extra={"stage": "worker_watch"})
        elif self._alerted is not None and seen > self._alerted and current - seen <= STALE_AFTER:
            if notify.send(RECOVERED_TEXT, subject="글·영상 만들기가 다시 움직여요"):
                self._alerted = None
                logger.info("워커가 돌아와 알림", extra={"stage": "worker_watch"})


def start() -> Callable[[], None]:
    """뒤에서 확인을 시작하고, 멈추는 함수를 돌려준다. 알림 설정이 비어 있으면 아무것도 띄우지 않는다."""
    if not notify.enabled():
        return lambda: None
    watch = Watch()
    stop = threading.Event()

    def run() -> None:
        while not stop.wait(CHECK_SECONDS):
            try:
                watch.check()
            except Exception:  # 확인이 실패해도 앱은 그대로, 다음 차례에 다시 본다
                logger.exception("worker watch failed", extra={"stage": "worker_watch"})

    thread = threading.Thread(target=run, name=THREAD_NAME, daemon=True)
    thread.start()

    def finish() -> None:
        stop.set()
        thread.join(timeout=notify.TIMEOUT_SECONDS)

    return finish
