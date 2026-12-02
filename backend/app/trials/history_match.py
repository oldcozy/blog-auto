"""결과 확인: 연결기가 읽어 온 응모 내역 줄을 앱 카드에 맞추고 반영한다(2026-12-02 checks.py에서 그대로 옮김).

맞추는 순서와 반영 규칙은 checks.py 맨 위 설명과 docs/tasks/trials-after.md. 예전 이름(`checks._match`, `checks.ingest` 등)은
checks가 다시 내보낸다. 제목 닮음 기준(MIN_SCORE·MARGIN·score)은 dedupe.py의 것을 쓴다.
"""

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.timeutil import kst_date as _kst_day
from app.trials import check_common, dedupe
from app.trials.check_common import AFTER_STATUSES, _mode
from app.trials.picks import _event_id, _one_line
from app.trials.schemas import (
    KST, MAX_OPTIONS_CHARS, loose_title, musinsa_product_url, parse_announce, parse_review_due,
)


RESULTS = ("selected", "not_selected", "pending", "unknown")
RESULT_LABELS = {"selected": "당첨", "not_selected": "미당첨", "pending": "발표 전", "unknown": "확인 못 함"}


def _norm(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


HISTORY_URL = "https://www.musinsa.com/preuser/history"
# 응모 내역에서 가져온 줄의 탭 → 앱 상태(앱 밖에서 신청한 것도 앱 개수를 무신사와 맞추려고 가져온다)
IMPORT_STATUS = {"selected": models.TRIAL_SELECTED, "not_selected": models.TRIAL_NOT_SELECTED,
                 "pending": models.TRIAL_APPLIED}


def _history_key(raw: dict) -> str:
    """응모 내역 줄의 고유값: 신청 번호(/preuser/history/<번호>)가 있으면 그것, 없으면 신청일+상품명."""
    history = str(raw.get("history_id") or "").strip()
    if history.isdigit():
        return f"history-{history}"
    title = _norm(raw.get("title"))
    if not title:
        return ""
    day = str(raw.get("applied_date") or "").strip()[:10]
    digest = hashlib.sha1(title.encode()).hexdigest()[:12]
    return f"history-{day}-{digest}"


def _numbered_key(key: str) -> bool:
    """신청 번호로 만든 키(history-<번호>)는 줄마다 달라 겹치지 않는다. 신청일+상품명 키만 겹칠 수 있다."""
    return key.removeprefix("history-").isdigit()


def _history_number(raw: dict) -> str:
    """응모 내역 줄의 신청 번호(숫자만). 없으면 빈 값."""
    history = str(raw.get("history_id") or "").strip()
    return history if history.isdigit() and len(history) <= 20 else ""


def _linked_elsewhere(trial: models.Trial, number: str) -> bool:
    """이 카드가 이미 다른 신청 번호의 응모 내역 줄과 이어져 있는지(그러면 이 줄의 짝이 아니다)."""
    return bool(number and trial.history_id and trial.history_id != number)


def _key_family(session: Session, owner_id: int | None, key: str) -> list[models.Trial]:
    """같은 신청일+상품명 키의 카드들: 첫 줄은 예전과 같은 키, 같은 날 같은 상품의 둘째 줄부터 '<키>-2', '<키>-3'…
    (11-19 admin: 같은 날 같은 상품 두 줄이 한 키로 합쳐져 210줄 → 209개). 만든 순서대로."""
    rows = session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        (models.Trial.source_key == key) | models.Trial.source_key.like(key + "-%"),
    ).order_by(models.Trial.id).with_for_update()).all()
    return [t for t in rows if t.source_key == key or re.fullmatch(re.escape(key) + r"-\d+", t.source_key)]


def _free_key(session: Session, owner_id: int | None, key: str) -> str:
    """새로 가져올 줄의 키: 예전 키가 비어 있으면 그대로, 아니면 비어 있는 '<키>-N'(N≥2)."""
    if _numbered_key(key):
        return key
    taken = {t.source_key for t in _key_family(session, owner_id, key)}
    if key not in taken:
        return key
    n = 2
    while f"{key}-{n}" in taken:
        n += 1
    return f"{key}-{n}"


