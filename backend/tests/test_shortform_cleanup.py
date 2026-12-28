"""숏폼 1단계 뒷정리(이슈 #84): 돈·한도(①), 상태(②), 파일 지우는 순서(③), 실패 때 원본 목소리(④), 목소리 경고 기억(⑤),
목소리 없이 장면 길이(⑥), 영상 파일 정리(⑦), 렌더·변환 실패 때 찌꺼기와 쉬운 말(⑧).

바깥 AI는 부르지 않는다(AI_PROVIDER=fake, 그림·음성 제공자 fake/none). 목소리 처리·영상 만들기는 바꿔 끼운다.
"""

import re
import shutil
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select, event
from sqlalchemy.orm import Session

from app import models, worker
from app.ai.base import AIError
from app.clips import media
from app.clips import render as clip_render
from app.clips import style_explain
from app.clips import voice as clip_voice
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import budget, jobs, limits, providers, states, voice
from app.shortform import render as sf_render

HUMAN_OR_END = set(states.HUMAN) | {models.SF_APPROVED, models.SF_CANCELLED}


@pytest.fixture(autouse=True)
def _shortform_env(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "none")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.execute(delete(models.AiUsage))
        session.commit()
    shutil.rmtree(_root() / "shortforms", ignore_errors=True)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fail_commit(monkeypatch):
    """armed이면 숏폼을 바꾸는 다음 커밋 한 번을 실패시킨다(저장 순간 DB가 끊긴 셈). 커밋 전에 이미 flush한 변경도 센다."""
    state = {"armed": False}
    real = Session.commit

    def touches(session):
        return any(isinstance(obj, models.Shortform) for obj in list(session.dirty) + list(session.new))

    def flushed(session, context, instances):
        if touches(session):
            session.info["shortform_flushed"] = True

    def commit(self):
        if state["armed"] and (touches(self) or self.info.get("shortform_flushed")):
            state["armed"] = False
            raise RuntimeError("DB 끊김(시험)")
        self.info.pop("shortform_flushed", None)
        return real(self)

    event.listen(Session, "before_flush", flushed)
    monkeypatch.setattr(Session, "commit", commit)
    yield state
    event.remove(Session, "before_flush", flushed)


def _root() -> Path:
    return Path(get_settings().upload_dir)


def _row(shortform_id: int) -> models.Shortform:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        if row is not None:
            _ = row.assets
        session.expunge_all()
        return row


