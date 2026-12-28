"""숏폼 움직임(이슈 #128, app/shortform/motion.py·motion_agent_api.py·app/ai/motion.py): 목소리 뒤·렌더 앞의 움직임 걸음.

노트북 프로그램은 여기 있는 가짜(Program: 진짜 HTTP API로 맡고 파일을 올린다)로, Claude는 ask를 바꿔 끼운 가짜로 한다.
"""

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select

from app import models, users, worker
from app.ai import claude_code
from app.ai import motion as writer
from app.clips import motion_recipe as recipes
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, motion
from app.shortform import render as sf_render
from app.timeutil import now

TOKEN = "m" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")
FLOW = {"version": 1, "camera": {"push": 0.08}, "parallax": 0.4,
        "effects": [{"type": "flow", "path": [[0.5, 0.2, 0.1], [0.5, 0.9, 0.2]], "strength": 0.8}]}
STEAM = {"version": 1, "camera": {"push": 0.05}, "parallax": 0.3,
         "effects": [{"type": "steam", "box": [0.2, 0.1, 0.8, 0.5]}]}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "trial_agent_token", TOKEN)
    monkeypatch.setattr(settings, "shortform_image_provider", "none")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    monkeypatch.setattr(motion, "_started", -1e9)  # 서버를 켠 지 오래된 셈
    monkeypatch.setattr(motion, "_last_clean", float("-inf"))
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        for table in (models.ShortformMotion, models.ShortformMotionRun, models.ShortformMotionSample, models.MotionAgentConnection,
                      models.ShortformAsset, models.Shortform, models.AiUsage):
            session.execute(delete(table))
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


class Claude:
    """가짜 Claude: 장면 번호마다 레시피와 판정을 정해 둔다. 부른 지시문은 asked에 남는다."""

    def __init__(self, monkeypatch):
        self.asked: list[tuple[str, str]] = []
        self.recipes: dict[int, object] = {}  # 장면 → 레시피(또는 차례로 줄 목록)
        self.reviews: dict[int, list] = {}  # 장면 → 차례로 줄 판정
        self.error: Exception | None = None
        monkeypatch.setattr(writer.writer, "_fake", lambda: False)
        monkeypatch.setattr(writer, "_ask", self.ask)

    def ask(self, parts) -> str:
        text = "\n".join(p for p in parts if isinstance(p, str))
        kind = "review" if "시험 그림입니다" in text else "plan"
        self.asked.append((kind, text))
        if self.error:
            raise self.error
        scenes = []
        for n in map(int, re.findall(r"\[장면 (\d+)\]", text)):
            if kind == "plan":
                recipe = self.recipes.get(n, FLOW)
                scenes.append({"n": n, "picture": f"도랑 물길 {n}", "recipe": recipe.pop(0) if isinstance(recipe, list) else recipe})
            else:
                left = self.reviews.get(n) or []
                scenes.append({"n": n, **(left.pop(0) if left else {"verdict": "ok", "score": 9})})
        return json.dumps({"scenes": scenes}, ensure_ascii=False)

    def count(self, kind: str) -> int:
        return sum(k == kind for k, _ in self.asked)


@pytest.fixture
def claude(monkeypatch):
    return Claude(monkeypatch)


_videos: dict[int, bytes] = {}


def _mp4(frames: int) -> bytes:
    """약속한 꼴의 장면 영상(1080×1920 h264 30fps, 소리 없음). 밝은 초록이라 완성 영상에서 알아볼 수 있다."""
    if frames not in _videos:
        out = Path(get_settings().upload_dir) / f"fake-{frames}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=0x00ff00:s=1080x1920:r=30",
                        "-frames:v", str(frames), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)], check=True)
        _videos[frames] = out.read_bytes()
        out.unlink()
    return _videos[frames]


def _sheet() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (2160, 1920), "navy").save(buffer, "JPEG")
    return buffer.getvalue()


class Program:
    """가짜 노트북 프로그램: scripts/motion/README.md(#127)의 약속대로만 말한다."""

    def __init__(self, client):
        self.client, self.number, self.done = client, 0, []

    def post(self, path: str, expect: int | None = 200, **kwargs):
        response = self.client.post(f"/api/motion/agent/{path}", headers={**AUTH, **kwargs.pop("headers", {})}, **kwargs)
        assert expect is None or response.status_code == expect, response.text
        return response

    def beat(self, engine: str = "3") -> None:
        self.post("heartbeat", json={"protocol_version": 1, "state": "idle", "engine": engine, "renderer": "fake", "free_mb": 1, "job": None})

    def claim(self, request_id: str = "") -> tuple[dict | None, str]:
        self.number += 1
        data = self.post("claim", json={"request_id": request_id or f"{self.number:032x}", "protocol_version": 1}).json()
        return data["job"], data.get("claim_token", "")

    def source(self, job, token, expect=200):
        response = self.client.get(f"/api/motion/agent/source/{job['id']}", headers={**AUTH, "X-Claim-Token": token})
        assert response.status_code == expect, response.text
        return response

    def send(self, job, token, expect: int = 200, body: bytes | None = None):
        if body is None:
            body = _sheet() if job["kind"] == "preview" else _mp4(recipes.frame_count(job["seconds"], job["fps"]))
        kind = "image/jpeg" if job["kind"] == "preview" else "video/mp4"
        return self.post(f"result/{job['id']}", expect, content=body, headers={
            "X-Claim-Token": token, "Content-Type": kind, "X-Content-Sha256": hashlib.sha256(body).hexdigest(),
            "X-Recipe-Hash": recipes.recipe_hash(job["recipe"])})

    def fail(self, job, token, code: str, expect: int = 200):
        return self.post(f"fail/{job['id']}", expect, json={"claim_token": token, "code": code, "detail": "시험"})

    def draw(self) -> dict | None:
        """일 하나를 처음부터 끝까지."""
        job, token = self.claim()
        if job is None:
            return None
        self.source(job, token)
        assert self.post(f"progress/{job['id']}", json={"claim_token": token, "done": 1, "total": 2}).json() == {"cancel": False}
        assert self.send(job, token).json() == {"accepted": True}
        self.done.append((job["kind"], job["scene"]))
        return job


@pytest.fixture
def program(client):
    made = Program(client)
    made.beat()
    return made


def _root() -> Path:
    return Path(get_settings().upload_dir)


def _make(client, count: int = 2, seconds: float = 1.0, card: bool = False, video: bool = False, **options) -> int:
    """그림이 다 준비된 '그림·목소리 고르기' 편."""
    with SessionLocal() as session:
        owner = users.local_user(session)
        texts = ["도랑을 따라\n빗물이 흘러요", "라면에서\n김이 올라와요", "아스팔트는\n층층이 쌓여요", "차들이\n달려요", "빛이 번져요", "잎이 흔들려요"]
        kinds = [models.SF_ASSET_GEN_IMAGE] * count
        if card:
            kinds[1] = models.SF_ASSET_CARD
        if video:
            kinds[-1] = models.SF_ASSET_UPLOAD_VIDEO
        sf = models.Shortform(owner_id=owner.id, seed="길", topic="길", title="길", status=models.SF_VOICE_WAIT, options=dict(options),
                              topic_approved_at=now(), script_approved_at=now(), scenes=[
                                  {"n": n, "text": texts[n - 1], "seconds": seconds, "visual": {"kind": kind, "text": "18년", "shot": "접사"}}
                                  for n, kind in enumerate(kinds, start=1)])
        session.add(sf)
        session.flush()
        folder = jobs.shortform_dir(sf.id)
        folder.mkdir(parents=True, exist_ok=True)
        for n, kind in enumerate(kinds, start=1):
            path = folder / f"scene-{n}.png"
            Image.new("RGB", (900, 1600), ("red", "orange", "purple", "blue", "white", "gray")[n - 1]).save(path)
            if kind == models.SF_ASSET_UPLOAD_VIDEO:
                path = folder / f"scene-{n}.mp4"
                path.write_bytes(_mp4(30))
            asset = models.ShortformAsset(scene_no=n, kind=kind, status=models.SF_ASSET_DONE, path=path.relative_to(_root()).as_posix(),
                                          seconds=1.0 if kind == models.SF_ASSET_UPLOAD_VIDEO else 0.0)
            sf.assets.append(asset)
            session.flush()
            if kind == models.SF_ASSET_CARD:
                background = folder / f"bg-{n}.png"
                Image.new("RGB", (900, 1600), "teal").save(background)
                jobs.set_card_background(sf, asset.id, background.relative_to(_root()).as_posix())
        session.commit()
        return sf.id


@pytest.fixture
def steady(monkeypatch):
    """장면 길이를 그대로 두는 목소리 걸음(목소리 없음). 길이는 시험이 정한다."""
    lengths: dict[int, float] = {}
    monkeypatch.setattr(jobs, "unvoiced_seconds", lambda scenes, clips: [lengths.get(int(s["n"]), s["seconds"]) for s in scenes])
    return lengths