def _import(session: Session, owner_id: int | None, raw: dict, result: str) -> models.Trial | None:
    """앱에 없던 응모 내역 줄을 체험단으로 만든다. 발표 결과를 모르는 줄은 가져오지 않는다."""
    status = IMPORT_STATUS.get(result)
    key = _history_key(raw)
    title = _one_line(raw.get("title"), 300)
    if status is None or not key or not title:
        return None
    key = _free_key(session, owner_id, key)
    history = str(raw.get("history_id") or "").strip()
    applied = parse_announce(raw.get("applied_date")) if raw.get("applied_date") else None
    trial = models.Trial(
        owner_id=owner_id, source=models.TRIAL_SOURCE_MUSINSA, source_key=key[:200],
        url=f"{HISTORY_URL}/{history}" if history.isdigit() else HISTORY_URL,
        title=title, options=_one_line(raw.get("option"), 200), status=status, history_id=_history_number(raw),
        applied_at=applied or check_common.now(), announce_at=parse_announce(raw.get("announce_at")),
        note="무신사 응모 내역에서 가져옴(앱 밖에서 신청)",
    )
    session.add(trial)
    session.flush()
    return trial


def _match(session: Session, owner_id: int | None, raw: dict, used: set[int] | None = None) -> models.Trial | None:
    """신청 번호(전에 맞춘 카드의 history_id) → trial_id → event_id(source_key) → 응모 내역 고유값(가져온 줄) → 제목 정확 일치 순.
    그 주인의 체험단만. 다른 신청 번호와 이미 이어진 카드는 이 줄의 짝으로 고르지 않는다.

    used: 이번 확인에서 이미 다른 줄에 맞춘 카드 번호. 신청일+상품명 키·제목으로 맞출 때는 이 카드를 건너뛴다
    (같은 날 같은 상품 두 줄이 한 카드에 붙지 않게)."""
    used = used if used is not None else set()
    # 신청 번호를 이미 아는 카드(전에 맞춘 카드, 인계 기록 18)가 가장 확실하다. Aside에 넘기는 목록에서 빠진 카드도 맞는다
    number = _history_number(raw)
    if number:
        trial = session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.history_id == number,
        ).order_by(models.Trial.id).with_for_update()).first()
        if trial is not None:
            return trial
    trial_id = raw.get("trial_id")
    if isinstance(trial_id, str) and trial_id.strip().isdigit():
        trial_id = int(trial_id.strip())
    if isinstance(trial_id, int) and not isinstance(trial_id, bool):
        trial = session.get(models.Trial, trial_id, with_for_update=True)
        if trial is not None and trial.owner_id == owner_id and not _linked_elsewhere(trial, number):
            return trial
    event = _event_id(raw)
    if event:
        trial = session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
            models.Trial.source_key == event,
        ).with_for_update()).first()
        if trial is not None and not _linked_elsewhere(trial, number):
            return trial
    key = _history_key(raw)
    if key and _numbered_key(key):
        trial = session.scalars(select(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
            models.Trial.source_key == key,
        ).with_for_update()).first()
        if trial is not None:
            return trial
    elif key:
        # 같은 키 묶음(<키>, <키>-2…) 중 이번에 아직 안 맞춘 카드. 결과가 같은 상태인 카드를 먼저
        family = [t for t in _key_family(session, owner_id, key) if t.id not in used]
        status = IMPORT_STATUS.get(raw.get("result"))
        trial = next((t for t in family if t.status == status), family[0] if family else None)
        if trial is not None:
            return trial
    title = _norm(raw.get("title"))
    if not title:
        return None
    same = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.title == title,
    ).order_by(models.Trial.id.desc()).with_for_update()) if t.id not in used and not _linked_elsewhere(t, number)]
    day = _applied_day(raw.get("applied_date"))
    if day is not None:
        # 신청일을 알면 그날 신청한 것만(같은 상품이 다시 열린 체험단의 응모가 예전 회차 카드에 붙지 않게, T8).
        # 신청일 기록이 없는 것은 아직 결과 전(신청함·확인 중)일 때만
        for trial in same:
            if trial.applied_at is not None and _kst_day(trial.applied_at) == day:
                return trial
        found = next((t for t in same if t.applied_at is None and t.status in TITLE_OPEN), None)
        return found if found is not None else _loose_match(session, owner_id, raw, day, used)
    # 신청일을 모르면 결과 전(신청함·확인 중)을 먼저, 그다음 최근 것(예전과 같음)
    return next((t for t in same if t.status in TITLE_OPEN), same[0] if same else None)


