"""숏폼을 인스타 릴스로 공개로 올리기(이슈 #266). 가짜 메타(tests/fake_meta.py)만 부른다.

막는 것: 두 번 올리기(게시의 답을 잃음·꺼짐·늦은 답·다시 누르기), 잘못 올리기(승인 풀림·바뀐 영상·다른 계정), 올라간 것을 없다고 하기,
유튜브 막기, 비밀값 새기. 가장 중요한 값은 `fake.calls["publish"]`(게시를 부른 수)와 `len(fake.media)`(공개된 수)다.
"""

import io
import json
import logging
import re
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app import models
from app.config import get_settings
from app.db import SessionLocal
from app.logging_config import JsonFormatter, RedactFilter
from app.shortform import jobs
from app.social import ig_runner, logs, meta, reels, runner, uploads, vault
from app.timeutil import now
from tests import fake_google as fg
from tests import fake_meta as fm
from tests import test_social_instagram as ig
from tests import test_social_youtube as yt
from tests.test_accounts import accounts  # noqa: F401
from tests.test_social_instagram import fake, linked, people  # noqa: F401
from tests.test_social_youtube import SIZE, _episode
from tests.test_social_youtube import fake as youtube  # noqa: F401

IG = models.SOCIAL_INSTAGRAM
ENDS = (models.UPLOAD_DONE, models.UPLOAD_FAILED, models.UPLOAD_UNKNOWN)
SECRETS = (*ig.SECRETS, "1780000000")  # 컨테이너 번호도 밖으로 나가지 않는다


@pytest.fixture
def ready(linked, people):  # noqa: F811
    """앨리스가 인스타를 연결했고 승인한 편이 하나 있다."""
    alice, bob, ids = people
    return alice, bob, ids, _episode(ids[0])


def _url(sid: int, action: str = "") -> str:
    return f"/api/shortforms/{sid}/uploads/instagram{action}"


def _view(client, sid) -> dict:
    response = client.get(_url(sid))
    assert response.status_code == 200, response.text
    return response.json()


def _save(client, sid, expect=200, **changes) -> dict:
    seen = _view(client, sid)
    body = {key: changes.get(key, seen[key]) for key in ("version", "title", "description", "hashtags", "synthetic")}
    response = client.put(_url(sid), json=body)
    assert response.status_code == expect, response.text
    return response.json()


def _press(client, sid) -> dict:
    preview = client.get(_url(sid, "/preview"))
    assert preview.status_code == 200, preview.text
    response = client.post(_url(sid, "/start"), json={"seen": preview.json()["seen"]})
    assert response.status_code == 200, response.text
    return response.json()


def _row(sid) -> models.ShortformUpload:
    with SessionLocal() as session:
        return uploads.find(session, sid, IG)


def _set(sid, **values) -> None:
    with SessionLocal() as session:
        row = uploads.find(session, sid, IG)
        for key, value in values.items():
            setattr(row, key, value)
        session.commit()


def _episode_set(sid, **values) -> None:
    with SessionLocal() as session:
        for key, value in values.items():
            setattr(session.get(models.Shortform, sid), key, value)
        session.commit()


def _step(sid) -> str:
    """기다리는 시간을 건너뛰고 한 걸음."""
    if _row(sid).next_check_at is not None:
        _set(sid, next_check_at=now() - timedelta(seconds=1))
    assert runner.tick(), _row(sid).status
    return _row(sid).status


def _until(sid, *status, limit=40) -> models.ShortformUpload:
    for _ in range(limit):
        if _row(sid).status in status:
            return _row(sid)
        _step(sid)
    raise AssertionError(f"끝나지 않음: {_row(sid).status}")


def _run(sid) -> models.ShortformUpload:
    """끝날 때까지. 올라갔으면 주소를 읽는 것까지."""
    row = _until(sid, *ENDS)
    while row.status == models.UPLOAD_DONE and row.next_check_at is not None:
        _step(sid)
        row = _row(sid)
    return row


def _age(sid, **delta) -> None:
    """게시를 부른 때와 확인을 시작한 때를 앞으로 당긴다."""
    row = _row(sid)
    _set(sid, **{key: getattr(row, key) - timedelta(**delta) for key in ("beat_at", "checking_since") if getattr(row, key)})


def _same(sid, status, fake, publish, media=None):  # noqa: F811
    """걸음을 더 돌려도 새로 부르지 않는다."""
    before = fake.calls["create"]
    for _ in range(4):
        if _row(sid).next_check_at is not None:
            _set(sid, next_check_at=now() - timedelta(seconds=1))
        runner.tick()
    assert _row(sid).status == status
    assert (fake.calls["publish"], len(fake.media), fake.calls["create"]) == (publish, publish if media is None else media, before)


# ---------- 처음부터 끝까지 ----------

