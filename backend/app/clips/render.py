"""영상 만들기: 장면 표 + 사진 + (음악) → 1080×1920, 30fps, H.264 + AAC MP4(docs/tasks/clips.md '흐름' 4번).

- 사진: 장면마다 1.5배 크기로 미리 맞춘 그림(세로가 아닌 사진은 흐린 배경 위에 통째로)을 ffmpeg zoompan으로 천천히 확대·이동
- 자막: PIL로 그린 투명 PNG를 장면 위에 겹친다(글꼴 찾기·줄 맞추기는 app/drawing.py). 안전 영역 밖에 그리지 않는다
- 장면마다 영상 조각을 따로 만든 뒤 다시 인코딩 없이 이어 붙인다(메모리를 한 장면 몫만 씀). 장면 사이는 짧게 어두워졌다 밝아지는 전환
- 소리: 음악이 있으면 소리 크기를 맞추고(loudnorm) 끝에서 서서히 줄인다. 영상보다 길면 자르고 짧으면 그대로 끝난다(뒤는 무음).
  음악이 없어도 무음 AAC 트랙을 넣는다(앱들이 소리 트랙 없는 영상을 싫어함)
"""

import logging
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from app import drawing
from app.clips import scenes as limits
from app.config import get_settings

try:
    import resource  # 리눅스(서버·컨테이너)만. Windows 개발 PC에서는 최대 메모리를 0으로 적는다
except ImportError:  # pragma: no cover
    resource = None

logger = logging.getLogger("worker")

WIDTH, HEIGHT, FPS = 1080, 1920, 30
# 앱 버튼·설명글에 가리지 않는 안전 영역(위·아래·오른쪽을 피함). 자막은 가운데 정렬이라 왼쪽도 같은 폭을 비운다
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT = 250, 400, 150
SAFE_LEFT = SAFE_RIGHT
TEXT_WIDTH = WIDTH - SAFE_LEFT - SAFE_RIGHT  # 780
SOURCE_SCALE = 1.5  # zoompan 입력 배율. 클수록 움직임이 매끄럽지만 느리다
ZOOM = 1.12  # 확대·이동 폭
DIP = 0.2  # 장면 사이 전환: 앞 장면 끝과 다음 장면 처음을 이만큼(초) 어둡게
END_FADE = 0.6  # 마지막 장면 끝 어두워지기(초)
FADE_OUT = 2.0  # 음악 끝 줄이기(초)

# 자막 모양
HOOK_SIZE, BODY_SIZE, OUTRO_SIZE, TAGLINE_SIZE = 92, 62, 84, 44
WHITE = (255, 255, 255, 255)
INK = (17, 17, 17, 255)


class RenderError(RuntimeError):
    """영상을 만들지 못함. 메시지는 화면에 그대로 보인다."""


@dataclass
class RenderResult:
    path: Path
    seconds: float
    bytes: int
    elapsed: float
    peak_mb: float  # ffmpeg 프로세스의 최대 메모리(MB, 리눅스 ru_maxrss 기준)


@dataclass(frozen=True)
class SceneInput:
    photo: Path
    text: str
    seconds: float


# ---------- 사진 ----------

