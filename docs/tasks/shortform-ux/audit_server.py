"""숏폼 화면 점검용 서버(이슈 #196 1부). 운영에서 쓰지 않는다.

진짜 써봄 백엔드를 임시 SQLite로 띄우고, 바깥 것(Codex 그림·노트북 움직임 프로그램·뮤즈·영상 합치기)만 가짜로 바꾼다.
워커는 저절로 돌지 않는다: /audit/* 로 한 걸음씩 밀어, 기다리는 화면과 하는 중인 화면을 멈춰 놓고 볼 수 있다.

    cd backend && AUDIT_DIR=<빈 임시 폴더> python ../docs/tasks/shortform-ux/audit_server.py
"""

import array
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import wave
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

AUDIT = Path(os.environ["AUDIT_DIR"]).resolve()
AUDIT.mkdir(parents=True, exist_ok=True)
STUB = AUDIT / "codex-stub"  # 이름만 있으면 되는 가짜(부르지 않는다: 아래에서 그림 함수를 바꾼다)
STUB.write_text("#!/bin/sh\nexit 1\n")
STUB.chmod(0o755)
PORT = int(os.environ.get("AUDIT_PORT", "8000"))
TOKEN = hashlib.sha256(os.urandom(16)).hexdigest()
os.environ.update({
    "DATABASE_URL": f"sqlite:///{AUDIT}/audit.db", "UPLOAD_DIR": f"{AUDIT}/uploads", "AI_PROVIDER": "fake", "APP_PASSWORD": "",
    "SESSION_SECRET": hashlib.sha256(os.urandom(16)).hexdigest(), "CODEX_BIN": str(STUB), "SHORTFORM_IMAGE_PROVIDER": "codex",
    "TRIAL_AGENT_TOKEN": TOKEN, "CLAUDE_CODE_OAUTH_TOKEN": "", "PUBLIC_BASE_URL": "", "LOG_LEVEL": "WARNING",
    "NOTIFY_EMAIL_USER": "", "NOTIFY_EMAIL_APP_PASSWORD": "", "SLACK_BOT_TOKEN": "",
})
sys.path.insert(0, os.getcwd())

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import Body  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app import models as M  # noqa: E402
from app import muse, users, worker, worker_state  # noqa: E402
from app.clips import block_scene as blocks  # noqa: E402
from app.clips import scenes as clip_scenes  # noqa: E402
from app.clips import voice as clip_voice  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.shortform import jobs, motion, providers, states  # noqa: E402
from app.shortform import render as sf_render  # noqa: E402
from app.timeutil import now  # noqa: E402

FONT = "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"
STATE = {"worker": "idle", "program": "on", "image_error": "", "render_error": "", "doll_error": "", "words": None, "misread": False}


