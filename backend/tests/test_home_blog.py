"""홈 '한눈에 보기' 블로그 요약(GET /api/home/blog, docs/tasks/home.md)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models
from app.auth import current_user
from app.db import SessionLocal, get_session
from app.main import app


def _user(name: str) -> int:
    with SessionLocal() as session:
        user = models.User(username=f"{name}{uuid.uuid4().hex[:8]}", display_name=name)
        session.add(user)
        session.commit()
        return user.id


def _post(owner_id: int, status: str, name: str = "", updated_days_ago: float = 0) -> int:
    with SessionLocal() as session:
        post = models.Post(owner_id=owner_id, status=status, store_name=name)
        session.add(post)
        session.commit()
        if updated_days_ago:
            # onupdate가 덮어쓰지 않게 표 단위 UPDATE로 시각만 바꾼다
            when = datetime.now(timezone.utc) - timedelta(days=updated_days_ago)
            session.query(models.Post).filter_by(id=post.id).update(
                {"updated_at": when}, synchronize_session=False
            )
            session.commit()
        return post.id


@pytest.fixture
def as_user():
    """요청마다 지정한 계정으로 로그인한 것처럼 만든다(다른 테스트가 만든 글과 섞이지 않게 새 계정)."""
    state: dict = {}

    def fake_user(session: Session = Depends(get_session)) -> models.User:
        return session.get(models.User, state["id"])

    app.dependency_overrides[current_user] = fake_user
    try:
        with TestClient(app) as client:
            def login(user_id: int) -> TestClient:
                state["id"] = user_id
                return client
            yield login
    finally:
        app.dependency_overrides.pop(current_user, None)


def _stats(body: dict) -> dict:
    return {stat["key"]: stat["value"] for stat in body["stats"]}


def test_empty_state(as_user):
    client = as_user(_user("empty"))
    response = client.get("/api/home/blog")
    assert response.status_code == 200, response.text
    body = response.json()
    assert _stats(body) == {"drafts": 0, "approved": 0, "published_week": 0, "working": 0}
    assert [stat["key"] for stat in body["stats"]] == ["drafts", "approved", "published_week", "working"]
    assert all(stat["href"].startswith("/blog?tab=") for stat in body["stats"])
    assert body["todos"] == []
    assert body["updated_at"]


def test_counts_and_todos_only_mine(as_user):
    me, other = _user("me"), _user("other")
    old_draft = _post(me, models.DRAFT, "앙호두", updated_days_ago=2)
    new_draft = _post(me, models.DRAFT, "카페솔")
    mid_draft = _post(me, models.DRAFT, "국수집", updated_days_ago=1)
    _post(me, models.DRAFT, "제일오래", updated_days_ago=5)
    _post(me, models.APPROVED, "올릴곳")
    _post(me, models.QUEUED)
    _post(me, models.GENERATING)
    _post(me, models.PUBLISHED, "이번주", updated_days_ago=3)
    _post(me, models.PUBLISHED, "지난달", updated_days_ago=30)
    failed = _post(me, models.FAILED, "실패집")
    # 다른 계정 것은 세지 않는다
    for status in (models.DRAFT, models.APPROVED, models.QUEUED, models.PUBLISHED, models.FAILED):
        _post(other, status, "남의것")

    body = as_user(me).get("/api/home/blog").json()
    assert _stats(body) == {"drafts": 4, "approved": 1, "published_week": 1, "working": 2}

    todos = body["todos"]
    # 실패(15)가 먼저, 그다음 초안 확인(20) 최근 것부터 3개
    assert [todo["href"] for todo in todos] == [
        f"/posts/{failed}", f"/posts/{new_draft}", f"/posts/{mid_draft}", f"/posts/{old_draft}",
    ]
    assert todos[0] == {
        "key": f"post-{failed}", "title": "실패집 다시 쓰기", "detail": "초안을 만들지 못했어요",
        "href": f"/posts/{failed}", "action": "다시 쓰기", "due_days": None, "priority": 15,
    }
    assert todos[1]["title"] == "카페솔 초안 확인"
    assert todos[1]["action"] == "확인하기"
    assert todos[1]["priority"] == 20
    assert all("남의것" not in todo["title"] for todo in todos)

    other_body = as_user(other).get("/api/home/blog").json()
    assert _stats(other_body) == {"drafts": 1, "approved": 1, "published_week": 1, "working": 1}


def test_todos_capped_at_five(as_user):
    me = _user("many")
    for i in range(4):
        _post(me, models.FAILED, f"실패{i}")
    for i in range(3):
        _post(me, models.DRAFT, f"초안{i}")
    todos = as_user(me).get("/api/home/blog").json()["todos"]
    assert len(todos) == 5
    assert [todo["priority"] for todo in todos] == [15, 15, 15, 15, 20]


def test_untitled_post_name(as_user):
    me = _user("untitled")
    _post(me, models.DRAFT)
    todos = as_user(me).get("/api/home/blog").json()["todos"]
    assert todos[0]["title"] == "제목 없는 글 초안 확인"
