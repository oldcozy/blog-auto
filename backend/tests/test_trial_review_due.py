"""무신사 체험단 후기: 결과 확인이 읽은 후기 마감(review_due_at)과 TrialOut의 review·review_due
(docs/tasks/musinsa-trial-review.md '체험단 담당'). 대상 사이트·실제 Aside에 접근하지 않는다."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app
from app.trials.schemas import KST, parse_review_due
from tests.test_trial_after import AUTH, TOKEN, _me, add_trial, claim_check, online, trial_row
from tests.test_trial_agent_bridge import bridge

TABLES = (models.ProductReview, models.TrialCheck, models.TrialExecution, models.TrialAgentConnection, models.Trial,
          models.TrialPick, models.TrialSettings)


def _wipe():
    with SessionLocal() as session:
        for model in TABLES:
            session.execute(delete(model))
        session.commit()


@pytest.fixture(autouse=True)
def no_daily_pick(monkeypatch):
    from app.trials import daily
    monkeypatch.setattr(daily, "ensure_daily_pick", lambda session: 0)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_token", TOKEN)
    init_db()
    _wipe()
    with TestClient(app) as client:
        yield client
    _wipe()


def _today():
    return datetime.now(timezone.utc).astimezone(KST).date()


def add_review(trial_id, status="todo", updated_at=None):
    with SessionLocal() as session:
        review = models.ProductReview(owner_id=_me(), platform="musinsa", kind="trial", trial_id=trial_id, status=status)
        if updated_at is not None:
            review.updated_at = updated_at
        session.add(review)
        session.commit()
        return review.id


def _kst_day(value):
    value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return value.astimezone(KST).date().isoformat()


# ---------------------------------------------------------------- 날짜 해석

def test_parse_review_due_formats_and_year_rollover():
    ref = datetime(2026, 11, 27, 3, tzinfo=timezone.utc)
    assert _kst_day(parse_review_due("26.12.07까지 후기 등록 필수", ref)) == "2026-12-07"
    assert _kst_day(parse_review_due("2026-12-07", ref)) == "2026-12-07"
    assert _kst_day(parse_review_due("12.07까지", ref)) == "2026-12-07"
    assert _kst_day(parse_review_due("11.27", ref)) == "2026-11-27"  # 오늘은 오늘
    # 연말에 본 연도 없는 1월 날짜는 다음 해
    late = datetime(2026, 12, 28, 3, tzinfo=timezone.utc)
    assert _kst_day(parse_review_due("01.05까지 후기 등록 필수", late)) == "2027-01-05"
    # 한국 시간으로 이미 다음 날이면 그날 기준(UTC 12/31 16시 = 한국 1/1 1시)
    assert _kst_day(parse_review_due("12.31", datetime(2026, 12, 31, 16, tzinfo=timezone.utc))) == "2027-12-31"
    for empty in ("", None, "후기 등록 필수", 3, "26.13.40"):
        assert parse_review_due(empty, ref) is None


# ---------------------------------------------------------------- 결과 확인 반영

def _submit(client, items, mode="incremental"):
    online(client)
    response = client.post("/api/trials/checks", json={"mode": mode})
    assert response.status_code == 201, response.text
    check_id = response.json()["id"]
    _, owner, _ = claim_check(client)
    response = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json={**owner, "items": items})
    assert response.status_code == 200, response.text
    return response.json()


def test_check_saves_review_due_for_known_win_card_and_keeps_old_value(client):
    due = (_today() + timedelta(days=10)).strftime("%y.%m.%d")
    # 이미 선정으로 아는 카드(known)여도 당첨 탭 줄의 후기 마감을 남긴다
    known = add_trial(21, status="selected", history_id="215000021")
    kept = add_trial(22, status="received", history_id="215000022")
    with SessionLocal() as session:
        session.get(models.Trial, kept).review_due_at = datetime(2026, 12, 9, 3, tzinfo=timezone.utc)
        session.commit()
    target = add_trial(23, history_id="215000023", announce_at=datetime.now(timezone.utc) - timedelta(days=1))
    items = [
        {"history_id": "215000021", "tab": "당첨", "title": "상품 21", "result": "selected",
         "review_due": f"{due}까지 후기 등록 필수"},
        {"history_id": "215000022", "tab": "당첨", "title": "상품 22", "result": "selected", "review_due": ""},
        {"history_id": "215000023", "tab": "당첨", "title": "상품 23", "result": "selected",
         "review_due": (_today() + timedelta(days=9)).isoformat()},
    ]
    _submit(client, items)
    assert _kst_day(trial_row(known).review_due_at) == (_today() + timedelta(days=10)).isoformat()
    assert trial_row(known).status == "selected"
    assert _kst_day(trial_row(kept).review_due_at) == "2026-12-09"  # 빈 값으로 덮지 않음
    assert trial_row(target).status == "selected"
    assert _kst_day(trial_row(target).review_due_at) == (_today() + timedelta(days=9)).isoformat()


def test_check_review_due_in_full_mode_and_new_value_replaces_old(client):
    trial_id = add_trial(31, status="selected", history_id="215000031")
    with SessionLocal() as session:
        session.get(models.Trial, trial_id).review_due_at = datetime(2026, 1, 1, 3, tzinfo=timezone.utc)
        session.commit()
    new_due = _today() + timedelta(days=5)
    _submit(client, [{"history_id": "215000031", "tab": "당첨", "title": "상품 31", "result": "selected",
                      "review_due": new_due.isoformat()}], mode="full")
    assert _kst_day(trial_row(trial_id).review_due_at) == new_due.isoformat()


# ---------------------------------------------------------------- TrialOut

def test_trial_out_review_due_prefers_musinsa_date_and_shows_before_received(client):
    today = _today()
    selected = add_trial(41, status="selected")
    assert client.get(f"/api/trials/{selected}").json()["review_due"] is None
    with SessionLocal() as session:
        session.get(models.Trial, selected).review_due_at = datetime.combine(
            today + timedelta(days=4), datetime.min.time(), KST).astimezone(timezone.utc) + timedelta(hours=12)
        session.commit()
    out = client.get(f"/api/trials/{selected}").json()
    assert out["review_due"] == (today + timedelta(days=4)).isoformat() and out["review_days_left"] == 4
    assert out["review_due_at"] is not None and out["review"] is None
    # 받은 날이 있어도 무신사 마감이 먼저
    out = client.patch(f"/api/trials/{selected}", json={"received_at": today.isoformat()}).json()
    assert out["review_due"] == (today + timedelta(days=4)).isoformat()
    # 무신사 마감이 없으면 예전처럼 받은 날 + 10일
    received = add_trial(42, status="received")
    out = client.patch(f"/api/trials/{received}", json={"received_at": today.isoformat()}).json()
    assert out["review_due"] == (today + timedelta(days=10)).isoformat() and out["review_days_left"] == 10


def test_trial_out_review_is_latest_linked_review(client):
    first = add_trial(51, status="selected")
    second = add_trial(52, status="received")
    none = add_trial(53, status="selected")
    old = datetime(2026, 11, 1, tzinfo=timezone.utc)
    add_review(first, "posted", updated_at=old)
    latest = add_review(first, "draft", updated_at=old + timedelta(days=3))
    only = add_review(second, "polished")
    assert client.get(f"/api/trials/{first}").json()["review"] == {"id": latest, "status": "draft"}
    rows = {t["id"]: t for t in client.get("/api/trials").json()}
    assert rows[first]["review"] == {"id": latest, "status": "draft"}
    assert rows[second]["review"] == {"id": only, "status": "polished"}
    assert rows[none]["review"] is None
    # 상태를 바꾼 응답에도 붙는다
    assert client.patch(f"/api/trials/{second}", json={"note": "메모"}).json()["review"]["id"] == only


def test_home_todo_counts_selected_card_with_musinsa_due(client):
    trial_id = add_trial(61, status="selected", title="발열 내의")
    with SessionLocal() as session:
        session.get(models.Trial, trial_id).review_due_at = datetime.combine(
            _today() + timedelta(days=2), datetime.min.time(), KST).astimezone(timezone.utc) + timedelta(hours=12)
        session.commit()
    todos = client.get("/api/home/trials").json()["todos"]
    todo = next(t for t in todos if t["key"] == f"trial-review-{trial_id}")
    assert todo["due_days"] == 2 and todo["href"] == "/trials?tab=after" and todo["action"] == "후기 쓰기"


# ---------------------------------------------------------------- 연결기 지시문

def test_check_prompt_asks_review_due_on_win_tab_in_every_mode():
    base = {"id": 1, "trials": [{"id": 3, "title": "니트", "applied_at": "2026-11-16T00:00:00+00:00"}],
            "known": [{"trial_id": 9, "history_id": "215367744", "title": "발열 내의", "applied_date": "2026-11-10"}]}
    sync = {"id": 2, "mode": "sync", "app_counts": {"전체": 1, "신청": 0, "당첨": 1, "종료": 0},
            "app_history": {"당첨": ["215367744"]}, "unlinked": []}
    for check in ({**base, "mode": "incremental"}, {**base, "mode": "full"}, sync):
        text = bridge.check_prompt(check)
        assert '"review_due"' in text and "후기 등록 필수" in text, check.get("mode")
        assert "이미 있는(이미 반영된·결과를 아는) 카드여도 모두 items" in text, check.get("mode")
        assert "[체험단 후기 작성] 버튼은 절대 누르지 마세요" in text and "후기 작성([체험단 후기 작성] 포함)" in text
    assert "숫자가 같아도 열어" in bridge.check_prompt(sync)
    item = bridge.check_item({"result": "selected", "review_due": "2026-12-07", "title": "x"})
    assert item["review_due"] == "2026-12-07"
