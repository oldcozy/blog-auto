"""가게 찾기(이슈 #34): 네이버 지역검색(가짜 응답)과 붙여 넣은 글자 나누기."""
import json

import pytest

import app.main  # noqa: F401  (posts_api를 먼저 불러오면 muse와 순환 import가 난다)
from app import posts_api, store_lookup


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


def _http_error(code):
    def boom(request, timeout):
        raise store_lookup.urllib.error.HTTPError("u", code, "x", {}, None)
    return boom


def test_naver_401_and_429_are_distinguished(client, monkeypatch):
    _keys(monkeypatch)
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(401))
    r = client.get("/api/store-lookup", params={"q": "a"})
    assert r.status_code == 502 and "키" in r.json()["detail"]
    monkeypatch.setattr(store_lookup.urllib.request, "urlopen", _http_error(429))
    r = client.get("/api/store-lookup", params={"q": "a"})
    assert r.status_code == 502 and "잠시" in r.json()["detail"] and "키" not in r.json()["detail"]


def _capture_codex(monkeypatch, tmp_env):
    import json
    import subprocess
    from pathlib import Path
    from app.ai import codex
    seen = {}
    monkeypatch.setattr(codex.shutil, "which", lambda name: "/usr/bin/codex")
    for key, value in tmp_env.items():
        monkeypatch.setenv(key, value)

    def run(cmd, **kwargs):
        seen["cmd"], seen["env"] = cmd, kwargs.get("env")
        Path(cmd[cmd.index("-o") + 1]).write_text(json.dumps({"title": "t", "body": "b", "tags": [], "photo_captions": []}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(codex.subprocess, "run", run)
    monkeypatch.setattr(codex, "report_login", lambda *a, **k: None)
    return codex, seen


def test_codex_locks_tools_and_filters_env(monkeypatch):
    codex, seen = _capture_codex(monkeypatch, {"POSTGRES_PASSWORD": "pw", "SESSION_SECRET": "s", "NAVER_SEARCH_CLIENT_SECRET": "n", "HOME": "/root"})
    codex.CodexProvider()._run("p", [], web_search=True)
    cmd = seen["cmd"]
    assert "features.shell_tool=false" in cmd and "features.unified_exec=false" in cmd
    assert 'web_search="live"' in cmd
    assert "POSTGRES_PASSWORD" not in seen["env"] and "SESSION_SECRET" not in seen["env"] and "NAVER_SEARCH_CLIENT_SECRET" not in seen["env"]
    assert seen["env"].get("HOME") == "/root"
    codex.CodexProvider()._run("p", [])
    assert 'web_search="disabled"' in seen["cmd"]


def test_find_store_off_does_not_call_ai(monkeypatch):
    import pytest
    from app.ai.base import AIError
    codex, seen = _capture_codex(monkeypatch, {})
    monkeypatch.setattr(codex.get_settings(), "store_web_search", False)
    with pytest.raises(AIError):
        codex.CodexProvider().find_store(store_lookup.FindRequest(name="가게", address="주소"))
    assert "cmd" not in seen
