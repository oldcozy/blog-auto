"""숏폼 해설형(키 `explain`, 숏폼 1단계 #5, docs/tasks/shortform-design.md 3-2 '고쳐 쓸 것').

해설형(style_story.py)에서 가게 요소를 뺀 것이다. 기존 `story`(블로그 클립)는 건드리지 않고 그림 도구(photo_cuts·chunk_png·_pieces)만
물려받는다.
- 위 고정 제목·끝 가게 카드('자세한 후기는 블로그에서')가 없다. 대신 마지막 NOTICE_SECONDS초에 아래쪽 작은 안내
  '출처는 설명란 · AI로 만든 영상'(영상 길이는 늘지 않는다)
- 자막(레퍼런스 10편 실측, 이슈 #67 [메인] 12-21): 화면 높이 55~60% 가운데(CAPTION_CENTER), 흰 굵은 글씨 + 검은 테두리
  (자막 모양 outline = 검은고딕), 한 번에 한두 낱말(pair_text). 시간은 목소리 낱말 시각(voice.align → SceneInput.chunks),
  목소리가 없으면 읽는 속도(scenes.caption_chunks). 핵심어(==)는 강조 색
- 영상 조각(사용자가 Flow 등에서 만든 장면 영상)은 잘라 컷을 내지 않고 처음부터 장면 길이만큼 그대로(render.video_chain).
  원래 소리는 쓰지 않는다(숏폼 render가 sound=music·audio=False로 부른다)
- 그림은 해설형처럼 컷마다 다른 구도로 천천히 확대·이동. 글자 카드는 확대·컷 없이 그대로(글자가 잘리지 않게).
  카드인지는 숏폼 render가 장면 kind(card)로 정해 작업 폴더에 CARD_PREFIX 이름으로 둔 파일인지로 안다(올린 그림은 작업 폴더 밖이라
  이름이 같아도 카드가 아니다)
- 주석(이슈 #91): 숏폼 render가 그림·카드 장면의 주석 계획(app/ai/shortform.plan_annotations)을 작업 폴더에
  MARKS_PREFIX<장면 순번>.json으로 두면, 그 장면은 컷 대신 focus 쪽으로 천천히 다가가는 한 컷(레퍼런스 컷 4~5초)이 되고
  그 위에 빨간 표시(동그라미·화살표·빨간 띠 흰 글씨 라벨·숫자 올라가기)가 at초에 0.3초 동안 나타난다. 동그라미·화살표는
  카메라를 따라 그림 속 대상에 붙어 있고(overlay 식), 라벨·숫자는 나타난 자리에 멈춘다. 자막 띠(CAPTION_CENTER ± 띠 절반)와
  겹치지 않게 카메라·화살표 방향·라벨 자리를 고르고, 맞출 수 없는 표시는 버린다. 표시는 작은 PNG + overlay라 메모리가
  거의 늘지 않고, 장면 하나의 ffmpeg 입력은 INPUTS_MAX개까지(넘치는 표시는 버린다). 영상 조각 장면에는 넣지 않는다
"""

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from app import drawing
from app.clips import captions, richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, PAN_MAX_RATIO, PORTRAIT_MAX_RATIO, SAFE_BOTTOM, SAFE_LEFT, SOURCE_SCALE, TEXT_WIDTH, WIDTH, Look,
    SceneJob, ffmpeg_head, scene_frames, segment_tail, source_args, source_filter,
)
from app.clips.style_story import CAPTION_BAND, StoryStyle, photo_cuts

logger = logging.getLogger("worker")

STYLE = "explain"
CAPTION_KEY = "outline"  # 기본 자막 모양: 흰 굵은 글씨 + 검은 테두리(captions.py)
CAPTION_CENTER = round(HEIGHT * 0.575)  # 약 1104(화면 높이 55~60% 가운데). 띠 954~1254는 아래 안전 영역(1520) 안
PAIR_SYLLABLES = 6  # 이웃 두 낱말을 합쳐도 이 음절 이하면 한 덩어리(넘으면 한 낱말씩)

NOTICE_TEXT = "출처는 설명란 · AI로 만든 영상"
NOTICE_SECONDS = 2.0
NOTICE_FADE = 0.3
NOTICE_BAND = 120  # 안내 그림 높이(1080×NOTICE_BAND)
NOTICE_TOP = HEIGHT - SAFE_BOTTOM - NOTICE_BAND  # 1400: 아래 안전 영역 바로 위
END_FADE = 0.4

CARD_PREFIX = "sf-card-"  # 숏폼 render가 글자 카드(kind=card)를 작업 폴더에 둘 때 쓰는 이름 앞부분


def card_path(workdir: Path, n: int) -> Path:
    return Path(workdir) / f"{CARD_PREFIX}{n}.png"


