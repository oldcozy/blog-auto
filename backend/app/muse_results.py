"""뮤즈로 영상 만들기 2단계: 뮤즈가 만든 영상을 돌려받는 길(docs/tasks/muse-feed.md "2단계").

- `POST /api/muse/results`(로그인 쿠키 없이 여는 셋째 경로, 정확히 이 경로만): 피드와 같은 Bearer 열쇠.
  multipart 칸 `request_id`(피드 항목 id), `with_subs`(mp4, 새 요청은 이것 하나만), `no_subs`(예전 요청 호환으로만 받는다, 하나 이상 필수).
  검사 순서: 인증 → 한도(열쇠마다 분당 10, 피드·미디어와 따로) → 크기(요청 하나 95MB, 디스크 남은 공간 2GB) →
  그 열쇠 주인의 taken·done 요청인가(아니면 모두 같은 404) → ffprobe(mp4/mov, h264, 소리는 aac, 120초 이하, 아니면 422).
  본문은 메모리에 통째로 올리지 않고 업로드 폴더의 임시 파일로 흘려 쓰며 센다(넘는 순간 끊고 지운다).
  받은 파일 이름은 쓰지 않는다. 검사에 하나라도 걸리면 이번에 받은 파일을 모두 지운다.
- 같은 칸(variant)을 다시 받으면 새 파일을 다 받은 뒤 행을 바꾸고 옛 파일을 지운다. 받으면 요청은 `done`이고
  요청·결과 행의 updated_at을 받은 시각으로 새로 한다(교체해도 "받은 시각"이 바뀌게).
- `GET /api/muse/results/{id}/file`(로그인 필요): 자기 것만, Range 응답, `?download=1`이면 내려받기.
- 로그에는 request_id·variant·크기만 남긴다(열쇠·파일 이름·내용은 남기지 않는다).
- 3단계: 선택 칸 `notes`(뮤즈가 바꾼 점, 500자까지, 넘으면 400). 요청에 최근 것만 저장하고 로그에는 남기지 않는다.
- 12-21 #95: 숏폼 목소리 요청(글 없음, shortform_id)도 같은 길로 받는다(with_voice만, 길이는 원본과 ±0.5초).
- 12-23 #122: 숏폼 목소리 먼저(kind=narration)는 narration 칸 하나만 받는다. 영상이 아니라 소리 파일(m4a·mp3·wav, 소리가 든 mp4)이고
  ffprobe로 실제 내용을 본다(소리 스트림이 없으면 422). 길이 ±0.5초 규칙은 쓰지 않는다(영상이 목소리에 맞춰진다).
  받으면 요청은 done이 아니라 received(워커가 검사, app/shortform/narration.py). 같은 편의 가장 최근 목소리 먼저 요청이고
  낡지 않았을 때만 받는다(대본을 고쳤거나 대본 단계로 돌아갔으면 404, 취소된 요청과 같다).
"""

import json
import logging
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from python_multipart.multipart import MultipartParser, parse_options_header
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import models
from app import muse, muse_spec
from app.auth import current_user
from app.clips.media import ffprobe_bin
from app.config import get_settings
from app.db import SessionLocal, get_session

logger = logging.getLogger("app")
router = APIRouter()