def _get(client, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client, shortform_id: int, action: str, expect: int = 200, **data) -> dict:
    sf = _get(client, shortform_id)
    response = client.post(f"/api/shortforms/{shortform_id}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _start(client, shortform_id: int, **data) -> None:
    """[영상 만들기] → 목소리 걸음까지. 바뀐 것이 없어도 다시 만든다(again: 화면의 [그래도 다시 만들기], #145)."""
    _act(client, shortform_id, "render", voice_mode="none", **{"again": True, **data})
    assert worker.process_shortform() is True


def _rows(shortform_id: int) -> dict[int, models.ShortformMotion]:
    with SessionLocal() as session:
        run = motion.latest_run(session, shortform_id)
        rows = {row.scene_no: row for row in motion.rows_of(session, run.id)} if run else {}
        session.expunge_all()
        return rows


def _states(shortform_id: int) -> dict[int, str]:
    return {n: row.status for n, row in _rows(shortform_id).items()}


def _set_row(shortform_id: int, n: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.ShortformMotion, _rows(shortform_id)[n].id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _silence(seconds: float) -> None:
    with SessionLocal() as session:
        session.get(models.MotionAgentConnection, 1).last_seen_at = now() - timedelta(seconds=seconds)
        session.commit()


def _pump(program, shortform_id: int, limit: int = 60) -> None:
    """프로그램과 워커를 번갈아 돌려 움직임 걸음을 끝낸다."""
    for _ in range(limit):
        with SessionLocal() as session:
            if motion.open_run(session, shortform_id) is None:
                return
        while program.draw():
            pass
        worker.process_motion()
    raise AssertionError(f"움직임이 끝나지 않음: {_states(shortform_id)}")


def _fake_render(monkeypatch, dropped=()):
    """ffmpeg 없이 렌더 걸음만(받은 RenderJob을 seen에)."""
    seen = []

    def render(data):
        seen.append(data)
        path = jobs.shortform_dir(data.shortform_id) / f"video-{len(seen)}.mp4"
        path.write_bytes(b"x")
        return sf_render.Rendered(path.relative_to(_root()).as_posix(), 2.0, None, list(dropped))

    monkeypatch.setattr(jobs, "render_video", render)
    return seen


def _motion_files(shortform_id: int) -> set[str]:
    return {p.relative_to(_root()).as_posix() for p in motion.folder(shortform_id).glob("*")}


# ---------- 끝까지 ----------

@needs_ffmpeg
def test_whole_way_bad_preview_fixed_then_final_and_merged(client, program, claude, steady):
    """레시피 → 나쁜 시험 그림 → 고침 → 최종 → 합치기(진짜 ffmpeg): 자막·카드 글자는 그대로, 그림 자리에 장면 영상."""
    shortform_id = _make(client, 3, card=True, video=True)
    claude.reviews[1] = [{"verdict": "fix", "score": 3, "problems": "물길이 도랑을 벗어남", "recipe": STEAM}]
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "plan", 2: "plan"}  # 올린 영상 조각(3)은 건너뜀
    assert worker.process_shortform() is False  # 움직임이 끝날 때까지 렌더를 집지 않는다
    sf = _get(client, shortform_id)
    assert sf["status"] == "render_queued" and sf["status_label"] == "움직임 만드는 중 0/2" and sf["motion"]["eta_seconds"] > 0
    assert client.get("/api/shortforms").json()[0]["status_label"] == "움직임 만드는 중 0/2"

    assert worker.process_motion() is True  # 레시피
    job, token = program.claim()
    assert (job["kind"], job["width"], job["height"], job["fps"], job["seconds"]) == ("preview", 540, 960, 30, 1.0)
    source = Image.open(io.BytesIO(program.source(job, token).content))
    assert source.format == "JPEG" and source.width / source.height == pytest.approx(9 / 16, abs=0.002)
    program.send(job, token)
    _pump(program, shortform_id)
    rows = _rows(shortform_id)
    assert {n: row.status for n, row in rows.items()} == {1: "done", 2: "done"}
    assert rows[1].recipe == recipes.normalize(STEAM) and rows[1].attempts == 2 and rows[2].attempts == 1
    assert rows[1].history[0]["problems"] == "물길이 도랑을 벗어남"
    assert "벗어남" in claude.asked[-1][1]  # 고친 뒤 다시 볼 때 앞의 까닭을 보여 준다
    assert claude.count("plan") == 1  # 두 장면을 한 번에

    assert worker.process_shortform() is True
    sf = _get(client, shortform_id)
    assert sf["status"] == "final_review" and not sf["error"], sf["error"]
    assert [(s["n"], s["state"], s["label"]) for s in sf["motion"]["scenes"]] == [(1, "done", "김"), (2, "done", "흐르는 물")]
    with SessionLocal() as session:
        video = _root() / session.get(models.Shortform, shortform_id).video_path
    for at, white in ((0.5, False), (1.5, True)):  # 두 장면 모두 초록 장면 영상이 보이고, 카드 장면엔 글자 층이 얹혀 있다
        frame = _frame(video, at)
        r, g, b = frame.getpixel((20, 1800))
        assert g > 180 and r < 90 and b < 90
        top = frame.crop((100, 300, 980, 900))
        assert (top.convert("L").getextrema()[1] > 235) is white  # 초록은 150쯤
    assert _motion_files(shortform_id) == {row.path for row in rows.values()}  # 시험 그림은 지웠다


def _frame(video: Path, at: float) -> Image.Image:
    data = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1", "-f",
                           "image2pipe", "-c:v", "png", "-"], capture_output=True, check=True).stdout
    return Image.open(io.BytesIO(data)).convert("RGB")


@needs_ffmpeg
def test_motion_off_renders_exactly_like_before(client, program, claude, steady):
    """움직임을 끄면 걸음 자체가 없고, 렌더에 주는 것도 만든 영상도 지금과 같다."""
    shortform_id = _make(client, 2, card=True)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        before = jobs.RenderStep().prepare(session, sf)
        session.commit()
    path, _ = sf_render.render_job(before)
    old = hashlib.md5(_raw(_root() / path)).hexdigest()
    _start(client, shortform_id, motion=False)
    assert _rows(shortform_id) == {} and claude.asked == []
    assert worker.process_shortform() is True
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        assert sf.status == "final_review" and sf.options["motion"] is False
        assert hashlib.md5(_raw(_root() / sf.video_path)).hexdigest() == old
    view = _get(client, shortform_id)["motion"]
    assert view["on"] is False and view["scenes"] == []


def _raw(video: Path) -> bytes:
    return subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video), "-map", "0:v", "-vf", "scale=270:480", "-f",
                           "rawvideo", "-"], capture_output=True, check=True).stdout


# ---------- 프로그램이 꺼짐·죽음·늦음 ----------

def test_program_off_goes_straight_to_zoom(client, claude, steady, monkeypatch):
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 2)
    assert _get(client, shortform_id)["motion"] | {"on": True, "agent_online": False} == _get(client, shortform_id)["motion"]
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "failed", 2: "failed"} and claude.asked == []
    assert worker.process_shortform() is True
    assert seen[0].motions == {}
    view = _get(client, shortform_id)["motion"]
    assert "꺼져 있어 확대 방식" in view["note"] and {s["label"] for s in view["scenes"]} == {"확대 방식"}


def test_program_dies_midway_job_requeued_then_gives_up(client, program, claude, steady, monkeypatch):
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    worker.process_motion()
    job, token = program.claim()
    _set_row(shortform_id, job["scene"], lease_at=now() - timedelta(seconds=motion.LEASE_SECONDS + 5))
    worker.process_motion()
    assert _states(shortform_id)[job["scene"]] == "preview_queued"  # 다시 대기로
    program.send(job, token, 409)  # 늦게 살아난 프로그램의 결과는 버린다
    assert _motion_files(shortform_id) == set()
    again, token2 = program.claim()
    assert again["id"] == job["id"] and token2 != token
    _silence(motion.GIVE_UP_SECONDS + 5)  # 프로그램이 아예 꺼짐
    worker.process_motion()
    assert set(_states(shortform_id).values()) == {"failed"}
    assert worker.process_shortform() is True and seen[0].motions == {}
    assert "도중에 꺼져" in _get(client, shortform_id)["motion"]["note"]
    program.send(again, token2, 409)


@pytest.mark.parametrize("silent, waits", [(60, True), (motion.GIVE_UP_SECONDS + 60, True), (motion.DEPLOY_SILENCE + 60, False)])
def test_restart_just_before_the_step_waits_for_the_program(client, program, claude, steady, monkeypatch, silent, waits):
    """배포로 서버가 막 다시 떠 프로그램 연락이 오래돼 보여도 움직임을 버리지 않는다. 원래 꺼져 있던 것이면 바로 확대 방식."""
    monkeypatch.setattr(motion, "_started", time.monotonic())
    shortform_id = _make(client, 2)
    _silence(silent)
    _start(client, shortform_id)
    assert set(_states(shortform_id).values()) == {"plan" if waits else "failed"}
    if waits:
        program.beat()
        worker.process_motion()
        assert set(_states(shortform_id).values()) == {"preview_queued"}
        monkeypatch.setattr(motion, "_started", -1e9)
        _silence(motion.GIVE_UP_SECONDS + 5)  # 그래도 안 돌아오면 끝낸다
        worker.process_motion()
        assert set(_states(shortform_id).values()) == {"failed"}


def test_same_claim_overlapping_gives_one_job(client, program, claude, steady, monkeypatch):
    """대답을 못 받아 같은 claim을 다시 보낸 것이 앞 요청과 겹쳐도(sweep까지 함께 지나감) 일은 하나만 나간다."""
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    worker.process_motion()
    original, inner = motion.sweep, []

    def overlap(session):
        original(session)
        monkeypatch.setattr(motion, "sweep", original)
        with SessionLocal() as other:
            inner.append(motion.claim(other, "t" * 64))

    monkeypatch.setattr(motion, "sweep", overlap)
    with SessionLocal() as session:
        outer = motion.claim(session, "t" * 64)
    assert outer["id"] == inner[0]["id"]
    assert sorted(_states(shortform_id).values()) == ["preview_queued", "preview_running"]


def test_nul_and_very_long_errors_are_kept(client, program, claude, steady, monkeypatch):
    """Postgres 글 칸은 NUL을 못 받는다(SQLite는 받아서 여기서는 NUL이 남았는지로 본다)."""
    ask = claude.ask
    monkeypatch.setattr(writer, "_ask", lambda parts: ask(parts).replace("도랑 물길 1", "도랑\\u0000 물길"))
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    worker.process_motion()
    assert _rows(shortform_id)[1].picture == "도랑 물길"
    job, token = program.claim()
    program.post(f"fail/{job['id']}", json={"claim_token": token, "code": "glsl", "detail": "0:1 bad\0 " + "x" * 9000})
    row = _rows(shortform_id)[1]
    assert row.status == "review" and "bad" in row.error and "\0" not in row.error
    program.post("heartbeat", json={"engine": "1\0" + "y" * 300})


