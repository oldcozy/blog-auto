"""숏폼 워커 걸음(설계 3-6). app/worker.py의 process_shortform()이 줄 맨 끝에서 부른다.

한 번에 한 걸음만 한다(주제 후보 한 번, 조사 한 번, 대본 한 번, 검증 한 번, 그림 한 장, 목소리 한 번, 영상 한 편). 걸음 사이에
블로그 초안이 끼어들 수 있다. 움직임을 Claude에게 묻는 것과 서버가 하는 걸음(목소리·묶기)은 겹친다(이슈 #193, side.py). 걸음마다 Step이 prepare(세션 안에서 입력 읽기) → call(세션 없이 AI·제공자 호출) →
save/fail(잠근 행에 쓰기)을 채우고, 순서·로그인/한도 오류 쉬기·결과 버리기는 worker._run_ai_job이 맡는다.

- 실패하면 바로 앞의 사람 단계로 돌아가고 error에 까닭을 적는다(states.FAIL_BACK). 그림 한 장 실패는 그 장만 failed로 두고 계속.
- 돈이 들 수 있는 걸음(AI 그림·AI 음성)은 승인 ②(script_approved_at)가 없으면 부르지 않는다. 상태 규칙(states.move)과
  여기 prepare에서 두 번 막는다. 호출 전에 월 상한(budget.spend_reason)을 잠금(budget.lock) 안에서 본다.
- 돈 든 호출은 끝나자마자 따로 커밋해 ai_usage에 적는다(charge, #84). 그사이 사람이 되돌리거나 그만두거나 지워 결과를 버려도,
  저장하다 터져도 이미 쓴 돈은 남는다.
- 파일 지우는 순서(#84, api._commit_files와 같은 방식): 예전 파일은 DB 커밋 뒤에 지우고, 커밋되지 않으면 새로 만든 파일을
  지운다(files_after_commit). 결과를 버린 영상은 바로 지운다(Step.discard). 워커가 죽어 남은 렌더 찌꺼기(work-*·.part)는
  복구 때 지운다(recover).
"""

import copy
import hashlib
import logging
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import and_, event, func, or_, select, update
from sqlalchemy.orm import Session, object_session

from app import models
from app.ai import absurd
from app.ai import shortform as writer
from app.ai import shortform_picture as picture
from app.ai import story as stories
from app.ai.base import AIError
from app.clips import scenes as clip_scenes
from app.clips.style_explain import SLOW
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import after, budget, cards, factcheck, kept, limits, look, mood, pace, paste_fill, providers, sources, states, thumbs, voice
from app.timeutil import now as _now

logger = logging.getLogger("worker")
SHORTFORMS_DIR = "shortforms"  # 업로드 폴더 아래 shortforms/<id>/


class StepRefused(AIError):
    """걸음을 시작하지 않음(승인 없음·상한·파일 없음 등). 사람이 읽는 말."""


class VoiceFileError(AIError):
    """올린 목소리 파일 탓의 실패(소리 없음·읽을 수 없음). 원본을 지우고 다시 올리게 한다. 서버 탓(ffmpeg 없음·시간 초과·
    워커 크래시)은 이것이 아니라 원본을 둔다(#84)."""


def shortform_dir(shortform_id: int) -> Path:
    return Path(get_settings().upload_dir) / SHORTFORMS_DIR / str(shortform_id)


def _relative(path: Path) -> str:
    return path.relative_to(Path(get_settings().upload_dir)).as_posix()


def _log(shortform_id: int, stage: str) -> dict:
    return {"job_id": f"shortform-{shortform_id}", "stage": stage}


def new_stamp() -> str:
    """파일 이름에 붙일 겹치지 않는 표식(초 + uuid 앞 8자). 같은 초에 두 번 만들어도 다른 이름이 된다."""
    return f"{int(_now().timestamp())}-{uuid.uuid4().hex[:8]}"


# ---------- 파일 지우기 ----------

def unlink_files(relatives) -> None:
    """업로드 폴더 기준 파일들을 지운다(숏폼 폴더 shortforms/ 아래 것만, 없으면 그냥 지나간다)."""
    root = Path(get_settings().upload_dir)
    base = (root / SHORTFORMS_DIR).resolve()
    for relative in relatives:
        if not relative:
            continue
        path = (root / relative).resolve()
        if base not in path.parents:
            continue
        try:
            path.unlink(missing_ok=True)
            thumbs.remove(path)
        except OSError:
            logger.warning("shortform file not removed: %s", relative)


_AFTER = "shortform_files_after_commit"


def files_after_commit(session: Session, stale=(), fresh=(), then=None) -> None:
    """이 세션의 트랜잭션이 커밋되면 stale(예전 파일)을, 커밋되지 않고 끝나면(되돌림·오류·크래시) fresh(새로 만든 파일)를
    지운다. then()은 커밋됐을 때만 부른다(숏폼 폴더 밖 파일 정리). 커밋은 부르는 쪽(worker._run_ai_job)이 한다."""
    queue = session.info.get(_AFTER)
    if queue is None:
        queue = session.info[_AFTER] = {"committed": False, "items": []}
        event.listen(session, "after_commit", _mark_committed)
        event.listen(session, "after_transaction_end", _drain_files)
    queue["items"].append(([r for r in stale if r], [r for r in fresh if r], then))


def _mark_committed(session: Session) -> None:
    queue = session.info.get(_AFTER)
    if queue is not None:
        queue["committed"] = True


def _drain_files(session: Session, transaction) -> None:
    queue = session.info.get(_AFTER)
    if transaction.parent is not None or queue is None or not queue["items"]:
        return
    committed, items = queue["committed"], queue["items"]
    queue["committed"], queue["items"] = False, []
    for stale, fresh, then in items:
        unlink_files(stale if committed else fresh)
        if committed and then:
            then()


ORPHAN_SECONDS = 6 * 3600  # 이보다 오래된 것만 주인이 없는지 본다(지금 쓰는 중인 파일을 건드리지 않게)
ORPHAN_EVERY = 3600.0  # 워커가 쉴 때마다가 아니라 이만큼에 한 번
_last_orphans = float("-inf")


def sweep_orphans(session: Session) -> int:
    """처리 중 되돌리거나 워커가 죽어 아무도 가리키지 않는 완성 영상(video-*.mp4)과 빠르기를 맞춘 소리(voice/paced-*.m4a)를 지운다(#145).
    지금 것·이전 대본들·[돌아가기 취소]가 쓰는 것(kept.in_use), 오래되지 않은 것, 숏폼 줄이 없는 폴더, 올린 원본과 그림은 건드리지 않는다."""
    root = Path(get_settings().upload_dir)
    old: dict[int, list[Path]] = {}
    for path in [*(root / SHORTFORMS_DIR).glob("*/video-*.mp4"), *(root / SHORTFORMS_DIR).glob(f"*/{voice.FOLDER}/paced-*.m4a")]:
        folder = path.relative_to(root / SHORTFORMS_DIR).parts[0]
        try:
            if folder.isdecimal() and _now().timestamp() - path.stat().st_mtime > ORPHAN_SECONDS:
                old.setdefault(int(folder), []).append(path)
        except OSError:
            continue
    removed = 0
    for shortform_id, paths in old.items():
        sf = session.get(models.Shortform, shortform_id, with_for_update=True, populate_existing=True)  # 보는 동안 바뀌지 않게
        if sf is not None:
            names = kept.unused(sf, [_relative(path) for path in paths])
            unlink_files(names)
            removed += len(names)
        session.commit()
    return removed


def sweep_render_leftovers() -> int:
    """워커가 렌더 도중 죽어 남은 작업 폴더(work-*)와 덜 쓴 영상(video-*.mp4.part)을 지운다. 워커가 쉬는 때(복구)만 부른다.
    사용자가 올리는 중인 장면 조각(scene-*.part, API가 쓴다)은 건드리지 않는다."""
    root = Path(get_settings().upload_dir) / SHORTFORMS_DIR
    if not root.is_dir():
        return 0
    removed = 0
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        for work in folder.glob("work-*"):
            if work.is_dir():
                shutil.rmtree(work, ignore_errors=True)
                removed += 1
        for part in folder.glob("video-*.mp4.part"):
            part.unlink(missing_ok=True)
            removed += 1
    return removed


# ---------- 돈 기록 ----------

def charge(shortform_id: int, owner_id: int | None, result) -> None:
    """돈 든 호출 하나를 바로 따로 커밋해 적는다(결과를 버려도 남게). 숏폼 줄이 있으면 cost_usd도 올린다(덮어쓰기 방지 시각은
    그대로: 사용자가 보던 화면이 409가 나지 않게)."""
    with SessionLocal() as session:
        budget.record(session, owner_id=owner_id, ref_id=shortform_id, provider=result.provider, model=result.model,
                      unit=result.unit, quantity=result.quantity, cost_usd=result.cost_usd)
        if result.cost_usd:
            session.execute(update(models.Shortform).where(models.Shortform.id == shortform_id).values(
                cost_usd=models.Shortform.cost_usd + result.cost_usd, updated_at=models.Shortform.updated_at))
        session.commit()


# ---------- 장면 그림 ----------

def live_assets(sf: models.Shortform) -> dict[int, models.ShortformAsset]:
    """장면 번호 → 살아 있는(버리지 않은) 마지막 그림. 속이 드러난 뒤 그림(gen_after)은 세지 않는다(live_afters)."""
    found: dict[int, models.ShortformAsset] = {}
    for asset in sf.assets:
        if asset.status != models.SF_ASSET_REJECTED and asset.kind != models.SF_ASSET_GEN_AFTER:
            found[asset.scene_no] = asset
    return found


# ---------- 속이 드러난 뒤 그림(이슈 #140) ----------
# 장면에 visual.reveal이 있으면 앞 그림은 '닫힌 겉모습'으로 그리고, 다 되면 그 그림을 고친 뒤 그림 줄(gen_after)을 대기열 끝에 하나 넣는다.
# 앞 그림의 asset_meta에 적은 reveal이 지금 장면의 것과 같을 때만 만든다(올린 그림·카드 배경·예전 대본 그림에는 만들지 않는다).
# 뒤 그림의 asset_meta에는 앞 그림 id(front)를 적는다. 앞 그림을 바꾸면 assets.reject_live가 뒤 그림 줄·파일도 함께 버린다.

AFTER_REVEAL = "reveal"
AFTER_FRONT = "front"
AFTER_INSTEAD = "instead"  # [속 그림 다시]로 새로 만드는 줄: 새것이 될 때까지 옆에 둔 예전 뒤 그림의 id(#145)


def live_afters(sf: models.Shortform) -> dict[int, models.ShortformAsset]:
    """장면 번호 → 살아 있는 뒤 그림 줄(대기·하는 중·다 됨·실패)."""
    return {a.scene_no: a for a in sf.assets
            if a.kind == models.SF_ASSET_GEN_AFTER and a.status != models.SF_ASSET_REJECTED}


def asset_meta(sf: models.Shortform, asset_id: int) -> dict:
    return dict(((sf.options or {}).get(ASSET_META_KEY) or {}).get(str(asset_id)) or {})


def put_asset_meta(sf: models.Shortform, asset_id: int, **values) -> None:
    options = dict(sf.options or {})
    options[ASSET_META_KEY] = {**dict(options.get(ASSET_META_KEY) or {}), str(asset_id): {**asset_meta(sf, asset_id), **values}}
    sf.options = options


def set_asset_meta(sf: models.Shortform, asset_id: int, meta: dict | None) -> None:
    """그림 줄의 asset_meta를 통째로 바꾼다(None이면 지운다)."""
    options = dict(sf.options or {})
    found = {k: v for k, v in dict(options.get(ASSET_META_KEY) or {}).items() if k != str(asset_id)}
    if meta is not None:
        found[str(asset_id)] = meta
    options[ASSET_META_KEY] = found
    sf.options = options


def after_front(sf: models.Shortform, n: int) -> models.ShortformAsset | None:
    """뒤 그림을 만들 수 있는 앞 그림: 지금 장면의 reveal에 맞춰 닫힌 겉모습으로 그린 다 된 AI 그림. 없으면 None."""
    reveal = writer.reveal_of(scene_by_no(sf, n))
    front = live_assets(sf).get(n)
    if (not reveal or front is None or front.kind != models.SF_ASSET_GEN_IMAGE or front.status != models.SF_ASSET_DONE
            or not front.path or asset_meta(sf, front.id).get(AFTER_REVEAL) != reveal):
        return None
    return front


