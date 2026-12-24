"""숏폼 영상 확인에서 그림·목소리로 돌아가기, [AI 그림 전체 다시 그리기](이슈 #110).

- 돌아가기: 영상 확인 → 그림·목소리 고르기(승인 ③만 풀림, 예전 영상 비움). 완성(approved)된 편은 409.
- 전체 다시 그리기: AI 그림 장면(실패 포함)과 글자 카드 장면(배경 그림, 이슈 #114) 모두. 올린 그림·영상 조각은 건드리지 않는다.
  월 상한·그리는 동안 잠금.
- 예전 편(샷 계획 없음)은 첫 그림 걸음이 샷 계획만 채운다(대본 글은 그대로). 실패하면 샷 없이 그린다.
- 기준 그림은 새로 그린 첫 AI 그림(예전 AI 그림이 기준이 되지 않는다).

바깥 AI는 부르지 않는다(AI_PROVIDER=fake, 그림은 가짜 codex 실행 파일, 대본 모델은 ask 주입·monkeypatch).
"""

import shlex
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete

from app import models, worker
from app.ai import shortform as writer
from app.ai.base import AIError
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import assets, budget, jobs, providers, states
from app.timeutil import now as _now

HUMAN_OR_END = set(states.HUMAN) | {models.SF_APPROVED, models.SF_CANCELLED}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "codex")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    monkeypatch.setattr(settings, "shortform_image_timeout_seconds", 60)
    monkeypatch.setattr(settings, "codex_model", "")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.execute(delete(models.AiUsage))
        session.execute(delete(models.ServiceLogin))
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


class FakeCodex:
    """가짜 codex: 부를 때마다 지시문·인자를 남기고 그림 하나를 기본 자리($CODEX_HOME/generated_images)에 둔다."""

    def __init__(self, folder: Path, fail_on: str = ""):
        folder.mkdir(parents=True, exist_ok=True)
        self.log = folder / "calls"
        self.log.mkdir(exist_ok=True)
        source = folder / "source.png"
        Image.new("RGB", (936, 1664), "steelblue").save(source, "PNG")
        log = shlex.quote(str(self.log))
        fail = f'if grep -q {shlex.quote(fail_on)} "$d/prompt"; then exit 3; fi\n' if fail_on else ""
        self.bin = folder / "codex"
        self.bin.write_text(
            "#!/bin/sh\n"
            f"n=$(ls {log} | wc -l); d={log}/$n; mkdir -p \"$d\"\n"
            "for a in \"$@\"; do printf '%s\\n' \"$a\"; done > \"$d/args\"\n"
            "cat > \"$d/prompt\"\n"
            + fail +
            f'g="$CODEX_HOME/generated_images/sess-$n"; mkdir -p "$g"; cp {shlex.quote(str(source))} "$g/exec-$n.png"\n'
        )
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IEXEC)

    def calls(self) -> list[tuple[list[str], str]]:
        out = []
        for d in sorted(self.log.iterdir(), key=lambda p: int(p.name)):
            out.append(((d / "args").read_text().splitlines(), (d / "prompt").read_text()))
        return out


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    def make(fail_on: str = "") -> FakeCodex:
        fake = FakeCodex(tmp_path / f"fake-{len(list(tmp_path.glob('fake-*')))}", fail_on)
        monkeypatch.setattr(get_settings(), "codex_bin", str(fake.bin))
        return fake
    return make


def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _status(shortform_id: int) -> str:
    with SessionLocal() as session:
        return session.get(models.Shortform, shortform_id).status