def is_card(path: Path, workdir: Path) -> bool:
    """숏폼 render가 작업 폴더에 둔 글자 카드인지(올린 파일은 작업 폴더 밖에 있다)."""
    path = Path(path)
    return path.name.startswith(CARD_PREFIX) and path.parent.resolve() == Path(workdir).resolve()


def pair_text(text: str) -> str:
    """장면 글자를 한두 낱말 덩어리로 끊는다(' / '). 이미 있는 끊는 표시는 지키고 그 안에서만 이웃 낱말을 짝짓는다.
    강조(==)는 낱말마다 다시 감싼다(scenes.word_groups). 두 낱말짜리 핵심어(==백 년==)는 나누지 않고 한 덩어리로.
    voice.align·caption_chunks가 이 끊음을 그대로 따른다."""
    pieces: list[str] = []
    for group in limits.word_groups(text):
        marked = [limits.has_marks(word) for word in group]
        at = 0
        while at < len(group):
            phrase = at + 1 < len(group) and marked[at] and marked[at + 1]
            next_is_phrase = at + 2 < len(group) and marked[at + 1] and marked[at + 2]
            if phrase or (at + 1 < len(group) and not next_is_phrase
                          and limits.syllables(group[at] + group[at + 1]) <= PAIR_SYLLABLES):
                pieces.append(f"{group[at]} {group[at + 1]}")
                at += 2
            else:
                pieces.append(group[at])
                at += 1
    return " / ".join(pieces)


def caption_look(look: Look) -> captions.CaptionLook:
    """고른 자막 모양(효과 JSON의 caption), 없거나 모르면 outline."""
    key = captions.ALIASES.get(look.effects.caption, look.effects.caption)
    return captions.LOOKS.get(key, captions.LOOKS[CAPTION_KEY])


def notice_ink() -> richtext.Ink:
    """끝 안내 글자: 해설형 끝 블로그 안내와 같은 작은 크기. 가운뎃점(·)이 있는 나눔바른고딕(clean)으로."""
    return captions.tag_ink(captions.LOOKS["clean"])


# ---------- 주석(이슈 #91) ----------

MARKS_PREFIX = "sf-marks-"  # 숏폼 render가 장면 순번(0부터)별 주석 계획을 작업 폴더에 둘 때 쓰는 이름 앞부분
INPUTS_MAX = 24  # 장면 하나 ffmpeg 입력 상한(그림 1 + 자막 조각 + 끝 안내 + 표시). 넘치는 표시는 버린다
RED = (230, 28, 34, 255)  # 레퍼런스 빨강
SHADE = (0, 0, 0, 110)  # 밝은 그림 위에서도 보이게 아주 옅은 그림자
MARK_APPEAR = 0.3  # 나타나기(초)
SLIDE = 48  # 화살표·라벨이 나타나며 미끄러지는 거리(px)
COUNT_SECONDS, COUNT_STEPS = 0.8, 12  # 숫자 올라가기
CIRCLE_RADIUS, CIRCLE_WIDTH = 120, 12
ARROW_LENGTH, ARROW_WIDTH, ARROW_HEAD, ARROW_GAP = 230, 16, 58, 18
LABEL_INK = richtext.Ink("display", 58, 40, captions.WHITE, box=RED, pad=(24, 12), radius=8)
COUNTER_INK = richtext.Ink("display", 92, 56, captions.WHITE, box=RED, pad=(28, 12), radius=10)
LABEL_WIDTH = 520
EASE_SECONDS = 0.8  # focus 쪽으로 다가가는 시간(그 뒤로는 아주 천천히 DRIFT만큼 더)
DRIFT = 0.03
ZOOM_LIMIT = 1.6  # 자막 띠를 피하려고 더 다가갈 때의 상한(ai.shortform.FOCUS_ZOOM_MAX와 같다)
REGION_W, REGION_H = round(WIDTH * SOURCE_SCALE), round(HEIGHT * SOURCE_SCALE)  # zoompan이 보는 그림(1620×2880)
EDGE = 24  # 화면 좌우 끝 여유
MARK_TOP = 140  # 표시가 올라가도 되는 가장 위(화면 맨 위 상태 표시줄 피함)
MARK_BOTTOM = HEIGHT - SAFE_BOTTOM  # 1520: 아래 앱 단추 자리 위
BAND_MARGIN = 16
BAND_TOP = round(CAPTION_CENTER - CAPTION_BAND / 2) - BAND_MARGIN
BAND_BOTTOM = round(CAPTION_CENTER + CAPTION_BAND / 2) + BAND_MARGIN
_CANVAS = 1400  # 표시 하나를 그릴 임시 캔버스(대상 자리가 가운데)
# 화살표가 대상에 다가오는 방향(꼬리 → 끝): 위 왼쪽·위 오른쪽·아래 왼쪽·아래 오른쪽·왼쪽·오른쪽 차례로 맞춰 본다
ARROW_DIRECTIONS = ((1, 1), (-1, 1), (1, -1), (-1, -1), (1, 0), (-1, 0))


