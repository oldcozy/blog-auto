"""숏폼 자막형(docs/tasks/clips.md '스타일').

- 자막: 아주 굵은 흰 글자 + 두꺼운 검은 테두리, 상자 없음. 화면 가운데보다 조금 아래. 한두 낱말은 노랑(==낱말==)
- 구절씩: 장면 자막을 2~3구절로 나눠 차례로 보여 준다. 구절이 나올 때 몇 프레임 동안 조금 크게 → 원래 크기(튀어나오기)
- 빠른 컷: 장면 사이 어두워지기 없이 바로 바뀐다. 세 장면마다 아주 짧은 흰 번쩍임. 장면 안에서 한 번 펀치인(갑자기 확대)
- 화면 아래 안전 영역 바로 위에 얇은 진행 막대

자막 그림은 구절(과 튀어나오기 프레임)마다 PNG 한 장씩 그리고, ffmpeg concat 입력(그림마다 보여 줄 시간)으로 한 줄기로 겹친다.
한 장면 몫만 메모리에 올리는 것은 기본 스타일과 같다.
"""

from pathlib import Path

from PIL import Image, ImageDraw

from app.clips import richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, SAFE_BOTTOM, SAFE_LEFT, TEXT_WIDTH, WIDTH, Look, SceneJob, ffmpeg_head, prepare_photo, scene_frames,
    scene_kind, segment_tail,
)

WHITE = (255, 255, 255, 255)
INK = (0, 0, 0, 255)
ACCENT = (255, 214, 0, 255)  # 강조 노랑
ACCENT_HEX = "0xFFD600"

CENTER_Y = 1160  # 구절 자막 덩어리의 가운데(화면 가운데 960보다 조금 아래)
HOOK_CENTER_Y = 900
PHRASE_SIZE, PHRASE_MIN, PHRASE_STROKE = 112, 64, 11
HOOK_SIZE, HOOK_MIN, HOOK_STROKE = 140, 76, 13
OUTRO_SIZE, OUTRO_MIN = 124, 64
AREA_SIZE, TAGLINE_SIZE = 58, 46
POP = (1.24, 1.12, 1.04)  # 구절이 나올 때 프레임마다 크기(그다음 1.0)
PUNCH_FROM, PUNCH_TO = 1.0, 1.06  # 펀치인 전: 아주 조금 확대
PUNCH_ZOOM = 1.32  # 펀치인 뒤 배율
FLASH_EVERY, FLASH = 3, 0.12  # 세 장면마다 흰 번쩍임(초)
END_FADE = 0.45
BAR_H = 10
BAR_Y = HEIGHT - SAFE_BOTTOM - BAR_H - 6  # 아래 안전 영역 바로 위
MAX_WIDTH = TEXT_WIDTH - 2 * PHRASE_STROKE


