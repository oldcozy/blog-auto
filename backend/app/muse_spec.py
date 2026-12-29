"""뮤즈 3단계: 클립의 장면표·디자인을 굳혀 뮤즈에게 넘기는 재료(docs/tasks/muse-feed.md "3단계").

클립 화면에서 [뮤즈에게 맡기기]를 누른 순간의 장면표·스타일·위 제목·자막 모양을 `muse_requests.spec`(JSON)에 굳힌다.
보낸 뒤 클립을 고쳐도 뮤즈가 보는 것은 바뀌지 않는다(다시 맡기면 새 요청·새 spec).

- spec에는 주소를 넣지 않는다(서명 주소는 열쇠에 묶여 있고 48시간이면 막히므로 피드를 읽을 때마다 새로 만든다).
  장면 소재는 글 사진(`post`, photos.id) 또는 클립 소재(`clip`, clip_media.id)로 적어 둔다.
- 자막 모양(caption)은 app/clips/captions.py의 describe()에서 바로 뽑는다(두 곳이 따로 놀지 않게).
- 견본 PNG(1080×1920): 써봄 렌더러(style_story·style_shorts)의 자막 그림을 장면 사진 위에 그대로 얹는다. 제목 장면 1장(`s`),
  자막 장면 1장(`t`), 끝 강조 장면 1장(`u`, 12-12 해설형에도 끝 강조가 생겨 더함). 처음 요청될 때 그려 `muse/<request_id>/sample-<이름>-<입력 지문>.png`에 두고 다시 쓴다(얼굴 가림·사진이
  바뀌면 지문이 달라져 새로 그림). 실패는 5분 기억해 바로 503, 같은 견본은 한 번에 하나만 그린다. 그리기 결과는 바꾸지 않는다.
- 글꼴 파일(`f` 첫째, `g` 둘째): spec의 글꼴 이름만, 파일 경로는 서버가 정한다(서버 이미지의 OFL 글꼴 폴더 안만).
"""

import hashlib
import io
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageOps

from app import models
from app.clips import captions, richtext
from app.clips import effects as fx_rules
from app.clips import scenes as limits
from app.config import get_settings
from app.images import display_path

logger = logging.getLogger("app")

SPEC_VERSION = 2
STYLES = (models.CLIP_STYLE_STORY, models.CLIP_STYLE_SHORTS)  # 자막 모양을 고르는 스타일만 뮤즈에게 맡긴다
INSTRUCTIONS = (
    "scenes·headline·caption·fonts·samples를 그대로 따르고, 자막이 들어간 영상 하나만 with_subs로 올려 주세요. "
    "headline이 있으면 영상 처음부터 끝까지 위쪽에 고정해 주세요(견본 s 모양 그대로, 그리는 법은 headline.draw). "
    "ending이 있으면 마지막에 화면을 어둡게 하고 견본 u의 카드 모양 그대로 보여 주세요(ending.draw의 줄들, 장면이 끝난 뒤 ending.seconds 동안). "
    "목소리는 script를 한 흐름으로 낱말 그대로 읽고, 장면 전환만 scenes의 at·seconds에 맞추세요. "
    "문장을 고치거나 줄이거나 더하지 마세요. 자막 글도 scenes 그대로입니다. "
    "바꾼 것은 결과 올릴 때 notes로 알려 주세요. 바꾼 것이 없어도 notes에 '바꾼 것 없음'이라고 적어 주세요")
VOICE_INSTRUCTIONS = (
    "영상의 그림·자막·음악·길이는 바꾸지 말고 목소리만 더한다. 음악은 목소리가 나올 때 줄인다. "
    "script를 한 흐름으로 낱말 그대로 읽고(문장을 고치거나 더하지 마세요), 각 장면의 목소리는 scenes의 at·seconds 안에 맞춥니다. "
    "목소리가 장면보다 길면 읽기 속도 → 문장 줄이기 → 그대로 두고 notes에 알리기 순서로 처리하고, "
    "결과(with_voice)는 영상 길이 ±0.5초 안으로 올려 주세요")
VOICES = {  # 뮤즈 목소리 이름 → 화면에 보이는 한국어 느낌(첫째가 기본값)
    "bright-female": "밝고 능청맞은 여자",
    "lively-female": "활기찬 여자",
    "warm-female": "따뜻한 여자",
    "nasal-female": "비음 개성 여자",
    "comic-male": "느긋한 코믹 남자",
    "rough-male": "투박한 남자",
    "resonant-male": "울림 있는 남자",
    "deep-narrator": "깊은 내레이터",
}
DEFAULT_VOICE = "bright-female"
# 숏폼 전용(12-23 #117): ElevenLabs에서 디자인한 목소리 3개(크레딧을 쓴다, 1편 약 300~400). 숏폼에서만 고를 수 있고 클립은 모르는 목소리로 막는다.
SHORTFORM_ONLY_VOICES = {
    "shortform-1": "숏폼 목소리 1",
    "shortform-2": "숏폼 목소리 2",
    "shortform-3": "숏폼 목소리 3",
}
SHORTFORM_VOICES = {**VOICES, **SHORTFORM_ONLY_VOICES}  # 숏폼 목록(무료 8개 먼저, 크레딧을 쓰는 디자인 목소리는 뒤)
SHORTFORM_DEFAULT_VOICE = "resonant-male"  # 처음 맡기는 편(#194, 무료)
SHORTFORM_LEGACY_VOICE = "shortform-3"  # 목소리가 적혀 있지 않은 옛 숏폼 요청은 그때의 기본값으로 읽었다(#194)
KIND_CLIP, KIND_VOICE = "clip", "voice"
KIND_NARRATION = "narration"  # 12-23 #122: 숏폼 목소리 먼저(영상 없이 대본만 주고 소리 파일 하나를 받는다)
VOICE_OUTPUTS = ["with_voice"]
VOICE_LENGTH_TOLERANCE = 0.5  # 결과 길이가 원본과 이만큼(초) 넘게 다르면 422
VIDEO_KIND = "w"  # 서명 주소 종류: 써봄이 만든 완성 MP4(id = 요청 id, kind가 voice인 요청만)
OUTPUTS = ["with_subs"]  # 12-12 사용자 결정: 뮤즈는 자막 있는 판 하나만 만든다
REFERENCE_NOTE = "참고용: 뮤즈가 똑같이 따르기 어려워 비슷하게만 맞춰 주세요"
SAMPLE_KINDS = {"s": "title", "t": "caption", "u": "outro"}  # 서명 주소 종류 → 견본 이름
FONT_KINDS = ("f", "g")  # spec fonts[0], fonts[1]
FONT_DIRS = (richtext.drawing.DECOR_FONT_DIR, Path(richtext.NANUM_DIR))
FONT_TYPES = {".ttf": "font/ttf", ".otf": "font/otf"}
WIDTH, HEIGHT = 1080, 1920


