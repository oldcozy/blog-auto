"""해설형(키 `story`, 6단계, docs/tasks/clips.md '고정 형식').

사용자가 고른 참고 쇼츠(목소리가 한 흐름으로 설명하고, 자막은 말과 맞춘 1~3낱말 덩어리)를 따른다.
목소리는 앱이 만들지 않고 사용자가 CapCut에서 SRT 자막에 붙인다. 자막 시간은 읽는 속도로 정한다(scenes.caption_chunks).

- 인트로(첫 장면, 1.5~2.2초): 대표 사진 위에 '지역 + 업종' 배지와 가게 이름. 글 제목의 장소 부분과 가게 정보에서만 가져온다
- 본문: 사진·영상이 화면 가득(아주 느린 확대, 정사각·가로 사진은 가로 훑기, 영상은 그대로). 자막은 흰 굵은 글씨 + 검은 테두리,
  화면 세로 47% 높이 가운데, 1~3낱말 덩어리가 차례로 바뀐다(띠·강조 색·튀어나오기 없음)
- 아우트로(마지막 장면, 2~3초): 사진을 어둡게 깔고 가게 정보 카드(이름·지역·주소·영업시간·전화 중 적힌 것) + '자세한 건 블로그에'
- 인트로·아우트로에는 덩어리 자막을 얹지 않는다(카드가 화면을 맡고, 해설은 SRT로 CapCut 목소리가 읽는다)

자막 덩어리는 화면 전체가 아니라 자막 띠 크기(1080×CAPTION_BAND) 그림으로 만들어 그 자리에만 겹친다(메모리·계산을 줄인다).
"""

from pathlib import Path

from PIL import Image, ImageDraw

from app.clips import richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, SAFE_BOTTOM, SAFE_LEFT, SAFE_TOP, TEXT_WIDTH, WIDTH, Look, SceneJob, ffmpeg_head, prepare_photo,
    scene_frames, scene_kind, segment_tail, source_args, source_filter,
)

WHITE = (255, 255, 255, 255)
INK = (0, 0, 0, 255)
ACCENT = (255, 214, 0, 255)

CAPTION_CENTER = round(HEIGHT * 0.47)  # 약 902
CAPTION_BAND = 300
CAPTION_SIZE, CAPTION_MIN, CAPTION_STROKE = 84, 52, 9

INTRO_TOP = 640
BADGE_SIZE = 46
NAME_SIZE, NAME_MIN = 118, 64

OUTRO_TAGLINE = "자세한 건 블로그에"
ZOOM = 1.05  # 기본 확대(편집 효과가 없을 때와 같다. 효과가 있으면 Effects.zoom)
POP_SECONDS, POP_SCALE = 0.08, 1.15  # 튀어나오는 자막('강하게'만)
END_FADE = 0.4


