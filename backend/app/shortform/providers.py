"""숏폼 그림·음성 제공자 자리(설계 3-7). SHORTFORM_IMAGE_PROVIDER = auto | none | fake | gemini | codex,
SHORTFORM_TTS_PROVIDER = none | fake | gemini.

- none: 돈 드는 호출을 하지 않는다. AI 그림·AI 음성은 만들 수 없고 까닭(off_reason)을 보여 준다.
  사용자가 장면마다 그림을 올리거나(upload) 써봄 글자 카드(card), 목소리는 파일 올리기(12-21 사용자 결정).
- fake: 시험·개발용. 바깥을 부르지 않고 파일만 만든다. 값은 1K 그림·Gemini TTS 가격으로 적어 월 상한 계산을 시험한다.
- gemini: 아직 만들지 않았다(새 유료 키 없이 시작). 고르면 off_reason이 그 까닭을 말한다. 키가 생기면 이슈를 따로 낸다.
- codex(그림만, 이슈 #90): 로그인한 Codex CLI의 그림 만들기(ChatGPT 구독, 추가 비용 0원). 장면마다 빈 임시 폴더에서
  셸 없이(읽기 전용) `codex exec`로 세로 9:16 한 장을 만들게 하고, Codex가 기본 자리($CODEX_HOME/generated_images)에 둔
  그림 하나를 1080×1920으로 맞춰(lanczos) 돌려준 뒤 원본은 지운다. 한 편의 첫 그림을
  기준 그림으로 `-i`에 넣되 색감·빛·질감·사진 톤만 맞춘다(이슈 #105: 장소·소품까지 따라 그려 장면이 다 같아 보였다).
  장소·시점은 장면별 샷 계획(shot·setting, app/ai/shortform.py)이 정하고 지시문 맨 앞에 둔다. ai_usage에는 0원·provider=codex로 적힌다(jobs.charge).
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

from app import turns
from app.ai import shortform_picture as picture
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
TTS_OFF = "AI 음성 제공자가 꺼져 있어요(SHORTFORM_TTS_PROVIDER=none). 뮤즈에게 목소리를 맡겨 주세요."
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


def after_on() -> bool:
    """속이 드러나는 두 번째 그림(이슈 #140)을 만들 수 있는지: 앞 그림을 넣어 고칠 수 있는 제공자(codex, 시험용 fake)일 때만."""
    return image_provider() in ("codex", "fake") and not image_off_reason()


def make_image(prompt: str, *, style: str = "", reference: Path | None = None, shot: str = "",
               setting: str = "", look: str = picture.PHOTO, before: bool = False, same_object: bool = False) -> ImageResult:
    """장면 그림 한 장. 꺼져 있으면 ProviderOff. 그림 안에는 글자·숫자를 넣지 않는다(설계 6-5).

    style은 한 편 공통 화풍(비면 DEFAULT_STYLE), reference는 색감을 맞출 기준 그림(한 편의 첫 AI 그림, codex만 쓴다),
    shot·setting은 장면별 샷 계획(이슈 #105, 예전 대본은 빈 값), look은 그림 느낌(이슈 #140, style이 있으면 style이 먼저),
    before면 속이 드러나는 장면의 앞 그림(닫힌 겉모습), same_object면 reference가 같은 주인공 물건이 나온 그림(이슈 #142)."""
    reason = image_off_reason()
    if reason:
        raise ProviderOff(reason)
    if image_provider() == "codex":
        return codex_image(prompt, style=style, reference=reference, shot=shot, setting=setting, look=look, before=before,
                           same_object=same_object)
    model = get_settings().shortform_image_model or "fake-image"
    return ImageResult(_fake_png(prompt), "png", "fake", model, FAKE_IMAGE_USD)


def make_after(front: Path, reveal: str, look: str = picture.PHOTO) -> ImageResult:
    """앞 그림(front)에서 껍데기만 잘라 속을 보인 두 번째 그림 한 장(이슈 #140). 자리 맞추기는 app/shortform/after.py."""
    reason = image_off_reason()
    if reason or not after_on():
        raise ProviderOff(reason or "이 그림 제공자로는 속 그림을 만들 수 없어요.")
    settings = get_settings()
    if image_provider() == "codex":
        exe = shutil.which(settings.codex_bin)
        if exe is None:
            raise AIError(CODEX_MISSING)
        data = _codex_call(exe, picture.build_after_prompt(reveal, look), front)
        return ImageResult(data, "png", "codex", settings.shortform_image_model or settings.codex_model or "codex", 0.0)
    return ImageResult(_fake_after(front), "png", "fake", settings.shortform_image_model or "fake-image", FAKE_IMAGE_USD)


def _fake_after(front: Path) -> bytes:
    from PIL import Image, ImageDraw

    with Image.open(front) as image:
        image = image.convert("RGB")
    w, h = image.size
    ImageDraw.Draw(image).rectangle((w * 0.3, h * 0.35, w * 0.7, h * 0.65), fill=(250, 180, 40), outline=(30, 30, 30), width=12)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


# ---------- Codex 그림(이슈 #90) ----------

# 기본 화풍: 레퍼런스 채널('신비한 건축사전') 숏폼 느낌(이슈 #90 [메인] 댓글, 12-21). 사용자가 화풍을 적으면 그것을 쓴다.
# 이슈 #105: 시점(예전 "wide/aerial establishing shot")은 빼고 색감·빛·톤만. 시점은 장면별 샷 계획이 정한다
DEFAULT_STYLE = "photorealistic, cinematic color grading, natural light, documentary look, no text"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_MAX_BYTES = 60 * 1024 * 1024
GENERATED_DIR = "generated_images"  # Codex가 그림을 두는 기본 자리($CODEX_HOME/generated_images/<세션>/…)
# 그림 만들기에 쓰는 Codex 설정(PR #92 [메인] 검토): 글쓰기(app/ai/codex.py LOCKED_CONFIG)와 같은 규칙으로 셸을 끈다
# (장면 지시문에는 웹에서 온 글로 쓴 대본이 들어간다). 그림 도구만 켜고, 읽기 전용 샌드박스·빈 임시 폴더·비밀값 없는
# 환경변수(codex_env)로 돌린다. 그림은 Codex가 기본 자리에 둔 것을 받는다(--json 이벤트의 saved_path → 이번에 새로 생긴 파일)
IMAGE_CONFIG = (
    'approval_policy="never"',
    "sandbox_workspace_write.network_access=false",
    "project_doc_max_bytes=0",
    'web_search="disabled"',
    "features.image_generation=true",
    "features.shell_tool=false",
    "features.unified_exec=false",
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


# 실제 모양 지키기(이슈 #94: 첫 편의 라면 면 블록이 실제와 달랐다). 음식·제품은 실제 제품 사진처럼
REALISM_RULE = ("Realism (within the given Style): draw every real object, food, package, tool and place exactly as it "
                "really looks - true shape, "
                "proportions, materials, textures and colors, like an unedited real photograph. No distorted, melted, merged, "
                "duplicated, extra or invented parts and no strange shapes. Food and packaged products look like real product "
                "photography / real food photography with accurate shapes.")
# 3D 그림 느낌(이슈 #140): 실제 모양은 지키되 사진 같으라는 말은 넣지 않는다
REALISM_RULE_3D = ("Accuracy (within the given Style): model every real object, machine, building, food, tool and place with its true "
                   "shape, proportions, materials and colors, simplified only in fine texture. No distorted, melted, merged, "
                   "duplicated, extra or invented parts and no strange shapes.")
# 한국 맥락(이슈 #94 [메인]: 그림이 실제 한국 물건 느낌이 안 났다). 장면이 다른 나라를 말하면 그쪽을 따른다.
# 샷 계획이 없는 예전 숏폼(shot 빈 값)은 이 문구 그대로(#107 검토 4: 다시 그리기에서 한국 맥락이 약해지지 않게)
KOREA_RULE = ("Context: this video is for a Korean audience. Unless the scene clearly says another country, everyday products, "
              "food, packaging, kitchens, homes, shops and streets look the way they really do in South Korea today (Korean "
              "products, Korean homes, Korean convenience stores). If the scene or its Real-world context describes another "
              "country or setting, follow that instead. Never show brand names, logos or trademarks.")
# 이슈 #105: 샷 계획이 있는 장면은 예시 소품(부엌·편의점)을 매 장면에 부르지 않게, 그 장면이 일상 물건·음식·장소를 보여 줄 때만
KOREA_SCENE_RULE = ("Context: this video is for a Korean audience. Only when this scene itself shows everyday products, food, "
                    "packaging, homes, shops or streets, make them look the way they really do in South Korea today. Do not add "
                    "Korean props, kitchens or shops to a scene whose Shot and Setting do not call for them. If the scene or "
                    "its Real-world context describes another country or setting, follow that instead. Never show brand names, "
                    "logos or trademarks.")
# 샷이 정한 시점이 우선(#107 검토 3: 코드가 shot을 바꾼 장면은 장면 글이 다른 시점을 말할 수 있다)
SHOT_RULE = ("Viewpoint: use exactly the camera viewpoint and scale given by Shot. If the Scene text mentions a different "
             "camera angle, follow the Shot.")
# 기준 그림은 색감만(이슈 #105: "same style, same colors"로 붙이자 장소·소품·구도까지 따라 그려 장면이 다 같아 보였다)
REFERENCE_RULE = ("The attached image is a color reference for this video only. Match ONLY its color palette, lighting, "
                  "texture and photographic tone. Do NOT copy its objects, props, background, place, composition or camera "
                  "angle - the place, props, composition and viewpoint come from the Shot, Setting and Scene above.")
# 주인공 물건이 나온 그림을 붙였을 때(이슈 #142): 물건은 똑같이, 시점·구도·장소는 이 장면 것
SAME_OBJECT_RULE = ("The attached image shows the main object of this video. Draw that SAME object: identical shape, proportions, "
                    "colors, materials and arrangement of parts, as if it were the very same item. Also match the image's color "
                    "palette, lighting and rendering style. Do NOT copy its camera angle, distance, composition, background or "
                    "other props - those come from the Shot, Setting and Scene above.")
REFERENCE_RULE_3D = REFERENCE_RULE.replace("texture and photographic tone", "material finish and 3D rendering style")


def build_image_prompt(prompt: str, style: str = "", with_reference: bool = False, shot: str = "",
                       setting: str = "", look: str = picture.PHOTO, before: bool = False, same_object: bool = False) -> str:
    """Codex에 넘길 그림 지시문: 샷·장소(맨 앞) + 장면 지시문 + 화풍 + 고정 문구(세로 9:16, 글자 없음, 사람 규칙,
    실제 모양 그대로·한국 맥락). 화풍은 사용자가 적은 것 → 3D 그림 느낌(look) → 사진 느낌 기본 화풍. 파일 저장은 시키지 않는다(셸이 꺼져 있다. 그림 도구가 기본 자리에 둔 것을 받는다)."""
    from app.ai.shortform import SHOT_OVERRIDE, SHOT_PHRASES, shot_lead

    style = " ".join(str(style or "").split())
    render3d = look == picture.RENDER3D and not style
    if render3d:
        setting = picture.without_photo_words(setting)
    lead = shot_lead(shot, setting, look=picture.RENDER3D if render3d else picture.PHOTO)
    scene = " ".join(str(prompt or "").split())
    if lead and scene.startswith(lead):  # 장면 지시문(visual.prompt)도 샷·장소로 시작한다: 두 번 쓰지 않는다
        scene = scene[len(lead):].strip()
        if scene.startswith(SHOT_OVERRIDE):  # 코드가 바꾼 shot의 문장은 아래 SHOT_RULE이 대신한다
            scene = scene[len(SHOT_OVERRIDE):].strip()
    for repeated in (picture.PEOPLE_RULE, picture.RENDER3D_STYLE if render3d else ""):  # 아래에서 한 번만 말한다
        scene = " ".join(scene.replace(repeated, " ").split()) if repeated else scene
    planned = shot in SHOT_PHRASES
    lines = [lead,
             "Use your built-in image generation tool to create exactly ONE new image.",
             "Format: vertical 9:16 portrait (tall), full-bleed, no borders.",
             f"Scene: {scene}",
             f"Style: {style or (picture.RENDER3D_STYLE if render3d else DEFAULT_STYLE)}"]
    lines = [line for line in lines if line]
    lines.append(picture.FRONT_RULE if before else picture.MOMENT_RULE)
    if planned:
        lines.append(SHOT_RULE)
    if with_reference:
        lines.append(SAME_OBJECT_RULE if same_object else REFERENCE_RULE_3D if render3d else REFERENCE_RULE)
    lines += [
        REALISM_RULE_3D if render3d else REALISM_RULE,
        KOREA_SCENE_RULE if planned else KOREA_RULE,
        "Rules: absolutely no text, letters, numbers, captions, subtitles, signs, logos or watermarks inside the image. "
        "Focus on the subject (building, object, place). " + picture.PEOPLE_RULE,
        "Do not run any commands.",
        "Do not browse the web. When the image is generated, reply with one word: done",
    ]
    return "\n".join(lines)


def _codex_home() -> Path:
    home = os.environ.get("CODEX_HOME")
    return Path(home) if home else Path.home() / ".codex"


def _generated_root() -> Path:
    return _codex_home() / GENERATED_DIR


def _usable_image(path: Path, root: Path) -> bool:
    """받아도 되는 그림 파일: 기본 자리 안, 링크 아님, 그림 확장자, 크기 0보다 크고 상한 이하."""
    try:
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            return False
        if not path.resolve().is_relative_to(root.resolve()):
            return False
        size = path.stat().st_size
    except (OSError, ValueError):
        return False
    return 0 < size <= IMAGE_MAX_BYTES


def generated_images(root: Path | None = None) -> set[Path]:
    """기본 자리의 그림 파일들(호출 전후를 비교해 이번에 새로 생긴 것을 고른다). 링크 폴더는 따라가지 않는다."""
    root = root or _generated_root()
    if not root.is_dir():
        return set()
    return {path for path in root.rglob("*") if _usable_image(path, root)}


def _saved_paths(events: str) -> list[Path]:
    """--json 이벤트(줄마다 JSON)에서 그림 항목의 saved_path(또는 savedPath) 값들을 찾는다."""
    import json

    found: list[Path] = []

    def walk(value) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("saved_path", "savedPath") and isinstance(item, str) and item:
                    found.append(Path(item))
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for line in (events or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                walk(json.loads(line))
            except ValueError:
                continue
    return found


def find_image(events: str, before: set[Path]) -> tuple[Path | None, set[Path]]:
    """이번 호출이 만든 그림 하나와, 이번에 새로 생긴 그림 파일들(받은 뒤 지울 것)을 돌려준다.
    --json 이벤트의 saved_path(기본 자리 안, 이번에 새로 생긴 것)를 먼저 쓰고, 없으면 호출 전 목록에 없던 가장 새 파일."""
    root = _generated_root()
    new = generated_images(root) - before
    for path in reversed(_saved_paths(events)):
        if _usable_image(path, root) and path not in before:
            return path, new | {path}
    if not new:
        return None, new
    return max(new, key=lambda p: p.stat().st_mtime), new


def drop_generated(files: set[Path]) -> None:
    """받은 그림 원본과 빈 하위 폴더를 지운다(기본 자리 안의 것만, 기본 자리 폴더 자체는 둔다)."""
    root = _generated_root().resolve()
    folders = set()
    for path in files:
        try:
            if path.resolve().is_relative_to(root) and not path.is_symlink():
                path.unlink(missing_ok=True)
                folders.add(path.parent)
        except (OSError, ValueError):
            logger.warning("codex generated image not removed", exc_info=True, extra={"stage": "shortform_image"})
    for folder in sorted(folders, key=lambda p: len(p.parts), reverse=True):
        current = folder
        while True:
            try:
                resolved = current.resolve()
                if resolved == root or not resolved.is_relative_to(root):
                    break
                current.rmdir()  # 비어 있지 않으면 OSError로 멈춘다
            except OSError:
                break
            current = current.parent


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


def codex_image(prompt: str, *, style: str = "", reference: Path | None = None, shot: str = "",
                setting: str = "", look: str = picture.PHOTO, before: bool = False, same_object: bool = False) -> ImageResult:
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

    def draw(image: Path | None) -> bytes:
        return _codex_call(exe, build_image_prompt(prompt, style, image is not None, shot, setting, look, before, same_object), image)

    if reference is not None:
        try:
            data = draw(reference)
        except (AIAuthError, AIQuotaError, CodexImageTimeout):
            raise
        except AIError:
            logger.warning("codex image with reference failed, retrying without it", extra={"stage": "shortform_image"})
            data = draw(None)
    else:
        data = draw(None)
    model = settings.shortform_image_model or settings.codex_model or "codex"
    return ImageResult(data, "png", "codex", model, 0.0)


def _run_group(cmd: list[str], prompt: str, cwd: Path, timeout: int) -> tuple[int, str, str]:
    """명령을 새 프로세스 묶음으로 돌린다. 시간이 넘으면 묶음 전체(Codex가 띄운 자식까지)를 끝내고 CodexImageTimeout."""
    import signal

    from app.ai.codex import codex_env

    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", cwd=cwd, env=codex_env(), start_new_session=True)
    except OSError:
        raise AIError(CODEX_NOT_RUN)
    try:
        stdout, stderr = proc.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.communicate()
        raise CodexImageTimeout(CODEX_IMAGE_TIMEOUT.format(seconds=timeout))
    return proc.returncode, stdout or "", stderr or ""


def _lighter(picture: Path, folder: Path) -> Path:
    """붙일 그림을 화소는 그대로 JPEG로 담은 사본(PNG 원본은 한 장에 2~3MB라 노트북의 보내는 줄이 막힌다, 이슈 #193). 못 열거나 더 작아지지 않으면 원본."""
    from PIL import Image

    out = folder / "attached.jpg"
    try:
        with Image.open(picture) as opened:
            opened.convert("RGB").save(out, "JPEG", quality=92)
        return out if out.stat().st_size < picture.stat().st_size else picture
    except (OSError, ValueError, Image.DecompressionBombError):
        return picture


def _codex_call(exe: str, text: str, attached: Path | None) -> bytes:
    """지시문(text)으로 그림 한 장. attached는 -i로 넣을 그림(색감 기준 그림, 또는 고칠 앞 그림)."""
    from app.ai.codex import classify_failure, report_login

    settings = get_settings()
    timeout = settings.shortform_image_timeout_seconds
    with tempfile.TemporaryDirectory(prefix="sf-image-") as tmp:
        cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "--json"]
        if attached is not None:
            attached = _lighter(attached, Path(tmp))
            # -i는 여러 값을 받으므로 바로 뒤에 다른 옵션을 두고 지시문(-: 표준 입력)은 맨 끝에 둔다(app/ai/codex.py와 같은 규칙)
            cmd += ["-i", str(attached.resolve())]
        cmd += ["--color", "never"]
        if settings.codex_model:
            cmd += ["-m", settings.codex_model]
        for setting in IMAGE_CONFIG:
            cmd += ["-c", setting]
        cmd.append("-")
        with turns.CODEX:
            before = generated_images()  # 한 번에 하나만 돌고, 호출 전 목록과 비교해 이번에 생긴 것만 받는다
            turns.send(attached.stat().st_size if attached is not None else 0)
            code, stdout, stderr = _run_group(cmd, text, Path(tmp), timeout)
            found, new = find_image(stdout, before)
        try:
            if code != 0:
                error = classify_failure(code, f"{stdout}\n{stderr}")
                if isinstance(error, AIAuthError):
                    report_login(False, "Codex 로그인이 풀렸어요(숏폼 그림 실패로 확인).")
                    raise error
                if isinstance(error, AIQuotaError):
                    report_login(None)  # 한도는 로그인 풀림이 아니다
                    raise error
                logger.warning("codex image failed (exit %s)", code, extra={"stage": "shortform_image"})
                raise AIError(CODEX_IMAGE_FAILED.format(code=code))
            report_login(True, "Codex 숏폼 그림 성공으로 확인.")
            if found is None:
                raise AIError(CODEX_IMAGE_NO_FILE)
            return to_vertical(found)
        finally:
            drop_generated(new)  # 받은 원본·이번에 생긴 다른 그림과 빈 하위 폴더를 지운다(실패해도)


# ---------- 목소리 ----------

def tts_provider() -> str:
    return get_settings().shortform_tts_provider


def tts_off_reason() -> str:
    name = tts_provider()
    if name == "fake":
        return ""
    if name == "gemini":
        return GEMINI_NOT_READY.format(what="음성", instead="뮤즈에게 목소리를 맡겨 주세요.")
    return TTS_OFF


def paid_on() -> bool:
    """돈이 드는 그림·음성 제공자(gemini·시험용 fake)가 실제로 쓸 수 있는 상태인가. 구독(codex)·꺼짐·준비 안 됨은 False.
    화면의 "이번 달 쓴 돈" 칸을 보일지 정하는 한 곳(월 상한 계산·막기는 budget.py가 따로 한다)."""
    if image_provider() in ("gemini", "fake") and not image_off_reason():
        return True
    return tts_provider() in ("gemini", "fake") and not tts_off_reason()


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