def _loose_match(session: Session, owner_id: int | None, raw: dict, day, used: set[int] = frozenset()) -> models.Trial | None:
    """정확한 제목이 없을 때 마지막 맞추기: 신청일이 같은 날이고 느슨한 제목이 같은 무신사 체험단 하나(T-full).
    둘 이상이면 옵션까지 같은 것 하나만. 그래도 애매하면 맞추지 않는다(다른 카드에 붙이는 것보다 가져오기가 낫다)."""
    title = loose_title(raw.get("title"))
    if not title:
        return None
    start = datetime.combine(day, datetime.min.time(), KST).astimezone(timezone.utc)
    rows = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        models.Trial.applied_at >= start - timedelta(hours=1), models.Trial.applied_at < start + timedelta(days=1, hours=1),
    ).with_for_update()) if t.applied_at is not None and _kst_day(t.applied_at) == day and loose_title(t.title) == title
            and not _linked_elsewhere(t, _history_number(raw))]
    if len(rows) > 1:
        option = loose_title(raw.get("option"))
        rows = [t for t in rows if option and loose_title(t.options) == option]
    # 애매함은 이번에 맞춘 카드까지 넣어 판단하고, 이미 다른 줄에 맞춘 카드에는 붙이지 않는다
    rows = [t for t in rows if t.id not in used]
    return rows[0] if len(rows) == 1 else None


TITLE_OPEN = (models.TRIAL_APPLIED, models.TRIAL_APPLYING)


def _applied_day(raw: Any):
    """응모 내역 카드의 신청일("YYYY-MM-DD") → 날짜. 못 읽으면 None."""
    try:
        return datetime.strptime(str(raw or "").strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


# 제목 닮음으로 맞출 때 응모 내역 결과별로 허용하는 앱 카드 상태(다른 결과를 이미 가진 카드에는 붙이지 않는다)
# ('신청 진행 중' 카드는 결과 반영 규칙(ingest)이 상태를 바꾸지 않으므로 후보에서 뺀다. 그런 카드는 dedupe.py로 정리)
FUZZY_STATUSES = {
    "pending": (models.TRIAL_APPLIED,),
    "not_selected": (models.TRIAL_APPLIED, models.TRIAL_NOT_SELECTED),
    "selected": (models.TRIAL_APPLIED, models.TRIAL_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED),
}


def _fuzzy_matches(session: Session, owner_id: int | None, rows: list[dict], used: set[int]) -> dict[int, models.Trial]:
    """정확히 못 맞춘 줄 → 앱으로 신청한 카드(체험단 번호 키), 제목 닮음으로(2026-11-25, 인계 기록 17-6).

    응모 내역 제목은 브랜드가 빠지거나 모델 번호·[꾸밈]이 붙어 앱 카드 제목과 글자가 달라 예전에는 새 카드로 가져와
    중복이 생겼다(11-25 seul 28·admin 7). 중복 정리(`dedupe.py`)와 같은 기준: 같은 신청일(한국 날짜), 닮음 MIN_SCORE 이상,
    2등보다 MARGIN 이상 앞서고 그 카드에도 이 줄이 1등(다른 줄이 MARGIN 안으로 따라오지 않음). 이번 확인에서 이미 맞춘 카드,
    응모 내역에서 가져온 카드(history-)는 후보가 아니다. 애매하면 맞추지 않는다(가져오기가 다른 카드에 붙이는 것보다 낫다).
    돌려주는 값: rows의 번호 → 카드."""
    cards = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        ~models.Trial.source_key.startswith(dedupe.HISTORY_PREFIX),
        models.Trial.history_id == "",  # 이미 다른 응모 내역 줄과 이어진 카드는 닮음 후보가 아니다
    ).with_for_update()) if t.id not in used]
    scores: dict[int, list[tuple[float, models.Trial]]] = {}
    for index, raw in enumerate(rows):
        day, allowed = _applied_day(raw.get("applied_date")), FUZZY_STATUSES.get(raw.get("result"), ())
        title = _norm(raw.get("title"))
        if day is None or not title or not allowed:
            continue
        same_day = [t for t in cards if t.status in allowed and t.applied_at is not None and _kst_day(t.applied_at) == day]
        found = sorted(((dedupe.score(title, t.title), t) for t in same_day), key=lambda x: -x[0])
        if found:
            scores[index] = found
    return _unique_best(scores)