class StoryStyle:
    name = "story"
    prepare_photo = staticmethod(prepare_photo)  # 화면 가득(정사각·가로 사진은 가로로 훑기)

    def __init__(self, look: Look):
        self.look = look
        self.display = richtext.display_font()
        self.strong = richtext.strong_font()

    # ---------- 그림 ----------

    def _pieces(self, text: str, start: float, end: float) -> list[tuple[str, float, float, float]]:
        """자막 덩어리 하나를 그릴 그림들 (글자, 크기 배율, 보일 때, 끝). 효과가 없으면 덩어리 한 장.
        낱말 강조: 지금 읽는 낱말만 노란색(낱말 시간은 덩어리 시간을 음절 수로 나눔). 튀어나오기: 처음 0.08초는 1.15배."""
        fx = self.look.effects
        pop = POP_SECONDS if fx.pop and end - start > POP_SECONDS * 2 else 0.0
        words = text.split()
        if not fx.karaoke or len(words) < 2:
            first = [(text, POP_SCALE, start, start + pop)] if pop else []
            return [*first, (text, 1.0, start + pop, end)]
        weights = [max(limits.syllables(word), 0.5) for word in words]
        total = sum(weights)
        pieces, at = [], start
        for index, weight in enumerate(weights):
            until = end if index == len(words) - 1 else at + (end - start) * weight / total
            marked = " ".join(f"=={w}==" if i == index else w for i, w in enumerate(words))
            if index == 0 and pop:
                pieces.append((marked, POP_SCALE, at, at + pop))
                pieces.append((marked, 1.0, at + pop, until))
            else:
                pieces.append((marked, 1.0, at, until))
            at = until
        return pieces

    def chunk_png(self, text: str, out: Path, scale: float = 1.0) -> None:
        """자막 덩어리 하나(1080×CAPTION_BAND, 투명): 흰 굵은 글씨 + 검은 테두리, 가운데.
        ==낱말==은 노란색(낱말 강조), scale은 튀어나오기 첫 순간의 큰 글씨."""
        layer = Image.new("RGBA", (WIDTH, CAPTION_BAND), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        size, least = round(CAPTION_SIZE * scale), round(CAPTION_MIN * scale)
        lines, face = richtext.fit(text, self.display, TEXT_WIDTH, size, least, 2, self.strong)
        height = richtext.block_height(lines, face, 0.1)
        richtext.draw_block(draw, lines, face, SAFE_LEFT + TEXT_WIDTH / 2, (CAPTION_BAND - height) / 2, fill=WHITE,
                            accent=ACCENT, stroke=round(CAPTION_STROKE * scale), gap=0.1)
        layer.save(out, "PNG", compress_level=1)

    def intro_png(self, out: Path) -> None:
        """인트로 카드: 위아래를 어둡게, '지역 + 업종' 배지(노랑) + 가게 이름(크게, 흰 글씨 + 테두리)."""
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        layer.paste((0, 0, 0, 90), (0, 0, WIDTH, HEIGHT))
        draw = ImageDraw.Draw(layer)
        cx = SAFE_LEFT + TEXT_WIDTH / 2
        badge = " ".join((self.look.subline or self.look.area or "").split())
        name = self.look.store_name or limits.strip_marks(self.look.headline) or " "
        top = INTRO_TOP
        if badge:
            face = richtext.Face(self.strong, BADGE_SIZE)
            lines, face = richtext.fit(badge, self.strong, TEXT_WIDTH - 60, BADGE_SIZE, 32, 1)
            width = face.width(lines[0])
            draw.rounded_rectangle((cx - width / 2 - 30, top - 14, cx + width / 2 + 30, top + face.size + 18),
                                   radius=40, fill=ACCENT)
            richtext.draw_line(draw, cx, top, lines[0], face, fill=INK, accent=INK)
            top += face.size + 60
        lines, face = richtext.fit(name, self.display, TEXT_WIDTH, NAME_SIZE, NAME_MIN, 2, self.strong)
        richtext.draw_block(draw, lines, face, cx, top, fill=WHITE, accent=WHITE, stroke=10, gap=0.06)
        layer.save(out, "PNG", compress_level=1)

    def outro_png(self, out: Path) -> None:
        """아우트로: 사진을 어둡게 깔고 가게 정보 카드. 업로드 때 적은 정보만, 넘치면 정보 줄을 뒤에서부터 뺀다."""
        info = list(self.look.store_info[:3])
        while True:
            layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 150))
            if self._card(layer, info) or not info:
                break
            info.pop()
        layer.save(out, "PNG", compress_level=1)

    def _card(self, layer: Image.Image, info: list[tuple[str, str]]) -> bool:
        draw = ImageDraw.Draw(layer)
        left = SAFE_LEFT
        name = self.look.store_name or " "
        name_lines, name_face = richtext.fit(name, self.display, TEXT_WIDTH, 96, 56, 2, self.strong)
        area_face = richtext.Face(self.strong, 46)
        label_face = richtext.Face(self.strong, 34)
        rows = [(label, *richtext.fit(" ".join(value.split()), self.strong, TEXT_WIDTH - 170, 38, 30, 2))
                for label, value in info]
        tag_face = richtext.Face(self.strong, 44)
        height = richtext.block_height(name_lines, name_face, 0.08) + (64 if self.look.area else 0) + 43
        height += sum(28 + richtext.block_height(lines, face, 0.25) for _, lines, face in rows) + 60 + 44 + 40
        top = max(SAFE_TOP + 60, (HEIGHT - SAFE_BOTTOM + SAFE_TOP) / 2 - height / 2)
        _, y = richtext.draw_block(draw, name_lines, name_face, left, top, fill=WHITE, accent=WHITE, gap=0.08,
                                   align="left")
        if self.look.area:
            richtext.draw_line(draw, left, y + 18, self.look.area, area_face, fill=ACCENT, accent=ACCENT, align="left")
            y += 64
        y += 40
        draw.rectangle((left, y, left + TEXT_WIDTH, y + 2), fill=(255, 255, 255, 120))
        y += 3
        for label, lines, face in rows:
            y += 28
            richtext.draw_line(draw, left, y + 2, label, label_face, fill=(200, 200, 200, 255),
                               accent=(200, 200, 200, 255), align="left")
            _, y = richtext.draw_block(draw, lines, face, left + 170, y, fill=WHITE, accent=WHITE, gap=0.25, align="left")
        y += 60
        width = tag_face.width(OUTRO_TAGLINE)
        draw.rounded_rectangle((left, y - 18, left + width + 64, y + 44 + 22), radius=36, fill=ACCENT)
        richtext.draw_line(draw, left + 32, y, OUTRO_TAGLINE, tag_face, fill=INK, accent=INK, align="left")
        return y + 66 <= HEIGHT - SAFE_BOTTOM

    # ---------- 장면 조각 ----------

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        frames = scene_frames(job.scene.seconds)
        seconds = frames / FPS
        kind = scene_kind(job.index, job.count)
        p = f"(on/{max(frames - 1, 1)})"
        zoom = self.look.effects.zoom  # 편집 효과의 움직임(끄면 1.0, 기본 1.05)
        z = f"1+{zoom - 1:.3f}*{p}" if job.index % 2 == 0 else f"{zoom:.3f}-{zoom - 1:.3f}*{p}"
        parts = [source_filter(job, frames, (z, "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"))]
        inputs: list[str] = []
        loop = f"loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB"
        current = "p"
        if kind in ("hook", "outro"):
            card = job.workdir / f"card-{job.index}.png"
            self.intro_png(card) if kind == "hook" else self.outro_png(card)
            inputs += ["-i", str(card)]
            parts.append(f"[1:v]format=rgba,{loop}[k]")
            parts.append(f"[p][k]overlay=0:0:shortest=1[pk]")
            current = "pk"
        elif self.look.captions:
            top = round(CAPTION_CENTER - CAPTION_BAND / 2)
            timed = job.scene.chunks if job.scene.chunks is not None else limits.caption_chunks(job.scene.text, seconds)
            number = 0
            for chunk_index, (start, end, text) in enumerate(timed, start=1):
                last = end >= seconds - 0.1
                for piece, (png_text, scale, a, b) in enumerate(self._pieces(text, start, end), start=1):
                    number += 1
                    png = job.workdir / f"chunk-{job.index}-{chunk_index}-{piece}.png"
                    self.chunk_png(png_text, png, scale)
                    inputs += ["-i", str(png)]
                    until = f"gte(t,{a:.3f})" if last and b >= end - 1e-6 else f"between(t,{a:.3f},{b:.3f})"
                    parts.append(f"[{number}:v]format=rgba,{loop}[c{number}]")
                    parts.append(f"[{current}][c{number}]overlay=0:{top}:shortest=1:enable='{until}'[o{number}]")
                    current = f"o{number}"
        end = f",fade=t=out:st={max(seconds - END_FADE, 0):.3f}:d={END_FADE}" if job.index == job.count - 1 else ""
        parts.append(f"[{current}]format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{end}[v]")
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *source_args(job), *inputs, "-filter_complex", ";".join(parts),
                *segment_tail(frames, out)]