class SpecError(ValueError):
    """맡길 수 없음(메시지는 화면에 그대로 보인다)."""


# ---------------------------------------------------------------- 굳히기

def caption_key(clip: models.Clip) -> str:
    """클립에 저장된 자막 모양(없으면 스타일 기본). 저장값이 모르는 key면 SpecError."""
    raw = (clip.effects or {}).get("caption") if isinstance(clip.effects, dict) else None
    if raw is not None:
        key = captions.ALIASES.get(raw, raw) if isinstance(raw, str) else raw
        if key not in captions.KEYS:
            raise SpecError("모르는 자막 모양이에요. 자막 모양을 다시 골라 주세요")
    return captions.resolve_key(raw, clip.style)


def _timeline(scenes: list[dict]) -> list[float]:
    starts, at = [], 0.0
    for scene in scenes:
        starts.append(round(at, 2))
        at += float(scene.get("seconds") or 0)
    return starts


def build_script(narrations: list[str]) -> tuple[str, list[tuple[int, int]]]:
    """장면 글(표시를 걷은 것)을 순서대로 띄어쓰기 하나로 이어 한 흐름의 대본으로, 장면마다 (시작, 끝) 글자 자리(0부터, 끝은 포함 안 함).
    해설형은 문장을 장면마다 끊어 넣으므로 이어 붙이면 원래 문장이 된다. 빈 장면은 이어 붙이지 않고 그 자리만 적는다."""
    script, spans = "", []
    for text in narrations:
        text = " ".join(str(text or "").split())
        if not text:
            spans.append((len(script), len(script)))
            continue
        if script:
            script += " "
        spans.append((len(script), len(script) + len(text)))
        script += text
    return script, spans


def _ink_draw(ink, names: list[str], lines: int) -> dict:
    info = captions.ink_info(ink)
    key = info["font"]["key"]
    return {"max_lines": lines, "font_index": names.index(key) if key in names else None, **info}


def headline_draw(key: str, names: list[str], style: str = models.CLIP_STYLE_SHORTS) -> dict:
    """위 고정 제목 그리는 법(1080×1920 기준 px). style_shorts의 실제 그리기 값에서 바로 뽑는다(두 곳이 따로 놀지 않게).
    해설형도 같은 값을 쓴다(style_story가 style_shorts의 그리기 도구를 그대로 부른다)."""
    from app.clips import style_shorts as shorts
    from app.clips.render import SAFE_LEFT, TEXT_WIDTH

    found = captions.look(key, style)
    return {"top": shorts.TOP_Y, "left": SAFE_LEFT, "width": TEXT_WIDTH, "align": "center", "line_gap": shorts.TOP_GAP,
            "small": _ink_draw(found.top_small, names, shorts.TOP_SMALL_LINES),
            "big": _ink_draw(found.top_big, names, shorts.TOP_BIG_LINES)}


def card_draw(card, names: list[str], store: dict) -> dict:
    """끝 카드(해설형) 그리는 법: 화면을 어둡게 까는 칸과 줄마다 (글, 자리, 글꼴, 크기, 색, 상자). 공통 함수(app/clips/end_card.py)의
    계획에서 바로 뽑는다(그리는 곳과 따로 놀지 않게). x·y는 1080×1920 기준 px, 글자는 왼쪽 정렬(align=left), y는 줄 위."""
    from app.clips import end_card
    from app.clips.render import SAFE_LEFT, TEXT_WIDTH

    lines = []
    for item in card.items:
        line = {"kind": item.kind, "x": round(item.x, 1), "y": round(item.y, 1), "width": round(item.width, 1)}
        if item.kind == "rule":
            line["color"] = captions.color_hex(item.color)
            line["height"] = 2
        else:
            key = item.font
            line.update({"text": item.text, "lines": list(item.lines), "font": captions.font_info(key),
                         "font_index": names.index(key) if key in names else None, "size": item.face.size,
                         "color": captions.color_hex(item.color), "line_gap": item.gap})
            if item.ink:  # 기본형·쇼츠 모양: 테두리·그림자·상자까지 그 글자 모양 그대로
                info = captions.ink_info(item.ink)
                line.update({"align": item.align, "stroke": info["stroke"], "shadow": info["shadow"],
                             "text_box": info["box"], "letter_spacing": info["letter_spacing"]})
            elif item.stroke:
                line["stroke"] = {"width": item.stroke, "color": captions.color_hex(item.stroke_fill)}
            if item.box:
                x0, y0, x1, y1, radius, color = item.box
                line["box"] = {"x": x0, "y": round(y0, 1), "width": x1 - x0, "height": round(y1 - y0, 1),
                               "radius": radius, "color": captions.color_hex(color)}
        lines.append(line)
    x0, y0, x1, y1 = card.shade
    theme = card.theme  # 줄마다 align이 있으면 그 줄이 우선(가운데 정렬 줄은 x가 가운데 좌표)
    return {"kind": "end_card", "align": "left", "left": SAFE_LEFT, "width": TEXT_WIDTH,
            "shade": {"box": [x0, y0, x1, y1], "color": captions.color_hex(theme.shade_color), "alpha": theme.shade_alpha},
            "lines": lines, "store": store}


def story_card(key: str, style: str, headline: str, post=None, text: str = ""):
    """끝 카드 계획과 그 재료(가게 이름·지역·정보 줄). post가 없으면(예전 spec) 재료 없이 상자만.
    text는 쇼츠 끝 장면 글('가게 · 지역', 가게 이름을 따로 못 찾을 때만 쓴다)."""
    from app.clips.render import Look, RenderError
    from app.clips.script import look_for
    from app.clips.style_shorts import ShortsStyle
    from app.clips.style_story import StoryStyle

    fx = fx_rules.resolve({"caption": key}, style)
    base = look_for(post, style, headline) if post is not None else Look(style=style, headline=headline)
    look = replace(base, effects=fx)
    store = {"name": look.store_name, "area": look.area, "info": [list(row) for row in look.store_info]}
    try:
        if style == models.CLIP_STYLE_SHORTS:
            shorts = ShortsStyle(look)
            plan = shorts.end_card_plan(text, shorts.title_bottom(Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))))
            return plan, store
        return StoryStyle(look).end_card_plan(), store
    except RenderError as error:
        raise SpecError(str(error)) from None


