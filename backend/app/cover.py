"""사진을 가운데 잘라 배치하고 한글 문구를 얹는 대표 이미지."""

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

SIZE = 900
FONT_PATHS = (
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
)


class CoverError(ValueError):
    """사용자에게 설명할 수 있는 커버 생성 오류."""


class CoverFontError(CoverError):
    pass


def find_font(configured: str = "") -> str:
    candidates = (configured,) if configured else FONT_PATHS
    for candidate in candidates:
        try:
            ImageFont.truetype(candidate, 20)
            return candidate
        except OSError:
            continue
    raise CoverFontError("대표 이미지용 한글 글꼴을 찾을 수 없습니다. COVER_FONT_PATH에 사용 가능한 한글 글꼴 경로를 설정해 주세요.")


def layout(count: int) -> list[tuple[int, int, int, int]]:
    if count == 1:
        return [(0, 0, SIZE, SIZE)]
    if count == 2:
        return [(0, 0, 450, 900), (450, 0, 900, 900)]
    if count == 3:
        return [(0, 0, 900, 450), (0, 450, 450, 900), (450, 450, 900, 900)]
    if count == 4:
        return [(0, 0, 450, 450), (450, 0, 900, 450), (0, 450, 450, 900), (450, 450, 900, 900)]
    raise CoverError("대표 이미지를 만들 사진을 1~4장 선택해 주세요.")


def fit_title(text: str, font_path: str) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """두 줄까지 허용하며 모든 글자가 안전 여백 안에 들어오도록 줄인다."""
    for size in range(88, 0, -1):
        font = ImageFont.truetype(font_path, size)
        if font.getlength(text) <= 780:
            return [text], font
        split = min(range(1, len(text)), key=lambda i: max(font.getlength(text[:i]), font.getlength(text[i:])))
        lines = [text[:split].strip(), text[split:].strip()]
        if max(font.getlength(line) for line in lines) <= 780:
            return lines, font
    raise CoverError("제목이 너무 깁니다. 조금 짧게 적어 주세요.")


def create_cover(paths: list[Path], title: str, subtitle: str = "", font_path: str = "") -> bytes:
    boxes = layout(len(paths))
    font_path = find_font(font_path)
    canvas = Image.new("RGB", (SIZE, SIZE))
    for path, box in zip(paths, boxes):
        try:
            with Image.open(path) as source:
                tile = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"),
                                    (box[2] - box[0], box[3] - box[1]), method=Image.Resampling.LANCZOS)
                canvas.paste(tile, box[:2])
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise CoverError("선택한 사진 파일을 열 수 없습니다. 사진을 확인해 주세요.") from exc

    title = " ".join(title.split())
    subtitle = " ".join(subtitle.split())
    lines, title_font = fit_title(title, font_path)
    subtitle_size = 34
    subtitle_font = ImageFont.truetype(font_path, subtitle_size)
    while subtitle_font.getlength(subtitle) > 780 and subtitle_size > 1:
        subtitle_size -= 1
        subtitle_font = ImageFont.truetype(font_path, subtitle_size)
    title_height = title_font.size + 18
    height = len(lines) * title_height + (subtitle_size + 30 if subtitle else 0)
    top = (SIZE - height) // 2
    overlay = Image.new("RGBA", canvas.size)
    ImageDraw.Draw(overlay).rectangle((0, top - 28, SIZE, top + height + 20), fill=(0, 0, 0, 155))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay)
    draw = ImageDraw.Draw(canvas)
    for index, line in enumerate(lines):
        draw.text((450, top + index * title_height), line, font=title_font, anchor="mt",
                  fill="white", stroke_width=2, stroke_fill=(0, 0, 0, 200))
    if subtitle:
        draw.text((450, top + len(lines) * title_height + 12), subtitle, font=subtitle_font,
                  anchor="mt", fill="white", stroke_width=1, stroke_fill="black")
    output = io.BytesIO()
    canvas.convert("RGB").save(output, "JPEG", quality=92, optimize=True)
    return output.getvalue()
