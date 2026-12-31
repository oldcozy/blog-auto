"""#282: 브라우저가 POST를 저절로 다시 보내도 글은 하나. 같은 요청 번호는 처음 만든 글을 돌려준다."""

import threading
import uuid
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app  # 맨 먼저: posts_api를 먼저 불러오면 muse와 서로 물린다

from app import models, once, posts_api, users
from app.db import SessionLocal

FRONT = Path(__file__).resolve().parents[2] / "frontend"


def jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (64, 48), (120, 160, 90)).save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def client():
    with SessionLocal() as session:
        before = {post_id for (post_id,) in session.query(models.Post.id)}
    with TestClient(app) as test_client:
        yield test_client
    with SessionLocal() as session:  # 대기 글이 남으면 다른 시험의 워커가 먼저 집어간다
        for post in session.query(models.Post).filter(models.Post.id.not_in(before)):
            session.delete(post)
        session.commit()


def upload(client, request_id=None, photo=None):
    data = {"place": "요청 번호 시험"}
    if request_id is not None:
        data["request_id"] = request_id
    return client.post("/api/posts", data=data, files=[("photos", ("a.jpg", photo or jpeg(), "image/jpeg"))])


def post_count() -> int:
    with SessionLocal() as session:
        return session.query(models.Post).count()


def new_id() -> str:
    return uuid.uuid4().hex


def test_same_number_returns_the_first_post(client):
    before, request_id = post_count(), new_id()
    first, again = upload(client, request_id), upload(client, request_id)
    assert (first.status_code, again.status_code) == (201, 201)
    assert first.json()["id"] == again.json()["id"]
    assert again.json()["can_edit"] is True
    assert post_count() == before + 1


def test_new_number_makes_a_new_post(client):
    assert upload(client, new_id()).json()["id"] != upload(client, new_id()).json()["id"]


def test_without_number_nothing_changes(client):
    before = post_count()
    assert upload(client).json()["id"] != upload(client).json()["id"]
    assert upload(client, "").status_code == 201
    assert post_count() == before + 3


def test_number_length_is_limited(client):
    before = post_count()
    assert upload(client, "x" * 65).status_code == 422
    assert post_count() == before


def test_failed_attempt_releases_the_number(client):
    before, request_id = post_count(), new_id()
    assert upload(client, request_id, photo=b"broken").status_code == 400
    assert upload(client, request_id).status_code == 201
    assert post_count() == before + 1


def test_deleted_post_is_made_again(client):
    before, request_id = post_count(), new_id()
    first = upload(client, request_id).json()["id"]
    assert client.delete(f"/api/posts/{first}").status_code == 204
    again = upload(client, request_id)
    assert again.status_code == 201
    assert client.get(f"/api/posts/{again.json()['id']}").status_code == 200
    assert post_count() == before + 1


def test_another_user_with_the_same_number_gets_their_own_post(client):
    # 남이 같은 번호로 이미 만든 상태를 그대로 둔다(계정을 더 만들면 앱이 잠겨 다른 시험까지 흔든다)
    request_id = new_id()
    first = upload(client, request_id).json()["id"]
    with SessionLocal() as session:
        me = session.get(models.Post, first).owner_id
    theirs = posts_api._uploads._attempts.pop((me, request_id))
    posts_api._uploads._attempts[(me + 1000, request_id)] = theirs
    mine = upload(client, request_id)
    assert mine.status_code == 201
    assert mine.json()["id"] != first


class SlowFirstPhoto:
    """첫 요청의 사진 처리를 붙잡아 둔다."""

    def __init__(self, monkeypatch, fail_first=False):
        self.started, self.go, self.calls, self.fail_first = threading.Event(), threading.Event(), 0, fail_first
        self.real = posts_api.process_image
        monkeypatch.setattr(posts_api, "process_image", self)
        # 잠금 해제 모드는 요청마다 주인 없는 글을 옮기는 UPDATE를 해서 SQLite에서는 첫 요청의 쓰기 잠금에 막힌다
        monkeypatch.setattr(users, "adopt", lambda *args, **kwargs: None)
        self.waiting = threading.Event()
        post_of = posts_api._post_of

        def spy(*args):
            self.waiting.set()
            return post_of(*args)

        monkeypatch.setattr(posts_api, "_post_of", spy)

    def __call__(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            self.started.set()
            assert self.go.wait(10)
            if self.fail_first:
                raise posts_api.InvalidImage()
        return self.real(*args, **kwargs)


def send_twice_at_once(client, slow):
    request_id, responses = new_id(), {}

    def send(name):
        responses[name] = upload(client, request_id)

    first = threading.Thread(target=send, args=("first",))
    first.start()
    assert slow.started.wait(10)
    second = threading.Thread(target=send, args=("second",))
    second.start()
    assert slow.waiting.wait(10)  # 앞 요청을 기다리는 데까지 왔다
    slow.go.set()
    first.join(10)
    second.join(10)
    return responses["first"], responses["second"]


def test_second_request_waits_for_the_first(client, monkeypatch):
    before = post_count()
    first, second = send_twice_at_once(client, SlowFirstPhoto(monkeypatch))
    assert first.json()["id"] == second.json()["id"]
    assert post_count() == before + 1


def test_waiting_request_makes_the_post_when_the_first_fails(client, monkeypatch):
    before = post_count()
    first, second = send_twice_at_once(client, SlowFirstPhoto(monkeypatch, fail_first=True))
    assert (first.status_code, second.status_code) == (400, 201)
    assert post_count() == before + 1


def test_waiting_has_an_end(client, monkeypatch):
    monkeypatch.setattr(posts_api, "SAME_REQUEST_WAIT_SECONDS", 0.1)
    slow = SlowFirstPhoto(monkeypatch)
    before, request_id = post_count(), new_id()
    first = threading.Thread(target=upload, args=(client, request_id))
    first.start()
    assert slow.started.wait(10)
    late = upload(client, request_id)
    slow.go.set()
    first.join(10)
    assert late.status_code == 409
    assert late.json()["detail"] == posts_api.STILL_PROCESSING
    assert post_count() == before + 1


def test_finished_numbers_do_not_pile_up(monkeypatch):
    monkeypatch.setattr(once, "MAX_DONE", 3)
    numbers = once.Once()
    running, _ = numbers.claim("running")
    for i in range(10):
        attempt, _ = numbers.claim(i)
        numbers.finish(attempt, i)
    numbers.claim("next")
    assert set(numbers._attempts) == {"running", "next", 7, 8, 9}
    monkeypatch.setattr(once, "KEEP_SECONDS", -1)
    numbers.claim("later")
    assert set(numbers._attempts) == {"running", "next", "later"}


def test_screen_sends_a_new_number_each_time():
    page = (FRONT / "app/new/page.tsx").read_text(encoding="utf-8")
    send = page[page.index("async function send(") : page.index("api.createPost(")]
    assert 'form.append("request_id", newRequestId());' in send
    assert "crypto.getRandomValues" in (FRONT / "lib/requestId.ts").read_text(encoding="utf-8")
    assert "e.status !== 409" in page  # 아직 처리 중이면 올린 기록을 지우지 않는다