def ending_draw(key: str, names: list[str], style: str, card: dict | None = None) -> dict:
    """끝 카드 그리는 법. 두 형 모두 공통 함수(end_card.py)의 계획에서 뽑은 card_draw(줄마다 글꼴·크기·색·자리·상자)다.
    예전 쇼츠 spec(draw가 없는 center_outro)을 읽을 때는 이 함수가 빈 카드 없이 예전 모양(dim·tagline)을 만들어 낸다."""
    from app.clips import style_shorts as shorts
    from app.clips.render import SAFE_LEFT, TEXT_WIDTH

    if card is not None:
        return card
    if style == models.CLIP_STYLE_STORY:
        return card_draw(*_card_args(key, style, "", names))
    found = captions.look(key, style)
    draw = {"left": SAFE_LEFT, "width": TEXT_WIDTH, "align": "center", "dim": list(shorts.OUTRO_DIM),
            "tagline": _ink_draw(shorts.tagline_ink(found), names, 2)}
    draw["name_top"] = 760
    draw["name"] = _ink_draw(found.name, names, 2)
    return draw


def _card_args(key: str, style: str, headline: str, names: list[str], post=None):
    plan, store = story_card(key, style, headline, post)
    return plan, names, store


def font_names(key: str, style: str, with_top: bool, with_end: bool = True) -> list[str]:
    """뮤즈가 받을 글꼴 이름(처음 나온 순서, 자막 글꼴이 첫째). 해설형은 자막 글꼴 말고도 위 제목(있을 때)과 끝 카드(있을 때,
    가게 이름 display·나머지 strong)의 글꼴을 더한다. 파일은 f·g 둘뿐이라 셋째부터는 쇼츠처럼 파일 없이 이름만 남는다."""
    names = captions.fonts_of(key, style)
    if style == models.CLIP_STYLE_STORY:
        found = captions.look(key, style)
        extra = [ink.font for ink in ([found.top_small, found.top_big] if with_top else [])]
        extra += ["display", "strong"] if with_end else []
        names += [font for font in extra if font not in names]
    return names


def build(clip: models.Clip, post: models.Post, music_title: str = "") -> dict:
    """지금 클립의 장면표·디자인을 굳힌 spec. 맡길 수 없으면 SpecError."""
    if clip.style not in STYLES:
        raise SpecError("뮤즈에게는 해설형·쇼츠 자막형만 맡길 수 있어요. 스타일을 바꿔 주세요")
    key = caption_key(clip)
    try:
        caption = captions.describe(key, clip.style)
    except ValueError as error:
        raise SpecError(str(error)) from None
    raw_scenes = list(clip.scenes or [])
    if not raw_scenes:
        raise SpecError("장면이 없어요. 대본을 만들거나 장면을 직접 써 주세요")
    photos = {photo.position: photo for photo in post.photos}
    media = {item.id: item for item in clip.media}
    starts = _timeline(raw_scenes)
    total = limits.total_seconds(raw_scenes)
    story = clip.style == models.CLIP_STYLE_STORY
    scenes = []
    for index, (scene, at) in enumerate(zip(raw_scenes, starts)):
        text = str(scene.get("text") or "")
        seconds = round(float(scene.get("seconds") or 0), 2)
        item = {"index": index + 1, "at": at, "seconds": seconds, "text": text,
                "narration": " ".join(limits.plain_text(text).split())}
        media_id = limits.scene_media(scene)
        if media_id is not None:
            found = media.get(media_id)
            if found is None or found.status != models.MEDIA_READY or not found.filename:
                raise SpecError(f"{index + 1}번째 장면의 영상·사진이 아직 준비되지 않았어요")
            item.update({"source": "clip", "id": found.id, "kind": found.kind,
                         "source_start": round(float(scene.get("start") or 0), 2) if found.kind == "video" else 0})
        else:
            photo = photos.get(scene.get("photo"))
            if photo is None:
                raise SpecError(f"{index + 1}번째 장면의 사진을 찾을 수 없어요")
            item.update({"source": "post", "id": photo.id, "kind": "photo", "source_start": 0})
        if story:  # 해설형 자막 덩어리(' / '로 끊은 곳) 시간: 써봄이 읽는 속도로 정한 그대로
            item["captions"] = [{"from": round(at + a, 2), "until": round(at + b, 2), "text": chunk}
                                for a, b, chunk in limits.caption_chunks(text, seconds)]
        scenes.append(item)
    fx = fx_rules.resolve(clip.effects, clip.style)
    headline = None
    small, big = limits.top_title_parts(clip.headline or "")
    names = font_names(key, clip.style, bool(small or big), fx.blog_tag)
    if small or big:  # 해설형도 쇼츠처럼(12-12). 예전 해설형 클립은 headline이 비어 있어 그대로 없다
        headline = {"small": small, "big": big, "from": 0, "until": total,
                    "draw": headline_draw(key, names, clip.style)}
    script, spans = build_script([scene["narration"] for scene in scenes])
    for scene, (begin, end) in zip(scenes, spans):
        scene["script_from"], scene["script_until"] = begin, end
    last = scenes[-1]
    if story:  # 마지막 장면(추천 한 문장)이 끝난 뒤 화면을 어둡게 하고 가게 정보 카드(정보형 끝 카드와 같은 모양)가 붙는다(blog_tag를 끄면 없음). 영상은 그만큼 길어진다
        from app.clips.style_story import OUTRO_SECONDS, OUTRO_FADE

        ending = None
        if fx.blog_tag:
            plan, store = story_card(key, clip.style, limits.clean_top_title(clip.headline or ""), post)
            ending = {"text": limits.OUTRO_TAGLINE, "at": total, "seconds": OUTRO_SECONDS, "fade": OUTRO_FADE,
                      "place": "center_outro", "kind": "end_card",
                      "draw": ending_draw(key, names, clip.style, card_draw(plan, names, store))}
        if ending and headline:
            headline["until"] = round(total + OUTRO_SECONDS, 2)
    else:
        # 쇼츠: 마지막 장면 위에 끝 카드(해설형과 같은 공통 카드, 모양은 쇼츠 자막 모양). 장면 길이 안에서 보인다
        plan, store = story_card(key, clip.style, limits.clean_top_title(clip.headline or ""), post,
                                 limits.plain_text(last["text"]))
        ending = {"text": limits.OUTRO_TAGLINE, "at": last["at"], "seconds": last["seconds"], "place": "center_outro",
                  "kind": "end_card", "draw": ending_draw(key, names, clip.style, card_draw(plan, names, store))}
    return {
        "version": SPEC_VERSION,
        "outputs": list(OUTPUTS),  # 새 요청만 이 칸이 있다(예전 요청의 no_subs 결과는 화면에서 접어 둔다)
        "clip_id": clip.id,
        "style": clip.style,
        "headline_raw": clip.headline or "",
        "headline": headline,
        "caption": caption,
        "fonts": names,
        "script": script,
        "scenes": scenes,
        "total_seconds": total,
        "ending": ending,
        "reference": {
            "note": REFERENCE_NOTE,
            "music": music_title or None,
            "sound": clip.sound or models.CLIP_SOUND_MUSIC,
            "voice": clip.voice_status == "ready",
            "effects": {name: value for name, value in fx.as_dict().items() if name not in ("caption", "blog_tag")},
        },
    }


