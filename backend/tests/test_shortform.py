"""숏폼 뼈대(이슈 #71, docs/tasks/shortform-design.md 3-3·3-4·5절): 상태 바꾸기 규칙, 승인 ①②③, 되돌리기·그만두기,
내 것/남의 것, 덮어쓰기 방지, 워커 한 걸음, 멈춘 작업 되돌리기, 월 상한·하루 편 수 상한, fake 제공자.

바깥 AI는 부르지 않는다(AI_PROVIDER=fake, 그림·음성 제공자는 none 또는 fake). 영상 만들기(이슈 #5)는 자리만 있어 바꿔 끼운다.
"""

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models, worker
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import budget, jobs, providers, review, states
from app.timeutil import now as utc_now

HUMAN_OR_END = set(states.HUMAN) | {models.SF_APPROVED, models.SF_CANCELLED}


@pytest.fixture(autouse=True)
def _shortform_env(monkeypatch):
    """하루 상한을 넉넉히, 제공자는 기본(none), 비용 기록은 비우고 시작. 끝나면 남은 숏폼을 그만둠으로(다른 테스트의 워커가 집지 않게)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_monthly_budget_krw", 30000)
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


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _other_user_id() -> int:
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "sfother"))
        if user is None:
            user = models.User(username="sfother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        return user.id


def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _row(shortform_id: int) -> models.Shortform:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        _ = list(row.assets)
        session.expunge_all()
        return row


def _run(shortform_id: int, limit: int = 40) -> str:
    """사람 차례(또는 끝)가 될 때까지 워커 걸음을 돌린다. 걸음마다 한 번만 하는지 세려고 걸음 수도 본다."""
    for _ in range(limit):
        status = _row(shortform_id).status
        if status in HUMAN_OR_END:
            return status
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _create(client: TestClient, **data) -> dict:
    response = client.post("/api/shortforms", json={"seed": "육교", **data})
    assert response.status_code == 201, response.text
    return response.json()


def _act(client: TestClient, sf: dict, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _get(client: TestClient, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _to_script_review(client: TestClient) -> dict:
    sf = _create(client)  # 기본 길: 주제 한 줄로 [시작]
    assert sf["status"] == models.SF_RESEARCH_QUEUED and sf["topic_approved_at"]
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    return _get(client, sf["id"])


def _usage_count() -> int:
    with SessionLocal() as session:
        return len(list(session.scalars(select(models.AiUsage))))


# ---------- 상태 규칙 ----------

def test_every_status_has_rules_and_labels():
    assert set(states.FORWARD) == set(models.SF_STATUSES)
    assert set(states.LABELS) == set(models.SF_STATUSES)
    assert set(states.QUEUED_TO_WORKING.values()) == set(jobs.STEPS)
    assert set(states.DONE_NEXT) == set(states.FAIL_BACK) == set(states.WORKING)
    assert set(states.PAID) <= set(states.AFTER_SCRIPT)  # 돈 드는 상태는 모두 승인 ② 뒤
    assert all(len(s) <= 20 for s in models.SF_STATUSES)  # status 칸 길이


@pytest.mark.parametrize("paid", states.PAID)
def test_paid_states_need_script_approval(paid):
    """설계 3-4 마지막 줄: 승인 ② 전에는 돈 드는 상태에 못 들어간다. 어느 상태에서 가려 해도 막힌다."""
    for current in models.SF_STATUSES:
        sf = models.Shortform(status=current, topic_approved_at=utc_now(), script_approved_at=None)
        with pytest.raises(states.StateError):
            states.move(sf, paid)


def test_approve_needs_right_status_and_back_clears_approvals():
    sf = models.Shortform(status=models.SF_SCRIPT_REVIEW)
    with pytest.raises(states.StateError):
        states.approve(sf, "topic")
    assert sf.topic_approved_at is None
    for status in states.TOPIC_STAGE:  # 후보를 기다리는 중에도 주제로 시작할 수 있다
        sf = models.Shortform(status=status)
        states.approve(sf, "topic")
        assert sf.status == models.SF_RESEARCH_QUEUED and sf.topic_approved_at
    sf = models.Shortform(status=models.SF_TOPIC_QUEUED)
    sf.status = models.SF_SCRIPT_REVIEW
    sf.topic_approved_at = utc_now()
    states.approve(sf, "script")
    assert sf.status == models.SF_ASSETS_QUEUED and sf.script_approved_at
    sf.status = models.SF_FINAL_REVIEW
    sf.final_approved_at = utc_now()
    states.move(sf, models.SF_VOICE_WAIT)  # 그림·목소리로 돌아가면 ③만 풀린다
    assert sf.final_approved_at is None and sf.script_approved_at is not None
    states.move(sf, models.SF_SCRIPT_REVIEW)  # 대본으로 돌아가면 ②가 풀린다
    assert sf.script_approved_at is None and sf.topic_approved_at is not None
    with pytest.raises(states.StateError):
        states.move(sf, models.SF_ASSETS_QUEUED)
    states.move(sf, models.SF_CANCELLED)
    with pytest.raises(states.StateError):
        states.move(sf, models.SF_TOPIC_WAIT)  # 그만둔 것은 다시 열지 않는다


# ---------- 흐름 ----------

def test_start_with_own_topic_skips_candidates(client):
    """12-21 사용자 결정: 기본 길은 떠오른 주제 한 줄 → [시작](= 승인 ①) → 바로 조사. AI 후보 단계를 거치지 않는다."""
    assert client.post("/api/shortforms", json={"seed": "  "}).status_code == 422
    sf = _create(client, seed="양말은 왜 한 짝만 사라질까", angle="why")
    assert sf["status"] == models.SF_RESEARCH_QUEUED and sf["topic_approved_at"] and sf["candidates"] == []
    assert (sf["topic"], sf["title"], sf["angle"]) == ("양말은 왜 한 짝만 사라질까", "양말은 왜 한 짝만 사라질까", "why")
    assert sf["can_edit"] and sf["owner"]
    assert worker.process_shortform() is True  # 한 번에 한 걸음: 조사만
    assert _get(client, sf["id"])["status"] == models.SF_SCRIPT_QUEUED


def test_fake_flow_upload_and_card_costs_nothing(client, monkeypatch):
    """새 유료 키 없이(그림·음성 제공자 none): 글자 카드·올린 영상 조각 → 승인 ② 뒤 바로 그림·목소리 고르기, 0원.
    AI 주제 후보 길(고를 수 있는 길)도 같이 지난다."""
    sf = _create(client, suggest=True)
    assert sf["status"] == models.SF_TOPIC_QUEUED
    assert worker.process_shortform() is True  # 한 번에 한 걸음
    sf = _get(client, sf["id"])
    assert sf["status"] == models.SF_TOPIC_WAIT and len(sf["candidates"]) == 5 and sf["next_action"] == "주제 고르기"

    sf = _act(client, sf, "approve-topic", candidate=2)
    assert sf["title"] == sf["candidates"][1]["title"] and sf["angle"] in ("myth", "fact", "why", "how")
    assert worker.process_shortform() is True
    assert _get(client, sf["id"])["status"] == models.SF_SCRIPT_QUEUED  # 조사 한 걸음만
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _get(client, sf["id"])
    assert sf["scenes"] and sf["script_blockers"] == [] and sf["research"]["claims"][0]["color"] == "green"

    # 장면 2는 사용자가 올릴 영상 조각(12-21: 1단계 화면은 생성 영상 중심), 장면 3은 올릴 그림
    scenes = [dict(scene) for scene in sf["scenes"]]
    scenes[1]["visual"] = {"kind": models.SF_ASSET_UPLOAD_VIDEO, "prompt": "장면 2 영상 지시문"}
    scenes[2]["visual"] = {"kind": models.SF_ASSET_UPLOAD, "prompt": "장면 3 그림 지시문"}
    _set(sf["id"], scenes=scenes)
    sf = _act(client, _get(client, sf["id"]), "approve-script")
    assert sf["status"] == models.SF_ASSETS_QUEUED and sf["cost_estimate_krw"] == 0
    assert worker.process_shortform() is True
    sf = _get(client, sf["id"])
    assert sf["status"] == models.SF_VOICE_WAIT  # 카드는 바로 준비, AI 그림 없음
    assert sf["missing_pictures"] == [2, 3]
    assert {a["kind"] for a in sf["assets"]} == {models.SF_ASSET_CARD}
    assert _usage_count() == 0

    assert "2, 3" in _act(client, sf, "render", 409)["detail"]  # 그림·영상 빠짐
    with SessionLocal() as session:  # 올리기 API는 이슈 #3. 올린 영상 조각(길이 모름)과 그림을 직접 넣는다
        session.add(models.ShortformAsset(shortform_id=sf["id"], scene_no=2, kind=models.SF_ASSET_UPLOAD_VIDEO,
                                          status=models.SF_ASSET_DONE, path="shortforms/x/cut.mp4"))
        session.add(models.ShortformAsset(shortform_id=sf["id"], scene_no=3, kind=models.SF_ASSET_UPLOAD,
                                          status=models.SF_ASSET_DONE, path="shortforms/x/up.png"))
        session.commit()
    sf = _get(client, sf["id"])
    assert sf["missing_pictures"] == [2]  # 영상 조각은 길이가 있어야 쓸 수 있다
    with SessionLocal() as session:
        video = session.scalar(select(models.ShortformAsset).where(
            models.ShortformAsset.kind == models.SF_ASSET_UPLOAD_VIDEO))
        video.seconds = 5.0
        session.commit()
    sf = _get(client, sf["id"])
    assert sf["missing_pictures"] == []
    response = _act(client, sf, "render", 409)  # 목소리 파일 없음
    assert "목소리 파일" in response["detail"]
    assert "AI 음성" in _act(client, sf, "render", 409, voice_mode="ai")["detail"]  # tts none
    _set(sf["id"], voice_path="shortforms/x/voice.m4a", voice_seconds=55.0)
    sf = _act(client, _get(client, sf["id"]), "render")
    assert sf["status"] == models.SF_VOICE_QUEUED and sf["options"]["voice"]["mode"] == "upload"

    seen = {}

    def fake_render(data):
        seen["visuals"] = data.visuals
        return "shortforms/x/video.mp4", 58.0

    monkeypatch.setattr(jobs, "render_video", fake_render)
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    assert set(seen["visuals"]) == {s["n"] for s in sf["scenes"]}
    assert seen["visuals"][2].is_video and seen["visuals"][2].seconds == 5.0 and not seen["visuals"][3].is_video
    sf = _get(client, sf["id"])
    assert sf["has_video"] and sf["video_seconds"] == 58.0
    sf = _act(client, sf, "approve-final")
    assert sf["status"] == models.SF_APPROVED and sf["final_approved_at"] and sf["cost_usd"] == 0
    assert _usage_count() == 0


def test_render_slot_not_ready_goes_back_to_voice_wait(client):
    sf = _to_script_review(client)
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert "목소리 파일이 없어요" in sf["error"] and sf["script_approved_at"]


def test_candidates_are_optional_and_can_be_skipped(client):
    """AI 후보는 고를 수 있는 길. 후보를 기다리는 중에도 직접 쓴 주제로 바로 시작할 수 있다(후보 결과는 버림)."""
    sf = _create(client, seed="", suggest=True)
    assert sf["status"] == models.SF_TOPIC_QUEUED
    claimed = jobs.claim_next()
    assert claimed == (sf["id"], models.SF_TOPIC_WORKING)
    _act(client, _get(client, sf["id"]), "approve-topic", 422)  # 주제·제목 없음
    sf = _act(client, _get(client, sf["id"]), "approve-topic", topic="잠은 왜 올까", title="잠이 오는 이유", angle="why")
    assert sf["status"] == models.SF_RESEARCH_QUEUED
    worker._run_guarded(worker._ShortformJob(*claimed))  # 끝난 후보 결과는 버린다
    sf = _get(client, sf["id"])
    assert sf["candidates"] == [] and sf["status"] == models.SF_RESEARCH_QUEUED
    assert (sf["topic"], sf["title"], sf["angle"]) == ("잠은 왜 올까", "잠이 오는 이유", "why")
    sf = _act(client, sf, "back", to="topic")
    sf = _act(client, sf, "topics")  # 후보 다시 받기
    assert _run(sf["id"]) == models.SF_TOPIC_WAIT and len(_get(client, sf["id"])["candidates"]) == 5


def test_non_fake_ai_provider_fails_back_with_reason(client, monkeypatch):
    """codex인데 실행기(Codex CLI)를 못 쓰면 조사 걸음이 까닭을 남기고 주제 고르기로 돌아간다."""
    monkeypatch.setattr(get_settings(), "ai_provider", "codex")
    monkeypatch.setattr(get_settings(), "codex_bin", "codex-missing-for-test")  # 진짜 Codex를 부르지 않게
    sf = _create(client)
    assert _run(sf["id"]) == models.SF_TOPIC_WAIT
    sf = _get(client, sf["id"])
    assert "Codex CLI" in sf["error"] and sf["research"] == {} and sf["topic_approved_at"] is None
    sf = _act(client, sf, "approve-topic", topic=sf["topic"], title=sf["title"])  # 주제는 남아 있어 다시 시작할 수 있다
    assert sf["status"] == models.SF_RESEARCH_QUEUED


# ---------- 승인 ②와 돈 ----------

def test_worker_refuses_paid_step_without_script_approval(client):
    """손으로 DB를 고쳐 승인 없이 그림 대기에 넣어도 워커가 그림을 만들지 않는다(돈 드는 호출 0번)."""
    get_settings().shortform_image_provider = "fake"
    sf = _to_script_review(client)
    scenes = [{**s, "visual": {"kind": models.SF_ASSET_GEN_IMAGE, "prompt": "그림"}} for s in sf["scenes"]]
    _set(sf["id"], scenes=scenes, status=models.SF_ASSETS_QUEUED, script_approved_at=None)
    assert worker.process_shortform() is False  # 집지 않고 사람 단계로 돌려놓는다(할 걸음이 없다)
    row = _row(sf["id"])
    assert row.status == models.SF_SCRIPT_REVIEW and "승인" in row.error
    assert row.assets == [] and _usage_count() == 0
    # 하는 중 상태에서 바로 걸음을 시작해도(집기를 건너뜀) 걸음이 다시 막는다
    _set(sf["id"], status=models.SF_ASSETS_WORKING)
    worker._run_guarded(worker._ShortformJob(sf["id"], models.SF_ASSETS_WORKING))
    row = _row(sf["id"])
    assert row.status == models.SF_SCRIPT_REVIEW and row.assets == [] and _usage_count() == 0


def test_gen_image_blocked_when_provider_none(client):
    sf = _to_script_review(client)
    scenes = [dict(s) for s in sf["scenes"]]
    scenes[0]["visual"] = {"kind": models.SF_ASSET_GEN_IMAGE, "prompt": "육교 그림, 글자 없음"}
    _set(sf["id"], scenes=scenes)
    sf = _get(client, sf["id"])
    assert providers.IMAGE_OFF in sf["script_blockers"]
    assert "SHORTFORM_IMAGE_PROVIDER=none" in _act(client, sf, "approve-script", 409)["detail"]
    get_settings().shortform_image_provider = "gemini"  # 아직 없음: 까닭이 다르다
    assert "아직 만들지 않았어요" in _act(client, sf, "approve-script", 409)["detail"]
    assert _row(sf["id"]).script_approved_at is None


def test_fake_image_one_per_step_records_usage(client):
    """AI 그림 장면과 글자 카드 장면(배경 그림, 이슈 #114) 모두 한 걸음에 한 장씩, 예상 값·쓴 돈에 같이 센다."""
    get_settings().shortform_image_provider = "fake"
    sf = _to_script_review(client)
    scenes = [dict(s) for s in sf["scenes"]]
    for index in (0, 2):
        scenes[index]["visual"] = {"kind": models.SF_ASSET_GEN_IMAGE, "prompt": f"그림 {index}"}
    _set(sf["id"], scenes=scenes)
    count = len(scenes)  # 나머지는 글자 카드(가짜 대본): 카드도 배경 그림을 그린다
    sf = _act(client, _get(client, sf["id"]), "approve-script")
    assert sf["cost_estimate_krw"] == budget.usd_to_krw(count * providers.FAKE_IMAGE_USD)
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_ASSETS_QUEUED  # 한 장 하고 줄로 돌아감
    assert sorted(a.status for a in row.assets) == ["done"] + ["queued"] * (count - 1)
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    row = _row(sf["id"])
    made = [a for a in row.assets if a.kind == models.SF_ASSET_GEN_IMAGE]
    assert len(made) == 2 and all(a.status == "done" and a.ai_generated and a.path for a in made)
    assert all((Path(get_settings().upload_dir) / a.path).is_file() for a in made)
    drawn = [a for a in row.assets if a.kind == models.SF_ASSET_CARD]
    assert len(drawn) == count - 2 and all(a.status == "done" and a.ai_generated and a.path and not a.error for a in drawn)
    for card in drawn:  # 배경 그림과 그 위에 그린 카드 PNG가 따로 있다
        background = jobs.card_background(row, card)
        assert background and (Path(get_settings().upload_dir) / background).is_file()
        assert (Path(get_settings().upload_dir) / card.path).is_file() and card.path != background
    assert _usage_count() == count and abs(row.cost_usd - count * providers.FAKE_IMAGE_USD) < 1e-9
    with SessionLocal() as session:
        assert abs(budget.month_spent_usd(session) - count * providers.FAKE_IMAGE_USD) < 1e-9


def test_monthly_budget_blocks_paid_steps(client, monkeypatch):
    get_settings().shortform_image_provider = "fake"
    sf = _to_script_review(client)
    scenes = [{**s, "visual": {"kind": models.SF_ASSET_GEN_IMAGE, "prompt": "그림"}} for s in sf["scenes"]]
    _set(sf["id"], scenes=scenes)
    monkeypatch.setattr(get_settings(), "shortform_monthly_budget_krw", 100)
    assert "상한" in _act(client, _get(client, sf["id"]), "approve-script", 409)["detail"]
    # 승인 뒤 상한이 줄면 워커가 그 장을 만들지 않고 실패로 둔다(돈 0)
    monkeypatch.setattr(get_settings(), "shortform_monthly_budget_krw", 30000)
    _act(client, _get(client, sf["id"]), "approve-script")
    monkeypatch.setattr(get_settings(), "shortform_monthly_budget_krw", 0)
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    row = _row(sf["id"])
    assert all(a.status == "failed" and "상한" in a.error for a in row.assets)
    assert _usage_count() == 0


def test_budget_counts_this_kst_month_only():
    now = utc_now()
    with SessionLocal() as session:
        budget.record(session, owner_id=None, ref_id=None, provider="fake", model="m", unit="image", quantity=1, cost_usd=1.0)
        old = budget.record(session, owner_id=None, ref_id=None, provider="fake", model="m", unit="image", quantity=1,
                            cost_usd=5.0)
        old.created_at = budget.month_start(now) - timedelta(seconds=1)  # 지난달 마지막 순간(한국 시간)
        session.commit()
        assert budget.month_spent_usd(session, now) == 1.0
        assert budget.month_spent_krw(session, now) == 1450
        get_settings().shortform_monthly_budget_krw = 2000
        try:
            assert budget.budget_left_krw(session, now) == 550
            assert budget.spend_reason(session, 0.3, now) == ""
            assert "상한" in budget.spend_reason(session, 0.5, now)
            assert budget.spend_reason(session, 0.0, now) == ""  # 0원은 언제나
            with pytest.raises(budget.BudgetError):
                budget.check_spend(session, 1.0, now)
        finally:
            get_settings().shortform_monthly_budget_krw = 30000
    kst_start = budget.month_start(now).astimezone(budget.KST)
    assert (kst_start.day, kst_start.hour, kst_start.minute) == (1, 0, 0)


def test_no_daily_limit(client):
    """하루 편 수 제한은 없다(12-21 사용자 결정). 몇 편이든 새로 시작할 수 있고 usage에 하루 칸이 없다."""
    for _ in range(5):
        _create(client, suggest=False)
    assert client.post("/api/shortforms", json={"seed": "여섯째"}).status_code == 201
    usage = client.get("/api/shortforms/usage").json()
    assert "today_started" not in usage and "daily_max" not in usage and "start_blocked" not in usage


def test_usage_endpoint_shows_off_reasons(client):
    usage = client.get("/api/shortforms/usage").json()
    assert usage["budget_krw"] == 30000 and usage["left_krw"] == 30000 and usage["month_spent_krw"] == 0
    assert usage["image_off"] == providers.IMAGE_OFF and usage["tts_off"] == providers.TTS_OFF


def _paid_on(client) -> bool:
    return client.get("/api/shortforms/usage").json()["paid_on"]


def test_usage_paid_on_false_when_off_codex_or_gemini_not_ready(client, monkeypatch):
    """유료 AI를 안 쓰는 동안(꺼짐·구독 codex·gemini 준비 안 됨)에는 쓴 돈 칸을 숨긴다(paid_on false)."""
    settings = get_settings()
    assert _paid_on(client) is False  # 둘 다 none
    monkeypatch.setattr(settings, "shortform_image_provider", "gemini")
    monkeypatch.setattr(settings, "shortform_tts_provider", "gemini")
    assert _paid_on(client) is False  # gemini는 아직 준비 안 됨(off_reason이 비지 않음)
    monkeypatch.setattr(settings, "shortform_image_provider", "codex")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    monkeypatch.setattr(providers, "image_off_reason", lambda: "")  # 구독이 켜져 있어도 돈은 안 든다
    assert _paid_on(client) is False


def test_usage_paid_on_true_when_paid_provider_ready_or_money_spent(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_tts_provider", "fake")
    assert _paid_on(client) is True  # 돈 드는 제공자가 쓸 수 있는 상태
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    assert _paid_on(client) is False
    monkeypatch.setattr(budget, "month_spent_krw", lambda session, owner_id=None: 5)
    assert _paid_on(client) is True  # 이번 달 쓴 돈이 있으면 계속 보인다


def test_ai_voice_with_fake_tts(client, monkeypatch):
    get_settings().shortform_tts_provider = "fake"
    sf = _to_script_review(client)
    _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _act(client, _get(client, sf["id"]), "render", voice_mode="ai")
    assert worker.process_shortform() is True
    row = _row(sf["id"])
    assert row.status == models.SF_RENDER_QUEUED and row.voice_path.endswith(".wav") and row.voice_seconds > 0
    assert (Path(get_settings().upload_dir) / row.voice_path).is_file()
    assert _usage_count() == 1 and row.cost_usd > 0
    _act(client, _get(client, sf["id"]), "cancel")


def test_red_or_unconfirmed_yellow_blocks_script_approval(client):
    sf = _to_script_review(client)
    research = dict(sf["research"])
    for color, confirmed, ok in (("red", True, False), ("yellow", False, False), ("", False, False), ("yellow", True, True)):
        research["claims"] = [{**research["claims"][0], "color": color, "confirmed": confirmed}]
        _set(sf["id"], research=research)
        response = _act(client, _get(client, sf["id"]), "approve-script", 200 if ok else 409)
    assert response["status"] == models.SF_ASSETS_QUEUED


# ---------- 되돌리기·그만두기·멈춘 것 ----------

def test_back_and_research_again(client):
    sf = _to_script_review(client)
    sf = _act(client, sf, "research")
    assert sf["status"] == models.SF_RESEARCH_QUEUED
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _act(client, _get(client, sf["id"]), "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _act(client, _get(client, sf["id"]), "back", to="script")
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["script_approved_at"] is None
    sf = _act(client, sf, "back", to="topic")
    assert sf["status"] == models.SF_TOPIC_WAIT and sf["topic_approved_at"] is None
    _act(client, sf, "back", 409, to="voice")  # 앞으로는 못 간다


def test_cancel_while_working_drops_result(client):
    sf = _create(client)
    claimed = jobs.claim_next()
    assert claimed == (sf["id"], models.SF_RESEARCHING)
    sf = _act(client, _get(client, sf["id"]), "cancel")
    assert sf["status"] == models.SF_CANCELLED
    worker._run_guarded(worker._ShortformJob(*claimed))
    sf = _get(client, sf["id"])
    assert sf["status"] == models.SF_CANCELLED and sf["research"] == {}
    _act(client, sf, "cancel", 409)
    assert worker.process_shortform() is False


def test_recover_interrupted_requeues_working(client):
    sf = _create(client, suggest=False)
    _set(sf["id"], status=models.SF_SCRIPTING, topic_approved_at=utc_now())
    with SessionLocal() as session:
        session.add(models.ShortformAsset(shortform_id=sf["id"], scene_no=1, kind=models.SF_ASSET_GEN_IMAGE,
                                          status=models.SF_ASSET_WORKING))
        session.commit()
    worker.recover_interrupted()
    row = _row(sf["id"])
    assert row.status == models.SF_SCRIPT_QUEUED and row.assets[0].status == models.SF_ASSET_QUEUED
    _act(client, _get(client, sf["id"]), "cancel")
    assert _row(sf["id"]).assets[0].status == models.SF_ASSET_REJECTED


def test_delete_keeps_usage(client):
    get_settings().shortform_image_provider = "fake"
    sf = _to_script_review(client)
    scenes = [dict(s) for s in sf["scenes"]]
    scenes[0]["visual"] = {"kind": models.SF_ASSET_GEN_IMAGE, "prompt": "그림"}
    _set(sf["id"], scenes=scenes)
    _act(client, _get(client, sf["id"]), "approve-script")
    _run(sf["id"])
    folder = jobs.shortform_dir(sf["id"])
    assert folder.is_dir()
    assert client.delete(f"/api/shortforms/{sf['id']}").status_code == 204
    assert not folder.exists() and client.get(f"/api/shortforms/{sf['id']}").status_code == 404
    assert _usage_count() == len(scenes)  # 이미 쓴 돈은 남는다(AI 그림 1 + 글자 카드 배경 그림들, 이슈 #114)


def test_delete_refused_while_working(client):
    sf = _create(client)
    jobs.claim_next()
    assert client.delete(f"/api/shortforms/{sf['id']}").status_code == 409


# ---------- 내 것 / 남의 것, 덮어쓰기 ----------

def test_others_can_view_only(client):
    mine = _create(client, suggest=False)
    theirs = _create(client, suggest=False)
    _set(theirs["id"], owner_id=_other_user_id())
    ids = lambda scope: {s["id"] for s in client.get(f"/api/shortforms?scope={scope}").json()}  # noqa: E731
    assert ids("mine") == {mine["id"]} and ids("others") == {theirs["id"]} and ids("all") == {mine["id"], theirs["id"]}
    seen = _get(client, theirs["id"])
    assert seen["can_edit"] is False and seen["owner"]["display_name"] == "다른 사람"
    for action, extra in (("topics", {}), ("approve-topic", {"topic": "a", "title": "b"}), ("cancel", {}),
                          ("back", {"to": "topic"}), ("approve-script", {}), ("render", {}), ("approve-final", {})):
        _act(client, seen, action, 403, **extra)
    assert client.delete(f"/api/shortforms/{theirs['id']}").status_code == 403


def test_stale_base_updated_at_is_409(client):
    sf = _create(client)
    old = dict(sf)
    _set(sf["id"], seed="바뀜")
    response = _act(client, old, "cancel", 409)
    assert "바뀌" in response["detail"] or response["detail"]
    assert _get(client, sf["id"])["status"] == models.SF_RESEARCH_QUEUED
    _act(client, _get(client, sf["id"]), "cancel")


def test_review_estimate_counts_only_paid_things():
    sf = models.Shortform(scenes=[{"n": 1, "text": "가", "visual": {"kind": "card"}},
                                  {"n": 2, "text": "나", "visual": {"kind": "upload"}},
                                  {"n": 3, "text": "다", "visual": {"kind": "upload_video"}}], options={})
    sf.assets = []
    assert review.estimate_usd(sf) == 0.0


# ---------- 대기 줄 순서(이슈 #154) ----------

def _queued(client, seed: str) -> int:
    return _create(client, seed=seed)["id"]


def _claim() -> int:
    claimed = jobs.claim_next()
    assert claimed is not None
    return claimed[0]


def test_queue_first_waiting_goes_first_and_reports_ahead(client):
    low, high = _queued(client, "가"), _queued(client, "나")
    _set(low, status=models.SF_TOPIC_WAIT)
    _set(low, status=models.SF_RESEARCH_QUEUED)  # 번호가 작아도 나중에 줄 섰다
    assert _get(client, high)["queue_ahead"] == 0
    assert _get(client, low)["queue_ahead"] == 1
    listed = {sf["id"]: sf["queue_ahead"] for sf in client.get("/api/shortforms").json()}
    assert listed == {low: 1, high: 0}

    assert _claim() == high
    assert _get(client, high)["queue_ahead"] is None
    assert _get(client, low)["queue_ahead"] == 1  # 하는 중인 편도 앞에 있다


def test_queue_step_done_goes_to_the_back(client):
    """그림처럼 한 걸음씩 다시 줄 서는 편은 한 걸음 뒤 맨 뒤로: 번갈아 나아간다. 대기 중에 고쳐도(updated_at) 차례는 그대로."""
    low, high = _queued(client, "가"), _queued(client, "나")
    for shortform_id in (low, high):
        _set(shortform_id, status=models.SF_ASSETS_QUEUED, script_approved_at=utc_now())
    _set(low, title="대기 중에 고침", status=models.SF_ASSETS_QUEUED)
    order = []
    for _ in range(4):
        claimed = _claim()
        order.append(claimed)
        with SessionLocal() as session:
            states.move(session.get(models.Shortform, claimed), models.SF_ASSETS_QUEUED)
            session.commit()
    assert order == [low, high, low, high]


def test_queue_interrupted_keeps_its_turn_and_resent_goes_back(client):
    first, second = _queued(client, "가"), _queued(client, "나")
    assert _claim() == first
    with SessionLocal() as session:
        jobs.recover(session)  # 워커가 죽었다: 차례를 잃지 않는다
    assert _claim() == first
    with SessionLocal() as session:
        sf = session.get(models.Shortform, first)
        jobs.TopicStep().requeue(session, sf, None, RuntimeError("한도"))
        session.commit()
    assert _row(first).status == models.SF_RESEARCH_QUEUED
    assert _claim() == second


# ---------- 대기 줄 순서(이슈 #154) ----------

def _queued(client, seed: str) -> int:
    return _create(client, seed=seed)["id"]


def _claim() -> int:
    claimed = jobs.claim_next()
    assert claimed is not None
    return claimed[0]


def test_queue_first_waiting_goes_first_and_reports_ahead(client):
    low, high = _queued(client, "가"), _queued(client, "나")
    _set(low, status=models.SF_TOPIC_WAIT)
    _set(low, status=models.SF_RESEARCH_QUEUED)  # 번호가 작아도 나중에 줄 섰다
    assert _get(client, high)["queue_ahead"] == 0
    assert _get(client, low)["queue_ahead"] == 1
    listed = {sf["id"]: sf["queue_ahead"] for sf in client.get("/api/shortforms").json()}
    assert listed == {low: 1, high: 0}

    assert _claim() == high
    assert _get(client, high)["queue_ahead"] is None
    assert _get(client, low)["queue_ahead"] == 1  # 하는 중인 편도 앞에 있다


def test_queue_step_done_goes_to_the_back(client):
    """그림처럼 한 걸음씩 다시 줄 서는 편은 한 걸음 뒤 맨 뒤로: 번갈아 나아간다. 대기 중에 고쳐도 차례는 그대로."""
    low, high = _queued(client, "가"), _queued(client, "나")
    for shortform_id in (low, high):
        _set(shortform_id, status=models.SF_ASSETS_QUEUED, script_approved_at=utc_now())
    _set(low, title="대기 중에 고침", status=models.SF_ASSETS_QUEUED)
    order = []
    for _ in range(4):
        claimed = _claim()
        order.append(claimed)
        with SessionLocal() as session:
            states.move(session.get(models.Shortform, claimed), models.SF_ASSETS_QUEUED)
            session.commit()
    assert order == [low, high, low, high]


def test_queue_interrupted_keeps_its_turn_and_resent_goes_back(client):
    first, second = _queued(client, "가"), _queued(client, "나")
    assert _claim() == first
    with SessionLocal() as session:
        jobs.recover(session)  # 워커가 죽었다: 차례를 잃지 않는다
    assert _claim() == first
    with SessionLocal() as session:
        jobs.TopicStep().requeue(session, session.get(models.Shortform, first), None, RuntimeError("한도"))
        session.commit()
    assert _row(first).status == models.SF_RESEARCH_QUEUED
    assert _claim() == second
