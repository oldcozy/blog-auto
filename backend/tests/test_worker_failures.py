"""워커 실패 처리: 다시 쓰기 실패 시 초안 유지, 취소·삭제된 글의 결과 버리기, 로그인·한도 오류 때 대기열 복귀, 상태 기록."""

import io
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import models, worker, worker_state
from app.ai import AIAuthError, AIError, AIQuotaError
from app.ai import codex
from app.ai.fake import FakeProvider
from app.db import SessionLocal
from app.main import app

@pytest.fixture
def beats(monkeypatch):
    """worker_state.beat 호출을 기록한다(DB에도 그대로 쓴다)."""
    calls = []
    real = worker_state.beat

    def record(state, message="", post_id=None):
        calls.append((state, message, post_id))
        real(state, message, post_id)

    monkeypatch.setattr(worker_state, "beat", record)
    return calls


def _photos(count: int = 1) -> list:
    files = []
    for i in range(count):
        buf = io.BytesIO()
        Image.new("RGB", (200, 150), "green").save(buf, "JPEG")
        files.append(("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")))
    return files


def _drain() -> None:
    """다른 테스트가 남긴 대기 글까지 가짜 제공자로 처리한다."""
    while worker.process_one():
        pass


def _create(client: TestClient) -> int:
    _drain()
    return client.post("/api/posts", files=_photos(), data={"place": "실패 시험", "decor_style": "plain"}).json()["id"]


def _draft(client: TestClient) -> dict:
    post_id = _create(client)
    _drain()
    post = client.get(f"/api/posts/{post_id}").json()
    assert post["status"] == "draft"
    return post


class _Provider(FakeProvider):
    """generate/revise 때 정해 둔 동작(예외 또는 함수)을 한 번 실행하고, 그다음부터는 가짜 제공자처럼 동작한다."""

    def __init__(self, action):
        self.action = action

    def _maybe(self):
        action, self.action = self.action, None
        if isinstance(action, Exception):
            raise action
        if callable(action):
            action()

    def generate(self, *args):
        self._maybe()
        return super().generate(*args)

    def revise(self, *args):
        self._maybe()
        return super().revise(*args)


def _use(monkeypatch, action) -> _Provider:
    provider = _Provider(action)
    monkeypatch.setattr(worker, "get_provider", lambda: provider)
    return provider


def _set_status(post_id: int, status: str) -> None:
    with SessionLocal() as session:
        session.get(models.Post, post_id).status = status
        session.commit()


def test_first_generation_failure_is_failed(client, monkeypatch):
    post_id = _create(client)
    _use(monkeypatch, AIError("Codex가 글을 쓰다가 오류로 멈췄어요"))
    assert worker.process_one()
    post = client.get(f"/api/posts/{post_id}").json()
    assert post["status"] == "failed" and post["error"] == "Codex가 글을 쓰다가 오류로 멈췄어요"


def test_unexpected_error_message_is_korean(client, monkeypatch):
    post_id = _create(client)
    _use(monkeypatch, ValueError("boom"))
    worker.process_one()
    post = client.get(f"/api/posts/{post_id}").json()
    assert post["status"] == "failed" and post["error"].startswith("예상하지 못한 오류") and "boom" in post["error"]


def test_regenerate_failure_keeps_draft(client, monkeypatch):
    post = _draft(client)
    assert client.post(f"/api/posts/{post['id']}/regenerate", json={"impression": "새 감상"}).status_code == 200
    _use(monkeypatch, AIError("멈췄어요"))
    worker.process_one()
    after = client.get(f"/api/posts/{post['id']}").json()
    assert after["status"] == "draft"
    assert after["error"] == "다시 쓰기를 하지 못했습니다: 멈췄어요"
    assert (after["title"], after["body"], after["tags"]) == (post["title"], post["body"], post["tags"])
    assert after["impression"] == "새 감상"  # 고친 메모는 남아 다시 시도할 수 있다


def test_cancelled_result_is_dropped(client, monkeypatch):
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    # AI가 쓰는 도중 사용자가 취소한 상황: 상태가 generating이 아니게 된다
    _use(monkeypatch, lambda: _set_status(post["id"], models.DRAFT))
    worker.process_one()
    after = client.get(f"/api/posts/{post['id']}").json()
    assert after["status"] == "draft" and after["body"] == post["body"] and "(전체 수정" not in after["body"]


def test_cancel_api_during_generation(client, monkeypatch):
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/regenerate", json={})
    _use(monkeypatch, lambda: client.post(f"/api/posts/{post['id']}/cancel").raise_for_status())
    worker.process_one()
    after = client.get(f"/api/posts/{post['id']}").json()
    assert after["status"] == "draft" and after["body"] == post["body"] and after["error"] != ""


