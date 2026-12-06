"""쇼츠 자막형(키 `shorts`, docs/tasks/clips.md '스타일'·'담백하게').

4단계(2026-12-04 사용자 의견 "너무 과장스러워", 실제 쇼츠 5편 관찰)로 효과를 빼고 담백하게 바꿨다.
- 사진은 화면 가득. 장면 사이는 효과 없이 바로 바뀌고, 장면 안에서는 아주 느린 확대 또는 가로 훑기(정사각·가로 사진)만
- 자막: 작은 흰 글자(나눔스퀘어 Bold) + 반투명 어두운 둥근 띠, 화면 가운데보다 조금 아래. 한 장면 자막은 한 번에 보인다.
  강조 색은 쓰지 않는다(`==` 표시가 남아 있으면 지우고 그린다)
- 위 고정 제목(선택, clips.headline = '작은 줄\\n큰 줄'): 띠 없이 흰 글자 + 옅은 그림자, 영상 내내 같은 자리. 비면 안 그린다
- 마지막 장면: 가게 이름·지역 + '자세한 후기는 블로그에서'(같은 띠 모양)

장면마다 자막 그림(위 제목 포함) 한 장을 겹친다. 한 장면 몫만 메모리에 올리는 것은 기본 스타일과 같다.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from app.clips import richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, SAFE_LEFT, SAFE_TOP, TEXT_WIDTH, WIDTH, Look, SceneJob, ffmpeg_head, prepare_photo, scene_frames,
    scene_kind, segment_tail, source_args, source_filter,
)

WHITE = (255, 255, 255, 255)
SHADOW = (0, 0, 0, 255)

# 자막 모양: "band"(반투명 어두운 둥근 띠 + 흰 글자) | "shadow"(흰 글자 + 옅은 그림자). 견본 두 장을 비교해 띠로 골랐다
# (밝은 사진·흰 접시 위에서도 읽히고, 실제 쇼츠에서도 흔한 모양)
CAPTION_LOOK = "band"
BAND = (0, 0, 0, 150)
BAND_PAD = (26, 14)
BAND_RADIUS = 18
CENTER_Y = 1190  # 자막 덩어리 가운데(화면 가운데 960과 아래 안전 영역 1520 사이)
CAPTION_SIZE, CAPTION_MIN = 54, 40
HOOK_SIZE, HOOK_MIN = 62, 44  # 첫 장면은 조금만 크게
MAX_WIDTH = TEXT_WIDTH - 2 * BAND_PAD[0]

# 위 고정 제목
TOP_Y = SAFE_TOP + 24
TOP_SMALL_SIZE = 42
TOP_BIG_SIZE, TOP_BIG_MIN = 86, 56
TOP_GAP = 16

# 마지막 장면
OUTRO_NAME_SIZE, OUTRO_NAME_MIN = 80, 52
OUTRO_AREA_SIZE, TAGLINE_SIZE = 46, 40
OUTRO_TOP = 760

ZOOM = 1.04  # 세로 사진의 아주 느린 확대·축소 폭
END_FADE = 0.45


def _shadowed(layer: Image.Image, paint, radius: int = 6, alpha: float = 0.8, offset: int = 3) -> None:
    """paint(draw, fill)로 그린 글자에 옅은 그림자를 깔고 흰 글자를 얹는다."""
    ink = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    paint(ImageDraw.Draw(ink), SHADOW)
    ink = ink.filter(ImageFilter.GaussianBlur(radius))
    if alpha != 1.0:
        ink.putalpha(ink.getchannel("A").point(lambda a: round(a * alpha)))
    layer.alpha_composite(ink, (0, offset))
    paint(ImageDraw.Draw(layer), WHITE)


class ShortsStyle:
    name = "shorts"
    prepare_photo = staticmethod(prepare_photo)  # 화면 가득(정사각·가로 사진은 가로로 훑기)

    def __init__(self, look: Look, caption_look: str = CAPTION_LOOK):
        self.look = look
        self.caption_look = caption_look
        self.strong = richtext.strong_font()
        self.display = richtext.display_font()
        self.small_title, self.big_title = limits.top_title_parts(look.headline)

    # ---------- 그림 ----------

    def _top_title(self, layer: Image.Image) -> None:
        """위 고정 제목: 작은 줄 + 큰 줄(두 줄까지). 둘 다 비면 그리지 않는다."""
        if not self.small_title and not self.big_title:
            return
        cx = SAFE_LEFT + TEXT_WIDTH / 2
        top = TOP_Y
        blocks = []
        if self.small_title:
            lines, face = richtext.fit(self.small_title, self.strong, TEXT_WIDTH, TOP_SMALL_SIZE, 30, 1)
            blocks.append((lines, face, top, 0.1))
            top += richtext.block_height(lines, face, 0.1) + TOP_GAP
        if self.big_title:
            lines, face = richtext.fit("\n".join(self.big_title), self.display, TEXT_WIDTH, TOP_BIG_SIZE, TOP_BIG_MIN, 2,
                                       self.strong)
            blocks.append((lines, face, top, 0.08))

        def paint(draw, fill):
            for lines, face, y, gap in blocks:
                richtext.draw_block(draw, lines, face, cx, y, fill=fill, accent=fill, gap=gap)

        _shadowed(layer, paint, radius=7, alpha=0.85)

    def _caption(self, layer: Image.Image, text: str, size: int, min_size: int, center_y: float = CENTER_Y) -> None:
        """작은 자막 한 덩어리(최대 2줄). band면 뒤에 반투명 둥근 띠, shadow면 옅은 그림자."""
        parts = [part for part in limits.strip_marks(text).split("\n") if part.strip()]
        if len(parts) > 2:  # 예전 숏폼 대본(3구절)은 한 줄로 모아 두 줄 안에 다시 나눈다
            parts = [" ".join(parts)]
        lines, face = richtext.fit("\n".join(parts), self.strong, MAX_WIDTH, size, min_size, 2)
        height = richtext.block_height(lines, face, 0.22)
        top = center_y - height / 2
        cx = SAFE_LEFT + TEXT_WIDTH / 2
        if self.caption_look == "band":
            draw = ImageDraw.Draw(layer)
            widest = max(face.width(line) for line in lines)
            draw.rounded_rectangle(
                (cx - widest / 2 - BAND_PAD[0], top - BAND_PAD[1], cx + widest / 2 + BAND_PAD[0],
                 top + height + BAND_PAD[1] + face.size * 0.1),
                radius=BAND_RADIUS, fill=BAND,
            )
            richtext.draw_block(draw, lines, face, cx, top, fill=WHITE, accent=WHITE, gap=0.22)
            return
        _shadowed(layer, lambda draw, fill: richtext.draw_block(draw, lines, face, cx, top, fill=fill, accent=fill,
                                                                gap=0.22), radius=4, alpha=0.9, offset=2)

    def caption_png(self, text: str, kind: str, out: Path) -> None:
        """장면 하나의 그림(1080×1920, 투명): 위 제목 + 자막. kind: hook | body | outro."""
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        if kind == "outro":
            layer.paste((0, 0, 0, 80), (0, 0, WIDTH, HEIGHT))  # 글자가 읽히게 사진을 아주 조금만 어둡게
        self._top_title(layer)
        if kind == "outro":
            self._outro(layer, text)
        elif kind == "hook":
            self._caption(layer, text, HOOK_SIZE, HOOK_MIN)
        else:
            self._caption(layer, text, CAPTION_SIZE, CAPTION_MIN)
        layer.save(out, "PNG", compress_level=1)

    def _outro(self, layer: Image.Image, text: str) -> None:
        """마지막 장면: 가게 이름 · 지역(그림자 글자) + '자세한 후기는 블로그에서'(자막과 같은 띠)."""
        plain = limits.strip_marks(text)
        name, area = (plain.split(" · ", 1) + [""])[:2] if " · " in plain and "\n" not in plain else (plain, "")
        cx = SAFE_LEFT + TEXT_WIDTH / 2
        name_lines, name_face = richtext.fit(name, self.strong, TEXT_WIDTH, OUTRO_NAME_SIZE, OUTRO_NAME_MIN, 2)
        bottom = OUTRO_TOP + richtext.block_height(name_lines, name_face, 0.12)
        area_lines, area_face = [], None
        if area:
            area_lines, area_face = richtext.fit(area, self.strong, TEXT_WIDTH, OUTRO_AREA_SIZE, 30, 1)
            area_top = bottom + 24
            bottom = area_top + richtext.block_height(area_lines, area_face, 0.1)

        def paint(draw, fill):
            richtext.draw_block(draw, name_lines, name_face, cx, OUTRO_TOP, fill=fill, accent=fill, gap=0.12)
            if area_face:
                richtext.draw_block(draw, area_lines, area_face, cx, area_top, fill=fill, accent=fill)

        _shadowed(layer, paint)
        tag = richtext.Face(self.strong, TAGLINE_SIZE)
        self._caption(layer, limits.OUTRO_TAGLINE, TAGLINE_SIZE, TAGLINE_SIZE, bottom + 60 + tag.size / 2)

    # ---------- 장면 조각 ----------

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        frames = scene_frames(job.scene.seconds)
        caption = job.workdir / f"caption-{job.index}.png"
        self.caption_png(job.scene.text, scene_kind(job.index, job.count), caption)
        p = f"(on/{max(frames - 1, 1)})"
        # 세로 사진: 아주 느리게 확대(짝수 장면)·축소(홀수 장면). 정사각·가로 사진은 photo_filter가 가로로 훑는다
        z = f"1+{ZOOM - 1:.3f}*{p}" if job.index % 2 == 0 else f"{ZOOM:.3f}-{ZOOM - 1:.3f}*{p}"
        motion = (z, "(iw-iw/zoom)/2", "(ih-ih/zoom)/2")
        effects = ""
        if job.index == job.count - 1:
            effects = f",fade=t=out:st={max(frames / FPS - END_FADE, 0):.3f}:d={END_FADE}"
        graph = ";".join([
            source_filter(job, frames, motion),  # 직접 찍은 영상 장면은 영상 그대로
            f"[1:v]format=rgba,loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB[c]",
            f"[p][c]overlay=0:0:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{effects}[v]",
        ])
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *source_args(job), "-i", str(caption), "-filter_complex", graph,
                *segment_tail(frames, out)]
