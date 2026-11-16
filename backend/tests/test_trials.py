"""체험단 API(docs/tasks/trials.md): 등록·중복, 목록 정렬, 상태 변경, 일괄 신청 지시문, 결과 해석,
어댑터 합치기(사용자 값 보존), 새로 고침 미설정, 자동 갱신 주기, 설정."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models
from app.db import SessionLocal, init_db
from app.main import app
from app.trials import aside, sources
from app.trials.schemas import days_left


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _clean():
    """테스트마다 체험단과 설정을 비운다(다른 테스트 파일에 영향 없음)."""
    init_db()  # TestClient를 쓰지 않는 테스트도 테이블이 있어야 한다

    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.Trial))
            session.execute(delete(models.TrialSettings))
            session.commit()

    wipe()
    yield
    wipe()


def _add(client: TestClient, url: str = "https://gift.kakao.com/product/1", **data) -> dict:
    response = client.post("/api/trials", json={"url": url, **data})
    assert response.status_code == 201, response.text
    return response.json()


def _set(trial_id: int, **values) -> None:
    with SessionLocal() as session:
        trial = session.get(models.Trial, trial_id)
        for key, value in values.items():
            setattr(trial, key, value)
        session.commit()


# ---- 등록 ----

def test_create_manual_trial(client):
    trial = _add(client, "HTTPS://Gift.Kakao.com/product/123?tab=1#review", options="사이즈 M")
    assert trial["source"] == "manual"
    assert trial["url"] == "https://gift.kakao.com/product/123?tab=1"  # 호스트 소문자, # 뒤 버림
    assert trial["source_key"] == trial["url"]
    assert trial["title"] == "gift.kakao.com/product/123"  # 제목이 비면 호스트+경로
    assert trial["status"] == "new"
    assert trial["options"] == "사이즈 M"
    assert trial["days_left"] is None and trial["apply_end"] is None
    for key in ("brand", "image_url", "option_hint", "note", "last_error"):
        assert trial[key] == ""
    assert trial["post_id"] is None and trial["applied_at"] is None

    titled = _add(client, "https://gift.kakao.com/product/2", title="  보습 크림  ")
    assert titled["title"] == "보습 크림"


def test_create_duplicate_url_is_409(client):
    _add(client, "https://gift.kakao.com/product/1")
    response = client.post("/api/trials", json={"url": "https://GIFT.kakao.com/product/1#x"})
    assert response.status_code == 409


@pytest.mark.parametrize("url", ["ftp://a.com/x", "gift.kakao.com/product/1", "javascript:alert(1)", "https://", "https://a.com/a b"])
def test_create_rejects_bad_url(client, url):
    assert client.post("/api/trials", json={"url": url}).status_code == 422


def test_create_rejects_too_long_url(client):
    assert client.post("/api/trials", json={"url": "https://a.com/" + "x" * 1000}).status_code == 422


def test_long_url_key_is_hashed(client):
    url = "https://a.com/" + "x" * 300
    trial = _add(client, url)
    assert trial["url"] == url
    assert trial["source_key"].startswith("sha256:") and len(trial["source_key"]) <= 200


# ---- 목록 ----

def test_list_sort_and_status_filter(client):
    now = datetime.now(timezone.utc)
    a = _add(client, "https://a.com/1")
    b = _add(client, "https://a.com/2")
    c = _add(client, "https://a.com/3")
    d = _add(client, "https://a.com/4")
    skipped = _add(client, "https://a.com/5")
    _set(a["id"], apply_end=now + timedelta(days=5))
    _set(b["id"], apply_end=now + timedelta(days=1))
    _set(skipped["id"], status="skipped")
    _set(d["id"], status="planned")

    ids = [t["id"] for t in client.get("/api/trials").json()]
    # 마감 빠른 순, 마감 모름은 뒤(같으면 id 역순), skipped는 빠짐
    assert ids == [b["id"], a["id"], d["id"], c["id"]]

    only = client.get("/api/trials", params={"status": "planned,skipped"}).json()
    assert {t["id"] for t in only} == {d["id"], skipped["id"]}
    assert client.get("/api/trials", params={"status": "nope"}).status_code == 422


def test_days_left_counts_korean_dates():
    now = datetime(2026, 11, 16, 3, 0, tzinfo=timezone.utc)  # 한국 12:00
    assert days_left(None, now) is None
    assert days_left(datetime(2026, 11, 16, 14, 59, tzinfo=timezone.utc), now) == 0  # 한국 23:59 오늘 마감
    assert days_left(datetime(2026, 11, 16, 15, 0, tzinfo=timezone.utc), now) == 1  # 한국 다음 날 0시
    assert days_left(datetime(2026, 11, 14, 0, 0, tzinfo=timezone.utc), now) == -2
    assert days_left(datetime(2026, 11, 19, 3, 0), now) == 3  # 시간대 없는 값(SQLite)은 UTC로 본다


# ---- 수정·삭제 ----

def test_patch_and_delete(client):
    trial = _add(client)
    response = client.patch(
        f"/api/trials/{trial['id']}", json={"title": "새 제목", "options": "색상 블랙", "note": "메모", "status": "planned"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["title"], body["options"], body["note"], body["status"]) == ("새 제목", "색상 블랙", "메모", "planned")

    assert client.patch(f"/api/trials/{trial['id']}", json={"status": "won"}).status_code == 422
    assert client.patch(f"/api/trials/{trial['id']}", json={"title": "  "}).status_code == 422
    assert client.patch("/api/trials/999999", json={"note": "x"}).status_code == 404

    for status in models.TRIAL_STATUSES:
        assert client.patch(f"/api/trials/{trial['id']}", json={"status": status}).json()["status"] == status

    assert client.delete(f"/api/trials/{trial['id']}").status_code == 204
    assert client.delete(f"/api/trials/{trial['id']}").status_code == 404


# ---- 일괄 신청 ----

def test_apply_builds_instruction_and_marks_applying(client):
    client.put("/api/trials/settings", json={"default_options": "사이즈 M, 없으면 L"})
    first = _add(client, "https://gift.kakao.com/product/11", title="보습 크림", options="색상 블랙")
    second = _add(client, "https://gift.kakao.com/product/12", title="운동화")
    _set(second["id"], status="planned", option_hint="사이즈: 240/250/260")

    response = client.post("/api/trials/apply", json={"ids": [first["id"], second["id"]]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert [t["id"] for t in data["trials"]] == [first["id"], second["id"]]
    assert {t["status"] for t in data["trials"]} == {"applying"}

    text = data["instruction"]
    assert "이미 로그인된 상태" in text
    assert '"신청" 버튼까지만' in text
    # 금지 버튼 문구
    for word in ("결제", "구매", "선물하기", "장바구니", "개인정보 변경", "쿠폰", "구독", "알림 동의", "절대 누르지 마"):
        assert word in text
    assert "멈추고 보고" in text and "보안 문자(캡차)" in text
    assert f"1. [#{first['id']}] 보습 크림" in text
    assert "주소: https://gift.kakao.com/product/11" in text
    assert "옵션: 색상 블랙" in text
    assert f"2. [#{second['id']}] 운동화" in text
    assert "옵션: 사이즈 M, 없으면 L" in text  # 옵션이 빈 체험단은 기본 옵션
    assert "사이즈: 240/250/260" in text
    assert "보고 형식" in text and "신청완료" in text and "이미신청" in text

    # 신청 중인 것은 다시 신청할 수 있다(지시문 다시 만들기)
    assert client.post("/api/trials/apply", json={"ids": [first["id"]]}).status_code == 200


def test_apply_rejects_wrong_status_and_bad_ids(client):
    ok = _add(client, "https://a.com/1")
    done = _add(client, "https://a.com/2")
    _set(done["id"], status="selected")
    response = client.post("/api/trials/apply", json={"ids": [ok["id"], done["id"]]})
    assert response.status_code == 422
    with SessionLocal() as session:
        assert session.get(models.Trial, ok["id"]).status == "new"  # 하나라도 안 되면 아무것도 바꾸지 않는다

    assert client.post("/api/trials/apply", json={"ids": []}).status_code == 422
    assert client.post("/api/trials/apply", json={"ids": list(range(1, 22))}).status_code == 422
    assert client.post("/api/trials/apply", json={"ids": [999999]}).status_code == 404


def test_instruction_has_no_first_option_fallback():
    """1차의 '페이지에 처음 선택된 기본 옵션' 문구는 없앴다. 옵션 문구는 부르는 쪽(rules.plan_option)이 넘긴다."""
    class T:
        id, title, url, options, option_hint = 5, "상품", "https://a.com", "", ""

    text = aside.build_instruction([(T(), "색상 블랙")])
    assert "옵션: 색상 블랙" in text
    assert "처음 선택된" not in text
    assert not hasattr(aside, "DEFAULT_OPTION_TEXT")


# ---- 결과 ----

def test_parse_results_formats():
    text = """
    #12 신청완료 (고른 옵션: M / 블랙)
    2. #13 실패: 원하는 옵션 품절
      - **#14** 이미신청
    #15 이미 신청한 상품
    #16 멈춤 (로그인 화면)
    #17: 성공
    #18 완료
    #19 신청 못함 - 캡차
    아무 말
    #20 잘 모르겠음
    """
    parsed, unmatched = aside.split_results(text)
    assert parsed == [
        (12, True, "고른 옵션: M / 블랙"),
        (13, False, "원하는 옵션 품절"),
        (14, True, "이미신청"),
        (15, True, "이미 신청한 상품"),
        (16, False, "로그인 화면"),
        (17, True, ""),
        (18, True, ""),
        (19, False, "캡차"),
    ]
    assert unmatched == ["아무 말", "#20 잘 모르겠음"]
    assert aside.parse_results(text) == parsed


def test_paste_results_updates_status(client):
    a = _add(client, "https://a.com/1")
    b = _add(client, "https://a.com/2")
    c = _add(client, "https://a.com/3", title="선정됨")
    client.post("/api/trials/apply", json={"ids": [a["id"], b["id"]]})
    _set(c["id"], status="selected")

    text = f"#{a['id']} 신청완료 (고른 옵션: M)\n#{b['id']} 실패: 품절\n#{c['id']} 실패: 옛 보고\n#999999 신청완료\n안녕"
    response = client.post("/api/trials/results", json={"text": text})
    assert response.status_code == 200, response.text
    data = response.json()
    updated = {t["id"]: t for t in data["updated"]}
    assert set(updated) == {a["id"], b["id"]}
    assert updated[a["id"]]["status"] == "applied" and updated[a["id"]]["applied_at"]
    assert "고른 옵션: M" in updated[a["id"]]["note"]
    assert updated[b["id"]]["status"] == "failed" and updated[b["id"]]["last_error"] == "품절"
    # 선정 이후 체험단은 옛 보고로 되돌리지 않고, 없는 번호와 형식이 틀린 줄은 unmatched
    assert data["unmatched"] == [f"#{c['id']} 실패: 옛 보고", "#999999 신청완료", "안녕"]
    with SessionLocal() as session:
        assert session.get(models.Trial, c["id"]).status == "selected"


def test_manual_result(client):
    trial = _add(client)
    failed = client.post(f"/api/trials/{trial['id']}/result", json={"ok": False, "error": "본인 인증"}).json()
    assert (failed["status"], failed["last_error"]) == ("failed", "본인 인증")
    applied = client.post(f"/api/trials/{trial['id']}/result", json={"ok": True}).json()
    assert (applied["status"], applied["last_error"]) == ("applied", "")
    assert applied["applied_at"] is not None
    assert client.post("/api/trials/999999/result", json={"ok": True}).status_code == 404


# ---- 설정 ----

def test_settings_defaults_and_update(client):
    data = client.get("/api/trials/settings").json()
    assert data == {
        "default_options": "", "auto_refresh": False, "refresh_minutes": 60,
        "last_refreshed_at": None, "last_refresh_error": "",
        "apply_consent": False, "delivery_request": "문앞에 놔주세요",
        "rules": {
            "sizes": {"top": [], "bottom": [], "shoes": []}, "colors": [], "include_keywords": [],
            "exclude_keywords": [], "like_brands": [], "exclude_brands": [], "exclude_categories": [],
        },
    }
    data = client.put("/api/trials/settings", json={"auto_refresh": True, "refresh_minutes": 90}).json()
    assert (data["auto_refresh"], data["refresh_minutes"], data["default_options"]) == (True, 90, "")
    assert client.put("/api/trials/settings", json={"refresh_minutes": 29}).status_code == 422
    assert client.get("/api/trials/settings").json()["refresh_minutes"] == 90


# ---- 새로 고침·어댑터 ----

def test_refresh_without_sources(client, monkeypatch):
    monkeypatch.setattr(sources, "SOURCES", {})
    response = client.post("/api/trials/refresh")
    assert response.status_code == 200
    assert response.json() == {"added": 0, "error": "자동 갱신 출처가 아직 설정되지 않았어요"}
    settings = client.get("/api/trials/settings").json()
    assert settings["last_refresh_error"] == "자동 갱신 출처가 아직 설정되지 않았어요"
    assert settings["last_refreshed_at"] is not None


class _FakeSource:
    name = "kakao_gift"

    def __init__(self, found):
        self.found = found

    def fetch(self):
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


def test_refresh_merges_and_keeps_user_values(client, monkeypatch):
    end = datetime(2026, 12, 1, tzinfo=timezone.utc)
    fake = _FakeSource([
        sources.FoundTrial("p1", "https://gift.kakao.com/p/1", "크림", brand="A", apply_end=end, option_hint="용량: 50/100"),
        sources.FoundTrial("p2", "https://gift.kakao.com/p/2", "샴푸"),
        sources.FoundTrial("p2", "https://gift.kakao.com/p/2", "중복"),  # 같은 키 두 번은 한 번만
        sources.FoundTrial("p3", "javascript:alert(1)", "나쁜 주소"),  # http(s)가 아니면 버림
    ])
    monkeypatch.setattr(sources, "SOURCES", {"kakao_gift": fake})
    assert client.post("/api/trials/refresh").json() == {"added": 2, "error": ""}

    p1 = next(t for t in client.get("/api/trials").json() if t["source_key"] == "p1")
    assert (p1["source"], p1["title"], p1["brand"], p1["status"]) == ("kakao_gift", "크림", "A", "new")
    client.patch(f"/api/trials/{p1['id']}", json={"status": "planned", "options": "100ml", "note": "꼭"})

    new_end = datetime(2026, 12, 5, tzinfo=timezone.utc)
    fake.found = [sources.FoundTrial("p1", "https://gift.kakao.com/p/1", "크림 리뉴얼", brand="A", apply_end=new_end)]
    assert client.post("/api/trials/refresh").json() == {"added": 0, "error": ""}
    p1 = client.get("/api/trials", params={"status": "planned"}).json()[0]
    assert p1["title"] == "크림 리뉴얼"  # 정보는 갱신
    assert p1["apply_end"].startswith("2026-12-05")
    assert (p1["status"], p1["options"], p1["note"]) == ("planned", "100ml", "꼭")  # 사용자 값은 그대로
    with SessionLocal() as session:
        assert session.scalar(select(models.Trial).where(models.Trial.source_key == "p2")) is not None
        assert len(session.scalars(select(models.Trial)).all()) == 2


def test_refresh_source_error_is_reported(client, monkeypatch):
    monkeypatch.setattr(sources, "SOURCES", {"kakao_gift": _FakeSource(sources.FetchError("페이지를 불러오지 못했어요"))})
    data = client.post("/api/trials/refresh").json()
    assert data["added"] == 0 and "페이지를 불러오지 못했어요" in data["error"]
    assert "kakao_gift" in client.get("/api/trials/settings").json()["last_refresh_error"]


def test_fetch_public_rejects_other_hosts():
    with pytest.raises(sources.FetchError):
        sources.fetch_public("https://evil.example.com/", {"gift.kakao.com"})
    with pytest.raises(sources.FetchError):
        sources.fetch_public("file:///etc/passwd", {"gift.kakao.com"})


def test_auto_refresh_if_due(client, monkeypatch):
    calls = []
    fake = _FakeSource([])
    fake.fetch = lambda: calls.append(1) or []
    monkeypatch.setattr(sources, "SOURCES", {"kakao_gift": fake})

    assert sources.auto_refresh_if_due() is False  # 설정 행 없음(꺼짐)
    client.put("/api/trials/settings", json={"auto_refresh": True, "refresh_minutes": 30})
    assert sources.auto_refresh_if_due() is True  # 처음은 바로
    assert sources.auto_refresh_if_due() is False  # 주기 전
    with SessionLocal() as session:
        row = session.get(models.TrialSettings, 1)
        row.last_refreshed_at = datetime.now(timezone.utc) - timedelta(minutes=31)
        session.commit()
    assert sources.auto_refresh_if_due() is True
    assert len(calls) == 2

    client.put("/api/trials/settings", json={"auto_refresh": False})
    with SessionLocal() as session:
        session.get(models.TrialSettings, 1).last_refreshed_at = None
        session.commit()
    assert sources.auto_refresh_if_due() is False


def test_auto_refresh_swallows_errors(client, monkeypatch):
    client.put("/api/trials/settings", json={"auto_refresh": True})

    def boom(session):
        raise RuntimeError("터짐")

    monkeypatch.setattr(sources, "refresh_all", boom)
    assert sources.auto_refresh_if_due() is False
    settings = client.get("/api/trials/settings").json()
    assert "터짐" in settings["last_refresh_error"] and settings["last_refreshed_at"] is not None


def test_trials_api_is_locked(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "app_password", "pw")
    monkeypatch.setattr(get_settings(), "session_secret", "s" * 32)
    for method, path in (("get", "/api/trials"), ("get", "/api/trials/settings"), ("post", "/api/trials/refresh")):
        assert getattr(client, method)(path).status_code == 401