def kind_of(spec: dict | None) -> str:
    """요청 spec의 종류: 'voice'(목소리 입히기), 'narration'(숏폼 목소리 먼저, #122) 아니면 'clip'(예전 방식·글에서 바로 보낸 것 포함)."""
    kind = spec.get("kind") if isinstance(spec, dict) else None
    return kind if kind in (KIND_VOICE, KIND_NARRATION) else KIND_CLIP


def expected_variants(spec: dict | None) -> tuple[str, ...]:
    """이 요청에 올릴 수 있는 결과 칸. 목소리 요청은 with_voice만, 목소리 먼저는 narration만, 나머지는 예전 그대로(with_subs, 옛 no_subs)."""
    kind = kind_of(spec)
    if kind == KIND_VOICE:
        return ("with_voice",)
    if kind == KIND_NARRATION:
        return tuple(NARRATION_OUTPUTS)
    return ("with_subs", "no_subs")


def build_voice(clip: models.Clip, voice: str) -> dict:
    """[뮤즈에게 목소리 입히기]: 완성된 써봄 영상과 장면 시간·대본을 굳힌 spec. 맡길 수 없으면 SpecError.
    영상의 그림·자막은 건드리지 않으므로 자막 모양·글꼴·견본은 굳히지 않는다(스타일 제한도 없다)."""
    if voice not in VOICES:
        raise SpecError("모르는 목소리예요. 목록에서 골라 주세요")
    if clip.status != models.CLIP_DONE or not clip.video_path:
        raise SpecError("써봄 영상을 먼저 만들어 주세요")
    if clip.voice_status == "ready":
        raise SpecError("녹음한 목소리가 들어 있어 목소리를 더 입힐 수 없어요. 목소리 없이 다시 만든 뒤 맡겨 주세요")
    script, scenes = _voice_scenes(clip.scenes, "장면이 없어요. 대본을 만들거나 장면을 직접 써 주세요")
    return {
        "version": SPEC_VERSION,
        "kind": KIND_VOICE,
        "outputs": list(VOICE_OUTPUTS),
        "clip_id": clip.id,
        "voice": voice,
        "script": script,
        "scenes": scenes,
        "video_seconds": round(float(clip.video_seconds or 0), 2),
        "video_stamp": clip.rendered_at.isoformat() if clip.rendered_at else "",  # 영상을 다시 만들면 옛 주소는 막는다
    }


def _voice_scenes(raw: list | None, empty: str) -> tuple[str, list[dict]]:
    """목소리 요청의 (한 흐름 대본, 장면들: index·at·seconds·text·narration·script_from·script_until). 장면이 없으면 SpecError(empty)."""
    raw_scenes = [scene for scene in raw or [] if isinstance(scene, dict)]
    if not raw_scenes:
        raise SpecError(empty)
    starts = _timeline(raw_scenes)
    scenes = []
    for index, (scene, at) in enumerate(zip(raw_scenes, starts)):
        text = str(scene.get("text") or "")
        scenes.append({"index": index + 1, "at": at, "seconds": round(float(scene.get("seconds") or 0), 2), "text": text,
                       "narration": " ".join(limits.plain_text(text).split())})
    script, spans = build_script([scene["narration"] for scene in scenes])
    for scene, (begin, end) in zip(scenes, spans):
        scene["script_from"], scene["script_until"] = begin, end
    return script, scenes


# ---------------------------------------------------------------- 숏폼 목소리(12-21 #95)

SOURCE_SHORTFORM = "shortform"  # 피드 voice 항목의 source 칸: 숏폼 요청만 이 칸이 있다(클립 목소리 요청은 칸 없음)
SHORTFORM_VOICE_STATES = (models.SF_FINAL_REVIEW, models.SF_APPROVED)  # 완성 영상이 있는 단계에서만 맡긴다
SHORTFORM_VOICE_NOTE = ("숏폼(블로그 글이 아닌 정보 영상)이에요. 가게 이름·주소 칸은 비어 있고, title은 숏폼 제목이에요. "
                        "숫자·연도·단위는 읽는 방식대로 풀어 읽되 자막은 그대로 둡니다")


def shortform_voice_refusal(sf: models.Shortform) -> str:
    """숏폼 완성 영상에 뮤즈 목소리를 입힐 수 없는 까닭(비면 맡길 수 있다). 화면이 버튼을 막고 그대로 보여 준다."""
    if sf.status not in SHORTFORM_VOICE_STATES or not sf.video_path:
        return "영상을 먼저 만들어 주세요(영상 확인이나 완성 단계에서 맡길 수 있어요)"
    if sf.voice_path:
        return "목소리가 들어간 영상이에요. 목소리 없이 다시 만든 뒤 맡겨 주세요"
    from app.shortform import finish

    if finish.approval_refusal(sf):  # 고화질로 다시 만들면 버릴 영상에 크레딧을 쓰지 않는다(이슈 #179)
        return "아직 저화질 초안이에요. 고화질로 만든 뒤에 맡겨 주세요"
    return ""


def build_shortform_voice(sf: models.Shortform, voice: str) -> dict:
    """[뮤즈에게 목소리 입히기](숏폼): 목소리 없이 만든 완성 영상과 장면 시간·대본을 굳힌 spec(클립 build_voice와 같은 모양에
    source·shortform_id만 더한다). 영상 표식은 영상 파일 경로(영상을 다시 만들면 새 이름이 되어 옛 주소가 막힌다)."""
    if voice not in SHORTFORM_VOICES:
        raise SpecError("모르는 목소리예요. 목록에서 골라 주세요")
    reason = shortform_voice_refusal(sf)
    if reason:
        raise SpecError(reason)
    script, scenes = _voice_scenes(sf.scenes, "장면이 없어요. 대본을 먼저 만들어 주세요")
    return {
        "version": SPEC_VERSION,
        "kind": KIND_VOICE,
        "source": SOURCE_SHORTFORM,
        "outputs": list(VOICE_OUTPUTS),
        "shortform_id": sf.id,
        "voice": voice,
        "script": script,
        "scenes": scenes,
        "video_seconds": round(float(sf.video_seconds or 0), 2),
        "video_stamp": sf.video_path,
    }


