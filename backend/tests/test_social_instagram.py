"""인스타 연결(이슈 #262). 가짜 메타(tests/fake_meta.py)만 부른다. 올리기는 test_social_instagram_upload.py.

막는 것: 남의 연결·지난 연결·두 번 쓴 연결, 계정을 정할 수 없는 연결, 살아 있는 연결을 끊긴 것으로 보기, 비밀값 새기, 유튜브 연결이 바뀌기.
"""

import io
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import delete, select

from app import models
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.logging_config import JsonFormatter, RedactFilter
from app.social import logs, meta, meta_login, runner
from app.social import instagram as ig
from app.timeutil import now
from tests import fake_google as fg
from tests import fake_meta as fm
from tests import test_social_youtube as yt
from tests.test_accounts import accounts  # noqa: F401  (fixture: 관리자 alice, 사용자 bob)
from tests.test_social_youtube import PUBLIC
from tests.test_social_youtube import fake as youtube  # noqa: F401  (가짜 구글. 설정과 표도 여기서 비운다)

HOME = "/api/social/instagram"
VALUES = {"client_id": fm.APP_ID, "client_secret": fm.APP_SECRET, "config_id": fm.CONFIG_ID}
SECRETS = (fm.APP_SECRET, fm.CODE, fm.SHORT, fm.LONG, fm.PAGE)


@pytest.fixture
def fake(youtube, monkeypatch):  # noqa: F811
    server = fm.FakeMeta()
    monkeypatch.setattr(get_settings(), "meta_auth_url", server.base + "/dialog")
    monkeypatch.setattr(get_settings(), "meta_graph_base", server.base + "/")
    yield server
    server.close()
    assert server.unknown == []  # 연결에 필요한 것 말고는 부르지 않는다


@pytest.fixture
def people(accounts, fake):  # noqa: F811
    return accounts


def _app(client, **changes):
    response = client.put(HOME + "/app", json={**VALUES, **changes})
    assert response.status_code == 200, response.text


def _to_meta(client, fake) -> dict:
    response = client.post(HOME + "/connect")
    assert response.status_code == 200, response.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.json()["url"]).query).items()}
    fake.redirect_uri = query["redirect_uri"]
    return query


def _back(client, **query) -> str:
    response = client.get(HOME + "/callback", params=query, follow_redirects=False)
    assert response.status_code == 303 and response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    path, _, rest = response.headers["location"].partition("?instagram=")
    result, _, card = rest.partition("#")
    assert (path, card) == ("/account", "instagram")
    return result


def _connect(client, fake) -> str:
    return _back(client, state=_to_meta(client, fake)["state"], code=fm.CODE)


def _view(client) -> dict:
    response = client.get(HOME)
    assert response.status_code == 200, response.text
    return response.json()


def _rows(platform=models.SOCIAL_INSTAGRAM) -> list[models.SocialAccount]:
    with SessionLocal() as session:
        return list(session.scalars(select(models.SocialAccount).where(models.SocialAccount.platform == platform)))


def _set(**values) -> None:
    with SessionLocal() as session:
        for row in session.scalars(select(models.SocialAccount).where(models.SocialAccount.platform == models.SOCIAL_INSTAGRAM)):
            for key, value in values.items():
                setattr(row, key, value)
        session.commit()


def _next_day() -> None:
    _set(checked_at=now() - timedelta(days=2))
    runner.check_accounts()


@pytest.fixture
def linked(people, fake):
    alice, bob, _ = people
    _app(alice)
    assert _connect(alice, fake) == "connected"
    return alice, bob


# ---------- 연결 ----------

