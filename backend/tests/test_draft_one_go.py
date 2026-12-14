"""새 글 [초안 만들기] 한 번에(이슈 #46): 초안 작업 안에서 가게 정보 찾기 → 빈 칸만 채움 → 초안."""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app.main  # noqa: F401  (posts_api를 먼저 불러오면 muse와 순환 import가 난다)
from app import models, worker, worker_state
from app.ai import AIAuthError, AIError, Memo, StoreInfo
from app.ai.base import build_prompt
from app.ai.codex import LOCKED_CONFIG
from app.ai.fake import FakeProvider
from app.db import SessionLocal
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)


@pytest.fixture(autouse=True)
def _clean():
    yield
    with SessionLocal() as session:
        session.query(models.StoreLookupJob).delete()
        session.commit()


def _drain() -> None:
    while worker.process_one():
        pass


def _create(client: TestClient, **data) -> int:
    _drain()
    buf = io.BytesIO()
    Image.new("RGB", (200, 150), "green").save(buf, "JPEG")
    data = {"place": "수원 시험", "decor_style": "plain", **data}
    response = client.post("/api/posts", files=[("photos", ("a.jpg", buf.getvalue(), "image/jpeg"))], data=data)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _get(client: TestClient, post_id: int) -> dict:
    return client.get(f"/api/posts/{post_id}").json()


def test_lookup_fills_only_blank_fields_and_keeps_user_values(client: TestClient):
    post_id = _create(client, store_name="행궁 카페", store_phone="010-내가-적음")
    _drain()
    post = _get(client, post_id)
    assert post["status"] == "draft" and post["error"] == ""
    assert post["store_phone"] == "010-내가-적음"  # 직접 적은 칸은 덮어쓰지 않는다
    assert post["store_address"].startswith("경기 수원시")  # 빈 칸은 채운다
    assert "10:00" in post["store_hours"]
    assert post["store_parking"] == "" and post["store_transit"] == ""  # 출처 없는 값은 버려져 빈 칸 그대로
    # 찾은 결과(출처 링크)는 글에 묶여 남고 글 화면이 읽는다
    shown = client.get(f"/api/posts/{post_id}/store-lookup").json()
    assert shown["name"] == "행궁 카페" and shown["result"]["address"]["source"].startswith("https://")
    with SessionLocal() as session:
        job = session.query(models.StoreLookupJob).filter_by(post_id=post_id).one()
        assert job.status == models.STORE_DONE and job.result["hours"]["source"].startswith("https://")


def test_user_edit_during_drafting_is_not_overwritten(client: TestClient, monkeypatch):
    post_id = _create(client, store_name="행궁 카페")
    real = FakeProvider.generate

    def generate(self, memo, photos, style_samples):
        with SessionLocal() as session:  # 초안을 쓰는 사이 사용자가 주소를 적었다
            session.get(models.Post, post_id).store_address = "내가 적은 주소"
            session.commit()
        return real(self, memo, photos, style_samples)

    monkeypatch.setattr(FakeProvider, "generate", generate)
    _drain()
    assert _get(client, post_id)["store_address"] == "내가 적은 주소"


@pytest.mark.parametrize("failure", [AIError("Codex가 300초 안에 끝나지 않았어요"), RuntimeError("검색 도구가 죽음")])
def test_lookup_failure_still_makes_draft(client: TestClient, monkeypatch, failure):
    def boom(self, request):
        raise failure

    monkeypatch.setattr(FakeProvider, "find_store", boom)
    post_id = _create(client, store_name="행궁 카페")
    _drain()
    post = _get(client, post_id)
    assert post["status"] == "draft" and post["body"].strip()
    assert "가게 정보를 못 찾았어요" in post["error"] and "다시 찾거나 직접 적어" in post["error"]
    assert post["store_address"] == ""


def test_nothing_found_shows_notice_and_drafts(client: TestClient, monkeypatch):
    from app.store_lookup import finish_find

    monkeypatch.setattr(FakeProvider, "find_store", lambda self, request: finish_find({}))
    post_id = _create(client, store_name="없는 가게")
    _drain()
    post = _get(client, post_id)
    assert post["status"] == "draft" and "가게 정보를 못 찾았어요" in post["error"]


def test_auth_error_in_lookup_requeues_the_post(client: TestClient, monkeypatch):
    def boom(self, request):
        raise AIAuthError("로그인이 풀렸어요")

    monkeypatch.setattr(FakeProvider, "find_store", boom)
    monkeypatch.setattr(worker, "_pause", lambda *a, **k: None)
    post_id = _create(client, store_name="행궁 카페")
    worker.process_one()
    assert _get(client, post_id)["status"] == "queued"
    with SessionLocal() as session:  # 다음 시험이 이 글을 처리하지 않게 닫는다
        session.get(models.Post, post_id).status = models.FAILED
        session.commit()


