"""가게 찾기(이슈 #34, #40): NAVER API HUB 지역 검색(문서 예시 모양의 가짜 응답)과 붙여 넣은 글자 나누기."""
import json

import pytest

import app.main  # noqa: F401  (posts_api를 먼저 불러오면 muse와 순환 import가 난다)
from app import posts_api, store_lookup


@pytest.fixture(autouse=True)
def _reset_calls():
    store_lookup._calls.update(day=None, count=0)
    yield
    store_lookup._calls.update(day=None, count=0)


def _keys(monkeypatch, on=True):
    monkeypatch.setattr(posts_api.settings, "naver_search_client_id", "id" if on else "")
    monkeypatch.setattr(posts_api.settings, "naver_search_client_secret", "secret" if on else "")


class _Resp:
    def __init__(self, data):
        self.data = data

    def read(self):
        return json.dumps(self.data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_naver(monkeypatch, items):
    seen = {}

    def fake(request, timeout):
        seen["url"], seen["timeout"], seen["headers"] = request.full_url, timeout, dict(request.header_items())
        return _Resp({"items": items})

    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", fake)
    return seen


def test_no_key_is_503(client, monkeypatch):
    _keys(monkeypatch, on=False)
    res = client.get("/api/store-lookup", params={"q": "맛집"})
    assert res.status_code == 503 and "네이버 검색 키가 없어요" in res.text


def test_search_cleans_tags_and_limits_five(client, monkeypatch):
    _keys(monkeypatch)
    items = [
        {"title": f"<b>상호</b> &amp; {i}", "category": "음식점&gt;한식", "address": "지번 주소", "roadAddress": "도로명 주소" if i else "",
         "telephone": "" if i == 1 else "02-111-2222", "link": "https://x.example"}
        for i in range(8)
    ]
    seen = _fake_naver(monkeypatch, items)
    res = client.get("/api/store-lookup", params={"q": "상호"})
    assert res.status_code == 200
    places = res.json()
    assert len(places) == 5 and "display=5" in seen["url"] and seen["timeout"] == 5
    assert places[0]["name"] == "상호 & 0" and "<" not in json.dumps(places, ensure_ascii=False)
    assert places[0]["address"] == "지번 주소"  # 도로명이 비면 지번
    assert places[1]["address"] == "도로명 주소" and places[1]["phone"] == ""
    assert places[0]["category"] == "음식점>한식"


def test_search_network_error_is_502(client, monkeypatch):
    _keys(monkeypatch)

    def boom(request, timeout):
        raise store_lookup.urllib.error.URLError("x")

    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", boom)
    assert client.get("/api/store-lookup", params={"q": "a"}).status_code == 502


PASTE = """상호 카페
영업시간
매일 10:00 - 22:00
라스트오더 21:30
주차
건물 뒤 무료 주차 3대
오시는 길
수원시청역 8번 출구에서 도보 5분
메뉴
아메리카노 4,500원
크루아상
5,200원
- 딸기 케이크 : 7,800원
"""


def test_parse_splits_lines(client):
    res = client.post("/api/store-lookup/parse", json={"text": PASTE})
    assert res.status_code == 200
    data = res.json()
    assert "10:00 - 22:00" in data["hours"] and "라스트오더 21:30" in data["hours"]
    assert data["parking"] == "건물 뒤 무료 주차 3대"
    assert "8번 출구" in data["transit"]
    assert data["menus"] == [
        {"name": "아메리카노", "price": "4,500원"},
        {"name": "크루아상", "price": "5,200원"},
        {"name": "딸기 케이크", "price": "7,800원"},
    ]


def test_parse_does_not_invent():
    out = store_lookup.parse_paste("분위기 좋은 곳이에요\n친구랑 왔어요")
    assert out == {"hours": "", "parking": "", "transit": "", "menus": []}
    assert store_lookup.parse_paste("")["menus"] == []
    # 주차 줄의 요금은 메뉴가 아니다
    assert store_lookup.parse_paste("주차 2시간 무료, 이후 1,000원")["menus"] == []
    # 이름 없는 가격 줄은 만들지 않는다
    assert store_lookup.parse_paste("12,000원")["menus"] == []


def test_others_cannot_write_store(client):
    """남의 글에는 가게 정보를 못 쓴다(403)."""
    from app import models
    from app.db import SessionLocal

    with SessionLocal() as session:
        other = models.User(username="other-lookup", display_name="다른", password_hash="")  # 빈 해시는 실제 계정이 아니라 잠금 모드가 안 켜진다
        session.add(other)
        session.flush()
        post = models.Post(owner_id=other.id, status=models.DRAFT)
        session.add(post)
        session.commit()
        post_id = post.id
        other_id = other.id
    try:
        assert client.put(f"/api/posts/{post_id}/store", json={"store_name": "x"}).status_code == 403
    finally:
        with SessionLocal() as session:
            session.delete(session.get(models.Post, post_id))
            session.delete(session.get(models.User, other_id))
            session.commit()


def _http_error(code, body=None):
    import io

    def boom(request, timeout):
        raise store_lookup.urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(body).encode()) if body is not None else None)
    return boom