def test_from_nothing_to_connected(people, fake):
    alice, _, _ = people
    first = _view(alice)
    assert (first["state"], first["app_saved"], first["expires_at"]) == ("none", False, None) and "메타 앱 값" in first["problem"]
    assert first["redirect_uri"] == PUBLIC + "/api/social/instagram/callback"
    assert alice.post(HOME + "/connect").status_code == 409
    _app(alice)
    saved = _view(alice)
    assert (saved["client_id"], saved["config_id"], saved["problem"], saved["app_saved"]) == (fm.APP_ID, fm.CONFIG_ID, "", True)
    asked = _to_meta(alice, fake)
    assert set(asked) == {"client_id", "redirect_uri", "response_type", "config_id", "state"}
    assert (asked["client_id"], asked["config_id"], asked["response_type"]) == (fm.APP_ID, fm.CONFIG_ID, "code")
    assert asked["redirect_uri"] == first["redirect_uri"]
    assert _back(alice, state=asked["state"], code=fm.CODE) == "connected"
    view = _view(alice)
    assert (view["state"], view["channel_title"], view["expires_at"]) == ("connected", "@sseobom_reels", None) and view["checked_at"]
    (row,) = _rows()
    assert (row.channel_id, row.state_hash, row.verifier_enc) == (fm.IG_ID, "", "") and set(fm.SCOPES) == set(row.scopes.split())
    assert fake.calls["revoke"] == 0


def test_reconnect_asks_for_permission_again(linked, fake):
    """자료 접근 기한은 다시 허락을 받아야 늘어난다."""
    assert _to_meta(linked[0], fake)["auth_type"] == "reauthorize"


def test_state_wrong_reused_expired_or_other_user(people, fake):
    alice, bob, _ = people
    _app(alice)
    state = _to_meta(alice, fake)["state"]
    _to_meta(bob, fake)
    assert _back(bob, state=state, code=fm.CODE) == "expired"  # 다른 사람이 시작한 것
    assert _back(alice, state="wrong", code=fm.CODE) == "expired"
    assert _back(alice, code=fm.CODE) == "expired"
    old = state
    state = _to_meta(alice, fake)["state"]
    assert _back(alice, state=old, code=fm.CODE) == "expired"  # 새로 누르면 예전 것은 못 쓴다
    assert not fake.calls
    assert _back(alice, state=state, code=fm.CODE) == "connected"
    assert _back(alice, state=state, code=fm.CODE) == "expired"  # 한 번만
    state = _to_meta(alice, fake)["state"]
    _set(state_expires_at=now() - timedelta(seconds=1))
    assert _back(alice, state=state, code=fm.CODE) == "expired"
    assert fake.calls["exchange"] == 1 and _view(bob)["state"] == "none"


def test_state_is_not_shared_with_youtube(people, fake, youtube):  # noqa: F811
    """같은 사람이라도 유튜브를 연결하러 간 표시로 인스타를 연결할 수 없다(거꾸로도)."""
    alice, _, _ = people
    _app(alice)
    yt._app(alice)
    of_youtube, of_instagram = yt._to_google(alice, youtube)["state"], _to_meta(alice, fake)["state"]
    assert _back(alice, state=of_youtube, code=fm.CODE) == "expired"
    assert yt._back(alice, state=of_instagram, code=fg.CODE) == "expired"
    assert _back(alice, state=of_instagram, code=fm.CODE) == "connected"
    assert yt._back(alice, state=of_youtube, code=fg.CODE) == "connected"


@pytest.mark.parametrize("change, result", [
    ({"scopes": fm.SCOPES[:1] + fm.SCOPES[2:]}, "scope"),
    ({"pages": []}, "nopage"),
    ({"pages": [fm.page(1, ""), fm.page(2, "")]}, "nolink"),
    ({"pages": [fm.page(1), fm.page(2, "17841400000000002")]}, "many"),
])
def test_cannot_choose_an_account(people, fake, change, result):
    """처음이면 권한을 거둬 다음에 처음부터 고르게 하고, 쓰던 연결이 있으면 그대로 둔다."""
    alice, _, _ = people
    _app(alice)
    good = {key: getattr(fake, key) for key in change}
    for key, value in change.items():
        setattr(fake, key, value)
    assert _connect(alice, fake) == result and fake.calls["revoke"] == 1
    assert _view(alice)["state"] == "none" and _rows()[0].token_enc == ""
    for key, value in good.items():
        setattr(fake, key, value)
    assert _connect(alice, fake) == "connected"
    before = _rows()[0].token_enc
    for key, value in change.items():
        setattr(fake, key, value)
    assert _connect(alice, fake) == result and fake.calls["revoke"] == 1
    assert _view(alice)["state"] == "connected" and _rows()[0].token_enc == before


