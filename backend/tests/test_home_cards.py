"""홈 '카드뉴스' 요약 GET /api/home/cards (docs/tasks/home.md): 내 것만 셈, 숫자·할 일 규칙, 빈 상태."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.db import SessionLocal, init_db
from app.main import app
from app.routes import home_cards


@pytest.fixture
def two_users():
    """다른 테스트 데이터와 섞이지 않게 새 계정 둘(나, 남)을 만들고 끝나면 그 계정 것과 계정을 지운다."""
    init_db()
    with SessionLocal() as session:
        me = models.User(username=f"home-me-{uuid4().hex[:8]}", display_name="나", password_hash="")
        other = models.User(username=f"home-other-{uuid4().hex[:8]}", display_name="남", password_hash="")
        session.add_all([me, other])
        session.commit()
        ids = (me.id, other.id)
    yield ids
    with SessionLocal() as session:
        session.execute(delete(models.Collection).where(models.Collection.owner_id.in_(ids)))
        session.execute(delete(models.User).where(models.User.id.in_(ids)))
        session.commit()


def _add(session, owner_id, status, title="", error="", minutes_ago=0):
    collection = models.Collection(owner_id=owner_id, title=title, status=status, error=error)
    session.add(collection)
    session.flush()
    collection.updated_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    session.commit()
    return collection.id


def _summary(user_id):
    with SessionLocal() as session:
        return home_cards(session=session, user=session.get(models.User, user_id))


def test_empty_state(two_users):
    me, _ = two_users
    summary = _summary(me)
    assert [(s.key, s.label, s.value, s.href) for s in summary.stats] == [
        ("done", "완성", 0, "/collections?tab=done"),
        ("published", "올림 완료", 0, "/collections?tab=published"),
        ("working", "쓰는 중", 0, "/collections?tab=working"),
    ]
    assert summary.todos == [] and summary.updated_at is not None


def test_counts_only_mine_and_todo_rules(two_users):
    me, other = two_users
    with SessionLocal() as session:
        old_draft = _add(session, me, models.DRAFT, "구미 디저트", minutes_ago=30)
        new_draft = _add(session, me, models.DRAFT, "", minutes_ago=5)
        failed = _add(session, me, models.FAILED, "수원 맛집", error="Codex 한도 초과\n자세한 로그", minutes_ago=60)
        _add(session, me, models.PUBLISHED)
        _add(session, me, models.QUEUED)
        _add(session, me, models.GENERATING)
        for status in (models.DRAFT, models.DRAFT, models.FAILED, models.PUBLISHED, models.QUEUED):
            _add(session, other, status, "남의 것")
    summary = _summary(me)
    assert {s.key: s.value for s in summary.stats} == {"done": 2, "published": 1, "working": 2}
    # 실패(15)가 먼저, 그다음 안 올린 완성본(25)을 최근 것부터. 남의 것은 없다
    assert [(t.key, t.priority, t.action) for t in summary.todos] == [
        (f"collection-{failed}", 15, "다시 만들기"),
        (f"collection-{new_draft}", 25, "올리러 가기"),
        (f"collection-{old_draft}", 25, "올리러 가기"),
    ]
    assert summary.todos[0].title == "수원 맛집 다시 만들기" and summary.todos[0].detail == "Codex 한도 초과"
    assert summary.todos[1].title == f"카드뉴스 {new_draft}번 인스타에 올리기"
    assert all(t.href == f"/collections/{t.key.split('-')[1]}" and t.due_days is None for t in summary.todos)
    assert "남의 것" not in " ".join(t.title for t in summary.todos)


def test_todos_capped_at_five_failed_first(two_users):
    me, _ = two_users
    with SessionLocal() as session:
        failed = [_add(session, me, models.FAILED, f"실패 {i}", minutes_ago=i) for i in range(2)]
        for i in range(6):
            _add(session, me, models.DRAFT, f"완성 {i}", minutes_ago=10 + i)
    summary = _summary(me)
    assert len(summary.todos) == 5
    assert [t.key for t in summary.todos[:2]] == [f"collection-{i}" for i in failed]
    assert [t.title for t in summary.todos[2:]] == [f"완성 {i} 인스타에 올리기" for i in range(3)]
    assert summary.stats[0].value == 6


def test_endpoint_shape():
    with TestClient(app) as client:
        response = client.get("/api/home/cards")
    assert response.status_code == 200, response.text
    data = response.json()
    assert [s["key"] for s in data["stats"]] == ["done", "published", "working"]
    assert len(data["todos"]) <= 5 and "updated_at" in data