def after_fits(sf: models.Shortform, row: models.ShortformAsset) -> bool:
    """뒤 그림 줄이 지금 앞 그림·지금 reveal의 것인가."""
    front = after_front(sf, row.scene_no)
    return front is not None and asset_meta(sf, row.id).get(AFTER_FRONT) == front.id


def drop_after(sf: models.Shortform, n: int) -> list[str]:
    """그 장면의 뒤 그림 줄을 버리고 커밋 뒤 지울 파일(업로드 폴더 기준)을 돌려준다."""
    files = []
    for asset in sf.assets:
        if asset.scene_no == n and asset.kind == models.SF_ASSET_GEN_AFTER and asset.status != models.SF_ASSET_REJECTED:
            asset.status = models.SF_ASSET_REJECTED
            files += _drop_file(sf, _set_aside(sf, asset)) + _drop_file(sf, asset)
    return files


def _drop_file(sf: models.Shortform, asset: models.ShortformAsset | None) -> list[str]:
    """버린 줄의 표시와 파일을 버린다(커밋 뒤 지울 파일). 이전 대본이나 [돌아가기 취소]가 쥐고 있으면 그대로 둔다."""
    if asset is None or kept.holds(sf, asset.id):
        return []
    set_asset_meta(sf, asset.id, None)
    path, asset.path = asset.path, ""
    return [path] if path else []


def _set_aside(sf: models.Shortform, row: models.ShortformAsset) -> models.ShortformAsset | None:
    """새로 만드는 뒤 그림 줄 옆에 둔 예전 뒤 그림."""
    before = asset_meta(sf, row.id).get(AFTER_INSTEAD)
    return next((a for a in sf.assets if a.id == before and a.status == models.SF_ASSET_REJECTED and a.path), None) if before else None


def set_aside_after(sf: models.Shortform, n: int) -> models.ShortformAsset | None:
    """[속 그림 다시]: 다 된 뒤 그림을 새것이 될 때까지 옆에 둔다(줄만 버림, 파일·표시는 그대로). 없으면 None."""
    row = live_afters(sf).get(n)
    if row is None or row.status != models.SF_ASSET_DONE or not row.path or not after_fits(sf, row):
        return None
    row.status, row.error = models.SF_ASSET_REJECTED, ""
    return row


def put_back_after(sf: models.Shortform, row: models.ShortformAsset, reason: str = "") -> bool:
    """새 뒤 그림을 만들지 못했거나 그만뒀다: 옆에 둔 예전 것이 있으면 그것으로 돌아간다(없으면 False)."""
    before = _set_aside(sf, row)
    if before is None:
        return False
    row.status = models.SF_ASSET_REJECTED
    set_asset_meta(sf, row.id, None)
    before.status = models.SF_ASSET_DONE
    before.error = f"새로 만들지 못해 예전 속 그림을 그대로 뒀어요. {reason}" if reason else ""
    return True


def wanted_afters(sf: models.Shortform, drawing=()) -> list[int]:
    """앞으로 만들 뒤 그림의 장면 번호: 곧 그릴 앞 그림(drawing, AI 그림으로 그릴 장면)에 딸린 것 + 앞 그림은 있는데 아직 없는 것."""
    revealing = [n for n in scene_numbers(sf) if writer.reveal_of(scene_by_no(sf, n))]
    if not revealing or not providers.after_on():
        return []
    afters = live_afters(sf)
    return [n for n in revealing
            if n in drawing or (after_front(sf, n) and not (n in afters and after_fits(sf, afters[n])))]


def plan_afters(session: Session, sf: models.Shortform) -> None:
    """앞 그림이 준비된 장면에 뒤 그림 대기 줄을 넣는다(줄 번호가 뒤라 앞 그림들을 다 그린 다음 차례). 지금 앞 그림·reveal과 맞지 않는
    예전 뒤 그림은 버린다. 만들다 실패한 줄은 그대로 둔다([속 그림 다시]나 앞 그림 다시 그리기로 다시 만든다)."""
    for n, row in live_afters(sf).items():
        if not after_fits(sf, row):
            files_after_commit(session, stale=kept.unused(sf, drop_after(sf, n)))
    for n in wanted_afters(sf):
        row = models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_GEN_AFTER, status=models.SF_ASSET_QUEUED,
                                    prompt=writer.reveal_of(scene_by_no(sf, n)), ai_generated=True)
        sf.assets.append(row)
        session.flush()
        put_asset_meta(sf, row.id, **{AFTER_FRONT: after_front(sf, n).id})


def scene_numbers(sf: models.Shortform) -> list[int]:
    return [int(scene.get("n") or index) for index, scene in enumerate(sf.scenes or [], start=1)]


def asset_ready(asset: models.ShortformAsset) -> bool:
    """영상에 쓸 수 있는지: 다 됐고, 영상 조각이면 길이(seconds)가 있다."""
    if asset.status != models.SF_ASSET_DONE:
        return False
    return asset.kind not in models.SF_ASSET_VIDEO_KINDS or asset.seconds > 0


def missing_pictures(sf: models.Shortform) -> list[int]:
    """그림·영상 조각이 준비되지 않은 장면 번호(아직 안 올렸거나, 만들기 실패·대기, 길이 모르는 영상 조각)."""
    live = live_assets(sf)
    return [n for n in scene_numbers(sf) if n not in live or not asset_ready(live[n])]


# 그림 카드(이슈 #114): 글자 카드 장면도 Codex 그림을 배경으로 그린다. 카드 줄(kind card) 하나가 그대로 대기열이 되고(queued →
# 워커가 그림 한 장 → done), 배경 그림 경로는 표에 칸을 늘리지 않으려고 shortforms.options["asset_meta"][<카드 줄 id>]["background"]에
# 둔다(업로드 폴더 기준). 카드 PNG(asset.path)는 배경 위에 글자를 얹은 정지 그림(화면 미리보기·영상 만들기 예비용).
# AI 그림 제공자를 쓸 수 없으면 지금처럼 검은 바탕 카드(바로 done). 그리다 실패해도 검은 바탕 카드로 done(오류 글은 남긴다).
CLIP_FIT_KEY = "clip_fit"  # 지금 영상에서 올린 조각을 장면에 맞춘 결과 {장면 번호: clip_fit.Fit.as_dict()}(이슈 #149)
ASSET_META_KEY = "asset_meta"  # app/shortform/assets.META_KEY
CARD_BACKGROUND = "background"


def card_pictures_on() -> bool:
    """글자 카드 장면에도 AI 배경 그림을 그릴지: AI 그림 제공자를 쓸 수 있을 때만(이슈 #114)."""
    return not providers.image_off_reason()


def card_background(sf: models.Shortform, asset: models.ShortformAsset) -> str:
    """카드 줄의 배경 그림(업로드 폴더 기준). 없으면 빈 값."""
    meta = ((sf.options or {}).get(ASSET_META_KEY) or {}).get(str(asset.id)) or {}
    return str(meta.get(CARD_BACKGROUND) or "") if asset.kind == models.SF_ASSET_CARD else ""


def set_card_background(sf: models.Shortform, asset_id: int, relative: str) -> None:
    options = dict(sf.options or {})
    found = dict(options.get(ASSET_META_KEY) or {})
    meta = dict(found.get(str(asset_id)) or {})
    meta[CARD_BACKGROUND] = relative
    found[str(asset_id)] = meta
    options[ASSET_META_KEY] = found
    sf.options = options


CARD_KEEP = "card_keep"  # shortforms.options[CARD_KEEP][<장면 번호>] = 다시 그리는 동안 지킬 예전 카드 배경(이슈 #116)


def keep_card_background(sf: models.Shortform, n: int, relative: str) -> None:
    """카드 다시 그리기를 시작할 때 예전 배경 그림을 적어 둔다(없으면 지운다). 실패하면 이 그림 카드로 돌아간다."""
    options = dict(sf.options or {})
    kept = {k: v for k, v in dict(options.get(CARD_KEEP) or {}).items() if k != str(n)}
    if relative:
        kept[str(n)] = relative
    if kept:
        options[CARD_KEEP] = kept
    else:
        options.pop(CARD_KEEP, None)
    sf.options = options


def take_card_background(sf: models.Shortform, n: int) -> str:
    """적어 둔 예전 배경을 꺼내며 지운다. 없으면 빈 값."""
    kept = str(dict((sf.options or {}).get(CARD_KEEP) or {}).get(str(n)) or "")
    keep_card_background(sf, n, "")
    return kept


def new_card_asset(n: int, prompt: str = "") -> models.ShortformAsset:
    """배경 그림을 기다리는 카드 줄(prompt는 카드 문구: 첫 줄 큰 글자, 둘째 줄 작은 글자). 워커가 그림 지시문을 장면에서 만든다."""
    return models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_CARD, status=models.SF_ASSET_QUEUED, prompt=prompt)


def scene_by_no(sf: models.Shortform, n: int) -> dict:
    for index, scene in enumerate(sf.scenes or [], start=1):
        if int(scene.get("n") or index) == n:
            return scene
    return {}


OWN_PICTURES_KEY = "own_pictures"  # options: 대본을 "내가 올리기"로 승인한 편(이슈 #216)


def own_pictures(sf: models.Shortform) -> bool:
    """장면 영상·그림을 사용자가 올리기로 한 편인가. 빈 장면은 사용자가 시킨 것만 만든다(plan_assets·doll.plan이 저절로 채우지 않는다)."""
    return bool((sf.options or {}).get(OWN_PICTURES_KEY))


def _wants_ai(kind: str, fill: bool) -> bool:
    """이 종류의 장면을 AI 그림으로 만들지: gen_image는 언제나, 올릴 차례인 장면(upload·upload_video)은 fill일 때만."""
    return kind == models.SF_ASSET_GEN_IMAGE or (fill and kind in models.SF_ASSET_USER_KINDS)


def wanted_gen_images(sf: models.Shortform) -> list[int]:
    """승인 ② 뒤 AI 그림으로 만들 장면 번호(아직 살아 있는 그림이 없는 gen_image 장면. 0원 제공자(codex)를 쓸 수 있으면
    올릴 차례인 장면도, providers.auto_fill). 글자 카드 장면도 AI 그림 제공자를 쓸 수 있으면 배경 그림을 그리므로 넣는다
    (이슈 #114, 예상 값·월 상한에 같이 센다). 움직이는 인형 편은 AI 그림을 그리지 않는다(이슈 #179)."""
    if look.is_doll(sf):
        return []
    live = live_assets(sf)
    wanted = [(int(scene.get("n") or index), (scene.get("visual") or {}).get("kind") or models.SF_ASSET_CARD)
              for index, scene in enumerate(sf.scenes or [], start=1)]
    wanted = [(n, kind) for n, kind in wanted if n not in live]
    if not wanted:
        return []
    cards_on = any(kind == models.SF_ASSET_CARD for _, kind in wanted) and card_pictures_on()
    fill = any(kind in models.SF_ASSET_USER_KINDS for _, kind in wanted) and providers.auto_fill()
    return [n for n, kind in wanted if _wants_ai(kind, fill) or (cards_on and kind == models.SF_ASSET_CARD)]


def image_prompt(scene: dict, picture_look: str = "", style: str = "") -> str:
    """장면의 그림 지시문. 그릴 때는 그림 느낌(picture_look)과 직접 적은 화풍(style)에 맞춰 다시 짠 것(writer.scene_prompt), 안 주면
    대본이 적은 것(visual.prompt). 비어 있으면(글자 카드 장면 등) 장면 글에서 강조 표시를 뺀 것."""
    visual = scene.get("visual") or {}
    prompt = writer.scene_prompt(visual, picture_look, style) if picture_look else str(visual.get("prompt") or "").strip()
    if not prompt:
        prompt = " ".join(str(scene.get("text") or "").replace("==", "").replace(" / ", " ").split())
    return prompt[:4000]


def new_ai_asset(n: int, scene: dict) -> models.ShortformAsset:
    """AI 그림 대기 줄 하나(워커가 한 장씩 만든다)."""
    return models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_QUEUED,
                                 prompt=image_prompt(scene), ai_generated=True)


