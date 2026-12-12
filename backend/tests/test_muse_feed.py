"""뮤즈 피드 1단계(docs/tasks/muse-feed.md): 피드·사진 서명 주소·요청·열쇠·제한·로그 가리기.

계정 두 개(alice, bob)로 로그인한 상태(test_accounts의 accounts 픽스처)에서 시험한다.
"""

import io
import json
import logging
import re
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select

from app import models, muse
from app.db import SessionLocal
from app.logging_config import JsonFormatter, RedactFilter, redact
from app.main import app
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)

BODY = (
    ":::title\n구미 칼국수 맛집\n:::\n\n## 첫 방문\n\n[사진1]\n\n**바지락**이 ==가득==한 {파랑:칼국수}예요.\n\n"
    "> 국물이 시원해요\n\n---\n\n[가게정보]\n\n[지도]\n\n:::rating\n맛 5\n:::\n\n[해시태그]"
)
ITEM_KEYS = {"id", "title", "body_text", "place", "store_name", "store_address", "photos", "request_note", "created_at"}


def _jpeg(color="plum") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def muse_env(accounts):  # noqa: F811
    muse.reset_limits()
    yield accounts
    muse.reset_limits()
    with SessionLocal() as session:
        session.execute(delete(models.MuseFeedToken))
        session.execute(delete(models.MuseRequest))
        session.commit()


