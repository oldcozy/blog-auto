"""클립 6단계 편집 효과: 강도 묶음, 효과별 켜고 끄기, 박자 맞춤, 전환·색감·속도 변화·낱말 강조.

ffmpeg가 있으면(Docker) 실제로 영상을 만들어 본다.
"""

from dataclasses import replace
import io
import math
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, worker
from app.clips import beats, effects, render
from app.clips.render import Look, SceneInput, SceneJob
from app.db import SessionLocal
from app.main import app

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@pytest.fixture(autouse=True)
def _clean_queue():
    yield
    with SessionLocal() as session:
        for clip in session.scalars(select(models.Clip).where(models.Clip.status.in_(models.CLIP_WORKING))):
            clip.status = models.CLIP_FAILED
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


# ---------- 규칙 ----------

def test_presets_defaults_and_stored_overrides():
    # 7단계 새 기본(모든 스타일): 박자 맞춤 컷 · 바로 컷 · 아주 천천히 확대 · 속도 변화·가라오케·색감 없음
    base = effects.resolve(None, "story")
    assert base.preset == "base" and base.beat and not base.transitions and not base.speed and not base.karaoke
    assert base.motion and base.zoom == pytest.approx(1.03) and not base.punch and not base.pop and base.color == "none"
    assert effects.transition_for(base, 2, 5) is None
    assert effects.resolve({}, "shorts") == base  # 쇼츠 자막형 기본도 clean('추가 7')
    assert effects.resolve({"caption": "hand"}, "basic") == replace(base, caption="")
    assert effects.resolve({"preset": "normal"}, "story").karaoke  # 묶음을 저장한 예전 클립은 저장값 그대로
    light = effects.resolve({"preset": "light"}, "story")
    assert light.transitions and not light.karaoke and not light.speed and light.color == "none"
    strong = effects.resolve({"preset": "strong", "color": "film"}, "story")
    assert strong.pop and strong.punch and strong.zoom > light.zoom
    assert not effects.resolve({"preset": "normal"}, "story").pop  # 튀어나오는 자막은 '강하게'만
    assert effects.resolve({"preset": "normal", "motion": False}, "story").zoom == 1.0
    assert effects.stored("normal", {"beat": True, "speed": False}, "warm") == {
        "preset": "normal", "speed": False, "color": "warm"}  # 묶음 기본과 같은 값은 저장하지 않는다
    assert effects.resolve({"preset": "weird", "beat": "yes"}, "story").preset == "base"


def test_transition_schedule():
    normal = effects.resolve({"preset": "normal"}, "story")
    assert effects.transition_for(normal, 0, 5) is None
    kinds = [effects.transition_for(normal, i, 6)[0] for i in range(1, 6)]
    assert set(kinds) <= {"slideleft", "zoomin", "slideup"}
    strong = effects.resolve({"preset": "strong"}, "story")
    assert {"glitch", "flash", "whip"} <= {effects.transition_for(strong, i, 9)[0] for i in range(1, 9)}
    light = effects.resolve({"preset": "light"}, "story")
    assert effects.transition_for(light, 1, 5) is None and effects.transition_for(light, 4, 5)[0] == "slideleft"
    off = effects.resolve({"preset": "normal", "transitions": False}, "story")
    assert all(effects.transition_for(off, i, 5) is None for i in range(5))


# ---------- 박자 ----------

def _clicks(period=0.5, seconds=6.0, rate=beats.RATE):
    import numpy as np

    t = np.arange(int(seconds * rate)) / rate
    return (0.8 * np.sin(2 * math.pi * 220 * t) * np.exp(-12 * np.mod(t, period))).astype(np.float32)


def test_onsets_find_clicks_and_snap_moves_cuts():
    times = beats.find_onsets(_clicks())
    assert len(times) >= 10
    assert all(abs(t / 0.5 - round(t / 0.5)) * 0.5 < 0.05 for t in times)
    moved = beats.snap([2.2, 2.6, 2.7, 2.0], [0.5 * i for i in range(20)])
    assert sum(moved) == pytest.approx(9.5)
    edges = [sum(moved[:i + 1]) for i in range(3)]
    assert all(abs(e / 0.5 - round(e / 0.5)) < 1e-6 for e in edges)
    assert beats.snap([2.0, 2.0], []) == [2.0, 2.0]
    assert min(beats.snap([1.1, 3.0], [0.8])) >= beats.MIN_SCENE  # 너무 짧아지면 옮기지 않는다


# ---------- 명령 ----------

def _job(tmp_path, index=2, count=5):
    scene = SceneInput(photo=tmp_path / "p.jpg", text="입구부터 트리가", seconds=2.5)
    return SceneJob(index=index, count=count, scene=scene, photo=scene.photo, start=0, total=10, workdir=tmp_path)


