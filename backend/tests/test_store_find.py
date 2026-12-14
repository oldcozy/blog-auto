"""가게 정보 AI 찾기(이슈 #34): 워커 대기열, 출처 없는 값 버리기, 남의 글 403, Codex 웹 검색 옵션."""
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app.main  # noqa: F401  (posts_api를 먼저 불러오면 muse와 순환 import가 난다)
from app import models, worker
from app.ai import codex as codex_module
from app.ai.fake import FakeProvider
from app.config import get_settings
from app.db import SessionLocal
from app.store_lookup import FindRequest, build_find_prompt, finish_find
from tests.test_accounts import accounts, _post  # noqa: F401  (픽스처 재사용)


@pytest.fixture(autouse=True)
def _clean_lookups():
    yield
    with SessionLocal() as session:
        session.query(models.StoreLookupJob).delete()
        session.commit()


def _drain() -> None:
    while worker.process_one():
        pass


def test_flow_with_fake_provider_drops_values_without_source(client: TestClient):
    started = client.post("/api/store-lookup/find", json={"name": "<b>행궁 카페</b>", "address": "수원"})
    assert started.status_code == 200, started.text
    job = started.json()
    assert job["status"] == "queued" and job["name"] == "행궁 카페" and job["result"] == {}

    _drain()
    done = client.get(f"/api/store-lookup/find/{job['id']}").json()
    assert done["status"] == "done" and done["error"] == ""
    result = done["result"]
    assert result["hours"]["found"] and result["hours"]["source"] == "https://example.com/fake-store"
    assert "행궁 카페" in result["hours"]["value"]
    # 출처 없는 값(주차, 메뉴 하나)은 버려지고 못 찾음으로 표시된다
    assert result["parking"] == {"found": False, "value": "", "source": "", "date": ""}
    assert result["transit"]["found"] is False
    assert [m["name"] for m in result["menus"]] == ["대표 메뉴"]
    assert result["address"]["found"] and result["phone"]["found"] and result["map"]["found"]


def test_same_store_pending_is_reused_and_limit(client: TestClient):
    first = client.post("/api/store-lookup/find", json={"name": "가게A"}).json()
    again = client.post("/api/store-lookup/find", json={"name": "가게A"}).json()
    assert again["id"] == first["id"]
    client.post("/api/store-lookup/find", json={"name": "가게B"})
    client.post("/api/store-lookup/find", json={"name": "가게C"})
    assert client.post("/api/store-lookup/find", json={"name": "가게D"}).status_code == 429
    assert client.post("/api/store-lookup/find", json={"name": "   "}).status_code in (422,)
    assert client.get("/api/store-lookup/find/999999").status_code == 404


def test_other_users_post_is_403_and_result_is_private(accounts):  # noqa: F811
    alice, bob, _ = accounts
    post = _post(alice)
    assert bob.post("/api/store-lookup/find", json={"name": "가게", "post_id": post["id"]}).status_code == 403
    assert bob.post("/api/store-lookup/find", json={"name": "가게", "post_id": 999999}).status_code == 404
    mine = alice.post("/api/store-lookup/find", json={"name": "가게", "post_id": post["id"]})
    assert mine.status_code == 200 and mine.json()["post_id"] == post["id"]
    assert bob.get(f"/api/store-lookup/find/{mine.json()['id']}").status_code == 403
    assert alice.get(f"/api/store-lookup/find/{mine.json()['id']}").status_code == 200


def test_failure_is_recorded_and_post_untouched(client: TestClient, monkeypatch):
    from app.ai import AIError

    def boom(self, request):
        raise AIError("검색이 끝나지 않았어요")

    monkeypatch.setattr(FakeProvider, "find_store", boom)
    job = client.post("/api/store-lookup/find", json={"name": "실패 가게"}).json()
    _drain()
    failed = client.get(f"/api/store-lookup/find/{job['id']}").json()
    assert failed["status"] == "failed" and "직접 적어" in failed["error"] and failed["result"] == {}


