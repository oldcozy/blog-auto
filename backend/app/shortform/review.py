"""승인 ② 전에 보는 것(설계 5·6절): 사실 색(초록·노랑·빨강)과 그림 준비, 예상 값.

사실 색 계산(출처 열어 보기·코드 대조·다른 모델)은 이슈 #2가 research.claims[].color에 채운다. 여기서는 그 값으로 잠금만 정한다:
빨강이 하나라도 있으면 잠금, 노랑은 사람이 하나씩 [직접 확인함](confirmed)을 눌러야, 색이 없는(검증 안 된) 사실도 잠금.
"""

from app import models
from app.shortform import budget, jobs, providers

GREEN, YELLOW, RED = "green", "yellow", "red"


def claims(sf: models.Shortform) -> list[dict]:
    return [c for c in ((sf.research or {}).get("claims") or []) if isinstance(c, dict)]


def script_blockers(sf: models.Shortform) -> list[str]:
    """승인 ②를 막는 까닭(사람이 읽는 말). 비면 승인할 수 있다."""
    reasons = []
    if not sf.scenes:
        reasons.append("대본이 없어요")
    items = claims(sf)
    red = sum(1 for c in items if c.get("color") == RED)
    yellow = sum(1 for c in items if c.get("color") == YELLOW and not c.get("confirmed"))
    unchecked = sum(1 for c in items if c.get("color") not in (GREEN, YELLOW, RED))
    if red:
        reasons.append(f"빨강 사실이 {red}개 있어요. 문장을 고치거나 사실을 빼거나 다시 조사해 주세요")
    if yellow:
        reasons.append(f"노랑 사실 {yellow}개를 직접 확인해 주세요")
    if unchecked:
        reasons.append(f"검증하지 않은 사실이 {unchecked}개 있어요")
    if jobs.wanted_gen_images(sf):
        off = providers.image_off_reason()
        if off:
            reasons.append(off)
    return reasons


def estimate_usd(sf: models.Shortform) -> float:
    """승인 ② 뒤에 들 값(달러): 만들 AI 그림 + AI 음성(고른 경우). 올린 그림·글자 카드·목소리 파일은 0원."""
    usd = len(jobs.wanted_gen_images(sf)) * providers.image_estimate_usd()
    if jobs.voice_mode(sf) == jobs.VOICE_AI:
        usd += providers.tts_estimate_usd(jobs.narration(sf))
    return round(usd, 6)


def estimate_krw(sf: models.Shortform) -> int:
    return budget.usd_to_krw(estimate_usd(sf))
