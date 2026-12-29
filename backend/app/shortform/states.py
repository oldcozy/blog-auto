"""숏폼 상태 바꾸기 규칙(설계 3-4·5절). 상태 값은 app/models.py의 SF_*.

- 앞으로 가는 길은 FORWARD 표에 있는 것만. 사람 단계(HUMAN)로 되돌아가는 것은 그보다 뒤 어디서든(하는 중이면 워커 결과를 버린다).
- 승인 ①(topic_approved_at)이 없으면 조사 뒤 상태에, 승인 ②(script_approved_at)가 없으면 그림 이후 상태(돈이 들 수 있는
  assets_*·voice_*)에, 승인 ③(final_approved_at)이 없으면 approved에 들어가지 못한다.
- 사람 단계에 들어가면 그 단계와 그 뒤의 승인을 지운다(대본을 다시 보게 되면 ②가 풀리고, 그림·목소리로 돌아가면 ③이 풀린다).
- 그만두기(cancelled)는 approved와 cancelled 밖 어디서든. 다시 열지 않는다.
- [되돌리기](API /back, back())는 완성(approved)·그만둔 편에서 할 수 없다(409, #84). 그림·목소리를 바꾸는 것(#75·#80)과 같은 정책.
  하나만 다르다(#159): [다시 조사하고 대본 쓰기]는 완성한 편에서도 되고, 새 대본이 될 때까지 완성 그대로다(rewrite.start_research).
- 주제는 사용자가 떠오른 것마다 한 줄로 넣는 것이 기본 길이다(12-21 사용자 결정): 만들면서 [시작] = 승인 ① → 바로 research_queued.
  AI 주제 후보(topic_queued → topic_working → topic_wait)는 고를 수 있는 길이고, 후보를 기다리는 중에도 직접 쓴 주제로 시작할 수 있다.
"""

from datetime import datetime

from app import models
from app.shortform import mood
from app.timeutil import now as _now

S = models
QUEUED_TO_WORKING = {
    S.SF_TOPIC_QUEUED: S.SF_TOPIC_WORKING,
    S.SF_RESEARCH_QUEUED: S.SF_RESEARCHING,
    S.SF_SCRIPT_QUEUED: S.SF_SCRIPTING,
    S.SF_CHECK_QUEUED: S.SF_CHECKING,
    S.SF_ASSETS_QUEUED: S.SF_ASSETS_WORKING,
    S.SF_VOICE_QUEUED: S.SF_VOICE_WORKING,
    S.SF_RENDER_QUEUED: S.SF_RENDERING,
}
WORKING_TO_QUEUED = {working: queued for queued, working in QUEUED_TO_WORKING.items()}
QUEUED = tuple(QUEUED_TO_WORKING)
WORKING = tuple(WORKING_TO_QUEUED)
HUMAN = (S.SF_TOPIC_WAIT, S.SF_SCRIPT_REVIEW, S.SF_VOICE_WAIT, S.SF_FINAL_REVIEW)

# 하는 중 → 잘 끝나면 / 실패하면(바로 앞의 사람 단계, 설계 3-4)
DONE_NEXT = {
    S.SF_TOPIC_WORKING: S.SF_TOPIC_WAIT,
    S.SF_RESEARCHING: S.SF_SCRIPT_QUEUED,
    S.SF_SCRIPTING: S.SF_CHECK_QUEUED,
    S.SF_CHECKING: S.SF_SCRIPT_REVIEW,
    S.SF_ASSETS_WORKING: S.SF_VOICE_WAIT,  # 남은 그림이 있으면 assets_queued(한 번에 한 장)
    S.SF_VOICE_WORKING: S.SF_RENDER_QUEUED,
    S.SF_RENDERING: S.SF_FINAL_REVIEW,
}
FAIL_BACK = {
    S.SF_TOPIC_WORKING: S.SF_TOPIC_WAIT,
    S.SF_RESEARCHING: S.SF_TOPIC_WAIT,
    S.SF_SCRIPTING: S.SF_TOPIC_WAIT,
    S.SF_CHECKING: S.SF_TOPIC_WAIT,
    S.SF_ASSETS_WORKING: S.SF_VOICE_WAIT,
    S.SF_VOICE_WORKING: S.SF_VOICE_WAIT,
    S.SF_RENDERING: S.SF_VOICE_WAIT,
}

