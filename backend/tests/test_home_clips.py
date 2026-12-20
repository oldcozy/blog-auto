"""홈 '클립' 요약 GET /api/home/clips: 내 것만 셈, 숫자·할 일 규칙, 빈 상태."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete

from app import models
from app.clips.api import home_clips
from app.db import SessionLocal, init_db


@pytest.fixture
def two_users():
    init_db()
    with SessionLocal() as session:
        me = models.User(username=f"hc-me-{uuid4().hex[:8]}", display_name="나", password_hash="")
        other = models.User(username=f"hc-other-{uuid4().hex[:8]}", display_name="남", password_hash="")
        session.add_all([me, other])
        session.commit()
        ids = (me.id, other.id)
    yield ids
    with SessionLocal() as session:
        session.execute(delete(models.Clip).where(models.Clip.owner_id.in_(ids)))
        session.execute(delete(models.User).where(models.User.id.in_(ids)))
        session.commit()


def _add(owner_id, status, error="", minutes_ago=0, scenes=None):
    with SessionLocal() as session:
        clip = models.Clip(owner_id=owner_id, status=status, error=error, scenes=scenes or [])
        session.add(clip)
        session.flush()
        clip.updated_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        session.commit()
        return clip.id


def _summary(user_id):
    with SessionLocal() as session:
        return home_clips(session=session, user=session.get(models.User, user_id))


def test_empty_state(two_users):
    me, _ = two_users
    summary = _summary(me)
    assert [(s.key, s.value) for s in summary.stats] == [("working", 0), ("ready", 0), ("done", 0), ("failed", 0)]
    assert summary.todos == []


def test_counts_only_mine_and_todos(two_users):
    me, other = two_users
    for status in (models.CLIP_SCRIPT_QUEUED, models.CLIP_RENDERING, models.CLIP_DONE, models.CLIP_NEW):
        _add(me, status)
    failed = _add(me, models.CLIP_FAILED, error="대본 실패\n자세히", minutes_ago=5)
    ready_old = _add(me, models.CLIP_READY, minutes_ago=30, scenes=[{"photo": 1, "text": "맛집 / 발견", "seconds": 3}])
    ready_new = _add(me, models.CLIP_READY, minutes_ago=1)
    _add(other, models.CLIP_FAILED)
    _add(other, models.CLIP_DONE)

    summary = _summary(me)
    assert {s.key: s.value for s in summary.stats} == {"working": 2, "ready": 2, "done": 1, "failed": 1}
    assert [t.key for t in summary.todos] == [f"clip-{failed}", f"clip-{ready_new}", f"clip-{ready_old}"]
    assert summary.todos[0].priority == 15 and summary.todos[0].detail == "대본 실패"
    assert summary.todos[2].title == "맛집 발견 대본 확인"


def test_todos_capped_at_five(two_users):
    me, _ = two_users
    for _ in range(4):
        _add(me, models.CLIP_FAILED)
    for _ in range(4):
        _add(me, models.CLIP_READY)
    assert len(_summary(me).todos) == 5
