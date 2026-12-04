"""영상 만들기: 장면 표 + 사진 + (음악) → 1080×1920, 30fps, H.264 + AAC MP4(docs/tasks/clips.md '흐름' 4번).

이 파일은 공통 부분(사진 준비, 장면 조각 이어 붙이기, 소리, 실행)과 '기본' 스타일이다. 쇼츠 자막형은 style_shorts.py,
정보형은 style_info.py가 장면 조각 명령(자막 그림·움직임·전환·배치)만 따로 만든다(카드뉴스 app/cards/처럼 스타일별 파일).

- 사진: 장면마다 1.5배 크기로 미리 맞춘 그림을 ffmpeg zoompan으로 천천히 확대·이동. 정사각·가로 사진은 화면을 꽉 채우고
  장면 동안 천천히 가로로 훑는다(4단계, 실제 쇼츠처럼). 너무 납작한 사진(가로/세로 PAN_MAX_RATIO 이상)만 흐린 배경 위에 통째로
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
# 정사각·가로 사진 꽉 채우기(4단계): 세로 사진 기준(가로/세로 0.75 이하)보다 넓고 이 값보다 좁으면 높이를 화면에 맞추고 가로로 훑는다.
# 2 이상(파노라마 등)은 한 화면에 1/3도 안 보여 무엇인지 알기 어려우니 예전처럼 흐린 배경 위에 통째로 얹는다
PORTRAIT_MAX_RATIO = 0.75
PAN_MAX_RATIO = 2.0
PAN_FROM, PAN_TO = 0.2, 0.8  # 훑는 범위(사진 왼쪽 끝 0 ~ 오른쪽 끝 1 가운데 이만큼만: 2~4초 장면에서 천천히)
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


@dataclass(frozen=True)
class Look:
    """스타일과 스타일이 쓰는 글 정보. 기본 스타일은 style만 본다."""

    style: str = "basic"
    headline: str = ""  # 정보형 위 제목(큰 줄)
    subline: str = ""  # 정보형 위 작은 줄(지역·업종)
    store_name: str = ""
    area: str = ""
    store_info: tuple[tuple[str, str], ...] = ()  # (이름, 값) 업로드 때 적은 가게 정보만


@dataclass(frozen=True)
class SceneJob:
    """장면 조각 하나를 만드는 데 필요한 것."""

    index: int
    count: int
    scene: SceneInput
    photo: Path  # 스타일이 준비한 사진
    start: float  # 영상 안에서 이 장면이 시작하는 시각(초)
    total: float  # 영상 전체 길이(초)
    workdir: Path


# ---------- 사진 ----------

def prepare_photo(path: Path, out: Path) -> None:
    """사진을 zoompan·훑기 입력으로 맞춘다(높이 2880 = 화면의 1.5배).

    - 세로 사진(가로/세로 0.75 이하): 1620×2880으로 꽉 채운다(zoompan으로 확대·이동)
    - 정사각·가로 사진(0.75 초과 PAN_MAX_RATIO 미만): 높이 2880, 폭은 사진 비율대로(1620보다 넓다) → 장면 동안 가로로 훑는다
    - 너무 납작한 사진: 1620×2880 흐린 배경 위에 통째로
    """
    w, h = round(WIDTH * SOURCE_SCALE), round(HEIGHT * SOURCE_SCALE)
    try:
        photo = drawing.open_photo(path, round(h * PAN_MAX_RATIO))
    except drawing.PHOTO_ERRORS as exc:
        raise RenderError(f"사진 파일을 열지 못했어요({path.name}). 글에서 사진을 확인해 주세요.") from exc
    ratio = photo.width / photo.height
    if ratio <= PORTRAIT_MAX_RATIO:
        canvas = ImageOps.fit(photo, (w, h), Image.Resampling.LANCZOS)
    elif ratio < PAN_MAX_RATIO:
        canvas = photo.resize((max(w + 2, round(h * ratio)), h), Image.Resampling.LANCZOS)
    else:
        small = ImageOps.fit(photo, (w // 8, h // 8), Image.Resampling.BILINEAR)
        canvas = small.filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.Resampling.BILINEAR)
        canvas = Image.blend(canvas, Image.new("RGB", (w, h), (0, 0, 0)), 0.35)
        fitted = ImageOps.contain(photo, (w, round(h * 0.8)), Image.Resampling.LANCZOS)
        canvas.paste(fitted, ((w - fitted.width) // 2, (h - fitted.height) // 2))
    canvas.save(out, "JPEG", quality=90)


def is_pan_photo(prepared: Path) -> bool:
    """prepare_photo가 가로로 훑을 넓은 그림으로 맞췄는지(폭이 화면 비율보다 넓다)."""
    with Image.open(prepared) as image:
        return image.width > round(WIDTH * SOURCE_SCALE) + 1


def photo_filter(prepared: Path, index: int, frames: int, motion: tuple[str, str, str]) -> str:
    """[0:v](준비한 사진 한 장) → [p](1080×1920, frames장). 넓은 사진은 가로로 훑고(장면마다 방향을 번갈아),
    그 밖에는 zoompan에 motion(z, x, y)을 준다."""
    if is_pan_photo(prepared):
        w, h = round(WIDTH * SOURCE_SCALE), round(HEIGHT * SOURCE_SCALE)
        p = f"(n/{max(frames - 1, 1)})"
        start, end = (PAN_FROM, PAN_TO) if index % 2 == 0 else (PAN_TO, PAN_FROM)
        x = f"(iw-{w})*({start}+({end - start:+.3f})*{p})"
        # 사진은 한 장만 읽고 loop가 요청받을 때 프레임을 내준다(-loop 1로 읽으면 미리 풀어 쌓는다)
        return (f"[0:v]loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB,crop=w={w}:h={h}:x='{x}':y=0,"
                f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[p]")
    z, x, y = motion
    return f"[0:v]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},setsar=1,format=yuv420p[p]"


# ---------- 자막 ----------

def _fonts() -> tuple[str, str]:
    """(자막 글꼴, 첫 장면 글꼴). 첫 장면은 대표 이미지용 OFL 글꼴(검은고딕)이 있으면 그것."""
    body = drawing.find_font(get_settings().cover_font_path)
    hook = drawing.DECOR_FONT_DIR / "BlackHanSans-Regular.ttf"
    return body, (str(hook) if drawing.usable_font(hook) else body)


def _lines(text: str, font_path: str, max_size: int, max_width: float) -> tuple[list[str], object]:
    """직접 바꾼 줄(\\n)은 그대로, 아니면 drawing.fit_lines로 2줄 안에 맞춘다(강조 표시 ==는 지운다).
    다른 스타일에서 3줄(구절)로 쓴 자막은 한 줄로 모아 다시 나눈다."""
    parts = [drawing.clean_text(part) for part in text.split("\n")]
    parts = [part for part in parts if part] or [" "]
    if len(parts) > 2:
        parts = [" ".join(parts)]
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

def _motion(index: int, frames: int, zoom: float = ZOOM) -> tuple[str, str, str]:
    """장면마다 다른 움직임(zoompan의 z, x, y). on = 장면 안 프레임 번호."""
    p = f"(on/{max(frames - 1, 1)})"
    center_x, center_y = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    kind = index % 4
    if kind == 0:  # 천천히 확대
        return f"1+{zoom - 1:.3f}*{p}", center_x, center_y
    if kind == 1:  # 천천히 축소
        return f"{zoom:.3f}-{zoom - 1:.3f}*{p}", center_x, center_y
    if kind == 2:  # 왼쪽에서 오른쪽으로
        return f"{zoom:.3f}", f"(iw-iw/zoom)*(0.15+0.7*{p})", center_y
    return f"{zoom:.3f}", center_x, f"(ih-ih/zoom)*(0.75-0.5*{p})"  # 아래에서 위로


# x264 설정은 모든 장면 조각이 같아야 조각을 다시 인코딩하지 않고 이어 붙일 수 있다
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-r", str(FPS), "-threads", "2", "-x264-params", "rc-lookahead=8"]


def scene_frames(seconds: float) -> int:
    return max(1, round(seconds * FPS))


def ffmpeg_head(ffmpeg: str) -> list[str]:
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]


def segment_tail(frames: int, out: Path) -> list[str]:
    return ["-map", "[v]", "-an", *X264, "-frames:v", str(frames), str(out)]


def scene_kind(index: int, count: int) -> str:
    """hook(첫 장면) | outro(마지막 장면) | body."""
    return "hook" if index == 0 else ("outro" if index == count - 1 and count > 1 else "body")


def scene_command(ffmpeg: str, index: int, count: int, seconds: float, photo: Path, caption: Path, out: Path) -> list[str]:
    """장면 하나를 영상 조각(소리 없음)으로 만드는 명령.

    장면마다 따로 만드는 까닭: 한 번에 모든 장면을 거르면 장면마다 필터 메모리(약 60MB)가 쌓이고, 겹쳐 바뀌기(xfade)는 다음 장면
    프레임을 미리 쌓아 30초 영상에서 ffmpeg가 700MB를 넘었다(워커 한도 1GB, 2026-12-03 시험). 조각으로 만들면 한 장면 몫(약 350MB)만 쓴다.
    장면 사이 전환은 앞 장면 끝과 다음 장면 처음을 DIP초씩 어둡게 하는 것으로 대신한다.
    """
    frames = scene_frames(seconds)
    fades = []
    if index > 0:
        fades.append(f"fade=t=in:st=0:d={DIP}")
    end = END_FADE if index == count - 1 else DIP
    fades.append(f"fade=t=out:st={max(frames / FPS - end, 0):.3f}:d={end}")
    graph = ";".join([
        photo_filter(photo, index, frames, _motion(index, frames)),
        # 사진·자막은 한 장씩만 읽고 필터(zoompan, loop)가 요청받을 때 프레임을 만든다(-loop 1로 읽으면 미리 풀어 쌓는다)
        f"[1:v]format=rgba,loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB,fade=t=in:st=0.15:d=0.35:alpha=1[c]",
        f"[p][c]overlay=0:0:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS," + ",".join(fades) + "[v]",
    ])
    return [*ffmpeg_head(ffmpeg), "-i", str(photo), "-i", str(caption), "-filter_complex", graph, *segment_tail(frames, out)]


class BasicStyle:
    """기본(1단계 영상 그대로): 천천히 확대·이동, 장면 사이 짧게 어두워지기, 아래쪽 자막 상자."""

    name = "basic"

    def __init__(self, look: "Look"):
        self.fonts = _fonts()

    prepare_photo = staticmethod(prepare_photo)

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        caption = job.workdir / f"caption-{job.index}.png"
        draw_caption(job.scene.text, scene_kind(job.index, job.count), caption, self.fonts)
        out = job.workdir / f"scene-{job.index}.mp4"
        return scene_command(ffmpeg, job.index, job.count, job.scene.seconds, job.photo, caption, out)


def style_renderer(look: "Look"):
    """스타일 이름 → 장면 조각을 만드는 객체. 모르는 이름은 기본."""
    if look.style == "shorts":
        from app.clips.style_shorts import ShortsStyle

        return ShortsStyle(look)
    if look.style == "info":
        from app.clips.style_info import InfoStyle

        return InfoStyle(look)
    return BasicStyle(look)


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


def render(scenes: list[SceneInput], music: Path | None, out: Path, workdir: Path, look: Look | None = None) -> RenderResult:
    """장면 표로 영상을 만든다. workdir에 사진·자막 그림과 장면 조각을 두고 out에 MP4를 쓴다."""
    if not scenes:
        raise RenderError("장면이 없어 영상을 만들 수 없어요.")
    look = look or Look()
    settings = get_settings()
    ffmpeg = shutil.which(settings.ffmpeg_bin)
    if ffmpeg is None:
        raise RenderError("서버에 ffmpeg가 없어 영상을 만들 수 없어요. 서버 이미지를 새로 만들어야 해요.")
    started = time.monotonic()
    deadline = started + settings.clip_render_timeout_seconds
    workdir.mkdir(parents=True, exist_ok=True)
    style = style_renderer(look)
    prepared: dict[Path, Path] = {}
    segments: list[Path] = []
    frames = [scene_frames(scene.seconds) for scene in scenes]
    total = round(sum(frames) / FPS, 3)
    try:
        for index, scene in enumerate(scenes):
            if scene.photo not in prepared:
                target = workdir / f"photo-{len(prepared)}.jpg"
                style.prepare_photo(scene.photo, target)
                prepared[scene.photo] = target
            job = SceneJob(index=index, count=len(scenes), scene=scene, photo=prepared[scene.photo],
                           start=sum(frames[:index]) / FPS, total=total, workdir=workdir)
            cmd = style.segment(ffmpeg, job)
            _run(cmd, deadline, None)
            segments.append(Path(cmd[-1]))
        list_file = workdir / "scenes.txt"
        list_file.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in segments), encoding="utf-8")
        _run(final_command(ffmpeg, list_file, total, music, out), deadline, music)
    except subprocess.TimeoutExpired:
        raise RenderError(f"영상 만들기가 {settings.clip_render_timeout_seconds}초 안에 끝나지 않았어요. 장면을 줄여 다시 해 주세요.")
    if not out.is_file() or out.stat().st_size == 0:
        raise RenderError("영상 파일이 만들어지지 않았어요. 다시 해 주세요.")
    return RenderResult(
        path=out, seconds=total, bytes=out.stat().st_size, elapsed=time.monotonic() - started,
        peak_mb=round(_child_peak_kb() / 1024, 1),
    )