@pytest.mark.parametrize("status,word", [(401, "키를 확인"), (403, "API 사용 허용"), (429, "오늘 검색 한도")])
def test_status_errors_are_distinguished(client, monkeypatch, status, word):
    _keys(monkeypatch)
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(status))
    r = client.get("/api/store-lookup", params={"q": "a"})
    assert r.status_code == 502 and word in r.json()["detail"]


def test_body_error_codes(client, monkeypatch):
    _keys(monkeypatch)
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(400, {"errorCode": "SE01", "errorMessage": "x"}))
    assert "검색어" in client.get("/api/store-lookup", params={"q": "a"}).json()["detail"]
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(400, {"error": {"errorCode": "SE99"}}))
    assert "잠시" in client.get("/api/store-lookup", params={"q": "a"}).json()["detail"]
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(400, {"errorCode": "SE77"}))
    assert client.get("/api/store-lookup", params={"q": "a"}).json()["detail"] == "검색 실패"
    # 200인데 본문이 오류
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", lambda request, timeout: _Resp({"errorCode": "SE03"}))
    assert "앱 점검" in client.get("/api/store-lookup", params={"q": "a"}).json()["detail"]


def test_request_uses_api_hub_url_and_headers(client, monkeypatch):
    _keys(monkeypatch)
    seen = _fake_naver(monkeypatch, [])
    client.get("/api/store-lookup", params={"q": "상호"})
    assert seen["url"].startswith("https://naverapihub.apigw.ntruss.com/search/v1/local?")
    assert "display=5" in seen["url"] and "sort=random" in seen["url"] and "start=1" in seen["url"]
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert headers["x-ncp-apigw-api-key-id"] == "id" and headers["x-ncp-apigw-api-key"] == "secret"
    assert not any(k.startswith("x-naver-client") for k in headers)


def test_response_fields_and_empty_phone(client, monkeypatch):
    _keys(monkeypatch)
    _fake_naver(monkeypatch, [{"title": "<b>소금</b>", "link": "https://x.example", "category": "카페", "description": "<b>빵</b> 맛집",
                               "telephone": "", "address": "지번", "roadAddress": "도로명", "mapx": "1270000000", "mapy": "375000000"}])
    place = client.get("/api/store-lookup", params={"q": "소금"}).json()[0]
    assert place["phone"] == "" and place["description"] == "빵 맛집" and place["mapx"] == "1270000000"


def test_daily_cap_blocks_without_calling_naver(client, monkeypatch):
    _keys(monkeypatch)
    monkeypatch.setattr(posts_api.settings, "store_lookup_daily_max", 2)
    seen = _fake_naver(monkeypatch, [])
    assert client.get("/api/store-lookup", params={"q": "a"}).status_code == 200
    assert client.get("/api/store-lookup", params={"q": "a"}).status_code == 200
    seen.clear()
    r = client.get("/api/store-lookup", params={"q": "a"})
    assert r.status_code == 502 and "오늘 검색 한도" in r.json()["detail"] and "url" not in seen
    # 한국 날짜가 바뀌면 0부터
    from datetime import date
    monkeypatch.setattr(store_lookup, "_today", lambda: date(2099, 1, 1))
    assert client.get("/api/store-lookup", params={"q": "a"}).status_code == 200
    # 0이면 막지 않는다
    monkeypatch.setattr(posts_api.settings, "store_lookup_daily_max", 0)
    for _ in range(5):
        assert client.get("/api/store-lookup", params={"q": "a"}).status_code == 200


def test_no_key_does_not_count(client, monkeypatch):
    _keys(monkeypatch, on=False)
    client.get("/api/store-lookup", params={"q": "a"})
    assert store_lookup.calls_today() == 0


def test_error_log_has_no_key(client, monkeypatch, caplog):
    _keys(monkeypatch)
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(403))
    with caplog.at_level("WARNING"):
        client.get("/api/store-lookup", params={"q": "a"})
    assert "secret" not in caplog.text