def test_program_waiting_for_memory_counts_as_off(client, program, claude, steady):
    """프로그램은 켜져 있지만 메모리가 모자라 일을 받지 않음: 영상이 시간 상한(45분)까지 기다리지 않고, 화면에는 꺼짐과 다르게 보인다."""
    def low():
        program.post("heartbeat", json={"engine": "1", "state": "waiting_memory", "free_mb": 300})

    def state():
        view = _get(client, shortform_id)["motion"]
        return view["agent_state"], view["agent_online"]

    shortform_id = _make(client, 1)
    assert state() == ("on", True)
    _start(client, shortform_id)
    low()
    assert state() == ("memory", False)
    worker.process_motion()
    assert _states(shortform_id) == {1: "preview_queued"}  # 잠깐은 기다린다
    _silence(motion.GIVE_UP_SECONDS + 5)
    low()
    worker.process_motion()
    assert _states(shortform_id) == {1: "failed"}
    assert _get(client, shortform_id)["motion"]["note"].startswith("노트북 메모리가 모자라")
    with SessionLocal() as session:
        session.get(models.MotionAgentConnection, 1).waiting_at = now() - timedelta(seconds=motion.ONLINE_SECONDS + 5)
        session.commit()
    assert state() == ("off", False)  # 쉰다는 연락도 끊겼으면 꺼진 것
    program.claim()  # 다시 일을 받으러 오면 켜진 것
    assert state() == ("on", True)


def test_program_first_seen_while_waiting_for_memory(client, claude, steady):
    """처음 켜자마자 메모리가 모자람: 켜진 것으로 보지 않고 바로 확대 방식."""
    Program(client).post("heartbeat", json={"engine": "1", "state": "waiting_memory"})
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "failed"}
    assert _get(client, shortform_id)["motion"]["note"] == motion.MEMORY_NOTE


def test_neighbour_cameras_are_told(client, program, claude, steady, monkeypatch):
    """묶음이 나뉘어도(4장씩) 앞뒤 장면의 카메라를 알려 줘 같은 쪽으로 움직이지 않게."""
    claude.recipes[4] = {**FLOW, "camera": {"push": -0.123}}
    shortform_id = _make(client, 6)
    _start(client, shortform_id)
    worker.process_motion()
    worker.process_motion()
    first, second = (text for kind, text in claude.asked if kind == "plan")
    assert "장면의 카메라(" not in first
    five, six = second.split("[장면 5]")[1].split("[장면 6]")
    assert "앞 장면의 카메라" in five and "-0.123" in five and "장면의 카메라(" not in six
    while program.draw():
        pass
    worker.process_motion()
    review = claude.asked[-1]
    assert review[0] == "review" and "뒤 장면의 카메라" in review[1]


def test_unreadable_picture_fails_only_that_scene(client, program, claude, steady, monkeypatch):
    original = motion.source_jpeg

    def broken(relative, card):
        if "scene-1" in relative:
            raise SyntaxError("broken PNG file")
        return original(relative, card)

    monkeypatch.setattr(motion, "source_jpeg", broken)
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    worker.process_motion()
    assert _states(shortform_id) == {1: "failed", 2: "preview_queued"}


def test_job_dying_three_times_falls_to_camera_then_zoom(client, program, claude, steady):
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    worker.process_motion()
    levels = []
    for _ in range(20):
        job, token = program.claim()
        if job is None:
            break
        levels.append((job["kind"], bool(job["recipe"]["effects"])))
        program.fail(job, token, "source")
    assert levels == [("preview", True)] * 3 + [("final", False)] * 3
    assert _states(shortform_id) == {1: "failed"}
    assert _get(client, shortform_id)["motion"]["working"] is False


def _fail_all(program, code: str, limit: int = 40) -> int:
    """워커와 프로그램을 번갈아 돌리며 그리는 일마다 실패시킨다. 실패시킨 수."""
    count = 0
    for _ in range(limit):
        worker.process_motion()
        job, token = program.claim()
        if job is None:
            break
        program.fail(job, token, code)
        count += 1
    return count


@pytest.mark.parametrize("code", ["engine", "memory", "slow"])
def test_broken_graphics_gives_up_after_five_failures(client, program, claude, steady, monkeypatch, code):
    """한 장도 못 그리고 프로그램 탓 실패가 5번이면 남은 장면을 기다리지 않는다(예전: 6장면에 36번)."""
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 6)
    _start(client, shortform_id)
    assert _fail_all(program, code) == motion.FAULTS_MAX
    assert set(_states(shortform_id).values()) == {"failed"}
    view = _get(client, shortform_id)["motion"]
    assert view["note"] == "노트북 그래픽에 문제가 있어 확대 방식으로 만들었어요" and view["working"] is False
    assert worker.process_shortform() is True and seen[0].motions == {}
    _act(client, shortform_id, "reopen-visual")  # 고친 뒤 다시 누르면 처음부터 센다
    _start(client, shortform_id)
    worker.process_motion()
    assert program.draw() is not None


def test_failures_after_a_success_do_not_stop_the_rest(client, program, claude, steady):
    """하나라도 그렸으면 그래픽 고장이 아니다: 못 그리는 장면만 내려가고 나머지는 계속."""
    shortform_id = _make(client, 3)
    _start(client, shortform_id)
    worker.process_motion()
    assert program.draw()["scene"] == 1
    assert _fail_all(program, "engine") > motion.FAULTS_MAX
    assert "그래픽" not in _get(client, shortform_id)["motion"]["note"]


@pytest.mark.parametrize("code", ["glsl", "recipe", "blank", "source"])
def test_recipe_or_picture_failures_are_not_the_machine(client, program, claude, steady, code):
    shortform_id = _make(client, 6)
    _start(client, shortform_id)
    assert _fail_all(program, code) > motion.FAULTS_MAX
    assert "그래픽" not in _get(client, shortform_id)["motion"]["note"]


def test_same_claim_and_same_result_twice_count_once(client, program, claude, steady):
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    worker.process_motion()
    first, token = program.claim("a" * 32)
    assert program.claim("a" * 32) == (first, token)  # 대답을 잃고 다시 보낸 claim
    program.send(first, token)
    files = _motion_files(shortform_id)
    assert program.send(first, token).json() == {"accepted": True}  # 대답을 잃고 다시 보낸 결과
    assert _motion_files(shortform_id) == files and _states(shortform_id)[first["scene"]] == "review"


def test_wrong_files_are_refused_and_retried(client, program, claude, steady):
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    worker.process_motion()
    job, token = program.claim()
    program.send(job, token, 422, body=b"not a picture")
    assert _states(shortform_id) == {1: "preview_queued"} and _motion_files(shortform_id) == set()
    program.draw()
    worker.process_motion()
    job, token = program.claim()
    assert job["kind"] == "final"
    if shutil.which("ffmpeg"):
        program.send(job, token, 422, body=_mp4(12))  # 30프레임이어야 하는데 짧다
        assert _states(shortform_id) == {1: "final_queued"}
    response = program.post(f"result/{job['id']}", 409, content=b"x", headers={"X-Claim-Token": "b" * 64})
    assert "필요 없어요" in response.json()["detail"]


# ---------- 겹침: 되돌리기·그만두기·지우기·그림 바뀜 ----------

@pytest.mark.parametrize("how", ["back", "cancel", "delete"])
def test_leaving_drops_late_results_and_never_renders(client, program, claude, steady, how):
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    worker.process_motion()
    job, token = program.claim()
    if how == "delete":
        sf = _get(client, shortform_id)
        assert client.delete(f"/api/shortforms/{shortform_id}").status_code == 204, sf
    else:
        _act(client, shortform_id, how, **({"to": "voice"} if how == "back" else {}))
    if how != "delete":
        assert program.post(f"progress/{job['id']}", json={"claim_token": token, "done": 1, "total": 9}).json() == {"cancel": True}
    program.send(job, token, 409)
    program.source(job, token, 409)
    assert not motion.folder(shortform_id).exists() or _motion_files(shortform_id) == set()
    asked = len(claude.asked)
    worker.process_motion()
    assert len(claude.asked) == asked and program.claim()[0] is None
    assert worker.process_shortform() is False
    with SessionLocal() as session:
        assert motion.open_run(session, shortform_id) is None
        if how == "delete":
            assert session.scalar(select(models.ShortformMotion.id)) is None


def test_going_back_while_claude_thinks_drops_the_answer(client, program, claude, steady):
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    real = claude.ask

    def ask(parts):
        _act(client, shortform_id, "back", to="voice")
        return real(parts)

    writer._ask = ask  # claude fixture의 monkeypatch가 되돌린다
    worker.process_motion()
    assert _states(shortform_id) == {1: "plan"} and _get(client, shortform_id)["status"] == "voice_wait"
    worker.process_motion()
    assert _states(shortform_id) == {1: "failed"} and _get(client, shortform_id)["status"] == "voice_wait"


@needs_ffmpeg
def test_unchanged_scenes_are_reused_changed_picture_and_length_are_not(client, program, claude, steady, monkeypatch):
    """그림·길이가 같으면 그대로, 길이만 바뀌면 통과한 레시피로 최종만, 그림이 바뀌면 처음부터."""
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 3)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    first = _rows(shortform_id)
    assert seen[0].motions == {n: (row.path, 1.0) for n, row in first.items()}
    _act(client, shortform_id, "reopen-visual")
    with SessionLocal() as session:  # 장면 3의 그림을 바꾼다
        asset = jobs.live_assets(session.get(models.Shortform, shortform_id))[3]
        new = jobs.shortform_dir(shortform_id) / "scene-3-new.png"
        Image.new("RGB", (900, 1600), "pink").save(new)
        asset.path = new.relative_to(_root()).as_posix()
        session.commit()
    steady[2] = 1.5
    program.done.clear()
    asked = len(claude.asked)
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "done", 2: "final_queued", 3: "plan"}
    _pump(program, shortform_id)
    assert sorted(program.done) == [("final", 2), ("final", 3), ("preview", 3)]
    assert all("[장면 3]" in text and "[장면 1]" not in text for _, text in claude.asked[asked:])
    worker.process_shortform()
    rows = _rows(shortform_id)
    assert rows[1].path == first[1].path and rows[2].recipe == first[2].recipe
    assert _motion_files(shortform_id) == {row.path for row in rows.values()}  # 바뀐 장면의 예전 영상은 지웠다


