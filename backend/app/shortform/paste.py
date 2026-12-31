"""써 둔 대본을 글자 그대로 붙여 넣기(이슈 #211). 한 줄이 장면 하나다.

- 나누기(parse): 빈 줄은 건너뛰고 줄 앞의 번호("1.", "1)", "①")와 양끝 공백만 뗀다. 그 밖의 글자는 바꾸지 않는다. 줄이 길거나 줄 수가
  맞지 않으면 자르거나 나누지 않고 ValueError(어느 줄이 몇 자인지). 상한은 AI가 쓸 때와 같다(limits.TEXT_MAX, 장면 수는 분위기마다).
- 붙여 넣기(put): 누르는 순간 붙여 넣은 줄이 지금 대본이 된다. 대본이 있던 편이면 그 대본은 다른 다시 쓰기와 똑같이 이전 대본으로 남는다.
- 채우기(queue → jobs.ScriptStep → save): 이어서 워커가 Claude를 불러 말하는 이·그림 지시 같은 것만 붙인다(paste_fill.py). 실패하거나
  (로그인·한도도) 사람이 그만두면 대본은 그대로 대본 확인에 있고 까닭과 [다시 하기]를 보인다. 다 채우기 전에는 승인할 수 없다(blocker):
  그림 지시가 비어 있고, 담백하게는 확인할 이름도 아직 모른다.
- 표시는 대본에 딸린 research["pasted"] = {"filled", "error"}다. 치워 두고 되돌리면 따라가고, 새로 쓴 대본에는 없다.
- 확인: 조사한 사실이 없다. 병맛은 실제 이름만 막고, 담백하게는 숫자와 이름이 모두 노랑이라 하나씩 [직접 확인함]을 눌러야 승인된다
  (factcheck.compare의 pasted). 사람이 쓴 글이라 본보기를 베꼈다는 검사는 하지 않는다(review._wished).
"""

import re
import uuid

from sqlalchemy.orm import Session

from app import models
from app.ai import shortform as writer
from app.clips.scenes import plain_text, text_len
from app.shortform import jobs, kept, limits, look, mood, paste_fill, providers, review, rewrite, states, undo
from app.timeutil import now as _now

KEY = "pasted"
CHANGE = "fill"  # options["rewrite"]["change"]: 붙여 넣은 대본에 그림 지시를 채우는 중
TEXT_LIMIT = 20000  # 받는 글 전체(줄마다의 상한은 parse가 줄 번호와 함께 말한다)
SHOWN = 12  # 거절 까닭에 보일 줄의 앞부분 글자 수
TOLD = 5  # 한 번에 말할 긴 줄 수
FILLING = "그림 지시 채우는 중"
STOPPED = "그림 지시 채우기를 그만뒀어요."
BLOCKED = "장면마다 그림 지시와 말하는 이를 아직 채우지 못했어요"

_EDGE = " \t\u200b\ufeff"
_NUMBER = re.compile(r"(?:\d{1,2}[.)](?![\d.)])|[①-⑳㉑-㉟])\s*")  # "1.5배"·"10.26"·"1..."은 번호가 아니다


# ---------- 줄 나누기 ----------

def _strip(line: str) -> str:
    before = None
    while line != before:
        before, line = line, line.strip().strip(_EDGE)
    return line


def split_lines(text: str) -> list[str]:
    lines = (_strip(line) for line in str(text or "").replace("\x00", "").splitlines())
    return [line for line in (_strip(_NUMBER.sub("", line, count=1) if _NUMBER.match(line) else line) for line in lines) if line]


def scenes_range(mood_: str) -> tuple[int, int]:
    return limits.SCENES_MIN, mood.SCENES[1] if mood_ == mood.ABSURD else limits.SCENES_MAX


