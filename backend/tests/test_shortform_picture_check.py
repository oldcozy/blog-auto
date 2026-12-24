"""그림 검수(이슈 #147, app/shortform/picture_review.py): 걸리면 한 번만 다시 그려 나은 것을 쓰고, 다 그리면 가장 약한 두 장까지만.
Claude는 가짜(장면마다 판정을 정해 둔다), 그림은 가짜 제공자(한 장마다 돈이 든다)."""

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models, users, worker
from app.ai import claude_code
from app.ai import picture_check as critic
from app.ai import shortform as writer
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, picture_review, providers

M = models


class Critic:
    """장면 → 판정. look은 통과가 기본, better는 고쳐 그린 것(2)이 기본."""

    def __init__(self):
        self.bad: dict[int, str] = {}  # 장면 → 고칠 점
        self.better: dict[int, int] = {}
        self.weak: list = []
        self.broken: Exception | None = None
        self.asked: list[tuple[str, int]] = []
        self.parts: list = []

    def __call__(self, parts):
        text = parts[-1]
        self.parts.append(parts)
        found = re.search(r"\[장면 (\d+)의 글\]", text)
        n = int(found.group(1)) if found else 0
        kind = "sheet" if '"weak"' in text else "choose" if '"better"' in text else "look"
        self.asked.append((kind, n))
        if self.broken:
            raise self.broken
        if kind == "sheet":
            return json.dumps({"weak": self.weak})
        if kind == "choose":
            return json.dumps({"better": self.better.get(n, 2), "problems": [] if self.better.get(n, 2) == 2 else ["아직 이상함"]})
        return json.dumps({"ok": n not in self.bad, "problems": ["손가락이 여섯 개"] if n in self.bad else [], "fix": self.bad.get(n, "")})

    def count(self, kind):
        return sum(one == kind for one, _ in self.asked)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    def wipe():
        with SessionLocal() as session:
            for table in (M.ShortformAsset, M.Shortform, M.AiUsage):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)

    monkeypatch.setattr(get_settings(), "shortform_image_provider", "fake")
    monkeypatch.setattr(get_settings(), "shortform_tts_provider", "none")
    monkeypatch.setattr(picture_review, "on", lambda: True)
    wipe()
    yield
    wipe()


@pytest.fixture
def judge(monkeypatch):
    made = Critic()
    monkeypatch.setattr(critic, "_ask", made)
    return made


@pytest.fixture
def drawn(monkeypatch):
    """그린 지시문들."""
    prompts, real = [], providers.make_image

    def make(prompt, **extra):
        prompts.append(prompt)
        return real(prompt, **extra)

    monkeypatch.setattr(providers, "make_image", make)
    return prompts


def _sf(count: int = 3, reveal: int = 0) -> int:
    with SessionLocal() as session:
        scenes = [{"n": n, "text": f"{n}번 일이 일어납니다", "seconds": 3.0, "visual": {
            "kind": "gen_image", "prompt": f"picture {n}", "action": f"picture {n}", **({"reveal": "the inside"} if n == reveal else {})}}
            for n in range(1, count + 1)]
        sf = M.Shortform(owner_id=users.local_user(session).id, status=M.SF_ASSETS_QUEUED, topic="주제", title="제목", seed="주제", target_seconds=55,
                         scenes=scenes, topic_approved_at=M._now(), script_approved_at=M._now(), options={})
        session.add(sf)
        session.commit()
        return sf.id


def _run(sf_id: int, steps: int = 60) -> M.Shortform:
    for _ in range(steps):
        with SessionLocal() as session:
            if session.get(M.Shortform, sf_id).status not in (M.SF_ASSETS_QUEUED, M.SF_ASSETS_WORKING):
                break
        assert worker.process_shortform()
    else:
        pytest.fail("그림 걸음이 끝나지 않는다")
    return _load(sf_id)


def _load(sf_id: int) -> M.Shortform:
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        list(sf.assets)
        session.expunge_all()
        return sf


def _files(sf_id: int) -> set[str]:
    return {jobs._relative(p) for p in jobs.shortform_dir(sf_id).glob("scene-*")}


def test_good_pictures_are_looked_at_once_and_kept(judge, drawn):
    sf = _run(_sf(3))
    assert sf.status == M.SF_VOICE_WAIT and len(drawn) == 3
    assert judge.asked == [("look", 1), ("look", 2), ("look", 3)]  # 그릴 때마다 바로, 세 장이면 모아 보지 않는다
    assert sum(isinstance(part, bytes) for part in judge.parts[0]) == 1
    assert sum(isinstance(part, bytes) for part in judge.parts[2]) == 3  # 앞서 그린 그림 두 장과 견준다