def _run(shortform_id: int, limit: int = 60) -> str:
    for _ in range(limit):
        status = _status(shortform_id)
        if status in HUMAN_OR_END:
            return status
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _get(client: TestClient, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client: TestClient, sf: dict, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _live(sf: dict) -> dict[int, dict]:
    return {a["scene_no"]: a for a in sf["assets"] if a["status"] != models.SF_ASSET_REJECTED}


def _asset_path(asset_id: int) -> Path:
    with SessionLocal() as session:
        return Path(get_settings().upload_dir) / session.get(models.ShortformAsset, asset_id).path


def _voice_wait(client: TestClient, kinds: dict[int, str], shots: bool = True) -> dict:
    """대본 확인까지 가서 장면 종류를 정하고(적지 않은 장면은 글자 카드) 승인 ② → 그림을 다 그린 그림·목소리 고르기.
    shots=False면 #107 전 예전 편처럼 shot·setting이 없는 장면. 글자 카드도 샷 계획을 받는다(이슈 #114)."""
    response = client.post("/api/shortforms", json={"seed": "육교"})
    assert response.status_code == 201, response.text
    sf = response.json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _get(client, sf["id"])
    scenes = [dict(scene) for scene in sf["scenes"]]
    for index, scene in enumerate(scenes, start=1):
        kind = kinds.get(index, models.SF_ASSET_CARD)
        scene["visual"] = {"kind": kind, "prompt": f"장면 {index} 지시문: 육교" if kind != "card" else ""}
        if shots:
            scene["visual"]["shot"] = ("aerial", "macro", "wide", "process", "cutaway", "scale")[(index - 1) % 6]
            scene["visual"]["setting"] = f"old setting {index}"
    _set(sf["id"], scenes=scenes)
    sf = _act(client, _get(client, sf["id"]), "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    return _get(client, sf["id"])


def _final_review(client: TestClient, sf: dict, monkeypatch) -> dict:
    """[영상 만들기](렌더는 가짜) → 영상 확인."""
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    monkeypatch.setattr(jobs, "render_video", lambda data: (f"shortforms/{sf['id']}/video-old.mp4", 30.0))
    sf = _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    return _get(client, sf["id"])


def _with_upload_and_card(sf_id: int) -> tuple[int, int]:
    """장면 2를 사용자가 올린 그림, 장면 3을 사용자가 올린 영상 조각으로 바꾼다(장면 4는 글자 카드 그대로). 두 줄 id를 돌려준다."""
    folder = jobs.shortform_dir(sf_id)
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1080, 1920), "plum").save(folder / "scene-2-up.jpg", "JPEG")
    (folder / "scene-3-up.mp4").write_bytes(b"video")
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf_id)
        for asset in row.assets:
            if asset.scene_no in (2, 3) and asset.status != models.SF_ASSET_REJECTED:
                asset.status = models.SF_ASSET_REJECTED
        image = models.ShortformAsset(scene_no=2, kind=models.SF_ASSET_UPLOAD, status=models.SF_ASSET_DONE, provider="upload",
                                      path=f"shortforms/{sf_id}/scene-2-up.jpg")
        video = models.ShortformAsset(scene_no=3, kind=models.SF_ASSET_UPLOAD_VIDEO, status=models.SF_ASSET_DONE,
                                      provider="upload", path=f"shortforms/{sf_id}/scene-3-up.mp4", seconds=4.0)
        row.assets += [image, video]
        session.commit()
        return image.id, video.id


# ---------- 그림·목소리로 돌아가기 ----------

def test_reopen_from_final_review_releases_only_final_and_keeps_the_old_video(client, fake_codex, monkeypatch):
    fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE})
    sf = _final_review(client, sf, monkeypatch)
    video = Path(get_settings().upload_dir) / f"shortforms/{sf['id']}/video-old.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"old")
    _set(sf["id"], error="예전 오류")
    sf = _get(client, sf["id"])
    assets_before = sf["assets"]

    _act(client, dict(sf, updated_at="2000-01-01T00:00:00"), "reopen-visual", expect=409)  # 덮어쓰기 방지
    sf = _act(client, sf, "reopen-visual")
    assert sf["status"] == models.SF_VOICE_WAIT and sf["final_approved_at"] is None
    assert sf["topic_approved_at"] and sf["script_approved_at"]  # ①②는 그대로
    assert sf["has_video"] and sf["old_video"] and sf["error"] == ""  # 예전 영상은 새것이 나올 때까지 둔다(#145)
    assert sf["has_voice"]  # 목소리는 그대로
    assert sf["assets"] == assets_before  # 그림은 그대로
    assert video.exists()

    detail = _act(client, sf, "reopen-visual", expect=409)["detail"]  # 이미 그림·목소리 고르기
    assert "영상 확인" in detail


