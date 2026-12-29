"""[돌아가기 취소](이슈 #145): 영상 확인에서 뒤로 가기 직전의 모습 하나를 options["before_back"]에 남겨 두고 그대로 돌아온다.

- 완성(최종 승인)한 편에서 [다시 조사하고 대본 쓰기]로 떠날 때도 남긴다(#159). 취소하면 영상 확인으로 오고 최종 승인은 다시 누른다.
- 남기기(keep): 영상 확인을 떠나는 모든 길이 부른다(depends.leave, 목소리 바꾸기, 움직임·소리 다시, 대본 다시 쓰기가 끝날 때). 이미 있으면
  그대로 둔다: 여러 단계를 거슬러 가며 고쳐도 돌아올 곳은 마지막 완성 영상 하나다. 그 영상은 sf.video_path에 그대로 있어(새 영상이 저장될
  때 바뀐다) 한 편에 예전 영상은 하나를 넘지 않는다.
- 쥐고 있는 동안 바꾼 그림·목소리의 예전 파일은 지우지 않는다(kept.holds·kept.unused).
- 놓기(release): 새 영상이 저장됐을 때, 그만둘 때. 그제야 바꾼 것의 예전 파일을 지운다.
- 취소(cancel): 하던 일의 결과는 버리고(되돌리기와 같다) 상태·승인·대본·그림·목소리·움직임·설정을 그대로 되살린다. 그사이 새로 쓴 대본이나
  새로 올린 파일이 있으면 버리지 않고 이전 대본으로 남긴다(자리가 차 있어도 막지 않는다. 다음에 새로 쓸 때 rewrite.full이 묻는다).
- 바뀐 것이 없으면(unchanged) 앞으로 갈 때도 다시 만들지 않는다: 대본 승인·[영상 만들기]가 resume으로 바로 영상 확인에 돌려놓는다."""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session, object_session

from app import models
from app.config import get_settings
from app.shortform import accent, jobs, kept, mood, states

APPROVALS = ("topic_approved_at", "script_approved_at")
# 영상과 함께 되살리는 설정(없던 것은 지운다). 목소리는 따로(rewrite.aside)
OPTION_KEYS = ("final_review", "final_check", "sound", "motion", "voice_pace", "picture_look", "finish")