def test_no_lookup_without_name_or_when_all_filled_or_on_rewrite(client: TestClient, monkeypatch):
    _drain()
    calls = []
    monkeypatch.setattr(FakeProvider, "find_store", lambda self, request: calls.append(request) or {})
    _create(client, place="")  # 가게 이름도 장소도 없음
    _drain()
    _create(client, store_name="가게", store_address="a", store_phone="b", store_hours="c", store_transit="d", store_parking="e")
    _drain()  # 칸을 다 적음
    assert calls == []
    # 첫 초안에서만 찾는다: 이미 초안이 있는 글의 다시 쓰기는 찾지 않는다
    post_id = _create(client, store_name="행궁 카페")
    _drain()
    assert len(calls) == 1
    response = client.post(f"/api/posts/{post_id}/regenerate")
    assert response.status_code == 200, response.text
    _drain()
    assert len(calls) == 1


def test_progress_message_shows_lookup_then_drafting(client: TestClient, monkeypatch):
    seen = []
    real = worker_state.beat
    monkeypatch.setattr(worker_state, "beat", lambda state, message="", post_id=None: (seen.append(message), real(state, message, post_id)))
    _create(client, store_name="행궁 카페")
    _drain()
    steps = [m for m in seen if m in ("가게 정보 찾는 중…", "초안 쓰는 중…")]
    assert steps[:2] == ["가게 정보 찾는 중…", "초안 쓰는 중…"]


def test_found_menus_go_to_the_draft_prompt_not_to_highlights(client: TestClient, monkeypatch):
    seen = {}
    real = FakeProvider.generate

    def generate(self, memo, photos, style_samples):
        seen["memo"] = memo
        return real(self, memo, photos, style_samples)

    monkeypatch.setattr(FakeProvider, "generate", generate)
    post_id = _create(client, store_name="행궁 카페", highlights="커피가 맛있음")
    _drain()
    assert seen["memo"].found_menus == [{"name": "대표 메뉴", "price": "12,000원"}]  # 출처 있는 메뉴만
    assert _get(client, post_id)["highlights"] == "커피가 맛있음"
    prompt = build_prompt(seen["memo"], 1, [])
    assert "웹에서 찾은 메뉴·가격" in prompt and "대표 메뉴 12,000원" in prompt and "출처 없는 메뉴" not in prompt
    assert "웹에서 찾은 메뉴" not in build_prompt(Memo(place="x", impression="", highlights="", direction="", store=StoreInfo(name="a")), 1, [])


def test_locked_config_widened_but_keeps_photos_and_single_sandbox_flag():
    assert "features.view_image=false" not in LOCKED_CONFIG  # 사진을 -i로 넣는다
    assert not any(item.startswith("sandbox_mode") for item in LOCKED_CONFIG)  # -s read-only와 겹치지 않게
    for needed in ("features.shell_tool=false", "features.unified_exec=false", 'approval_policy="never"',
                   "sandbox_workspace_write.network_access=false", "project_doc_max_bytes=0", "features.remote_control=false"):
        assert needed in LOCKED_CONFIG
    assert len(LOCKED_CONFIG) == len(set(LOCKED_CONFIG)) == 19


def test_codex_command_line_carries_locked_config(monkeypatch):
    from app.ai import codex as codex_module

    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        import json
        with open(cmd[cmd.index("-o") + 1], "w", encoding="utf-8") as f:
            json.dump({"title": "t", "body": "b", "tags": [], "photo_captions": []}, f)

        class Done:
            returncode, stdout, stderr = 0, "", ""

        return Done()

    monkeypatch.setattr(codex_module.shutil, "which", lambda name: "/bin/codex")
    monkeypatch.setattr(codex_module.subprocess, "run", fake_run)
    monkeypatch.setattr(codex_module, "report_login", lambda *a, **k: None)
    codex_module.CodexProvider()._run("p", [], codex_module.OUTPUT_SCHEMA)
    cmd = seen["cmd"]
    pairs = [cmd[i + 1] for i, part in enumerate(cmd) if part == "-c"]
    for item in LOCKED_CONFIG:
        assert item in pairs
    assert cmd.count("-s") == 1 and "read-only" in cmd


def test_post_store_lookup_is_null_when_none_and_404_for_missing(client: TestClient):
    post_id = _create(client, place="")
    _drain()
    assert client.get(f"/api/posts/{post_id}/store-lookup").json() is None
    assert client.get("/api/posts/999999/store-lookup").status_code == 404


