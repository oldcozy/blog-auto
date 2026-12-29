"""숏폼 영상 만들기(이슈 #5, docs/tasks/shortform-design.md 3-2): 숏폼 장면 → clips.render.SceneInput → clips.render.render().

렌더러(app/clips/render.py)는 고치지 않고 함수로 부른다. 스타일은 숏폼 해설형 `explain`(app/clips/style_explain.py).
- 장면 그림: 올린 영상 조각(upload_video)은 video=True·duration=seconds → 기존 video_chain. 장면과 길이가 다르면
  clip_fit.py가 속도를 바꿔 처음부터 끝까지 보이게 맞춘다(이슈 #149, 남는 것만 끝을 자르거나 마지막 화면에서 멈춤). H.264가 아니거나 HDR이거나 1080 넘는 해상도면 먼저 clips.media.convert(클립과 같은 방식)로 작업 폴더에
  바꿔 쓴다(원본은 그대로). 올린 그림(upload)·AI 그림(gen_image)은 확대·이동. 글자 카드(card)는 #82가 그린 카드 그림
  (visual.path)을 작업 폴더에 복사해 쓰고(사용자가 고친 문구), 그림이 없을 때만 여기서 그린다. 카드는 확대·컷 없이
- 장면 길이·자막 시간(기준 하나, 이슈 #77 [메인] 6): 목소리가 있으면 장면 경계는 shortform.voice.timing(sf.scenes, voice_words,
  voice_seconds) 그대로(목소리 걸음이 화면에 적은 장면 길이와 같다). 자막은 한 번에 한 줄(반 문장, 이슈 #94): 같은 timing을 한 줄씩
  끊은 글(style_explain.line_text)로 한 번 더 불러 낱말 시각을 얻고(style_explain.regroup으로 한 줄씩 다시 묶음) 장면 길이 안으로
  자른 뒤, CAPTION_LEAST초보다 짧은 조각은 경계를 옮기거나 이웃과 합친다(style_explain.hold, 이슈 #137).
  목소리가 없으면(voice_mode none) 영상 조각 장면은 조각 제 길이(60초 상한), 그림·카드 장면은 장면 seconds 그대로(목소리 걸음
  jobs.unvoiced_seconds가 읽는 속도 × style_explain.SLOW(1.2, 이슈 #94)로 채운 값. 화면·뮤즈 요청서와 같은 값, PR #97 검토 1).
  저장값이 없을 때만 읽는 속도 × SLOW로 센다. 자막 조각 수는 조각마다 CAPTION_LEAST초 넘게 보이도록 장면 길이로 정한다
  (style_explain.pieces_for)
- 소리: 장면을 이어 붙인 뒤 배경음·효과음을 목소리와 섞어 소리만 갈아 끼운다(soundtrack.py, 이슈 #147). 안 되면 목소리만.
  소리 설정만 바뀐 편(RenderJob.remix)은 지금 영상의 화면을 그대로 쓰고 그 일만 한다(remix_job). 영상 조각의 원래 소리는 쓰지 않는다(sound=music + audio=False → 현장 소리 트랙을 안 만든다).
  목소리도 없으면 render가 무음 트랙을 넣는다
- 렌더 시작·끝·시간·ffmpeg 최대 메모리를 로그 한 줄씩 남긴다(노트북 실측용)
- 주석(이슈 #91): 그림 장면마다 Claude가 그림을 보고 정한 주석 계획(ai.shortform.plan_annotations: focus)을 작업 폴더에
  장면 순번별로 두면 explain 스타일이 그쪽으로 천천히 다가간다. 계획은 장면 데이터(scenes[i]["annotations"], 그림 내용 +
  장면 글로 만든 key)에 저장해 다시 만들 때 재사용하고, 그림이나 글이 바뀌면 다시 계획한다. Claude가 실패하거나 답이 이상하면
  그 장면은 지금처럼(렌더를 막지 않는다). 영상 조각 장면과 글자 카드 장면에는 넣지 않는다. 계획 규칙이 바뀌면
  ANNOTATION_VERSION을 올려 저장한 예전 계획을 다시 계획한다.
  이슈 #114: 빨간 표시(marks)는 숏폼에서 그리지 않는다. 새 계획도, 저장된 예전 계획도 focus만 쓴다(writer.focus_only)
- 그림 카드(이슈 #114): 카드 장면에 Codex 배경 그림(Visual.background)이 있으면 배경을 어둡게 해 작업 폴더에 두고
  (sf-cardbg-<n>.png, 다른 그림처럼 확대·이동) 글자 층(cards.text_layer)을 style_explain.card_text_path에 두면 explain이
  배경 위 제자리에 얹는다. 배경 파일이 없거나 열리지 않으면 지금처럼 카드 그림(visual.path, 그림 카드면 배경이 든 정지 그림)을
  멈춘 그림으로 쓴다
- 움직임(이슈 #128): 노트북이 그린 장면 영상(jobs.RenderJob.motions)이 있으면 그 장면은 그림 대신 영상 조각으로 넣는다(자막·강조 색·
  목소리는 그대로, 카드 글자 층은 움직이는 배경 위에). 읽을 수 없거나 길이가 다르면 지금처럼 그림으로, 렌더가 실패하면 그 장면(어느
  장면인지 모르면 전부)의 움직임을 빼고 다시 만든다(뺀 장면은 결과 .dropped)
- 글자(이슈 #94): 렌더 전에 장면 글에 글꼴에 없는 글자가 있는지 보고 로그를 남긴다(check_glyphs). 그리기는 shortform.glyphs가
  비슷한 글자로 바꾸거나 뺀 글자로 한다(자막·카드·라벨)
- 파일: shortforms/<id>/video-<stamp>.mp4(.part로 쓰고 다 되면 이름 바꿈), 작업 폴더 work-<stamp>. 실패하면 둘 다 지운다.
  예전 영상은 jobs.RenderStep.save가 커밋 뒤에, 버린 결과는 RenderStep.discard가, 워커가 죽어 남은 것은 jobs.recover가 지운다(#84)
"""