def video_key(sf: models.Shortform) -> str:
    """영상에 들어가는 것들의 표식: 장면 글·색·붙은 그림(속 그림까지)·목소리·움직임과 소리 설정. 같으면 영상을 다시 만들 까닭이 없다."""
    live, afters = jobs.live_assets(sf), jobs.live_afters(sf)
    scenes = []
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        front, after = live.get(n), afters.get(n)
        after = after if after is not None and jobs.after_fits(sf, after) else None
        scenes.append([scene.get("text"), accent.of_scene(scene), [front.id, front.path, front.prompt if front.kind == models.SF_ASSET_CARD else ""] if front else None,
                       after.path if after else ""])
    options = sf.options or {}
    sound = options.get(jobs.SOUND_KEY) or {}
    voice = [sf.voice_path, jobs.pending_voice(sf), jobs.voice_mode(sf)]
    look = [options.get("motion"), sound.get("on"), sound.get("bed"), sound.get("volume")]
    if finish := options.get("finish"):  # 저화질 초안과 고화질은 다른 영상이다(이슈 #179, 예전 편의 표식은 그대로)
        look.append(finish)
    return hashlib.sha1(json.dumps([scenes, voice, look], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def keep(sf: models.Shortform, now_at: str = "") -> None:
    """영상 확인을 떠나기 직전에 부른다(승인·상태를 바꾸기 전). now_at은 상태가 이미 다른데 떠난 곳은 영상 확인일 때(대본 다시 쓰기).
    AI가 고친 영상을 예전 것과 견주는 중이면(#160) 보고 있던 새 영상을 쓰는 것으로 끝내고 그것을 남긴다."""
    from app.shortform import motion, narration, rewrite, self_fix

    if sf.status == models.SF_FINAL_REVIEW and object_session(sf) is not None:
        self_fix.accept(object_session(sf), sf)
    if sf.status == models.SF_APPROVED:  # 승인할 때 끝내지 않던 때의 편에 남은 값도(돌아왔을 때 저절로 고치지 않게)
        self_fix.settle(sf)
    if not {sf.status, now_at} & set(rewrite.FINISHED) or not sf.video_path or not sf.scenes or kept.undo(sf):
        return
    options, session = sf.options or {}, object_session(sf)
    kept.put(sf, kept.UNDO_KEY, {
        **rewrite.aside(sf), "key": video_key(sf), "error": sf.error or "" if sf.status in rewrite.FINISHED else "",
        "voice_options": jobs.voice_options(sf), "video": {"path": sf.video_path, "seconds": sf.video_seconds},
        "approved": {key: at.isoformat() for key in APPROVALS if (at := getattr(sf, key)) is not None},
        "options": {key: options[key] for key in OPTION_KEYS if key in options},
        "received": narration.received_ids(session, sf) if session is not None else [],
        "motion": motion.mark(session, sf) if session is not None else {}})


def refusal(sf: models.Shortform) -> str:
    """[돌아가기 취소]를 할 수 없는 까닭. 비면 할 수 있다(하는 중이어도 된다: 하던 결과를 버린다)."""
    found = kept.undo(sf)
    if not found or sf.status in (models.SF_APPROVED, models.SF_CANCELLED, models.SF_FINAL_REVIEW):
        return "취소할 돌아가기가 없어요"
    if not (Path(get_settings().upload_dir) / str(found["video"].get("path"))).is_file():
        return "예전 영상 파일이 없어 돌아갈 수 없어요"
    return ""


def unchanged(sf: models.Shortform) -> bool:
    """뒤로 갔지만 영상에 들어가는 것은 하나도 바뀌지 않았는가(움직임을 다시 만들라고 했다가 돌아온 것도 바뀐 것이다)."""
    from app.shortform import motion

    found, session = kept.undo(sf), object_session(sf)
    if refusal(sf) or found.get("key") != video_key(sf):
        return False
    return session is None or (found.get("motion") or {}) == motion.mark(session, sf)


def view(sf: models.Shortform) -> dict | None:
    """화면의 [돌아가기 취소]: {at(돌아간 때), unchanged(바뀐 것 없음)}. 할 수 없거나 영상 확인에서 대본을 다시 쓰는 중이면([다시 쓰기
    그만두기]가 같은 일을 한다) None."""
    from app.shortform import rewrite

    return None if refusal(sf) or rewrite.marker(sf).get("from") in rewrite.FINISHED else {"at": str(kept.undo(sf).get("at") or ""), "unchanged": unchanged(sf)}


def _new_files(session: Session, sf: models.Shortform, one: dict, found: dict) -> bool:
    """one(지금 것이나 치워 둔 것, rewrite.aside)에 found에는 없는, 사람이 올린 그림·조각이나 목소리가 있는가. 돌아가기 전에 이미 받아 둔
    뮤즈 목소리를 저절로 꽂은 것(narration.reuse)은 받은 것이 그대로 남아 있으니 세지 않는다."""
    from app.shortform import narration, rewrite

    theirs = set((found.get("paths") or {}).values())  # 장면을 빼며 번호만 옮긴 줄(cut.py)은 같은 파일이다
    if any(str(asset.id) not in found["assets"] and asset.path not in theirs for asset in rewrite.uploads(sf, one)):
        return True
    voice = one.get("voice") or {}
    mine = {*kept.voice_files(voice)}
    if not mine or mine & {*kept.voice_files(found.get("voice"))}:
        return False
    request_id = int((voice.get("options") or {}).get("muse_request_id") or 0)
    return request_id not in (found.get("received") or []) or not narration.still_received(session, request_id)


def cancel(session: Session, sf: models.Shortform) -> list[str]:
    """[돌아가기 취소]. sf는 잠근 행, 커밋은 부르는 쪽. 커밋한 뒤 지울 파일을 돌려준다. 할 수 없으면 StateError."""
    from app.shortform import finish, rewrite

    reason = refusal(sf)
    if reason:
        raise states.StateError(reason)
    if finish.leave_high(session, sf):  # 고화질로 만들던 중: 바꾼 것이 없으니 초안으로만 돌아가고 그려 둔 장면은 둔다
        return release(sf)
    found = kept.undo(sf)
    rewrite.forget(sf)
    # 곧 지금 대본이 되므로 이전 대본 자리에서 뺀다(파일은 found가 쥐고 있다). 돌아간 뒤 올린 것이 든 것은 남긴다
    stale = rewrite.take_out(sf, found, lambda one: _new_files(session, sf, one, found))
    if rewrite.script_id(sf) != str(found.get("id") or ""):
        stale += rewrite.park(sf)
    elif _new_files(session, sf, rewrite.aside(sf), found):
        stale += rewrite.park_files(sf)
    return stale + _restore(session, sf, found)


def resume(session: Session, sf: models.Shortform) -> list[str]:
    """바뀐 것 없이 앞으로 간다: 영상까지 그대로 영상 확인으로. 대본 확인에서 켠 [직접 확인함] 등 research와 거기서 고른 제목은 지금 것을 둔다."""
    from app.shortform import rewrite

    look = (sf.options or {}).get("picture_look")  # 대본 확인에서 고른 그림 느낌은 지킨다(새 느낌으로 다시 그리는 것은 사람이 버튼으로)
    done = _restore(session, sf, {**kept.undo(sf), "research": sf.research or {}, "topic": rewrite.topic_of(sf)})
    kept.put(sf, "picture_look", look)
    return done


def put_back(session: Session, sf: models.Shortform) -> list[str]:
    """남겨 둔 모습으로(AI가 고친 영상이 나아지지 않았을 때, self_fix). 그림 느낌만은 견주는 사이에 사람이 바꿀 수 있어 지금 것을 둔다."""
    now = (sf.options or {}).get("picture_look")
    stale = _restore(session, sf, kept.undo(sf))
    kept.put(sf, "picture_look", now)
    return stale


def _restore(session: Session, sf: models.Shortform, found: dict) -> list[str]:
    from app.shortform import doll, motion, rewrite, self_fix

    stale = kept.voice_files(rewrite.voice_now(sf))
    wanted, paths = found["assets"], found.get("paths") or {}
    for asset in sf.assets:
        key = str(asset.id)
        if key in wanted:
            if paths.get(key) and paths[key] != asset.path:  # 같은 줄에서 다시 그린 것(카드 색·그림 검수)
                stale.append(asset.path)
                asset.path = paths[key]
            asset.status = wanted[key]
            stale.append(jobs.card_background(sf, asset))
            jobs.set_asset_meta(sf, asset.id, (found.get("meta") or {}).get(key))
        elif asset.status != models.SF_ASSET_REJECTED:
            asset.status = models.SF_ASSET_REJECTED
            stale += rewrite.drop_rejected(sf, [asset])
    sf.scenes, sf.research = found["scenes"], found["research"]
    mood.put(sf, mood.written(sf))
    rewrite.put_topic(sf, found)
    doll.put_sheet(sf, found.get("doll") or {})
    kept.put(sf, rewrite.ID_KEY, found.get("id"))
    if found.get("voice"):
        rewrite.put_voice(sf, found["voice"])
    else:
        sf.voice_path, sf.voice_seconds, sf.voice_words = "", 0.0, None
    kept.put(sf, "voice", found.get("voice_options"))
    options = {k: v for k, v in (sf.options or {}).items() if k not in (*OPTION_KEYS, kept.UNDO_KEY, jobs.SHOT_FILL_KEY)}
    sf.options = {**options, **found["options"]}
    sf.video_path, sf.video_seconds = str(found["video"]["path"]), float(found["video"]["seconds"] or 0)
    for key in APPROVALS:
        at = found["approved"].get(key)
        setattr(sf, key, datetime.fromisoformat(at) if at else None)
    stale += motion.unmark(session, sf, found.get("motion") or {})
    states.restore(sf, models.SF_FINAL_REVIEW)
    sf.error = str(found.get("error") or "")
    self_fix.stopped(sf)
    return kept.unused(sf, stale)


def release(sf: models.Shortform) -> list[str]:
    """남겨 둔 모습을 놓는다(새 영상이 저장됐다·그만뒀다). 커밋한 뒤 지울 파일(바꾼 그림·목소리의 예전 것, 예전 영상)을 돌려준다."""
    from app.shortform import rewrite

    found = kept.undo(sf)
    if not found:
        return []
    kept.put(sf, kept.UNDO_KEY, None)
    # 그사이 다시 그린 글자 카드의 예전 배경. 그림 줄의 파일이기도 하면(AI 그림을 배경으로 쓴 것) 돈 든 그림이라 둔다
    rows = {asset.path for asset in sf.assets}
    backgrounds = [name for meta in (found.get("meta") or {}).values()
                   if (name := str((meta or {}).get(jobs.CARD_BACKGROUND) or "")) not in rows]
    return kept.unused(sf, [*rewrite.drop_parked(sf, found), str((found.get("video") or {}).get("path") or ""), *backgrounds])