@needs_ffmpeg
def test_old_engine_and_given_up_scenes_start_over_when_made_again(client, program, claude, steady, monkeypatch):
    """[메인] 예전 엔진으로 그린 장면과 세 번 고치고도 카메라만으로 끝난 장면은 [영상 만들기]에서 처음부터 다시 정한다. 뺀 장면은 뺀 채로."""
    _fake_render(monkeypatch)
    shortform_id = _make(client, 4)
    claude.reviews[2] = [{"verdict": "fix", "problems": "너무 셈", "score": 2, "recipe": STEAM}] * 5
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    first = _rows(shortform_id)
    assert first[2].error == motion.CORE_GAVE_UP and motion.gave_up(first[2]) and first[2].history
    with SessionLocal() as session:
        rows = {row.scene_no: row for row in session.scalars(select(models.ShortformMotion).where(models.ShortformMotion.shortform_id == shortform_id))}
        rows[4].status = "off"
        session.commit()
    _act(client, shortform_id, "reopen-visual")
    _start(client, shortform_id)  # 엔진이 같으면 카메라만으로 끝난 장면만
    rows = _rows(shortform_id)
    assert _states(shortform_id) == {1: "done", 2: "plan", 3: "done", 4: "off"}
    assert rows[2].history == first[2].history and rows[2].recipe != first[2].recipe and not rows[2].error
    _act(client, shortform_id, "back", to="voice")
    worker.process_motion()  # 되돌린 걸음을 닫는다
    monkeypatch.setattr(recipes, "LOOK", "99")
    steady[3] = 1.5  # 길이까지 바뀌어도 예전 레시피로 최종만 그리지 않는다
    _start(client, shortform_id)
    rows = _rows(shortform_id)
    assert _states(shortform_id) == {1: "plan", 2: "plan", 3: "plan", 4: "off"}
    assert not rows[1].history and not rows[2].history
    _pump(program, shortform_id)
    worker.process_shortform()
    _act(client, shortform_id, "reopen-visual")
    _start(client, shortform_id)  # 새 엔진으로 그린 것은 다시 이어 쓴다
    assert _states(shortform_id) == {1: "done", 2: "done", 3: "done", 4: "off"}


@needs_ffmpeg
def test_old_engine_scene_is_kept_when_the_program_is_off(client, program, claude, steady, monkeypatch):
    """프로그램이 꺼져 있으면 다시 그릴 수 없으니, 예전 엔진의 장면 영상이라도 확대 방식 대신 쓴다."""
    _fake_render(monkeypatch)
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    _act(client, shortform_id, "reopen-visual")
    monkeypatch.setattr(recipes, "LOOK", "99")
    monkeypatch.setattr(motion, "_expected", lambda session: False)
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "done"}


def test_picture_changed_under_a_finished_scene_is_not_merged(client, program, claude, steady, monkeypatch):
    """만든 뒤 렌더 전에 그림이 바뀌었으면(손으로 DB를 고친 경우 등) 그 장면 영상은 쓰지 않는다."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg 없음")
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    with SessionLocal() as session:
        jobs.live_assets(session.get(models.Shortform, shortform_id))[1].path = "shortforms/other.png"
        session.commit()
    worker.process_shortform()
    assert list(seen[0].motions) == [2]


@needs_ffmpeg
def test_same_picture_used_as_card_background_is_drawn_again(client, program, claude, steady, monkeypatch):
    """그림 장면 → 글자 카드 → 다시 그림: 파일은 같아도 카드는 어둡게 깔아 쓰니 다른 쓰임으로 만든 장면 영상을 넣지 않는다."""
    seen = _fake_render(monkeypatch)
    as_card = {"on": False}
    monkeypatch.setattr(motion, "scene_source", lambda sf, asset: (asset.path, asset.scene_no == 1 and as_card["on"]))
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    assert set(seen[-1].motions) == {1, 2}
    for card in (True, False):
        before = _rows(shortform_id)
        as_card["on"] = card
        with SessionLocal() as session:  # 새 걸음 없이도 다른 쓰임의 영상은 고르지 않는다
            assert set(motion.finished_scenes(session, session.get(models.Shortform, shortform_id))) == {2}
        _act(client, shortform_id, "reopen-visual")
        _start(client, shortform_id)
        rows = _rows(shortform_id)
        assert rows[1].source_path == before[1].source_path and rows[1].card is card
        assert rows[1].status == "plan" and not rows[1].path and rows[2].path == before[2].path
        _pump(program, shortform_id)
        worker.process_shortform()
        assert set(seen[-1].motions) == {1, 2} and seen[-1].motions[1][0] != before[1].path


# ---------- Claude ----------

def test_three_bad_previews_use_best_or_camera(client, program, claude, steady):
    shortform_id = _make(client, 2)
    fix = {"verdict": "fix", "problems": "너무 셈"}
    claude.reviews[1] = [{**fix, "score": 4, "recipe": STEAM}, {**fix, "score": 7, "recipe": FLOW}, {**fix, "score": 5, "recipe": FLOW}]
    claude.reviews[2] = [{**fix, "score": 2, "recipe": STEAM}] * 5  # 세 번 + 핵심만 남겨 두 번. 시험의 그림은 올린 것이라 새로 그리지 않는다
    _start(client, shortform_id)
    finals = {}
    for _ in range(40):
        worker.process_motion()
        job, token = program.claim()
        if job is None:
            continue
        if job["kind"] == "final":
            finals[job["scene"]] = job["recipe"]
            if len(finals) == 2:
                break
        else:
            program.send(job, token)
    assert finals[1] == recipes.normalize(STEAM)  # 7점짜리(두 번째 시험 그림)
    assert finals[2]["effects"] == [] and "자연스럽지 않아" in _rows(shortform_id)[2].error
    assert _rows(shortform_id)[1].attempts == 3


# ---------- 세 번 실패한 뒤의 단계(이슈 #160) ----------

BAD = {"verdict": "fix", "problems": "차 둘레가 번짐", "score": 3, "recipe": STEAM}
BUSY = {"version": 1, "camera": {"push": 0.2, "pan": [0.1, 0], "zoom": [1.1, 1.3]}, "parallax": 0.8,
        "effects": [FLOW["effects"][0], STEAM["effects"][0]], "custom": {"glsl": "return c;"}}


def _ladder(shortform_id: int, change: str = "", ai: bool = True) -> None:
    """장면 1에 움직임 목표를 적고, 그림을 AI가 그린 것으로 한다."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        sf.scenes = [{**s, "visual": {**s["visual"], "shot": "aerial", "action": "Low-angle view of cars on a road",
                                      **({"change": change} if change and s["n"] == 1 else {})}} for s in sf.scenes]
        for asset in sf.assets:
            asset.ai_generated = ai
        session.commit()


@pytest.fixture
def redrawing(monkeypatch):
    """그림 새로 그리기: 가짜 제공자, 새 그림(2)이 낫다는 판정이 기본. 그린 지시문이 남는다."""
    from app.ai import picture_check
    from app.shortform import providers

    made = SimpleNamespace(prompts=[], better=2)
    real = providers.make_image
    monkeypatch.setattr(get_settings(), "shortform_image_provider", "fake")
    monkeypatch.setattr(providers, "make_image", lambda prompt, **more: made.prompts.append(prompt) or real(prompt, **more))
    monkeypatch.setattr(picture_check, "_ask", lambda parts: json.dumps({"better": made.better, "problems": []}))
    return made


def test_three_failures_keep_only_the_core_motion(client, program, claude, steady, redrawing):
    """통째로 버리지 않는다: 핵심 움직임 하나만 남긴 레시피를 새로 받아, 되면 그것으로 끝난다. 그림은 새로 그리지 않는다."""
    shortform_id = _make(client, 2)
    _ladder(shortform_id, "차가 앞으로 달린다")
    claude.reviews[1] = [BAD] * 3 + [{"verdict": "ok", "goal": True, "score": 8}]
    claude.recipes[1] = [BUSY, BUSY]
    _start(client, shortform_id)
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.status, row.level) == ("done", "core") and not redrawing.prompts
    assert [e["type"] for e in row.recipe["effects"]] == ["flow"] and "custom" not in row.recipe  # 둘째 효과·custom은 버린다
    assert row.recipe["camera"]["push"] <= writer.CORE_PUSH and row.recipe["camera"].get("pan", [0, 0]) == [0, 0]
    plan = [text for kind, text in claude.asked if kind == "plan"][-1]
    assert "핵심만: 이 장면은" in plan and "차 둘레가 번짐" in plan and "[핵심만 남기는 장면]" in plan
    scenes = _get(client, shortform_id)["motion"]["scenes"]
    assert scenes[0]["note"] == "여러 움직임이 어색해 핵심 움직임 하나만 넣었어요" and scenes[1]["note"] == ""


def test_core_failing_too_redraws_the_picture_once_then_tries_again(client, program, claude, steady, redrawing):
    shortform_id = _make(client, 2)
    _ladder(shortform_id, "차가 앞으로 달린다")
    claude.reviews[1] = [BAD] * 4 + [{**BAD, "redraw": "Place one large red car on an empty lane"}, {"verdict": "ok", "goal": True, "score": 8}]
    _start(client, shortform_id)
    old = _rows(shortform_id)[1].source_path
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.status, row.level) == ("done", "redrawn") and row.source_path != old and not absolute_exists(old)
    assert len(redrawing.prompts) == 1 and "one large red car" in redrawing.prompts[0] and "차가 앞으로 달린다" in redrawing.prompts[0]
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        assert jobs.live_assets(sf)[1].path == row.source_path  # 영상에도 새 그림이 들어간다
        assert set(motion.finished_scenes(session, sf)) == {1, 2}
    assert _get(client, shortform_id)["motion"]["scenes"][0]["note"] == "움직임이 잘 보이게 그림을 새로 그려 핵심 움직임만 넣었어요"


def absolute_exists(relative: str) -> bool:
    return (_root() / relative).exists()


def test_everything_failing_ends_with_the_camera_and_draws_once(client, program, claude, steady, redrawing, monkeypatch):
    """끝까지 안 되면 카메라만. 영상은 나오고, 다시 만들어도 같은 장면을 또 그리지 않는다."""
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 1)
    _ladder(shortform_id, "차가 앞으로 달린다")
    claude.reviews[1] = [BAD] * 40
    _start(client, shortform_id)
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.status, row.level, row.error) == ("done", "camera", motion.REDRAWN_GAVE_UP) and claude.count("review") == 7
    assert "그림까지 새로 그려도" in _get(client, shortform_id)["motion"]["scenes"][0]["note"]
    assert worker.process_shortform() and list(seen[0].motions) == [1]
    _act(client, shortform_id, "reopen-visual")
    _start(client, shortform_id)
    _pump(program, shortform_id)
    assert len(redrawing.prompts) == 1 and _rows(shortform_id)[1].error == motion.CORE_GAVE_UP