def prepare_photo(path: Path, out: Path) -> None:
    """사진을 zoompan 입력(1620×2880)으로 맞춘다. 세로 사진은 꽉 채우고, 가로·정사각 사진은 흐린 배경 위에 통째로 얹는다."""
    w, h = round(WIDTH * SOURCE_SCALE), round(HEIGHT * SOURCE_SCALE)
    try:
        photo = drawing.open_photo(path, max(w, h))
    except drawing.PHOTO_ERRORS as exc:
        raise RenderError(f"사진 파일을 열지 못했어요({path.name}). 글에서 사진을 확인해 주세요.") from exc
    if photo.width / photo.height <= 0.75:
        canvas = ImageOps.fit(photo, (w, h), Image.Resampling.LANCZOS)
    else:
        small = ImageOps.fit(photo, (w // 8, h // 8), Image.Resampling.BILINEAR)
        canvas = small.filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.Resampling.BILINEAR)
        canvas = Image.blend(canvas, Image.new("RGB", (w, h), (0, 0, 0)), 0.35)
        fitted = ImageOps.contain(photo, (w, round(h * 0.8)), Image.Resampling.LANCZOS)
        canvas.paste(fitted, ((w - fitted.width) // 2, (h - fitted.height) // 2))
    canvas.save(out, "JPEG", quality=90)


# ---------- 자막 ----------

def _fonts() -> tuple[str, str]:
    """(자막 글꼴, 첫 장면 글꼴). 첫 장면은 대표 이미지용 OFL 글꼴(검은고딕)이 있으면 그것."""
    body = drawing.find_font(get_settings().cover_font_path)
    hook = drawing.DECOR_FONT_DIR / "BlackHanSans-Regular.ttf"
    return body, (str(hook) if drawing.usable_font(hook) else body)


def _lines(text: str, font_path: str, max_size: int, max_width: float) -> tuple[list[str], object]:
    """직접 바꾼 줄(\\n)은 그대로, 아니면 drawing.fit_lines로 2줄 안에 맞춘다."""
    parts = [drawing.clean_text(part) for part in text.split("\n")]
    parts = [part for part in parts if part][:2] or [" "]
    if len(parts) == 2:
        for size in range(max_size, 10, -2):
            font = drawing.load_font(font_path, size)
            if all(font.getlength(part) <= max_width for part in parts):
                return parts, font
        return parts, drawing.load_font(font_path, 12)
    try:
        return drawing.fit_lines(parts[0], font_path, max_width, max_size, max_lines=2)
    except drawing.CoverError:
        return [parts[0]], drawing.load_font(font_path, 20)


def _draw_block(draw: ImageDraw.ImageDraw, lines: list[str], font, top: float, *, fill=WHITE, stroke=0,
                box: tuple | None = None, pad=(30, 18), gap=0.18) -> tuple[float, float]:
    """줄들을 가로 가운데(안전 영역 기준)에 그린다. box가 있으면 뒤에 둥근 상자. (위, 아래) y를 돌려준다."""
    step = font.size * (1 + gap)
    height = step * (len(lines) - 1) + font.size
    widest = max(font.getlength(line) for line in lines)
    cx = SAFE_LEFT + TEXT_WIDTH / 2
    if box:
        draw.rounded_rectangle(
            (cx - widest / 2 - pad[0], top - pad[1], cx + widest / 2 + pad[0], top + height + pad[1] + font.size * 0.12),
            radius=22, fill=box,
        )
    for index, line in enumerate(lines):
        y = top + step * index
        draw.text((cx, y), line, font=font, fill=fill, anchor="mt", stroke_width=stroke, stroke_fill=INK)
    return top, top + height


def draw_caption(text: str, kind: str, out: Path, fonts: tuple[str, str] | None = None) -> None:
    """장면 하나의 자막 PNG(1080×1920, 투명). kind: hook(첫 장면) | body | outro(마지막 장면)."""
    body_font, hook_font = fonts or _fonts()
    if kind != "body" and hook_font != body_font:
        # 검은고딕에는 가운뎃점(·)이 없다: 마지막 장면의 '가게 · 지역'은 두 줄로, 그 밖의 점은 띄어쓰기로
        if kind == "outro" and "\n" not in text and " · " in text:
            text = text.replace(" · ", "\n", 1)
        text = text.replace("·", " ")
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if kind == "hook":
        # 위쪽을 살짝 어둡게 하고 큰 글씨
        shade = Image.new("L", (1, 900))
        shade.putdata([round(150 * (1 - y / 900) ** 1.6) for y in range(900)])
        layer.paste((0, 0, 0, 255), (0, 0, WIDTH, 900), shade.resize((WIDTH, 900)))
        lines, font = _lines(text, hook_font, HOOK_SIZE, TEXT_WIDTH)
        _draw_block(draw, lines, font, SAFE_TOP + 60, stroke=7, gap=0.12)
    elif kind == "outro":
        layer.paste((0, 0, 0, 110), (0, 0, WIDTH, HEIGHT))
        lines, font = _lines(text, hook_font, OUTRO_SIZE, TEXT_WIDTH)
        _, bottom = _draw_block(draw, lines, font, 720, stroke=6, gap=0.14)
        tag_font = drawing.load_font(body_font, TAGLINE_SIZE)
        _draw_block(draw, [limits.OUTRO_TAGLINE], tag_font, bottom + 70, fill=INK, box=(255, 255, 255, 235), pad=(34, 20))
    else:
        lines, font = _lines(text, body_font, BODY_SIZE, TEXT_WIDTH - 60)
        step = font.size * 1.18
        height = step * (len(lines) - 1) + font.size
        bottom = HEIGHT - SAFE_BOTTOM - 40
        _draw_block(draw, lines, font, bottom - height, box=(0, 0, 0, 165))
    layer.save(out, "PNG", optimize=False, compress_level=1)


# ---------- ffmpeg ----------

def _motion(index: int, frames: int) -> tuple[str, str, str]:
    """장면마다 다른 움직임(zoompan의 z, x, y). on = 장면 안 프레임 번호."""
    p = f"(on/{max(frames - 1, 1)})"
    center_x, center_y = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    kind = index % 4
    if kind == 0:  # 천천히 확대
        return f"1+{ZOOM - 1:.3f}*{p}", center_x, center_y
    if kind == 1:  # 천천히 축소
        return f"{ZOOM:.3f}-{ZOOM - 1:.3f}*{p}", center_x, center_y
    if kind == 2:  # 왼쪽에서 오른쪽으로
        return f"{ZOOM:.3f}", f"(iw-iw/zoom)*(0.15+0.7*{p})", center_y
    return f"{ZOOM:.3f}", center_x, f"(ih-ih/zoom)*(0.75-0.5*{p})"  # 아래에서 위로


# x264 설정은 모든 장면 조각이 같아야 조각을 다시 인코딩하지 않고 이어 붙일 수 있다
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-r", str(FPS), "-threads", "2", "-x264-params", "rc-lookahead=8"]


def scene_frames(seconds: float) -> int:
    return max(1, round(seconds * FPS))


def scene_command(ffmpeg: str, index: int, count: int, seconds: float, photo: Path, caption: Path, out: Path) -> list[str]:
    """장면 하나를 영상 조각(소리 없음)으로 만드는 명령.

    장면마다 따로 만드는 까닭: 한 번에 모든 장면을 거르면 장면마다 필터 메모리(약 60MB)가 쌓이고, 겹쳐 바뀌기(xfade)는 다음 장면
    프레임을 미리 쌓아 30초 영상에서 ffmpeg가 700MB를 넘었다(워커 한도 1GB, 2026-12-03 시험). 조각으로 만들면 한 장면 몫(약 350MB)만 쓴다.
    장면 사이 전환은 앞 장면 끝과 다음 장면 처음을 DIP초씩 어둡게 하는 것으로 대신한다.
    """
    frames = scene_frames(seconds)
    z, x, y = _motion(index, frames)
    fades = []
    if index > 0:
        fades.append(f"fade=t=in:st=0:d={DIP}")
    end = END_FADE if index == count - 1 else DIP
    fades.append(f"fade=t=out:st={max(frames / FPS - end, 0):.3f}:d={end}")
    graph = ";".join([
        f"[0:v]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},setsar=1,format=yuv420p[p]",
        # 사진·자막은 한 장씩만 읽고 필터(zoompan, loop)가 요청받을 때 프레임을 만든다(-loop 1로 읽으면 미리 풀어 쌓는다)
        f"[1:v]format=rgba,loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB,fade=t=in:st=0.15:d=0.35:alpha=1[c]",
        f"[p][c]overlay=0:0:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS," + ",".join(fades) + "[v]",
    ])
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(photo), "-i", str(caption),
        "-filter_complex", graph, "-map", "[v]", "-an", *X264, "-frames:v", str(frames), str(out),
    ]


def final_command(ffmpeg: str, list_file: Path, total: float, music: Path | None, out: Path) -> list[str]:
    """조각을 다시 인코딩하지 않고 이어 붙이고(concat demuxer, -c:v copy) 소리를 넣는다."""
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "concat", "-safe", "0", "-i", str(list_file)]
    if music is not None:
        fade_at = max(total - FADE_OUT, 0)
        cmd += ["-i", str(music), "-filter_complex", (
            f"[1:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,loudnorm=I=-18:TP=-2:LRA=11,"
            f"aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.5,"
            f"afade=t=out:st={fade_at:.3f}:d={FADE_OUT},apad,atrim=0:{total:.3f}[a]"
        ), "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a"]
    return cmd + [
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-t", f"{total:.3f}", "-movflags", "+faststart", "-f", "mp4", str(out),  # 임시 이름(.part)이라 형식을 적는다
    ]


def _child_peak_kb() -> int:
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss if resource else 0


def _run(cmd: list[str], deadline: float, music: Path | None) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(cmd, 0)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=remaining)
    if proc.returncode != 0:
        tail = " ".join((proc.stderr or "").strip()[-400:].split())
        if music is not None and str(music) in cmd and (
            "Invalid data" in tail or "could not find codec" in tail.lower() or "Error opening input" in tail
        ):
            raise RenderError("음악 파일을 읽지 못했어요. 다른 음악을 고르거나 '음악 없음'으로 다시 만들어 주세요.")
        raise RenderError(f"영상을 만들다가 ffmpeg 오류가 났어요. (원문: {tail})")


