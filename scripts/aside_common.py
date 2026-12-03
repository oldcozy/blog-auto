"""PC 연결기 공용 뼈대(표준 라이브러리만): 앱 API, 작업 중 재시도, aside exec 실행·세션 제어, 답 해석, 기록, heartbeat.

scripts/trial_agent.py(체험단 줄·실행 반복)와 scripts/review_jobs.py(후기 줄)가 보통의 import로 같이 쓴다.
"""

from datetime import datetime
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit


TRANSIENT_HTTP = (502, 503, 504)  # 서버 재시작·프록시 오류. 같은 요청을 다시 보내도 된다.
# 작업 중 요청: 일시 오류면 간격을 늘려(최대 10초) 다시 보낸다. 짧은 끊김(수십 초)은 견디고, 이 시간이 넘으면 그 작업만 멈춘다
# (2026-11-19 서버: 루프백 8000이 몇 초~40초 끊김. 6분 끊김은 예전처럼 안전장치로 멈춤 → needs_review, 이미 누른 상품은 다시 누르지 않음)
WORK_RETRY_DELAYS = (2, 4, 8, 10, 10, 10, 10, 10, 10, 10)  # 첫 시도 + 10번 = 최대 11회, 기다림 합 84초
API_TIMEOUT = 15  # 요청 1회 제한(초): 연결된 뒤 대답을 기다리는 시간
# 연결(TCP·TLS) 제한(초). 따로 짧게 둔다: 주소가 여러 개일 때 끊긴 주소(2026-12-03 서버 virtioproxy·Tailscale이 10~20초씩
# 응답 없음)에서 15초를 다 기다리지 않고 몇 초 만에 다음 주소로 넘어가게. 로컬·Tailscale 연결은 보통 수 ms라 5초면 넉넉하다
CONNECT_TIMEOUT = 5
FAILOVER_LOG_EVERY = 60  # '다음 주소로 넘어감' 기록은 주소마다 이 간격(초)에 한 번만(끊긴 동안 몇 초마다 쌓이지 않게)
# 연결 재사용(keep-alive): 이 시간 안에 다시 보내면 같은 연결을 쓴다. 서버(uvicorn·Next.js)는 쉬는 연결을 5초 뒤 닫는다
KEEPALIVE_IDLE = 4
# 다시 연결한 쉬는 연결이 서버 쪽에서 이미 닫혀 있었을 때(응답 없이 끊김) 새 연결로 한 번 더 보낸다
STALE_CONNECTION = (http.client.RemoteDisconnected, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
ERROR_BODY_MAX = 65536


class TransientApiError(ConnectionError):
    """잠깐의 네트워크 오류(연결 끊김·시간 초과)나 HTTP 502/503/504."""


class ConnectionLostError(TransientApiError):
    """서버의 대답(HTTP 상태)을 받지 못한 연결 오류·시간 초과. 주소가 여러 개면 이때만 다음 주소로 넘어간다."""


class AuthError(RuntimeError):
    """API 401/403. 토큰이 틀렸으므로 다시 시도하지 않고 멈춘다."""


def transient(exc):
    """다시 보내도 되는 일시적 오류인가. 401/403·400대·로컬 파일 오류는 아니다."""
    if isinstance(exc, HTTPError):
        return exc.code in TRANSIENT_HTTP
    return isinstance(exc, (TransientApiError, URLError, ConnectionError, TimeoutError, http.client.HTTPException))


def _is_tailnet_ip(host):
    """Tailscale 주소(100.64.0.0/10)면 True. 서버 노트북은 WSL virtioproxy의 127.0.0.1 포트 전달이 가끔 끊겨
    (2026-11-19, 인계 기록 15) 같은 PC의 Tailscale IP로 백엔드에 붙는다. tailnet 안 WireGuard 구간이라 http를 허용한다."""
    try:
        return ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def _parse_base(base):
    """주소 하나 → (scheme, host, port). http는 이 PC(localhost)와 Tailscale 대역만 허용한다."""
    parts = urlsplit(base.strip())
    if (parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/")
            or not parts.hostname or (parts.scheme != "https" and not (
                parts.scheme == "http" and (parts.hostname in ("localhost", "127.0.0.1", "::1")
                                            or _is_tailnet_ip(parts.hostname))))):
        raise ValueError("API 주소는 로컬 HTTP 또는 HTTPS 서버의 주소여야 해요")
    return parts.scheme, parts.hostname, parts.port


class Api:
    """앱 API. 스레드(줄·heartbeat)마다 주소별 HTTP 연결 하나를 열어 두고 이어서 쓴다(keep-alive).

    예전에는 요청마다 새 연결(urllib, Connection: close)이라 줄 2개가 3초마다 heartbeat·claim을 보내면 TIME_WAIT가
    300여 개 쌓였고, 서버의 루프백 127.0.0.1:8000 전달이 몇 초~수 분 거부·끊김(10061/10053, 인계 기록 15).
    리다이렉트는 따라가지 않는다(인증 헤더를 다른 서버에 전달하지 않음).

    주소 여러 개(쉼표로 구분, 2026-12-03 infra 요청): 요청마다 앞 주소부터 보내고, 연결 오류·시간 초과(대답을 받지 못함)면
    그 요청만 다음 주소로 보낸다. 서버가 대답한 HTTP 오류(4xx·5xx)는 넘기지 않는다. 모든 주소가 실패하면 마지막 오류를
    올린다(호출하는 쪽의 재시도·재연결 규칙은 그대로). 대답을 잃은 요청이 다른 주소로 다시 갈 수 있으니 서버의 연결기 API는
    같은 요청을 두 번 받아도 안전해야 한다(claim은 request_id, docs/tasks/trials-agent.md).
    """

    def __init__(self, base, token):
        bases = [b.strip().rstrip("/") for b in (base if isinstance(base, (list, tuple)) else str(base).split(","))]
        if not bases or any(not b for b in bases):
            raise ValueError("API 주소는 로컬 HTTP 또는 HTTPS 서버의 주소여야 해요")
        self.targets = [_parse_base(b) for b in bases]
        if len(token.encode()) < 32:
            raise ValueError("TRIAL_AGENT_TOKEN을 32바이트 이상으로 설정해 주세요")
        self.bases, self.base, self.token = bases, bases[0], token
        self._local = threading.local()
        self._failover_logged = {}  # 주소 번호 → 마지막으로 '넘어감'을 기록한 시각
        self._failover_lock = threading.Lock()

    def post(self, path, data=None):
        # "/api/"로 시작하면 그 주소(후기 등록 /api/reviews/agent/...), 아니면 체험단 연결기 주소 아래
        target = path if path.startswith("/api/") else "/api/trials/agent/" + path
        body = json.dumps(data or {}).encode()
        return self._request("POST", target, body, {"Content-Type": "application/json"},
                             lambda response: json.loads(response.read() or b"null"))

    def get_file(self, path, claim_token, max_bytes):
        """맡은 작업의 파일(후기 사진)을 내려받는다. (내용, Content-Type)."""
        if not path.startswith("/api/"):
            raise ValueError("앱 주소가 아니에요")

        def read(response):
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise RuntimeError("사진 파일이 너무 커요")
            return body, response.getheader("Content-Type", "") or ""
        return self._request("GET", path, None, {"X-Claim-Token": claim_token}, read)

    def _conns(self):
        conns = getattr(self._local, "conns", None)
        if conns is None:
            conns = self._local.conns = {}  # 주소 번호 → [연결, 마지막으로 쓴 시각]
        return conns

    def close(self, index=None):
        """이 스레드의 연결을 닫는다(heartbeat 스레드가 끝날 때는 전부, 오류가 난 주소는 그 주소만)."""
        conns = self._conns()
        for key in (list(conns) if index is None else [index]):
            entry = conns.pop(key, None)
            if entry is not None:
                try:
                    entry[0].close()
                except Exception:
                    pass

    def _connect(self, index):
        """(연결, 다시 쓰는 연결인지). 너무 오래 쉰 연결은 서버가 닫았을 수 있어 새로 연다."""
        entry = self._conns().get(index)
        if entry is not None and time.monotonic() - entry[1] > KEEPALIVE_IDLE:
            self.close(index)
            entry = None
        if entry is not None:
            return entry[0], True
        scheme, host, port = self.targets[index]
        factory = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        # 연결은 짧게 기다린다(CONNECT_TIMEOUT). 대답 기다리기는 요청을 보낸 뒤 API_TIMEOUT으로 늘린다
        conn = factory(host, port, timeout=min(CONNECT_TIMEOUT, API_TIMEOUT))
        self._conns()[index] = [conn, 0]
        return conn, False

    def _request(self, method, target, body, headers, read):
        headers = {"Authorization": "Bearer " + self.token, **headers}
        last = len(self.targets) - 1
        for index in range(len(self.targets)):
            try:
                return self._request_at(index, method, target, body, headers, read)
            except ConnectionLostError as exc:
                if index == last:
                    raise
                self._note_failover(index, exc)

    def _note_failover(self, index, exc):
        """다음 주소로 넘어갈 때 한 줄. 주소·토큰 문자열은 쓰지 않고 몇 번째 주소인지만."""
        now = time.monotonic()
        with self._failover_lock:
            if now - self._failover_logged.get(index, -FAILOVER_LOG_EVERY) < FAILOVER_LOG_EVERY:
                return
            self._failover_logged[index] = now
        log("bridge", "", f"API 주소 {index + 1}번째 연결 오류 · 이 요청은 {index + 2}번째 주소로 보냄",
            error=type(getattr(exc, "__context__", None) or exc).__name__)

    def _request_at(self, index, method, target, body, headers, read):
        for attempt in (1, 2):
            conn, reused = self._connect(index)
            try:
                conn.request(method, target, body=body, headers=headers)
                sock = getattr(conn, "sock", None)
                if sock is not None:
                    sock.settimeout(API_TIMEOUT)  # 보냈으면 대답은 평소 제한만큼 기다린다
                response = conn.getresponse()
            except STALE_CONNECTION as exc:
                self.close(index)
                if reused and attempt == 1:
                    continue  # 쉬는 동안 서버가 닫은 연결. 새 연결로 한 번 더(서버는 요청을 받지 못했다)
                raise ConnectionLostError(f"API 연결 오류: {exc!r}") from None
            except (OSError, http.client.HTTPException) as exc:
                # [WinError 10053]·10061·시간 초과 등
                self.close(index)
                raise ConnectionLostError(f"API 연결 오류: {exc!r}") from None
            return self._finish(index, response, read)

    def _finish(self, index, response, read):
        status = response.status
        try:
            if 200 <= status < 300:
                result = read(response)
            else:
                raw = response.read(ERROR_BODY_MAX)
        except (OSError, http.client.HTTPException) as exc:
            self.close(index)  # 응답 본문이 끊긴 경우
            raise ConnectionLostError(f"API 연결 오류: {exc!r}") from None
        except Exception:
            self.close(index)
            raise
        if not response.isclosed():
            self.close(index)  # 본문을 다 읽지 않았으면(큰 오류 응답·사진 크기 초과) 그 연결은 버린다
        else:
            entry = self._conns().get(index)
            if entry is not None:
                entry[1] = time.monotonic()
        if 200 <= status < 300:
            return result
        try:
            detail = json.loads(raw).get("detail", "요청 실패")
        except (ValueError, AttributeError):
            detail = "요청 실패"
        if status in TRANSIENT_HTTP:
            raise TransientApiError(f"API {status}: {detail}")
        if status in (401, 403):
            raise AuthError(f"API {status}: {detail}")
        raise RuntimeError(f"API {status}: {detail}")


def post_retry(api, path, data=None, job_id="", delays=WORK_RETRY_DELAYS):
    """작업 중 요청. 일시적 오류면 같은 요청을 간격을 늘려 다시 보낸다(서버의 next·check·report·pause·
    picks result·fail은 같은 요청을 다시 받아도 안전하다). 그래도 실패하거나 다른 오류면 그대로 올린다."""
    for attempt, delay in enumerate((*delays, None), 1):
        try:
            return api.post(path) if data is None else api.post(path, data)
        except Exception as exc:
            if delay is None or not transient(exc):
                raise
            log("retry", job_id, "일시적 연결 오류 · 같은 요청을 다시 보냄", request=path.rsplit("/", 1)[-1],
                attempt=attempt, wait_seconds=delay, error=launch_summary(exc)[:300])
            time.sleep(delay)


_pending_claims = {}  # claim 경로 → 대답을 못 받은 claim의 번호(다음 claim에 같은 번호를 다시 보낸다)
_pending_lock = threading.Lock()


def claim(api, path):
    """작업 받기(claim). 논리 요청마다 번호(request_id)를 붙이고, 일시 오류로 대답을 받지 못했으면 다음 claim에 같은 번호를
    다시 보낸다(다음 주소로 넘어간 요청·줄 반복의 재시도 모두). 서버는 같은 번호가 다시 오면 그 번호로 이미 맡긴 작업을
    다시 준다: 대답을 잃어도 처음 작업이 '진행 중'으로 묶이지 않는다. 대답을 받았거나 일시 오류가 아니면 번호를 버린다."""
    with _pending_lock:
        key = _pending_claims.get(path) or secrets.token_hex(16)
        _pending_claims[path] = key
    try:
        result = api.post(path, {"request_id": key})
    except Exception as exc:
        if not transient(exc):
            with _pending_lock:
                _pending_claims.pop(path, None)
        raise
    with _pending_lock:
        _pending_claims.pop(path, None)
    return result


def request_id():
    """작업 중 요청 하나의 번호(재시도·다음 주소로 넘어가도 같은 번호를 보낸다)."""
    return secrets.token_hex(16)


def read_env(path):
    """실행 없이 이 기능에 필요한 설정만 읽는다. 쉘 확장이나 다른 .env 값은 사용하지 않는다."""
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.strip().partition("=")
            # TRIAL_AGENT_ASIDE_PROFILE은 2026-11-16 계정 기능에서 없앴다(작업 주인의 프로필만 쓴다). 있어도 읽지 않는다
            if sep and key in ("TRIAL_AGENT_TOKEN", "TRIAL_AGENT_API_BASE", "TRIAL_AGENT_ASIDE", "TRIAL_AGENT_PICK_TIMEOUT"):
                values[key] = value.strip().strip("\"'")
    return values


def launch_summary(value, secrets=()):
    """원문 오류를 짧게 남기되 연결 토큰과 실행 환경의 인증값은 제거한다."""
    value = str(value)
    environment_secrets = [v for k, v in os.environ.items() if
                           any(word in k.upper() for word in ("TOKEN", "PASSWORD", "SECRET", "API_KEY")) and len(v) >= 8]
    for secret in sorted([s for s in (*secrets, *environment_secrets) if s], key=len, reverse=True):
        value = value.replace(secret, "[비밀값 제거]")
    value = re.sub(r"(?i)Bearer\s+[^\s\"']+", "Bearer [비밀값 제거]", value)
    value = re.sub(r"\b[a-fA-F0-9]{40,}\b", "[비밀값 제거]", value)
    return " ".join(value.split())[:1600]


ASIDE_DEFAULT = Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Aside" / "CLI" / "current" / "aside.exe"
# 모든 Aside 지시문 공통(2026-11-17): Aside가 샌드박스 명령으로 localhost에 접속하려다 관리자 권한 질문을 띄워 멈추는 일을 막는다.
# 사용자는 그 권한을 허용하지 않기로 했다. 2026-11-19 09:00 자동 고르기(세션 2t8xQhiG2uzVb2I6): repl 결과가 길어 Aside가
# repl-result-*.txt로 저장하자 에이전트가 그 파일을 거르려고 bash 도구(PowerShell Select-String)를 불렀고, Windows에서 bash를 처음
# 쓸 때 뜨는 관리자 권한 질문에 세션이 12분 멈췄다. '스크립트·코드 실행 금지'는 브라우저를 다루는 repl과 겹쳐 애매했으므로
# 도구 이름으로 정확히 적는다(aside exec에는 도구를 막는 옵션이 없다).
NO_SANDBOX = ("- bash 도구(터미널·PowerShell·셸)는 절대 쓰지 마세요. 쓰면 Windows 관리자 권한 질문이 떠서 작업이 멈춥니다. "
              "브라우저는 repl로 다루되 결과는 필요한 값만 짧게 console.log 하세요. "
              "결과가 길어 파일로 저장되면 read_file로만 읽으세요. "
              "localhost·127.0.0.1 등 이 PC 내부 주소에는 접속하지 마세요. "
              "그 밖에 권한 질문(관리자 권한 등)이 필요해지면 권한을 요청하지 말고 ")
NO_SANDBOX_STOP = NO_SANDBOX + '그 단계는 건너뛰거나 "blocked"로 답하세요.'
NO_SANDBOX_PICK = NO_SANDBOX + "그 단계는 건너뛰고 지금까지 읽은 것으로 답하세요."
NO_SANDBOX_PREFLIGHT = NO_SANDBOX + "지금까지 본 화면으로 답하세요."


def find_aside(configured=""):
    """TRIAL_AGENT_ASIDE → PATH의 aside → 기본 설치 경로 순서. 못 찾으면 연결 전에 멈춘다."""
    if configured:
        found = shutil.which(configured) or (configured if Path(configured).is_file() else None)
        if not found:
            raise ValueError(f"TRIAL_AGENT_ASIDE에 지정한 Aside CLI를 찾지 못했어요: {configured}")
        return found
    found = shutil.which("aside") or (str(ASIDE_DEFAULT) if ASIDE_DEFAULT.is_file() else None)
    if not found:
        raise ValueError("Aside CLI를 찾지 못했어요. Aside를 설치하거나 TRIAL_AGENT_ASIDE에 aside.exe 경로를 넣어 주세요")
    return found


PROFILE_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
NO_PROFILE = "Aside 프로필이 연결되지 않았어요. 관리자에게 요청하세요"


def job_profile(claimed):
    """claim 응답의 작업 주인 Aside 프로필. 없거나 모양이 틀리면 ""(그 작업은 실행하지 않는다).

    다른 사람 무신사 계정으로 신청되지 않도록 기본 프로필로 대신하지 않는다.
    """
    value = claimed.get("aside_profile") if isinstance(claimed, dict) else None
    return value if isinstance(value, str) and PROFILE_PATTERN.fullmatch(value) else ""


CONTROL_TIMEOUT = 30  # aside session list·stop 1회 제한(초)
# 시간 초과 때 이 작업이 띄운 세션으로 보는 범위: 실행 직전 10초 ~ 실행 뒤 2분 안에 만들어진 실행 중 세션
SESSION_MATCH_BEFORE, SESSION_MATCH_AFTER = 10, 120
NOT_STOPPED = "세션을 멈추지 못함, Aside에서 확인해 주세요"


def run_files(argv, seconds):
    """명령 1회. 출력은 파이프 대신 임시 파일로 받는다(returncode, stdout, stderr).

    파이프로 받으면 시간 초과 뒤 kill + communicate가 손자 프로세스가 쥔 파이프 끝을 기다리며 붙잡힌다
    (2026-11-18 pick-7: 23분 제한인데 68분 뒤에야 실패 보고). 파일이면 kill 뒤 바로 돌아온다.
    시간 초과면 subprocess.TimeoutExpired를 그대로 올린다. Windows에서는 새 프로세스 묶음으로 띄운다.
    """
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run(argv, shell=False, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                timeout=seconds, creationflags=flags)

        def text(stream, value):
            if isinstance(value, str):  # 테스트의 가짜 실행기는 글자를 바로 돌려준다
                return value
            stream.seek(0)
            return stream.read().decode("utf-8", errors="replace")
        return result.returncode, text(out, result.stdout), text(err, result.stderr)


ACCOUNT_PROFILE = re.compile(r"u\d+:[A-Za-z0-9_.-]+")


def _account(profile):
    """프로필 id → --account 값. 'u1:<id>'처럼 Aside 계정을 붙여 두면 그 계정, 아니면 첫 계정 u0.

    Aside 계정(로그인한 Google 계정)이 둘 이상이면 프로필이 계정마다 따로 있고, --profile은 기본 계정(u0) 것만 찾는다
    (2026-11-19 서버 노트북: seul 프로필이 u1에 있어 'not available for account u0'). 그래서 users.aside_profile에
    'u1:<id>'를 넣으면 exec도 --account로 그 계정의 프로필을 고른다.
    """
    if not profile:
        return []
    return ["--account", profile if ACCOUNT_PROFILE.fullmatch(profile) else f"u0:{profile}"]


def stop_session(executable, session_id, profile=""):
    """aside session stop <id>. 실패해도 작업 결과는 바꾸지 않는다. 멈춤 요청을 보냈으면 True."""
    if not session_id or not PROFILE_PATTERN.fullmatch(session_id):
        return False
    try:
        code, _, _ = run_files([executable, "session", "stop", session_id, *_account(profile)], CONTROL_TIMEOUT)
    except (subprocess.SubprocessError, OSError):
        return False
    return code == 0


def _when(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# 이 연결기에서 지금 돌고 있거나 돌았던 aside exec(줄 스레드 공용). 시간 초과 때 다른 줄과 겹쳤는지 본다
_exec_lock = threading.Lock()
_exec_runs = {}  # 번호 → [시작, 끝(돌고 있으면 None)]
_exec_seq = 0
EXEC_RUNS_KEEP = 3 * 3600  # 이만큼 지난 기록은 지운다


def _exec_begin(started):
    global _exec_seq
    with _exec_lock:
        _exec_seq += 1
        _exec_runs[_exec_seq] = [started, None]
        for key, (_, end) in list(_exec_runs.items()):
            if end is not None and end < started - EXEC_RUNS_KEEP:
                del _exec_runs[key]
        return _exec_seq


def _exec_end(key):
    with _exec_lock:
        if key in _exec_runs:
            _exec_runs[key][1] = time.time()


def _other_exec_overlaps(key, start, end):
    """이 실행 말고 다른 aside exec(다른 줄)가 [start, end] 사이에 돌고 있었는지."""
    with _exec_lock:
        return any(other != key and begun <= end and (finished is None or finished >= start)
                   for other, (begun, finished) in _exec_runs.items())


def find_running_session(executable, started, profile="", key=None):
    """시간 초과로 세션 id를 모를 때 이 실행이 띄운 세션을 찾는다. (세션 id, 못 찾은 이유).

    확실할 때만 id를 돌려준다(2026-11-18 메인 결정: 후기 등록 중인 다른 줄의 세션을 멈추면 반쯤 쓴 리뷰가 남는다).
    - 그 프로필의 실행 중 cli 세션 중 실행 직전 10초 ~ 실행 뒤 2분 안에 만든 것이 정확히 하나
    - 그 시간에 이 연결기의 다른 aside exec(다른 줄)가 돌고 있지 않았음
    세션 제목은 Aside가 지어 붙이고 session inspect에도 지시문이 없어 이 작업의 것인지 가릴 수 없다(2026-11-18 확인).
    """
    window = (started - SESSION_MATCH_BEFORE, started + SESSION_MATCH_AFTER)
    if key is not None and _other_exec_overlaps(key, *window):
        return "", "그 시각에 다른 줄의 Aside 작업도 돌고 있었어요"
    try:
        code, stdout, _ = run_files([executable, "session", "list", "--json", *_account(profile)], CONTROL_TIMEOUT)
        sessions = json.loads(stdout).get("sessions") if code == 0 else None
    except (subprocess.SubprocessError, OSError, ValueError, AttributeError):
        sessions = None
    if not isinstance(sessions, list):
        return "", "Aside 세션 목록을 읽지 못했어요"
    found = []
    for item in sessions:
        if not isinstance(item, dict) or item.get("status") != "running":
            continue
        trigger = item.get("trigger") if isinstance(item.get("trigger"), dict) else {}
        created = _when(item.get("createdAt"))
        if trigger.get("source") != "cli" or created is None:
            continue
        if window[0] <= created <= window[1]:
            found.append(str(item.get("id") or "")[:80])
    if len(found) == 1:
        return found[0], ""
    return "", ("실행 중 세션을 찾지 못했어요" if not found else f"그 무렵 시작한 실행 중 세션이 {len(found)}개라 어느 것인지 몰라요")


# Windows CreateProcess 명령줄 한도는 32767자(UTF-16, 끝 NUL 포함). aside exec는 지시문을 명령줄 인자로만 받는다
# (파일·표준 입력 옵션 없음, 2026-11-19 `aside exec --help`). aside.exe가 안에서 다른 프로그램을 다시 띄울 수도 있어 여유를 둔다
COMMAND_LINE_MAX = 30000
PROMPT_BUDGET = COMMAND_LINE_MAX - 1500  # 지시문 몫(실행 파일 경로·옵션·프로필 몫을 뺀 것)
TOO_LONG = "지시문이 너무 길어 Aside를 실행하지 않았어요"


def command_line_length(argv):
    """Windows에 넘어가는 명령줄 길이(UTF-16 단위). subprocess가 Windows에서 쓰는 list2cmdline 그대로라
    따옴표·역슬래시 이스케이프까지 센다. 한글은 1자, 이모지 등은 2자."""
    line = subprocess.list2cmdline([str(arg) for arg in argv])
    return len(line.encode("utf-16-le")) // 2


def run_aside(executable, prompt, timeout, profile="", secrets=()):
    """aside exec 1회. 완료(outcome=completed, 종료 코드 0, JSON)만 ok이며 그 밖은 오류 요약을 돌려준다.

    Aside의 --timeout은 기다리기만 멈추고 세션은 계속 돈다(aside --help). 그래서 완료가 아니면 세션을 멈춘다
    (같은 프로필에서 다음 작업과 겹치거나, 시간 초과 뒤 신청·등록을 마저 누르지 않게). 공용(후기 작업도 씀).
    """
    label, seconds = timeout
    argv = [executable, "exec", "--json", "--timeout", label]
    if profile:
        argv += _account(profile) if ACCOUNT_PROFILE.fullmatch(profile) else ["--profile", profile]
    length = command_line_length([*argv, prompt])
    if length > COMMAND_LINE_MAX:
        # 실행하면 WinError 206으로 실패한다. 세션을 띄우기 전에 분명한 이유로 실패를 보고한다
        log("aside", "", TOO_LONG, length=length, limit=COMMAND_LINE_MAX)
        return {"ok": False, "session": "", "answer": "", "error": f"{TOO_LONG}(명령줄 {length}자, 한도 {COMMAND_LINE_MAX}자)"}
    started = time.time()
    key = _exec_begin(started)
    try:
        returncode, stdout, stderr = run_files(argv + [prompt], seconds + 30)
    except subprocess.TimeoutExpired:
        session_id, why = find_running_session(executable, started, profile, key)
        stopped = stop_session(executable, session_id, profile)
        if stopped:
            tail = " · 세션을 멈췄어요"
        else:
            tail = f" · {NOT_STOPPED}({why or '멈춤 요청 실패'})"
            log("aside", "", NOT_STOPPED, reason=why or "멈춤 요청 실패", session=session_id)
        return {"ok": False, "session": session_id, "answer": "", "stopped": stopped,
                "error": f"Aside 응답 시간 초과({label}+30초){tail}"}
    except OSError as exc:
        return {"ok": False, "session": "", "answer": "", "error": launch_summary(f"Aside 실행 실패: {exc}", secrets)}
    finally:
        _exec_end(key)
    try:
        receipt = json.loads(stdout)
    except ValueError:
        receipt = None
    if not isinstance(receipt, dict):
        return {"ok": False, "session": "", "answer": "", "error": launch_summary(
            f"Aside 응답이 JSON이 아님(exit={returncode}): {stdout[:300]} {stderr or ''}", secrets)[:500]}
    session = receipt.get("session") if isinstance(receipt.get("session"), dict) else {}
    session_id = str(session.get("id") or "")[:80]
    answer = receipt.get("answer") if isinstance(receipt.get("answer"), str) else ""
    outcome = receipt.get("outcome")
    if returncode != 0 or outcome != "completed":
        error = receipt.get("error") or stderr or ""
        stopped = stop_session(executable, session_id, profile)
        return {"ok": False, "session": session_id, "answer": answer, "stopped": stopped, "error": launch_summary(
            f"Aside exit={returncode}, outcome={outcome}: {error}" + (" · 세션을 멈췄어요" if stopped else ""), secrets)[:500]}
    return {"ok": True, "session": session_id, "answer": answer, "error": ""}


def parse_last_json(answer, accept=None):
    """answer 안에서 accept(값)이 참인 마지막 JSON 객체(코드블록 허용). accept가 없으면 아무 객체나. 못 읽으면 None.
    Aside가 중간에 쓴 JSON보다 마지막 JSON 객체가 최종 답이다."""
    text = re.sub(r"```(?:json)?", "", answer or "")
    decoder = json.JSONDecoder()
    found = None
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) and (accept is None or accept(value)):
            found = value
    return found


def parse_answer(answer):
    """answer 안의 JSON 객체(코드블록 허용)를 찾는다. 못 읽으면 None."""
    return parse_last_json(answer)


def clean(value, limit=300):
    """화면 문구에서 URL·이메일·전화번호 같은 개인정보와 토큰을 지운다."""
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    text = re.sub(r"https?://\S+", "[주소]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[이메일]", text)
    text = re.sub(r"\b01[0-9][-\s.]?[0-9]{3,4}[-\s.]?[0-9]{4}\b", "[전화번호]", text)
    text = re.sub(r"\b[a-zA-Z0-9_-]{32,}\b", "[값 제거]", text)
    return " ".join(text.split())[:limit]


class Heartbeat:
    """Aside가 상품을 처리하는 몇 분 동안도 앱에 연결됨으로 보이게 한다."""

    def __init__(self, api, interval=10):
        self.api, self.interval, self.stop = api, interval, threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        try:
            while not self.stop.wait(self.interval):
                try:
                    self.api.post("heartbeat", {"protocol_version": 2})
                except Exception:  # 연결 표시용이라 실패해도 작업은 계속한다.
                    pass
        finally:
            close = getattr(self.api, "close", None)
            if close is not None:
                close()  # 이 스레드의 연결

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=5)