@pytest.mark.parametrize("why", ["uploaded", "worse", "off", "late", "full"])
def test_picture_is_kept_when_it_may_not_or_need_not_change(client, program, claude, steady, redrawing, monkeypatch, why):
    from app.shortform import redraws

    shortform_id = _make(client, 1)
    _ladder(shortform_id, "차가 앞으로 달린다", ai=why != "uploaded")
    if why == "worse":
        redrawing.better = 1
    elif why == "off":
        monkeypatch.setattr(get_settings(), "shortform_image_provider", "none")
    elif why == "late":
        monkeypatch.setattr(motion, "REDRAW_UNTIL", -1)
    elif why == "full":
        monkeypatch.setattr(redraws, "TOTAL_MAX", 0)
    claude.reviews[1] = [BAD] * 40
    _start(client, shortform_id)
    source = _rows(shortform_id)[1].source_path
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.status, row.level, row.error) == ("done", "camera", motion.CORE_GAVE_UP) and row.source_path == source and absolute_exists(source)
    assert len(redrawing.prompts) == (why == "worse") and claude.count("review") == 5


def test_leaving_while_the_picture_is_redrawn_changes_nothing(client, program, claude, steady, redrawing, monkeypatch):
    from app.shortform import picture_review

    shortform_id = _make(client, 1)
    _ladder(shortform_id, "차가 앞으로 달린다")
    claude.reviews[1] = [BAD] * 5
    real = picture_review.redraw
    monkeypatch.setattr(picture_review, "redraw", lambda job: (_act(client, shortform_id, "back", to="voice"), real(job))[1])
    _start(client, shortform_id)
    source = _rows(shortform_id)[1].source_path
    for _ in range(30):
        worker.process_motion()
        program.draw()
    assert len(redrawing.prompts) == 1 and _get(client, shortform_id)["status"] == "voice_wait"
    with SessionLocal() as session:
        assert jobs.live_assets(session.get(models.Shortform, shortform_id))[1].path == source
    assert absolute_exists(source)


def test_driving_guide_follows_the_visible_picture(client, program, claude, steady):
    """항공 그림인데 그림 지시가 "낮은 각도"라던 도로 장면(#160): 보이는 그림을 따르라고 하고, move는 엔진 6부터 맡긴다.
    비스듬히 본 굽은 길에서 차가 밭으로 나갔다(#166): 길 찍는 법과, 도로를 벗어났는지 꼭 보라는 말이 있다."""
    guide = writer.plan_parts([writer.PlanItem(1, "차들이 달려요", 4.0, _picture_bytes())])[0]
    assert "위에서 본 길(차 지붕이 보임)" in guide and "낮은 시점의 길" in guide
    assert "비스듬히 내려다본 굽은 길" in guide and "5~9점" in guide and "도로의 한가운데" in guide
    assert "바퀴가 도로를 벗어났는가" in writer.REVIEW_RULES and "차선을 넘었는가" in writer.REVIEW_RULES and '"END"' in writer.REVIEW_RULES
    for engine, blocked in (("5", True), ("6", False)):
        program.beat(engine)
        _start(client, _make(client, 1))
        worker.process_motion()
        plan = [text for kind, text in claude.asked if kind == "plan"][-1]
        assert ("이 장면에 쓸 수 없는 효과" in plan and "move" in plan.split("이 장면에 쓸 수 없는 효과")[1].splitlines()[0]) == blocked


def test_claude_is_told_why_the_car_went_less(client, program, claude, steady, monkeypatch):
    """엔진이 거리를 줄이거나 세운 까닭을 시험 그림과 함께 보인다(#171). 까닭을 모르면 거리만 두 배로 올렸다. 화면의 말은 그대로다."""
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    real = program.post
    notes = quote("도로를 알아보지 못해 거리를 줄임\n도로 안에서 갈 곳이 없어 <<1>>개를 세워 둠\0")
    monkeypatch.setattr(program, "post", lambda path, *args, **kwargs: real(path, *args, **(
        {**kwargs, "headers": {**kwargs["headers"], "X-Move-Notes": notes}} if path.startswith("result/") and not program.done else kwargs)))
    worker.process_motion()
    program.draw()
    program.draw()
    worker.process_motion()
    review = [text for kind, text in claude.asked if kind == "review"][0]
    told = [line for line in review.splitlines() if line.startswith("프로그램이 알린 것: ")]
    assert told == ["프로그램이 알린 것: <<도로를 알아보지 못해 거리를 줄임 · 도로 안에서 갈 곳이 없어 ‹‹1››개를 세워 둠>>"]
    assert "distance를 올려서 메우지 않습니다" in review and "road:false" in review
    assert "그리지 못했습니다" not in review
    _pump(program, shortform_id)
    assert _states(shortform_id) == {1: "done", 2: "done"} and not any("도로" in row.error for row in _rows(shortform_id).values())
    plain = writer.review_parts([writer.ReviewItem(1, "자막", 4.0, _picture_bytes(), FLOW, _sheet())])[0]
    assert "[프로그램이 알린 것]" not in plain  # 알린 것이 없으면 지시도 없다


def test_a_missed_goal_never_passes(client, program, claude, steady):
    """"부피가 늘어난다"는데 안 늘면, 통과라고 하거나 점수가 높아도 쓰지 않는다. 움직임이 없는 레시피도 그냥 넘기지 않는다."""
    shortform_id = _make(client, 2)
    _ladder(shortform_id, "크림의 부피가 늘어난다", ai=False)
    claude.reviews[1] = [{"verdict": "fix", "goal": False, "problems": "선이 안 올라감", "score": 9, "recipe": STEAM}] * 3
    claude.recipes[1] = [FLOW, {"version": 1, "camera": {"push": 0.1}, "effects": []}]
    _start(client, shortform_id)
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.level, row.error) == ("camera", motion.CORE_GAVE_UP)  # 9점이어도 가장 나은 것으로 쓰지 않는다
    plan = next(text for kind, text in claude.asked if kind == "plan")
    review = next(text for kind, text in claude.asked if kind == "review")
    assert "움직임 목표(첫째 기준): <<크림의 부피가 늘어난다>>" in plan and "[움직임 목표]" in plan
    assert "[움직임 목표 채점" in review and '"goal":true' in review


def test_scenes_without_a_goal_use_the_text_and_action():
    item = writer.PlanItem(1, "차들이 달려요", 4.0, _picture_bytes(), action="Low-angle view of cars")
    text = "\n".join(p for p in writer.plan_parts([item]) if isinstance(p, str))
    assert "Low-angle view of cars" in text and "보이는 그림에서 읽으세요" in text and "움직임 목표(첫째" not in text and "[움직임 목표]" not in text
    seen = writer.ReviewItem(1, "차들이 달려요", 4.0, _picture_bytes(), FLOW, _sheet())
    assert writer.review_previews([seen], lambda parts: '{"scenes":[{"n":1,"verdict":"ok","score":8}]}')[1]["verdict"] == "ok"
    seen.goal = "차가 달린다"
    assert "움직임 목표" in writer.review_previews([seen], lambda parts: '{"scenes":[{"n":1,"verdict":"ok","score":8}]}')[1]
    assert "안 보이는데" in writer.review_previews([seen], lambda parts: '{"scenes":[{"n":1,"verdict":"ok","goal":false,"score":8}]}')[1]


def test_scene_with_the_best_of_three_says_so(client, program, claude, steady):
    """가장 나은 것을 쓴 장면은 완성 뒤 화면에 쉬운 말로 알리고, 통과한 장면에는 아무 말도 없다."""
    shortform_id = _make(client, 2)
    claude.reviews[1] = [{"verdict": "fix", "problems": "차 자리에 옅은 자국", "score": 6, "recipe": STEAM}] * 3
    _start(client, shortform_id)
    _pump(program, shortform_id)
    scenes = {s["n"]: s for s in _get(client, shortform_id)["motion"]["scenes"]}
    assert scenes[1]["state"] == scenes[2]["state"] == "done"
    assert scenes[1]["note"] == "조금 아쉬운 곳이 있어요" and scenes[2]["note"] == ""


@pytest.mark.parametrize("error", [claude_code.ClaudeLimitError("한도에 걸렸어요."), claude_code.ClaudeLoginError("로그인이 풀렸어요.")])
def test_claude_limit_or_login_uses_zoom_and_keeps_queue(client, program, claude, steady, monkeypatch, error):
    while worker.process_one():  # 다른 테스트가 남긴 대기 글을 process_one()이 먼저 집지 않게
        pass
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    claude.error = error
    worker.process_motion()
    assert set(_states(shortform_id).values()) == {"failed"} and len(claude.asked) == 1
    assert worker.process_one() is True  # 멈추지 않고 바로 렌더
    sf = _get(client, shortform_id)
    assert sf["status"] == "final_review" and str(error) in sf["motion"]["note"] and seen[0].motions == {}


def test_claude_crash_twice_uses_camera_only(client, program, claude, steady):
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    claude.error = RuntimeError("끊김")
    worker.process_motion()
    assert _states(shortform_id) == {1: "plan"}
    worker.process_motion()
    row = _rows(shortform_id)[1]
    assert (row.status, row.level) == ("final_queued", "camera") and len(claude.asked) == 2


def test_broken_recipe_is_asked_again_with_reason_then_salvaged(client, program, claude, steady):
    broken = {**FLOW, "effects": [*FLOW["effects"], {"type": "tornado"}]}
    claude.recipes[1] = [broken, broken]
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    worker.process_motion()
    assert _states(shortform_id) == {1: "plan"}
    worker.process_motion()
    assert "tornado" in claude.asked[-1][1]
    assert _rows(shortform_id)[1].recipe == recipes.normalize(FLOW)  # 틀린 효과만 뺐다


def test_glsl_failure_goes_back_to_claude(client, program, claude, steady):
    shortform_id = _make(client, 1)
    claude.reviews[1] = [{"verdict": "drop", "drop": ["flow"], "score": 0}]
    _start(client, shortform_id)
    worker.process_motion()
    job, token = program.claim()
    program.fail(job, token, "glsl")
    assert _states(shortform_id) == {1: "review"}
    worker.process_motion()
    assert "시험 그림을 그리지 못했습니다" in claude.asked[-1][1] and "glsl" in claude.asked[-1][1]
    row = _rows(shortform_id)[1]
    assert (row.status, row.level) == ("final_queued", "camera")


