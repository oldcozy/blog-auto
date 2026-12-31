"""숏폼을 유튜브에 공개로 올리기(이슈 #226). 가짜 구글(tests/fake_google.py)만 부른다.

막는 것: 잘못 올리기(승인 안 된 편·남의 편·확인 뒤 바뀜·한도), 두 번 올리기(두 번 누르기·응답 끊김·워커 재시작), 비밀값 새기.
"""

import io
import json
import logging
import threading
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import delete, select

from app import models, ops
from app.config import get_settings
from app.db import SessionLocal
from app.logging_config import JsonFormatter, RedactFilter
from app.shortform import description, jobs
from app.social import accounts as social_accounts
from app.social import google, logs, runner, uploads, vault
from app.timeutil import now
from tests import fake_google as fg
from tests.test_accounts import accounts  # noqa: F401  (fixture: 관리자 alice, 사용자 bob)

SIZE = 2500
PUBLIC = "https://sseobom.example.com"
SECRETS = (fg.CLIENT_SECRET, fg.REFRESH, fg.ACCESS, "secret-session-", fg.CODE)


def _wipe():
    with SessionLocal() as session:
        for model in (models.ShortformUpload, models.SocialAccount, models.SocialApp, models.ShortformAsset, models.Shortform):
            session.execute(delete(model))
        session.commit()


@pytest.fixture
def fake(monkeypatch, tmp_path):
    server = fg.FakeGoogle()
    settings = get_settings()
    for key, value in {"google_auth_url": server.base + "/auth", "google_token_url": server.base + "/token",
                       "google_revoke_url": server.base + "/revoke", "youtube_api_base": server.base,
                       "public_base_url": PUBLIC + "/", "upload_dir": str(tmp_path)}.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(runner, "CHUNK", 1000)
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    _wipe()
    yield server
    server.close()
    _wipe()


@pytest.fixture
def people(accounts, fake):  # noqa: F811
    return accounts


def _app(client):
    response = client.put("/api/social/youtube/app", json={"client_id": fg.CLIENT_ID, "client_secret": fg.CLIENT_SECRET})
    assert response.status_code == 200, response.text
    return response


def _to_google(client, fake) -> dict:
    """[유튜브 연결]을 누르고 구글 화면으로 간 것까지. 구글이 받은 값을 돌려준다."""
    response = client.post("/api/social/youtube/connect")
    assert response.status_code == 200, response.text
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.json()["url"]).query).items()}
    fake.challenge, fake.redirect_uri = query["code_challenge"], query["redirect_uri"]
    return query


def _back(client, **query) -> str:
    response = client.get("/api/social/youtube/callback", params=query, follow_redirects=False)
    assert response.status_code == 303 and response.headers["referrer-policy"] == "no-referrer"
    path, _, result = response.headers["location"].partition("?youtube=")
    assert path == "/account"
    return result


def _connect(client, fake) -> None:
    assert _back(client, state=_to_google(client, fake)["state"], code=fg.CODE) == "connected"


def _episode(owner_id: int, **fields) -> int:
    with SessionLocal() as session:
        sf = models.Shortform(owner_id=owner_id, status=models.SF_APPROVED, title="다리가 안 무너지는 이유", topic="다리",
                              final_approved_at=now(), video_seconds=42.0, scenes=[{"n": 1, "text": "다리 이야기"}])
        session.add(sf)
        session.flush()
        folder = jobs.shortform_dir(sf.id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "video.mp4").write_bytes(bytes(i % 251 for i in range(SIZE)))
        sf.video_path = f"shortforms/{sf.id}/video.mp4"
        for key, value in fields.items():
            setattr(sf, key, value)
        session.commit()
        return sf.id


@pytest.fixture
def ready(people, fake):
    """관리자 앨리스가 연결을 마쳤고 승인한 편이 하나 있다."""
    alice, bob, ids = people
    _app(alice)
    _connect(alice, fake)
    return alice, bob, ids, _episode(ids[0])


def _url(sid: int, action: str = "") -> str:
    return f"/api/shortforms/{sid}/uploads/youtube{action}"


def _view(client, sid) -> dict:
    response = client.get(_url(sid))
    assert response.status_code == 200, response.text
    return response.json()


def _save(client, sid, expect=200, **changes) -> dict:
    now_view = _view(client, sid)
    body = {key: changes.get(key, now_view[key]) for key in ("version", "title", "description", "hashtags", "synthetic")}
    response = client.put(_url(sid), json=body)
    assert response.status_code == expect, response.text
    return response.json()


def _press(client, sid) -> dict:
    """마지막 확인을 열고 [유튜브에 공개로 올리기]."""
    preview = client.get(_url(sid, "/preview"))
    assert preview.status_code == 200, preview.text
    response = client.post(_url(sid, "/start"), json={"seen": preview.json()["seen"]})
    assert response.status_code == 200, response.text
    return response.json()


def _row(sid) -> models.ShortformUpload:
    with SessionLocal() as session:
        return uploads.find(session, sid)


def _set(sid, **values) -> None:
    with SessionLocal() as session:
        row = uploads.find(session, sid)
        for key, value in values.items():
            setattr(row, key, value)
        session.commit()


def _run(sid, until=(models.UPLOAD_DONE, models.UPLOAD_FAILED, models.UPLOAD_UNKNOWN), limit=20) -> dict:
    """기다리는 시간 없이 끝날 때까지 줄을 돌린다."""
    for _ in range(limit):
        row = _row(sid)
        if row.status in until and (row.next_check_at is None or row.status != models.UPLOAD_DONE):
            return {"status": row.status, "error": row.error, "action": row.action, "visibility": row.visibility, "url": row.url}
        if row.next_check_at is not None:
            _set(sid, next_check_at=now() - timedelta(seconds=1))
        assert runner.tick(), row.status
    raise AssertionError(f"끝나지 않음: {_row(sid).status}")


# ---------- 처음부터 끝까지 ----------

