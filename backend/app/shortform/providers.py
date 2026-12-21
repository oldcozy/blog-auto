"""숏폼 그림·음성 제공자 자리(설계 3-7). SHORTFORM_IMAGE_PROVIDER = auto | none | fake | gemini | codex,
SHORTFORM_TTS_PROVIDER = none | fake | gemini.

- none: 돈 드는 호출을 하지 않는다. AI 그림·AI 음성은 만들 수 없고 까닭(off_reason)을 보여 준다.
  사용자가 장면마다 그림을 올리거나(upload) 써봄 글자 카드(card), 목소리는 파일 올리기(12-21 사용자 결정).
- fake: 시험·개발용. 바깥을 부르지 않고 파일만 만든다. 값은 1K 그림·Gemini TTS 가격으로 적어 월 상한 계산을 시험한다.
- gemini: 아직 만들지 않았다(새 유료 키 없이 시작). 고르면 off_reason이 그 까닭을 말한다. 키가 생기면 이슈를 따로 낸다.
- codex(그림만, 이슈 #90): 로그인한 Codex CLI의 그림 만들기(ChatGPT 구독, 추가 비용 0원). 장면마다 빈 임시 폴더에서
  `codex exec`로 세로 9:16 한 장을 만들게 하고, 남긴 그림 하나를 1080×1920으로 맞춰(lanczos) 돌려준다. 한 편의 첫 그림을
  기준 그림으로 `-i`에 넣어 화풍·색감을 맞춘다. ai_usage에는 0원·provider=codex로 적힌다(jobs.charge).
- auto(그림 기본값): AI_PROVIDER=codex이고 Codex CLI가 있으면 codex, 아니면 none처럼 꺼짐(까닭을 보여 준다).
  Codex 로그인이 풀린 것으로 기록돼 있으면(service_logins) 그 까닭을 보여 주고 만들지 않는다.
- 0원 제공자(codex)는 승인 ② 뒤 그림이 없는 장면(올릴 차례인 upload·upload_video 장면)도 AI 그림으로 채운다(auto_fill).
  돈이 드는 제공자(gemini)·시험용(fake)은 대본이 gen_image로 적은 장면만 만든다.
이 모듈은 호출에 세션을 받지 않는다(워커가 세션 없이 부른다). Codex 로그인 상태만 짧은 세션으로 읽는다.
비용 기록·상한은 app/shortform/budget.py.
"""

import hashlib
import io
import logging
import os
import shutil
import subprocess
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from app.ai.base import AIAuthError, AIError, AIQuotaError
from app.config import get_settings

logger = logging.getLogger("worker")

FAKE_IMAGE_USD = 0.0336  # 설계 4-2: Nano Banana 3 1K 한 장
FAKE_TTS_USD_PER_SECOND = 0.0135 / 60  # 설계 4-2: Gemini 3.8 Flash TTS 1분
GEMINI_IMAGE_ESTIMATE_USD = 0.0504  # 2K 한 장(#67 infra 검토: 2K 기본). 예상 값 표시에만 쓴다
CHARS_PER_SECOND = 7.0  # 한국어 해설 읽는 속도(어림). 가짜 음성 길이·예상 값에만 쓴다
FAKE_IMAGE_SIZE = (1080, 1920)

IMAGE_OFF = "AI 그림 제공자가 꺼져 있어요(SHORTFORM_IMAGE_PROVIDER=none). 장면 그림을 올리거나 글자 카드로 바꿔 주세요."
INSTEAD = "장면 그림을 올리거나 글자 카드로 바꿔 주세요."
CODEX_NOT_SET = "AI 그림을 만들 Codex가 설정돼 있지 않아요(AI_PROVIDER가 codex가 아님). " + INSTEAD
CODEX_MISSING = "서버에 Codex CLI가 없어 AI 그림을 만들 수 없어요. " + INSTEAD
CODEX_LOGIN_LOST = ("Codex 로그인이 풀려 AI 그림을 만들 수 없어요. 관리자가 블로그 화면의 [Codex 다시 로그인]으로 다시 로그인한 뒤 "
                    "[다시 그리기]를 눌러 주세요. 또는 " + INSTEAD)
TTS_OFF = "AI 음성 제공자가 꺼져 있어요(SHORTFORM_TTS_PROVIDER=none). 목소리 파일을 올려 주세요."
GEMINI_NOT_READY = "Gemini {what}은(는) 아직 만들지 않았어요(새 유료 키 없이 시작, 12-21 결정). {instead}"


class ProviderOff(Exception):
    """제공자가 꺼져 있거나 아직 없음(사람이 읽는 말)."""


@dataclass(frozen=True)
class ImageResult:
    data: bytes
    ext: str  # 파일 확장자(점 없이)
    provider: str
    model: str
    cost_usd: float
    unit: str = "image"
    quantity: float = 1.0


