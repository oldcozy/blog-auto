"""초안 → 확정 → 고화질(이슈 #179): 저화질로 먼저 보고, 괜찮으면 같은 것을 고화질로 다시 만든 뒤에만 최종 승인한다.

그림 느낌과 상관없는 틀이다(12-29 사용자 결정: 앞으로 모든 그림 느낌에 쓴다). 지금은 LOOKS에 적은 느낌만 이 차례를 쓰고, 나머지 편과 예전 편은
options에 이 값이 없어 지금처럼 바로 승인한다. 다른 느낌에 얹으려면 LOOKS에 더하고, 그 느낌의 장면을 화질(quality)에 맞춰 만들면 된다.

options["finish"] = {"stage": draft | confirmed | high, "back": 만들다 실패하면 앞 영상으로 돌아간다}
- draft(초안): [영상 만들기]로 만들고 있거나 만든 영상이 저화질이다. 장면을 고치고 다시 볼 수 있다. 최종 승인은 못 한다.
- confirmed(확정): [고화질로 만들기]를 눌러 같은 내용을 고화질로 만드는 중이다. 실패하거나 [돌아가기 취소]를 누르면 초안으로 돌아간다(undo).
- high(고화질): 영상이 고화질이다. 최종 승인할 수 있고, 장면을 고치면 그 장면만 고화질로 다시 만든다."""

from pathlib import Path

from sqlalchemy.orm import Session

from app import models
from app.ai import shortform_picture as picture
from app.config import get_settings
from app.shortform import kept, look, states

KEY = "finish"
DRAFT, CONFIRMED, HIGH = "draft", "confirmed", "high"
LOOKS = (picture.DOLL,)  # 이 차례를 쓰는 그림 느낌
SHOWN = (models.SF_RENDER_QUEUED, models.SF_RENDERING, models.SF_FINAL_REVIEW, models.SF_APPROVED)
LABELS = {DRAFT: "저화질 초안", CONFIRMED: "고화질 만드는 중", HIGH: "고화질"}


def of(sf: models.Shortform) -> str:
    """지금 단계. 이 차례를 쓰지 않는 편은 빈 값."""
    found = (sf.options or {}).get(KEY)
    stage = found.get("stage") if isinstance(found, dict) else ""
    return stage if stage in LABELS else ""


def uses(sf: models.Shortform) -> bool:
    return (picture.DOLL if look.is_doll(sf) else look.for_drawing(sf)) in LOOKS


def _put(sf: models.Shortform, stage: str) -> None:
    kept.put(sf, KEY, {"stage": stage} if stage else None)


def start(sf: models.Shortform) -> None:
    """[영상 만들기]로 장면 길이가 정해졌다: 이 차례를 쓰는 느낌이면 초안부터, 아니면(느낌을 바꿨으면) 예전처럼. 고화질까지 만든 뒤 장면 몇 개만
    고쳤으면(글과 목소리가 그대로) 고화질에 머문다: 그 장면만 고화질로 다시 만들면 된다. 전체를 다시 만들었으면 본 적 없는 영상이라 초안부터."""
    _put(sf, "" if not uses(sf) else HIGH if of(sf) == HIGH and _same_words(sf) and _some_seen(sf) else DRAFT)


def _same_words(sf: models.Shortform) -> bool:
    before = kept.undo(sf)
    return bool(before) and str((before.get("voice") or {}).get("path") or "") == (sf.voice_path or "") \
        and [s.get("text") for s in before["scenes"]] == [s.get("text") for s in sf.scenes or []]


def _some_seen(sf: models.Shortform) -> bool:
    """AI가 만든 장면 가운데 보던 영상의 것이 하나라도 남아 있는가(AI가 만든 것이 없으면 참)."""
    from app.shortform import jobs

    made, before = [a for a in jobs.live_assets(sf).values() if a.ai_generated], kept.undo(sf).get("assets") or {}
    return not made or any(str(a.id) in before for a in made)


def high(sf: models.Shortform) -> bool:
    """지금 만드는 영상이 고화질인가."""
    return of(sf) in (CONFIRMED, HIGH)


