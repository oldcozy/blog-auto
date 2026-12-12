"""계정 두 개로 소유·조회·권한(403/404)을 확인한다(docs/tasks/accounts.md).

테스트 DB를 다른 테스트와 같이 쓰므로, 끝나면 만든 계정을 지우고 그 계정 데이터는 주인 없음으로 돌린다
(다음 테스트의 기본 사용자가 다시 가져간다).
"""

import io
import sys
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import auth, models, users
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app

PASSWORD_A = "alice-password-1"
PASSWORD_B = "bob-password-22"
AGENT = {"Authorization": "Bearer " + "t" * 40}


def _jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), "plum").save(buffer, "JPEG")
    return buffer.getvalue()


def _cleanup(restore: bool = False) -> None:
    """실제 계정과 그 계정 데이터를 지운다(다른 테스트에 남지 않게).

    restore=True면(명령으로 첫 관리자를 만들어 기존 데이터를 옮긴 경우) 먼저 기본 사용자에게 돌려준 뒤 지운다.
    """
    with SessionLocal() as session:
        ids = [user.id for user in session.scalars(users.real_users_query())]
        if ids and restore:
            local = users.find(session, users.LOCAL_USERNAME)
            if local is None:
                local = models.User(username=users.LOCAL_USERNAME, display_name=users.LOCAL_DISPLAY_NAME,
                                    password_hash="", is_admin=True, aside_profile="test-profile")
                session.add(local)
                session.flush()
            for user_id in ids:
                users.adopt(session, local.id, user_id)
        for model in models.OWNED_MODELS:
            if ids:
                for row in session.scalars(select(model).where(model.owner_id.in_(ids))):
                    session.delete(row)
        session.flush()
        if ids:
            session.query(models.User).filter(models.User.id.in_(ids)).delete()
        session.commit()
    auth.reset_failures()


def _make_user(session, username, display_name, password, is_admin=False, aside_profile=None):
    """기본 사용자 데이터를 옮기지 않도록 행을 직접 만든다(첫 관리자 이전은 따로 시험)."""
    user = models.User(username=username, display_name=display_name, password_hash=users.hash_password(password),
                       is_admin=is_admin, aside_profile=aside_profile)
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def accounts(monkeypatch):
    """관리자 alice(Aside 프로필 있음)와 일반 사용자 bob(프로필 없음), 각자 로그인한 TestClient."""
    settings = get_settings()
    monkeypatch.setattr(settings, "session_secret", "s" * 40)
    monkeypatch.setattr(settings, "session_cookie_secure", False)
    monkeypatch.setattr(settings, "trial_agent_token", "t" * 40)
    init_db()
    _cleanup()
    with SessionLocal() as session:
        alice = _make_user(session, "alice", "앨리스", PASSWORD_A, is_admin=True, aside_profile="profile-a")
        bob = _make_user(session, "bob", "밥", PASSWORD_B)
        ids = (alice.id, bob.id)
    with TestClient(app) as a, TestClient(app) as b:
        assert a.post("/api/login", json={"username": "alice", "password": PASSWORD_A}).status_code == 200
        assert b.post("/api/login", json={"username": "bob", "password": PASSWORD_B}).status_code == 200
        yield a, b, ids
    _cleanup()


def _post(client) -> dict:
    response = client.post("/api/posts", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))],
                           data={"store_name": "가게", "place": "구미"})
    assert response.status_code == 201, response.text
    post_id = response.json()["id"]
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.status, post.title, post.body = models.DRAFT, "제목", "## 소제목\n\n본문"
        session.commit()
    return client.get(f"/api/posts/{post_id}").json()


# ---------------------------------------------------------------- 로그인·세션

def test_session_shows_user_and_logout(accounts):
    a, b, (alice_id, bob_id) = accounts
    data = a.get("/api/session").json()
    assert data == {"authenticated": True, "locked": True, "setup_required": False,
                    "user": {"id": alice_id, "username": "alice", "display_name": "앨리스", "is_admin": True,
                             "has_aside_profile": True, "notify_email": ""}}
    assert b.get("/api/session").json()["user"]["has_aside_profile"] is False
    assert a.post("/api/logout").status_code == 200
    assert a.get("/api/posts").status_code == 401
    assert a.get("/api/session").json()["authenticated"] is False
    assert a.get("/health").status_code == 200


def test_login_failures_and_limit_per_username(accounts):
    a, b, _ = accounts
    with TestClient(app) as c:
        assert c.post("/api/login", json={"username": "alice", "password": "틀린 비밀번호"}).status_code == 401
        assert c.post("/api/login", json={"username": "nobody", "password": PASSWORD_A}).status_code == 401
        assert c.post("/api/login", json={"username": "_local", "password": ""}).status_code == 401
        assert not c.cookies.get(auth.COOKIE_NAME)
        for _ in range(auth.FAILURE_LIMIT - 1):
            c.post("/api/login", json={"username": "alice", "password": "x"})
        blocked = c.post("/api/login", json={"username": "alice", "password": PASSWORD_A})
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == "60"
        # 다른 아이디는 막히지 않는다
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B}).status_code == 200


