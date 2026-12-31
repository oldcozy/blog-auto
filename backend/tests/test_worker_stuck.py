"""이슈 #274: 후기 하나의 저장 실패가 뒤의 일을 다 막던 것, 클립 영상 저장이 끊기면 예전 영상까지 지워지던 것,
화면에 영어 SQL 오류가 보이던 것."""

import shutil
import threading
import types

import pytest
from sqlalchemy.exc import OperationalError

from app import models, worker, worker_state
from app.clips import api as clip_api
from app.clips import render, script
from app.config import get_settings
from app.db import SessionLocal
from tests.test_clips import _clean_queue, _ready_clip, _set  # noqa: F401 (_clean_queue는 자동 준비)
from tests.test_reviews import _cleanup, _create  # noqa: F401 (_cleanup은 자동 준비)
from tests.test_worker_failures import _create as _create_post, _Provider

FRIENDLY = "저장하다가 끊겼어요. 다시 시도해 주세요."


def _db_error() -> OperationalError:
    return OperationalError("UPDATE product_reviews SET ...", {}, Exception("server closed the connection"))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(worker_state, "beat", lambda *a, **k: None)
    # 다른 시험 파일이 대기 줄에 남긴 일이 먼저 나가지 않게
    for name in ("process_proofread", "process_store_lookup", "process_collection",
                 "process_narration", "process_motion", "process_shortform", "process_final_check"):
        monkeypatch.setattr(worker, name, lambda: False)
    monkeypatch.setattr(worker, "_review_crashes", {}, raising=False)


def _turns(mode: str, count: int) -> None:
    """워커 본 줄의 차례를 count번 돌린다. 터진 차례는 main()처럼 넘어간다. asks3은 운영 방식(SHORTFORM_ASKS=3)."""
    side = worker.new_side(3, gap=0.0, free=lambda: None) if mode == "asks3" else None
    for _ in range(count):
        try:
            worker.process_one() if side is None else worker.process_beside(side)
        except Exception:
            pass


def _break_review_save(monkeypatch, times: int = 10**6) -> list[int]:
    calls: list[int] = []
    real = worker._ReviewJob.save

    def save(self, session, review, result):
        calls.append(self.row_id)
        if len(calls) <= times:
            raise _db_error()
        real(self, session, review, result)

    monkeypatch.setattr(worker._ReviewJob, "save", save)
    return calls


def _polishing(client) -> int:
    review_id = _create(client, photos=0)["id"]
    assert client.post(f"/api/reviews/{review_id}/polish").json()["status"] == "polishing"
    return review_id


@pytest.mark.parametrize("mode", ["one_line", "asks3"])
def test_review_that_never_saves_is_closed_and_clip_script_runs(client, monkeypatch, mode):
    monkeypatch.setattr(worker, "process_post", lambda: False)
    monkeypatch.setattr(script, "write_script", lambda request: types.SimpleNamespace(
        scenes=[{"photo": 1, "text": "장면", "seconds": 4}], caption="설명", hashtags=[], plan=None, headline=""))
    review_id = _polishing(client)
    clip = _ready_clip(client)
    _set(models.Clip, clip["id"], status=models.CLIP_SCRIPT_QUEUED)
    calls = _break_review_save(monkeypatch)

    _turns(mode, 6)

    assert len(calls) == 3
    review = client.get(f"/api/reviews/{review_id}").json()
    assert review["status"] == "failed" and FRIENDLY in review["error"] and "UPDATE" not in review["error"]
    assert client.get(f"/api/clips/{clip['id']}").json()["status"] == models.CLIP_READY
    # 다시 누를 수 있고, 횟수는 처음부터 센다
    assert client.post(f"/api/reviews/{review_id}/polish").json()["status"] == "polishing"
    _turns(mode, 1)
    assert client.get(f"/api/reviews/{review_id}").json()["status"] == "polishing"


@pytest.mark.parametrize("mode", ["one_line", "asks3"])
def test_review_short_outage_retries_by_itself(client, monkeypatch, mode):
    monkeypatch.setattr(worker, "process_post", lambda: False)
    review_id = _polishing(client)
    calls = _break_review_save(monkeypatch, times=2)
    _turns(mode, 4)
    assert len(calls) == 3
    assert client.get(f"/api/reviews/{review_id}").json()["status"] == "polished"