def test_other_pages_without_instagram_are_ignored(people, fake):
    alice, _, _ = people
    _app(alice)
    fake.pages = [fm.page(2, ""), fm.page(1), fm.page(3, "")]
    assert _connect(alice, fake) == "connected" and _rows()[0].channel_id == fm.IG_ID


def test_cancelled(people, fake):
    alice, _, _ = people
    _app(alice)
    assert _back(alice, state=_to_meta(alice, fake)["state"], error="access_denied") == "denied"
    assert _back(alice, state=_to_meta(alice, fake)["state"], error="server_error") == "failed"
    assert _back(alice, state=_to_meta(alice, fake)["state"]) == "failed"
    assert not fake.calls and _view(alice)["state"] == "none"


@pytest.mark.parametrize("where", ["exchange", "long", "debug", "page_list", "look"])
@pytest.mark.parametrize("fail, result", [(("drop",), "network"), ((503, 2), "network"), ((400, 4), "network"), ((400, 100), "failed")])
def test_meta_fails_while_connecting(people, fake, where, fail, result):
    alice, _, _ = people
    _app(alice)
    fake.fail = {where: fail}
    assert _connect(alice, fake) == result
    assert _view(alice)["state"] == "none" and _rows()[0].token_enc == ""
    fake.fail = {}
    assert _connect(alice, fake) == "connected"


def test_wrong_app_secret_is_told(people, fake):
    alice, _, _ = people
    _app(alice)
    fake.secret = "changedsecret0123456789"
    assert _connect(alice, fake) == "app"


def test_token_of_another_app_is_refused(people, fake, monkeypatch):
    alice, _, _ = people
    _app(alice)
    real = meta.read
    monkeypatch.setattr(meta, "read", lambda path, **more: {"data": {**real(path, **more)["data"], "app_id": "1"}}
                        if path == "debug_token" else real(path, **more))
    assert _connect(alice, fake) == "failed" and _view(alice)["state"] == "none"


def test_disconnected_while_connecting_is_not_saved(people, fake):
    alice, _, _ = people
    _app(alice)

    def gone():
        with SessionLocal() as session:
            session.execute(delete(models.SocialAccount).where(models.SocialAccount.platform == models.SOCIAL_INSTAGRAM))
            session.commit()

    fake.on_look = gone
    assert _connect(alice, fake) == "failed" and _rows() == []


# ---------- 누가 ----------

def test_only_admin_sees_and_changes_app_values(linked):
    alice, bob = linked
    assert bob.put(HOME + "/app", json=VALUES).status_code == 403
    mine = _view(bob)
    assert (mine["state"], mine["channel_title"], mine["client_id"], mine["config_id"], mine["redirect_uri"]) == ("none", "", "", "", "")
    assert mine["problem"] == "" and not mine["can_edit_app"]
    assert bob.delete(HOME).status_code == 200 and _view(alice)["state"] == "connected"


def test_ordinary_user_is_told_to_ask_the_admin(people):
    assert _view(people[1])["problem"] == "관리자가 메타 앱 값을 먼저 넣어야 해요"


def test_logged_out_is_refused(linked, fake):
    alice, _ = linked
    state = _to_meta(alice, fake)["state"]
    calls = dict(fake.calls)
    alice.cookies.clear()
    for method, path in (("GET", ""), ("POST", "/connect"), ("GET", f"/callback?state={state}&code={fm.CODE}"), ("DELETE", ""), ("PUT", "/app")):
        assert alice.request(method, HOME + path).status_code == 401, path
    assert dict(fake.calls) == calls and _rows()[0].status == "connected"


