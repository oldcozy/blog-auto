"""워커 안의 여러 일이 겹칠 때 지키는 차례(이슈 #193). 겹치지 않을 때(SHORTFORM_ASKS=1)는 아무것도 기다리지 않는다.

- HEAVY: 메모리를 많이 쓰는 일(ffmpeg·faster-whisper)과 숏폼이 아닌 일은 한 번에 하나만. 그 안에서 Claude의 답을 기다리는 동안은
  놓아(claude), 다른 편의 목소리 맞추기 같은 짧은 걸음이 그 사이에 끝난다.
- CODEX: Codex 실행은 한 번에 하나만. 둘이 함께 로그인 정보를 새로 받으면 로그인이 풀릴 수 있고, 그림은 새로 생긴 파일로 찾는다.
- send: 큰 그림을 보내기 시작하는 때를 띄운다. 노트북이 내보내는 속도가 1초 1MB쯤이라 함께 보내면 바깥에서 써봄이 안 열린다.
- seat: Claude에게 함께 묻는 수의 상한. 옆 줄 밖에서 묻는 것(묶기 안의 소리·주석, 클립 대본)도 자리를 받아 묻는다.
- room: 메모리를 많이 쓰는 일이 제 몫을 맡아 둔다(app/shortform/side.py가 겹쳐 묻는 동안만 채운다)."""

import threading
import time
from contextlib import contextmanager, nullcontext

UPLOAD_BYTES = 600_000  # 1초에 이만큼씩 보낸다고 보고 다음 것을 띄운다(회선의 절반 남짓: 다른 통신이 지나갈 자리)
CODEX = threading.Lock()


class _Heavy:
    """잡은 스레드만 let_go로 잠깐 놓을 수 있는 자물쇠."""

    def __init__(self):
        self._lock, self._owner = threading.Lock(), None

    def __enter__(self):
        self._lock.acquire()
        self._owner = threading.get_ident()
        return self

    def __exit__(self, *exc):
        self._owner = None
        self._lock.release()

    @contextmanager
    def let_go(self):
        """바깥의 답을 기다리는 동안 놓는다. 잡고 있지 않았으면 그냥 지나간다."""
        if self._owner != threading.get_ident():
            yield
            return
        self.__exit__()
        try:
            yield
        finally:
            self.__enter__()


HEAVY = _Heavy()


def no_room(_mb: int):
    return nullcontext()


room = no_room  # room(MB) → 그 일을 하는 동안 켜 둘 것


def no_seat():
    return nullcontext()


seat = no_seat  # seat() → Claude 하나를 부르는 동안 켜 둘 것


@contextmanager
def claude():
    """Claude 실행 파일 하나를 돌리는 동안. 자리를 먼저 비운 뒤에 HEAVY를 다시 잡는다(자리를 쥔 채 기다리면 서로 물린다)."""
    with HEAVY.let_go(), seat():
        yield


class _Sending:
    def __init__(self):
        self._lock, self._free_at = threading.Lock(), 0.0

    def __call__(self, size: int) -> float:
        """size바이트를 보내기 전에 부른다: 앞의 것이 다 나갈 때까지 기다린다. 기다린 시간(초)."""
        with self._lock:
            at = max(time.monotonic(), self._free_at)
            self._free_at = at + size / UPLOAD_BYTES
        wait = max(at - time.monotonic(), 0.0)
        if wait:
            time.sleep(wait)
        return wait


send = _Sending()
