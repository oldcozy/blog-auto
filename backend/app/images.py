import io
import math
import threading
from pathlib import Path

from PIL import Image, ImageOps
from PIL.JpegImagePlugin import jpeg_factory
from PIL.PngImagePlugin import PngImageFile
from PIL.WebPImagePlugin import WebPImageFile
from pillow_heif import open_heif, register_heif_opener
from pillow_heif.as_plugin import HeifImageFile

register_heif_opener()  # 아이폰 HEIC를 열 수 있게 한다


class InvalidImage(ValueError):
    pass


class ImageTooLarge(InvalidImage):
    """풀면 메모리가 모자라는 큰 사진. 메시지는 화면에 그대로 보여 준다."""


# 사진 한 장을 풀 때 쓰는 메모리의 한도. 서버 백엔드 한도 1GB에서 앱이 쓰는 몫을 뺀 값이다(2026-12-31 재서 정함, #246).
DECODE_BUDGET = 700 * 1024 * 1024
# 풀어서 바꾸는 동안 화소 하나에 드는 바이트(재어 본 값). WebP는 푸는 쪽이 같은 그림을 여러 벌 들고 있다.
BYTES_PER_PIXEL = {"JPEG": 8, "MPO": 8, "PNG": 8, "HEIF": 8, "WEBP": 16}
BYTES_PER_PIXEL_OTHER = 12  # 투명 배경(흰 바탕에 얹느라 한 벌 더)과 그 밖의 형식
# 이보다 큰 HEIC는 띠로 나눠 줄인다. 통째로 옮기면 1억 화소에서 860MB가 든다
HEIF_STRIP_OVER = 60_000_000
HEIF_DECODE_BYTES_PER_PIXEL = 5  # libheif가 푼 것
HEIF_STRIP_ROWS = 256  # 줄인 뒤 기준 띠 높이

# 큰 사진 두 장을 한꺼번에 풀지 않는다(올리기 요청은 여러 스레드에서 겹쳐 돈다)
_DECODE_LOCK = threading.Lock()


def _open(data: bytes) -> Image.Image:
    """픽셀을 풀지 않고 연다. 흔한 형식은 Pillow의 화소 수 제한(약 1억 8천만)을 거치지 않고 여기서 크기를 본다.

    그 제한을 그대로 두면 2억 화소 휴대폰 JPEG가 막힌다. 다른 곳의 Image.open에는 제한이 그대로 있다.
    """
    fp = io.BytesIO(data)
    if data.startswith(b"\xff\xd8\xff"):
        return jpeg_factory(fp)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PngImageFile(fp)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return WebPImageFile(fp)
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1", b"hevc", b"hevx"):
        return HeifImageFile(fp)
    return Image.open(fp)


def _too_large(width: int, height: int, fmt: str | None) -> ImageTooLarge:
    how = "크기를 줄여서" if fmt in ("JPEG", "MPO") else "크기를 줄이거나 JPEG로 바꿔서"
    return ImageTooLarge(f"사진이 너무 커요(가로 {width:,} × 세로 {height:,}). {how} 다시 올려 주세요")