def test_reopen_refuses_approved_and_others(client, fake_codex, monkeypatch):
    fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE})
    sf = _final_review(client, sf, monkeypatch)
    sf = _act(client, sf, "approve-final")
    assert sf["status"] == models.SF_APPROVED
    assert "완성된" in _act(client, sf, "reopen-visual", expect=409)["detail"]
    after = _get(client, sf["id"])
    assert after["status"] == models.SF_APPROVED and after["final_approved_at"] and after["has_video"]
    assert "완성된" in _act(client, after, "images/redraw-all", expect=409)["detail"]

    _set(sf["id"], status=models.SF_FINAL_REVIEW, final_approved_at=None)
    with SessionLocal() as session:
        other = models.User(username="sfredrawother", display_name="다른 사람", password_hash="")
        session.add(other)
        session.commit()
        other_id = other.id
    _set(sf["id"], owner_id=other_id)
    try:
        sf = _get(client, sf["id"])
        _act(client, sf, "reopen-visual", expect=403)
        _act(client, sf, "images/redraw-all", expect=403)
    finally:
        _wipe()
        with SessionLocal() as session:
            session.execute(delete(models.User).where(models.User.id == other_id))
            session.commit()


# ---------- [AI 그림 전체 다시 그리기] ----------

def test_redraw_all_redraws_ai_pictures_and_cards_and_rebases_reference(client, fake_codex, monkeypatch):
    """AI 그림 장면과 글자 카드 장면(카드는 문구 그대로 배경 그림만, 이슈 #114)을 모두 새로 그린다. 올린 것은 그대로."""
    fake = fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE, 3: models.SF_ASSET_GEN_IMAGE,
                              5: models.SF_ASSET_GEN_IMAGE, 6: models.SF_ASSET_GEN_IMAGE})
    sf = _final_review(client, sf, monkeypatch)
    upload_id, video_id = _with_upload_and_card(sf["id"])  # 영상 확인 상태 그대로 줄만 바꾼다
    sf = _get(client, sf["id"])
    live = _live(sf)
    assert live[4]["kind"] == models.SF_ASSET_CARD
    sf = _act(client, sf, "scenes/4/card", main="18년", sub="LP가 다시 팔린 해")  # 사람이 고친 카드 문구
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _final_review(client, _get(client, sf["id"]), monkeypatch)
    live = _live(sf)
    card_id = live[4]["id"]
    cards = [n for n, a in sorted(live.items()) if a["kind"] == models.SF_ASSET_CARD]
    assert 4 in cards
    old_ai = {n: live[n]["id"] for n in (1, 5, 6)}
    with SessionLocal() as session:  # 장면 6은 AI 그림 실패(전체 다시 그리기에 들어간다)
        session.get(models.ShortformAsset, old_ai[6]).status = models.SF_ASSET_FAILED
        session.commit()
    sf = _get(client, sf["id"])
    assert sf["status"] == models.SF_FINAL_REVIEW
    calls_before = len(fake.calls())
    redrawn = sorted([1, 5, 6] + cards)

    sf = _act(client, sf, "images/redraw-all")
    assert sf["status"] == models.SF_ASSETS_QUEUED and not sf["final_approved_at"] and sf["old_video"]
    assert sorted(a["scene_no"] for a in sf["assets"] if a["status"] == models.SF_ASSET_QUEUED) == redrawn
    live = _live(sf)
    assert live[2]["id"] == upload_id and live[3]["id"] == video_id  # 올린 것 그대로
    assert live[4]["kind"] == models.SF_ASSET_CARD and live[4]["id"] != card_id  # 카드는 카드로 다시
    assert live[4]["prompt"] == "18년\nLP가 다시 팔린 해"  # 카드 문구는 이어 쓴다
    assert _asset_path(upload_id).is_file() and _asset_path(video_id).is_file()

    # 그리는 동안은 다른 그림 버튼이 잠긴다(409)
    for action in ("images/redraw-all", "images", "scenes/2/redraw", "scenes/4/card", "scenes/2/remove", "reopen-visual"):
        _act(client, sf, action, expect=409)

    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    live = _live(sf)
    for n in (1, 5, 6):
        assert live[n]["kind"] == models.SF_ASSET_GEN_IMAGE and live[n]["status"] == models.SF_ASSET_DONE
        assert live[n]["id"] != old_ai[n]
    for n in cards:
        assert live[n]["kind"] == models.SF_ASSET_CARD and live[n]["status"] == models.SF_ASSET_DONE and live[n]["has_file"]
    visual = next(v for v in sf["visuals"] if v["n"] == 4)
    assert visual["card"] == {"main": "18년", "sub": "LP가 다시 팔린 해"}
    assert live[2]["id"] == upload_id and live[3]["id"] == video_id
    for n in (1, 5):
        old = next(a for a in sf["assets"] if a["id"] == old_ai[n])
        assert old["status"] == models.SF_ASSET_REJECTED and _asset_path(old["id"]).is_file()  # AI 그림 파일은 둔다

    calls = fake.calls()[calls_before:]
    assert len(calls) == len(redrawn)
    first_args, _ = calls[0]
    assert "-i" not in first_args  # 첫 장은 예전 그림을 기준으로 끌고 오지 않는다
    reference = str(_asset_path(live[1]["id"]).resolve())
    for args, prompt in calls[1:]:
        assert args[args.index("-i") + 1] == reference and providers.REFERENCE_RULE in prompt  # 새로 그린 첫 그림이 기준


