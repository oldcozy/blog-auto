"""매일 체험단 소식: 하루 한 번 자동 고르기 조건, claim 순서, 본 번호(scanned_ids) → 새로 올라온 수, 소식 API 집계, 계정 분리.

대상 사이트에 접속하지 않는다. 시계는 app.trials.daily.now를 바꿔 정한다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app import models, users
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app
from app.trials import daily
from app.trials.schemas import KST

AUTH = {"Authorization": "Bearer " + "t" * 40}
TABLES = (models.TrialSeen, models.TrialExecution, models.TrialAgentConnection, models.Trial, models.TrialPick,
          models.TrialSettings)
OTHER = "daily_other"


YEAR, MONTH = 2026, 11  # 가짜 시계의 연·월. 바꿔도 통과해야 한다(실제 날짜와 무관한지 확인용)


def kst(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(YEAR, MONTH, day, hour, minute, tzinfo=KST).astimezone(timezone.utc)


def day_label(day: int) -> str:
    return f"{YEAR:04d}-{MONTH:02d}-{day:02d}"


@pytest.fixture
def clock(monkeypatch):
    state = {"at": kst(17, 10)}
    monkeypatch.setattr(daily, "now", lambda: state["at"])
    return state


@pytest.fixture
def client(monkeypatch, clock):
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)
    init_db()

    def wipe():
        with SessionLocal() as session:
            for model in TABLES:
                session.execute(delete(model))
            session.execute(delete(models.User).where(models.User.username == OTHER))
            users.local_user(session).aside_profile = "test-profile"
            session.commit()

    wipe()
    with TestClient(app) as client:
        assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200
        yield client
    wipe()


def claim(client):
    data = client.post("/api/trials/agent/picks/claim", headers=AUTH).json()
    return data["pick"], data.get("claim_token", "")


def submit(client, pick_id, token, candidates=(), **extra):
    response = client.post(f"/api/trials/agent/picks/{pick_id}/result", headers=AUTH,
                           json={"claim_token": token, "candidates": list(candidates), **extra})
    assert response.status_code == 200, response.text
    return response.json()["pick"]


def cand(event):
    return {"event_id": str(event), "title": f"니트 {event}", "reason": "블랙 니트", "option": "M"}


def settings(client, **values):
    response = client.put("/api/trials/settings", json=values)
    assert response.status_code == 200, response.text
    return response.json()


def local_id():
    with SessionLocal() as session:
        return users.local_user(session).id


def add_other(profile="other-profile"):
    """두 번째 계정(로그인 없이 직접 만든다. 화면 요청은 기본 사용자로 가므로 API 대신 함수로 확인)."""
    with SessionLocal() as session:
        user = models.User(username=OTHER, display_name="다른 사람", aside_profile=profile)
        session.add(user)
        session.flush()
        session.add(models.TrialSettings(owner_id=user.id, recent_prompts=["셔츠"]))
        session.commit()
        return user.id


# ---------------------------------------------------------------- 설정

def test_settings_auto_pick_fields(client):
    data = client.get("/api/trials/settings").json()
    assert data["auto_pick"] is True and data["auto_pick_prompt"] == ""
    data = settings(client, auto_pick=False, auto_pick_prompt="  블랙 니트  ")
    assert data["auto_pick"] is False and data["auto_pick_prompt"] == "블랙 니트"
    assert client.put("/api/trials/settings", json={"auto_pick_prompt": "가" * 2001}).status_code == 422


# ---------------------------------------------------------------- 자동 고르기 만들기

def test_daily_pick_needs_time_prompt_and_runs_once_a_day(client, clock):
    # 취향 문구가 없으면 만들지 않는다
    assert claim(client)[0] is None
    news = client.get("/api/trials/daily").json()
    assert news["prompt_source"] == "none" and news["next_daily_at"] is None and "취향 문구" in news["no_prompt_message"]

    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 8, 59)  # 09시 전
    assert claim(client)[0] is None
    assert client.get("/api/trials/daily").json()["next_daily_at"] == kst(17, 9).isoformat()

    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    assert pick["prompt"] == "블랙 니트" and pick["max_count"] == 150
    with SessionLocal() as session:
        row = session.get(models.TrialPick, pick["id"])
        assert row.trigger == "daily" and row.owner_id == local_id()
    assert client.get("/api/trials/picks/current").json()["pick"]["trigger"] == "daily"
    # 로그인 풀림으로 실패하면 그날은 다시 만들지 않는다(다른 이유의 실패는 1시간 뒤 한 번 더, 아래 테스트)
    client.post(f"/api/trials/agent/picks/{pick['id']}/fail", headers=AUTH,
                json={"claim_token": token, "detail": "로그인 화면에서 멈췄어요"})
    clock["at"] = kst(17, 22)
    assert claim(client)[0] is None
    assert client.get("/api/trials/daily").json()["next_daily_at"] == kst(18, 9).isoformat()
    # 다음 날(한국 날짜) 09시 이후 다시
    clock["at"] = kst(18, 9, 30)
    assert claim(client)[0] is not None


def _fail(client, pick_id, token, detail):
    response = client.post(f"/api/trials/agent/picks/{pick_id}/fail", headers=AUTH,
                           json={"claim_token": token, "detail": detail})
    assert response.status_code == 200, response.text


def test_daily_pick_retries_once_an_hour_after_non_login_failure(client, clock):
    """시간 초과·Aside 실행 실패로 실패한 자동 고르기는 그날 한 번만 1시간 뒤 다시 한다."""
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    clock["at"] = kst(17, 9, 5)
    _fail(client, pick["id"], token, "Aside 실행 실패: Aside 응답 시간 초과(60m+30초)")
    news = client.get("/api/trials/daily").json()
    assert news["next_daily_at"] == kst(17, 10, 5).isoformat() and news["next_daily_retry"] is True
    clock["at"] = kst(17, 10, 4)
    assert claim(client)[0] is None  # 아직 1시간 안 됨
    clock["at"] = kst(17, 10, 5)
    again, token = claim(client)
    assert again is not None and again["id"] != pick["id"]
    with SessionLocal() as session:
        assert session.get(models.TrialPick, again["id"]).trigger == "daily"
    # 다시 한 것도 실패하면 그날은 끝
    _fail(client, again["id"], token, "Aside 실행 실패: browser crashed")
    clock["at"] = kst(17, 13)
    assert claim(client)[0] is None
    news = client.get("/api/trials/daily").json()
    assert news["next_daily_at"] == kst(18, 9).isoformat() and news["next_daily_retry"] is False


def test_daily_retry_skipped_when_a_pick_succeeded_after_failure(client, clock):
    """2026-11-18 실제: pick-7(daily) 실패 → 수동 고르기 성공 → 1시간 뒤에 daily 다시 하기가 또 돌았다. 그날 성공한 고르기가 있으면 안 한다."""
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    clock["at"] = kst(17, 10, 8)
    _fail(client, pick["id"], token, "Aside 실행 실패: Aside 응답 시간 초과(23m+30초)")
    assert client.get("/api/trials/daily").json()["next_daily_retry"] is True
    clock["at"] = kst(17, 10, 12)
    client.post("/api/trials/picks", json={"prompt": "셔츠"})
    manual, token = claim(client)
    submit(client, manual["id"], token, [cand(1)])
    news = client.get("/api/trials/daily").json()  # '다음 자동'에서도 다시 하기 예정이 사라진다
    assert news["next_daily_retry"] is False and news["next_daily_at"] == kst(18, 9).isoformat()
    clock["at"] = kst(17, 11, 8)
    assert claim(client)[0] is None


def test_daily_retry_still_runs_when_later_manual_pick_also_failed(client, clock):
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    _fail(client, pick["id"], token, "Aside 실행 실패: 시간 초과")
    clock["at"] = kst(17, 9, 30)
    client.post("/api/trials/picks", json={"prompt": "셔츠"})
    manual, token = claim(client)
    _fail(client, manual["id"], token, "Aside 실행 실패: 시간 초과")
    clock["at"] = kst(17, 10, 1)
    assert claim(client)[0] is not None  # 성공한 고르기가 없으니 다시 하기는 그대로


@pytest.mark.parametrize("detail", ["Aside 답을 해석하지 못함: 로그인 화면이 나와 멈췄어요", "본인 인증이 필요해요",
                                    "Aside 프로필이 연결되지 않았어요. 관리자에게 요청하세요"])
def test_daily_pick_does_not_retry_login_failure(client, clock, detail):
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    pick, token = claim(client)
    _fail(client, pick["id"], token, detail)
    clock["at"] = kst(17, 11)
    assert claim(client)[0] is None
    assert client.get("/api/trials/daily").json()["next_daily_at"] == kst(18, 9).isoformat()


def test_manual_pick_failure_is_not_retried(client, clock):
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 9, 0)
    daily_pick, token = claim(client)
    submit(client, daily_pick["id"], token, [cand(1)])
    clock["at"] = kst(17, 10)
    client.post("/api/trials/picks", json={"prompt": "셔츠"})
    manual, token = claim(client)
    _fail(client, manual["id"], token, "Aside 실행 실패: 시간 초과")
    clock["at"] = kst(17, 12)
    assert claim(client)[0] is None


def test_daily_pick_uses_recent_prompt_and_respects_switch_and_profile(client, clock):
    with SessionLocal() as session:
        session.add(models.TrialSettings(owner_id=local_id(), recent_prompts=["셔츠 L", "니트"]))
        session.commit()
    assert client.get("/api/trials/daily").json()["prompt_source"] == "recent"
    settings(client, auto_pick=False)
    assert claim(client)[0] is None
    assert client.get("/api/trials/daily").json()["next_daily_at"] is None
    settings(client, auto_pick=True)
    with SessionLocal() as session:
        users.local_user(session).aside_profile = None
        session.commit()
    assert claim(client)[0] is None
    with SessionLocal() as session:
        assert session.scalars(select(models.TrialPick)).first() is None
        users.local_user(session).aside_profile = "test-profile"
        session.commit()
    pick, _ = claim(client)
    assert pick["prompt"] == "셔츠 L"


def test_daily_pick_waits_for_running_manual_pick_and_manual_goes_first(client, clock):
    settings(client, auto_pick_prompt="니트")
    clock["at"] = kst(17, 8)
    manual = client.post("/api/trials/picks", json={"prompt": "수동 문구"}).json()
    clock["at"] = kst(17, 10)
    with SessionLocal() as session:
        assert daily.ensure_daily_pick(session) == 0  # 진행 중인 고르기가 있으면 만들지 않는다
    other = add_other()
    try:
        with SessionLocal() as session:
            assert daily.ensure_daily_pick(session) == 1  # 다른 계정(최근 문구 "셔츠")은 만든다
            daily_id = session.scalar(select(models.TrialPick.id).where(models.TrialPick.owner_id == other))
        assert daily_id > manual["id"]
        # 자동 고르기보다 나중에 만든 수동 고르기도 먼저 준다
        client.post(f"/api/trials/picks/{manual['id']}/cancel")
        late = client.post("/api/trials/picks", json={"prompt": "나중 수동"}).json()
        assert late["id"] > daily_id
        first, token = claim(client)
        assert first["id"] == late["id"]
        submit(client, late["id"], token)
        second, _ = claim(client)
        assert second["id"] == daily_id and second["prompt"] == "셔츠"
    finally:
        with SessionLocal() as session:
            session.execute(delete(models.TrialPick).where(models.TrialPick.owner_id == other))
            session.execute(delete(models.TrialSettings).where(models.TrialSettings.owner_id == other))
            session.commit()


# ---------------------------------------------------------------- 본 번호 → 새로 올라온 수

def test_scanned_ids_count_new_once_and_baseline(client, clock):
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    done = submit(client, pick["id"], token, [cand(10), cand(11)],
                  scanned_ids=["1", 2, "003", "1", "abc", True, None, "12345678901234567890"])
    # 1·2·3 + 후보 10·11(목록에 빠뜨려도 본 것)
    assert done["result"]["new"] == 5 and done["result"]["seen_total"] == 5 and done["result"]["baseline"] is True
    assert done["result"]["scanned"] == 3  # scanned를 안 보내면 받은 번호 수
    # 첫 기록은 모두 처음 본 것이라 신규 비교가 무의미하다(화면은 '처음 기록'으로 따로)
    assert done["result"]["added"] == 2 and done["result"]["added_new"] == 2
    assert done["message"].startswith("처음 기록이라 새로 올라온 수는 내일부터 나와요 · 열려 있는 전체 5건 중 2건 골랐어요")

    clock["at"] = kst(18, 10)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    done = submit(client, pick["id"], token, [], scanned=4, scanned_ids=["2", "3", "4", "10"])
    assert done["result"]["new"] == 1 and "baseline" not in done["result"] and done["result"]["scanned"] == 4
    assert done["result"]["added_new"] == 0
    assert done["message"].startswith("어제 이후 새로 올라온 체험단 1건 · 그중 0건 골랐어요\n(열려 있는 전체 4건 · 오늘 후보로 담은 것 0건)")
    with SessionLocal() as session:
        rows = {r.source_key: r for r in session.scalars(select(models.TrialSeen))}
        assert set(rows) == {"1", "2", "3", "4", "10", "11"}
        assert rows["2"].first_seen_at.replace(tzinfo=timezone.utc) == kst(17, 10)
        assert rows["2"].last_seen_at.replace(tzinfo=timezone.utc) == kst(18, 10)

    # 번호를 안 보내면(예전 연결기) 기록·new 없음
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    done = submit(client, pick["id"], token, [cand(20)])
    assert "new" not in done["result"] and "added_new" not in done["result"]
    assert done["message"].startswith("후보 1개를 추가했어요")  # 예전 문구 그대로
    assert client.post(f"/api/trials/agent/picks/{pick['id']}/result", headers=AUTH,
                       json={"claim_token": token, "scanned_ids": ["1"] * 1001}).status_code == 422


# ---------------------------------------------------------------- 소식 API

def _set_pick_day(pick_id, at):
    with SessionLocal() as session:
        session.get(models.TrialPick, pick_id).created_at = at
        session.commit()


def test_daily_news_counts_by_korean_date_and_separates_accounts(client, clock):
    # 17일: 기준일(목록 3개 + 후보 2개), 18일: 새로 2개·후보 1개, 19일: 고르기 진행 중
    clock["at"] = kst(17, 23, 30)  # 한국 17일 밤(UTC로는 17일 14:30)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick17, token = claim(client)
    _set_pick_day(pick17["id"], kst(17, 23, 30))
    submit(client, pick17["id"], token, [cand(10), cand(11)], scanned=5, scanned_ids=["1", "2", "3"])

    clock["at"] = kst(18, 0, 30)  # 한국 18일 새벽(UTC로는 아직 17일)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick18, token = claim(client)
    _set_pick_day(pick18["id"], kst(18, 0, 30))
    submit(client, pick18["id"], token, [cand(12)], scanned=40, scanned_ids=["1", "2", "3", "4"])
    # 같은 날 두 번째 고르기(새 번호 없음, 후보 없음)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    again, token = claim(client)
    _set_pick_day(again["id"], kst(18, 12))
    submit(client, again["id"], token, [], scanned=7, scanned_ids=["1"])
    with SessionLocal() as session:  # 후보를 관심 없음으로 바꿔도 '고른 수'는 그대로
        session.scalars(select(models.Trial).where(models.Trial.source_key == "12")).one().status = models.TRIAL_SKIPPED
        session.commit()

    clock["at"] = kst(19, 10)
    running = client.post("/api/trials/picks", json={"prompt": "니트"}).json()
    _set_pick_day(running["id"], kst(19, 10))

    other = add_other()
    try:
        with SessionLocal() as session:  # 다른 계정이 본 번호는 내 소식에 들어오지 않는다
            for key in ("1", "99", "100"):
                session.add(models.TrialSeen(owner_id=other, source="musinsa", source_key=key,
                                             first_seen_at=kst(18, 10), last_seen_at=kst(18, 10)))
            session.commit()

        news = client.get("/api/trials/daily?days=3").json()
        assert [d["date"] for d in news["days"]] == [day_label(19), day_label(18), day_label(17)]
        d19, d18, d17 = news["days"]
        assert news["today"] == d19
        assert d17 == {"date": day_label(17), "new": 5, "picked": 2, "picked_new": 2, "scanned": 5, "baseline": True, "recorded": True,
                       "since": "", "pick_ids": [pick17["id"]], "status": "done", "message": d17["message"]}
        assert d18["recorded"] is True and d19["recorded"] is False
        assert d18["new"] == 2 and d18["picked"] == 1 and d18["scanned"] == 40 and d18["baseline"] is False
        assert d18["picked_new"] == 1 and d19["picked_new"] is None  # 18일: 새로 본 4·12 중 고른 12
        assert d18["pick_ids"] == [pick18["id"], again["id"]] and d18["status"] == "done"
        assert d19["new"] == 0 and d19["picked"] == 0 and d19["scanned"] is None and d19["status"] == "queued"
        assert news["auto_pick"] is True and news["prompt_source"] == "recent" and news["daily_pick_hour"] == 9
        assert len(client.get("/api/trials/daily").json()["days"]) == 7
        assert client.get("/api/trials/daily?days=0").status_code == 422

        with SessionLocal() as session:
            mine = daily.news(session, session.get(models.User, other), 3)
        assert [d["new"] for d in mine["days"]] == [0, 3, 0]
        assert mine["days"][1]["baseline"] is True and mine["days"][1]["picked"] == 0
    finally:
        with SessionLocal() as session:
            session.execute(delete(models.TrialSeen).where(models.TrialSeen.owner_id == other))
            session.execute(delete(models.TrialSettings).where(models.TrialSettings.owner_id == other))
            session.commit()


def test_pick_counts_new_among_added(client, clock):
    """신규 N건 중 M건: 이번에 추가한 후보 중 이번 고르기에서 처음 본 것(이미 본 번호로 새로 고른 것은 신규가 아님)."""
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    submit(client, pick["id"], token, [], scanned_ids=["1", "2", "3"])  # 기준일(고른 것 없음)

    clock["at"] = kst(18, 10)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    # 2·3은 어제 본 것, 4·5는 오늘 처음. 후보로 3(이미 봄)·4(신규)·6(목록 번호엔 없지만 처음 봄)을 골랐다
    done = submit(client, pick["id"], token, [cand(3), cand(4), cand(6)], scanned=4, scanned_ids=["2", "3", "4", "5"])
    result = done["result"]
    assert result["new"] == 3 and result["added"] == 3 and result["added_new"] == 2
    assert done["message"].startswith("어제 이후 새로 올라온 체험단 3건 · 그중 2건 골랐어요\n(열려 있는 전체 5건 · 오늘 후보로 담은 것 3건)")  # 전체 = 본 번호 2~5 + 고른 6
    today = client.get("/api/trials/daily?days=1").json()["today"]
    assert today["new"] == 3 and today["picked"] == 3 and today["picked_new"] == 2


def test_day_without_scanned_ids_is_not_recorded(client, clock):
    """예전 연결기(본 번호를 안 보냄)로 고른 날은 new=0이 아니라 '기록 전'(recorded false)."""
    clock["at"] = kst(17, 9, 5)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    _set_pick_day(pick["id"], kst(17, 9, 5))
    done = submit(client, pick["id"], token, [cand(10), cand(11)], scanned=304)
    assert "seen_recorded" not in done["result"]
    today = client.get("/api/trials/daily?days=1").json()["today"]
    assert today == {**today, "new": 0, "picked": 2, "scanned": 304, "recorded": False, "baseline": False, "status": "done"}

    clock["at"] = kst(17, 15)
    client.post("/api/trials/picks", json={"prompt": "니트"})
    pick, token = claim(client)
    _set_pick_day(pick["id"], kst(17, 15))
    done = submit(client, pick["id"], token, [], scanned=2, scanned_ids=["1", "2"])
    assert done["result"]["seen_recorded"] is True
    today = client.get("/api/trials/daily?days=1").json()["today"]
    assert today["recorded"] is True and today["baseline"] is True and today["new"] == 2 and today["picked"] == 2


def test_pick_message_since_label_yesterday_same_day_and_skipped(client, clock):
    """2026-11-19 사용자 요청: 첫 줄의 기준 시점. 앞선 기록 고르기가 어제면 '어제 이후', 같은 날이면 '앞선 고르기(HH:MM) 이후',
    하루 이상 건너뛰었으면 '마지막 고르기(M/D) 이후'."""
    def run(at, ids):
        clock["at"] = at
        client.post("/api/trials/picks", json={"prompt": "니트"})
        pick, token = claim(client)
        return submit(client, pick["id"], token, [], scanned=len(ids), scanned_ids=ids)["message"]

    assert run(kst(10, 9), ["1"]).startswith("처음 기록이라")
    assert run(kst(10, 15), ["1", "2"]).startswith("앞선 고르기(09:00) 이후 새로 올라온 체험단 1건 · 그중 0건 골랐어요")
    assert run(kst(13, 9), ["1", "2", "3"]).startswith(f"마지막 고르기({MONTH}/10) 이후 새로 올라온 체험단 1건")
    assert run(kst(14, 9), ["4"]).startswith("어제 이후 새로 올라온 체험단 1건 · 그중 0건 골랐어요\n(열려 있는 전체 1건 · 오늘 후보로 담은 것 0건)")


def test_pick_since_label_unit():
    from app.trials.picks import since_label
    assert since_label(None, kst(14, 9)) == "지난 기록 이후"
    assert since_label(kst(13, 23, 59), kst(14, 0, 1)) == "어제 이후"
    assert since_label(kst(12, 9), kst(14, 9)) == f"마지막 고르기({MONTH}/12) 이후"


def test_daily_news_since_label(client, clock):
    """매일 소식의 '새로' 기준: 앞선 기록 고르기 날이 어제면 '어제 이후', 건너뛰었으면 '마지막 고르기(M/D) 이후'."""
    for day in (10, 13, 14):
        clock["at"] = kst(day, 9)
        client.post("/api/trials/picks", json={"prompt": "니트"})
        pick, token = claim(client)
        submit(client, pick["id"], token, [], scanned=1, scanned_ids=[str(day)])
    days = {d["date"]: d for d in client.get("/api/trials/daily?days=5").json()["days"]}
    assert days[day_label(14)]["since"] == "어제 이후"
    assert days[day_label(13)]["since"] == f"마지막 고르기({MONTH}/10) 이후"
    assert days[day_label(10)]["since"] == ""


@pytest.mark.parametrize("outcome", ["done", "cancelled", "running"])
def test_manual_pick_today_skips_daily_pick(client, clock, outcome):
    """그날(한국 날짜) 직접 고르기를 시작했으면(진행 중·성공·중단) 자동 고르기를 만들지 않는다(11-19 admin pick-14 → 15)."""
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(16, 23)  # 어제 수동 고르기는 오늘에 세지 않는다
    yesterday = client.post("/api/trials/picks", json={"prompt": "어제"}).json()
    pick, token = claim(client)
    assert pick["id"] == yesterday["id"]
    submit(client, pick["id"], token, [cand(1)])
    clock["at"] = kst(17, 10)
    manual = client.post("/api/trials/picks", json={"prompt": "셔츠"}).json()
    pick, token = claim(client)
    assert pick["id"] == manual["id"]
    if outcome == "done":
        submit(client, pick["id"], token, [cand(2)])
    elif outcome == "cancelled":
        client.post(f"/api/trials/picks/{pick['id']}/cancel")
        _fail(client, pick["id"], token, "중단")  # 연결기가 중단을 받고 닫는다(이미 닫혔으면 그대로)
    clock["at"] = kst(17, 10, 0) + timedelta(seconds=3)
    if outcome == "running":
        assert claim(client)[0] is None
        with SessionLocal() as session:
            assert daily.ensure_daily_pick(session) == 0
        return
    assert claim(client)[0] is None
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.TrialPick).where(
            models.TrialPick.trigger == "daily")) == 0
    assert client.get("/api/trials/daily").json()["next_daily_at"] == kst(18, 9).isoformat()
    clock["at"] = kst(18, 9, 30)
    assert claim(client)[0] is not None  # 다음 날은 다시 자동


def test_failed_manual_pick_does_not_skip_daily_pick(client, clock):
    settings(client, auto_pick_prompt="블랙 니트")
    clock["at"] = kst(17, 10)
    client.post("/api/trials/picks", json={"prompt": "셔츠"})
    manual, token = claim(client)
    _fail(client, manual["id"], token, "Aside 실행 실패: 시간 초과")
    pick, _ = claim(client)
    assert pick is not None and pick["prompt"] == "블랙 니트"