def test_failing_picture_is_redrawn_once_and_the_new_one_used(judge, drawn):
    judge.bad = {2: "show exactly five fingers"}
    sf_id = _sf(3)
    sf = _run(sf_id)
    assert sf.status == M.SF_VOICE_WAIT
    assert len(drawn) == 4 and "show exactly five fingers" in drawn[2] and "picture 2" in drawn[2]
    assert judge.count("choose") == 1 and judge.asked.count(("look", 2)) == 1  # 고쳐 그린 것을 또 고쳐 그리지 않는다
    asset = jobs.live_assets(sf)[2]
    check = picture_review.check_of(sf, asset.id)
    assert check["state"] == "done" and check["redrawn"] == 1 and check["changed"]
    assert _files(sf_id) == {a.path for a in jobs.live_assets(sf).values()}  # 안 쓰는 그림 파일은 남지 않는다
    with SessionLocal() as session:
        spent = session.scalars(select(M.AiUsage.cost_usd).where(M.AiUsage.ref_id == sf_id)).all()
    assert len(spent) == 4 and sf.cost_usd == pytest.approx(4 * providers.FAKE_IMAGE_USD)
    assert asset.cost_usd == pytest.approx(2 * providers.FAKE_IMAGE_USD)


def test_first_picture_stays_when_it_is_better(judge, drawn):
    judge.bad, judge.better = {1: "fix it"}, {1: 1}
    sf = _run(_sf(3))
    asset = jobs.live_assets(sf)[1]
    assert asset.path.endswith(f"scene-1-{asset.id}.png") and len(drawn) == 4
    assert jobs.asset_meta(sf, asset.id)["warnings"] == ["그림 검수: 아직 이상함"]


def test_whole_episode_check_redraws_at_most_two(judge, drawn):
    judge.weak = [{"n": n, "why": "혼자 다름", "fix": f"match the others {n}"} for n in (5, 1, 3)]
    sf = _run(_sf(5))
    assert judge.count("sheet") == 1 and judge.count("look") == 5
    assert len(drawn) == 7 and {p[-1] for p in drawn[5:]} == {"5", "1"}
    assert sf.status == M.SF_VOICE_WAIT


def test_every_picture_bad_still_has_a_hard_cap(judge, drawn):
    judge.bad = {n: "fix" for n in range(1, 7)}
    judge.weak = [{"n": n, "why": "약함", "fix": "stronger"} for n in range(1, 7)]
    _run(_sf(6))
    assert len(drawn) == 6 + 6 + 2


def test_no_redraw_when_the_budget_is_used_up(judge, drawn, monkeypatch):
    """다시 그리기도 상한에 센다. 아직 그리지 않은 장면 몫을 먼저 남긴다(다시 그리다 뒤 장면을 못 그리는 일이 없게)."""
    judge.bad = {n: "fix" for n in (1, 2, 3)}
    limit = 3.5 * providers.FAKE_IMAGE_USD
    monkeypatch.setattr(jobs, "_locked_spend_reason", lambda session, usd: (
        "이번 달 상한이에요" if len(drawn) * providers.FAKE_IMAGE_USD + usd > limit else ""))
    sf = _run(_sf(3))
    assert sf.status == M.SF_VOICE_WAIT and not jobs.missing_pictures(sf) and len(drawn) == 3
    assert jobs.asset_meta(sf, jobs.live_assets(sf)[3].id)["warnings"] == ["그림 검수: 손가락이 여섯 개"]


@pytest.mark.parametrize("error", [claude_code.ClaudeLoginError("로그인"), claude_code.ClaudeLimitError("한도"), claude_code.ClaudeError("시간"),
                                   writer.ShapeError("이상한 답")])
def test_claude_trouble_never_stops_the_episode(judge, drawn, error):
    judge.broken = error
    sf = _run(_sf(5))
    assert sf.status == M.SF_VOICE_WAIT and len(drawn) == 5 and not jobs.missing_pictures(sf) and not sf.error
    assert len(judge.asked) == picture_review.FAILS_MAX  # 잇달아 실패하면 더 묻지 않는다


