"""블로그 초안 맞춤법·표현 검토(docs/tasks/proofread.md)."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import models, worker
from app.ai import AIError
from app.ai.proofread import ProofreadRequest, apply_suggestions, build_proofread_prompt, finish_proofread
from app.main import app


def _photos(count: int = 1) -> list:
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "orange").save(buf, "JPEG")
    return [("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")) for i in range(count)]


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _drain() -> None:
    while worker.process_one():
        pass


def _draft_with(client: TestClient, title: str, body: str) -> dict:
    created = client.post("/api/posts", files=_photos(), data={"place": "검토 시험", "decor_style": "plain"}).json()
    _drain()
    post = client.get(f"/api/posts/{created['id']}").json()
    saved = client.patch(f"/api/posts/{post['id']}", json={"title": title, "body": body, "base_updated_at": post["updated_at"]})
    assert saved.status_code == 200, saved.text
    return saved.json()


def test_proofread_flow_keeps_post_and_applies_only_chosen(client: TestClient):
    body = "## 첫 방문\n\n[사진1]\n\n주문하고 금방 됬어요. 다음에 또 방문할께요 하고 할수있는 건 다 했어요.\n\n몇일 뒤 또 됬어요."
    post = _draft_with(client, "검토 시험 | 맛있게 됬어요", body)
    assert client.get(f"/api/posts/{post['id']}/proofread").json() is None

    started = client.post(f"/api/posts/{post['id']}/proofread")
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "queued"
    # 대기 중에 다시 눌러도 하나만
    again = client.post(f"/api/posts/{post['id']}/proofread").json()
    assert again["id"] == started.json()["id"]

    _drain()
    job = client.get(f"/api/posts/{post['id']}/proofread").json()
    assert job["status"] == "done", job
    # 글의 상태·수정 시각은 그대로
    same = client.get(f"/api/posts/{post['id']}").json()
    assert same["updated_at"] == post["updated_at"] and same["body"] == body
    found = {(s["field"], s["original"], s["suggestion"]) for s in job["suggestions"]}
    assert ("title", "됬", "됐") in found and ("body", "몇일", "며칠") in found and ("body", "할수있", "할 수 있") in found
    # 본문의 '됬' 두 번은 각각 제안
    assert sum(1 for s in job["suggestions"] if s["field"] == "body" and s["original"] == "됬") == 2

    chosen = [s["id"] for s in job["suggestions"] if s["kind"] == "맞춤법"]
    stale = client.post(f"/api/posts/{post['id']}/proofread/apply", json={"ids": chosen, "base_updated_at": "2000-01-01T00:00:00+00:00"})
    assert stale.status_code == 409
    applied = client.post(f"/api/posts/{post['id']}/proofread/apply", json={"ids": chosen, "base_updated_at": post["updated_at"]})
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["title"] == "검토 시험 | 맛있게 됐어요"
    assert result["body"] == "## 첫 방문\n\n[사진1]\n\n주문하고 금방 됐어요. 다음에 또 방문할게요 하고 할수있는 건 다 했어요.\n\n며칠 뒤 또 됐어요."
    # 반영 전 글은 버전 기록에
    versions = client.get(f"/api/posts/{post['id']}/versions").json()
    assert any(v["reason"] == "검토 반영 전" for v in versions)
    marked = client.get(f"/api/posts/{post['id']}/proofread").json()
    assert {s["id"] for s in marked["suggestions"] if s["applied"]} == set(chosen)
    # 이미 반영한 것만 다시 고르면 찾을 게 없다
    again = client.post(f"/api/posts/{post['id']}/proofread/apply", json={"ids": chosen, "base_updated_at": result["updated_at"]})
    assert again.status_code == 409


def test_proofread_rules(client: TestClient):
    post = _draft_with(client, "검토 시험 | 제목", "고칠 것이 없는 본문이에요.")
    created = client.post("/api/posts", files=_photos(), data={"place": "대기 글"}).json()
    # 초안이 되기 전에는 검토할 수 없다
    assert client.post(f"/api/posts/{created['id']}/proofread").status_code == 409
    _drain()
    client.post(f"/api/posts/{post['id']}/proofread")
    _drain()
    job = client.get(f"/api/posts/{post['id']}/proofread").json()
    assert job["status"] == "done" and job["suggestions"] == []
    assert client.post(f"/api/posts/{post['id']}/proofread/apply", json={"ids": [1]}).status_code == 409
    # 다시 검토하면 예전 결과는 지운다
    second = client.post(f"/api/posts/{post['id']}/proofread").json()
    assert second["status"] == "queued"  # (SQLite는 지운 번호를 다시 쓸 수 있어 번호로는 비교하지 않는다)
    from app.db import SessionLocal

    with SessionLocal() as session:
        assert session.query(models.PostProofread).filter_by(post_id=post["id"]).count() == 1
    _drain()


def test_proofread_failure_leaves_post(client: TestClient, monkeypatch):
    post = _draft_with(client, "검토 시험 | 실패", "됬어요.")
    from app.ai.fake import FakeProvider

    def boom(self, request):
        raise AIError("잠깐 문제가 있어요")

    monkeypatch.setattr(FakeProvider, "proofread", boom)
    client.post(f"/api/posts/{post['id']}/proofread")
    _drain()
    job = client.get(f"/api/posts/{post['id']}/proofread").json()
    assert job["status"] == "failed" and "잠깐 문제가 있어요" in job["error"]
    assert client.get(f"/api/posts/{post['id']}").json()["body"] == "됬어요."


def test_deleting_post_removes_proofreads(client: TestClient):
    post = _draft_with(client, "검토 시험 | 삭제", "됬어요.")
    client.post(f"/api/posts/{post['id']}/proofread")
    assert client.delete(f"/api/posts/{post['id']}").status_code == 204
    from app.db import SessionLocal

    with SessionLocal() as session:
        assert session.query(models.PostProofread).filter_by(post_id=post["id"]).count() == 0


def test_finish_keeps_only_findable_changes_without_overlap():
    request = ProofreadRequest(title="제목이에요", body="오늘 너무너무 맛있었어요. [사진1] 다음에 또 올께요.")
    raw = [
        {"field": "body", "kind": "맞춤법", "original": "올께요", "suggestion": "올게요", "reason": "어미"},
        {"field": "body", "kind": "표현", "original": "없는 문장", "suggestion": "x", "reason": ""},  # 글에 없음
        {"field": "body", "kind": "표현", "original": "너무너무", "suggestion": "너무너무", "reason": ""},  # 바뀐 게 없음
        {"field": "body", "kind": "추천", "original": "또 올께요.", "suggestion": "꼭 또 올게요.", "reason": ""},  # 겹침
        {"field": "body", "kind": "이상한", "original": "오늘", "suggestion": "오늘은", "reason": "조사"},  # 종류는 표현으로
        {"field": "body", "kind": "맞춤법", "original": "제목이에요", "suggestion": "제목이예요", "reason": ""},  # 제목에서 찾음
    ]
    result = finish_proofread(raw, request)
    assert [(s.field, s.kind, s.original) for s in result] == [
        ("title", "맞춤법", "제목이에요"), ("body", "표현", "오늘"), ("body", "맞춤법", "올께요"),
    ]


def test_apply_from_the_end_and_skips_missing():
    text = "됬어요 그리고 됬어요"
    new, ids = apply_suggestions(text, [(1, "됬", "됐"), (2, "됬", "됐"), (3, "없음", "x"), (4, "그리고", "그리고 또")])
    assert new == "됐어요 그리고 또 됐어요" and ids == [1, 4, 2]


def test_prompt_has_rules_and_text():
    prompt = build_proofread_prompt(ProofreadRequest(title="T", body="본문 [사진1]", place="수원 카페", style_samples=["내 글"]))
    assert "글을 다시 쓰지 말고" in prompt and "[사진N]" in prompt and "수원 카페" in prompt
    assert "본문 [사진1]" in prompt and "내 글" in prompt


def test_undo_after_apply_goes_back_to_before_proofread(client: TestClient):
    """AI 수정 → 검토 반영 → [되돌리기]는 그 앞 AI 수정 전이 아니라 검토 반영 전 글로 간다."""
    created = client.post("/api/posts", files=_photos(), data={"place": "검토 시험", "decor_style": "plain"}).json()
    _drain()
    first = client.get(f"/api/posts/{created['id']}").json()
    assert client.post(f"/api/posts/{first['id']}/revise", json={"instruction": "금방 됬어요 라고 넣어 줘"}).status_code == 200
    _drain()
    revised = client.get(f"/api/posts/{first['id']}").json()
    assert revised["can_undo"] is True and "됬" in revised["body"] and revised["body"] != first["body"]

    client.post(f"/api/posts/{first['id']}/proofread")
    _drain()
    job = client.get(f"/api/posts/{first['id']}/proofread").json()
    chosen = [s["id"] for s in job["suggestions"] if s["kind"] == "맞춤법"]
    applied = client.post(f"/api/posts/{first['id']}/proofread/apply", json={"ids": chosen, "base_updated_at": revised["updated_at"]})
    assert applied.status_code == 200, applied.text
    assert "됬" not in applied.json()["body"] and applied.json()["can_undo"] is True

    undone = client.post(f"/api/posts/{first['id']}/undo").json()
    assert undone["body"] == revised["body"] and undone["title"] == revised["title"]
    # 한 번 더 누르면 검토 반영한 글로
    redone = client.post(f"/api/posts/{first['id']}/undo").json()
    assert redone["body"] == applied.json()["body"]