def render(scenes: list[SceneInput], music: Path | None, out: Path, workdir: Path) -> RenderResult:
    """장면 표로 영상을 만든다. workdir에 사진·자막 그림과 장면 조각을 두고 out에 MP4를 쓴다."""
    if not scenes:
        raise RenderError("장면이 없어 영상을 만들 수 없어요.")
    settings = get_settings()
    ffmpeg = shutil.which(settings.ffmpeg_bin)
    if ffmpeg is None:
        raise RenderError("서버에 ffmpeg가 없어 영상을 만들 수 없어요. 서버 이미지를 새로 만들어야 해요.")
    started = time.monotonic()
    deadline = started + settings.clip_render_timeout_seconds
    workdir.mkdir(parents=True, exist_ok=True)
    fonts = _fonts()
    prepared: dict[Path, Path] = {}
    segments: list[Path] = []
    total_frames = 0
    try:
        for index, scene in enumerate(scenes):
            if scene.photo not in prepared:
                target = workdir / f"photo-{len(prepared)}.jpg"
                prepare_photo(scene.photo, target)
                prepared[scene.photo] = target
            kind = "hook" if index == 0 else ("outro" if index == len(scenes) - 1 and len(scenes) > 1 else "body")
            caption = workdir / f"caption-{index}.png"
            draw_caption(scene.text, kind, caption, fonts)
            segment = workdir / f"scene-{index}.mp4"
            _run(scene_command(ffmpeg, index, len(scenes), scene.seconds, prepared[scene.photo], caption, segment),
                 deadline, None)
            segments.append(segment)
            total_frames += scene_frames(scene.seconds)
        list_file = workdir / "scenes.txt"
        list_file.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in segments), encoding="utf-8")
        total = round(total_frames / FPS, 3)
        _run(final_command(ffmpeg, list_file, total, music, out), deadline, music)
    except subprocess.TimeoutExpired:
        raise RenderError(f"영상 만들기가 {settings.clip_render_timeout_seconds}초 안에 끝나지 않았어요. 장면을 줄여 다시 해 주세요.")
    if not out.is_file() or out.stat().st_size == 0:
        raise RenderError("영상 파일이 만들어지지 않았어요. 다시 해 주세요.")
    return RenderResult(
        path=out, seconds=total, bytes=out.stat().st_size, elapsed=time.monotonic() - started,
        peak_mb=round(_child_peak_kb() / 1024, 1),
    )
