"""체험단 2차(docs/tasks/trials-2.md): 종류 추정 표, 옵션 정하기, 분류 이유, 규칙 저장, 가져오기, 일괄 상태 변경,
지시문에서 확인 필요 제외. 외부 사이트에는 요청하지 않는다(가짜 데이터만)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.db import SessionLocal, init_db
from app.main import app
from app.trials import rules
from app.trials.schemas import TrialRules


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _clean():
    init_db()

    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.Trial))
            session.execute(delete(models.TrialSettings))
            session.commit()

    wipe()
    yield
    wipe()


def _trial(title="", brand="", options="", apply_end=None):
    return SimpleNamespace(title=title, brand=brand, options=options, apply_end=apply_end)


RULES = TrialRules.model_validate({
    "sizes": {"top": ["M", "L"], "bottom": ["30", "32"], "shoes": ["270"]},
    "colors": ["블랙", "화이트"],
})


# ---- 종류 추정 ----

@pytest.mark.parametrize(
    ("title", "category"),
    [
        ("오버핏 반팔 티셔츠", "top"),
        ("울 니트", "top"),
        ("옥스포드 셔츠", "top"),
        ("기모 맨투맨", "top"),
        ("후드 스웨트셔츠", "top"),
        ("크롭 가디건", "top"),
        ("데님 자켓", "outer"),  # 뒤에 나온 말이 종류
        ("롱 코트", "outer"),
        ("경량 패딩", "outer"),
        ("코치 점퍼", "outer"),
        ("와이드 팬츠", "bottom"),
        ("코튼 바지", "bottom"),
        ("스트레이트 데님", "bottom"),
        ("세미 와이드 슬랙스", "bottom"),
        ("플리츠 스커트", "bottom"),
        ("나일론 쇼츠", "bottom"),
        ("레트로 스니커즈", "shoes"),
        ("러닝 운동화", "shoes"),
        ("첼시 부츠", "shoes"),
        ("페니 로퍼", "shoes"),
        ("스포츠 샌들", "shoes"),
        ("리커버리 슬리퍼", "shoes"),
        ("나일론 가방", "bag"),
        ("데일리 백팩", "bag"),  # '팩'이 아니라 '백팩'
        ("캔버스 토트백", "bag"),
        ("미니 크로스백", "bag"),
        ("니트 비니", "acc"),  # '니트'보다 뒤의 '비니'
        ("로고 모자", "acc"),
        ("스니커즈 양말 3팩", "acc"),
        ("레더 반지갑", "acc"),
        ("가죽 벨트", "acc"),
        ("수분 크림", "beauty"),
        ("비타민 세럼", "beauty"),
        ("우디 향수", "beauty"),
        ("두피 샴푸", "beauty"),
        ("화장품 세트", "beauty"),
        ("텀블러 500ml", "etc"),
        ("", "etc"),
        ("BASIC T-SHIRT", "top"),
    ],
)
def test_classify_category_table(title, category):
    assert rules.classify_category(title, "") == category


def test_classify_category_uses_brand_when_title_unknown():
    assert rules.classify_category("신상 체험단", "어느 코스메틱 화장품") == "beauty"
    assert rules.classify_category("린넨 셔츠", "슈즈브랜드 신발") == "top"  # 제목이 먼저


def test_keyword_table_categories_are_known():
    assert set(rules.CATEGORY_KEYWORDS) | {"etc"} == set(rules.CATEGORIES)
    assert set(rules.CATEGORY_LABELS) == set(rules.CATEGORIES)


# ---- 옵션 정하기 ----

def test_plan_option_own_options_first():
    assert rules.plan_option(_trial("텀블러", options="  500ml  블루 "), RULES) == ("500ml 블루", False)
    assert rules.plan_option(_trial("텀블러", options="그냥"), TrialRules()) == ("그냥", False)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("오버핏 티셔츠", "사이즈 M, 없으면 L / 색상 블랙, 없으면 화이트"),
        ("경량 패딩", "사이즈 M, 없으면 L / 색상 블랙, 없으면 화이트"),  # 아우터는 상의 사이즈
        ("와이드 팬츠", "사이즈 30, 없으면 32 / 색상 블랙, 없으면 화이트"),
        ("레트로 스니커즈", "사이즈 270 / 색상 블랙, 없으면 화이트"),
        ("데일리 백팩", "색상 블랙, 없으면 화이트"),
        ("수분 크림", "색상 블랙, 없으면 화이트"),
    ],
)
def test_plan_option_sizes_and_colors(title, expected):
    assert rules.plan_option(_trial(title), RULES) == (expected, False)


def test_plan_option_without_colors_and_missing_sizes():
    sizes_only = TrialRules.model_validate({"sizes": {"top": ["M"]}})
    assert rules.plan_option(_trial("티셔츠"), sizes_only) == ("사이즈 M", False)
    # 하의 사이즈 규칙이 없으면 확인 필요
    text, needs_check = rules.plan_option(_trial("와이드 팬츠"), sizes_only)
    assert needs_check and "확인" in text
    # 사이즈 없는 종류는 색상 규칙이 없어도 확인 필요가 아니다
    assert rules.plan_option(_trial("데일리 백팩"), sizes_only) == (rules.NO_COLOR_TEXT, False)
    # 종류를 모르면 색상 규칙이 있어도 확인 필요
    text, needs_check = rules.plan_option(_trial("텀블러"), RULES)
    assert needs_check and "색상 블랙" in text


def test_plan_option_default_options_only_when_no_rules():
    assert rules.plan_option(_trial("텀블러"), TrialRules(), "사이즈 M, 없으면 L") == ("사이즈 M, 없으면 L", False)
    # 규칙이 있으면 규칙이 우선(기본 옵션은 쓰지 않는다)
    assert rules.plan_option(_trial("티셔츠"), RULES, "아무거나") == (
        "사이즈 M, 없으면 L / 색상 블랙, 없으면 화이트", False,
    )
    # 규칙도 기본 옵션도 없으면 사이즈 종류는 확인 필요(처음 선택된 옵션으로 고르지 않는다)
    text, needs_check = rules.plan_option(_trial("티셔츠"), TrialRules(), "")
    assert needs_check and "처음" not in text


# ---- 분류 ----

def test_verdict_reasons():
    full = TrialRules.model_validate({
        **RULES.model_dump(),
        "exclude_keywords": ["키즈"], "exclude_brands": ["나쁜브랜드"], "exclude_categories": ["beauty"],
    })
    assert rules.verdict(_trial("키즈 티셔츠"), full) == ("exclude", "제외 키워드: 키즈")
    assert rules.verdict(_trial("티셔츠", brand="나쁜브랜드"), full) == ("exclude", "제외 브랜드: 나쁜브랜드")
    assert rules.verdict(_trial("나쁜브랜드 티셔츠"), full) == ("exclude", "제외 브랜드: 나쁜브랜드")  # 제목에 섞인 브랜드
    assert rules.verdict(_trial("수분 크림"), full) == ("exclude", "제외 종류: 뷰티")
    past = datetime.now(timezone.utc) - timedelta(days=2)
    assert rules.verdict(_trial("티셔츠", apply_end=past), full) == ("exclude", "마감 지남")
    assert rules.verdict(_trial("텀블러"), full) == ("check", "옵션 확인 필요: 종류를 알 수 없음")
    assert rules.verdict(_trial("와이드 팬츠"), TrialRules.model_validate({"sizes": {"top": ["M"]}})) == (
        "check", "옵션 확인 필요: 하의 사이즈 규칙이 없음",
    )
    future = datetime.now(timezone.utc) + timedelta(days=2)
    assert rules.verdict(_trial("티셔츠", apply_end=future), full) == ("recommend", "")


def test_verdict_include_keywords_and_like_brands():
    liked = TrialRules.model_validate({**RULES.model_dump(), "include_keywords": ["린넨"], "like_brands": ["좋은브랜드"]})
    assert rules.verdict(_trial("코튼 티셔츠"), liked) == ("check", "관심 키워드에 없음")
    assert rules.verdict(_trial("린넨 셔츠"), liked) == ("recommend", "")
    assert rules.verdict(_trial("코튼 티셔츠", brand="좋은브랜드"), liked) == ("recommend", "")
    # 제외가 관심보다 먼저
    both = TrialRules.model_validate({**liked.model_dump(), "exclude_keywords": ["린넨"]})
    assert rules.verdict(_trial("린넨 셔츠"), both) == ("exclude", "제외 키워드: 린넨")


# ---- 규칙 저장 ----

def test_settings_rules_roundtrip_and_validation(client):
    body = {
        "rules": {
            "sizes": {"top": [" M ", "L", "m", ""], "bottom": "30, 32", "hat": ["F"]},
            "colors": ["블랙"], "exclude_keywords": ["키즈"], "exclude_categories": ["Beauty", "beauty"],
            "unknown_key": 1,
        }
    }
    response = client.put("/api/trials/settings", json=body)
    assert response.status_code == 200, response.text
    saved = response.json()["rules"]
    assert saved == {
        "sizes": {"top": ["M", "L"], "bottom": ["30", "32"], "shoes": []},
        "colors": ["블랙"], "include_keywords": [], "exclude_keywords": ["키즈"],
        "like_brands": [], "exclude_brands": [], "exclude_categories": ["beauty"],
    }
    assert client.get("/api/trials/settings").json()["rules"] == saved
    # 다른 설정만 바꾸면 규칙은 그대로
    assert client.put("/api/trials/settings", json={"default_options": "x"}).json()["rules"] == saved

    too_many = {"rules": {"colors": [str(i) for i in range(31)]}}
    assert client.put("/api/trials/settings", json=too_many).status_code == 422
    assert client.put("/api/trials/settings", json={"rules": {"colors": ["가" * 51]}}).status_code == 422
    assert client.put("/api/trials/settings", json={"rules": {"exclude_categories": ["food"]}}).status_code == 422
    assert client.get("/api/trials/settings").json()["rules"] == saved


def test_list_has_computed_fields(client):
    client.put("/api/trials/settings", json={"rules": {**RULES.model_dump(), "exclude_keywords": ["키즈"]}})
    response = client.post("/api/trials/import", json={"items": [
        {"url": "https://www.musinsa.com/preuser/events/1", "title": "오버핏 티셔츠"},
        {"url": "https://www.musinsa.com/preuser/events/2", "title": "키즈 티셔츠"},
        {"url": "https://www.musinsa.com/preuser/events/3", "title": "텀블러"},
    ]})
    assert response.json()["added"] == 3
    by_title = {t["title"]: t for t in client.get("/api/trials").json()}
    shirt = by_title["오버핏 티셔츠"]
    assert (shirt["category"], shirt["verdict"], shirt["verdict_reason"]) == ("top", "recommend", "")
    assert shirt["planned_option"] == "사이즈 M, 없으면 L / 색상 블랙, 없으면 화이트"
    assert (by_title["키즈 티셔츠"]["verdict"], by_title["키즈 티셔츠"]["verdict_reason"]) == ("exclude", "제외 키워드: 키즈")
    assert by_title["텀블러"]["category"] == "etc" and by_title["텀블러"]["verdict"] == "check"

    # 카드에 옵션을 직접 적으면 확인 필요가 풀린다
    patched = client.patch(f"/api/trials/{by_title['텀블러']['id']}", json={"options": "블루"}).json()
    assert (patched["planned_option"], patched["verdict"]) == ("블루", "recommend")


# ---- 가져오기 ----

def test_import_musinsa_urls_are_normalized(client):
    response = client.post("/api/trials/import", json={"items": [
        {"url": "https://m.musinsa.com/preuser/events/0123?utm=x#top", "title": " 브랜드A\n  린넨 셔츠 ",
         "brand": "브랜드A", "image_url": "//image.msscdn.net/a.jpg"},
        {"url": "https://www.musinsa.com/app/preuser/events/123/detail"},  # 같은 번호(경로 앞뒤가 달라도)
        {"url": "https://www.musinsa.com/preuser/events/456", "image_url": "javascript:alert(1)"},
        {"url": "https://www.musinsa.com/products/789"},  # 체험단 주소가 아니면 manual
    ]})
    assert response.status_code == 200, response.text
    assert response.json() == {"added": 3, "updated": 0, "skipped": 1, "errors": []}

    trials = {t["source_key"]: t for t in client.get("/api/trials").json()}
    first = trials["123"]
    assert first["source"] == "musinsa"
    assert first["url"] == "https://www.musinsa.com/preuser/events/123"
    assert first["title"] == "브랜드A 린넨 셔츠"  # 여러 줄은 한 줄로
    assert first["brand"] == "브랜드A"
    assert first["image_url"] == "https://image.msscdn.net/a.jpg"
    assert first["status"] == "new"
    assert trials["456"]["image_url"] == ""  # http(s)가 아닌 이미지 주소는 버림
    assert trials["456"]["title"] == "www.musinsa.com/preuser/events/456"
    other = trials["https://www.musinsa.com/products/789"]
    assert other["source"] == "manual"


def test_import_fills_only_empty_info_and_keeps_user_values(client):
    client.post("/api/trials/import", json={"items": [{"url": "https://www.musinsa.com/preuser/events/7"}]})
    trial = client.get("/api/trials").json()[0]
    client.patch(f"/api/trials/{trial['id']}", json={"status": "planned", "options": "사이즈 S", "note": "꼭"})

    response = client.post("/api/trials/import", json={"items": [
        {"url": "https://www.musinsa.com/preuser/events/7", "title": "울 니트", "brand": "B", "image_url": "https://img/1.jpg"},
    ]})
    assert response.json() == {"added": 0, "updated": 1, "skipped": 0, "errors": []}
    again = client.post("/api/trials/import", json={"items": [
        {"url": "https://www.musinsa.com/preuser/events/7", "title": "다른 이름", "brand": "C", "image_url": "https://img/2.jpg"},
    ]})
    assert again.json() == {"added": 0, "updated": 0, "skipped": 1, "errors": []}  # 이미 채워진 값은 그대로

    trial = client.get("/api/trials").json()[0]
    assert (trial["title"], trial["brand"], trial["image_url"]) == ("울 니트", "B", "https://img/1.jpg")
    assert (trial["status"], trial["options"], trial["note"]) == ("planned", "사이즈 S", "꼭")


def test_import_errors_and_limits(client):
    response = client.post("/api/trials/import", json={"items": [
        {"url": "ftp://a.com/x"},
        {"url": "musinsa.com/preuser/events/1"},
        {"url": "https://a.com/a b"},
        {"url": ""},
        {"url": "https://gift.kakao.com/product/1", "title": "크림"},
    ]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["added"], data["updated"], data["skipped"]) == (1, 0, 0)
    assert len(data["errors"]) == 4
    assert data["errors"][0].startswith("1번째 ftp://a.com/x:")
    assert data["errors"][3].startswith("4번째 (빈 주소):")

    assert client.post("/api/trials/import", json={"items": []}).status_code == 422
    many = [{"url": f"https://a.com/{i}"} for i in range(501)]
    assert client.post("/api/trials/import", json={"items": many}).status_code == 422


def test_create_single_musinsa_url_uses_same_rule(client):
    created = client.post("/api/trials", json={"url": "https://m.musinsa.com/preuser/events/55?x=1"})
    assert created.status_code == 201, created.text
    data = created.json()
    assert (data["source"], data["source_key"], data["url"]) == (
        "musinsa", "55", "https://www.musinsa.com/preuser/events/55",
    )
    assert {"category", "planned_option", "verdict", "verdict_reason"} <= set(data)
    assert client.post("/api/trials", json={"url": "https://www.musinsa.com/preuser/events/55"}).status_code == 409
    imported = client.post("/api/trials/import", json={"items": [{"url": "https://www.musinsa.com/preuser/events/55"}]})
    assert imported.json()["skipped"] == 1


# ---- 일괄 상태 변경 ----

def test_bulk_status_change(client):
    ids = [client.post("/api/trials", json={"url": f"https://a.com/{i}"}).json()["id"] for i in range(3)]
    response = client.post("/api/trials/bulk", json={"ids": ids + [ids[0]], "status": "planned"})
    assert response.status_code == 200, response.text
    updated = response.json()["updated"]
    assert [t["id"] for t in updated] == ids and {t["status"] for t in updated} == {"planned"}
    assert "verdict" in updated[0]
    assert client.post("/api/trials/bulk", json={"ids": ids, "status": "skipped"}).status_code == 200
    assert client.post("/api/trials/bulk", json={"ids": ids, "status": "new"}).status_code == 200


def test_bulk_status_rejections(client):
    a = client.post("/api/trials", json={"url": "https://a.com/1"}).json()["id"]
    b = client.post("/api/trials", json={"url": "https://a.com/2"}).json()["id"]
    client.patch(f"/api/trials/{b}", json={"status": "applied"})

    assert client.post("/api/trials/bulk", json={"ids": [a], "status": "applied"}).status_code == 422
    assert client.post("/api/trials/bulk", json={"ids": [a, b], "status": "planned"}).status_code == 422
    with SessionLocal() as session:
        assert session.get(models.Trial, a).status == "new"  # 하나라도 안 되면 아무것도 바꾸지 않는다
    assert client.post("/api/trials/bulk", json={"ids": [], "status": "new"}).status_code == 422
    assert client.post("/api/trials/bulk", json={"ids": list(range(1, 502)), "status": "new"}).status_code == 422
    assert client.post("/api/trials/bulk", json={"ids": [999999], "status": "new"}).status_code == 404


def test_fixed_paths_match_before_trial_id():
    from app.trials.routes import router

    paths = [route.path for route in router.routes]
    first_dynamic = min(i for i, path in enumerate(paths) if "{trial_id}" in path)
    for fixed in ("/api/trials/import", "/api/trials/bulk", "/api/trials/settings", "/api/trials/apply"):
        assert paths.index(fixed) < first_dynamic


# ---- 지시문 ----

def test_apply_skips_trials_that_need_checking(client):
    client.put("/api/trials/settings", json={"rules": RULES.model_dump()})
    client.post("/api/trials/import", json={"items": [
        {"url": "https://www.musinsa.com/preuser/events/1", "title": "오버핏 티셔츠"},
        {"url": "https://www.musinsa.com/preuser/events/2", "title": "텀블러"},
        {"url": "https://www.musinsa.com/preuser/events/3", "title": "키링"},
    ]})
    by_title = {t["title"]: t["id"] for t in client.get("/api/trials").json()}
    ids = [by_title["오버핏 티셔츠"], by_title["텀블러"], by_title["키링"]]

    data = client.post("/api/trials/apply", json={"ids": ids}).json()
    assert data["skipped_ids"] == [by_title["텀블러"]]
    assert [t["id"] for t in data["trials"]] == [by_title["오버핏 티셔츠"], by_title["키링"]]
    text = data["instruction"]
    assert "옵션: 사이즈 M, 없으면 L / 색상 블랙, 없으면 화이트" in text
    assert "옵션: 색상 블랙, 없으면 화이트" in text
    assert "텀블러" not in text and "처음 선택된" not in text
    with SessionLocal() as session:
        assert session.get(models.Trial, by_title["텀블러"]).status == "new"  # 뺀 것은 상태도 그대로
        assert session.get(models.Trial, by_title["키링"]).status == "applying"

    only_check = client.post("/api/trials/apply", json={"ids": [by_title["텀블러"]]}).json()
    assert only_check == {"instruction": "", "trials": [], "skipped_ids": [by_title["텀블러"]]}


def test_clear_removes_only_unapplied_and_allows_reimport(client):
    """가져온 목록 비우기: 신청 전만 지우고 신청 기록은 남기며, 지운 뒤 다시 가져올 수 있다."""
    items = [{"url": f"https://www.musinsa.com/preuser/events/{n}", "title": f"시험 니트 {n}"} for n in (881, 882, 883, 884)]
    assert client.post("/api/trials/import", json={"items": items}).json()["added"] == 4
    trials = {t["url"].rsplit("/", 1)[1]: t for t in client.get("/api/trials").json() if "/preuser/events/88" in t["url"]}
    client.patch(f"/api/trials/{trials['882']['id']}", json={"status": "skipped"})
    client.patch(f"/api/trials/{trials['883']['id']}", json={"status": "applied"})

    cleared = client.post("/api/trials/clear")
    assert cleared.status_code == 200, cleared.text
    left = {t["url"].rsplit("/", 1)[1] for t in client.get("/api/trials?status=new,planned,skipped,applied").json() if "/preuser/events/88" in t["url"]}
    assert left == {"883"}  # 신청함 기록만 남음
    assert cleared.json()["deleted"] >= 3

    again = client.post("/api/trials/import", json={"items": items}).json()
    assert again["added"] == 3 and again["skipped"] + again["updated"] >= 1