def test_cancelled_error_is_dropped(client, monkeypatch):
    post_id = _create(client)

    def cancel_then_fail():
        _set_status(post_id, models.FAILED)
        raise AIError("멈췄어요")

    _use(monkeypatch, cancel_then_fail)
    worker.process_one()
    after = client.get(f"/api/posts/{post_id}").json()
    assert after["status"] == "failed" and after["error"] != "멈췄어요"


def test_deleted_post_is_skipped(client, monkeypatch):
    post_id = _create(client)

    def delete():
        with SessionLocal() as session:
            session.delete(session.get(models.Post, post_id))
            session.commit()

    _use(monkeypatch, delete)
    assert worker.process_one() is True
    assert client.get(f"/api/posts/{post_id}").status_code == 404


@pytest.mark.parametrize("error, pause_attr", [(AIAuthError("로그인"), "AUTH_PAUSE_SECONDS"), (AIQuotaError("한도"), "QUOTA_PAUSE_SECONDS")])
def test_auth_and_quota_errors_requeue_and_pause(client, monkeypatch, beats, error, pause_attr):
    monkeypatch.setattr(worker, pause_attr, 0)
    post = _draft(client)
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    _use(monkeypatch, error)
    worker.process_one()
    queued = client.get(f"/api/posts/{post['id']}").json()
    # 실패로 만들지 않고 요청 내용을 지킨 채 대기열로 돌아간다
    assert queued["status"] == "queued" and queued["revision_instruction"] == "더 짧게"
    assert queued["error"] == str(error) and queued["body"] == post["body"]
    assert ("paused", str(error), None) in beats

    # 다음 차례에는 정상 처리된다
    worker.process_one()
    done = client.get(f"/api/posts/{post['id']}").json()
    assert done["status"] == "draft" and done["error"] == "" and "(전체 수정: 더 짧게)" in done["body"]


def _wait_for(ready, limit=5.0):
    """ready()가 참이 될 때까지 기다린다. CI가 느린 순간에도 정한 시간에 매이지 않게."""
    deadline = time.monotonic() + limit
    while not ready() and time.monotonic() < deadline:
        time.sleep(0.005)


def test_pause_keeps_beating(monkeypatch, beats):
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.01)
    pause = threading.Thread(target=worker._pause, args=(30, "쉬는 중"), daemon=True)
    pause.start()
    _wait_for(lambda: len(beats) >= 3)
    worker.codex_login.LOGIN_DONE.set()  # 신호를 봤으니 30초를 다 채우지 않고 깨운다
    pause.join(5)
    assert not pause.is_alive()
    assert len(beats) >= 3 and all(call == ("paused", "쉬는 중", None) for call in beats)
    with SessionLocal() as session:
        state = worker_state.read(session)
    assert state["alive"] is True and state["state"] == "paused" and state["message"] == "쉬는 중"


def test_heartbeat_during_long_call(client, monkeypatch, beats):
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.01)
    post_id = _create(client)
    working = lambda: [call for call in beats if call == ("working", "", post_id)]  # noqa: E731
    _use(monkeypatch, lambda: _wait_for(lambda: len(working()) >= 3))
    worker.process_one()
    assert len(working()) >= 3  # 시작할 때 한 번 + 호출 중 스레드가 여러 번


# --- Codex 오류 문구 분류 ---

@pytest.mark.parametrize(
    "output",
    [
        "ERROR: stream error: unexpected status 401 Unauthorized: Missing bearer",
        "Your access token could not be refreshed because your refresh token was already used. Please log out and sign in again.",
        "Error: Not logged in. Run `codex login` first.",
        "ERROR: invalid_grant: token expired",
    ],
)
def test_classify_auth(output):
    error = codex.classify_failure(1, output)
    assert isinstance(error, AIAuthError) and "로그인" in str(error) and "codex login --device-auth" in str(error)


@pytest.mark.parametrize(
    "output",
    [
        "ERROR: You've hit your usage limit. Upgrade to Pro or try again in 2 days 3 hours.",
        "ERROR: exceeded retry limit, last status: 429 Too Many Requests",
        "stream error: Rate limit reached for requests",
        "insufficient_quota",
    ],
)
def test_classify_quota(output):
    error = codex.classify_failure(1, output)
    assert isinstance(error, AIQuotaError) and "한도" in str(error)


def test_classify_other_error_is_explained():
    # 지시문(메모) 앞부분의 숫자는 오류로 오해하지 않는다
    output = "user\n주소 강남대로 401 2층, 영업시간 메모\n" + "x" * 3500 + "\nERROR: stream disconnected before completion"
    error = codex.classify_failure(2, output)
    assert type(error) is AIError
    message = str(error)
    assert message.startswith("Codex가 글을 쓰다가 오류로 멈췄어요(코드 2)") and "stream disconnected" in message


def test_codex_run_raises_classified_error(monkeypatch, tmp_path):
    monkeypatch.setattr(codex.shutil, "which", lambda name: "/usr/bin/codex")
    monkeypatch.setattr(
        codex.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="", stderr="ERROR: You've hit your usage limit."),
    )
    with pytest.raises(AIQuotaError):
        codex.CodexProvider()._run("지시문", [])


