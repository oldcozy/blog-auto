"""해설형(키 `story`, 6단계, docs/tasks/clips.md '고정 형식'·'레퍼런스').

사용자가 고른 참고 쇼츠(목소리가 한 흐름으로 설명하고, 자막은 말과 맞춘 1~3낱말 덩어리)를 따른다.
목소리는 앱이 만들지 않고 사용자가 올리거나 CapCut에서 SRT 자막에 붙인다. 자막 시간은 읽는 속도로 정한다(scenes.caption_chunks).

7단계 '추가 7'(실제 쇼츠 22편, 2026-12-08 사용자 결정): 인트로 카드(지역 배지 + 가게 이름)와 아우트로 카드(가게 정보 +
'자세한 건 블로그에')를 뺐다. 22편 중 그런 카드를 쓴 영상은 없었다. 가게 이름은 처음 몇 초 안에 말·자막으로 한 번, 위치와 블로그
안내는 올릴 때 설명란으로.
- 모든 장면: 사진·영상이 화면 가득. 자막은 화면 세로 47% 높이 가운데, 덩어리(AI가 ' / '로 정함)가 차례로 바뀐다.
  핵심어(==)는 강조 색만(크기·움직임 변화 없음). 첫 장면과 마지막 장면은 같은 그림(scenes.normalize_ai_scenes)
- 컷: 1.5초가 넘는 장면은 같은 그림을 다른 구도(넓게 → 가깝게, 다른 부분)로 2~3컷 나눈다(평균 컷 약 1.2초). 컷은 한 장면 조각
  안에서 zoompan·crop 식으로만 바꿔 ffmpeg를 더 부르지 않는다(노트북 render 시간·메모리를 늘리지 않게). 자막 덩어리 시간은 컷과 따로 간다
- 글자 모양은 고른 자막 스타일(7단계, app/clips/captions.py, 기본 'clean')
- 9단계(12-12 사용자 결정, 뮤즈 결과를 보고): 쇼츠 자막형과 똑같이 (A) 영상 내내 위에 고정되는 제목(작은 줄·큰 줄, clips.headline,
  비어 있으면 그리지 않는다 = 예전 해설형 영상은 그대로)과 (B) 끝의 큰 가운데 '자세한 후기는 블로그에서' 카드(사진을 조금 어둡게 하고
  0.3초 동안 나타남)를 넣는다. 카드는 마지막 장면(추천 한 문장)이 끝난 뒤 OUTRO_SECONDS 동안 같은 사진 위에 붙는다
  (영상이 그만큼 길어진다). 예전 8단계의 작은 아래쪽 안내(끝 2초)는 이 카드로 바꿨다. 편집 효과 blog_tag로 카드를 끈다
- 10단계(12-12 사용자 결정, 기억하는 끝 화면): (B)를 작은 가운데 글자 대신 정보형 끝 카드로 바꿨다. 화면 전체를 어둡게(알파 185) 깔고
  안전 영역 가운데에 가게 이름·지역·구분선·주소/영업시간/전화·노란 상자 '자세한 후기는 블로그에서'(app/clips/end_card.py, 정보형과 공통).
  위 고정 제목과 겹치면 카드가 제목 아래에서 시작한다. 블로그 주소(URL)는 영상에 넣지 않는다(설명문 share에)

자막 덩어리는 화면 전체가 아니라 자막 띠 크기(1080×CAPTION_BAND) 그림으로(위 제목은 위쪽 띠 1080×TOP_BAND) 만들어 그 자리에만 겹친다(메모리·계산을 줄인다).
"""

import math
from pathlib import Path

from PIL import Image

from app.clips import captions, end_card, richtext
from app.clips import scenes as limits
from app.clips.style_shorts import TOP_Y, paint_top_title  # noqa: F401
from app.clips.render import (
    FPS, HEIGHT, PAN_FROM, PAN_TO, SAFE_BOTTOM, SAFE_LEFT, SAFE_TOP, SOURCE_SCALE, TEXT_WIDTH, WIDTH, Look, SceneJob, ffmpeg_head,
    is_pan_photo, prepare_photo, scene_frames, segment_tail, source_args, source_filter, video_chain,
)