# 앞으로 가는 길(되돌리기·그만두기는 아래 규칙으로 따로)
FORWARD: dict[str, tuple[str, ...]] = {
    # 승인 ① 뒤: 담백하게는 조사로, 병맛(#180)은 조사 없이 바로 대본으로
    S.SF_TOPIC_QUEUED: (S.SF_TOPIC_WORKING, S.SF_RESEARCH_QUEUED, S.SF_SCRIPT_QUEUED),  # 후보를 기다리다 직접 쓴 주제로 시작(승인 ①)
    S.SF_TOPIC_WORKING: (S.SF_TOPIC_WAIT, S.SF_TOPIC_QUEUED, S.SF_RESEARCH_QUEUED, S.SF_SCRIPT_QUEUED),
    S.SF_TOPIC_WAIT: (S.SF_TOPIC_QUEUED, S.SF_RESEARCH_QUEUED, S.SF_SCRIPT_QUEUED),  # 후보 다시 받기 / 승인 ①
    S.SF_RESEARCH_QUEUED: (S.SF_RESEARCHING,),
    S.SF_RESEARCHING: (S.SF_SCRIPT_QUEUED, S.SF_RESEARCH_QUEUED),
    S.SF_SCRIPT_QUEUED: (S.SF_SCRIPTING,),
    S.SF_SCRIPTING: (S.SF_CHECK_QUEUED, S.SF_SCRIPT_QUEUED, S.SF_SCRIPT_REVIEW),  # 병맛은 사실 확인 없이 대본 확인으로(#180)
    S.SF_CHECK_QUEUED: (S.SF_CHECKING,),
    S.SF_CHECKING: (S.SF_SCRIPT_REVIEW, S.SF_CHECK_QUEUED),
    S.SF_SCRIPT_REVIEW: (S.SF_ASSETS_QUEUED, S.SF_RESEARCH_QUEUED, S.SF_SCRIPT_QUEUED),  # 승인 ② / 다시 조사 / 대본만 다시 쓰기(#142)
    S.SF_ASSETS_QUEUED: (S.SF_ASSETS_WORKING, S.SF_VOICE_WAIT),  # 인형 장면의 한 장은 노트북이 그려 워커를 거치지 않고 끝난다(이슈 #179)
    S.SF_ASSETS_WORKING: (S.SF_ASSETS_QUEUED, S.SF_VOICE_WAIT),
    # [영상 만들기] / 다시 그리기(이슈 #3) / 대본만 다시 쓰기 / 다시 조사하고 대본 쓰기(#159)
    S.SF_VOICE_WAIT: (S.SF_VOICE_QUEUED, S.SF_ASSETS_QUEUED, S.SF_SCRIPT_QUEUED, S.SF_RESEARCH_QUEUED),
    S.SF_VOICE_QUEUED: (S.SF_VOICE_WORKING,),
    S.SF_VOICE_WORKING: (S.SF_RENDER_QUEUED, S.SF_VOICE_QUEUED),
    S.SF_RENDER_QUEUED: (S.SF_RENDERING,),
    S.SF_RENDERING: (S.SF_FINAL_REVIEW, S.SF_RENDER_QUEUED),
    # 승인 ③ / [움직임 다시]·[움직임 빼기](목소리는 그대로, 이슈 #128) / 대본만 다시 쓰기 / 다시 조사하고 대본 쓰기
    S.SF_FINAL_REVIEW: (S.SF_APPROVED, S.SF_RENDER_QUEUED, S.SF_SCRIPT_QUEUED, S.SF_RESEARCH_QUEUED),
    # 완성한 편을 다시 여는 길은 다시 조사하고 대본 쓰기 하나(#159, 새 대본이 될 때까지 승인도 그대로). 병맛은 조사가 없어 바로 대본(#180)
    S.SF_APPROVED: (S.SF_RESEARCH_QUEUED, S.SF_SCRIPT_QUEUED),
    S.SF_CANCELLED: (),
}
_ORDER = {status: index for index, status in enumerate(S.SF_STATUSES) if status != S.SF_CANCELLED}
AFTER_TOPIC = tuple(s for s in _ORDER if _ORDER[s] >= _ORDER[S.SF_RESEARCH_QUEUED])  # 승인 ①이 있어야
AFTER_SCRIPT = tuple(s for s in _ORDER if _ORDER[s] >= _ORDER[S.SF_ASSETS_QUEUED])  # 승인 ②가 있어야(돈이 들 수 있다)
# 돈이 들 수 있는 상태(그림 생성·AI 음성, 2단계 생성 영상). AFTER_SCRIPT 안에 있다. 시험으로 고정한다
PAID = (S.SF_ASSETS_QUEUED, S.SF_ASSETS_WORKING, S.SF_VOICE_QUEUED, S.SF_VOICE_WORKING)

