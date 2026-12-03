"""계정별 배경 음악 파일(docs/tasks/clips.md '음악'). 앱에 음악을 넣어 두지 않고 사용자가 올린 파일만 쓴다.

mp3·m4a·wav만 받는다(확장자와 파일 앞부분 모양을 같이 본다). 개수·크기 상한은 설정(CLIP_MUSIC_MAX_FILES, CLIP_MUSIC_MAX_MB).
파일은 업로드 폴더 clip_music/<계정 id>/<임의 이름>.<확장자>.
"""

import uuid
from pathlib import Path

MUSIC_DIR = "clip_music"
EXTENSIONS = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav"}
CHUNK = 1024 * 1024


class MusicError(ValueError):
    """올린 음악을 받을 수 없음. status는 HTTP 상태 코드, 메시지는 화면에 그대로 보인다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def extension(name: str) -> str:
    ext = Path(name or "").suffix.lower()
    if ext not in EXTENSIONS:
        raise MusicError("음악은 mp3, m4a, wav 파일만 올릴 수 있어요.", 415)
    return ext


def looks_like(ext: str, head: bytes) -> bool:
    """파일 앞부분이 그 형식처럼 생겼는지(이름만 바꾼 다른 파일을 막는다)."""
    if ext == ".mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    if ext == ".m4a":
        return head[4:8] == b"ftyp"
    return head[:4] == b"RIFF" and head[8:12] == b"WAVE"


def save(stream, original_name: str, owner_id: int, root: Path, max_bytes: int) -> tuple[str, int]:
    """올린 파일을 상한 안에서 저장하고 (업로드 폴더 기준 경로, 크기)를 돌려준다. 넘거나 모양이 틀리면 MusicError(파일을 남기지 않음)."""
    ext = extension(original_name)
    relative = f"{MUSIC_DIR}/{owner_id}/{uuid.uuid4().hex}{ext}"
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    head = b""
    try:
        with open(target, "wb") as out:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                size += len(chunk)
                if size > max_bytes:
                    raise MusicError(f"음악 파일은 {max_bytes // (1024 * 1024)}MB까지 올릴 수 있어요.", 413)
                out.write(chunk)
        if size == 0:
            raise MusicError("빈 파일이에요.")
        if not looks_like(ext, head):
            raise MusicError("음악 파일이 아니거나 이름과 형식이 달라요. mp3, m4a, wav 파일을 올려 주세요.", 415)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return relative, size