def plan_assets(session: Session, sf: models.Shortform, fill: bool = False) -> None:
    """장면마다 그림 줄을 만든다(이미 있으면 그대로). 글자 카드는 AI 그림 제공자를 쓸 수 있으면 배경 그림 대기 줄(queued,
    이슈 #114), 아니면 바로 done이고 그 자리에서 그린다(실패하면 path가 비고 영상 만들 때 다시 그릴 수 있다,
    app/shortform/assets.py card_file), AI 그림은 queued, 사용자가 올리는 것(영상 조각
    upload_video·그림 upload)은 올릴 때 줄이 생긴다(app/shortform/assets.py). fill이면(승인 ② 뒤 첫 걸음, 0원 제공자)
    올릴 차례인 장면도 AI 그림 대기 줄로 채운다(이슈 #90). 사용자가 올리기로 한 편(own_pictures)이면 아무 줄도 넣지 않는다."""
    from app.shortform import assets  # assets가 이 파일을 부른다(순환 피하기)

    if own_pictures(sf):
        return

    live = live_assets(sf)
    new_cards: list[models.ShortformAsset] = []
    cards_on: bool | None = None  # 카드 장면이 있을 때만 한 번 본다(제공자 상태 확인은 DB를 읽는다)
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        if n in live:
            continue
        visual = scene.get("visual") or {}
        kind = visual.get("kind") or models.SF_ASSET_CARD
        if kind == models.SF_ASSET_CARD:
            if cards_on is None:
                cards_on = card_pictures_on()
            if cards_on:
                sf.assets.append(new_card_asset(n))
                continue
            card = models.ShortformAsset(scene_no=n, kind=kind, status=models.SF_ASSET_DONE, provider="sseobom")
            sf.assets.append(card)
            new_cards.append(card)
        elif _wants_ai(kind, fill):
            sf.assets.append(new_ai_asset(n, scene))
    session.flush()
    for card in new_cards:
        assets.card_file(sf, card)


def _scenes_text(numbers: list[int]) -> str:
    return f"장면 {', '.join(map(str, numbers))}" if len(numbers) <= 6 else f"장면 {len(numbers)}개"


UNCHANGED_LINE = "바뀐 것이 없어서 새로 만들지 않아요. 예전 영상 그대로 영상 확인으로 돌아가요."


def approve_line(sf: models.Shortform) -> str:
    """승인 ② 버튼 위 한 줄(이슈 #198): 누르면 무엇이 만들어지는지. 만들 장면은 실제로 줄을 넣는 곳(doll.plan, plan_assets, refit.save)과
    같은 조건으로 센다(tests/test_shortform_approve_line.py가 정말 승인해 보고 견준다)."""
    from app.shortform import refit, undo  # 순환 피하기

    edited = [n for n in scene_numbers(sf) if refit.stale(scene_by_no(sf, n))]
    if undo.unchanged(sf) and not edited:
        return UNCHANGED_LINE
    live, every = live_assets(sf), scene_numbers(sf)
    first = _next_queued_asset(sf) is None
    make = [n for n in every if n in live and live[n].status == models.SF_ASSET_QUEUED]
    maybe, inside, cards, upload = [], [], [], []  # 뜻이 달라졌으면 새로 그릴 장면, 속 그림만, 바로 만드는 글자 카드, 직접 올릴 장면
    doll = look.is_doll(sf)
    if doll:
        make += [n for n in every if (n not in live and first) or (n in edited and n in live and live[n].kind == models.SF_ASSET_DOLL)]
    else:
        off, fill = not card_pictures_on(), first and providers.auto_fill()
        for n in (n for n in every if n not in live):
            kind = (scene_by_no(sf, n).get("visual") or {}).get("kind") or models.SF_ASSET_CARD
            if kind == models.SF_ASSET_CARD:
                (cards if off else make).append(n)
            else:
                (make if _wants_ai(kind, fill) else upload).append(n)
        redrawable = {models.SF_ASSET_CARD} if off else {models.SF_ASSET_CARD, models.SF_ASSET_GEN_IMAGE}
        maybe = [n for n in edited if n in live and n not in make and live[n].kind in redrawable]
        inside = [n for n in wanted_afters(sf) if n not in make]
    make = sorted(set(make))
    what = "인형 장면" if doll else "그림"
    lines = []
    if make and len(make) == len(every):
        lines.append(f"인형 장면 {len(make)}개를 만들기 시작해요." if doll else f"장면 {len(make)}개의 그림을 만들기 시작해요.")
    elif make:
        lines.append(f"{_scenes_text(make)}의 {what}을 새로 만들어요.")
    if maybe:
        lines.append(f"{_scenes_text(maybe)}의 그림은 고친 문장과 안 맞을 때만 새로 만들어요.")
    if inside:
        lines.append(f"{_scenes_text(inside)}의 속 그림을 만들어요.")
    if cards:
        lines.append(f"{_scenes_text(cards)}의 글자 카드를 만들어요.")
    if upload:
        lines.append(f"{_scenes_text(upload)}에는 다음 단계에서 그림이나 영상 조각을 직접 올려 주세요.")
    if not lines:
        lines.append("새로 만들 그림이 없어요. 지금 그림을 그대로 써요.")
    elif set(every) - {*make, *maybe, *inside, *cards, *upload}:
        lines.append("나머지 장면은 그대로예요.")
    return " ".join([*lines, *_old_voice_line(sf)])


def _old_voice_line(sf: models.Shortform) -> list[str]:
    from app.shortform import depends, narration  # 순환 피하기

    # 목소리가 문장을 따라 다시 만들 것인지는 depends 표가 정한다. 고친 대본의 목소리를 이미 받았거나 받는 중이면 그것을 쓴다
    old = ("목소리" in depends.preview(sf)["text"]["remake"] and changed_since_voice(sf)
           and narration.reuse_state(object_session(sf), sf) in ("", narration.R_UPLOADED))
    return ["지금 목소리는 고치기 전 문장을 읽은 것이에요."] if old else []


def approve_line_own(sf: models.Shortform) -> str:
    """"내가 올리기"를 골랐을 때의 승인 버튼 위 한 줄(이슈 #216). 만들던 것은 버리므로(api.approve_script) 그 장면도 비어 있다고 센다."""
    from app.shortform import refit, undo  # 순환 피하기

    live, every = live_assets(sf), scene_numbers(sf)
    edited = [n for n in every if refit.stale(scene_by_no(sf, n))]
    if undo.unchanged(sf) and not edited:
        return UNCHANGED_LINE
    empty = [n for n in every if n not in live or (live[n].status in (models.SF_ASSET_QUEUED, models.SF_ASSET_WORKING)
                                                   and not (live[n].kind == models.SF_ASSET_CARD and live[n].prompt.strip()))]
    lines = ["AI가 만들기 시작하지 않아요."]
    if len(empty) == len(every):
        lines.append("다음 화면에서 장면마다 영상이나 그림을 올려요.")
    elif empty:
        lines.append(f"{_scenes_text(empty)}에 넣을 영상이나 그림을 다음 화면에서 올려요. 나머지 장면은 그대로예요.")
    else:
        lines.append("지금 있는 그림과 영상을 그대로 써요.")
    if left := [n for n in edited if n in live and n not in empty and live[n].kind not in models.SF_ASSET_USER_KINDS]:
        lines.append(f"{_scenes_text(left)}의 그림은 문장을 고치기 전 것 그대로예요.")
    return " ".join([*lines, *_old_voice_line(sf)])


ASSET_HERO = "hero"  # 그림의 asset_meta: 그릴 때 넣은 주인공 물건의 모습(이슈 #142)


def reference_image(sf: models.Shortform, scene_no: int, hero: str = "") -> str:
    """화풍을 맞출 기준 그림(절대 경로): 이 편에서 이미 만든 AI 그림 가운데 가장 앞 장면 것(그 장면 자신은 빼고). 없으면 빈 값.
    hero를 주면 그 모습의 주인공 물건을 그린 그림만 본다(다시 쓰기 전 대본에서 이어 쓴 그림은 물건이 다를 수 있다). 넓은 장면은
    물건이 작아 본으로 못 쓰니 뺀다."""
    for n, asset in sorted(live_assets(sf).items()):
        if hero and scene_shot(sf, n)[0] in writer.SHOT_WIDE:
            continue
        if (n != scene_no and asset.kind == models.SF_ASSET_GEN_IMAGE and asset.status == models.SF_ASSET_DONE
                and asset.path and (not hero or asset_meta(sf, asset.id).get(ASSET_HERO) == hero)):
            path = Path(get_settings().upload_dir) / asset.path
            if path.is_file():
                return str(path)
    return ""


def scene_shot(sf: models.Shortform, scene_no: int) -> tuple[str, str]:
    """장면의 샷 계획(shot, setting)(이슈 #105). 장면이 없거나 예전 대본이면 빈 값."""
    for index, scene in enumerate(sf.scenes or [], start=1):
        if int(scene.get("n") or index) == scene_no:
            visual = scene.get("visual") or {}
            return str(visual.get("shot") or ""), str(visual.get("setting") or "")
    return "", ""


# [AI 그림 전체 다시 그리기](이슈 #110)가 남기는 표시: 다음 그림 걸음이 그리기 전에 샷 계획만 대본 모델로 먼저 채운다(예전 편)
SHOT_FILL_KEY = "shot_fill"


def without_shot_fill(sf: models.Shortform) -> None:
    if (sf.options or {}).get(SHOT_FILL_KEY):
        sf.options = {k: v for k, v in (sf.options or {}).items() if k != SHOT_FILL_KEY}


def _next_queued_asset(sf: models.Shortform) -> models.ShortformAsset | None:
    queued = [a for a in sf.assets if a.status == models.SF_ASSET_QUEUED]
    return min(queued, key=lambda a: a.id) if queued else None


def _next_queued_front(sf: models.Shortform) -> models.ShortformAsset | None:
    """앞 그림(뒤 그림 말고) 대기 줄."""
    return next((a for a in sf.assets if a.status == models.SF_ASSET_QUEUED and a.kind != models.SF_ASSET_GEN_AFTER), None)


# ---------- 상태 ----------

def fall_back(sf: models.Shortform, running: str) -> None:
    """실패: 바로 앞의 사람 단계로. 그 단계의 승인이 모자라면 더 앞의 사람 단계로."""
    for target in (states.FAIL_BACK.get(running, models.SF_TOPIC_WAIT), models.SF_SCRIPT_REVIEW, models.SF_TOPIC_WAIT):
        if states.can_move(sf.status, target) and not states.gate_reason(sf, target):
            states.move(sf, target)
            return
    sf.status = models.SF_TOPIC_WAIT  # 여기까지 오지 않는다(topic_wait은 언제나 갈 수 있다)


def _queued_since():
    """워커 줄의 차례를 재는 시각(queued_at이 빈 줄은 만든 시각)."""
    return func.coalesce(models.Shortform.queued_at, models.Shortform.created_at)


def queue_ahead(session: Session, sf: models.Shortform) -> int | None:
    """줄에서 sf 앞에 있는 편 수(지금 하는 중인 편 포함). 줄에 서 있지 않으면(대기 상태가 아니거나 움직임을 만드는 중) None."""
    from app.shortform import motion

    if sf.status not in states.QUEUED:  # 목록에서 편마다 부르므로 줄에 없는 편은 읽지 않는다
        return None
    mine = select(_queued_since()).where(models.Shortform.id == sf.id, models.Shortform.status.in_(states.QUEUED),
                                         ~motion.waiting())
    since = session.scalar(mine)
    if since is None:
        return None
    earlier = or_(_queued_since() < since, and_(_queued_since() == since, models.Shortform.id < sf.id))
    queued = _line_of(sf.status)
    return session.scalar(select(func.count()).select_from(models.Shortform).where(or_(
        models.Shortform.status.in_([states.QUEUED_TO_WORKING[status] for status in queued]),
        and_(models.Shortform.status.in_(queued), ~motion.waiting(), earlier),
    )))


HERE_QUEUED = (models.SF_VOICE_QUEUED, models.SF_RENDER_QUEUED)  # AI를 기다리지 않고 서버가 하는 걸음의 대기
ASK_QUEUED = tuple(status for status in states.QUEUED if status not in HERE_QUEUED)


