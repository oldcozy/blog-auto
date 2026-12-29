"""Claude에게 보낼 그림 담기(이슈 #193). 노트북이 내보내는 속도가 1초 1MB쯤이라, 화소는 그대로 두고 WebP로 담아 바이트만 줄인다.

전에 쓰던 JPEG(85)보다 60%쯤 작다(인형 시험 그림 1536×1365: 217KB → 92KB). 화질은 조금 낮다(PSNR 41 → 40dB, JPEG 75쯤. 견줄 그림: docs/tasks/shortform-speed/). Claude Code CLI(2.1.332)는
WebP를 다시 압축하지 않고 그대로 보낸다."""

import io

from PIL import Image

QUALITY = 80
FINE = 88  # 가장자리의 작은 흠을 찾으라고 확대한 그림


def pack(image: Image.Image, quality: int = QUALITY) -> bytes:
    out = io.BytesIO()
    image.convert("RGB").save(out, "WEBP", quality=quality, method=2)  # 기본(4)보다 2배 빠르고 4% 크다
    return out.getvalue()


def media_type(data: bytes) -> str:
    return "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else "image/jpeg"