def _unique_best(scores: dict[int, list[tuple[float, models.Trial]]]) -> dict[int, models.Trial]:
    """줄마다 닮음 순 카드 목록 → 확실한 짝만: 1등이 MIN_SCORE 이상, 2등보다 MARGIN 이상 앞서고, 그 카드에 다른 줄이
    MARGIN 안으로 따라오지 않는 것(`dedupe.py`와 같은 엄격함)."""
    matched: dict[int, models.Trial] = {}
    taken: set[int] = set()
    for index, found in scores.items():
        top, trial = found[0]
        second = found[1][0] if len(found) > 1 else 0.0
        if top < dedupe.MIN_SCORE or top - second < dedupe.MARGIN or trial.id in taken:
            continue
        rivals = [s for other, f in scores.items() if other != index for s, t in f if t.id == trial.id]
        if any(s > top - dedupe.MARGIN for s in rivals):
            continue
        matched[index] = trial
        taken.add(trial.id)
    return matched


# [앱에서 신청함]을 깜빡했을 수 있는 카드: 후보·신청 예정·신청 실패(이 카드들에 [앱에서 신청함] 버튼이 있다)
CANDIDATE_STATUSES = (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_FAILED)


def _candidate_matches(session: Session, owner_id: int | None, rows: list[dict], used: set[int]) -> dict[int, models.Trial]:
    """남은 줄 → [앱에서 신청함]을 안 누른 후보 카드, 제목 닮음으로(2026-11-25 A안, 무신사 신청이 앱 전용).

    후보에는 신청일이 없으므로 같은 신청일 대신: 카드가 응모 내역 신청일(한국 날짜) 이전에 만들어졌고, 마감을 알면 마감이
    신청일보다 앞서지 않은 것만(같은 상품이 다시 열린 회차의 새 후보에 예전 응모가 붙지 않게). 엄격함은 `_fuzzy_matches`와 같다."""
    cards = [t for t in session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        models.Trial.status.in_(CANDIDATE_STATUSES),
        ~models.Trial.source_key.startswith(dedupe.HISTORY_PREFIX),
        models.Trial.history_id == "",  # 이미 다른 응모 내역 줄과 이어진 카드는 닮음 후보가 아니다
    ).with_for_update()) if t.id not in used]
    if not cards:
        return {}
    scores: dict[int, list[tuple[float, models.Trial]]] = {}
    for index, raw in enumerate(rows):
        day, title = _applied_day(raw.get("applied_date")), _norm(raw.get("title"))
        if day is None or not title or raw.get("result") not in FUZZY_STATUSES:
            continue
        fits = [t for t in cards if _kst_day(t.created_at) <= day
                and (t.apply_end is None or _kst_day(t.apply_end) >= day)]
        found = sorted(((dedupe.score(title, t.title), t) for t in fits), key=lambda x: -x[0])
        if found:
            scores[index] = found
    return _unique_best(scores)


def _adopt_candidate(trial: models.Trial, raw: dict) -> None:
    """후보 카드를 응모 내역 줄의 신청으로: 신청함 + 응모 내역의 신청일(결과는 ingest가 이어서 반영)."""
    trial.status = models.TRIAL_APPLIED
    trial.applied_at = parse_announce(raw.get("applied_date")) or check_common.now()
    note = "무신사 앱에서 신청(결과 확인이 응모 내역으로 신청함 표시)"
    if note not in (trial.note or ""):
        trial.note = ((trial.note or "").rstrip() + "\n" + note).strip()


def _free_cards(session: Session, owner_id: int | None) -> list[models.Trial]:
    """신청 번호를 아직 모르는(history_id 빈 칸) 앱 카드: 응모 내역의 어느 줄과도 아직 이어지지 않은 신청."""
    return list(session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
        ~models.Trial.source_key.startswith(dedupe.HISTORY_PREFIX),
        models.Trial.history_id == "", models.Trial.applied_at.is_not(None),
        models.Trial.status.in_((models.TRIAL_APPLIED, *AFTER_STATUSES)),
    ).order_by(models.Trial.id)))


def _pair_by_elimination(orphans: list[dict], free: list[models.Trial]) -> dict[int, models.Trial]:
    """full 전용: 날마다 못 맞춘 줄 수와 남은 카드 수가 같으면 그날은 남은 것끼리 짝이다(세 탭을 끝까지 읽었으므로).
    줄·카드가 여럿이면 제목 닮음 높은 순으로 하나씩 잇는다(결과가 맞지 않는 상태의 카드와는 잇지 않는다).
    돌려주는 값: orphans의 번호 → 카드."""
    rows_by_day: dict[Any, list[int]] = {}
    for index, raw in enumerate(orphans):
        day = _applied_day(raw.get("applied_date"))
        if day is not None:
            rows_by_day.setdefault(day, []).append(index)
    plan: dict[int, models.Trial] = {}
    for day, indexes in rows_by_day.items():
        cards = [t for t in free if _kst_day(t.applied_at) == day]
        if len(cards) != len(indexes):
            continue
        pairs = sorted(((dedupe.score(_norm(orphans[i].get("title")), t.title), i, t) for i in indexes for t in cards
                        if t.status in FUZZY_STATUSES.get(orphans[i].get("result"), ())),
                       key=lambda x: (-x[0], x[1], x[2].id))
        taken: set[int] = set()
        for _, index, trial in pairs:
            if index not in plan and trial.id not in taken:
                plan[index] = trial
                taken.add(trial.id)
    return plan


