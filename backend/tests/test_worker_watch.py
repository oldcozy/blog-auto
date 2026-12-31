"""워커 멈춤 알림(이슈 #273). 시계와 메일 보내기는 가짜다(실제 메일을 보내지 않는다)."""

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import models, notify, worker_watch
from app.db import SessionLocal
from app.main import app

T0 = datetime(2026, 12, 31, 7, 0, tzinfo=timezone.utc)  # 한국 16:00
FRONT = Path(__file__).resolve().parents[2] / "frontend"


def minutes(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


def signal(at: datetime | None) -> None:
    """워커의 마지막 신호를 그 시각으로 둔다(None이면 기록 없음)."""
    with SessionLocal() as session:
        row = session.get(models.WorkerState, 1)
        if at is None:
            if row:
                session.delete(row)
        else:
            if row is None:
                row = models.WorkerState(id=1)
                session.add(row)
            row.state, row.message, row.last_seen_at = models.WORKER_IDLE, "", at
        session.commit()


@pytest.fixture(autouse=True)
def clean_signal():
    signal(None)
    yield
    signal(None)


@pytest.fixture
def sent(monkeypatch):
    box: list[tuple[str, str]] = []

    def fake(text, *, subject=None, to=None):
        assert to is None  # 공용 알림 주소
        box.append((subject, text))
        return True

    monkeypatch.setattr(notify, "send", fake)
    return box


def run(watch, first: float, last: float) -> None:
    """first분부터 last분까지 1분마다 확인한다."""
    n = first
    while n <= last:
        watch.check(minutes(n))
        n += 1


def test_one_mail_when_stopped_and_one_when_back(sent):
    watch = worker_watch.Watch(minutes(-60))
    watch._checked_at = minutes(-1)
    signal(minutes(-11))
    run(watch, 0, 30)
    assert [subject for subject, _ in sent] == ["글·영상 만들기가 멈췄어요"]
    text = sent[0][1]
    assert "12월 31일 15:49부터" in text
    assert "만들어지지 않아요" in text and "사라지지 않고" in text and "docker compose restart worker" in text

    signal(minutes(31))
    watch.check(minutes(31))
    signal(minutes(32))
    watch.check(minutes(32))
    assert [subject for subject, _ in sent][1:] == ["글·영상 만들기가 다시 움직여요"]

    run(watch, 33, 50)  # 다시 멈추면 새로 한 통
    assert len(sent) == 3


def test_ten_minutes_is_not_yet_stopped(sent):
    signal(minutes(0))
    watch = worker_watch.Watch(T0)
    run(watch, 1, 10)
    assert sent == []
    watch.check(minutes(11))
    assert len(sent) == 1


def test_just_started_app_counts_again(sent):
    signal(minutes(-600))
    watch = worker_watch.Watch(T0)
    run(watch, 0, 10)
    assert sent == []
    watch.check(minutes(11))
    assert len(sent) == 1


def test_no_signal_ever_sends_nothing(sent):
    run(worker_watch.Watch(T0), 1, 30)
    assert sent == []


def test_db_failure_is_not_a_stopped_worker(sent, monkeypatch):
    signal(minutes(0))
    watch = worker_watch.Watch(T0)

    def broken():
        raise OSError("db down")

    with monkeypatch.context() as patch:
        patch.setattr(worker_watch, "SessionLocal", broken)
        run(watch, 1, 30)
    assert sent == []
    run(watch, 31, 40)  # DB가 돌아온 뒤 10분은 기다린다
    assert sent == []
    watch.check(minutes(41))
    assert len(sent) == 1


def test_laptop_sleep_counts_again(sent):
    signal(minutes(0))
    watch = worker_watch.Watch(T0)
    watch.check(minutes(1))
    watch.check(minutes(500))  # 확인이 한참 건너뜀: 워커도 함께 자고 있었다
    assert sent == []
    run(watch, 501, 511)
    assert len(sent) == 1


def test_failed_mail_is_tried_again(monkeypatch):
    results = [False, True]
    calls = []
    monkeypatch.setattr(notify, "send", lambda text, **kw: calls.append(text) or results.pop(0))
    signal(minutes(0))
    watch = worker_watch.Watch(T0)
    run(watch, 1, 30)
    assert len(calls) == 2


def test_nothing_starts_without_notify_settings(monkeypatch):
    monkeypatch.setattr(notify, "enabled", lambda: False)
    before = set(threading.enumerate())
    worker_watch.start()()
    assert set(threading.enumerate()) == before


def test_check_error_keeps_running_and_stop_ends_thread(monkeypatch):
    called = threading.Event()
    calls = []

    def boom(self, current=None):
        calls.append(1)
        if len(calls) > 1:
            called.set()
        raise RuntimeError("boom")

    monkeypatch.setattr(notify, "enabled", lambda: True)
    monkeypatch.setattr(worker_watch, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(worker_watch.Watch, "check", boom)
    with TestClient(app) as client:  # 앱이 켜고 끄는 것까지
        assert called.wait(5)
        assert client.get("/health").status_code == 200
    assert not [t for t in threading.enumerate() if t.name == worker_watch.THREAD_NAME]


@pytest.mark.parametrize("path", ["components/ProofreadPanel.tsx", "components/StoreLookup.tsx"])
def test_waiting_screens_show_the_shared_worker_notice(path):
    source = (FRONT / path).read_text(encoding="utf-8")
    assert 'from "@/components/WorkerNotice"' in source
    assert "<WorkerNotice worker={worker} />" in source and "api.workerStatus()" in source