def parse(text: str, mood_: str) -> list[str]:
    """붙여 넣은 글 → 장면 글들. 맞지 않으면 ValueError(자르거나 합치지 않는다). 줄 번호는 빈 줄을 빼고 센다(= 장면 번호)."""
    lines = split_lines(text)
    if not lines:
        raise ValueError("대본을 붙여 넣어 주세요")
    told = []
    long = [(n, line) for n, line in enumerate(lines, start=1) if text_len(line) > limits.TEXT_MAX]
    for n, line in long[:TOLD]:
        told.append(f"{n}번째 줄(“{plain_text(line)[:SHOWN]}…”)이 {text_len(line)}자예요.")
    if len(long) > TOLD:
        told.append(f"긴 줄이 {len(long) - TOLD}개 더 있어요.")
    if long:
        told.append(f"한 줄에 {limits.TEXT_MAX}자까지 넣을 수 있어요.")
    if blank := [str(n) for n, line in enumerate(lines, start=1) if not text_len(line)]:
        told.append(f"{', '.join(blank)}번째 줄에 읽을 글이 없어요.")
    low, high = scenes_range(mood_)
    if not low <= len(lines) <= high:
        told.append(f"지금 {len(lines)}줄이에요. {mood.LABELS[mood_]}는 {low}~{high}줄까지 넣을 수 있어요." if mood_ == mood.PLAIN else
                    f"지금 {len(lines)}줄이에요. {mood.LABELS[mood_]}은 {low}~{high}줄까지 넣을 수 있어요.")
    if told:
        raise ValueError(" ".join(told))
    return lines


def _title(title: str, lines: list[str]) -> str:
    title = " ".join(str(title or "").split())
    if len(title) > rewrite.TITLE_MAX:
        raise ValueError(f"제목은 {rewrite.TITLE_MAX}자까지예요(지금 {len(title)}자)")
    return title or plain_text(lines[0])[:rewrite.TITLE_MAX]


# ---------- 상태 ----------

def of(sf: models.Shortform) -> dict:
    """붙여 넣은 대본이면 그 표시, 아니면 빈 값."""
    found = (sf.research or {}).get(KEY)
    return found if isinstance(found, dict) and sf.scenes else {}


def filling(sf: models.Shortform) -> bool:
    return rewrite.marker(sf).get("change") == CHANGE


def view(sf: models.Shortform) -> dict | None:
    found = of(sf)
    return {"filled": bool(found.get("filled")), "filling": filling(sf), "error": str(found.get("error") or "")} if found else None


def _note(sf: models.Shortform, **values) -> None:
    sf.research = {**(sf.research or {}), KEY: {**of(sf), **values}}


# ---------- 붙여 넣기 ----------

def _scenes(lines: list[str]) -> list[dict]:
    return [{"n": n, "text": line, "claim_ids": [], "names": [], "visual": {}, "seconds": writer.scene_seconds(line)}
            for n, line in enumerate(lines, start=1)]


def put(session: Session, sf: models.Shortform, text: str, title: str, mood_: str) -> None:
    """붙여 넣은 줄을 지금 대본으로 바꾸고 채우기를 줄에 세운다. sf는 새 편, 주제를 고르던 편, 대본이 있는 편. 커밋은 부르는 쪽이.
    할 수 없는 상태면 StateError, 글이나 제목이 맞지 않으면 ValueError(아무것도 바꾸지 않는다)."""
    first = not sf.scenes
    if first:
        reason = "" if sf.status in states.TOPIC_STAGE else f"지금 상태({states.label(sf.status)})에서는 대본을 붙여 넣을 수 없어요"
    else:
        reason = rewrite.refusal(sf) or rewrite.full(sf)
    if reason:
        raise states.StateError(reason)
    lines = parse(text, mood_)
    title = _title(title, lines)
    research = {KEY: {"filled": False, "error": ""}, kept.HAND_KEY: True, **({mood.KEY: mood_} if mood_ == mood.ABSURD else {})}
    if first:
        sf.scenes, sf.research, sf.candidates = _scenes(lines), research, []
        sf.seed = sf.topic = sf.title = title
        sf.angle = ""
        mood.put(sf, mood_)
        sf.topic_approved_at = _now()
    else:
        _replace(session, sf, _scenes(lines), research)
        if title != sf.title:
            sf.topic = sf.title = title
    review.recheck(sf)
    queue(sf)


