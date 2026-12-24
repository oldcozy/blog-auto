"""숏폼 한 편의 소리 입히기(이슈 #147): 장면 시각 모으기 → 소리 자리 정하기(Claude, 실패하면 기본) → 섞기 → 영상에 넣기.

만드는 길은 둘인데 하는 일은 같다. 새로 만든 영상에 바로 넣거나(render.render_job), 소리만 바꿀 때 지금 영상의 화면을 그대로 두고
소리만 다시 섞는다(remix). 정한 자리(plan)는 options["sound"]["plan"]에 남아, 켜기·배경음·크기만 바꾸면 Claude를 다시 부르지 않는다."""

import logging
import os
import time
from pathlib import Path

from app import models
from app.ai import shortform as writer
from app.ai import sound as planner
from app.clips import render as clip_render
from app.shortform import jobs, sound

logger = logging.getLogger("worker")

CLAUDE, FALLBACK = "claude", "fallback"


def scene_times(data, seconds: list[float], chunks: list) -> list[sound.SceneTime]:
    """영상 속 실제 장면 시각(렌더러처럼 프레임 수로 센다) + 말의 때 + 화면의 순간(넣은 움직임만)."""
    made, frames = [], 0
    words = [(str(w[0]), float(w[1])) for w in (data.voice_words or []) if len(w) >= 2] if data.voice_path else []
    for index, (scene, length, lines) in enumerate(zip(data.scenes, seconds, chunks), start=1):
        n = int(scene.get("n") or index)
        start = frames / clip_render.FPS
        frames += clip_render.scene_frames(length)
        end = frames / clip_render.FPS
        said = [w for w in words if start <= w[1] < end] or [(text, round(start + at, 2)) for at, _, text in lines]
        recipe = data.recipes.get(n) if n in data.motions else None
        made.append(sound.SceneTime(n, start, end - start, _plain(scene), _picture(scene),
                                    sound.recipe_moments(recipe, start, end - start), said))
    return made


def _plain(scene: dict) -> str:
    from app.clips import scenes as limits

    return limits.plain_text(str(scene.get("text") or "")).replace(" / ", " ")


def _picture(scene: dict) -> str:
    visual = scene.get("visual") or {}
    return " ".join(str(visual.get("prompt") or visual.get("text") or "").split())


def choose(data, scenes: list[sound.SceneTime], plan=None) -> tuple[dict, str]:
    """(소리 계획, 어디서 왔는지). 저장한 계획이 같은 대본·시각이면 그대로, 아니면 Claude에 묻고, 안 되면 기본."""
    from app.ai import examples

    log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_sound"}
    shown = examples.sound_block(data.topic, data.owner_id)
    key = planner.plan_key(scenes, shown)
    saved = data.sound.get("plan") or {}
    if saved.get("key") == key and isinstance(saved.get("sounds"), list):
        return saved, CLAUDE
    if plan is None and writer._fake():
        return sound.fallback_plan(scenes), FALLBACK
    try:
        made = (plan or planner.plan_sounds)(data.topic, scenes, shown)
        return {**made, "key": key}, CLAUDE
    except Exception as exc:  # 소리는 덤: 배경음과 장면 넘어감만으로 만든다
        logger.warning(f"shortform sounds not planned, using background and transitions only: {exc}", extra=log)
        return sound.fallback_plan(scenes), FALLBACK


def add(data, video: Path, out: Path, workdir: Path, voice: Path | None, seconds: list[float], chunks: list, plan=None) -> dict:
    """video의 소리를 새로 섞은 것으로 바꿔 out에 쓴다. 남길 기록 {plan?, made}를 돌려준다. 실패는 sound.SoundError 등."""
    started = time.monotonic()
    chosen = sound.settings_of({sound.OPTION_KEY: data.sound})
    scenes = scene_times(data, seconds, chunks)
    total = scenes[-1].start + scenes[-1].seconds
    workdir.mkdir(parents=True, exist_ok=True)
    result: dict = {"made": {**chosen, "count": 0}}
    placed, bed = [], sound.BED_NONE
    if chosen["on"]:
        picked, source = choose(data, scenes, plan)
        if source == CLAUDE:
            result["plan"] = picked
        placed = sound.place(picked, scenes)
        bed = picked.get("bed", "calm") if chosen["bed"] == sound.BED_AUTO else chosen["bed"]
        result["made"].update(count=len(placed), used_bed=bed, source=source)
    talk = sound.read_voice(voice, workdir) if voice is not None else None
    track = sound.mix(total, placed, bed, sound.VOLUMES[chosen["volume"]], talk)
    del talk
    loud, boost = sound.into_video(video, track, out, workdir)
    logger.info(f"shortform sound mixed in {time.monotonic() - started:.1f}s ({len(placed)} effect(s), bed {bed}, "
                f"{loud:.1f} LUFS {boost:+.1f}dB)", extra={"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_sound"})
    return result


def view(sf: models.Shortform) -> dict:
    """화면의 [소리] 칸: 고른 값, 지금 영상에 든 소리, 고를 수 있는 것, 바꿀 수 없는 까닭."""
    saved = (sf.options or {}).get(sound.OPTION_KEY) or {}
    made = dict(saved.get("made") or {}) if sf.video_path else {}
    if made.get("used_bed"):
        made["bed_text"] = sound.BEDS[made["used_bed"]].text if made["used_bed"] in sound.BEDS else "없음"
    return {
        **sound.settings_of(sf.options), "made": made or None, "locked": locked_reason(sf),
        "beds": [{"key": sound.BED_AUTO, "text": "알아서"}, *({"key": k, "text": b.text} for k, b in sound.BEDS.items()),
                 {"key": sound.BED_NONE, "text": "없음"}],
        "volumes": [{"key": k, "text": text} for k, text in sound.VOLUME_NAMES.items()],
    }


def locked_reason(sf: models.Shortform) -> str:
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        return "완성했거나 그만둔 숏폼은 소리를 바꿀 수 없어요"
    if sf.status in (models.SF_VOICE_QUEUED, models.SF_VOICE_WORKING, models.SF_RENDER_QUEUED, models.SF_RENDERING):
        return "영상을 만드는 중이에요. 끝난 뒤 바꿔 주세요"
    if (sf.options or {}).get("rewrite"):  # 새 대본이 되거나 그만둔 뒤 영상에 든 소리와 고른 값이 어긋난다(#145)
        return "대본을 다시 쓰는 중이에요. 끝난 뒤 바꿔 주세요"
    if jobs.sound_in_voice(sf):
        return "이 목소리에는 배경음이 이미 섞여 있어 소리를 더 넣지 않아요"
    return ""


def add_to_new(data, part: Path, workdir: Path, voice: Path | None, seconds: list[float], chunks: list) -> dict:
    """새로 만든 영상(part)에 소리를 입힌다. 무엇이 잘못돼도 영상은 목소리만으로 남는다."""
    chosen = sound.settings_of({sound.OPTION_KEY: data.sound})
    if not chosen["on"]:
        return {"made": {**chosen, "count": 0}}
    mixed = workdir / "sounded.mp4"  # 작업 폴더째 지워진다
    try:
        made = add(data, part, mixed, workdir, voice, seconds, chunks)
        os.replace(mixed, part)
        return made
    except Exception as exc:
        mixed.unlink(missing_ok=True)
        logger.warning(f"shortform sound not added, video keeps the voice only: {exc}",
                       extra={"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_sound"})
        return {"made": {**chosen, "on": False, "count": 0, "failed": True}}