def test_connect_edit_confirm_upload(people, fake):
    alice, _, ids = people
    first = alice.get("/api/social/youtube").json()
    assert first["state"] == "none" and not first["app_saved"] and first["problem"]
    assert first["redirect_uri"] == PUBLIC + "/api/social/youtube/callback"
    _app(alice)
    asked = _to_google(alice, fake)
    assert set(asked["scope"].split()) == set(google.SCOPES) and len(google.SCOPES) == 2
    assert asked["access_type"] == "offline" and asked["code_challenge_method"] == "S256"
    assert _back(alice, state=asked["state"], code=fg.CODE) == "connected"
    connected = alice.get("/api/social/youtube").json()
    assert (connected["state"], connected["channel_title"]) == ("connected", "우리 채널") and connected["checked_at"]

    sid = _episode(ids[0])
    view = _view(alice, sid)
    assert view["title"] == "다리가 안 무너지는 이유" and view["hashtags"].startswith("#") and view["synthetic"]
    assert "#" not in view["description"] and view["problems"] == [] and view["status"] == "draft"
    _save(alice, sid, title="  새 제목 ", description="새 설명", hashtags="다리 #상식, 다리")
    preview = alice.get(_url(sid, "/preview")).json()
    assert (preview["title"], preview["hashtags"], preview["channel_title"]) == ("새 제목", ["#다리", "#상식"], "우리 채널")
    assert not fake.calls["open"]
    assert _press(alice, sid)["status"] == "queued"
    assert _run(sid)["status"] == "done"
    (one,) = fake.sessions.values()
    assert one["data"] == bytes(i % 251 for i in range(SIZE)) and fake.calls["put"] == 3
    assert one["meta"] == {
        "snippet": {"title": "새 제목", "description": "새 설명\n\n#다리 #상식"},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True},
        "paidProductPlacementDetails": {"hasPaidProductPlacement": False}}
    assert set(one["part"].split(",")) == set(one["meta"])
    done = _view(alice, sid)
    assert done["url"] == f"https://www.youtube.com/shorts/{one['video']}" and done["uploaded_at"] and done["visibility"] == "public"
    assert not done["editable"] and _row(sid).session_enc == ""
    # 올린 편은 다시 올릴 수 없다
    assert alice.get(_url(sid, "/preview")).status_code == 409
    assert alice.post(_url(sid, "/start"), json={"seen": preview["seen"]}).status_code == 409
    assert not runner.tick() and len(fake.videos) == 1


def test_prefill_matches_the_copied_description(ready):
    alice, _, _, sid = ready
    view, copied = _view(alice, sid), alice.get(f"/api/shortforms/{sid}/description").json()["youtube"]
    assert uploads.full_text(view["description"], view["hashtags"]) == copied


# ---------- 누가, 무엇을 올릴 수 있나 ----------

@pytest.mark.parametrize("fields", [
    {"status": models.SF_FINAL_REVIEW, "final_approved_at": None},
    {"status": models.SF_RESEARCH_QUEUED},  # 완성한 편을 다시 조사하는 중(승인 시각은 남아 있다)
    {"final_approved_at": None},
    {"video_path": ""},
    {"video_path": "../secret.mp4"},
])
def test_only_finally_approved_episode(ready, fake, fields):
    alice, _, ids, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sid)
        for key, value in fields.items():
            setattr(sf, key, value)
        session.commit()
    assert _view(alice, sid)["blocked"]
    assert alice.get(_url(sid, "/preview")).status_code == 409
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409
    assert _row(sid) is None and not fake.calls["open"]


def test_other_persons_episode_and_app_values(ready, fake):
    alice, bob, _, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    body = {"version": 0, "title": "남", "description": "", "hashtags": "", "synthetic": True}
    assert bob.get(_url(sid)).status_code == 403
    assert bob.put(_url(sid), json=body).status_code == 403
    assert bob.get(_url(sid, "/preview")).status_code == 403
    assert bob.post(_url(sid, "/start"), json={"seen": seen}).status_code == 403
    assert bob.post(_url(sid, "/check")).status_code == 403
    assert bob.put("/api/social/youtube/app", json={"client_id": fg.CLIENT_ID, "client_secret": fg.CLIENT_SECRET}).status_code == 403
    mine = bob.get("/api/social/youtube").json()  # 밥에게는 앨리스의 연결이 보이지 않는다
    assert (mine["state"], mine["channel_title"], mine["client_id"], mine["redirect_uri"]) == ("none", "", "", "")
    assert bob.delete("/api/social/youtube").status_code == 200
    assert alice.get("/api/social/youtube").json()["state"] == "connected" and not fake.revoked


def test_own_episode_needs_own_connection(ready):
    _, bob, ids, _ = ready
    sid = _episode(ids[1])
    response = bob.get(_url(sid, "/preview"))
    assert response.status_code == 409 and "연결" in response.json()["detail"]


def test_logged_out_is_refused(ready):
    alice, _, _, sid = ready
    alice.cookies.clear()
    for method, path in (("GET", "/api/social/youtube"), ("POST", "/api/social/youtube/connect"), ("GET", _url(sid)),
                         ("GET", "/api/social/youtube/callback"), ("POST", _url(sid, "/start"))):
        assert alice.request(method, path).status_code == 401, path


# ---------- 글자 한도 ----------

def test_limits_block_but_text_is_kept(ready):
    alice, _, _, sid = ready
    saved = _save(alice, sid, title="가" * 103, description="나" * 5000, hashtags=" ".join(f"t{i}" for i in range(63)))
    assert saved["title"] == "가" * 103
    messages = {p["field"]: p["message"] for p in saved["problems"]}
    assert messages["title"] == "제목을 3자 줄여 주세요." and "3개 줄여" in messages["hashtags"]
    extra = uploads.length(uploads.full_text("나" * 5000, saved["hashtags"])) - 5000
    assert f"{extra}자 줄여" in messages["description"]
    assert alice.get(_url(sid, "/preview")).status_code == 409


def test_problem_rules():
    ok = uploads.problems("가" * 100, "나" * 4994, "태그")  # 빈 줄 2 + #태그 3 = 4999
    assert ok == []
    assert [p["field"] for p in uploads.problems(" ", "a > b", "")] == ["title", "description"]
    assert uploads.length("😀") == 2  # 화면(JS)의 글자 수와 같다
    assert uploads.tag_list("#a#b, c  #A") == ["#a", "#b", "#c"]
    assert uploads.tag_count("https://x.y/#z #하나 #둘") == 2


