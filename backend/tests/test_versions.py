"""덮어쓰기 방지(base_updated_at), PATCH가 error 비우기, 버전 기록과 되돌리기."""

import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app import models, worker
from app.db import SessionLocal
from app.main import app
from app.routes import MAX_VERSIONS, STALE_MESSAGE


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "plum").save(buf, "JPEG")
    return buf.getvalue()

def _drain() -> None:
    while worker.process_one():
        pass


def _draft(client: TestClient) -> dict:
    created = client.post(
        "/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], data={"place": "버전 시험"}
    ).json()
    _drain()
    post = client.get(f"/api/posts/{created['id']}").json()
    assert post["status"] == "draft"
    return post


def _versions(client: TestClient, post_id: int) -> list[dict]:
    response = client.get(f"/api/posts/{post_id}/versions")
    assert response.status_code == 200, response.text
    return response.json()


def _set(post_id: int, **fields) -> None:
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        for key, value in fields.items():
            setattr(post, key, value)
        session.commit()


# --- 덮어쓰기 방지 ---


def test_patch_with_same_updated_at_succeeds(client: TestClient):
    post = _draft(client)
    response = client.patch(f"/api/posts/{post['id']}", json={"title": "새 제목", "base_updated_at": post["updated_at"]})
    assert response.status_code == 200, response.text
    assert response.json()["title"] == "새 제목"
    assert response.json()["updated_at"] != post["updated_at"]


def test_patch_with_old_updated_at_conflicts(client: TestClient):
    post = _draft(client)
    first = client.patch(f"/api/posts/{post['id']}", json={"body": "다른 곳 수정", "base_updated_at": post["updated_at"]})
    assert first.status_code == 200
    stale = client.patch(f"/api/posts/{post['id']}", json={"body": "늦은 수정", "base_updated_at": post["updated_at"]})
    assert stale.status_code == 409
    assert stale.json()["detail"] == STALE_MESSAGE
    assert client.get(f"/api/posts/{post['id']}").json()["body"] == "다른 곳 수정"


def test_patch_without_base_is_not_checked(client: TestClient):
    post = _draft(client)
    client.patch(f"/api/posts/{post['id']}", json={"title": "하나"})
    assert client.patch(f"/api/posts/{post['id']}", json={"title": "둘"}).status_code == 200
    assert client.patch(f"/api/posts/{post['id']}", json={"title": "셋", "base_updated_at": None}).status_code == 200


def test_base_updated_at_format_differences_are_not_conflicts(client: TestClient):
    post = _draft(client)
    original = datetime.fromisoformat(post["updated_at"])
    utc = original.astimezone(timezone.utc)
    variants = [
        utc.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",  # Z 표기
        utc.astimezone(timezone(timedelta(hours=9))).isoformat(),  # 다른 시간대
        utc.replace(tzinfo=None).isoformat(),  # 시간대 없음(UTC로 간주)
        utc.isoformat(timespec="milliseconds"),  # 밀리초까지만(JS Date)
    ]
    for variant in variants:
        # 아무것도 바꾸지 않는 PATCH는 updated_at을 바꾸지 않는다(error도 이미 비어 있음)
        response = client.patch(f"/api/posts/{post['id']}", json={"base_updated_at": variant})
        assert response.status_code == 200, (variant, response.text)
        assert response.json()["updated_at"] == post["updated_at"]


def test_base_updated_at_invalid_format(client: TestClient):
    post = _draft(client)
    response = client.patch(f"/api/posts/{post['id']}", json={"title": "x", "base_updated_at": "어제"})
    assert response.status_code == 422


def test_revise_and_regenerate_check_base(client: TestClient):
    post = _draft(client)
    old = post["updated_at"]
    client.patch(f"/api/posts/{post['id']}", json={"title": "바뀜"})
    revise = client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "짧게", "base_updated_at": old})
    assert revise.status_code == 409 and revise.json()["detail"] == STALE_MESSAGE
    regen = client.post(f"/api/posts/{post['id']}/regenerate", json={"base_updated_at": old})
    assert regen.status_code == 409
    assert client.get(f"/api/posts/{post['id']}").json()["status"] == "draft"

    current = client.get(f"/api/posts/{post['id']}").json()["updated_at"]
    ok = client.post(f"/api/posts/{post['id']}/regenerate", json={"impression": "좋음", "base_updated_at": current})
    assert ok.status_code == 200 and ok.json()["status"] == "queued"
    assert ok.json()["impression"] == "좋음"
    _drain()


def test_regenerate_without_body_still_works(client: TestClient):
    post = _draft(client)
    assert client.post(f"/api/posts/{post['id']}/regenerate").status_code == 200
    _drain()