RESULT_RATE_LIMIT = 10  # 열쇠마다 분당(피드·미디어와 따로 센다)
MAX_BYTES = 95 * 1024 * 1024  # 요청 하나(Cloudflare 요청당 100MB 한도 아래)
MIN_FREE_BYTES = 2 * 1024 ** 3  # 서버 디스크 남은 공간이 이보다 적으면 507
MAX_SECONDS = 120.0
MUSE_DIR = "muse"  # 업로드 폴더 기준 muse/<request_id>/<variant>-<무작위>.mp4
INCOMING_DIR = ".incoming"  # muse/.incoming/<무작위>.part(받는 중인 파일)
FIELD_MAX = 32  # request_id 칸 최대 길이(바이트)
NOTES_MAX = 500  # 3단계 notes 칸(뮤즈가 바꾼 점) 최대 글자 수
NOTES_BYTES = NOTES_MAX * 4  # 흘려 받을 때 바이트 상한(UTF-8 한 글자 4바이트까지)
NOTES_TOO_LONG = f"notes는 {NOTES_MAX}자까지 보내 주세요"
REQUEST_ID_MAX = 2 ** 31 - 1  # 이보다 큰 id는 없다(Postgres integer). 넘으면 404
RECEIVABLE = (models.MUSE_TAKEN, models.MUSE_DONE)
TOO_LARGE = "파일을 하나씩 올려 주세요(요청 한 번에 95MB까지)"
VIDEO_FORMATS = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}  # ffprobe format_name "mov,mp4,m4a,3gp,3g2,mj2"
VARIANT_LABELS = {"with_subs": "뮤즈 영상", "no_subs": "예전 자막 없는 판", "with_voice": "목소리 입힌 영상",
                  "narration": "뮤즈에게 맡긴 목소리"}
