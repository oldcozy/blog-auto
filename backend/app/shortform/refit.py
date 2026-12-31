"""문장을 고친 장면의 그림 지시 맞추기(이슈 #170): 대본 승인 ② 뒤, 그림 걸음(jobs.AssetsStep)이 그리기 전에 한다.

- 기억: 문장을 처음 고칠 때 그림 지시가 쓰인 문장을 장면에 적는다(pictured_text). 없으면 '맞음'(예전 편·새 대본). 장면 dict에 있어 장면
  빼기(cut.py)로 번호가 당겨져도 따라간다. 강조 표시·끊는 표시·띄어쓰기만 다르면 같은 문장이다.
- 맞추기: 문장이 달라진 장면만 모아 Claude에 한 번 묻는다. 뜻이 같으면 그대로, 달라졌으면 지시를 바꾸고 그 장면의 AI 그림(카드 배경 포함)만
  새로 그린다. 새 그림이 생기면 움직임도 새로 정해진다(motion.begin은 같은 그림만 이어 쓴다). 사람이 올린 그림·조각은 건드리지 않는다.
- 글자 카드([메인]): 고친 문장에 숫자·연도가 없거나, 카드의 큰·작은 글자가 새 문장과 그 장면의 사실에 없으면 카드를 빼고 그림만 쓴다
  (코드 대조, AI 없음). 소주병 편: 문장에서 숫자를 뺐더니 카드가 다른 사실의 연도를 크게 보였다.
- 움직이는 인형 편(이슈 #293)도 같은 물음으로 맞춘 뒤 장면 설명을 쓴다(save_doll). 새로 쓸 바로 앞뒤 장면도 같은 물음에 넣어, 사라진 물건·상태가
  남은 지시를 고친다. 맞추지 못하면 예전 지시를 버리고 새 문장만으로 쓴다: 장면을 통째로 새로 쓰므로 예전 지시를 두면 그 일을 그대로 연기한다.
- 실패(인형 편이 아닐 때): 예전 지시로 두고 장면에 한 줄(picture_note)을 적는다. 문장을 다시 고치거나 대본을 다시 승인하면 다시 해 본다."""

import copy
import logging
import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app import models
from app.ai import shortform as writer
from app.ai import shortform_refit as ai
from app.clips.scenes import plain_text
from app.shortform import assets, cards, jobs, kept, look, providers

logger = logging.getLogger("worker")

TEXT_KEY = "pictured_text"  # 장면: 지금 그림 지시가 쓰인 문장(지금 문장과 맞으면 없어도 된다)
NOTE_KEY = "picture_note"  # 장면: 맞추지 못했거나 새로 그리지 못한 까닭 한 줄
CARD_NOTE = "글자 카드의 글자가 새 문장과 맞지 않는데 그림으로 바꾸지 못했어요. 카드 문구를 고치거나 [글자 빼고 그림만]을 눌러 주세요."
FAILED_NOTE = "그림 지시를 새 문장에 맞추지 못해 예전 지시를 그대로 뒀어요. 그림이 문장과 맞는지 확인해 주세요."
OWN_NOTE = "문장을 고쳤지만 그림은 고치기 전 것 그대로예요. 문장과 맞는지 확인해 주세요."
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


def leave_pictures(sf: models.Shortform) -> None:
    """"내가 올리기"로 승인했다(이슈 #216): 문장을 고친 장면의 AI 그림과 글자 카드를 새로 만들지 않고 그대로 둔다고 적는다. 사용자가 그 장면을 다시
    그리거나 바꾸면 지워진다(redrawn). 비어 있는 장면에는 적지 않는다: 나중에 AI로 채울 때 새 문장에 맞춘다."""
    live = jobs.live_assets(sf)
    _add_note(sf, [n for n in jobs.scene_numbers(sf) if n in live and live[n].kind not in models.SF_ASSET_USER_KINDS and stale(jobs.scene_by_no(sf, n))], OWN_NOTE)


def redrawn(sf: models.Shortform, numbers: list[int]) -> None:
    """사람이 그 장면의 그림을 새로 만들었다: '못 그렸다'는 알림은 지운다. 지시를 못 맞췄다는 알림은 둔다(지시는 예전 것 그대로)."""
    scenes = []
    for index, scene in enumerate(sf.scenes or [], start=1):
        note = str(scene.get(NOTE_KEY) or "")
        cut = min((at for text in (NOT_DRAWN_NOTE, CARD_NOTE, OWN_NOTE) if (at := note.find(text)) >= 0), default=-1)
        if cut >= 0 and int(scene.get("n") or index) in numbers:
            scene = {key: value for key, value in scene.items() if key != NOTE_KEY}
            if rest := note[:cut].strip():
                scene[NOTE_KEY] = rest
        scenes.append(scene)
    if scenes != (sf.scenes or []):
        sf.scenes = scenes


def _hero(scenes: list[dict]) -> str:
    return next((hero for scene in scenes if (hero := writer.hero_of(scene.get("visual")))), "")