def _strip_factor(img: Image.Image, max_px: int) -> int:
    """큰 HEIC를 띠로 나눠 몇 분의 1로 줄일지. 1이면 나누지 않는다."""
    if img.format != "HEIF" or img.mode != "RGB" or img.width * img.height <= HEIF_STRIP_OVER:
        return 1
    side = max(img.size)
    return max(1, min(side // max_px, max(2, side // (max_px * 2))))


def _check_memory(img: Image.Image, original: tuple[int, int], strip: int) -> None:
    """픽셀을 풀기 전에, 감당할 수 있는 크기인지 본다. img.size는 실제로 풀 크기다."""
    pixels = img.width * img.height
    if strip > 1:
        need = pixels * HEIF_DECODE_BYTES_PER_PIXEL + pixels * 4 // (strip * strip)
    else:
        alpha = img.mode in ("RGBA", "LA", "P", "PA")
        per_pixel = BYTES_PER_PIXEL.get(img.format, BYTES_PER_PIXEL_OTHER)
        need = pixels * (max(per_pixel, BYTES_PER_PIXEL_OTHER) if alpha else per_pixel)
    if img.info.get("progressive"):
        # 점진 JPEG는 줄여서 풀어도 원래 크기의 계수를 전부 들고 있어야 한다(성분마다 화소당 2바이트)
        layers = getattr(img, "layer", None) or []
        top_h = max((layer[1] for layer in layers), default=1)
        top_v = max((layer[2] for layer in layers), default=1)
        samples = sum(layer[1] * layer[2] for layer in layers) / (top_h * top_v) if layers else 3
        need += int(original[0] * original[1] * samples * 2)
    if need > DECODE_BUDGET:
        raise _too_large(*original, img.format)


def _load_heif_in_strips(data: bytes, factor: int) -> Image.Image:
    """libheif가 푼 것을 띠로 잘라 줄여 옮긴다. 원래 크기의 Pillow 그림을 따로 만들지 않는다."""
    heif = open_heif(io.BytesIO(data), convert_hdr_to_8bit=True)
    width, height = heif.size
    pixels = memoryview(heif.data)
    stride = heif.stride
    out = Image.new("RGB", (math.ceil(width / factor), math.ceil(height / factor)))
    step = factor * HEIF_STRIP_ROWS
    for top in range(0, height, step):
        rows = min(step, height - top)
        strip = Image.frombuffer("RGB", (width, rows), pixels[top * stride:(top + rows) * stride], "raw", "RGB", stride, 1)
        out.paste(strip.reduce(factor), (0, top // factor))
    return out


def process_image(data: bytes, dest: Path, max_px: int) -> tuple[int, int]:
    """업로드한 사진을 블로그용 JPEG로 바꿔 저장하고 (가로, 세로)를 돌려준다.

    - 촬영 방향 정보대로 회전을 바로잡는다
    - 긴 변을 max_px 이하로 줄인다
    - 위치(GPS)를 포함한 촬영 정보(EXIF)는 저장하지 않는다
    - 풀면 메모리가 모자라는 크기는 풀기 전에 ImageTooLarge로 거절한다
    """
    with _DECODE_LOCK:
        return _process_image(data, dest, max_px)


def _process_image(data: bytes, dest: Path, max_px: int) -> tuple[int, int]:
    try:
        img = _open(data)
        original = img.size
        if img.format in ("JPEG", "MPO"):
            # 큰 JPEG는 원래 크기로 다 풀지 않고 1/2·1/4·1/8로 줄여서 푼다(48MP 한 장에 메모리 수백 MB를 쓰지 않게).
            # 긴 변 max_px의 두 배 이상은 남겨 화질은 그대로다. 촬영 정보(회전 방향)는 그대로 남아 아래에서 쓴다.
            # draft는 가로·세로 각각 나눈 몫 중 작은 쪽으로 줄이므로 사진 비율에 맞춘 크기를 넘긴다.
            ratio = max_px * 2 / max(img.size)
            if ratio < 1:
                img.draft("RGB", (math.ceil(img.width * ratio), math.ceil(img.height * ratio)))
        strip = _strip_factor(img, max_px)
        _check_memory(img, original, strip)
        if strip > 1:
            img = _load_heif_in_strips(data, strip)
        else:
            img.load()
    except ImageTooLarge:
        raise
    except Image.DecompressionBombError as exc:  # 위에서 따로 열지 않는 형식(GIF·BMP·TIFF 등)
        raise ImageTooLarge("사진이 너무 커요. 크기를 줄이거나 JPEG로 바꿔서 다시 올려 주세요") from exc
    except Exception as exc:
        raise InvalidImage("이미지 파일을 열 수 없습니다") from exc

    ImageOps.exif_transpose(img, in_place=True)  # 돌릴 것이 없으면 그림을 한 벌 더 만들지 않는다

    if img.mode in ("RGBA", "LA", "P"):
        # 투명 배경은 JPEG에서 검게 나오므로 흰 배경에 얹는다
        rgba = img if img.mode == "RGBA" else img.convert("RGBA")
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


# ---- 얼굴 모자이크 (docs/tasks/post-options.md 3번) ----
#
# 원본 파일은 그대로 두고 "<이름>.blur.jpg"를 따로 만든다. photo.blur_faces가 켜져 있으면
# 앱의 모든 곳(사진 URL, 사진 저장, AI에게 보내는 사진, 대표 이미지, 카드뉴스)이 display_path()를 쓴다.

DETECT_MAX_PX = 960  # 얼굴 찾기는 이 크기로 줄여서 하고 좌표를 되돌린다
YUNET_SCORE = 0.6
HAAR_FILE = "haarcascade_frontalface_default.xml"
# 얼굴 상자를 넓히는 비율(이마·턱까지 가리도록 위아래를 더 넓힌다)
PAD_X = 0.08
PAD_TOP = 0.25
PAD_BOTTOM = 0.15
MIN_BLOCK_PX = 6


class FaceBlurError(RuntimeError):
    pass


def blur_relative(filename: str) -> str:
    """원본 상대 경로("12/3.jpg")에 대응하는 모자이크 파일 상대 경로("12/3.blur.jpg")."""
    stem, dot, _ext = filename.rpartition(".")
    return f"{stem}.blur.jpg" if dot else f"{filename}.blur.jpg"


def _upload_root(upload_root: Path | None) -> Path:
    if upload_root is not None:
        return Path(upload_root)
    from app.config import get_settings

    return Path(get_settings().upload_dir)


def _face_model_path() -> Path:
    from app.config import get_settings

    return Path(get_settings().face_model_path)


def _detect_yunet(cv2, bgr, model: Path) -> list[tuple[int, int, int, int]]:
    height, width = bgr.shape[:2]
    detector = cv2.FaceDetectorYN.create(str(model), "", (width, height), YUNET_SCORE, 0.3, 5000)
    detector.setInputSize((width, height))
    _ok, faces = detector.detect(bgr)
    if faces is None:
        return []
    return [(int(f[0]), int(f[1]), int(f[2]), int(f[3])) for f in faces]


def _detect_haar(cv2, bgr) -> list[tuple[int, int, int, int]]:
    cascade = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / HAAR_FILE))
    if cascade.empty():
        raise FaceBlurError("얼굴 찾기 모델을 불러오지 못했습니다")
    gray = cv2.equalizeHist(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
    min_side = max(24, min(gray.shape[:2]) // 30)
    found = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(min_side, min_side))
    return [tuple(int(v) for v in box) for box in found]


def detect_faces(img: Image.Image) -> list[tuple[int, int, int, int]]:
    """사진에서 얼굴 상자 (x, y, 폭, 높이) 목록을 원본 좌표로 돌려준다.

    YuNet 모델 파일(FACE_MODEL_PATH)이 있으면 그것을, 없으면 OpenCV에 들어 있는 Haar cascade를 쓴다.
    """
    try:
        import cv2
        import numpy as np
    except ImportError as exc:  # pragma: no cover - requirements에 들어 있다
        raise FaceBlurError("얼굴 찾기 도구(OpenCV)가 설치되어 있지 않습니다") from exc

    rgb = img.convert("RGB")
    scale = min(1.0, DETECT_MAX_PX / max(rgb.size))
    small = rgb if scale >= 1.0 else rgb.resize(
        (max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale))), Image.Resampling.BILINEAR
    )
    bgr = np.ascontiguousarray(np.asarray(small)[:, :, ::-1])
    model = _face_model_path()
    if model.is_file():
        boxes = _detect_yunet(cv2, bgr, model)
    else:
        boxes = _detect_haar(cv2, bgr)
    result = []
    for x, y, w, h in boxes:
        if w <= 0 or h <= 0:
            continue
        result.append((round(x / scale), round(y / scale), round(w / scale), round(h / scale)))
    return result


def pixelate_faces(img: Image.Image, boxes: list[tuple[int, int, int, int]]) -> Image.Image:
    """얼굴 상자(조금 넓혀서)만 픽셀화한 새 이미지. 블록 크기는 얼굴 폭의 약 1/10(최소 6px)."""
    out = img.convert("RGB").copy()
    width, height = out.size
    for x, y, w, h in boxes:
        left = max(0, int(x - w * PAD_X))
        right = min(width, int(x + w + w * PAD_X))
        top = max(0, int(y - h * PAD_TOP))
        bottom = min(height, int(y + h + h * PAD_BOTTOM))
        if right - left < 2 or bottom - top < 2:
            continue
        block = max(MIN_BLOCK_PX, w // 10)
        region = out.crop((left, top, right, bottom))
        small = region.resize(
            (max(1, (right - left) // block), max(1, (bottom - top) // block)), Image.Resampling.BOX
        )
        out.paste(small.resize(region.size, Image.Resampling.NEAREST), (left, top))
    return out


def make_blurred(src: Path, dest: Path) -> int:
    """src의 얼굴만 모자이크한 JPEG를 dest에 저장하고 찾은 얼굴 수를 돌려준다.

    얼굴을 못 찾으면 원본을 그대로 복사한다(0을 돌려준다).
    """
    try:
        with Image.open(src) as opened:
            img = opened.convert("RGB")
        boxes = detect_faces(img)
        dest.parent.mkdir(parents=True, exist_ok=True)
        temporary = dest.with_name(dest.name + ".tmp")
        if boxes:
            pixelate_faces(img, boxes).save(temporary, "JPEG", quality=85, optimize=True)
        else:
            temporary.write_bytes(src.read_bytes())
        temporary.replace(dest)  # 읽는 도중 반쯤 쓴 파일이 보이지 않게
        return len(boxes)
    except FaceBlurError:
        raise
    except Exception as exc:
        raise FaceBlurError("얼굴 모자이크를 만들지 못했습니다") from exc


def ensure_blurred(photo, upload_root: Path | None = None) -> Path:
    """모자이크 파일이 없으면 만들고(photo.faces_found를 채운다) 경로를 돌려준다. 있으면 재사용한다.

    photo의 변경(faces_found)은 부르는 쪽이 커밋한다.
    """
    root = _upload_root(upload_root)
    dest = root / blur_relative(photo.filename)
    if not dest.is_file() or photo.faces_found is None:
        photo.faces_found = make_blurred(root / photo.filename, dest)
    return dest


def display_path(photo, upload_root: Path | None = None) -> Path:
    """앱 어디서든 이 사진을 보여 주거나 쓸 때의 파일 경로.

    blur_faces가 꺼져 있으면 원본, 켜져 있으면 모자이크 파일(없으면 이때 만든다. 원본이 새어 나가지 않게).
    """
    root = _upload_root(upload_root)
    if getattr(photo, "blur_faces", False):
        return ensure_blurred(photo, root)
    return root / photo.filename
