"""완성본 검수가 찾은 심한 어긋남을 스스로 고치기(이슈 #160, app/shortform/self_fix.py): 한 바퀴만, 나빠지면 예전 영상, 올린 그림·승인한 영상은 그대로."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, users, worker
from app.ai import picture_check as critic
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import final_review, jobs, kept, motion, picture_review, providers, redraws, self_fix
from app.shortform import render as sf_render

M = models
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")
OPPOSITE = {"n": 2, "at": 3, "why": "말은 닫힌다는데 열려 있음", "kind": "opposite", "by": "picture", "fix": "close the lid"}


class Critic:
    """가짜 검수: found는 영상마다 차례로 줄 어긋남, better는 고친 영상 판정, picture는 새 그림 판정."""

    def __init__(self):
        self.found, self.better, self.picture, self.asked = [], "after", 2, []

    def __call__(self, parts):
        text = parts[-1]
        kind = "stay" if '"stay"' in text else "mismatch" if '"mismatches"' in text else "video" if '"after"' in text else "picture"
        self.asked.append(kind)
        if kind == "stay":
            return '{"stay": true, "why": "궁금함"}'
        if kind == "mismatch":
            return json.dumps({"mismatches": self.found.pop(0) if self.found else []})
        if kind == "video":
            if isinstance(self.better, Exception):
                raise self.better
            return json.dumps({"better": self.better, "why": "까닭"})
        return json.dumps({"better": self.picture, "problems": []})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    def wipe():
        with SessionLocal() as session:
            for table in (M.ShortformMotion, M.ShortformMotionRun, M.MuseRequest, M.ShortformAsset, M.Shortform, M.AiUsage):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)

    monkeypatch.setattr(picture_review, "on", lambda: True)
    monkeypatch.setattr(get_settings(), "shortform_image_provider", "fake")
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
    prompts, real = [], providers.make_image
    monkeypatch.setattr(providers, "make_image", lambda prompt, **more: prompts.append(prompt) or real(prompt, **more))
    return prompts


@pytest.fixture
def renders(monkeypatch):
    """영상 만들기는 색만 있는 영상으로. 받은 일이 남는다."""
    seen = []

    def fake(data):
        seen.append(data)
        path = jobs.shortform_dir(data.shortform_id) / f"video-{jobs.new_stamp()}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=108x192:r=30:d=4", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", str(path)], check=True)
        return sf_render.Rendered(jobs._relative(path), 4.0)

    monkeypatch.setattr(sf_render, "render_job", fake)
    return seen


def _ready(kind: str = M.SF_ASSET_GEN_IMAGE, count: int = 2) -> int:
    with SessionLocal() as session:
        sf = M.Shortform(owner_id=users.local_user(session).id, status=M.SF_RENDER_QUEUED, topic="주제", title="제목", seed="주제", target_seconds=55,
                         scenes=[{"n": n, "text": f"장면 {n}", "seconds": 2.0, "visual": {"kind": kind, "action": f"thing {n}", "prompt": "p"}}
                                 for n in range(1, count + 1)],
                         topic_approved_at=M._now(), script_approved_at=M._now(), options={"voice": {"mode": "none"}})
        session.add(sf)
        session.flush()
        folder = jobs.shortform_dir(sf.id)
        folder.mkdir(parents=True, exist_ok=True)
        for n in range(1, count + 1):
            path = folder / f"scene-{n}.png"
            path.write_bytes(providers._fake_png(f"처음 {n}"))
            session.add(M.ShortformAsset(shortform_id=sf.id, scene_no=n, kind=kind, status=M.SF_ASSET_DONE, path=jobs._relative(path),
                                         ai_generated=kind == M.SF_ASSET_GEN_IMAGE))
        session.commit()
        return sf.id


def _load(sf_id: int) -> SimpleNamespace:
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        return SimpleNamespace(status=sf.status, video=sf.video_path, options=dict(sf.options or {}), error=sf.error, held=kept.undo(sf),
                               pictures={n: a.path for n, a in jobs.live_assets(sf).items()}, view=final_review.view(sf))


def _exists(relative: str) -> bool:
    return (Path(get_settings().upload_dir) / relative).is_file()


def _videos(sf_id: int) -> set[str]:
    return {jobs._relative(p) for p in jobs.shortform_dir(sf_id).glob("video-*.mp4")}


def _work(limit: int = 12) -> int:
    """할 일이 없을 때까지 워커를 돌린다."""
    for count in range(limit):
        if not (worker.process_motion() or worker.process_shortform() or worker.process_final_check()):
            return count
    raise AssertionError("끝나지 않는다")


def test_found_fixed_once_and_made_again(judge, drawn, renders):
    """검수 → 그림 한 번 고침 → 영상 다시 → 견줌 → 고친 것을 쓴다. 새 영상에서 또 찾아도 다시 돌지 않는다."""
    judge.found = [[OPPOSITE], [{**OPPOSITE, "n": 1}]]
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check()
    first = _load(sf_id)
    assert first.view["fix"] == {"state": "todo", "result": "", "note": "", "why": "", "scenes": [{"n": 2, "how": "", "why": OPPOSITE["why"]}]}
    assert first.view["items"] == [{"n": 2, "at": 3.0, "why": OPPOSITE["why"]}]
    assert worker.process_final_check()  # 고치기
    making = _load(sf_id)
    assert making.status == M.SF_RENDER_QUEUED and making.view["fix"]["state"] == "making" and making.video == first.video
    assert len(drawn) == 1 and "close the lid" in drawn[0] and making.pictures[2] != first.pictures[2] and making.pictures[1] == first.pictures[1]
    assert _exists(first.pictures[2])  # 예전 것은 견준 뒤까지 둔다
    assert worker.process_shortform()
    seen = _load(sf_id)
    assert seen.status == M.SF_FINAL_REVIEW and seen.view["checking"] and seen.view["fix"]["state"] == "judge" and _exists(first.video)
    _work()
    done = _load(sf_id)
    assert done.view["fix"]["result"] == "new" and done.view["fix"]["scenes"][0]["how"] == "picture" and done.view["items"][0]["n"] == 1
    assert len(renders) == 2 and len(drawn) == 1 and judge.asked.count("video") == 1
    assert _videos(sf_id) == {done.video} and not _exists(first.pictures[2]) and not done.held
    with TestClient(app) as client:
        assert client.get(f"/api/shortforms/{sf_id}").json()["final_review"]["fix"]["note"] == self_fix.RESULT_NOTES["new"]


@pytest.mark.parametrize("how", ["worse", "cannot_compare", "more_trouble"])
def test_worse_result_goes_back_to_the_old_video(judge, drawn, renders, how):
    judge.found = [[OPPOSITE], [OPPOSITE, {**OPPOSITE, "n": 1}] if how == "more_trouble" else []]
    judge.better = {"worse": "before", "cannot_compare": RuntimeError("고장"), "more_trouble": "after"}[how]
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check()
    first = _load(sf_id)
    _work()
    last = _load(sf_id)
    assert (last.status, last.video, last.pictures) == (M.SF_FINAL_REVIEW, first.video, first.pictures) and _exists(first.video)
    assert _videos(sf_id) == {first.video} and all(map(_exists, first.pictures.values())) and len(list(jobs.shortform_dir(sf_id).glob("scene-*"))) == 2
    assert last.view["fix"]["result"] == "old" and "예전 영상을 그대로" in last.view["fix"]["note"]
    assert last.view["items"] == [{"n": 2, "at": 3.0, "why": OPPOSITE["why"]}] and not last.view.get("checking")  # 알림은 남는다
    assert len(renders) == 2 and not last.held


@pytest.mark.parametrize("why", ["mild", "uploaded", "no_images", "picture_worse"])
def test_nothing_is_made_again(judge, drawn, renders, monkeypatch, why):
    """가벼운 것, 올린 그림, 그릴 수 없을 때, 새 그림이 못할 때: 영상은 그대로 두고 알리기만 한다."""
    judge.found = [[{**OPPOSITE, "kind": "other"} if why == "mild" else OPPOSITE]]
    judge.picture = 1 if why == "picture_worse" else 2
    if why == "no_images":
        monkeypatch.setattr(get_settings(), "shortform_image_provider", "none")
    sf_id = _ready(M.SF_ASSET_UPLOAD if why == "uploaded" else M.SF_ASSET_GEN_IMAGE)
    assert worker.process_shortform()
    first = _load(sf_id)
    _work()
    last = _load(sf_id)
    assert (last.status, last.video, last.pictures) == (M.SF_FINAL_REVIEW, first.video, first.pictures) and len(renders) == 1
    assert len(drawn) == (why == "picture_worse") and not last.held and last.view["items"][0]["n"] == 2
    assert (last.view.get("fix") or {}).get("result") == (None if why == "mild" else "none")


def test_approved_video_is_never_touched(judge, drawn, renders, monkeypatch):
    """찾은 뒤 승인하면 고치지 않는다. 그리는 도중에 승인해도 버린다."""
    judge.found = [[OPPOSITE], [OPPOSITE]]
    for during in (False, True):
        sf_id = _ready()
        assert worker.process_shortform() and worker.process_final_check()
        before = _load(sf_id)

        def approve():
            with TestClient(app) as client:
                sf = client.get(f"/api/shortforms/{sf_id}").json()
                assert client.post(f"/api/shortforms/{sf_id}/approve-final", json={"base_updated_at": sf["updated_at"]}).status_code == 200

        if during:
            real = picture_review.redraw
            monkeypatch.setattr(picture_review, "redraw", lambda job, ask=None: (approve(), real(job, ask))[1])
        else:
            approve()
        _work()
        after = _load(sf_id)
        assert (after.status, after.video, after.pictures) == (M.SF_APPROVED, before.video, before.pictures) and _exists(before.video)
        assert len(drawn) == during
    assert len(renders) == 2


@pytest.mark.parametrize("left", ["found", "unread", "old_found", "old_unread"])
def test_finished_video_stays_after_research_and_cancel(judge, drawn, renders, left):
    """어긋남을 찾은 뒤(또는 검수가 보기 전에) 승인 → 완성한 편에서 다시 조사 → 새 대본 → [돌아가기 취소]: 아무것도 안 눌렀는데 그림과 영상이
    바뀌면 안 된다(#159). old_는 승인할 때 끝내지 않던 때의 편이라 값이 남아 있다."""
    judge.found = [[OPPOSITE], [OPPOSITE]]
    sf_id = _ready()
    assert worker.process_shortform()
    if left.endswith("found"):
        assert worker.process_final_check()
    before = _load(sf_id)
    keys = {key: before.options.get(key) for key in (self_fix.KEY, final_review.TODO_KEY)}
    assert keys[self_fix.KEY]["state"] == self_fix.TODO if left.endswith("found") else keys[final_review.TODO_KEY]

    with TestClient(app) as client:
        def press(action, **data):
            sf = client.get(f"/api/shortforms/{sf_id}").json()
            response = client.post(f"/api/shortforms/{sf_id}/{action}", json={"base_updated_at": sf["updated_at"], **data})
            assert response.status_code == 200, response.text

        press("approve-final")
        done = _load(sf_id).options
        assert (done.get(self_fix.KEY) or {}).get("state") != self_fix.TODO and final_review.TODO_KEY not in done
        if left.startswith("old"):
            with SessionLocal() as session:
                sf = session.get(M.Shortform, sf_id)
                sf.options = {**sf.options, **{key: value for key, value in keys.items() if value}}
                session.commit()
        press("research")
        _work()
        assert _load(sf_id).status == M.SF_SCRIPT_REVIEW and _load(sf_id).held
        press("back/cancel")
    asked = len(judge.asked)
    _work()
    after = _load(sf_id)
    assert (after.status, after.video, after.pictures) == (M.SF_FINAL_REVIEW, before.video, before.pictures) and _exists(before.video)
    assert len(renders) == 1 and not drawn and len(judge.asked) == asked


def test_approving_while_comparing_keeps_the_new_video(judge, drawn, renders):
    judge.found = [[OPPOSITE]]
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check() and worker.process_final_check() and worker.process_shortform()
    new = _load(sf_id)
    with TestClient(app) as client:
        sf = client.get(f"/api/shortforms/{sf_id}").json()
        assert client.post(f"/api/shortforms/{sf_id}/approve-final", json={"base_updated_at": sf["updated_at"]}).status_code == 200
    _work()
    done = _load(sf_id)
    assert done.status == M.SF_APPROVED and done.video == new.video and _videos(sf_id) == {new.video} and not done.held


def test_person_can_stop_the_fix_or_leave_from_the_new_video(judge, drawn, renders):
    judge.found = [[OPPOSITE], [OPPOSITE]]
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check()
    first = _load(sf_id)
    assert worker.process_final_check()
    with TestClient(app) as client:
        assert client.post(f"/api/shortforms/{sf_id}/back/cancel").status_code == 200  # [돌아가기 취소]
        _work()
        stopped = _load(sf_id)
        assert (stopped.status, stopped.video, stopped.pictures) == (M.SF_FINAL_REVIEW, first.video, first.pictures)
        assert stopped.view["fix"]["note"] == self_fix.STOPPED and len(renders) == 1

        other = _ready()  # 견주는 중에 뒤로 가면 돌아올 곳은 보고 있던 새 영상이다
        assert worker.process_shortform() and worker.process_final_check() and worker.process_final_check() and worker.process_shortform()
        new = _load(other)
        sf = client.get(f"/api/shortforms/{other}").json()
        assert client.post(f"/api/shortforms/{other}/back", json={"base_updated_at": sf["updated_at"], "to": "voice"}).status_code == 200
        left = _load(other)
        assert left.held["video"]["path"] == new.video and left.options["self_fix"]["state"] == "done"
        assert client.post(f"/api/shortforms/{other}/back/cancel").status_code == 200
        assert _load(other).video == new.video and _videos(other) == {new.video}


def test_failed_render_keeps_the_old_video(judge, drawn, renders, monkeypatch):
    judge.found = [[OPPOSITE]]
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check() and worker.process_final_check()
    first = _load(sf_id).held["video"]["path"]
    monkeypatch.setattr(sf_render, "render_job", lambda data: (_ for _ in ()).throw(ValueError("고장")))
    _work()
    last = _load(sf_id)
    assert (last.status, last.video, last.error) == (M.SF_FINAL_REVIEW, first, "") and last.view["fix"]["note"] == self_fix.FAILED


def test_new_script_gets_a_new_round_but_the_same_one_does_not(judge, drawn, renders):
    """같은 대본으로 사람이 영상을 또 만들어도 두 바퀴째는 없다. 대본을 다시 승인하면 새로 센다."""
    judge.found = [[OPPOSITE], [], [OPPOSITE], [OPPOSITE], []]
    sf_id = _ready()
    _work()
    for approve in (False, True):
        with SessionLocal() as session:
            sf = session.get(M.Shortform, sf_id)
            sf.status = M.SF_RENDER_QUEUED
            if approve:
                sf.script_approved_at = M._now()
            session.commit()
        _work()
        assert len(drawn) == (2 if approve else 1), approve
    assert len(renders) == 5


def test_motion_mismatch_remakes_only_that_motion(judge, drawn, renders, monkeypatch):
    """그림은 맞고 움직임이 거꾸로면 움직임만 다시. 프로그램이 꺼져 있으면 고치지 않고 알리기만 한다."""
    item = {**OPPOSITE, "by": "motion", "fix": "뚜껑이 닫혀야 한다"}
    judge.found = [[item]]
    sf_id = _ready()
    recipe = {"version": 1, "effects": [{"type": "dust"}]}
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.options = {**sf.options, "motion": True}
        run = M.ShortformMotionRun(shortform_id=sf_id, finished_at=M._now())
        session.add(run)
        session.flush()
        for n, asset in jobs.live_assets(sf).items():
            path = motion.folder(sf_id) / f"{n}.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            session.add(M.ShortformMotion(run_id=run.id, shortform_id=sf_id, scene_no=n, source_path=asset.path, seconds=2.0, status="done", recipe=recipe,
                                          recipe_hash=motion.recipes.recipe_hash(recipe), path=jobs._relative(path)))
        session.commit()
    monkeypatch.setattr(motion, "online", lambda session: True)
    monkeypatch.setattr(motion, "_expected", lambda session: True)
    assert worker.process_shortform() and worker.process_final_check() and worker.process_final_check()
    with SessionLocal() as session:
        rows = motion.latest_rows(session, session.get(M.Shortform, sf_id))
        assert {n: row.status for n, row in rows.items()} == {1: "done", 2: "plan"}
        assert "뚜껑이 닫혀야 한다" in rows[2].history[-1]["problems"] and not drawn
    with TestClient(app) as client:  # 그만두면 예전 움직임까지 그대로
        assert client.post(f"/api/shortforms/{sf_id}/back/cancel").status_code == 200
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        assert set(motion.finished_scenes(session, sf)) == {1, 2}
        kept.put(sf, self_fix.KEY, None)
        sf.status = M.SF_RENDER_QUEUED
        session.commit()
    judge.found = [[item]]
    monkeypatch.setattr(motion, "online", lambda session: False)
    _work()
    assert _load(sf_id).view["fix"]["result"] == "none" and len(renders) == 2


