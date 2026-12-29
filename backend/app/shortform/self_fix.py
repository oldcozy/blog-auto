"""완성본 검수가 찾은 심한 어긋남을 스스로 고치기(이슈 #160): 글과 화면이 반대이거나 말한 일이 안 보이는 장면만, 한 편(대본 하나)에 한 바퀴만.

차례(options["self_fix"]["state"]):
- todo: 검수(final_review)가 찾았다. 워커가 그 장면의 그림을 한 번 고쳐 그리거나 움직임을 다시 정하게 하고 영상을 다시 만든다. 그동안 상태는 영상
  확인이라 사람이 승인하거나 돌아가면 그만둔다(승인하면 settle이 끝낸다).
- (움직이는 인형 편, 이슈 #179) 그림 대신 장면 설명을 다시 쓰게 한다(doll.remake). 저화질 초안에서만 하고 고화질은 알리기만 한다.
- making: 고친 것으로 영상을 만드는 중(render_queued·rendering). 예전 영상과 그림은 [돌아가기 취소](undo)가 그대로 쥐고 있어, 누르면 예전 것으로 끝난다.
- judge: 새 영상이 보인다. 검수가 예전 영상과 견준다. 나아졌으면 예전 것을 놓고, 아니면(견주지 못했을 때도) 예전 것으로 되돌린다.
- done: 끝. result는 new(고친 영상) · old(예전 영상 그대로) · none(고칠 수 없었음).

사용자가 올린 그림·조각과 움직임을 뺀 장면, 최종 승인한 영상은 건드리지 않는다. 장면 수는 SCENES_MAX와 redraws의 상한 안에서. 같은 대본으로는 다시
돌지 않아 고리가 생기지 않는다. DB 칸을 늘리지 않는다."""

import contextlib
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.ai import picture_check as critic
from app.db import SessionLocal
from app.shortform import doll, finish as stages, jobs, kept, look, motion, narration, picture_review, redraws, states, undo

logger = logging.getLogger("worker")

KEY = "self_fix"
TODO, MAKING, JUDGE, DONE = "todo", "making", "judge", "done"
NEW, OLD, NONE = "new", "old", "none"
SCENES_MAX = 2
TRIES_MAX = 2
PICTURE, MOTION, SCENE = "picture", "motion", "scene"  # scene: 인형 장면을 다시 짠다(이슈 #179)
SEVERE = (*critic.SEVERE, *critic.DOLL_SEVERE)
RESULT_NOTES = {NEW: "글과 화면이 어긋난 장면을 AI가 한 번 고쳐 영상을 다시 만들었어요", OLD: "AI가 고쳐 봤지만 나아지지 않아 예전 영상을 그대로 뒀어요"}
STOPPED = "고치던 것을 그만두고 예전 영상을 그대로 뒀어요"
FAILED = "고친 영상을 만들지 못해 예전 영상을 그대로 뒀어요"
CANNOT = "스스로 고칠 수 없는 장면이라 그대로 뒀어요. 보고 직접 바꿔 주세요"


def _log(sf_id: int) -> dict:
    return {"job_id": f"shortform-{sf_id}", "stage": "shortform_self_fix"}


def of(sf: models.Shortform) -> dict:
    """지금 대본에서 한(하는 중인) 고치기. 없으면 {}."""
    found = (sf.options or {}).get(KEY)
    return dict(found) if isinstance(found, dict) and found.get("script") == redraws.script_of(sf) else {}


def _put(sf: models.Shortform, **values) -> None:
    kept.put(sf, KEY, {**of(sf), **values})


def _end(sf: models.Shortform, result: str, note: str, **more) -> None:
    _put(sf, state=DONE, result=result, note=note, video=sf.video_path, **more)


# ---------- 찾은 것 → 고치기 ----------