@pytest.mark.parametrize("bad, word", [
    ({"client_id": "abc"}, "앱 ID"), ({"client_id": ""}, "앱 ID"), ({"client_secret": "짧음"}, "앱 시크릿"),
    ({"client_secret": fm.APP_SECRET + " x"}, "앱 시크릿"), ({"config_id": "x"}, "구성 ID"), ({"config_id": fm.APP_ID}, "같은 값"),
    ({"client_id": {"a": fm.APP_SECRET}}, "앱 ID"),
])
def test_wrong_app_values_are_named(people, bad, word):
    response = people[0].put(HOME + "/app", json={**VALUES, **bad})
    assert response.status_code == 422 and word in response.json()["detail"] and fm.APP_SECRET not in response.text
    assert people[0].put(HOME + "/app", json=[fm.APP_SECRET]).status_code == 422


def test_new_app_needs_reconnect_but_new_configuration_does_not(linked, fake, youtube):  # noqa: F811
    alice, _ = linked
    yt._app(alice)
    yt._connect(alice, youtube)
    _app(alice, config_id="111222333444")
    assert _view(alice)["state"] == "connected"
    _app(alice, client_id="999888777666")
    assert _view(alice)["state"] == "lost" and alice.get("/api/social/youtube").json()["state"] == "connected"


@pytest.mark.parametrize("base", ["", "http://sseobom.example.com", "https://a@evil.example"])
def test_no_usable_public_address_blocks(people, monkeypatch, base):
    monkeypatch.setattr(get_settings(), "public_base_url", base)
    response = people[0].put(HOME + "/app", json=VALUES)
    assert response.status_code == 409 and "PUBLIC_BASE_URL" in response.json()["detail"]


def test_changed_session_secret_means_reconnect(fake, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "session_secret", "a" * 32)
    _app(client)
    assert _connect(client, fake) == "connected"
    monkeypatch.setattr(get_settings(), "session_secret", "b" * 32)
    view = _view(client)
    assert view["state"] == "lost" and "다시 넣어" in view["problem"]
    _app(client)
    assert _connect(client, fake) == "connected" and _view(client)["state"] == "connected"


# ---------- 하루 한 번 ----------

def test_daily_check_reads_name_and_last_day(linked, fake):
    alice, _ = linked
    until = datetime(2027, 3, 31, 12, tzinfo=timezone.utc)
    fake.until, fake.username = int(until.timestamp()), "new_name"
    before = dict(fake.calls)
    runner.check_accounts()
    assert dict(fake.calls) == before  # 오늘은 이미 봤다
    _next_day()
    view = _view(alice)
    assert (view["state"], view["channel_title"]) == ("connected", "@new_name")
    assert datetime.fromisoformat(view["expires_at"]) == until
    assert view["checked_at"] > (now() - timedelta(minutes=5)).isoformat()
    assert set(k for k, v in fake.calls.items() if v != before.get(k)) == {"debug", "look"}  # 읽기만
    fake.until = 0
    _next_day()
    assert _view(alice)["expires_at"] is None


def test_last_day_is_known_right_after_connecting(people, fake):
    alice, _, _ = people
    _app(alice)
    fake.until = int(datetime(2027, 3, 31, tzinfo=timezone.utc).timestamp())
    assert _connect(alice, fake) == "connected" and _view(alice)["expires_at"].startswith("2027-03-31")


@pytest.mark.parametrize("how", ["revoked", (400, 190, 460), (400, 10), (403, 200)])
def test_daily_check_finds_lost(linked, fake, how):
    alice, _ = linked
    fake.until = 1900000000
    if how == "revoked":
        fake.revoked = True
    else:
        fake.fail = {"look": how}
    _next_day()
    view, (row,) = _view(alice), _rows()
    assert (view["state"], view["channel_title"], view["expires_at"]) == ("lost", "@sseobom_reels", None) and row.token_enc == ""
    fake.fail = {}
    assert _connect(alice, fake) == "connected" and _view(alice)["state"] == "connected"


@pytest.mark.parametrize("where, how", [
    ("look", ("drop",)), ("debug", ("drop",)), ("look", (500, 2)), ("look", (400, 4)), ("look", (400, 100)), ("debug", (400, 100)), ("app", None)])
