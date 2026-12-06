"""정보형(위 제목 고정, docs/tasks/clips.md '스타일').

배치(1080×1920, 안전 영역 위 250·아래 400·좌우 150):
- 위 제목 띠(250~540): 작은 줄(지역·업종, 노랑) + 큰 줄(위 제목, 흰 글자·강조 노랑). 영상 내내 그대로(장면 전환에도 안 깜빡임)
- 가운데 사진: 1:1(1080×1080, 위 560~아래 1640). 사진 안에서만 천천히 확대·이동. 아래 400px 영역에 걸치는 것은 사진뿐
- 아래 자막: 사진 아래쪽(아래 끝 1490)에 걸쳐서, 사진 아래쪽을 어둡게 깔고 흰 글자·강조 노랑
- 바탕은 어두운 색. 장면 사이는 사진만 바탕색으로 짧게 어두워졌다 밝아진다(제목 띠는 그대로)
- 마지막 장면: 사진 위에 가게 정보 카드(가게 이름, 지역, 업로드 때 적은 주소·영업시간·전화) + '자세한 후기는 블로그에서'
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from app import drawing
from app.clips import richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, SAFE_BOTTOM, SAFE_LEFT, SAFE_TOP, SOURCE_SCALE, TEXT_WIDTH, WIDTH, Look, RenderError, SceneJob,
    _motion, ffmpeg_head, scene_frames, scene_kind, segment_tail, source_args, video_chain,
)

BG = (14, 14, 14)
BG_HEX = "0x0E0E0E"
WHITE = (255, 255, 255, 255)
MUTED = (200, 200, 200, 255)
INK = (17, 17, 17, 255)
ACCENT = (255, 214, 0, 255)

BAND_TOP, BAND_BOTTOM = SAFE_TOP + 10, 540
PHOTO_Y, PHOTO_SIZE = 560, WIDTH  # 1:1
CAPTION_BOTTOM = HEIGHT - SAFE_BOTTOM - 30  # 1490
SHADE_TOP = 1180  # 사진 아래쪽 어둡게 시작
SUB_SIZE, HEAD_SIZE, HEAD_MIN = 44, 96, 56
CAPTION_SIZE, CAPTION_MIN, CAPTION_STROKE = 74, 44, 5
ZOOM = 1.08
DIP = 0.25
END_FADE = 0.6


def subline_for(look: Look) -> str:
    return " ".join((look.subline or look.area).split())


class InfoStyle:
    name = "info"

    def __init__(self, look: Look):
        self.look = look
        self.display = richtext.display_font()
        self.strong = richtext.strong_font()
        self.caption = richtext.caption_font()  # 자막·작은 줄(도현)
        self.frame_png: Path | None = None

    @staticmethod
    def prepare_photo(path: Path, out: Path) -> None:
        """사진을 정사각형(1620×1620, zoompan 입력)으로 가운데를 잘라 맞춘다."""
        size = round(PHOTO_SIZE * SOURCE_SCALE)
        try:
            photo = drawing.open_photo(path, size * 2)
        except drawing.PHOTO_ERRORS as exc:
            raise RenderError(f"사진 파일을 열지 못했어요({path.name}). 글에서 사진을 확인해 주세요.") from exc
        ImageOps.fit(photo, (size, size), Image.Resampling.LANCZOS).save(out, "JPEG", quality=90)

    # ---------- 그림 ----------

    def draw_frame(self, out: Path) -> None:
        """영상 내내 그대로인 층: 위 제목 띠 + 사진 아래쪽 그늘(자막이 읽히게)."""
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        cx = SAFE_LEFT + TEXT_WIDTH / 2
        headline = self.look.headline or self.look.store_name or " "
        sub = subline_for(self.look)
        head_lines, head_face = richtext.fit(headline, self.display, TEXT_WIDTH, HEAD_SIZE, HEAD_MIN, 2, self.strong)
        head_h = richtext.block_height(head_lines, head_face, 0.08)
        sub_face = richtext.Face(self.caption, SUB_SIZE, self.strong)
        sub_lines, sub_face = (richtext.fit(sub, self.caption, TEXT_WIDTH, SUB_SIZE, 30, 1, self.strong) if sub
                               else ([], sub_face))
        gap = 22 if sub_lines else 0
        total = (SUB_SIZE + gap if sub_lines else 0) + head_h
        top = BAND_TOP + (BAND_BOTTOM - BAND_TOP - total) / 2
        if sub_lines:
            richtext.draw_block(draw, sub_lines, sub_face, cx, top, fill=ACCENT, accent=ACCENT)
            top += SUB_SIZE + gap
        richtext.draw_block(draw, head_lines, head_face, cx, top, fill=WHITE, accent=ACCENT, gap=0.08)
        shade_h = PHOTO_Y + PHOTO_SIZE - SHADE_TOP
        shade = Image.new("L", (1, shade_h))
        shade.putdata([round(215 * (y / shade_h) ** 1.3) for y in range(shade_h)])
        layer.paste((*BG, 255), (0, SHADE_TOP, WIDTH, SHADE_TOP + shade_h), shade.resize((WIDTH, shade_h)))
        layer.save(out, "PNG", compress_level=1)

    def caption_png(self, text: str, out: Path) -> None:
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        lines, face = richtext.fit(text, self.caption, TEXT_WIDTH - 2 * CAPTION_STROKE, CAPTION_SIZE, CAPTION_MIN, 2,
                                   self.strong)
        height = richtext.block_height(lines, face, 0.16)
        richtext.draw_block(ImageDraw.Draw(layer), lines, face, SAFE_LEFT + TEXT_WIDTH / 2, CAPTION_BOTTOM - height,
                            fill=WHITE, accent=ACCENT, stroke=CAPTION_STROKE, gap=0.16)
        layer.save(out, "PNG", compress_level=1)

    def card_png(self, text: str, out: Path, info: tuple[tuple[str, str], ...]) -> None:
        """마지막 장면 가게 정보 카드. 업로드 때 적은 값만 쓴다(없으면 이름·지역만). 넘치면 RenderError."""
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        layer.paste((*BG, 185), (0, PHOTO_Y, WIDTH, PHOTO_Y + PHOTO_SIZE))
        plain = limits.strip_marks(text)
        name = self.look.store_name or plain.split(" · ")[0]
        area = self.look.area or (plain.split(" · ", 1)[1] if " · " in plain else "")
        left, width = SAFE_LEFT, TEXT_WIDTH
        name_lines, name_face = richtext.fit(name, self.display, width, 92, 56, 2, self.strong)
        rows = []
        for label, value in info[:3]:
            value_lines, value_face = richtext.fit(" ".join(value.split()), self.strong, width - 170, 38, 30, 2)
            rows.append((label, value_lines, value_face))
        label_face = richtext.Face(self.strong, 34)
        area_face = richtext.Face(self.strong, 46)
        tag_face = richtext.Face(self.strong, 42)
        # 높이를 먼저 재서 사진 칸 가운데(아래 끝은 자막 선)에 놓는다
        heights = [richtext.block_height(name_lines, name_face, 0.08)]
        if area:
            heights.append(18 + 46)
        heights.append(40 + 3)  # 구분선
        heights += [28 + richtext.block_height(lines, face, 0.25) for _, lines, face in rows]
        heights.append(60 + 42 + 40)  # 꼬리 문구 상자
        top = max(PHOTO_Y + 40, PHOTO_Y + (CAPTION_BOTTOM + 10 - PHOTO_Y - sum(heights)) / 2)
        _, y = richtext.draw_block(draw, name_lines, name_face, left, top, fill=WHITE, accent=ACCENT, gap=0.08,
                                   align="left")
        if area:
            richtext.draw_line(draw, left, y + 18, area, area_face, fill=ACCENT, accent=ACCENT, align="left")
            y += 18 + 46
        y += 40
        draw.rectangle((left, y, left + width, y + 2), fill=(255, 255, 255, 120))
        y += 3
        for label, lines, face in rows:
            y += 28
            richtext.draw_line(draw, left, y + 2, label, label_face, fill=MUTED, accent=MUTED, align="left")
            _, y = richtext.draw_block(draw, lines, face, left + 170, y, fill=WHITE, accent=WHITE, gap=0.25, align="left")
        y += 60
        tag_w = tag_face.width(limits.OUTRO_TAGLINE)
        draw.rounded_rectangle((left, y - 18, left + tag_w + 64, y + 42 + 22), radius=36, fill=ACCENT)
        richtext.draw_line(draw, left + 32, y, limits.OUTRO_TAGLINE, tag_face, fill=INK, accent=INK, align="left")
        if y + 64 > HEIGHT - SAFE_BOTTOM:
            raise RenderError("가게 정보가 너무 길어 마지막 장면에 다 들어가지 않아요. 글의 가게 정보를 줄여 주세요.")
        layer.save(out, "PNG", compress_level=1)

    # ---------- 장면 조각 ----------

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        if self.frame_png is None:
            self.frame_png = job.workdir / "frame.png"
            self.draw_frame(self.frame_png)
        frames = scene_frames(job.scene.seconds)
        kind = scene_kind(job.index, job.count)
        caption = job.workdir / f"caption-{job.index}.png"
        if kind == "outro":
            self._card(job.scene.text, caption)
        else:
            self.caption_png(job.scene.text, caption)
        z, x, y = _motion(job.index, frames, ZOOM)
        photo_fades = []
        if job.index > 0:
            photo_fades.append(f"fade=t=in:st=0:d={DIP}:color={BG_HEX}")
        if job.index < job.count - 1:
            photo_fades.append(f"fade=t=out:st={max(frames / FPS - DIP, 0):.3f}:d={DIP}:color={BG_HEX}")
        end = f",fade=t=out:st={max(frames / FPS - END_FADE, 0):.3f}:d={END_FADE}" if job.index == job.count - 1 else ""
        loop = f"loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB"
        if job.scene.video:  # 직접 찍은 영상: 1:1 칸에 가운데를 잘라 꽉 채운다
            picture = f"[0:v]{video_chain(frames, PHOTO_SIZE, PHOTO_SIZE, True, job.scene.ramp)}"
        else:
            picture = (f"[0:v]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={PHOTO_SIZE}x{PHOTO_SIZE}:fps={FPS},"
                       "setsar=1,format=yuv420p")
        graph = ";".join([
            picture
            + "".join("," + fade for fade in photo_fades)
            + f",pad={WIDTH}:{HEIGHT}:0:{PHOTO_Y}:color={BG_HEX}[p]",
            f"[1:v]format=rgba,{loop}[f]",
            f"[2:v]format=rgba,{loop},fade=t=in:st=0.1:d=0.3:alpha=1[c]",
            "[p][f]overlay=0:0:shortest=1[pf]",
            f"[pf][c]overlay=0:0:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{end}[v]",
        ])
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *source_args(job), "-i", str(self.frame_png), "-i", str(caption),
                "-filter_complex", graph, *segment_tail(frames, out)]

    def _card(self, text: str, out: Path) -> None:
        """정보가 길어 넘치면 정보 줄을 뒤에서부터 하나씩 빼고 다시 그린다(마지막엔 이름·지역만)."""
        info = self.look.store_info[:3]
        for keep in range(len(info), -1, -1):
            try:
                self.card_png(text, out, info[:keep])
                return
            except RenderError:
                if keep == 0:
                    raise