# ---------- 확인한 뒤 바뀜 ----------

def test_changed_after_confirm_needs_confirm_again(ready, fake):
    alice, _, _, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    _save(alice, sid, title="다른 탭에서 고침")
    refused = alice.post(_url(sid, "/start"), json={"seen": seen})
    assert refused.status_code == 409 and refused.json()["detail"] == uploads.CHANGED

    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    (jobs.shortform_dir(sid) / "video.mp4").write_bytes(b"new" * 100)
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409

    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    fake.channel = {"id": "UCother", "title": "다른 채널"}
    _connect(alice, fake)
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409
    assert _row(sid).status == "draft" and not fake.calls["open"]


def test_video_changed_while_waiting_is_not_uploaded(ready, fake):
    alice, _, _, sid = ready
    _press(alice, sid)
    (jobs.shortform_dir(sid) / "video.mp4").write_bytes(b"new" * 100)
    result = _run(sid)
    assert result["status"] == "failed" and runner.NOTHING in result["error"] and not fake.calls["open"]


def test_two_tabs_editing(ready):
    alice, _, _, sid = ready
    _save(alice, sid, title="첫 탭")
    assert _save(alice, sid, expect=409, version=0, title="둘째 탭")["detail"] == uploads.STALE
    assert _view(alice, sid)["title"] == "첫 탭"


# ---------- 두 번 올리지 않기 ----------

@pytest.mark.parametrize("edited", [False, True])
def test_pressing_twice_at_once_uploads_once(ready, fake, edited):
    alice, _, _, sid = ready
    if edited:
        _save(alice, sid, title="고친 제목")
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    barrier, codes = threading.Barrier(4), []

    def press():
        barrier.wait()
        codes.append(alice.post(_url(sid, "/start"), json={"seen": seen}).status_code)

    threads = [threading.Thread(target=press) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409, 409, 409]
    assert _run(sid)["status"] == "done" and len(fake.sessions) == len(fake.videos) == 1


def test_lost_answer_but_uploaded(ready, fake):
    """마지막 조각을 받고 응답만 끊겼다: 같은 주소에 물어 영상 번호를 받는다."""
    alice, _, _, sid = ready
    fake.put_script = ["ok", "ok", "drop_after"]
    _press(alice, sid)
    runner.tick()
    checking = _view(alice, sid)
    assert checking["status"] == "checking" and not checking["editable"]
    assert alice.get(_url(sid, "/preview")).status_code == 409  # 확인하는 동안 다시 올릴 수 없다
    assert _run(sid)["status"] == "done" and len(fake.videos) == 1 and fake.calls["open"] == 1


def test_lost_answer_not_uploaded_resumes_same_session(ready, fake):
    alice, _, _, sid = ready
    fake.put_script = ["ok", "drop_before", "half", "ok"]
    _press(alice, sid)
    assert _run(sid)["status"] == "done"
    assert fake.calls["open"] == 1 and len(fake.videos) == 1
    assert next(iter(fake.sessions.values()))["data"] == bytes(i % 251 for i in range(SIZE))


def _lost_last_answer(alice, fake, sid):
    """마지막 조각까지 보낸 뒤 응답이 끊겼고, 이어 올리기 주소도 만료됐다."""
    fake.put_script, fake.query_script = ["ok", "ok", "drop_after"], ["gone"] * 50
    _press(alice, sid)
    runner.tick()
    assert _row(sid).status == "checking" and _row(sid).final_sent


def test_session_expired_found_in_my_uploads(ready, fake):
    alice, _, _, sid = ready
    _lost_last_answer(alice, fake, sid)
    assert _run(sid)["status"] == "done" and fake.calls["list"] and len(fake.videos) == 1


@pytest.mark.parametrize("why", ["late", "title", "clock", "none"])
def test_not_in_my_uploads_is_not_proof(ready, fake, monkeypatch, why):
    """목록에서 못 찾았다고 "안 올라감"으로 정하지 않는다: 늦게 뜸·유튜브 쪽 제목이 조금 다름·서버 시계가 빠름·정말 없음."""
    alice, _, _, sid = ready
    if why == "clock":
        monkeypatch.setattr(uploads, "now", lambda: now() + timedelta(minutes=10))
    _lost_last_answer(alice, fake, sid)
    (video,) = fake.videos.values()
    if why == "late":
        fake.listed = False
    elif why == "title":
        video["title"] += "."
    elif why == "none":
        fake.videos.clear()
    _set(sid, next_check_at=now() - timedelta(seconds=1))
    runner.tick()
    assert _row(sid).status == "checking"  # 목록에 늦게 보일 수 있어 더 기다린다
    _set(sid, beat_at=now() - timedelta(minutes=31))
    result = _run(sid)
    assert result["status"] == "unknown" and runner.NOTHING not in result["error"]
    assert "내 영상 목록" in result["error"] and "직접 올려" in result["error"]
    assert alice.get(_url(sid, "/preview")).status_code == 409  # 앱에서 다시 올리는 길은 없다
    assert alice.post(_url(sid, "/start"), json={"seen": "x"}).status_code == 409
    if why == "late":  # 뒤늦게 뜨면 [다시 확인하기]가 찾는다
        fake.listed = True
        assert alice.post(_url(sid, "/check")).status_code == 200
        assert _run(sid)["status"] == "done"
    assert fake.calls["open"] == 1


def test_session_expired_and_cannot_tell(ready, fake):
    alice, _, _, sid = ready
    _lost_last_answer(alice, fake, sid)
    fake.list_down = True
    _set(sid, next_check_at=now() - timedelta(seconds=1))
    runner.tick()
    assert _row(sid).status == "checking"
    _set(sid, checking_since=now() - timedelta(hours=3))
    result = _run(sid)
    assert result["status"] == "unknown" and "유튜브에서" in result["error"] and runner.NOTHING not in result["error"]
    assert alice.get(_url(sid, "/preview")).status_code == 409  # 모르면 다시 올리지 않는다
    assert not runner.tick()
    fake.list_down = False  # [다시 확인하기]는 읽기만 한다
    assert alice.post(_url(sid, "/check")).json()["status"] == "checking"
    assert _run(sid)["status"] == "done" and fake.calls["open"] == 1


