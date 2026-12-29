"""Codex CLI를 비대화형으로 실행해 초안을 받는다.

ChatGPT 계정으로 로그인한 Codex CLI가 설치되어 있어야 한다 (`codex login`).
사용량은 그 계정의 Codex 한도에서 차감된다.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import turns
from app.ai.base import (
    AIAuthError,
    AIError,
    AIQuotaError,
    CollectionDraft,
    CollectionRequest,
    Draft,
    Memo,
    Revision,
    build_collection_prompt,
    build_prompt,
    build_revise_prompt,
    finish_collection,
)
from app.ai.proofread import FIELDS as PROOF_FIELDS
from app.ai.proofread import KINDS as PROOF_KINDS
from app.ai.proofread import ProofreadRequest, Suggestion, build_proofread_prompt, finish_proofread
from app.ai.reviews import ReviewDraft, ReviewRequest, build_review_prompt, finish_review
from app.config import get_settings
from app.store_lookup import FindRequest, build_find_prompt, finish_find

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "body": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "photo_captions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "body", "tags", "photo_captions"],
    "additionalProperties": False,
}


def _strict(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


# 모음 카드 문구와 캡션. 글자 수 제한은 지시문으로 걸고, 넘으면 finish_collection이 자른다.
COLLECTION_SCHEMA = _strict({
    "cards": _strict({
        "cover": _strict({"kicker": {"type": "string"}, "title": {"type": "string"}, "subtitle": {"type": "string"}}),
        "items": {
            "type": "array",
            "items": _strict({"post_id": {"type": "integer"}, "line": {"type": "string"}, "menu": {"type": "string"}}),
        },
        "outro": _strict({"line": {"type": "string"}, "show": {"type": "boolean"}}),
    }),
    "caption": {"type": "string"},
    "hashtags": {"type": "array", "items": {"type": "string"}},
})


# 상품 후기 첨삭 결과
REVIEW_SCHEMA = _strict({"text": {"type": "string"}, "title": {"type": "string"}})

# 블로그 초안 맞춤법·표현 검토 결과
PROOFREAD_SCHEMA = _strict({
    "suggestions": {
        "type": "array",
        "items": _strict({
            "field": {"type": "string", "enum": list(PROOF_FIELDS)},
            "kind": {"type": "string", "enum": list(PROOF_KINDS)},
            "original": {"type": "string"},
            "suggestion": {"type": "string"},
            "reason": {"type": "string"},
        }),
    },
})

# 가게 정보 AI 찾기 결과(출처 없는 값은 finish_find가 버린다)
_FOUND = {"value": {"type": "string"}, "source": {"type": "string"}, "date": {"type": "string"}}
STORE_FIND_SCHEMA = _strict({
    "address": _strict(_FOUND),
    "phone": _strict(_FOUND),
    "map": _strict(_FOUND),
    "hours": _strict(_FOUND),
    "parking": _strict(_FOUND),
    "transit": _strict(_FOUND),
    "menus": {
        "type": "array",
        "items": _strict({"name": {"type": "string"}, "price": {"type": "string"}, "source": {"type": "string"}, "date": {"type": "string"}}),
    },
})


# Codex에 넘기는 환경변수 허용 목록. 워커의 비밀값(DB 비밀번호, 세션 비밀, 네이버 키 등)은 넘기지 않는다.
CODEX_ENV_KEYS = ("PATH", "HOME", "CODEX_HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR",
                  "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
# 쉘·명령 실행 도구를 끈다(웹 페이지 속 숨은 지시로 비밀값이 나가는 것을 막는다)
# my-gpt `app/brain/safety.py`와 같은 목록. 샌드박스는 `-s read-only`로 따로 주므로 sandbox_mode는 겹치지 않게 뺐고,
# 사진을 `-i`로 넣으므로 features.view_image는 끄지 않는다(2026-12-14, 이슈 #46).
LOCKED_CONFIG = (
    'approval_policy="never"',
    "sandbox_workspace_write.network_access=false",
    "project_doc_max_bytes=0",
    "features.shell_tool=false",
    "features.unified_exec=false",
    "features.apps=false",
    "features.plugins=false",
    "features.hooks=false",
    "features.multi_agent=false",
    "features.sleep_tool=false",
    "features.image_generation=false",
    "features.goals=false",
    "features.memories=false",
    "features.skill_search=false",
    "features.tool_suggest=false",
    "features.browser_use=false",
    "features.computer_use=false",
    "features.collaboration_modes=false",
    "features.remote_control=false",
)


def codex_env() -> dict:
    return {key: os.environ[key] for key in CODEX_ENV_KEYS if key in os.environ}


class CodexProvider:
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft:
        return _to_draft(self._run(build_prompt(memo, len(photos), style_samples), photos, OUTPUT_SCHEMA))

    def revise(self, memo: Memo, photos: list[Path], style_samples: list[str], request: Revision) -> Draft:
        # 부분 수정은 사진을 다시 볼 필요가 적어 첨부하지 않는다(사용량 절약)
        attached = photos if request.whole else []
        prompt = build_revise_prompt(memo, len(photos), style_samples, request, len(attached) > 0)
        return _to_draft(self._run(prompt, attached, OUTPUT_SCHEMA))

    def collect(self, request: CollectionRequest) -> CollectionDraft:
        # 사진은 보내지 않는다(글자만, 사용량 절약)
        return finish_collection(self._run(build_collection_prompt(request), [], COLLECTION_SCHEMA), request)

    def polish_review(self, request: ReviewRequest, photos: list[Path]) -> ReviewDraft:
        # 사진을 함께 보내 문단 순서를 사진과 맞추게 한다(내용은 초안의 사실만)
        data = self._run(build_review_prompt(request), photos, REVIEW_SCHEMA)
        return finish_review(ReviewDraft(text=str(data.get("text") or ""), title=str(data.get("title") or "")), request)

    def proofread(self, request: ProofreadRequest) -> list[Suggestion]:
        # 글자만 본다(사진은 보내지 않음, 사용량 절약)
        data = self._run(build_proofread_prompt(request), [], PROOFREAD_SCHEMA)
        return finish_proofread(data.get("suggestions") or [], request)

    def find_store(self, request: FindRequest) -> dict:
        # 이 호출에만 웹 검색을 켠다(`-c web_search="live"`, Codex 0.177.4 exec이 받는 것을 확인). 사진은 보내지 않는다
        if not get_settings().store_web_search:
            raise AIError("가게 정보 AI 찾기가 꺼져 있어요(STORE_WEB_SEARCH=0).")
        data = self._run(build_find_prompt(request), [], STORE_FIND_SCHEMA, web_search=get_settings().store_web_search)
        return finish_find(data)

    def _run(self, prompt: str, photos: list[Path], schema: dict = OUTPUT_SCHEMA, web_search: bool = False,
             timeout: int | None = None) -> dict:
        settings = get_settings()
        timeout = timeout or settings.codex_timeout_seconds  # 숏폼 조사(웹 검색 여러 번)는 더 길게 준다
        exe = shutil.which(settings.codex_bin)
        if exe is None:
            raise AIError("Codex CLI를 찾을 수 없습니다. 설치와 로그인(codex login)을 확인하세요.")

        with tempfile.TemporaryDirectory() as tmp:
            schema_path = Path(tmp) / "schema.json"
            out_path = Path(tmp) / "out.json"
            schema_path.write_text(json.dumps(schema), encoding="utf-8")

            # 읽기 전용 샌드박스 + 빈 임시 폴더에서 실행해 Codex가 파일을 건드리지 못하게 한다.
            cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "--color", "never"]
            if settings.codex_model:
                cmd += ["-m", settings.codex_model]
            for setting in LOCKED_CONFIG:
                cmd += ["-c", setting]
            cmd += ["-c", f'web_search="{"live" if web_search else "disabled"}"']
            for photo in photos:
                cmd += ["-i", str(photo.resolve())]
            # -i 는 여러 값을 받으므로 반드시 다른 옵션을 사이에 두고 지시문(-: 표준 입력)을 마지막에 둔다.
            cmd += ["--output-schema", str(schema_path), "-o", str(out_path), "-"]

            try:
                with turns.CODEX:
                    turns.send(sum(photo.stat().st_size for photo in photos if photo.is_file()))
                    proc = subprocess.run(
                        cmd,
                        input=prompt,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=timeout,
                        cwd=tmp,
                        env=codex_env(),
                    )
            except subprocess.TimeoutExpired:
                raise AIError(f"Codex가 {timeout}초 안에 끝나지 않았어요. 다시 시도해 주세요.")

            if proc.returncode != 0:
                error = classify_failure(proc.returncode, f"{proc.stdout or ''}\n{proc.stderr or ''}")
                if isinstance(error, AIAuthError):
                    report_login(False, "Codex 로그인이 풀렸어요(글쓰기 실패로 확인).")
                elif isinstance(error, AIQuotaError):
                    report_login(None)  # 한도는 로그인 풀림이 아니다(확인 시각만)
                raise error
            report_login(True, "Codex 글쓰기 성공으로 확인.")

            try:
                data = json.loads(out_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise AIError(f"Codex가 보낸 결과를 읽지 못했어요. 다시 시도해 주세요. (원문: {exc})")
            if not isinstance(data, dict):
                raise AIError("Codex가 보낸 결과를 읽지 못했어요. 다시 시도해 주세요.")
            return data


logger = logging.getLogger("worker")


def report_login(ok: bool | None, detail: str = "") -> None:
    """Codex 로그인 상태를 앱 전체 상태(service_logins, docs/tasks/login-state.md)에 남긴다.

    풀림으로 바뀌면 logins가 메일을 보낸다(B2). 기록이 실패해도 글쓰기는 계속한다.
    """
    from app import logins
    from app.db import SessionLocal

    try:
        with SessionLocal() as session:
            logins.report(session, None, logins.CODEX, ok, detail)
            session.commit()
    except Exception:
        logger.exception("codex login state report failed", extra={"stage": "login"})


def _to_draft(data: dict) -> Draft:
    try:
        return Draft(
            title=str(data["title"]).strip(),
            body=str(data["body"]).strip(),
            tags=[str(tag).strip().lstrip("#") for tag in data["tags"] if str(tag).strip()],
            captions=[str(caption).strip() for caption in data["photo_captions"]],
        )
    except (KeyError, TypeError) as exc:
        raise AIError(f"Codex가 보낸 결과를 읽지 못했어요. 다시 시도해 주세요. (원문: {exc})")


# Codex CLI 오류 문구. 정확한 문구는 버전마다 달라 넓게 잡는다.
# 출력 앞부분에는 지시문(메모)이 되풀이될 수 있어 끝부분만 보고, 메모에 섞일 만한 숫자 하나(401 등)만으로는 판단하지 않는다.
_AUTH_PATTERNS = re.compile(
    r"not logged in|(?:log ?in|sign in) again|please (?:log ?in|sign in)|codex login|unauthori[sz]ed|status:? ?401|\b401\b.{0,20}unauthori"
    r"|refresh token|token (?:is )?expired|could not be refreshed|invalid[_ ]grant|authentication (?:failed|required)",
    re.IGNORECASE,
)
_QUOTA_PATTERNS = re.compile(
    r"usage limit|rate.?limit|quota|too many requests|status:? ?429|\b429\b.{0,20}too many|hit your .{0,20}limit"
    r"|limit (?:reached|exceeded)",
    re.IGNORECASE,
)
AUTH_MESSAGE = (
    "Codex 로그인이 풀렸어요. 관리자가 블로그 화면의 [Codex 다시 로그인]으로 휴대폰에서 다시 로그인해 주세요"
    "(또는 서버에서 `docker compose exec worker codex login --device-auth`). "
    "로그인하면 기다리던 글을 자동으로 이어서 써요."
)
QUOTA_MESSAGE = "Codex 사용 한도에 걸렸어요. 잠시 뒤 자동으로 다시 시도해요."
QUOTA_UNTIL_MESSAGE = "Codex 사용 한도에 걸렸어요. {when}에 풀려서 그때 자동으로 이어서 써요."

# 한도가 풀리는 시각 읽기(BACKLOG B3). Codex CLI 문구: "... Try again at 3:45 PM." / "Try again at Nov 20th, 2026 3:45 PM."
# 예전 문구 "try again in 2 days 3 hours". 화면에는 한국 시각으로 보인다(사용자가 한국에 있음).
KST = timezone(timedelta(hours=9), "KST")
RETRY_AT_MAX = timedelta(days=8)  # 이보다 먼 시각은 잘못 읽은 것으로 본다
_RETRY_IN = re.compile(
    r"try again in\s+((?:\d+(?:\.\d+)?\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b[\s,]*(?:and\s+)?)+)",
    re.IGNORECASE,
)
_RETRY_IN_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(d|h|m|s)", re.IGNORECASE)
_RETRY_AT = re.compile(r"try again at\s+(.+?)(?:\.\s|\.?\s*$|\n)", re.IGNORECASE | re.MULTILINE)
_AT_FORMATS = ("%b %d %Y %I:%M %p", "%B %d %Y %I:%M %p", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")
_AT_FORMATS_NO_YEAR = ("%b %d %I:%M %p", "%B %d %I:%M %p")


def parse_retry_at(output: str, now: datetime | None = None) -> datetime | None:
    """Codex 한도 오류 출력에서 다시 쓸 수 있는 시각을 읽는다. 못 읽으면 None.

    Codex는 자기 컨테이너의 현지 시각으로 쓴다(서버 TZ). 시간대가 없는 시각은 그 현지 시각으로 본다.
    """
    now = now or datetime.now().astimezone()
    found = None
    match = _RETRY_IN.search(output)
    if match:
        seconds = 0.0
        for amount, unit in _RETRY_IN_PART.findall(match.group(1)):
            seconds += float(amount) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit.lower()]
        found = now + timedelta(seconds=seconds) if seconds else None
    else:
        match = _RETRY_AT.search(output)
        if match:
            found = _parse_at(match.group(1), now)
    if found is None or found <= now or found - now > RETRY_AT_MAX:
        return None
    return found


def _parse_at(text: str, now: datetime) -> datetime | None:
    text = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", text.replace(",", " "))
    text = " ".join(text.split())
    for fmt in _AT_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=now.tzinfo)
        except ValueError:
            pass
    for fmt in _AT_FORMATS_NO_YEAR:
        try:
            return datetime.strptime(f"{now.year} {text}", f"%Y {fmt}").replace(tzinfo=now.tzinfo)
        except ValueError:
            pass
    try:
        clock = datetime.strptime(text, "%I:%M %p").time()
    except ValueError:
        try:
            return datetime.fromisoformat(text).astimezone(now.tzinfo)
        except ValueError:
            return None
    found = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
    return found if found > now else found + timedelta(days=1)


def kst_label(when: datetime) -> str:
    """'11월 20일 오후 3:45'(한국 시각)."""
    local = when.astimezone(KST)
    noon = "오전" if local.hour < 12 else "오후"
    hour = local.hour % 12 or 12
    return f"{local.month}월 {local.day}일 {noon} {hour}:{local.minute:02d}"


def classify_failure(returncode: int, output: str, now: datetime | None = None) -> AIError:
    """Codex가 0이 아닌 코드로 끝났을 때 출력 끝부분을 보고 오류 종류를 고른다."""
    tail = output.strip()[-3000:]
    if _AUTH_PATTERNS.search(tail):
        return AIAuthError(AUTH_MESSAGE)
    if _QUOTA_PATTERNS.search(tail):
        retry_at = parse_retry_at(tail, now)
        if retry_at is None:
            return AIQuotaError(QUOTA_MESSAGE)
        return AIQuotaError(QUOTA_UNTIL_MESSAGE.format(when=kst_label(retry_at)), retry_at=retry_at)
    excerpt = " ".join(tail[-300:].split())
    return AIError(f"Codex가 글을 쓰다가 오류로 멈췄어요(코드 {returncode}). 다시 시도해 주세요. (원문: {excerpt})")