# ---------- 준비·저장 단계의 예상 못 한 오류: '작성 중'에 가두지 않는다(리팩토링 점검 1절 4번) ----------

def _boom(*args, **kwargs):
    raise RuntimeError("사진 원본이 없어요")


def test_crash_before_ai_call_closes_post_as_failed(client, monkeypatch):
    post_id = _create(client)
    monkeypatch.setattr(worker.images, "display_path", _boom)  # 1단계(입력 읽기)에서 터진다
    assert worker.process_one()  # 워커 루프는 계속 돈다
    post = client.get(f"/api/posts/{post_id}").json()
    assert post["status"] == "failed", post["status"]
    assert post["error"].startswith("예상하지 못한 오류") and "사진 원본이 없어요" in post["error"]


def test_crash_while_saving_result_closes_post_as_failed(client, monkeypatch):
    post_id = _create(client)
    monkeypatch.setattr(worker, "fix_title", _boom)  # 3단계(결과 쓰기)에서 터진다
    assert worker.process_one()
    post = client.get(f"/api/posts/{post_id}").json()
    assert post["status"] == "failed" and "사진 원본이 없어요" in post["error"]


def test_crash_on_rewrite_keeps_draft(client, monkeypatch):
    post = _draft(client)
    assert client.post(f"/api/posts/{post['id']}/regenerate", json={"impression": "새 감상"}).status_code == 200
    monkeypatch.setattr(worker.images, "display_path", _boom)
    assert worker.process_one()
    after = client.get(f"/api/posts/{post['id']}").json()
    assert after["status"] == "draft" and after["error"].startswith("다시 쓰기를 하지 못했습니다")
    assert (after["title"], after["body"]) == (post["title"], post["body"])


def test_crash_in_proofread_closes_job_as_failed(client, monkeypatch):
    post = _draft(client)
    started = client.post(f"/api/posts/{post['id']}/proofread")
    assert started.status_code == 200, started.text

    class _Bad(FakeProvider):
        def proofread(self, request):
            return [object()]  # 결과를 쓰는 단계에서 AttributeError

    monkeypatch.setattr(worker, "get_provider", lambda: _Bad())
    assert worker.process_one()
    job = client.get(f"/api/posts/{post['id']}/proofread").json()
    assert job["status"] == "failed" and "글은 그대로예요" in job["error"]
    assert client.get(f"/api/posts/{post['id']}").json()["body"] == post["body"]


def test_crash_in_collection_closes_it_as_failed(client, monkeypatch):
    post = _draft(client)
    created = client.post("/api/collections", json={"title": "갇힘 시험", "post_ids": [post["id"]]})
    assert created.status_code == 201, created.text
    monkeypatch.setattr(worker, "apply_brand", _boom)  # 결과를 쓰는 단계에서 터진다
    assert worker.process_one()
    after = client.get(f"/api/collections/{created.json()['id']}").json()
    assert after["status"] == "failed" and "사진 원본이 없어요" in after["error"]


# --- 쉬는 동안에도 로그인 풀림 재알림은 돈다(리팩토링 점검 7번) ---

def test_pause_keeps_sending_login_reminders(monkeypatch):
    calls = []
    monkeypatch.setattr(worker.logins, "send_reminders", lambda session: calls.append(session))
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.01)
    monkeypatch.setattr(worker, "REMINDER_SECONDS", 0.02)
    monkeypatch.setattr(worker, "_last_reminder", float("-inf"))
    worker._pause(1.0, "한도 초과로 쉬는 중")  # CI가 잠깐 느려도 여러 번 돌 만큼
    assert len(calls) >= 2  # 쉬기 시작할 때 한 번으로 끝나지 않고 간격마다 다시 본다


def test_reminders_are_not_sent_more_often_than_the_interval(monkeypatch):
    calls = []
    monkeypatch.setattr(worker.logins, "send_reminders", lambda session: calls.append(session))
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.01)
    monkeypatch.setattr(worker, "_last_reminder", float("-inf"))
    worker._pause(0.05, "쉬는 중")  # 기본 간격은 10분
    assert len(calls) == 1


def test_reminder_error_does_not_end_pause(monkeypatch, beats):
    monkeypatch.setattr(worker.logins, "send_reminders", _boom)
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.01)
    monkeypatch.setattr(worker, "REMINDER_SECONDS", 0)
    started = time.monotonic()
    worker._pause(1.0, "쉬는 중")  # CI가 잠깐 느려도 여러 번 돌 만큼
    # 재알림이 실패해도 쉬는 시간을 다 채운다(일찍 깨면 한도가 안 풀린 Codex를 다시 부른다)
    assert time.monotonic() - started >= 1.0 and len(beats) >= 3
