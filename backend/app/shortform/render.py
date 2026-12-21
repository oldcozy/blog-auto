"""숏폼 영상 만들기(이슈 #5, docs/tasks/shortform-design.md 3-2): 숏폼 장면 → clips.render.SceneInput → clips.render.render().

렌더러(app/clips/render.py)는 고치지 않고 함수로 부른다. 스타일은 숏폼 해설형 `explain`(app/clips/style_explain.py).
- 장면 그림: 올린 영상 조각(upload_video)은 video=True·duration=seconds → 기존 video_chain(처음부터 장면 길이만큼, 모자라면
  마지막 프레임 멈춤). 올린 그림(upload)·AI 그림(gen_image)은 확대·이동. 글자 카드(card)는 여기서 PNG를 그려 그림처럼 쓴다
- 장면 길이·자막 시간: 목소리가 있으면 voice.align(대본 + 인식 낱말 시각 voice_words, 블로그 클립과 같은 길),
  없으면 장면의 seconds(없으면 읽는 속도). 자막은 한 번에 한두 낱말(style_explain.pair_text로 끊어 align에 넘긴다)
- 소리: 목소리만(음악 없음, 1단계). 영상 조각의 원래 소리는 쓰지 않는다(sound=music + audio=False → 현장 소리 트랙을 안 만든다).
  목소리도 없으면 render가 무음 트랙을 넣는다
- 렌더 시작·끝·시간·ffmpeg 최대 메모리를 로그 한 줄씩 남긴다(노트북 실측용)
"""

import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image

from app import models
from app.ai.base import AIError
from app.clips import effects as fx_rules
from app.clips import media, richtext
from app.clips import render as clip_render
from app.clips import scenes as limits
from app.clips import style_explain
from app.clips import voice as voice_files
from app.config import get_settings
from app.shortform import jobs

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
        lines, face = richtext.fit_ink(text, ink, clip_render.TEXT_WIDTH, CARD_LINES)
        height = richtext.ink_height(lines, face, ink)
        richtext.paint_block(canvas, lines, face, clip_render.SAFE_LEFT + clip_render.TEXT_WIDTH / 2,
                             CARD_TEXT_CENTER - height / 2, ink)
    canvas.convert("RGB").save(out, "PNG", compress_level=1)


# ---------- 장면 길이·자막 ----------

def timing(data: jobs.RenderJob, voice_seconds: float) -> tuple[list[float], list[list[tuple[float, float, str]]]]:
    """장면마다 (길이, 자막 덩어리(장면 안 시각)). 자막 덩어리는 한두 낱말."""
    texts = [style_explain.pair_text(str(scene.get("text") or "")) for scene in data.scenes]
    if data.voice_path:
        found = voice_files.align(texts, data.voice_words, voice_seconds)
        return found.seconds, found.chunks
    count = len(texts)
    seconds = []
    for index, (scene, text) in enumerate(zip(data.scenes, texts)):
        try:
            given = float(scene.get("seconds") or 0)
        except (TypeError, ValueError):
            given = 0.0
        if given <= 0:  # 영상 조각은 조각 길이(목소리가 없을 때 읽는 속도로 자르지 않게), 그 밖은 읽는 속도
            visual = data.visuals.get(_scene_no(scene, index + 1))
            given = float(visual.seconds) if visual is not None and visual.is_video and visual.seconds > 0 else 0.0
        seconds.append(given if given > 0 else limits.pace_seconds(text, index, count))
    return seconds, [limits.caption_chunks(text, sec) for text, sec in zip(texts, seconds)]


def _scene_no(scene: dict, index: int) -> int:
    return int(scene.get("n") or index)


def scene_inputs(data: jobs.RenderJob, workdir: Path, voice_seconds: float) -> list[clip_render.SceneInput]:
    seconds, chunks = timing(data, voice_seconds)
    workdir.mkdir(parents=True, exist_ok=True)  # 글자 카드를 그릴 곳(render도 만들지만 그 전에 쓴다)
    result = []
    for index, scene in enumerate(data.scenes, start=1):
        n = _scene_no(scene, index)
        visual = data.visuals.get(n)
        if visual is None:
            raise AIError(f"장면 {n}에 그림·영상이 없어요.")
        common = dict(text=str(scene.get("text") or ""), seconds=seconds[index - 1], chunks=tuple(chunks[index - 1]))
        if visual.kind == models.SF_ASSET_CARD:
            path = workdir / f"{style_explain.CARD_PREFIX}{n}.png"
            draw_card(card_text(scene), path)
            result.append(clip_render.SceneInput(photo=path, **common))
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
            duration = float(visual.seconds or 0) or info.seconds
            # 원래 소리는 쓰지 않는다(audio=False): 목소리·음악만
            result.append(clip_render.SceneInput(photo=path, video=True, duration=duration, audio=False,
                                                 tall=clip_render.is_tall(info.width, info.height), **common))
        else:
            result.append(clip_render.SceneInput(photo=path, **common))
    return result


def _voice(data: jobs.RenderJob) -> tuple[Path | None, float]:
    if not data.voice_path:
        return None, 0.0
    path = _upload_path(data.voice_path)
    if not path.is_file():
        raise AIError("목소리 파일이 없어요. 다시 올려 주세요.")
    try:
        seconds = media.probe(path).seconds
    except (media.ConvertError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise AIError("목소리 파일을 읽지 못했어요. 다시 올려 주세요.") from exc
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


def render_job(data: jobs.RenderJob) -> tuple[str, float]:
    """영상 한 편을 만들고 (업로드 폴더 기준 경로, 길이 초)를 돌려준다. 실패는 AIError(쉬운 말)."""
    if not data.scenes:
        raise AIError("장면이 없어 영상을 만들 수 없어요.")
    log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_render"}
    folder = jobs.shortform_dir(data.shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = f"{int(time.time())}"
    part = folder / f"video-{stamp}.mp4.part"
    final = part.with_suffix("")
    workdir = folder / f"work-{stamp}"
    started = time.monotonic()
    videos = sum(1 for visual in data.visuals.values() if visual.is_video)
    logger.info(f"shortform render started ({len(data.scenes)} scene(s), {videos} video, "
                f"voice {'yes' if data.voice_path else 'no'})", extra=log)
    try:
        voice, voice_seconds = _voice(data)
        inputs = scene_inputs(data, workdir, voice_seconds)
        try:
            result = clip_render.render(inputs, None, part, workdir, look(), sound="music", voice=voice)
        except clip_render.RenderError as exc:
            raise AIError(str(exc)) from exc
        os.replace(part, final)
    except Exception:
        part.unlink(missing_ok=True)
        logger.warning(f"shortform render stopped after {time.monotonic() - started:.1f}s", extra=log)
        raise
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    logger.info(f"shortform render finished in {time.monotonic() - started:.1f}s ({len(inputs)} scene(s), "
                f"{result.seconds:.1f}s video, {result.bytes // 1024}KB, ffmpeg peak {result.peak_mb:.0f}MB, "
                f"children max {_children_peak_mb():.0f}MB)", extra=log)
    return final.relative_to(Path(get_settings().upload_dir)).as_posix(), result.seconds