def placeholder(title: str, sub: str, size=(1080, 1920), kind="PNG") -> bytes:
    seed = hashlib.sha256((title + sub).encode()).digest()
    image = Image.new("RGB", size, tuple(90 + b % 110 for b in seed[:3]))
    draw = ImageDraw.Draw(image)
    w, h = size
    draw.ellipse((w * .2, h * .3, w * .8, h * .3 + w * .6), fill=tuple(120 + b % 120 for b in seed[3:6]))
    draw.text((w / 2, h * .12), title, font=ImageFont.truetype(FONT, w // 11), fill="white", anchor="mm")
    draw.text((w / 2, h * .8), sub[:18], font=ImageFont.truetype(FONT, w // 18), fill="white", anchor="mm")
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


# ---------- 바깥 것 바꾸기 ----------

def fake_codex(exe, text, attached):
    if STATE["image_error"]:
        raise providers.AIError(STATE["image_error"])
    return placeholder("가짜 AI 그림", hashlib.sha256(text.encode()).hexdigest()[:8])


def video(seconds: float, width: int, height: int, fps: int, frames: int | None = None, color="0x44688c") -> bytes:
    out = AUDIT / f"v-{width}-{fps}-{frames or round(seconds * fps)}-{color}.mp4"
    if not out.exists():
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color={color}:s={width}x{height}:r={fps}", "-frames:v",
                        str(frames or max(1, round(seconds * fps))), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out.read_bytes()


def fake_render(data):
    if STATE["render_error"]:
        raise jobs.AIError(STATE["render_error"])
    seconds = sum(float(s.get("seconds") or 2) for s in data.scenes)
    path = jobs.shortform_dir(data.shortform_id) / f"video-{jobs.new_stamp()}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(video(seconds, 270, 480, 10))
    return sf_render.Rendered(jobs._relative(path), round(seconds, 2))


providers._codex_call = fake_codex
jobs.render_video = fake_render
clip_voice.recognize = lambda wav, timeout: (STATE["words"], "", 0.0)


def beat():
    while True:
        if STATE["worker"] != "off":
            worker_state.beat(M.WORKER_IDLE)
        if STATE["program"] != "off":
            with SessionLocal() as session:
                motion.touch(session, motion.version_text("99", blocks.BLOCKS), waiting=STATE["program"] == "memory")
        time.sleep(5)


# ---------- 가짜 노트북 프로그램 ----------

def program_step() -> bool:
    base = f"http://127.0.0.1:{PORT}/api/motion/agent"
    auth = {"Authorization": f"Bearer {TOKEN}"}
    with httpx.Client(headers=auth, timeout=60) as client:
        got = client.post(f"{base}/claim", json={"request_id": os.urandom(16).hex(), "protocol_version": 1}).json()
        job, token = got.get("job"), got.get("claim_token", "")
        if not job:
            return False
        if STATE["doll_error"] and job.get("blocks"):
            client.post(f"{base}/fail/{job['id']}", json={"claim_token": token, "code": "recipe", "detail": STATE["doll_error"]})
            return True
        if job["kind"] == "final":
            body = video(0, job["width"], job["height"], job["fps"], blocks.frame_count(job["seconds"], job["fps"]))
        else:
            size = (job["width"] * 4, job["height"] * 2) if job["kind"] == "preview" and job.get("blocks") else (job["width"], job["height"])
            if job["kind"] == "preview" and not job.get("blocks"):
                size = next(iter(motion.SHEETS))
            body = placeholder("가짜 인형 장면", f"장면 {job['scene']}", size, "JPEG")
        answer = client.post(f"{base}/result/{job['id']}", content=body, headers={
            "X-Claim-Token": token, "X-Content-Sha256": hashlib.sha256(body).hexdigest(), "X-Prepare-Seconds": "2.5", "X-Draw-Seconds": "60",
            "X-Frame-Seconds": "0.6", "X-Scene-Notes": quote(json.dumps([]))})
        if answer.status_code != 200:
            raise RuntimeError(f"{job['kind']} {answer.status_code} {answer.text}")
        return True


# ---------- 가짜 뮤즈 ----------

def recording(scenes, misread=False):
    rate, samples, words, at = 16000, array.array("h"), [], 0.0
    for scene in scenes:
        for token in clip_scenes.plain_text(scene["text"]).split():
            length = 0.14 * max(1, clip_scenes.syllables(token))
            words.append(["다른말" if misread else token, at, at + length])
            samples.extend(int(9000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(int(length * rate)))
            at += length
        samples.extend([0] * int(.3 * rate))
        at += .3
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1), target.setsampwidth(2), target.setframerate(rate)
        target.writeframes(samples.tobytes())
    return out.getvalue(), words


def muse_step(token: str, upload: bool) -> str:
    base, auth = f"http://127.0.0.1:{PORT}/api/muse", {"Authorization": f"Bearer {token}"}
    with httpx.Client(headers=auth, timeout=60) as client:
        items = client.get(f"{base}/feed").json().get("items") or []
        if items:
            STATE["request"] = items[0]["id"]  # 한 번 가져간 요청은 피드에 다시 나오지 않는다
        if not STATE.get("request") or not upload:
            return f"feed {len(items)}"
        with SessionLocal() as session:
            request = session.get(M.MuseRequest, STATE["request"])
            sf = session.get(M.Shortform, request.shortform_id)
            audio, STATE["words"] = recording(sf.scenes, STATE["misread"])
        done = client.post(f"{base}/results", data={"request_id": str(STATE["request"])}, files={"narration": ("voice.wav", audio)})
        return f"upload {done.status_code} {done.text[:200]}"


# ---------- 조종 ----------

@app.post("/audit/set")
def audit_set(values: dict = Body(...)):
    STATE.update(values)
    if STATE["program"] == "off" or STATE["worker"] == "off":
        with SessionLocal() as session:
            long_ago = now() - timedelta(hours=1)
            row = session.get(M.MotionAgentConnection, 1)
            if row is not None and STATE["program"] == "off":
                row.last_seen_at, row.waiting_at = long_ago, None
            row = session.get(M.WorkerState, worker_state.ROW_ID)
            if row is not None and STATE["worker"] == "off":
                row.last_seen_at = long_ago
            session.commit()
    if STATE["program"] != "off":
        with SessionLocal() as session:
            motion.touch(session, motion.version_text("99", blocks.BLOCKS), waiting=STATE["program"] == "memory")
    return {k: v for k, v in STATE.items() if k != "words"}


@app.post("/audit/step")
def audit_step(who: str = "worker"):
    call = {"worker": worker.process_shortform, "motion": worker.process_motion, "narration": worker.process_narration,
            "check": worker.process_final_check, "program": program_step}[who]
    return {"did": bool(call())}


@app.post("/audit/muse")
def audit_muse(token: str = Body(...), upload: bool = Body(True)):
    return {"did": muse_step(token, upload)}


@app.post("/audit/settle/{sf_id}")
def audit_settle(sf_id: int, until: str = ""):
    """사람 차례(또는 until 상태)가 될 때까지 워커·프로그램을 번갈아 돌린다."""
    for _ in range(400):
        with SessionLocal() as session:
            status = session.get(M.Shortform, sf_id).status
        if status == until or (not until and status in (*states.HUMAN, M.SF_APPROVED, M.SF_CANCELLED)):
            return {"status": status}
        if not worker.process_shortform() and not worker.process_motion() and not program_step():
            time.sleep(.05)
    return {"status": status, "stuck": True}


@app.post("/audit/patch/{sf_id}")
def audit_patch(sf_id: int, values: dict = Body(...)):
    """가짜로 만들 수 없는 상태를 DB에 넣는다. options·research는 겉칸만 합친다. scene_patch: {번호: {칸: 값}}."""
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        for number, change in (values.pop("scene_patch", None) or {}).items():
            sf.scenes = [{**s, **change} if s["n"] == int(number) else s for s in sf.scenes]
        for key, value in values.items():
            old = getattr(sf, key)
            setattr(sf, key, {**(old or {}), **value} if key in ("options", "research") else value)
        session.commit()
        return {"status": sf.status}


@app.post("/audit/owner/{sf_id}")
def audit_owner(sf_id: int, username: str):
    with SessionLocal() as session:
        user = session.query(M.User).filter_by(username=username).one()
        session.get(M.Shortform, sf_id).owner_id = user.id
        session.commit()
    return {"ok": True}


if __name__ == "__main__":
    init_db()
    login = AUDIT / "login.json"
    password = json.loads(login.read_text())["password"] if login.exists() else hashlib.sha256(os.urandom(16)).hexdigest()[:20]
    with SessionLocal() as session:
        for name, shown, admin in (("tester", "점검이", True), ("friend", "친구", False)):
            if not session.query(M.User).filter_by(username=name).first():
                session.add(M.User(username=name, display_name=shown, password_hash=users.hash_password(password), is_admin=admin))
        session.commit()
    login.write_text(json.dumps({"password": password}))
    threading.Thread(target=beat, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
