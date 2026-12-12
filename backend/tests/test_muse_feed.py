"""뮤즈 피드 1단계(docs/tasks/muse-feed.md): Bearer 피드·미디어 서명 주소·요청·열쇠·제한·로그 가리기.

계정 두 개(alice, bob)로 로그인한 상태(test_accounts의 accounts 픽스처)에서 시험한다.
"""

import io
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select

from app import models, muse, muse_spec
from app.config import get_settings
from app.db import SessionLocal
from app.logging_config import JsonFormatter, RedactFilter, redact
from app.main import app
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)

BODY = (
    ":::title\n구미 칼국수 맛집\n:::\n\n## 첫 방문\n\n[사진1]\n\n**바지락**이 ==가득==한 {파랑:칼국수}예요.\n\n"
    "> 국물이 시원해요\n\n---\n\n[가게정보]\n\n[지도]\n\n:::rating\n맛 5\n:::\n\n[해시태그]"
)
ITEM_KEYS = {"id", "title", "body_text", "place", "store_name", "store_address", "media", "request_note", "created_at"}


def _jpeg(color="plum") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def muse_env(accounts):  # noqa: F811
    muse.reset_limits()
    muse_spec.reset_samples()
    yield accounts
    muse.reset_limits()
    muse_spec.reset_samples()
    with SessionLocal() as session:
        # 시험에서 만든 클립 소재를 먼저 지운다(SQLite는 외래 키를 강제하지 않아 소재가 남으면 다음 클립 id에 붙는다)
        owners = select(models.User.id).where(models.User.username.in_(("alice", "bob")))
        clips = select(models.Clip.id).where(models.Clip.owner_id.in_(owners))
        session.execute(delete(models.ClipMedia).where(models.ClipMedia.clip_id.in_(clips)))
        session.execute(delete(models.Clip).where(models.Clip.owner_id.in_(owners)))
        session.execute(delete(models.MuseFeedToken))
        session.execute(delete(models.MuseRequest))
        session.commit()