@dataclass(frozen=True)
class VoiceResult:
    data: bytes
    ext: str
    seconds: float
    provider: str
    model: str
    cost_usd: float
    unit: str = "audio_second"

    @property
    def quantity(self) -> float:
        return self.seconds


# ---------- 그림 ----------

def image_provider() -> str:
    """실제로 쓸 그림 제공자(auto를 풀어서): none | fake | gemini | codex."""
    settings = get_settings()
    name = settings.shortform_image_provider
    if name != "auto":
        return name
    if settings.ai_provider == "codex" and shutil.which(settings.codex_bin):
        return "codex"
    return "none"


def _codex_login_lost() -> bool:
    """앱 전체 Codex 로그인 상태(service_logins)가 '풀림'인지. 읽지 못하면 풀리지 않은 것으로 본다(호출이 알려 준다)."""
    from app import logins
    from app.db import SessionLocal

    try:
        with SessionLocal() as session:
            return logins.is_lost(session, None, logins.CODEX)
    except Exception:
        logger.warning("codex login state not readable", exc_info=True, extra={"stage": "shortform_image"})
        return False


def image_off_reason() -> str:
    """AI 그림을 만들 수 없으면 까닭, 되면 빈 문자열."""
    settings = get_settings()
    name = image_provider()
    if name == "fake":
        return ""
    if name == "gemini":
        return GEMINI_NOT_READY.format(what="그림", instead=INSTEAD)
    if name == "codex":
        if shutil.which(settings.codex_bin) is None:
            return CODEX_MISSING
        return CODEX_LOGIN_LOST if _codex_login_lost() else ""
    if settings.shortform_image_provider == "auto":  # auto인데 Codex를 쓸 수 없음
        return CODEX_NOT_SET if settings.ai_provider != "codex" else CODEX_MISSING
    return IMAGE_OFF


def auto_fill() -> bool:
    """승인 ② 뒤 그림이 없는 장면(올릴 차례인 장면)도 AI 그림으로 채울지. 0원 제공자(codex)가 쓸 수 있을 때만."""
    return image_provider() == "codex" and not image_off_reason()


def image_estimate_usd() -> float:
    """AI 그림 한 장의 예상 값(달러). 꺼져 있거나 구독(codex)이면 0."""
    name = image_provider()
    if name == "fake":
        return FAKE_IMAGE_USD
    if name == "gemini":
        return GEMINI_IMAGE_ESTIMATE_USD
    return 0.0


def _fake_png(prompt: str) -> bytes:
    from PIL import Image

    digest = hashlib.sha256(prompt.encode()).digest()
    image = Image.new("RGB", FAKE_IMAGE_SIZE, (digest[0], digest[1], digest[2]))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def make_image(prompt: str, *, style: str = "", reference: Path | None = None) -> ImageResult:
    """장면 그림 한 장. 꺼져 있으면 ProviderOff. 그림 안에는 글자·숫자를 넣지 않는다(설계 6-5).

    style은 한 편 공통 화풍(비면 DEFAULT_STYLE), reference는 화풍을 맞출 기준 그림(한 편의 첫 AI 그림, codex만 쓴다)."""
    reason = image_off_reason()
    if reason:
        raise ProviderOff(reason)
    if image_provider() == "codex":
        return codex_image(prompt, style=style, reference=reference)
    model = get_settings().shortform_image_model or "fake-image"
    return ImageResult(_fake_png(prompt), "png", "fake", model, FAKE_IMAGE_USD)


# ---------- Codex 그림(이슈 #90) ----------

