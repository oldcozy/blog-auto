"""장면 그림의 작은 미리보기(이슈 #152): 그림·목소리 탭이 원본 PNG(한 장 2MB 남짓)를 장면마다 받아 느린 올리기 회선이 막혔다.
처음 부를 때 원본 옆에 `<원본 이름>.small.jpg`로 만들고, 원본을 지울 때 같이 지운다. DB 칸은 없다. 다른 숏폼 모듈을 부르지 않는다."""

import logging
import uuid
import zlib
from pathlib import Path

from PIL import Image, ImageOps

logger = logging.getLogger("app.shortform.thumbs")

SUFFIX = ".small.jpg"
WIDTH = 360
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
CACHE = "private, max-age=31536000, immutable"  # 파일이 바뀌면 주소(v)도 바뀐다


def version(asset_id: int, relative: str) -> str:
    """파일 주소의 v: 그림 번호 + 파일 이름 표식. 같은 줄에서 다시 그려도 주소가 달라진다."""
    return f"{asset_id}-{zlib.crc32(str(relative).encode()):08x}"


def of(path: Path) -> Path:
    return path.with_name(path.name + SUFFIX)


def small(path: Path) -> Path | None:
    """원본 그림의 미리보기 파일. 그림이 아니거나 만들지 못하면 None(원본을 보낸다)."""
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        return None
    target = of(path)
    part = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        if target.is_file() and target.stat().st_mtime >= path.stat().st_mtime:
            return target
        with Image.open(path) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail((WIDTH, WIDTH * 4))
        image.save(part, "JPEG", quality=80)
        part.replace(target)
        return target
    except (OSError, ValueError, Image.DecompressionBombError):
        logger.warning("shortform thumbnail not made: %s", path.name, exc_info=True)
        part.unlink(missing_ok=True)
        return None


def remove(path: Path) -> None:
    """원본 옆의 미리보기를 지운다(없으면 그냥 지나간다)."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        of(path).unlink(missing_ok=True)