def _settle_orphans(session: Session, check: models.TrialCheck, orphans: list[dict], used: set[int],
                    summary: dict, read_all: bool = False) -> list[tuple[dict, models.Trial]]:
    """어떤 방법으로도 못 맞춘 줄 처리. 원칙: 앱에 같은 날 짝이 될 수 있는 카드가 남아 있으면 새 카드를 만들지 않는다.

    중복이 반복된 원인(인계 기록 18, 2026-11-25 admin 12장·11-26 seul 59장·admin 2장): 응모 내역 제목은 영어·다른
    표기라(`Throat Latch Trench Coat` ↔ `스루우 래치 트렌치 코트`) Aside가 trial_id를 주지 않으면 서버의 닮음 맞추기도
    자주 실패하는데, Aside가 받는 앱 카드 목록은 한도(incremental 60장, 명령줄 길이)로 잘리고, 못 맞춘 줄은 무조건
    '앱에 없던 카드'로 만들었다. 이제 같은 날 아직 번호가 없는(=짝을 못 찾은) 앱 카드가 있으면:
    - full(세 탭을 끝까지 읽음)에서 그날 못 맞춘 줄 수와 남은 카드 수가 같으면 남은 것끼리 잇는다(`_pair_by_elimination`).
    - 그 밖에는 새 카드를 만들지 않고 미룬다(held). 결과 메시지·개수 불일치 메일로 드러나고 `dedupe.py --pair`로 잇는다.
    같은 날 남은 카드가 없을 때만 앱 밖에서 신청한 것으로 보고 가져온다.
    read_all: 세 탭을 끝까지 읽은 결과(full, 예전 연결기가 full처럼 읽은 sync). 그때만 남은 것끼리 잇는다
    (sync는 차이만 읽어 그날 줄이 다 오지 않는다)."""
    free = [t for t in _free_cards(session, check.owner_id) if t.id not in used]
    plan = _pair_by_elimination(orphans, free) if read_all else {}
    out: list[tuple[dict, models.Trial]] = []
    for index, raw in enumerate(orphans):
        # 앞에서 가져온 줄과 같은 신청 번호가 또 오면 그 카드에 붙인다(같은 키로 두 번 만들지 않게)
        trial = _match(session, check.owner_id, raw, used)
        if trial is None and (trial := plan.get(index)) is not None and trial.id not in used:
            summary["paired"] += 1
        elif trial is None:
            day, allowed = _applied_day(raw.get("applied_date")), FUZZY_STATUSES.get(raw.get("result"), ())
            if day is not None and any(t.id not in used and t.status in allowed and _kst_day(t.applied_at) == day
                                       for t in free):
                summary["held"] += 1
                continue
            trial = _import(session, check.owner_id, raw, raw["result"])
            if trial is None:
                summary["unmatched"] += 1
                continue
            summary["imported"] += 1
        used.add(trial.id)
        out.append((raw, trial))
    return out


