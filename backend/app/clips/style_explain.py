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
"""

from pathlib import Path

from PIL import Image

from app.clips import captions, richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, SAFE_BOTTOM, SAFE_LEFT, TEXT_WIDTH, WIDTH, Look, SceneJob, ffmpeg_head, scene_frames, segment_tail,
    source_args, source_filter,
)
from app.clips.style_story import CAPTION_BAND, StoryStyle, photo_cuts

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

    def _first(self, job: SceneJob, frames: int) -> str:
        """[0:v] → [p]: 영상 조각은 그대로, 글자 카드는 확대·컷 없이 멈춘 그림, 그림은 해설형 컷."""
        if job.scene.video:
            return source_filter(job, frames, ("1", "0", "0"))
        if is_card(job.scene.photo, job.workdir):
            return (f"[0:v]loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB,"
                    f"scale={WIDTH}:{HEIGHT}:flags=bicubic,setsar=1,format=yuv420p[p]")
        return photo_cuts(job, frames, self.look.effects.zoom)

    def segment(self, ffmpeg: str, job: SceneJob) -> list[str]:
        frames = scene_frames(job.scene.seconds)
        seconds = frames / FPS
        parts = [self._first(job, frames)]
        inputs: list[str] = []
        loop = f"loop=loop={frames - 1}:size=1:start=0,setpts=N/{FPS}/TB"
        current = "p"
        number = 0
        if self.look.captions:
            top = round(CAPTION_CENTER - CAPTION_BAND / 2)
            for chunk_index, (start, end, text) in enumerate(self.chunks(job, seconds), start=1):
                last = end >= seconds - 0.1
                for piece, (png_text, scale, a, b, reading) in enumerate(self._pieces(text, start, end), start=1):
                    number += 1
                    png = job.workdir / f"chunk-{job.index}-{chunk_index}-{piece}.png"
                    self.chunk_png(png_text, png, scale, reading)
                    inputs += ["-i", str(png)]
                    until = f"gte(t,{a:.3f})" if last and b >= end - 1e-6 else f"between(t,{a:.3f},{b:.3f})"
                    parts.append(f"[{number}:v]format=rgba,{loop}[c{number}]")
                    parts.append(f"[{current}][c{number}]overlay=0:{top}:shortest=1:enable='{until}'[o{number}]")
                    current = f"o{number}"
        last_scene = job.index == job.count - 1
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