def plan(sf: models.Shortform, items: list[dict]) -> dict | None:
    """검수 결과에서 스스로 고칠 것. 심한 것이 없거나 이 대본에서 이미 한 바퀴 돌았으면 None. options에 넣을 값을 돌려준다."""
    severe = [item for item in items if item.get("kind") in SEVERE]
    if not severe or of(sf) or stages.of(sf) == stages.HIGH:  # 고화질은 사람이 초안을 보고 확정한 것이다
        return None
    scenes = [{key: item.get(key) for key in ("n", "why", "by", "fix")} for item in severe[:SCENES_MAX]]
    return {"script": redraws.script_of(sf), "state": TODO, "video": sf.video_path, "tries": 0, "severe": len(severe), "scenes": scenes}


def _used(session: Session, sf: models.Shortform) -> bool:
    """사용자가 지금 영상으로 목소리를 맡겼는가: 그 영상을 바꾸면 받은 것이 못 쓰게 된다."""
    return any((item.spec or {}).get("video_stamp") == sf.video_path and item.status != models.MUSE_CANCELLED for item in session.scalars(
        select(models.MuseRequest).where(models.MuseRequest.shortform_id == sf.id)))


def _choose(session: Session, sf: models.Shortform, scenes: list[dict]) -> list[dict]:
    """장면마다 무엇을 다시 만들지(how). 손대면 안 되거나 고칠 길이 없는 장면은 뺀다."""
    if look.is_doll(sf):
        return [] if doll.agent_note(session) else [{**scene, "how": SCENE} for scene in scenes if not doll.remake_refusal(sf, int(scene["n"]))]
    moving = motion.is_on(sf)
    if moving and not motion.online(session):
        return []  # 움직임 프로그램이 꺼져 있으면 고친 장면만 멈춘 그림이 된다
    rows = motion.latest_rows(session, sf) if moving else {}
    chosen = []
    for scene in scenes:
        n, reason = int(scene["n"]), redraws.untouchable(sf, int(scene["n"]))
        row = rows.get(n)
        if (reason and reason != redraws.REVEALED) or (row is not None and row.status == models.MOTION_OFF):
            continue
        if scene.get("by") == MOTION and not moving:
            continue  # 그림은 맞고 움직임만 문제인데 움직임을 끈 편이다: 다시 그려도 움직이지 않는다(#152)
        if scene.get("by") == MOTION and row is not None:
            chosen.append({**scene, "how": MOTION})
        elif not redraws.refusal(session, sf, n, redraws.FINAL):
            chosen.append({**scene, "how": PICTURE})
            redraws.count(sf, redraws.FINAL, n)
    return chosen


def _picture_fix(scene: dict) -> str:
    return str(scene.get("fix") or "") or f"The picture contradicts the narration ({scene.get('why')}). Show exactly what the narration says."