def marks_path(workdir: Path, index: int) -> Path:
    return Path(workdir) / f"{MARKS_PREFIX}{index}.json"


def write_marks(workdir: Path, index: int, photo: Path, plan: dict) -> None:
    """숏폼 render가 장면 순번 index(0부터)의 주석 계획을 작업 폴더에 둔다(그림 이름을 같이 적어 엉뚱한 장면에 붙지 않게)."""
    data = {"photo": Path(photo).name, "focus": plan.get("focus"), "marks": list(plan.get("marks") or [])}
    marks_path(workdir, index).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


LAST_SEGMENT = "sf-last-segment.json"  # 마지막으로 만든(만들던) 장면 조각과 표시 수


def last_segment(workdir: Path) -> int | None:
    """장면 조각을 만들다 렌더가 실패했을 때 그 장면 순번(표시를 그린 장면일 때만). 조각을 다 만든 뒤(이어 붙이기,
    scenes.txt가 있음)의 실패나 표시 없는 장면이면 None. render는 장면마다 segment → ffmpeg 차례로 부른다."""
    workdir = Path(workdir)
    if (workdir / "scenes.txt").exists():
        return None
    try:
        data = json.loads((workdir / LAST_SEGMENT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("marks"):
        return None
    index = data.get("index")
    return index if isinstance(index, int) else None


def read_marks(job: SceneJob) -> dict | None:
    """이 장면의 주석 계획(없거나 그림이 다르면 None). 영상 조각 장면은 늘 None."""
    if job.scene.video:
        return None
    path = marks_path(job.workdir, job.index)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("photo") != Path(job.scene.photo).name:
        return None
    if not data.get("focus") and not data.get("marks"):
        return None
    return data


def picture_point(size: tuple[int, int], fx: float, fy: float, prepared_width: int = REGION_W) -> tuple[float, float]:
    """원래 그림(방향 바로잡은 크기 size)의 비율 좌표 → render.prepare_photo가 만든 그림의 픽셀 좌표(같은 규칙으로 계산).
    어느 규칙으로 맞췄는지는 만든 그림의 폭(prepared_width)으로 가린다(작게 연 size의 비율은 경계 0.75·2.0 근처에서 어긋날 수 있다)."""
    ow, oh = size
    ratio = ow / oh
    w, h = REGION_W, REGION_H
    if prepared_width > w + 1:  # 높이 2880, 폭은 비율대로(통째로) → 가로로 훑을 넓은 그림
        return fx * prepared_width, fy * h
    if ratio < (PORTRAIT_MAX_RATIO + PAN_MAX_RATIO) / 2:  # ImageOps.fit(가운데 기준 잘라 꽉 채움)
        scale = max(w / ow, h / oh)
        return fx * ow * scale - (ow * scale - w) / 2, fy * oh * scale - (oh * scale - h) / 2
    # 너무 납작한 그림: 흐린 배경 위 가운데에 통째로(폭 w, 높이 0.8h 안)
    scale = min(w / ow, round(h * 0.8) / oh)
    fw, fh = round(ow * scale), round(oh * scale)
    return (w - fw) // 2 + fx * fw, (h - fh) // 2 + fy * fh


@dataclass
class Camera:
    """focus 쪽으로 다가가는 한 컷: zoompan이 보는 그림(REGION 크기, 넓은 그림은 crop_x부터 잘라 씀)의 확대·위치.
    z(n) = (1 + (zoom - 1)·s(n))·(1 + DRIFT·n/frames), 가운데는 (0.5, 0.5)에서 (cx, cy)로 s(n)만큼(s = smoothstep, EASE_SECONDS).
    같은 식을 zoompan(on)과 overlay(n)에 써서 표시가 그림 속 대상에 붙어 다닌다."""

    frames: int
    zoom: float = 1.0
    cx: float = 0.5
    cy: float = 0.5
    crop_x: int | None = None  # 넓은 그림이면 잘라 쓸 왼쪽(0이어도 자른다), 화면 비율 그림이면 None
    still: bool = False  # 글자 카드: 움직이지 않음

    @property
    def ease(self) -> int:
        return max(1, min(round(EASE_SECONDS * FPS), self.frames // 2))

    def _s(self, n: float) -> float:
        u = min(max(n / self.ease, 0.0), 1.0)
        return u * u * (3 - 2 * u)

    def state(self, n: float) -> tuple[float, float, float]:
        """(배율, 왼쪽, 위) — 그림 픽셀."""
        if self.still:
            return 1.0, 0.0, 0.0
        s = self._s(n)
        z = (1 + (self.zoom - 1) * s) * (1 + DRIFT * n / max(self.frames, 1))
        cx, cy = 0.5 + (self.cx - 0.5) * s, 0.5 + (self.cy - 0.5) * s
        vw, vh = REGION_W / z, REGION_H / z
        return z, min(max(cx * REGION_W - vw / 2, 0.0), REGION_W - vw), min(max(cy * REGION_H - vh / 2, 0.0), REGION_H - vh)

    def screen(self, px: float, py: float, n: float) -> tuple[float, float]:
        """그림 픽셀(잘라 쓴 뒤) → 화면 좌표."""
        z, left, top = self.state(n)
        k = z * WIDTH / REGION_W
        return (px - left) * k, (py - top) * k

    def exprs(self, var: str) -> tuple[str, str, str]:
        """(배율, 왼쪽, 위) ffmpeg 식. var는 zoompan이면 on, overlay면 OVERLAY_FRAME(t·FPS)."""
        if self.still:
            return "1", "0", "0"
        u = f"min(max({var}/{self.ease},0),1)"
        s = f"(({u})*({u})*(3-2*({u})))"
        z = f"((1+{self.zoom - 1:.4f}*{s})*(1+{DRIFT}*{var}/{max(self.frames, 1)}))"
        left = f"clip(({0.5:.4f}+{self.cx - 0.5:.4f}*{s})*{REGION_W}-{REGION_W}/{z}/2,0,{REGION_W}-{REGION_W}/{z})"
        top = f"clip(({0.5:.4f}+{self.cy - 0.5:.4f}*{s})*{REGION_H}-{REGION_H}/{z}/2,0,{REGION_H}-{REGION_H}/{z})"
        return z, left, top

    def screen_exprs(self, px: float, py: float, var: str) -> tuple[str, str]:
        z, left, top = self.exprs(var)
        k = f"({z}*{WIDTH / REGION_W:.6f})"
        return f"(({px:.2f}-{left})*{k})", f"(({py:.2f}-{top})*{k})"

    def source(self) -> str:
        """[0:v](준비한 그림) → [p]."""
        z, left, top = self.exprs("on")
        crop = f"crop={REGION_W}:{REGION_H}:{self.crop_x}:0," if self.crop_x is not None else ""
        return (f"[0:v]{crop}zoompan=z='{z}':x='{left}':y='{top}':d={self.frames}:s={WIDTH}x{HEIGHT}:fps={FPS},"
                f"setsar=1,format=yuv420p[p]")


@dataclass
class Sprite:
    """표시 그림 하나. anchor = 그림 안에서 대상 자리(화살표 끝·동그라미 가운데)."""

    image: Image.Image
    anchor: tuple[int, int]

    def box(self, x: float, y: float) -> tuple[float, float, float, float]:
        """대상이 화면 (x, y)에 있을 때 그림이 차지하는 자리."""
        left, top = x - self.anchor[0], y - self.anchor[1]
        return left, top, left + self.image.width, top + self.image.height


def fits(box: tuple[float, float, float, float]) -> bool:
    """화면 안(좌우 EDGE, 위 MARK_TOP·아래 MARK_BOTTOM)이고 자막 띠와 겹치지 않는지."""
    x0, y0, x1, y1 = box
    if x0 < EDGE or x1 > WIDTH - EDGE or y0 < MARK_TOP or y1 > MARK_BOTTOM:
        return False
    return y1 <= BAND_TOP or y0 >= BAND_BOTTOM


def _cropped(layer: Image.Image, center: int) -> Sprite:
    bbox = layer.getbbox() or (center, center, center + 1, center + 1)
    return Sprite(layer.crop(bbox), (center - bbox[0], center - bbox[1]))


def _shaded(layer: Image.Image, paint) -> Image.Image:
    """paint로 그린 모양 아래 옅은 그림자를 깔아 밝은 그림에서도 보이게."""
    shade = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    paint(ImageDraw.Draw(shade), SHADE)
    shade = shade.filter(ImageFilter.GaussianBlur(5))
    layer.alpha_composite(shade, (0, 4))
    paint(ImageDraw.Draw(layer), RED)
    return layer


def text_tag(text: str, ink: richtext.Ink = LABEL_INK) -> Image.Image:
    """흰 글씨 빨간 띠 한 줄(딱 맞게 자른 RGBA)."""
    layer = Image.new("RGBA", (LABEL_WIDTH + 200, ink.size * 3), (0, 0, 0, 0))
    lines, face = richtext.fit_ink(text, ink, LABEL_WIDTH, 1)
    height = richtext.ink_height(lines, face, ink)
    richtext.paint_block(layer, lines, face, layer.width / 2, (layer.height - height) / 2, ink)
    return layer.crop(layer.getbbox() or (0, 0, 1, 1))


def _paste_tag(layer: Image.Image, tag: Image.Image, cx: float, cy: float) -> None:
    layer.alpha_composite(tag, (round(cx - tag.width / 2), round(cy - tag.height / 2)))


def circle_sprites(text: str) -> list[Sprite]:
    """빨간 테두리 동그라미(+ 글자가 있으면 아래, 안 맞으면 위에 라벨)."""
    variants = (1, -1) if text else (0,)
    sprites = []
    for side in variants:
        c = _CANVAS // 2
        layer = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))
        r = CIRCLE_RADIUS
        _shaded(layer, lambda d, color: d.ellipse((c - r, c - r, c + r, c + r), outline=color, width=CIRCLE_WIDTH))
        if text:
            tag = text_tag(text)
            _paste_tag(layer, tag, c, c + side * (r + 14 + tag.height / 2))
        sprites.append(_cropped(layer, c))
    return sprites


def arrow_sprite(text: str, direction: tuple[int, int]) -> Sprite:
    """direction 쪽(꼬리 → 끝)으로 대상을 가리키는 빨간 화살표. 끝은 대상에서 ARROW_GAP 떨어진다. 글자는 꼬리 너머에."""
    dx, dy = direction
    norm = math.hypot(dx, dy)
    ux, uy = dx / norm, dy / norm
    c = _CANVAS // 2
    tip = (c - ux * ARROW_GAP, c - uy * ARROW_GAP)
    tail = (tip[0] - ux * ARROW_LENGTH, tip[1] - uy * ARROW_LENGTH)
    neck = (tip[0] - ux * ARROW_HEAD, tip[1] - uy * ARROW_HEAD)
    half = ARROW_HEAD * 0.55
    head = [tip, (neck[0] - uy * half, neck[1] + ux * half), (neck[0] + uy * half, neck[1] - ux * half)]
    layer = Image.new("RGBA", (_CANVAS, _CANVAS), (0, 0, 0, 0))

    def paint(d, color):
        d.line([tail, neck], fill=color, width=ARROW_WIDTH)
        d.ellipse((tail[0] - ARROW_WIDTH / 2, tail[1] - ARROW_WIDTH / 2, tail[0] + ARROW_WIDTH / 2,
                   tail[1] + ARROW_WIDTH / 2), fill=color)
        d.polygon(head, fill=color)

    _shaded(layer, paint)
    if text:
        tag = text_tag(text)
        reach = abs(ux) * tag.width / 2 + abs(uy) * tag.height / 2 + 10  # 꼬리 너머로 띠 절반만큼
        _paste_tag(layer, tag, tail[0] - ux * reach, tail[1] - uy * reach)
    return _cropped(layer, c)


def counter_frames(text: str) -> tuple[list[Image.Image], tuple[int, int]] | None:
    """숫자 올라가기 칸들(0 → 값, COUNT_STEPS칸, 끝으로 갈수록 느리게)과 칸 크기. 숫자가 없으면 None."""
    from app.ai.shortform import counter_value

    parsed = counter_value(text)
    if parsed is None:
        return None
    head, value, decimals, tail = parsed
    comma = "," in text
    cells = []
    for k in range(COUNT_STEPS):
        p = k / (COUNT_STEPS - 1)
        shown = value * (1 - (1 - p) ** 3)
        number = f"{shown:,.{decimals}f}" if comma else f"{shown:.{decimals}f}"
        cells.append(text_tag(f"{head}{number}{tail}", COUNTER_INK))
    w = max(cell.width for cell in cells)
    h = max(cell.height for cell in cells)
    framed = []
    for cell in cells:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(cell, ((w - cell.width) // 2, (h - cell.height) // 2))
        framed.append(canvas)
    return framed, (w, h)


def place_static(width: int, height: int, x: float, y: float) -> tuple[int, int] | None:
    """라벨·숫자(멈춰 있는 표시) 자리: 대상 (x, y) 가운데, 화면 안으로 밀고 자막 띠와 겹치면 띠 위(대상이 띠 위쪽이면)
    또는 아래로 옮긴다. 둘 다 안 되면 None."""
    left = min(max(x - width / 2, EDGE), WIDTH - EDGE - width)
    top = min(max(y - height / 2, MARK_TOP), MARK_BOTTOM - height)
    if fits((left, top, left + width, top + height)):
        return round(left), round(top)
    above, below = BAND_TOP - height, BAND_BOTTOM
    order = (above, below) if y < CAPTION_CENTER else (below, above)
    for candidate in order:
        if fits((left, candidate, left + width, candidate + height)):
            return round(left), round(candidate)
    return None


@dataclass
class PlacedMark:
    kind: str
    at: float
    image: Image.Image | None = None  # 동그라미·화살표·라벨
    anchor: tuple[int, int] = (0, 0)
    point: tuple[float, float] = (0.0, 0.0)  # 동그라미·화살표: 그림 픽셀(카메라를 따라감)
    spot: tuple[int, int] = (0, 0)  # 라벨·숫자: 화면 왼쪽 위(멈춤)
    slide: tuple[int, int] = (0, 0)  # 나타나며 이 방향으로 SLIDE만큼 미끄러져 들어온다
    cells: list = field(default_factory=list)  # 숫자 칸들
    cell: tuple[int, int] = (0, 0)


def _frame_of(at: float, camera: Camera) -> int:
    return min(round(at * FPS), camera.frames - 1)


def _anchored_ok(sprite: Sprite, point: tuple[float, float], camera: Camera, at: float) -> bool:
    """카메라를 따라가는 표시가 나타난 때와 장면 끝에 모두 화면 안·자막 띠 밖인지."""
    return all(fits(sprite.box(*camera.screen(*point, n))) for n in (_frame_of(at, camera), camera.frames - 1))


def _choose(anchored: list[tuple[dict, tuple[float, float], list[Sprite]]], camera: Camera) -> list[Sprite] | None:
    chosen = []
    for mark, point, sprites in anchored:
        sprite = next((sp for sp in sprites if _anchored_ok(sp, point, camera, mark["at"])), None)
        if sprite is None:
            return None
        chosen.append(sprite)
    return chosen


def _grid(want: float) -> list[float]:
    return sorted((k / 20 for k in range(21)), key=lambda value: (abs(value - want), value))


def plan_camera(frames: int, focus: dict | None, anchored: list, still: bool, crop_x: int | None,
                want: tuple[float, float]) -> tuple[Camera, list[Sprite], list]:
    """자막 띠를 피하는 카메라와 표시 모양을 고른다. 맞는 것이 없으면 뒤의 표시부터 하나씩 버린다.
    (카메라, 고른 모양들, 남은 표시들)."""
    zoom = 1.0 if still else float((focus or {}).get("zoom") or 1.0)
    zooms = [zoom] if still else [round(zoom + 0.1 * k, 2) for k in range(7) if zoom + 0.1 * k <= ZOOM_LIMIT + 1e-6]
    centers = [(0.5, 0.5)] if still else sorted(
        ((cx, cy) for cy in _grid(want[1]) for cx in _grid(want[0])),
        key=lambda c: (abs(c[0] - want[0]) + abs(c[1] - want[1]), c))
    kept = list(anchored)
    while True:
        for z in zooms:
            for cx, cy in centers:
                camera = Camera(frames, z, cx, cy, crop_x, still)
                chosen = _choose(kept, camera)
                if chosen is not None:
                    return camera, chosen, kept
        if not kept:
            return Camera(frames, zoom, want[0], want[1], crop_x, still), [], []
        kept = kept[:-1]


def prepare_marks(job: SceneJob, plan: dict, frames: int, card: bool) -> tuple[Camera, list[PlacedMark]]:
    """주석 계획 → 카메라와 놓을 표시들(맞출 수 없는 표시는 버린다)."""
    try:
        size = drawing.open_photo(job.scene.photo, 512).size
    except drawing.PHOTO_ERRORS:
        size = (REGION_W, REGION_H)
    with Image.open(job.photo) as prepared:
        prepared_width = prepared.width
    focus = plan.get("focus") if isinstance(plan.get("focus"), dict) else None
    marks = [m for m in plan.get("marks") or [] if isinstance(m, dict)]
    fx, fy = (focus["x"], focus["y"]) if focus else (
        (sum(m["x"] for m in marks) / len(marks), sum(m["y"] for m in marks) / len(marks)) if marks else (0.5, 0.5))
    focus_px = picture_point(size, fx, fy, prepared_width)
    crop_x = None
    if prepared_width > REGION_W + 1:  # 넓은 그림: focus 둘레를 화면 비율로 잘라 쓴다(왼쪽 끝 0이어도 자른다)
        crop_x = round(min(max(focus_px[0] - REGION_W / 2, 0), prepared_width - REGION_W))
    shift = crop_x or 0
    want = (min(max((focus_px[0] - shift) / REGION_W, 0.0), 1.0), min(max(focus_px[1] / REGION_H, 0.0), 1.0))
    anchored, loose = [], []
    for mark in marks:
        px, py = picture_point(size, mark["x"], mark["y"], prepared_width)
        point = (px - shift, py)
        if not (0 <= point[0] <= REGION_W and 0 <= point[1] <= REGION_H):
            continue  # 잘라 낸 부분에 있는 대상
        text = str(mark.get("text") or "")
        if mark["type"] == "circle":
            anchored.append((mark, point, circle_sprites(text)))
        elif mark["type"] == "arrow":
            anchored.append((mark, point, [arrow_sprite(text, d) for d in ARROW_DIRECTIONS]))
        else:
            loose.append((mark, point))
    camera, sprites, kept = plan_camera(frames, focus, anchored, card, crop_x, want)
    placed = []
    for (mark, point, _), sprite in zip(kept, sprites):
        slide = (0, 0)
        if mark["type"] == "arrow":  # 꼬리 쪽에서 대상 쪽으로 미끄러져 들어온다
            tip = sprite.anchor
            cx, cy = sprite.image.width / 2, sprite.image.height / 2
            norm = math.hypot(tip[0] - cx, tip[1] - cy) or 1
            slide = (round((tip[0] - cx) / norm * SLIDE), round((tip[1] - cy) / norm * SLIDE))
        placed.append(PlacedMark(mark["type"], mark["at"], sprite.image, sprite.anchor, point, slide=slide))
    for mark, point in loose:
        sx, sy = camera.screen(*point, _frame_of(mark["at"], camera))
        if mark["type"] == "counter":
            made = counter_frames(str(mark.get("text") or ""))
            if made is None:
                continue
            cells, (w, h) = made
            spot = place_static(w, h, sx, sy)
            if spot is not None:
                placed.append(PlacedMark("counter", mark["at"], spot=spot, cells=cells, cell=(w, h), slide=(0, -SLIDE // 2)))
            continue
        tag = text_tag(str(mark.get("text") or ""))
        spot = place_static(tag.width, tag.height, sx, sy)
        if spot is not None:
            placed.append(PlacedMark("label", mark["at"], tag, spot=spot, slide=(0, -SLIDE // 2)))
    placed.sort(key=lambda m: m.at)
    return camera, placed


# overlay에서 zoompan의 on(0부터)과 같은 프레임 번호. overlay의 n은 ffmpeg 6.1에서 첫 프레임이 1이라 한 프레임 앞선다
OVERLAY_FRAME = f"(t*{FPS})"


def mark_filters(mark: PlacedMark, number: int, png: Path, camera: Camera, current: str, loop: str
                 ) -> tuple[list[str], list[str], str]:
    """표시 하나의 (입력, 필터 줄들, 다음 이름). 나타나기: 알파 0 → 1(MARK_APPEAR초) + 미끄러져 들어오기."""
    at = mark.at
    grow = f"(1-min(max((t-{at:.3f})/{MARK_APPEAR},0),1))"
    fade = f"fade=t=in:st={at:.3f}:d={MARK_APPEAR}:alpha=1"
    if mark.kind == "counter":
        strip = Image.new("RGBA", (mark.cell[0], mark.cell[1] * len(mark.cells)), (0, 0, 0, 0))
        for k, cell in enumerate(mark.cells):
            strip.alpha_composite(cell, (0, k * mark.cell[1]))
        strip.save(png, "PNG", compress_level=1)
        step = COUNT_SECONDS / (len(mark.cells) - 1)
        last = len(mark.cells) - 1
        pick = f"crop={mark.cell[0]}:{mark.cell[1]}:0:'{mark.cell[1]}*min(max(floor((t-{at:.3f})/{step:.4f}),0),{last})'"
        chain = f"[{number}:v]format=rgba,{loop},{pick},{fade}[m{number}]"
    else:
        mark.image.save(png, "PNG", compress_level=1)
        chain = f"[{number}:v]format=rgba,{loop},{fade}[m{number}]"
    if mark.kind in ("circle", "arrow"):
        x, y = camera.screen_exprs(*mark.point, OVERLAY_FRAME)
        x, y = f"{x}-{mark.anchor[0]}", f"{y}-{mark.anchor[1]}"
    else:
        x, y = str(mark.spot[0]), str(mark.spot[1])
    if mark.slide != (0, 0):
        x = f"{x}-{mark.slide[0]}*{grow}"
        y = f"{y}-{mark.slide[1]}*{grow}"
    after = f"k{number}"
    overlay = f"[{current}][m{number}]overlay=x='{x}':y='{y}':shortest=1:enable='gte(t,{at:.3f})'[{after}]"
    return ["-i", str(png)], [chain, overlay], after


class ExplainStyle(StoryStyle):
    name = STYLE

    def __init__(self, look: Look):
        self.look = look
        self.cap = caption_look(look)
        self.small_title, self.big_title = "", []  # 위 고정 제목 없음

    def extra_seconds(self, index: int, count: int) -> float:
        return 0.0  # 끝 카드 없음(안내는 마지막 장면 위에 겹친다)

    def top_png(self, out: Path) -> bool:
        return False

    def notice_png(self, out: Path) -> None:
        """끝 안내 그림(1080×NOTICE_BAND, 투명), 가운데."""
        layer = Image.new("RGBA", (WIDTH, NOTICE_BAND), (0, 0, 0, 0))
        ink = notice_ink()
        lines, face = richtext.fit_ink(NOTICE_TEXT, ink, TEXT_WIDTH, 1)
        height = richtext.ink_height(lines, face, ink)
        richtext.paint_block(layer, lines, face, SAFE_LEFT + TEXT_WIDTH / 2, (NOTICE_BAND - height) / 2, ink)
        layer.save(out, "PNG", compress_level=1)

    def chunks(self, job: SceneJob, seconds: float) -> list[tuple[float, float, str]]:
        if job.scene.chunks is not None:
            return list(job.scene.chunks)
        return limits.caption_chunks(pair_text(job.scene.text), seconds)

    def _first(self, job: SceneJob, frames: int, camera: Camera | None = None) -> str:
        """[0:v] → [p]: 영상 조각은 그대로, 글자 카드는 확대·컷 없이 멈춘 그림, 주석 계획이 있는 그림은 focus 쪽 한 컷,
        그 밖의 그림은 해설형 컷."""
        if job.scene.video:
            return source_filter(job, frames, ("1", "0", "0"))
        if is_card(job.scene.photo, job.workdir):
            return (f"[0:v]loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB,"
                    f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[p]")
        if camera is not None:
            return camera.source()
        return photo_cuts(job, frames, self.look.effects.zoom)

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        frames = scene_frames(job.scene.seconds)
        seconds = frames / FPS
        loop = f"loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB"
        last_scene = job.index == job.count - 1
        captions_list = []  # (그림, 시작, 끝, 마지막까지)
        if self.look.captions:
            for chunk_index, (start, end, text) in enumerate(self.chunks(job, seconds), start=1):
                last = end >= seconds - 0.1
                for piece, (png_text, scale, a, b, reading) in enumerate(self._pieces(text, start, end), start=1):
                    png = job.workdir / f"chunk-{job.index}-{chunk_index}-{piece}.png"
                    self.chunk_png(png_text, png, scale, reading)
                    captions_list.append((png, a, b, last and b >= end - 1e-6))
        camera, inputs, mark_parts, current = None, [], [], "p"
        plan = read_marks(job)
        if plan is not None:
            try:
                camera, marks = prepare_marks(job, plan, frames, is_card(job.scene.photo, job.workdir))
                room = max(INPUTS_MAX - 1 - len(captions_list) - (1 if last_scene else 0), 0)
                if len(marks) > room:
                    logger.info(f"shortform marks trimmed for scene {job.index + 1}: {len(marks)} → {room} (input cap)")
                    marks = marks[:room]
                for k, mark in enumerate(marks, start=1):  # 표시는 자막 아래 층
                    more, lines, current = mark_filters(mark, k, job.workdir / f"mark-{job.index}-{k}.png", camera,
                                                        current, loop)
                    inputs += more
                    mark_parts += lines
            except Exception as exc:  # 주석은 덤: 못 그리면 지금처럼(컷 + 자막만)
                logger.warning(f"shortform marks skipped for scene {job.index + 1}: {exc}")
                camera, inputs, mark_parts, current = None, [], [], "p"
        try:  # 렌더가 이 장면에서 실패하면 표시 때문인지 가린다(shortform.render.marks_failure)
            (job.workdir / LAST_SEGMENT).write_text(
                json.dumps({"index": job.index, "marks": len(inputs) // 2 + (camera is not None)}), encoding="utf-8")
        except OSError:
            pass
        parts = [self._first(job, frames, camera), *mark_parts]
        number = len(inputs) // 2
        top = round(CAPTION_CENTER - CAPTION_BAND / 2)
        for png, a, b, to_end in captions_list:
            number += 1
            inputs += ["-i", str(png)]
            until = f"gte(t,{a:.3f})" if to_end else f"between(t,{a:.3f},{b:.3f})"
            parts.append(f"[{number}:v]format=rgba,{loop}[c{number}]")
            parts.append(f"[{current}][c{number}]overlay=0:{top}:shortest=1:enable='{until}'[o{number}]")
            current = f"o{number}"
        if last_scene:  # 끝 안내: 영상 마지막 NOTICE_SECONDS초(장면이 더 짧으면 장면 처음부터)
            number += 1
            png = job.workdir / f"notice-{job.index}.png"
            self.notice_png(png)
            inputs += ["-i", str(png)]
            at = max(seconds - NOTICE_SECONDS, 0.0)
            parts.append(f"[{number}:v]format=rgba,{loop},fade=t=in:st={at:.3f}:d={NOTICE_FADE}:alpha=1[n]")
            parts.append(f"[{current}][n]overlay=0:{NOTICE_TOP}:shortest=1:enable='gte(t,{at:.3f})'[on]")
            current = "on"
        end = f",fade=t=out:st={max(seconds - END_FADE, 0):.3f}:d={END_FADE}" if last_scene else ""
        parts.append(f"[{current}]format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{end}[v]")
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *source_args(job), *inputs, "-filter_complex", ";".join(parts),
                *segment_tail(frames, out)]