def make_post(client, *, body=BODY, photos=2, impression="비밀 메모 인상", phone="010-1111-2222",
              status=models.APPROVED) -> dict:
    files = [("photos", (f"p{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    response = client.post("/api/posts", files=files, data={
        "store_name": "바다칼국수", "place": "구미 칼국수", "store_address": "경북 구미시 1번길",
        "store_phone": phone, "impression": impression, "highlights": "비밀 강조점", "direction": "비밀 방향",
    })
    assert response.status_code == 201, response.text
    post_id = response.json()["id"]
    set_status(post_id, status)
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.title, post.body = "구미 칼국수 바다칼국수 | 시원한 국물", body
        session.commit()
    return client.get(f"/api/posts/{post_id}").json()


def set_status(post_id: int, status: str) -> None:
    with SessionLocal() as session:
        session.get(models.Post, post_id).status = status
        session.commit()


def make_token(client) -> str:
    response = client.post("/api/muse/token")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["feed_path"] == "/api/muse/feed" and body["token"] not in body["feed_path"]
    return body["token"]


def send(client, post_id, note="") -> dict:
    response = client.post(f"/api/posts/{post_id}/muse", json={"note": note})
    assert response.status_code == 201, response.text
    return response.json()["request"]


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def feed(token, headers=None):
    with TestClient(app) as anonymous:
        return anonymous.get("/api/muse/feed", headers=bearer(token) if headers is None else headers)


def get_media(path, token, **kwargs):
    with TestClient(app) as anonymous:
        return anonymous.get(path, headers={**(bearer(token) if token else {}), **kwargs.pop("headers", {})},
                             **kwargs)


def media_path(url: str) -> str:
    return url[url.index("/api/muse/media/"):]


def add_video(owner_id, post_id, *, status=models.MEDIA_READY, filename=None, seconds=12.5,
              content=b"\x00\x00\x00\x18ftypmp42fakevideo-0123456789") -> int:
    """글에 붙은 클립과 영상 소재를 DB에 바로 만든다(변환은 하지 않고 처리본 파일만 둔다)."""
    root = Path(get_settings().upload_dir)
    with SessionLocal() as session:
        clip = models.Clip(owner_id=owner_id, post_id=post_id)
        session.add(clip)
        session.flush()
        name = filename if filename is not None else f"clips/{clip.id}/v-{clip.id}-{time.time_ns()}.mp4"
        if name:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(content)
        item = models.ClipMedia(clip_id=clip.id, kind="video", status=status, filename=name,
                                source=f"clips/{clip.id}/src-SECRETSOURCE.mov", seconds=seconds,
                                original_name="IMG_0001.MOV")
        session.add(item)
        session.commit()
        return item.id


def owner_id_of(post_id: int) -> int:
    with SessionLocal() as session:
        return session.get(models.Post, post_id).owner_id


# ---------------------------------------------------------------- 피드 내용

def test_feed_returns_only_waiting_own_finished_requests(muse_env):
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
    created = datetime.fromisoformat(item["created_at"])
    assert created.utcoffset() is not None and created.utcoffset().total_seconds() == 0  # ISO 8601, UTC
    assert [m["kind"] for m in item["media"]] == ["photo", "photo"]
    assert all(set(m) == {"kind", "url", "seconds"} and m["seconds"] == 0 for m in item["media"])
    assert [media_path(m["url"])[len("/api/muse/media/")] for m in item["media"]] == ["p", "p"]
    # 사진은 글 사진 순서
    assert [int(media_path(m["url"]).split(".")[0][len("/api/muse/media/p"):]) for m in item["media"]] == \
        [p["id"] for p in mine["photos"]]
    assert item["body_text"] == "구미 칼국수 맛집\n첫 방문\n바지락이 가득한 칼국수예요.\n국물이 시원해요\n맛 5"
    assert not_sent["id"] and cancelled["id"]  # 나머지는 피드에 없다(위 id 목록으로 확인)

    # 내보낸 요청은 taken, 다시 읽으면 비어 있다. 열쇠의 마지막 읽은 시각이 남는다
    assert feed(token).json()["items"] == []
    state = a.get(f"/api/posts/{mine['id']}/muse").json()["request"]
    assert state["status"] == "taken" and state["taken_at"]
    assert a.get("/api/muse/token").json()["last_read_at"]


def test_feed_skips_unfinished_posts_and_keeps_them_waiting(muse_env):
    a, _, _ = muse_env
    token = make_token(a)
    post = make_post(a, status=models.PUBLISHED)
    request = send(a, post["id"])
    set_status(post["id"], models.DRAFT)  # 보낸 뒤 다시 초안이 됨
    assert feed(token).json()["items"] == []
    assert a.get(f"/api/posts/{post['id']}/muse").json()["request"]["status"] == "waiting"
    set_status(post["id"], models.PUBLISHED)
    assert [item["id"] for item in feed(token).json()["items"]] == [request["id"]]


def test_feed_leaks_nothing_private(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    post = make_post(a)
    add_video(alice_id, post["id"])
    send(a, post["id"])
    response = feed(token)
    text = response.text
    for secret in ("alice", "앨리스", "비밀 메모 인상", "비밀 강조점", "비밀 방향", "010-1111-2222", ".jpg",
                   ".mp4", ".mov", "SECRETSOURCE", "IMG_0001", "uploads", "clips/", f"{post['id']}/", "owner",
                   "username", token):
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


# ---------------------------------------------------------------- 글에 붙은 영상

def test_feed_includes_only_ready_videos_of_own_clips_for_this_post(muse_env):
    a, b, (alice_id, bob_id) = muse_env
    token = make_token(a)
    post = make_post(a, photos=1)
    other_post = make_post(a, photos=1)
    shared = f"clips/shared-{time.time_ns()}.mp4"
    ok = add_video(alice_id, post["id"], filename=shared, seconds=7.25)
    add_video(alice_id, post["id"], filename=shared)  # 같은 영상이 다른 클립에도 → 한 번만
    second = add_video(alice_id, post["id"], seconds=3)
    add_video(alice_id, post["id"], status=models.MEDIA_QUEUED, filename="")  # 변환 대기
    add_video(alice_id, post["id"], status="failed")  # 변환 실패
    add_video(bob_id, post["id"])  # 다른 사람 클립(글은 alice 것)
    add_video(alice_id, other_post["id"])  # 다른 글 클립
    with SessionLocal() as session:  # 클립의 사진 소재는 내지 않는다
        clip = models.Clip(owner_id=alice_id, post_id=post["id"])
        session.add(clip)
        session.flush()
        session.add(models.ClipMedia(clip_id=clip.id, kind="photo", status=models.MEDIA_READY,
                                     filename="clips/x/photo.jpg"))
        session.commit()
    send(a, post["id"])
    media = feed(token).json()["items"][0]["media"]
    assert [m["kind"] for m in media] == ["photo", "video", "video"]
    ids = [int(media_path(m["url"]).split(".")[0][len("/api/muse/media/v"):]) for m in media[1:]]
    assert ids == [ok, second]
    assert media[1]["seconds"] == 7.25 and media[2]["seconds"] == 3


def test_video_served_from_processed_file_with_range(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    post = make_post(a, photos=1)
    content = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 4
    video_id = add_video(alice_id, post["id"], content=content)
    send(a, post["id"])
    url = media_path(feed(token).json()["items"][0]["media"][1]["url"])
    full = get_media(url, token)
    assert full.status_code == 200 and full.headers["content-type"] == "video/mp4"
    assert full.content == content and full.headers["x-robots-tag"] == "noindex"
    part = get_media(url, token, headers={"Range": "bytes=10-19"})
    assert part.status_code == 206 and part.content == content[10:20]
    with SessionLocal() as session:  # 내보낸 것은 처리본(filename)이고 원본(source)은 다른 파일
        item = session.get(models.ClipMedia, video_id)
        assert item.source and item.source not in url and item.filename not in url
    # 원본 파일이 있어도 처리본만 나간다
    root = Path(get_settings().upload_dir)
    (root / item.source).parent.mkdir(parents=True, exist_ok=True)
    (root / item.source).write_bytes(b"ORIGINAL-WITH-GPS")
    assert get_media(url, token).content == content


def test_video_not_served_when_not_ready_or_foreign(muse_env):
    a, b, (alice_id, bob_id) = muse_env
    token = make_token(a)
    post = make_post(a, photos=1)
    send(a, post["id"])
    with SessionLocal() as session:
        token_hash = session.scalar(select(models.MuseFeedToken.token_hash)
                                    .where(models.MuseFeedToken.user_id == alice_id))
    queued = add_video(alice_id, post["id"], status=models.MEDIA_QUEUED)
    foreign = add_video(bob_id, post["id"])
    for video_id in (queued, foreign):
        assert get_media(muse.signed_media_path(token_hash, "v", video_id), token).status_code == 404


# ---------------------------------------------------------------- 열쇠(Bearer)

def test_bearer_header_rules_all_same_401(muse_env):
    a, _, _ = muse_env
    first = make_token(a)
    assert feed(first).status_code == 200
    second = make_token(a)  # 바꾸기
    assert second != first
    cases = [
        {},  # 헤더 없음
        {"Authorization": first},  # Bearer 없음
        {"Authorization": f"Basic {second}"},
        {"Authorization": f"bearer{second}"},
        {"Authorization": f"Bearer {second} x"},
        {"Authorization": "Bearer " + "x" * 43},  # 없는 열쇠
        bearer(first),  # 바꾸기 전 열쇠
    ]
    responses = [feed("", headers=headers) for headers in cases]
    for response in responses:
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.json() == responses[0].json()
    with TestClient(app) as anonymous:  # 주소에 열쇠를 넣는 옛 방식은 없다(로그인 필요 경로로 401)
        assert anonymous.get(f"/api/muse/feed/{second}").status_code == 401
    assert feed(second).status_code == 200
    state = a.delete("/api/muse/token").json()
    assert state["exists"] is True and state["enabled"] is False and "token" not in state
    off = feed(second)
    assert off.status_code == 401 and off.json() == responses[0].json()
    assert "token" not in a.get("/api/muse/token").json()


def test_token_stored_only_as_hash(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    with SessionLocal() as session:
        row = session.scalar(select(models.MuseFeedToken).where(models.MuseFeedToken.user_id == alice_id))
        assert row.token_hash == muse.hash_token(token) and token not in row.token_hash
        assert re.fullmatch(r"[0-9a-f]{64}", row.token_hash)


def test_other_users_token_cannot_read_media(muse_env):
    a, b, _ = muse_env
    token = make_token(a)
    bob_token = make_token(b)
    post = make_post(a)
    send(a, post["id"])
    path = media_path(feed(token).json()["items"][0]["media"][0]["url"])
    assert get_media(path, bob_token).status_code == 404
    assert get_media(path, token).status_code == 200


# ---------------------------------------------------------------- 미디어 서명 주소

def _feed_photo(a) -> tuple[str, str, dict]:
    token = make_token(a)
    post = make_post(a)
    request = send(a, post["id"])
    url = feed(token).json()["items"][0]["media"][0]["url"]
    return token, media_path(url), {"post": post, "request": request}


def test_photo_served_and_rejected_cases(muse_env):
    a, b, (alice_id, _) = muse_env
    token, path, ctx = _feed_photo(a)
    ok = get_media(path, token)
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg"
    assert ok.headers["x-robots-tag"] == "noindex"
    # 서명은 맞아도 Bearer 헤더가 없거나 틀리면 401
    assert get_media(path, None).status_code == 401
    assert get_media(path, "x" * 43).status_code == 401
    name = path.rsplit("/", 1)[1]
    kind_id, expires, signature = name.split(".")
    photo_id = kind_id[1:]
    forged = signature[:-1] + ("0" if signature[-1] != "0" else "1")
    other_photo = ctx["post"]["photos"][1]["id"]
    bad = [
        f"/api/muse/media/p{photo_id}.{expires}.{forged}",
        f"/api/muse/media/p{other_photo}.{expires}.{signature}",
        f"/api/muse/media/v{photo_id}.{expires}.{signature}",  # 종류 바꿔치기 p → v
        f"/api/muse/media/p{photo_id}.{int(expires) + 1}.{signature}",
        f"/api/muse/media/{photo_id}.{expires}.{signature}",
        f"/api/muse/media/p{photo_id}.{expires}",
        "/api/muse/media/x",
    ]
    for wrong in bad:
        assert get_media(wrong, token).status_code == 404, wrong
    with SessionLocal() as session:
        token_hash = session.scalar(select(models.MuseFeedToken.token_hash)
                                    .where(models.MuseFeedToken.user_id == alice_id))
    # 만료된 서명(올바르게 서명했어도)
    expired = muse.signed_media_path(token_hash, "p", int(photo_id), now=time.time() - muse.MEDIA_TTL - 10)
    assert get_media(expired, token).status_code == 404
    # 너무 먼 만료(48시간보다 긴 것)도 받지 않는다
    far = int(time.time()) + muse.MEDIA_TTL * 3
    far_path = f"/api/muse/media/p{photo_id}.{far}.{muse._media_signature(token_hash, 'p', int(photo_id), far)}"
    assert get_media(far_path, token).status_code == 404


def test_kind_swap_video_to_photo_404(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    post = make_post(a, photos=1)
    add_video(alice_id, post["id"])
    send(a, post["id"])
    video_path = media_path(feed(token).json()["items"][0]["media"][1]["url"])
    assert get_media(video_path, token).status_code == 200
    swapped = video_path.replace("/api/muse/media/v", "/api/muse/media/p", 1)
    assert get_media(swapped, token).status_code == 404


def test_media_blocked_after_cancel_or_unfinished(muse_env):
    a, _, (alice_id, _) = muse_env
    token = make_token(a)
    post = make_post(a, photos=1)
    add_video(alice_id, post["id"])
    request = send(a, post["id"])
    paths = [media_path(m["url"]) for m in feed(token).json()["items"][0]["media"]]
    assert [get_media(p, token).status_code for p in paths] == [200, 200]
    set_status(post["id"], models.DRAFT)
    assert [get_media(p, token).status_code for p in paths] == [404, 404]
    set_status(post["id"], models.APPROVED)
    assert a.post(f"/api/muse/requests/{request['id']}/cancel").status_code == 200
    assert [get_media(p, token).status_code for p in paths] == [404, 404]


def test_media_blocked_after_token_rotate_or_disable(muse_env):
    a, _, _ = muse_env
    token, path, _ = _feed_photo(a)
    assert get_media(path, token).status_code == 200
    new = make_token(a)
    assert get_media(path, token).status_code == 401  # 옛 열쇠
    assert get_media(path, new).status_code == 404  # 새 열쇠로도 옛 서명은 안 맞는다
    token2, path2, _ = _feed_photo(a)
    assert get_media(path2, token2).status_code == 200
    a.delete("/api/muse/token")
    assert get_media(path2, token2).status_code == 401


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
    path = media_path(feed(token).json()["items"][0]["media"][0]["url"])
    response = get_media(path, token)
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


@pytest.mark.parametrize("status", [models.QUEUED, models.GENERATING, models.DRAFT, models.FAILED])
def test_send_only_finished_posts(muse_env, status):
    a, _, _ = muse_env
    post = make_post(a, status=status)
    response = a.post(f"/api/posts/{post['id']}/muse", json={})
    assert response.status_code == 400
    assert a.get(f"/api/posts/{post['id']}/muse").json() == {"request": None}


def test_send_published_post_ok(muse_env):
    a, _, _ = muse_env
    post = make_post(a, status=models.PUBLISHED)
    assert send(a, post["id"])["status"] == "waiting"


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
            assert anonymous.get("/api/muse/feed", headers=bearer(token)).status_code == 200
        limited = anonymous.get("/api/muse/feed", headers=bearer(token))
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
        # 틀린 열쇠·헤더 없음은 공통 칸(위 열쇠와 따로 센다)
        for _ in range(muse.RATE_LIMIT):
            assert anonymous.get("/api/muse/feed", headers=bearer("y" * 43)).status_code == 401
        assert anonymous.get("/api/muse/feed").status_code == 429
        assert anonymous.get("/api/muse/media/p1.2.3").status_code == 429


def test_rate_limit_feed_and_media_counted_separately(muse_env):
    a, _, _ = muse_env
    token, path, _ = _feed_photo(a)  # 피드 1번
    with TestClient(app) as anonymous:
        # 미디어는 분당 300번까지, 피드 횟수에 깎이지 않는다
        for _ in range(muse.MEDIA_RATE_LIMIT):
            assert anonymous.get(path, headers=bearer(token)).status_code == 200
        assert anonymous.get(path, headers=bearer(token)).status_code == 429
        # 미디어가 한도에 닿아도 피드는 남은 29번을 그대로 쓴다
        for _ in range(muse.RATE_LIMIT - 1):
            assert anonymous.get("/api/muse/feed", headers=bearer(token)).status_code == 200
        assert anonymous.get("/api/muse/feed", headers=bearer(token)).status_code == 429


def test_rate_limit_feed_does_not_eat_media(muse_env):
    a, _, _ = muse_env
    token, path, _ = _feed_photo(a)  # 피드 1번
    with TestClient(app) as anonymous:
        for _ in range(muse.RATE_LIMIT - 1):
            assert anonymous.get("/api/muse/feed", headers=bearer(token)).status_code == 200
        assert anonymous.get("/api/muse/feed", headers=bearer(token)).status_code == 429
        assert anonymous.get(path, headers=bearer(token)).status_code == 200


# ---------------------------------------------------------------- 인증 예외

def test_only_two_public_paths(muse_env):
    with TestClient(app) as anonymous:
        for path in ("/api/muse/token", "/api/muse/requests/1/cancel", "/api/muse/feedx", "/api/muse/feed/",
                     "/api/muse/feed/abc", "/api/muse/mediax/p1", "/api/muse/media", "/api/muse/photo/p1.2.3",
                     "/api/posts/1/muse", "/api/muse"):
            response = anonymous.get(path)
            assert response.status_code == 401, path
            assert "www-authenticate" not in response.headers or path in ("/api/muse/feed",), path
        assert anonymous.post("/api/muse/token").status_code == 401
        assert anonymous.delete("/api/muse/token").status_code == 401
        assert anonymous.post("/api/muse/requests/1/resend").status_code == 401
        assert anonymous.post("/api/posts/1/muse", json={}).status_code == 401
        # 공개 경로 자체도 Bearer가 없으면 401
        assert anonymous.get("/api/muse/feed").status_code == 401
        assert anonymous.get("/api/muse/media/p1.2." + "a" * 64).status_code == 401
    assert muse.is_public_path("/api/muse/feed") and muse.is_public_path("/api/muse/media/p1.2.3")
    for path in ("/api/muse/feed/", "/api/muse/feedx", "/api/muse/feed/abc", "/api/muse/media", "/api/muse/token"):
        assert not muse.is_public_path(path), path


# ---------------------------------------------------------------- 로그 가리기

def test_redact_paths():
    sig = "a" * 64
    assert redact(f'"GET /api/muse/media/p12.1700000000.{sig} HTTP/1.1" 200') == \
        '"GET /api/muse/media/*** HTTP/1.1" 200'
    assert redact(f"GET /api/muse/media/v3.1.{sig}?x=1 HTTP/1.1") == "GET /api/muse/media/*** HTTP/1.1"
    assert redact("/api/muse/token") == "/api/muse/token"
    assert redact("/api/muse/feed") == "/api/muse/feed"


def test_access_log_record_is_masked():
    sig = "b" * 64
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:1", "GET", f"/api/muse/media/p1.2.{sig}", "1.1", 200), None)
    assert RedactFilter().filter(record) is True
    out = JsonFormatter().format(record)
    assert sig not in out and "/api/muse/media/***" in out
    # 필터 없이 형식기만 거쳐도 가린다
    record2 = logging.LogRecord("app", logging.INFO, __file__, 1, "path %s", (f"/api/muse/media/v1.2.{sig}",), None)
    assert sig not in JsonFormatter().format(record2)


def test_feed_and_media_logs_have_no_token_or_signature(muse_env):
    a, _, _ = muse_env
    token = make_token(a)
    post = make_post(a)
    send(a, post["id"])
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    keep = Keep()
    keep.setLevel(logging.DEBUG)
    loggers = [logging.getLogger(name) for name in ("", "app", "uvicorn", "uvicorn.access", "uvicorn.error",
                                                     "httpx", "fastapi")]
    for logger in loggers:  # 앱이 뜰 때 root 처리기를 바꾸므로 각 로거에 직접 붙인다
        logger.addHandler(keep)
    try:
        response = feed(token)
        assert response.status_code == 200
        path = media_path(response.json()["items"][0]["media"][0]["url"])
        assert get_media(path, token).status_code == 200
        assert feed("", headers=bearer("q" * 43)).status_code == 401
    finally:
        for logger in loggers:
            logger.removeHandler(keep)
    mine = [r for r in records if getattr(r, "stage", None) == "muse_feed"]
    assert mine and mine[-1].getMessage() == "muse feed 1 items"
    formatted = "\n".join(JsonFormatter().format(r) for r in records)
    signature = path.rsplit(".", 1)[1]
    for secret in (token, "q" * 43, signature, "Bearer"):
        assert secret not in formatted, secret
    assert json.loads(JsonFormatter().format(mine[-1]))["stage"] == "muse_feed"