def test_similar_video_in_list_is_not_guessed(ready, fake):
    alice, _, _, sid = ready
    _lost_last_answer(alice, fake, sid)
    fake.videos.clear()
    fake.add_video("다리가 안 무너지는 이유", "다른 설명")
    assert _run(sid)["status"] == "unknown"


def test_session_expired_before_last_piece_is_surely_not_uploaded(ready, fake):
    alice, _, _, sid = ready
    fake.put_script, fake.query_script = ["ok", "drop_before"], ["gone"]
    _press(alice, sid)
    result = _run(sid)
    assert result["status"] == "failed" and runner.NOTHING in result["error"] and not fake.calls["list"]


def test_strange_refusal_while_checking_is_not_trusted(ready, fake):
    alice, _, _, sid = ready
    fake.put_script, fake.query_script = ["ok", "ok", "drop_after"], [(400, "badRequest")]
    _press(alice, sid)
    assert _run(sid)["status"] == "done"  # 거절 응답이 와도 목록에서 찾았다


@pytest.mark.parametrize("reason", ["badRequest", "accessNotConfigured"])
def test_strange_refusal_of_last_piece_is_not_trusted(ready, fake, reason):
    """유튜브가 다 받고도 모르는 거절로 답했다: 실패로 정하지 않고 같은 주소에 묻는다."""
    alice, _, _, sid = ready
    fake.put_script = ["ok", "ok", ("after", 400, reason)]
    _press(alice, sid)
    runner.tick()
    assert _row(sid).status == "checking"
    assert _run(sid)["status"] == "done" and len(fake.videos) == 1


@pytest.mark.parametrize("reason", ["accessNotConfigured", "uploadLimitExceeded"])
def test_refused_question_is_not_proof(ready, fake, reason):
    """확인하려고 물었는데 거절당한 것은 영상이 없다는 뜻이 아니다."""
    alice, _, _, sid = ready
    fake.listed = False
    fake.put_script, fake.query_script = ["ok", "ok", "drop_after"], [(403, reason)] * 20
    _press(alice, sid)
    runner.tick()
    _set(sid, beat_at=now() - timedelta(minutes=31))
    assert _run(sid)["status"] == "unknown"


def test_last_piece_sent_is_never_forgotten(ready, fake, monkeypatch):
    """마지막 조각을 보낸 적이 있으면, 이어 보내다 중간 조각에서 끊기고 주소가 만료돼도 실패로 정하지 않는다."""
    alice, _, _, sid = ready
    fake.put_script, fake.query_script = ["ok", "ok", "drop_before", "drop_before"], ["ok", "gone"]
    _press(alice, sid)
    runner.tick()
    assert _row(sid).final_sent
    monkeypatch.setattr(runner, "CHUNK", 100)  # 이어 보낼 때는 마지막이 아닌 조각부터
    _set(sid, next_check_at=now() - timedelta(seconds=1))
    runner.tick()
    assert fake.calls["put"] == 4 and _row(sid).status == "checking"
    _set(sid, beat_at=now() - timedelta(minutes=31))
    assert _run(sid)["status"] == "unknown"


# ---------- 누른 뒤 승인·영상·채널이 바뀜(워커 쪽 확인) ----------

REOPENED = {"status": models.SF_RESEARCH_QUEUED}  # 완성한 편을 다시 조사하는 중(승인 시각은 남아 있다)
REMADE = {"final_approved_at": "again"}  # 누른 뒤 새로 만들어 다시 승인(_change가 지금 시각을 넣는다)


def _change(sid, fields) -> None:
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sid)
        for key, value in fields.items():
            setattr(sf, key, now() if value == "again" else value)
        session.commit()


@pytest.mark.parametrize("fields", [REOPENED, REMADE])
def test_worker_checks_approval_before_starting(ready, fake, fields):
    alice, _, _, sid = ready
    _press(alice, sid)
    _change(sid, fields)
    result = _run(sid)
    assert result["status"] == "failed" and runner.NOTHING in result["error"] and not fake.calls["open"]


@pytest.mark.parametrize("fields", [REOPENED, REMADE])
def test_reopened_episode_is_not_resumed(ready, fake, fields):
    """올리다 끊긴 사이 승인이 풀렸다: 이어 보내지 않는다. 마지막 조각 전이라 바로 실패로 끝난다."""
    alice, _, _, sid = ready
    fake.put_script = ["ok", "drop_before"]
    _press(alice, sid)
    runner.tick()
    _change(sid, fields)
    result = _run(sid)
    assert result["status"] == "failed" and runner.NOTHING in result["error"]
    assert not fake.videos and fake.calls["put"] == 2


def test_reopened_after_last_piece_waits_for_a_settled_answer(ready, fake):
    """마지막 조각을 보냈는데 "덜 받음"이라고 한다: 끊긴 조각이 뒤늦게 닿을 수 있어, 조금 뒤에도 그런지 보고 끝낸다."""
    alice, _, _, sid = ready
    fake.put_script = ["ok", "ok", "drop_before"]
    _press(alice, sid)
    runner.tick()
    _change(sid, REOPENED)
    _set(sid, next_check_at=now() - timedelta(seconds=1))
    runner.tick()
    assert _row(sid).status == "checking" and fake.calls["put"] == 3
    _set(sid, beat_at=now() - timedelta(minutes=11))
    assert _run(sid)["status"] == "failed" and not fake.videos and fake.calls["put"] == 3


def test_reopened_after_everything_arrived_is_done(ready, fake):
    alice, _, _, sid = ready
    fake.put_script = ["ok", "ok", "drop_after"]
    _press(alice, sid)
    runner.tick()
    _change(sid, REOPENED)
    assert _run(sid)["status"] == "done"  # 이미 공개된 것은 있는 그대로 알린다


def test_reopened_while_sending_stops_before_the_next_piece(ready, fake):
    alice, _, _, sid = ready
    fake.on_put = lambda: _change(sid, REOPENED)
    _press(alice, sid)
    assert _run(sid)["status"] == "failed" and fake.calls["put"] == 1 and not fake.videos


