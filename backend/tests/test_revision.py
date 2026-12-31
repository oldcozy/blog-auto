"""수정 요청(전체/부분)과 되돌리기."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import worker
from app.ai.base import Draft, Memo, Revision, build_prompt, build_revise_prompt
from app.main import app


def _photos(count: int = 2) -> list:
    files = []
    for i in range(count):
        buf = io.BytesIO()
        Image.new("RGB", (300, 200), "orange").save(buf, "JPEG")
        files.append(("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")))
    return files

def _draft(client: TestClient) -> dict:
    created = client.post("/api/posts", files=_photos(), data={"place": "수정 시험", "decor_style": "plain"}).json()
    return _drain(client, created["id"])


def _drain(client: TestClient, post_id: int) -> dict:
    """다른 테스트가 남긴 대기 글까지 처리해서 이 글이 끝날 때까지 워커를 돌린다."""
    while worker.process_one():
        pass
    return client.get(f"/api/posts/{post_id}").json()


def test_whole_revision_and_undo(client: TestClient):
    post = _draft(client)
    assert post["can_undo"] is False
    queued = client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    assert queued.status_code == 200 and queued.json()["status"] == "queued"
    revised = _drain(client, post["id"])
    assert revised["status"] == "draft" and "(전체 수정: 더 짧게)" in revised["body"]
    assert revised["title"].endswith("(수정)") and revised["can_undo"] is True
    assert revised["revision_instruction"] == ""

    undone = client.post(f"/api/posts/{post['id']}/undo").json()
    assert undone["body"] == post["body"] and undone["title"] == post["title"]
    # 다시 누르면 되돌리기 전(수정된 글)으로
    redone = client.post(f"/api/posts/{post['id']}/undo").json()
    assert redone["body"] == revised["body"]


def test_part_revision_replaces_only_target(client: TestClient):
    post = _draft(client)
    target = "사진 1에 대한 **설명** 문단입니다."
    assert target in post["body"]
    response = client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "유쾌하게", "target": target})
    assert response.status_code == 200, response.text
    revised = _drain(client, post["id"])
    assert target not in revised["body"] and "(부분 수정: 유쾌하게)" in revised["body"]
    assert revised["body"].replace("(부분 수정: 유쾌하게)", target) == post["body"]
    assert revised["title"] == post["title"]


def test_revision_validation(client: TestClient):
    post = _draft(client)
    assert client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "  "}).status_code == 422
    missing = client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "고쳐", "target": "없는 문장"})
    assert missing.status_code == 409
    assert client.post(f"/api/posts/{post['id']}/undo").status_code == 409  # 이전 버전 없음
    client.post(f"/api/posts/{post['id']}/approve")
    assert client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "고쳐"}).status_code == 409


def test_regenerate_keeps_previous_version(client: TestClient):
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/regenerate", json={})
    assert _drain(client, post["id"])["can_undo"] is True


def test_revise_prompt():
    current = Draft("제목", "## 소제목\n\n문단 하나\n\n[사진1]", ["태그"], ["설명"])
    whole = build_revise_prompt(Memo("장소", "", "", ""), 1, [], Revision("더 짧게", current), True)
    assert "[현재 초안]" in whole and "더 짧게" in whole and "글 전체 고치기" in whole and "첨부한 사진 1장" in whole
    part = build_revise_prompt(Memo("장소", "", "", ""), 1, [], Revision("유쾌하게", current, "문단 하나"), False)
    assert "[고칠 부분]\n<<<\n문단 하나\n>>>" in part and "일부분만 고치기" in part and "이번에는 첨부하지 않음" in part


def test_revise_prompt_first_sentence_is_fixed():
    """사진을 붙였는지에 따라 첫 문장만 달라진다. 지시문 문구가 조용히 바뀌지 않게 글자 그대로 고정한다."""
    current = Draft("제목", "문단 하나\n\n[사진1]\n\n[사진2]", ["태그"], ["설명", "설명"])
    memo = Memo("장소", "감상", "강조", "")
    for revision in (Revision("더 짧게", current), Revision("유쾌하게", current, "문단 하나")):
        attached = build_revise_prompt(memo, 2, ["샘플 글"], revision, True)
        detached = build_revise_prompt(memo, 2, ["샘플 글"], revision, False)
        first_attached, rest_attached = attached.split("\n", 1)
        first_detached, rest_detached = detached.split("\n", 1)
        assert first_attached == (
            "너는 개인 블로그 글을 대신 써주는 작가야. 첨부한 사진 2장(첨부 순서대로 사진1부터)과 "
            "아래 메모로 네이버 블로그에 올릴 한국어 글을 써줘."
        )
        assert first_detached == (
            "너는 개인 블로그 글을 대신 써주는 작가야. 사진 2장(이번에는 첨부하지 않음)에 대해 쓴 글과 "
            "아래 메모로 네이버 블로그에 올릴 한국어 글을 써줘."
        )
        assert rest_attached == rest_detached
        assert attached.startswith(build_prompt(memo, 2, ["샘플 글"]))


def test_undo_keeps_direct_edit_in_versions(client: TestClient):
    """AI 수정 → 직접 고쳐 저장 → 되돌리기. 직접 쓴 글은 버전 기록에 남아야 한다(#277 2번)."""
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    revised = _drain(client, post["id"])
    mine = revised["body"] + "\n\n직접 쓴 문단"
    saved = client.patch(f"/api/posts/{post['id']}", json={"body": mine, "base_updated_at": revised["updated_at"]}).json()

    undone = client.post(f"/api/posts/{post['id']}/undo", json={"base_updated_at": saved["updated_at"]}).json()
    assert undone["body"] == post["body"]
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "또 고쳐"})
    _drain(client, post["id"])

    versions = client.get(f"/api/posts/{post['id']}/versions").json()
    bodies = [client.get(f"/api/posts/{post['id']}/versions/{v['id']}").json()["body"] for v in versions]
    assert mine in bodies
    assert next(v for v in versions if v["reason"] == "되돌리기 전")


def test_undo_rejects_stale_screen(client: TestClient):
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    revised = _drain(client, post["id"])
    client.patch(f"/api/posts/{post['id']}", json={"title": "다른 곳에서 고침", "base_updated_at": revised["updated_at"]})
    stale = client.post(f"/api/posts/{post['id']}/undo", json={"base_updated_at": post["created_at"]})
    assert stale.status_code == 409
    assert client.get(f"/api/posts/{post['id']}").json()["title"] == "다른 곳에서 고침"
