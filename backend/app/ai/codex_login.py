"""앱 화면에서 Codex 다시 로그인(기기 코드). BACKLOG B1, docs/tasks/login-state.md '블로그' 2.

관리자가 화면에서 [Codex 다시 로그인]을 누르면 워커가 `codex login --device-auth`를 띄우고, 나온 주소와
일회용 코드를 화면에 보여 준다. 관리자는 휴대폰 브라우저에서 회사 ChatGPT로 로그인해 코드를 넣는다.
앱은 비밀번호를 받거나 대신 넣지 않는다(로그인·2단계 인증은 OpenAI 화면에서 사람이 직접).

백엔드 ↔ 워커는 업로드 폴더 아래 `.codex-login/`의 작은 파일 두 개로 주고받는다. 두 컨테이너가 함께 쓰는
볼륨이 업로드 폴더뿐이고 DB 변경이 필요 없어서다.
- `request.json`: 백엔드가 쓴다. {"action": "start" | "cancel", "by": 사용자 id, "at": ISO 시각}
- `state.json`: 워커가 쓴다. {"status", "url", "code", "expires_at", "message", "updated_at"}
코드와 주소는 기다리는 동안(`waiting`)에만 `state.json`에 있고, 끝나거나 만료되면 지운다. 로그에는 남기지 않는다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger("worker")

FOLDER = ".codex-login"
REQUEST_FILE = "request.json"
STATE_FILE = "state.json"

STARTING = "starting"  # 요청을 남겼고 워커가 아직 코드를 받지 못함
WAITING = "waiting"  # 코드가 나와 사람이 승인하기를 기다림
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"
ACTIVE = (STARTING, WAITING)

CODE_TTL = timedelta(minutes=15)  # Codex가 알려 주는 일회용 코드 유효 시간
CODE_WAIT_SECONDS = 60  # 이 안에 코드가 안 나오면 실패
WORKER_PICKUP_SECONDS = 30  # 요청을 이 안에 워커가 집어 가지 않으면 '워커 응답 없음'
FINISHED_KEEP = timedelta(minutes=30)  # 끝난 결과(코드 없음)를 화면에 보여 주는 시간

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_URL = re.compile(r"https://\S+")
_CODE = re.compile(r"\b[A-Z0-9]{4,8}(?:-[A-Z0-9]{4,8})+\b")
_DISABLED = re.compile(r"device code login is not enabled", re.IGNORECASE)

# 로그인 성공을 기다리는 쪽(워커의 쉬는 시간)이 바로 깨어나게 한다
LOGIN_DONE = threading.Event()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _folder(root: Path | None = None) -> Path:
    if root is None:
        from app.config import get_settings

        root = Path(get_settings().upload_dir)
    return Path(root) / FOLDER


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(path)


def _time(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- 백엔드 쪽(화면 요청)

def request(action: str, by: int, root: Path | None = None) -> None:
    """관리자 요청을 남긴다(start | cancel). 워커가 몇 초 안에 집어 간다."""
    if action not in ("start", "cancel"):
        raise ValueError(action)
    _write(_folder(root) / REQUEST_FILE, {"action": action, "by": by, "at": _now().isoformat()})
    logger.info("codex device login %s requested", action, extra={"stage": "codex_login"})


def view(root: Path | None = None, now: datetime | None = None) -> dict:
    """화면에 보일 상태. 코드·주소는 기다리는 중이고 만료 전일 때만 준다."""
    now = now or _now()
    folder = _folder(root)
    pending = _read(folder / REQUEST_FILE)
    state = _read(folder / STATE_FILE) or {}
    status = state.get("status") or ""
    result = {"status": status or "idle", "url": "", "code": "", "expires_at": None, "message": state.get("message") or ""}

    if pending and pending.get("action") == "start":
        asked = _time(pending.get("at"))
        if asked and now - asked > timedelta(seconds=WORKER_PICKUP_SECONDS):
            return {**result, "status": FAILED, "message": "글 쓰는 프로그램(워커)이 응답하지 않아요. 워커가 켜져 있는지 확인해 주세요."}
        return {**result, "status": STARTING, "message": "로그인 코드를 받는 중이에요."}

    if status == WAITING:
        expires = _time(state.get("expires_at"))
        if expires is None or expires <= now:
            return {**result, "status": EXPIRED, "message": "코드 유효 시간이 지났어요. 다시 눌러 주세요."}
        return {**result, "url": state.get("url") or "", "code": state.get("code") or "", "expires_at": expires.isoformat()}
    if status in (DONE, FAILED, CANCELLED, EXPIRED):
        updated = _time(state.get("updated_at"))
        if updated is None or now - updated > FINISHED_KEEP:
            return {**result, "status": "idle", "message": ""}
    return result


# ---------------------------------------------------------------- 워커 쪽(실제 실행)

def default_command() -> list[str] | None:
    from app.config import get_settings

    exe = shutil.which(get_settings().codex_bin)
    return [exe, "login", "--device-auth"] if exe else None


class LoginRunner:
    """워커 안에서 따로 도는 스레드. 요청 파일을 보고 `codex login --device-auth`를 띄우고 결과를 state.json에 쓴다.

    글쓰기 반복(쉬는 시간 포함)과 상관없이 돈다. tick()을 테스트에서 직접 부를 수 있다.
    """

    def __init__(self, root: Path | None = None, command=default_command, on_success=None, poll_seconds: float = 2.0):
        self.root = root
        self.command = command
        self.on_success = on_success
        self.poll_seconds = poll_seconds
        self.process: subprocess.Popen | None = None
        self._lines: list[str] = []
        self._reader: threading.Thread | None = None
        self._started = 0.0
        self._expires: datetime | None = None
        self._stop = threading.Event()

    # 상태 파일
    def _state(self, status: str, message: str = "", url: str = "", code: str = "") -> None:
        data = {"status": status, "url": url, "code": code, "message": message, "updated_at": _now().isoformat(),
                "expires_at": self._expires.isoformat() if status == WAITING and self._expires else None}
        _write(_folder(self.root) / STATE_FILE, data)

    def _take_request(self) -> dict | None:
        path = _folder(self.root) / REQUEST_FILE
        data = _read(path)
        if path.exists():
            path.unlink(missing_ok=True)
        return data

    # 실행
    def _launch(self) -> None:
        command = self.command() if callable(self.command) else self.command
        if not command:
            self._state(FAILED, "Codex CLI를 찾을 수 없어요. 서버 설치를 확인해 주세요.")
            return
        env = {**os.environ, "NO_COLOR": "1"}
        try:
            self.process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env,
            )
        except OSError:
            logger.exception("codex device login could not start", extra={"stage": "codex_login"})
            self._state(FAILED, "Codex 로그인을 시작하지 못했어요.")
            return
        self._lines = []
        self._started = time.monotonic()
        self._expires = None
        self._reader = threading.Thread(target=self._read_output, name="codex-login-output", daemon=True)
        self._reader.start()
        self._state(STARTING, "로그인 코드를 받는 중이에요.")
        logger.info("codex device login started", extra={"stage": "codex_login"})

    def _read_output(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            return
        for line in process.stdout:
            self._lines.append(_ANSI.sub("", line))

    def _found(self) -> tuple[str, str]:
        text = "".join(self._lines)
        urls = [u.rstrip(".,)") for u in _URL.findall(text)]
        url = next((u for u in urls if "device" in u), urls[0] if urls else "")
        code = _CODE.search(_URL.sub(" ", text))  # 주소 안의 글자는 코드로 보지 않는다
        return url, code.group(0) if code else ""

    def _end(self, status: str, message: str) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if self._reader is not None:
            self._reader.join(timeout=2)
        self.process = None
        self._lines = []  # 코드가 든 출력을 메모리에도 남기지 않는다
        self._expires = None
        self._state(status, message)  # 코드·주소 없이
        logger.info("codex device login %s", status, extra={"stage": "codex_login"})

    def tick(self) -> None:
        """요청을 보고, 띄운 로그인의 진행을 한 번 살핀다."""
        request_data = self._take_request()
        action = (request_data or {}).get("action")
        if action == "cancel" and self.process is not None:
            self._end(CANCELLED, "로그인을 취소했어요.")
        elif action == "start" and self.process is None:
            self._launch()
        elif action == "start":
            self._state(*self._current())  # 이미 진행 중이면 그대로 보여 준다

        process = self.process
        if process is None:
            return
        url, code = self._found()
        if self._expires is None and url and code:
            self._expires = _now() + CODE_TTL
            self._state(WAITING, "휴대폰에서 주소를 열고 ChatGPT(회사 계정)로 로그인한 뒤 코드를 넣어 주세요.", url, code)
        returncode = process.poll()
        if returncode is not None:
            if self._reader is not None:
                self._reader.join(timeout=2)
            if returncode == 0:
                self._end(DONE, "Codex에 다시 로그인했어요. 기다리던 글을 이어서 써요.")
                LOGIN_DONE.set()
                if self.on_success:
                    self.on_success()
            elif any(_DISABLED.search(line) for line in self._lines):
                self._end(FAILED, "회사 ChatGPT 워크스페이스에서 기기 코드 로그인이 꺼져 있어요. 워크스페이스 관리자에게 켜 달라고 하거나 서버에서 로그인해 주세요.")
            else:
                self._end(FAILED, "로그인을 마치지 못했어요. 다시 눌러 주세요.")
            return
        if self._expires is None and time.monotonic() - self._started > CODE_WAIT_SECONDS:
            self._end(FAILED, "로그인 코드를 받지 못했어요. 잠시 뒤 다시 눌러 주세요.")
        elif self._expires is not None and _now() >= self._expires:
            self._end(EXPIRED, "코드 유효 시간이 지났어요. 다시 눌러 주세요.")

    def _current(self) -> tuple:
        if self._expires is None:
            return (STARTING, "로그인 코드를 받는 중이에요.")
        url, code = self._found()
        return (WAITING, "휴대폰에서 주소를 열고 ChatGPT(회사 계정)로 로그인한 뒤 코드를 넣어 주세요.", url, code)

    def run_forever(self) -> None:
        # 워커가 다시 켜졌을 때 남아 있던 '기다리는 중'은 이어 갈 수 없으므로 지운다
        state = _read(_folder(self.root) / STATE_FILE)
        if state and state.get("status") in ACTIVE:
            self._state(FAILED, "워커가 다시 시작되어 로그인이 끊겼어요. 다시 눌러 주세요.")
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("codex device login loop error", extra={"stage": "codex_login"})
            self._stop.wait(self.poll_seconds)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="codex-login", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()
        if self.process is not None:
            self._end(CANCELLED, "")