def test_redraw_all_needs_ai_pictures_or_cards_and_provider(client, fake_codex, monkeypatch):
    fake_codex()
    sf = _voice_wait(client, {})  # 모두 글자 카드: 배경 그림을 다시 그린다(이슈 #114)
    sf = _act(client, sf, "images/redraw-all")
    assert sorted(a["scene_no"] for a in sf["assets"] if a["status"] == models.SF_ASSET_QUEUED) == \
        [s["n"] for s in sf["scenes"]]
    assert all(a["kind"] == models.SF_ASSET_CARD for a in _live(sf).values())
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    with SessionLocal() as session:  # 올린 그림뿐이면 다시 그릴 것이 없다
        for asset in session.get(models.Shortform, sf["id"]).assets:
            asset.kind = models.SF_ASSET_UPLOAD
        session.commit()
    sf = _get(client, sf["id"])
    assert "다시 그릴 AI 그림" in _act(client, sf, "images/redraw-all", expect=409)["detail"]
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE})
    monkeypatch.setattr(get_settings(), "shortform_image_provider", "none")
    _act(client, sf, "images/redraw-all", expect=409)
    assert _get(client, sf["id"])["status"] == models.SF_VOICE_WAIT


def test_redraw_all_checks_monthly_budget(client, fake_codex, monkeypatch):
    """월 상한(3만 원)은 [AI 그림 모두 만들기]와 같이 본다: 넘으면 409, 아무것도 바뀌지 않는다(샷 채우기 표시도 남지 않음)."""
    fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE}, shots=False)
    seen = []

    def over(session, usd):
        seen.append(usd)
        return "이번 달 상한을 넘어요"

    monkeypatch.setattr(budget, "spend_reason", over)
    monkeypatch.setattr(providers, "image_estimate_usd", lambda: 0.05)
    detail = _act(client, sf, "images/redraw-all", expect=409)["detail"]
    assert "상한" in detail and seen == [pytest.approx(0.05 * len(sf["scenes"]))]  # AI 그림 2 + 글자 카드 배경 그림 값
    after = _get(client, sf["id"])
    assert after["status"] == models.SF_VOICE_WAIT and after["assets"] == sf["assets"]
    assert jobs.SHOT_FILL_KEY not in after["options"]