# 기본 화풍: 레퍼런스 채널('신비한 건축사전') 숏폼 느낌(이슈 #90 [메인] 댓글, 12-21). 사용자가 화풍을 적으면 그것을 쓴다
DEFAULT_STYLE = "photorealistic, cinematic wide/aerial establishing shot, natural light, documentary look, no text"
IMAGE_FILE = "scene.png"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_MAX_BYTES = 60 * 1024 * 1024
# 그림 만들기에 쓰는 Codex 설정. 글쓰기(app/ai/codex.py LOCKED_CONFIG)와 달리 그림 도구를 켜고, 만든 그림을 작업 폴더로
# 옮기는 셸은 둔다(Codex는 그림을 $CODEX_HOME/generated_images/에 두고 셸로 복사한다). 대신 빈 임시 폴더 + workspace-write
# 샌드박스(그 폴더에만 쓰기) + 네트워크 끔 + 비밀값 없는 환경변수(codex_env)로 돌린다. 웹 검색·앱·플러그인 등은 끈다
IMAGE_CONFIG = (
    'approval_policy="never"',
    "sandbox_workspace_write.network_access=false",
    "project_doc_max_bytes=0",
    'web_search="disabled"',
    "features.image_generation=true",
    "features.apps=false",
    "features.plugins=false",
    "features.hooks=false",
    "features.multi_agent=false",
    "features.goals=false",
    "features.memories=false",
    "features.skill_search=false",
    "features.tool_suggest=false",
    "features.browser_use=false",
    "features.computer_use=false",
    "features.collaboration_modes=false",
    "features.remote_control=false",
)
CODEX_IMAGE_FAILED = "Codex가 그림을 만들다 멈췄어요(코드 {code}). [다시 그리기]로 다시 해 주세요."
CODEX_IMAGE_TIMEOUT = "Codex 그림이 {seconds}초 안에 끝나지 않았어요. [다시 그리기]로 다시 해 주세요."
CODEX_IMAGE_NO_FILE = "Codex가 그림 파일을 남기지 않았어요. [다시 그리기]로 다시 해 주세요."
CODEX_IMAGE_BAD_FILE = "Codex가 만든 그림 파일을 열 수 없어요. [다시 그리기]로 다시 해 주세요."
CODEX_NOT_RUN = "Codex CLI를 실행하지 못했어요. 서버의 Codex 설치를 확인해 주세요."


class CodexImageTimeout(AIError):
    """Codex 그림이 시간 안에 끝나지 않음(기준 그림 없이 다시 하지 않는다)."""


def build_image_prompt(prompt: str, style: str = "", with_reference: bool = False) -> str:
    """Codex에 넘길 그림 지시문: 장면 지시문 + 화풍 + 고정 문구(세로 9:16, 글자 없음, 얼굴보다 대상)."""
    lines = [
        "Use your built-in image generation tool to create exactly ONE new image, then save it as "
        f"`{IMAGE_FILE}` in the current working directory. Do not create any other files.",
        "Format: vertical 9:16 portrait (tall), full-bleed, no borders.",
        f"Scene: {' '.join(str(prompt or '').split())}",
        f"Style: {' '.join(str(style or '').split()) or DEFAULT_STYLE}",
    ]
    if with_reference:
        lines.append("The attached image is the reference picture of this video. Keep the same art style, the same "
                     "color palette and the same lighting (same style, same colors), but draw the new scene above; do not "
                     "copy its composition.")
    lines += [
        "Rules: absolutely no text, letters, numbers, captions, subtitles, signs, logos or watermarks inside the image. "
        "Focus on the subject (building, object, place) rather than close-ups of people's faces, and do not depict "
        "real, identifiable people.",
        "Do not browse the web. When the file is saved, reply with one word: done",
    ]
    return "\n".join(lines)


def _codex_home() -> Path:
    home = os.environ.get("CODEX_HOME")
    return Path(home) if home else Path.home() / ".codex"


def _image_files(folder: Path, since: float = 0.0) -> list[Path]:
    """폴더(아래 포함)의 그림 파일. 링크는 따라가지 않는다(바깥 파일을 가리키게 만들 수 있어서)."""
    if not folder.is_dir():
        return []
    found = []
    for path in folder.rglob("*"):
        try:
            if path.is_symlink() or not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            stat = path.stat()
        except OSError:
            continue
        if stat.st_mtime >= since and 0 < stat.st_size <= IMAGE_MAX_BYTES:
            found.append(path)
    return sorted(found, key=lambda p: p.stat().st_mtime)


def find_image(work: Path, started: float) -> Path | None:
    """Codex가 남긴 그림 하나: 작업 폴더의 scene.png → 작업 폴더의 가장 새 그림 → 이번에 $CODEX_HOME/generated_images에
    새로 생긴 가장 새 그림(셸로 옮기지 못했을 때)."""
    named = work / IMAGE_FILE
    if named.is_file() and not named.is_symlink():
        return named
    in_work = _image_files(work)
    if in_work:
        return in_work[-1]
    generated = _image_files(_codex_home() / "generated_images", since=started - 1)
    return generated[-1] if generated else None


def to_vertical(path: Path) -> bytes:
    """그림을 1080×1920(9:16)로: 비율이 다르면 가운데를 잘라 맞추고 lanczos로 키운다. 촬영 정보 없이 PNG로."""
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image)
            fitted = ImageOps.fit(image.convert("RGB"), FAKE_IMAGE_SIZE, method=Image.Resampling.LANCZOS)
    except Exception:
        raise AIError(CODEX_IMAGE_BAD_FILE)
    out = io.BytesIO()
    fitted.save(out, "PNG")
    return out.getvalue()