def test_redraw_basket_is_shared_and_capped():
    sf_id = _ready(count=7)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        for n, why in ((1, redraws.SIMILAR), (2, redraws.SIMILAR), (3, redraws.MOTION), (4, redraws.MOTION)):
            assert not redraws.refusal(session, sf, n, why)
            redraws.count(sf, why, n)
            assert redraws.refusal(session, sf, n, why)  # 한 장면은 한 번만
        assert redraws.left(sf, redraws.SIMILAR) == 0 and redraws.left(sf, redraws.FINAL) == 1
        redraws.count(sf, redraws.FINAL, 5)
        assert "다 씀" in redraws.refusal(session, sf, 6, redraws.FINAL)
        sf.script_approved_at = M._now()
        assert redraws.left(sf, redraws.FINAL) == 2


# ---------- 검수하는 사이에 일어나는 일(#152) ----------

def _during(monkeypatch, judge, kind: str, happen) -> None:
    """검수가 kind를 묻는 동안 happen()이 일어난다."""
    def ask(parts):
        answer = judge(parts)
        if judge.asked[-1] == kind:
            happen()
        return answer

    monkeypatch.setattr(critic, "_ask", ask)


def _change(sf_id: int, **values) -> None:
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        for key, value in values.items():
            setattr(sf, key, value)
        session.commit()