LABELS = {
    S.SF_TOPIC_QUEUED: "주제 후보 대기",
    S.SF_TOPIC_WORKING: "주제 후보 만드는 중",
    S.SF_TOPIC_WAIT: "주제 고르기",
    S.SF_RESEARCH_QUEUED: "조사 대기",
    S.SF_RESEARCHING: "조사하는 중",
    S.SF_SCRIPT_QUEUED: "대본 대기",
    S.SF_SCRIPTING: "대본 쓰는 중",
    S.SF_CHECK_QUEUED: "검증 대기",
    S.SF_CHECKING: "검증하는 중",
    S.SF_SCRIPT_REVIEW: "대본 확인",
    S.SF_ASSETS_QUEUED: "그림 대기",
    S.SF_ASSETS_WORKING: "그림 만드는 중",
    S.SF_VOICE_WAIT: "그림·목소리 고르기",
    S.SF_VOICE_QUEUED: "목소리 대기",
    S.SF_VOICE_WORKING: "목소리 맞추는 중",
    S.SF_RENDER_QUEUED: "영상 대기",
    S.SF_RENDERING: "영상 만드는 중",
    S.SF_FINAL_REVIEW: "영상 확인",
    S.SF_APPROVED: "완성",
    S.SF_CANCELLED: "그만둠",
}
# 화면의 "다음에 할 일" 배지(사람 차례일 때만)
NEXT_ACTION = {
    S.SF_TOPIC_WAIT: "주제 고르기",
    S.SF_SCRIPT_REVIEW: "대본 확인",
    S.SF_VOICE_WAIT: "그림·목소리 고르기",
    S.SF_FINAL_REVIEW: "영상 확인",
}
# 승인 ①(주제로 시작)을 누를 수 있는 상태: 주제 고르기, 그리고 AI 후보를 기다리는 중(직접 쓴 주제로 바로 시작)
TOPIC_STAGE = (S.SF_TOPIC_QUEUED, S.SF_TOPIC_WORKING, S.SF_TOPIC_WAIT)
# 되돌리기 목적지(API의 to 값)
BACK_TARGETS = {"topic": S.SF_TOPIC_WAIT, "script": S.SF_SCRIPT_REVIEW, "voice": S.SF_VOICE_WAIT}


class StateError(ValueError):
    """할 수 없는 상태 바꾸기. API는 409로 돌려준다. 문구는 사람이 읽는 말."""


def label(status: str) -> str:
    return LABELS.get(status, status)


def is_back(current: str, new: str) -> bool:
    return (new in HUMAN and current in _ORDER and current != new and _ORDER[new] < _ORDER[current])


def can_move(current: str, new: str) -> bool:
    if new == S.SF_CANCELLED:
        return current not in (S.SF_CANCELLED, S.SF_APPROVED)
    return new in FORWARD.get(current, ()) or is_back(current, new)


def back_refusal(sf: models.Shortform) -> str:
    """[되돌리기]를 할 수 없는 까닭. 비면 할 수 있다(어디로 갈 수 있는지는 move가 본다)."""
    if sf.status == S.SF_APPROVED:
        return "완성된 숏폼은 되돌릴 수 없어요"
    if sf.status == S.SF_CANCELLED:
        return "그만둔 숏폼은 되돌릴 수 없어요"
    return ""


