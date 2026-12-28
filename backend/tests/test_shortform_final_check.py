"""완성본 검수(이슈 #147): 1초 간격 그림표와 자막 시간표, 최대 3개, 실패해도 영상은 완성."""

import io
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete

from app import models, users, worker
from app.ai import claude_code
from app.ai import picture_check as critic
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import final_review, jobs, opening, picture_review
from app.shortform import render as sf_render

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    def wipe():
        with SessionLocal() as session:
            for table in (models.ShortformAsset, models.Shortform):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)

    monkeypatch.setattr(picture_review, "on", lambda: True)
    wipe()
    yield
    wipe()


def _video(path: Path, seconds: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=s=216x384:r=30:d={seconds}", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@needs_ffmpeg
def test_one_cell_a_second(tmp_path):
    video = _video(tmp_path / "v.mp4", 23)
    (tmp_path / "w").mkdir()
    sheets = final_review.sheets_of(video, [(0.0, 1), (12.0, 2)], tmp_path / "w")
    assert len(sheets) == 2
    size = (final_review.CELL[0] * final_review.COLUMNS, final_review.CELL[1] * final_review.ROWS)
    assert all(Image.open(io.BytesIO(sheet)).size == size for sheet in sheets)
    last = Image.open(io.BytesIO(sheets[1])).convert("L")
    w, h = final_review.CELL
    assert last.crop((2 * w, 0, 3 * w, h)).getextrema()[1] > 200  # 22초 칸
    assert last.crop((3 * w, 0, 4 * w, h)).getextrema()[1] < 30  # 23초부터는 없다


def test_table_counts_scene_starts_like_the_renderer():
    data = jobs.RenderJob(1, [{"n": 1}, {"n": 2}], {}, "", None)
    assert final_review.table_of(data, [2.0, 3.0], [[(0, 1, "==하나=="), (1, 2, "둘")], [(0.5, 3, "셋")]]) == [
        (0.0, 1.0, 1, "하나"), (1.0, 2.0, 1, "둘"), (2.5, 5.0, 2, "셋")]


def test_at_most_three_and_only_real_scenes():
    raw = [{"n": n, "at": n, "why": f"어긋남 {n}"} for n in (9, 1, 1, 2, 3, 4)] + [{"n": 5, "why": ""}, "?"]
    asked = []
    found = critic.mismatches([b"a", b"b"], [(0, 1, 1, "글")], [1, 2, 3, 4, 5],
                              lambda parts: asked.append(parts) or json.dumps({"mismatches": raw}))
    assert [item["n"] for item in found] == [1, 2, 3] and found[0] == {"n": 1, "at": 1.0, "why": "어긋남 1", "kind": "other", "by": "picture", "fix": ""}
    assert asked[0][:2] == [b"a", b"b"] and "0.0~1.0초 장면 1: 글" in asked[0][2]


def _ready() -> int:
    with SessionLocal() as session:
        sf = models.Shortform(owner_id=users.local_user(session).id, status=models.SF_RENDER_QUEUED, topic="주제", title="제목", seed="주제",
                              target_seconds=55, scenes=[{"n": n, "text": f"장면 {n}", "seconds": 2.0} for n in (1, 2)], topic_approved_at=models._now(),
                              script_approved_at=models._now(), options={"voice": {"mode": "none"}})
        session.add(sf)
        session.flush()
        for n in (1, 2):
            session.add(models.ShortformAsset(shortform_id=sf.id, scene_no=n, kind=models.SF_ASSET_UPLOAD, status=models.SF_ASSET_DONE, path="x.jpg"))
        session.commit()
        return sf.id


def _render(monkeypatch):
    """장면을 그리지 않는 렌더: 작은 영상만 둔다."""
    def fake(data):
        path = _video(jobs.shortform_dir(data.shortform_id) / f"video-{jobs.new_stamp()}.mp4", 4)
        return sf_render.Rendered(jobs._relative(path), 4.0)

    monkeypatch.setattr(sf_render, "render_job", fake)


@needs_ffmpeg
def test_result_is_shown_and_a_new_video_is_looked_at_again(monkeypatch):
    _render(monkeypatch)
    answers = [{"mismatches": [{"n": 2, "at": 3, "why": "말은 닫힌다는데 열려 있음"}]}, {"mismatches": []}]
    monkeypatch.setattr(critic, "_ask", lambda parts: json.dumps(
        {"stay": False, "why": "첫 화면이 밋밋함"} if '"stay"' in parts[-1] else answers.pop(0)))
    opening = {"still": False, "stay": False, "why": "첫 화면이 밋밋함"}
    sf_id = _ready()
    assert worker.process_shortform()
    with TestClient(app) as client:
        early = client.get(f"/api/shortforms/{sf_id}").json()  # 영상이 먼저 보이고 검수는 그 뒤에 한다(#145)
        assert early["status"] == models.SF_FINAL_REVIEW and early["has_video"] and early["final_review"]["checking"]
        assert worker.process_final_check()
        assert client.get(f"/api/shortforms/{sf_id}").json()["updated_at"] == early["updated_at"]  # 사람이 누른 것이 409가 되지 않게
        assert not worker.process_final_check()  # 한 번만 본다
        shown = client.get(f"/api/shortforms/{sf_id}").json()
        assert shown["status"] == models.SF_FINAL_REVIEW  # 저절로 다시 만들지 않는다
        assert shown["final_review"] == {"items": [{"n": 2, "at": 3.0, "why": "말은 닫힌다는데 열려 있음"}], "checked": True, "opening": opening}
        with SessionLocal() as session:
            session.get(models.Shortform, sf_id).status = models.SF_RENDER_QUEUED
            session.commit()
        assert client.get(f"/api/shortforms/{sf_id}").json()["final_review"] is None  # 다시 만드는 동안 옛 말을 보이지 않는다
        assert worker.process_shortform() and worker.process_final_check()
        assert client.get(f"/api/shortforms/{sf_id}").json()["final_review"] == {"items": [], "checked": True, "opening": opening}


@needs_ffmpeg
@pytest.mark.parametrize("error", [claude_code.ClaudeLimitError("한도"), ValueError("깨짐")])
def test_trouble_keeps_the_video(monkeypatch, error):
    _render(monkeypatch)
    monkeypatch.setattr(critic, "_ask", lambda parts: (_ for _ in ()).throw(error))
    sf_id = _ready()
    assert worker.process_shortform() and worker.process_final_check()
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        assert sf.status == models.SF_FINAL_REVIEW and sf.video_path and not sf.error
        assert sf.options[final_review.KEY] == {"items": [], "checked": False, "opening": {"still": False, "stay": None, "why": ""}}


@needs_ffmpeg
def test_still_first_second_is_noticed_by_code(tmp_path):
    """자막만 바뀌는 멈춘 그림은 '안 바뀜', 천천히라도 다가가는 카메라는 '바뀜'(#147)."""
    rng = np.random.default_rng(3)
    small = Image.fromarray(rng.integers(0, 255, (24, 14, 3), dtype=np.uint8)).resize((1080, 1920), Image.BICUBIC)
    small.save(tmp_path / "p.png")

    def film(name, filters):
        path = tmp_path / name
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(tmp_path / "p.png"), "-t", "3.5", "-vf", filters,
                        "-r", "30", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
        return path

    box = "drawbox=x=100:y=1080:w=800:h=90:color=white:t=fill:enable='gt(t,0.5)'"
    still = film("still.mp4", box)
    moving = film("move.mp4", "scale=2160:-1,crop=1080:1920:'(iw-ow)/2+t*60':'(ih-oh)/2'")
    assert opening.change(still) < opening.STILL_BELOW < opening.change(moving)
    assert Image.open(io.BytesIO(opening.sheet(moving))).size == (opening.CELL[0] * 5, opening.CELL[1])


def test_opening_answer_is_read_strictly():
    assert critic.opening(b"s", "말", lambda parts: '{"stay": true, "why": "궁금함"}') == {"stay": True, "why": "궁금함"}
    with pytest.raises(critic.writer.ShapeError):
        critic.opening(b"s", "말", lambda parts: '{"why": "x"}')