def test_decorate_adds_transition_color_and_keeps_plain(monkeypatch, tmp_path):
    cmd = ["ffmpeg", "-i", "p.jpg", "-i", "c.png", "-filter_complex", "[0:v]null[p];[p]format=yuv420p[v]",
           "-map", "[v]", "out.mp4"]
    plain = effects.resolve(None, "shorts")
    assert render.decorate(list(cmd), _job(tmp_path), plain, tmp_path / "prev.mp4", 1e12) == cmd
    monkeypatch.setattr(render, "_last_frame", lambda previous, deadline: tmp_path / "last.jpg")
    normal = effects.resolve({"preset": "normal", "color": "warm"}, "story")
    job = _job(tmp_path, index=1)  # 첫 전환은 밀기
    out = render.decorate(list(cmd), job, normal, tmp_path / "prev.mp4", 1e12)
    graph = out[out.index("-filter_complex") + 1]
    assert "xfade=transition=slideleft" in graph and "colorbalance" in graph and graph.endswith("[v]")
    assert out[out.index("-filter_complex") - 1].endswith("last.jpg") and "[2:v]" in graph  # 새 입력은 2번
    strong = effects.resolve({"preset": "strong"}, "story")
    glitch = render.decorate(list(cmd), _job(tmp_path, index=2), strong, tmp_path / "prev.mp4", 1e12)
    assert "rgbashift" in glitch[glitch.index("-filter_complex") + 1] and "eval=frame" in " ".join(glitch)
    assert render.decorate(list(cmd), _job(tmp_path, index=0), strong, None, 1e12) == cmd  # 첫 장면: 펀치인 없음
    threaded = render.one_decoder_thread(out)
    assert threaded.count("-i") == 3 and all(threaded[i - 2:i] == ["-threads", "1"]
                                              for i, arg in enumerate(threaded) if arg == "-i")
    assert render.one_decoder_thread(threaded) == threaded  # 두 번 넣지 않는다


def test_speed_ramp_only_on_video_scenes_without_live_sound(tmp_path):
    scenes = [SceneInput(photo=tmp_path / "a.jpg", text="a", seconds=2),
              SceneInput(photo=tmp_path / "v.mp4", text="b", seconds=3, video=True, duration=10)]
    fx = effects.resolve({"preset": "normal", "beat": False}, "story")
    ramped = render.with_effects("ffmpeg", scenes, fx, None, "music", None, tmp_path)
    assert [s.ramp for s in ramped] == [False, True]
    assert not any(s.ramp for s in render.with_effects("ffmpeg", scenes, fx, None, "mix", None, tmp_path))
    job = SceneJob(index=1, count=2, scene=ramped[1], photo=ramped[1].photo, start=2, total=5, workdir=tmp_path)
    args = render.source_args(job)
    assert float(args[args.index("-t") + 1]) == pytest.approx(3 * render.RAMP_INPUT + 0.5)
    assert "setpts='if(lt(T-STARTT" in render.source_filter(job, 90, ("1", "0", "0"))


def test_karaoke_pieces_highlight_one_word_at_a_time():
    from app.clips.style_story import POP_SCALE, StoryStyle

    normal = StoryStyle(effects.with_effects(Look(style="story"), effects.resolve({"preset": "normal"}, "story")))
    pieces = normal._pieces("입구부터 트리가 있어서", 0.0, 1.5)
    assert [p[0] for p in pieces] == ["==입구부터== 트리가 있어서", "입구부터 ==트리가== 있어서", "입구부터 트리가 ==있어서=="]
    assert [p[4] for p in pieces] == [None, None, None]  # 핵심어 없는 영상: 읽는 낱말만 노랑(예전 그대로)
    keyed = StoryStyle(replace(normal.look, keywords=True))  # 핵심어가 있는 영상: 핵심어 노랑 고정, 읽는 낱말 번호로 흐리게
    assert [(p[0], p[4]) for p in keyed._pieces("==3800원== 앙버터", 0.0, 1.0)] == [("==3800원== 앙버터", 0),
                                                                                ("==3800원== 앙버터", 1)]
    assert pieces[0][2] == 0 and pieces[-1][3] == 1.5
    strong = StoryStyle(effects.with_effects(Look(style="story"), effects.resolve({"preset": "strong"}, "story")))
    assert strong._pieces("입구부터 트리가", 0.0, 1.0)[0][1] == POP_SCALE
    plain = StoryStyle(Look(style="story"))
    assert plain._pieces("입구부터 트리가", 0.0, 1.0) == [("입구부터 트리가", 1.0, 0.0, 1.0, None)]


