"""쇼츠 자막형(키 `shorts`, docs/tasks/clips.md '스타일'·'담백하게').

4단계(2026-12-04 사용자 의견 "너무 과장스러워", 실제 쇼츠 5편 관찰)로 효과를 빼고 담백하게 바꿨다.
- 사진은 화면 가득. 장면 사이는 효과 없이 바로 바뀌고, 장면 안에서는 아주 느린 확대 또는 가로 훑기(정사각·가로 사진)만
- 자막: 작은 흰 글자(나눔스퀘어 Bold) + 반투명 어두운 둥근 띠, 화면 가운데보다 조금 아래. 한 장면 자막은 한 번에 보인다.
  강조 색은 쓰지 않는다(`==` 표시가 남아 있으면 지우고 그린다)
- 위 고정 제목(선택, clips.headline = '작은 줄\\n큰 줄'): 띠 없이 흰 글자 + 옅은 그림자, 영상 내내 같은 자리. 비면 안 그린다
- 마지막 장면: 공통 끝 카드(app/clips/end_card.py: 가게 이름·지역·구분선·주소/영업시간/전화·'자세한 후기는 블로그에서' 상자). 글꼴·색·띠는 쇼츠 자막 모양, 위 제목 아래 안전 영역 가운데

자막 모양은 고른 자막 스타일(7단계, app/clips/captions.py, 기본 '반투명 띠' = 위 4단계 모양 그대로).
위 제목·아래 자막·마지막 장면 글자가 같은 스타일을 따른다.

장면마다 자막 그림(위 제목 포함) 한 장을 겹친다. 한 장면 몫만 메모리에 올리는 것은 기본 스타일과 같다.
"""

from dataclasses import replace
from pathlib import Path

from PIL import Image

from app.clips import captions, end_card, richtext
from app.clips import scenes as limits
from app.clips.render import (
    FPS, HEIGHT, SAFE_BOTTOM, SAFE_LEFT, SAFE_TOP, TEXT_WIDTH, WIDTH, Look, SceneJob, ffmpeg_head, prepare_photo, scene_frames,
    scene_kind, segment_tail, source_args, source_filter,
)

CENTER_Y = 1190  # 자막 덩어리 가운데(화면 가운데 960과 아래 안전 영역 1520 사이)

# 위 고정 제목
TOP_Y = SAFE_TOP + 24
TOP_GAP = 16
TOP_SMALL_LINES, TOP_BIG_LINES = 1, 2  # 작은 줄·큰 줄의 최대 줄 수(뮤즈 피드 headline.draw도 이 값을 읽는다)

# 마지막 장면
OUTRO_AREA_SIZE, TAGLINE_SIZE = 46, 44
OUTRO_DIM = (*end_card.BG, end_card.SHADE_ALPHA)  # 끝 장면 어둡게 까는 색·세기는 모든 형 공통(end_card.py 한 곳)
TAG_MIN = 42  # 꼬리 문구 글자 최소 크기
TAG_BOX = (255, 255, 255, 240)  # 꼬리 문구 흰 둥근 상자

ZOOM = 1.04  # 세로 사진의 아주 느린 확대·축소 폭
END_FADE = 0.45


# ---------- 해설형도 같이 쓰는 그리기(위 제목·가운데 자막·끝 강조) ----------

def paint_top_title(layer: Image.Image, cap: captions.CaptionLook, small_title: str, big_title: list[str]) -> float:
    """위 고정 제목: 작은 줄 + 큰 줄(두 줄까지). 둘 다 비면 그리지 않는다. 제목이 끝나는 y(해설형 끝 카드가 그 아래에서 시작)를 돌려준다."""
    cx = SAFE_LEFT + TEXT_WIDTH / 2
    top = TOP_Y
    bottom = float(TOP_Y)
    if small_title:
        ink = cap.top_small
        lines, face = richtext.fit_ink(small_title, ink, TEXT_WIDTH, TOP_SMALL_LINES)
        _, bottom = richtext.paint_block(layer, lines, face, cx, top, ink)
        top = bottom + TOP_GAP + (2 * ink.pad[1] if ink.box else 0)
    if big_title:
        ink = cap.top_big
        lines, face = richtext.fit_ink("\n".join(big_title), ink, TEXT_WIDTH, TOP_BIG_LINES)
        _, bottom = richtext.paint_block(layer, lines, face, cx, top + (ink.pad[1] if ink.box else 0), ink)
        bottom += ink.pad[1] if ink.box else 0
    return bottom