def is_shortform(spec: dict | None) -> bool:
    return isinstance(spec, dict) and spec.get("source") == SOURCE_SHORTFORM


def voice_feed_fields(spec: dict, request_id: int, sign) -> dict:
    """목소리 요청의 피드 항목에 더할 칸. sign(kind, id) → 전체 서명 주소."""
    scenes = [{key: scene[key] for key in ("index", "at", "seconds", "text", "narration", "script_from", "script_until")
               if key in scene} for scene in spec.get("scenes") or []]
    fields = {
        "kind": KIND_VOICE,
        "follow": "strict",
        "instructions": VOICE_INSTRUCTIONS,
        "outputs": list(VOICE_OUTPUTS),
        "voice": spec.get("voice") or DEFAULT_VOICE,
        "video": {"url": sign(VIDEO_KIND, request_id), "seconds": spec.get("video_seconds")},
        "total_seconds": spec.get("video_seconds"),
        "script": spec.get("script") or "",
        "scenes": scenes,
    }
    if is_shortform(spec):  # 숏폼 요청만: 어디서 왔는지와 읽을 때 알 점(클립 목소리 항목 모양은 그대로)
        fields["source"] = SOURCE_SHORTFORM
        fields["instructions"] = f"{VOICE_INSTRUCTIONS}. {SHORTFORM_VOICE_NOTE}"
    return fields


# ---------------------------------------------------------------- 숏폼 목소리 먼저(12-23 #122)
# 영상이 아직 없다: 대본 승인 뒤 뮤즈가 자연스러운 속도로 편 전체를 한 번에 이어 읽은 소리 파일 하나를 돌려주고, 써봄이 그 목소리에
# 장면 길이·자막을 맞춘다(올린 목소리와 같은 자리). 영상 주소·video_stamp 대신 굳힌 장면 글(읽는 말)로 낡음을 가른다(#136).

NARRATION_OUTPUTS = ["narration"]
NARRATION_FORMATS = ["m4a", "mp3", "wav", "mp4"]  # mp4는 소리 트랙이 든 것(뮤즈가 소리만 내보내지 못할 때)
NARRATION_MAX_ATTEMPTS = 3  # 첫 부탁 + 자동 다시 부탁 2번
# 받을 수 있는 가장 긴 소리(app/muse_results.MAX_SECONDS와 같은 값, 시험으로 고정). 숏폼 목표 60초는 넣지 않는다: 대본이 길면
# 자연스럽게 읽어도 60초를 넘는데, 60초를 적으면 뮤즈가 서두르거나 못 지킬 부탁이 된다(12-23 [메인])
NARRATION_LIMIT_SECONDS = 120.0
NARRATION_FAST = 7.0  # 자연스러운 빠르기 범위(초당 음절): 이보다 빨리 읽으면 최소 길이
NARRATION_SLOW = 5.5  # 이보다 천천히 읽으면 최대 길이(장면 사이 쉼 NARRATION_SCENE_PAUSE를 더한다)
NARRATION_PACE = 6.0  # 맡기기 전 화면의 "자연스럽게 읽으면 약 N초"
NARRATION_SCENE_PAUSE = 0.4
NARRATION_INSTRUCTIONS = (
    "영상은 없어요. script를 한 사람이 한 번에 이어 읽은 소리 파일 하나만 narration 칸으로 올려 주세요. "
    "낱말 그대로 읽고(문장을 고치거나 줄이거나 더하지 마세요), 써봄이 이 목소리 길이에 맞춰 영상을 만듭니다. "
    "attempt가 2 이상이면 previous_issues(장면 번호와 이유)를 고쳐 다시 읽어 주세요")
NARRATION_READING = [
    "자연스러운 말 속도로 읽어 주세요. 영상 길이에 맞추려고 빨리 읽지 마세요(영상이 목소리에 맞춰집니다).",
    "장면(scenes) 사이에는 짧게 쉬어 주세요(0.3~0.6초쯤). 문장 중간에서는 길게 쉬지 마세요.",
    "배경 음악·효과음 없이 목소리만 넣어 주세요.",
    "숫자·연도·단위는 읽는 방식대로 풀어 읽되 낱말은 바꾸지 마세요.",
    "total_seconds의 min~max는 이 대본을 자연스럽게 읽었을 때의 길이예요. 조금 벗어나도 괜찮으니 맞추려고 서두르지 마세요.",
]


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_LATIN = re.compile(r"[A-Za-z]+")
_VOWELS = re.compile(r"[aeiouy]+")


def _number_syllables(raw: str) -> int:
    """숫자를 한국어로 읽는 음절 수: 1889 → 천팔백팔십구 6, 1,000 → 천 1, 3.5 → 삼점오 3."""
    whole, _, decimals = raw.replace(",", "").partition(".")
    digits = whole.lstrip("0")
    count = 1 if not digits else 0  # 0 → 영
    for start in range(len(digits) % 4 - 4 if len(digits) % 4 else 0, len(digits), 4):  # 네 자리씩(만·억 …)
        group = digits[max(start, 0):start + 4]
        for place, digit in enumerate(reversed(group)):
            if digit != "0":
                count += 1 + (place > 0) - (place > 0 and digit == "1")
        if start + 4 < len(digits) and group.strip("0"):
            count += 1
    return count + (1 + len(decimals) if decimals else 0)


def _latin_syllables(word: str) -> int:
    """영문 낱말을 읽는 음절 수(대략): 대문자 약자(USB)는 글자마다, 그 밖은 모음 묶음 수와 글자 수/2.5 가운데 큰 것."""
    if len(word) > 1 and word.isupper():
        return len(word)
    return max(len(_VOWELS.findall(word.lower())), round(len(word) / 2.5), 1)


def reading_syllables(text: str) -> float:
    """소리 내어 읽는 음절 수(목소리 빠르기·바라는 길이용). 자막용 limits.syllables는 숫자를 0.5로 세어, 숫자가 많은 장면이
    실제보다 느리게 읽은 것처럼 보인다."""
    plain = limits.plain_text(str(text or ""))
    count = sum(_number_syllables(match.group()) for match in _NUMBER.finditer(plain))
    count += sum(_latin_syllables(match.group()) for match in _LATIN.finditer(plain))
    return float(count + sum(1 for char in _LATIN.sub(" ", _NUMBER.sub(" ", plain)) if char.isalpha()))


def _read_seconds(narrations: list[str], pace: float) -> float:
    pauses = NARRATION_SCENE_PAUSE * max(len(narrations) - 1, 0)
    return sum(reading_syllables(text) for text in narrations) / pace + pauses


