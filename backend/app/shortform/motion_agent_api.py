"""움직임 프로그램(서버 노트북 scripts/motion_agent.py, 이슈 #127)용 API: /api/motion/agent/*. 화면은 부르지 않는다.

- 인증은 체험단 연결기와 같은 토큰(agent_common.authenticate_agent, 라우터에서 한 번에). 맡은 뒤의 요청은 맡김 표시(claim_token,
  본문 또는 X-Claim-Token)가 맞아야 하고, 그 일이 이제 필요 없으면(숏폼이 바뀜·그만둠·다시 맡김) 409로 답한다: 프로그램은 버리면 된다.
- 모양은 scripts/motion/README.md(#127)와 같다. 두 쪽이 함께 바뀌어야 한다.
- 결과 파일은 shortforms/<id>/motion/에 .part로 받아 검사한 뒤 이름을 바꾸고, 붙이지 못하면(낡은 결과) 바로 지운다.
"""

import hashlib
import json
import logging
import math
import subprocess
import uuid
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import models
from app.agent_claims import ClaimInput, request_of, token_for
from app.agent_common import authenticate_agent
from app.clips import media
from app.clips import motion_recipe as recipes
from app.clips.render import FPS, HEIGHT, WIDTH
from app.db import SessionLocal, get_session
from app.shortform import motion

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/motion/agent", dependencies=[Depends(authenticate_agent)])

NOTES_MAX = 400  # x-move-notes를 푼 글자 수
MAX_BYTES = {"preview": 20 * 1024 * 1024, "still": 20 * 1024 * 1024, "final": 250 * 1024 * 1024}
GONE = "이 일은 이제 필요 없어요"
# 같은 레시피로 다시 시켜도 같은 실패(Claude가 고칠 것). 나머지(source·memory·engine)는 프로그램 쪽이라 다시 준다
RECIPE_FAULTS = ("recipe", "glsl", "slow", "blank")
NOT_MACHINE = ("recipe", "glsl", "blank", "source")  # 그래픽·메모리 고장과 상관없는 실패(slow는 고장일 수 있다)


def _short(value, limit: int) -> str:
    """프로그램이 보낸 글(그래픽 드라이버 오류가 그대로 온다): 길면 자르고 NUL은 뺀다(Postgres 글 칸에 못 넣는다)."""
    return str(value or "").replace("\0", "")[:limit]


class Heartbeat(BaseModel):
    protocol_version: int = 1
    engine: str = ""
    blocks: str = ""  # 블록 장면(움직이는 인형, 이슈 #179) 엔진 번호. 예전 프로그램은 보내지 않는다
    state: str = ""  # idle | working | waiting_memory

    @field_validator("engine", "blocks", "state", mode="before")
    @classmethod
    def _engine(cls, value):
        return _short(value, 40)


class Claimed(BaseModel):
    claim_token: str = Field(max_length=64)


class Progress(Claimed):
    done: int = 0
    total: int = 0


class Failure(Claimed):
    code: str = "engine"
    detail: str = ""

    @field_validator("code", "detail", mode="before")
    @classmethod
    def _texts(cls, value):
        return _short(value, 8000)


@router.post("/heartbeat")
def heartbeat(data: Heartbeat, session: Session = Depends(get_session)) -> dict:
    """노트북 메모리가 모자라 일을 받지 않고 있으면 따로 적는다: 켜져 있다고 믿고 영상이 시간 상한까지 기다리지 않게(꺼진 것과 같이 4분 뒤
    확대 방식), 화면에는 메모리 때문이라고 보인다."""
    motion.touch(session, motion.version_text(data.engine, data.blocks), waiting=data.state == "waiting_memory")
    return {"ok": True}


@router.post("/claim")
def claim(data: ClaimInput, session: Session = Depends(get_session)) -> dict:
    motion.touch(session)
    token = token_for("motion", request_of(data))
    job = motion.claim(session, token)
    return {"job": job, "claim_token": token if job else ""}