def test_decor_default_is_last_chosen_style_of_mine(accounts):
    alice, bob, (alice_id, _) = accounts
    assert alice.get("/api/decor-default").json() == {"decor_style": "plain"}  # 처음이면 담백하게
    with SessionLocal() as session:  # 참고 블로그는 DB에 직접 만든다(네이버 호출 없이)
        row = models.ReferenceStyle(owner_id=alice_id, url="https://blog.naver.com/x/1", title="참고", skeleton="s")
        session.add(row)
        session.commit()
        ref_id = row.id
    _post_with_style(alice, f"ref:{ref_id}")
    assert alice.get("/api/decor-default").json() == {"decor_style": f"ref:{ref_id}"}
    assert bob.get("/api/decor-default").json() == {"decor_style": "plain"}  # 남의 설정은 보이지 않는다
    with SessionLocal() as session:  # 참고 블로그를 지우면 담백하게로 돌아간다
        session.query(models.ReferenceStyle).filter_by(id=ref_id).delete()
        session.commit()
    assert alice.get("/api/decor-default").json() == {"decor_style": "plain"}


def _post_with_style(client, style: str) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (200, 150), "green").save(buf, "JPEG")
    response = client.post("/api/posts", files=[("photos", ("a.jpg", buf.getvalue(), "image/jpeg"))],
                           data={"place": "x", "decor_style": style})
    assert response.status_code == 201, response.text


def test_blank_store_name_searches_by_place_and_fills_name(client: TestClient, monkeypatch):
    seen = []
    real = FakeProvider.find_store
    monkeypatch.setattr(FakeProvider, "find_store", lambda self, request: seen.append(request.name) or real(self, request))
    post_id = _create(client, place="수원 행궁동 시험카페")
    _drain()
    assert seen == ["수원 행궁동 시험카페"]  # 찾기 요청 이름 = 메모 장소 글자
    post = _get(client, post_id)
    assert post["status"] == "draft" and post["store_name"] == "수원 행궁동 시험카페(가짜 정식 이름)"
    assert post["store_address"].startswith("경기 수원시")
    assert client.get(f"/api/posts/{post_id}/store-lookup").json()["name"] == "수원 행궁동 시험카페"


def test_user_store_name_is_kept_and_place_not_used(client: TestClient, monkeypatch):
    seen = []
    real = FakeProvider.find_store
    monkeypatch.setattr(FakeProvider, "find_store", lambda self, request: seen.append(request.name) or real(self, request))
    post_id = _create(client, place="수원 시험", store_name="내가 적은 가게")
    _drain()
    assert seen == ["내가 적은 가게"]
    assert _get(client, post_id)["store_name"] == "내가 적은 가게"  # 찾은 이름이 덮지 않는다


def test_non_store_place_drafts_quietly_without_notice(client: TestClient, monkeypatch):
    from app.store_lookup import finish_find

    monkeypatch.setattr(FakeProvider, "find_store", lambda self, request: finish_find({}))
    post_id = _create(client, place="제주 여행")
    _drain()
    post = _get(client, post_id)
    assert post["status"] == "draft" and post["body"].strip()
    assert post["error"] == "" and post["store_name"] == ""
    assert client.get(f"/api/posts/{post_id}/store-lookup").json() is None  # 빈 결과는 남기지 않는다
    # 가게 이름 칸에서 온 빈 결과는 지금처럼 안내한다
    other = _create(client, place="제주 여행", store_name="없는 가게")
    _drain()
    assert "가게 정보를 못 찾았어요" in _get(client, other)["error"]


def test_find_prompt_tells_ai_to_return_nothing_for_non_store_topics():
    from app.store_lookup import FindRequest, build_find_prompt

    prompt = build_find_prompt(FindRequest(name="봄 코디"))
    assert "특정 가게·장소 하나를 가리키지 않으면" in prompt and "name(찾은 가게의 정식 이름)" in prompt


def test_picked_menus_go_to_draft_ai_as_reference_not_highlights(client: TestClient, monkeypatch):
    post_id = _create(client, store_name="행궁 카페", highlights="내가 적은 강조")
    _drain()
    job_id = client.get(f"/api/posts/{post_id}/store-lookup").json()["id"]
    response = client.put(f"/api/store-lookup/find/{job_id}/picked", json={"menus": [0, 0, 7]})  # 중복·없는 번호는 무시
    assert response.status_code == 200, response.text
    assert response.json()["result"]["picked"] == [{"name": "대표 메뉴", "price": "12,000원"}]
    memos = []
    real = FakeProvider.generate
    monkeypatch.setattr(FakeProvider, "generate", lambda self, memo, photos, samples: memos.append(memo) or real(self, memo, photos, samples))
    assert client.post(f"/api/posts/{post_id}/regenerate").status_code == 200
    _drain()
    assert memos and memos[-1].found_menus == [{"name": "대표 메뉴", "price": "12,000원"}]
    assert memos[-1].highlights == "내가 적은 강조"  # 강조할 점에 붙지 않는다
    assert "[웹에서 찾은 메뉴·가격(출처 확인됨)]" in build_prompt(memos[-1], 1)