# --- PATCH가 error를 비운다 ---


def test_patch_clears_error(client: TestClient):
    post = _draft(client)
    _set(post["id"], error="작성을 취소했습니다")
    response = client.patch(f"/api/posts/{post['id']}", json={"title": "고침"})
    assert response.status_code == 200
    assert response.json()["error"] == ""


# --- 버전 기록 ---


def test_patch_records_previous_content_once(client: TestClient):
    post = _draft(client)
    assert _versions(client, post["id"]) == []

    client.patch(f"/api/posts/{post['id']}", json={"title": post["title"], "body": post["body"]})  # 바뀐 것 없음
    assert _versions(client, post["id"]) == []

    client.patch(f"/api/posts/{post['id']}", json={"body": "첫 수정"})
    versions = _versions(client, post["id"])
    assert len(versions) == 1
    assert versions[0]["reason"] == "직접 수정 전"
    assert versions[0]["title"] == post["title"]
    assert versions[0]["preview"] == post["body"][:80]
    assert set(versions[0]) == {"id", "reason", "created_at", "title", "preview"}

    client.patch(f"/api/posts/{post['id']}", json={"body": "두 번째 수정"})
    versions = _versions(client, post["id"])
    assert [v["reason"] for v in versions] == ["직접 수정 전", "직접 수정 전"]
    detail = client.get(f"/api/posts/{post['id']}/versions/{versions[0]['id']}").json()
    assert detail["body"] == "첫 수정"  # 최신순
    assert set(detail) == {"id", "reason", "created_at", "title", "body", "tags"}


def test_revise_and_regenerate_record_versions(client: TestClient):
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    _drain()
    versions = _versions(client, post["id"])
    assert [v["reason"] for v in versions] == ["수정 요청 전"]

    client.post(f"/api/posts/{post['id']}/regenerate", json={})
    _drain()
    versions = _versions(client, post["id"])
    assert [v["reason"] for v in versions] == ["다시 쓰기 전", "수정 요청 전"]

    # 기존 바로 앞 버전 되돌리기(undo)도 그대로 동작한다
    assert client.get(f"/api/posts/{post['id']}").json()["can_undo"] is True


def test_same_content_is_not_recorded_twice(client: TestClient):
    post = _draft(client)
    # 수정 요청 후 취소하면 내용이 그대로 → 다시 요청해도 같은 버전이 또 쌓이지 않는다
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "a"})
    client.post(f"/api/posts/{post['id']}/cancel")
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "b"})
    client.post(f"/api/posts/{post['id']}/cancel")
    assert len(_versions(client, post["id"])) == 1


def test_regenerate_failed_post_without_body_records_nothing(client: TestClient):
    post = _draft(client)
    _set(post["id"], status="failed", title="", body="", tags=[])
    assert client.post(f"/api/posts/{post['id']}/regenerate").status_code == 200
    assert _versions(client, post["id"]) == []
    _drain()


def test_keeps_only_recent_versions(client: TestClient):
    post = _draft(client)
    for i in range(MAX_VERSIONS + 5):
        assert client.patch(f"/api/posts/{post['id']}", json={"body": f"수정 {i}"}).status_code == 200
    versions = _versions(client, post["id"])
    assert len(versions) == MAX_VERSIONS
    # 가장 최근 것은 마지막 수정 직전 내용, 가장 오래된 것은 앞의 5개가 밀려난 뒤의 내용
    assert client.get(f"/api/posts/{post['id']}/versions/{versions[0]['id']}").json()["body"] == f"수정 {MAX_VERSIONS + 3}"
    assert client.get(f"/api/posts/{post['id']}/versions/{versions[-1]['id']}").json()["body"] == "수정 4"
    with SessionLocal() as session:
        count = session.scalar(
            select(func.count()).select_from(models.PostVersion).where(models.PostVersion.post_id == post["id"])
        )
    assert count == MAX_VERSIONS


def test_version_of_other_post_is_404(client: TestClient):
    a = _draft(client)
    b = _draft(client)
    client.patch(f"/api/posts/{a['id']}", json={"body": "a 수정"})
    vid = _versions(client, a["id"])[0]["id"]
    assert client.get(f"/api/posts/{b['id']}/versions/{vid}").status_code == 404
    assert client.post(f"/api/posts/{b['id']}/versions/{vid}/restore", json={}).status_code == 404
    assert client.get(f"/api/posts/{a['id']}/versions/999999").status_code == 404
    assert client.get("/api/posts/999999/versions").status_code == 404