# ---------- API·워커 ----------

def _clip(client) -> dict:
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), "plum").save(buf, "JPEG")
    files = [("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")) for i in range(3)]
    post_id = client.post("/api/posts", files=files, data={"store_name": "앙호두"}).json()["id"]
    with SessionLocal() as session:
        row = session.get(models.Post, post_id)
        row.status, row.title = models.DRAFT, "구미 송정동 빵집 앙호두 | 앙버터"
        session.commit()
    clip = client.post("/api/clips", json={"post_id": post_id, "make_script": False, "style": "story"}).json()
    scenes = [{"photo": i % 3 + 1, "text": t, "seconds": 2} for i, t in enumerate(["첫", "둘째 장면", "끝"])]
    return client.patch(f"/api/clips/{clip['id']}", json={"scenes": scenes}).json()


def test_effects_api_and_render_job_uses_them(client, monkeypatch):
    clip = _clip(client)
    assert clip["effects"]["preset"] == "base" and clip["effects"]["karaoke"] is False
    changed = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"preset": "strong", "beat": False,
                                                                          "color": "film"}})
    assert changed.status_code == 200, changed.text
    assert changed.json()["effects"] == {"preset": "strong", "beat": False, "speed": True, "transitions": True,
                                         "motion": True, "karaoke": True, "color": "film", "caption": "clean",
                                         "blog_tag": True}
    with SessionLocal() as session:
        assert session.get(models.Clip, clip["id"]).effects == {"preset": "strong", "beat": False, "color": "film"}
    assert client.patch(f"/api/clips/{clip['id']}", json={"effects": {"preset": "loud"}}).status_code == 422

    seen = []

    def fake_render(scenes, music, out, workdir, look=None, sound="music", voice=None):
        seen.append(look.effects)
        out.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return render.RenderResult(path=out, seconds=6, bytes=10, elapsed=0.1, peak_mb=0)

    monkeypatch.setattr(render, "render", fake_render)
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 200
    assert worker.process_one()
    assert seen and seen[0].preset == "strong" and seen[0].color == "film" and not seen[0].beat
    after = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"preset": "light"}}).json()
    assert after["video_stale"] is True


def test_caption_look_saved_alone_and_kept_with_effects(client):
    clip = _clip(client)
    assert clip["effects"]["caption"] == "clean"  # 해설형 기본: clean('추가 7')
    only = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"caption": "hand"}})
    assert only.status_code == 200, only.text
    assert only.json()["effects"]["caption"] == "hand" and only.json()["effects"]["preset"] == "base"
    with SessionLocal() as session:
        assert session.get(models.Clip, clip["id"]).effects == {"caption": "hand"}  # 효과 묶음은 저장하지 않는다
    kept = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"preset": "light"}}).json()
    assert kept["effects"]["caption"] == "hand" and kept["effects"]["preset"] == "light"
    old = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"caption": "bold"}}).json()  # 예전 이름
    assert old["effects"]["caption"] == "outline"
    assert client.patch(f"/api/clips/{clip['id']}", json={"effects": {"caption": "neon"}}).status_code == 422
    assert effects.resolve({"caption": "neon"}, "story").caption == "clean"  # 모르는 저장값은 기본
    assert effects.resolve({"caption": "hand"}, "basic").caption == ""  # 기본형·정보형은 고르기 없음
    assert effects.resolve({"caption": "hand"}, "shorts").caption == "hand"


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
@pytest.mark.parametrize("preset,color", [("light", "none"), ("strong", "film")])
def test_real_render_with_effects(tmp_path, preset, color):
    music = tmp_path / "beat.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "aevalsrc='0.8*sin(2*PI*220*t)*exp(-12*mod(t,0.5))':s=44100:d=12", str(music)], check=True)
    video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=6",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(video)], check=True)
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (720, 960), "#8a5a3c").save(photo)
    scenes = [SceneInput(photo=photo, text="앙호두", seconds=1.6),
              SceneInput(photo=photo, text="입구부터 트리가 있어서", seconds=2.2),
              SceneInput(photo=video, text="안쪽으로 들어갈수록 반짝여요", seconds=2.4, video=True, duration=6),
              SceneInput(photo=photo, text="자세한 건 블로그에", seconds=2.0)]
    look = effects.with_effects(Look(style="story", subline="구미 빵집", store_name="앙호두"),
                                effects.resolve({"preset": preset, "color": color}, "story"))
    result = render.render(scenes, music, tmp_path / "out.mp4", tmp_path / "work", look)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration",
                            "-of", "csv=p=0", str(result.path)], capture_output=True, text=True).stdout
    assert "1080,1920" in probe and abs(result.seconds - 10.2) < 0.2