# ---------- 예전 편: 샷 계획만 채우기 ----------

def test_old_shortform_gets_shot_plan_before_redraw(client, fake_codex):
    fake = fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE, 3: models.SF_ASSET_GEN_IMAGE},
                     shots=False)
    texts_before = [s["text"] for s in sf["scenes"]]
    with SessionLocal() as session:
        assert writer.needs_shot_plan(session.get(models.Shortform, sf["id"]).scenes)
    calls_before = len(fake.calls())
    sf = _act(client, sf, "images/redraw-all")
    assert sf["options"].get(jobs.SHOT_FILL_KEY) is True
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert jobs.SHOT_FILL_KEY not in sf["options"]
    assert [s["text"] for s in sf["scenes"]] == texts_before  # 대본 글은 그대로
    pictured = sf["scenes"]  # 글자 카드도 샷 계획을 받고 배경 그림을 다시 그린다(이슈 #114)
    assert any(s["visual"]["kind"] == "card" for s in pictured)
    shots = [s["visual"]["shot"] for s in pictured]
    assert all(shot in writer.SHOT_PHRASES for shot in shots) and all(s["visual"]["setting"] for s in pictured)
    assert writer.shot_problems([s["visual"] for s in sf["scenes"]]) == []  # 이웃 같은 샷·종류 수·첫 장면 규칙
    calls = fake.calls()[calls_before:]
    assert len(calls) == len(pictured)
    for (_, prompt), scene in zip(calls, pictured):
        assert prompt.splitlines()[0].startswith("Shot: " + writer.SHOT_PHRASES[scene["visual"]["shot"]])
        assert f"Setting: {scene['visual']['setting']}" in prompt.splitlines()[0]
    for scene in pictured:  # 지시문(그림 줄·[지시문 복사])도 새 계획으로(카드 줄의 prompt는 카드 문구라 장면 지시문만)
        assert scene["visual"]["prompt"].startswith("Shot: ")
        live = _live(sf)[scene["n"]]
        assert live["prompt"].startswith("Shot: ") or live["kind"] == models.SF_ASSET_CARD


def test_shot_plan_failure_draws_without_shots(client, fake_codex, monkeypatch):
    fake = fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE}, shots=False)
    scenes_before = sf["scenes"]
    asked = []

    def broken(topic, title, scenes, ask=None):
        asked.append(1)
        raise AIError("Claude 로그인이 풀렸어요")

    monkeypatch.setattr(writer, "plan_scene_shots", broken)
    calls_before = len(fake.calls())
    sf = _act(client, sf, "images/redraw-all")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert asked == [1]  # 한 번만 묻고(표시를 지운다) 다음 장은 묻지 않는다
    assert sf["scenes"] == scenes_before and jobs.SHOT_FILL_KEY not in sf["options"]
    assert all(_live(sf)[n]["status"] == models.SF_ASSET_DONE for n in (1, 2))
    calls = fake.calls()[calls_before:]
    assert len(calls) == len(sf["scenes"]) and all("Shot:" not in prompt for _, prompt in calls)


def test_shot_plan_not_asked_for_new_shortform(client, fake_codex, monkeypatch):
    fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE})
    monkeypatch.setattr(writer, "plan_scene_shots", lambda *a, **k: pytest.fail("샷 계획이 있는 편은 묻지 않는다"))
    sf = _act(client, sf, "images/redraw-all")
    assert jobs.SHOT_FILL_KEY not in sf["options"]
    assert _run(sf["id"]) == models.SF_VOICE_WAIT