def test_edit_confirm_upload(ready, fake):  # noqa: F811
    alice, _, ids, sid = ready
    first = _view(alice, sid)
    assert first["status"] == "draft" and first["synthetic"] and first["problems"] == [] and first["title"] == ""
    assert first["limits"] == {"description": 2200, "hashtags": 30} and first["connection"]["state"] == "connected"
    copied = alice.get(f"/api/shortforms/{sid}/description").json()["instagram"]
    assert uploads.full_text(first["description"], first["hashtags"]) == copied
    _save(alice, sid, title="버려질 제목", description=" 새 설명 @친구 ", hashtags="다리 #상식, 다리")
    preview = alice.get(_url(sid, "/preview")).json()
    assert (preview["title"], preview["description"], preview["hashtags"]) == ("", "새 설명 @친구", ["#다리", "#상식"])
    assert (preview["channel_title"], preview["synthetic"], preview["video_seconds"]) == ("@sseobom_reels", True, 42.0)
    assert not fake.calls["create"]
    assert _press(alice, sid)["status"] == "queued"
    assert not fake.calls["create"]
    assert _step(sid) == "processing"
    seen = _view(alice, sid)
    assert (seen["status"], seen["progress"], seen["editable"]) == ("processing", 1.0, False) and not fake.calls["publish"]
    row = _run(sid)
    (one,) = fake.containers.values()
    # 확인 화면에서 본 그대로이고, share_to_feed는 없다
    assert one["data"] == {"media_type": "REELS", "upload_type": "resumable", "caption": "새 설명 @친구\n\n#다리 #상식", "is_ai_generated": True}
    assert one["file"] == bytes(i % 251 for i in range(SIZE))
    assert {k: fake.calls[k] for k in ("create", "send", "publish", "read")} == {"create": 1, "send": 1, "publish": 1, "read": 1}
    done = _view(alice, sid)
    assert (done["status"], done["url"], done["visibility"]) == ("done", "https://www.instagram.com/reel/C1abc/", "public_ai")
    assert done["first"] and done["uploaded_at"] and not done["editable"] and (row.session_enc, row.remote_id) == ("", one["media"])
    # 올린 편은 다시 올리지도 고치지도 못한다
    assert alice.get(_url(sid, "/preview")).status_code == 409
    assert alice.post(_url(sid, "/start"), json={"seen": preview["seen"]}).status_code == 409
    _save(alice, sid, expect=409, description="바꾼 글")
    _same(sid, "done", fake, 1)
    # 두 번째 편은 "처음 올린 편"이 아니다
    second = _episode(ids[0])
    _press(alice, second)
    assert _run(second).status == "done" and not _view(alice, second)["first"] and _view(alice, sid)["first"]