class ShortsStyle:
    name = "shorts"
    prepare_photo = staticmethod(prepare_photo)  # 화면 가득(가로 사진은 흐린 배경 위)

    def __init__(self, look: Look):
        self.look = look
        self.display = richtext.display_font()
        self.strong = richtext.strong_font()

    # ---------- 자막 그림 ----------

    def _layer(self, *, track: bool = True) -> Image.Image:
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        if track:  # 진행 막대가 지나갈 자리(흐린 흰 줄)
            ImageDraw.Draw(layer).rectangle((0, BAR_Y, WIDTH, BAR_Y + BAR_H - 1), fill=(255, 255, 255, 70))
        return layer

    def _centered(self, layer: Image.Image, text: str, size: int, min_size: int, stroke: int, center_y: float,
                  scale: float = 1.0) -> None:
        lines, face = richtext.fit(text, self.display, MAX_WIDTH, size, min_size, max_lines=2, fallback=self.strong)
        if scale != 1.0:
            face = richtext.Face(self.display, round(face.size * scale), self.strong)
            stroke = round(stroke * scale)
        height = richtext.block_height(lines, face, 0.1)
        richtext.draw_block(ImageDraw.Draw(layer), lines, face, SAFE_LEFT + TEXT_WIDTH / 2, center_y - height / 2,
                            fill=WHITE, accent=ACCENT, stroke=stroke, gap=0.1)

    def phrase_png(self, text: str, out: Path, scale: float = 1.0) -> None:
        layer = self._layer()
        self._centered(layer, text, PHRASE_SIZE, PHRASE_MIN, PHRASE_STROKE, CENTER_Y, scale)
        layer.save(out, "PNG", compress_level=1)

    def hook_png(self, text: str, out: Path, scale: float = 1.0) -> None:
        layer = self._layer()
        # 위쪽 2/3를 살짝 어둡게 해서 큰 글씨가 사진 위에서도 읽히게
        shade = Image.new("L", (1, 1300))
        shade.putdata([round(120 * min(1.0, 1.4 * (1 - abs(y - 900) / 650))) for y in range(1300)])
        layer.paste((0, 0, 0, 255), (0, 250, WIDTH, 1550), shade.resize((WIDTH, 1300)))
        self._centered(layer, text, HOOK_SIZE, HOOK_MIN, HOOK_STROKE, HOOK_CENTER_Y, scale)
        layer.save(out, "PNG", compress_level=1)

    def outro_png(self, text: str, out: Path, scale: float = 1.0) -> None:
        """마지막 장면: 가게 이름(크게) · 지역 + '자세한 후기는 블로그에서'."""
        layer = self._layer(track=False)
        layer.paste((0, 0, 0, 120), (0, 0, WIDTH, HEIGHT))
        draw = ImageDraw.Draw(layer)
        plain = limits.strip_marks(text)
        name, area = (plain.split(" · ", 1) + [""])[:2] if " · " in plain and "\n" not in plain else (text, "")
        lines, face = richtext.fit(name, self.display, MAX_WIDTH, OUTRO_SIZE, OUTRO_MIN, 2, self.strong)
        if scale != 1.0:
            face = richtext.Face(self.display, round(face.size * scale), self.strong)
        cx = SAFE_LEFT + TEXT_WIDTH / 2
        _, bottom = richtext.draw_block(draw, lines, face, cx, 700, fill=WHITE, accent=ACCENT, stroke=11, gap=0.1)
        if area:
            area_lines, area_face = richtext.fit(area, self.strong, MAX_WIDTH, AREA_SIZE, 36, 1)
            _, bottom = richtext.draw_block(draw, area_lines, area_face, cx, bottom + 34, fill=ACCENT, accent=ACCENT,
                                            stroke=6)
        tag = richtext.Face(self.strong, TAGLINE_SIZE)
        width = tag.width(limits.OUTRO_TAGLINE)
        top = bottom + 70
        draw.rounded_rectangle((cx - width / 2 - 36, top - 20, cx + width / 2 + 36, top + TAGLINE_SIZE + 26),
                               radius=40, fill=(255, 255, 255, 240))
        richtext.draw_line(draw, cx, top, limits.OUTRO_TAGLINE, tag, fill=INK, accent=INK)
        layer.save(out, "PNG", compress_level=1)

    # ---------- 장면 조각 ----------

    def caption_track(self, job: SceneJob, frames: int) -> tuple[Path, int | None]:
        """자막 그림 목록(concat 입력)을 쓰고 (목록 파일, 펀치인 프레임)을 돌려준다."""
        kind = scene_kind(job.index, job.count)
        text = job.scene.text
        if kind == "hook":
            parts, draw = [text], self.hook_png
        elif kind == "outro":
            parts, draw = [text], self.outro_png
        else:
            parts, draw = limits.phrases(text) or [" "], self.phrase_png
        bounds = [round(frames * i / len(parts)) for i in range(len(parts) + 1)]
        entries: list[tuple[Path, int]] = []  # (그림, 보여 줄 프레임 수)
        for number, part in enumerate(parts):
            length = bounds[number + 1] - bounds[number]
            pops = POP[: max(0, min(len(POP), length - 2))]
            for step, scale in enumerate(pops):
                path = job.workdir / f"cap-{job.index}-{number}-pop{step}.png"
                draw(part, path, scale)
                entries.append((path, 1))
            path = job.workdir / f"cap-{job.index}-{number}.png"
            draw(part, path)
            entries.append((path, length - len(pops)))
        lines = ["ffconcat version 1.0"]
        for path, count in entries:
            lines += [f"file '{path.resolve().as_posix()}'", f"duration {count / FPS:.6f}"]
        lines.append(f"file '{entries[-1][0].resolve().as_posix()}'")  # 마지막 그림의 시간이 지켜지도록 한 번 더
        listing = job.workdir / f"cap-{job.index}.txt"
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if kind == "outro":
            punch = None
        elif len(parts) > 1:
            punch = bounds[1]  # 두 번째 구절이 나올 때 같이 확대
        else:
            punch = round(frames * 0.5)
        return listing, punch

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        frames = scene_frames(job.scene.seconds)
        listing, punch = self.caption_track(job, frames)
        if punch is None or punch <= 0 or punch >= frames - 1:
            z = f"1+0.08*on/{max(frames - 1, 1)}"
        else:
            z = (f"if(lt(on,{punch}),{PUNCH_FROM}+{PUNCH_TO - PUNCH_FROM:.3f}*on/{punch},"
                 f"{PUNCH_ZOOM}+0.04*(on-{punch})/{max(frames - punch, 1)})")
        side = 0.42 if job.index % 2 else 0.58  # 펀치인 쪽을 장면마다 조금 바꾼다
        x, y = f"(iw-iw/zoom)*{side}", "(ih-ih/zoom)*0.46"
        effects = []
        if job.index > 0 and job.index % FLASH_EVERY == 0:
            effects.append(f"fade=t=in:st=0:d={FLASH}:color=white")
        if job.index == job.count - 1:
            effects.append(f"fade=t=out:st={max(frames / FPS - END_FADE, 0):.3f}:d={END_FADE}")
        bar = f"-w+w*({job.start:.4f}+t)/{max(job.total, 0.1):.4f}"
        graph = ";".join([
            f"[0:v]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},setsar=1,format=yuv420p[p]",
            "[1:v]format=rgba[c]",
            f"color=c={ACCENT_HEX}:s={WIDTH}x{BAR_H}:r={FPS},format=rgba[bar]",
            "[p][c]overlay=0:0:eof_action=repeat[pc]",
            f"[pc][bar]overlay=x='{bar}':y={BAR_Y}:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS"
            + "".join("," + effect for effect in effects) + "[v]",
        ])
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), "-i", str(job.photo), "-f", "concat", "-safe", "0", "-i", str(listing),
                "-filter_complex", graph, *segment_tail(frames, out)]