@pytest.mark.parametrize("sent, end", [(None, "failed"), ("drop_before", "failed"), ("drop_after", "unknown")])
def test_worker_checks_the_channel(ready, fake, sent, end):
    """구글 화면을 열어 둔 채 누르고 다른 채널로 연결했다: 그 채널에는 올리지도, 이어 보내지도 않는다."""
    alice, _, _, sid = ready
    state = _to_google(alice, fake)["state"]
    if sent:
        fake.put_script = ["ok", sent] if sent == "drop_before" else ["ok", "ok", sent]
    _press(alice, sid)
    if sent:
        runner.tick()
    puts = fake.calls["put"]
    fake.channel = {"id": "UCother", "title": "다른 채널"}
    assert _back(alice, state=state, code=fg.CODE) == "connected"
    result = _run(sid)
    assert (result["status"], result["action"]) == (end, "reconnect")
    assert fake.calls["open"] == (1 if sent else 0) and fake.calls["put"] == puts
    assert alice.get("/api/social/youtube").json()["state"] == "connected"  # 새로 한 연결은 그대로


# ---------- 워커가 꺼졌다 켜짐 ----------

@pytest.mark.parametrize("at", [1, 3])
def test_worker_dies_while_sending(ready, fake, monkeypatch, at):
    """조각을 보내다(첫·마지막) 워커가 죽는다. 다시 켜지면 같은 주소에 묻고 이어 간다."""
    alice, _, _, sid = ready
    real, sent = google.send, []

    class Killed(BaseException):
        pass

    def send(*args):
        got = real(*args)
        sent.append(got)
        if len(sent) == at:
            raise Killed
        return got

    monkeypatch.setattr(google, "send", send)
    _press(alice, sid)
    with pytest.raises(Killed):
        runner.tick()
    assert _row(sid).status == "uploading"
    assert _run(sid)["status"] == "done"
    assert fake.calls["open"] == 1 and len(fake.videos) == 1