def paint_caption(layer: Image.Image, text: str, ink: richtext.Ink, center_y: float = CENTER_Y) -> None:
    """자막 한 덩어리(최대 2줄). 강조 색은 쓰지 않는다(표시는 지운다)."""
    parts = [part for part in limits.plain_text(text).split("\n") if part.strip()]
    if len(parts) > 2:  # 예전 숏폼 대본(3구절)은 한 줄로 모아 두 줄 안에 다시 나눈다
        parts = [" ".join(parts)]
    lines, face = richtext.fit_ink("\n".join(parts), ink, TEXT_WIDTH, 2)
    height = richtext.ink_height(lines, face, ink)
    richtext.paint_block(layer, lines, face, SAFE_LEFT + TEXT_WIDTH / 2, center_y - height / 2, ink)


def tagline_ink(cap: captions.CaptionLook) -> richtext.Ink:
    """꼬리 문구: 고른 자막 글꼴, 흰 둥근 상자 + 검은 글자(자막처럼 보이지 않게), 최소 42px."""
    return replace(cap.sub, size=TAGLINE_SIZE, least=TAG_MIN, fill=(17, 17, 17, 255), accent=None, stroke=0, shadow=None,
                   box=TAG_BOX, box_lines=False, pad=(36, 20), radius=26)


def end_theme(cap: captions.CaptionLook) -> end_card.Theme:
    """쇼츠 끝 카드 모양: 고른 자막 스타일의 가게 이름·지역·꼬리 문구 글자 모양(가운데 정렬), 정보 줄은 자막 글꼴."""
    return end_card.Theme(
        align="center", body_font=cap.sub.font,
        value_stroke=min(cap.sub.stroke, 3), value_stroke_fill=cap.sub.stroke_fill,
        name=cap.name, area=cap.name.sized(OUTRO_AREA_SIZE, 30), tag=tagline_ink(cap),
    )


class ShortsStyle:
    name = "shorts"
    prepare_photo = staticmethod(prepare_photo)  # 화면 가득(정사각·가로 사진은 가로로 훑기)

    def __init__(self, look: Look):
        self.look = look
        self.cap = captions.look(look.effects.caption, "shorts")
        self.small_title, self.big_title = limits.top_title_parts(look.headline)

    # ---------- 그림 ----------

    def _top_title(self, layer: Image.Image) -> None:
        paint_top_title(layer, self.cap, self.small_title, self.big_title)

    def _caption(self, layer: Image.Image, text: str, ink: richtext.Ink, center_y: float = CENTER_Y) -> None:
        paint_caption(layer, text, ink, center_y)

    def title_bottom(self, layer: Image.Image) -> float:
        """위 고정 제목을 layer에 그리고 그 끝 y를 돌려준다(제목이 없으면 안전 영역 위). 끝 카드가 그 아래에서 시작한다."""
        if not (self.small_title or self.big_title):
            return float(SAFE_TOP)
        return max(float(SAFE_TOP), paint_top_title(layer, self.cap, self.small_title, self.big_title))

    def end_card_plan(self, text: str, region_top: float) -> end_card.CardPlan:
        """끝 카드 계획(공통 함수, 쇼츠 자막 모양, 제목 아래 안전 영역 가운데). 뮤즈 spec도 이 계획을 읽는다."""
        return end_card.drop_rows(self.look, text, self.look.store_info, shade=(0, 0, WIDTH, HEIGHT),
                                  region_top=region_top, region_bottom=HEIGHT - SAFE_BOTTOM, theme=end_theme(self.cap))

    def caption_png(self, text: str, kind: str, out: Path) -> None:
        """장면 하나의 그림(1080×1920, 투명): 위 제목 + 자막. kind: hook | body | outro(끝 카드)."""
        layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        if kind == "outro":
            title = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
            card = self.end_card_plan(text, self.title_bottom(title))
            end_card.paint(layer, card)
            layer.alpha_composite(title)  # 제목은 어둡게 까는 것 위에
        else:
            self._top_title(layer)
            if kind == "hook":
                self._caption(layer, text, self.cap.sub.sized(*self.cap.hook_size))
            else:
                self._caption(layer, text, self.cap.sub)
        layer.save(out, "PNG", compress_level=1)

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
            f"[1:v]format=rgba,loop=loop={frames - 1}:size=1:start=0,settb=1/{FPS},setpts=N/{FPS}/TB[c]",
            f"[p][c]overlay=0:0:shortest=1,format=yuv420p,trim=end_frame={frames},setpts=PTS-STARTPTS{effects}[v]",
        ])
        out = job.workdir / f"scene-{job.index}.mp4"
        return [*ffmpeg_head(ffmpeg), *source_args(job), "-i", str(caption), "-filter_complex", graph,
                *segment_tail(frames, out)]