def test_review_failures_while_db_down_are_not_counted(client, monkeypatch):
    review_id = _polishing(client)
    calls = _break_review_save(monkeypatch, times=5)
    monkeypatch.setattr(worker, "_db_alive", lambda: False, raising=False)
    for _ in range(5):
        with pytest.raises(OperationalError):
            worker.process_review()
    assert worker.process_review() is True  # 돌아오면 이어서 끝낸다
    assert len(calls) == 6
    assert client.get(f"/api/reviews/{review_id}").json()["status"] == "polished"


def test_review_that_cannot_even_be_closed_lets_others_run(client, monkeypatch):
    review_id = _polishing(client)
    calls = _break_review_save(monkeypatch)
    real_fail = worker._ReviewJob.fail

    def broken_fail(self, review, failure):
        raise _db_error()

    monkeypatch.setattr(worker._ReviewJob, "fail", broken_fail)
    for _ in range(2):
        with pytest.raises(OperationalError):
            worker.process_review()
    assert worker.process_review() is False  # 뒤의 일로 넘어간다
    assert worker.process_review() is False
    assert len(calls) == 3  # AI를 다시 부르지 않는다
    monkeypatch.setattr(worker._ReviewJob, "fail", real_fail)
    assert worker.process_review() is True
    assert client.get(f"/api/reviews/{review_id}").json()["status"] == "failed"


def _fake_render(scenes, music, output, workdir, look=None, sound="music", voice=None):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"new video")
    return render.RenderResult(path=output, seconds=16.0, bytes=9, elapsed=0.1, peak_mb=1.0)


@pytest.mark.parametrize("mode", ["one_line", "asks3"])
def test_clip_save_failure_keeps_previous_video(client, monkeypatch, mode):
    monkeypatch.setattr(worker, "process_post", lambda: False)
    monkeypatch.setattr(worker, "process_review", lambda: False)
    monkeypatch.setattr(render, "render", _fake_render)
    clip = _ready_clip(client)
    folder = clip_api.clip_dir(clip["id"])
    # 업로드 폴더는 시험끼리 같이 쓴다. 지워진 클립과 같은 번호를 받으면 다른 시험이 남긴 영상이 섞인다
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    old, old_capcut = folder / "clip-1.mp4", folder / "capcut-1.mp4"
    old.write_bytes(b"old video")
    old_capcut.write_bytes(b"old capcut")
    old_path = old.relative_to(get_settings().upload_dir).as_posix()
    _set(models.Clip, clip["id"], status=models.CLIP_RENDER_QUEUED, style=models.CLIP_STYLE_STORY, video_path=old_path)

    real = worker._ClipRenderJob.save

    def save_then_lose_commit(self, session, row, result):
        real(self, session, row, result)

        def lost():
            raise _db_error()

        session.commit = lost

    with monkeypatch.context() as broken:
        broken.setattr(worker._ClipRenderJob, "save", save_then_lose_commit)
        _turns(mode, 1)
        _wait_render()

    assert old.read_bytes() == b"old video" and old_capcut.read_bytes() == b"old capcut"
    with SessionLocal() as session:
        row = session.get(models.Clip, clip["id"])
        assert row.video_path == old_path and row.status == models.CLIP_READY
        assert FRIENDLY in row.error and "UPDATE" not in row.error
    after = client.get(f"/api/clips/{clip['id']}").json()
    assert after["video_url"] and after["capcut_url"]

    # 다음에 완성되면 예전 것과 저장 못 한 것이 함께 치워진다
    _set(models.Clip, clip["id"], status=models.CLIP_RENDER_QUEUED)
    _turns(mode, 1)
    _wait_render()
    with SessionLocal() as session:
        current = session.get(models.Clip, clip["id"]).video_path.rsplit("/", 1)[1]
    assert sorted(p.name for p in folder.glob("*.mp4")) == sorted([current, current.replace("clip-", "capcut-")])


def _wait_render() -> None:
    """운영 방식은 영상 묶기를 제 스레드에서 한다."""
    for thread in threading.enumerate():
        if thread.name.startswith("shortform-"):
            thread.join(10)


def test_db_error_in_draft_shows_plain_words(client, monkeypatch):
    post_id = _create_post(client)
    monkeypatch.setattr(worker, "get_provider", lambda: _Provider(_db_error()))
    assert worker.process_post() is True
    assert client.get(f"/api/posts/{post_id}").json()["error"] == FRIENDLY


def test_other_errors_keep_their_words():
    assert "원문: boom" in worker._friendly(RuntimeError("boom"))
    assert "원문: boom" in worker._unexpected(RuntimeError("boom"))
    assert worker._unexpected(_db_error()) == worker._friendly(_db_error()) == FRIENDLY