def test_worker_dies_before_sending_does_not_start_again_by_itself(ready, fake, monkeypatch):
    alice, _, _, sid = ready
    _press(alice, sid)
    with monkeypatch.context() as patch:
        patch.setattr(google, "open_session", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            runner.tick()
    result = _run(sid)
    assert result["status"] == "failed" and runner.NOTHING in result["error"] and not fake.calls["open"]


def test_old_press_is_not_uploaded_later(ready, fake):
    """워커가 오래 꺼져 있었으면, 켜진 뒤 뜻밖의 때에 공개하지 않는다."""
    alice, _, _, sid = ready
    _press(alice, sid)
    _set(sid, queued_at=now() - timedelta(hours=1))
    assert _run(sid)["status"] == "failed" and not fake.calls["open"]
    _press(alice, sid)
    fake.put_script = ["ok", "drop_before"]
    runner.tick()
    _set(sid, queued_at=now() - timedelta(hours=3))
    assert _run(sid)["status"] == "failed" and not fake.videos


def test_runner_starts_nothing_without_a_press(ready, fake):
    alice, _, _, sid = ready
    _save(alice, sid, title="고치기만 함")
    assert not runner.tick()
    runner.check_accounts()
    assert not fake.calls["open"]


# ---------- 유튜브가 거절하거나 잠금 ----------

def test_daily_limit(ready, fake):
    alice, _, _, sid = ready
    fake.start_error = (403, "quotaExceeded")
    _press(alice, sid)
    result = _run(sid)
    assert result["status"] == "failed" and "내일" in result["error"] and runner.NOTHING in result["error"]
    fake.start_error = None
    _press(alice, sid)
    fake.put_script = ["ok", "ok", (400, "uploadLimitExceeded")]
    assert "채널" in _run(sid)["error"] and not fake.videos


def test_connection_lost_before_upload(ready, fake):
    alice, _, _, sid = ready
    _press(alice, sid)
    fake.revoked = True
    result = _run(sid)
    assert (result["status"], result["action"]) == ("failed", "reconnect") and runner.NOTHING in result["error"]
    assert alice.get("/api/social/youtube").json()["state"] == "lost"
    with SessionLocal() as session:
        assert session.scalar(select(models.SocialAccount.token_enc)) == ""
    assert alice.get(_url(sid, "/preview")).status_code == 409
    _connect(alice, fake)
    _press(alice, sid)
    assert _run(sid)["status"] == "done"


def test_connection_lost_after_last_piece_is_unknown(ready, fake):
    alice, _, _, sid = ready
    fake.put_script = ["ok", "ok", "drop_after"]
    _press(alice, sid)
    runner.tick()
    fake.revoked = True
    result = _run(sid)
    assert (result["status"], result["action"]) == ("unknown", "reconnect") and runner.NOTHING not in result["error"]
    fake.channel = {"id": "UCother", "title": "다른 채널"}
    _connect(alice, fake)
    assert alice.post(_url(sid, "/check")).status_code == 409  # 다른 채널의 목록으로는 알 수 없다
    fake.channel = {"id": "UCmine", "title": "우리 채널"}
    _connect(alice, fake)
    assert alice.post(_url(sid, "/check")).status_code == 200
    assert _run(sid)["status"] == "done" and len(fake.videos) == 1


def _unknown_with_a_piece_missing(alice, fake, sid):
    """마지막 조각이 가다 끊기고 연결도 풀려 "모름"으로 끝났다. 다시 연결했고, 유튜브는 아직 덜 받은 채다(이어 보내면 공개된다)."""
    fake.put_script = ["ok", "ok", "drop_before"]
    _press(alice, sid)
    runner.tick()
    fake.revoked = True
    assert _run(sid)["status"] == "unknown" and fake.calls["put"] == 3 and not fake.videos
    _connect(alice, fake)


def _look(alice, sid) -> None:
    response = alice.post(_url(sid, "/check"))
    assert response.status_code == 200 and response.json()["status"] == "checking" and response.json()["action"] == ""


def test_look_again_never_sends_the_rest(ready, fake):
    """[다시 확인하기]는 읽기만 한다: 유튜브가 덜 받았다고 해도 이어 보내지 않고, 앱에서 다시 올리는 길도 열지 않는다."""
    alice, _, _, sid = ready
    _unknown_with_a_piece_missing(alice, fake, sid)
    _look(alice, sid)
    runner.tick()
    assert _row(sid).status == "checking"  # 끊긴 조각이 뒤늦게 닿을 수 있어 조금 더 본다
    _set(sid, beat_at=now() - timedelta(minutes=11))
    for _ in range(2):  # 몇 번을 눌러도 같다
        result = _run(sid)
        assert result["status"] == "unknown" and runner.NOTHING not in result["error"]
        assert "끝까지 받지 못했다" in result["error"] and "내 영상 목록" in result["error"] and "직접 올려" in result["error"]
        assert alice.get(_url(sid, "/preview")).status_code == 409
        assert alice.post(_url(sid, "/start"), json={"seen": "x"}).status_code == 409
        _look(alice, sid)
    assert fake.calls["put"] == 3 and fake.calls["open"] == 1 and not fake.videos


def test_look_again_finds_what_the_user_uploaded(ready, fake):
    """그사이 유튜브 앱에서 직접 올렸다: 그 영상을 찾아 "올라감"으로 끝내고, 두 번째 영상은 생기지 않는다."""
    alice, _, _, sid = ready
    _unknown_with_a_piece_missing(alice, fake, sid)
    sent = next(iter(fake.sessions.values()))["meta"]["snippet"]
    mine = fake.add_video(sent["title"], sent["description"])
    _look(alice, sid)
    result = _run(sid)
    assert result["status"] == "done" and result["url"].endswith(mine)
    assert list(fake.videos) == [mine] and fake.calls["put"] == 3


def test_look_again_sees_a_piece_that_arrived_late(ready, fake):
    alice, _, _, sid = ready
    _unknown_with_a_piece_missing(alice, fake, sid)
    _look(alice, sid)
    runner.tick()
    one = next(iter(fake.sessions.values()))
    one["video"] = fake.add_video(one["meta"]["snippet"]["title"], one["meta"]["snippet"]["description"])
    assert _run(sid)["status"] == "done" and len(fake.videos) == 1 and fake.calls["put"] == 3


@pytest.mark.parametrize("answer", ["ok", "gone", "down", (400, "badRequest"), (403, "uploadLimitExceeded"), (401, "authError"), (503, "backendError")])
@pytest.mark.parametrize("change", [{}, REOPENED, REMADE])
def test_nothing_is_sent_after_unknown(ready, fake, answer, change):
    """모름이 된 뒤에는 유튜브가 무엇이라 답하든, 편이 어떻게 바뀌었든 보내지 않고 실패(다시 올리기 가능)로도 가지 않는다."""
    alice, _, _, sid = ready
    _unknown_with_a_piece_missing(alice, fake, sid)
    _change(sid, change)
    fake.query_script = [answer] * 50
    _look(alice, sid)
    runner.tick()
    _set(sid, beat_at=now() - timedelta(minutes=31), checking_since=now() - timedelta(hours=3))
    assert _run(sid)["status"] == "unknown"
    assert fake.calls["put"] == 3 and fake.calls["open"] == 1 and not fake.videos


def test_wrong_secret_is_told_apart_from_lost_connection(ready, fake):
    alice, _, _, sid = ready
    fake.secret = "changed"
    _press(alice, sid)
    result = _run(sid)
    assert result["status"] == "failed" and "Client secret" in result["error"]
    assert alice.get("/api/social/youtube").json()["state"] == "connected"


@pytest.mark.parametrize("privacy, upload_status, shown", [
    ("private", "processed", "private"), ("unlisted", "processed", "unlisted"), ("public", "rejected", "rejected")])
def test_locked_private_is_reported(ready, fake, privacy, upload_status, shown):
    """올릴 때 public이라 답했어도, 실제로 읽은 상태가 공개가 아니면 그대로 알린다."""
    alice, _, _, sid = ready
    fake.privacy, fake.upload_status = privacy, upload_status
    _press(alice, sid)
    runner.tick()
    first = _view(alice, sid)
    assert first["status"] == "done" and first["visibility"] == "" and first["verifying"]
    assert _run(sid)["visibility"] == shown


# ---------- 연결 ----------

def test_state_wrong_reused_expired_or_other_user(people, fake):
    alice, bob, _ = people
    _app(alice)
    state = _to_google(alice, fake)["state"]
    _to_google(bob, fake)
    assert _back(bob, state=state, code=fg.CODE) == "expired"  # 다른 사람이 시작한 것
    assert _back(alice, state="wrong", code=fg.CODE) == "expired"
    assert _back(alice, code=fg.CODE) == "expired"
    assert fake.calls["token"] == 0
    state = _to_google(alice, fake)["state"]
    assert _back(alice, state=state, code=fg.CODE) == "connected"
    assert _back(alice, state=state, code=fg.CODE) == "expired"  # 한 번만
    state = _to_google(alice, fake)["state"]
    with SessionLocal() as session:
        for row in session.scalars(select(models.SocialAccount)):
            row.state_expires_at = now() - timedelta(seconds=1)
        session.commit()
    assert _back(alice, state=state, code=fg.CODE) == "expired"
    assert bob.get("/api/social/youtube").json()["state"] == "none"


def test_connect_refusals_do_not_save(people, fake):
    alice, _, _ = people
    _app(alice)
    assert _back(alice, state=_to_google(alice, fake)["state"], error="access_denied") == "denied"
    fake.scopes = fg.SCOPES.split()[0]
    assert _back(alice, state=_to_google(alice, fake)["state"], code=fg.CODE) == "scope" and fake.calls["revoke"] == 1
    fake.scopes, fake.channel = fg.SCOPES, None
    assert _back(alice, state=_to_google(alice, fake)["state"], code=fg.CODE) == "nochannel"
    assert alice.get("/api/social/youtube").json()["state"] == "none"


def test_failed_reconnect_keeps_the_old_connection(ready, fake):
    alice, _, _, sid = ready
    fake.scopes = fg.SCOPES.split()[0]
    assert _back(alice, state=_to_google(alice, fake)["state"], code=fg.CODE) == "scope"
    fake.scopes, channel, fake.channel = fg.SCOPES, fake.channel, None
    assert _back(alice, state=_to_google(alice, fake)["state"], code=fg.CODE) == "nochannel"
    fake.channel = channel
    assert fake.calls["revoke"] == 0 and alice.get("/api/social/youtube").json()["state"] == "connected"
    _press(alice, sid)
    assert _run(sid)["status"] == "done"


def test_disconnect_erases_unknown_session_and_check_still_works(ready, fake):
    alice, _, _, sid = ready
    _lost_last_answer(alice, fake, sid)
    fake.list_down = True
    _set(sid, checking_since=now() - timedelta(hours=3))
    assert _run(sid)["status"] == "unknown" and _row(sid).session_enc
    assert alice.delete("/api/social/youtube").json()["revoked"] and _row(sid).session_enc == ""
    fake.list_down = False
    _connect(alice, fake)
    assert alice.post(_url(sid, "/check")).status_code == 200
    assert _run(sid)["status"] == "done" and fake.calls["open"] == 1


def test_redirect_uri_ignores_request_headers(people, fake):
    alice, _, _ = people
    _app(alice)
    url = alice.post("/api/social/youtube/connect", headers={"Host": "evil.example", "X-Forwarded-Host": "evil.example"}).json()["url"]
    assert parse_qs(urlsplit(url).query)["redirect_uri"] == [PUBLIC + "/api/social/youtube/callback"]


@pytest.mark.parametrize("base", ["", "http://sseobom.example.com", "https://a@evil.example", "javascript:x"])
def test_no_usable_public_address_blocks(people, monkeypatch, base):
    monkeypatch.setattr(get_settings(), "public_base_url", base)
    response = people[0].put("/api/social/youtube/app", json={"client_id": fg.CLIENT_ID, "client_secret": fg.CLIENT_SECRET})
    assert response.status_code == 409 and "PUBLIC_BASE_URL" in response.json()["detail"]


def test_disconnect_revokes_and_erases(ready, fake):
    alice, _, _, sid = ready
    _press(alice, sid)
    assert alice.delete("/api/social/youtube").status_code == 409  # 올리는 중
    _run(sid)
    gone = alice.delete("/api/social/youtube").json()
    assert gone["revoked"] and gone["state"] == "none" and fake.calls["revoke"] == 1
    with SessionLocal() as session:
        assert session.scalar(select(models.SocialAccount)) is None


def test_daily_check_updates_time_and_finds_lost(ready, fake):
    alice, _, _, _ = ready
    old = now() - timedelta(days=2)

    def age():
        with SessionLocal() as session:
            session.scalar(select(models.SocialAccount)).checked_at = old
            session.commit()

    age()
    fake.channel = {"id": "UCmine", "title": "바뀐 이름"}
    runner.check_accounts()
    view = alice.get("/api/social/youtube").json()
    assert view["channel_title"] == "바뀐 이름" and view["checked_at"] > old.isoformat()
    age()
    fake.revoked = True
    runner.check_accounts()
    assert alice.get("/api/social/youtube").json()["state"] == "lost"


# ---------- 비밀값 ----------

def test_secret_box(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "session_secret", "a" * 32)
    sealed = vault.seal("비밀", "account:1")
    assert "비밀" not in sealed and vault.unseal(sealed, "account:1") == "비밀" and sealed != vault.seal("비밀", "account:1")
    for purpose, value in (("account:2", sealed), ("account:1", "v1.@@"), ("account:1", "비밀"), ("account:1", sealed[:-6] + "AAAA==")):
        with pytest.raises(vault.Locked):
            vault.unseal(value, purpose)
    monkeypatch.setattr(settings, "session_secret", "b" * 32)
    with pytest.raises(vault.Locked):
        vault.unseal(sealed, "account:1")
    monkeypatch.setattr(settings, "session_secret", "short")
    assert not vault.ready()
    with pytest.raises(vault.Locked):
        vault.seal("비밀", "account:1")


def test_short_secret_blocks_connecting(fake, client, monkeypatch):
    """잠금 해제(개발) 모드: SESSION_SECRET이 없으면 까닭을 말하고 막는다."""
    monkeypatch.setattr(get_settings(), "session_secret", "")
    assert "SESSION_SECRET" in client.get("/api/social/youtube").json()["problem"]
    response = client.put("/api/social/youtube/app", json={"client_id": fg.CLIENT_ID, "client_secret": fg.CLIENT_SECRET})
    assert response.status_code == 409 and "SESSION_SECRET" in response.json()["detail"]
    assert client.post("/api/social/youtube/connect").status_code == 409


def test_changed_session_secret_means_reconnect(fake, client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "session_secret", "a" * 32)
    _app(client)
    _connect(client, fake)
    with SessionLocal() as session:
        sid = _episode(session.scalar(select(models.SocialAccount.user_id)))
    _press(client, sid)
    monkeypatch.setattr(settings, "session_secret", "b" * 32)
    view = client.get("/api/social/youtube").json()
    assert view["state"] == "lost" and "다시 넣어" in view["problem"]
    assert _run(sid)["status"] == "failed" and client.get(_url(sid, "/preview")).status_code == 409
    _app(client)
    _connect(client, fake)
    assert client.get("/api/social/youtube").json()["state"] == "connected"


def test_secrets_never_leave(people, fake, monkeypatch):
    """처음부터 끝까지(실패·끊김 포함) 응답·로그·오류 추적·DB 어디에도 비밀값이 그대로 없다."""
    alice, _, ids = people
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [handler])
    monkeypatch.setattr(root, "level", logging.DEBUG)
    logs.install()
    seen: list[str] = []
    real = alice.request

    def request(*args, **kwargs):
        response = real(*args, **kwargs)
        seen.append(response.text + json.dumps(dict(response.headers)))
        return response

    monkeypatch.setattr(alice, "request", request)
    for bad in ({"client_id": "x", "client_secret": fg.CLIENT_SECRET}, {"client_id": fg.CLIENT_ID, "client_secret": fg.CLIENT_SECRET + " x"},
                [fg.CLIENT_SECRET], {"client_id": {"a": fg.CLIENT_SECRET}}):
        assert alice.put("/api/social/youtube/app", json=bad).status_code == 422
    _app(alice)
    asked = _to_google(alice, fake)
    logging.getLogger("uvicorn.access").warning('%s - "%s %s HTTP/%s" %d', "1.2.3.4", "GET",
                                                f"/api/social/youtube/callback?state={asked['state']}&code={fg.CODE}", "1.1", 303)
    assert _back(alice, state=asked["state"], code=fg.CODE) == "connected"
    sid = _episode(ids[0])
    fake.put_script = ["ok", "drop_before", (400, "weird")]
    _press(alice, sid)
    assert _run(sid)["status"] == "failed"
    fake.put_script = ["ok", "ok", "drop_after"]
    fake.query_script = ["down", "gone"]
    _press(alice, sid)
    runner.tick()
    with SessionLocal() as session:
        stored = " ".join(str(value) for model in (models.SocialApp, models.SocialAccount, models.ShortformUpload)
                          for row in session.scalars(select(model)) for value in vars(row).values())
    assert _row(sid).session_enc.startswith("v1.")
    assert _run(sid)["status"] == "done"
    _view(alice, sid)
    alice.get("/api/social/youtube")
    try:
        google.exchange(fg.CLIENT_ID, fg.CLIENT_SECRET, "bad", "v", "r")
    except google.GoogleError:
        logging.getLogger("app").exception("시험")
    alice.delete("/api/social/youtube")
    monkeypatch.setattr(get_settings(), "google_token_url", "http://127.0.0.1:9/token")
    try:
        google.access_token(fg.CLIENT_ID, fg.CLIENT_SECRET, fg.REFRESH)
    except google.Unreachable:
        logging.getLogger("app").exception("시험")
    text = out.getvalue()
    assert "callback?***" in text and "upload done" in text and "Traceback" in text
    for secret in (*SECRETS, asked["state"]):
        assert secret not in text, secret
        assert secret not in stored, secret
    for secret in SECRETS:  # state는 구글로 갈 주소에 실려 브라우저를 지나가는 값이라 응답에서는 뺀다
        assert not any(secret in one for one in seen), secret


