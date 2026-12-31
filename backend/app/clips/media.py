"""클립에 직접 올린 소재(5단계, docs/tasks/clips.md '직접 찍은 영상'): 휴대폰 영상과 세로 원본 사진.

- 받기: 파일 하나 MEDIA_MAX_MB(95MB) 이하, 한 요청에 하나(Cloudflare 요청당 100MB 한도). 클립마다 MEDIA_MAX_FILES개까지.
  확장자와 파일 앞부분 모양을 같이 본다(이름만 바꾼 다른 파일을 막는다)
- 사진: 올리자마자 images.process_image로 바꾼다(회전 보정, HEIC → JPEG, 촬영 정보·위치 지움). 바로 장면에 쓸 수 있다
- 영상: 원본을 source에 두고 워커가 convert()로 바꾼다: 앞 60초까지, 1080 폭, H.264(yuv420p) 30fps + AAC 48kHz 스테레오,
  HDR(PQ·HLG)은 SDR(BT.709)로 톤 매핑, 위치 등 메타데이터·챕터·데이터 트랙은 지운다. 끝나면(실패해도) 원본을 지우고 썸네일을 만든다
- 파일은 업로드 폴더 clips/<클립 id>/media/ 아래(클립을 지우면 폴더째 지워진다)
- 영상 속 얼굴은 가리지 않는다(화면에 안내). 사진 소재도 그대로 쓴다
"""

import json
import logging
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps

from app import images
from app.config import get_settings

logger = logging.getLogger("worker")

MEDIA_DIR = "media"  # clips/<id>/media/
MEDIA_MAX_MB = 95
MEDIA_MAX_FILES = 15  # 클립 하나에 올릴 수 있는 소재 수(변환한 60초 영상 하나가 30~60MB)
PHOTO_MAX_MB = 40  # 사진은 메모리에 읽어 바꾸므로 따로 낮게
MAX_SECONDS = 60.0  # 영상은 앞 60초까지만 바꾼다
NOTE_MAX = 300
WIDTH = 1080  # 바꾼 영상 폭
FPS = 30
PHOTO_MAX_PX = 2560  # 세로 원본 사진(9:16 화면을 꽉 채우는 데 충분한 크기)
THUMB_PX = 360
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}
HDR_TRANSFERS = {"smpte2084": "smpte2084", "arib-std-b67": "arib-std-b67"}  # PQ(HDR10·돌비 비전), HLG(아이폰 기본)
CHUNK = 1024 * 1024
STATUS_LABELS = {"queued": "변환 대기", "converting": "변환 중", "ready": "준비됨", "failed": "실패"}


