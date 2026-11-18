import io
import math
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
        if img.format == "JPEG":
            # 큰 JPEG는 원래 크기로 다 풀지 않고 1/2·1/4·1/8로 줄여서 푼다(48MP 한 장에 메모리 수백 MB를 쓰지 않게).
            # 긴 변 max_px의 두 배 이상은 남겨 화질은 그대로다. 촬영 정보(회전 방향)는 그대로 남아 아래에서 쓴다.
            # draft는 가로·세로 각각 나눈 몫 중 작은 쪽으로 줄이므로 사진 비율에 맞춘 크기를 넘긴다.
            ratio = max_px * 2 / max(img.size)
            if ratio < 1:
                img.draft("RGB", (math.ceil(img.width * ratio), math.ceil(img.height * ratio)))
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