def test_time_limit_finishes_with_camera_then_zoom(client, program, claude, steady):
    shortform_id = _make(client, 2)
    _start(client, shortform_id)

    def older(minutes):
        with SessionLocal() as session:
            motion.open_run(session, shortform_id).started_at = now() - timedelta(minutes=minutes)
            session.commit()

    older(get_settings().shortform_motion_budget_minutes + 1)
    worker.process_motion()
    assert {row.level for row in _rows(shortform_id).values()} == {"camera"} and claude.asked == []
    older(get_settings().shortform_motion_budget_minutes + motion.HARD_EXTRA_SECONDS // 60 + 1)
    worker.process_motion()
    assert set(_states(shortform_id).values()) == {"failed"}


def test_render_is_not_blocked_forever_if_sweep_breaks(client, program, claude, steady, monkeypatch):
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 1)
    _start(client, shortform_id)
    monkeypatch.setattr(motion, "sweep", lambda session: 1 / 0)
    assert worker.process_motion() is False and worker.process_shortform() is False
    with SessionLocal() as session:
        motion.open_run(session, shortform_id).started_at = now() - timedelta(hours=9)
        session.commit()
    assert worker.process_shortform() is True and seen[0].motions == {}
    with SessionLocal() as session:
        assert motion.open_run(session, shortform_id) is None


# ---------- 영상 확인: 다시·빼기, 견본, 정리 ----------

@needs_ffmpeg
def test_redo_and_off_from_final_review(client, program, claude, steady, monkeypatch):
    seen = _fake_render(monkeypatch)
    shortform_id = _make(client, 3)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    before = _rows(shortform_id)
    _act(client, shortform_id, "motion", 409)  # 고른 장면 없음
    _act(client, shortform_id, "motion", 409, redo=[9])
    program.done.clear()
    asked = len(claude.asked)
    claude.recipes[1] = STEAM
    sf = _act(client, shortform_id, "motion", redo=[1], off=[2])
    assert sf["status"] == "render_queued" and _states(shortform_id) == {1: "plan", 2: "off", 3: "done"}
    _pump(program, shortform_id)
    assert set(program.done) == {("preview", 1), ("final", 1)}
    assert "사용자가 완성 영상에서 보고" in claude.asked[asked][1] and "[나쁜 예" in claude.asked[asked][1]
    worker.process_shortform()
    assert set(seen[-1].motions) == {1, 3} and seen[-1].motions[3][0] == before[3].path
    assert _get(client, shortform_id)["status"] == "final_review"
    assert _motion_files(shortform_id) == {row.path for row in _rows(shortform_id).values() if row.path}

    # 다음 [영상 만들기]에서도 뺀 장면은 뺀 채로
    _act(client, shortform_id, "reopen-visual")
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "done", 2: "off", 3: "done"}
    worker.process_shortform()

    _silence(motion.ONLINE_SECONDS + 5)
    assert "꺼져 있어" in _act(client, shortform_id, "motion", 409, redo=[1])["detail"]
    _act(client, shortform_id, "motion", off=[1])  # 빼기는 꺼져 있어도 된다
    worker.process_shortform()
    assert set(seen[-1].motions) == {3}

    _act(client, shortform_id, "approve-final")  # 완성하면 장면 영상은 지우고 기록만 남긴다
    assert _motion_files(shortform_id) == set()
    assert [s["label"] for s in _get(client, shortform_id)["motion"]["scenes"]] == ["움직임 뺌", "움직임 뺌", "흐르는 물"]
    _act(client, shortform_id, "motion", 409, off=[3])


def test_samples_are_picked_by_picture_words(client):
    with SessionLocal() as session:
        for words, recipe, good in (("도랑 빗물", FLOW, True), ("라면 그릇", STEAM, True), ("도랑 하수구", {**FLOW, "parallax": 0.9}, False)):
            clean = recipes.normalize(recipe)
            motion.remember(session, models.ShortformMotion(level="recipe", recipe=clean, recipe_hash=recipes.recipe_hash(clean),
                                                            picture=words, text=""), good)
        session.commit()
        found = motion.samples_for(session, ["도랑을 따라 흐르는 물"])
        assert found["good"][0]["picture"] == "도랑 빗물" and [s["picture"] for s in found["bad"]] == ["도랑 하수구"]
        assert motion.samples_for(session, ["라면 가게"])["bad"] == []


def test_disk_cap_drops_oldest_files_but_not_busy_ones(client, monkeypatch):
    ids = [_make(client, 1), _make(client, 1)]
    paths = []
    with SessionLocal() as session:
        for index, shortform_id in enumerate(ids):
            run = models.ShortformMotionRun(shortform_id=shortform_id, started_at=now(), finished_at=now())
            session.add(run)
            session.flush()
            path = motion.folder(shortform_id) / "final-1.mp4"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"0" * 800_000)
            paths.append(path)
            session.add(models.ShortformMotion(run_id=run.id, shortform_id=shortform_id, scene_no=1, status="done", source_path="x",
                                               path=path.relative_to(_root()).as_posix()))
        session.get(models.Shortform, ids[0]).status = models.SF_RENDER_QUEUED
        session.commit()
        monkeypatch.setattr(get_settings(), "shortform_motion_disk_mb", 1)
        assert motion.clean_disk(session, force=True) == 1
        assert paths[0].exists() and not paths[1].exists()
    assert _rows(ids[1])[1].path == ""


@needs_ffmpeg
def test_disk_cap_leaves_a_file_a_new_run_just_took(client, program, claude, steady, monkeypatch):
    """지울 파일을 고른 뒤, 지우기 전에 사용자가 다시 만들기를 누름: 새 줄이 이어 쓰는 파일은 두고 간다."""
    _fake_render(monkeypatch)
    shortform_id = _make(client, 2)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    monkeypatch.setattr(get_settings(), "shortform_motion_disk_mb", 0)
    original, pressed = motion._evict, []

    def evict(session, *args):
        if not pressed:
            pressed.append(_act(client, shortform_id, "motion", off=[1]))
        return original(session, *args)

    monkeypatch.setattr(motion, "_evict", evict)
    with SessionLocal() as session:
        assert motion.clean_disk(session, force=True) == 0
    row = _rows(shortform_id)[2]
    assert pressed and row.status == "done" and (_root() / row.path).is_file()


def test_choice_is_remembered_for_the_next_one(client, program, claude, steady):
    first = _make(client, 1)
    assert _get(client, first)["motion"]["on"] is True
    _start(client, first, motion=False)
    second = _make(client, 1)
    assert _get(client, second)["motion"]["on"] is False
    _start(client, second)  # 고르지 않으면 지난 선택
    assert _rows(second) == {}


def test_wide_picture_is_skipped(client, program, claude, steady):
    shortform_id = _make(client, 2)
    Image.new("RGB", (1600, 900), "red").save(jobs.shortform_dir(shortform_id) / "scene-1.png")
    _start(client, shortform_id)
    assert list(_states(shortform_id)) == [2]


# ---------- 렌더 실패 ----------

def test_render_failure_drops_motion_and_still_finishes(client, monkeypatch, tmp_path):
    from app.clips import render as clip_render
    from app.clips import style_explain

    shortform_id = _make(client, 2)
    with SessionLocal() as session:
        data = jobs.RenderStep().prepare(session, session.get(models.Shortform, shortform_id))
        session.commit()
    data.motions = {1: ("a.mp4", 1.0), 2: ("b.mp4", 1.0)}
    monkeypatch.setattr(sf_render, "motion_input", lambda d, v, w, n, i, s: tmp_path / "x.mp4" if n in d.motions else None)
    monkeypatch.setattr(sf_render, "plan_marks", lambda *a, **k: {"planned": 0, "reused": 0, "failed": 0, "marks": 0})
    calls = []

    def render(inputs, title, out, workdir, look, **kwargs):
        calls.append([item.video for item in inputs])
        if len(calls) == 1:
            (workdir / style_explain.LAST_SEGMENT).write_text(json.dumps({"index": 1, "marks": 0}))
        if len(calls) < 3:
            raise clip_render.RenderError("ffmpeg 오류 (원문: bad)")
        Path(out).write_bytes(b"x")
        return clip_render.RenderResult(path=Path(out), seconds=2.0, bytes=1, elapsed=0.1, peak_mb=0.0)

    monkeypatch.setattr(clip_render, "render", render)
    result = sf_render.render_job(data)
    assert calls == [[True, True], [True, False], [False, False]] and result.dropped == [1, 2]


@pytest.mark.parametrize("message", ["영상 만들기가 900초 안에 끝나지 않았어요. 장면을 줄여 다시 해 주세요.",
                                     "영상을 만들다가 ffmpeg 오류가 났어요. (원문: Cannot allocate memory)",
                                     "영상을 만들다가 ffmpeg 오류가 났어요. (원문: )"])
def test_timeout_or_memory_drops_all_motion_and_retries_once(client, monkeypatch, tmp_path, message):
    """장면 탓이 아닌 렌더 실패는 하나씩 빼 보지 않는다(최대 30분 워커를 잡던 것)."""
    from app.clips import render as clip_render
    from app.clips import style_explain

    shortform_id = _make(client, 3)
    with SessionLocal() as session:
        data = jobs.RenderStep().prepare(session, session.get(models.Shortform, shortform_id))
        session.commit()
    data.motions = {n: ("a.mp4", 1.0) for n in (1, 2, 3)}
    monkeypatch.setattr(sf_render, "motion_input", lambda d, v, w, n, i, s: tmp_path / "x.mp4" if n in d.motions else None)
    monkeypatch.setattr(sf_render, "plan_marks", lambda *a, **k: {"planned": 0, "reused": 0, "failed": 0, "marks": 0})
    calls = []

    def render(inputs, title, out, workdir, look, **kwargs):
        calls.append([item.video for item in inputs])
        (workdir / style_explain.LAST_SEGMENT).write_text(json.dumps({"index": 1, "marks": 0}))
        raise clip_render.RenderError(message)

    monkeypatch.setattr(clip_render, "render", render)
    with pytest.raises(Exception, match="ffmpeg|끝나지 않았어요"):
        sf_render.render_job(data)
    assert calls == [[True] * 3, [False] * 3]