@router.get("/source/{job_id}")
def source(job_id: int, x_claim_token: str = Header(default=""), session: Session = Depends(get_session)) -> Response:
    """움직일 그림(9:16 JPEG). 레시피 좌표는 이 그림 기준이고 Claude도 같은 그림을 봤다."""
    if not motion.renew(session, job_id, x_claim_token):
        raise HTTPException(409, GONE)
    row = session.get(models.ShortformMotion, job_id)
    try:
        data = motion.source_jpeg(motion.front_of(row), row.card)
    except motion.PICTURE_ERRORS as exc:
        raise HTTPException(422, f"그림을 열지 못했어요({type(exc).__name__})")
    return Response(data, media_type="image/jpeg")


@router.get("/after/{job_id}")
def after(job_id: int, x_claim_token: str = Header(default=""), session: Session = Depends(get_session)) -> Response:
    """속이 드러나는 장면의 뒤 그림(앞 그림과 같은 자리를 자른 JPEG). 일에 after가 있을 때만 부른다."""
    if not motion.renew(session, job_id, x_claim_token):
        raise HTTPException(409, GONE)
    row = session.get(models.ShortformMotion, job_id)
    try:
        data = motion.source_jpeg(motion.after_of(row), row.card)
    except motion.PICTURE_ERRORS as exc:  # 뒤 그림이 없어졌을 때도(빈 경로는 폴더라 열리지 않는다)
        raise HTTPException(422, f"뒤 그림을 열지 못했어요({type(exc).__name__})")
    return Response(data, media_type="image/jpeg")


@router.post("/progress/{job_id}")
def progress(job_id: int, data: Progress, session: Session = Depends(get_session)) -> dict:
    motion.touch(session)
    return {"cancel": not motion.renew(session, job_id, data.claim_token)}


@router.post("/fail/{job_id}")
def fail(job_id: int, data: Failure, session: Session = Depends(get_session)) -> dict:
    motion.touch(session)
    if not motion.refuse(session, job_id, data.claim_token, f"{data.code}: {data.detail}",
                         program=data.code not in RECIPE_FAULTS, machine=data.code not in NOT_MACHINE):
        raise HTTPException(409, GONE)
    return {"ok": True}


def _expected(job_id: int, token: str) -> tuple[dict, Path] | str:
    """받기 전에: (맡긴 일(motion.job_out: kind·width·height·seconds), 받을 폴더) 또는 "again"·"stale"."""
    with SessionLocal() as session:
        motion.touch(session)
        row = session.get(models.ShortformMotion, job_id)
        if row is not None and token and row.done_token == token:
            return "again"
        if not motion.renew(session, job_id, token):
            return "stale"
        row = session.get(models.ShortformMotion, job_id)
        return motion.job_out(row), motion.folder(row.shortform_id)


def _problem(job: dict, path: Path) -> str:
    """받은 파일이 약속과 다르면 까닭."""
    kind, seconds, size = job["kind"], job["seconds"], (job["width"], job["height"])
    if kind != "final":
        still = kind == "still"
        try:
            with Image.open(path) as image:
                if image.format != "JPEG" or (image.size != size if still else image.size not in motion.SHEETS):
                    return f"장면 그림이 {size[0]}×{size[1]} jpg가 아니에요" if still else f"시험 그림이 {WIDTH * 2}×{HEIGHT} jpg가 아니에요"
                image.load()
        except motion.PICTURE_ERRORS:
            return "시험 그림을 열 수 없어요"
        return ""
    try:
        info = media.probe(path)
    except (media.ConvertError, OSError, ValueError, subprocess.TimeoutExpired):
        return "장면 영상을 읽을 수 없어요"
    if info.codec != "h264" or (info.width, info.height) != size or abs(info.fps - FPS) > 0.01:
        return f"장면 영상이 h264 {size[0]}×{size[1]} {FPS}fps가 아니에요({info.codec} {info.width}×{info.height} {info.fps}fps)"
    frames = recipes.frame_count(seconds, FPS)
    if abs(info.seconds * FPS - frames) > 1.0:
        return f"장면 영상 길이가 달라요({info.seconds:.2f}초, {frames}프레임이어야 함)"
    return ""