class MediaError(ValueError):
    """올린 소재를 받을 수 없음. status는 HTTP 상태 코드, 메시지는 화면에 그대로 보인다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class ConvertError(RuntimeError):
    """영상을 바꾸지 못함. 메시지는 화면에 그대로 보인다."""


def media_dir(clip_id: int) -> str:
    """업로드 폴더 기준 소재 폴더."""
    return f"clips/{clip_id}/{MEDIA_DIR}"


def kind_of(name: str) -> str:
    """파일 이름으로 video | photo. 모르는 확장자는 415."""
    ext = Path(name or "").suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in PHOTO_EXTENSIONS:
        return "photo"
    raise MediaError("영상(mp4, mov)이나 사진(jpg, png, heic, webp)만 올릴 수 있어요.", 415)


def looks_like_video(head: bytes) -> bool:
    """MP4·MOV(ISO 미디어) 파일 앞부분인지. 아이폰 mov는 ftyp, 예전 QuickTime은 wide·free·mdat·moov로 시작하기도 한다."""
    return len(head) >= 8 and head[4:8] in (b"ftyp", b"wide", b"free", b"mdat", b"moov", b"skip")


def save_video(stream, original_name: str, clip_id: int, root: Path, max_bytes: int) -> tuple[str, int]:
    """올린 영상을 원본 그대로 저장하고 (업로드 폴더 기준 경로, 크기). 넘거나 모양이 틀리면 MediaError(파일을 남기지 않음)."""
    ext = Path(original_name).suffix.lower()
    relative = f"{media_dir(clip_id)}/src-{uuid.uuid4().hex}{ext}"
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
                    raise MediaError(f"파일 하나는 {max_bytes // (1024 * 1024)}MB까지 올릴 수 있어요. 휴대폰에서 영상을 잘라 올려 주세요.", 413)
                out.write(chunk)
        if size == 0:
            raise MediaError("빈 파일이에요.")
        if not looks_like_video(head):
            raise MediaError("영상 파일이 아니거나 이름과 형식이 달라요. mp4나 mov 영상을 올려 주세요.", 415)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return relative, size


def save_photo(stream, clip_id: int, root: Path, max_bytes: int) -> tuple[str, str, int, int, int]:
    """올린 사진을 바꿔 저장하고 (파일, 썸네일, 원본 크기, 가로, 세로). 회전 보정·HEIC 변환·촬영 정보(위치) 지움은 images와 같다."""
    data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise MediaError(f"사진 파일은 {max_bytes // (1024 * 1024)}MB까지 올릴 수 있어요.", 413)
    if not data:
        raise MediaError("빈 파일이에요.")
    name = uuid.uuid4().hex
    relative = f"{media_dir(clip_id)}/{name}.jpg"
    thumb = f"{media_dir(clip_id)}/{name}.thumb.jpg"
    try:
        width, height = images.process_image(data, root / relative, PHOTO_MAX_PX)
    except images.ImageTooLarge as exc:
        raise MediaError(str(exc), 400)
    except images.InvalidImage:
        raise MediaError("사진 파일을 열 수 없어요. jpg, png, heic, webp 사진을 올려 주세요.", 415)
    with Image.open(root / relative) as photo:
        small = ImageOps.contain(photo, (THUMB_PX, THUMB_PX))
        small.save(root / thumb, "JPEG", quality=80)
    return relative, thumb, len(data), width, height


# ---------- 영상 바꾸기(워커) ----------

@dataclass
class ProbeInfo:
    seconds: float
    width: int
    height: int
    has_video: bool
    has_audio: bool
    transfer: str  # color_transfer(HDR이면 smpte2084·arib-std-b67)
    fps: float = 0.0  # 원본 프레임 수(avg_frame_rate, 로그용)
    codec: str = ""  # 원본 영상 코덱(hevc·h264 등, 로그용)


@dataclass
class ConvertResult:
    seconds: float
    width: int
    height: int
    has_audio: bool
    hdr: bool
    elapsed: float
    peak_mb: float  # 이 작업의 ffmpeg 한 번 한 번 중 최대 메모리(MB, 프로세스마다 wait4로 잼. Windows 0)
    source: ProbeInfo | None = None  # 원본(해상도·fps·코덱을 로그에 남긴다)


def ffprobe_bin() -> str | None:
    """ffmpeg 옆의 ffprobe(같은 패키지에 든다)."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        return None
    sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
    return str(sibling) if sibling.is_file() else shutil.which("ffprobe")


def probe(path: Path, timeout: float = 60) -> ProbeInfo:
    ffprobe = ffprobe_bin()
    if ffprobe is None:
        raise ConvertError("서버에 ffprobe가 없어 영상을 바꿀 수 없어요. 서버 이미지를 새로 만들어야 해요.")
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height,avg_frame_rate,color_transfer:stream_side_data=rotation:stream_tags=rotate:format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if proc.returncode != 0:
        raise ConvertError("영상 파일을 읽지 못했어요. 휴대폰에서 찍은 mp4·mov 영상인지 확인해 주세요.")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    width, height = int((video or {}).get("width") or 0), int((video or {}).get("height") or 0)
    rotation = 0
    for side in (video or {}).get("side_data_list") or []:
        if "rotation" in side:
            rotation = int(float(side["rotation"]))
    rotation = rotation or int(float(((video or {}).get("tags") or {}).get("rotate") or 0))
    if abs(rotation) % 180 == 90:
        width, height = height, width  # 세로로 찍은 영상(가로로 저장하고 회전 정보만 붙임)
    try:
        seconds = float((data.get("format") or {}).get("duration") or 0)
    except ValueError:
        seconds = 0.0
    return ProbeInfo(
        seconds=seconds, width=width, height=height, has_video=video is not None,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        transfer=str((video or {}).get("color_transfer") or ""),
        fps=_rate((video or {}).get("avg_frame_rate")), codec=str((video or {}).get("codec_name") or ""),
    )


def _rate(text) -> float:
    """'30000/1001' → 29.97, 읽지 못하면 0."""
    try:
        num, _, den = str(text or "").partition("/")
        return round(float(num) / float(den or 1), 2) if float(den or 1) else 0.0
    except ValueError:
        return 0.0


@lru_cache(maxsize=4)
def has_filter(ffmpeg: str, name: str) -> bool:
    """이 ffmpeg에 필터가 있는지(HDR 톤 매핑의 zscale은 libzimg로 빌드했을 때만 있다. 데비안 패키지에는 있다)."""
    try:
        proc = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return any(line.split()[1:2] == [name] for line in proc.stdout.splitlines() if line.strip())


