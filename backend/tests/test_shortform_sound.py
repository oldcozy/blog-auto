"""숏폼 소리(이슈 #147): 만든 소리의 길이·크기·끊김, 말할 때 낮추기, 화면·말에 맞추기, 실패하면 기본, 소리만 다시 섞기."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models, users, worker
from app.ai import claude_code
from app.ai import shortform as writer
from app.ai import sound as planner
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, sound, soundtrack

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")
RATE = sound.RATE


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        with SessionLocal() as session:
            for table in (models.ShortformAsset, models.Shortform):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)

    wipe()
    yield
    wipe()


# ---------- 만든 소리 ----------

@pytest.mark.parametrize("name", list(sound.EFFECTS))
def test_effect_has_length_size_and_soft_edges(name):
    rule = sound.EFFECTS[name]
    made = sound.effect(name)
    assert made.dtype == np.float32 and np.isfinite(made).all()
    assert len(made) / RATE == pytest.approx(rule.seconds, abs=0.02)
    assert np.abs(made).max() == pytest.approx(1.0, abs=0.01)
    assert float(np.sqrt(np.mean(made ** 2))) > 0.05  # 거의 안 들리는 소리는 없다
    assert abs(made[0]) < 0.02 and abs(made[-1]) < 0.02  # 앞뒤가 툭 끊기지 않는다
    assert np.array_equal(made, sound.effect(name))  # 다시 만들어도 같은 소리
    longer = sound.effect(name, 60)
    assert len(longer) / RATE == pytest.approx(rule.longest, abs=0.02)


@pytest.mark.parametrize("name", list(sound.BEDS))
def test_bed_is_calm_and_never_cuts_out(name):
    made = sound.bed(name, 21.3)
    assert len(made) == round(21.3 * RATE)
    assert np.abs(made).max() < 0.5
    loud = [float(np.sqrt(np.mean(made[i:i + RATE // 2] ** 2))) for i in range(RATE, len(made) - 2 * RATE, RATE // 2)]
    assert min(loud) > sound.BED_RMS * 0.35 and max(loud) < sound.BED_RMS * 2.2  # 마디가 바뀌어도 비거나 튀지 않는다
    assert np.abs(np.diff(made)).max() < 0.05  # 이어 붙인 곳에서 딱 소리가 나지 않는다
    assert abs(made[0]) < 0.01 and abs(made[-1]) < 0.01


def test_there_are_enough_sounds_and_no_audio_files():
    assert len(sound.EFFECTS) >= 12 and set(sound.BEDS) == {"bright", "calm", "tense"}
    root = Path(sound.__file__).parents[1]
    assert not [p for p in root.rglob("*") if p.suffix in (".wav", ".mp3", ".ogg", ".m4a") and "shortform" in str(p)]


# ---------- 말할 때 낮추기 ----------

def _voice(total: float, spans) -> np.ndarray:
    made = np.zeros(int(total * RATE), dtype=np.float32)
    for start, end in spans:
        q = np.arange(int((end - start) * RATE)) / RATE
        made[int(start * RATE):int(start * RATE) + len(q)] = 0.25 * np.sin(2 * np.pi * 220 * q)
    return made


def _rms(track, start, end):
    return float(np.sqrt(np.mean(track[int(start * RATE):int(end * RATE)] ** 2)))


def test_background_and_effects_go_down_while_talking():
    voice = _voice(12, [(4, 8)])
    quiet, talked = sound.mix(12, [], "tense"), sound.mix(12, [], "tense", voice=voice) - voice
    assert _rms(talked, 5, 7.5) / _rms(quiet, 5, 7.5) == pytest.approx(sound.BED_DUCK, abs=0.03)
    assert _rms(talked, 1, 3) == pytest.approx(_rms(quiet, 1, 3), rel=0.03)  # 말이 없으면 그대로
    assert _rms(talked, 9, 10.5) == pytest.approx(_rms(quiet, 9, 10.5), rel=0.03)
    wind = [sound.Placed("wind", 4.5, 0.2, 3.0)]
    alone, under = sound.mix(12, wind, "none"), sound.mix(12, wind, "none", voice=voice) - voice
    assert _rms(under, 5, 7) / _rms(alone, 5, 7) == pytest.approx(sound.EFFECT_DUCK, abs=0.03)


def test_silent_voice_does_not_duck():
    assert sound.duck_curve(np.zeros(RATE * 2, dtype=np.float32)).max() == 0


def test_volume_changes_only_background_and_effects():
    voice = _voice(6, [(1, 5)])
    small, big = (sound.mix(6, [], "calm", sound.VOLUMES[size], voice) - voice for size in ("small", "big"))
    assert _rms(big, 0, 5) / _rms(small, 0, 5) == pytest.approx(1.5 / 0.6, rel=0.02)


# ---------- 화면·말에 맞추기 ----------

RECIPE = {"effects": [{"type": "reveal", "at": [0.25, 0.45]}, {"type": "stream", "fill_at": [0.45, 0.65]},
                      {"type": "ripple", "start": 0.5, "end": 1.0}, {"type": "sweep"}, {"type": "stream", "fill_at": "?"}]}


def _scenes():
    return [sound.SceneTime(1, 0.0, 4.0, "첫 장면", words=[("첫", 0.2), ("장면", 0.9)]),
            sound.SceneTime(2, 4.0, 4.0, "걸쇠가 탁", moments=sound.recipe_moments(RECIPE, 4.0, 4.0), words=[("걸쇠가", 4.3), ("탁", 7.1)]),
            sound.SceneTime(3, 8.0, 4.0, "끝")]


def test_recipe_moments_are_seconds_in_the_video():
    found = {m.text: (m.at, m.end) for m in sound.recipe_moments(RECIPE, 4.0, 4.0)}
    assert found["겉이 걷히고 속이 드러남"] == (5.0, 5.8)
    assert found["관 속을 액체·공기가 차올라 흐름"] == (5.8, 6.6)
    assert found["물결이 퍼짐"] == (6.0, 8.0)


def test_sounds_snap_to_the_moment_or_the_word():
    plan = {"sounds": [{"scene": 2, "at": 1.2, "name": "whoosh"}, {"scene": 2, "at": 3.0, "name": "click", "level": "strong"},
                       {"scene": 3, "at": 2.0, "name": "wind", "seconds": 30}, {"scene": 9, "at": 0, "name": "click"},
                       {"scene": 1, "at": 0, "name": "laser"}]}
    placed = sound.place(plan, _scenes())
    assert [(p.name, p.at) for p in placed] == [("whoosh", 5.0), ("click", 7.1), ("wind", 10.0)]
    assert placed[1].gain > placed[0].gain
    assert placed[2].seconds == pytest.approx(2.0)  # 영상 끝을 넘지 않는다


def test_whoosh_peaks_at_the_cut():
    made = sound.mix(6, [sound.Placed("whoosh", 3.0, 0.5)], "none")
    size = RATE // 50
    loud = [float(np.sqrt(np.mean(made[i:i + size] ** 2))) for i in range(0, len(made) - size, size)]
    assert abs(np.argmax(loud) * 0.02 - 3.0) < 0.12


# ---------- Claude가 정한 자리 ----------

def _answer(*sounds, bed="tense"):
    return json.dumps({"bed": bed, "sounds": list(sounds)}, ensure_ascii=False)


def test_plan_uses_only_known_names_and_asks_again_once():
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return _answer({"scene": 2, "at": 1, "name": "laser"}) if len(asked) == 1 else _answer(
            {"scene": 2, "at": 1, "name": "click", "level": "huge"}, {"scene": 2, "at": 99, "name": "click"})

    made = planner.plan_sounds("주제", _scenes(), ask=ask)
    assert len(asked) == 2 and "laser" in asked[1]
    assert made == {"bed": "tense", "sounds": [{"scene": 2, "at": 1.0, "name": "click", "level": "normal", "why": ""}]}
    for word in (*sound.EFFECTS, "겉이 걷히고 속이 드러남", "3.1 탁"):
        assert word in asked[0]


def test_plan_keeps_at_most_three_a_scene_and_may_be_empty():
    many = [{"scene": 1, "at": i * 0.5, "name": "drip"} for i in range(6)]
    assert len(planner.finish(json.loads(_answer(*many)), _scenes())["sounds"]) == planner.PER_SCENE
    assert planner.finish({"bed": "?", "sounds": []}, _scenes()) == {"bed": "calm", "sounds": []}
    with pytest.raises(writer.ShapeError):
        planner.finish({"sounds": "많이"}, _scenes())


def _job(voice_path: str = "", **more) -> jobs.RenderJob:
    scenes = [{"n": n, "text": f"장면 {n}입니다", "seconds": 2.0} for n in (1, 2, 3)]
    return jobs.RenderJob(77, scenes, {}, voice_path, None, topic="주제", **more)


def test_failed_plan_means_background_and_transitions_only():
    def broken(*args):
        raise claude_code.ClaudeLimitError("한도")

    plan, source = soundtrack.choose(_job(), _scenes(), broken)
    assert source == soundtrack.FALLBACK and plan["bed"] == "calm" and "key" not in plan  # 다음에 다시 묻는다
    assert [(s["scene"], s["name"], s["at"]) for s in plan["sounds"]] == [(2, "whoosh", 0.0), (3, "whoosh", 0.0)]


def test_saved_plan_is_reused_until_the_scenes_change():
    asked = []

    def plan(topic, scenes, shown):
        asked.append(topic)
        return {"bed": "bright", "sounds": []}

    first, _ = soundtrack.choose(_job(), _scenes(), plan)
    again, source = soundtrack.choose(_job(sound={"plan": first}), _scenes(), plan)
    assert again == first and source == soundtrack.CLAUDE and len(asked) == 1
    moved = _scenes()
    moved[1].text = "바뀐 글"
    soundtrack.choose(_job(sound={"plan": first}), moved, plan)
    assert len(asked) == 2


# ---------- 영상에 넣기 ----------

def _tone(path: Path, seconds: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=f=300:d={seconds}", "-af",
                    "volume='if(lt(mod(t,2),1.4),1,0)':eval=frame", "-c:a", "aac", str(path)], check=True)
    return path


def _video(path: Path, seconds: float = 6.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=s=180x320:r=30:d={seconds}", "-f", "lavfi",
                    "-i", "anullsrc=r=48000:cl=stereo", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                   check=True)
    return path


def _video_hash(path: Path) -> str:
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-map", "0:v", "-c", "copy", "-f", "md5", "-"],
                          capture_output=True, text=True, check=True).stdout.strip()


@needs_ffmpeg
def test_sound_goes_in_without_touching_the_picture(tmp_path):
    video, voice = _video(tmp_path / "v.mp4"), _tone(tmp_path / "voice.m4a", 6)
    out = tmp_path / "out.mp4"
    record = soundtrack.add(_job(voice_path="x"), video, out, tmp_path / "w", voice, [2.0, 2.0, 2.0], [[], [], []],
                            plan=lambda *a: {"bed": "calm", "sounds": [{"scene": 2, "at": 0.5, "name": "click", "level": "strong"}]})
    assert _video_hash(out) == _video_hash(video)  # 화면은 다시 그리지 않는다
    loud, peak = sound.measure(["-i", str(out)])
    assert loud == pytest.approx(sound.LOUDNESS, abs=1.5) and peak < -0.5  # 약 -14 LUFS, 터지지 않는다
    assert record["made"] == {"on": True, "bed": "auto", "volume": "normal", "count": 1, "used_bed": "calm", "source": "claude"}
    assert record["plan"]["sounds"][0]["name"] == "click"


@needs_ffmpeg
def test_new_video_survives_a_broken_sound(tmp_path, monkeypatch):
    part = _video(tmp_path / "video-1.mp4.part.mp4")
    before = part.read_bytes()
    monkeypatch.setattr(sound, "into_video", lambda *a, **k: (_ for _ in ()).throw(sound.SoundError("고장")))
    record = soundtrack.add_to_new(_job(), part, tmp_path / "w", None, [2.0, 2.0, 2.0], [[], [], []])
    assert part.read_bytes() == before and record["made"]["failed"] and not record["made"]["on"]


# ---------- 화면: 소리만 다시 ----------

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _final(**values) -> int:
    with SessionLocal() as session:
        me = users.local_user(session)
        sf = models.Shortform(owner_id=me.id, status=models.SF_FINAL_REVIEW, topic="주제", title="제목", seed="주제", target_seconds=55,
                              scenes=_job().scenes, topic_approved_at=models._now(), script_approved_at=models._now(), video_seconds=6.0,
                              options={"voice": {"mode": "none"}}, **values)
        session.add(sf)
        session.flush()
        path = _video(jobs.shortform_dir(sf.id) / "video-old.mp4")
        sf.video_path = jobs._relative(path)
        picture = path.with_name("scene.png")
        picture.write_bytes(b"png")
        for n in (1, 2, 3):
            session.add(models.ShortformAsset(shortform_id=sf.id, scene_no=n, kind=models.SF_ASSET_UPLOAD, status=models.SF_ASSET_DONE,
                                              path=jobs._relative(picture)))
        session.commit()
        return sf.id


@needs_ffmpeg
def test_changing_sound_only_mixes_again(client, monkeypatch):
    sf_id = _final()
    old = client.get(f"/api/shortforms/{sf_id}").json()
    assert old["sound"]["on"] and old["sound"]["bed"] == "auto" and old["sound"]["made"] is None and not old["sound"]["locked"]
    with SessionLocal() as session:
        before = Path(get_settings().upload_dir) / session.get(models.Shortform, sf_id).video_path
    picture = _video_hash(before)
    from app.clips import render as clip_render

    monkeypatch.setattr(clip_render, "render", lambda *a, **k: pytest.fail("장면을 다시 그리면 안 된다"))
    sent = client.post(f"/api/shortforms/{sf_id}/sound", json={"on": True, "bed": "bright", "volume": "big"})
    assert sent.status_code == 200 and sent.json()["status"] == models.SF_RENDER_QUEUED
    assert client.post(f"/api/shortforms/{sf_id}/sound", json={"on": False}).status_code == 409  # 섞는 중
    assert worker.process_shortform()
    done = client.get(f"/api/shortforms/{sf_id}").json()
    assert done["status"] == models.SF_FINAL_REVIEW and not done["error"]
    assert done["sound"]["made"]["used_bed"] == "bright" and done["sound"]["made"]["bed_text"] == "밝음"
    assert done["video_seconds"] == pytest.approx(6.0, abs=0.1)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        after = Path(get_settings().upload_dir) / sf.video_path
        assert "remix" not in sf.options["sound"]
    assert after != before and not before.exists() and _video_hash(after) == picture
    assert not list(after.parent.glob("work-*")) and not list(after.parent.glob("*.part"))

    client.post(f"/api/shortforms/{sf_id}/sound", json={"on": False})  # 끄면 목소리만(여기서는 무음)
    assert worker.process_shortform()
    off = client.get(f"/api/shortforms/{sf_id}").json()["sound"]
    assert off["made"]["on"] is False and off["on"] is False
    with SessionLocal() as session:
        quiet = Path(get_settings().upload_dir) / session.get(models.Shortform, sf_id).video_path
    assert sound.measure(["-i", str(quiet)])[0] < -60


@needs_ffmpeg
def test_failed_remix_keeps_the_old_video(client, monkeypatch):
    sf_id = _final()
    monkeypatch.setattr(sound, "into_video", lambda *a, **k: (_ for _ in ()).throw(sound.SoundError("고장")))
    client.post(f"/api/shortforms/{sf_id}/sound", json={"on": True, "bed": "calm"})
    assert worker.process_shortform()
    done = client.get(f"/api/shortforms/{sf_id}").json()
    assert done["status"] == models.SF_FINAL_REVIEW and done["has_video"] and "예전 영상 그대로" in done["error"]
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        assert (Path(get_settings().upload_dir) / sf.video_path).is_file() and "remix" not in sf.options["sound"]


def test_sound_choice_before_the_video_is_only_saved(client):
    sf_id = _final()
    with SessionLocal() as session:
        session.get(models.Shortform, sf_id).status = models.SF_VOICE_WAIT
        session.commit()
    done = client.post(f"/api/shortforms/{sf_id}/sound", json={"on": False, "bed": "none", "volume": "small"}).json()
    assert done["status"] == models.SF_VOICE_WAIT and done["sound"]["on"] is False and done["sound"]["bed"] == "none"
    assert client.post(f"/api/shortforms/{sf_id}/sound", json={"bed": "loud"}).status_code == 422
    with SessionLocal() as session:
        session.get(models.Shortform, sf_id).status = models.SF_APPROVED
        session.commit()
    assert client.post(f"/api/shortforms/{sf_id}/sound", json={"on": True}).status_code == 409


def test_voice_taken_from_a_sounded_video_gets_no_second_background():
    sf = models.Shortform(voice_path="v.m4a", options={"voice": {"mode": "upload", "with_sound": True}, "sound": {"on": True}})
    assert jobs.sound_options(sf)["on"] is False
    assert "이미 섞여" in soundtrack.locked_reason(sf)