def test_session_address_must_be_google(monkeypatch):
    monkeypatch.setattr(get_settings(), "youtube_api_base", "https://www.googleapis.com")
    assert google._our_google("https://www.googleapis.com/upload/x") and google._our_google("https://youtube.googleapis.com/upload/x")
    for bad in ("http://www.googleapis.com/x", "https://evil.example/x", "https://googleapis.com.evil.example/x", ""):
        assert not google._our_google(bad)


# ---------- 다른 기능과 맞물리는 곳 ----------

def test_deploy_waits_only_while_sending(ready, fake):
    alice, _, _, sid = ready

    def busy() -> int:
        with SessionLocal() as session:
            return ops.busy_jobs(session)["유튜브 올리기"]

    during = []
    fake.on_put = lambda: during.append(busy())
    _press(alice, sid)
    assert busy() == 0
    fake.put_script = ["ok", "ok", "drop_after"]
    runner.tick()
    assert during == [1, 1, 1]
    assert _row(sid).status == "checking" and busy() == 0
    _set(sid, status=models.UPLOAD_UPLOADING, beat_at=now() - timedelta(minutes=6))  # 도중에 죽은 것
    assert busy() == 0


def test_delete_episode(ready, fake):
    alice, _, _, sid = ready
    _press(alice, sid)
    assert alice.delete(f"/api/shortforms/{sid}").status_code == 409
    _run(sid)
    assert alice.delete(f"/api/shortforms/{sid}").status_code == 204 and _row(sid) is None


