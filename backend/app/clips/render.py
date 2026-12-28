"""영상 만들기: 장면 표 + 사진 + (음악) → 1080×1920, 30fps, H.264 + AAC MP4(docs/tasks/clips.md '흐름' 4번).

이 파일은 공통 부분(사진 준비, 장면 조각 이어 붙이기, 소리, 실행)과 '기본' 스타일이다. 쇼츠 자막형은 style_shorts.py,
정보형은 style_info.py가 장면 조각 명령(자막 그림·움직임·전환·배치)만 따로 만든다(카드뉴스 app/cards/처럼 스타일별 파일).

- 사진: 장면마다 1.5배 크기로 미리 맞춘 그림을 ffmpeg zoompan으로 천천히 확대·이동. 정사각·가로 사진은 화면을 꽉 채우고
  장면 동안 천천히 가로로 훑는다(4단계, 실제 쇼츠처럼). 너무 납작한 사진(가로/세로 PAN_MAX_RATIO 이상)만 흐린 배경 위에 통째로
- 자막: PIL로 그린 투명 PNG를 장면 위에 겹친다(글꼴 찾기·줄 맞추기는 app/drawing.py). 안전 영역 밖에 그리지 않는다
- 장면마다 영상 조각을 따로 만든 뒤 다시 인코딩 없이 이어 붙인다(메모리를 한 장면 몫만 씀). 장면 사이는 짧게 어두워졌다 밝아지는 전환
- 소리: 음악이 있으면 소리 크기를 맞추고(loudnorm) 끝에서 서서히 줄인다. 영상보다 길면 자르고 짧으면 그대로 끝난다(뒤는 무음).
  음악이 없어도 무음 AAC 트랙을 넣는다(앱들이 소리 트랙 없는 영상을 싫어함)
- 직접 찍은 영상(5단계): 장면이 영상 소재를 가리키면 사진 대신 그 영상의 start초부터 장면 길이만큼 쓴다(source_args·source_filter).
  세로 영상은 화면을 꽉 채우고, 가로 영상은 흐린 배경 위에 통째로. 영상이 장면보다 짧으면 마지막 프레임을 멈춰 채운다
- 소리 고르기(clips.sound): music(음악만) | mix(현장 소리 + 작은 음악) | live(현장 소리만). 현장 소리는 영상 장면의 소리를
  장면 자리에 맞춰 이어 붙인 트랙(live_command, 사진 장면은 무음)이다. 소리는 층(layer)으로 섞으므로 나중에 해설 음성도 층 하나로 더한다
"""

import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from app import drawing
from app.clips import effects as fx_rules
from app.clips import scenes as limits
from app.config import get_settings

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
    photo: Path  # 사진 파일, 또는 video면 바꾼 영상 파일(app/clips/media.py)
    text: str
    seconds: float
    video: bool = False
    start: float = 0.0  # 영상 시작 위치(초)
    duration: float = 0.0  # 영상 길이(초). 시작 위치를 이 안으로 맞춘다
    audio: bool = False  # 영상에 소리 트랙이 있는지
    tall: bool = True  # 세로 영상(꽉 채움). 가로 영상은 흐린 배경 위에 통째로
    chunks: tuple | None = None  # 목소리에 맞춘 자막 덩어리 ((시작, 끝, 글자), ...). 없으면 읽는 속도로
    ramp: bool = False  # 속도 변화(느리게 → 빠르게, 편집 효과). 영상 장면이고 현장 소리를 쓰지 않을 때만
    retime: tuple = ()  # 올린 조각을 장면 길이에 맞춘 매듭 ((원본 초, 화면 초), ...). 숏폼만 쓴다(shortform/clip_fit.py). 비면 원래 속도
    accent: tuple | None = None  # 강조 글자(==낱말==) 색 RGBA. 숏폼만 장면마다 정한다(없으면 자막 모양의 색)

    @property
    def video_start(self) -> float:
        """장면 길이만큼 쓸 수 있게 맞춘 시작 위치(영상이 짧으면 0, 남은 부분이 모자라면 앞으로 당긴다)."""
        if not self.video:
            return 0.0
        start = max(float(self.start or 0), 0.0)
        if self.duration > 0:
            start = min(start, max(self.duration - self.seconds, 0.0))
        return round(start, 3)