def test_shot_plan_kept_when_first_picture_fails(client, fake_codex):
    """첫 장 그리기가 실패해도 채운 샷 계획은 남아 다음 장들이 쓴다(다시 묻지 않는다)."""
    fake = fake_codex(fail_on="Setting 1")
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE}, shots=False)
    calls_before = len(fake.calls())
    sf = _act(client, sf, "images/redraw-all")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert _live(sf)[1]["status"] == models.SF_ASSET_FAILED and _live(sf)[2]["status"] == models.SF_ASSET_DONE
    assert all(s["visual"].get("setting") for s in sf["scenes"] if s["visual"]["kind"] != "card")
    _, second = fake.calls()[calls_before:][1]
    assert "Setting: Setting 2" in second.splitlines()[0]


# ---------- 샷 계획 함수 ----------

def _old_scenes() -> list[dict]:
    return [
        {"n": 1, "text": "육교는 왜 ==높을까요==?", "visual": {"kind": "gen_image", "prompt": "an overpass", "action": "Camera rises.",
                                                       "style": "Soft light.", "context": "Korean overpass."}},
        {"n": 2, "text": "1973년에 생겼어요.", "visual": {"kind": "card", "prompt": ""}},
        {"n": 3, "text": "차가 지나가야 하거든요.", "visual": {"kind": "upload_video", "prompt": "cars under a bridge"}},
        {"n": 4, "text": "계단이 많죠.", "visual": {"kind": "gen_image", "prompt": "stairs"}},
        {"n": 5, "text": "그래서 높아요.", "visual": {"kind": "gen_image", "prompt": "tall bridge"}},
    ]


def test_plan_scene_shots_parses_and_fixes_rules():
    scenes = _old_scenes()
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return ('{"scenes": [{"n": 1, "shot": "process", "setting": "a busy road"}, {"n": 2, "shot": "archive", "setting": "an old photo"},'
                ' {"n": 3, "shot": "wide", "setting": "under it"},'
                ' {"n": 4, "shot": "macro", "setting": "worn stairs"}, {"n": 5, "shot": "macro", "setting": "the deck"}]}')

    out = writer.plan_scene_shots("육교", "육교가 높은 이유", scenes, ask=ask)
    assert len(prompts) == 1 and "2. 1973년에 생겼어요." in prompts[0]  # 카드 장면도 묻는다(이슈 #114: 배경 그림)
    assert "1. 육교는 왜 높을까요?" in prompts[0] and "Camera rises." in prompts[0]
    assert [s["text"] for s in out] == [s["text"] for s in scenes]  # 글은 그대로
    assert scenes[0]["visual"].get("shot") is None  # 넘긴 목록은 바꾸지 않는다
    assert writer.shot_problems([s["visual"] for s in out]) == []  # 첫 장면 process·이웃 같은 샷을 코드가 고침
    assert out[1]["visual"]["shot"] == "archive" and out[1]["visual"]["prompt"].startswith("Shot: ")  # 카드도 샷 계획
    first = out[0]["visual"]
    assert first["prompt"].startswith("Shot: ") and "Camera rises." in first["prompt"] and "Korean overpass." in first["prompt"]
    assert "Soft light." in first["prompt"] and first.get("shot_auto")  # 코드가 바꾼 샷은 우선 문장
    assert writer.SHOT_OVERRIDE in first["prompt"]
    old_style = out[3]["visual"]  # 동작 글이 없는 예전 장면: 지금 지시문 앞에 샷·장소만
    assert old_style["prompt"].endswith("stairs") and old_style["prompt"].startswith("Shot: ")
    assert not writer.needs_shot_plan(out)


def test_plan_scene_shots_asks_again_when_scene_missing_then_errors():
    scenes = _old_scenes()
    answers = iter(['{"scenes": [{"n": 1, "shot": "aerial", "setting": "x"}]}', "not json"])
    with pytest.raises(AIError):
        writer.plan_scene_shots("육교", "", scenes, ask=lambda prompt: next(answers))
    answers = iter(['{"scenes": [{"n": 1, "shot": "aerial", "setting": "x"}]}',
                    '{"scenes": [{"n": 1, "shot": "aerial", "setting": "a"}, {"n": 2, "shot": "archive", "setting": "e"},'
                    ' {"n": 3, "shot": "wide", "setting": "b"},'
                    ' {"n": 4, "shot": "macro", "setting": "c"}, {"n": 5, "shot": "process", "setting": "d"}]}'])
    seen = []

    def ask(prompt):
        seen.append(prompt)
        return next(answers)

    out = writer.plan_scene_shots("육교", "", scenes, ask=ask)
    assert "[다시 요청]" in seen[1] and "장면 2, 3" in seen[1]
    assert [s["visual"].get("setting") for s in out] == ["a", "e", "b", "c", "d"]