# ---------- 속이 드러나는 장면(뒤 그림, 이슈 #141) ----------

OPEN = {"version": 1, "camera": {"zoom": [1.04, 1.24]}, "parallax": 0.4, "effects": [
    {"type": "reveal", "at": [0.25, 0.45], "polygon": [[0.2, 0.3], [0.8, 0.3], [0.8, 0.8], [0.2, 0.8]]},
    {"type": "stream", "path": [[0.5, 0.8, 0.1], [0.5, 0.3, 0.1]], "fill_at": [0.45, 0.65]}]}


@pytest.fixture
def after(monkeypatch):
    """짝 이슈(#140)가 만들 assets.after_picture의 가짜: 장면 번호 → 파일 이름(shortforms/<id>/ 안)."""
    from app.shortform import assets
    names: dict[int, str] = {}

    def after_picture(session, sf, scene_no):
        name = names.get(scene_no)
        return jobs.shortform_dir(sf.id) / name if name else None
    monkeypatch.setattr(assets, "after_picture", after_picture, raising=False)
    return names


def _after_file(shortform_id: int, name: str = "after-1.png", color: str = "yellow", size=(900, 1600)) -> str:
    with SessionLocal() as session:
        Image.new("RGB", size, color).save(jobs.shortform_dir(shortform_id) / name)
        session.commit()
    return name


def test_after_picture_goes_to_claude_and_the_program(client, program, claude, steady, after, monkeypatch):
    seen = _fake_render(monkeypatch)
    program.beat("6")
    shortform_id = _make(client, 2)
    after[1] = _after_file(shortform_id)
    claude.recipes[1] = OPEN
    _start(client, shortform_id)
    worker.process_motion()
    plan = claude.asked[0][1]
    assert "[장면 1의 뒤 그림" in plan and "[장면 2의 뒤 그림" not in plan and "이 장면에 쓸 수 없는 효과: reveal" in plan
    job, token = program.claim()
    assert job["after"] is True and job["closeup"] is True and program.source(job, token).status_code == 200
    got = client.get(f"/api/motion/agent/after/{job['id']}", headers={**AUTH, "X-Claim-Token": token})
    with Image.open(io.BytesIO(got.content)) as image:
        red, green, blue = image.convert("RGB").getpixel((400, 800))
        assert image.size == (900, 1600) and red > 240 and green > 240 and blue < 20
    assert client.get(f"/api/motion/agent/after/{job['id']}", headers={**AUTH, "X-Claim-Token": "x"}).status_code == 409
    sheet = io.BytesIO()
    Image.new("RGB", (2160, 3000), "navy").save(sheet, "JPEG")  # 확대한 칸까지 있는 시험 그림
    program.send(job, token, body=sheet.getvalue())
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.status, row.level) == ("done", "recipe") and "|" in row.source_path and "|" not in _rows(shortform_id)[2].source_path
    worker.process_shortform()
    assert set(seen[-1].motions) == {1, 2}
    # 그대로 다시 만들면 이어 쓰고, 뒤 그림이 바뀌면 그 장면만 다시 정한다
    _act(client, shortform_id, "reopen-visual")
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "done", 2: "done"}
    _act(client, shortform_id, "back", to="voice")
    worker.process_motion()
    _after_file(shortform_id, color="green")
    with SessionLocal() as session:  # 새 걸음 없이도 바뀐 짝의 영상은 넣지 않는다
        assert set(motion.finished_scenes(session, session.get(models.Shortform, shortform_id))) <= {2}
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "plan", 2: "done"}


def test_new_after_picture_does_not_matter_when_it_was_not_used(client, program, claude, steady, after, monkeypatch):
    """뒤 그림을 두고도 쓰지 않은 움직임(물길만)은 뒤 그림이 바뀌어도 이어 쓴다(#145): Claude도 프로그램도 다시 부르지 않는다."""
    _fake_render(monkeypatch)
    program.beat("4")
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    asked, drawn = len(claude.asked), len(program.done)
    after[1] = _after_file(shortform_id, "after-new.png", color="green")
    _act(client, shortform_id, "back", to="voice")
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "done"} and (len(claude.asked), len(program.done)) == (asked, drawn)


def test_skipped_reveal_is_told_on_the_screen(client, program, claude, steady, after, monkeypatch):
    """프로그램이 속 드러내기를 건너뛰면 '속이 드러남'이라 하지 않고 까닭을 적는다(#145)."""
    _fake_render(monkeypatch)
    program.beat("4")
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id)
    claude.recipes[1] = OPEN
    _start(client, shortform_id)
    real = program.post
    monkeypatch.setattr(program, "post", lambda path, *args, **kwargs: real(path, *args, **(
        {**kwargs, "headers": {**kwargs["headers"], "X-Skipped-Effects": "reveal"}} if path.startswith("result/") else kwargs)))
    monkeypatch.setattr(sys.modules[__name__], "_sheet", _tall_sheet)
    _pump(program, shortform_id)
    scene = _get(client, shortform_id)["motion"]["scenes"][0]
    assert scene["state"] == "done" and scene["note"] == motion.SKIPPED_NOTE and "드러" not in scene["label"]


def _tall_sheet() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (2160, 3000), "navy").save(buffer, "JPEG")  # 속이 드러나는 장면은 확대한 칸까지
    return buffer.getvalue()


def test_slow_review_with_after_pictures_asks_two_at_a_time(monkeypatch):
    """뒤 그림이 든 묶음의 채점이 제한 시간에 가까웠을 때만 그런 묶음을 2장면으로 나눈다(#145)."""
    row = lambda pair: models.ShortformMotion(source_path="a.png|b.png" if pair else "a.png")
    item = lambda pair: SimpleNamespace(after=Path("b.png") if pair else None)
    monkeypatch.setattr(motion, "_after_slow", False)
    monkeypatch.setattr(motion, "after_of", lambda row: "|" in row.source_path)
    plain, mixed = [row(False)] * 4, [row(True), *[row(False)] * 3]
    motion._time_review([item(False)] * 4, writer.TIMEOUT)  # 뒤 그림이 없는 묶음은 느려도 그대로
    motion._time_review([item(True)] * 4, writer.TIMEOUT * 0.3)
    assert len(motion._review_batch(mixed)) == min(4, writer.BATCH)
    motion._time_review([item(True)] * 4, writer.TIMEOUT * 0.9)
    assert len(motion._review_batch(mixed)) == 2 and len(motion._review_batch(plain)) == min(4, writer.BATCH)


def test_new_after_picture_leaves_other_scenes_alone(client, program, claude, steady, after, monkeypatch):
    """예전 엔진 때 만든 장면은 프로그램이 새로워져도 그대로 쓰고, 뒤 그림이 생긴 장면만 새로 정한다. 사용자가 뺀 장면은 뺀 채로."""
    _fake_render(monkeypatch)
    shortform_id = _make(client, 3)
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    with SessionLocal() as session:
        row = session.scalars(select(models.ShortformMotion).where(models.ShortformMotion.shortform_id == shortform_id,
                                                                   models.ShortformMotion.scene_no == 3)).one()
        row.status = "off"
        session.commit()
    after.update({1: _after_file(shortform_id), 3: _after_file(shortform_id, "after-3.png")})
    program.beat("4")
    _act(client, shortform_id, "reopen-visual")
    _start(client, shortform_id)
    assert _states(shortform_id) == {1: "plan", 2: "done", 3: "off"}


def test_turned_off_scene_stays_off_when_the_pair_changes(client, program, claude, steady, after, monkeypatch):
    """뒤 그림이 있던 장면의 움직임을 뺐으면, 뒤 그림이 바뀌거나 없어져도 뺀 채로 둔다."""
    _fake_render(monkeypatch)
    program.beat("4")
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id)
    claude.recipes[1] = OPEN
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    _set_row(shortform_id, 1, status="off")
    for change in (lambda: _after_file(shortform_id, color="green"), after.clear):
        change()
        _act(client, shortform_id, "reopen-visual")
        _start(client, shortform_id)
        assert _states(shortform_id) == {1: "off"}
        worker.process_motion()
        worker.process_shortform()


def test_redo_leaves_failed_neighbours_and_finished_reveals(client, program, claude, steady, after, monkeypatch):
    """[움직임 다시]는 고른 장면만. 앞에서 안 된 장면에 뒤 그림이 생겼어도 건드리지 않고, 프로그램이 예전 것으로 돌아가도 만든 영상은 쓴다."""
    _fake_render(monkeypatch)
    program.beat("4")
    shortform_id = _make(client, 3)
    after[3] = _after_file(shortform_id, "after-3.png")
    claude.recipes[3] = OPEN
    _start(client, shortform_id)
    _pump(program, shortform_id)
    worker.process_shortform()
    _set_row(shortform_id, 1, status="failed", error="안 됨", path="")
    after[1] = _after_file(shortform_id)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        assert motion.change(session, sf, [2], []) == ""
        motion.begin(session, sf, only={2})
        session.commit()
    assert _states(shortform_id) == {1: "failed", 2: "plan", 3: "done"} and _rows(shortform_id)[1].error == "안 됨"
    program.beat("3")
    with SessionLocal() as session:
        motion.begin(session, session.get(models.Shortform, shortform_id))
        session.commit()
    assert _states(shortform_id)[3] == "done"


def test_old_program_never_gets_new_effects(client, program, claude, steady, after):
    """앱이 먼저 새로워져도 예전 프로그램(엔진 3)에는 뒤 그림·새 효과를 맡기지 않는다."""
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id)
    claude.recipes[1] = [OPEN, FLOW]
    _start(client, shortform_id)
    worker.process_motion()
    assert "뒤 그림" not in claude.asked[0][1].split("[장면 1]")[1] and "- reveal:" not in claude.asked[0][1] and "- stream:" not in claude.asked[0][1]
    assert _rows(shortform_id)[1].status == "plan" and "쓸 수 없어요" in _rows(shortform_id)[1].error
    worker.process_motion()
    job, _ = program.claim()
    assert job["recipe"]["effects"][0]["type"] == "flow" and job["after"] is False