CAPTION_CENTER = round(HEIGHT * 0.47)  # 약 902
CAPTION_BAND = 300

POP_SECONDS, POP_SCALE = 0.08, 1.15  # 튀어나오는 자막('강하게'만)
END_FADE = 0.4
DIM = 0.3  # 가라오케 + 핵심어(7단계): 읽지 않는 낱말은 글자색을 바탕(상자 색, 없으면 검정) 쪽으로 30% 섞는다

# 컷 나누기('추가 7'): 장면이 CUT_SECONDS보다 길면 ceil(길이 / CUT_SECONDS)컷(최대 CUTS_MAX)
CUT_SECONDS = 1.5
CUTS_MAX = 3
# 컷마다 구도 (시작 확대, 가로 초점, 세로 초점): 넓게 → 가깝게(왼쪽 위) → 더 가깝게(오른쪽 아래)
FRAMINGS = ((1.0, 0.5, 0.5), (1.3, 0.35, 0.4), (1.55, 0.65, 0.62))
# 넓은 사진(가로로 훑기)의 컷마다 훑는 범위
PAN_RANGES = ((PAN_FROM, 0.42), (0.62, PAN_TO), (0.4, 0.55))
VIDEO_SKIP_MAX = 1.5  # 영상 장면 컷 사이에 건너뛰는 원본 시간(초) 상한
VIDEO_SLACK_MIN = 0.6  # 영상이 장면보다 이만큼은 길어야 컷으로 나눈다

# 위 고정 제목 그림: 위쪽 띠(쇼츠와 같은 좌표에 그려 위쪽만 잘라 쓴다)
TOP_BAND = 680

# 끝 카드(10단계): 마지막 장면이 끝난 뒤 이만큼 더 보인다. 정보형 끝 카드(app/clips/end_card.py)와 같은 모양
OUTRO_SECONDS = 2.0
OUTRO_FADE = 0.3


def _dim(ink: richtext.Ink) -> tuple:
    base = ink.box or (0, 0, 0, 255)
    return tuple(round(a * (1 - DIM) + b * DIM) for a, b in zip(ink.fill[:3], base[:3])) + (ink.fill[3],)


def cut_starts(frames: int) -> list[int]:
    """장면 안 컷마다 시작 프레임. 한 컷이면 [0]."""
    count = min(CUTS_MAX, max(1, math.ceil(frames / FPS / CUT_SECONDS - 1e-6)))
    return [round(frames * k / count) for k in range(count)]


def outro_fade(seconds: float) -> float:
    """끝 카드가 나타나는 시간(카드가 아주 짧으면 그 절반까지만)."""
    return min(OUTRO_FADE, max(seconds, 0.0) / 2)


def _piecewise(starts: list[int], values: list[str], var: str = "on") -> str:
    """컷마다 다른 식: if(lt(on,F1),A,if(lt(on,F2),B,C))."""
    expr = values[-1]
    for start, value in zip(reversed(starts[1:]), reversed(values[:-1])):
        expr = f"if(lt({var},{start}),{value},{expr})"
    return expr