def test_upload_runs_beside_the_worker_line(ready, fake):
    """워커 안의 따로 도는 줄: 시작하면 누른 것을 올리고, 멈추라면 멈춘다."""
    alice, _, _, sid = ready
    _press(alice, sid)
    line = runner.UploadRunner(poll_seconds=0.01).start()
    try:
        for _ in range(300):
            if _row(sid).status == models.UPLOAD_DONE:
                break
            threading.Event().wait(0.02)
    finally:
        line.stop()
    assert _row(sid).status == models.UPLOAD_DONE and not line._thread.is_alive()


def test_new_client_id_needs_reconnect(ready):
    alice, _, _, _ = ready
    alice.put("/api/social/youtube/app", json={"client_id": "other-app-99.apps.googleusercontent.com", "client_secret": "GOCSPX-other-secret"})
    assert alice.get("/api/social/youtube").json()["state"] == "lost"


def test_parts_fit_the_limit():
    sf = models.Shortform(title="<제목> " + "가" * 200, topic="t", scenes=[{"n": 1, "text": "나 > 다"}], options={})
    parts = description.youtube_parts(sf)
    assert not uploads.problems(parts["title"], parts["description"], parts["hashtags"])
    assert social_accounts.PLATFORM == "youtube"


def _new_tags(sid: int, words: list[str]) -> None:
    """대본을 다시 써서 해시태그가 바뀐 것처럼."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sid)
        sf.research = {**(sf.research or {}), "story": {"tags": words}}
        session.commit()


def test_new_hashtags_leave_saved_text_alone_and_ask_to_confirm_again(ready, fake):
    """#259: 저장한 적 없는 편만 새 해시태그로 보인다. 마지막 확인 뒤에 바뀌면 다시 확인하게 한다."""
    alice, _, _, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    _new_tags(sid, ["다리", "건축", "교량", "토목"])
    assert _view(alice, sid)["hashtags"] == "#다리 #건축 #교량 #토목"
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409 and not fake.calls["open"]

    _save(alice, sid, hashtags="#내가고친말")
    _new_tags(sid, ["새말", "다른말", "또다른말", "마지막말"])
    assert _view(alice, sid)["hashtags"] == "#내가고친말" and _row(sid).hashtags == "#내가고친말"


def test_new_hashtags_never_reach_an_uploaded_episode(ready, fake):
    """#259 [메인]: 이미 올라간 편은 앱의 올린 기록도 유튜브의 글도 그대로다."""
    alice, _, _, sid = ready
    _press(alice, sid)
    assert _run(sid)["status"] == "done"
    saved, puts = _row(sid).hashtags, fake.calls["put"]
    (one,) = fake.sessions.values()
    sent = dict(one["meta"]["snippet"])
    _new_tags(sid, ["새말", "다른말", "또다른말", "마지막말"])
    runner.tick()
    assert _row(sid).hashtags == saved and _view(alice, sid)["hashtags"] == saved
    assert one["meta"]["snippet"] == sent and fake.calls["put"] == puts and len(fake.videos) == 1