def rendered(sf: models.Shortform) -> None:
    """새 영상을 저장하는 커밋에서 부른다."""
    stage = of(sf)
    if stage:
        _put(sf, HIGH if stage == CONFIRMED else stage)


def returnable(sf: models.Shortform) -> None:
    """영상 확인에서 장면 하나를 고쳐 다시 만든다: 못 만들면 보고 있던 영상으로 돌아가게 적어 둔다(undo.keep을 먼저 부른 뒤에)."""
    if stage := of(sf):
        kept.put(sf, KEY, {"stage": stage, "back": True})


def failed(session: Session, sf: models.Shortform, message: str) -> bool:
    """고화질이나 고친 장면을 만들지 못했다: 보고 있던 영상(그대로 있다)의 영상 확인으로 돌아간다. 돌아갈 영상이 없으면 False."""
    from app.shortform import jobs, undo

    if not sf.video_path or not (Path(get_settings().upload_dir) / sf.video_path).is_file():
        return False
    if leave_high(session, sf):
        jobs.files_after_commit(session, stale=undo.release(sf))
    elif ((sf.options or {}).get(KEY) or {}).get("back") and kept.undo(sf):
        jobs.files_after_commit(session, stale=undo.put_back(session, sf))
    else:
        return False
    sf.error = message
    return True


def leave_high(session: Session, sf: models.Shortform) -> bool:
    """고화질로 만들던 것을 멈추고 보던 초안의 영상 확인으로(실패했거나 사용자가 그만뒀다). 확정은 아무것도 바꾸지 않으므로 되살릴 것이 없고,
    그려 둔 고화질 장면은 남아 다시 누르면 이어서 만든다. 고화질로 만드는 중이 아니면 False."""
    from app.shortform import motion

    if of(sf) != CONFIRMED or sf.status not in (models.SF_RENDER_QUEUED, models.SF_RENDERING):
        return False
    run = motion.open_run(session, sf.id)
    if run is not None:
        motion.close(session, run, "고화질로 만들기를 그만뒀어요")
    _put(sf, DRAFT)
    states.restore(sf, models.SF_FINAL_REVIEW)
    sf.error = ""
    return True


def confirm_refusal(sf: models.Shortform) -> str:
    """[고화질로 만들기]를 할 수 없는 까닭. 비면 할 수 있다."""
    if of(sf) == HIGH:
        return "이미 고화질로 만든 영상이에요"
    if sf.status != models.SF_FINAL_REVIEW or of(sf) != DRAFT:
        return f"지금 상태({states.label(sf.status)})에서는 고화질로 만들 수 없어요. 저화질 초안을 본 뒤에 눌러 주세요"
    return ""


def confirm(sf: models.Shortform) -> None:
    """확정: 초안과 같은 내용을 고화질로 만든다(상태 옮기기와 장면 다시 그리기는 부르는 쪽)."""
    _put(sf, CONFIRMED)


def approval_refusal(sf: models.Shortform) -> str:
    """최종 승인을 막는 까닭. 비면 승인할 수 있다."""
    return "저화질 초안은 최종 승인할 수 없어요. [고화질로 만들기]를 누르고 고화질 영상을 확인한 뒤 승인해 주세요" if of(sf) in (DRAFT, CONFIRMED) else ""


def view(sf: models.Shortform) -> dict | None:
    """화면용 {stage, label, can_confirm, can_approve}. stage는 지금 만들고 있거나 보고 있는 영상의 단계(영상 전이면 빈 값). 이 차례를 쓰지
    않는 편은 None."""
    stage = of(sf) if sf.status in SHOWN else ""
    if not stage:
        return {"stage": "", "label": "", "can_confirm": False, "can_approve": False} if sf.scenes and uses(sf) else None
    reviewing = sf.status == models.SF_FINAL_REVIEW
    return {"stage": stage, "label": LABELS[stage], "can_confirm": not confirm_refusal(sf), "can_approve": reviewing and not approval_refusal(sf)}