@dataclass
class RefitJob:
    shortform_id: int
    topic: str
    title: str
    hero: str
    items: list  # [{n, old, scene, before, after, near}]


def left_alone(sf: models.Shortform) -> set[int]:
    """사용자가 올리기로 한 편(#216)에서 문장을 고쳤어도 그림을 그대로 두기로 한 장면."""
    if not jobs.own_pictures(sf):
        return set()
    done = {n for n, asset in jobs.live_assets(sf).items() if asset.status == models.SF_ASSET_DONE}
    return {n for n in done & set(jobs.scene_numbers(sf)) if jobs.scene_by_no(sf, n).get(NOTE_KEY)}


def _doll_scenes(sf: models.Shortform, scenes: list[dict]) -> tuple[set[int], set[int]]:
    """인형 편에서 (문장이 바뀌어 지시를 맞출 장면, 문장은 그대로지만 바로 옆이 바뀌었고 이번에 새로 쓸 장면) 번호. 다 만든 옆 장면은 다시 만들지
    않으므로 묻지 않는다. 사진 느낌일 때 못 맞췄다는 알림(NOTE_KEY)이 남아 있어도 맞춘다: 장면을 새로 쓸 참이다."""
    numbers = [int(scene.get("n") or index) for index, scene in enumerate(scenes, start=1)]
    edited = {n for n, scene in zip(numbers, scenes) if stale(scene)} - left_alone(sf)
    live, own, near = jobs.live_assets(sf), jobs.own_pictures(sf), set()
    for index, (n, scene) in enumerate(zip(numbers, scenes)):
        beside = {*numbers[max(index - 1, 0):index], *numbers[index + 1:index + 2]}
        coming = live[n].status == models.SF_ASSET_QUEUED if n in live else not own
        if beside & edited and not stale(scene) and coming and (scene.get("visual") or {}).get("change"):
            near.add(n)
    return edited, near


def prepare(sf: models.Shortform) -> RefitJob | None:
    scenes, near = copy.deepcopy(list(sf.scenes or [])), set()
    if look.is_doll(sf):
        edited, near = _doll_scenes(sf, scenes)
    else:
        edited = {int(scene.get("n") or index) for index, scene in enumerate(scenes, start=1) if _waiting(scene)}
    if not edited:
        return None
    beside = [{**scene, "visual": {}} if stale(scene) else scene for scene in scenes]  # 이웃도 고쳤으면 그 지시는 예전 문장 것이라 보이지 않는다
    items = [{"n": n, "old": scene.get(TEXT_KEY, scene.get("text")), "scene": scene, "near": n in near,
              "before": beside[index - 2] if index > 1 else None, "after": beside[index] if index < len(scenes) else None}
             for index, scene in enumerate(scenes, start=1) if (n := int(scene.get("n") or index)) in edited | near]
    return RefitJob(sf.id, sf.topic, sf.title, _hero(scenes), items)


def run(job: RefitJob) -> dict | None:
    """{장면 번호: 새 지시|None}. 어떤 까닭이든 실패하면 None(승인한 걸음을 막지 않는다)."""
    try:
        return ai.ask(job.topic, job.title, job.hero, job.items)
    except Exception:
        logger.warning("shortform picture directions not refit", exc_info=True,
                       extra={"job_id": f"shortform-{job.shortform_id}", "stage": "shortform_refit"})
        return None


def save_doll(sf: models.Shortform, job: RefitJob, plans: dict | None) -> None:
    """인형 편: 새 지시를 입힌다. 맞추지 못했으면(plans가 None) 고친 장면의 예전 지시를 버린다. 어느 장면을 새로 쓸지는 이어서 doll.plan이 표시
    (TEXT_KEY)를 보고 정하고 그때 지우므로 여기서는 표시를 남긴다."""
    near, scenes = {item["n"]: item["near"] for item in job.items}, []
    for index, scene in enumerate(sf.scenes or [], start=1):
        n, visual = int(scene.get("n") or index), scene.get("visual") or {}
        if n in near and plans is None and not near[n]:
            scene = {**scene, "visual": ai.forget(visual)}
        elif n in near and plans and plans[n]:
            scene = {**scene, "visual": ai.apply(visual, plans[n], job.hero) or visual}
        scenes.append(scene)
    sf.scenes = scenes


def _redrawable(sf: models.Shortform, asset: models.ShortformAsset | None) -> bool:
    """새로 그릴 그림: 다 됐거나 실패한 AI 그림, AI 배경이 있는 글자 카드. 올린 것은 아니고, 대기 중인 것은 그릴 때 새 지시를 읽는다."""
    if asset is None or asset.status not in (models.SF_ASSET_DONE, models.SF_ASSET_FAILED):
        return False
    return asset.kind == models.SF_ASSET_GEN_IMAGE or bool(jobs.card_background(sf, asset))


def _squeezed(text) -> str:
    return re.sub(r"[\s,]", "", plain_text(str(text or "")))