def test_daily_check_does_not_take_trouble_for_lost(linked, fake, where, how):
    """닿지 못함·바쁨·모르는 거절·앱 값이 틀림은 사용자의 연결이 끝났다는 뜻이 아니다."""
    alice, _ = linked
    before = _rows()[0].token_enc
    if where == "app":
        fake.secret = "changedsecret0123456789"  # 살피기 호출이 190으로 거절된다
    else:
        fake.fail = {where: how}
    _next_day()
    (row,) = _rows()
    assert _view(alice)["state"] == "connected" and row.token_enc == before


@pytest.mark.parametrize("result", ["lost", "fine"])
def test_check_does_not_touch_a_connection_made_meanwhile(linked, fake, result):
    alice, _ = linked
    new = {}

    def reconnect():
        fake.on_look = None
        with SessionLocal() as session:
            row = session.scalar(select(models.SocialAccount).where(models.SocialAccount.platform == models.SOCIAL_INSTAGRAM))
            new["enc"] = row.token_enc = ig.vault.seal(json.dumps({"token": fm.PAGE, "page": "1", "user": "2"}), f"token:{row.user_id}:instagram")
            row.channel_title = "@new"
            session.commit()

    fake.on_look = reconnect
    if result == "lost":
        fake.fail = {"look": (400, 190)}
    _next_day()
    (row,) = _rows()
    assert (row.status, row.token_enc, row.channel_title) == ("connected", new["enc"], "@new")


def test_daily_check_still_covers_youtube(linked, fake, youtube):  # noqa: F811
    alice, _ = linked
    yt._app(alice)
    yt._connect(alice, youtube)
    with SessionLocal() as session:
        for row in session.scalars(select(models.SocialAccount)):
            row.checked_at = now() - timedelta(days=2)
        session.commit()
    fake.revoked, youtube.channel = True, {"id": "UCmine", "title": "바뀐 채널"}
    runner.check_accounts()
    assert alice.get("/api/social/youtube").json()["channel_title"] == "바뀐 채널"
    assert alice.get("/api/social/youtube").json()["state"] == "connected" and _view(alice)["state"] == "lost"


# ---------- 끊기 ----------

def test_disconnect_revokes_and_erases(linked, fake, youtube):  # noqa: F811
    alice, _ = linked
    yt._app(alice)
    yt._connect(alice, youtube)
    gone = alice.delete(HOME).json()
    assert gone["revoked"] and gone["state"] == "none" and gone["app_saved"] and fake.revoked and _rows() == []
    assert alice.get("/api/social/youtube").json()["state"] == "connected" and not youtube.revoked


@pytest.mark.parametrize("how", ["drop", "refuse", "app"])
def test_disconnect_erases_even_if_meta_does_not_answer(linked, fake, how):
    alice, _ = linked
    if how == "drop":
        fake.fail = {"revoke": ("drop",)}
    elif how == "refuse":
        fake.revoke_works = False
    else:
        fake.secret = "changedsecret0123456789"
    gone = alice.delete(HOME).json()
    assert not gone["revoked"] and gone["state"] == "none" and _rows() == []


def test_busy_upload_blocks_changes(linked, people):
    """올리기(다음 배정)가 생겼을 때: 인스타에 올리는 중이면 끊거나 바꾸지 못한다. 유튜브에 올리는 중인 것은 상관없다."""
    alice, _ = linked
    sid = yt._episode(people[2][0])
    with SessionLocal() as session:
        session.add(models.ShortformUpload(shortform_id=sid, platform="youtube", status=models.UPLOAD_QUEUED))
        session.commit()
    assert alice.post(HOME + "/connect").status_code == 200
    with SessionLocal() as session:
        session.add(models.ShortformUpload(shortform_id=sid, platform="instagram", status=models.UPLOAD_QUEUED))
        session.commit()
    assert alice.delete(HOME).status_code == 409 and alice.post(HOME + "/connect").status_code == 409
    assert alice.put(HOME + "/app", json=VALUES).status_code == 409


# ---------- 비밀값 ----------

