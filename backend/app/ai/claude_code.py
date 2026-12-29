"""Claude Code CLI를 비대화형으로 실행해 글자만 받는다(클립 대본 등, docs/tasks/clips.md).

회사 Claude Team 계정의 장기 토큰(`claude setup-token`)을 환경변수 CLAUDE_CODE_OAUTH_TOKEN으로 넘긴다.
사용량은 그 계정의 Claude Code 한도에서 차감된다. 도구·MCP·설정 파일·세션 기록 없이 글만 주고받는다:
  - 빈 임시 폴더를 작업 폴더이자 HOME으로 쓴다(사용자·프로젝트 설정, CLAUDE.md, 기억을 읽지 않음)
  - --tools ""(도구 없음), --strict-mcp-config(MCP 없음), --disable-slash-commands, --no-session-persistence
  - 자동 업데이트와 필수 아닌 통신(원격 측정·오류 보고)을 끈다
`--bare`는 OAuth 토큰을 읽지 않아 쓰지 않는다(2.1.332 --help 기준).

다른 기능도 쓸 수 있게 일반 함수(run_text)로 둔다. 실패는 ClaudeError(AIError) 계열이고, 메시지는 화면에 그대로 보인다.
Codex의 AIAuthError·AIQuotaError와 달리 워커 대기열 전체를 쉬게 하지 않는다(블로그 초안은 Codex라 막을 이유가 없음).
"""

import functools
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile

from app import turns
from app.ai.base import AIError
from app.config import get_settings

logger = logging.getLogger("worker")

LOGIN_MESSAGE = (
    "서버의 Claude 로그인이 필요해요. 관리자가 Claude Team 계정 PC에서 `claude setup-token`으로 만든 토큰을 "
    "서버 .env의 CLAUDE_CODE_OAUTH_TOKEN에 넣고 다시 시작해 주세요."
)
LIMIT_MESSAGE = "Claude 사용 한도에 걸렸어요. 한도가 풀린 뒤(보통 몇 시간 뒤) 다시 눌러 주세요."
SYSTEM_PROMPT = "당신은 한국어로 짧은 글을 쓰는 도우미입니다. 요청한 형식 그대로만 답하고 다른 말은 덧붙이지 않습니다."

# 자식 프로세스에 넘길 환경변수. 토큰 말고 서버의 다른 비밀값(.env 전체)은 넘기지 않는다
_PASS_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
_QUIET_ENV = {
    "DISABLE_AUTOUPDATER": "1",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "DISABLE_BUG_COMMAND": "1",
    "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",
}


class ClaudeError(AIError):
    """Claude 호출 실패. 메시지는 화면에 그대로 보인다(토큰·비밀값은 넣지 않는다)."""


class ClaudeLoginError(ClaudeError):
    """토큰이 없거나 풀림."""


class ClaudeLimitError(ClaudeError):
    """사용 한도 초과·요청 제한."""


_AUTH_PATTERNS = re.compile(
    r"not logged in|please run /login|/login|invalid api key|invalid bearer|oauth token|token (?:has )?expired|"
    r"authentication[_ ](?:error|failed|required)|unauthori[sz]ed|\b401\b|credit balance|permission_error|\b403\b",
    re.IGNORECASE,
)
_LIMIT_PATTERNS = re.compile(
    r"usage limit|rate.?limit|limit reached|limit exceeded|quota|too many requests|\b429\b|overloaded|\b529\b",
    re.IGNORECASE,
)


def _env(token: str, home: str) -> dict:
    env = {key: os.environ[key] for key in _PASS_ENV if key in os.environ}
    env.update(_QUIET_ENV)
    env["HOME"] = home
    env["CLAUDE_CONFIG_DIR"] = os.path.join(home, ".claude")
    env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


def command(exe: str, model: str, system_prompt: str | None = None) -> list[str]:
    """실행할 명령(지시문은 표준 입력으로 넘긴다). 테스트가 옵션을 확인한다.

    system_prompt를 주지 않으면 기본 SYSTEM_PROMPT(짧은 글 쓰는 도우미)를 쓴다.
    """
    cmd = [
        exe, "-p",
        "--output-format", "json",
        "--tools", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--system-prompt", (system_prompt or SYSTEM_PROMPT),
    ]
    if model:
        cmd += ["--model", model]
    return cmd