def test_program_that_went_back_falls_to_the_front_picture(client, program, claude, steady, after):
    program.beat("4")
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id)
    claude.recipes[1] = [OPEN, FLOW]
    _start(client, shortform_id)
    worker.process_motion()
    program.beat("3")
    assert program.claim()[0] is None
    assert (_rows(shortform_id)[1].status, _rows(shortform_id)[1].level) == ("plan", "front")


def test_bad_reveal_steps_down_to_front_then_camera(client, program, claude, steady, after):
    """드러남이 안 되면 앞 그림만으로 다시, 그래도 안 되면 카메라만. 편은 언제나 끝난다."""
    program.beat("4")
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id)
    claude.recipes[1] = [OPEN, FLOW, FLOW]
    claude.reviews[1] = [{"verdict": "drop", "score": 2, "problems": "겹쳐 보임", "drop": ["reveal", "stream"]},
                         {"verdict": "fix", "score": 2, "problems": "샘", "recipe": STEAM}, {"verdict": "fix", "score": 1, "problems": "샘", "recipe": STEAM},
                         *[{"verdict": "fix", "score": 1, "problems": "샘", "recipe": FLOW}] * 2]
    _start(client, shortform_id)
    worker.process_motion()
    program.draw()
    _pump(program, shortform_id)
    row = _rows(shortform_id)[1]
    assert (row.status, row.level) == ("done", "camera") and claude.count("plan") == 3  # 속까지 → 앞 그림만 → 핵심 하나만
    again = [text for kind, text in claude.asked if kind == "plan"][1]
    assert "[장면 1의 뒤 그림" not in again and "- reveal:" not in again


@pytest.mark.parametrize("trouble", ["raises", "size", "missing", "outside"])
def test_unusable_after_picture_is_like_none(client, program, claude, steady, after, monkeypatch, trouble):
    from app.shortform import assets
    program.beat("4")
    shortform_id = _make(client, 1)
    after[1] = _after_file(shortform_id, size=(800, 1600)) if trouble == "size" else "nothing.png"
    if trouble in ("raises", "outside"):
        monkeypatch.setattr(assets, "after_picture", lambda *a: Path("/etc/hostname") if trouble == "outside" else 1 / 0)
    _start(client, shortform_id)
    assert _pump(program, shortform_id) is None and _states(shortform_id) == {1: "done"}
    assert "|" not in _rows(shortform_id)[1].source_path


# ---------- 지시문·검사기 ----------

def _picture_bytes(color="gray", size=(900, 1600)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "JPEG")
    return buffer.getvalue()


def test_after_picture_prompts():
    """뒤 그림이 있으면 앞·뒤와 눈금까지 넉 장, 드러남의 차례와 본보기. 없으면 그 글이 나오지 않는다."""
    image, inside = _picture_bytes(), _picture_bytes("yellow")
    with_after = writer.PlanItem(1, "기름이 올라와요", 4.0, image, after=inside, reveal="cut shell, yellow oil")
    without = writer.PlanItem(2, "비가 와요", 4.0, image, skip=frozenset({"reveal"}))
    parts = writer.plan_parts([with_after, without])
    assert [type(p) for p in parts] == [str, str, bytes, bytes, str, bytes, bytes, str, bytes, bytes, str]
    assert "[뒤 그림이 있는 장면" in parts[0] and "45~65%" in parts[0] and '"stream"' in parts[0] and "yellow oil" in parts[1]
    plain = writer.plan_parts([without])[0]
    assert "[뒤 그림이 있는 장면" not in plain and "- reveal:" not in plain and "- stream:" in plain
    for sample in writer.REVEAL_EXAMPLES:
        assert recipes.check(sample["recipe"])[1:] == ([], [])
        assert json.dumps(sample["recipe"], ensure_ascii=False, separators=(",", ":")) in parts[0]
    assert writer.REVEAL_REVIEW not in parts[0]
    review = writer.review_parts([writer.ReviewItem(1, "자막", 4.0, image, OPEN, _picture_bytes("navy", (2160, 3000)), after=inside)])
    assert [type(p) for p in review] == [str, str, *[bytes] * 5, str, bytes, bytes, str]
    assert writer.REVEAL_REVIEW in review[0]  # 25%까지 겉모습뿐인 것을 '거의 안 움직임'으로 되돌려 보내지 않게
    for word in ("뭉개짐", "겹쳐 보임", "남은 선", "토막", "틈", "손"):
        assert word in review[0]


def test_samples_with_unusable_effects_are_left_out():
    item = writer.PlanItem(1, "자막", 4.0, _picture_bytes(), skip=frozenset({"reveal", "stream"}))
    guide = writer.plan_parts([item], {"good": [{"picture": "속 보이는 펌프", "recipe": OPEN}, {"picture": "도랑 견본", "recipe": FLOW}]})[0]
    assert "도랑 견본" in guide and "속 보이는 펌프" not in guide


def test_closeups_are_split_into_readable_pictures():
    """확대한 칸은 줄이지 않고 2×2 두 장으로. 예전 프로그램의 여덟 칸은 지금처럼 한 장."""
    sheet = Image.new("RGB", (2160, 3000), "navy")
    for k, color in enumerate(("red", "green", "blue", "white", "black", "yellow", "purple", "orange")):
        sheet.paste(color, (k % 4 * 540, 1920 + k // 4 * 540, k % 4 * 540 + 540, 2460 + k // 4 * 540))
    buffer = io.BytesIO()
    sheet.save(buffer, "JPEG", quality=95)
    pictures = [Image.open(io.BytesIO(p)) for p in writer.split_sheet(buffer.getvalue())]
    assert [p.size for p in pictures] == [(1600, 1422), (1080, 1080), (1080, 1080)]
    assert pictures[1].getpixel((800, 200))[1] > 100 and pictures[1].getpixel((200, 800))[2] > 240  # 초록은 둘째, 파랑은 셋째
    assert len(writer.split_sheet(_sheet())) == 1


def test_asking_claude_by_hand(claude, tmp_path, capsys):
    """앱 없이 그림 한 짝으로 레시피를 받고, 그린 시험 그림을 채점받는 명령(진짜 Claude로 확인할 때 쓴다)."""
    for name, data in (("a.jpg", _picture_bytes()), ("b.jpg", _picture_bytes("yellow")), ("sheet.jpg", _sheet())):
        (tmp_path / name).write_bytes(data)
    claude.recipes[1] = OPEN
    common = [str(tmp_path / "a.jpg"), "4", "기름이 올라와요", "--after", str(tmp_path / "b.jpg"), "--recipe", str(tmp_path / "r.json")]
    assert writer.main(common) == 0
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["effects"][0]["type"] == "reveal" and "뒤 그림" in claude.asked[0][1]
    assert writer.main([*common, "--sheet", str(tmp_path / "sheet.jpg")]) == 0
    assert claude.asked[1][0] == "review" and '"ok"' in capsys.readouterr().out


def test_unusable_effects_are_refused_then_dropped():
    skip = frozenset({"reveal"})
    with pytest.raises(recipes.RecipeError):
        writer.clean(OPEN, skip=skip)
    assert [e["type"] for e in writer.clean(OPEN, salvage=True, skip=skip)["effects"]] == ["stream"]

def test_prompts_show_picture_and_grid_and_wrap_text():
    buffer = io.BytesIO()
    Image.new("RGB", (900, 1600), "gray").save(buffer, "JPEG")
    parts = writer.plan_parts([writer.PlanItem(3, "빗물이 >> 흘러요", 4.0, buffer.getvalue(), "접사")])
    assert [type(p) for p in parts] == [str, str, bytes, bytes, str] and parts[2] != parts[3]
    assert "흘러요" in parts[1] and parts[1].count(">>") == 1 and "접사" in parts[1]
    assert "flow" in parts[0] and "좋은 예" in parts[0]
    for sample in writer.EXAMPLES:
        assert recipes.check(sample["recipe"])[0] is not None, sample["picture"]
    assert set(writer.LABELS) == set(recipes.EFFECTS)


def test_examples_reach_the_prompt_whole():
    """예시는 검사기를 통과하고, 긴 custom 코드까지 잘리지 않은 채 지시문에 들어간다."""
    buffer = io.BytesIO()
    Image.new("RGB", (900, 1600), "gray").save(buffer, "JPEG")
    guide = writer.plan_parts([writer.PlanItem(1, "자막", 4.0, buffer.getvalue())])[0]
    for sample in writer.EXAMPLES:
        cleaned = writer.clean(sample["recipe"])
        assert cleaned.get("custom", {}).get("glsl") == sample["recipe"].get("custom", {}).get("glsl")
        whole = json.dumps(sample["recipe"], ensure_ascii=False, separators=(",", ":"))
        assert writer._short(sample["recipe"]) == whole and whole in guide, sample["picture"]
    custom = [writer.clean(s["recipe"]) for s in writer.EXAMPLES if "custom" in s["recipe"]]
    assert len(custom) == 5 and all(writer.moves(recipe) for recipe in custom)
    assert writer.moves({"effects": [], "custom": custom[0]["custom"]})  # 효과 없이 custom만 있어도 시험 그림을 본다


def test_direction_rules_are_in_both_prompts():
    buffer = io.BytesIO()
    Image.new("RGB", (900, 1600), "gray").save(buffer, "JPEG")
    image = buffer.getvalue()
    plan = writer.plan_parts([writer.PlanItem(1, "자막", 4.0, image)])[0]
    review = writer.review_parts([writer.ReviewItem(1, "자막", 4.0, image, FLOW, image)])[0]
    assert "[연출: 레시피를 쓰기 전에 먼저 정합니다]" in plan and "이 그림만의 움직임을 직접 짜는" in plan
    assert "[연출: 레시피를 쓰기 전에 먼저 정합니다]" in review and "[연출 보기]" in review


def test_recipe_checker_is_the_engines_file():
    """그리는 프로그램(scripts/motion/recipe.py, #127)과 한 글자도 다르지 않은 사본인지. 이미지에는 scripts/가 없어 저장소에서만."""
    original = Path(__file__).resolve().parents[2] / "scripts" / "motion" / "recipe.py"
    if not original.is_file():
        pytest.skip("scripts/motion/recipe.py가 아직 없음(#127)")
    assert Path(recipes.__file__).read_bytes() == original.read_bytes()