def video_filter(transfer: str, tonemap: bool) -> str:
    """30fps, 1080 폭, SDR yuv420p. 프레임을 먼저 30fps로 솎고(60fps 원본의 절반을 일찍 버림) 줄인 뒤, HDR이면 선형으로 풀어
    BT.709로 톤 매핑한다(계산량·메모리를 줄이는 순서)."""
    chain = [f"fps={FPS}", f"scale={WIDTH}:-2:flags=bicubic"]
    if transfer in HDR_TRANSFERS and tonemap:
        chain += [
            f"zscale=tin={HDR_TRANSFERS[transfer]}:min=2020_ncl:pin=2020:t=linear:npl=100",
            "format=gbrpf32le", "zscale=p=709", "tonemap=tonemap=hable:desat=0",
            "zscale=t=709:m=709:r=tv",
        ]
    chain += ["setsar=1", "format=yuv420p"]
    return ",".join(chain)


def convert_command(ffmpeg: str, src: Path, out: Path, info: ProbeInfo, tonemap: bool) -> list[str]:
    """원본 → 장면에 쓸 mp4. 첫 영상·소리 트랙만 남기고(위치가 든 데이터 트랙은 버림) 메타데이터·챕터를 지운다.
    회전 정보는 ffmpeg가 자동으로 화면에 반영한다(세로 영상은 1080×1920이 된다)."""
    # 스레드: 디코더 1·필터 2·인코더 1. 4K HDR 60fps HEVC 8초에서 최대 메모리 693MB → 491MB, 시간 8.7초 → 7.1초
    # (집 PC Docker, 메모리 1GB 제한, 2026-12-06). 디코더 스레드마다 4K 프레임을 따로 들고 있어서 크다.
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-threads", "1",
           "-i", str(src), "-t", f"{MAX_SECONDS:g}", "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", video_filter(info.transfer, tonemap), "-filter_threads", "2",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-threads", "1", "-x264-params", "rc-lookahead=8",
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
           "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
           "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
           "-movflags", "+faststart", "-f", "mp4", str(out)]
    return cmd


def thumb_command(ffmpeg: str, video: Path, at: float, out: Path) -> list[str]:
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video),
            "-frames:v", "1", "-vf", f"scale={THUMB_PX}:-2", "-q:v", "4", str(out)]


def convert(src: Path, out: Path, thumb: Path, timeout: float) -> ConvertResult:
    """영상 하나를 바꾸고 썸네일을 만든다. out은 다 만든 뒤에만 생긴다(.part로 쓰고 이름 바꿈)."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        raise ConvertError("서버에 ffmpeg가 없어 영상을 바꿀 수 없어요. 서버 이미지를 새로 만들어야 해요.")
    started = time.monotonic()
    info = probe(src)
    if not info.has_video:
        raise ConvertError("영상 트랙이 없는 파일이에요. 휴대폰에서 찍은 영상을 올려 주세요.")
    hdr = info.transfer in HDR_TRANSFERS
    tonemap = hdr and has_filter(ffmpeg, "zscale")
    if hdr and not tonemap:
        logger.warning("ffmpeg has no zscale: HDR video converted without tone mapping (colors may look pale)")
    part = out.with_name(out.name + ".part")
    out.parent.mkdir(parents=True, exist_ok=True)
    from app.clips import render  # render가 media를 부르지 않아 순환은 없지만 무거워서 여기서

    render.reset_peak()
    try:
        proc = render.run_measured(convert_command(ffmpeg, src, part, info, tonemap), timeout)
        if proc.returncode != 0:
            tail = " ".join((proc.stderr or "").strip()[-300:].split())
            raise ConvertError(f"영상을 바꾸다가 ffmpeg 오류가 났어요. 다른 영상으로 올려 주세요. (원문: {tail})")
        part.replace(out)
    except subprocess.TimeoutExpired:
        raise ConvertError(f"영상 바꾸기가 {timeout:.0f}초 안에 끝나지 않았어요. 더 짧게 잘라 올려 주세요.")
    finally:
        part.unlink(missing_ok=True)
    done = probe(out)
    at = min(1.0, done.seconds / 2) if done.seconds else 0.0
    render.run_measured(thumb_command(ffmpeg, out, at, thumb), 60)
    if not thumb.is_file():  # 썸네일이 없어도 영상은 쓸 수 있다
        logger.warning("clip media thumbnail failed: %s", out.name)
    return ConvertResult(
        seconds=round(min(done.seconds, MAX_SECONDS), 2), width=done.width, height=done.height,
        has_audio=done.has_audio, hdr=hdr, elapsed=time.monotonic() - started,
        peak_mb=render.measured_peak_mb(), source=info,
    )
