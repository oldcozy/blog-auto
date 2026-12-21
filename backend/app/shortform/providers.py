"""숏폼 그림·음성 제공자 자리(설계 3-7). SHORTFORM_IMAGE_PROVIDER·SHORTFORM_TTS_PROVIDER = none | fake | gemini.

- none(기본): 돈 드는 호출을 하지 않는다. AI 그림·AI 음성은 만들 수 없고 까닭(off_reason)을 보여 준다.
  1단계는 사용자가 장면마다 그림을 올리거나(upload) 써봄 글자 카드(card), 목소리는 파일 올리기(12-21 사용자 결정).
- fake: 시험·개발용. 바깥을 부르지 않고 파일만 만든다. 값은 1K 그림·Gemini TTS 가격으로 적어 월 상한 계산을 시험한다.
- gemini: 아직 만들지 않았다(새 유료 키 없이 시작). 고르면 off_reason이 그 까닭을 말한다. 키가 생기면 이슈를 따로 낸다.
이 모듈은 세션을 쓰지 않는다(워커가 세션 없이 부른다). 비용 기록·상한은 app/shortform/budget.py.
"""

import hashlib
import io
import wave
from dataclasses import dataclass

from app.config import get_settings

FAKE_IMAGE_USD = 0.0336  # 설계 4-2: Nano Banana 3 1K 한 장
FAKE_TTS_USD_PER_SECOND = 0.0135 / 60  # 설계 4-2: Gemini 3.8 Flash TTS 1분
GEMINI_IMAGE_ESTIMATE_USD = 0.0504  # 2K 한 장(#67 infra 검토: 2K 기본). 예상 값 표시에만 쓴다
CHARS_PER_SECOND = 7.0  # 한국어 해설 읽는 속도(어림). 가짜 음성 길이·예상 값에만 쓴다
FAKE_IMAGE_SIZE = (1080, 1920)

IMAGE_OFF = "AI 그림 제공자가 꺼져 있어요(SHORTFORM_IMAGE_PROVIDER=none). 장면 그림을 올리거나 글자 카드로 바꿔 주세요."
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
    return get_settings().shortform_image_provider


def image_off_reason() -> str:
    """AI 그림을 만들 수 없으면 까닭, 되면 빈 문자열."""
    name = image_provider()
    if name == "fake":
        return ""
    if name == "gemini":
        return GEMINI_NOT_READY.format(what="그림", instead="장면 그림을 올리거나 글자 카드로 바꿔 주세요.")
    return IMAGE_OFF


def image_estimate_usd() -> float:
    """AI 그림 한 장의 예상 값(달러). 꺼져 있으면 0."""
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


def make_image(prompt: str) -> ImageResult:
    """장면 그림 한 장. 꺼져 있으면 ProviderOff. 그림 지시문에는 글자·숫자를 넣지 않는다(설계 6-5, 지시문은 이슈 #3)."""
    reason = image_off_reason()
    if reason:
        raise ProviderOff(reason)
    model = get_settings().shortform_image_model or "fake-image"
    return ImageResult(_fake_png(prompt), "png", "fake", model, FAKE_IMAGE_USD)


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