def narration_estimate(narrations: list[str]) -> float:
    """대본을 자연스럽게 읽으면 걸리는 시간(초, 맡기기 전 화면용)."""
    return round(_read_seconds(narrations, NARRATION_PACE), 1)


def narration_range(narrations: list[str]) -> dict:
    """바라는 전체 길이(초): 대본을 자연스러운 빠르기(초당 5.5~7음절 + 장면 사이 쉼)로 읽은 길이. 60초로 누르지 않는다."""
    low = _read_seconds(narrations, NARRATION_FAST)
    high = min(_read_seconds(narrations, NARRATION_SLOW), NARRATION_LIMIT_SECONDS)
    return {"min": round(min(low, high), 1), "max": round(high, 1), "limit": NARRATION_LIMIT_SECONDS}


def build_shortform_narration(sf: models.Shortform, voice: str, *, script_key: str, approved: str, attempt: int = 1,
                              previous_issues: list[dict] | None = None, chain: int | None = None) -> dict:
    """[뮤즈에게 목소리 먼저 맡기기]의 spec. 장면마다 {n, text, narration, script_from, script_until}(시각 없음: 목소리가 정한다).
    읽는 말(script_key, 대본 해시)이 지금 숏폼과 다르면 그 요청은 낡았다(app/shortform/narration.stale_reason). approved(승인 ② 시각
    표식)는 기록만 한다(#136).
    chain은 같은 부탁의 첫 요청 id(자동 다시 부탁끼리 묶는다, 첫 요청은 만든 뒤 채운다). 맡길 수 없으면 SpecError."""
    if voice not in SHORTFORM_VOICES:
        raise SpecError("모르는 목소리예요. 목록에서 골라 주세요")
    raw = [scene for scene in sf.scenes or [] if isinstance(scene, dict)]
    if not raw:
        raise SpecError("장면이 없어요. 대본을 먼저 만들어 주세요")
    scenes = []
    for index, scene in enumerate(raw, start=1):
        text = str(scene.get("text") or "")
        scenes.append({"n": int(scene.get("n") or index), "text": text, "narration": " ".join(limits.plain_text(text).split())})
    script, spans = build_script([scene["narration"] for scene in scenes])
    for scene, (begin, end) in zip(scenes, spans):
        scene["script_from"], scene["script_until"] = begin, end
    issues = [{"scene": item.get("scene"), "issue": str(item.get("issue") or "")[:200]}
              for item in previous_issues or [] if isinstance(item, dict)]
    return {
        "version": SPEC_VERSION,
        "kind": KIND_NARRATION,
        "source": SOURCE_SHORTFORM,
        "outputs": list(NARRATION_OUTPUTS),
        "shortform_id": sf.id,
        "voice": voice,
        "script": script,
        "scenes": scenes,
        "total_seconds": narration_range([scene["narration"] for scene in scenes]),
        "script_key": script_key,
        "script_approved_at": approved,  # 승인 ② 시각 표식(app/shortform/narration.approved_stamp)
        "attempt": int(attempt),
        "previous_issues": issues if attempt > 1 else [],
        "chain": chain,
    }


def narration_feed_fields(spec: dict) -> dict:
    """목소리 먼저 요청의 피드 항목에 더할 칸(영상 주소 없음)."""
    scenes = [{key: scene[key] for key in ("n", "text", "narration", "script_from", "script_until") if key in scene}
              for scene in spec.get("scenes") or []]
    return {
        "kind": KIND_NARRATION,
        "source": SOURCE_SHORTFORM,
        "follow": "strict",
        "instructions": f"{NARRATION_INSTRUCTIONS}. {SHORTFORM_VOICE_NOTE}",
        "reading": list(NARRATION_READING),
        "outputs": list(NARRATION_OUTPUTS),
        "formats": list(NARRATION_FORMATS),
        "voice": spec.get("voice") or SHORTFORM_LEGACY_VOICE,
        "script": spec.get("script") or "",
        "scenes": scenes,
        "total_seconds": dict(spec.get("total_seconds") or {}),
        "attempt": int(spec.get("attempt") or 1),
        "max_attempts": NARRATION_MAX_ATTEMPTS,
        "previous_issues": list(spec.get("previous_issues") or []),
    }


def is_narration(spec: dict | None) -> bool:
    return kind_of(spec) == KIND_NARRATION


def media_refs(spec: dict | None) -> set[int]:
    """spec 장면이 쓰는 클립 소재 id(클립 소재 사진도 피드 주소로 내보내기 위해)."""
    if not isinstance(spec, dict):
        return set()
    return {int(scene["id"]) for scene in spec.get("scenes") or [] if scene.get("source") == "clip"}


# ---------------------------------------------------------------- 피드 항목

def feed_fields(spec: dict, request_id: int, sign) -> dict:
    """피드 항목에 더할 칸. sign(kind, id) → 전체 서명 주소."""
    scenes = []
    raw_scenes = list(spec.get("scenes") or [])
    script, spans = spec.get("script"), None
    if not isinstance(script, str):  # 예전 spec(version 1): 장면 글에서 바로 이어 만든다
        script, spans = build_script([scene.get("narration") or "" for scene in raw_scenes])
    for number, scene in enumerate(raw_scenes):
        kind = "p" if scene.get("source") == "post" else "v"
        entry = {key: scene[key] for key in ("index", "kind", "at", "seconds", "source_start", "text", "narration",
                             "script_from", "script_until") if key in scene}
        if spans is not None:
            entry["script_from"], entry["script_until"] = spans[number]
        entry["media_id"] = f"{kind}{scene['id']}"
        entry["url"] = sign(kind, int(scene["id"]))
        if "captions" in scene:
            entry["captions"] = scene["captions"]
        scenes.append(entry)
    fonts = []
    for kind, name in zip(FONT_KINDS, spec.get("fonts") or []):
        path = font_file(name)
        info = served_font_info(name, path)
        fonts.append({"family": info["family"], "google_fonts": info["google_fonts"], "weight": info["weight"],
                      "file": path.name if path else None, "url": sign(kind, request_id) if path else None})
    headline = spec.get("headline")
    if isinstance(headline, dict) and "draw" not in headline:  # 예전 spec: 저장된 자막 모양 키로 지금 값을 뽑는다
        names = list(spec.get("fonts") or [])
        headline = {**headline, "draw": headline_draw((spec.get("caption") or {}).get("key") or "", names,
                                                      spec.get("style") or models.CLIP_STYLE_SHORTS)}
    ending = spec.get("ending")
    if isinstance(ending, dict) and ending.get("place") == "center_outro" and "draw" not in ending:  # 예전 쇼츠 spec
        try:
            ending = {**ending, "draw": ending_draw((spec.get("caption") or {}).get("key") or "", list(spec.get("fonts") or []),
                                                    spec.get("style") or models.CLIP_STYLE_SHORTS)}
        except ValueError:
            pass
    return {
        "follow": "strict",
        "instructions": INSTRUCTIONS,
        "outputs": list(OUTPUTS),
        "style": spec.get("style"),
        "headline": headline,
        "caption": spec.get("caption"),
        "script": script,
        "scenes": scenes,
        "total_seconds": spec.get("total_seconds"),
        "ending": ending,
        "fonts": fonts,
        "samples": [{"scene": name, "url": sign(kind, request_id)} for kind, name in SAMPLE_KINDS.items()],
        "reference": spec.get("reference"),
    }


