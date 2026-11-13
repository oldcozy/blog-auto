import io
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()  # 아이폰 HEIC를 열 수 있게 한다


class InvalidImage(ValueError):
    pass


def process_image(data: bytes, dest: Path, max_px: int) -> tuple[int, int]:
    """업로드한 사진을 블로그용 JPEG로 바꿔 저장하고 (가로, 세로)를 돌려준다.

    - 촬영 방향 정보대로 회전을 바로잡는다
    - 긴 변을 max_px 이하로 줄인다
    - 위치(GPS)를 포함한 촬영 정보(EXIF)는 저장하지 않는다
    """
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        raise InvalidImage("이미지 파일을 열 수 없습니다") from exc

    img = ImageOps.exif_transpose(img)

    if img.mode in ("RGBA", "LA", "P"):
        # 투명 배경은 JPEG에서 검게 나오므로 흰 배경에 얹는다
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)

    dest.parent.mkdir(parents=True, exist_ok=True)
    # exif 인자를 넘기지 않으므로 촬영 정보는 기록되지 않는다
    img.save(dest, "JPEG", quality=85, optimize=True)
    return img.size