def process_next(beat=None, ask=None) -> bool:
    """찾아 둔 어긋남 하나(한 편)를 고쳐 영상을 다시 만들게 한다. 없으면 False. 그림을 그리는 동안은 숏폼을 잠그지 않는다."""
    with SessionLocal() as session:
        found = session.scalars(select(models.Shortform.id).where(
            models.Shortform.status == models.SF_FINAL_REVIEW, models.Shortform.options[(KEY, "state")].as_string() == TODO)
            .order_by(models.Shortform.id).limit(1)).first()
        sf = _locked(session, found) if found else None
        state = of(sf) if sf is not None else {}
        if sf is None or sf.status != models.SF_FINAL_REVIEW or state.get("state") != TODO:
            if sf is not None and (sf.options or {}).get(KEY) and not state:
                kept.put(sf, KEY, None)  # 다른 대본의 것
            session.commit()
            return False
        video = sf.video_path
        chosen = [] if state.get("video") != video or int(state.get("tries") or 0) >= TRIES_MAX or kept.undo(sf) \
            or narration.only_in_video(session, sf) or _used(session, sf) else _choose(session, sf, state["scenes"])
        if not chosen:
            _end(sf, NONE, CANNOT)
            session.commit()
            logger.info("shortform final check found trouble but nothing can be remade", extra=_log(sf.id))
            return True
        _put(sf, tries=int(state.get("tries") or 0) + 1)  # 그리다 워커가 죽어도 끝없이 되풀이하지 않게
        live = jobs.live_assets(sf)
        drawing = {s["n"]: picture_review.redo_job(session, sf, live[s["n"]], _picture_fix(s), f"완성한 영상에서 글과 화면이 어긋남: {s['why']}")
                   for s in chosen if s["how"] == PICTURE}
        session.commit()
        shortform_id = sf.id
    drawn = {}
    for n, job in drawing.items():
        with beat(f"숏폼 {shortform_id} 장면 {n} 어긋난 그림 고치는 중") if beat else contextlib.nullcontext():
            drawn[n] = picture_review.redraw(job, ask)
    with SessionLocal() as session:
        sf = _locked(session, shortform_id)
        if sf is None or sf.status != models.SF_FINAL_REVIEW or sf.video_path != video or of(sf).get("state") != TODO or _used(session, sf):
            session.commit()
            logger.info("shortform changed while fixing the final video, result dropped", extra=_log(shortform_id))
            return True
        undo.keep(sf)
        if (kept.undo(sf).get("video") or {}).get("path") != video:  # 되돌아갈 곳이 없으면 바꾸지 않는다
            _end(sf, NONE, CANNOT)
            session.commit()
            return True
        fixed = [s for s in chosen if s["how"] in (MOTION, SCENE) or (
            drawn[s["n"]].use_new and picture_review.save(session, sf, drawing[s["n"]], drawn[s["n"]]))]
        if not fixed:
            kept.put(sf, kept.UNDO_KEY, None)
            _end(sf, NONE, CANNOT)
            session.commit()
            return True
        if scenes := [s for s in fixed if s["how"] == SCENE]:
            _put(sf, state=MAKING, scenes=fixed)
            doll.remake(session, sf, {s["n"]: f"완성본 검수: {s['why']} {s.get('fix') or ''}".strip() for s in scenes})
            session.commit()
            logger.info(f"shortform video made again with doll scenes {[s['n'] for s in scenes]} written again", extra=_log(shortform_id))
            return True
        motion.do_over(session, sf, {s["n"]: f"완성본 검수: {s['why']} {s.get('fix') or ''}".strip() for s in fixed if s["how"] == MOTION})
        _put(sf, state=MAKING, scenes=fixed)
        states.move(sf, models.SF_RENDER_QUEUED)
        sf.error = ""
        jobs.put_sound(sf, remix=None)
        motion.begin(session, sf, only={s["n"] for s in fixed})
        session.commit()
        logger.info(f"shortform video made again with scenes {[(s['n'], s['how']) for s in fixed]} fixed", extra=_log(shortform_id))
    return True


def _locked(session: Session, shortform_id: int) -> models.Shortform | None:
    return session.get(models.Shortform, shortform_id, with_for_update=True, populate_existing=True)


# ---------- 새 영상이 나온 뒤 ----------

def rendered(sf: models.Shortform, checking: bool) -> bool:
    """새 영상을 저장하는 커밋에서(final_review.mark 뒤) 부른다. 고친 영상이면 견줄 때까지 예전 것을 쥐고 있어야 하므로 True."""
    state = of(sf)
    if state.get("state") == TODO:  # 고치기 전에 사람이 영상을 다시 만들었다: 새 영상에서 찾은 것으로 한다
        kept.put(sf, KEY, None)
    if state.get("state") != MAKING:
        return False
    if not checking or not kept.undo(sf):
        _end(sf, NEW, RESULT_NOTES[NEW])
        return False
    _put(sf, state=JUDGE, video=sf.video_path)
    return True


def judging(sf: models.Shortform) -> dict:
    """견줄 것 {before: 예전 영상, fixed: {장면: 까닭}}. 견주는 차례가 아니면 {}."""
    state = of(sf)
    before = str((kept.undo(sf).get("video") or {}).get("path") or "")
    if state.get("state") != JUDGE or state.get("video") != sf.video_path or not before:
        return {}
    return {"before": before, "fixed": {int(s["n"]): str(s.get("why") or "") for s in state["scenes"]}}