# ---------------------------------------------------------------- 글꼴 파일

def font_source(name: str) -> str:
    """글꼴 이름 → 그릴 때 쓰는 파일(렌더러와 같은 함수)."""
    return richtext.font_path(name)


def _intended_path(name: str) -> Path | None:
    """글꼴 이름이 원래 가리키는 파일(대체되지 않았다면 이 파일이 그려진다)."""
    if name == "display":
        return Path(richtext.BLACK_HAN)
    if name == "strong":
        return Path(richtext.STRONG_FONTS[0])
    raw = richtext.FONT_FILES.get(name)
    return Path(raw) if raw else None


def served_font_info(name: str, path: Path | None) -> dict:
    """내주는 글꼴 파일에 맞는 family 이름·Google Fonts 이름·굵기. 꾸밈 글꼴이 없어 다른 글꼴로 대체됐으면
    이름 쪽 family(예: Gaegu)가 아니라 실제 파일(예: 나눔스퀘어)의 이름을 적는다(뮤즈가 엉뚱한 글꼴을 받지 않게)."""
    info = captions.font_info(name)
    if path is None:
        return info
    intended = _intended_path(name)
    if intended is not None and path == intended.resolve():
        return info
    for other in captions.FONT_FAMILIES:
        other_path = _intended_path(other)
        if other != name and other_path is not None and path == other_path.resolve():
            return captions.font_info(other)
    return {"key": name, "family": path.stem, "google_fonts": None, "weight": 400}


def font_file(name: str) -> Path | None:
    """글꼴 이름 → 서버 이미지의 OFL 글꼴 파일(정해 둔 폴더 안, ttf·otf만). 없으면 None."""
    if name not in captions.FONT_FAMILIES:
        return None
    path = Path(font_source(name)).resolve()
    if path.suffix.lower() not in FONT_TYPES or not path.is_file():
        return None
    if not any(path.is_relative_to(Path(folder).resolve()) for folder in FONT_DIRS):
        return None
    return path


def font_for(spec: dict, kind: str) -> tuple[Path, str] | None:
    names = list(spec.get("fonts") or [])
    index = FONT_KINDS.index(kind)
    if index >= len(names):
        return None
    path = font_file(names[index])
    return (path, FONT_TYPES[path.suffix.lower()]) if path else None


# ---------------------------------------------------------------- 견본 PNG

def sample_dir(request_id: int) -> str:
    return f"muse/{int(request_id)}"


def _background(scene: dict, post: models.Post, clip_media: dict[int, models.ClipMedia], root: Path) -> Image.Image:
    """장면 소재를 화면 가득(1080×1920)으로. 영상 장면은 작은 그림(thumb), 못 열면 어두운 바탕."""
    path, _ = _scene_source(scene, post, clip_media, root)
    try:
        if path is not None and path.is_file():
            with Image.open(path) as image:
                return ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), (WIDTH, HEIGHT),
                                    Image.Resampling.LANCZOS)
    except (OSError, ValueError):
        logger.warning("muse sample background failed", extra={"stage": "muse_sample"})
    return Image.new("RGB", (WIDTH, HEIGHT), (40, 40, 40))


def _caption_scene(scenes: list[dict]) -> dict:
    """자막 견본에 쓸 장면: 핵심어가 있는 가운데 장면, 없으면 둘째 장면(하나뿐이면 첫 장면)."""
    middle = scenes[1:-1] or scenes[1:] or scenes
    return next((scene for scene in middle if limits.has_marks(scene.get("text") or "")), middle[0])


def _paste_top(renderer, layer: Image.Image) -> None:
    """해설형 견본에 위 고정 제목 그림(위쪽 띠)을 얹는다. 제목이 비면 아무것도 안 한다."""
    top = io.BytesIO()
    if renderer.top_png(top):
        top.seek(0)
        with Image.open(top) as image:
            layer.alpha_composite(image.convert("RGBA"))


def _overlay(spec: dict, scene: dict, which: str) -> Image.Image:
    """써봄 렌더러가 그 장면에 얹는 자막 그림(1080×1920, 투명)."""
    from app.clips.render import Look

    style = spec.get("style")
    key = (spec.get("caption") or {}).get("key") or ""
    fx = fx_rules.resolve({"caption": key}, style)
    text = str(scene.get("text") or "")
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    if style == models.CLIP_STYLE_STORY:
        from app.clips.style_story import CAPTION_BAND, CAPTION_CENTER, StoryStyle

        store = ((spec.get("ending") or {}).get("draw") or {}).get("store") or {}  # spec에 굳힌 가게 정보(글을 나중에 고쳐도 같은 견본)
        renderer = StoryStyle(Look(style=style, headline=spec.get("headline_raw") or "", effects=fx,
                                   keywords=limits.has_marks(text), store_name=str(store.get("name") or ""),
                                   area=str(store.get("area") or ""),
                                   store_info=tuple((str(a), str(b)) for a, b in (store.get("info") or []))))
        if which == "outro":  # 끝 카드 견본: 화면을 어둡게 + 가게 정보 카드(정보형 끝 카드와 같은 모양) + 위 제목
            card = io.BytesIO()
            renderer.outro_png(card)
            card.seek(0)
            with Image.open(card) as image:
                layer.alpha_composite(image.convert("RGBA"))
            _paste_top(renderer, layer)
            return layer
        chunks = limits.caption_chunks(text, float(scene.get("seconds") or 2))
        if which == "title":  # 제목 견본에는 위 고정 제목도 함께(headline이 없으면 그리지 않는다)
            _paste_top(renderer, layer)
        if not chunks:
            return layer
        band = io.BytesIO()  # 렌더러는 파일 자리에 PNG를 쓴다(디스크 대신 메모리)
        # 자막 견본은 핵심어(==)가 든 덩어리를 보여 준다(핵심어 색이 보이게). 제목 견본은 첫 덩어리
        chunk = chunks[0][2] if which == "title" else next((c[2] for c in chunks if limits.has_marks(c[2])), chunks[0][2])
        renderer.chunk_png(chunk, band)
        band.seek(0)
        with Image.open(band) as image:
            layer.alpha_composite(image.convert("RGBA"), (0, round(CAPTION_CENTER - CAPTION_BAND / 2)))
        return layer
    from app.clips.style_shorts import ShortsStyle

    store = ((spec.get("ending") or {}).get("draw") or {}).get("store") or {}  # spec에 굳힌 가게 정보(끝 카드 견본)
    renderer = ShortsStyle(Look(style=style, headline=spec.get("headline_raw") or "", effects=fx,
                                store_name=str(store.get("name") or ""), area=str(store.get("area") or ""),
                                store_info=tuple((str(a), str(b)) for a, b in (store.get("info") or []))))
    out = io.BytesIO()
    kind = {"title": "hook", "caption": "body", "outro": "outro"}[which]
    renderer.caption_png(limits.strip_breaks(text), kind, out)
    out.seek(0)
    with Image.open(out) as image:
        layer.alpha_composite(image.convert("RGBA"))
    return layer