def test_without_label_or_text(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _save(alice, sid, description="", hashtags="", synthetic=False)
    _press(alice, sid)
    assert _run(sid).visibility == "public"
    (one,) = fake.containers.values()
    assert one["data"] == {"media_type": "REELS", "upload_type": "resumable"}


# ---------- 누가, 무엇을 올릴 수 있나 ----------

@pytest.mark.parametrize("fields", [
    {"status": models.SF_FINAL_REVIEW, "final_approved_at": None}, {"status": models.SF_RESEARCH_QUEUED},
    {"final_approved_at": None}, {"video_path": ""}, {"video_path": "../secret.mp4"}])
def test_only_finally_approved_episode(ready, fake, fields):  # noqa: F811
    alice, _, _, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    _episode_set(sid, **fields)
    assert _view(alice, sid)["blocked"]
    assert alice.get(_url(sid, "/preview")).status_code == 409
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409
    assert _row(sid) is None and not fake.calls["create"]


def test_other_person_and_logged_out(ready):
    alice, bob, _, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    body = {"version": 0, "title": "", "description": "남", "hashtags": "", "synthetic": True}
    calls = [("GET", "", None), ("PUT", "", body), ("GET", "/preview", None), ("POST", "/start", {"seen": seen}), ("POST", "/check", None)]
    for method, action, data in calls:
        assert bob.request(method, _url(sid, action), json=data).status_code == 403, action
    alice.cookies.clear()
    for method, action, data in calls:
        assert alice.request(method, _url(sid, action), json=data).status_code == 401, action
    assert _row(sid) is None


def test_needs_connection(ready, fake, monkeypatch):  # noqa: F811
    alice, bob, ids, sid = ready
    mine = _episode(ids[1])
    assert _view(bob, mine)["connection"]["state"] == "none"
    assert bob.get(_url(mine, "/preview")).json()["detail"] == "먼저 인스타를 연결해 주세요"
    ig._set(status=models.SOCIAL_LOST, token_enc="")
    assert "다시 연결" in alice.get(_url(sid, "/preview")).json()["detail"]
    assert _view(alice, sid)["connection"]["state"] == "lost"


def test_youtube_text_is_kept_apart(ready):
    """두 곳의 글은 서로 다른 줄이다. 저장한 글은 다시 채우지 않는다."""
    alice, _, _, sid = ready
    yt._save(alice, sid, title="유튜브 제목", description="유튜브 설명")
    _save(alice, sid, description="인스타 설명")
    _episode_set(sid, title="바뀐 제목")
    assert (yt._view(alice, sid)["description"], _view(alice, sid)["description"]) == ("유튜브 설명", "인스타 설명")
    assert _save(alice, sid, expect=409, version=0, description="둘째 탭")["detail"] == uploads.STALE


# ---------- 글자 한도 ----------

def test_text_rules():
    check = lambda text, tags="": [p["field"] for p in uploads.instagram_problems("", text, tags)]  # noqa: E731
    assert check("가" * 2200) == [] and check("가" * 2201) == ["description"]
    assert check("가" * 2196, "태그") == ["description"] and check("가" * 2195, "태그") == []  # 빈 줄 2 + #태그 3
    assert check("😀" * 1100) == [] and check("😀" * 1101) == ["description"]
    assert check("", " ".join(f"t{i}" for i in range(30))) == [] and check("#하나", " ".join(f"t{i}" for i in range(30))) == ["hashtags"]
    assert check(" ".join(f"@a{i}" for i in range(20))) == [] and check(" ".join(f"@a{i}" for i in range(21))) == ["description"]
    assert check("< > 도 괜찮다") == []


def test_over_the_limit_is_kept_but_not_uploaded(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    saved = _save(alice, sid, description="나" * 2300, hashtags="")
    assert saved["description"] == "나" * 2300 and saved["problems"][0]["message"] == "해시태그까지 더해 100자 줄여 주세요."
    assert alice.get(_url(sid, "/preview")).status_code == 409 and not fake.calls["create"]


def test_long_prefill_fits(ready):
    alice, _, _, sid = ready
    _episode_set(sid, scenes=[{"n": n, "text": "😀 아주 긴 이야기 " * 30} for n in range(1, 40)], title="😀" * 60)
    assert _view(alice, sid)["problems"] == []


# ---------- 확인한 뒤 바뀜 ----------

def test_changed_after_confirm(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    look = lambda: alice.get(_url(sid, "/preview")).json()["seen"]  # noqa: E731
    seen = look()
    _save(alice, sid, description="다른 탭에서 고침")
    refused = alice.post(_url(sid, "/start"), json={"seen": seen})
    assert refused.status_code == 409 and refused.json()["detail"] == uploads.IG_CHANGED
    seen = look()
    _save(alice, sid, synthetic=False)
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409
    seen = look()
    (jobs.shortform_dir(sid) / "video.mp4").write_bytes(b"new" * 100)
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409
    seen = look()
    ig._set(channel_id="17841400000000009")
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409
    assert _row(sid).status == "draft" and not fake.calls["create"]


def test_youtube_confirm_does_not_work_for_instagram(ready, fake, youtube):  # noqa: F811
    alice, _, _, sid = ready
    yt._app(alice)
    yt._connect(alice, youtube)
    seen = alice.get(yt._url(sid, "/preview")).json()["seen"]
    assert alice.post(_url(sid, "/start"), json={"seen": seen}).status_code == 409


def test_pressing_at_once_uploads_once(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    seen = alice.get(_url(sid, "/preview")).json()["seen"]
    barrier, codes = threading.Barrier(4), []

    def press():
        barrier.wait()
        codes.append(alice.post(_url(sid, "/start"), json={"seen": seen}).status_code)

    threads = [threading.Thread(target=press) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409, 409, 409]
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


# ---------- 게시 전: 끊겨도 올라간 것이 없다 ----------

def test_too_long_in_queue(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    _set(sid, queued_at=now() - timedelta(minutes=31))
    row = _run(sid)
    assert row.status == "failed" and ig_runner.NOTHING in row.error and not fake.calls["create"]


@pytest.mark.parametrize("where", ["create", "send"])
@pytest.mark.parametrize("how", ["fail", "lose"])
def test_broken_before_publish_starts_over(ready, fake, where, how):  # noqa: F811
    """컨테이너를 만들거나 보내다 끊기면 새 컨테이너로 처음부터(세 번까지). 게시는 부르지 않았으므로 두 번 올라갈 일이 없다."""
    alice, _, _, sid = ready
    getattr(fake, how)[where] = ("drop",)
    _press(alice, sid)
    assert _step(sid) == "uploading" and _row(sid).next_check_at is not None
    getattr(fake, how).clear()
    assert _run(sid).status == "done"
    assert (fake.calls["create"], fake.calls["publish"], len(fake.media)) == (2, 1, 1)


@pytest.mark.parametrize("where", ["create", "send"])
@pytest.mark.parametrize("answer", [("drop",), (500, 2), (400, 4), (400, -1, 2207001)])
def test_gives_up_after_three_tries(ready, fake, where, answer):  # noqa: F811
    alice, _, _, sid = ready
    fake.fail[where] = answer
    _press(alice, sid)
    row = _run(sid)
    assert row.status == "failed" and ig_runner.NOTHING in row.error and row.action == "retry"
    assert (fake.calls[where], fake.calls["publish"]) == (3, 0)
    # 다시 누르면 새로 시작한다(게시를 부른 적이 없으므로 묻지 않는다)
    fake.fail.clear()
    _press(alice, sid)
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


@pytest.mark.parametrize("sub,word", [(2207042, "하루에 받는 수"), (2207026, "영상 형식"), (2207050, "확인할 것"), (2207010, "줄여"), (0, "받아 주지")])
def test_refused_before_publish(ready, fake, sub, word):  # noqa: F811
    alice, _, _, sid = ready
    fake.fail["create"] = (400, 100, sub)
    _press(alice, sid)
    row = _run(sid)
    assert row.status == "failed" and word in row.error and ig_runner.NOTHING in row.error
    assert (fake.calls["create"], fake.calls["publish"]) == (1, 0)


def test_blocked_for_spam_is_not_retried(ready, fake):  # noqa: F811
    """번호 4는 "잠시 바쁨"과 같지만 세부 번호가 막혔다는 뜻이면 되풀이하지 않는다."""
    alice, _, _, sid = ready
    fake.fail["create"] = (400, 4, 2207051)
    _press(alice, sid)
    assert "막았어요" in _run(sid).error and fake.calls["create"] == 1


@pytest.mark.parametrize("moment", ["uploading", "sent"])
def test_worker_dies_before_publish(ready, fake, monkeypatch, moment):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)

    def die(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(reels, "send" if moment == "uploading" else "create", die)
        with pytest.raises(KeyboardInterrupt):
            ig_runner.tick()
    assert _row(sid).status == "uploading" and not _row(sid).final_sent
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


def test_dying_every_time_ends(ready, fake, monkeypatch):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    monkeypatch.setattr(reels, "send", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    for _ in range(12):
        if _row(sid).status == "failed":
            break
        try:
            _step(sid)
        except RuntimeError:
            pass
    assert _row(sid).status == "failed" and fake.calls["create"] == 3 and not fake.calls["publish"]


def test_processing_is_asked_not_waited(ready, fake):  # noqa: F811
    """처리를 기다리는 동안 줄을 세우지 않는다: 물을 때가 안 됐으면 할 일이 없다."""
    alice, _, _, sid = ready
    fake.states = ["IN_PROGRESS"] * 3 + ["FINISHED"]
    _press(alice, sid)
    assert runner.tick() and _row(sid).status == "processing"
    assert not runner.tick() and not fake.calls["state"]
    row = _run(sid)
    assert row.status == "done" and fake.calls["state"] == 4 and fake.calls["publish"] == 1


@pytest.mark.parametrize("answer", [None, ("drop",), (500, 2), (400, 100)])
def test_processing_too_long(ready, fake, answer):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    fake.states = ["IN_PROGRESS"] * 9
    if answer:
        fake.fail["state"] = answer
    assert _step(sid) == "processing"
    _set(sid, checking_since=now() - timedelta(minutes=31))
    assert _step(sid) == "failed" and ig_runner.NOTHING in _row(sid).error
    _same(sid, "failed", fake, 0)


@pytest.mark.parametrize("state", ["ERROR", "EXPIRED"])
def test_processing_failed(ready, fake, state):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    fake.states = [state]
    list(fake.containers.values())[0]["why"] = "2207026"
    assert _step(sid) == "failed"
    assert ("영상 형식" if state == "ERROR" else "처리하지 못했어요") in _row(sid).error
    _same(sid, "failed", fake, 0)


# ---------- 게시 직전에 다시 본다 ----------

@pytest.mark.parametrize("change", ["approval", "video", "remade", "late", "account", "disabled", "lost"])
def test_last_look_before_publish(ready, fake, change):  # noqa: F811
    alice, _, ids, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    if change == "approval":
        _episode_set(sid, status=models.SF_FINAL_REVIEW, final_approved_at=None)
    elif change == "video":
        (jobs.shortform_dir(sid) / "video.mp4").write_bytes(b"new" * 100)
    elif change == "remade":  # 다시 만들고 다시 승인했다
        _episode_set(sid, final_approved_at=now() + timedelta(seconds=1))
    elif change == "late":
        _set(sid, queued_at=now() - timedelta(hours=2, minutes=1))
        _episode_set(sid, final_approved_at=now() - timedelta(hours=3))
    elif change == "account":
        ig._set(channel_id="17841400000000009")
    elif change == "disabled":
        with SessionLocal() as session:
            session.get(models.User, ids[0]).disabled = True
            session.commit()
    else:
        fake.revoked = True
    assert _step(sid) == "failed" and ig_runner.NOTHING in _row(sid).error
    assert (fake.calls["publish"], len(fake.media)) == (0, 0)
    if change == "lost":
        assert _view(alice, sid)["connection"]["state"] == "lost" and _row(sid).action == "reconnect"
    if change == "account":  # 다른 계정으로 바뀐 것이지 풀린 것이 아니다
        assert ig._rows()[0].status == models.SOCIAL_CONNECTED


def test_changed_while_asking(ready, fake):  # noqa: F811
    """상태를 묻는 사이에 승인이 풀려도 게시하지 않는다."""
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    fake.on["state"] = lambda: _episode_set(sid, status=models.SF_FINAL_REVIEW)
    assert _step(sid) == "failed" and not fake.calls["publish"]


def test_changed_while_sending(ready, fake, monkeypatch):  # noqa: F811
    alice, _, _, sid = ready
    monkeypatch.setattr(ig_runner, "CHUNK", 1000)
    _press(alice, sid)
    fake.on["create"] = lambda: _episode_set(sid, status=models.SF_FINAL_REVIEW)
    assert _step(sid) == "failed" and "다시 만드는 중" in _row(sid).error
    assert not list(fake.containers.values())[0]["file"] and not fake.calls["publish"]


# ---------- 게시의 답을 잃었다 ----------

LOST = [("drop",), (500, 2), (400, -1, 2207001), (503, 0)]


def _press_and_lose(alice, sid, fake, answer, went_up: bool) -> None:  # noqa: F811
    (fake.lose if went_up else fake.fail)["publish"] = answer
    _press(alice, sid)
    _until(sid, "checking")
    assert fake.calls["publish"] == 1


@pytest.mark.parametrize("answer", LOST)
def test_answer_lost_but_it_went_up(ready, fake, answer):  # noqa: F811
    alice, _, _, sid = ready
    _press_and_lose(alice, sid, fake, answer, went_up=True)
    row = _run(sid)
    assert (row.status, row.visibility, row.url) == ("done", "public_ai", "https://www.instagram.com/reel/C1abc/")
    _same(sid, "done", fake, 1)


@pytest.mark.parametrize("answer", LOST)
def test_answer_lost_and_it_did_not_go_up(ready, fake, answer):  # noqa: F811
    alice, _, _, sid = ready
    _press_and_lose(alice, sid, fake, answer, went_up=False)
    for _ in range(3):
        assert _step(sid) == "checking"
    _age(sid, minutes=11)
    assert _step(sid) == "failed" and ig_runner.NOTHING in _row(sid).error
    _same(sid, "failed", fake, 1, media=0)


def test_went_up_late(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _press_and_lose(alice, sid, fake, ("drop",), went_up=False)
    assert _step(sid) == "checking"
    fake.go_public(next(iter(fake.containers)))
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


@pytest.mark.parametrize("state", ["ERROR", "EXPIRED"])
def test_answer_lost_then_container_gone(ready, fake, state):  # noqa: F811
    alice, _, _, sid = ready
    _press_and_lose(alice, sid, fake, ("drop",), went_up=False)
    fake.states = [state]
    assert _step(sid) == "failed"
    _same(sid, "failed", fake, 1, media=0)


@pytest.mark.parametrize("went_up", [True, False])
def test_worker_dies_around_publish(ready, fake, monkeypatch, went_up):  # noqa: F811
    """final_sent를 적은 바로 뒤, 또는 게시가 된 바로 뒤에 꺼져도 게시는 다시 부르지 않는다."""
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    real, stored = reels.publish, []

    def die(*args):
        stored.append(_row(sid).final_sent)
        if went_up:
            real(*args)
        raise KeyboardInterrupt

    monkeypatch.setattr(reels, "publish", die)
    _set(sid, next_check_at=now() - timedelta(seconds=1))
    with pytest.raises(KeyboardInterrupt):
        ig_runner.tick()
    assert stored == [True] and _row(sid).status == "uploading"
    assert _step(sid) == "checking"
    if not went_up:
        _age(sid, minutes=11)
    row = _run(sid)
    assert row.status == ("done" if went_up else "failed")
    assert len(stored) == 1 and len(fake.media) == int(went_up)


def test_final_sent_is_stored_before_the_call(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    stored = []
    fake.on["publish"] = lambda: stored.append((_row(sid).final_sent, _row(sid).status, bool(_row(sid).session_enc)))
    _press(alice, sid)
    assert _run(sid).status == "done" and stored == [(True, "uploading", True)]


def test_not_published_when_the_mark_cannot_be_stored(ready, fake, monkeypatch):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    real = ig_runner.change

    def broken(row_id, expected, *where, **values):
        if values.get("final_sent"):
            raise RuntimeError("db")
        return real(row_id, expected, *where, **values)

    monkeypatch.setattr(ig_runner, "change", broken)
    with pytest.raises(RuntimeError):
        _step(sid)
    assert not fake.calls["publish"]


def test_one_container_is_published_once(ready, fake):  # noqa: F811
    """같은 줄을 두 곳에서 다뤄도(있어서는 안 되지만) 게시는 한 번이다."""
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    first, second = ig_runner._Reel.load(_row(sid).id), ig_runner._Reel.load(_row(sid).id)
    for one in (first, second):
        one.sign_in()
        ig_runner._publish(one)
    assert fake.calls["publish"] == 1 and _row(sid).status == "done"


# ---------- 게시를 거절했다 ----------

def test_publish_refused(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    fake.fail["publish"] = (400, 9, 2207042)
    _press(alice, sid)
    row = _run(sid)
    assert row.status == "failed" and "하루에 받는 수" in row.error and ig_runner.NEXT_DAY in row.error
    _same(sid, "failed", fake, 1, media=0)


def test_refused_but_it_is_up(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    fake.lose["publish"] = (400, 9, 2207042)
    _press(alice, sid)
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


def test_refused_and_cannot_ask(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    fake.lose["publish"] = (400, 9, 2207042)
    fake.on["publish"] = lambda: fake.fail.update(state=("drop",))
    _press(alice, sid)
    assert _until(sid, "checking", *ENDS).status == "checking"
    fake.fail.clear()
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


def test_no_right_to_publish(ready, fake):  # noqa: F811
    """권한이 없다는 거절. 연결은 살아 있으므로 풀림으로 바꾸지 않고, 다시 연결하면서 허락하라고 한다."""
    alice, _, _, sid = ready
    fake.fail["publish"] = (403, 200)
    _press(alice, sid)
    row = _run(sid)
    assert (row.status, row.action) == ("failed", "reconnect") and "권한" in row.error
    assert ig._rows()[0].status == models.SOCIAL_CONNECTED


# ---------- 다시 누르기: 지난 컨테이너부터 묻는다 ----------

def _failed_after_publish(alice, sid, fake) -> None:  # noqa: F811
    _press_and_lose(alice, sid, fake, ("drop",), went_up=False)
    _age(sid, minutes=11)
    assert _step(sid) == "failed"
    fake.fail.clear()


def test_press_again_finds_it_up(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    fake.go_public(next(iter(fake.containers)))
    _save(alice, sid, description="고친 글")
    _press(alice, sid)
    row = _run(sid)
    # 고친 글은 들어가지 않았다: 지난번 것이 올라가 있었다고 알린다
    assert (row.status, row.visibility, fake.calls["create"]) == ("done", "earlier", 1)
    _same(sid, "done", fake, 1)


@pytest.mark.parametrize("state", ["ERROR", "EXPIRED"])
def test_press_again_after_it_is_gone(ready, fake, state):  # noqa: F811
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    fake.states = [state]
    _press(alice, sid)
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 2, media=1)
    assert fake.calls["create"] == 2


@pytest.mark.parametrize("state", ["FINISHED", "IN_PROGRESS"])
def test_press_again_while_it_is_still_there(ready, fake, state):  # noqa: F811
    """아직 살아 있는 컨테이너는 뒤늦게 올라갈 수 있다: 새로 만들지 않는다."""
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    fake.states = [state]
    _press(alice, sid)
    row = _run(sid)
    assert row.status == "failed" and ig_runner.NEXT_DAY in row.error and ig_runner.NOTHING not in row.error
    assert (fake.calls["create"], fake.calls["publish"]) == (1, 1)


@pytest.mark.parametrize("answer", [("drop",), (500, 2), (400, 100, 33)])
def test_press_again_without_an_answer(ready, fake, answer):  # noqa: F811
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    fake.fail["state"] = answer
    _press(alice, sid)
    row = _run(sid)
    assert row.status == "failed" and "확인하지 못해" in row.error and ig_runner.NOTHING not in row.error
    assert (fake.calls["create"], fake.calls["publish"]) == (1, 1)
    # 답이 돌아온 뒤 다시 눌러도 여전히 지난 것부터 묻는다
    fake.fail.clear()
    fake.go_public(next(iter(fake.containers)))
    _press(alice, sid)
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


def test_press_again_with_unreadable_container(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    _set(sid, session_enc="broken")
    _press(alice, sid)
    assert _run(sid).status == "unknown"
    assert (fake.calls["create"], fake.calls["publish"]) == (1, 1)


def test_press_again_stopped_early_keeps_the_question(ready, fake):  # noqa: F811
    """지난 것을 묻기 전에 그친 실패는 "올라간 것이 없다"고 하지 않고, 다음에 누르면 여전히 지난 것부터 묻는다."""
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    _press(alice, sid)
    _set(sid, queued_at=now() - timedelta(minutes=31))
    assert ig_runner.NOTHING not in _run(sid).error and _row(sid).final_sent
    fake.go_public(next(iter(fake.containers)))
    _press(alice, sid)
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


def test_press_again_from_another_account(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _failed_after_publish(alice, sid, fake)
    ig._set(channel_id="17841400000000009")
    refused = alice.get(_url(sid, "/preview"))
    assert refused.status_code == 409 and "@sseobom_reels" in refused.json()["detail"]


# ---------- 모름과 [다시 확인하기] ----------

def _unknown(alice, sid, fake, went_up=False) -> None:  # noqa: F811
    _press_and_lose(alice, sid, fake, ("drop",), went_up=went_up)
    fake.fail["state"] = ("drop",)
    assert _step(sid) == "checking"
    _age(sid, hours=2, minutes=1)
    assert _step(sid) == "unknown" and _row(sid).error == ig_runner.UNKNOWN
    fake.fail.clear()


def test_unknown_cannot_be_uploaded_again(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _unknown(alice, sid, fake)
    assert alice.get(_url(sid, "/preview")).status_code == 409
    _save(alice, sid, expect=409, description="바꿈")
    _same(sid, "unknown", fake, 1, media=0)


@pytest.mark.parametrize("state", ["FINISHED", "IN_PROGRESS", "ERROR", "EXPIRED"])
def test_look_again_only_reads(ready, fake, state):  # noqa: F811
    """모름에서 온 확인은 쓰기를 부르지 않고 failed로도 가지 않는다(그사이 직접 올렸을 수 있다)."""
    alice, _, _, sid = ready
    _unknown(alice, sid, fake)
    before = {k: fake.calls[k] for k in ("create", "send", "publish")}
    fake.states = [state] * 9
    assert alice.post(_url(sid, "/check")).json()["status"] == "checking"
    row = _run(sid)
    assert row.status == "unknown" and "직접 올려" in row.error and ig_runner.NOTHING not in row.error
    assert before == {k: fake.calls[k] for k in before}


def test_look_again_finds_it(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _unknown(alice, sid, fake, went_up=True)
    alice.post(_url(sid, "/check"))
    row = _run(sid)
    assert (row.status, row.url) == ("done", "https://www.instagram.com/reel/C1abc/")
    _same(sid, "done", fake, 1)


@pytest.mark.parametrize("bad", [("drop",), (400, 100), (500, 0)])
def test_look_again_without_an_answer(ready, fake, bad):  # noqa: F811
    alice, _, _, sid = ready
    _unknown(alice, sid, fake)
    fake.fail["state"] = bad
    alice.post(_url(sid, "/check"))
    assert _step(sid) == "checking"
    _age(sid, hours=2, minutes=1)
    assert _step(sid) == "unknown"
    _same(sid, "unknown", fake, 1, media=0)


def test_connection_lost_while_checking(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _press_and_lose(alice, sid, fake, ("drop",), went_up=True)
    fake.revoked = True
    assert _step(sid) == "unknown"
    row = _row(sid)
    assert row.action == "reconnect" and "[다시 확인하기]" in row.error and ig_runner.NOTHING not in row.error
    assert _view(alice, sid)["connection"]["state"] == "lost" and alice.post(_url(sid, "/check")).status_code == 409
    assert ig._connect(alice, fake) == "connected"
    alice.post(_url(sid, "/check"))
    assert _run(sid).status == "done"
    _same(sid, "done", fake, 1)


def test_look_again_needs_the_same_account(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _unknown(alice, sid, fake)
    ig._set(channel_id="17841400000000009")
    refused = alice.post(_url(sid, "/check"))
    assert refused.status_code == 409 and "계정(@sseobom_reels)으로" in refused.json()["detail"]


# ---------- 올린 뒤 ----------

@pytest.mark.parametrize("issue,label,visibility", [
    ("", None, "public_ai"), ("", "none", "public"), ("CAPTION_NOT_ATTACHED", None, "no_caption"), ("", False, "no_ai_label"),
    ("CAPTION_NOT_ATTACHED", False, "no_both"), ("USER_TAGGING_FAILURE", None, "public_ai")])
def test_what_is_missing_is_told(ready, fake, issue, label, visibility):  # noqa: F811
    alice, _, _, sid = ready
    fake.issue, fake.label = issue, label
    _press(alice, sid)
    row = _run(sid)
    assert (row.status, row.visibility) == ("done", visibility) and row.url
    _same(sid, "done", fake, 1)


def test_published_but_cannot_be_read(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    fake.fail["read"] = (400, 100, 33)
    _press(alice, sid)
    row = _run(sid)
    assert (row.status, row.visibility, row.url) == ("done", "missing", "") and fake.calls["read"] == len(ig_runner.VERIFY_WAITS)
    fake.fail.clear()
    alice.post(_url(sid, "/check"))
    row = _run(sid)
    assert (row.visibility, bool(row.url)) == ("public_ai", True)
    _same(sid, "done", fake, 1)


def test_only_instagram_links_are_shown():
    assert reels.link({"permalink": "https://www.instagram.com/reel/abc/"})
    for bad in ("javascript:alert(1)", "https://instagram.com.evil.com/x", "http://www.instagram.com/reel/a", "", None):
        assert reels.link({"permalink": bad}) == ""


def test_link_is_not_guessed(ready, fake):  # noqa: F811
    """번호를 모를 때 같은 설명의 릴스가 둘이면 어느 것인지 정하지 않는다."""
    alice, _, _, sid = ready
    _press_and_lose(alice, sid, fake, ("drop",), went_up=True)
    (one,) = fake.media.values()
    fake.media["18099"] = {**one, "id": "18099", "permalink": "https://www.instagram.com/reel/other/"}
    row = _run(sid)
    assert (row.status, row.url) == ("done", "")


# ---------- 유튜브와 같이 ----------

def _both(alice, youtube, sid) -> None:  # noqa: F811
    yt._app(alice)
    yt._connect(alice, youtube)
    yt._press(alice, sid)
    _press(alice, sid)


def test_both_places_take_turns(ready, fake, youtube):  # noqa: F811
    alice, _, _, sid = ready
    fake.states = ["IN_PROGRESS"] * 5 + ["FINISHED"]
    _both(alice, youtube, sid)
    for _ in range(4):  # 인스타가 처리하는 동안에도 유튜브는 끝까지 간다
        runner.tick()
    assert yt._row(sid).status == "done" and _row(sid).status == "processing" and len(youtube.videos) == 1
    assert _run(sid).status == "done" and fake.calls["publish"] == 1 and len(youtube.videos) == 1


@pytest.mark.parametrize("broken", ["instagram", "youtube"])
def test_one_failing_does_not_touch_the_other(ready, fake, youtube, monkeypatch, broken):  # noqa: F811
    """한 곳의 걸음이 매번 예외로 끝나도 다른 곳은 간다."""
    alice, _, _, sid = ready
    _both(alice, youtube, sid)

    def boom(row_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(ig_runner if broken == "instagram" else runner, "start", boom)
    for _ in range(12):
        for row, change in ((yt._row(sid), yt._set), (_row(sid), _set)):
            if row.next_check_at is not None:
                change(sid, next_check_at=now() - timedelta(seconds=1))
        try:
            runner.tick()
        except RuntimeError:
            pass
    good, bad = (yt._row(sid), _row(sid)) if broken == "instagram" else (_row(sid), yt._row(sid))
    assert good.status == "done" and bad.status == "queued"


def test_delete_waits_for_both(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    refused = alice.delete(f"/api/shortforms/{sid}")
    assert refused.status_code == 409 and "인스타" in refused.json()["detail"]
    _run(sid)
    assert alice.delete(f"/api/shortforms/{sid}").status_code in (200, 204) and _row(sid) is None and len(fake.media) == 1


@pytest.mark.parametrize("given,state", [(True, "on"), (False, "off"), (None, "none")])
def test_youtube_ai_label_is_logged(ready, youtube, caplog, given, state):  # noqa: F811
    """올린 직후의 답에만 오는 값이라 그때 기록한다. 답이 어떻든 유튜브 올리기의 끝은 같다."""
    alice, _, _, sid = ready
    yt._app(alice)
    yt._connect(alice, youtube)
    real = runner.google.send

    def send(*args):
        got = real(*args)
        if got.kind == "done":
            got.video.setdefault("status", {})
            got.video["status"].pop("containsSyntheticMedia", None)
            if given is not None:
                got.video["status"]["containsSyntheticMedia"] = given
        return got

    with caplog.at_level(logging.INFO, logger="worker"):
        yt._press(alice, sid)
        runner.google.send, old = send, runner.google.send
        try:
            assert yt._run(sid)["status"] == "done"
        finally:
            runner.google.send = old
    (record,) = [r for r in caplog.records if getattr(r, "stage", "") == "upload_ai_label"]
    assert (record.service, record.state) == ("youtube", state)


# ---------- 비밀값과 규칙 ----------

def test_nothing_secret_leaks(ready, fake):  # noqa: F811
    alice, _, ids, sid = ready
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())
    root, level = logging.getLogger(), logging.getLogger().level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    answers = []
    try:
        for index, fail in enumerate([{}, {"create": (400, 100, 2207010)}, {"send": (400, 100)}, {"state": (400, 190)}, {"publish": (400, 9, 2207042)}]):
            fake.revoked, fake.fail = False, {}
            if index:
                assert ig._connect(alice, fake) == "connected"
            one = _episode(ids[0])
            fake.fail = fail
            _press(alice, one)
            _run(one)
            answers += [alice.get(_url(one)).text, alice.get(f"/api/shortforms/{one}").text]
            row = _row(one)
            answers.append(json.dumps([row.error, row.action, row.url, row.session_enc]))
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    text = out.getvalue() + "".join(answers)
    assert "upload_done" in text and "upload_failed" in text
    for secret in SECRETS:
        assert secret not in text


def test_container_number_is_sealed(ready, fake):  # noqa: F811
    alice, _, _, sid = ready
    _press(alice, sid)
    _until(sid, "processing")
    row = _row(sid)
    assert vault.unseal(row.session_enc, f"upload:{row.id}") == next(iter(fake.containers)) and "178000" not in row.session_enc


def test_publish_is_called_from_one_place():
    folder = Path(ig_runner.__file__).parent
    code = {p.name: p.read_text(encoding="utf-8") for p in folder.glob("*.py")}
    called = [name for name, text in code.items() for _ in re.findall(r"(?<!\*)\breels\.publish\(", text)]
    assert called == ["ig_runner.py"]
    assert [name for name, text in code.items() if "/media_publish\"" in text] == ["reels.py"]
    assert not any(re.search(r"[\"']share_to_feed", text) for text in code.values())


def test_real_upload_address(monkeypatch):
    monkeypatch.setattr(get_settings(), "meta_graph_base", "https://graph.facebook.com/v27.0")
    assert meta._upload_base() == "https://rupload.facebook.com/ig-api-upload/v27.0"