def _line_of(status: str) -> list[str]:
    """이 대기 상태와 같은 줄에 서는 대기 상태들. 겹쳐 묻는 동안은 AI를 부르는 걸음과 서버가 하는 걸음의 줄이 따로다(이슈 #193)."""
    if get_settings().shortform_asks == 1:
        return list(states.QUEUED)
    return list(HERE_QUEUED if status in HERE_QUEUED else ASK_QUEUED)


def claim_next(only=states.QUEUED) -> tuple[int, str] | None:
    """가장 먼저 줄 선(queued_at) 대기 숏폼을 '하는 중'으로 바꾸고 (id, 새 상태)를 돌려준다. 없으면 None. only는 집을 대기 상태들.

    승인이 모자란 채 대기에 있으면(손으로 DB를 고친 경우 등) 하지 않고 사람 단계로 돌려놓는다."""
    from app.shortform import motion

    while True:
        with SessionLocal() as session:
            sf = session.scalars(
                select(models.Shortform)
                .where(models.Shortform.status.in_(list(only)), ~motion.waiting())  # 움직임을 만드는 편은 아직(#128)
                .order_by(_queued_since(), models.Shortform.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if sf is None:
                return None
            running = states.QUEUED_TO_WORKING[sf.status]
            reason = states.gate_reason(sf, running)
            if reason:
                logger.warning("shortform queued without approval, sent back", extra=_log(sf.id, "shortform"))
                sf.error = reason
                fall_back(sf, running)
                session.commit()
                continue
            states.move(sf, running)
            session.commit()
            return sf.id, running


def recover(session: Session) -> None:
    """워커가 하다가 죽은 것을 대기로 되돌린다(app/worker.py recover_interrupted가 부른다)."""
    global _last_orphans
    for working, queued in states.WORKING_TO_QUEUED.items():
        result = session.execute(update(models.Shortform).where(models.Shortform.status == working).values(status=queued))
        if result.rowcount:
            logger.info("requeued %d interrupted shortform(s) %s", result.rowcount, working)
    result = session.execute(update(models.ShortformAsset).where(models.ShortformAsset.status == models.SF_ASSET_WORKING)
                             .values(status=models.SF_ASSET_QUEUED))
    if result.rowcount:
        logger.info("requeued %d interrupted shortform asset(s)", result.rowcount)
    session.commit()
    removed = sweep_render_leftovers()
    if time.monotonic() - _last_orphans >= ORPHAN_EVERY:
        _last_orphans = time.monotonic()
        removed += sweep_orphans(session)
    if removed:
        logger.info("removed %d leftover shortform render file(s)", removed)


# ---------- 걸음 ----------

class Step:
    memory = 0  # 이 걸음이 가장 많이 쓰는 메모리(MB). 0이면 따로 자리를 맡지 않는다(app/shortform/side.py)
    name = ""
    what = ""  # 실패 문구 "<what>하지 못했어요"

    def prepare(self, session: Session, sf: models.Shortform):
        raise NotImplementedError

    def call(self, data):
        raise NotImplementedError

    def save(self, session: Session, sf: models.Shortform, data, result) -> None:
        raise NotImplementedError

    def fail(self, session: Session, sf: models.Shortform, data, failure: Exception, message: str) -> None:
        sf.error = f"{self.what} 못 했어요. {message}"
        fall_back(sf, sf.status)

    def requeue(self, session: Session, sf: models.Shortform, data, failure: Exception) -> None:
        """로그인·한도 오류: 이 편 탓이 아니므로 대기로 되돌린다."""
        states.move(sf, states.WORKING_TO_QUEUED[sf.status])
        sf.error = str(failure)

    def done(self, sf: models.Shortform, new: str) -> None:
        states.move(sf, new)
        sf.error = ""

    def paid(self, data, result):
        """call 결과 가운데 돈 든 것(providers.ImageResult·VoiceResult). 없으면 None. 워커가 바로 charge로 적는다."""
        return None

    def discard(self, data, result) -> None:
        """결과를 버릴 때(그사이 되돌림·그만둠·지움) 걸음이 만든 파일을 지운다."""


class TopicStep(Step):
    name, what = "topic", "주제 후보를 만들지"

    def prepare(self, session, sf):
        avoid = [str(c.get("title", "")) for c in (sf.candidates or []) if isinstance(c, dict)]
        # AI 후보는 관심 분야 목록 안에서(options["interests"], 없으면 처음 목록. 12-21 사용자 결정)
        return {"seed": sf.seed, "avoid": avoid, "interests": writer.interests_of(sf.options), "mood": mood.wanted(sf)}

    def call(self, data):
        if data["mood"] == mood.ABSURD:  # 병맛(#180)은 관심 분야가 아니라 지어낼 이야기의 소재
            return absurd.suggest_ideas(data["seed"], data["avoid"], limits.CANDIDATES)
        return writer.suggest_topics(data["seed"], data["avoid"], limits.CANDIDATES, data["interests"])

    def save(self, session, sf, data, result):
        sf.candidates = list(result)[: limits.CANDIDATES]
        self.done(sf, models.SF_TOPIC_WAIT)


class ResearchStep(Step):
    name, what = "research", "조사를"

    def prepare(self, session, sf):
        return {"topic": sf.topic, "title": sf.title, "angle": sf.angle, "wish": stories.wish_of(sf.options)}

    def call(self, data):
        return writer.research(data["topic"], data["title"], data["angle"], data["wish"])

    def save(self, session, sf, data, result):
        from app.shortform import rewrite

        if rewrite.marker(sf):
            rewrite.keep_research(sf, result)  # 새 대본이 다 될 때까지 지금 대본의 사실은 그대로(#145)
        else:
            sf.research = result
        self.done(sf, models.SF_SCRIPT_QUEUED)

    def fail(self, session, sf, data, failure, message):
        if not _keep_old_script(session, sf, message):
            super().fail(session, sf, data, failure, message)


def tidy_scenes(raw: list, scenes_max: int = limits.SCENES_MAX) -> list[dict]:
    """대본 단계 답을 장면 꼴로(번호 다시 매김, 그림 종류 확인, 상한). 넘침 나누기·합치기·다시 묻기는
    writer.write_script(fit_scenes, 클립 #61 방식)가 먼저 해서 여기서 넘치는 일은 없어야 한다."""
    if not raw:
        raise AIError("대본에 장면이 없어요.")
    if len(raw) > scenes_max:
        raise AIError(f"장면이 {len(raw)}개로 너무 많아요(최대 {scenes_max}개).")
    scenes = []
    for n, scene in enumerate(raw, start=1):
        visual = dict(scene.get("visual") or {})
        if visual.get("kind") not in models.SF_ASSET_KINDS:
            visual["kind"] = models.SF_ASSET_CARD
        scenes.append({**scene, "n": n, "visual": visual})
    return scenes


def _keep_old_script(session, sf, message: str) -> bool:
    """[대본만 다시 쓰기](#142)의 걸음이 실패함: 예전 대본·그림·목소리·영상을 그대로 두고 시작한 단계로. 처음 쓰는 대본이면 False."""
    from app.shortform import rewrite

    if not rewrite.marker(sf):
        return False
    rewrite.stop(session, sf, f"대본을 다시 쓰지 못해 예전 것을 그대로 뒀어요. {message}")
    return True


class ScriptStep(Step):
    """대본 한 걸음. 담백하게는 찾아 둔 사실로 써서 사실 확인으로, 병맛(#180)은 이야기를 지어 바로 대본 확인으로. 사람이 붙여 넣은
    대본(#211)은 쓰지 않고 그림 지시 같은 것만 채운다(data가 paste_fill.FillJob): 못 하면 로그인·한도 오류여도 까닭과 함께 대본 확인으로."""

    name, what = "script", "대본을 쓰지"

    def prepare(self, session, sf):
        from app.shortform import paste, rewrite

        if paste.filling(sf):
            return paste.job(sf)
        if mood.wanted(sf) == mood.ABSURD:
            return {"mood": mood.ABSURD, "topic": sf.topic, "title": sf.title, "options": rewrite.writer_options(sf),
                    "image_on": not providers.image_off_reason(), "before": (sf.options or {}).get(mood.CONTINUE_KEY)}
        # 대본 모델에는 사실 목록만 준다(웹 근거 구절·주소는 writer.fact_lines가 빼고 넘긴다)
        return {"topic": sf.topic, "title": sf.title, "angle": sf.angle, "research": rewrite.research_of(sf),
                "options": rewrite.writer_options(sf), "image_on": not providers.image_off_reason(), "owner": sf.owner_id,
                "target_seconds": min(sf.target_seconds or limits.TARGET_SECONDS, limits.TARGET_SECONDS)}

    def call(self, data):
        if isinstance(data, paste_fill.FillJob):
            return paste_fill.run(data)
        if data.get("mood") == mood.ABSURD:
            raw, story = absurd.write_story(data["topic"], data["title"], data["options"], data["image_on"], data["before"])
            return {"scenes": tidy_scenes(raw, mood.SCENES[1]), "look": mood.recommend_look(), "story": story}
        raw, story = writer.write_story(data["topic"], data["title"], data["research"], limits.SCENES_TARGET, limits.SCENES_MAX,
                                        options=data["options"], image_on=data["image_on"], angle=data["angle"],
                                        target_seconds=min(data["target_seconds"], int(limits.TOTAL_MAX)), owner=data["owner"])
        return {"scenes": tidy_scenes(raw), "look": raw.look, "story": story}

    def save(self, session, sf, data, result):
        from app.shortform import paste, rewrite

        if isinstance(data, paste_fill.FillJob) or paste.filling(sf):
            if paste.current(sf, data):  # 아니면 그만두고 다시 시작한 뒤에 온 예전 일의 답이다: 사람이 쓴 글을 덮지 않게 버린다
                paste.save(sf, result)
            return
        if data.get("mood") == mood.ABSURD:
            research = {mood.KEY: mood.ABSURD, "story": result["story"]}  # 사실·출처가 없다
            if rewrite.marker(sf):
                rewrite.keep_draft(sf, **result)
                rewrite.finish(session, sf, result["scenes"], research)
                return
            sf.scenes, sf.research = result["scenes"], research
            look.suggest(sf, result["look"])
            self.done(sf, models.SF_SCRIPT_REVIEW)
            return
        if rewrite.marker(sf):
            rewrite.keep_draft(sf, **result)  # 사실 확인까지 끝나야 예전 대본과 바꾼다(CheckStep)
        else:
            sf.scenes, sf.research = result["scenes"], {**(sf.research or {}), "story": result["story"]}
            look.suggest(sf, result["look"])
        self.done(sf, models.SF_CHECK_QUEUED)

    def fail(self, session, sf, data, failure, message):
        if not self._halt(session, sf, data, message) and not _keep_old_script(session, sf, message):
            super().fail(session, sf, data, failure, message)

    def requeue(self, session, sf, data, failure):
        if not self._halt(session, sf, data, str(failure)):
            super().requeue(session, sf, data, failure)

    def _halt(self, session, sf, data, message: str) -> bool:
        """붙여 넣은 대본을 채우던 일이면 멈추고 True. 그만두고 다시 시작한 뒤에 온 예전 일의 실패는 버린다."""
        from app.shortform import paste

        if not isinstance(data, paste_fill.FillJob) and not paste.filling(sf):
            return False
        if data is None or paste.current(sf, data):
            paste.halt(session, sf, message)
        return True


class CheckStep(Step):
    """검증 한 걸음(설계 6-1): 출처 주소 열어 보기(sources) → 다른 모델 판정(writer.check) → 코드 대조·색(factcheck.apply)."""

    name, what = "check", "검증을"

    def prepare(self, session, sf):
        from app.shortform import rewrite

        scenes, research = rewrite.draft(sf)
        if not scenes:
            raise StepRefused("확인할 대본이 없어요.")
        return {"research": research, "scenes": scenes, "topic": sf.topic, "title": sf.title,
                "fixed": writer.fixed_phrases(sf.options)}

    def call(self, data):
        opened = sources.open_sources(data["research"], sources.fetcher_for(data["research"]))
        verdicts = writer.check(opened, data["scenes"])
        return factcheck.apply(opened, data["scenes"], verdicts, data["topic"], data["title"],
                               keep_confirmed=False, fixed=data["fixed"])

    def save(self, session, sf, data, result):
        from app.shortform import rewrite

        research, scenes = result  # 장면에는 코드가 이어 준 사실 번호가 더해질 수 있다
        if rewrite.marker(sf):
            rewrite.finish(session, sf, scenes, research)
            return
        sf.research, sf.scenes = research, scenes
        self.done(sf, models.SF_SCRIPT_REVIEW)

    def fail(self, session, sf, data, failure, message):
        if not _keep_old_script(session, sf, message):
            super().fail(session, sf, data, failure, message)


def _locked_spend_reason(session: Session, usd: float) -> str:
    """월 상한 확인을 API의 확인과 줄 세워서(budget.lock, 부르는 쪽 커밋에 풀림) 본다. 잠금을 오래 못 잡으면 그 까닭."""
    try:
        budget.lock(session)
    except budget.LockBusy as exc:
        return str(exc)
    return budget.spend_reason(session, usd)


@dataclass
class AssetJob:
    asset_id: int
    scene_no: int
    prompt: str
    refused: str  # 비어 있지 않으면 부르지 않는다(제공자 꺼짐·월 상한)
    owner_id: int | None = None
    style: str = ""  # 한 편 공통 화풍(비면 제공자 기본 화풍)
    reference: str = ""  # 색감을 맞출 기준 그림(절대 경로, 없으면 빈 값)
    shot: str = ""  # 장면별 샷 계획(이슈 #105, 예전 대본은 빈 값)
    setting: str = ""
    # 예전 편 샷 계획 채우기(이슈 #110): 장면 사본(채울 때만), 주제·제목, 채운 결과(call이 채운다, 실패하면 None)
    plan_scenes: list | None = None
    topic: str = ""
    title: str = ""
    planned: list | None = None
    plan_tried: bool = False
    shortform_id: int = 0
    look: str = ""  # 그림 느낌(이슈 #140, app/shortform/look.py)
    reveal: str = ""  # 속이 드러나는 장면에서 드러날 것. front가 비면 앞 그림(닫힌 겉모습)을, 있으면 뒤 그림을 그린다
    front: str = ""  # 뒤 그림이면 고칠 앞 그림(절대 경로)
    after_on: bool = False  # 뒤 그림을 만들 수 있는 제공자인가
    hero: str = ""  # 이 장면에 나오는 주인공 물건의 모습(이슈 #142)
    same_object: bool = False  # reference가 그 물건을 그린 그림인가(아니면 색감만 맞춘다)
    card: bool = False  # 글자 카드의 배경 그림(이슈 #114): 지시문은 장면에서, 끝나면 카드를 그 위에 다시 그린다


def draw_job(sf: models.Shortform, asset: models.ShortformAsset, refused: str = "") -> AssetJob:
    """앞 그림·카드 배경 한 장을 그릴 때 넘기는 것(지시문·화풍·기준 그림·샷·느낌). 처음 그릴 때와 검수 뒤 고쳐 그릴 때 같다."""
    style, picture_look = look.custom_style(sf), look.for_drawing(sf)
    shot, setting = scene_shot(sf, asset.scene_no)
    card = asset.kind == models.SF_ASSET_CARD
    scene = scene_by_no(sf, asset.scene_no)
    after_on = not card and providers.after_on()
    hero = writer.hero_of(scene.get("visual"))
    same_object = reference_image(sf, asset.scene_no, hero) if hero else ""
    reference = same_object or reference_image(sf, asset.scene_no)
    return AssetJob(asset.id, asset.scene_no, image_prompt(scene, picture_look, style), refused, sf.owner_id, style, reference,
                    shot, setting, topic=sf.topic, title=sf.title, shortform_id=sf.id, card=card, look=picture_look,
                    reveal=writer.reveal_of(scene) if after_on else "", after_on=after_on, hero=hero, same_object=bool(same_object))


class AssetsStep(Step):
    """그림 한 장. 남은 대기 그림이 있으면 assets_queued로 돌아가 다음 차례에 또 한 장."""

    name, what = "assets", "그림을 만들지"

    def prepare(self, session, sf):
        # options를 통째로 다시 쓸 수 있어(without_shot_fill) 잠그고 새로 읽는다: 그사이 바꾼 목소리(#122)를 옛 값으로 되돌리지 않게.
        # 잠그는 차례는 API와 같다(숏폼 → 예산)
        session.refresh(sf, with_for_update=True)
        if sf.script_approved_at is None:  # 상태 규칙이 먼저 막지만 돈이 드는 걸음이라 한 번 더
            raise StepRefused("대본·사실 승인 전에는 그림을 만들지 않아요.")
        from app.shortform import doll, picture_review, refit  # 순환 피하기

        words = refit.prepare(sf)  # 문장을 고친 장면은 그리기 전에 그림 지시부터 맞춘다(이슈 #170, 인형 편은 #293)
        if words is not None:
            session.commit()
            return words
        if look.is_doll(sf):  # 그림 대신 장면 설명을 쓰고 노트북 프로그램이 그린다(이슈 #179). 다 될 때까지 이 걸음은 기다린다(motion.waiting)
            doll.plan(session, sf)
            session.commit()
            return None
        check = picture_review.prepare(session, sf)  # 방금 그린 그림을 먼저 본다(이슈 #147)
        if check is not None:
            session.commit()
            return check
        # 대기 줄이 하나도 없으면 승인 ② 뒤 첫 걸음이다: 0원 제공자면 그림이 없는 장면을 AI 그림으로 채운다.
        # [다시 그리기]·[AI 그림 모두 만들기]는 줄을 넣고 오므로 채우지 않는다(사용자가 뺀 장면을 다시 채우지 않게)
        plan_assets(session, sf, fill=_next_queued_asset(sf) is None and providers.auto_fill())
        plan_afters(session, sf)
        asset = _next_queued_asset(sf)
        if asset is None:
            session.commit()
            return None
        asset.status = models.SF_ASSET_WORKING
        refused = providers.image_off_reason() or _locked_spend_reason(session, providers.image_estimate_usd())
        picture_look = look.for_drawing(sf)
        if asset.kind == models.SF_ASSET_GEN_AFTER:  # plan_afters가 맞는 것만 남겼다
            front = Path(get_settings().upload_dir) / after_front(sf, asset.scene_no).path
            session.commit()
            return AssetJob(asset.id, asset.scene_no, asset.prompt, refused, sf.owner_id, shortform_id=sf.id,
                            look=picture_look, reveal=asset.prompt, front=str(front))
        look.start_drawing(sf, picture_look)
        plan_scenes = None
        if (sf.options or {}).get(SHOT_FILL_KEY):
            if writer.needs_shot_plan(sf.scenes):
                plan_scenes = copy.deepcopy(list(sf.scenes or []))
            else:
                without_shot_fill(sf)  # 이미 샷 계획이 있다(채울 것 없음)
        made = draw_job(sf, asset, refused)
        made.plan_scenes = plan_scenes
        if not made.card:  # 카드 줄의 prompt는 카드 문구
            asset.prompt = made.prompt
        session.commit()
        return made

    def _plan_shots(self, data: AssetJob) -> None:
        """예전 편이면 그리기 전에 샷 계획만 채운다(이슈 #110). 실패하면 샷 없이 그대로 그린다(대본 글은 바꾸지 않는다)."""
        data.plan_tried = True
        try:
            data.planned = writer.plan_scene_shots(data.topic, data.title, data.plan_scenes)
        except Exception:
            logger.warning("shortform shot plan failed, drawing without shots", exc_info=True,
                           extra=_log(data.shortform_id, "shortform_shot_plan"))
            data.planned = None
            return
        for index, scene in enumerate(data.planned, start=1):
            if int(scene.get("n") or index) == data.scene_no:
                visual = scene.get("visual") or {}
                data.shot, data.setting = str(visual.get("shot") or ""), str(visual.get("setting") or "")
                data.prompt = image_prompt(scene, data.look, data.style)
                data.reveal = writer.reveal_of(scene) if data.after_on else ""

    def call(self, data: AssetJob | None):
        from app.shortform import refit

        if data is None:
            return None
        if isinstance(data, refit.RefitJob):
            return refit.run(data)
        if not isinstance(data, AssetJob):  # 그림 검수(이슈 #147)
            from app.shortform import picture_review

            return picture_review.run(data, self._draw)
        if data.refused:
            raise StepRefused(data.refused)
        if data.front:
            return after.make(Path(data.front), data.reveal, data.look, _log(data.shortform_id, "shortform_after"))
        if data.plan_scenes is not None:
            self._plan_shots(data)
        return self._draw(data)

    @staticmethod
    def _draw(data: AssetJob, fix: str = "") -> providers.ImageResult:
        """fix: 검수에서 걸린 점을 고치라는 말(영어, 이슈 #147)."""
        extra = {}  # 화풍·기준 그림이 있을 때만 넘긴다(make_image(prompt) 한 인자로 부르던 곳과 같은 꼴을 지킨다)
        if data.style:
            extra["style"] = data.style
        if data.reference:
            extra["reference"] = Path(data.reference)
            if data.same_object:
                extra["same_object"] = True
        if data.shot:
            extra["shot"] = data.shot
        if data.setting:
            extra["setting"] = data.setting
        if data.look == picture.RENDER3D:
            extra["look"] = data.look
        if data.reveal:
            extra["before"] = True
        return providers.make_image(f"{data.prompt}\nCorrections to the previous attempt, follow them strictly: {fix}" if fix else data.prompt,
                                    **extra)

    def paid(self, data, result):
        from app.shortform import refit

        if isinstance(data, refit.RefitJob):  # 구독으로 묻는 글 작업이라 따로 적을 값이 없다
            return None
        if data is not None and not isinstance(data, AssetJob):
            return result.redraw
        return result.spent if isinstance(result, after.AfterResult) else result

    def _after(self, sf: models.Shortform) -> None:
        from app.shortform import picture_review

        more = _next_queued_asset(sf) or picture_review.pending(sf)
        self.done(sf, models.SF_ASSETS_QUEUED if more else models.SF_VOICE_WAIT)

    def _save_refit(self, session: Session, sf: models.Shortform, data, plans: dict | None) -> None:
        """맞춘 그림 지시를 남긴다(plans가 None이면 못 맞췄다). 그리기(또는 그림·목소리 고르기)는 다음 걸음."""
        from app.shortform import doll, refit

        if look.is_doll(sf):  # 이어서 바로 장면을 연다: 무엇을 새로 쓸지 정하는 '고친 문장' 표시를 doll.plan이 지운다
            refit.save_doll(sf, data, plans)
            doll.plan(session, sf)
            self._after(sf)
            return
        refit.save(session, sf, data, plans)
        self.done(sf, models.SF_ASSETS_QUEUED)

    @staticmethod
    def _keep_shot_plan(sf: models.Shortform, data: AssetJob | None) -> None:
        """채운 샷 계획을 장면에 남긴다(그림이 실패해도: 다음 장면들이 쓰게). 묻는 사이 대본 글이 바뀌었으면 버린다.
        표시는 한 번 해 봤으면 지운다(실패해도 다시 묻지 않고 샷 없이 그린다)."""
        if data is None or not data.plan_tried:
            return
        without_shot_fill(sf)
        if not data.planned or script_key(sf.scenes) != script_key(data.plan_scenes) \
                or len(sf.scenes or []) != len(data.plan_scenes or []):
            return
        planned = {int(s.get("n") or i): s.get("visual") or {} for i, s in enumerate(data.planned, start=1)}
        scenes = []
        for index, scene in enumerate(sf.scenes or [], start=1):
            new = planned.get(int(scene.get("n") or index))
            if new is not None:  # 이슈 #114부터 글자 카드 장면도 샷 계획을 받는다(배경 그림)
                visual = {k: v for k, v in (scene.get("visual") or {}).items() if k not in ("shot_auto", "reveal")}
                visual.update({k: new[k] for k in ("shot", "setting", "prompt", "shot_auto", "reveal") if k in new})
                scene = {**scene, "visual": visual}
            scenes.append(scene)
        sf.scenes = scenes
        by_no = {int(s.get("n") or i): s for i, s in enumerate(scenes, start=1)}
        for asset in sf.assets:  # 아직 그리지 않은 AI 그림 줄의 지시문도 새 계획으로
            if (asset.kind == models.SF_ASSET_GEN_IMAGE and asset.scene_no in by_no
                    and (asset.status in (models.SF_ASSET_QUEUED, models.SF_ASSET_WORKING) or asset.id == data.asset_id)):
                asset.prompt = image_prompt(by_no[asset.scene_no], data.look, data.style)

    def save(self, session, sf, data: AssetJob | None, result: providers.ImageResult | after.AfterResult | None):
        from app.shortform import picture_review, refit

        if isinstance(data, refit.RefitJob):
            self._save_refit(session, sf, data, result)
            return
        if data is not None and not isinstance(data, AssetJob):  # 그림 검수(이슈 #147)
            picture_review.save(session, sf, data, result)
            self._after(sf)
            return
        self._keep_shot_plan(sf, data)
        if data is not None:
            asset = session.get(models.ShortformAsset, data.asset_id)
            if isinstance(result, after.AfterResult):
                if asset is not None and asset.status == models.SF_ASSET_WORKING:
                    self._save_after(session, sf, asset, result)
            elif asset is not None and asset.status == models.SF_ASSET_WORKING and asset.kind == models.SF_ASSET_CARD:
                self._save_card(session, sf, asset, result)
                look.drew(sf, card_background(sf, asset), data.look, bool(data.style))
                picture_review.mark(sf, asset)
            elif asset is not None and asset.status == models.SF_ASSET_WORKING:
                folder = shortform_dir(sf.id)
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"scene-{asset.scene_no}-{asset.id}.{result.ext}"
                path.write_bytes(result.data)
                files_after_commit(session, fresh=[_relative(path)])
                asset.path = _relative(path)
                asset.status = models.SF_ASSET_DONE
                asset.error = ""
                asset.provider, asset.model, asset.cost_usd = result.provider, result.model, result.cost_usd
                asset.ai_generated = True
                look.drew(sf, asset.path, data.look, bool(data.style))
                if data.hero:
                    put_asset_meta(sf, asset.id, **{ASSET_HERO: data.hero})
                if data.reveal:  # 닫힌 겉모습으로 그렸다: 다음 차례에 뒤 그림을 만든다
                    put_asset_meta(sf, asset.id, **{AFTER_REVEAL: data.reveal})
                    plan_afters(session, sf)
                picture_review.mark(sf, asset)
            # 쓴 돈(ai_usage·cost_usd)은 호출이 끝나자마자 워커가 charge로 적었다(사람이 그사이 바꿨어도)
        self._after(sf)

    @staticmethod
    def _save_after(session, sf: models.Shortform, asset: models.ShortformAsset, result: after.AfterResult) -> None:
        """뒤 그림(이슈 #140): 자리가 맞으면 저장, 아니면 까닭을 남기고 뒤 그림 없이 간다(장면은 앞 그림만으로 준비된 것)."""
        if result.spent is not None:
            asset.provider, asset.model, asset.cost_usd = result.spent.provider, result.spent.model, result.spent.cost_usd
        if not result.fit.ok:
            waiting = [a for a in live_afters(sf).values() if a.status == models.SF_ASSET_QUEUED] if result.blocked else []
            for row in [asset, *waiting]:  # 로그인·한도면 남은 뒤 그림도 부르지 않는다
                if not put_back_after(sf, row, result.fit.reason):
                    row.status, row.error = models.SF_ASSET_FAILED, result.fit.reason
            return
        path = shortform_dir(sf.id) / f"scene-{asset.scene_no}-{asset.id}-after.png"
        path.write_bytes(result.fit.data)
        # 새것이 됐다: [속 그림 다시]를 눌러 옆에 둔 예전 것은 이제 버린다
        files_after_commit(session, stale=kept.unused(sf, _drop_file(sf, _set_aside(sf, asset))), fresh=[_relative(path)])
        asset.path, asset.status, asset.error = _relative(path), models.SF_ASSET_DONE, ""
        width, height = result.fit.size
        meta = {k: v for k, v in asset_meta(sf, asset.id).items() if k != AFTER_INSTEAD}
        set_asset_meta(sf, asset.id, {**meta, "width": width, "height": height, "fit": result.fit.measured})

    @staticmethod
    def _save_card(session, sf: models.Shortform, asset: models.ShortformAsset, result: providers.ImageResult, tag: str = "") -> None:
        """글자 카드의 배경 그림(이슈 #114): 그림을 두고 카드를 그 위에 다시 그린다(예전 카드 PNG는 커밋 뒤 지운다)."""
        from app.shortform import assets  # 순환 피하기

        folder = shortform_dir(sf.id)
        folder.mkdir(parents=True, exist_ok=True)
        background = folder / f"scene-{asset.scene_no}-{asset.id}-bg{tag}.{result.ext}"
        background.write_bytes(result.data)
        old = asset.path
        set_card_background(sf, asset.id, _relative(background))
        asset.provider, asset.model, asset.cost_usd = result.provider, result.model, result.cost_usd
        asset.ai_generated = True
        take_card_background(sf, asset.scene_no)  # 새 배경이 생겼으니 예전 것은 더 지키지 않는다
        assets.card_file(sf, asset)
        asset.status = models.SF_ASSET_DONE
        asset.error = ""
        files_after_commit(session, stale=kept.unused(sf, [old]) if old != asset.path else [],
                           fresh=[_relative(background)] + ([asset.path] if asset.path else []))

    def fail(self, session, sf, data: AssetJob | None, failure, message):
        from app.shortform import refit

        if isinstance(data, refit.RefitJob):  # 맞추다 뜻밖에 터짐: 예전 지시로 간다(인형 편은 버린다)
            self._save_refit(session, sf, data, None)
            return
        if data is not None and not isinstance(data, AssetJob):  # 검수가 뜻밖에 터짐: 처음 그림으로 간다
            from app.shortform import picture_review

            picture_review.save(session, sf, data, picture_review.CheckResult(picture_review.SKIPPED, failed=True))
            self._after(sf)
            return
        if data is None:  # 그림을 고르기 전에 막힘(승인 없음 등)
            super().fail(session, sf, data, failure, message)
            return
        self._keep_shot_plan(sf, data)
        asset = session.get(models.ShortformAsset, data.asset_id)
        if asset is not None and asset.status == models.SF_ASSET_WORKING and asset.kind == models.SF_ASSET_CARD:
            # 카드 배경을 못 그리면 검은 바탕 카드로(이슈 #114). 까닭은 남겨 화면이 알린다
            from app.shortform import assets  # 순환 피하기

            kept = take_card_background(sf, asset.scene_no)  # 다시 그리다 실패하면 예전 그림 카드를 지킨다(이슈 #116)
            if kept and not card_background(sf, asset):
                set_card_background(sf, asset.id, kept)
                asset.ai_generated = True
            if not asset.path:
                assets.card_file(sf, asset)
            asset.provider = asset.provider or "sseobom"
            asset.status = models.SF_ASSET_DONE
            asset.error = message
        elif asset is not None and asset.status == models.SF_ASSET_WORKING and not put_back_after(sf, asset, message):
            asset.status = models.SF_ASSET_FAILED
            asset.error = message
        self._after(sf)

    def requeue(self, session, sf, data, failure):
        if data is not None and not isinstance(data, AssetJob):  # 그림 검수·그림 지시 맞추기
            super().requeue(session, sf, data, failure)
            return
        self._keep_shot_plan(sf, data)
        if data is not None:
            asset = session.get(models.ShortformAsset, data.asset_id)
            if asset is not None and asset.status == models.SF_ASSET_WORKING:
                asset.status = models.SF_ASSET_QUEUED
        super().requeue(session, sf, data, failure)


VOICE_AI = "ai"
VOICE_UPLOAD = "upload"
VOICE_NONE = "none"  # 목소리 없이(자막만, 장면 길이는 글자 수 기준)
VOICE_MODES = (VOICE_UPLOAD, VOICE_AI, VOICE_NONE)
VOICE_REMOVED_KEY = "muse_removed"  # options["voice"]: 사용자가 뺀(또는 못 쓴) 뮤즈 목소리의 요청 id. 저절로 다시 꽂지 않는다(#136)


def voice_mode(sf: models.Shortform) -> str:
    mode = ((sf.options or {}).get("voice") or {}).get("mode")
    return mode if mode in VOICE_MODES else VOICE_UPLOAD


def narration(sf: models.Shortform) -> str:
    return " ".join(str(scene.get("text") or "").replace("==", "").replace(" / ", " ") for scene in sf.scenes or [])


def voice_options(sf: models.Shortform) -> dict:
    """options["voice"] 사본: mode, 올린 원본 source(처리 대기)·name, 맞춘 결과 matched·approx·note·warning,
    warned(경고를 본 목소리 경로)·warned_script(그때 장면 글 해시, script_key). 대본을 고치면 해시가 달라져 다시 경고한다(#84).
    뮤즈 목소리면 muse_request_id와 script_key(그 목소리가 읽은 대본, #136)."""
    return dict((sf.options or {}).get("voice") or {})


def script_key(scenes: list[dict] | None) -> str:
    """장면마다 읽는 말의 짧은 해시: 강조(==)·끊는 표시(/)·띄어쓰기 수는 세지 않는다(#136, 읽는 말이 같으면 같은 대본).
    받은 목소리가 이 대본 것인지, 목소리 경고를 '이 목소리 + 이 대본'으로 기억하는 데 쓴다. 비교는 same_script로."""
    return _hash(" ".join(clip_scenes.plain_text(scene.get("text")).split()) for scene in scenes or [])


def _hash(texts) -> str:
    return hashlib.sha1("\n".join(texts).encode("utf-8")).hexdigest()[:16]


def same_script(stored: str | None, scenes: list[dict] | None) -> bool:
    """적어 둔 script_key가 지금 대본의 것인가. #136 전에 적은 값(표시까지 넣은 해시)도 알아본다."""
    return bool(stored) and stored in (script_key(scenes), _hash(str(scene.get("text") or "") for scene in scenes or []))


def voice_error(sf: models.Shortform) -> bool:
    """지금 error가 목소리 걸음의 경고·실패 문구인지(목소리를 바꾸면 지울 것). 영상 만들기 실패 등 다른 까닭은 False."""
    error = sf.error or ""
    if not error:
        return False
    warning = str(voice_options(sf).get("warning") or "")
    return error.startswith(VoiceStep.what) or (bool(warning) and error == warning)


VOICE_READ = "read"  # options["voice"]: 목소리를 받은(올린) 때의 장면 글 {장면 번호: 글}. 그 뒤 바뀐 장면을 알려 준다(#152)


def read_texts(scenes: list[dict] | None) -> dict[str, str]:
    """장면마다 읽는 말(강조·끊는 표시·띄어쓰기·문장 부호는 세지 않는다)."""
    return {str(scene.get("n") or index): factcheck.norm(clip_scenes.plain_text(str(scene.get("text") or "")))
            for index, scene in enumerate(scenes or [], start=1)}


def changed_since_voice(sf: models.Shortform) -> list[int]:
    """목소리를 받은 뒤 문장이 바뀐(새로 생긴) 장면 번호. 목소리가 없거나 AI 음성이거나 받은 때의 글을 모르면 빈 목록."""
    read = voice_options(sf).get(VOICE_READ)
    if not read or not (sf.voice_path or pending_voice(sf)) or voice_mode(sf) == VOICE_AI:
        return []
    return [int(n) for n, text in read_texts(sf.scenes).items() if read.get(n) != text]


def pending_voice(sf: models.Shortform) -> str:
    """올렸지만 아직 처리하지 않은 목소리 원본(업로드 폴더 기준). 없으면 빈 값."""
    return str(voice_options(sf).get("source") or "")


def _set_voice_options(sf: models.Shortform, values: dict) -> None:
    sf.options = {**(sf.options or {}), "voice": values}


@dataclass
class VoiceJob:
    mode: str
    text: str
    refused: str
    source: str = ""  # 처리할 올린 원본(업로드 폴더 기준). 비면 이미 처리한 voice_path를 다시 맞추기만
    output: str = ""  # 뽑은 소리를 둘 곳(업로드 폴더 기준)
    owner_id: int | None = None
    clips: dict = field(default_factory=dict)  # 장면 번호 → 영상 조각 길이(목소리 없이 만들 때 장면 길이)
    unpaced: pace.Source | None = None  # 보통 빠르기가 아닌, 이미 꽂은 목소리(맞춘 적 없음 #145, 예전에 느리게·빠르게 #153)
    texts: list = field(default_factory=list)  # 장면 대본(올린 목소리 빠르기 맞추기, 이슈 #147)
    speed: str = pace.SPEED
    steady: bool = False


def clip_lengths(sf: models.Shortform) -> dict[int, float]:
    """장면 번호 → 살아 있는 영상 조각의 길이(초). 그림·카드 장면은 없다."""
    return {n: float(asset.seconds) for n, asset in live_assets(sf).items()
            if asset.kind in models.SF_ASSET_VIDEO_KINDS and asset.seconds and asset.seconds > 0}


def unvoiced_seconds(scenes: list[dict] | None, clips: dict[int, float]) -> list[float]:
    """목소리 없이 만들 때 장면 길이: 영상 조각 장면은 조각 제 길이(60초 상한, 영상 만들기 render.timing과 같은 값),
    그림·카드 장면은 글을 읽는 시간(voice.paced_seconds) × SLOW(1.2, 이슈 #94: 전체 약 20% 느리게).
    이 값이 장면 데이터(seconds)에 저장되고 영상 만들기·화면 장면 초·60초 알림·뮤즈 목소리 요청서가 모두 이 값을 쓴다
    (PR #97 검토 1: 렌더에서만 곱하면 저장값과 영상 길이가 어긋났다). [영상 만들기]마다 글에서 다시 세므로 두 번 곱해지지 않는다."""
    paced = voice.paced_seconds(scenes)
    out = []
    for index, (scene, read) in enumerate(zip(scenes or [], paced), start=1):
        clip = clips.get(int(scene.get("n") or index), 0.0)
        out.append(min(clip, limits.TOTAL_MAX) if clip > 0 else round(read * SLOW, 2))
    return out


def unvoiced_note(seconds: list[float]) -> str:
    total = sum(seconds)
    if total <= limits.TOTAL_MAX:
        return ""
    return (f"목소리 없이 만들면 영상이 {total:.0f}초로 {limits.TOTAL_MAX:.0f}초보다 길어요. "
            "영상 조각을 짧게 잘라 올리거나 장면을 줄이면 좋아요.")


@dataclass
class VoiceFile:
    """올린 목소리를 처리한 결과(소리 파일과 인식 낱말). 시간 맞추기는 save에서 지금 장면으로 한다."""
    path: str
    seconds: float
    words: list | None
    note: str
    raw: dict | None = None  # 빠르기를 맞췄으면 받은 그대로의 소리 {path, seconds, words}(이슈 #147)
    pace: dict | None = None


class VoiceStep(Step):
    """목소리 한 번 + 자막 시간 맞추기. upload: 올린 원본이 있으면 소리 뽑기·인식(app/shortform/voice.py), 이미 처리했으면 맞추기만.
    ai: providers.make_voice(꺼져 있으면 까닭). none: 목소리 없이 장면 길이를 글자 수로. 끝나면 장면 길이(scenes[].seconds)를 적고
    render_queued. 녹음이 대본과 많이 다르면 한 번 voice_wait로 돌아가 경고한다(다시 누르면 그대로 만든다)."""
    memory = 420  # faster-whisper base(clip_whisper_model, 12-06 실측)

    name, what = "voice", "목소리를 준비하지"

    def prepare(self, session, sf):
        if sf.script_approved_at is None:
            raise StepRefused("대본·사실 승인 전에는 목소리를 만들지 않아요.")
        mode = voice_mode(sf)
        text = narration(sf)
        source = pending_voice(sf)
        owner = sf.owner_id
        if mode == VOICE_AI:
            refused = providers.tts_off_reason() or _locked_spend_reason(session, providers.tts_estimate_usd(text))
            session.commit()  # 잠금을 푼다
            return VoiceJob(mode, text, refused, owner_id=owner)
        if mode == VOICE_NONE:
            refused = "목소리 없이 만들려면 올린 목소리를 먼저 빼 주세요." if (sf.voice_path or source) else ""
            return VoiceJob(mode, text, refused, owner_id=owner, clips=clip_lengths(sf))
        if source:
            missing = not (Path(get_settings().upload_dir) / source).is_file()
            return VoiceJob(mode, text, "목소리 파일이 없어요. [목소리 빼기]를 누르고 뮤즈에게 다시 맡겨 주세요." if missing else "",
                            source, voice.output_for(source), owner_id=owner, texts=voice.texts(sf.scenes),
                            steady=bool(voice_options(sf).get("with_sound")))
        info = voice_options(sf).get(pace.INFO)
        tuned = info.get("speed") == pace.SPEED if info else bool(voice_options(sf).get(pace.RAW))
        return VoiceJob(mode, text, "" if sf.voice_path else "뮤즈에게 목소리를 맡기거나 [목소리 없이]를 골라 주세요.", owner_id=owner,
                        unpaced=None if tuned else pace.source_of(sf, pace.SPEED))

    def call(self, data: VoiceJob):
        if data.refused:
            raise StepRefused(data.refused)
        if data.mode == VOICE_AI:
            return providers.make_voice(data.text)
        if data.unpaced is not None:
            return self._pace_once(data.unpaced)
        if not data.source:
            return None  # 목소리 없음, 또는 이미 처리한 목소리(맞추기만)
        root = Path(get_settings().upload_dir)
        try:
            result = voice.process(root / data.source, root / data.output)
        except voice.VoiceError as exc:
            if voice.user_file_fault(exc):
                raise VoiceFileError(str(exc)) from exc
            raise AIError(str(exc)) from exc
        raw = {"path": data.output, "seconds": result.seconds, "words": result.words}
        try:
            path, made = pace.make(pace.Source(data.output, result.seconds, result.words, data.texts, data.speed, data.steady),
                                   {"stage": "shortform_voice"})
        except Exception as exc:  # 맞추지 못하면 올린 그대로 쓴다(목소리를 못 쓰게 되지는 않게)
            logger.warning(f"shortform voice pace skipped: {exc}", exc_info=not isinstance(exc, pace.PaceError),
                           extra={"stage": "shortform_voice"})
            return VoiceFile(data.output, result.seconds, result.words, result.note, pace={"failed": True})
        return VoiceFile(path, made.seconds, made.words, result.note, raw, made.info)

    @staticmethod
    def _pace_once(source: pace.Source) -> VoiceFile | None:
        """이미 꽂은 목소리가 보통 빠르기가 아니면 원본에서 맞춘다(#145, #153). 못 맞추면 지금 소리 그대로."""
        try:
            path, made = pace.make(source, {"stage": "shortform_voice"})
        except Exception as exc:
            logger.warning(f"shortform voice pace skipped: {exc}", exc_info=not isinstance(exc, pace.PaceError),
                           extra={"stage": "shortform_voice"})
            return None
        return VoiceFile(path, made.seconds, made.words, "", {"path": source.path, "seconds": source.seconds, "words": source.words}, made.info)

    def discard(self, data, result) -> None:
        """그사이 되돌리거나 그만둬 결과를 버린다: 새로 만든 소리를 지운다(올린 원본과 쓰던 목소리는 그대로, #145)."""
        if isinstance(result, VoiceFile):
            unlink_files([name for name in (result.path, data.output) if name])

    def paid(self, data, result):
        return result if isinstance(result, providers.VoiceResult) else None

    def save(self, session, sf, data: VoiceJob, result):
        options = voice_options(sf)
        for key in ("matched", "approx", "note", "warning"):
            options.pop(key, None)
        options["mode"] = data.mode
        if data.mode == VOICE_NONE:
            seconds = unvoiced_seconds(sf.scenes, data.clips)
            sf.scenes = voice.with_seconds(sf.scenes, seconds)
            options["note"] = unvoiced_note(seconds)  # 60초를 넘으면 알림만(막지는 않는다)
            _set_voice_options(sf, options)
            self._to_render(session, sf)
            return
        # 예전 파일은 커밋한 뒤에 지우고, 커밋되지 않으면 새 파일을 지운다(files_after_commit)
        stale, fresh = [], []
        if isinstance(result, providers.VoiceResult):
            folder = shortform_dir(sf.id)
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"voice-{new_stamp()}.{result.ext}"
            path.write_bytes(result.data)
            fresh.append(_relative(path))
            stale += [sf.voice_path, pending_voice(sf), pace.raw_path(options)]  # AI 음성으로 바꾸면 올린 목소리(처리한 것·대기 원본)는 지운다
            for key in ("source", pace.RAW, pace.INFO):
                options.pop(key, None)
            options.pop("name", None)
            options.pop("muse_request_id", None)  # 이제 뮤즈 목소리가 아니다(늦은 뮤즈 결과가 덮어쓰지 않게, #122)
            options.pop("script_key", None)
            options.pop("with_sound", None)
            options.pop(VOICE_READ, None)
            sf.voice_path = _relative(path)
            sf.voice_seconds = result.seconds
            sf.voice_words = None  # AI 음성은 대본 그대로라 글자 비율로 나눈다(인식은 2단계)
            options["heard_note"] = ""
            # 쓴 돈(ai_usage·cost_usd)은 호출이 끝나자마자 워커가 charge로 적었다
        elif isinstance(result, VoiceFile):
            fresh.append(result.path)
            first = data.unpaced is not None  # 꽂아 둔 목소리를 다시 맞춘 것: 그 원본은 남는다
            if not first:
                stale += [sf.voice_path, data.source, pace.raw_path(options)]  # 예전 소리와 올린 원본(소리만 남김)
            elif result.raw and sf.voice_path != result.raw["path"]:
                stale.append(sf.voice_path)  # 예전에 느리게·빠르게 맞춘 소리(#153)
            for key, value in ((pace.RAW, result.raw), (pace.INFO, result.pace)):
                options.pop(key, None)
                if value:
                    options[key] = value
            if result.raw and not first:
                fresh.append(result.raw["path"])
            warned = first and options.get("warned") == sf.voice_path  # 이미 본 '대본과 달라요' 경고를 빠르기 때문에 또 띄우지 않는다
            sf.voice_path, sf.voice_seconds, sf.voice_words = result.path, result.seconds, result.words
            options.pop("source", None)
            if warned:
                options["warned"] = result.path
            else:
                options.pop("warned", None)
                options.pop("warned_script", None)
            if not first:
                options["heard_note"] = result.note  # 처리 때 알림(인식기 없음 등). 다시 맞출 때도 그대로 보인다
        elif data.unpaced is not None:  # 꽂아 둔 목소리의 빠르기를 맞추지 못했다: 화면이 사실대로 말한다(다음 [영상 만들기]는 다시 해 본다)
            options[pace.INFO] = {"failed": True}
        _set_voice_options(sf, dict(options))  # 새 원본(raw)까지 적은 뒤에 거른다. 아래에서 options를 더 고치므로 사본을 넣는다
        files_after_commit(session, stale=kept.unused(sf, stale), fresh=fresh)
        fit = voice.timing(sf.scenes, sf.voice_words, sf.voice_seconds)
        sf.scenes = voice.with_seconds(sf.scenes, fit.seconds)
        warning = voice.mismatch(fit, sf.voice_words)
        notes = (str(options.get("heard_note") or ""), voice.length_note(sf.voice_seconds))
        options.update(matched=fit.matched, approx=fit.approx, note=" ".join(n for n in notes if n), warning=warning)
        key = script_key(sf.scenes)
        if warning and (options.get("warned") != sf.voice_path or not same_script(options.get("warned_script"), sf.scenes)):
            # 이 목소리 + 이 대본으로 한 번만 멈춘다. 다시 [영상 만들기]를 누르면 그대로 만든다. 대본을 고치면 다시 경고
            options["warned"], options["warned_script"] = sf.voice_path, key
            _set_voice_options(sf, options)
            states.move(sf, models.SF_VOICE_WAIT)
            sf.error = warning
        else:
            _set_voice_options(sf, options)
            self._to_render(session, sf)

    def _to_render(self, session, sf) -> None:
        """장면 길이가 정해졌다: 영상 대기로 보내고, 켜져 있으면 움직임 걸음을 연다(같은 커밋, 이슈 #128)."""
        from app.shortform import finish, motion, self_fix

        self_fix.drop(sf)
        finish.start(sf)  # 초안부터 볼 느낌이면 저화질로(이슈 #179)
        self.done(sf, models.SF_RENDER_QUEUED)
        put_sound(sf, remix=None)
        motion.begin(session, sf)

    def fail(self, session, sf, data: VoiceJob | None, failure, message):
        """올린 원본이 파일 탓으로 처리되지 않았으면(소리 없음·읽을 수 없음, VoiceFileError) 원본을 지우고 다시 올리게 한다.
        서버 탓(ffmpeg 없음·시간 초과·워커 크래시 등)이면 원본은 두어 고친 뒤 다시 [영상 만들기]를 누를 수 있게 한다(#84).
        뽑다 만 소리는 어느 쪽이든 지운다. 이전에 처리한 목소리는 그대로."""
        if data is not None and data.source:
            root = Path(get_settings().upload_dir)
            if data.output:
                unlink_files([data.output])
            if isinstance(failure, VoiceFileError) or not (root / data.source).is_file():
                options = voice_options(sf)
                if options.get("source") == data.source:
                    options.pop("source", None)
                    options.pop("name", None)
                    muse_id = options.pop("muse_request_id", None)
                    if muse_id:  # 받은 목소리 판의 소리를 못 썼다: 저절로 다시 꽂지 않는다(narration.reuse)
                        options[VOICE_REMOVED_KEY] = muse_id
                    _set_voice_options(sf, options)
                unlink_files(kept.unused(sf, [data.source]))
        super().fail(session, sf, data, failure, message)


@dataclass(frozen=True)
class Visual:
    """장면 하나에 붙은 그림 또는 영상 조각."""
    kind: str  # upload_video | upload | card | gen_image
    path: str  # 업로드 폴더 기준. 글자 카드는 비어 있을 수 있다(영상 만들 때 그림)
    seconds: float  # 영상 조각 길이(그림은 0)
    background: str = ""  # 그림 카드의 배경 그림(업로드 폴더 기준, 이슈 #114). 없으면 검은 바탕 카드
    card: tuple = ()  # 글자 카드 문구 (큰 글자, 작은 글자). 그림 카드의 글자 층을 영상 만들 때 따로 그린다

    @property
    def is_video(self) -> bool:
        return self.kind in models.SF_ASSET_VIDEO_KINDS

    def plan(self, scene_seconds: float):
        """영상 조각을 실제 장면 길이에 맞추는 계획(assets.VideoPlan: 속도를 바꿔 맞추고 남는 것만 멈추거나 자름). 그림이면 None."""
        if not self.is_video:
            return None
        from app.shortform import assets

        return assets.plan_video(self.seconds, scene_seconds)


@dataclass
class RenderJob:
    shortform_id: int
    scenes: list
    visuals: dict  # 장면 번호 → Visual
    voice_path: str
    voice_words: list | None
    plans: dict = field(default_factory=dict)  # 장면 번호 → assets.VideoPlan(영상 조각만, 대본의 장면 길이 기준)
    motions: dict = field(default_factory=dict)  # 장면 번호 → (움직임을 넣은 장면 영상, 길이). 이슈 #128
    topic: str = ""
    owner_id: int | None = None
    recipes: dict = field(default_factory=dict)  # 장면 번호 → 움직임 레시피(화면의 순간에 소리를 맞춘다). 이슈 #147
    sound: dict = field(default_factory=dict)  # options["sound"]: 켜기·배경음·크기, 저장한 소리 자리
    fits: dict = field(default_factory=dict)  # 장면 번호 → clip_fit.Fit(렌더가 적는다: 올린 조각을 장면에 맞춘 결과). 이슈 #149
    unfitted: set = field(default_factory=set)  # 맞추다 실패해 원래 속도로 넣을 장면(render.drop_fit)
    remix: str = ""  # 있으면 이 영상의 화면은 그대로 두고 소리만 다시 섞는다(업로드 폴더 기준)


SOUND_KEY = "sound"  # options 안의 자리(app/shortform/sound.py OPTION_KEY와 같다)


def sound_options(sf: models.Shortform) -> dict:
    """소리 설정과 저장한 소리 자리. 목소리에 이미 배경음이 섞여 있으면(소리 입힌 영상으로 만든 목소리 판) 두 번 깔지 않는다."""
    saved = dict((sf.options or {}).get(SOUND_KEY) or {})
    if sound_in_voice(sf):
        saved["on"] = False
    return saved


def sound_in_voice(sf: models.Shortform) -> bool:
    return bool(sf.voice_path and voice_options(sf).get("with_sound"))


def put_sound(sf: models.Shortform, **values) -> None:
    """options["sound"]를 고친다(None이면 그 값을 지운다)."""
    saved = {**((sf.options or {}).get(SOUND_KEY) or {}), **values}
    sf.options = {**(sf.options or {}), SOUND_KEY: {k: v for k, v in saved.items() if v is not None}}


def remix_of(sf: models.Shortform) -> str:
    """소리만 다시 섞을 영상(업로드 폴더 기준). 아니면 빈 값. 그사이 영상이 바뀌었으면 처음부터 만든다."""
    wanted = ((sf.options or {}).get(SOUND_KEY) or {}).get("remix") or ""
    return wanted if wanted and wanted == sf.video_path else ""


def render_video(data: RenderJob) -> tuple[str, float]:
    """영상 만들기 자리(이슈 #5): 숏폼 장면 → clips.render.SceneInput(영상 조각은 video=True·duration=seconds, 그림은 photo)
    → clips.render.render()(영상 장면은 기존 video_chain), 새 스타일 explain. (업로드 폴더 기준 영상 경로, 길이 초)를 돌려준다.
    실제 일은 app/shortform/render.py(render_job). 돌려준 값의 .annotations(있으면)는 새로 정한 주석 계획(이슈 #91)."""
    from app.shortform import render as shortform_render

    return shortform_render.render_job(data)


class RenderStep(Step):
    name, what, memory = "render", "영상을 만들지", 580  # ffmpeg(움직임 실측의 가장 큰 값)

    def prepare(self, session, sf):
        missing = missing_pictures(sf)
        if missing:
            raise StepRefused(f"그림·영상이 없는 장면이 있어요: {', '.join(map(str, missing))}")
        from app.shortform import assets

        live = live_assets(sf)
        for asset in live.values():  # 승인 ② 때 그리지 못한 글자 카드는 여기서 한 번 더
            if asset.kind == models.SF_ASSET_CARD and not asset.path:
                assets.card_file(sf, asset)
        blank = sorted(n for n, asset in live.items() if asset.kind == models.SF_ASSET_CARD and not asset.path)
        if blank:
            session.commit()
            raise StepRefused(f"글자 카드를 그리지 못했어요: {', '.join(map(str, blank))}번 장면. 서버 글꼴을 확인해 주세요")
        session.commit()  # 다시 그린 카드 path를 남긴다
        job = self.job_of(session, sf)
        if not job.remix:
            from app.shortform import doll

            if lost := doll.missing_clips(sf, job.motions):
                raise StepRefused(f"인형 장면 영상이 없어요: {', '.join(map(str, lost))}번 장면. 다시 눌러 주세요")
        return job

    @staticmethod
    def job_of(session: Session, sf: models.Shortform) -> RenderJob:
        """지금 대본·그림·목소리로 만들 영상의 입력(완성본 검수도 같은 것을 본다)."""
        from app.shortform import assets, motion

        live = live_assets(sf)
        visuals = {}
        for n, asset in live.items():
            if asset.kind == models.SF_ASSET_CARD:
                text = cards.card_text(scene_by_no(sf, n), sf.research, asset.prompt)
                visuals[n] = Visual(asset.kind, asset.path, asset.seconds, card_background(sf, asset),
                                    (text.main, text.sub))
            else:
                visuals[n] = Visual(asset.kind, asset.path, asset.seconds)
        return RenderJob(sf.id, list(sf.scenes or []), visuals, sf.voice_path, sf.voice_words,
                         plans=assets.render_plans(sf), motions=motion.finished_scenes(session, sf), topic=sf.topic, owner_id=sf.owner_id,
                         recipes=motion.finished_recipes(session, sf), sound=sound_options(sf), remix=remix_of(sf))

    def call(self, data: RenderJob):
        return render_video(data)  # 완성본 검수는 영상을 저장해 보인 뒤에 따로 한다(final_review.process_next, #145)

    def save(self, session, sf, data, result):
        from app.shortform import final_review, finish, self_fix, undo

        old = sf.video_path
        sf.video_path, sf.video_seconds = result
        sounds = getattr(result, "sound", None) or {}
        if sounds:
            put_sound(sf, remix=None, **sounds)
        remix = bool(getattr(data, "remix", ""))
        # 확정한 것을 고화질로 만든 것이면 내용은 초안과 같다: 초안의 검수 결과를 그대로 둔다(고화질을 또 고치지 않게)
        final_review.mark(sf, remix=remix or finish.of(sf) == finish.CONFIRMED)
        finish.rendered(sf)
        judging = self_fix.rendered(sf, checking=final_review.waiting(sf))  # 검수가 고친 영상(#160): 예전 것과 견준 뒤에 놓는다
        if not remix:  # 어느 조각을 맞춘 것인지 함께 적는다: 예전 영상을 둔 채 조각을 바꾸면 그 기록은 새 조각의 것이 아니다(#145)
            fits = {str(n): {**fit.as_dict(), "path": data.visuals[n].path} for n, fit in getattr(data, "fits", {}).items()}
            options = {k: v for k, v in (sf.options or {}).items() if k != CLIP_FIT_KEY}
            sf.options = {**options, CLIP_FIT_KEY: fits} if fits else options
        annotations = getattr(result, "annotations", None) or {}
        if annotations:  # 새로 정한 주석 계획을 장면 데이터에 남겨 다시 만들 때 쓴다(이슈 #91)
            sf.scenes = [
                {**scene, "annotations": annotations[int(scene.get("n") or index)]}
                if int(scene.get("n") or index) in annotations else scene
                for index, scene in enumerate(sf.scenes or [], start=1)
            ]
        # 예전 영상은 커밋한 뒤에 지우고(#84), 커밋되지 않으면 새로 만든 영상을 지운다
        # 예전 영상으로 만든 뮤즈 목소리 판도 같은 커밋에서 지우고(#126) 파일은 커밋 뒤에 지운다
        from app import muse
        from app.shortform import motion

        expired = muse.expire_shortform_voice(session, sf)
        # 새 영상이 저장되는 이때 예전 영상과 [돌아가기 취소]가 쥐고 있던 예전 그림·목소리를 놓는다(#145)
        stale = [*([] if judging else undo.release(sf)), *([old] if old != sf.video_path else [])]
        files_after_commit(session, stale=kept.unused(sf, stale), fresh=[sf.video_path],
                           then=(lambda: muse.remove_request_disk(expired)) if expired else None)
        if not getattr(data, "remix", ""):
            motion.rendered(session, sf, list(getattr(result, "dropped", None) or []), keep_old=judging)
        self.done(sf, models.SF_FINAL_REVIEW)

    def fail(self, session, sf, data, failure, message):
        if remix_of(sf) and (Path(get_settings().upload_dir) / sf.video_path).is_file():
            from app.shortform import undo

            put_sound(sf, remix=None)  # 소리만 바꾸다 실패: 예전 영상은 멀쩡하니 영상 확인으로 돌아간다
            files_after_commit(session, stale=undo.release(sf))
            states.move(sf, models.SF_FINAL_REVIEW)
            sf.error = f"소리를 바꾸지 못해 예전 영상 그대로예요. {message}"
            return
        from app.shortform import finish, self_fix

        put_sound(sf, remix=None)
        if self_fix.failed(session, sf):
            logger.warning(f"fixed shortform video failed, keeping the old one: {message}", extra=_log(sf.id, "shortform_self_fix"))
            return
        if finish.failed(session, sf, f"영상을 새로 만들지 못해 앞의 영상 그대로예요. {message}"):
            return
        super().fail(session, sf, data, failure, message)

    def discard(self, data, result) -> None:
        """그사이 되돌리거나 그만둬 결과를 버리면 만든 영상 파일을 지운다(아무 데서도 가리키지 않는다)."""
        if result:
            unlink_files([result[0]])


STEPS: dict[str, Step] = {
    models.SF_TOPIC_WORKING: TopicStep(),
    models.SF_RESEARCHING: ResearchStep(),
    models.SF_SCRIPTING: ScriptStep(),
    models.SF_CHECKING: CheckStep(),
    models.SF_ASSETS_WORKING: AssetsStep(),
    models.SF_VOICE_WORKING: VoiceStep(),
    models.SF_RENDERING: RenderStep(),
}