def ingest(session: Session, check: models.TrialCheck, items: list[Any], read_all: bool | None = None) -> dict:
    """읽어 온 줄을 체험단에 반영한다. 돌려주는 값은 개수 요약.

    1차: 정확히 맞출 수 있는 줄(trial_id·체험단 번호·신청 번호·제목). 2차: 남은 줄을 제목 닮음으로 앱 카드에 맞추고
    (`_fuzzy_matches`), 후보 카드에 맞추고, 그래도 없으면 `_settle_orphans`(같은 날 남은 카드가 없을 때만 가져옴).
    1차를 먼저 끝내야 정확한 짝이 있는 카드를 닮음이 가로채지 않는다.
    read_all: 세 탭을 끝까지 읽었는지(없으면 작업 mode가 full인지로 정한다)."""
    if read_all is None:
        read_all = _mode(check) == "full"
    summary = {"selected": 0, "not_selected": 0, "pending": 0, "unknown": 0, "unmatched": 0, "invalid": 0, "updated": 0,
               "to_selected": 0, "to_not_selected": 0, "imported": 0, "fuzzy": 0,
               "from_candidate": 0, "held": 0, "paired": 0, "win_read": 0, "due_filled": 0, "image_filled": 0}
    checked_at = check_common.now()
    used: set[int] = set()  # 이번 확인에서 이미 맞춘 카드(같은 날 같은 상품 두 줄을 한 카드에 붙이지 않게)
    matched: list[tuple[dict, models.Trial]] = []
    left: list[dict] = []
    for raw in items:
        if not isinstance(raw, dict) or raw.get("result") not in RESULTS:
            summary["invalid"] += 1
            continue
        trial = _match(session, check.owner_id, raw, used)
        if trial is None:
            left.append(raw)
            continue
        used.add(trial.id)
        matched.append((raw, trial))
    fuzzy = _fuzzy_matches(session, check.owner_id, left, used)
    used |= {t.id for t in fuzzy.values()}  # 남은 줄의 다시 맞추기·가져오기가 닮음으로 맞춘 카드에 붙지 않게
    rest = [i for i in range(len(left)) if i not in fuzzy]
    found = _candidate_matches(session, check.owner_id, [left[i] for i in rest], used)
    candidates = {rest[i]: t for i, t in found.items()}
    used |= {t.id for t in candidates.values()}
    orphans: list[dict] = []
    for index, raw in enumerate(left):
        trial = fuzzy.get(index)
        if trial is not None:
            summary["fuzzy"] += 1
        elif (trial := candidates.get(index)) is not None:
            _adopt_candidate(trial, raw)
            summary["from_candidate"] += 1
        else:
            orphans.append(raw)
            continue
        matched.append((raw, trial))
    matched += _settle_orphans(session, check, orphans, used, summary, read_all)
    linked = {t.history_id for _, t in matched if t.history_id}
    for raw, trial in matched:
        result = raw["result"]
        summary[result] += 1
        # 맞춘 카드에 신청 번호를 남겨 다음 확인부터 번호로 바로 맞춘다(인계 기록 18). 이미 다른 번호가 있으면 그대로
        number = _history_number(raw)
        if number and not trial.history_id and number not in linked:
            trial.history_id = number
            linked.add(number)
        # 응모 내역 카드의 발표일로 빈 발표일만 채운다(이미 있으면 그대로)
        if trial.announce_at is None:
            announce = parse_announce(raw.get("announce_at"))
            if announce is not None:
                trial.announce_at = announce
        # 당첨 카드의 후기 마감('26.12.07까지 후기 등록 필수'). 읽은 값이 있을 때만 바꾸고 빈 값으로 덮지 않는다
        # (docs/tasks/musinsa-trial-review.md). 연도 없는 날짜는 확인 시각 기준 가장 가까운 앞날
        review_due = parse_review_due(raw.get("review_due"), checked_at)
        if review_due is not None:
            if trial.review_due_at is None:
                summary["due_filled"] += 1
            trial.review_due_at = review_due
        if raw.get("tab") == "당첨" and result == "selected":
            summary["win_read"] += 1
            if _fill_from_win(trial, raw):
                summary["image_filled"] += 1
        if result in ("selected", "not_selected") and trial.status == models.TRIAL_APPLIED:
            trial.status = models.TRIAL_SELECTED if result == "selected" else models.TRIAL_NOT_SELECTED
            summary["updated"] += 1
            summary["to_" + result] += 1
        trial.result_checked_at = checked_at
        trial.result_note = _one_line(raw.get("note"), 500) or RESULT_LABELS[result]
    return summary


def _fill_from_win(trial: models.Trial, raw: dict) -> bool:
    """당첨 탭 카드에서 상품 이미지와 무신사가 정한 옵션을 채운다(docs/tasks/musinsa-trial-review.md).
    이미지는 상품 번호를 알 수 있는 goods_img 주소일 때만, 지금 값이 비었거나 goods_img가 아닐 때만 바꾼다.
    옵션은 당첨이 정해졌으니 신청 우선순위 문구 대신 실제 옵션으로 바꾼다. 빈 값으로는 덮지 않는다.
    사진 주소를 새로 채웠으면 True."""
    image = str(raw.get("image_url") or "").strip()
    filled = False
    if (len(image) <= 1000 and image.startswith("https://") and musinsa_product_url(image)
            and not musinsa_product_url(trial.image_url)):
        trial.image_url = image
        filled = True
    option = _one_line(raw.get("option"), MAX_OPTIONS_CHARS)
    if option:
        trial.options = option
    return filled