@dataclass(frozen=True)
class Look:
    """스타일과 스타일이 쓰는 글 정보. 기본 스타일은 style만 본다."""

    style: str = "basic"
    headline: str = ""  # 정보형 위 제목(큰 줄)
    subline: str = ""  # 정보형 위 작은 줄(지역·업종)
    store_name: str = ""
    area: str = ""
    store_info: tuple[tuple[str, str], ...] = ()  # (이름, 값) 업로드 때 적은 가게 정보만
    effects: fx_rules.Effects = field(default_factory=fx_rules.Effects)  # 편집 효과(기본 끔 = 예전 영상)
    captions: bool = True  # False면 장면 자막을 그리지 않는다(해설형의 CapCut용 영상. 인트로·아우트로 카드 글자는 남김)
    keywords: bool = False  # 해설형 장면에 핵심어(==)가 있는지(render가 채운다. 가라오케 그리는 방법이 바뀐다)


@dataclass(frozen=True)
class SceneJob:
    """장면 조각 하나를 만드는 데 필요한 것."""

    index: int
    count: int
    scene: SceneInput
    photo: Path  # 스타일이 준비한 사진(영상 장면이면 영상 파일 그대로)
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
        return (f"[0:v]loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB,crop=w={w}:h={h}:x='{x}':y=0,"
                f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[p]")
    z, x, y = motion
    return f"[0:v]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},setsar=1,format=yuv420p[p]"


# ---------- 직접 찍은 영상 ----------

def source_args(job: "SceneJob") -> list[str]:
    """장면 그림 입력(0번). 사진은 한 장, 영상은 시작 위치부터 장면 길이만큼만 읽는다."""
    if not job.scene.video:
        return ["-i", str(job.photo)]
    need = job.scene.retime[-1][0] if job.scene.retime else job.scene.seconds * (RAMP_INPUT if job.scene.ramp else 1.0)
    return ["-ss", f"{job.scene.video_start:.3f}", "-t", f"{need + 0.5:.3f}", "-i", str(job.photo)]


# 속도 변화: 앞 절반은 0.6배(느리게), 뒤 절반은 1.7배(빠르게). 원본은 장면 길이의 1.15배를 쓴다
RAMP_SLOW, RAMP_FAST = 0.6, 1.7
RAMP_INPUT = (RAMP_SLOW + RAMP_FAST) / 2


def ramp_filter(seconds: float) -> str:
    """원본 시각 T → 화면 시각: 처음 a초(원본)는 느리게, 그 뒤는 빠르게."""
    a = RAMP_SLOW * seconds / 2
    return (f"setpts='if(lt(T-STARTT,{a:.3f}),(T-STARTT)/{RAMP_SLOW},"
            f"{a:.3f}/{RAMP_SLOW}+(T-STARTT-{a:.3f})/{RAMP_FAST})/TB',")


def retime_filter(knots: tuple) -> str:
    """원본 시각 → 화면 시각을 매듭 사이마다 곧게 잇는다. 화면 시각이 같은 두 매듭 사이(덜어 낸 구간)의 화면은 버린다.
    먼저 30fps로 솎아 빨리 돌리는 조각도 크기 바꾸기는 장면 장수만큼만 한다."""
    pairs = [(a, b) for a, b in zip(knots, knots[1:]) if b[0] > a[0]]
    gone = "+".join(f"gt(t,{a[0]:.5f})*lt(t,{b[0]:.5f})" for a, b in pairs if b[1] <= a[1])
    moving = [(a, b) for a, b in pairs if b[1] > a[1]]
    lines = [f"{a[1]:.5f}+(T-{a[0]:.5f})*{(b[1] - a[1]) / (b[0] - a[0]):.7f}" for a, b in moving]
    expr = lines[-1]
    for (_, b), line in zip(reversed(moving[:-1]), reversed(lines[:-1])):
        expr = f"if(lte(T,{b[0]:.5f}),{line},{expr})"
    drop = f"select='not({gone})'," if gone else ""
    return f"settb=AVTB,setpts=PTS-STARTPTS,{drop}setpts='({expr})/TB',fps={FPS}:eof_action=pass,"  # pass: 끝에 겹친 마지막 화면을 버리지 않게


def video_chain(frames: int, width: int, height: int, fill: bool, ramp: bool = False, retime: tuple = ()) -> str:
    """[0:v](영상) 뒤에 붙일 필터: width×height로 맞추고 30fps, 모자라면 마지막 프레임을 멈춰 채운다.
    fill이면 가운데를 잘라 꽉 채우고, 아니면 흐린 배경 위에 통째로(가로 영상)."""
    pad = f"tpad=stop_mode=clone:stop_duration={frames / FPS + 1:.2f}"
    tail = f"fps={FPS},setsar=1,format=yuv420p,{pad},trim=end_frame={frames},setpts=PTS-STARTPTS"
    head = retime_filter(retime) if retime else ramp_filter(frames / FPS) if ramp else ""
    if fill:
        return (f"{head}scale={width}:{height}:force_original_aspect_ratio=increase:flags=bicubic,"
                f"crop={width}:{height},{tail}")
    return (f"{head}split=2[vb][vf];[vb]scale={width // 8}:{height // 8}:force_original_aspect_ratio=increase,"
            f"crop={width // 8}:{height // 8},boxblur=4:2,scale={width}:{height},eq=brightness=-0.12[vbg];"
            f"[vf]scale={width}:{round(height * 0.8)}:force_original_aspect_ratio=decrease:flags=bicubic[vfg];"
            f"[vbg][vfg]overlay=(W-w)/2:(H-h)/2,{tail}")


def is_tall(width: int, height: int) -> bool:
    """세로 영상(가로/세로 0.75 이하)인지. 크기를 모르면 세로로 본다(휴대폰 영상은 대부분 세로)."""
    return not (width > 0 and height > 0) or width / height <= PORTRAIT_MAX_RATIO


def source_filter(job: "SceneJob", frames: int, motion: tuple[str, str, str]) -> str:
    """[0:v] → [p](1080×1920, frames장). 사진은 photo_filter(확대·훑기), 영상은 video_chain."""
    if not job.scene.video:
        return photo_filter(job.photo, job.index, frames, motion)
    return f"[0:v]{video_chain(frames, WIDTH, HEIGHT, job.scene.tall, job.scene.ramp, job.scene.retime)}[p]"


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
        drawing.stroked_text(draw, (cx, y), line, font, fill=fill, anchor="mt", stroke_width=stroke, stroke_fill=INK)
    return top, top + height


def basic_end_theme():
    """기본형 끝 카드 모양: 예전 outro의 hook 글꼴(검은고딕)·검은 테두리 흰 글자, 꼬리 문구는 흰 상자(노란 상자 대신), 가운데 정렬."""
    from app.clips import end_card, richtext

    edge = dict(stroke=6, stroke_fill=INK)
    return end_card.Theme(
        align="center",  # 어둡게 까는 세기는 공통 값(end_card.SHADE_ALPHA)
        name=richtext.Ink("display", OUTRO_SIZE, 56, WHITE, gap=0.14, **edge),
        area=richtext.Ink("display", 56, 40, WHITE, gap=0.14, **edge),
        tag=richtext.Ink("strong", TAGLINE_SIZE, 42, INK, box=(255, 255, 255, 235), pad=(34, 20), radius=22),
        value_stroke=3,
    )


def draw_end_card(look: "Look", text: str, out: Path) -> None:
    """기본형 마지막 장면 그림(1080×1920, 투명): 화면을 어둡게 + 공통 끝 카드(이름·지역·정보 줄·'자세한 후기는 블로그에서' 상자)."""
    from app.clips import end_card

    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    card = end_card.drop_rows(look, text, look.store_info, shade=(0, 0, WIDTH, HEIGHT), region_top=SAFE_TOP,
                              region_bottom=HEIGHT - SAFE_BOTTOM, theme=basic_end_theme())
    end_card.paint(layer, card)
    layer.save(out, "PNG", optimize=False, compress_level=1)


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


def scene_command(ffmpeg: str, job: "SceneJob", caption: Path, out: Path) -> list[str]:
    """장면 하나를 영상 조각(소리 없음)으로 만드는 명령.

    장면마다 따로 만드는 까닭: 한 번에 모든 장면을 거르면 장면마다 필터 메모리(약 60MB)가 쌓이고, 겹쳐 바뀌기(xfade)는 다음 장면
    프레임을 미리 쌓아 30초 영상에서 ffmpeg가 700MB를 넘었다(워커 한도 1GB, 2026-12-03 시험). 조각으로 만들면 한 장면 몫(약 350MB)만 쓴다.
    장면 사이 전환은 앞 장면 끝과 다음 장면 처음을 DIP초씩 어둡게 하는 것으로 대신한다.
    """
    index, count = job.index, job.count
    frames = scene_frames(job.scene.seconds)
    fades = []
    if index > 0:
        fades.append(f"fade=t=in:st=0:d={DIP}")
    end = END_FADE if index == count - 1 else DIP
    fades.append(f"fade=t=out:st={max(frames / FPS - end, 0):.3f}:d={end}")
    graph = ";".join([
        source_filter(job, frames, _motion(index, frames)),
        # 사진·자막은 한 장씩만 읽고 필터(zoompan, loop)가 요청받을 때 프레임을 만든다(-loop 1로 읽으면 미리 풀어 쌓는다)
        f"[1:v]format=rgba,loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB,fade=t=in:st=0.15:d=0.35:alpha=1[c]",
        f"[p][c]overlay=0:0:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS," + ",".join(fades) + "[v]",
    ])
    return [*ffmpeg_head(ffmpeg), *source_args(job), "-i", str(caption), "-filter_complex", graph, *segment_tail(frames, out)]


class BasicStyle:
    """기본(1단계 영상 그대로): 천천히 확대·이동, 장면 사이 짧게 어두워지기, 아래쪽 자막 상자."""

    name = "basic"

    def __init__(self, look: "Look"):
        self.look = look
        self.fonts = _fonts()

    prepare_photo = staticmethod(prepare_photo)

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        caption = job.workdir / f"caption-{job.index}.png"
        kind = scene_kind(job.index, job.count)
        if kind == "outro":  # 마지막 장면은 공통 끝 카드(2026-12-13 사용자 결정: 모든 형에 끝 카드, 모양은 형마다)
            draw_end_card(self.look, job.scene.text, caption)
        else:
            draw_caption(job.scene.text, kind, caption, self.fonts)
        out = job.workdir / f"scene-{job.index}.mp4"
        return scene_command(ffmpeg, job, caption, out)


def style_renderer(look: "Look"):
    """스타일 이름 → 장면 조각을 만드는 객체. 모르는 이름은 기본."""
    if look.style == "shorts":
        from app.clips.style_shorts import ShortsStyle

        return ShortsStyle(look)
    if look.style == "info":
        from app.clips.style_info import InfoStyle

        return InfoStyle(look)
    if look.style == "story":
        from app.clips.style_story import StoryStyle

        return StoryStyle(look)
    if look.style == "explain":  # 숏폼 해설형(app/clips/style_explain.py)
        from app.clips.style_explain import ExplainStyle

        return ExplainStyle(look)
    return BasicStyle(look)


SOUNDS = ("music", "mix", "live")
MIX_MUSIC_VOLUME = 0.3  # 현장 소리 + 음악일 때 음악 크기(현장 소리가 들리게)
LIVE_FADE = 0.06  # 장면 사이 소리가 툭 끊기지 않게 장면 끝을 아주 짧게 줄였다 키운다


def live_command(ffmpeg: str, scenes: list[SceneInput], out: Path) -> list[str] | None:
    """현장 소리 트랙(48kHz 스테레오 wav): 영상 장면은 그 영상의 소리를 장면 자리에, 사진 장면·소리 없는 영상은 무음.
    영상 소리가 하나도 없으면 None(만들 것 없음)."""
    if not any(scene.video and scene.audio for scene in scenes):
        return None
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    parts = []
    for index, scene in enumerate(scenes):
        seconds = scene_frames(scene.seconds) / FPS
        if scene.video and scene.audio:
            cmd += ["-ss", f"{scene.video_start:.3f}", "-t", f"{seconds + 0.2:.3f}", "-i", str(scene.photo)]
            stream = f"[{index}:a]"
        else:
            cmd += ["-f", "lavfi", "-t", f"{seconds:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            stream = f"[{index}:a]"
        fade_at = max(seconds - LIVE_FADE, 0)
        parts.append(
            f"{stream}aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=0:{seconds:.4f},"
            f"asetpts=PTS-STARTPTS,afade=t=in:d={LIVE_FADE},afade=t=out:st={fade_at:.4f}:d={LIVE_FADE}[a{index}]"
        )
    joined = "".join(f"[a{index}]" for index in range(len(scenes)))
    graph = ";".join([*parts, f"{joined}concat=n={len(scenes)}:v=0:a=1[a]"])
    return cmd + ["-filter_complex", graph, "-map", "[a]", "-c:a", "pcm_s16le", str(out)]


VOICE_MUSIC_VOLUME = 0.5  # 목소리가 있을 때 음악은 더 작게(말할 때는 sidechaincompress가 한 번 더 낮춘다)


def final_command(ffmpeg: str, list_file: Path, total: float, music: Path | None, out: Path,
                  live: Path | None = None, sound: str = "music", voice: Path | None = None) -> list[str]:
    """조각을 다시 인코딩하지 않고 이어 붙이고(concat demuxer, -c:v copy) 소리를 넣는다.

    소리는 층으로 섞는다: 현장 소리(sound가 mix·live이고 트랙이 있을 때), 음악(music·mix이고 고른 음악이 있을 때).
    둘 다 없으면 무음 트랙. 나중에 해설 음성은 여기에 층 하나(현장 소리처럼 장면 자리에 맞춘 트랙)로 더하면 된다.
    """
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "concat", "-safe", "0", "-i", str(list_file)]
    layers: list[str] = []  # 필터 조각, 끝 이름은 [l0], [l1] ...
    inputs = 1
    use_live = live is not None and sound in ("mix", "live")
    use_music = music is not None and sound in ("music", "mix")
    if use_live:
        cmd += ["-i", str(live)]
        layers.append(f"[{inputs}:a]loudnorm=I=-16:TP=-2:LRA=11,aresample=48000,"
                      f"aformat=sample_fmts=fltp:channel_layouts=stereo[l{len(layers)}]")
        inputs += 1
    if use_music:
        fade_at = max(total - FADE_OUT, 0)
        volume = f",volume={MIX_MUSIC_VOLUME}" if use_live else ""
        cmd += ["-i", str(music)]
        layers.append(
            f"[{inputs}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,loudnorm=I=-18:TP=-2:LRA=11,"
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,afade=t=in:d=0.5,"
            f"afade=t=out:st={fade_at:.3f}:d={FADE_OUT}{volume}[l{len(layers)}]"
        )
        inputs += 1
    if voice is not None:
        # 목소리(6단계): 맨 위 층. 배경(현장 소리·음악)은 목소리가 나올 때 sidechaincompress로 낮춘다(ducking)
        cmd += ["-i", str(voice)]
        voice_chain = (f"[{inputs}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                       f"loudnorm=I=-15:TP=-1.5:LRA=11,aresample=48000")
        inputs += 1
        if layers:
            names = "".join(f"[l{index}]" for index in range(len(layers)))
            bg = (f"{names}amix=inputs={len(layers)}:duration=longest:normalize=0,volume={VOICE_MUSIC_VOLUME}[bg]"
                  if len(layers) > 1 else f"{names}volume={VOICE_MUSIC_VOLUME}[bg]")
            graph = ";".join([
                *layers, bg, f"{voice_chain},asplit=2[vo][vk]",
                "[bg][vk]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[bgd]",
                f"[bgd][vo]amix=inputs=2:duration=longest:normalize=0,apad,atrim=0:{total:.3f}[a]",
            ])
        else:
            graph = f"{voice_chain},apad,atrim=0:{total:.3f}[a]"
        cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[a]"]
    elif layers:
        names = "".join(f"[l{index}]" for index in range(len(layers)))
        mix = f"{names}amix=inputs={len(layers)}:duration=longest:normalize=0," if len(layers) > 1 else f"{names}anull,"
        graph = ";".join([*layers, f"{mix}apad,atrim=0:{total:.3f}[a]"])
        cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", f"{inputs}:a"]
    return cmd + [
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-t", f"{total:.3f}", "-movflags", "+faststart", "-f", "mp4", str(out),  # 임시 이름(.part)이라 형식을 적는다
    ]


_PEAK_KB = [0]  # 지금 render·convert 한 번 동안 잰 ffmpeg 한 번의 최대 메모리(KB)


def reset_peak() -> None:
    _PEAK_KB[0] = 0


def measured_peak_mb() -> float:
    return round(_PEAK_KB[0] / 1024, 1)


def _wait4(pid: int):
    """그 프로세스 하나의 (상태, rusage). 테스트가 가짜로 바꾼다."""
    _, status, usage = os.wait4(pid, 0)
    return status, usage


def run_measured(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    """subprocess.run(capture_output, text)과 같지만 그 프로세스 하나의 최대 메모리를 잰다(리눅스 wait4).
    예전에 쓴 RUSAGE_CHILDREN은 워커가 켜진 뒤 끝난 모든 자식(썸네일·ffprobe·claude -p 포함)의 최댓값이라
    작업마다 같은 값이 찍혔다(2026-12-06 운영 실측 327MB). Windows에는 wait4가 없어 0으로 둔다."""
    if not hasattr(os, "wait4"):
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    timed_out = threading.Event()

    def kill():
        timed_out.set()
        proc.kill()

    chunks = {"out": b"", "err": b""}

    def drain(name, pipe):  # 두 출력을 따로 읽어 버퍼가 차서 멈추지 않게(communicate는 프로세스를 거둬 wait4를 못 씀)
        chunks[name] = pipe.read()
        pipe.close()

    readers = [threading.Thread(target=drain, args=("out", proc.stdout), daemon=True),
               threading.Thread(target=drain, args=("err", proc.stderr), daemon=True)]
    for reader in readers:
        reader.start()
    timer = threading.Timer(timeout, kill)
    timer.start()
    try:
        status, usage = _wait4(proc.pid)
    finally:
        timer.cancel()
    for reader in readers:
        reader.join()
    proc.returncode = os.waitstatus_to_exitcode(status)
    out, err = chunks["out"], chunks["err"]
    if timed_out.is_set():
        raise subprocess.TimeoutExpired(cmd, timeout)
    _PEAK_KB[0] = max(_PEAK_KB[0], int(usage.ru_maxrss))
    return subprocess.CompletedProcess(cmd, proc.returncode, out.decode("utf-8", "replace"),
                                       err.decode("utf-8", "replace"))


def _run(cmd: list[str], deadline: float, music: Path | None) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(cmd, 0)
    proc = run_measured(cmd, remaining)
    if proc.returncode != 0:
        tail = " ".join((proc.stderr or "").strip()[-400:].split())
        if music is not None and str(music) in cmd and (
            "Invalid data" in tail or "could not find codec" in tail.lower() or "Error opening input" in tail
        ):
            raise RenderError("음악 파일을 읽지 못했어요. 다른 음악을 고르거나 '음악 없음'으로 다시 만들어 주세요.")
        raise RenderError(f"영상을 만들다가 ffmpeg 오류가 났어요. (원문: {tail})")


# ---------- 편집 효과(app/clips/effects.py) ----------

XFADE = {"slideleft": "slideleft", "slideup": "slideup", "zoomin": "zoomin", "whip": "slideleft"}


def with_effects(ffmpeg: str, scenes: list[SceneInput], fx: fx_rules.Effects, music: Path | None, sound: str,
                 voice: Path | None, workdir: Path) -> list[SceneInput]:
    """박자 맞춤(음악이 있고 목소리가 없을 때), 속도 변화(영상 장면, 현장 소리를 안 쓸 때)를 장면에 얹는다."""
    if fx.speed and sound == "music":
        scenes = [replace(s, ramp=True) if s.video else s for s in scenes]
    if fx.beat and music is not None and voice is None and len(scenes) > 1:
        from app.clips import beats

        total = sum(s.seconds for s in scenes)
        times = beats.onsets(ffmpeg, music, total + 1, workdir / "music.raw")
        snapped = beats.snap([s.seconds for s in scenes], times)
        scenes = [replace(s, seconds=sec) for s, sec in zip(scenes, snapped)]
    return scenes


def _last_frame(previous: Path, deadline: float) -> Path:
    """앞 장면 조각의 마지막 프레임(전환에 쓴다)."""
    still = previous.with_suffix(".last.jpg")
    ffmpeg = shutil.which(get_settings().ffmpeg_bin) or "ffmpeg"
    _run([*ffmpeg_head(ffmpeg), "-sseof", "-0.2", "-i", str(previous), "-update", "1", "-q:v", "3", str(still)],
         deadline, None)
    return still


def one_decoder_thread(cmd: list[str]) -> list[str]:
    """입력마다 디코더 스레드를 하나로(기본은 CPU 수만큼 프레임을 쌓아 둠). 6영상 견본에서 장면 하나 peak 약 90MB 줄고 시간은 같다."""
    out: list[str] = []
    for index, arg in enumerate(cmd):
        if arg == "-i" and not (index >= 2 and cmd[index - 2] == "-threads"):
            out += ["-threads", "1"]
        out.append(arg)
    return out


def decorate(cmd: list[str], job: "SceneJob", fx: fx_rules.Effects, previous: Path | None, deadline: float) -> list[str]:
    """스타일이 만든 장면 명령의 끝([v])에 효과를 잇는다: 펀치인, 색감, 글리치·번쩍임, 앞 장면에서 넘어오는 전환.
    장면을 하나씩 따로 그리는 방식은 그대로라 효과가 늘어도 ffmpeg 하나가 드는 메모리는 비슷하다."""
    transition = fx_rules.transition_for(fx, job.index, job.count) if previous is not None else None
    kind, seconds = transition or ("", 0.0)
    post: list[str] = []
    if fx.punch and job.index > 0:  # 장면 시작에 10% 당겼다가 0.3초 동안 풀기
        post.append("scale=w='2*trunc(iw*(1+0.10*max(0,1-t/0.3))/2)':h=-2:eval=frame,"
                    f"crop={WIDTH}:{HEIGHT},setsar=1")
    color = fx_rules.color_filter(fx.color)
    if color:
        post.append(color)
    if kind == "glitch":
        post.append("rgbashift=rh=-18:bh=18:gv=6:enable='lt(t,0.15)',noise=alls=35:allf=t:enable='lt(t,0.1)'")
    elif kind == "flash":
        post.append(f"fade=t=in:st=0:d={seconds:.3f}:color=white")
    if not post and kind not in XFADE:
        return cmd
    at = cmd.index("-filter_complex")
    graph = cmd[at + 1]
    if not graph.endswith("[v]"):
        return cmd  # 모르는 모양은 손대지 않는다
    graph = graph[:-3] + "[fx0]"
    label = "fx0"
    if post:
        graph += f";[fx0]{','.join(post)},format=yuv420p[fx1]"
        label = "fx1"
    extra: list[str] = []
    if kind in XFADE:
        number = sum(1 for arg in cmd[:at] if arg == "-i")
        still = _last_frame(previous, deadline)
        extra = ["-loop", "1", "-framerate", str(FPS), "-t", f"{seconds:.3f}", "-i", str(still)]
        graph += (f";[{number}:v]scale={WIDTH}:{HEIGHT},setsar=1,format=yuv420p,fps={FPS},settb=1/{FPS}[pv]"
                  f";[{label}]fps={FPS},settb=1/{FPS}[cur];[pv][cur]xfade=transition={XFADE[kind]}:duration={seconds:.3f}:offset=0")
        if kind == "whip":  # 빠르게 밀면서 가로로 흐리게
            graph += f",avgblur=sizeX=40:sizeY=1:enable='lt(t,{seconds:.3f})'"
        graph += "[fx2]"
        label = "fx2"
    graph += f";[{label}]null[v]"
    return [*cmd[:at], *extra, "-filter_complex", graph, *cmd[at + 2:]]


def render(scenes: list[SceneInput], music: Path | None, out: Path, workdir: Path, look: Look | None = None,
           sound: str = "music", voice: Path | None = None) -> RenderResult:
    """장면 표로 영상을 만든다. workdir에 사진·자막 그림과 장면 조각을 두고 out에 MP4를 쓴다.
    sound: music | mix | live(현장 소리는 영상 장면의 소리)."""
    if not scenes:
        raise RenderError("장면이 없어 영상을 만들 수 없어요.")
    look = look or Look()
    if look.style == "story":  # 핵심어가 있는 영상은 가라오케를 핵심어와 헷갈리지 않게 그린다(style_story._pieces)
        look = replace(look, keywords=any(limits.has_marks(scene.text) for scene in scenes))
    else:  # 자막 끊는 표시(/)는 해설형만 쓴다. 다른 스타일은 글자로 나오지 않게 지운다
        scenes = [replace(scene, text=limits.strip_breaks(scene.text)) for scene in scenes]
    settings = get_settings()
    ffmpeg = shutil.which(settings.ffmpeg_bin)
    if ffmpeg is None:
        raise RenderError("서버에 ffmpeg가 없어 영상을 만들 수 없어요. 서버 이미지를 새로 만들어야 해요.")
    started = time.monotonic()
    deadline = started + settings.clip_render_timeout_seconds
    reset_peak()
    workdir.mkdir(parents=True, exist_ok=True)
    style = style_renderer(look)
    fx = look.effects
    try:
        scenes = with_effects(ffmpeg, scenes, fx, music, sound, voice, workdir)
    except subprocess.TimeoutExpired:
        raise RenderError("음악 박자를 찾다가 시간이 다 됐어요. 다시 해 주세요.")
    prepared: dict[Path, Path] = {}
    segments: list[Path] = []
    # 해설형 끝 카드처럼 스타일이 마지막 장면 뒤에 더 붙이는 시간(없으면 0)
    extra = getattr(style, "extra_seconds", None)
    frames = [scene_frames(scene.seconds + (extra(index, len(scenes)) if extra else 0.0))
              for index, scene in enumerate(scenes)]
    total = round(sum(frames) / FPS, 3)
    try:
        for index, scene in enumerate(scenes):
            source = scene.photo  # 영상 장면은 바꾼 영상을 그대로 읽는다
            if not scene.video:
                if scene.photo not in prepared:
                    target = workdir / f"photo-{len(prepared)}.jpg"
                    style.prepare_photo(scene.photo, target)
                    prepared[scene.photo] = target
                source = prepared[scene.photo]
            job = SceneJob(index=index, count=len(scenes), scene=scene, photo=source,
                           start=sum(frames[:index]) / FPS, total=total, workdir=workdir)
            cmd = one_decoder_thread(decorate(style.segment(ffmpeg, job), job, fx,
                                              segments[-1] if segments else None, deadline))
            _run(cmd, deadline, None)
            segments.append(Path(cmd[-1]))
        list_file = workdir / "scenes.txt"
        list_file.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in segments), encoding="utf-8")
        live = None
        if sound in ("mix", "live"):
            live_cmd = live_command(ffmpeg, scenes, workdir / "live.wav")
            if live_cmd is not None:
                _run(live_cmd, deadline, None)
                live = workdir / "live.wav"
        _run(final_command(ffmpeg, list_file, total, music, out, live, sound, voice), deadline, music)
    except subprocess.TimeoutExpired:
        raise RenderError(f"영상 만들기가 {settings.clip_render_timeout_seconds}초 안에 끝나지 않았어요. 장면을 줄여 다시 해 주세요.")
    if not out.is_file() or out.stat().st_size == 0:
        raise RenderError("영상 파일이 만들어지지 않았어요. 다시 해 주세요.")
    return RenderResult(
        path=out, seconds=total, bytes=out.stat().st_size, elapsed=time.monotonic() - started,
        peak_mb=measured_peak_mb(),
    )