def photo_cuts(job: SceneJob, frames: int, zoom: float) -> str:
    """사진 장면을 컷마다 다른 구도로: [0:v] → [p]. 컷 안에서는 아주 천천히 확대(zoom - 1만큼)."""
    starts = cut_starts(frames)
    ends = [*starts[1:], frames]
    if is_pan_photo(job.photo):  # 넓은 사진: 컷마다 다른 부분을 훑는다
        w, h = round(WIDTH * SOURCE_SCALE), round(HEIGHT * SOURCE_SCALE)
        parts = []
        for k, (a, b) in enumerate(zip(starts, ends)):
            lo, hi = PAN_RANGES[k] if len(starts) > 1 else (PAN_FROM, PAN_TO)
            if job.index % 2:
                lo, hi = hi, lo
            parts.append(f"(iw-{w})*({lo}+({hi - lo:+.3f})*(n-{a})/{max(b - a - 1, 1)})")
        x = _piecewise(starts, parts, "n")
        return (f"[0:v]loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB,crop=w={w}:h={h}:x='{x}':y=0,"
                f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[p]")
    framings = FRAMINGS[: len(starts)] if len(starts) > 1 else ((1.0, 0.5, 0.5),)
    zs, xs, ys = [], [], []
    for (a, b), (base, fx, fy) in zip(zip(starts, ends), framings):
        if len(starts) == 1 and job.index % 2:  # 한 컷이면 예전처럼 확대·축소를 번갈아
            zs.append(f"{base * zoom:.3f}-{base * (zoom - 1):.3f}*(on-{a})/{max(b - a - 1, 1)}")
        else:
            zs.append(f"{base:.3f}+{base * (zoom - 1):.3f}*(on-{a})/{max(b - a - 1, 1)}")
        xs.append(f"(iw-iw/zoom)*{fx}")
        ys.append(f"(ih-ih/zoom)*{fy}")
    z, x, y = (_piecewise(starts, values) for values in (zs, xs, ys))
    return f"[0:v]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},setsar=1,format=yuv420p[p]"


def video_plan(job: SceneJob, frames: int) -> tuple[float, list[tuple[float, float]]] | None:
    """영상 장면 컷: (읽을 원본 길이, 컷마다 (원본 시작, 끝)). 영상이 장면보다 넉넉히 길 때만, 속도 변화와는 함께 쓰지 않는다."""
    scene = job.scene
    starts = cut_starts(frames)
    if not scene.video or scene.ramp or len(starts) < 2 or scene.duration <= 0:
        return None
    seconds = frames / FPS
    slack = scene.duration - scene.video_start - seconds
    if slack < VIDEO_SLACK_MIN:
        return None
    skip = min(VIDEO_SKIP_MAX, slack / (len(starts) - 1))
    ends = [*starts[1:], frames]
    ranges, at = [], 0.0
    for a, b in zip(starts, ends):
        length = (b - a) / FPS
        ranges.append((round(at, 3), round(at + length, 3)))
        at += length + skip
    return ranges[-1][1] + 0.3, ranges


class StoryStyle:
    name = "story"
    prepare_photo = staticmethod(prepare_photo)  # 화면 가득(정사각·가로 사진은 가로로 훑기)

    def __init__(self, look: Look):
        self.look = look
        self.cap = captions.look(look.effects.caption, "story")
        self.small_title, self.big_title = limits.top_title_parts(look.headline)

    def extra_seconds(self, index: int, count: int) -> float:
        """장면 길이에 더해 이어 붙이는 끝 카드 시간(마지막 장면만, blog_tag를 끄면 없음)."""
        return OUTRO_SECONDS if index == count - 1 and self.look.effects.blog_tag else 0.0

    # ---------- 그림 ----------

    def _pieces(self, text: str, start: float, end: float) -> list[tuple[str, float, float, float, int | None]]:
        """자막 덩어리 하나를 그릴 그림들 (글자, 크기 배율, 보일 때, 끝, 읽는 낱말 번호). 효과가 없으면 덩어리 한 장.
        낱말 강조(가라오케): 낱말 시간은 덩어리 시간을 음절 수로 나눈다. 영상에 핵심어가 없으면(예전 클립) 읽는 낱말만
        노란색(==로 감싸 그림), 핵심어가 있으면 핵심어는 노랑 고정이고 읽는 낱말은 흰색·나머지는 흐리게(낱말 번호).
        튀어나오기: 처음 0.08초는 1.15배."""
        fx = self.look.effects
        pop = POP_SECONDS if fx.pop and end - start > POP_SECONDS * 2 else 0.0
        words = text.split()
        if not fx.karaoke or len(words) < 2:
            first = [(text, POP_SCALE, start, start + pop, None)] if pop else []
            return [*first, (text, 1.0, start + pop, end, None)]
        weights = [max(limits.syllables(word), 0.5) for word in words]
        total = sum(weights)
        pieces, at = [], start
        for index, weight in enumerate(weights):
            until = end if index == len(words) - 1 else at + (end - start) * weight / total
            if self.look.keywords:
                shown, current = text, index
            else:
                shown, current = " ".join(f"=={w}==" if i == index else w for i, w in enumerate(words)), None
            if index == 0 and pop:
                pieces.append((shown, POP_SCALE, at, at + pop, current))
                pieces.append((shown, 1.0, at + pop, until, current))
            else:
                pieces.append((shown, 1.0, at, until, current))
            at = until
        return pieces

    def chunk_png(self, text: str, out: Path, scale: float = 1.0, current: int | None = None) -> None:
        """자막 덩어리 하나(1080×CAPTION_BAND, 투명), 가운데. ==낱말==은 강조 색(핵심어, 또는 예전 가라오케의 읽는 낱말).
        current: 가라오케로 지금 읽는 낱말 번호(나머지 낱말은 흐리게). scale은 튀어나오기 첫 순간의 큰 글씨."""
        layer = Image.new("RGBA", (WIDTH, CAPTION_BAND), (0, 0, 0, 0))
        ink = self.cap.caption.scaled(scale)
        lines, face = richtext.fit_ink(text, ink, TEXT_WIDTH, 2)
        height = richtext.ink_height(lines, face, ink)
        word_fill = None
        if current is not None:
            dim = _dim(ink)
            word_fill = lambda number: ink.fill if number == current else dim  # noqa: E731
        richtext.paint_block(layer, lines, face, SAFE_LEFT + TEXT_WIDTH / 2, (CAPTION_BAND - height) / 2, ink,
                             word_fill=word_fill)
        layer.save(out, "PNG", compress_level=1)

    def top_png(self, out: Path) -> bool:
        """위 고정 제목 그림(1080×TOP_BAND, 투명). 제목이 비어 있으면 그리지 않고 False."""
        if not (self.small_title or self.big_title):
            return False
        layer = Image.new("RGBA", (WIDTH, TOP_BAND), (0, 0, 0, 0))
        paint_top_title(layer, self.cap, self.small_title, self.big_title)
        layer.save(out, "PNG", compress_level=1)
        return True

    def title_bottom(self) -> float:
        """위 고정 제목이 끝나는 y(제목이 없으면 안전 영역 위). 끝 카드가 그 아래에서 시작한다."""
        if not (self.small_title or self.big_title):
            return float(SAFE_TOP)
        scratch = Image.new("RGBA", (WIDTH, TOP_BAND), (0, 0, 0, 0))
        return max(float(SAFE_TOP), paint_top_title(scratch, self.cap, self.small_title, self.big_title))

    def end_card_plan(self) -> end_card.CardPlan:
        """끝 카드 계획(정보형 끝 카드와 같은 공통 함수, 화면 전체를 어둡게, 안전 영역 가운데). 뮤즈 spec도 이 계획을 읽는다."""
        return end_card.drop_rows(self.look, "", self.look.store_info, shade=(0, 0, WIDTH, HEIGHT),
                                  region_top=self.title_bottom(), region_bottom=HEIGHT - SAFE_BOTTOM)

    def outro_png(self, out: Path) -> None:
        """끝 카드 그림(1080×1920, 투명): 화면 전체를 어둡게 + 정보형과 같은 가게 정보 카드(이름·지역·정보 줄·'자세한 후기는 블로그에서')."""
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        end_card.paint(layer, self.end_card_plan())
        layer.save(out, "PNG", compress_level=1)

    # ---------- 장면 조각 ----------

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        extra = self.extra_seconds(job.index, job.count)
        frames = scene_frames(job.scene.seconds + extra)
        seconds = frames / FPS - extra  # 해설이 끝나는 때(그 뒤는 끝 카드)
        zoom = self.look.effects.zoom  # 편집 효과의 움직임(끄면 1.0, 기본 1.03)
        plan = video_plan(job, frames)
        if plan is not None:  # 영상 장면: 원본의 떨어진 구간을 이어 붙여 컷
            need, ranges = plan
            pick = "+".join(f"between(t,{a:.3f},{b - 0.001:.3f})" for a, b in ranges)
            head = ["-ss", f"{job.scene.video_start:.3f}", "-t", f"{need:.3f}", "-i", str(job.photo)]
            first = (f"[0:v]select='{pick}',settb=1/{FPS},setpts=N/{FPS}/TB,"
                     f"{video_chain(frames, WIDTH, HEIGHT, job.scene.tall)}[p]")
        elif job.scene.video:
            head, first = source_args(job), source_filter(job, frames, ("1", "0", "0"))
        else:
            head, first = source_args(job), photo_cuts(job, frames, zoom)
        parts = [first]
        inputs: list[str] = []
        loop = f"loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB"
        current = "p"
        if self.look.captions:
            top = round(CAPTION_CENTER - CAPTION_BAND / 2)
            timed = job.scene.chunks if job.scene.chunks is not None else limits.caption_chunks(job.scene.text, seconds)
            number = 0
            for chunk_index, (start, end, text) in enumerate(timed, start=1):
                last = end >= seconds - 0.1
                for piece, (png_text, scale, a, b, reading) in enumerate(self._pieces(text, start, end), start=1):
                    number += 1
                    png = job.workdir / f"chunk-{job.index}-{chunk_index}-{piece}.png"
                    self.chunk_png(png_text, png, scale, reading)
                    inputs += ["-i", str(png)]
                    # 마지막 덩어리는 해설이 끝날 때까지만(그 뒤는 끝 카드)
                    until = f"between(t,{a:.3f},{seconds:.3f})" if last and b >= end - 1e-6 and extra else (
                        f"gte(t,{a:.3f})" if last and b >= end - 1e-6 else f"between(t,{a:.3f},{b:.3f})")
                    parts.append(f"[{number}:v]format=rgba,{loop}[c{number}]")
                    parts.append(f"[{current}][c{number}]overlay=0:{top}:shortest=1:enable='{until}'[o{number}]")
                    current = f"o{number}"
        if extra:  # 끝 카드: 해설이 끝난 뒤 화면을 어둡게 하고 가게 정보 카드
            number = len(inputs) // 2 + 1
            png = job.workdir / f"outro-{job.index}.png"
            self.outro_png(png)
            inputs += ["-i", str(png)]
            fade = outro_fade(extra)
            appear = f",fade=t=in:st={seconds:.3f}:d={fade:.3f}:alpha=1" if fade > 0 else ""
            parts.append(f"[{number}:v]format=rgba,{loop}{appear}[tag]")
            parts.append(f"[{current}][tag]overlay=0:0:shortest=1:enable='gte(t,{seconds:.3f})'[ot]")
            current = "ot"
        top_png = job.workdir / f"top-{job.index}.png"
        if self.top_png(top_png):  # 위 고정 제목: 영상 처음부터 끝까지(끝 카드의 어둡게 위에 그린다)
            number = len(inputs) // 2 + 1
            inputs += ["-i", str(top_png)]
            parts.append(f"[{number}:v]format=rgba,{loop}[top]")
            parts.append(f"[{current}][top]overlay=0:0:shortest=1[otop]")
            current = "otop"
        end = f",fade=t=out:st={max(frames / FPS - END_FADE, 0):.3f}:d={END_FADE}" if job.index == job.count - 1 else ""
        parts.append(f"[{current}]format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{end}[v]")
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *head, *inputs, "-filter_complex", ";".join(parts), *segment_tail(frames, out)]