def make_post(client, *, body=BODY, photos=2, impression="비밀 메모 인상", phone="010-1111-2222") -> dict:
    files = [("photos", (f"p{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    response = client.post("/api/posts", files=files, data={
        "store_name": "바다칼국수", "place": "구미 칼국수", "store_address": "경북 구미시 1번길",
        "store_phone": phone, "impression": impression, "highlights": "비밀 강조점", "direction": "비밀 방향",
    })
    assert response.status_code == 201, response.text
    post_id = response.json()["id"]
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.status, post.title, post.body = models.DRAFT, "구미 칼국수 바다칼국수 | 시원한 국물", body
        session.commit()
    return client.get(f"/api/posts/{post_id}").json()


def make_token(client) -> str:
    response = client.post("/api/muse/token")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["token"]


def send(client, post_id, note="") -> dict:
    response = client.post(f"/api/posts/{post_id}/muse", json={"note": note})
    assert response.status_code == 201, response.text
    return response.json()["request"]


def feed(token, client=None):
    with TestClient(app) as anonymous:
        return anonymous.get(f"/api/muse/feed/{token}")


def photo_path(url: str) -> str:
    return url[url.index("/api/muse/photo/"):]


# ---------------------------------------------------------------- 피드 내용

def test_feed_returns_only_waiting_own_requests(muse_env):
    a, b, _ = muse_env
    token = make_token(a)
    mine = make_post(a)
    not_sent = make_post(a)
    cancelled = make_post(a)
    taken = make_post(a)
    other = make_post(b)
    request = send(a, mine["id"], note="짧게 만들어 줘")
    cancel_id = send(a, cancelled["id"])["id"]
    assert a.post(f"/api/muse/requests/{cancel_id}/cancel").json()["request"]["status"] == "cancelled"
    send(a, taken["id"])
    with SessionLocal() as session:
        session.execute(models.MuseRequest.__table__.update()
                        .where(models.MuseRequest.post_id == taken["id"]).values(status=models.MUSE_TAKEN))
        session.commit()
    send(b, other["id"])
    make_token(b)

    response = feed(token)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-robots-tag"] == "noindex"
    items = response.json()["items"]
    assert [item["id"] for item in items] == [request["id"]]
    item = items[0]
    assert set(item) == ITEM_KEYS
    assert item["title"] == "구미 칼국수 바다칼국수 | 시원한 국물"
    assert item["place"] == "구미 칼국수" and item["store_name"] == "바다칼국수"
    assert item["store_address"] == "경북 구미시 1번길"
    assert item["request_note"] == "짧게 만들어 줘"
    assert len(item["photos"]) == 2 and all(set(p) == {"url"} for p in item["photos"])
    assert item["body_text"] == "구미 칼국수 맛집\n첫 방문\n바지락이 가득한 칼국수예요.\n국물이 시원해요\n맛 5"
    assert not_sent["id"] and cancelled["id"]  # 나머지는 피드에 없다(위 id 목록으로 확인)

    # 내보낸 요청은 taken, 다시 읽으면 비어 있다. 열쇠의 마지막 읽은 시각이 남는다
    assert feed(token).json()["items"] == []
    state = a.get(f"/api/posts/{mine['id']}/muse").json()["request"]
    assert state["status"] == "taken" and state["taken_at"]
    assert a.get("/api/muse/token").json()["last_read_at"]


def test_feed_leaks_nothing_private(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    post = make_post(a)
    send(a, post["id"])
    response = feed(token)
    text = response.text
    for secret in ("alice", "앨리스", "비밀 메모 인상", "비밀 강조점", "비밀 방향", "010-1111-2222", ".jpg\"",
                   "uploads", f"{post['id']}/", "owner", "username"):
        assert secret not in text, secret
    assert set(response.json()) == {"items"}
    for item in response.json()["items"]:
        assert set(item) == ITEM_KEYS


def test_feed_checks_post_owner_again(muse_env):
    a, b, (_, bob_id) = muse_env
    token = make_token(a)
    post = make_post(a)
    send(a, post["id"])
    with SessionLocal() as session:  # 글 주인이 바뀌었으면(이상한 상태) 내보내지 않는다
        session.get(models.Post, post["id"]).owner_id = bob_id
        session.commit()
    assert feed(token).json()["items"] == []


# ---------------------------------------------------------------- 열쇠

def test_unknown_disabled_rotated_tokens_all_same_404(muse_env):
    a, _, _ = muse_env
    first = make_token(a)
    assert feed(first).status_code == 200
    second = make_token(a)  # 바꾸기
    assert second != first
    old = feed(first)
    unknown = feed("x" * 43)
    assert old.status_code == unknown.status_code == 404
    assert old.json() == unknown.json()
    assert feed(second).status_code == 200
    state = a.delete("/api/muse/token").json()
    assert state["exists"] is True and state["enabled"] is False and "token" not in state
    assert feed(second).status_code == 404
    assert "token" not in a.get("/api/muse/token").json()


def test_token_stored_only_as_hash(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    with SessionLocal() as session:
        row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == alice_id))
        assert row.token_hash == muse.hash_token(token) and token not in row.token_hash
        assert re.fullmatch(r"[0-9a-f]{64}", row.token_hash)


# ---------------------------------------------------------------- 사진 서명 주소

def _feed_photo(a) -> tuple[str, str, dict]:
    token = make_token(a)
    post = make_post(a)
    request = send(a, post["id"])
    url = feed(token).json()["items"][0]["photos"][0]["url"]
    return token, photo_path(url), {"post": post, "request": request}


def test_photo_served_and_rejected_cases(muse_env):
    a, b, _ = muse_env
    token, path, ctx = _feed_photo(a)
    with TestClient(app) as anonymous:
        ok = anonymous.get(path)
        assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg"
        assert ok.headers["x-robots-tag"] == "noindex"
        photo_id, expires, signature = path.rsplit("/", 1)[1].split(".")
        forged = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        other_photo = ctx["post"]["photos"][1]["id"]
        bad = [
            f"/api/muse/photo/{photo_id}.{expires}.{forged}",
            f"/api/muse/photo/{other_photo}.{expires}.{signature}",
            f"/api/muse/photo/{photo_id}.{int(expires) + 1}.{signature}",
            f"/api/muse/photo/{photo_id}.{expires}",
            "/api/muse/photo/x",
        ]
        for wrong in bad:
            assert anonymous.get(wrong).status_code == 404, wrong
        # 만료된 서명(올바르게 서명했어도)
        with SessionLocal() as session:
            token_hash = session.scalar(select(models.MuseFeedToken.token_hash))
        expired = muse.signed_photo_path(token_hash, int(photo_id), now=time.time() - muse.PHOTO_TTL - 10)
        assert anonymous.get(expired).status_code == 404
        # 너무 먼 만료(48시간보다 긴 것)도 받지 않는다
        far = int(time.time()) + muse.PHOTO_TTL * 3
        far_path = f"/api/muse/photo/{photo_id}.{far}.{muse._photo_signature(token_hash, int(photo_id), far)}"
        assert anonymous.get(far_path).status_code == 404


def test_photo_blocked_after_cancel(muse_env):
    a, _, _ = muse_env
    _, path, ctx = _feed_photo(a)
    with TestClient(app) as anonymous:
        assert anonymous.get(path).status_code == 200
        assert a.post(f"/api/muse/requests/{ctx['request']['id']}/cancel").status_code == 200
        assert anonymous.get(path).status_code == 404


def test_photo_blocked_after_token_rotate_or_disable(muse_env):
    a, _, _ = muse_env
    _, path, _ = _feed_photo(a)
    with TestClient(app) as anonymous:
        assert anonymous.get(path).status_code == 200
        make_token(a)
        assert anonymous.get(path).status_code == 404
    _, path2, _ = _feed_photo_again(a)
    with TestClient(app) as anonymous:
        assert anonymous.get(path2).status_code == 200
        a.delete("/api/muse/token")
        assert anonymous.get(path2).status_code == 404


def _feed_photo_again(a):
    token = make_token(a)
    post = make_post(a)
    request = send(a, post["id"])
    return token, photo_path(feed(token).json()["items"][0]["photos"][0]["url"]), request


def test_photo_with_face_blur_serves_blurred_file(muse_env, monkeypatch):
    a, _, _ = muse_env
    token = make_token(a)
    post = make_post(a, photos=1)
    from app import images

    blurred = _jpeg("black")

    def fake_ensure(photo, root):
        target = root / (photo.filename + ".blur.jpg")
        target.write_bytes(blurred)
        photo.faces_found = 1
        return target

    monkeypatch.setattr(images, "ensure_blurred", fake_ensure)
    with SessionLocal() as session:
        session.get(models.Photo, post["photos"][0]["id"]).blur_faces = True
        session.commit()
    send(a, post["id"])
    path = photo_path(feed(token).json()["items"][0]["photos"][0]["url"])
    with TestClient(app) as anonymous:
        response = anonymous.get(path)
    assert response.status_code == 200
    assert response.content == blurred


# ---------------------------------------------------------------- 요청

def test_send_rules(muse_env):
    a, b, _ = muse_env
    post = make_post(a)
    assert b.post(f"/api/posts/{post['id']}/muse", json={}).status_code == 403
    assert b.get(f"/api/posts/{post['id']}/muse").status_code == 403
    assert a.post("/api/posts/999999/muse", json={}).status_code == 404
    empty = make_post(a, body="   ")
    assert a.post(f"/api/posts/{empty['id']}/muse", json={}).status_code == 400
    assert a.post(f"/api/posts/{post['id']}/muse", json={"note": "x" * 201}).status_code == 422
    assert a.get(f"/api/posts/{post['id']}/muse").json() == {"request": None}
    first = send(a, post["id"], note="메모")
    assert first["status"] == "waiting" and first["note"] == "메모"
    # 다른 사람은 남의 요청을 취소·다시 보내기 못 한다
    assert b.post(f"/api/muse/requests/{first['id']}/cancel").status_code == 403
    assert b.post(f"/api/muse/requests/{first['id']}/resend").status_code == 403


def test_one_open_request_per_post(muse_env):
    a, _, _ = muse_env
    token = make_token(a)
    post = make_post(a)
    first = send(a, post["id"])
    assert a.post(f"/api/posts/{post['id']}/muse", json={}).status_code == 409  # waiting 중복
    feed(token)  # → taken
    assert a.post(f"/api/posts/{post['id']}/muse", json={}).status_code == 409  # taken 중복
    # waiting이 아닌 것은 다시 보내기만(taken → waiting)
    resent = a.post(f"/api/muse/requests/{first['id']}/resend").json()["request"]
    assert resent["status"] == "waiting" and resent["taken_at"] is None
    assert a.post(f"/api/muse/requests/{first['id']}/resend").status_code == 409
    assert a.post(f"/api/muse/requests/{first['id']}/cancel").status_code == 200
    assert a.post(f"/api/muse/requests/{first['id']}/cancel").status_code == 409
    second = send(a, post["id"])  # 취소한 뒤에는 새로 보낼 수 있다
    assert second["id"] != first["id"]
    with SessionLocal() as session:
        open_count = len(session.scalars(select(models.MuseRequest).where(
            models.MuseRequest.post_id == post["id"], models.MuseRequest.status.in_(models.MUSE_OPEN))).all())
    assert open_count == 1


def test_deleting_post_deletes_requests(muse_env):
    a, _, _ = muse_env
    post = make_post(a)
    send(a, post["id"])
    assert a.delete(f"/api/posts/{post['id']}").status_code in (200, 204)
    with SessionLocal() as session:
        assert session.scalars(select(models.MuseRequest).where(models.MuseRequest.post_id == post["id"])).all() == []


# ---------------------------------------------------------------- 요청 제한

def test_rate_limit_31st_request(muse_env):
    a, _, _ = muse_env
    token = make_token(a)
    with TestClient(app) as anonymous:
        for _ in range(muse.RATE_LIMIT):
            assert anonymous.get(f"/api/muse/feed/{token}").status_code == 200
        limited = anonymous.get(f"/api/muse/feed/{token}")
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
        # 틀린 열쇠는 공통 칸(위 열쇠와 따로 센다)
        for _ in range(muse.RATE_LIMIT):
            assert anonymous.get("/api/muse/feed/" + "y" * 43).status_code == 404
        assert anonymous.get("/api/muse/feed/" + "z" * 43).status_code == 429
        assert anonymous.get("/api/muse/photo/1.2.3").status_code == 429


def test_rate_limit_shared_by_feed_and_photo(muse_env):
    a, _, _ = muse_env
    _, path, _ = _feed_photo(a)  # 피드 1번
    with TestClient(app) as anonymous:
        for _ in range(muse.RATE_LIMIT - 1):
            assert anonymous.get(path).status_code == 200
        assert anonymous.get(path).status_code == 429


# ---------------------------------------------------------------- 인증 예외

def test_only_two_public_prefixes(muse_env):
    with TestClient(app) as anonymous:
        for path in ("/api/muse/token", "/api/muse/requests/1/cancel", "/api/muse/feedx", "/api/muse/feed",
                     "/api/muse/photox/1", "/api/muse/photo", "/api/posts/1/muse", "/api/muse"):
            assert anonymous.get(path).status_code == 401, path
        assert anonymous.post("/api/muse/token").status_code == 401
        assert anonymous.delete("/api/muse/token").status_code == 401
        assert anonymous.post("/api/muse/requests/1/resend").status_code == 401
        assert anonymous.post("/api/posts/1/muse", json={}).status_code == 401
        # 공개 접두사 아래에서 다른 경로로 빠지지 못한다
        assert anonymous.get("/api/muse/feed/..%2Ftoken").status_code == 404
        assert anonymous.get("/api/muse/feed/a/b").status_code == 404


# ---------------------------------------------------------------- 로그 가리기

def test_redact_paths():
    assert redact('GET /api/muse/feed/abcDEF_-123?x=1 HTTP/1.1') == "GET /api/muse/feed/*** HTTP/1.1"
    assert redact('"GET /api/muse/photo/12.1700000000.' + "a" * 64 + ' HTTP/1.1" 200') == \
        '"GET /api/muse/photo/*** HTTP/1.1" 200'
    assert redact("/api/muse/token") == "/api/muse/token"


def test_access_log_record_is_masked():
    token = "secretTOKENvalue_1234567890abcdefghijklmnop"
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:1", "GET", f"/api/muse/feed/{token}", "1.1", 200), None)
    assert RedactFilter().filter(record) is True
    out = JsonFormatter().format(record)
    assert token not in out and "/api/muse/feed/***" in out
    # 필터 없이 형식기만 거쳐도 가린다
    record2 = logging.LogRecord("app", logging.INFO, __file__, 1, "path %s", (f"/api/muse/photo/1.2.{token}",), None)
    assert token not in JsonFormatter().format(record2)


def test_feed_logs_count_without_token(muse_env):
    a, _, _ = muse_env
    token = make_token(a)
    post = make_post(a)
    send(a, post["id"])
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    keep = Keep()
    logging.getLogger("app").addHandler(keep)  # 앱이 뜰 때 root 처리기를 바꾸므로 app 로거에 직접 붙인다
    try:
        assert feed(token).status_code == 200
    finally:
        logging.getLogger("app").removeHandler(keep)
    mine = [r for r in records if getattr(r, "stage", None) == "muse_feed"]
    assert mine and mine[-1].getMessage() == "muse feed 1 items"
    formatted = "\n".join(JsonFormatter().format(r) for r in records)
    assert token not in formatted
    assert json.loads(JsonFormatter().format(mine[-1]))["stage"] == "muse_feed"