def test_restore_version(client: TestClient):
    post = _draft(client)
    client.patch(f"/api/posts/{post['id']}", json={"title": "고친 제목", "body": "고친 본문", "tags": ["t"]})
    vid = _versions(client, post["id"])[0]["id"]
    current = client.get(f"/api/posts/{post['id']}").json()
    _set(post["id"], error="남은 오류")
    current = client.get(f"/api/posts/{post['id']}").json()

    restored = client.post(
        f"/api/posts/{post['id']}/versions/{vid}/restore", json={"base_updated_at": current["updated_at"]}
    )
    assert restored.status_code == 200, restored.text
    data = restored.json()
    assert (data["title"], data["body"], data["tags"]) == (post["title"], post["body"], post["tags"])
    assert data["error"] == "" and data["can_undo"] is True

    versions = _versions(client, post["id"])
    assert versions[0]["reason"] == "되돌리기 전"
    latest = client.get(f"/api/posts/{post['id']}/versions/{versions[0]['id']}").json()
    assert (latest["title"], latest["body"], latest["tags"]) == ("고친 제목", "고친 본문", ["t"])


def test_restore_without_body_and_stale_base(client: TestClient):
    post = _draft(client)
    client.patch(f"/api/posts/{post['id']}", json={"body": "고침"})
    vid = _versions(client, post["id"])[0]["id"]
    stale = client.post(f"/api/posts/{post['id']}/versions/{vid}/restore", json={"base_updated_at": post["updated_at"]})
    assert stale.status_code == 409 and stale.json()["detail"] == STALE_MESSAGE
    assert client.post(f"/api/posts/{post['id']}/versions/{vid}/restore").status_code == 200


@pytest.mark.parametrize("status", ["approved", "published", "queued", "failed"])
def test_restore_only_in_draft(client: TestClient, status: str):
    post = _draft(client)
    client.patch(f"/api/posts/{post['id']}", json={"body": "고침"})
    vid = _versions(client, post["id"])[0]["id"]
    _set(post["id"], status=status)
    response = client.post(f"/api/posts/{post['id']}/versions/{vid}/restore", json={})
    assert response.status_code == 409
    assert "지금 상태(" in response.json()["detail"]
    _set(post["id"], status="draft")


def test_delete_post_removes_versions(client: TestClient):
    post = _draft(client)
    client.patch(f"/api/posts/{post['id']}", json={"body": "고침"})
    assert client.delete(f"/api/posts/{post['id']}").status_code == 204
    with SessionLocal() as session:
        count = session.scalar(
            select(func.count()).select_from(models.PostVersion).where(models.PostVersion.post_id == post["id"])
        )
    assert count == 0


LIST_FIELDS = {
    "id", "owner", "can_edit", "status", "place", "decor_style", "store_name", "store_address", "store_phone",
    "store_hours", "store_transit", "store_parking", "rating_taste", "rating_value", "rating_mood", "rating_access",
    "title", "tags", "revision_instruction", "error", "created_at", "updated_at", "photos", "body_preview",
}


def test_list_posts_gives_light_rows(client: TestClient):
    """목록은 목록 화면·카드뉴스 글 고르기가 쓰는 칸만 주고, 본문 대신 앞부분(body_preview)을 준다."""
    post = _draft(client)
    long_body = "\n\n".join(f"## 소제목 {i}\n**굵게** 문단 {i} " + "가나다라 " * 30 for i in range(20))
    edited = client.patch(f"/api/posts/{post['id']}", json={"body": long_body}).json()
    listed = {p["id"]: p for p in client.get("/api/posts").json()}[post["id"]]
    assert set(listed) == LIST_FIELDS
    detail = client.get(f"/api/posts/{post['id']}").json()
    assert {key: detail[key] for key in LIST_FIELDS - {"body_preview"}} == {
        key: listed[key] for key in LIST_FIELDS - {"body_preview"}
    }
    # 앞부분은 원문 그대로, 블록 경계에서 자른다
    preview = listed["body_preview"]
    assert long_body.startswith(preview) and long_body[len(preview):].startswith("\n\n")
    assert 300 <= len(preview) < len(edited["body"])


def test_body_head_cuts_only_between_blocks():
    from app.ai.base import body_head, plain_body

    short = "## 제목\n\n짧은 본문"
    assert body_head(short) == short
    # ::: 블록 안의 빈 줄에서는 자르지 않는다(화면 parseBody와 같은 규칙)
    fenced = "가" * 290 + "\n\n:::rating\n맛: 좋음\n\n" + "나" * 50 + "\n:::\n\n" + "다" * 50 + "\n\n끝"
    head = body_head(fenced)
    assert head == fenced[: fenced.index("\n\n다")]
    assert len(plain_body(head, len(head))) >= 300