@pytest.mark.parametrize("change", [{"status": M.SF_VOICE_WAIT}, {"video_path": "shortforms/other.mp4"}])
def test_result_is_dropped_when_the_person_moves_on_during_the_check(judge, drawn, renders, monkeypatch, change):
    """보는 사이에 되돌아갔거나 영상이 바뀌었으면 그 결과로 아무것도 고치지 않는다."""
    judge.found = [[OPPOSITE]]
    sf_id = _ready()
    assert worker.process_shortform()
    _during(monkeypatch, judge, "mismatch", lambda: _change(sf_id, **change))
    assert worker.process_final_check()
    last = _load(sf_id)
    assert not last.options.get(self_fix.KEY) and not (last.options.get(final_review.KEY) or {}).get("items") and drawn == []


def test_worker_dying_during_the_check_is_tried_only_so_often(judge, drawn, renders, monkeypatch):
    """보다가 워커가 죽으면 다시 보되, 정한 횟수 뒤에는 그만두고 영상은 그대로 둔다."""
    sf_id = _ready()
    assert worker.process_shortform()
    video = _load(sf_id).video

    def die():
        raise SystemExit("워커 죽음")

    _during(monkeypatch, judge, "mismatch", die)
    for _ in range(final_review.TRIES_MAX):
        with pytest.raises(SystemExit):
            worker.process_final_check()
    assert worker.process_final_check()  # 그만둔다(더 묻지 않는다)
    last = _load(sf_id)
    assert not last.options.get(final_review.TODO_KEY) and (last.status, last.video) == (M.SF_FINAL_REVIEW, video)
    assert judge.asked.count("mismatch") == final_review.TRIES_MAX


def test_look_changed_while_comparing_is_not_undone(judge, drawn, renders, monkeypatch):
    """#152: 고친 영상을 버리고 예전 영상으로 갈 때, 그 사이에 사람이 바꾼 그림 느낌은 둔다."""
    judge.found = [[OPPOSITE], []]
    judge.better = "before"
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check()

    def change() -> None:
        with SessionLocal() as session:
            sf = session.get(M.Shortform, sf_id)
            kept.put(sf, "picture_look", "render3d")
            session.commit()

    _during(monkeypatch, judge, "video", change)
    _work()
    last = _load(sf_id)
    assert last.view["fix"]["result"] == "old" and last.options["picture_look"] == "render3d"


def test_motion_trouble_without_motion_does_not_redraw_the_picture(judge, drawn, renders):
    judge.found = [[{**OPPOSITE, "by": "motion"}]]
    sf_id = _ready()
    assert worker.process_shortform()
    _work()
    last = _load(sf_id)
    assert drawn == [] and len(renders) == 1 and last.view["fix"]["result"] == "none"