def test_failed_redraw_keeps_the_first_picture(judge, monkeypatch):
    judge.bad = {2: "fix"}
    real = providers.make_image

    def make(prompt, **extra):
        if "Corrections" in prompt:
            raise RuntimeError("그림 서버 고장")
        return real(prompt, **extra)

    monkeypatch.setattr(providers, "make_image", make)
    sf = _run(_sf(3))
    assert sf.status == M.SF_VOICE_WAIT and jobs.live_assets(sf)[2].status == M.SF_ASSET_DONE


def test_reveal_scene_knows_the_inside_is_hidden_and_after_follows_the_new_front(judge, drawn):
    judge.bad = {2: "keep the shell closed"}
    sf_id = _sf(3, reveal=2)
    sf = _run(sf_id)
    look = next(parts[-1] for parts, (kind, n) in zip(judge.parts, judge.asked) if (kind, n) == ("look", 2))
    assert "겉이 닫힌 앞 그림" in look
    after = jobs.live_afters(sf)[2]
    assert after.status in (M.SF_ASSET_DONE, M.SF_ASSET_FAILED) and jobs.after_fits(sf, after)


def test_weak_front_with_a_finished_inside_gets_a_new_inside(judge, drawn):
    judge.weak = [{"n": 2, "why": "약함", "fix": "bigger"}]
    sf = _run(_sf(4, reveal=2))
    afters = [a for a in sf.assets if a.kind == M.SF_ASSET_GEN_AFTER]
    live = jobs.live_afters(sf)[2]
    assert jobs.after_fits(sf, live) and live.id == max(a.id for a in afters)
    assert sf.status == M.SF_VOICE_WAIT


def test_old_pictures_are_never_touched(judge, drawn):
    """이 기능 전에 그린 그림(검수 표시 없음)과 올린 그림은 보지 않는다."""
    sf_id = _run(_sf(5)).id
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        for asset in sf.assets:
            jobs.put_asset_meta(sf, asset.id, check=None)
        sf.assets.append(jobs.new_ai_asset(3, jobs.scene_by_no(sf, 3)))
        sf.status = M.SF_ASSETS_QUEUED
        session.commit()
    judge.asked.clear()
    _run(sf_id)
    assert judge.asked == [("look", 3)]


def test_card_background_can_be_redrawn(judge, drawn):
    judge.bad = {1: "no letters"}
    sf_id = _sf(3)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.scenes = [{**s, "visual": {**s["visual"], "kind": "card", "text": "3번"}} if s["n"] == 1 else s for s in sf.scenes]
        session.commit()
    sf = _run(sf_id)
    card = jobs.live_assets(sf)[1]
    assert card.kind == M.SF_ASSET_CARD and card.status == M.SF_ASSET_DONE and card.path
    root = Path(get_settings().upload_dir)
    assert jobs.card_background(sf, card).endswith("-bg-again.png") and (root / jobs.card_background(sf, card)).is_file()
    assert (root / card.path).is_file() and len(list(jobs.shortform_dir(sf_id).glob("*-bg*"))) == 1


def test_warning_shows_on_the_scene(judge, drawn):
    judge.bad, judge.better = {1: "fix"}, {1: 1}
    sf = _run(_sf(3))
    with TestClient(app) as client:
        found = client.get(f"/api/shortforms/{sf.id}").json()["visuals"][0]
    assert found["quality_warnings"] == ["그림 검수: 아직 이상함"]


def test_off_means_no_question(monkeypatch, judge, drawn):
    monkeypatch.setattr(picture_review, "on", lambda: False)
    _run(_sf(5))
    assert judge.asked == [] and len(drawn) == 5


def test_answers_are_read_strictly():
    item = critic.Picture(1, "글", b"x")
    with pytest.raises(writer.ShapeError):
        critic.look(item, lambda parts: '{"ok": false, "problems": ["이상함"]}')
    assert critic.look(item, lambda parts: '{"ok": true, "problems": ["조금 아쉬움"], "fix": "x"}') == {"ok": True, "problems": [], "fix": ""}
    with pytest.raises(writer.ShapeError):
        critic.choose(item, b"y", [], lambda parts: '{"better": 3}')
    weak = critic.weakest(b"s", {1: "하나", 2: "둘"}, lambda parts: '{"weak": [{"n": 9, "fix": "x"}, {"n": 2, "fix": ""}, {"n": 1, "fix": "y"}, 3]}')
    assert [one["n"] for one in weak] == [1]