def test_finish_find_cleans_html_and_invalid_sources():
    raw = {
        "hours": {"value": "<b>매일</b> 10:00 &amp; 21:00", "source": "https://a.example/x", "date": "2026-12-01"},
        "parking": {"value": "주차 가능", "source": "javascript:alert(1)", "date": ""},
        "transit": {"value": "역 3번 출구", "source": "https://a.example/t", "date": "어제"},
        "menus": [
            {"name": "<i>라떼</i>", "price": "5,000원", "source": "https://a.example/m", "date": ""},
            {"name": "라떼", "price": "5,000원", "source": "https://a.example/m", "date": ""},  # 중복
            {"name": "지어낸 메뉴", "price": "1원", "source": "", "date": ""},
            "문자열", {"name": "", "price": "1원", "source": "https://a.example"},
        ],
    }
    out = finish_find(raw)
    assert out["hours"]["value"] == "매일 10:00 & 21:00" and "<" not in json.dumps(out, ensure_ascii=False)
    assert out["parking"]["found"] is False  # http(s)가 아닌 출처는 버린다
    assert out["transit"]["found"] and out["transit"]["date"] == ""  # 날짜 꼴이 아니면 비운다
    assert out["menus"] == [{"name": "라떼", "price": "5,000원", "source": "https://a.example/m", "date": ""}]
    assert finish_find({})["menus"] == [] and finish_find("x")["hours"]["found"] is False  # type: ignore[arg-type]


def test_prompt_forbids_guessing():
    prompt = build_find_prompt(FindRequest(name="가게", address="주소"))
    assert "가게" in prompt and "주소" in prompt and "source" in prompt and "짐작" in prompt


def _run_codex(monkeypatch, tmp_path, web: bool):
    """가짜 codex 실행 파일로 명령줄을 잡는다(실제 Codex·네이버 호출 없음)."""
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        out = cmd[cmd.index("-o") + 1]
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"hours": {"value": "매일 9시", "source": "https://x.example", "date": ""},
                       "parking": {"value": "", "source": "", "date": ""},
                       "transit": {"value": "", "source": "", "date": ""}, "menus": []}, f)

        class Done:
            returncode, stdout, stderr = 0, "", ""

        return Done()

    monkeypatch.setattr(codex_module.shutil, "which", lambda name: "/bin/codex")
    monkeypatch.setattr(codex_module.subprocess, "run", fake_run)
    monkeypatch.setattr(codex_module, "report_login", lambda *a, **k: None)
    monkeypatch.setattr(get_settings(), "store_web_search", web)
    result = codex_module.CodexProvider().find_store(FindRequest(name="가게"))
    return seen["cmd"], result


def test_codex_turns_web_search_on_only_for_store_find(monkeypatch, tmp_path):
    cmd, result = _run_codex(monkeypatch, tmp_path, True)
    assert 'web_search="live"' in cmd and "read-only" in cmd
    assert result["hours"]["found"] is True
    # 꺼 두면 AI를 아예 부르지 않는다(다른 호출은 web_search="disabled", test_store_lookup.py)
    import pytest
    from app.ai.base import AIError
    with pytest.raises(AIError):
        _run_codex(monkeypatch, tmp_path, False)


def test_finish_find_address_phone_and_map_rules():
    ok = "https://map.naver.com/p/entry/place/1"
    raw = {
        "address": {"value": "수원시 행궁로 1", "source": "https://a.example/a", "date": ""},
        "phone": {"value": "031-000-0000", "source": "", "date": ""},  # 출처 없음 → 버림
        "map": {"value": ok, "source": ok, "date": ""},
    }
    out = finish_find(raw)
    assert out["address"]["found"] and not out["phone"]["found"]
    assert out["map"] == {"found": True, "value": ok, "source": ok, "date": ""}
    for host in ("https://place.map.kakao.com/123", "https://map.kakao.com/?q=a", "https://naver.me/abc"):
        assert finish_find({"map": {"value": host, "source": host}})["map"]["found"] is True
    bad = [
        {"value": "https://evil.example/map", "source": "https://evil.example/map"},  # 다른 호스트
        {"value": "https://map.naver.com.evil.example/x", "source": "https://map.naver.com.evil.example/x"},  # 비슷한 호스트
        {"value": ok, "source": "https://a.example/page"},  # 출처와 다른 링크
        {"value": ok, "source": ""},  # 출처 없음
        {"value": "", "source": ok},
    ]
    for item in bad:
        assert finish_find({"map": item})["map"] == {"found": False, "value": "", "source": "", "date": ""}


def test_store_lookup_options_hides_key_value(client, monkeypatch):
    from app.posts_api import settings
    monkeypatch.setattr(settings, "naver_search_client_id", "")
    monkeypatch.setattr(settings, "naver_search_client_secret", "")
    assert client.get("/api/store-lookup/options").json() == {"naver_enabled": False}
    monkeypatch.setattr(settings, "naver_search_client_id", "id")
    monkeypatch.setattr(settings, "naver_search_client_secret", "SECRETVALUE")
    r = client.get("/api/store-lookup/options")
    assert r.json() == {"naver_enabled": True} and "SECRETVALUE" not in r.text