import hashlib
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image

from app import models
from app.ai import claude_code
from app.ai import shortform as writer
from app.ai.base import AIError
from app.clips import effects as fx_rules
from app.clips import media, richtext
from app.clips import render as clip_render
from app.clips import scenes as limits
from app.clips import style_explain
from app.clips import voice as clip_voice
from app.config import get_settings
from app import drawing
from app.shortform import accent, cards, clip_fit, doll, glyphs, jobs, sound, soundtrack
from app.shortform import limits as sf_limits
from app.shortform import voice as sf_voice

logger = logging.getLogger("worker")

# 글자 카드(1080×1920): 어두운 세로 그라데이션 위에 큰 글자. 글자는 자막(화면 55~60%)과 겹치지 않게 위쪽에 둔다
CARD_TOP_COLOR, CARD_BOTTOM_COLOR = (24, 32, 56), (6, 8, 16)
CARD_TEXT_CENTER = round(clip_render.HEIGHT * 0.33)
CARD_SIZE, CARD_LEAST, CARD_LINES = 110, 60, 3


def effects() -> fx_rules.Effects:
    """숏폼 영상 효과: 사진 아주 천천히 확대(3%)만. 박자 맞춤·속도 변화·전환·가라오케는 끔. 자막 모양은 굵은 테두리(outline)."""
    return fx_rules.Effects(preset="base", beat=False, speed=False, transitions=False, motion=True, karaoke=False,
                            caption=style_explain.CAPTION_KEY, blog_tag=False)


def look() -> clip_render.Look:
    return clip_render.Look(style=style_explain.STYLE, effects=effects())


def _upload_path(relative: str) -> Path:
    return Path(get_settings().upload_dir) / relative


# ---------- 글자 카드 ----------

def card_text(scene: dict) -> str:
    """카드에 쓸 글자: visual.text(있으면), 아니면 장면의 핵심어(==), 아니면 장면 글자 전체(표시 빼고)."""
    visual = scene.get("visual") or {}
    given = " ".join(str(visual.get("text") or "").split())
    if given:
        return given
    text = " ".join(str(scene.get("text") or "").replace("\n", " ").split())
    marked = [part.strip() for part, on in limits.mark_spans(text) if on and part.strip()]
    if marked:
        return " ".join(marked)
    return limits.plain_text(text)


def draw_card(text: str, out: Path) -> None:
    """글자 카드 PNG(1080×1920): 어두운 그라데이션 + 흰 굵은 글자(검은 테두리), 위쪽 1/3 가운데."""
    w, h = clip_render.WIDTH, clip_render.HEIGHT
    column = Image.new("RGB", (1, h))
    column.putdata([tuple(round(a + (b - a) * y / (h - 1)) for a, b in zip(CARD_TOP_COLOR, CARD_BOTTOM_COLOR))
                    for y in range(h)])
    canvas = column.resize((w, h)).convert("RGBA")
    if text.strip():
        ink = style_explain.caption_look(look()).caption.sized(CARD_SIZE, CARD_LEAST)
        text = glyphs.safe_ink(text, ink)
        lines, face = richtext.fit_ink(text, ink, clip_render.TEXT_WIDTH, CARD_LINES)
        height = richtext.ink_height(lines, face, ink)
        richtext.paint_block(canvas, lines, face, clip_render.SAFE_LEFT + clip_render.TEXT_WIDTH / 2,
                             CARD_TEXT_CENTER - height / 2, ink)
    canvas.convert("RGB").save(out, "PNG", compress_level=1)


# ---------- 장면 길이·자막 ----------

def _clip_seconds(visual) -> float:
    """영상 조각 제 길이(60초 상한). 모르면 0."""
    if visual is None or not visual.is_video or not visual.seconds or visual.seconds <= 0:
        return 0.0
    return min(float(visual.seconds), sf_limits.TOTAL_MAX)


