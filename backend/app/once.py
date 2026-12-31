"""한 번 누른 올리기가 두 번 만들어지지 않게(#282).

크롬은 이미 열려 있던 연결에서 답 없이 끊기면 POST를 저절로 다시 보낸다. 본문이 같으니 화면이 넣은
요청 번호도 같다. 번호는 메모리에만 둔다(서버 프로세스는 하나, 다시 보내기는 몇 초 안의 일).
서버가 그 사이 다시 켜진 경우는 화면의 "이미 만들어진 글" 안내(#280)가 맡는다.
"""

import threading
import time
from collections.abc import Hashable

KEEP_SECONDS = 600  # 끝난 번호를 기억하는 시간
MAX_DONE = 200  # 끝난 번호를 기억하는 개수


class Attempt:
    """번호 하나의 처리. done이 켜졌는데 result가 None이면 실패한 것."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: object = None
        self.finished_at = 0.0


class Once:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts: dict[Hashable, Attempt] = {}

    def claim(self, key: Hashable) -> tuple[Attempt, bool]:
        """(처리, 내가 맡았는지). 맡았으면 finish나 release를 꼭 부른다."""
        with self._lock:
            self._prune()
            attempt = self._attempts.get(key)
            if attempt is not None:
                return attempt, False
            attempt = self._attempts[key] = Attempt()
            return attempt, True

    def finish(self, attempt: Attempt, result: object) -> None:
        attempt.result = result
        attempt.finished_at = time.monotonic()
        attempt.done.set()

    def release(self, key: Hashable, attempt: Attempt) -> None:
        """번호를 풀어 다음 요청이 만들 수 있게 한다(실패했거나 만든 것이 지워졌을 때)."""
        with self._lock:
            if self._attempts.get(key) is attempt:
                del self._attempts[key]
        attempt.done.set()

    def _prune(self) -> None:
        # 처리 중인 것은 지우지 않는다
        done = sorted(
            ((a.finished_at, key) for key, a in self._attempts.items() if a.done.is_set()),
            key=lambda item: item[0],
        )
        expired = time.monotonic() - KEEP_SECONDS
        excess = len(done) - MAX_DONE
        for index, (finished_at, key) in enumerate(done):
            if index < excess or finished_at < expired:
                del self._attempts[key]
