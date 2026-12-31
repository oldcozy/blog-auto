"""움직이는 인형 편(이슈 #179, app/shortform/doll.py·finish.py·app/ai/doll.py): 느낌 → 장면 설명 → 저화질 초안 → 확정 → 고화질 → 승인.

노트북 프로그램과 Claude는 가짜다. 프로그램은 진짜 HTTP API로 맡고 파일을 올린다."""

import hashlib
import io
import json
import re
import shutil
import subprocess
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete

from app import models, users, worker
from app.ai import claude_code
from app.ai import doll as writer
from app.ai import doll_look
from app.ai import picture_check as critic
from app.clips import block_scene as blocks
from app.clips import media
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import depends, doll, finish, jobs, look, looked, motion, picture_review
from app.shortform import render as sf_render
from app.timeutil import now

M = models
TOKEN = "d" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")
SHEET = {"places": [{"id": "home", "kind": "room", "tone": "warm", "wall": "cream", "floor": "sand"}],
         "cast": [{"id": "dog", "kind": "dog", "color": "orange", "collar": "red"}, {"id": "mom", "kind": "adult", "top": "yellow"}],
         "things": [{"id": "bowl", "kind": "bowl", "color": "silver"}]}


def _scene(n: int, **more) -> dict:
    """Claude가 쓸 법한 장면: 옷·방 색은 일부러 다르게 적는다(등장인물표가 이겨야 한다)."""
    return {"version": 1, "set": {"kind": "yard", "wall": "blue", "time": "day"}, "things": [{"id": "bowl", "kind": "bowl", "color": "red", "at": "right"}],
            "cast": [{"id": "dog", "kind": "dog", "color": "black", "at": "left"}],
            "acts": [{"who": "dog", "do": "walk", "to": "bowl", "start": 0.0, "end": 0.5 + n / 100}], "camera": [{"look": "dog"}], **more}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "trial_agent_token", TOKEN)
    monkeypatch.setattr(settings, "shortform_image_provider", "none")  # 인형 편은 그림 제공자가 없어도 된다
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    monkeypatch.setattr(motion, "_started", -1e9)
    monkeypatch.setattr(doll, "_rest_until", 0.0)
    monkeypatch.setattr(jobs, "unvoiced_seconds", lambda scenes, clips: [s["seconds"] for s in scenes])

    def wipe():
        with SessionLocal() as session:
            for table in (M.ShortformMotion, M.ShortformMotionRun, M.MotionAgentConnection, M.ShortformAsset, M.Shortform, M.AiUsage):
                session.execute(delete(table))
            session.commit()
        shutil.rmtree(Path(settings.upload_dir) / "shortforms", ignore_errors=True)

    wipe()
    yield
    wipe()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


class Claude:
    def __init__(self):
        self.asked, self.scenes, self.sheets, self.error = [], {}, [], None  # scenes: 장면 → 차례로 줄 답
        self.refits, self.new_change = [], lambda n: f"새 앞 {n} → 새 뒤 {n}"  # 고친 문장에 맞추는 물음(#293). new_change가 None을 주면 keep

    def __call__(self, parts) -> str:
        text = "\n".join(p for p in parts if isinstance(p, str))
        self.asked.append(text)
        if self.error:
            raise self.error
        if "[정할 것]" in text:
            numbers = [int(n) for n in re.findall(r"^장면 (\d+) \(", text, re.M)]
            sheet = self.sheets.pop(0) if self.sheets else SHEET
            return json.dumps({**sheet, "scenes": [{"n": n, "place": "home", "beat": f"일 {n}", "after": "그대로"} for n in numbers]})
        out = []
        for n in map(int, re.findall(r"^\[장면 (\d+)\]", text, re.M)):
            left = self.scenes.get(n) or []
            out.append({"n": n, "scene": left.pop(0) if left else _scene(n)})
        return json.dumps({"scenes": out}, ensure_ascii=False)


    def refit(self, prompt: str) -> str:
        self.refits.append(prompt)
        if self.error:
            raise self.error
        out = []
        for n in map(int, re.findall(r"^## 장면 (\d+)$", prompt, re.M)):
            change = self.new_change(n)
            out.append({"n": n, "keep": True} if change is None else {"n": n, "keep": False, "action": f"new action {n}", "change": change})
        return json.dumps({"scenes": out}, ensure_ascii=False)


@pytest.fixture
def claude(monkeypatch):
    made = Claude()
    monkeypatch.setattr(writer.writer, "_claude", made.refit)
    monkeypatch.setattr(writer.writer, "_fake", lambda: False)
    monkeypatch.setattr(writer, "_ask", made)
    return made


_videos: dict = {}


def _mp4(frames: int, width: int, height: int) -> bytes:
    key = (frames, width, height)
    if key not in _videos:
        out = Path(get_settings().upload_dir) / f"fake-{frames}-{width}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=0x00ff00:s={width}x{height}:r=30", "-frames:v",
                        str(frames), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)], check=True)
        _videos[key] = out.read_bytes()
        out.unlink()
    return _videos[key]


class Program:
    """가짜 노트북 프로그램(scripts/motion/README.md "블록 장면"의 약속). refuse에 적은 장면은 그 까닭으로 거절한다."""

    def __init__(self, client):
        self.client, self.number, self.jobs, self.refuse = client, 0, [], {}
        self.sheets, self.alarms = [], {}  # 보고 고칠 시험 그림의 일(jobs에는 넣지 않는다), 장면 → 시험 그림마다 차례로 알릴 것

    def post(self, path, expect=200, **kwargs):
        response = self.client.post(f"/api/motion/agent/{path}", headers={**AUTH, **kwargs.pop("headers", {})}, **kwargs)
        assert response.status_code == expect, response.text
        return response

    def beat(self, blocks_version: str | None = blocks.BLOCKS):
        self.post("heartbeat", json={"protocol_version": 1, "state": "idle", "engine": "7", **({"blocks": blocks_version} if blocks_version else {})})

    def claim(self):
        self.number += 1
        data = self.post("claim", json={"request_id": f"{self.number:032x}", "protocol_version": 1}).json()
        return data["job"], data.get("claim_token", "")

    def send(self, job, token, expect=200, size=None):
        width, height = size or ((job["width"] * 4, job["height"] * 2) if job["kind"] == "preview" else (job["width"], job["height"]))
        notes = ["bowl: 자리를 조금 옮겼어요"]
        if job["kind"] == "preview":
            notes = self.alarms[job["scene"]].pop(0) if self.alarms.get(job["scene"]) else []
        if job["kind"] != "final":
            buffer = io.BytesIO()
            Image.new("RGB", (width, height), "navy").save(buffer, "JPEG")
            body = buffer.getvalue()
        else:
            body = _mp4(blocks.frame_count(job["seconds"], job["fps"]), width, height)
        return self.post(f"result/{job['id']}", expect, content=body, headers={
            "X-Claim-Token": token, "X-Content-Sha256": hashlib.sha256(body).hexdigest(), "X-Prepare-Seconds": "2.50", "X-Draw-Seconds": "6.00",
            "X-Frame-Seconds": "0.200", "X-Scene-Notes": quote(json.dumps(notes))})

    def draw(self) -> dict | None:
        job, token = self.claim()
        if job is None:
            return None
        (self.sheets if job["kind"] == "preview" else self.jobs).append(job)
        if self.refuse.get(job["scene"]):
            code, why = self.refuse[job["scene"]].pop(0)
            self.post(f"fail/{job['id']}", json={"claim_token": token, "code": code, "detail": why})
        else:
            self.send(job, token)
        return job


class Eyes:
    """그린 그림을 보는 Claude. verdicts에 적은 장면은 그 판정을 차례로, 나머지는 통과."""

    def __init__(self):
        self.asked, self.pictures, self.verdicts, self.error = [], [], {}, None

    def __call__(self, parts) -> str:
        text = "\n".join(p for p in parts if isinstance(p, str))
        self.asked.append(text)
        self.pictures.append([Image.open(io.BytesIO(p)).size for p in parts if isinstance(p, bytes)])
        if self.error:
            raise self.error
        out = []
        for n in map(int, re.findall(r"^\[볼 장면 (\d+)\]", text, re.M)):
            left = self.verdicts.get(n) or []
            out.append({"n": n, **(left.pop(0) if left else {"ok": True, "problems": [], "fix": "", "better": 2})})
        return json.dumps({"scenes": out}, ensure_ascii=False)


@pytest.fixture
def eyes(claude, monkeypatch):
    made = Eyes()
    monkeypatch.setattr(picture_review, "on", lambda: True)
    monkeypatch.setattr(doll_look, "_ask", made)
    return made


@pytest.fixture
def program(client):
    made = Program(client)
    made.beat()
    return made


@pytest.fixture
def renders(monkeypatch):
    """영상 합치기는 흉내만. 받은 RenderJob이 남고, fail에 적으면 그만큼 실패한다."""
    seen = []

    def fake(data):
        seen.append(data)
        if getattr(fake, "fail", 0):
            fake.fail -= 1
            raise jobs.AIError("ffmpeg 오류")
        path = jobs.shortform_dir(data.shortform_id) / f"video-{jobs.new_stamp()}.mp4"
        path.write_bytes(b"x")
        return sf_render.Rendered(jobs._relative(path), 2.0)

    monkeypatch.setattr(jobs, "render_video", fake)
    fake.fail = 0
    return SimpleNamespace(seen=seen, fake=fake)


def _make(count: int = 3, look_: str = "doll", seconds: float = 1.0) -> int:
    """대본 확인을 기다리는 편(추천은 인형)."""
    with SessionLocal() as session:
        sf = M.Shortform(owner_id=users.local_user(session).id, seed="개", topic="강아지가 그릇을 엎는 까닭", title="개", status=M.SF_SCRIPT_REVIEW,
                         topic_approved_at=now(), options={"picture_look": {"suggested": look_, "why": "강아지가 움직임"}},
                         scenes=[{"n": n, "text": f"강아지가\n그릇 쪽으로 가요 {'가나다라마바'[n - 1]}", "seconds": seconds,
                                  "visual": {"kind": ("gen_image", "card", "upload_video")[(n - 1) % 3], "prompt": "p"}} for n in range(1, count + 1)])
        session.add(sf)
        session.commit()
        return sf.id