def _keep(job: dict, token: str, part: Path, skipped: tuple[str, ...] = (), notes: str = "", facts: dict | None = None) -> str:
    """검사한 뒤 제 이름으로 바꿔 장면에 붙인다. 붙지 않으면 파일을 지운다."""
    job_id, problem = job["id"], _problem(job, part)
    if problem:
        part.unlink(missing_ok=True)
        with SessionLocal() as session:
            motion.refuse(session, job_id, token, problem, program=True, machine=True)
        return problem
    path = part.with_suffix("")
    part.replace(path)
    relative = path.relative_to(motion.absolute("")).as_posix()
    try:
        with SessionLocal() as session:
            outcome = motion.accept(session, job_id, token, relative, skipped, notes, facts)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    if outcome != "accepted":
        path.unlink(missing_ok=True)
    return outcome


def _notes(header: str) -> str:
    """x-move-notes → 한 줄. 줄마다 까닭 하나다."""
    lines = (" ".join(line.replace("\0", " ").split()) for line in unquote(header[:8000], errors="ignore").splitlines())
    return " · ".join(line for line in lines if line)[:NOTES_MAX]


def _facts(headers) -> dict:
    """인형 장면을 그리는 데 걸린 시간(준비·그리기·한 장 평균, 초)과 장면 알림. 없거나 이상하면 0과 빈 목록."""
    facts: dict = {}
    for key, name in (("prepare", "x-prepare-seconds"), ("draw", "x-draw-seconds"), ("frame", "x-frame-seconds")):
        try:
            value = float(headers.get(name) or 0)
        except ValueError:
            value = 0.0
        facts[key] = round(value, 3) if math.isfinite(value) and 0 <= value < 1e6 else 0.0
    try:
        notes = json.loads(unquote((headers.get("x-scene-notes") or "")[:8000]) or "[]")
    except ValueError:
        notes = []
    facts["notes"] = [_short(note, 200) for note in notes[:8]] if isinstance(notes, list) else []
    return facts


@router.post("/result/{job_id}")
async def result(job_id: int, request: Request, x_claim_token: str = Header(default=""),
                 x_content_sha256: str = Header(default=""), x_skipped_effects: str = Header(default=""),
                 x_move_notes: str = Header(default="")) -> dict:
    """결과 파일 그대로(preview jpg, final mp4). 같은 결과를 두 번 보내도 한 번만 붙인다. x-skipped-effects는 그 그림에서 할 수 없어
    건너뛴 효과 이름들(쉼표), x-move-notes는 물체의 거리를 줄이거나 세운 까닭들(퍼센트로 적은 여러 줄). 예전 프로그램은 보내지 않는다.
    인형 장면이면 걸린 시간과 알림도 머리에 온다(_facts)."""
    expected = await run_in_threadpool(_expected, job_id, x_claim_token)
    if expected == "again":
        return {"accepted": True}
    if expected == "stale":
        raise HTTPException(409, GONE)
    job, folder = expected
    kind = job["kind"]
    folder.mkdir(parents=True, exist_ok=True)
    suffix = "mp4" if kind == "final" else "jpg"
    part = folder / f"{kind}-{job_id}-{uuid.uuid4().hex[:12]}.{suffix}.part"
    size, digest = 0, hashlib.sha256()
    try:
        with open(part, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BYTES[kind]:
                    raise HTTPException(413, "결과 파일이 너무 커요")
                digest.update(chunk)
                await run_in_threadpool(out.write, chunk)
        if not size or (x_content_sha256 and digest.hexdigest() != x_content_sha256.strip().lower()):
            raise HTTPException(400, "결과 파일이 덜 왔어요. 다시 보내 주세요")
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    outcome = await run_in_threadpool(_keep, job, x_claim_token, part,
                                      tuple(name.strip() for name in x_skipped_effects[:200].split(",") if name.strip()),
                                      _notes(x_move_notes), _facts(request.headers))
    if outcome in ("accepted", "again"):
        return {"accepted": True}
    if outcome == "stale":
        raise HTTPException(409, GONE)
    logger.warning(f"motion result refused: {outcome}", extra={"job_id": f"motion-{job_id}", "stage": "shortform_motion"})
    raise HTTPException(422, outcome)
