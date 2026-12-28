"""문장을 고친 장면의 그림 지시 맞추기(이슈 #170): 대본 승인 ② 뒤, 그림 걸음(jobs.AssetsStep)이 그리기 전에 한다.

- 기억: 문장을 처음 고칠 때 그림 지시가 쓰인 문장을 장면에 적는다(pictured_text). 없으면 '맞음'(예전 편·새 대본). 장면 dict에 있어 장면
  빼기(cut.py)로 번호가 당겨져도 따라간다. 강조 표시·끊는 표시·띄어쓰기만 다르면 같은 문장이다.
- 맞추기: 문장이 달라진 장면만 모아 Claude에 한 번 묻는다. 뜻이 같으면 그대로, 달라졌으면 지시를 바꾸고 그 장면의 AI 그림(카드 배경 포함)만
  새로 그린다. 새 그림이 생기면 움직임도 새로 정해진다(motion.begin은 같은 그림만 이어 쓴다). 사람이 올린 그림·조각은 건드리지 않는다.
- 실패: 예전 지시로 두고 장면에 한 줄(picture_note)을 적는다. 문장을 다시 고치거나 대본을 다시 승인하면 다시 해 본다."""

import copy
import logging
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app import models
from app.ai import shortform as writer
from app.ai import shortform_refit as ai
from app.clips.scenes import plain_text
from app.shortform import assets, jobs, kept, providers

logger = logging.getLogger("worker")

TEXT_KEY = "pictured_text"  # 장면: 지금 그림 지시가 쓰인 문장(지금 문장과 맞으면 없어도 된다)
NOTE_KEY = "picture_note"  # 장면: 맞추지 못했거나 새로 그리지 못한 까닭 한 줄
FAILED_NOTE = "그림 지시를 새 문장에 맞추지 못해 예전 지시를 그대로 뒀어요. 그림이 문장과 맞는지 확인해 주세요."
NOT_DRAWN_NOTE = "새 문장에 맞는 그림을 새로 그리지 못해 예전 그림을 그대로 뒀어요. [다시 그리기]를 눌러 주세요."


def _words(text) -> str:
    return "".join(plain_text(str(text or "")).split())


def remember(before: dict, after: dict) -> dict:
    """문장을 고칠 때: before의 그림 지시가 쓰인 문장을 after(고친 장면)에 적어 돌려준다."""
    out = {key: value for key, value in after.items() if key != NOTE_KEY}
    if before.get("visual"):
        out.setdefault(TEXT_KEY, before.get("text"))
    return out


def stale(scene: dict) -> bool:
    """그림 지시가 지금 문장이 아닌 예전 문장 것인가."""
    return TEXT_KEY in scene and _words(scene[TEXT_KEY]) != _words(scene.get("text"))


def _waiting(scene: dict) -> bool:
    return stale(scene) and not scene.get(NOTE_KEY)


def with_stale(scenes: list[dict]) -> list[dict]:
    """화면용: 승인하면 그림 지시를 새 문장에 맞출 장면에 picture_stale."""
    return [{**scene, "picture_stale": True} if stale(scene) else scene for scene in scenes]


def clear_notes(sf: models.Shortform) -> None:
    """대본을 승인할 때: 지난번에 못 맞춘 장면을 다시 해 본다."""
    if any(NOTE_KEY in scene for scene in sf.scenes or []):
        sf.scenes = [{key: value for key, value in scene.items() if key != NOTE_KEY} for scene in sf.scenes]


def _hero(scenes: list[dict]) -> str:
    return next((hero for scene in scenes if (hero := writer.hero_of(scene.get("visual")))), "")


@dataclass
class RefitJob:
    shortform_id: int
    topic: str
    title: str
    hero: str
    items: list  # [{n, old, scene, before, after}]


def prepare(sf: models.Shortform) -> RefitJob | None:
    scenes = copy.deepcopy(list(sf.scenes or []))
    items = [{"n": int(scene.get("n") or index), "old": scene[TEXT_KEY], "scene": scene,
              "before": scenes[index - 2] if index > 1 else None, "after": scenes[index] if index < len(scenes) else None}
             for index, scene in enumerate(scenes, start=1) if _waiting(scene)]
    return RefitJob(sf.id, sf.topic, sf.title, _hero(scenes), items) if items else None


def run(job: RefitJob) -> dict | None:
    """{장면 번호: 새 지시|None}. 어떤 까닭이든 실패하면 None(승인한 걸음을 막지 않는다)."""
    try:
        return ai.ask(job.topic, job.title, job.hero, job.items)
    except Exception:
        logger.warning("shortform picture directions not refit", exc_info=True,
                       extra={"job_id": f"shortform-{job.shortform_id}", "stage": "shortform_refit"})
        return None


def _redrawable(sf: models.Shortform, asset: models.ShortformAsset | None) -> bool:
    """새로 그릴 그림: 다 됐거나 실패한 AI 그림, AI 배경이 있는 글자 카드. 올린 것은 아니고, 대기 중인 것은 그릴 때 새 지시를 읽는다."""
    if asset is None or asset.status not in (models.SF_ASSET_DONE, models.SF_ASSET_FAILED):
        return False
    return asset.kind == models.SF_ASSET_GEN_IMAGE or bool(jobs.card_background(sf, asset))


def save(session: Session, sf: models.Shortform, job: RefitJob, plans: dict | None) -> None:
    asked = {item["n"]: _words(item["scene"].get("text")) for item in job.items}
    scenes, changed = [], []
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        if n in asked and _words(scene.get("text")) == asked[n]:
            if plans is None:
                scene = {**scene, NOTE_KEY: FAILED_NOTE}
            else:
                visual = ai.apply(scene.get("visual") or {}, plans[n], job.hero) if plans[n] else None
                scene = {key: value for key, value in scene.items() if key != TEXT_KEY}
                if visual is not None:
                    scene["visual"] = visual
                    changed.append(n)
        scenes.append(scene)
    first = jobs._next_queued_asset(sf) is None  # 승인 ② 뒤 첫 걸음인가(새 줄을 넣기 전에 본다)
    sf.scenes = scenes
    jobs.plan_assets(session, sf, fill=first and providers.auto_fill())
    live = jobs.live_assets(sf)
    redraw = [n for n in changed if _redrawable(sf, live.get(n))]
    if not redraw:
        return
    reason = providers.image_off_reason() or jobs._locked_spend_reason(
        session, assets.pictures_to_draw(sf, redraw) * providers.image_estimate_usd())
    if reason:  # 그릴 수 없으면 예전 그림을 버리지 않는다
        sf.scenes = [{**scene, NOTE_KEY: f"{NOT_DRAWN_NOTE} {reason}"} if int(scene.get("n") or index) in redraw else scene
                     for index, scene in enumerate(sf.scenes, start=1)]
        return
    stale_files = []
    for n in redraw:
        asset = live[n]
        card = asset.kind == models.SF_ASSET_CARD
        jobs.keep_card_background(sf, n, assets.backdrop_of(sf, asset) if card else "")  # 그리다 실패하면 이 그림 카드로
        prompt = asset.prompt
        stale_files += assets.reject_live(sf, n)
        sf.assets.append(jobs.new_card_asset(n, prompt) if card else jobs.new_ai_asset(n, jobs.scene_by_no(sf, n)))
    jobs.files_after_commit(session, stale=kept.unused(sf, stale_files))