def classify(output: str, returncode: int, token: str) -> ClaudeError:
    """실패 출력으로 오류 종류를 고른다. 원문에 토큰이 섞여 있으면 가린다."""
    tail = _hide(output.strip()[-3000:], token)
    if _AUTH_PATTERNS.search(tail):
        return ClaudeLoginError(LOGIN_MESSAGE)
    if _LIMIT_PATTERNS.search(tail):
        return ClaudeLimitError(LIMIT_MESSAGE)
    excerpt = " ".join(tail[-300:].split())
    return ClaudeError(f"Claude가 답을 쓰다가 오류로 멈췄어요(코드 {returncode}). 다시 눌러 주세요. (원문: {excerpt})")


def _hide(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "[토큰]")
    return re.sub(r"sk-ant-[A-Za-z0-9_\-]{8,}", "[토큰]", text)


on_refused = None  # 숏폼이 겹쳐 묻는 동안(app/shortform/side.py) 한도·로그인 거절을 들을 것


def telling(call):
    """한도·로그인 거절을 on_refused에도 알린다: 덤으로 묻는 곳(검수·주석·소리)은 오류를 삼키고 가므로 부른 자리에서 알린다."""
    @functools.wraps(call)
    def told(*args, **kwargs):
        try:
            return call(*args, **kwargs)
        except (ClaudeLoginError, ClaudeLimitError):
            if on_refused is not None:
                on_refused()
            raise
    return told


@telling
def run_text(
    prompt: str, *, model: str | None = None, timeout: int | None = None, system_prompt: str | None = None,
) -> str:
    """지시문 하나를 보내고 Claude의 답(글자)만 돌려준다. 실패하면 ClaudeError 계열.

    system_prompt: 이 호출만의 시스템 지시문(없으면 기본 SYSTEM_PROMPT).
    """
    settings = get_settings()
    token = settings.claude_code_oauth_token.strip()
    if not token:
        raise ClaudeLoginError(LOGIN_MESSAGE)
    exe = shutil.which(settings.claude_bin)
    if exe is None:
        raise ClaudeError("서버에 Claude Code가 설치되어 있지 않아요. 서버 이미지를 새로 만들어야 해요.")
    model = settings.clip_claude_model if model is None else model
    timeout = timeout or settings.clip_claude_timeout_seconds

    with turns.claude(), tempfile.TemporaryDirectory(prefix="claude-") as tmp:
        try:
            proc = subprocess.run(
                command(exe, model, system_prompt),
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                cwd=tmp,
                env=_env(token, tmp),
            )
        except subprocess.TimeoutExpired:
            raise ClaudeError(f"Claude가 {timeout}초 안에 답하지 않았어요. 다시 눌러 주세요.")
        except OSError as exc:
            raise ClaudeError(f"Claude Code를 실행하지 못했어요. (원문: {exc})")

    output = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    data = _result(proc.stdout or "")
    if proc.returncode != 0 or data is None or data.get("is_error"):
        message = str((data or {}).get("result") or "") + "\n" + output
        raise classify(message, proc.returncode, token)
    text = data.get("result")
    if not isinstance(text, str) or not text.strip():
        raise ClaudeError("Claude가 빈 답을 보냈어요. 다시 눌러 주세요.")
    return text


def _result(stdout: str) -> dict | None:
    """--output-format json의 결과 한 개({"type": "result", "result": ..., "is_error": ...})."""
    stdout = stdout.strip()
    if not stdout:
        return None
    try:
        data = json.loads(stdout)
    except ValueError:
        # 혹시 줄마다 하나씩 오면 마지막 result를 쓴다
        data = None
        for line in stdout.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("type") == "result":
                data = item
    if isinstance(data, list):
        data = next((item for item in reversed(data) if isinstance(item, dict) and item.get("type") == "result"), None)
    return data if isinstance(data, dict) else None