def test_secrets_never_leave(people, fake, monkeypatch):
    """처음부터 끝까지(실패·끊김 포함) 응답·로그·오류 추적·DB 어디에도 비밀값이 그대로 없다."""
    alice, _, _ = people
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [handler])
    monkeypatch.setattr(root, "level", logging.DEBUG)
    logs.install()
    seen, real = [], alice.request

    def request(*args, **kwargs):
        response = real(*args, **kwargs)
        seen.append(response.text + json.dumps(dict(response.headers)))
        return response

    monkeypatch.setattr(alice, "request", request)
    _app(alice)
    states = []
    for fail in ({"exchange": ("drop",)}, {"exchange": (400, 100, 36009)}, {"debug": (400, 190)}, {"look": (400, 190)}, {}):
        fake.fail = fail
        states.append(_to_meta(alice, fake)["state"])
        logging.getLogger("uvicorn.access").warning('%s - "%s %s HTTP/%s" %d', "1.2.3.4", "GET",
                                                    f"{HOME}/callback?code={fm.CODE}&state={states[-1]}", "1.1", 303)
        _back(alice, state=states[-1], code=fm.CODE)
    assert _view(alice)["state"] == "connected"
    app = meta_login.App(fm.APP_ID, fm.APP_SECRET, fm.CONFIG_ID)
    for base in (fake.base, "http://127.0.0.1:9"):
        monkeypatch.setattr(get_settings(), "meta_graph_base", base)
        fake.fail = {"exchange": (400, 100)}
        try:
            meta_login.link(app, fm.CODE, "r", False)
        except meta.MetaError:
            logging.getLogger("app").exception("시험 %r", app)
    with SessionLocal() as session:
        stored = " ".join(str(value) for model in (models.SocialApp, models.SocialAccount)
                          for row in session.scalars(select(model)) for value in vars(row).values())
    _next_day()
    alice.delete(HOME)
    text = out.getvalue()
    assert "callback?***" in text and "social connected" in text and "Traceback" in text and "check postponed" in text
    for secret in (*SECRETS, *states):
        assert secret not in text, secret
        assert secret not in stored, secret
    for secret in SECRETS:  # state는 페이스북으로 갈 주소에 실려 브라우저를 지나가는 값이라 응답에서는 뺀다
        assert not any(secret in one for one in seen), secret


def test_meta_addresses_are_masked_in_logs():
    text = f'GET "https://graph.facebook.com/debug_token?input_token={fm.PAGE}&x=1" client_secret={fm.APP_SECRET} access_token=a|b'
    assert logs.redact(text) == 'GET "https://graph.facebook.com/debug_token?input_token=***&x=1" client_secret=*** access_token=***'


def test_link_does_not_print_its_secret():
    link = meta_login.Link(fm.PAGE, fm.IG_ID, "@x", (), None)
    assert fm.PAGE not in repr(link) and fm.APP_SECRET not in repr(meta_login.App(fm.APP_ID, fm.APP_SECRET, fm.CONFIG_ID))


# ---------- 로그인 방식을 갈아 끼울 수 있게 ----------

def test_only_the_login_file_knows_the_login_way():
    """C(통합 로그인)로 바꿀 때 고칠 곳은 meta_login.py뿐이다: 다른 파일은 페이지·토큰 종류를 모른다."""
    folder = Path(ig.__file__).parent
    for name in ("instagram.py", "meta.py", "accounts.py", "api.py", "runner.py", "ig_runner.py", "reels.py", "uploads.py", "line.py"):
        code = (folder / name).read_text(encoding="utf-8")
        for word in ("me/accounts", "debug_token", "fb_exchange_token", "instagram_business_account", "config_id=", "pages_show_list"):
            assert word not in code, (name, word)


def test_real_addresses_are_meta(monkeypatch):
    for key in ("META_AUTH_URL", "META_GRAPH_BASE"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert settings.meta_auth_url == "https://www.facebook.com/v27.0/dialog/oauth"
    assert settings.meta_graph_base == "https://graph.facebook.com/v27.0"