def _card_wrong(sf: models.Shortform, scene: dict, prompt: str) -> bool:
    """고친 장면의 글자 카드를 빼야 하는가: 새 문장에 숫자가 없거나, 카드 글자의 낱말이 새 문장과 그 장면의 사실에 없다."""
    text = str(scene.get("text") or "")
    if not re.search(r"\d", text):
        return True
    ids = set(scene.get("claim_ids") or [])
    said = _squeezed(" ".join([text, *(f"{c.get('text') or ''} {c.get('value') or ''}{c.get('unit') or ''}"
                                     for c in (sf.research or {}).get("claims") or [] if isinstance(c, dict) and c.get("id") in ids)]))
    card = cards.card_text(scene, sf.research, prompt)
    return any(_squeezed(word) not in said for word in f"{card.main} {card.sub}".split())


def _add_note(sf: models.Shortform, numbers: list[int], note: str) -> None:
    if numbers:
        sf.scenes = [{**scene, NOTE_KEY: f"{scene[NOTE_KEY]} {note}" if scene.get(NOTE_KEY) else note}
                     if int(scene.get("n") or index) in numbers else scene for index, scene in enumerate(sf.scenes, start=1)]


def save(session: Session, sf: models.Shortform, job: RefitJob, plans: dict | None) -> None:
    asked = {item["n"]: _words(item["scene"].get("text")) for item in job.items}
    live = jobs.live_assets(sf)
    off = providers.image_off_reason()
    scenes, changed, drop, stuck = [], [], [], []  # drop: 글자 카드를 빼고 그림만, stuck: 빼야 하는데 그림이 없다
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
            asset, visual = live.get(n), scene.get("visual") or {}
            card = asset.kind == models.SF_ASSET_CARD if asset else (visual.get("kind") or models.SF_ASSET_CARD) == models.SF_ASSET_CARD
            if card and _card_wrong(sf, scene, asset.prompt if asset else ""):
                if off and not (asset and jobs.card_background(sf, asset)):
                    stuck.append(n)
                else:
                    drop.append(n)
                    if visual.get("kind") == models.SF_ASSET_CARD:
                        scene = {**scene, "visual": {**visual, "kind": models.SF_ASSET_GEN_IMAGE}}
        scenes.append(scene)
    first = jobs._next_queued_asset(sf) is None  # 승인 ② 뒤 첫 걸음인가(새 줄을 넣기 전에 본다)
    sf.scenes = scenes
    _add_note(sf, stuck, f"{CARD_NOTE} {off}")
    jobs.plan_assets(session, sf, fill=first and providers.auto_fill())
    live = jobs.live_assets(sf)
    # 새로 그릴 장면: 지시가 달라진 것, 그리고 카드를 빼는데 이어 쓸 배경이 없는 것
    redraw = [n for n in changed if n not in drop and _redrawable(sf, live.get(n))]
    for n in drop:
        asset = live.get(n)
        if asset is not None and asset.kind == models.SF_ASSET_CARD and (n in changed or not jobs.card_background(sf, asset)):
            redraw.append(n)
    reason = (off or jobs._locked_spend_reason(session, assets.pictures_to_draw(sf, redraw) * providers.image_estimate_usd())) if redraw else ""
    if reason:  # 그릴 수 없으면 예전 그림을 버리지 않는다(카드의 배경이 있으면 아래에서 그것만 쓴다)
        bare = [n for n in redraw if n in drop and not jobs.card_background(sf, live[n])]
        _add_note(sf, bare, f"{CARD_NOTE} {reason}")
        _add_note(sf, [n for n in redraw if n not in bare], f"{NOT_DRAWN_NOTE} {reason}")
        redraw = []
    stale_files = []
    for n in drop:
        asset = live.get(n)
        if n in redraw or asset is None or asset.kind != models.SF_ASSET_CARD or not (background := jobs.card_background(sf, asset)):
            continue
        provider, model = asset.provider, asset.model
        stale_files += assets.reject_live(sf, n)  # 0원: 카드의 배경 그림만 쓴다(assets.use_picture_only와 같은 줄)
        sf.assets.append(models.ShortformAsset(
            scene_no=n, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_DONE, provider=provider or "sseobom", model=model,
            cost_usd=0, prompt=jobs.image_prompt(jobs.scene_by_no(sf, n)), path=background, ai_generated=True))
    for n in redraw:
        asset = live[n]
        card = asset.kind == models.SF_ASSET_CARD and n not in drop
        jobs.keep_card_background(sf, n, assets.backdrop_of(sf, asset) if card else "")  # 그리다 실패하면 이 그림 카드로
        prompt = asset.prompt
        stale_files += assets.reject_live(sf, n)
        sf.assets.append(jobs.new_card_asset(n, prompt) if card else jobs.new_ai_asset(n, jobs.scene_by_no(sf, n)))
    jobs.files_after_commit(session, stale=kept.unused(sf, stale_files))