def test_ip_failure_limit_without_tunnel(accounts):
    # 터널이 없으면 모든 요청이 같은 곳(프런트)에서 오므로 접속자 제한 = 예전의 전체 제한
    with TestClient(app) as c:
        for i in range(auth.IP_FAILURE_LIMIT):
            c.post("/api/login", json={"username": f"user{i % 10}x", "password": "x"})
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B}).status_code == 429


@pytest.fixture
def tunnel(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "trust_cf_connecting_ip", True)
    monkeypatch.setattr(settings, "public_base_url", "https://sseobom.example.com")


def _cf(ip: str, **extra) -> dict:
    return {"Cf-Connecting-Ip": ip, **extra}


def test_tunnel_limits_per_visitor(accounts, tunnel):
    with TestClient(app) as c:
        attacker, me = _cf("203.0.113.9"), _cf("198.51.100.7")
        for _ in range(auth.FAILURE_LIMIT):
            c.post("/api/login", json={"username": "alice", "password": "x"}, headers=attacker)
        assert c.post("/api/login", json={"username": "alice", "password": PASSWORD_A}, headers=attacker).status_code == 429
        # 다른 접속자(진짜 주인)는 같은 아이디로 막히지 않는다
        assert c.post("/api/login", json={"username": "alice", "password": PASSWORD_A}, headers=me).status_code == 200
        for i in range(auth.IP_FAILURE_LIMIT):
            c.post("/api/login", json={"username": f"guess{i}", "password": "x"}, headers=_cf("203.0.113.10"))
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B},
                      headers=_cf("203.0.113.10")).status_code == 429
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B}, headers=me).status_code == 200


def test_tunnel_global_limit(accounts, tunnel):
    with TestClient(app) as c:
        for i in range(auth.GLOBAL_FAILURE_LIMIT):
            c.post("/api/login", json={"username": "x", "password": "x"}, headers=_cf(f"10.9.{i // 200}.{i % 200}"))
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B},
                      headers=_cf("198.51.100.7")).status_code == 429


def test_cf_header_ignored_without_setting(accounts):
    with TestClient(app) as c:
        for i in range(auth.IP_FAILURE_LIMIT):
            c.post("/api/login", json={"username": f"g{i}", "password": "x"}, headers=_cf(f"203.0.113.{i}"))
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B},
                      headers=_cf("198.51.100.7")).status_code == 429


def test_me_password_check_is_limited(accounts):
    a, _, _ = accounts
    for _ in range(auth.FAILURE_LIMIT):
        assert a.patch("/api/me", json={"current_password": "x", "new_password": "새비밀번호12345"}).status_code == 403
    assert a.patch("/api/me", json={"current_password": PASSWORD_A,
                                    "new_password": "새비밀번호12345"}).status_code == 429