def test_needs_shot_plan_and_redrawable_rules():
    assert writer.needs_shot_plan(_old_scenes())
    assert writer.needs_shot_plan([{"n": 1, "visual": {"kind": "card"}}])  # 이슈 #114: 카드도 배경 그림의 샷이 필요
    assert not writer.needs_shot_plan([{"n": 1, "visual": {"kind": "card", "shot": "archive", "setting": "x"}}])
    assert not writer.needs_shot_plan([{"n": 1, "visual": {"kind": "gen_image", "shot": "aerial", "setting": "x"}}])
    assert writer.needs_shot_plan([{"n": 1, "visual": {"kind": "gen_image", "shot": "aerial", "setting": " "}}])

    sf = models.Shortform(scenes=[{"n": n} for n in range(1, 6)], options={})
    sf.assets = [
        models.ShortformAsset(id=1, scene_no=1, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_DONE),
        models.ShortformAsset(id=2, scene_no=2, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_FAILED),
        models.ShortformAsset(id=3, scene_no=3, kind=models.SF_ASSET_UPLOAD, status=models.SF_ASSET_DONE),
        models.ShortformAsset(id=4, scene_no=4, kind=models.SF_ASSET_CARD, status=models.SF_ASSET_DONE),
        models.ShortformAsset(id=5, scene_no=5, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_REJECTED),
        models.ShortformAsset(id=6, scene_no=5, kind=models.SF_ASSET_UPLOAD_VIDEO, status=models.SF_ASSET_DONE),
    ]
    assert assets.ai_redrawable(sf) == [1, 2, 4]  # 글자 카드도(이슈 #114), 올린 것은 빼고
    sf.scenes = [{"n": 1, "text": "", "visual": {"kind": "gen_image"}}]
    assert assets.mark_shot_fill(sf) and sf.options[jobs.SHOT_FILL_KEY] is True


def test_reopen_and_final_approved_policy_unchanged():
    """돌아가기는 states 규칙 그대로: 영상 확인 → 그림·목소리 고르기에서 ③만 풀리고, 완성 편은 assets.edit_refusal이 막는다."""
    sf = models.Shortform(status=models.SF_FINAL_REVIEW, topic_approved_at=_now(), script_approved_at=_now(),
                          final_approved_at=_now(), video_path="shortforms/1/v.mp4", video_seconds=3.0)
    assert assets.reopen(sf) == [] and sf.video_path == "shortforms/1/v.mp4"  # 영상은 지우지 않는다(#145)
    assert sf.status == models.SF_VOICE_WAIT and sf.final_approved_at is None and sf.script_approved_at
    assert "완성된" in assets.edit_refusal(models.Shortform(status=models.SF_APPROVED))


def test_stale_shot_fill_mark_is_cleared_by_single_scene_redraw(client, fake_codex):
    """전체 다시 그리기가 남긴 표시(그만두기·되돌리기로 결과를 버린 경우)는 장면 하나만 다시 그릴 때 지워진다(이슈 #112)."""
    fake = fake_codex()
    sf = _voice_wait(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE}, shots=False)
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        row.options = {**(row.options or {}), jobs.SHOT_FILL_KEY: True}
        session.commit()
    calls_before = len(fake.calls())
    sf = _act(client, _get(client, sf["id"]), "scenes/1/redraw")
    assert jobs.SHOT_FILL_KEY not in sf["options"]
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    assert len(fake.calls()) - calls_before == 1  # 샷 계획을 다시 묻지 않고 그림 한 장만