def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _get(client: TestClient, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client: TestClient, sf: dict, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _create(client: TestClient, expect: int = 201, **data) -> dict:
    response = client.post("/api/shortforms", json={"seed": "육교", **data})
    assert response.status_code == expect, response.text
    return response.json()


def _run(shortform_id: int, limit: int = 40) -> str:
    for _ in range(limit):
        status = _row(shortform_id).status
        if status in HUMAN_OR_END:
            return status
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _to_script_review(client: TestClient) -> dict:
    sf = _create(client)
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    return _get(client, sf["id"])


def _to_voice_wait(client: TestClient) -> dict:
    sf = _act(client, _to_script_review(client), "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    return _get(client, sf["id"])


def _usage(shortform_id: int | None = None) -> list[models.AiUsage]:
    with SessionLocal() as session:
        query = select(models.AiUsage)
        if shortform_id is not None:
            query = query.where(models.AiUsage.ref_id == shortform_id)
        rows = list(session.scalars(query))
        session.expunge_all()
        return rows


def _upload_voice(client: TestClient, sf: dict, expect: int = 200) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/voice", files={"file": ("voice.wav", b"RIFF\x00\x00\x00\x00WAVEfmt ")},
                           data={"base_updated_at": sf["updated_at"]})
    assert response.status_code == expect, response.text
    return response.json()


def _fake_process(monkeypatch, words=None, seconds: float = 20.0, before=None):
    """소리 뽑기·인식 대신: 뽑은 소리 자리에 m4a 머리만 쓰고 정한 낱말을 돌려준다. before는 돌려주기 직전에 부른다."""

    def fake(src: Path, m4a: Path):
        assert src.is_file()
        m4a.parent.mkdir(parents=True, exist_ok=True)
        m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
        if before is not None:
            before()
        return clip_voice.VoiceResult(seconds=seconds, words=words, note="", elapsed_extract=0.1, elapsed_recognize=0.1,
                                      peak_mb=0.0, model="base")

    monkeypatch.setattr(voice, "process", fake)


def _heard(scenes: list[dict], wrong: bool = False):
    words, at = [], 0.3
    for scene in scenes:
        for word in str(scene["text"]).replace("==", "").replace(" / ", " ").split():
            length = max(len([c for c in word if c.isalnum()]), 1) * 0.12
            words.append(["바다" if wrong else word, round(at, 3), round(at + length, 3)])
            at += length + 0.05
        at += 0.25
    return words, at


def _fake_render(monkeypatch, before=None):
    """영상 만들기 대신: 숏폼 폴더에 video-<stamp>.mp4를 쓰고 그 경로를 돌려준다. 만든 경로를 차례로 모은다."""
    made: list[str] = []

    def fake(data: jobs.RenderJob):
        folder = jobs.shortform_dir(data.shortform_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"video-{jobs.new_stamp()}.mp4"
        path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        relative = path.relative_to(_root()).as_posix()
        made.append(relative)
        if before is not None:
            before()
        return relative, 30.0

    monkeypatch.setattr(jobs, "render_video", fake)
    return made


def _render_none(client: TestClient, sf: dict, **body) -> dict:
    """목소리 없이 [영상 만들기] → 목소리 걸음 → 영상 걸음까지."""
    sf = _act(client, sf, "render", voice_mode="none", **body)
    return sf


# ---------- ① 돈·한도 ----------

def _gen_image_script(client: TestClient) -> dict:
    get_settings().shortform_image_provider = "fake"
    sf = _to_script_review(client)
    # 돈 드는 그림은 한 장만: 나머지는 올릴 차례(글자 카드면 배경 그림을 그린다, 이슈 #114)
    scenes = [{**s, "visual": {"kind": models.SF_ASSET_UPLOAD, "prompt": "그림"}} for s in sf["scenes"]]
    scenes[0]["visual"] = {"kind": models.SF_ASSET_GEN_IMAGE, "prompt": "그림"}
    _set(sf["id"], scenes=scenes)
    return _act(client, _get(client, sf["id"]), "approve-script")


def test_paid_image_recorded_even_if_cancelled_mid_call(client, monkeypatch):
    """그림을 만드는 사이 그만두면 결과는 버리지만 쓴 돈은 ai_usage·cost_usd에 남는다. 덮어쓰기 방지 시각은 바꾸지 않는다."""
    sf = _gen_image_script(client)
    real = providers.make_image
    seen = {}

    def cancel_while_drawing(prompt):
        result = real(prompt)
        _set(sf["id"], status=models.SF_CANCELLED)  # 사용자가 [그만두기]를 누른 셈
        seen["updated_at"] = _row(sf["id"]).updated_at
        return result

    monkeypatch.setattr(providers, "make_image", cancel_while_drawing)
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_CANCELLED
    usage = _usage(sf["id"])
    assert len(usage) == 1 and usage[0].cost_usd == providers.FAKE_IMAGE_USD and usage[0].unit == "image"
    assert row.cost_usd == pytest.approx(providers.FAKE_IMAGE_USD)
    assert row.updated_at == seen["updated_at"]
    drawn = [a for a in row.assets if a.kind == models.SF_ASSET_GEN_IMAGE]
    assert drawn and not any(a.path for a in drawn)  # 버린 결과라 그림 파일을 붙이지 않았다


def test_paid_voice_recorded_even_if_back_mid_call(client, monkeypatch):
    sf = _to_voice_wait(client)
    get_settings().shortform_tts_provider = "fake"
    sf = _act(client, sf, "render", voice_mode="ai")
    real = providers.make_voice

    def back_while_speaking(text):
        result = real(text)
        _set(sf["id"], status=models.SF_VOICE_WAIT)
        return result

    monkeypatch.setattr(providers, "make_voice", back_while_speaking)
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and not row.voice_path
    usage = _usage(sf["id"])
    assert len(usage) == 1 and usage[0].unit == "audio_second" and usage[0].cost_usd > 0
    assert row.cost_usd == pytest.approx(usage[0].cost_usd)
    assert not list(jobs.shortform_dir(sf["id"]).glob("voice-*"))  # 버린 AI 음성은 파일로 쓰지 않았다


def test_paid_image_recorded_once_when_save_crashes(client, monkeypatch):
    """저장하다 터져도(_close_crashed) 쓴 돈은 한 번만 남는다."""
    sf = _gen_image_script(client)

    def broken_save(self, session, sf_row, data, result):
        raise RuntimeError("저장 중 터짐")

    monkeypatch.setattr(jobs.AssetsStep, "save", broken_save)
    assert worker.process_shortform() is True
    assert len(_usage(sf["id"])) == 1


def test_paid_image_recorded_once_on_success(client):
    sf = _gen_image_script(client)
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    assert len(_usage(sf["id"])) == 1
    assert _row(sf["id"]).cost_usd == pytest.approx(providers.FAKE_IMAGE_USD)


def test_deleted_shortform_marker_costs_nothing(client):
    """지운 편의 0원 표시 줄은 돈에 들지 않는다. 돈 든 줄이 있던 편은 표시 줄을 더 적지 않는다."""
    first = _create(client)
    second = _create(client)
    assert client.delete(f"/api/shortforms/{first['id']}").status_code == 204
    with SessionLocal() as session:
        budget.record(session, owner_id=None, ref_id=second["id"], provider="fake", model="m", unit="image",
                      quantity=1, cost_usd=0.04)
        session.commit()
    assert client.delete(f"/api/shortforms/{second['id']}").status_code == 204
    assert len(_usage(second["id"])) == 1
    markers = _usage(first["id"])
    assert len(markers) == 1 and markers[0].unit == budget.DELETED_UNIT and markers[0].cost_usd == 0
    with SessionLocal() as session:
        assert budget.month_spent_usd(session) == pytest.approx(0.04)


def test_budget_lock_waits_for_other_transaction():
    """상한 잠금: 앞 트랜잭션이 끝날(커밋) 때까지 다음 확인이 기다린다. 같은 세션은 두 번 잡아도 된다. 되돌리기에도 풀린다."""
    order: list[str] = []
    with SessionLocal() as first:
        budget.lock(first)
        budget.lock(first)

        def other():
            with SessionLocal() as second:
                budget.lock(second)
                order.append("second")
                second.commit()

        thread = threading.Thread(target=other)
        thread.start()
        time.sleep(0.3)
        order.append("first")
        first.commit()
        thread.join(5)
    assert order == ["first", "second"]
    with SessionLocal() as session:
        budget.lock(session)
        session.rollback()
    with SessionLocal() as session:
        budget.lock(session)  # 닫기만 해도 풀린다
    with SessionLocal() as session:
        budget.lock(session)
        session.commit()


def test_start_and_spend_checks_take_the_lock(client, monkeypatch):
    calls: list[str] = []

    def busy(session):
        calls.append("lock")
        raise budget.LockBusy("다른 요청이 숏폼 상한을 확인하는 중이에요. 잠시 뒤 다시 해 주세요.")

    sf = _to_script_review(client)
    monkeypatch.setattr(budget, "lock", busy)
    response = client.post("/api/shortforms", json={"seed": "동시에"})
    assert response.status_code == 503 and "잠시 뒤" in response.json()["detail"]
    _act(client, sf, "approve-script", 503)
    assert calls == ["lock", "lock"]
    assert _row(sf["id"]).status == models.SF_SCRIPT_REVIEW


# ---------- ② 상태 ----------

def test_approved_cannot_go_back(client, monkeypatch):
    _fake_render(monkeypatch)
    sf = _render_none(client, _to_voice_wait(client))
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    sf = _act(client, _get(client, sf["id"]), "approve-final")
    assert sf["status"] == models.SF_APPROVED
    for to in ("topic", "script", "voice"):
        response = _act(client, sf, "back", 409, to=to)
        assert "완성된 숏폼은 되돌릴 수 없어요" in response["detail"]
    row = _row(sf["id"])
    assert row.status == models.SF_APPROVED and row.final_approved_at is not None

    other = _act(client, _to_script_review(client), "cancel")
    assert "그만둔 숏폼" in _act(client, other, "back", 409, to="topic")["detail"]
    with pytest.raises(states.StateError):
        states.back(models.Shortform(status=models.SF_APPROVED), "voice")
    moved = models.Shortform(status=models.SF_FINAL_REVIEW, topic_approved_at=row.topic_approved_at,
                             script_approved_at=row.script_approved_at)
    states.back(moved, "voice")  # 영상 확인에서는 된다
    assert moved.status == models.SF_VOICE_WAIT


# ---------- ③ 파일 지우는 순서 ----------

def test_upload_voice_commit_failure_keeps_old_and_drops_new(client, monkeypatch, fail_commit):
    sf = _to_voice_wait(client)
    sf = _upload_voice(client, sf)
    old = sf["options"]["voice"]["source"]
    fail_commit["armed"] = True
    with pytest.raises(RuntimeError):
        _upload_voice(client, sf)
    assert (_root() / old).is_file()  # 커밋 전에는 예전 파일을 지우지 않는다
    assert [p.name for p in (_root() / old).parent.iterdir()] == [Path(old).name]  # 새 파일은 지웠다
    assert _row(sf["id"]).options["voice"]["source"] == old

    sf = _upload_voice(client, _get(client, sf["id"]))  # 성공하면 커밋 뒤에 예전 파일을 지운다
    assert not (_root() / old).exists() and (_root() / sf["options"]["voice"]["source"]).is_file()


def test_delete_voice_removes_file_only_after_commit(client, fail_commit):
    sf = _upload_voice(client, _to_voice_wait(client))
    source = sf["options"]["voice"]["source"]
    fail_commit["armed"] = True
    with pytest.raises(RuntimeError):
        client.delete(f"/api/shortforms/{sf['id']}/voice")
    assert (_root() / source).is_file() and _row(sf["id"]).options["voice"]["source"] == source
    response = client.delete(f"/api/shortforms/{sf['id']}/voice")
    assert response.status_code == 200, response.text
    assert not (_root() / source).exists()


def test_voice_step_commit_failure_drops_new_sound_and_keeps_upload(client, monkeypatch, fail_commit):
    """목소리 걸음 저장 커밋이 실패하면 새로 뽑은 소리는 지우고, 올린 원본은 남긴다(서버 탓이라 다시 누르면 이어 한다)."""
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"])
    sf = _upload_voice(client, sf)
    source = sf["options"]["voice"]["source"]
    _fake_process(monkeypatch, words, end, before=lambda: fail_commit.update(armed=True))
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "예상하지 못한 오류" in row.error and not row.voice_path
    assert not (_root() / voice.output_for(source)).exists()
    assert (_root() / source).is_file() and row.options["voice"]["source"] == source


def test_ai_voice_commit_failure_keeps_old_voice(client, monkeypatch, fail_commit):
    """AI 음성을 다시 만들다 저장 커밋이 실패하면 예전 목소리 파일은 남고 새 파일은 지운다. 잘 되면 커밋 뒤에 예전 것을 지운다."""
    get_settings().shortform_tts_provider = "fake"
    sf = _act(client, _to_voice_wait(client), "render", voice_mode="ai")
    assert worker.process_shortform() is True
    old = _row(sf["id"]).voice_path
    assert old.endswith(".wav") and (_root() / old).is_file()

    real = providers.make_voice

    def speak_then_break(text):
        result = real(text)
        fail_commit["armed"] = True
        return result

    monkeypatch.setattr(providers, "make_voice", speak_then_break)
    _set(sf["id"], status=models.SF_VOICE_WAIT)
    _act(client, _get(client, sf["id"]), "render", voice_mode="ai")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and row.voice_path == old and (_root() / old).is_file()
    assert [p.name for p in jobs.shortform_dir(sf["id"]).glob("voice-*")] == [Path(old).name]
    assert len(_usage(sf["id"])) == 2  # 버린 결과도 쓴 돈은 적었다

    monkeypatch.setattr(providers, "make_voice", real)
    _act(client, _get(client, sf["id"]), "render", voice_mode="ai")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.voice_path != old and (_root() / row.voice_path).is_file() and not (_root() / old).exists()


def test_rerender_removes_old_video_after_commit_and_keeps_it_on_failure(client, monkeypatch, fail_commit):
    made = _fake_render(monkeypatch)
    sf = _render_none(client, _to_voice_wait(client))
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    first = made[-1]
    assert _row(sf["id"]).video_path == first

    sf = _act(client, _get(client, sf["id"]), "back", to="voice")
    assert sf["has_video"] and sf["old_video"] and (_root() / first).is_file()  # 새 영상이 나올 때까지 예전 영상으로 둔다(#145)
    sf = _render_none(client, sf, again=True)
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    second = made[-1]
    assert _row(sf["id"]).video_path == second and (_root() / second).is_file()
    assert not (_root() / first).exists()  # ⑦ 다시 만들면 예전 영상은 지운다

    _fake_render(monkeypatch, before=lambda: fail_commit.update(armed=True))
    sf = _act(client, _get(client, sf["id"]), "back", to="voice")
    _render_none(client, sf, again=True)
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    row = _row(sf["id"])
    assert row.video_path == second and (_root() / second).is_file()  # 커밋이 실패하면 예전 영상은 그대로
    assert [p.name for p in jobs.shortform_dir(sf["id"]).glob("video-*")] == [Path(second).name]  # 새 영상은 지웠다


def test_changing_picture_in_final_review_keeps_old_video_until_the_new_one(client, monkeypatch):
    made = _fake_render(monkeypatch)
    sf = _render_none(client, _to_voice_wait(client))
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    assert (_root() / made[-1]).is_file()
    sf = _get(client, sf["id"])
    response = client.post(f"/api/shortforms/{sf['id']}/scenes/1/card", json={"base_updated_at": sf["updated_at"]})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == models.SF_VOICE_WAIT and response.json()["old_video"]
    assert (_root() / made[-1]).is_file()
    _render_none(client, _get(client, sf["id"]))
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    assert (_root() / made[-1]).is_file() and not (_root() / made[-2]).exists()


# ---------- ④ 실패 때 원본 ----------

@pytest.mark.parametrize("failure", [
    clip_voice.VoiceError("서버에 ffmpeg가 없어 목소리를 쓸 수 없어요."),
    clip_voice.VoiceError("목소리 처리가 너무 오래 걸렸어요. 더 짧게 올려 주세요."),
    RuntimeError("워커가 예상 못 한 오류"),
])
def test_server_side_voice_failure_keeps_uploaded_source(client, monkeypatch, failure):
    sf = _upload_voice(client, _to_voice_wait(client))
    source = sf["options"]["voice"]["source"]

    def broken(src, m4a):
        m4a.parent.mkdir(parents=True, exist_ok=True)
        m4a.write_bytes(b"half")  # 뽑다 만 소리
        raise failure

    monkeypatch.setattr(voice, "process", broken)
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and row.error.startswith("목소리를 준비하지 못 했어요.")
    assert (_root() / source).is_file() and row.options["voice"]["source"] == source
    assert not (_root() / voice.output_for(source)).exists()
    _act(client, _get(client, sf["id"]), "render")  # 고친 뒤 다시 누르면 같은 원본으로 이어 한다


def test_user_file_failure_removes_uploaded_source(client, monkeypatch):
    sf = _upload_voice(client, _to_voice_wait(client))
    source = sf["options"]["voice"]["source"]

    def broken(src, m4a):
        raise clip_voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요. 소리가 든 파일인지 확인해 주세요. (원문: x)")

    monkeypatch.setattr(voice, "process", broken)
    _act(client, sf, "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "소리를 뽑지 못했어요" in row.error
    assert not (_root() / source).exists() and "source" not in row.options["voice"]
    assert voice.user_file_fault(clip_voice.VoiceError("목소리 파일에서 소리를 뽑지 못했어요."))
    assert not voice.user_file_fault(clip_voice.VoiceError("서버에 ffmpeg가 없어 목소리를 쓸 수 없어요."))


def test_worker_crash_while_closing_keeps_source(client, monkeypatch):
    """준비 단계에서 터져 _close_crashed로 닫혀도 올린 원본은 남는다."""
    sf = _upload_voice(client, _to_voice_wait(client))
    source = sf["options"]["voice"]["source"]
    _act(client, sf, "render")

    def broken_prepare(self, session, sf_row):
        raise RuntimeError("준비 중 터짐")

    monkeypatch.setattr(jobs.VoiceStep, "prepare", broken_prepare)
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and (_root() / source).is_file()


# ---------- ⑤ 목소리 경고 기억 ----------

def test_warning_remembered_per_voice_and_script(client, monkeypatch):
    sf = _to_voice_wait(client)
    words, end = _heard(sf["scenes"], wrong=True)
    _fake_process(monkeypatch, words, end)
    _act(client, _upload_voice(client, sf), "render")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "대본과 많이 달라요" in row.error
    assert row.options["voice"]["warned_script"] == jobs.script_key(row.scenes)

    _act(client, _get(client, sf["id"]), "render")  # 같은 목소리·같은 대본이면 그대로 만든다
    assert worker.process_shortform() is True
    assert _row(sf["id"]).status == models.SF_RENDER_QUEUED

    scenes = [dict(s) for s in _row(sf["id"]).scenes]
    scenes[0]["text"] = "대본을 고쳤어요"
    _set(sf["id"], status=models.SF_VOICE_WAIT, scenes=scenes, error="")
    _act(client, _get(client, sf["id"]), "render", 409)  # 문장이 바뀌었으니 먼저 묻는다(#152)
    sf = _get(client, sf["id"])
    response = client.post(f"/api/shortforms/{sf['id']}/render", json={"base_updated_at": sf["updated_at"], "keep_voice": True})
    assert response.status_code == 200, response.text  # [그래도 만들기]: 대본을 고치면 다시 경고한다
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_VOICE_WAIT and "대본과 많이 달라요" in row.error


def test_voice_change_clears_only_voice_messages(client):
    sf = _to_voice_wait(client)
    render_error = "영상을 만들지 못 했어요. 장면 1의 영상 조각을 읽지 못했어요. 다른 파일로 올려 주세요."
    _set(sf["id"], error=render_error)
    sf = _upload_voice(client, _get(client, sf["id"]))
    assert sf["error"] == render_error  # 영상 만들기 실패 문구는 남긴다

    _set(sf["id"], error="목소리를 준비하지 못 했어요. 올린 목소리 파일이 없어요.")
    response = client.delete(f"/api/shortforms/{sf['id']}/voice")
    assert response.status_code == 200 and response.json()["error"] == ""

    warning = "녹음이 대본과 많이 달라요(대본 글자 20%만 맞았어요)."
    _set(sf["id"], error=warning, options={**(_row(sf["id"]).options or {}), "voice": {"mode": "upload", "warning": warning}})
    sf = _upload_voice(client, _get(client, sf["id"]))
    assert sf["error"] == ""


# ---------- ⑥ 목소리 없이 ----------

def _put_video(shortform_id: int, n: int, seconds: float) -> None:
    """장면 n에 길이 seconds의 영상 조각을 붙인다(파일 검사 없이 줄만)."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        for asset in sf.assets:
            if asset.scene_no == n:
                asset.status = models.SF_ASSET_REJECTED
        sf.assets.append(models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_UPLOAD_VIDEO, status=models.SF_ASSET_DONE,
                                               provider="upload", path=f"shortforms/{shortform_id}/scene-{n}-x.mp4",
                                               seconds=seconds))
        session.commit()


def test_no_voice_video_scene_uses_clip_length(client):
    sf = _to_voice_wait(client)
    _put_video(sf["id"], 1, 8.0)
    _render_none(client, _get(client, sf["id"]))
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED
    seconds = [scene["seconds"] for scene in row.scenes]
    paced = voice.paced_seconds(row.scenes)
    slow = [round(p * style_explain.SLOW, 2) for p in paced]  # 그림 장면은 읽는 속도 × 1.2(이슈 #94, 저장값에서 곱함)
    assert seconds[0] == 8.0 and seconds[1:] == slow[1:]  # 그림 화면의 '잘림' 경고와 실제 영상이 같게
    assert row.options["voice"]["note"] == ""
    data = jobs.RenderJob(row.id, row.scenes, {1: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, "x.mp4", 8.0)}, "", None)
    assert sf_render.timing(data, 0.0)[0][0] == 8.0  # 영상 만들기도 같은 길이


def test_no_voice_long_total_warns_but_continues(client):
    sf = _to_voice_wait(client)
    _put_video(sf["id"], 1, 59.0)
    _put_video(sf["id"], 2, 75.0)  # 60초 상한
    _render_none(client, _get(client, sf["id"]))
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED  # 막지는 않는다
    assert [scene["seconds"] for scene in row.scenes][:2] == [59.0, limits.TOTAL_MAX]
    assert "60초보다 길어요" in row.options["voice"]["note"]
    assert jobs.unvoiced_note([30.0, 30.0]) == ""


# ---------- ⑦ 영상 파일 정리 ----------

def test_stamp_never_repeats():
    stamps = {jobs.new_stamp() for _ in range(200)}
    assert len(stamps) == 200
    assert all(re.fullmatch(r"\d+-[0-9a-f]{8}", stamp) for stamp in stamps)


def test_dropped_render_result_is_removed(client, monkeypatch):
    sf = _render_none(client, _to_voice_wait(client))
    made = _fake_render(monkeypatch, before=lambda: _set(sf["id"], status=models.SF_VOICE_WAIT))
    assert _run(sf["id"]) == models.SF_VOICE_WAIT  # 목소리 걸음 → 영상 걸음 중 되돌림
    assert made and not (_root() / made[-1]).exists()
    assert not _row(sf["id"]).video_path


def test_recover_sweeps_render_leftovers_only():
    folder = _root() / "shortforms" / "9001"
    (folder / "work-123-abcd1234").mkdir(parents=True)
    (folder / "work-123-abcd1234" / "sf-card-1.png").write_bytes(b"x")
    (folder / "video-123-abcd1234.mp4.part").write_bytes(b"x")
    keep = [folder / "video-122-ffff0000.mp4", folder / "scene-1-0123456789.mp4.part", folder / "voice" / "src-a.wav"]
    for path in keep:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    worker.recover_interrupted()
    assert not (folder / "work-123-abcd1234").exists() and not (folder / "video-123-abcd1234.mp4.part").exists()
    assert all(path.is_file() for path in keep)  # 다 만든 영상, 올리는 중인 조각, 목소리는 둔다


# ---------- ⑧ 렌더·변환 실패 ----------

def _picture(shortform_id: int) -> str:
    folder = jobs.shortform_dir(shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "scene-1-pic.jpg"
    Image.new("RGB", (1080, 1920), (90, 120, 160)).save(path, "JPEG")
    return path.relative_to(_root()).as_posix()


def _leftovers(shortform_id: int) -> list[str]:
    folder = jobs.shortform_dir(shortform_id)
    return sorted(p.name for p in folder.iterdir() if p.name.startswith("work-") or p.name.endswith(".part"))


def test_render_failure_cleans_part_and_workdir_with_plain_message(monkeypatch):
    seen = {}

    def broken(inputs, music, out, workdir, look, sound, voice):
        seen["out"], seen["workdir"] = out, workdir
        out.write_bytes(b"half")
        (workdir / "frame.png").write_bytes(b"x")
        raise clip_render.RenderError("영상을 만들다 멈췄어요. 잠시 뒤 다시 해 주세요.")

    monkeypatch.setattr(sf_render.clip_render, "render", broken)
    data = jobs.RenderJob(7001, [{"n": 1, "text": "물은 왜 흐를까요", "seconds": 2.0}],
                          {1: jobs.Visual(models.SF_ASSET_UPLOAD, _picture(7001), 0.0)}, "", None)
    with pytest.raises(AIError) as caught:
        sf_render.render_job(data)
    assert str(caught.value) == "영상을 만들다 멈췄어요. 잠시 뒤 다시 해 주세요."
    assert re.fullmatch(r"video-\d+-[0-9a-f]{8}\.mp4\.part", seen["out"].name)  # ⑦ 이름에 uuid
    assert seen["workdir"].name == "work-" + seen["out"].name.removeprefix("video-").removesuffix(".mp4.part")
    assert _leftovers(7001) == []


def test_convert_failure_cleans_up_with_plain_message(monkeypatch):
    folder = jobs.shortform_dir(7002)
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / "scene-1-clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    info = media.ProbeInfo(seconds=5.0, width=1080, height=1920, has_video=True, has_audio=False, transfer="", codec="hevc")
    monkeypatch.setattr(sf_render.media, "probe", lambda path, timeout=60: info)

    def broken_convert(src, out, thumb, timeout):
        out.write_bytes(b"half")
        raise media.ConvertError("영상을 H.264로 바꾸지 못했어요.")

    monkeypatch.setattr(sf_render.media, "convert", broken_convert)
    data = jobs.RenderJob(7002, [{"n": 1, "text": "물은 왜 흐를까요", "seconds": 2.0}],
                          {1: jobs.Visual(models.SF_ASSET_UPLOAD_VIDEO, clip.relative_to(_root()).as_posix(), 5.0)}, "", None)
    with pytest.raises(AIError) as caught:
        sf_render.render_job(data)
    assert str(caught.value).startswith("장면 1의 영상 조각을 바꾸지 못했어요.")
    assert "Traceback" not in str(caught.value)
    assert _leftovers(7002) == [] and clip.is_file()  # 원본 조각은 그대로


def test_render_failure_through_worker_shows_plain_message(client, monkeypatch):
    def broken(inputs, music, out, workdir, look, sound, voice):
        out.write_bytes(b"half")
        raise clip_render.RenderError("영상을 만들다 멈췄어요.")

    monkeypatch.setattr(sf_render.clip_render, "render", broken)
    sf = _to_voice_wait(client)
    relative = _picture(sf["id"])
    with SessionLocal() as session:  # 장면 그림을 올린 그림으로 바꾼다(글꼴 없이도)
        row = session.get(models.Shortform, sf["id"])
        for asset in row.assets:
            asset.status = models.SF_ASSET_REJECTED
        for n in jobs.scene_numbers(row):
            row.assets.append(models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_UPLOAD, status=models.SF_ASSET_DONE,
                                                    provider="upload", path=relative))
        session.commit()
    _render_none(client, _get(client, sf["id"]))
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    row = _row(sf["id"])
    assert row.error == "영상을 만들지 못 했어요. 영상을 만들다 멈췄어요."
    assert _leftovers(sf["id"]) == [] and not row.video_path


def test_usage_recorded_on_save_when_immediate_charge_fails(client, monkeypatch):
    """바로 적기(charge)가 실패하면 저장할 때 같은 트랜잭션에서 한 번 적는다(돈 기록을 잃지 않게)."""
    sf = _gen_image_script(client)

    def broken_charge(shortform_id, owner_id, result):
        raise RuntimeError("DB 잠깐 끊김")

    monkeypatch.setattr(jobs, "charge", broken_charge)
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    usage = _usage(sf["id"])
    assert len(usage) == 1 and usage[0].cost_usd == providers.FAKE_IMAGE_USD
    assert _row(sf["id"]).cost_usd == pytest.approx(providers.FAKE_IMAGE_USD)


def test_worker_lock_wait_gives_plain_reason(client, monkeypatch):
    sf = _gen_image_script(client)

    def busy(session):
        raise budget.LockBusy("다른 요청이 숏폼 상한을 확인하는 중이에요. 잠시 뒤 다시 해 주세요.")

    monkeypatch.setattr(budget, "lock", busy)
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    row = _row(sf["id"])
    failed = [a for a in row.assets if a.kind == models.SF_ASSET_GEN_IMAGE]
    assert failed[0].status == models.SF_ASSET_FAILED and "잠시 뒤" in failed[0].error
    assert "예상하지 못한" not in failed[0].error and not _usage(sf["id"])