def _replace(session: Session, sf: models.Shortform, scenes: list[dict], research: dict) -> None:
    """지금 대본은 이전 대본 자리로(rewrite.finish와 같다). 치워 두는 것에 지금 제목이 적히므로 새 제목은 그 뒤에 넣는다."""
    from app.shortform import narration

    undo.keep(sf)
    stale, fresh = narration.gather(session, sf, scenes)
    pushed = rewrite.previous(sf)
    rewrite._swap(sf, scenes, research, {"id": uuid.uuid4().hex[:12]})
    stale += rewrite.push_out(sf, pushed)
    if sf.status != models.SF_SCRIPT_REVIEW:
        states.move(sf, models.SF_SCRIPT_REVIEW)
    jobs.files_after_commit(session, stale=kept.unused(sf, stale), fresh=fresh)


# ---------- 채우기 ----------

def queue(sf: models.Shortform) -> None:
    """채우기를 대본 줄에 세운다. 끝나든 못 하든 대본 확인으로 온다."""
    states.move(sf, models.SF_SCRIPT_QUEUED)
    kept.put(sf, rewrite.REWRITE_KEY, {"hook": "", "from": models.SF_SCRIPT_REVIEW, "error": "", "change": CHANGE, "id": uuid.uuid4().hex[:12]})
    _note(sf, error="")
    sf.error = ""


def again(sf: models.Shortform) -> None:
    """[다시 하기]: 지금 문장 그대로 다시 채운다."""
    if filling(sf):
        raise states.StateError("이미 채우고 있어요")
    if sf.status != models.SF_SCRIPT_REVIEW or not of(sf) or of(sf).get("filled"):
        raise states.StateError("채울 대본이 없어요")
    queue(sf)


def halt(session: Session, sf: models.Shortform, error: str = STOPPED) -> None:
    """채우지 못했거나 그만뒀다: 붙여 넣은 대본 그대로 대본 확인으로. 까닭은 [다시 하기] 옆에 보인다."""
    rewrite.stop(session, sf, "")
    _note(sf, error=error)


def job(sf: models.Shortform) -> paste_fill.FillJob:
    return paste_fill.FillJob(mood.written(sf), sf.topic, sf.title, [str(scene.get("text") or "") for scene in sf.scenes or []],
                              dict(rewrite.writer_options(sf)), not providers.image_off_reason(), mood.previous_episode(sf),
                              str(rewrite.marker(sf).get("id") or ""))


def current(sf: models.Shortform, data) -> bool:
    """이 답을 부른 그 채우기가 아직 이 편의 일인가(그만두고 다른 글을 붙여 넣었으면 아니다)."""
    return isinstance(data, paste_fill.FillJob) and filling(sf) and rewrite.marker(sf).get("id") == data.id


def save(sf: models.Shortform, result: dict) -> None:
    """채운 것을 붙인다. 사람이 그사이 고른 강조 색은 둔다."""
    sf.scenes = [{**scene, **({"accent": old["accent"]} if old.get("accent") else {})} for scene, old in zip(result["scenes"], sf.scenes or [])]
    sf.research = {**(sf.research or {}), "story": result["story"]}
    _note(sf, filled=True, error="")
    look.suggest(sf, result["look"])
    kept.put(sf, rewrite.REWRITE_KEY, None)
    states.move(sf, models.SF_SCRIPT_REVIEW)
    sf.error = ""
    review.recheck(sf)


def blocker(sf: models.Shortform) -> str:
    """대본 승인을 막는 까닭: 아직 다 채우지 못했다. 비면 막지 않는다."""
    return BLOCKED if of(sf) and not of(sf).get("filled") else ""