def back(sf: models.Shortform, to: str) -> None:
    """[되돌리기]: 앞의 사람 단계(BACK_TARGETS의 값)로. 완성·그만둔 편이면 StateError."""
    reason = back_refusal(sf)
    target = BACK_TARGETS[to]
    if sf.status == S.SF_SCRIPTING and target == S.SF_SCRIPT_REVIEW:  # 병맛 대본을 다 쓴 워커만 가는 길이다(#180). 쓰는 중에는 돌아갈 대본이 없다(#183)
        reason = f"지금 상태({label(sf.status)})에서 '{label(target)}'(으)로 갈 수 없어요"
    if reason:
        raise StateError(reason)
    move(sf, target)


def gate_reason(sf: models.Shortform, new: str) -> str:
    """new에 들어가는 데 모자란 승인. 없으면 빈 문자열."""
    if new in AFTER_TOPIC and sf.topic_approved_at is None:
        return "주제를 먼저 승인해 주세요"
    if new in AFTER_SCRIPT and sf.script_approved_at is None:
        return "대본·사실을 먼저 승인해 주세요(승인 전에는 돈이 드는 단계로 가지 않아요)"
    if new == S.SF_APPROVED and sf.final_approved_at is None:
        return "영상을 먼저 확인해 주세요"
    return ""


def restore(sf: models.Shortform, to: str) -> None:
    """[대본만 다시 쓰기](#142)·[다시 조사]가 실패했거나 그만둠: 시작한 사람 단계(완성한 편이면 완성, #159)로 승인까지 그대로 돌아간다(예전 대본·그림·목소리·영상이 그대로 있다).
    FAIL_BACK대로 주제로 가면 멀쩡한 것을 두고 조사부터 다시 해야 한다. 보통 앞으로 가는 길이 아니라 FORWARD에 넣지 않는다."""
    if to not in (*HUMAN, S.SF_APPROVED) or not sf.scenes or gate_reason(sf, to):
        to = S.SF_SCRIPT_REVIEW if sf.scenes else S.SF_TOPIC_WAIT  # 여기까지 오지 않는다(시작할 때 승인·대본을 봤다)
    sf.status = to


def _clear_approvals(sf: models.Shortform, human: str) -> None:
    if human == S.SF_TOPIC_WAIT:
        sf.topic_approved_at = None
    if human in (S.SF_TOPIC_WAIT, S.SF_SCRIPT_REVIEW):
        sf.script_approved_at = None
    if human in HUMAN:
        sf.final_approved_at = None


def move(sf: models.Shortform, new: str) -> None:
    """상태를 바꾼다(커밋은 부르는 쪽이). 길이 없거나 승인이 모자라면 StateError."""
    current = sf.status
    if not can_move(current, new):
        raise StateError(f"지금 상태({label(current)})에서 '{label(new)}'(으)로 갈 수 없어요")
    if new in HUMAN:
        _clear_approvals(sf, new)
    reason = gate_reason(sf, new)
    if reason:
        raise StateError(reason)
    sf.status = new


def approve(sf: models.Shortform, which: str, when: datetime | None = None) -> None:
    """승인 ①(topic) ②(script) ③(final): 시각을 남기고 다음 상태로. 상태가 맞지 않으면 StateError(시각도 남기지 않는다)."""
    at, need, nxt = {
        "topic": ("topic_approved_at", TOPIC_STAGE, S.SF_SCRIPT_QUEUED if mood.wanted(sf) == mood.ABSURD else S.SF_RESEARCH_QUEUED),
        "script": ("script_approved_at", (S.SF_SCRIPT_REVIEW,), S.SF_ASSETS_QUEUED),
        "final": ("final_approved_at", (S.SF_FINAL_REVIEW,), S.SF_APPROVED),
    }[which]
    if sf.status not in need:
        raise StateError(f"지금 상태({label(sf.status)})에서는 승인할 수 없어요")
    if which == "final":
        from app.shortform import finish  # 초안 → 확정 → 고화질(이슈 #179): 저화질 초안은 승인하지 못한다(순환 피하기)

        if reason := finish.approval_refusal(sf):
            raise StateError(reason)
    setattr(sf, at, when or _now())
    move(sf, nxt)