def finish(session: Session, sf: models.Shortform, judged: dict | None, items: list[dict]) -> str:
    """견준 결과대로 끝낸다(커밋은 부르는 쪽): NEW면 예전 것을 놓고, OLD면 예전 영상·그림·움직임으로 되돌린다. judged가 None이면 견주지 못한 것."""
    state = of(sf)
    worse = sum(item.get("kind") in SEVERE for item in items) > int(state.get("severe") or 0)
    if _used(session, sf) or (judged and judged["new"] and not worse):
        accept(session, sf)
        return NEW
    revert(session, sf, RESULT_NOTES[OLD], str((judged or {}).get("why") or ""))
    return OLD


def accept(session: Session, sf: models.Shortform) -> None:
    """고친 영상을 쓴다. 견주는 중에 사람이 승인하거나 고치기 시작해도 부른다(보고 있던 것은 새 영상이다)."""
    if of(sf).get("state") != JUDGE:
        return
    jobs.files_after_commit(session, stale=undo.release(sf))
    motion.rendered(session, sf, [])
    _end(sf, NEW, RESULT_NOTES[NEW])


def settle(sf: models.Shortform) -> None:
    """사람이 승인한 영상은 저절로 바꾸지 않는다: 하려던 고치기를 끝내고, 아직 안 본 검수 표시도 지운다. 두면 완성한 편을 다시 조사했다가
    [돌아가기 취소]로 영상 확인에 돌아왔을 때 살아나 아무것도 안 눌렀는데 그림과 영상이 바뀐다(#159)."""
    from app.shortform import final_review

    if of(sf).get("state") == TODO:
        _end(sf, NONE, "")
    kept.put(sf, final_review.TODO_KEY, None)


def revert(session: Session, sf: models.Shortform, note: str, why: str = "") -> None:
    from app import muse

    made = sf.video_path
    stale = undo.put_back(session, sf)
    expired = muse.expire_shortform_voice(session, sf)
    jobs.files_after_commit(session, stale=kept.unused(sf, [*stale, made]),
                            then=(lambda: muse.remove_request_disk(expired)) if expired else None)
    _end(sf, OLD, note, why=why)
    logger.info(f"shortform went back to the video before the fix: {note} {why}", extra=_log(sf.id))


def failed(session: Session, sf: models.Shortform) -> bool:
    """고친 영상을 만들다 실패: 예전 영상으로 돌아간다. 고치는 중이 아니면 False."""
    if of(sf).get("state") != MAKING or not kept.undo(sf):
        return False
    revert(session, sf, FAILED)
    return True


def stopped(sf: models.Shortform) -> None:
    """[돌아가기 취소]로 예전 영상에 돌아왔다."""
    if of(sf).get("state") in (MAKING, JUDGE):
        _end(sf, OLD, STOPPED)


def drop(sf: models.Shortform) -> None:
    """고치는 중에 사람이 뒤로 가서 영상을 다시 만들기 시작했다: 예전 것과 견줄 일이 아니다."""
    if of(sf).get("state") == MAKING:
        _end(sf, NONE, "")


def view(sf: models.Shortform) -> dict | None:
    """화면에 보일 것 {state, result, note, why, scenes: [{n, how, why}]}. 지금 영상의 일이 아니면 None."""
    state = of(sf)
    shown = {TODO: sf.status == models.SF_FINAL_REVIEW and state.get("video") == sf.video_path,
             MAKING: sf.status in (models.SF_RENDER_QUEUED, models.SF_RENDERING),
             JUDGE: sf.status == models.SF_FINAL_REVIEW and state.get("video") == sf.video_path,
             DONE: sf.status in (models.SF_FINAL_REVIEW, models.SF_APPROVED) and state.get("video") == sf.video_path and bool(state.get("note"))}
    if not shown.get(state.get("state")):
        return None
    return {"state": state["state"], "result": str(state.get("result") or ""), "note": str(state.get("note") or ""), "why": str(state.get("why") or ""),
            "scenes": [{"n": s["n"], "how": str(s.get("how") or ""), "why": str(s.get("why") or "")} for s in state.get("scenes") or []]}
