"""대표 이미지·카드 그림 만들기는 한 번에 하나만 돈다(서버 백엔드 메모리 한도 1GB, 리팩토링 점검 1절 9번)."""

import threading
import time
from types import SimpleNamespace

from app import posts_api


def test_cover_renders_do_not_overlap(monkeypatch):
    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    def fake_render(*args, **kwargs):
        with guard:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with guard:
            state["now"] -= 1
        return SimpleNamespace(data=b"jpg", style="basic", box=None, move="", anchor="")

    monkeypatch.setattr(posts_api, "render_cover", fake_render)
    errors = []

    def run(post_id):
        try:
            posts_api._render_cover(post_id, [], "제목", "", "basic", "", None)
        except Exception as exc:  # 스레드 안의 오류를 놓치지 않는다
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(990000 + i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not errors, errors
    assert state["max"] == 1


def test_lock_is_released_after_render_error(monkeypatch):
    def boom(*args, **kwargs):
        raise posts_api.CoverError("제목이 너무 깁니다")

    monkeypatch.setattr(posts_api, "render_cover", boom)
    for _ in range(2):  # 두 번째 호출이 기다리다 멈추지 않아야 한다
        try:
            posts_api._render_cover(990010, [], "제목", "", "basic", "", None)
        except posts_api.HTTPException as exc:
            assert exc.status_code == 422
    assert posts_api._RENDER_LOCK.acquire(timeout=1)
    posts_api._RENDER_LOCK.release()