def codex_image(prompt: str, *, style: str = "", reference: Path | None = None) -> ImageResult:
    """로그인한 Codex CLI로 장면 그림 한 장(ChatGPT 구독, 0원). 오류 문구에는 Codex 출력 원문·비밀값을 넣지 않는다.
    로그인 풀림은 AIAuthError, 한도는 AIQuotaError(워커가 대기열을 쉬고 다시 한다), 그 밖은 AIError.
    기준 그림을 넣은 호출이 그 밖의 오류(코드·파일 없음·못 여는 파일)로 실패하면 기준 그림 없이 고정 문구만으로 한 번 더 한다
    (이슈 #90 ② "안 되면 고정 문구만"). 시간 초과는 다시 하지 않는다(두 배로 기다리게 되므로)."""
    settings = get_settings()
    exe = shutil.which(settings.codex_bin)
    if exe is None:
        raise AIError(CODEX_MISSING)
    if reference is not None and not reference.is_file():
        reference = None
    if reference is not None:
        try:
            data = _codex_image_once(exe, prompt, style, reference)
        except (AIAuthError, AIQuotaError, CodexImageTimeout):
            raise
        except AIError:
            logger.warning("codex image with reference failed, retrying without it", extra={"stage": "shortform_image"})
            data = _codex_image_once(exe, prompt, style, None)
    else:
        data = _codex_image_once(exe, prompt, style, None)
    model = settings.shortform_image_model or settings.codex_model or "codex"
    return ImageResult(data, "png", "codex", model, 0.0)


def _codex_image_once(exe: str, prompt: str, style: str, reference: Path | None) -> bytes:
    from app.ai.codex import classify_failure, codex_env, report_login

    settings = get_settings()
    timeout = settings.shortform_image_timeout_seconds
    with tempfile.TemporaryDirectory(prefix="sf-image-") as tmp:
        work = Path(tmp)
        cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "workspace-write"]
        if reference is not None:
            # -i는 여러 값을 받으므로 바로 뒤에 다른 옵션을 두고 지시문(-: 표준 입력)은 맨 끝에 둔다(app/ai/codex.py와 같은 규칙)
            cmd += ["-i", str(reference.resolve())]
        cmd += ["--color", "never"]
        if settings.codex_model:
            cmd += ["-m", settings.codex_model]
        for setting in IMAGE_CONFIG:
            cmd += ["-c", setting]
        cmd.append("-")
        started = time.time()
        try:
            proc = subprocess.run(cmd, input=build_image_prompt(prompt, style, reference is not None), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=work, env=codex_env())
        except subprocess.TimeoutExpired:
            raise CodexImageTimeout(CODEX_IMAGE_TIMEOUT.format(seconds=timeout))
        except OSError:
            raise AIError(CODEX_NOT_RUN)
        if proc.returncode != 0:
            error = classify_failure(proc.returncode, f"{proc.stdout or ''}\n{proc.stderr or ''}")
            if isinstance(error, AIAuthError):
                report_login(False, "Codex 로그인이 풀렸어요(숏폼 그림 실패로 확인).")
                raise error
            if isinstance(error, AIQuotaError):
                report_login(None)  # 한도는 로그인 풀림이 아니다
                raise error
            logger.warning("codex image failed (exit %s)", proc.returncode, extra={"stage": "shortform_image"})
            raise AIError(CODEX_IMAGE_FAILED.format(code=proc.returncode))
        report_login(True, "Codex 숏폼 그림 성공으로 확인.")
        found = find_image(work, started)
        if found is None:
            raise AIError(CODEX_IMAGE_NO_FILE)
        return to_vertical(found)


# ---------- 목소리 ----------

def tts_provider() -> str:
    return get_settings().shortform_tts_provider


def tts_off_reason() -> str:
    name = tts_provider()
    if name == "fake":
        return ""
    if name == "gemini":
        return GEMINI_NOT_READY.format(what="음성", instead="목소리 파일을 올려 주세요.")
    return TTS_OFF


def speech_seconds(text: str) -> float:
    return max(1.0, round(len(text.replace(" ", "")) / CHARS_PER_SECOND, 1))


def tts_estimate_usd(text: str) -> float:
    if tts_provider() == "fake":
        return round(speech_seconds(text) * FAKE_TTS_USD_PER_SECOND, 6)
    return 0.0


def _silent_wav(seconds: float, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * int(seconds * rate))
    return out.getvalue()


def make_voice(text: str) -> VoiceResult:
    """대본 전체를 읽은 소리 파일 하나. 꺼져 있으면 ProviderOff. 기본 제공 목소리만(목소리 복제는 하지 않는다)."""
    reason = tts_off_reason()
    if reason:
        raise ProviderOff(reason)
    seconds = speech_seconds(text)
    model = get_settings().shortform_tts_model or "fake-tts"
    return VoiceResult(_silent_wav(seconds), "wav", seconds, "fake", model, round(seconds * FAKE_TTS_USD_PER_SECOND, 6))
