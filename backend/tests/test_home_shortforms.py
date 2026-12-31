"""홈 '오늘 할 일'의 숏폼(GET /api/home/shortforms)과 묵은 줄 빼기(클립 대본·카드뉴스 올리기 14일). docs/tasks/home.md, 이슈 #228."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.clips.api import home_clips
from app.db import SessionLocal, init_db
from app.main import app
from app.routes import home_cards
from app.shortform import states
from app.shortform.api import home_shortforms


@pytest.fixture
def two_users():
    init_db()
    with SessionLocal() as session:
        me = models.User(username=f"hs-me-{uuid4().hex[:8]}", display_name="나", password_hash="")
        other = models.User(username=f"hs-other-{uuid4().hex[:8]}", display_name="남", password_hash="")
        session.add_all([me, other])
        session.commit()
        ids = (me.id, other.id)
    yield ids
    with SessionLocal() as session:
        session.execute(delete(models.Shortform).where(models.Shortform.owner_id.in_(ids)))
        session.execute(delete(models.Clip).where(models.Clip.owner_id.in_(ids)))
        session.execute(delete(models.Collection).where(models.Collection.owner_id.in_(ids)))
        session.execute(delete(models.User).where(models.User.id.in_(ids)))
        session.commit()


def _add(model, owner_id, status, age=timedelta(0), **values):
    with SessionLocal() as session:
        row = model(owner_id=owner_id, status=status, updated_at=datetime.now(timezone.utc) - age, **values)
        session.add(row)
        session.commit()
        return row.id


def _sf(owner_id, status, minutes_ago=0, **values):
    return _add(models.Shortform, owner_id, status, timedelta(minutes=minutes_ago), **values)


def _summary(view, user_id):
    with SessionLocal() as session:
        return view(session=session, user=session.get(models.User, user_id))


def test_empty_state(two_users):
    me, _ = two_users
    summary = _summary(home_shortforms, me)
    assert summary.stats == [] and summary.todos == []


DETAILS = {
    models.SF_TOPIC_WAIT: "주제를 고를 차례예요",
    models.SF_SCRIPT_REVIEW: "대본을 확인할 차례예요",
    models.SF_VOICE_WAIT: "그림과 목소리를 고를 차례예요",
    models.SF_FINAL_REVIEW: "영상이 다 됐어요, 확인해 주세요",
}


@pytest.mark.parametrize("status", list(states.NEXT_ACTION))
def test_each_human_state(two_users, status):
    me, _ = two_users
    sf = _sf(me, status, title="바다 이야기")
    [todo] = _summary(home_shortforms, me).todos
    assert (todo.key, todo.href, todo.action, todo.detail) == (f"shortform-{sf}", f"/shortform/{sf}", "확인하기", DETAILS[status])
    assert todo.title == "바다 이야기"
    assert todo.priority == (13 if status == models.SF_FINAL_REVIEW else 18)


def test_excludes_others_working_and_ended(two_users):
    me, other = two_users
    for status in (*states.QUEUED, *states.WORKING, models.SF_APPROVED, models.SF_CANCELLED):
        _sf(me, status, error="예전 까닭")
    for status in states.NEXT_ACTION:
        _sf(other, status)
    assert _summary(home_shortforms, me).todos == []


def test_error_episode(two_users):
    me, _ = two_users
    _sf(me, models.SF_SCRIPT_REVIEW, seed="주제만", error="대본을 다시 쓰지 못했어요\n자세한 까닭")
    [todo] = _summary(home_shortforms, me).todos
    assert (todo.priority, todo.detail, todo.title) == (15, "대본을 다시 쓰지 못했어요", "주제만")


def test_four_most_recent_mixed(two_users):
    me, _ = two_users
    ids = [_sf(me, status, minutes_ago=i) for i, status in enumerate(
        [models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW, models.SF_TOPIC_WAIT, models.SF_SCRIPT_REVIEW, models.SF_FINAL_REVIEW])]
    assert [t.key for t in _summary(home_shortforms, me).todos] == [f"shortform-{i}" for i in ids[:4]]


def test_stale_boundary_clips_and_cards(two_users):
    me, _ = two_users
    just, over = timedelta(days=14, minutes=-5), timedelta(days=14, minutes=5)
    fresh_clip = _add(models.Clip, me, models.CLIP_READY, just, scenes=[])
    _add(models.Clip, me, models.CLIP_READY, over, scenes=[])
    failed_clip = _add(models.Clip, me, models.CLIP_FAILED, over, scenes=[])
    fresh_card = _add(models.Collection, me, models.DRAFT, just)
    _add(models.Collection, me, models.DRAFT, over)
    failed_card = _add(models.Collection, me, models.FAILED, over)

    clips, cards = _summary(home_clips, me), _summary(home_cards, me)
    assert [t.key for t in clips.todos] == [f"clip-{failed_clip}", f"clip-{fresh_clip}"]
    assert [t.key for t in cards.todos] == [f"collection-{failed_card}", f"collection-{fresh_card}"]
    # 숫자는 묵은 것도 그대로 센다
    assert {s.key: s.value for s in clips.stats}["ready"] == 2
    assert {s.key: s.value for s in cards.stats}["done"] == 2


def test_endpoint_shape():
    with TestClient(app) as client:
        response = client.get("/api/home/shortforms")
    assert response.status_code == 200, response.text
    assert response.json()["stats"] == [] and len(response.json()["todos"]) <= 4