AUDIO_VARIANTS = ("narration",)  # 영상이 아니라 소리 파일을 받는 칸(#122)
# ffprobe format_name → 저장할 확장자. mov 계열(m4a·mp4)은 영상 트랙이 있으면 mp4, 없으면 m4a로 둔다
AUDIO_FORMATS = {"mp3": "mp3", "wav": "wav"}
AUDIO_CODECS = ("aac", "mp3")  # 그 밖에 pcm_*(wav)
AUDIO_TYPES = {".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".wav": "audio/wav"}


class UploadRejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _reply(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status, headers=muse.PUBLIC_HEADERS)


def _root() -> Path:
    return Path(get_settings().upload_dir)


def request_dir(request_id: int) -> str:
    """업로드 폴더 기준 이 요청의 결과 폴더."""
    return f"{MUSE_DIR}/{int(request_id)}"


def _inside(root: Path, path: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


# ---------------------------------------------------------------- 본문 흘려 받기

@dataclass
class _Received:
    variant: str
    path: Path
    size: int = 0


@dataclass
class _Body:
    fields: dict[str, bytes] = field(default_factory=dict)
    files: dict[str, _Received] = field(default_factory=dict)

    def cleanup(self) -> None:
        for item in self.files.values():
            item.path.unlink(missing_ok=True)


class _StreamParser:
    """multipart 본문을 조각씩 받아 영상 칸은 임시 파일로 바로 쓰고, request_id 칸만 작게 모은다. 그 밖의 칸은 버린다."""

    def __init__(self, boundary: bytes, incoming: Path):
        self.incoming = incoming
        self.body = _Body()
        self._headers: dict[bytes, bytes] = {}
        self._field = b""
        self._value = b""
        self._name = ""
        self._out = None
        self._current: _Received | None = None
        self._parser = MultipartParser(boundary, {
            "on_part_begin": self._part_begin,
            "on_header_field": self._header_field,
            "on_header_value": self._header_value,
            "on_header_end": self._header_end,
            "on_headers_finished": self._headers_finished,
            "on_part_data": self._part_data,
            "on_part_end": self._part_end,
        })

    def _part_begin(self) -> None:
        self._headers, self._field, self._value, self._name = {}, b"", b"", ""

    def _header_field(self, data: bytes, start: int, end: int) -> None:
        self._field += data[start:end]

    def _header_value(self, data: bytes, start: int, end: int) -> None:
        self._value += data[start:end]

    def _header_end(self) -> None:
        self._headers[self._field.lower()] = self._value
        self._field, self._value = b"", b""

    def _headers_finished(self) -> None:
        _, options = parse_options_header(self._headers.get(b"content-disposition", b""))
        self._name = options.get(b"name", b"").decode("utf-8", "replace")
        if self._name in models.MUSE_VARIANTS:
            if self._name in self.body.files:
                raise UploadRejected(400, f"{self._name} 칸이 두 번 들어 있어요")
            self.incoming.mkdir(parents=True, exist_ok=True)
            self._current = _Received(self._name, self.incoming / f"{uuid.uuid4().hex}.part")
            self.body.files[self._name] = self._current
            self._out = open(self._current.path, "wb")
        elif self._name in ("request_id", "notes"):
            if self._name in self.body.fields:
                raise UploadRejected(400, f"{self._name} 칸이 두 번 들어 있어요")
            self.body.fields[self._name] = b""

    def _part_data(self, data: bytes, start: int, end: int) -> None:
        if self._out is not None:
            self._out.write(data[start:end])
            self._current.size += end - start
        elif self._name == "request_id":
            value = self.body.fields[self._name] + data[start:end]
            if len(value) > FIELD_MAX:
                raise UploadRejected(400, "request_id가 너무 길어요")
            self.body.fields[self._name] = value
        elif self._name == "notes":
            value = self.body.fields[self._name] + data[start:end]
            if len(value) > NOTES_BYTES:
                raise UploadRejected(400, NOTES_TOO_LONG)
            self.body.fields[self._name] = value

    def _part_end(self) -> None:
        if self._out is not None:
            self._out.close()
            self._out = None
            self._current = None

    def write(self, chunk: bytes) -> None:
        self._parser.write(chunk)

    def finish(self) -> None:
        self._parser.finalize()

    def abort(self) -> None:
        if self._out is not None:
            self._out.close()
            self._out = None
        self.body.cleanup()


async def _receive(request: Request, incoming: Path) -> _Body:
    """본문을 흘려 받으며 센다. 95MB를 넘는 순간 끊고 받던 파일을 지운다(413)."""
    content_type, options = parse_options_header(request.headers.get("content-type", ""))
    boundary = options.get(b"boundary")
    if content_type != b"multipart/form-data" or not boundary:
        raise UploadRejected(400, "multipart/form-data로 보내 주세요")
    parser = _StreamParser(boundary, incoming)
    received = 0
    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_BYTES:
                raise UploadRejected(413, TOO_LARGE)
            parser.write(chunk)
        parser.finish()
    except UploadRejected:
        parser.abort()
        raise
    except Exception:  # 깨진 multipart 등
        parser.abort()
        raise UploadRejected(400, "본문을 읽지 못했어요(multipart 형식을 확인해 주세요)")
    except BaseException:  # 서버가 꺼지거나 연결이 끊길 때(CancelledError 등)도 받던 파일을 지운다
        parser.abort()
        raise
    return parser.body


# ---------------------------------------------------------------- 영상 검사

@dataclass
class _Checked:
    seconds: float
    width: int
    height: int
    ext: str = "mp4"  # 저장할 확장자(소리 칸은 m4a·mp3·wav·mp4)


def _check_video(path: Path, ffprobe: str) -> _Checked:
    """mp4/mov 계열, 영상 h264, 소리가 있으면 aac, 120초 이하. 아니면 UploadRejected(422, 짧은 까닭)."""
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-show_entries",
             "stream=codec_type,codec_name,width,height:stream_disposition=attached_pic:format=format_name,duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        raise UploadRejected(422, "영상 파일을 읽지 못했어요")
    if proc.returncode != 0:
        raise UploadRejected(422, "영상 파일을 읽지 못했어요")
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        raise UploadRejected(422, "영상 파일을 읽지 못했어요")
    fmt = data.get("format") or {}
    if not set(str(fmt.get("format_name") or "").split(",")) & VIDEO_FORMATS:
        raise UploadRejected(422, "mp4(또는 mov) 파일이 아니에요")
    streams = data.get("streams") or []
    videos = [s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")]
    if not videos:
        raise UploadRejected(422, "영상 트랙이 없어요")
    if any(s.get("codec_name") != "h264" for s in videos):
        raise UploadRejected(422, "영상이 h264가 아니에요")
    if any(s.get("codec_name") != "aac" for s in streams if s.get("codec_type") == "audio"):
        raise UploadRejected(422, "소리가 aac가 아니에요")
    try:
        seconds = float(fmt.get("duration") or 0)
    except ValueError:
        seconds = 0.0
    if seconds <= 0:
        raise UploadRejected(422, "영상 길이를 읽지 못했어요")
    if seconds > MAX_SECONDS:
        raise UploadRejected(422, f"영상이 {MAX_SECONDS:.0f}초보다 길어요")
    return _Checked(round(seconds, 2), int(videos[0].get("width") or 0), int(videos[0].get("height") or 0))


def _check_audio(path: Path, ffprobe: str) -> _Checked:
    """소리 파일(#122 narration): m4a·mp4(mov 계열)·mp3·wav, 소리 스트림이 aac·mp3·pcm, 120초 이하. 확장자가 아니라 ffprobe가 본
    실제 내용으로 가른다. mp4에 영상 트랙이 있어도 받는다(소리만 쓴다). 아니면 UploadRejected(422, 짧은 까닭)."""
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", "mov,mp3,wav", "-show_entries",
             "stream=codec_type,codec_name:stream_disposition=attached_pic:format=format_name,duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        raise UploadRejected(422, "소리 파일을 읽지 못했어요")
    if proc.returncode != 0:
        raise UploadRejected(422, "소리 파일을 읽지 못했어요")
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        raise UploadRejected(422, "소리 파일을 읽지 못했어요")
    fmt = data.get("format") or {}
    names = set(str(fmt.get("format_name") or "").split(","))
    streams = data.get("streams") or []
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    videos = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    if names & VIDEO_FORMATS:
        ext = "mp4" if videos else "m4a"
    else:
        ext = next((AUDIO_FORMATS[name] for name in names if name in AUDIO_FORMATS), "")
    if not ext:
        raise UploadRejected(422, "m4a·mp3·wav(또는 소리가 든 mp4) 파일이 아니에요")
    if not audios:
        raise UploadRejected(422, "소리 트랙이 없어요")
    codec = str(audios[0].get("codec_name") or "")
    if codec not in AUDIO_CODECS and not codec.startswith("pcm_"):
        raise UploadRejected(422, "소리가 aac·mp3·wav(pcm)가 아니에요")
    try:
        seconds = float(fmt.get("duration") or 0)
    except ValueError:
        seconds = 0.0
    if seconds <= 0:
        raise UploadRejected(422, "소리 길이를 읽지 못했어요")
    if seconds > MAX_SECONDS:
        raise UploadRejected(422, f"소리가 {MAX_SECONDS:.0f}초보다 길어요")
    return _Checked(round(seconds, 2), 0, 0, ext)


def _check_all(body: _Body) -> dict[str, _Checked]:
    ffprobe = ffprobe_bin()
    if ffprobe is None:
        raise UploadRejected(503, "서버에 ffprobe가 없어 영상을 확인하지 못했어요")
    checked, problems = {}, []
    for variant in models.MUSE_VARIANTS:
        if variant not in body.files:
            continue
        try:
            check = _check_audio if variant in AUDIO_VARIANTS else _check_video
            checked[variant] = check(body.files[variant].path, ffprobe)
        except UploadRejected as error:
            problems.append(f"{variant}: {error.detail}")
    if problems:
        raise UploadRejected(422, "; ".join(problems))
    return checked


# ---------------------------------------------------------------- DB

def _bearer_owner(request: Request) -> tuple[str, int] | None:
    with SessionLocal() as session:
        row = muse._bearer_row(request, session)
        return (row.token_hash, row.user_id) if row is not None else None


def _receivable(session: Session, request_id: int, owner_id: int, *, lock: bool = False) -> models.MuseRequest | None:
    if lock:
        # 목소리 먼저(#122)는 [다시 맡기기]·검사와 같은 차례(숏폼 → 요청)로 잠근다: 새로 맡기는 중에 앞 요청 결과가 끼어들지 않게
        peek = session.get(models.MuseRequest, request_id)
        if peek is not None and peek.shortform_id is not None and muse_spec.is_narration(peek.spec):
            session.get(models.Shortform, peek.shortform_id, with_for_update=True, populate_existing=True)
    item = session.get(models.MuseRequest, request_id, with_for_update=lock, populate_existing=lock)
    if item is None or item.owner_id != owner_id:
        return None
    if item.shortform_id is not None and muse_spec.is_narration(item.spec):  # 숏폼 목소리 먼저(#122)
        from app.shortform import narration

        return item if narration.receivable(session, item, owner_id) else None
    if item.status not in RECEIVABLE:
        return None
    if item.shortform_id is not None:  # 숏폼 목소리 요청(12-21 #95): 숏폼 주인 = 열쇠 주인. 영상을 다시 만들었어도 받는다(화면이 result_stale로 알린다)
        sf = session.get(models.Shortform, item.shortform_id)
        return item if sf is not None and sf.owner_id == owner_id and muse_spec.is_shortform(item.spec) else None
    post = session.get(models.Post, item.post_id) if item.post_id is not None else None
    if post is None or post.owner_id != owner_id:
        return None
    return item


def _request_spec(request_id: int, owner_id: int) -> tuple[bool, dict | None]:
    """(받을 수 있는 요청인가, 그 요청의 spec)."""
    with SessionLocal() as session:
        item = _receivable(session, request_id, owner_id)
        return (item is not None, item.spec if item is not None and isinstance(item.spec, dict) else None)


def _check_kind(spec: dict | None, body: _Body, checked: dict[str, _Checked]) -> None:
    """요청 종류에 맞는 칸만 받는다: 목소리 요청은 with_voice만(길이는 원본과 ±0.5초), 그 밖은 with_voice를 받지 않는다."""
    allowed = muse_spec.expected_variants(spec)
    wrong = [name for name in body.files if name not in allowed]
    if wrong:
        if muse_spec.is_narration(spec) or set(wrong) & set(AUDIO_VARIANTS):  # 목소리 먼저(#122) 칸이 섞이면 422
            raise UploadRejected(422, f"이 요청에는 {' 또는 '.join(allowed)} 칸만 올릴 수 있어요")
        raise UploadRejected(400, f"이 요청에는 {' 또는 '.join(allowed)} 영상만 올릴 수 있어요")
    if checked and muse_spec.kind_of(spec) == muse_spec.KIND_VOICE:
        expected = float(spec.get("video_seconds") or 0)
        got = checked["with_voice"].seconds
        if abs(got - expected) > muse_spec.VOICE_LENGTH_TOLERANCE:
            raise UploadRejected(422, f"영상 길이가 원본({expected:.1f}초)과 {muse_spec.VOICE_LENGTH_TOLERANCE}초보다 많이 달라요({got:.1f}초)")


def _notes(body: _Body) -> str | None:
    """notes 칸(선택): 없으면 None, 있으면 앞뒤 빈칸을 뺀 글(500자 넘거나 UTF-8이 아니면 400). 로그에는 남기지 않는다."""
    if "notes" not in body.fields:
        return None
    try:
        text = body.fields["notes"].decode("utf-8").replace("\r\n", "\n").strip()
    except UnicodeDecodeError:
        raise UploadRejected(400, "notes를 UTF-8 글자로 보내 주세요")
    if len(text) > NOTES_MAX:
        raise UploadRejected(400, NOTES_TOO_LONG)
    return text


def _store(request_id: int, owner_id: int, body: _Body, checked: dict[str, _Checked],
           notes: str | None = None) -> dict | None:
    """검사를 마친 파일을 제자리로 옮기고 행을 넣거나 바꾼다. 요청이 그새 취소됐으면 None(404)."""
    root = _root()
    moved: list[Path] = []
    old_files: list[str] = []
    with SessionLocal() as session:
        item = _receivable(session, request_id, owner_id, lock=True)
        if item is None:
            return None
        existing = {result.variant: result for result in item.results}
        target_dir = root / request_dir(request_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        rows = []
        try:
            for variant in models.MUSE_VARIANTS:
                if variant not in checked:
                    continue
                received, info = body.files[variant], checked[variant]
                relative = f"{request_dir(request_id)}/{variant}-{uuid.uuid4().hex}.{info.ext}"
                received.path.replace(root / relative)
                moved.append(root / relative)
                row = existing.get(variant)
                if row is None:
                    row = models.MuseResult(request_id=item.id, owner_id=owner_id, variant=variant)
                    session.add(row)
                    item.results.append(row)
                else:
                    old_files.append(row.filename)
                    row.updated_at = muse._now()
                row.filename, row.size_bytes = relative, received.size
                row.seconds, row.width, row.height = info.seconds, info.width, info.height
                rows.append(row)
            # 목소리 먼저(#122)는 워커가 검사한다(received → checking → done). 검사 중에 같은 칸이 다시 오면 다시 검사한다
            item.status = models.MUSE_RECEIVED if muse_spec.is_narration(item.spec) else models.MUSE_DONE
            # 같은 칸을 다시 받아도(이미 done) 요청 시각을 새로 한다: 화면 "받은 시각"이 교체를 따라가게(목록 순서는 id 기준이라 바뀌지 않음)
            item.updated_at = muse._now()
            if notes is not None:  # 최근 것만 남긴다
                item.notes = notes
            session.commit()
        except BaseException:
            session.rollback()
            for path in moved:
                path.unlink(missing_ok=True)
            raise
        files = [{"variant": row.variant, "id": row.id, "seconds": row.seconds, "size_bytes": row.size_bytes}
                 for row in rows]
    for name in old_files:  # 새 행이 들어간 뒤에 옛 파일을 지운다
        path = root / name
        if name and _inside(root, path):
            path.unlink(missing_ok=True)
    for entry in files:
        logger.info(f"muse result request={request_id} variant={entry['variant']} bytes={entry['size_bytes']}",
                    extra={"stage": "muse_result", "job_id": request_id})
    return {"id": files[0]["id"], "request_id": request_id, "files": files}


def request_ids_of_post(session: Session, post_id: int) -> list[int]:
    """글을 지우기 전에 부른다: 그 글의 요청 id들(결과 폴더 muse/<id>/를 지우는 데 쓴다)."""
    return list(session.scalars(select(models.MuseRequest.id).where(models.MuseRequest.post_id == post_id)))


def remove_request_files(request_ids: list[int]) -> None:
    """요청들의 결과 폴더를 지운다. 업로드 폴더 밖을 가리키면 지우지 않는다."""
    root = _root()
    for request_id in request_ids:
        folder = root / request_dir(request_id)
        if folder.parent.resolve() == (root / MUSE_DIR).resolve() and _inside(root, folder):
            shutil.rmtree(folder, ignore_errors=True)


def clear_incoming() -> None:
    """앱 시작 때: 받다가 끊겨 남은 임시 파일(muse/.incoming/*.part)을 비운다. 업로드 폴더 안일 때만."""
    root = _root()
    folder = root / MUSE_DIR / INCOMING_DIR
    try:
        if not folder.is_dir() or folder.is_symlink() or not _inside(root, folder):
            return
        for item in folder.iterdir():
            if item.is_file() and not item.is_symlink() and item.suffix == ".part":
                item.unlink(missing_ok=True)
    except OSError:
        logger.warning("could not clear muse incoming folder", extra={"stage": "muse_result"})


# ---------------------------------------------------------------- 경로

@router.post(muse.RESULTS_PATH.removeprefix("/api"))
async def receive_results(request: Request):
    """뮤즈가 만든 영상 받기(Bearer 열쇠, multipart). 성공하면 {id, request_id, files: [...]}, 요청은 done."""
    owner = await run_in_threadpool(_bearer_owner, request)
    bucket = f"results:{owner[0]}" if owner is not None else muse.COMMON_BUCKET
    if not muse._allow(bucket, RESULT_RATE_LIMIT if owner is not None else muse.RATE_LIMIT):
        return muse._limited()
    if owner is None or not muse._secret_ok():
        return muse._unauthorized()
    owner_id = owner[1]
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BYTES:
        return _reply(413, TOO_LARGE)
    root = _root()
    incoming = root / MUSE_DIR / INCOMING_DIR
    incoming.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(incoming).free < MIN_FREE_BYTES:
        return _reply(507, "서버 저장 공간이 부족해요")
    body: _Body | None = None
    try:
        body = await _receive(request, incoming)
        raw_id = body.fields.get("request_id", b"").decode("ascii", "replace").strip()
        if not raw_id:
            raise UploadRejected(400, "request_id(피드 항목 id)가 필요해요")
        notes = _notes(body)
        if not any(item.size > 0 for item in body.files.values()):
            raise UploadRejected(400, "with_subs(목소리 요청은 with_voice, 뮤즈에게 맡긴 목소리 요청은 narration) 파일을 하나 이상 올려 주세요")
        for variant in [name for name, item in body.files.items() if item.size == 0]:  # 빈 칸은 안 보낸 것으로
            body.files.pop(variant).path.unlink(missing_ok=True)
        # 숫자 10자리 이하·2^31-1 이하만(문자·음수·너무 큰 수는 없는 요청과 같은 404)
        if not (raw_id.isascii() and raw_id.isdigit() and len(raw_id) <= 10 and int(raw_id) <= REQUEST_ID_MAX):
            return muse._not_found()
        request_id = int(raw_id)
        owned, spec = await run_in_threadpool(_request_spec, request_id, owner_id)
        if not owned:
            return muse._not_found()
        _check_kind(spec, body, {})  # 칸 이름이 틀린 것은 영상을 읽기 전에 거른다
        checked = await run_in_threadpool(_check_all, body)
        _check_kind(spec, body, checked)
        stored = await run_in_threadpool(_store, request_id, owner_id, body, checked, notes)
        if stored is None:
            return muse._not_found()
        return JSONResponse(stored, headers=muse.PUBLIC_HEADERS)
    except UploadRejected as error:
        return _reply(error.status, error.detail)
    finally:
        if body is not None:
            body.cleanup()  # 제자리로 옮긴 파일은 이미 없다(옮기지 못한 것만 지워진다)


@router.get("/muse/results/{result_id}/file")
def result_file(result_id: int, download: int = 0, user: models.User = Depends(current_user),
                session: Session = Depends(get_session)):
    """뮤즈 결과 영상(자기 것만, 남의 것·없는 것은 같은 404). Range 요청에 응답한다."""
    row = session.get(models.MuseResult, result_id)
    if row is None or row.owner_id != user.id:
        return JSONResponse({"detail": muse.NOT_FOUND}, status_code=404)
    root = _root()
    path = root / row.filename
    if not row.filename or not _inside(root, path) or not path.is_file():
        return JSONResponse({"detail": muse.NOT_FOUND}, status_code=404)
    headers = {"Cache-Control": "private, no-store"}
    media_type = AUDIO_TYPES.get(path.suffix.lower(), "video/mp4")  # 소리 칸(#122)만 소리 형식, 영상은 예전 그대로
    if download:
        return FileResponse(path, media_type=media_type, headers=headers,
                            filename=f"muse-{row.request_id}-{row.variant}{path.suffix.lower() or '.mp4'}")
    return FileResponse(path, media_type=media_type, headers=headers)