def _get(client, sf_id: int) -> dict:
    response = client.get(f"/api/shortforms/{sf_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client, sf_id: int, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf_id}/{action}", json={"base_updated_at": _get(client, sf_id)["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _pump(program, sf_id: int, limit: int = 60) -> None:
    """프로그램과 워커를 번갈아 돌려 열린 걸음을 끝낸다."""
    for _ in range(limit):
        with SessionLocal() as session:
            if motion.open_run(session, sf_id) is None:
                return
        while program.draw():
            pass
        worker.process_motion()
    raise AssertionError("끝나지 않음")


def _pictures(client, program, sf_id: int) -> dict:
    """대본 승인 → 장면 설명과 한 장까지."""
    _act(client, sf_id, "approve-script")
    assert worker.process_shortform() is True
    _pump(program, sf_id)
    return _get(client, sf_id)


def _draft(client, program, sf_id: int) -> dict:
    """[영상 만들기] → 저화질 초안."""
    _act(client, sf_id, "render", voice_mode="none", again=True)
    return _finish(client, program, sf_id)


def _finish(client, program, sf_id: int) -> dict:
    for _ in range(4):
        if _get(client, sf_id)["status"] in ("final_review", "voice_wait"):
            break
        worker.process_shortform()
        _pump(program, sf_id)
    return _get(client, sf_id)


def _specs(program, kind: str, width: int = 1080) -> dict[int, tuple]:
    return {job["scene"]: (job["blocks"], job["seed"], job["seconds"]) for job in program.jobs if job["kind"] == kind and job["width"] == width}


def test_the_scene_checker_is_the_same_file():
    root = Path(__file__).resolve().parents[2]
    assert (root / "scripts/motion/blocks/scene.py").read_bytes() == (root / "backend/app/clips/block_scene.py").read_bytes()


# ---------- 끝까지 ----------

@needs_ffmpeg
def test_whole_way(client, program, claude, renders):
    """느낌 고르기 → 장면 설명(한 번 거절 뒤 통과) → 초안 → 한 장면 고치기 → 고화질 → 승인. 초안과 고화질의 설명·씨앗값이 같다."""
    sf_id = _make(look_="photo")
    assert _act(client, sf_id, "picture-look", look="doll")["picture_look"]["look"] == "doll"
    claude.scenes[2] = [_scene(2, acts=[{"who": "cat", "do": "walk", "to": "bowl"}])]  # 없는 인물
    program.refuse[3] = [("recipe", "dog: 그릇과 겹쳐요. 자리를 옮겨 주세요")]
    sf = _pictures(client, program, sf_id)
    assert sf["status"] == "voice_wait" and sf["missing_pictures"] == [] and sf["finish"]["stage"] == ""
    assert {(v["asset_kind"], v["ready"], v["has_file"]) for v in sf["visuals"]} == {("doll", True, True)}  # 카드·올릴 장면도 인형으로
    assert client.get(f"/api/shortforms/{sf_id}/scenes/1/file").headers["content-type"] == "image/jpeg"
    # 거절된 까닭이 그대로 돌아갔다
    assert any("cat" in text and "걸린 것" in text for text in claude.asked) and any("그릇과 겹쳐요" in text for text in claude.asked)
    stills = _specs(program, "still")
    assert len({spec[1] for spec in stills.values()}) == 1  # 한 편에 씨앗값 하나
    for scene, _, _ in stills.values():  # 옷·방 색은 등장인물표의 것
        assert scene["cast"][0]["color"] == "orange" and scene["set"]["kind"] == "room" and scene["set"]["wall"] == "cream"
        assert scene["things"][0]["color"] == "silver"

    sf = _draft(client, program, sf_id)
    assert sf["status"] == "final_review"
    assert sf["finish"] == {"stage": "draft", "label": "저화질 초안", "can_confirm": True, "can_approve": False}
    draft = _specs(program, "final", 540)
    assert draft == stills and {job["quality"] for job in program.jobs if job["kind"] == "final"} == {"draft"}
    assert sf["motion"]["doll"]["times"]["draft"] == {**sf["motion"]["doll"]["times"]["draft"], "scenes": 3, "prepare": 7.5, "draw": 18.0, "frame": 0.2}
    assert "한 장 0.20초" in sf["motion"]["scenes"][0]["more"] and sf["motion"]["scenes"][0]["note"] == ""
    assert "저화질 초안은" in client.post(f"/api/shortforms/{sf_id}/approve-final", json={}).json()["detail"]  # 초안은 승인하지 못한다
    _act(client, sf_id, "approve-final", expect=409)
    assert "저화질 초안" in sf["muse_voice"]["blocked"]  # 버릴 영상에 뮤즈 크레딧을 쓰지 않는다

    # 한 장면만 바람을 적어 다시: 그 장면만 새로 그리고 나머지는 이어 쓴다
    before, program.jobs = sf, []
    claude.scenes[2] = [_scene(2, camera=[{"look": "bowl"}])]
    making = _act(client, sf_id, "scenes/2/remake", wish="그릇을 크게 보여 줘")
    assert making["status"] == "render_queued" and making["has_video"] and making["undo"]
    sf = _finish(client, program, sf_id)
    assert sf["finish"]["stage"] == "draft" and [(job["kind"], job["scene"]) for job in program.jobs] == [("still", 2), ("final", 2)]
    assert "그릇을 크게 보여 줘" in claude.asked[-1] and "앞에 쓴 설명" in claude.asked[-1] and "자리를 조금 옮겼어요" in claude.asked[-1]
    assert sf["visuals"][1]["asset_id"] != before["visuals"][1]["asset_id"] and sf["visuals"][0]["asset_id"] == before["visuals"][0]["asset_id"]
    draft[2] = _specs(program, "final", 540)[2]

    asked, program.jobs = len(claude.asked), []
    making = _act(client, sf_id, "high-quality")
    assert making["finish"]["stage"] == "confirmed" and making["status_label"] == "고화질 그리는 중 0/3"
    sf = _finish(client, program, sf_id)
    assert _specs(program, "final") == draft and len(claude.asked) == asked  # 같은 JSON·씨앗값·길이, 새로 쓰지 않는다
    assert {(job["width"], job["height"], job["quality"]) for job in program.jobs} == {(1080, 1920, "normal")}
    assert sf["finish"] == {"stage": "high", "label": "고화질", "can_confirm": False, "can_approve": True}
    assert set(sf["motion"]["doll"]["times"]) == {"draft", "high"} and sf["muse_voice"]["blocked"] == ""
    _act(client, sf_id, "high-quality", expect=409)

    # 고화질 뒤에 장면을 고치면 그 장면만 고화질로
    program.jobs = []
    _act(client, sf_id, "scenes/1/remake")
    sf = _finish(client, program, sf_id)
    assert sf["finish"]["stage"] == "high" and [(job["scene"], job["width"]) for job in program.jobs] == [(1, 1080), (1, 1080)]
    assert _act(client, sf_id, "approve-final")["status"] == "approved"
    assert [len(job.motions) for job in renders.seen] == [3, 3, 3, 3]
    with SessionLocal() as session:
        assert not session.query(M.AiUsage).count() and "motion" not in session.get(M.Shortform, sf_id).options


def test_things_on_the_sheet_keep_their_looks_but_may_start_bigger_and_move_in_parts():
    part = {"shape": "ball", "size": [0.3, 0.3, 0.3], "at": [0, 0.2, 0], "color": "yellow"}
    sheet, problems = writer.clean_sheet({**SHEET, "things": [{"id": "heap", "kind": "build", "color": "yellow", "parts": [part, part]}],
                                          "scenes": [{"n": 1, "place": "home", "beat": "b", "after": "a"}]}, [1])
    assert not problems
    grow = [{"start": 0, "end": 0.5, "grow": 2}]
    written = writer.dress(_scene(1, set={"flood": {"height": 0.5, "from": 0.2}}, acts=[{"who": "dog", "do": "sit"}], things=[
        {"id": "heap", "at": "right", "size": 2, "color": "blue", "sway": "wobble", "parts": [{"moves": grow, "color": "blue"}, {}]}]), sheet, 1)
    assert not written.problems, written.problems
    heap = written.scene["things"][0]
    assert heap["size"] == 2 and heap["sway"]["how"] == "wobble" and [p["color"] for p in heap["parts"]] == ["yellow", "yellow"]
    assert heap["parts"][0]["moves"][0]["grow"] == [2, 2, 2] and "moves" not in heap["parts"][1]
    assert written.scene["set"]["wall"] == "cream" and written.scene["set"]["flood"]["from"] == 0.2


# ---------- 프로그램 기다리기 ----------

def test_an_old_program_gets_no_doll_work_and_the_screen_says_so(client, program, claude):
    program.beat(None)  # blocks를 알리지 않는 예전 프로그램
    sf_id = _make(1)
    _act(client, sf_id, "approve-script")
    worker.process_shortform()
    while worker.process_motion():
        pass
    assert program.claim()[0] is None
    sf = _get(client, sf_id)
    assert sf["status"] == "assets_queued" and sf["motion"]["doll"]["waiting"] == doll.OLD_NOTE
    with SessionLocal() as session:  # 오래 꺼져 있어도 포기하지 않고 기다린다
        session.get(M.MotionAgentConnection, 1).last_seen_at = now() - timedelta(days=2)
        motion.latest_run(session, sf_id).started_at = now() - timedelta(days=2)
        session.commit()
        motion.sweep(session)
    assert worker.process_shortform() is False and _get(client, sf_id)["motion"]["doll"]["waiting"] == doll.OFF_NOTE
    program.beat()
    _pump(program, sf_id)
    sf = _get(client, sf_id)
    assert sf["status"] == "voice_wait" and sf["motion"]["doll"]["waiting"] == ""
    program.beat(None)  # 그릴 것이 없으면 기다린다고 하지 않는다
    assert _get(client, sf_id)["motion"]["doll"]["waiting"] == doll.IDLE_NOTES[doll.OLD_NOTE]


def test_engine_number_survives_next_to_blocks(client, program):
    with SessionLocal() as session:
        assert (motion._engine(session), motion.blocks_version(session)) == (7, int(blocks.BLOCKS))
        program.beat(None)
        session.expire_all()
        assert (motion._engine(session), motion.blocks_version(session)) == (7, 0)


# ---------- 안 될 때 ----------

def test_a_scene_that_never_passes_fails_alone(client, program, claude):
    sf_id = _make(2)
    program.refuse[2] = [("recipe", "겹쳐요")] * 10
    sf = _pictures(client, program, sf_id)
    assert sf["status"] == "voice_wait" and sf["missing_pictures"] == [2]
    row = next(a for a in sf["assets"] if a["scene_no"] == 2)
    assert (row["status"], row["error"]) == ("failed", doll.REDO)
    assert sum("[장면 2]" in text for text in claude.asked) == doll.WRITES_MAX
    program.refuse.clear()
    _act(client, sf_id, "images")  # 빈 장면 채우기: 그림 제공자가 없어도 인형은 된다
    worker.process_shortform()
    _pump(program, sf_id)
    assert _get(client, sf_id)["missing_pictures"] == []


@needs_ffmpeg
def test_program_words_stay_in_the_log(client, program, claude, renders, caplog):
    """못 그린 장면이 여럿이어도 "장면 1, 2를 그리지 못했어요"와 할 일은 한 번만. "slow: ..." 같은 프로그램 말은 로그에만 남는다(#205)."""
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    _act(client, sf_id, "high-quality")
    program.refuse = {1: [("slow", "한 장이 너무 느려요")], 2: [("slow", "한 장이 너무 느려요")]}
    with caplog.at_level("WARNING", logger="worker"):
        sf = _finish(client, program, sf_id)
    assert sf["error"] == f"장면 1, 2를 그리지 못했어요. {doll.REDO}"
    assert [scene["note"] for scene in sf["motion"]["scenes"]] == [doll.REDO, doll.REDO]
    assert "slow: 한 장이 너무 느려요" in caplog.text


@pytest.mark.parametrize(("old", "new"), [
    ("장면 설명을 4번 써도 그릴 수 없었어요. recipe: dog: 겹쳐요", doll.REDO),
    ("노트북이 이 장면을 그리지 못했어요. program: Traceback", doll.AGAIN_LATER),
    ("1, 3번 장면을 그리지 못했어요. 보여 드린 장면을 고화질로는 그리지 못했어요. 그 장면의 [이 장면 다시 짜기]로 바꾼 뒤 다시 만들어 주세요. recipe: 멈췄어요",
     f"장면 1, 3을 그리지 못했어요. {doll.REDO}"),
    ("다시 짜지 못해 예전 장면을 그대로 뒀어요. 장면 설명을 4번 써도 그릴 수 없었어요. recipe: 겹쳐요", f"다시 짜지 못해 예전 장면을 그대로 뒀어요. {doll.REDO}"),
    (f"장면 2를 그리지 못했어요. {doll.REDO}", f"장면 2를 그리지 못했어요. {doll.REDO}"),
    ("영상을 만들지 못했어요", "영상을 만들지 못했어요"), ("", ""),
])
def test_notes_saved_before_are_shown_without_program_words(old, new):
    assert doll.plain(old) == new


@needs_ffmpeg
def test_a_remake_that_fails_keeps_the_video_on_screen(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    before = _draft(client, program, sf_id)
    program.refuse[1] = [("recipe", "겹쳐요")] * 10
    _act(client, sf_id, "scenes/1/remake", wish="다르게")
    sf = _finish(client, program, sf_id)
    assert sf["status"] == "final_review" and "예전 장면을 그대로" in sf["error"] and sf["finish"]["stage"] == "draft"
    assert sf["visuals"] == before["visuals"] and len(renders.seen) == 1
    # 다시 짜기에 성공해도 합치기가 실패하면 보던 영상 그대로
    program.refuse.clear()
    renders.fake.fail = 1
    _act(client, sf_id, "scenes/1/remake", wish="다르게")
    sf = _finish(client, program, sf_id)
    assert sf["status"] == "final_review" and sf["visuals"] == before["visuals"] and "앞의 영상 그대로" in sf["error"]


@needs_ffmpeg
def test_high_quality_that_runs_out_of_time_goes_back_to_the_draft_and_continues(client, program, claude, renders, monkeypatch):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    _act(client, sf_id, "high-quality")
    program.jobs = []
    program.draw()  # 한 장면만 그렸다
    monkeypatch.setattr(doll, "budget", lambda level: -1)
    with SessionLocal() as session:
        motion.sweep(session)
    sf = _get(client, sf_id)
    assert sf["status"] == "final_review" and sf["finish"]["stage"] == "draft" and "1개는 그려 뒀으니" in sf["error"] and sf["undo"] is None
    monkeypatch.undo()
    program.jobs = []
    get_settings().trial_agent_token, keep = TOKEN, get_settings().trial_agent_token
    try:
        _act(client, sf_id, "high-quality")
        while program.draw():
            pass
        assert [job["scene"] for job in program.jobs] == [2]  # 남은 장면부터
    finally:
        get_settings().trial_agent_token = keep


@needs_ffmpeg
def test_cancelling_high_quality_returns_the_draft(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    before = _draft(client, program, sf_id)
    _act(client, sf_id, "high-quality")
    program.draw()
    sf = _act(client, sf_id, "back/cancel")
    assert sf["status"] == "final_review" and sf["finish"] == before["finish"] and sf["visuals"] == before["visuals"]
    _act(client, sf_id, "high-quality")
    assert _finish(client, program, sf_id)["finish"]["can_approve"] is True


def test_claude_limit_waits_without_counting(client, program, claude):
    sf_id = _make(1)
    _act(client, sf_id, "approve-script")
    worker.process_shortform()
    claude.error = claude_code.ClaudeLimitError("한도를 다 썼어요.")
    assert worker.process_motion() is True and worker.process_motion() is False  # 쉰다
    assert "한도" in _get(client, sf_id)["error"]
    claude.error, doll._rest_until = None, 0.0
    _pump(program, sf_id)
    assert _get(client, sf_id)["status"] == "voice_wait"


def test_a_wrong_sized_result_is_refused(client, program, claude):
    sf_id = _make(1)
    _act(client, sf_id, "approve-script")
    worker.process_shortform()
    while worker.process_motion():
        pass
    job, token = program.claim()
    assert (job["kind"], job["width"], job["height"]) == ("still", 1080, 1920) and "recipe" not in job
    assert "1080×1920" in program.send(job, token, 422, size=(540, 960)).json()["detail"]


# ---------- 대본·느낌을 바꿀 때 ----------

@needs_ffmpeg
def test_editing_one_sentence_writes_only_that_scene_again(client, program, claude, renders):
    sf_id = _make(3)
    sf = _pictures(client, program, sf_id)
    kept = {v["n"]: v["asset_id"] for v in sf["visuals"]}
    response = client.post(f"/api/shortforms/{sf_id}/scenes/2/text", json={"text": "강아지가\n돌아서요"})
    assert response.status_code == 200, response.text
    program.jobs = []
    sf = _pictures(client, program, sf_id)
    assert [job["scene"] for job in program.jobs] == [2] and {n: v["asset_id"] == kept[n] for n, v in enumerate(sf["visuals"], 1)} == {1: True, 2: False, 3: True}
    assert "돌아서요" in claude.asked[-1] and "[정할 것]" not in claude.asked[-1]  # 등장인물은 그대로


CRACK = "매끈한 가장자리 → 가는 금이 번져 나감"  # 앞 대본의 그림 지시(제야의 종 편, 이슈 #293)
EDITED = "그 새벽 종에서 이어진 거예요"


def _bell(client, monkeypatch, near: str = "") -> int:
    """장면 8개. 4번의 그림 지시가 CRACK이고 near는 5번의 것."""
    monkeypatch.setattr("app.shortform.review.recheck", lambda sf: None)  # 사실 대조는 여기서 볼 것이 아니다
    sf_id = _make(6)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.scenes = [{"n": n, "text": f"종 이야기 {'가나다라마바사아'[n - 1]} 말이에요", "seconds": 1.0, "visual": {
            "kind": "gen_image", "prompt": "p", "action": "old action", "change": {4: CRACK, 5: near or "일 5"}.get(n, f"일 {n}")}} for n in range(1, 9)]
        session.commit()
    return sf_id


def _edit(client, sf_id: int, n: int, text: str = EDITED) -> None:
    response = client.post(f"/api/shortforms/{sf_id}/scenes/{n}/text", json={"text": text})
    assert response.status_code == 200, response.text


def _visual(sf_id: int, n: int) -> dict:
    with SessionLocal() as session:
        return jobs.scene_by_no(session.get(M.Shortform, sf_id), n)["visual"]


@pytest.mark.parametrize("fits", [True, False])
def test_the_old_direction_never_reaches_the_doll_writer(client, program, claude, monkeypatch, fits):
    """문장을 고치고 장면을 뺀 편을 승인하면, 인형 지시문(등장인물표와 장면) 어디에도 앞 대본의 change가 없다. 못 맞추면 새 문장만으로 쓴다."""
    sf_id = _bell(client, monkeypatch)
    _edit(client, sf_id, 4)
    _act(client, sf_id, "scenes/6/cut")
    if not fits:
        monkeypatch.setattr(writer.writer, "_claude", lambda prompt: "JSON이 아님")
    sf = _pictures(client, program, sf_id)
    assert sf["status"] == "voice_wait" and len(claude.refits) == (1 if fits else 0)
    assert [("[정할 것]" in text) for text in claude.asked] == [True, False, False, False]
    assert all(EDITED in text and CRACK not in text for text in claude.asked)
    assert all(("새 앞 4 → 새 뒤 4" in text) is fits for text in claude.asked)
    visual = _visual(sf_id, 4)
    assert visual.get("change") == ("새 앞 4 → 새 뒤 4" if fits else None) and "old action" not in json.dumps(visual)  # 뒤에 사진 느낌으로 바꿔도 앞 지시로 그리지 않는다


@needs_ffmpeg
def test_editing_and_cutting_after_the_pictures_leaves_nothing_of_the_old_script(client, program, claude, renders, monkeypatch):
    """그림이 있는 편: 고친 장면만 새로 쓴다. 앞 대본의 지시와 이웃의 옛 줄거리는 보이지 않고, 이웃 설명은 고치기 전 것이라고 알린다. 다시 짜기도 같다."""
    sf_id = _bell(client, monkeypatch)
    claude.scenes[5] = [_scene(5, note=CRACK)]
    sf = _pictures(client, program, sf_id)
    assert any(CRACK in text for text in claude.asked) and not claude.refits and not any("[대본을 고쳤습니다]" in text for text in claude.asked)
    files = {v["n"]: v["asset_id"] for v in sf["visuals"]}
    _edit(client, sf_id, 4)
    _act(client, sf_id, "scenes/7/cut")
    claude.asked, program.jobs = [], []
    sf = _pictures(client, program, sf_id)
    assert [job["scene"] for job in program.jobs] == [4] and len(claude.asked) == len(claude.refits) == 1
    assert re.findall(r"^## 장면 (\d+)$", claude.refits[0], re.M) == ["4"]  # 다 만든 이웃은 묻지 않는다
    assert CRACK not in claude.asked[0] and "벌어지는 일: 새 앞 4 → 새 뒤 4 · 끝난 뒤: \n" in claude.asked[0] and "[대본을 고쳤습니다]" in claude.asked[0]
    with SessionLocal() as session:
        plans = doll._state(session.get(M.Shortform, sf_id))["sheet"]["scenes"]
    assert {n: plan["beat"] for n, plan in plans.items()} == {"1": "일 1", "2": "일 2", "3": "일 3", "4": "새 앞 4 → 새 뒤 4", "5": "일 5", "6": "일 6", "7": "일 8"}
    assert {n for n, plan in plans.items() if plan["after"]} == {"1", "2"} and {n for n, plan in plans.items() if "old" not in plan} == {"4"}
    assert {v["n"] for v in sf["visuals"] if v["asset_id"] in files.values()} == {1, 2, 3, 5, 6}  # 7은 번호가 당겨진 8번의 사본

    claude.asked = []
    _act(client, sf_id, "scenes/4/remake", wish="종을 크게")  # 그림 고르기에서
    worker.process_shortform()
    _pump(program, sf_id)
    assert _draft(client, program, sf_id)["status"] == "final_review"
    _act(client, sf_id, "scenes/4/remake", wish="종을 더 크게")  # 영상 확인에서
    assert _finish(client, program, sf_id)["status"] == "final_review"
    assert len(claude.asked) == 2 and not any(CRACK in text for text in claude.asked) and len(claude.refits) == 1


def test_a_neighbour_to_be_written_is_fitted_in_the_same_question(client, program, claude, monkeypatch):
    """아직 안 그린 바로 앞뒤 장면의 지시에 사라진 금이 남아 있으면 같은 물음에서 함께 고친다(더 부르지 않는다)."""
    sf_id = _bell(client, monkeypatch, near="금 간 종 → 받침틀에 얹힘")
    _edit(client, sf_id, 4)
    claude.new_change = lambda n: None if n == 3 else f"새 앞 {n} → 새 뒤 {n}"
    _pictures(client, program, sf_id)
    assert len(claude.refits) == 1 and re.findall(r"^## 장면 (\d+)$", claude.refits[0], re.M) == ["3", "4", "5"]
    assert claude.refits[0].count("옆 장면의 문장이 바뀜") == 2 and claude.refits[0].count(CRACK) == 1  # 이웃 칸에는 예전 지시를 보이지 않는다
    assert not any("받침틀" in text or CRACK in text for text in claude.asked) and _visual(sf_id, 3)["change"] == "일 3"


@needs_ffmpeg
def test_a_scene_kept_after_editing_is_remade_from_its_new_words(client, program, claude, renders, monkeypatch):
    """"내가 올리기"로 문장을 고치고도 그림을 그대로 둔 장면(#216)을 영상 확인에서 다시 짠다: 앞의 지시와 설명은 예전 문장 것이다."""
    sf_id = _bell(client, monkeypatch)
    claude.scenes[4] = [_scene(4, note=CRACK)]
    _pictures(client, program, sf_id)
    _edit(client, sf_id, 4)
    _act(client, sf_id, "approve-script", pictures="own")
    worker.process_shortform()
    assert _draft(client, program, sf_id)["status"] == "final_review" and not claude.refits
    claude.asked = []
    _act(client, sf_id, "scenes/4/remake", wish="")
    assert _finish(client, program, sf_id)["status"] == "final_review"
    assert len(claude.asked) == 1 and EDITED in claude.asked[0] and CRACK not in claude.asked[0]


@needs_ffmpeg
def test_going_back_and_changing_nothing_writes_and_draws_nothing(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    before = _draft(client, program, sf_id)
    _act(client, sf_id, "back", to="script")
    asked, program.jobs = len(claude.asked), []
    sf = _act(client, sf_id, "approve-script")
    assert sf["status"] == "final_review" and sf["finish"] == before["finish"] and sf["visuals"] == before["visuals"]  # 보던 초안 그대로(#145)
    assert worker.process_shortform() is False and len(claude.asked) == asked
    _act(client, sf_id, "back", to="voice")
    sf = _draft(client, program, sf_id)  # [그래도 다시 만들기]
    assert sf["finish"]["stage"] == "draft" and program.jobs == [] and len(claude.asked) == asked  # 그려 둔 장면 영상을 이어 쓴다


@needs_ffmpeg
def test_new_words_after_high_quality_start_from_a_draft_again(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    _act(client, sf_id, "high-quality")
    assert _finish(client, program, sf_id)["finish"]["stage"] == "high"
    _act(client, sf_id, "back", to="script")
    assert client.post(f"/api/shortforms/{sf_id}/scenes/1/text", json={"text": "강아지가\n멈춰 서요"}).status_code == 200
    _pictures(client, program, sf_id)
    program.jobs = []
    sf = _draft(client, program, sf_id)
    assert sf["finish"]["stage"] == "draft" and {job["width"] for job in program.jobs} == {540}
    _act(client, sf_id, "approve-final", expect=409)


def _recipes(sf_id: int) -> list[str]:
    with SessionLocal() as session:
        return [a.prompt for _, a in sorted(jobs.live_assets(session.get(M.Shortform, sf_id)).items())]


@needs_ffmpeg
def test_high_quality_never_rewrites_a_scene_the_user_saw(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    before = _draft(client, program, sf_id)
    seen, asked, program.jobs = _recipes(sf_id), len(claude.asked), []
    _act(client, sf_id, "high-quality")
    program.refuse[1] = [("slow", "한 장이 너무 느려요")]
    sf = _finish(client, program, sf_id)
    assert sf["status"] == "final_review" and sf["finish"]["stage"] == "draft" and "[이 장면 다시 짜기]" in sf["error"]
    assert len(claude.asked) == asked and _recipes(sf_id) == seen and sf["video_seconds"] == before["video_seconds"]
    program.jobs = []
    _act(client, sf_id, "high-quality")
    sf = _finish(client, program, sf_id)
    assert sf["finish"]["stage"] == "high" and [job["scene"] for job in program.jobs] == [1] and _recipes(sf_id) == seen


@needs_ffmpeg
def test_cancelling_high_quality_keeps_the_scenes_already_drawn(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    _act(client, sf_id, "high-quality")
    assert program.draw()["scene"] == 1
    job, token = program.claim()
    assert client.post(f"/api/shortforms/{sf_id}/back/cancel").json()["finish"]["stage"] == "draft"
    program.send(job, token, expect=409)
    program.jobs = []
    _act(client, sf_id, "high-quality")
    assert _finish(client, program, sf_id)["finish"]["stage"] == "high" and [j["scene"] for j in program.jobs] == [2]


@needs_ffmpeg
def test_redrawing_everything_after_high_quality_starts_from_a_draft(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    _act(client, sf_id, "high-quality")
    assert _finish(client, program, sf_id)["finish"]["stage"] == "high"
    _act(client, sf_id, "back", to="voice")
    _act(client, sf_id, "images/redraw-all")
    assert worker.process_shortform() is True
    _pump(program, sf_id)
    assert _draft(client, program, sf_id)["finish"]["stage"] == "draft"


def test_choosing_dolls_while_pictures_wait_turns_them_into_dolls(client, program, claude):
    sf_id = _make(2, "photo")
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.script_approved_at, sf.status = now(), M.SF_ASSETS_QUEUED
        for n in (1, 2):
            sf.assets.append(jobs.new_ai_asset(n, sf.scenes[n - 1]))
        session.commit()
    _act(client, sf_id, "picture-look", look="doll")
    assert worker.process_shortform() is True
    _pump(program, sf_id)
    sf = _get(client, sf_id)
    assert sf["status"] == "voice_wait" and [v["asset_kind"] for v in sf["visuals"]] == ["doll", "doll"]


def test_leaving_and_coming_back_does_not_let_the_old_run_take_over(client, program, claude):
    sf_id = _make(2)
    _act(client, sf_id, "approve-script")
    assert worker.process_shortform() is True  # 걸음을 열었다
    _act(client, sf_id, "back", to="script")
    assert client.post(f"/api/shortforms/{sf_id}/scenes/1/text", json={"text": "강아지가\n멈춰 서요"}).status_code == 200
    _pictures(client, program, sf_id)
    assert "멈춰 서요" in claude.asked[0]
    # 한 장면을 다시 짜다 돌아가 다른 장면을 다시 짠다
    _act(client, sf_id, "scenes/1/remake", wish="")
    assert worker.process_shortform() is True
    _act(client, sf_id, "back", to="voice")
    _act(client, sf_id, "scenes/2/remake", wish="")
    assert worker.process_shortform() is True
    _pump(program, sf_id)
    sf = _get(client, sf_id)
    assert sf["status"] == "voice_wait" and sf["missing_pictures"] == [1]  # 2번은 다 됐고, 그만둔 1번은 그림 편처럼 빈 채


@needs_ffmpeg
def test_cancelling_a_new_script_brings_the_old_sheet_back(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    _act(client, sf_id, "back", to="script")
    for n in (1, 2):
        assert client.post(f"/api/shortforms/{sf_id}/scenes/{n}/text", json={"text": f"고양이가\n앉아요 {'가나'[n - 1]}"}).status_code == 200
    claude.sheets = [{**SHEET, "cast": [{**SHEET["cast"][0], "color": "white"}, SHEET["cast"][1]]}]
    _pictures(client, program, sf_id)
    assert all('"white"' in text for text in _recipes(sf_id))
    assert client.post(f"/api/shortforms/{sf_id}/back/cancel").status_code == 200
    _act(client, sf_id, "scenes/1/remake", wish="")
    assert _finish(client, program, sf_id)["status"] == "final_review"
    assert all('"orange"' in text and '"white"' not in text for text in _recipes(sf_id))


def test_choosing_dolls_when_every_scene_has_my_own_picture_changes_nothing(client, program):
    """올린 그림만 있는 편은 인형으로 만들 장면이 없다: 도는 움직임과 화면이 그대로(목록이 500이던 것)."""
    sf_id = _make(1, "photo")
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.script_approved_at, sf.status, sf.options = now(), M.SF_RENDER_QUEUED, {**sf.options, "motion": True}
        sf.assets.append(M.ShortformAsset(scene_no=1, kind=M.SF_ASSET_UPLOAD, status=M.SF_ASSET_DONE, path="shortforms/x/a.jpg"))
        run = M.ShortformMotionRun(shortform_id=sf_id, started_at=now())
        session.add(run)
        session.flush()
        session.add(M.ShortformMotion(run_id=run.id, shortform_id=sf_id, scene_no=1, source_path="shortforms/x/a.jpg", seconds=1.0, text="", status=M.MOTION_PLAN))
        session.commit()
    sf = _act(client, sf_id, "picture-look", look="doll")
    assert sf["motion"]["doll"] is None and client.get("/api/shortforms").status_code == 200


def test_changing_the_look_after_pictures_needs_redraw_all(client, program, claude):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    sf = _act(client, sf_id, "picture-look", look="photo")
    assert sf["picture_look"]["stale"] is True and sf["picture_look"]["drawn"] == "doll"
    _act(client, sf_id, "images/redraw-all", expect=409)  # 사진으로 바꾸는 것은 그림 제공자가 있어야 한다
    _act(client, sf_id, "picture-look", look="doll")
    assert _act(client, sf_id, "images/redraw-all")["status"] == "assets_queued"
    with SessionLocal() as session:
        assert look.is_doll(session.get(M.Shortform, sf_id))


# ---------- 틀은 느낌과 상관없다 ----------

def test_old_episodes_are_approved_as_before(client):
    with SessionLocal() as session:
        sf = M.Shortform(owner_id=users.local_user(session).id, status=M.SF_FINAL_REVIEW, video_path="shortforms/0/v.mp4", topic_approved_at=now(),
                         script_approved_at=now(), scenes=[{"n": 1, "text": "글", "seconds": 1}])
        session.add(sf)
        session.commit()
        sf_id = sf.id
    assert _get(client, sf_id)["finish"] is None
    _act(client, sf_id, "high-quality", expect=409)
    _act(client, sf_id, "scenes/1/remake", expect=409)
    assert _act(client, sf_id, "approve-final")["status"] == "approved"


def test_another_look_can_use_the_same_road(monkeypatch):
    """LOOKS에 더하기만 하면 사진 느낌도 초안부터 간다."""
    monkeypatch.setattr(finish, "LOOKS", ("photo",))
    sf = M.Shortform(status=M.SF_FINAL_REVIEW, scenes=[{"n": 1, "text": "글"}], options={}, assets=[])
    finish.start(sf)
    assert finish.of(sf) == "draft" and finish.approval_refusal(sf) and not finish.confirm_refusal(sf)
    finish.confirm(sf)
    finish.rendered(sf)
    assert finish.of(sf) == "high" and not finish.approval_refusal(sf)


@needs_ffmpeg
def test_a_made_up_story_gives_claude_the_speaker_and_the_gag(client, program, claude, renders):
    """병맛 대본(#180): 등장인물의 생김새, 대사를 말한 이, 화면 속 장난이 등장인물표와 장면 지시문에 모두 간다. 고화질과 승인까지 그대로."""
    sf_id = _make(2)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.research = {"mood": "absurd", "story": {"characters": [{"name": "7층 할머니", "look": "an old woman in a yellow cardigan"}]}}
        sf.scenes = [{**sf.scenes[0], "text": "할머니가 말했습니다. \"제 개입니다\"", "speaker": "7층 할머니", "gag": ""},
                     {**sf.scenes[1], "speaker": "", "gag": "국물 위에 오리가 떠 있다"}]
        session.commit()
    claude.sheets = [{**SHEET, "cast": [SHEET["cast"][0], {**SHEET["cast"][1], "name": "7층 할머니"}]}]
    assert _pictures(client, program, sf_id)["status"] == "voice_wait"
    sheet, scenes = claude.asked[0], claude.asked[1]
    assert "7층 할머니: an old woman in a yellow cardigan" in sheet and writer.STORY_RULES in sheet and writer.STORY_RULES in scenes
    assert all("[말한 이: 7층 할머니]" in text and "[화면 속 장난: 국물 위에 오리가 떠 있다]" in text for text in (sheet, scenes))
    assert "말한 이: 7층 할머니 (id: mom)" in scenes and "화면 속 장난(화면에 꼭 보이게): 국물 위에 오리가 떠 있다" in scenes
    assert _draft(client, program, sf_id)["finish"]["stage"] == "draft"
    _act(client, sf_id, "high-quality")
    assert _finish(client, program, sf_id)["finish"]["stage"] == "high"
    assert _act(client, sf_id, "approve-final")["status"] == "approved"


# ---------- 바람과 화면 속 장난(#204) ----------
GAG = "국물 위에 오리가 떠 있다"
GONE = writer.GAG_GONE + GAG


class Answers(Claude):
    """장면마다 gag_dropped도 답한다. dropped: 장면 → 차례로 줄 값."""

    def __init__(self):
        super().__init__()
        self.dropped, self.sheet_dropped, self.during = {}, (), None

    def __call__(self, parts) -> str:
        made = json.loads(super().__call__(parts))
        if self.during and "[정할 것]" not in self.asked[-1]:
            self.during, run = None, self.during
            run()
        for row in made["scenes"]:
            if "beat" in row and row["n"] in self.sheet_dropped:
                row["gag_dropped"] = True
            elif self.dropped.get(row["n"]) and "scene" in row:
                row["gag_dropped"] = self.dropped[row["n"]].pop(0)
        return json.dumps(made, ensure_ascii=False)


@pytest.fixture
def answers(claude, monkeypatch):
    made = Answers()
    monkeypatch.setattr(writer, "_ask", made)
    return made


def _gagged(client, program, count: int = 1) -> int:
    """장면 1에 화면 속 장난이 있는 편을 그림까지."""
    sf_id = _make(count)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.scenes = [{**sf.scenes[0], "gag": GAG}, *sf.scenes[1:]]
        session.commit()
    _pictures(client, program, sf_id)
    return sf_id


def _remake(client, program, sf_id: int, wish: str) -> dict:
    _act(client, sf_id, "scenes/1/remake", wish=wish)
    worker.process_shortform()
    _pump(program, sf_id)
    return _finish(client, program, sf_id) if _get(client, sf_id)["status"] == "render_queued" else _get(client, sf_id)


def _told(sf: dict) -> tuple[bool, bool]:
    """뺐다는 알림이 (그림 칸, 인형 장면 칸)에 있는가."""
    return GONE in sf["visuals"][0]["quality_warnings"], GONE in sf["motion"]["scenes"][0]["note"]


def test_a_wish_that_collides_with_the_gag_wins_and_the_scene_says_so(client, program, answers, eyes):
    sf_id = _gagged(client, program)
    assert _told(_get(client, sf_id)) == (False, False) and "gag_dropped" not in answers.asked[-1]
    answers.dropped[1] = [True]
    sf = _remake(client, program, sf_id, "냄비는 텅 비어 있게")
    asked = answers.asked[-1]
    assert "**이번에 꼭 바꿀 것(사용자의 바람)**: 냄비는 텅 비어 있게" in asked and writer.WISH_FIRST in asked and '"gag_dropped": false' in asked and "AI 검수가 찾은" not in asked
    assert _told(sf) == (True, True)
    assert GAG not in eyes.asked[-1] and "사용자의 바람(지켜져야 합니다): 냄비는 텅 비어 있게" in eyes.asked[-1]  # 그림을 보는 쪽이 뺀 장난을 다시 넣으라고 하지 않는다
    # 바람 없이 다시 짜도 되살아나지 않고, 알림은 고칠 까닭으로 가지 않는다
    sf = _remake(client, program, sf_id, "")
    asked = answers.asked[-1]
    assert f"앞서 사용자의 바람대로 뺀 장난(넣지 않습니다): {GAG}" in asked and f"화면 속 장난(화면에 꼭 보이게): {GAG}" not in asked and f"[화면 속 장난: {GAG}]" not in asked and writer.GAG_GONE not in asked
    assert _told(sf) == (True, True)
    # 다시 넣어 달라고 적으면 돌아온다
    answers.dropped[1] = [False]
    sf = _remake(client, program, sf_id, "오리를 다시 띄워 줘")
    assert "이번 바람이 다시 넣으라고 하면 넣습니다" in answers.asked[-1] and _told(sf) == (False, False)
    _remake(client, program, sf_id, "")
    assert f"화면 속 장난(화면에 꼭 보이게): {GAG}" in answers.asked[-1]


def test_the_record_of_a_dropped_gag_belongs_to_that_description(client, program, answers):
    """되돌리기로 장난이 있던 그림이 돌아왔으면, 표에 남은 '뺐다'는 기록을 그 그림에 붙이지 않는다."""
    sf_id = _gagged(client, program)
    answers.dropped[1] = [True]
    assert _told(_remake(client, program, sf_id, "냄비는 텅 비어 있게")) == (True, True)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sheet = doll._state(sf)["sheet"]
        assert sheet["scenes"]["1"]["dropped"] == GAG
        doll._put(sf, sheet={**sheet, "scenes": {"1": {**sheet["scenes"]["1"], "of": "다른 설명"}}})
        session.commit()
    assert _told(_remake(client, program, sf_id, "")) == (False, False) and f"화면 속 장난(화면에 꼭 보이게): {GAG}" in answers.asked[-1]


def test_a_wish_that_does_not_collide_keeps_the_gag(client, program, answers, eyes):
    sf_id = _gagged(client, program)
    answers.dropped[1] = [False]
    sf = _remake(client, program, sf_id, "냄비를 더 크게")
    asked = answers.asked[-1]
    assert "함께 보일 수 있으면 둘 다 살리고" in asked and f"화면 속 장난(화면에 꼭 보이게): {GAG}" in asked
    assert _told(sf) == (False, False) and f"화면 속 장난(보여야 합니다): {GAG}" in eyes.asked[-1]


def _found_by_ai(client, program, sf_id: int) -> dict:
    """완성본 검수가 찾은 것으로 장면 1을 다시 짠다(self_fix가 적는 글 그대로)."""
    from app.shortform import undo

    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        undo.keep(sf)
        doll.remake(session, sf, {1: "완성본 검수: 오리가 글과 상관없음 오리를 뺀다"})
        session.commit()
    return _finish(client, program, sf_id)


@needs_ffmpeg
def test_what_the_ai_found_never_beats_the_gag(client, program, answers, eyes, renders):
    sf_id = _gagged(client, program)
    _draft(client, program, sf_id)
    answers.dropped[1] = [True]  # 그래도 뺐다고 답해도
    sf = _found_by_ai(client, program, sf_id)
    asked = answers.asked[-1]
    assert "**이번에 고칠 것(AI 검수가 찾은 것)**: 오리가 글과 상관없음 오리를 뺀다" in asked and writer.GAG_FIRST in asked and f"화면 속 장난(화면에 꼭 보이게): {GAG}" in asked
    assert "사용자의 바람" not in asked and '"gag_dropped"' not in asked and _told(sf) == (False, False)
    assert f"화면 속 장난(보여야 합니다): {GAG}" in eyes.asked[-1] and "사용자의 바람" not in eyes.asked[-1] and "앞서 AI 검수가 찾은 것: 오리가" in eyes.asked[-1]
    # 사람의 바람으로 뺀 것은 AI가 되살리지 않는다. 영상까지 만든 뒤에도 알림이 남는다
    answers.dropped[1] = [True]
    assert _told(_remake(client, program, sf_id, "오리는 빼 줘")) == (True, True)
    sf = _found_by_ai(client, program, sf_id)
    assert f"뺀 장난(넣지 않습니다): {GAG}" in answers.asked[-1] and _told(sf) == (True, True)


def test_the_check_of_the_finished_video_writes_the_head_that_marks_it():
    """self_fix가 적는 머리글이 바뀌면 AI가 찾은 것이 사람의 바람으로 읽힌다."""
    from app.shortform import self_fix

    assert f'f"{doll.CHECKED} ' in Path(self_fix.__file__).read_text(encoding="utf-8")


def test_a_wish_for_the_whole_episode_also_beats_the_gag(client, program, answers, eyes):
    sf_id = _gagged(client, program, 2)
    answers.sheet_dropped = (1,)
    _act(client, sf_id, "images/redraw-all", wish="국물에는 아무것도 없게")
    worker.process_shortform()
    _pump(program, sf_id)
    sheet = next(text for text in reversed(answers.asked) if "[정할 것]" in text)
    assert "화면 속 장난보다도 먼저입니다" in sheet and "앞서 사용자의 바람대로 뺀 장난" in answers.asked[-1] and _told(_get(client, sf_id)) == (True, True)


def test_the_notice_stays_when_another_answer_built_a_thing_meanwhile(client, program, answers):
    """겹쳐 묻는 동안(#197) 물건이 새로 지어지면 설명을 다시 입힌다. 그때도 장난을 뺐다는 알림은 남는다."""
    sf_id = _gagged(client, program)

    def build():
        with SessionLocal() as session:
            sf = session.get(M.Shortform, sf_id)
            sheet = doll._state(sf)["sheet"]
            doll._put(sf, sheet={**sheet, "things": {**sheet["things"], "bowl": {**sheet["things"]["bowl"], "color": "gold"}}})
            session.commit()

    answers.during, answers.dropped[1] = build, [True]
    assert _told(_remake(client, program, sf_id, "냄비는 텅 비어 있게")) == (True, True) and answers.during is None


def test_the_mouth_still_moves_when_another_answer_built_a_thing_meanwhile(client, program, answers):
    """겹쳐 묻는 동안(#197) 물건이 새로 지어져 설명을 다시 입혀도, 말한 이가 대사 동안 말한다(그때 입이 빠졌다)."""
    sf_id = _make(1)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.scenes = [{**sf.scenes[0], "text": "엄마가 말했습니다. \"제 개입니다\"", "speaker": "엄마"}]
        session.commit()
    answers.sheets = [{**SHEET, "cast": [SHEET["cast"][0], {**SHEET["cast"][1], "name": "엄마"}]}]
    answers.scenes[1] = [_scene(1, cast=[{"id": "dog", "kind": "dog", "at": "left"}, {"id": "mom", "kind": "adult", "at": "right"}])]

    def build():
        with SessionLocal() as session:
            sf = session.get(M.Shortform, sf_id)
            sheet = doll._state(sf)["sheet"]
            doll._put(sf, sheet={**sheet, "things": {**sheet["things"], "bowl": {**sheet["things"]["bowl"], "color": "gold"}}})
            session.commit()

    answers.during = build
    _pictures(client, program, sf_id)
    made = _specs(program, "still")[1][0]
    assert answers.during is None and made["things"][0]["color"] == "gold"  # 정말 다시 입혔다
    talks = [act for act in made["acts"] if act["do"] == "talk"]
    assert [act["who"] for act in talks] == ["mom"] and talks[0]["start"] > .3


def test_a_plain_script_gets_no_story_rules(client, program, claude):
    _pictures(client, program, _make(1))
    assert not any(word in text for text in claude.asked for word in ("[이야기의 대사와 장난]", "[이야기의 등장인물]", "말한 이"))


def test_same_words_keep_the_doll_scene():
    asset = M.ShortformAsset(kind=M.SF_ASSET_DOLL)
    one = {"text": "강아지가 가요", "visual": {"action": "a"}}
    assert depends.keeps_picture("script", asset, one, {**one, "visual": {"action": "b"}})
    assert not depends.keeps_picture("script", asset, one, {**one, "text": "고양이가 가요"})
    assert not depends.keeps_picture("script", asset, one, {**one, "gag": "국물 위에 오리가 떠 있다"})  # 새 장난은 새로 짜야 보인다


# ---------- 검수 ----------

@needs_ffmpeg
def test_the_draft_review_fixes_scenes_once_and_high_quality_is_left_alone(client, program, claude, monkeypatch):
    monkeypatch.setattr(picture_review, "on", lambda: True)
    texts = []

    def judge(parts):
        text = parts[-1]
        texts.append(text)
        if '"stay"' in text:
            return '{"stay": true, "why": "궁금함"}'
        if '"mismatches"' in text:
            return json.dumps({"mismatches": [{"n": 2, "at": 1, "why": "그릇이 몸을 뚫음", "kind": "broken", "by": "motion", "fix": "그릇을 옆으로"}]})
        return '{"better": "after", "why": "나아짐"}'

    monkeypatch.setattr(critic, "_ask", judge)
    monkeypatch.setattr(doll_look, "_ask", Eyes())
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    assert worker.process_final_check() and worker.process_final_check()  # 찾고, 고친다
    assert any("인형극입니다" in text for text in texts)
    program.jobs = []
    sf = _finish(client, program, sf_id)
    assert [job["scene"] for job in program.jobs] == [2, 2] and "그릇을 옆으로" in claude.asked[-1]
    while worker.process_final_check():
        pass
    sf = _get(client, sf_id)
    assert sf["final_review"]["fix"]["result"] == "new" and sf["finish"]["stage"] == "draft"
    asked = len(texts)
    _act(client, sf_id, "high-quality")
    sf = _finish(client, program, sf_id)
    assert worker.process_final_check() is False and len(texts) == asked  # 초안의 검수 결과를 이어 쓴다
    assert sf["final_review"]["items"] and sf["finish"]["can_approve"]


# ---------- 자막 ----------

@needs_ffmpeg
def test_captions_stay_inside_the_frame_in_both_qualities(tmp_path):
    """540×960 초안도 1080×1920으로 키운 뒤 자막을 얹는다: 두 화질의 자막 자리가 같고 양 끝이 비어 있다."""
    from app.clips import render as clip_render

    boxes = []
    for width, height in (doll.SIZES[doll.DRAFT], doll.SIZES[doll.HIGH]):
        clip = tmp_path / f"{width}.mp4"
        clip.write_bytes(_mp4(30, width, height))
        folder = tmp_path / f"work-{width}"
        text = "강아지가 그릇을 엎어 버리는 진짜 까닭은 이렇습니다"
        scene = clip_render.SceneInput(photo=clip, video=True, duration=1.0, audio=False, tall=True, text=text, seconds=1.0,
                                       chunks=((0.0, 1.0, "강아지가 그릇을 엎어 버리는\n진짜 까닭은 이렇습니다"),))
        out = tmp_path / f"out-{width}.mp4"
        clip_render.render([scene], None, out, folder, sf_render.look(), sound="none")
        info = media.probe(out)
        assert (info.width, info.height) == (1080, 1920)
        still = tmp_path / f"{width}.png"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "0.7", "-i", str(out), "-frames:v", "1", str(still)], check=True)
        image = Image.open(still).convert("RGB")
        marks = Image.eval(image.getchannel("R"), lambda v: 255 if v > 150 else 0)  # 바탕은 초록, 자막은 밝다
        boxes.append(marks.getbbox())
    assert boxes[0] and all(abs(a - b) <= 4 for a, b in zip(*boxes))
    assert boxes[0][0] >= 40 and boxes[0][2] <= 1040


# ---------- 차례와 시간(#185) ----------

def _photo_run(minutes: float) -> int:
    """움직임을 만드는 중인 사진 편(장면 하나). 걸음을 minutes분 전에 열었다."""
    sf_id = _make(1, look_="photo")
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.status, sf.options = M.SF_RENDER_QUEUED, {"motion": True}
        run = M.ShortformMotionRun(shortform_id=sf_id, started_at=now() - timedelta(minutes=minutes))
        session.add(run)
        session.flush()
        recipe = {"effects": [{"type": "flow", "region": [0.2, 0.5, 0.8, 0.9], "direction": "left"}], "camera": {"move": "push_in"}}
        session.add(M.ShortformMotion(run_id=run.id, shortform_id=sf_id, scene_no=1, seconds=1.0, status=M.MOTION_PREVIEW_QUEUED, recipe=recipe))
        session.commit()
    return sf_id


def _claimed(sf_id: int, minutes: float) -> None:
    """이 편이 맡긴 일을 minutes분 전에 맡긴 것으로."""
    with SessionLocal() as session:
        row = next(r for r in motion.rows_of(session, motion.latest_run(session, sf_id).id) if r.status in M.MOTION_RUNNING)
        row.claimed_at = now() - timedelta(minutes=minutes)
        session.commit()


def _clock(sf_id: int) -> tuple[float, str, str]:
    """(그 편이 쓴 시간(분), 첫 장면의 단계, 상태)."""
    with SessionLocal() as session:
        run = motion.latest_run(session, sf_id)
        row = motion.rows_of(session, run.id)[0]
        return motion._elapsed(session, run) / 60, row.level, row.status


@needs_ffmpeg
def test_time_spent_drawing_another_episode_is_not_counted(client, program, claude, renders):
    doll_id = _make(2)
    _pictures(client, program, doll_id)
    _act(client, doll_id, "render", voice_mode="none", again=True)
    worker.process_shortform()
    job, token = program.claim()  # 인형 편의 첫 장면
    _claimed(doll_id, 35)
    photo_id = _photo_run(50)  # 상한은 45분이지만 그 가운데 35분은 인형 편을 그렸다
    motion_view = _get(client, photo_id)["motion"]
    assert motion_view["waiting_turn"] is True
    worker.process_motion()
    spent, level, status = _clock(photo_id)
    assert 14 < spent < 16 and (level, status) == ("recipe", M.MOTION_PREVIEW_QUEUED)
    program.send(job, token)  # 끝난 뒤에도 그 몫은 빠져 있다
    worker.process_motion()
    spent, level, status = _clock(photo_id)
    assert 14 < spent < 16 and (level, status) == ("recipe", M.MOTION_PREVIEW_QUEUED)
    assert _get(client, photo_id)["motion"]["waiting_turn"] is False
    with SessionLocal() as session:
        motion.rows_of(session, motion.latest_run(session, photo_id).id)[0].status = M.MOTION_FINAL_QUEUED
        session.commit()
    job, token = program.claim()  # 인형 편의 다음 장면은 먼저 연 차례라 먼저. 그 편을 지워도 시간은 남지 않는다
    _claimed(doll_id, 10)
    assert client.delete(f"/api/shortforms/{doll_id}").status_code == 204
    spent, _, _ = _clock(photo_id)
    assert 4 < spent < 6
    job, token = program.claim()
    assert job["kind"] == "final" and "recipe" in job  # 이제 사진 편의 차례


def test_time_claude_spends_on_another_episode_is_not_counted(client, program, claude, eyes, monkeypatch):
    """인형 편을 쓰고 보느라 Claude가 바쁜 동안 뒤에 선 사진 편의 시계는 멈춘다. 그사이 노트북이 그린 시간과 겹쳐도 두 번 빼지 않는다(#186)."""
    late = [0.0]
    monkeypatch.setattr(motion, "_started", time.monotonic())  # 시계를 앞당겨도 프로그램이 꺼진 것으로 보지 않게
    monkeypatch.setattr(motion, "now", lambda: now() + timedelta(minutes=late[0]))
    doll_id = _make(6)
    _act(client, doll_id, "approve-script")
    worker.process_shortform()
    photo_id = _photo_run(10)
    ask, held = writer._ask, []  # held: 노트북이 지금 맡은 일

    def slow(parts):
        late[0] += 20
        return ask(parts)

    def slow_eyes(parts):
        """노트북이 다음 그림을 4분째 그리던 중에 묻고, 묻는 동안(20분) 그 일이 6분 더 걸려 끝난 뒤 다른 일을 맡는다."""
        late[0] += 6
        program.send(*held.pop())
        held.append(program.claim())
        late[0] += 14
        return eyes(parts)

    monkeypatch.setattr(writer, "_ask", slow)
    monkeypatch.setattr(doll_look, "_ask", slow_eyes)
    for _ in range(3):  # 등장인물표, 장면 1~3, 4~6
        worker.process_motion()
    assert late[0] == 60 and 9.9 < _clock(photo_id)[0] < 10.1
    for _ in range(3):
        program.send(*program.claim())
    held.append(program.claim())
    late[0] += 4
    assert 9.9 < _clock(photo_id)[0] < 10.1  # 지금 그리는 다른 편의 일
    worker.process_motion()
    assert late[0] == 84 and len(eyes.asked) == 1
    assert 9.9 < _clock(photo_id)[0] < 10.1  # 새로 맡은 일을 14분째 그리는 중
    late[0] += 2
    program.send(*held.pop())
    spent, level, status = _clock(photo_id)
    assert 9.9 < spent < 10.1 and (level, status) == ("recipe", M.MOTION_PREVIEW_QUEUED)
    late[0] += 3  # 아무도 다른 편을 보지 않으면 다시 간다
    assert 12.9 < _clock(photo_id)[0] < 13.1


def test_an_episode_still_runs_out_of_its_own_time(client, program):
    photo_id = _photo_run(get_settings().shortform_motion_budget_minutes + 1)
    worker.process_motion()
    assert _clock(photo_id)[1] == "camera"  # 앞에서 그린 편이 없으면 예전과 같다


# ---------- 검토에서 나온 것(#185) ----------

def _cast_colors(sf_id: int) -> list[str]:
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        return [json.loads(a.prompt)["cast"][0]["color"] for _, a in sorted(jobs.live_assets(sf).items()) if a.status == M.SF_ASSET_DONE]


@needs_ffmpeg
def test_redrawing_everything_sets_new_looks_from_the_wish(client, program, claude, renders):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    assert _cast_colors(sf_id) == ["orange", "orange"]
    asked = len(claude.asked)
    claude.sheets = [{**SHEET, "cast": [{"id": "dog", "kind": "dog", "color": "white"}]}]
    _act(client, sf_id, "images/redraw-all", wish="  강아지를   하얀색으로 ")
    worker.process_shortform()
    _pump(program, sf_id)
    sheet_prompt, *scenes = claude.asked[asked:]
    assert "[사용자의 바람] **꼭 지킵니다**: 강아지를 하얀색으로" in sheet_prompt and '"color":"orange"' in sheet_prompt  # 앞의 생김새를 함께 보인다
    assert scenes and not any("앞에 쓴 설명" in text or "하얀색으로" in text for text in scenes)  # 바람은 표가 담는다
    assert _cast_colors(sf_id) == ["white", "white"]
    with SessionLocal() as session:
        assert "asked" not in session.get(M.Shortform, sf_id).options["doll"]
    _act(client, sf_id, "back/cancel")  # 돌아가기 취소: 예전 인물로
    assert _cast_colors(sf_id) == ["orange", "orange"]
    with SessionLocal() as session:
        assert session.get(M.Shortform, sf_id).options["doll"]["sheet"]["cast"]["dog"]["color"] == "orange"


def test_redrawing_everything_without_a_wish_also_asks_for_a_new_sheet(client, program, claude):
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    asked = len(claude.asked)
    _act(client, sf_id, "images/redraw-all")
    worker.process_shortform()
    _pump(program, sf_id)
    assert "[정할 것]" in claude.asked[asked] and "[사용자의 바람]" not in claude.asked[asked]


@pytest.mark.parametrize("group", ["places", "cast", "things"])
def test_a_sheet_row_without_a_name_is_refused_and_asked_again(client, program, claude, group):
    broken = {**SHEET, group: [{k: v for k, v in SHEET[group][0].items() if k != "id"}]}
    claude.sheets = [broken]
    sf_id = _make(1)
    _pictures(client, program, sf_id)
    assert f"{group}[0]: id가 없어요" in claude.asked[1]  # 까닭을 붙여 다시 물었다
    assert _get(client, sf_id)["missing_pictures"] == []


def test_a_sheet_with_the_same_name_twice_is_refused():
    sheet, problems = writer.clean_sheet({**SHEET, "cast": [*SHEET["cast"], SHEET["cast"][0]], "scenes": [{"n": 1, "place": "home"}]}, [1])
    assert sheet is None and "같은 id가 두 번" in problems[0]


def test_a_single_character_without_a_list_still_wears_the_sheet():
    raw = {"places": SHEET["places"][0], "cast": SHEET["cast"][0], "things": SHEET["things"][0], "scenes": [{"n": 1, "place": "home"}]}
    sheet, problems = writer.clean_sheet(raw, [1])
    assert problems == [] and list(sheet["cast"]) == ["dog"]
    scene = _scene(1)
    made = writer.dress({**scene, "cast": scene["cast"][0], "things": scene["things"][0]}, sheet, 1)
    assert made.problems == [] and made.scene["cast"][0]["color"] == "orange" and made.scene["things"][0]["color"] == "silver"


def test_my_own_picture_can_be_taken_out_to_make_it_a_doll(client, program, claude):
    sf_id = _make(2)
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        path = jobs.shortform_dir(sf_id) / "mine.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1920)).save(path)
        sf.assets.append(M.ShortformAsset(scene_no=1, kind=M.SF_ASSET_UPLOAD, status=M.SF_ASSET_DONE, path=jobs._relative(path)))
        session.commit()
    view = _pictures(client, program, sf_id)
    assert view["motion"]["doll"] is not None and view["visuals"][0]["asset_kind"] == "upload"  # 화면은 이 장면에 [빼기]를 보인다
    assert "[빼기]" in _act(client, sf_id, "scenes/1/remake", 409, wish="")["detail"]
    assert _act(client, sf_id, "scenes/1/remove")["motion"]["doll"] is not None
    _act(client, sf_id, "scenes/1/remake", wish="")
    worker.process_shortform()
    _pump(program, sf_id)
    assert _get(client, sf_id)["visuals"][0]["asset_kind"] == "doll"


@needs_ffmpeg
def test_a_scene_longer_than_the_engine_limit_is_played_slower(client, program, claude, renders, tmp_path):
    sf_id = _make(2, seconds=25.0)
    _pictures(client, program, sf_id)
    assert _get(client, sf_id)["missing_pictures"] == []  # 한 장부터 20초로 준다
    assert _draft(client, program, sf_id)["status"] == "final_review"
    assert {job["seconds"] for job in program.jobs} == {20.0}
    inputs = sf_render.scene_inputs(renders.seen[-1], tmp_path, 0.0)
    assert [(item.video, item.seconds, item.retime) for item in inputs] == [(True, 25.0, ((0.0, 0.0), (20.0, 25.0)))] * 2


@needs_ffmpeg
def test_slow_playing_keeps_the_moment(tmp_path):
    """20초 영상의 10초에 일어난 일은 25초 장면의 12.5초에(둘 다 절반)."""
    from app.clips import render as clip_render

    source, out = tmp_path / "a.mp4", tmp_path / "b.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=54x96:r=30:d=10", "-f", "lavfi", "-i", "color=white:s=54x96:r=30:d=10",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1", "-pix_fmt", "yuv420p", str(source)], check=True)
    chain = clip_render.video_chain(750, 54, 96, True, retime=doll.stretch(20.0, 25.0))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(source), "-vf", chain, "-an", str(out)], check=True)
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout
    light = [raw[i * 54 * 96] > 128 for i in range(len(raw) // (54 * 96))]
    assert len(light) == 750 and abs(light.index(True) - 375) <= 2
    assert doll.stretch(20.0, 20.0) == () and doll.stretch(4.0, 25.0) == ()  # 엉뚱하게 짧은 영상은 늘여 쓰지 않는다


# ---------- 보고 고치기(이슈 #186) ----------

FLOATS = {"ok": False, "problems": ["물병이 공중에 떠 있어요"], "fix": "물병을 탁자에 올려 둔다."}


def _looked(sf: dict) -> dict[int, str]:
    """장면 칸의 짧은 한 줄과, 펼친 것의 마지막(어떻게 끝났는지)."""
    return {v["n"]: " | ".join([v["looked"], *v["looked_more"][-1:]]) for v in sf["visuals"]}


def test_a_scene_caught_in_its_picture_is_fixed_before_the_draft(client, program, claude, eyes):
    """설명 → 시험 그림 → 따지기 → 고쳐 쓰기 → 다시 보기 → 그 뒤에야 한 장. 걸리지 않은 장면은 그대로 간다."""
    eyes.verdicts[2] = [FLOATS]
    fixed = _scene(2, camera=[{"look": "bowl"}])
    claude.scenes[2] = [_scene(2), fixed]
    sf_id = _make()
    sf = _pictures(client, program, sf_id)
    assert sf["status"] == "voice_wait" and sf["missing_pictures"] == []
    assert [job["scene"] for job in program.sheets] == [1, 2, 3, 2] and sorted(job["scene"] for job in program.jobs) == [1, 2, 3]
    assert {(job["width"], job["height"], job["quality"], job["kind"]) for job in program.sheets} == {(540, 960, "draft", "preview")}
    assert _specs(program, "still")[2][0]["camera"][0]["look"] == ["bowl"]  # 고친 것으로 그렸다
    first, second = eyes.asked
    assert "일 2" in first and "[볼 장면 1]" in first and "[볼 장면 3]" in first and "better" not in first.split("[답 형식]")[1]
    assert eyes.pictures[0] == [(1536, 1365), (384, 683), (1536, 1365), (384, 683), (1536, 1365)]  # 2·3번은 앞 장면의 끝 그림과 함께
    assert eyes.pictures[1] == [(384, 683), (1536, 1365), (1536, 1365)] and "물병이 공중에 떠 있어요" in second and '"better"' in second
    rewrite = claude.asked[-1]
    assert "물병이 공중에 떠 있어요" in rewrite and "물병을 탁자에 올려 둔다" in rewrite and "앞에 쓴 설명" in rewrite and "[장면 1]" not in rewrite
    assert _looked(sf) == {1: "", 2: "그림을 보고 1번 고쳐 봤어요: 물병이 공중에 떠 있어요", 3: ""}
    with SessionLocal() as session:  # 저장은 고칠 방법까지 그대로
        metas = session.get(M.Shortform, sf_id).options["asset_meta"].values()
        assert [m["looked"] for m in metas if m.get("looked")] == ["그림을 보고 고친 것: 물병이 공중에 떠 있어요 → 물병을 탁자에 올려 둔다"]
    folder = Path(get_settings().upload_dir) / "shortforms"
    assert len(list(folder.rglob("preview-*.jpg"))) == 1  # 고른 것의 시험 그림은 치운다(고치기 전의 것은 나중에 디스크 정리가 치운다)


def test_two_fixes_at_most_and_the_better_picture_wins(client, program, claude, eyes):
    """두 번째 것이 첫 번째보다 나쁘고 세 번째도 나쁘면 처음 것을 쓴다. 다시 고칠 때는 나은 쪽을 고친다."""
    worse = {"ok": False, "problems": ["강아지가 사라졌어요"], "fix": "강아지를 다시 넣는다", "better": 1}
    eyes.verdicts[1] = [FLOATS, worse, worse]
    claude.scenes[1] = [_scene(1), _scene(1, camera=[{"look": "bowl"}]), _scene(1, camera=[{"look": "bowl", "size": "detail"}])]
    sf = _pictures(client, program, _make(1))
    assert len(program.sheets) == 3 and len(eyes.asked) == 3
    assert _specs(program, "still")[1][0]["camera"][0]["look"] == ["dog"]
    assert "강아지가 사라졌어요" in claude.asked[-1] and "더 나빠졌어요" in claude.asked[-1]
    shown = json.loads(re.search(r"^앞에 쓴 설명: (.*)$", claude.asked[-1], re.M).group(1))
    assert shown["camera"][0]["look"] == ["dog"]
    assert _looked(sf)[1].endswith("고친 것보다 처음 것이 나아 그대로 뒀어요")


def test_still_caught_after_two_fixes_goes_on_with_the_last_good_one(client, program, claude, eyes):
    again = {**FLOATS, "better": 2}
    eyes.verdicts[1] = [FLOATS, again, again, again]
    sf = _pictures(client, program, _make(1))
    assert len(program.sheets) == 3 and sf["status"] == "voice_wait" and _looked(sf)[1].endswith("아직 아쉬운 데가 남았어요")


def test_the_programs_alarms_are_a_reason_to_fix_once(client, program, claude, eyes):
    """화면에 안 나온다·주인공이 작다는 알림이면 Claude가 통과라 해도 한 번 고친다. 그래도 남으면 그대로 간다. 고칠 까닭이 아닌 알림은 지나친다."""
    lost = "'bowl'이(가) 화면에 한 번도 나오지 않아요(화면 밖이나 카메라 뒤). 자리를 가운데 쪽으로 옮기거나 camera의 look에 넣어 주세요"
    program.alarms = {1: [[lost], [lost]], 2: [["'bowl'은(는) 인물에게 붙어 있어 그 인물을 따라다녀요", "'cup'이(가) 받칠 곳 없이 공중에 떠 있어 바닥에 내려놓았어요. 들고 있게 하려면 grab을, 둥둥 뜬 것이면 sway float을 적어 주세요"]]}
    sf = _pictures(client, program, _make(2))
    assert [job["scene"] for job in program.sheets] == [1, 2, 1] and lost in claude.asked[-1] and lost[:20] in eyes.asked[0]
    assert _looked(sf) == {1: "그림을 보고 1번 고쳐 봤어요: 밥그릇이 화면에 한 번도 나오지 않아요", 2: ""}


@pytest.mark.parametrize("error", [claude_code.ClaudeLimitError("한도예요"), claude_code.ClaudeError("시간 초과")])
def test_when_claude_cannot_look_the_pictures_still_come_out(client, program, claude, eyes, error):
    eyes.error = error
    sf = _pictures(client, program, _make(2))
    assert sf["status"] == "voice_wait" and sf["error"] == "" and len(eyes.asked) == 1 and len(program.sheets) == 2


@pytest.mark.parametrize("error", [claude_code.ClaudeLimitError("한도예요"), claude_code.ClaudeError("시간 초과")])
def test_when_claude_cannot_look_again_the_screen_says_so(client, program, claude, eyes, monkeypatch, error):
    """고친 것과 고치기 전 것을 견주지 못했다: 고친 쪽을 쓰되 다시 보지 못했다고 적는다."""
    eyes.verdicts[1] = [FLOATS]
    fixed = _scene(1, set={"time": "night"})
    claude.scenes[1] = [_scene(1), fixed]

    def once(parts):
        if eyes.asked:
            raise error
        return eyes(parts)

    monkeypatch.setattr(doll_look, "_ask", once)
    sf = _pictures(client, program, _make(1))
    assert len(program.sheets) == 2 and _specs(program, "still")[1][0]["set"]["time"] == "night"
    assert sf["error"] == "" and _looked(sf)[1].endswith("고친 뒤 다시 보지 못했어요")


@pytest.mark.parametrize("error", [claude_code.ClaudeLimitError("한도예요"), claude_code.ClaudeError("시간 초과")])
def test_when_a_fix_cannot_be_written_the_first_picture_is_used(client, program, claude, eyes, error):
    eyes.verdicts[1] = [FLOATS]

    def after(parts, ask=eyes.__call__):
        claude.error = error
        return ask(parts)

    doll_look._ask = after  # eyes의 monkeypatch가 되돌린다
    sf = _pictures(client, program, _make(1))
    assert sf["status"] == "voice_wait" and sf["error"] == "" and len(claude.asked) == 3
    assert _looked(sf)[1].endswith("고쳐 쓰지 못해 처음 것을 그대로 뒀어요")


def test_a_fix_the_checker_keeps_refusing_falls_back(client, program, claude, eyes):
    eyes.verdicts[1] = [FLOATS]
    bad = _scene(1, acts=[{"who": "cat", "do": "walk", "to": "bowl"}])
    claude.scenes[1] = [_scene(1), bad, bad, bad]
    sf = _pictures(client, program, _make(1))
    assert len(claude.asked) == 1 + 1 + doll.FIX_WRITES and sf["visuals"][0]["ready"] and "그대로 뒀어요" in _looked(sf)[1]


def _ball(color: str) -> dict:
    return {"shape": "ball", "size": [0.3, 0.3, 0.3], "at": [0, 0.2, 0], "color": color}


def _heap(n: int, *colors) -> dict:
    parts = {"parts": [_ball(color) for color in colors]} if colors else {}
    return _scene(n, things=[{"id": "bowl", "kind": "bowl", "at": "right"}, {"id": "heap", "at": "left", **parts}])


def test_a_built_thing_that_looks_wrong_can_be_built_again(client, program, claude, eyes):
    """면이 오리처럼 보였다: 등장인물표의 지은 물건도 그림을 보고 고칠 때는 새로 짓고, 그것을 쓰기로 하면 다음에 쓰는 장면부터 같은 모양이다.
    처음 쓸 때는 장면이 표의 모양을 바꾸지 못한다."""
    claude.sheets = [{**SHEET, "things": [*SHEET["things"], {"id": "heap", "kind": "build", "parts": [_ball("yellow")]}]}]
    claude.scenes = {1: [_heap(1, "red"), _heap(1, "sand", "gold")], 4: [_heap(4)]}
    eyes.verdicts[1] = [{"ok": False, "problems": ["면이 오리처럼 보여요"], "fix": "가는 막대로 새로 짓는다"}]
    sf_id = _make(4)
    _pictures(client, program, sf_id)
    drawn = {n: next((thing["parts"] for thing in spec[0]["things"] if thing["id"] == "heap"), None) for n, spec in _specs(program, "still").items()}
    first = next(job for job in program.sheets if job["scene"] == 1)["blocks"]["things"][1]["parts"]
    assert [part["color"] for part in first] == ["yellow"] and [part["color"] for part in drawn[1]] == ["sand", "gold"]
    with SessionLocal() as session:
        assert [part["color"] for part in session.get(M.Shortform, sf_id).options["doll"]["sheet"]["things"]["heap"]["parts"]] == ["sand", "gold"]
    program.jobs = []
    claude.scenes[4] = [_heap(4)]
    _act(client, sf_id, "scenes/4/remake")
    worker.process_shortform()
    _pump(program, sf_id)
    assert [part["color"] for part in _specs(program, "still")[4][0]["things"][1]["parts"]] == ["sand", "gold"]


def test_a_rebuilt_thing_stays_when_the_next_fix_does_not_write_it(client, program, claude, eyes):
    claude.sheets = [{**SHEET, "things": [*SHEET["things"], {"id": "heap", "kind": "build", "parts": [_ball("yellow")]}]}]
    claude.scenes = {1: [_heap(1), _heap(1, "sand", "gold"), _heap(1)]}
    eyes.verdicts[1] = [{"ok": False, "problems": ["면이 오리처럼 보여요"], "fix": "새로 짓는다"}, {**FLOATS, "better": 2}, {"ok": True, "better": 2}]
    sf_id = _make(1)
    _pictures(client, program, sf_id)
    assert [part["color"] for part in _specs(program, "still")[1][0]["things"][1]["parts"]] == ["sand", "gold"]


def test_a_rebuilt_thing_is_forgotten_when_the_first_picture_was_better(client, program, claude, eyes):
    claude.sheets = [{**SHEET, "things": [*SHEET["things"], {"id": "heap", "kind": "build", "parts": [_ball("yellow")]}]}]
    claude.scenes = {1: [_heap(1), _heap(1, "red"), _heap(1, "red")]}
    eyes.verdicts[1] = [FLOATS, {**FLOATS, "better": 1}, {**FLOATS, "better": 1}]
    sf_id = _make(1)
    _pictures(client, program, sf_id)
    with SessionLocal() as session:
        assert session.get(M.Shortform, sf_id).options["doll"]["sheet"]["things"]["heap"]["parts"] == [_ball("yellow")]


def test_no_more_fixing_when_half_the_drawing_time_is_gone(client, program, claude, eyes, monkeypatch):
    eyes.verdicts[1] = [FLOATS]
    monkeypatch.setattr(doll, "spent", lambda rows: doll.budget(doll.STILL) * 0.6)
    sf = _pictures(client, program, _make(1))
    assert len(program.sheets) == 1 and sf["visuals"][0]["ready"]


@pytest.mark.parametrize("alarm, short", [
    ("주인공(me)이 장면의 69% 동안 너무 작아요(화면 높이의 19%). camera의 look에 주인공만", "주인공(me)이 장면의 69% 동안 너무 작아요"),
    ("acts[1](walk): 시간이 모자라 40%만 가요. end를 늦추거나 더 가까운 곳으로 보내 주세요", "시간이 모자라 40%만 가요")])
def test_the_screen_shows_only_what_was_wrong(alarm, short):
    assert doll._short_alarm(alarm) == short


def test_the_screen_says_which_step_each_scene_is_in(client, program, claude, eyes):
    eyes.verdicts[1] = [FLOATS]
    sf_id = _make(1)
    _act(client, sf_id, "approve-script")
    worker.process_shortform()
    assert _get(client, sf_id)["status_label"] == "인형 장면 짜는 중 0/1"
    worker.process_motion(), worker.process_motion()  # 등장인물표, 장면
    sf = _get(client, sf_id)
    assert sf["status_label"] == "보고 고치는 중 0/1" and sf["motion"]["scenes"][0]["label"] == "볼 그림 그리는 중"
    program.draw()
    assert _get(client, sf_id)["motion"]["scenes"][0]["label"] == "그린 그림 보는 중"
    worker.process_motion()
    scene = _get(client, sf_id)["motion"]["scenes"][0]
    assert scene["label"] == "보고 고치는 중(1번째)" and "물병이 공중에 떠 있어요" in scene["note"]
    worker.process_motion(), program.draw(), worker.process_motion()
    assert _get(client, sf_id)["status_label"] == "그리는 중 0/1"


@needs_ffmpeg
def test_a_scene_remade_from_the_video_is_also_looked_at(client, program, claude, eyes, renders):
    """영상 확인에서 다시 짠 장면도 본다. 앞 장면의 끝은 이어 쓰는 장면 영상에서 가져온다. 고화질로 그리는 것은 본 그대로라 다시 보지 않는다."""
    sf_id = _make(2)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    program.sheets, program.jobs, eyes.asked, eyes.pictures = [], [], [], []
    eyes.verdicts[2] = [FLOATS]
    _act(client, sf_id, "scenes/2/remake", wish="그릇을 크게")
    sf = _finish(client, program, sf_id)
    assert sf["status"] == "final_review" and [job["scene"] for job in program.sheets] == [2, 2]
    assert [(job["kind"], job["scene"]) for job in program.jobs] == [("still", 2), ("final", 2)]
    assert eyes.pictures[0] == [(540, 960), (1536, 1365)] and "그릇을 크게" in eyes.asked[0] and "물병이" in _looked(sf)[2]
    _act(client, sf_id, "high-quality")
    _finish(client, program, sf_id)
    assert len(eyes.asked) == 2 and len(program.sheets) == 2


def test_an_answer_that_cannot_be_used_leaves_the_scene_as_it_is():
    def look(row, **more):
        item = doll_look.Shown(1, "말", 2.0, b"new", **more)
        return doll_look.look([item], lambda parts: json.dumps({"scenes": [row]}))

    assert look({"n": 1, "ok": False}) == {} == look({"n": 2, "ok": True}) == look({"n": 1, "ok": "no"})
    assert look({"n": 1, "ok": True}, old=b"old") == {}  # 둘을 견주지 않았다
    assert look({"n": 1, "ok": False, "problems": "작아요", "fix": ""})[1].problems == ["작아요"]
    assert look({"n": 1, "ok": True, "problems": ["조금"], "better": 1}, old=b"old")[1] == doll_look.Verdict(True, [], "", False)


def test_the_writer_is_told_to_fill_the_tall_screen():
    """크기와 쪽은 엔진이 고른다(#191). 적으면 그대로 따르므로 비워 두라고 한다."""
    assert "세로 화면입니다" in writer.RULES and "size·from·height는 비워 둡니다" in writer.RULES
    assert all(word in writer.RULES for word in ("pour", "add", "stack", "knock", "noodle_pile"))
    assert "pour·add·stack·knock" in doll_look.RULES


# ---------- 말하는 입(#191) ----------

STORY_SHEET = {"places": {"home": {"kind": "room"}}, "cast": {"dog": {"kind": "dog"}, "mom": {"kind": "adult"}}, "things": {}, "scenes": {}, "names": {"mom": "7층 할머니", "radio": "방송"}}


def _said(text="할머니가 말했습니다. \"제 개입니다\"", speaker="7층 할머니", cast=("dog", "mom"), acts=()):
    scene = _scene(1, cast=[{"id": c, "at": at} for c, at in zip(cast, ("left", "right"))], acts=list(acts), things=[])
    item = writer.Item(1, text, 4.0, speaker=speaker)
    return writer.write_scenes(STORY_SHEET, [item], [item], ask=lambda _: json.dumps({"scenes": [{"n": 1, "scene": scene}]}))[1]


def test_the_one_who_speaks_moves_the_mouth_while_the_line_is_said():
    made = _said(acts=[{"who": "dog", "do": "bark", "start": 0, "end": 1}, {"who": "dog", "do": "sit", "start": 0}])
    talks = [a for a in made.scene["acts"] if a["do"] == "talk"]
    assert [a["who"] for a in talks] == ["mom"] and talks[0]["start"] == pytest.approx(12 / 21, abs=.03) and talks[0]["end"] == 1
    assert any(a["do"] == "sit" for a in made.scene["acts"]) and not made.problems and not made.notes
    assert [(a["start"], a["end"]) for a in _said("제 개입니다").scene["acts"]] == [(0, 1)]  # 따옴표가 없으면 전부가 대사


def test_talk_that_was_written_before_the_line_is_kept():
    acts = [{"who": "dog", "do": "talk", "start": 0, "end": .3}, {"who": "mom", "do": "talk", "start": 0, "end": 1}]
    assert [(a["who"], a["end"]) for a in _said(acts=acts).scene["acts"]] == [("dog", .3), ("mom", 1)]


def test_a_speaker_who_is_not_in_the_scene_is_told():
    assert any("말한 이 'mom'" in note for note in _said(cast=("dog",)).notes)
    assert not _said(speaker="방송").notes and not _said(speaker="").scene["acts"]  # 인물이 아니거나(방송) 말한 이가 없으면 그대로


@pytest.mark.parametrize("speaker", ["할머니", "7층할머니", "옆집 7층 할머니", "7층 할머니(속으로)"])
def test_a_slightly_different_name_is_the_same_person(speaker):
    made = _said(speaker=speaker)
    assert [a["who"] for a in made.scene["acts"] if a["do"] == "talk"] == ["mom"] and not made.notes


def test_a_name_that_fits_no_one_or_two_is_told_unless_someone_talks():
    row = lambda made: SimpleNamespace(best={"notes": made.notes, "preview": {"notes": []}})  # noqa: E731
    made = _said(speaker="경비 아저씨")
    assert not made.scene["acts"] and doll._short_alarm(doll._alarms(row(made))[0]) == "말한 이 '경비 아저씨'이(가) 등장인물표의 누구인지 몰라 입이 움직이지 않아요"
    assert not _said(speaker="경비 아저씨", acts=[{"who": "mom", "do": "talk"}]).notes  # Claude가 골라 적었다
    two = {**STORY_SHEET, "names": {"mom": "7층 할머니", "dog": "3층 할머니"}}
    assert writer.speaker_id(two, writer.Item(1, "", 4.0, speaker="할머니")) == "" and writer.speaker_id(two, writer.Item(1, "", 4.0, speaker="3층 할머니")) == "dog"


@pytest.mark.parametrize("names, speaker, who", [
    (["할머니(1층)", "할머니(7층)"], "할머니(7층)", 1),  # 글자까지 같은 이름이 먼저
    (["할머니(1층)", "할머니(7층)"], "할머니 (7층)", 1),
    (["나", "언니"], "누나", None),
    (["11층 아저씨", "언니"], "1층 아저씨", None),
    (["할머니", "언니"], "3층 할머니", 0),
    (["할머니(1층)", "할머니(7층)"], "할머니", None),  # 괄호를 떼면 둘이 맞는다
    (["할머니(1층)", "언니"], "할머니(7층)", None),
    (["할머니(1층)", "언니"], "7층 할머니", None),
    (["할아버지", "언니"], "아버지", None),
])
def test_no_one_else_moves_the_mouth_when_names_are_alike(names, speaker, who):
    """말한 이가 아닌 인물의 입이 움직이고, Claude가 맞게 적은 talk는 알림도 없이 빠지던 것(#191 재검토)."""
    cast = ("first", "second")
    sheet = {**STORY_SHEET, "cast": {c: {"kind": "adult"} for c in cast}, "names": dict(zip(cast, names))}
    item = writer.Item(1, "제 개입니다", 4.0, speaker=speaker)

    def written(*talks):
        scene = _scene(1, cast=[{"id": c, "at": at} for c, at in zip(cast, ("left", "right"))], acts=[{"who": c, "do": "talk"} for c in talks], things=[], camera=[])
        made = writer.write_scenes(sheet, [item], [item], ask=lambda _: json.dumps({"scenes": [{"n": 1, "scene": scene}]}))[1]
        return [a["who"] for a in made.scene["acts"] if a["do"] == "talk"], made.notes
    if who is None:
        assert written("second") == (["second"], []) and written("first") == (["first"], [])  # Claude가 고른 인물을 그대로 둔다
        talks, notes = written()
        assert not talks and any(writer.UNKNOWN in note for note in notes)
    else:
        assert written() == written(cast[1 - who]) == ([cast[who]], [])


def test_a_full_list_of_acts_still_has_room_for_the_mouth():
    acts = [{"who": "dog", "do": "wag", "start": i / 50, "end": i / 50 + .01} for i in range(blocks.MAX_ACTS)]
    made = _said(acts=acts)
    assert not made.problems and len(made.scene["acts"]) == blocks.MAX_ACTS + 1
    assert any("40개까지" in text for text in _said(acts=[*acts, acts[0]]).problems)


def test_a_missing_speaker_is_a_reason_to_fix():
    row = SimpleNamespace(best={"notes": [*_said(cast=("dog",)).notes, "그 밖의 알림"], "preview": {"notes": []}})
    assert len(doll._alarms(row)) == 1 and doll._short_alarm(doll._alarms(row)[0]) == "말한 이 'mom'이(가) 장면에 없어 누가 말하는지 알 수 없어요"


def test_the_app_takes_a_strike_and_asks_for_the_new_engine():
    """든 것으로 천장 치기(#204): 앱의 검사기도 받고, 이 장면만 엔진 번호 5다."""
    sheet, _ = writer.clean_sheet({**SHEET, "scenes": [{"n": 1, "place": "home"}]}, [1])
    made = writer.dress({"set": {}, "things": [{"id": "b", "kind": "broom"}], "cast": [{"id": "mom", "at": "center"}], "acts": [{"who": "mom", "do": "strike", "what": "b", "to": "ceiling"}]}, sheet, 1)
    assert not made.problems and made.scene["acts"][0]["do"] == "strike" and blocks.engine(made.scene) == "5" and doll.NEEDS_BLOCKS == 6


def test_the_app_takes_the_moon_rabbit_and_moves_its_mouth():
    """달 토끼 편(#210): 새 인물·곳·물건·행동이 지시문과 검사기에 저절로 들어가고, 말한 이가 토끼여도 대사 동안 입이 움직인다."""
    item = writer.Item(n=1, text='6층 토끼였습니다. "잠을 못 자겠어요."', seconds=5, speaker="토끼")
    prompt = writer.sheet_prompt("달 토끼", "달 토끼", [item])
    assert all(word in prompt for word in ("rabbit", "moon", "mortar", "pestle", "ladder", "doorbell", "pound", "climb"))
    sheet, problems = writer.clean_sheet({
        "places": [{"id": "moon", "kind": "moon"}], "cast": [{"id": "bunny", "kind": "bunny", "name": "토끼", "apron": "sky", "headband": "red"}],
        "things": [{"id": "mortar", "kind": "mortar"}, {"id": "pestle", "kind": "pestle"}], "scenes": [{"n": 1, "place": "moon"}]}, [1])
    assert not problems and sheet["cast"]["bunny"]["apron"] == "sky"
    raw = {"set": {}, "things": [{"id": "mortar", "at": "center"}, {"id": "pestle"}], "cast": [{"id": "bunny", "at": "left"}], "acts": [{"who": "bunny", "do": "pound", "what": "pestle", "to": "mortar"}]}
    made = writer.dress(raw, sheet, 1, said=writer.said_of(sheet, item))
    assert not made.problems and not made.notes and blocks.engine(made.scene) == "6"
    talk = next(a for a in made.scene["acts"] if a["do"] == "talk")
    assert talk["who"] == "bunny" and talk["start"] > .3  # 따옴표 안의 말 동안
    # 큰 달은 곳이 아니라 장면의 것이라 등장인물표에 막히지 않는다
    roof = {**sheet, "places": {"roof": {"kind": "rooftop"}}, "scenes": {"1": {"place": "roof"}}}
    assert writer.dress({"set": {"moon": "big"}, "cast": [{"id": "bunny", "at": "left"}], "acts": []}, roof, 1).scene["set"]["moon"] == "big"


# ---------- 등장인물표가 받는 것(이슈 #214) ----------

KINDS = [*(("places", kind) for kind in blocks.SETS), *(("cast", kind) for kind in blocks.CAST), *(("things", kind) for kind in blocks.THINGS)]


@pytest.mark.parametrize(("group", "kind"), KINDS)
def test_every_kind_can_be_in_the_sheet(group, kind):
    """지시문이 고르라고 보여 준 것은 모두 등장인물표에 적을 수 있다. 새 종류를 더하면 저절로 여기에 걸린다."""
    row = {"id": "it", "kind": kind, **({"parts": [{"shape": "box", "size": [0.4, 0.2, 0.3], "at": [0, 0.1, 0]}]} if kind == "build" else {})}
    raw = {"places": [{"id": "home", "kind": "room"}], "scenes": [{"n": 1, "place": "it" if group == "places" else "home"}], group: [row]}
    sheet, problems = writer.clean_sheet(raw, [1])
    assert problems == [] and "it" in sheet[group]


def test_where_a_ladder_stands_is_checked_in_the_scene():
    sheet, _ = writer.clean_sheet({"places": [{"id": "home", "kind": "room"}, {"id": "top", "kind": "rooftop"}], "things": [{"id": "ladder", "kind": "ladder"}],
                                   "scenes": [{"n": 1, "place": "home"}, {"n": 2, "place": "top"}]}, [1, 2])
    inside, outside = (writer.dress({"things": [{"id": "ladder", "at": "center"}]}, sheet, n) for n in (1, 2))
    assert inside.scene is None and "천장이 없는 곳" in inside.problems[0]
    assert not outside.problems and outside.scene["things"][0]["kind"] == "ladder"


MOON_LINES = [  # (말, 말한 이, 곳): #210의 대본 그대로
    ("새벽 1시, 윗집이 또 쿵쿵거립니다.", "", "home"), ("참다못해 올라갔더니, 윗집도 천장을 치고 있었습니다.", "", "upstairs"),
    ("\"저도 윗집 때문에 못 자요.\"", "윗집 아저씨", "upstairs"), ("그 윗집도, 꼭대기 층 할머니도 말없이 위를 가리켰죠.", "", "hall"),
    ("옥상 문을 여니, 쿵쿵 소리는 하늘에서 나고 있었습니다.", "", "top"), ("그래서 주민 열 명이 사다리를 이어 붙였습니다.", "", "top"),
    ("사흘을 올라가, 달의 초인종을 눌렀습니다.", "", "moon"), ("문을 연 건 떡방아를 찧던 토끼였습니다.", "", "moon"),
    ("\"죄송해요. 추석 물량이라서요.\"", "토끼", "moon"), ("사다리를 그대로 뒀더니, 달은 우리 빌라 6층이 됐습니다.", "", "alley"),
    ("윗집 아저씨가 말했죠. \"6층이면 계단 청소 당번이에요.\"", "윗집 아저씨", "moon"), ("우리는 달에 층간소음 매트를 깔아 줬습니다.", "", "moon"),
    ("그날 밤, 드디어 조용해졌습니다.", "", "home"), ("그런데 새벽 1시, 초인종이 울렸습니다.", "", "home"),
    ("6층 토끼였습니다. \"아랫집 코 고는 소리 때문에 잠을 못 자겠어요.\"", "토끼", "home")]
MOON_SHEET = {
    "places": [{"id": "home", "kind": "room", "tone": "cool"}, {"id": "upstairs", "kind": "room", "wall": "beige"}, {"id": "hall", "kind": "hallway"},
               {"id": "top", "kind": "rooftop"}, {"id": "moon", "kind": "moon"}, {"id": "alley", "kind": "alley"}],
    "cast": [{"id": "me", "kind": "adult", "name": "나", "hair": "long", "top": "mint"}, {"id": "man", "kind": "adult", "name": "윗집 아저씨", "top": "navy"},
             {"id": "granny", "kind": "adult", "name": "할머니", "hair": "perm", "old": True}, {"id": "bunny", "kind": "rabbit", "name": "토끼", "apron": "sky"}],
    "things": [{"id": key, "kind": key} for key in ("ladder", "mortar", "pestle", "doorbell", "broom")],
    "scenes": [{"n": n, "place": place, "beat": text, "after": "그대로"} for n, (text, _, place) in enumerate(MOON_LINES, start=1)]}
ME, MAN, GRANNY, BUNNY = ({"id": key, "at": at} for key, at in (("me", "left"), ("man", "right"), ("granny", "center"), ("bunny", "center")))
DOOR = {"id": "door", "kind": "door", "at": "center"}
MOON_SCENES = {  # 장면마다 Claude가 쓸 법한 답(생김새와 곳은 등장인물표가 입힌다)
    1: {"cast": [ME], "acts": [{"who": "me", "do": "surprise"}]},
    2: {"things": [{"id": "broom"}], "cast": [ME, MAN], "acts": [{"who": "man", "do": "strike", "what": "broom", "to": "ceiling"}]},
    3: {"cast": [ME, MAN]},
    4: {"cast": [GRANNY, MAN], "acts": [{"who": "granny", "do": "look", "to": "man"}]},
    5: {"set": {"time": "night", "moon": "big"}, "cast": [ME, MAN], "acts": [{"who": "me", "do": "look", "to": "moon"}]},
    6: {"set": {"time": "night", "moon": "big"}, "things": [{"id": "ladder", "at": "center"}], "cast": [ME, MAN, GRANNY],
        "acts": [{"who": "me", "do": "climb", "to": "ladder"}, {"who": "man", "do": "climb", "to": "ladder"}, {"who": "granny", "do": "steady", "to": "ladder"}]},
    7: {"things": [DOOR, {"id": "doorbell", "at": {"by": "door"}}], "cast": [ME], "acts": [{"who": "me", "do": "knock", "to": "doorbell"}]},
    8: {"things": [DOOR, {"id": "doorbell", "at": {"by": "door"}}], "cast": [ME, BUNNY], "acts": [{"who": "me", "do": "knock", "to": "doorbell", "answer": "bunny"}]},
    9: {"things": [{"id": "mortar", "at": "center"}, {"id": "pestle"}], "cast": [{"id": "bunny", "at": "left"}], "acts": [{"who": "bunny", "do": "pound", "what": "pestle", "to": "mortar"}]},
    10: {"set": {"time": "night", "moon": "roof"}, "cast": [], "camera": [{"look": "moon"}]},
    11: {"things": [{"id": "broom", "at": {"by": "man"}}], "cast": [MAN, BUNNY], "acts": [{"who": "man", "do": "grab", "what": "broom", "start": 0}, {"who": "man", "do": "give", "what": "broom", "to": "bunny"}]},
    12: {"cast": [ME, BUNNY], "acts": [{"who": "bunny", "do": "joy"}]},
    13: {"cast": [ME], "acts": [{"who": "me", "do": "sleep"}]},
    14: {"cast": [ME], "acts": [{"who": "me", "do": "surprise"}]},
    15: {"things": [DOOR], "cast": [ME, BUNNY]}}


def test_the_moon_rabbit_script_goes_from_the_sheet_to_every_scene():
    """달 토끼 대본의 등장인물표 → 열다섯 장면(#214). 견본 장면만 그려 보면 등장인물표의 검사를 거치지 않아, 사다리가 늘 거절되는 것을 놓쳤다."""
    script = [writer.Item(n, text, 4.0, speaker=who) for n, (text, who, _) in enumerate(MOON_LINES, start=1)]
    sheet, problems = writer.write_sheet("달 토끼", "윗집의 윗집", script, ask=lambda _: json.dumps(MOON_SHEET))
    assert problems == [] and len(sheet["places"]) == 6
    made = {}
    for at in range(0, len(script), writer.BATCH):
        items = script[at:at + writer.BATCH]
        answer = json.dumps({"scenes": [{"n": item.n, "scene": {"version": blocks.VERSION, **MOON_SCENES[item.n]}} for item in items]})
        before = (at, made[at].scene) if at else None
        made.update(writer.write_scenes(sheet, script, items, before, ask=lambda _, answer=answer: answer))
    assert {n: one.problems for n, one in made.items() if one.problems} == {} and len(made) == 15
    assert [made[n].scene["set"]["kind"] for n in (1, 4, 6, 7, 10)] == ["room", "hallway", "rooftop", "moon", "alley"]
    for n, who in ((3, "man"), (9, "bunny"), (11, "man"), (15, "bunny")):  # 말한 이의 입이 움직인다
        assert {act["who"] for act in made[n].scene["acts"] if act["do"] == "talk"} == {who}


def test_why_the_sheet_was_refused_is_told_and_logged(client, program, claude, caplog):
    """네 번 다 거절되면 마지막 까닭을 로그에 그대로, 화면에는 우리말 한마디로. 다시 짤 때는 그 까닭을 잊고 시작한다."""
    sf_id = _make(2)
    claude.sheets = [{**SHEET, "places": []}, *[{**SHEET, "things": [{"id": "blimp", "kind": "zeppelin"}]}] * (doll.SHEET_MAX - 1)]
    with caplog.at_level("WARNING", logger="worker"):
        sf = _pictures(client, program, sf_id)
    told = "AI가 장면을 짜지 못했어요. 까닭: 물건의 모양이 맞지 않았어요. 잠시 뒤 그 장면의 [이 장면 다시 짜기]를 눌러 주세요."
    assert [(a["status"], a["error"]) for a in sf["assets"]] == [("failed", told)] * 2
    assert caplog.text.count("doll sheet given up") == 1 and "zeppelin" in caplog.text
    asked = len(claude.asked)
    _act(client, sf_id, "images")
    worker.process_shortform()
    _pump(program, sf_id)
    assert "[앞의 답에서 걸린 것]" in claude.asked[asked - 1] and "[앞의 답에서 걸린 것]" not in claude.asked[asked]
    assert _get(client, sf_id)["missing_pictures"] == []


@pytest.mark.parametrize(("problems", "told"), [
    ("things ladder: things[0]: 긴 사다리는 천장이 없는 곳에만 세울 수 있어요. set의 kind를 yard, street 가운데 하나로 해 주세요", "긴 사다리는 천장이 없는 곳에만 세울 수 있어요"),
    ("scenes 1: 'x'라는 곳이 places에 없어요\nscenes: 빠진 장면이 있어요(3, 4)", "빠진 장면이 있어요"),
    ("답을 읽지 못했어요(JSON이 없음)", "답을 읽지 못했어요"),
    ("cast a: cast[0].kind: 'robot'은(는) 없어요. 쓸 수 있는 것: dog, cat", "인물의 생김새가 맞지 않았어요"),
    ("things t: things[0].color: 모르는 빛깔 'zz'. \"#rrggbb\"나 이름으로 적어 주세요: white, cream", "물건의 모양이 맞지 않았어요"),
    ("", ""),
])
def test_the_reason_on_screen_has_no_program_words(problems, told):
    assert looked.refused(problems) == told


def test_new_scenes_are_written_in_the_new_version_and_old_ones_keep_their_hash():
    assert _said().scene["version"] == blocks.VERSION == 2  # Claude가 1이라고 적어도 새 판으로
    old = {"blocks": blocks.normalize(_scene(1)), "seed": 7}  # doll._recipe의 꼴(#191 검토: 맨 장면으로만 시험해 놓쳤다)
    assert doll._hash(old) == _hash_before(old)
    new = {"blocks": blocks.normalize({**_scene(1), "version": 2}), "seed": 7}
    assert doll._hash(new) != hashlib.sha256(json.dumps(["3", new], sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:16]


def _hash_before(recipe: dict) -> str:
    """엔진 3 때(#191 전)의 해시."""
    return hashlib.sha256(json.dumps(["3", recipe], sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:16]


@needs_ffmpeg
def test_scenes_drawn_before_the_new_version_are_used_again(client, program, claude, renders):
    """1판으로 그려 둔 편: 목소리 단계로 돌아가 다시 [영상 만들기]를 해도 한 장면도 다시 그리지 않는다."""
    sf_id = _make(3)
    _pictures(client, program, sf_id)
    _draft(client, program, sf_id)
    with SessionLocal() as session:  # 배포 전에 만든 편처럼: 설명은 1판, 해시는 엔진 3의 것
        for asset in session.query(M.ShortformAsset).filter_by(shortform_id=sf_id, kind=M.SF_ASSET_DOLL):
            asset.prompt = json.dumps({**json.loads(asset.prompt), "version": 1}, ensure_ascii=False)
        for row in session.query(M.ShortformMotion).filter_by(shortform_id=sf_id):
            row.recipe = {**row.recipe, "blocks": {**row.recipe["blocks"], "version": 1}}
            row.recipe_hash = _hash_before(row.recipe)
        session.commit()
    program.jobs.clear()
    _act(client, sf_id, "back", to="voice")
    assert _draft(client, program, sf_id)["finish"]["stage"] == "draft" and program.jobs == []