SAMPLE_FAIL_SECONDS = 300  # 견본 그리기에 실패하면 (요청, 종류)별로 이만큼 다시 그리지 않고 바로 503
_sample_failed: dict[tuple[int, str], float] = {}
_sample_locks: dict[tuple[int, str], threading.Lock] = {}
_sample_state = threading.Lock()


class SampleUnavailable(RuntimeError):
    """최근에 그리기에 실패한 견본(기억하는 동안은 다시 그리지 않는다)."""


def reset_samples() -> None:
    with _sample_state:
        _sample_failed.clear()
        _sample_locks.clear()


def _sample_lock(key: tuple[int, str]) -> threading.Lock:
    with _sample_state:
        return _sample_locks.setdefault(key, threading.Lock())


def _recently_failed(key: tuple[int, str]) -> bool:
    with _sample_state:
        failed = _sample_failed.get(key)
        if failed is None:
            return False
        if time.monotonic() - failed < SAMPLE_FAIL_SECONDS:
            return True
        del _sample_failed[key]
        return False


def _scene_source(scene: dict, post: models.Post, clip_media: dict[int, models.ClipMedia],
                  root: Path) -> tuple[Path | None, bool]:
    """장면 소재 → (그릴 때 쓰는 실제 파일, 얼굴 가림 여부). 글 사진은 display_path(가림이면 모자이크 파일)."""
    if scene.get("source") == "post":
        photo = next((p for p in post.photos if p.id == scene.get("id")), None)
        if photo is not None:
            return display_path(photo, root), bool(photo.blur_faces)
        return None, False
    item = clip_media.get(int(scene.get("id") or 0))
    if item is not None:
        return root / (item.filename if item.kind == "photo" else (item.thumb or "")), False
    return None, False


def _fingerprint(scene: dict, post: models.Post, clip_media: dict[int, models.ClipMedia], root: Path) -> str:
    """견본 입력 지문: (종류, id, 실제 파일 경로, mtime·크기, 가림 여부)의 sha256 앞 16자.

    얼굴 가림을 켜거나 사진을 바꾸면 지문이 달라져 새로 그린다(지우기 훅을 곳곳에 다는 것보다 빠뜨릴 곳이 없다)."""
    path, blurred = _scene_source(scene, post, clip_media, root)
    stat = path.stat() if path is not None and path.is_file() else None
    parts = [str(scene.get("source") or ""), str(scene.get("id") or ""), str(path or ""),
             str(stat.st_mtime_ns if stat else ""), str(stat.st_size if stat else ""), "blur" if blurred else "plain"]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


def _draw(spec: dict, scene: dict, which: str, post: models.Post, clip_media: dict[int, models.ClipMedia],
          root: Path) -> Image.Image:
    image = _background(scene, post, clip_media, root).convert("RGBA")
    image.alpha_composite(_overlay(spec, scene, which))
    return image.convert("RGB")


def remove_samples(request_id: int) -> None:
    """그 요청의 견본 PNG를 지운다(받은 결과 영상은 그대로). 기억한 실패·잠금도 잊는다."""
    folder = Path(get_settings().upload_dir) / sample_dir(request_id)
    for path in folder.glob("sample-*.png"):
        path.unlink(missing_ok=True)
    with _sample_state:
        for kind in SAMPLE_KINDS:
            _sample_failed.pop((int(request_id), kind), None)
            _sample_locks.pop((int(request_id), kind), None)


def sample_file(request: models.MuseRequest, post: models.Post, clip_media: dict[int, models.ClipMedia],
                kind: str) -> Path:
    """견본 PNG(입력 지문이 같으면 그려 둔 것을 다시 쓴다). 동기 함수: 경로 함수가 스레드에서 부른다.

    파일 이름은 `sample-<이름>-<지문>.png`. 지문이 바뀌면 새로 그리고 같은 요청의 옛 견본은 지운다.
    같은 (요청, 종류)는 한 번에 하나만 그리고, 실패하면 SAMPLE_FAIL_SECONDS 동안 SampleUnavailable(그리지 않음)."""
    which = SAMPLE_KINDS[kind]
    key = (int(request.id), kind)
    if _recently_failed(key):
        raise SampleUnavailable(kind)
    root = Path(get_settings().upload_dir)
    folder = root / sample_dir(request.id)
    spec = request.spec or {}
    scenes = list(spec.get("scenes") or [])
    scene = scenes[0] if which == "title" else scenes[-1] if which == "outro" else _caption_scene(scenes)
    try:
        path = folder / f"sample-{which}-{_fingerprint(scene, post, clip_media, root)}.png"
    except Exception:
        _remember_failure(key)
        raise
    if path.is_file():
        return path
    with _sample_lock(key):
        if path.is_file():  # 기다리는 동안 다른 요청이 그렸다
            return path
        if _recently_failed(key):
            raise SampleUnavailable(kind)
        temp = folder / f".sample-{which}-{uuid.uuid4().hex}.png"
        try:
            image = _draw(spec, scene, which, post, clip_media, root)
            folder.mkdir(parents=True, exist_ok=True)
            image.save(temp, "PNG", optimize=True)
            os.replace(temp, path)
        except Exception:
            _remember_failure(key)
            raise
        finally:
            temp.unlink(missing_ok=True)
        for old in folder.glob(f"sample-{which}*.png"):  # 지문이 다른 옛 견본(예전 이름 sample-<이름>.png 포함)
            if old != path:
                old.unlink(missing_ok=True)
    return path


def _remember_failure(key: tuple[int, str]) -> None:
    with _sample_state:
        _sample_failed[key] = time.monotonic()
