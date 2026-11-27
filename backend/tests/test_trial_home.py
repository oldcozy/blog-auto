"""홈 '한눈에 보기' 체험단 요약(GET /api/home/trials, docs/tasks/home.md): 내 것만, 숫자·할 일 규칙, 빈 상태."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, users
from app.db import SessionLocal, init_db
from app.main import app
from app.trials import daily
from app.trials.routes import home_router
from app.trials.schemas import KST

TABLES = (models.TrialSeen, models.TrialCheck, models.TrialExecution, models.TrialAgentConnection, models.Trial,
          models.TrialPick, models.TrialSettings)
OTHER = "home_other"

# main.py가 아직 home_router를 붙이지 않았으면 시험용으로 붙인다(메인이 붙이면 그대로 쓴다)
if not any(getattr(r, "path", "") == "/api/home/trials" for r in app.routes):
    app.include_router(home_router)


def wipe():
    with SessionLocal() as session:
        for model in TABLES:
            session.execute(delete(model))
        session.execute(delete(models.User).where(models.User.username == OTHER))
        session.commit()


@pytest.fixture
def client():
    init_db()
    wipe()
    with TestClient(app) as client:
        yield client
    wipe()


def me() -> int:
    with SessionLocal() as session:
        return users.local_user(session).id


def other() -> int:
    with SessionLocal() as session:
        user = models.User(username=OTHER, display_name="다른 사람", aside_profile="other")
        session.add(user)
        session.commit()
        return user.id


def add(event, status, owner=None, **values):
    with SessionLocal() as session:
        trial = models.Trial(owner_id=owner or me(), source="musinsa", source_key=str(event),
                             url=f"https://www.musinsa.com/preuser/events/{event}", title=values.pop("title", f"상품 {event}"),
                             status=status, **values)
        session.add(trial)
        session.commit()
        return trial.id


def stats(body):
    return {s["key"]: s["value"] for s in body["stats"]}


def test_empty_state(client):
    body = client.get("/api/home/trials").json()
    assert [s["key"] for s in body["stats"]] == ["new_today", "candidates", "applied", "after"]
    assert stats(body) == {"new_today": None, "candidates": 0, "applied": 0, "after": 0}
    hrefs = {s["key"]: s["href"] for s in body["stats"]}
    assert hrefs["applied"] == "/trials?tab=applied" and hrefs["after"] == "/trials?tab=after"
    # 탭 이름 AI Pick(2026-11-17). 오늘 고르기가 안 돌았으면 '오늘 새로'는 값 없이 note '아직 안 훑음'
    assert [s["label"] for s in body["stats"]] == ["오늘 새로", "AI Pick", "신청완료", "선정결과"]
    assert [s["note"] for s in body["stats"]] == ["아직 안 훑음", None, None, None]
    assert body["todos"] == [] and body["updated_at"]


def test_counts_and_todos_are_mine_only(client):
    now = datetime.now(timezone.utc)
    for n, status in enumerate(("new", "planned", "applied", "selected", "skipped"), 1):
        add(n, status)
    soon = add(10, "received", title="블랙 니트", received_at=now - timedelta(days=8))  # 마감 2일 남음
    add(11, "received", received_at=now - timedelta(days=1))  # 9일 남음: 할 일 아님
    over = add(12, "received", title="지난 후기", received_at=now - timedelta(days=12))  # 지남
    add(13, "applied", announce_at=now - timedelta(days=1))
    add(14, "applied", announce_at=now + timedelta(days=3))  # 발표 전
    who = other()
    for n in range(20, 25):
        add(n, "new", owner=who)
    add(30, "applied", owner=who, announce_at=now - timedelta(days=1))
    add(31, "received", owner=who, received_at=now - timedelta(days=9))
    with SessionLocal() as session:  # 다른 사람의 로그인 풀림은 내 할 일이 아니다
        session.add(models.TrialCheck(owner_id=who, status="failed", trigger="manual", message="응모 내역을 읽지 못함(로그인·인증 확인 필요)",
                                      finished_at=now))
        session.commit()

    body = client.get("/api/home/trials").json()
    assert stats(body) == {"new_today": None, "candidates": 2, "applied": 3, "after": 4}
    todos = body["todos"]
    assert [t["key"] for t in todos] == [f"trial-review-{over}", f"trial-review-{soon}", "trials-announced"]
    first = todos[0]
    assert first["due_days"] == -2 and first["priority"] == 0 and "지났어요" in first["detail"]
    assert todos[1] == {**todos[1], "due_days": 2, "priority": 2, "href": "/trials?tab=after", "action": "후기 쓰기"}
    assert todos[2]["title"] == "발표 완료 1개 결과 확인" and todos[2]["priority"] == 12 and todos[2]["href"] == "/trials?tab=applied"
    # 무신사 보안 확인에 막힌 동안은 [결과 확인]을 재촉하지 않고 당첨 알림 → [선정됐어요]로 안내
    with SessionLocal() as session:
        me = users.local_user(session).id
        session.add(models.TrialCheck(owner_id=me, status="failed", trigger="daily", result={"challenge": True},
                                      message="보안 확인", finished_at=now))
        session.commit()
    todo = client.get("/api/home/trials").json()["todos"][2]
    assert todo["key"] == "trials-announced" and "당첨 알림" in todo["title"] and "[선정됐어요]" in todo["detail"]
    assert todo["action"] == "보기"


def test_login_lost_todo_and_new_today(client):
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        session.add(models.TrialCheck(owner_id=me(), status="failed", trigger="daily",
                                      message="확인하지 못했어요: 응모 내역을 읽지 못함(로그인·인증 확인 필요)",
                                      finished_at=now, updated_at=now))
        session.commit()
    # 로그인 풀림 안내는 이제 service_logins만 본다(홈 빨간 줄은 메인). 메시지 짐작으로 체험단 할 일을 만들지 않는다(T9·T13)
    todos = client.get("/api/home/trials").json()["todos"]
    assert not any(t["key"] == "trials-login" for t in todos)

    # 그 뒤 고르기가 잘 끝나면 로그인이 돌아온 것이다. 그 고르기가 본 번호를 기록했으면 '오늘 새로'가 숫자
    with SessionLocal() as session:
        pick = models.TrialPick(owner_id=me(), prompt="니트", max_count=150, status="done", trigger="manual",
                                result={"added": 1, "new": 2, "seen_recorded": True}, message="후보 1개",
                                created_at=now + timedelta(seconds=1), updated_at=now + timedelta(minutes=1))
        session.add(pick)
        for key in ("1", "2"):
            session.add(models.TrialSeen(owner_id=me(), source="musinsa", source_key=key, first_seen_at=now - timedelta(days=2),
                                         last_seen_at=now))
        session.add(models.TrialSeen(owner_id=me(), source="musinsa", source_key="3", first_seen_at=now, last_seen_at=now))
        session.commit()
    body = client.get("/api/home/trials").json()
    assert not any(t["key"] == "trials-login" for t in body["todos"])
    # 기록 시작은 이틀 전이라 오늘은 baseline이 아니고, 오늘 처음 본 번호 1개
    today = daily.kst_day(now)
    assert today == now.astimezone(KST).date()
    assert stats(body)["new_today"] == 1
    stat = next(s for s in body["stats"] if s["key"] == "new_today")
    assert stat["label"] == "오늘 새로" and stat["note"] is None


def _new_today(client):
    stat = next(s for s in client.get("/api/home/trials").json()["stats"] if s["key"] == "new_today")
    assert stat["label"] == "오늘 새로"
    return stat["value"], stat["note"]


def test_new_today_first_record_day_is_not_a_count(client):
    """첫 기록인 날은 열려 있던 체험단을 처음 다 기록한 것이라 '오늘 새로 179'가 아니라 '처음 기록'."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        session.add(models.TrialPick(owner_id=me(), prompt="니트", max_count=150, status="done", trigger="daily",
                                     result={"added": 14, "new": 179, "seen_recorded": True, "baseline": True},
                                     message="처음 기록", created_at=now, updated_at=now))
        for key in range(179):
            session.add(models.TrialSeen(owner_id=me(), source="musinsa", source_key=str(key),
                                         first_seen_at=now, last_seen_at=now))
        session.commit()
    assert _new_today(client) == (None, "처음 기록")


@pytest.mark.parametrize("status,result,label", [
    ("running", {}, "훑는 중"),
    ("done", {"added": 3}, "기록 전"),  # 본 번호를 안 보낸 예전 연결기
])
def test_new_today_scanning_and_not_recorded(client, status, result, label):
    now = datetime.now(timezone.utc)
    with SessionLocal() as session:
        session.add(models.TrialPick(owner_id=me(), prompt="니트", max_count=150, status=status, trigger="daily",
                                     active_slot=1 if status == "running" else None, result=result, message="",
                                     created_at=now, updated_at=now))
        session.commit()
    assert _new_today(client) == (None, label)
