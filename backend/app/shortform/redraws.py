"""한 편에서 AI가 스스로 다시 그리는 장면 수의 상한(이슈 #160). 비슷한 장면 줄이기(similar, picture_review)·움직임에 맞춰 다시 그리기(motion)·
완성본 검수의 스스로 고치기(final, self_fix)가 한 바구니를 나눠 쓴다. 그림 한 장마다 하는 검수(걸리면 한 번 다시, 약한 장면 두 장)는 따로 센다.

options["redraws"]에 {script, scenes: {까닭: [장면 번호]}}로 적는다. 대본을 다시 승인하면(script가 달라지면) 새로 센다. DB 칸을 늘리지 않고,
[돌아가기 취소]로 되돌려도 줄지 않는다(같은 장면을 끝없이 다시 그리지 않게)."""

from sqlalchemy.orm import Session

from app import models
from app.shortform import jobs, providers
from app.timeutil import as_utc

KEY = "redraws"
SIMILAR, MOTION, FINAL = "similar", "motion", "final"
TOTAL_MAX = 5
REVEALED = "속이 드러나는 그림"  # 그림은 못 바꿔도 움직임은 다시 정할 수 있다
EACH_MAX = {SIMILAR: 2, MOTION: 2, FINAL: 2}


def script_of(sf: models.Shortform) -> str:
    """지금 대본의 표식(승인 ②를 한 때). 한 편에 한 번만 하는 일이 어느 대본에서 한 것인지 적을 때 쓴다."""
    return as_utc(sf.script_approved_at).isoformat() if sf.script_approved_at else ""


def _scenes(sf: models.Shortform) -> dict[str, list[int]]:
    found = (sf.options or {}).get(KEY)
    if not isinstance(found, dict) or found.get("script") != script_of(sf):
        return {}
    return {why: list(numbers) for why, numbers in (found.get("scenes") or {}).items()}


def left(sf: models.Shortform, why: str) -> int:
    """이 까닭으로 더 다시 그릴 수 있는 장면 수."""
    scenes = _scenes(sf)
    return max(0, min(EACH_MAX[why] - len(scenes.get(why) or []), TOTAL_MAX - sum(map(len, scenes.values()))))


def used(sf: models.Shortform, n: int) -> bool:
    """이 장면은 이미 한 번 다시 그렸는가(까닭이 무엇이든 한 장면에 한 번만)."""
    return any(n in numbers for numbers in _scenes(sf).values())


def count(sf: models.Shortform, why: str, n: int) -> None:
    scenes = _scenes(sf)
    scenes[why] = [*(scenes.get(why) or []), n]
    sf.options = {**(sf.options or {}), KEY: {"script": script_of(sf), "scenes": scenes}}


def untouchable(sf: models.Shortform, n: int) -> str:
    """스스로 다시 그리면 안 되는 그림이면 까닭: 사용자가 올린 것, 속 그림과 짝인 것(앞을 바꾸면 속까지 다시 만들어야 한다)."""
    asset = jobs.live_assets(sf).get(n)
    if asset is None or asset.status != models.SF_ASSET_DONE or not asset.ai_generated \
            or asset.kind not in (models.SF_ASSET_GEN_IMAGE, models.SF_ASSET_CARD):
        return "직접 올린 그림"
    if asset.kind == models.SF_ASSET_CARD and not jobs.card_background(sf, asset):
        return "그림 없는 글자 카드"
    after = jobs.live_afters(sf).get(n)
    if after is not None and after.status != models.SF_ASSET_FAILED:
        return REVEALED
    return ""


def refusal(session: Session, sf: models.Shortform, n: int, why: str) -> str:
    """이 장면을 지금 다시 그릴 수 없는 까닭. 비면 그려도 된다(예산 잠금은 부르는 쪽 커밋에 풀린다)."""
    if reason := untouchable(sf, n):
        return reason
    if used(sf, n):
        return "이미 한 번 다시 그린 장면"
    if not left(sf, why):
        return "한 편에 다시 그리는 장면 수를 다 씀"
    return providers.image_off_reason() or jobs._locked_spend_reason(session, providers.image_estimate_usd())