def _clip_chunks(chunks: list, length: float) -> list[tuple[float, float, str]]:
    """장면 안 자막 덩어리를 장면 길이 안으로(넘치는 것은 끝을 자르고, 시작이 넘으면 버린다)."""
    kept = []
    for start, end, text in chunks:
        if start >= length - 0.05:
            continue
        kept.append((start, round(min(end, length), 3), text))
    return kept


def timing(data: jobs.RenderJob, voice_seconds: float) -> tuple[list[float], list[list[tuple[float, float, str]]]]:
    """장면마다 (길이, 자막 덩어리(장면 안 시각)). 자막 덩어리는 한 줄(반 문장), 한 조각은 CAPTION_LEAST초 이상."""
    if data.voice_path:
        seconds = list(sf_voice.timing(data.scenes, data.voice_words, voice_seconds).seconds)
        lined = [{**scene, "text": style_explain.line_text(str(scene.get("text") or ""), style_explain.pieces_for(length))}
                 for scene, length in zip(data.scenes, seconds)]
        words = sf_voice.timing(lined, data.voice_words, voice_seconds).chunks
        return seconds, _from_the_start([style_explain.hold(_clip_chunks(style_explain.regroup(list(chunk), scene["text"]), length),
                                            shift=style_explain.VOICE_SHIFT)
                         for chunk, scene, length in zip(words, lined, seconds)])
    count = len(data.scenes)
    seconds = []
    for index, scene in enumerate(data.scenes):
        clip = _clip_seconds(data.visuals.get(_scene_no(scene, index + 1)))
        try:
            given = float(scene.get("seconds") or 0)
        except (TypeError, ValueError):
            given = 0.0
        if clip > 0:  # 목소리 없이: 영상 조각은 제 길이(읽는 속도로 채운 seconds로 자르지 않는다, [메인] 5)
            seconds.append(clip)
        elif given > 0:  # 그림·카드: 저장값 그대로(목소리 걸음이 이미 SLOW배로 적었다, 두 번 곱하지 않는다)
            seconds.append(given)
        else:  # 저장값이 없을 때만 읽는 속도보다 SLOW배 천천히(이슈 #94)
            seconds.append(round(limits.pace_seconds(str(scene.get("text") or ""), index, count) * style_explain.SLOW, 2))
    chunks = []
    for scene, sec in zip(data.scenes, seconds):
        lines = style_explain.line_text(str(scene.get("text") or ""), style_explain.pieces_for(sec))
        chunks.append(style_explain.hold(style_explain.timed_lines(lines, sec)))
    return seconds, _from_the_start(chunks)


def _from_the_start(chunks: list[list[tuple[float, float, str]]]) -> list[list[tuple[float, float, str]]]:
    """첫 자막은 첫 프레임부터 보인다(이슈 #147): 멈춘 첫 화면(넘기는 목록·대표 그림)에도 글이 있게."""
    if chunks and chunks[0]:
        _, end, text = chunks[0][0]
        chunks[0] = [(0.0, end, text), *chunks[0][1:]]
    return chunks


def check_glyphs(data: jobs.RenderJob) -> dict[int, list[str]]:
    """렌더 전 글자 검사: 장면 번호 → 비슷한 글자로 바꿔도 자막 글꼴(주·대체)에 없어 빼고 그릴 글자들. 로그에도 남긴다."""
    fonts = glyphs.ink_fonts(style_explain.caption_look(look()).caption)
    found = {}
    for index, scene in enumerate(data.scenes, start=1):
        text = str(scene.get("text") or "") + " " + str((scene.get("visual") or {}).get("text") or "")
        gone = glyphs.missing(glyphs.substitute(text), fonts)
        if gone:
            found[_scene_no(scene, index)] = gone
    if found:
        logger.warning(f"shortform glyphs missing (drawn without them): {found}",
                       extra={"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_render"})
    return found


def _scene_no(scene: dict, index: int) -> int:
    return int(scene.get("n") or index)


def clip_cues(data: jobs.RenderJob, seconds: list[float], voice_seconds: float) -> list[float | None]:
    """장면마다 강조 낱말이 말해지는 때(장면 안 초). 목소리가 없거나 낱말 시각을 모르면 None."""
    if not data.voice_path or not any(visual.is_video for visual in data.visuals.values()):
        return [None] * len(data.scenes)
    starts, frames = [], 0
    for length in seconds:
        starts.append(frames / clip_render.FPS)
        frames += clip_render.scene_frames(length)
    return clip_fit.cue_times(data.scenes, data.voice_words, voice_seconds, starts)


