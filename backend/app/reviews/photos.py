"""후기 사진 파일 경로. 후기 API(api.py), 연결기 사진 내려받기(agent_api.py), 첨삭 워커(app/worker.py)가 함께 쓴다.

블로그 사진의 `images.display_path`와 같은 규칙이지만 그 함수를 쓰지 못한다: `display_path`는 찾은 얼굴 수 칸
(`faces_found`)을 읽고 쓰는데 후기 사진 표(`product_review_photos`)에는 그 칸이 없다(가린 파일이 이미 있으면
AttributeError). 칸을 만들면(DB 변경, 메인 몫) 이 파일을 지우고 `display_path`로 합칠 수 있다.
"""

from pathlib import Path

from app import images
from app.config import get_settings


def upload_root() -> Path:
    return Path(get_settings().upload_dir)


def photo_path(photo, root: Path | None = None) -> Path:
    """보여 주거나 쓸 후기 사진 파일. 얼굴 가리기가 켜져 있으면 가린 파일(없으면 이때 만든다, 원본이 새지 않게).

    가린 파일을 만들지 못하면 `images.FaceBlurError`.
    """
    root = root or upload_root()
    if not photo.blur_faces:
        return root / photo.filename
    dest = root / images.blur_relative(photo.filename)
    if not dest.is_file():
        images.make_blurred(root / photo.filename, dest)
    return dest