def test_tunnel_blocks_agent_paths_and_foreign_origin(accounts, tunnel):
    a, _, _ = accounts
    token = {"Authorization": "Bearer " + "t" * 40}
    # 노트북 안(헤더 없음)의 연결기는 그대로, 바깥에서는 경로가 없는 것처럼
    assert a.post("/api/trials/agent/heartbeat", headers=token).status_code != 404
    assert a.post("/api/trials/agent/heartbeat", headers={**token, **_cf("203.0.113.9")}).status_code == 404
    assert a.get("/api/reviews/agent/claim", headers=_cf("203.0.113.9")).status_code == 404
    me = _cf("198.51.100.7")
    assert a.get("/api/posts", headers=me).status_code == 200
    evil = {**me, "Origin": "https://evil.example.com"}
    assert a.post("/api/logout", headers=evil).status_code == 403
    assert a.post("/api/logout", headers={**me, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert a.get("/api/session", headers=me).json()["authenticated"] is True
    assert a.post("/api/logout", headers={**me, "Origin": "https://SSEOBOM.example.com"}).status_code == 200


def test_tunnel_origin_check_skips_only_muse_results(accounts, tunnel):
    a, _, _ = accounts
    foreign = {**_cf("198.51.100.7"), "Origin": "https://meta.ai"}
    # 뮤즈 결과 받기는 Bearer로만 지키므로 다른 Origin이어도 앱의 열쇠 검사(401)까지 간다
    assert a.post("/api/muse/results", headers=foreign).status_code == 401
    assert a.post("/api/muse/results", headers={**foreign, "Authorization": "Bearer x"}).status_code == 401
    # 비슷한 경로와 다른 변경 요청은 그대로 403
    assert a.post("/api/muse/results/", headers=foreign).status_code == 403
    assert a.post("/api/muse/resultsx", headers=foreign).status_code == 403
    assert a.post("/api/logout", headers=foreign).status_code == 403
    assert a.post("/api/muse/token", headers=foreign).status_code == 403


def test_password_change_and_disable_revoke_sessions(accounts):
    a, b, (_, bob_id) = accounts
    # 관리자가 bob 비밀번호 재설정 → bob의 기존 세션 무효
    assert a.patch(f"/api/users/{bob_id}", json={"password": "new-password-9"}).status_code == 200
    assert b.get("/api/posts").status_code == 401
    assert b.post("/api/login", json={"username": "bob", "password": "new-password-9"}).status_code == 200
    assert b.get("/api/posts").status_code == 200
    # 사용 중지 → 로그인도 세션도 막힘
    assert a.patch(f"/api/users/{bob_id}", json={"disabled": True}).status_code == 200
    assert b.get("/api/posts").status_code == 401
    assert b.post("/api/login", json={"username": "bob", "password": "new-password-9"}).status_code == 401


def test_tampered_and_expired_cookie(accounts, monkeypatch):
    a, _, _ = accounts
    token = a.cookies.get(auth.COOKIE_NAME)
    with TestClient(app) as c:
        c.cookies.set(auth.COOKIE_NAME, token[:-1] + ("0" if token[-1] != "0" else "1"))
        assert c.get("/api/posts").status_code == 401
        parts = token.split(".")
        c.cookies.clear()
        c.cookies.set(auth.COOKIE_NAME, ".".join(parts[:1] + ["999999"] + parts[2:]))  # 다른 사용자 id로 바꿔치기
        assert c.get("/api/posts").status_code == 401
    future = auth.time.time() + get_settings().session_days * 86400 + 1
    monkeypatch.setattr(auth.time, "time", lambda: future)
    assert a.get("/api/posts").status_code == 401


def test_me_changes_name_and_password(accounts):
    _, b, _ = accounts
    assert b.patch("/api/me", json={"display_name": "  밥  둘 "}).json()["display_name"] == "밥 둘"
    assert b.patch("/api/me", json={"new_password": "another-pass-1", "current_password": "틀림"}).status_code == 403
    assert b.patch("/api/me", json={"new_password": "", "current_password": PASSWORD_B}).status_code == 422
    changed = b.patch("/api/me", json={"new_password": "another-pass-1", "current_password": PASSWORD_B})
    assert changed.status_code == 200
    assert b.get("/api/posts").status_code == 200  # 이 기기는 새 쿠키로 유지
    with TestClient(app) as c:
        assert c.post("/api/login", json={"username": "bob", "password": PASSWORD_B}).status_code == 401
        assert c.post("/api/login", json={"username": "bob", "password": "another-pass-1"}).status_code == 200


def test_setup_required_when_no_users_and_password_set(monkeypatch):
    init_db()
    _cleanup()
    monkeypatch.setattr(get_settings(), "app_password", "옛 비밀번호")
    monkeypatch.setattr(get_settings(), "session_secret", "s" * 40)
    with TestClient(app) as c:
        assert c.get("/api/posts").status_code == 401
        assert c.get("/api/session").json() == {"authenticated": False, "locked": True, "setup_required": True,
                                                "user": None}
        # 예전 단일 비밀번호 로그인은 없앴다
        response = c.post("/api/login", json={"password": "옛 비밀번호"})
        assert response.status_code == 503 and "app.users create" in response.json()["detail"]


def test_agent_paths_skip_login_lock_but_need_token(monkeypatch):
    """잠금이 켜져 있어도 PC 실행기 경로(체험단·후기)는 로그인 쿠키 대신 실행기 토큰으로 들어온다(2026-11-17 후기 연결기가 401로 멈춘 일)."""
    from app.main import AGENT_PATHS

    init_db()
    _cleanup()
    monkeypatch.setattr(get_settings(), "app_password", "잠금")
    monkeypatch.setattr(get_settings(), "session_secret", "s" * 40)
    monkeypatch.setattr(get_settings(), "trial_agent_token", "t" * 40)
    with TestClient(app) as c:
        assert c.get("/api/posts").status_code == 401  # 일반 경로는 잠김
        for path in ("/api/trials/agent/heartbeat", "/api/reviews/agent/claim", "/api/reviews/agent/syncs/claim"):
            assert path.startswith(AGENT_PATHS)
            no_token = c.post(path, json={})
            assert no_token.status_code in (401, 403) and no_token.json().get("detail") != "로그인이 필요합니다", path
            with_token = c.post(path, headers={"Authorization": "Bearer " + "t" * 40}, json={"protocol_version": 2})
            assert with_token.json().get("detail") != "로그인이 필요합니다", path


def test_open_mode_uses_local_user():
    with TestClient(app) as c:
        data = c.get("/api/session").json()
        assert data["authenticated"] is True and data["locked"] is False and data["setup_required"] is False
        assert data["user"]["username"] == users.LOCAL_USERNAME
        assert c.post("/api/login", json={"username": "", "password": ""}).status_code == 200


# ---------------------------------------------------------------- 관리자 API

def test_admin_users_api(accounts):
    a, b, (alice_id, bob_id) = accounts
    listed = a.get("/api/users").json()
    assert [u["username"] for u in listed] == ["alice", "bob"]
    assert listed[0]["aside_profile"] == "profile-a" and listed[1]["aside_profile"] == ""
    assert set(listed[0]) == {"id", "username", "display_name", "is_admin", "has_aside_profile", "notify_email", "aside_profile",
                              "disabled", "created_at", "updated_at"}
    assert b.get("/api/users").status_code == 403
    assert b.post("/api/users", json={"username": "carol", "display_name": "캐럴", "password": "carol-pass-1"}).status_code == 403
    assert b.patch(f"/api/users/{alice_id}", json={"disabled": True}).status_code == 403
    assert a.post("/api/users", json={"username": "Bad Name", "display_name": "x", "password": "carol-pass-1"}).status_code == 422
    assert a.post("/api/users", json={"username": "bob", "display_name": "x", "password": "carol-pass-1"}).status_code == 409
    created = a.post("/api/users", json={"username": "carol", "display_name": "캐럴", "password": "carol-pass-1"})
    assert created.status_code == 201 and created.json()["is_admin"] is False
    assert a.patch(f"/api/users/{alice_id}", json={"is_admin": False}).status_code == 409
    assert a.patch(f"/api/users/{alice_id}", json={"disabled": True}).status_code == 409
    assert a.patch(f"/api/users/{bob_id}", json={"aside_profile": "bad profile!"}).status_code == 422
    patched = a.patch(f"/api/users/{bob_id}", json={"aside_profile": " profile-b ", "display_name": "밥밥"}).json()
    assert patched["aside_profile"] == "profile-b" and patched["has_aside_profile"] is True
    assert b.get("/api/session").json()["user"]["has_aside_profile"] is True
    assert a.patch(f"/api/users/{bob_id}", json={"aside_profile": ""}).json()["aside_profile"] == ""
    assert a.patch("/api/users/999999", json={"display_name": "x"}).status_code == 404
    # 관리자가 계정별 알림 메일을 정한다(빈 값이면 공용 주소)
    assert a.patch(f"/api/users/{bob_id}", json={"notify_email": "bob@example.com"}).json()["notify_email"] == "bob@example.com"
    assert a.patch(f"/api/users/{bob_id}", json={"notify_email": "bad"}).status_code == 422
    # 관리 화면에서 자기 비밀번호를 새로 정해도 이 기기는 로그인 유지(BACKLOG M1)
    assert a.patch(f"/api/users/{alice_id}", json={"password": "alice-new-pass-2"}).status_code == 200
    assert a.get("/api/session").json()["user"]["username"] == "alice"
    assert a.get("/api/users").status_code == 200


# ---------------------------------------------------------------- 글·사진·카드뉴스

def test_posts_are_split_and_others_are_read_only(accounts):
    a, b, (alice_id, _) = accounts
    post = _post(a)
    assert post["owner"] == {"id": alice_id, "display_name": "앨리스"} and post["can_edit"] is True
    assert [p["id"] for p in a.get("/api/posts").json()] == [post["id"]]
    assert b.get("/api/posts").json() == []
    assert b.get("/api/posts?scope=mine").json() == []
    # 다른 테스트가 남긴 기본 사용자(_local)의 글이 같은 테스트 DB에 있을 수 있어 이 테스트가 만든 글만 본다(BACKLOG M2)
    others = {p["id"]: p for p in b.get("/api/posts?scope=others").json()}
    assert post["id"] in others and all(p["can_edit"] is False for p in others.values())
    assert others[post["id"]]["owner"]["display_name"] == "앨리스"
    # 전체: 내 글과 다른 사람 글을 함께(남의 글은 can_edit False)
    mine_b = _post(b)
    all_b = {p["id"]: p["can_edit"] for p in b.get("/api/posts?scope=all").json()}
    assert all_b[post["id"]] is False and all_b[mine_b["id"]] is True
    assert [i for i, can_edit in all_b.items() if can_edit] == [mine_b["id"]]
    assert b.get("/api/posts?scope=everyone").status_code == 422
    assert b.delete(f"/api/posts/{mine_b['id']}").status_code == 204
    seen = b.get(f"/api/posts/{post['id']}").json()
    assert seen["can_edit"] is False and seen["body"] == post["body"]
    assert b.get(f"/api/posts/{post['id']}/versions").status_code == 200
    photo_id = post["photos"][0]["id"]
    assert b.get(f"/api/photos/{photo_id}").status_code == 200  # 사진 보기·저장은 허용
    pid = post["id"]
    for method, path, body in (
        ("patch", f"/api/posts/{pid}", {"title": "남의 글"}),
        ("post", f"/api/posts/{pid}/approve", None),
        ("post", f"/api/posts/{pid}/regenerate", None),
        ("post", f"/api/posts/{pid}/revise", {"instruction": "더 짧게"}),
        ("post", f"/api/posts/{pid}/undo", None),
        ("post", f"/api/posts/{pid}/cancel", None),
        ("post", f"/api/posts/{pid}/cover", {}),
        ("patch", f"/api/posts/{pid}/photos/{photo_id}", {"blur_faces": False}),
        ("delete", f"/api/posts/{pid}", None),
    ):
        kwargs = {"json": body} if body is not None else {}
        response = getattr(b, method)(path, **kwargs)
        assert response.status_code == 403, (path, response.status_code)
    assert a.get(f"/api/posts/{pid}").json()["title"] == "제목"
    assert a.post(f"/api/posts/{pid}/approve").status_code == 200
    # bob 글은 지웠으니 앨리스가 보는 '다른 사람 것'에 bob 글이 없다(기본 사용자 글은 다른 테스트가 남겼을 수 있음)
    assert mine_b["id"] not in [p["id"] for p in a.get("/api/posts?scope=others").json()]


def test_collections_only_take_own_posts_and_others_read_only(accounts):
    a, b, (alice_id, _) = accounts
    alice_post = _post(a)
    bob_post = _post(b)
    refused = b.post("/api/collections", json={"title": "섞기", "post_ids": [bob_post["id"], alice_post["id"]]})
    assert refused.status_code == 403
    created = a.post("/api/collections", json={"title": "구미", "post_ids": [alice_post["id"]]})
    assert created.status_code == 201, created.text
    collection = created.json()
    assert collection["owner"]["id"] == alice_id and collection["can_edit"] is True
    assert b.get("/api/collections").json() == []
    # 다른 테스트가 남긴 기본 사용자(_local)의 모음이 같은 테스트 DB에 있을 수 있어 이 테스트가 만든 것만 본다(BACKLOG M2)
    others = b.get("/api/collections?scope=others").json()
    assert collection["id"] in [c["id"] for c in others]
    assert all(c["can_edit"] is False and c["owner"]["id"] != bob_post["owner"]["id"] for c in others)
    assert collection["id"] in [c["id"] for c in b.get("/api/collections?scope=all").json()]
    assert b.get(f"/api/collections/{collection['id']}").json()["can_edit"] is False
    for method, path in (("patch", ""), ("post", "/regenerate"), ("post", "/cancel"), ("post", "/publish"),
                         ("post", "/render"), ("delete", "")):
        kwargs = {"json": {}} if method in ("patch", "post") else {}
        response = getattr(b, method)(f"/api/collections/{collection['id']}{path}", **kwargs)
        assert response.status_code == 403, (path, response.status_code)


def test_style_samples_references_and_brand_are_per_account(accounts):
    a, b, _ = accounts
    sample = a.post("/api/style-samples", json={"title": "내 글", "body": "가" * 150})
    assert sample.status_code == 201
    assert len(a.get("/api/style-samples").json()) == 1
    assert b.get("/api/style-samples").json() == []
    assert b.delete(f"/api/style-samples/{sample.json()['id']}").status_code == 404
    with SessionLocal() as session:
        alice_id = users.find(session, "alice").id
        ref = models.ReferenceStyle(owner_id=alice_id, url="https://blog.naver.com/x/1", title="참고", skeleton="뼈대")
        session.add(ref)
        session.commit()
        ref_id = ref.id
    assert [r["id"] for r in a.get("/api/references").json()] == [ref_id]
    assert b.get("/api/references").json() == []
    assert b.delete(f"/api/references/{ref_id}").status_code == 404
    brand = a.get("/api/insta/brand").json()
    assert a.put("/api/insta/brand", json={**brand, "handle": "@alice", "next_issue": 5}).status_code == 200
    assert b.get("/api/insta/brand").json()["handle"] == ""
    assert b.get("/api/insta/brand").json()["next_issue"] == 1


# ---------------------------------------------------------------- 체험단

def _trial(owner_id, event, status="new", options="사이즈 M"):
    with SessionLocal() as session:
        trial = models.Trial(owner_id=owner_id, source="musinsa", source_key=str(event), title=f"상품 {event}",
                             url=f"https://www.musinsa.com/preuser/events/{event}", options=options, status=status)
        session.add(trial)
        session.commit()
        return trial.id


def _online(client):
    assert client.post("/api/trials/agent/heartbeat", headers=AGENT, json={"protocol_version": 2}).status_code == 200


def _wipe_trials():
    with SessionLocal() as session:
        for model in (models.TrialExecution, models.TrialPick, models.Trial, models.TrialSettings,
                      models.TrialAgentConnection):
            session.query(model).delete()
        session.commit()


@pytest.fixture
def trial_accounts(accounts):
    _wipe_trials()
    yield accounts
    _wipe_trials()


def test_trials_are_fully_separate(trial_accounts):
    a, b, (alice_id, bob_id) = trial_accounts
    mine = _trial(alice_id, 1)
    _trial(bob_id, 1)  # 같은 체험단도 계정마다 따로 가질 수 있다
    assert [t["id"] for t in a.get("/api/trials").json()] == [mine]
    assert all(t["id"] != mine for t in b.get("/api/trials").json())
    assert b.patch(f"/api/trials/{mine}", json={"note": "x"}).status_code == 404
    assert b.post(f"/api/trials/{mine}/result", json={"ok": True}).status_code == 404
    assert b.delete(f"/api/trials/{mine}").status_code == 404
    assert a.put("/api/trials/settings", json={"delivery_request": "경비실", "option_criteria": "  M 사이즈, 블랙  "}).status_code == 200
    assert a.get("/api/trials/settings").json()["option_criteria"] == "M 사이즈, 블랙"
    assert a.put("/api/trials/settings", json={"apply_consent": True}).json()["option_criteria"] == "M 사이즈, 블랙"
    assert b.get("/api/trials/settings").json() == {"apply_consent": False, "delivery_request": "문 앞에 놔주세요",
                                                   "option_criteria": "", "exclude_criteria": "", "auto_check": True,
                                                   "auto_pick": True, "auto_pick_prompt": ""}
    assert b.post("/api/trials/clear").json()["deleted"] == 1
    assert a.get("/api/trials").json()[0]["id"] == mine


@pytest.mark.usefixtures("web_apply_on")
def test_execution_queue_profiles_and_last_result(trial_accounts):
    a, b, (alice_id, bob_id) = trial_accounts
    _online(a)
    alice_ids = [_trial(alice_id, 11), _trial(alice_id, 12)]
    bob_trial = _trial(bob_id, 21)
    body = {"ids": alice_ids, "request_id": uuid4().hex, "pilot_confirmed": True, "delay_min_seconds": 1, "delay_max_seconds": 1}
    # 남의 상품은 없는 것으로 본다
    assert a.post("/api/trials/executions", json={**body, "ids": [bob_trial], "request_id": uuid4().hex}).status_code == 404
    # bob은 Aside 프로필이 없어 시작할 수 없다
    no_profile = b.post("/api/trials/executions", json={**body, "ids": [bob_trial], "request_id": uuid4().hex})
    assert no_profile.status_code == 409 and "Aside 프로필" in no_profile.json()["detail"]
    assert b.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 409
    alice_job = a.post("/api/trials/executions", json=body).json()
    # 관리자가 bob 프로필을 연결하면 bob도 대기 작업 1개를 만들 수 있다
    assert a.patch(f"/api/users/{bob_id}", json={"aside_profile": "profile-b"}).status_code == 200
    bob_body = {**body, "ids": [bob_trial], "request_id": uuid4().hex}
    bob_job = b.post("/api/trials/executions", json=bob_body)
    assert bob_job.status_code == 201, bob_job.text
    assert b.post("/api/trials/executions", json={**bob_body, "request_id": uuid4().hex}).status_code == 409
    # 같은 요청 번호를 남이 쓰면 거절
    assert b.post("/api/trials/executions", json={**body, "request_id": alice_job["id"]}).status_code == 409
    assert b.get("/api/trials/executions").json()["queue_ahead"] == 1
    assert b.post(f"/api/trials/executions/{alice_job['id']}/cancel").status_code == 404
    # 먼저 만든 alice 작업부터, 주인 프로필과 함께
    claimed = a.post("/api/trials/agent/claim", headers=AGENT).json()
    assert claimed["execution"]["id"] == alice_job["id"] and claimed["aside_profile"] == "profile-a"
    assert a.post("/api/trials/agent/claim", headers=AGENT).json() == {"execution": None}  # Aside 한 대
    owner = {"claim_token": claimed["claim_token"]}
    job = alice_job["id"]
    item = a.post(f"/api/trials/agent/{job}/next", headers=AGENT, json=owner).json()["item"]
    detail = "옵션: 블랙/XXL · 동의: 개인정보 수집·이용 · 패널티: 수령 후 10일 내 후기 · Aside 세션 sess-77"
    reported = a.post(f"/api/trials/agent/{job}/report", headers=AGENT,
                      json={**owner, "trial_id": item["trial_id"], "status": "applied", "detail": detail, "evidence": "신청 완료"})
    assert reported.status_code == 200, reported.text
    trial = next(t for t in a.get("/api/trials?status=applied").json() if t["id"] == item["trial_id"])
    assert trial["last_result_status"] == "applied"
    assert trial["last_result_detail"] == "옵션: 블랙/XXL · 동의: 개인정보 수집·이용 · 패널티: 수령 후 10일 내 후기"
    assert trial["last_result_session"] == "sess-77" and trial["last_result_at"]
    item = a.post(f"/api/trials/agent/{job}/next", headers=AGENT, json=owner).json()["item"]
    a.post(f"/api/trials/agent/{job}/report", headers=AGENT,
           json={**owner, "trial_id": item["trial_id"], "status": "blocked", "detail": "로그인 필요 화면"})
    paused = next(t for t in a.get("/api/trials").json() if t["id"] == item["trial_id"])
    assert (paused["last_result_status"], paused["last_result_detail"], paused["last_result_session"]) == (
        "blocked", "로그인 필요 화면", "")
    assert a.post(f"/api/trials/executions/{job}/cancel").json()["status"] == "cancelled"
    # 그사이 bob 프로필이 해제되면 bob 작업은 실행하지 않고 닫힌다
    assert a.patch(f"/api/users/{bob_id}", json={"aside_profile": ""}).status_code == 200
    assert a.post("/api/trials/agent/claim", headers=AGENT).json() == {"execution": None}
    closed = b.get("/api/trials/executions").json()["execution"]
    assert closed["status"] == "preflight_failed" and "Aside 프로필" in closed["message"]
    assert all(i["status"] == "pending" for i in closed["items"])


@pytest.mark.usefixtures("web_apply_on")
def test_empty_option_allowed_only_with_criteria(trial_accounts):
    a, _, (alice_id, _) = trial_accounts
    _online(a)
    empty = _trial(alice_id, 31, options="")
    body = {"ids": [empty], "request_id": uuid4().hex, "pilot_confirmed": True}
    assert a.post("/api/trials/executions", json=body).status_code == 422
    a.put("/api/trials/settings", json={"option_criteria": "평소 M, 없으면 무난한 것"})
    created = a.post("/api/trials/executions", json={**body, "request_id": uuid4().hex})
    assert created.status_code == 201, created.text
    assert created.json()["option_criteria"] == "평소 M, 없으면 무난한 것"
    claimed = a.post("/api/trials/agent/claim", headers=AGENT).json()
    assert claimed["execution"]["option_criteria"] == "평소 M, 없으면 무난한 것"
    nxt = a.post(f"/api/trials/agent/{claimed['execution']['id']}/next", headers=AGENT,
                 json={"claim_token": claimed["claim_token"]}).json()
    assert nxt["item"]["option"] == "" and nxt["policy"]["option_criteria"] == "평소 M, 없으면 무난한 것"


def test_picks_are_per_account_with_own_excludes(trial_accounts):
    a, b, (alice_id, bob_id) = trial_accounts
    _online(a)
    _trial(alice_id, 501, status="applied")
    _trial(bob_id, 777, status="skipped")
    a.put("/api/trials/settings", json={"option_criteria": "블랙 우선"})
    created = a.post("/api/trials/picks", json={"prompt": "니트"})
    assert created.status_code == 201
    assert b.post(f"/api/trials/picks/{created.json()['id']}/cancel").status_code == 404
    assert b.get("/api/trials/picks/current").json()["pick"] is None
    claimed = a.post("/api/trials/agent/picks/claim", headers=AGENT).json()
    assert claimed["aside_profile"] == "profile-a"
    assert claimed["pick"]["exclude_event_ids"] == ["501"] and claimed["pick"]["option_criteria"] == "블랙 우선"
    result = a.post(f"/api/trials/agent/picks/{claimed['pick']['id']}/result", headers=AGENT, json={
        "claim_token": claimed["claim_token"],
        "candidates": [{"event_id": "777", "title": "bob이 뺀 상품", "option": "M"},
                       {"event_id": "501", "title": "이미 신청", "option": "M"}]})
    assert result.json()["pick"]["result"]["added"] == 1 and result.json()["pick"]["result"]["excluded"] == 1
    added = [t for t in a.get("/api/trials").json() if t["source_key"] == "777"]
    assert len(added) == 1  # bob의 '관심 없음'은 alice 고르기에 영향 없음
    assert not [t for t in b.get("/api/trials").json() if t["status"] == "new"]


def test_pick_without_owner_profile_is_failed_not_run(trial_accounts):
    a, b, (alice_id, bob_id) = trial_accounts
    _online(a)
    assert a.patch(f"/api/users/{bob_id}", json={"aside_profile": "profile-b"}).status_code == 200
    assert b.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    assert a.patch(f"/api/users/{bob_id}", json={"aside_profile": ""}).status_code == 200
    assert a.post("/api/trials/agent/picks/claim", headers=AGENT).json() == {"pick": None}
    pick = b.get("/api/trials/picks/current").json()["pick"]
    assert pick["status"] == "failed" and "Aside 프로필" in pick["message"]


# ---------------------------------------------------------------- 첫 관리자·기존 데이터 이전·명령

def test_first_admin_adopts_existing_data(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'adopt.db'}")
    init_db(engine)
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        session.add(models.Post(title="옛 글"))
        session.add(models.StyleSample(body="가" * 120))
        session.add(models.Trial(source="musinsa", source_key="1", url="https://www.musinsa.com/preuser/events/1"))
        session.add(models.TrialSettings(id=1, recent_prompts=["니트"]))
        session.add(models.InstaBrand(id=1, handle="@old"))
        session.add(models.TrialExecution(id="e" * 32, items=[], status="completed", created_at=now))
        session.commit()
        local = users.local_user(session)  # 잠금 해제 모드에서 쓰던 기본 사용자가 가져간다
        assert session.scalars(select(models.Post)).one().owner_id == local.id
        session.add(models.ReferenceStyle(url="https://blog.naver.com/a/1", title="참고", skeleton="뼈대"))
        session.commit()
        with pytest.raises(users.UserError):
            users.create_user(session, username="first", display_name="처음", password="first-pass-1")
        session.rollback()
        admin = users.create_user(session, username="first", display_name="처음", password="first-pass-1",
                                  is_admin=True)
        for model in models.OWNED_MODELS:
            owners = set(session.scalars(select(model.owner_id)))
            assert owners <= {admin.id}, model.__tablename__
        assert users.find(session, users.LOCAL_USERNAME) is None
        assert session.scalars(select(models.TrialSettings)).one().recent_prompts == ["니트"]
        second = users.create_user(session, username="second", display_name="둘", password="second-pass")
        assert not second.is_admin
        assert set(session.scalars(select(models.Post.owner_id))) == {admin.id}
    engine.dispose()


def test_password_hash_format_and_verify():
    stored = users.hash_password("비밀번호 1234")
    assert stored.startswith("scrypt$16384$8$1$") and "비밀번호" not in stored
    assert users.verify_password("비밀번호 1234", stored)
    assert not users.verify_password("비밀번호 123", stored)
    assert not users.verify_password("x", "") and not users.verify_password("x", "scrypt$bad")
    assert users.hash_password("same") != users.hash_password("same")


def test_cli_create_list_and_profile(monkeypatch, capsys):
    init_db()
    _cleanup()
    try:
        monkeypatch.setattr(sys, "stdin", io.StringIO("cli-password-1\n"))
        assert users.main(["create", "--username", "boss", "--display-name", "대장", "--admin", "--password-stdin"]) == 0
        out = capsys.readouterr().out
        assert "boss" in out and "cli-password-1" not in out and "기존 데이터" in out
        monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))  # 빈 비밀번호는 거절
        assert users.main(["create", "--username", "boss2", "--display-name", "둘", "--password-stdin"]) == 2
        assert users.main(["set-aside-profile", "--username", "boss", "--profile", "p-1"]) == 0
        assert users.main(["list"]) == 0
        listed = capsys.readouterr().out
        assert "boss" in listed and "p-1" in listed and "관리자" in listed
        monkeypatch.setattr(sys, "stdin", io.StringIO("cli-password-2\n"))
        assert users.main(["set-password", "--username", "boss", "--password-stdin"]) == 0
        with SessionLocal() as session:
            assert users.verify_password("cli-password-2", users.find(session, "boss").password_hash)
        assert users.main(["set-aside-profile", "--username", "nobody", "--profile", "p"]) == 2
    finally:
        _cleanup(restore=True)


def test_old_cookie_format_is_rejected(accounts):
    _, _, _ = accounts
    issued = int(datetime.now(timezone.utc).timestamp())
    with TestClient(app) as c:
        c.cookies.set(auth.COOKIE_NAME, f"{issued}.{issued + 1000}.{'a' * 32}.{'b' * 64}")
        assert c.get("/api/posts").status_code == 401