def scene_inputs(data: jobs.RenderJob, workdir: Path, voice_seconds: float) -> list[clip_render.SceneInput]:
    seconds, chunks = timing(data, voice_seconds)
    workdir.mkdir(parents=True, exist_ok=True)  # 글자 카드를 그릴 곳(render도 만들지만 그 전에 쓴다)
    result = []
    cues = clip_cues(data, seconds, voice_seconds)
    data.fits.clear()
    for index, scene in enumerate(data.scenes, start=1):
        n = _scene_no(scene, index)
        visual = data.visuals.get(n)
        if visual is None:
            raise AIError(f"장면 {n}에 그림·영상이 없어요.")
        common = dict(text=str(scene.get("text") or ""), seconds=seconds[index - 1], chunks=tuple(chunks[index - 1]),
                      accent=accent.rgba(accent.of_scene(scene)))  # 강조 글자 색(장면마다 한 색, 이슈 #120)
        moving = motion_input(data, visual, workdir, n, index - 1, seconds[index - 1])
        if moving is not None:
            slow = doll.stretch(data.motions[n][1], seconds[index - 1]) if visual.kind == models.SF_ASSET_DOLL else ()
            result.append(clip_render.SceneInput(photo=moving, video=True, duration=seconds[index - 1], audio=False, tall=True, retime=slow, **common))
            continue
        if visual.kind == models.SF_ASSET_DOLL:  # 멈춘 한 장으로 대신하지 않는다(이슈 #179)
            raise AIError(f"장면 {n}의 인형 장면 영상을 쓸 수 없어요. 다시 만들어 주세요.")
        if visual.kind == models.SF_ASSET_CARD:
            photo = (picture_card_input(visual, workdir, n, index - 1, data.shortform_id)
                     or card_input(scene, visual, workdir, n))
            result.append(clip_render.SceneInput(photo=photo, **common))
            continue
        path = _upload_path(visual.path) if visual.path else None
        if path is None or not path.is_file():
            raise AIError(f"장면 {n}의 그림·영상 파일이 없어요. 다시 올려 주세요.")
        if visual.is_video:
            try:
                info = media.probe(path)
            except (media.ConvertError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
                raise AIError(f"장면 {n}의 영상 조각을 읽지 못했어요. 다른 파일로 올려 주세요.") from exc
            if not info.has_video:
                raise AIError(f"장면 {n}의 영상 조각에 화면이 없어요. 다른 파일로 올려 주세요.")
            if needs_convert(info):
                path, info = convert_clip(path, workdir, n, data.shortform_id)
            duration = float(visual.seconds or 0) or info.seconds
            log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_render"}
            if n in data.unfitted:
                fitted = clip_fit.plain(path, duration, seconds[index - 1])
            else:
                fitted = clip_fit.of_clip(path, duration, seconds[index - 1], cues[index - 1], log)  # 늘 올린 원본에서 새로(이슈 #149)
            data.fits[n] = fitted
            if fitted.knots:
                logger.info(f"shortform clip {n} fitted {duration:.2f}s to {seconds[index - 1]:.2f}s: {fitted.as_dict()}", extra=log)
            # 원래 소리는 쓰지 않는다(audio=False): 목소리·음악만
            result.append(clip_render.SceneInput(photo=path, video=True, duration=duration, audio=False,
                                                 tall=clip_render.is_tall(info.width, info.height), retime=fitted.knots, **common))
        else:
            result.append(clip_render.SceneInput(photo=path, **common))
    return result


MOTION_SLACK = 0.1  # 장면 영상과 장면 길이가 이만큼까지 달라도 쓴다(모자라면 마지막 프레임 멈춤)


def motion_input(data: jobs.RenderJob, visual, workdir: Path, n: int, index: int, seconds: float) -> Path | None:
    """움직임을 넣은 장면 영상(이슈 #128). 카드면 글자 층도 작업 폴더에 둔다. 쓸 수 없으면 None(그림으로 만든다)."""
    if n not in data.motions or visual.is_video:
        return None
    path = _upload_path(data.motions[n][0])
    problem = ""
    try:
        info = media.probe(path) if path.is_file() else None
        if info is None or not info.has_video:
            problem = "no file"
        elif abs(info.seconds - seconds) > MOTION_SLACK and not (visual.kind == models.SF_ASSET_DOLL and doll.stretch(info.seconds, seconds)):
            problem = f"{info.seconds:.2f}s for a {seconds:.2f}s scene"
        elif visual.kind == models.SF_ASSET_CARD:
            cards.text_layer(cards.CardText(*visual.card)).save(style_explain.card_text_path(workdir, index), "PNG", compress_level=1)
    except (media.ConvertError, ValueError, subprocess.TimeoutExpired, *drawing.PHOTO_ERRORS) as exc:
        problem = str(exc)
    if not problem:
        return path
    logger.warning(f"shortform motion of scene {n} not used: {problem}",
                   extra={"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_render"})
    data.motions.pop(n)
    return None


def drop_motion(data: jobs.RenderJob, workdir: Path) -> list[int]:
    """렌더가 실패했을 때 뺄 움직임: 실패한 장면이 움직이는 장면이면 그것만, 모르면 전부. 넣은 것이 없으면 빈 목록."""
    index = style_explain.last_segment(workdir, marked=False)
    failed = _scene_no(data.scenes[index], index + 1) if index is not None and 0 <= index < len(data.scenes) else None
    gone = [failed] if failed in data.motions else sorted(data.motions)
    for n in gone:
        data.motions.pop(n)
    for file in workdir.glob(f"{style_explain.CARD_TEXT_PREFIX}*"):
        file.unlink(missing_ok=True)  # scene_inputs가 다시 그린다
    (workdir / "scenes.txt").unlink(missing_ok=True)  # 다음 실패의 장면 순번을 다시 가릴 수 있게(last_segment)
    return gone


def drop_fit(exc: Exception, data: jobs.RenderJob, workdir: Path) -> int | None:
    """장면에 맞춘 영상 조각을 만들다 실패했으면 그 장면 번호: 다음엔 맞추지 않고 넣는다(영상은 언제나 완성, #145). 다른 까닭이면 None.
    ffmpeg는 식이 너무 길 때도 메모리 부족이라고 말하므로 시간 초과만 가린다."""
    index = style_explain.last_segment(workdir, marked=False)
    n = _scene_no(data.scenes[index], index + 1) if index is not None and 0 <= index < len(data.scenes) else None
    if "ffmpeg 오류" not in str(exc) or n not in data.fits or not data.fits[n].knots:
        return None
    data.unfitted.add(n)
    return n


def card_input(scene: dict, visual, workdir: Path, n: int) -> Path:
    """글자 카드 장면의 그림(작업 폴더의 sf-card-<n>.png). #82가 그린 카드(visual.path)가 있으면 그것을 복사하고
    (사용자가 고친 문구가 나오게), 없을 때만 장면 글로 그린다."""
    target = style_explain.card_path(workdir, n)
    source = _upload_path(visual.path) if visual.path else None
    if source is not None and source.is_file():
        shutil.copyfile(source, target)
    else:
        draw_card(card_text(scene), target)
    return target


CARD_BACKDROP = "sf-cardbg-{n}.png"  # 그림 카드 배경(어둡게 한 것). CARD_PREFIX가 아니라 다른 그림처럼 확대·이동한다


def picture_card_input(visual, workdir: Path, n: int, index: int, shortform_id: int = 0) -> Path | None:
    """그림 카드(이슈 #114): 배경 그림이 있으면 어둡게 한 배경을 작업 폴더에 두고 글자 층을 장면 순번(index, 0부터)에 둔 뒤
    배경 경로를 돌려준다. 배경이 없거나 열리지 않으면 None(지금처럼 카드 그림을 멈춘 그림으로)."""
    if not getattr(visual, "background", "") or not getattr(visual, "card", None):
        return None
    source = _upload_path(visual.background)
    if not source.is_file():
        return None
    try:
        target = workdir / CARD_BACKDROP.format(n=n)
        cards.backdrop(source).save(target, "PNG", compress_level=1)
        cards.text_layer(cards.CardText(*visual.card)).save(style_explain.card_text_path(workdir, index), "PNG",
                                                            compress_level=1)
    except drawing.PHOTO_ERRORS as exc:
        logger.warning(f"shortform picture card {n} fell back to still card: {exc}",
                       extra={"job_id": f"shortform-{shortform_id}", "stage": "shortform_render"})
        style_explain.card_text_path(workdir, index).unlink(missing_ok=True)
        return None
    return target


def needs_convert(info: media.ProbeInfo) -> bool:
    """렌더 전에 바꿀 영상 조각: H.264가 아님, HDR(PQ·HLG), 1080 넘는 해상도(짧은 변 기준)."""
    return (info.codec.lower() != "h264" or info.transfer in media.HDR_TRANSFERS
            or min(info.width, info.height) > media.WIDTH)


def convert_clip(path: Path, workdir: Path, n: int, shortform_id: int = 0) -> tuple[Path, media.ProbeInfo]:
    """clips.media.convert로 작업 폴더에 바꾼 영상(원본은 그대로). 바꾼 영상의 정보를 다시 읽어 돌려준다."""
    out = workdir / f"sf-video-{n}.mp4"
    try:
        converted = media.convert(path, out, workdir / f"sf-video-{n}.jpg", get_settings().clip_render_timeout_seconds)
        info = media.probe(out)
    except (media.ConvertError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise AIError(f"장면 {n}의 영상 조각을 바꾸지 못했어요. {exc}") from exc
    _CONVERT_PEAK[0] = max(_CONVERT_PEAK[0], converted.peak_mb)
    logger.info(f"shortform clip {n} converted in {converted.elapsed:.1f}s ({converted.source.codec if converted.source else '?'}"
                f" → h264, {info.width}x{info.height}, hdr {'yes' if converted.hdr else 'no'}, "
                f"ffmpeg peak {converted.peak_mb:.0f}MB)",
                extra={"job_id": f"shortform-{shortform_id}", "stage": "shortform_render"})
    return out, info


_CONVERT_PEAK = [0.0]  # 이번 렌더에서 영상 조각 바꾸기의 ffmpeg 최대 메모리(MB). render가 자기 peak를 새로 재므로 따로 둔다


def _voice(data: jobs.RenderJob) -> tuple[Path | None, float]:
    if not data.voice_path:
        return None, 0.0
    path = _upload_path(data.voice_path)
    if not path.is_file():
        raise AIError("목소리 파일이 없어요. [목소리 빼기]를 누르고 뮤즈에게 다시 맡겨 주세요.")
    try:
        # 목소리 걸음이 적은 voice_seconds와 같은 값(voice.process: 뽑은 소리 길이를 0.01초로, voice.MAX_SECONDS 상한)
        seconds = round(min(media.probe(path).seconds, sf_voice.MAX_SECONDS), 2)
    except (media.ConvertError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise AIError("목소리 파일을 읽지 못했어요. [목소리 빼기]를 누르고 뮤즈에게 다시 맡겨 주세요.") from exc
    if seconds <= 0:
        words = data.voice_words or []
        seconds = max((float(word[2]) for word in words), default=0.0)
    return path, seconds


def _children_peak_mb() -> float:
    """이 워커가 띄운 자식 프로세스 가운데 가장 큰 메모리(MB). 리눅스만(Windows 0). 워커가 켜진 뒤 전체의 최댓값이라 참고용,
    이 작업의 값은 render가 ffmpeg마다 잰 peak_mb."""
    try:
        import resource

        return round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024, 1)
    except (ImportError, OSError):
        return 0.0


# ---------- 주석 계획(이슈 #91) ----------

PLAN_BUDGET_SECONDS = 240  # 영상 한 편의 주석 계획에 쓸 시간 상한(장면마다 남은 만큼만 기다리고, 다 쓰면 남은 장면은 표시 없이)
PLAN_LEAST_SECONDS = 10  # 남은 예산이 이보다 적으면 더 묻지 않는다(Claude CLI가 뜨는 데만 몇 초)
MARK_RETRIES = 2  # 표시 때문에 렌더가 실패했을 때 그 장면 표시를 빼고 다시 만드는 횟수 상한
_NOT_MARKS = re.compile(r"memory|killed|allocate", re.IGNORECASE)  # 표시와 상관없는 실패(메모리 등)

ANNOTATION_VERSION = "2"  # 주석 계획 규칙(지시문·검사)이 바뀌면 올린다: 저장한 예전 계획을 쓰지 않고 다시 계획(이슈 #94)


def annotation_key(path: Path, text: str) -> str:
    """주석 계획을 다시 쓸 수 있는지 가리는 열쇠: 계획 규칙 판 + 그림 내용 + 장면 글(하나라도 바뀌면 다시 계획)."""
    digest = hashlib.sha1(f"v{ANNOTATION_VERSION}\0".encode())
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    digest.update(b"\0" + str(text or "").encode("utf-8"))
    return digest.hexdigest()[:20]


def stored_annotations(scene: dict, key: str, seconds: float) -> dict | None:
    """장면 데이터에 저장한 계획(열쇠가 같을 때만). 장면 길이가 바뀌었을 수 있으니 at을 다시 맞춘다."""
    saved = scene.get("annotations")
    if not isinstance(saved, dict) or saved.get("key") != key:
        return None
    try:  # 예전 계획에 표시가 있어도 그리지 않는다(이슈 #114)
        return writer.focus_only(writer.finish_annotations(
            {"focus": saved.get("focus"), "marks": []}, seconds,
            "card" if (scene.get("visual") or {}).get("kind") == models.SF_ASSET_CARD else "", str(scene.get("text") or "")))
    except writer.ShapeError:
        return None


def plan_marks(data: jobs.RenderJob, inputs: list[clip_render.SceneInput], workdir: Path,
               fresh: dict | None = None, plan=None, written: dict | None = None) -> dict:
    """그림·카드 장면마다 주석 계획을 정해 작업 폴더에 둔다(style_explain.write_marks). 저장된 계획(열쇠 같음)은 그대로,
    없으면 Claude에 묻는다(plan(text, path, seconds, kind, timeout=남은 예산) → 계획, 시험용). 새로 정한 계획은
    fresh[장면 번호]에 {key, focus, marks}로 담는다(RenderStep.save가 장면 데이터에 저장). 작업 폴더에 둔 장면은
    written[장면 순번] = (장면 번호, key)(렌더가 표시 때문에 실패하면 그 장면을 '표시 없음'으로 바꾸는 데 쓴다).
    한 편에 PLAN_BUDGET_SECONDS: 장면마다 남은 예산만큼만 기다리고, Claude 오류(로그인·한도·시간 초과·실행 실패)가 한 번 나거나
    예산을 다 쓰면 남은 장면은 묻지 않는다(주석은 덤이라 렌더를 오래 붙잡지 않는다).
    돌려주는 것: 로그용 숫자 {planned, reused, failed, marks}."""
    plan = plan or writer.plan_annotations
    fresh = fresh if fresh is not None else {}
    written = written if written is not None else {}
    counts = {"planned": 0, "reused": 0, "failed": 0, "marks": 0}
    log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_marks"}
    stop = False
    started = time.monotonic()
    for index, (scene, item) in enumerate(zip(data.scenes, inputs)):
        if item.video:
            continue
        n = _scene_no(scene, index + 1)
        visual = data.visuals.get(n)
        if visual is not None and visual.kind == models.SF_ASSET_CARD:
            continue  # 글자 카드에는 표시를 넣지 않는다(이슈 #94: 카드의 큰 숫자 위에 겹쳤다)
        kind = ""
        text = str(scene.get("text") or "")
        try:
            key = annotation_key(item.photo, text)
        except OSError:
            continue
        result = stored_annotations(scene, key, item.seconds)
        if result is not None:
            counts["reused"] += 1
        elif not stop and (left := PLAN_BUDGET_SECONDS - (time.monotonic() - started)) >= PLAN_LEAST_SECONDS:
            try:
                result = plan(text, item.photo, item.seconds, kind, timeout=min(writer.ANNOTATION_TIMEOUT, left))
            except Exception as exc:  # 주석은 덤: 표시 없이 렌더(저장하지 않아 다음에 다시 묻는다)
                counts["failed"] += 1
                stop = isinstance(exc, claude_code.ClaudeError)
                logger.warning(f"shortform marks not planned for scene {n}: {exc}", extra=log)
                continue
            result = writer.focus_only(result)  # 빨간 표시는 그리지도 저장하지도 않는다(이슈 #114)
            counts["planned"] += 1
            fresh[n] = {"key": key, **result}
        if result and result.get("focus"):
            try:
                style_explain.write_marks(workdir, index, item.photo, result)
            except OSError as exc:
                logger.warning(f"shortform marks not written for scene {n}: {exc}", extra=log)
                continue
            written[index] = (n, key)
            counts["marks"] += len(result.get("marks") or [])
    return counts


def marks_failure(exc: Exception, workdir: Path, written: dict) -> int | None:
    """렌더 실패가 표시 때문일 수 있으면 그 장면 순번, 아니면 None. 장면 조각을 만들다 난 ffmpeg 오류이고(이어 붙이기 전),
    그 장면에 표시를 그렸고(style_explain.last_segment), 메모리 같은 표시와 상관없는 원인이 아닐 때만."""
    message = str(exc)
    tail = message.split("(원문:", 1)[1].strip(" )") if "(원문:" in message else ""
    if "ffmpeg 오류" not in message or not tail or _NOT_MARKS.search(tail):
        return None
    index = style_explain.last_segment(workdir)
    return index if index in written else None


def _whole_failure(exc: Exception) -> bool:
    """장면 하나의 탓이 아닌 렌더 실패인지: 시간 초과, 메모리 부족(ffmpeg가 말하거나, 죽임을 당해 아무 말도 못 남김)."""
    message = str(exc)
    if "안에 끝나지 않았어요" in message:
        return True
    if "ffmpeg 오류" not in message:
        return False
    tail = message.split("(원문:", 1)[1].strip(" )") if "(원문:" in message else ""
    return not tail or bool(_NOT_MARKS.search(tail))


class Rendered(tuple):
    """(업로드 폴더 기준 경로, 길이 초) 그대로 쓰이는 결과 + .annotations(새로 정한 주석 계획 {장면 번호: {key, focus, marks}},
    RenderStep.save가 장면 데이터에 저장)."""

    annotations: dict
    dropped: list  # 움직임을 준비했지만 영상에 넣지 못한 장면 번호(이슈 #128)
    sound: dict  # 입힌 소리 기록 {plan?, made}(이슈 #147)

    def __new__(cls, path: str, seconds: float, annotations: dict | None = None, dropped: list | None = None):
        made = super().__new__(cls, (path, seconds))
        made.annotations = dict(annotations or {})
        made.dropped = list(dropped or [])
        made.sound = {}
        return made


def render_job(data: jobs.RenderJob) -> Rendered:
    """영상 한 편을 만들고 (업로드 폴더 기준 경로, 길이 초)를 돌려준다(.annotations에 새 주석 계획). 실패는 AIError(쉬운 말)."""
    if not data.scenes:
        raise AIError("장면이 없어 영상을 만들 수 없어요.")
    if data.remix:
        return remix_job(data)
    log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_render"}
    folder = jobs.shortform_dir(data.shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = jobs.new_stamp()  # 초 + uuid: 같은 초에 두 번 만들어도 이름이 겹치지 않는다(#84)
    part = folder / f"video-{stamp}.mp4.part"
    final = part.with_suffix("")
    workdir = folder / f"work-{stamp}"
    started = time.monotonic()
    _CONVERT_PEAK[0] = 0.0
    videos = sum(1 for visual in data.visuals.values() if visual.is_video)
    logger.info(f"shortform render started ({len(data.scenes)} scene(s), {videos} video, "
                f"voice {'yes' if data.voice_path else 'no'})", extra=log)
    planned = set(data.motions)
    motion_retries = 0
    try:
        voice, voice_seconds = _voice(data)
        check_glyphs(data)
        inputs = scene_inputs(data, workdir, voice_seconds)
        annotations: dict = {}
        written: dict = {}
        marks = plan_marks(data, inputs, workdir, annotations, written=written)
        logger.info(f"shortform marks: {marks['planned']} planned, {marks['reused']} reused, {marks['failed']} failed, "
                    f"{marks['marks']} mark(s)", extra=log)
        retries = 0
        while True:
            try:
                result = clip_render.render(inputs, None, part, workdir, look(), sound="music", voice=voice)
                break
            except clip_render.RenderError as exc:
                unfit = drop_fit(exc, data, workdir)
                if unfit is not None:
                    part.unlink(missing_ok=True)
                    logger.warning(f"shortform render failed with the fitted clip of scene {unfit}, retrying as it was: {exc}", extra=log)
                    inputs = scene_inputs(data, workdir, voice_seconds)
                    continue
                index = marks_failure(exc, workdir, written) if retries < MARK_RETRIES else None
                dolls = any(visual.kind == models.SF_ASSET_DOLL for visual in data.visuals.values())  # 뺄 수 없는 움직임(이슈 #179)
                if index is None and data.motions and not dolls and motion_retries < 2:  # 움직임 때문일 수 있다: 빼고 다시(영상은 언제나 완성)
                    # 시간 초과·메모리 부족은 장면을 가려 봐야 소용없다: 한 번에 모두 빼고 한 번만 다시(워커를 오래 잡지 않게)
                    motion_retries = 2 if _whole_failure(exc) else motion_retries + 1
                    if motion_retries == 2:
                        gone = sorted(data.motions)
                        data.motions.clear()
                        drop_motion(data, workdir)
                    else:
                        gone = drop_motion(data, workdir)
                    part.unlink(missing_ok=True)
                    logger.warning(f"shortform render failed, retrying without motion on scene(s) {gone}: {exc}", extra=log)
                    inputs = scene_inputs(data, workdir, voice_seconds)
                    continue
                if index is None:  # 표시와 상관없는 실패(메모리·시간·이어 붙이기 등)는 그대로 실패
                    raise AIError(str(exc)) from exc
                # 표시 때문에 실패: 그 장면 표시를 빼고 다시 만들고, 계획도 '표시 없음'으로 저장해 다음엔 두 번 돌지 않게
                retries += 1
                n, key = written.pop(index)
                style_explain.marks_path(workdir, index).unlink(missing_ok=True)
                annotations[n] = {"key": key, **writer.empty_annotations()}
                part.unlink(missing_ok=True)
                logger.warning(f"shortform render failed with marks on scene {n}, retrying without them: {exc}", extra=log)
        sounds = soundtrack.add_to_new(data, part, workdir, voice, *timing(data, voice_seconds))
        os.replace(part, final)
    except Exception:
        part.unlink(missing_ok=True)
        logger.warning(f"shortform render stopped after {time.monotonic() - started:.1f}s", extra=log)
        raise
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    logger.info(f"shortform render finished in {time.monotonic() - started:.1f}s ({len(inputs)} scene(s), "
                f"{result.seconds:.1f}s video, {result.bytes // 1024}KB, ffmpeg peak {result.peak_mb:.0f}MB, "
                f"convert peak {_CONVERT_PEAK[0]:.0f}MB, {marks['marks']} mark(s), {len(data.motions)} motion(s), "
                f"children max {_children_peak_mb():.0f}MB)", extra=log)
    made = Rendered(final.relative_to(Path(get_settings().upload_dir)).as_posix(), result.seconds, annotations,
                    sorted(planned - set(data.motions)))
    made.sound = sounds
    return made


def remix_job(data: jobs.RenderJob) -> Rendered:
    """소리만 다시(이슈 #147): 지금 영상의 화면은 그대로 복사하고 소리만 새로 섞은 영상을 만든다. 실패는 AIError(예전 영상은 그대로)."""
    source = _upload_path(data.remix)
    if not source.is_file():
        raise AIError("소리를 바꿀 영상 파일이 없어요. 영상을 다시 만들어 주세요.")
    folder = jobs.shortform_dir(data.shortform_id)
    stamp = jobs.new_stamp()
    part = folder / f"video-{stamp}.mp4.part"
    final = part.with_suffix("")
    workdir = folder / f"work-{stamp}"
    try:
        voice, voice_seconds = _voice(data)
        sounds = soundtrack.add(data, source, part, workdir, voice, *timing(data, voice_seconds))
        seconds = media.probe(part).seconds
        os.replace(part, final)
    except (sound.SoundError, media.ConvertError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        part.unlink(missing_ok=True)
        logger.warning(f"shortform sound remix failed: {exc}",
                       extra={"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_sound"})
        raise AIError("소리를 섞지 못했어요. 잠시 뒤 다시 눌러 주세요.") from exc
    except Exception:
        part.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    made = Rendered(final.relative_to(Path(get_settings().upload_dir)).as_posix(), seconds)
    made.sound = sounds
    return made