# 지금 스레드가 맡은 줄. trial_agent의 줄 반복이 정하고 emit이 기록에 붙인다
_lane_state = threading.local()  # 지금 스레드가 맡은 줄(로그에 붙인다)
_print_lock = threading.Lock()


def emit(record):
    """로그 한 줄. 두 줄의 스레드가 같이 써도 한 줄 안에서 섞이지 않게 한 번에 쓴다.

    줄마다 시각(time, 이 PC 시각)을 붙인다: 연결 오류·회복이 언제였는지 기록만 보고 알 수 있게.
    쓰지 못해도(디스크 가득·닫힌 출력) 오류를 올리지 않는다. 2026-12-02 서버: C 드라이브가 0바이트인 동안 백엔드도 내려가
    있었고, '앱 연결 오류' 줄을 쓰다 난 오류로 두 줄의 스레드가 모두 죽어 프로세스만 남았다(앱은 '연결 안 됨',
    작업 스케줄러는 '실행 중')."""
    lane = getattr(_lane_state, "lane", "")
    if lane and "lane" not in record:
        record = {**record, "lane": lane}
    if "time" not in record:
        record = {"time": datetime.now().isoformat(timespec="seconds"), **record}
    try:
        line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        with _print_lock:
            sys.stdout.write(line)
            sys.stdout.flush()
    except (OSError, ValueError):
        pass


def log(stage, job_id, message, **extra):
    emit({"stage": stage, "job_id": job_id, "message": message, **extra})

