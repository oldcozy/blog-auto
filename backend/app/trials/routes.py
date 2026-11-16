"""/api/trials: 체험단 등록·가져오기, 상태 바꾸기(일괄 포함), 일괄 신청 지시문, 결과 기록, 설정, 새로 고침.

로그인 잠금은 main.py의 미들웨어가 /api/* 전체에 건다. 고정 경로(settings, import, bulk, apply, results,
refresh)는 /{trial_id} 경로보다 먼저 등록한다(trial_id가 int라 섞이지 않지만 순서도 지킨다).

돌려주는 체험단에는 규칙으로 계산한 category, planned_option, verdict, verdict_reason이 붙는다(rules.annotate).
"""

import hashlib
import logging
import re
import urllib.parse
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import models
from app.db import get_session
from app.trials import aside, rules, sources
from app.trials import settings as trial_settings
from app.trials.schemas import (
    BULK_STATUSES,
    ApplyIn,
    ApplyOut,
    BulkIn,
    BulkOut,
    ImportIn,
    ImportOut,
    RefreshOut,
    ResultIn,
    ResultsIn,
    ResultsOut,
    TrialCreate,
    TrialOut,
    TrialSettingsIn,
    TrialSettingsOut,
    TrialUpdate,
)

logger = logging.getLogger("app")
router = APIRouter(prefix="/api/trials", tags=["trials"])

# 일괄 신청할 수 있는 상태
APPLYABLE = (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_FAILED, models.TRIAL_APPLYING)
# 신청 결과(신청함/실패)를 기록할 수 있는 상태. 선정 이후로 넘어간 것은 옛 보고로 되돌리지 않는다
RESULTABLE = APPLYABLE + (models.TRIAL_APPLIED,)
SOURCE_KEY_MAX = 200
MAX_URL_CHARS = 1000

# 무신사 체험단 주소: 호스트가 www/m.musinsa.com이고 경로에 /preuser/events/<숫자>가 있으면 무신사 체험단으로 본다.
# 서버는 이 주소를 읽지 않는다(robots.txt 금지). 정리한 주소와 번호만 저장한다.
MUSINSA_HOSTS = ("www.musinsa.com", "m.musinsa.com", "musinsa.com")
_MUSINSA_EVENT = re.compile(r"/preuser/events/(\d{1,18})(?:/|$)")
MUSINSA_EVENT_URL = "https://www.musinsa.com/preuser/events/{}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize(raw: str) -> str:
    """http(s) 주소만 받는다. 스킴·호스트는 소문자로, '#' 뒤는 버린다. 틀리면 ValueError(화면에 보일 문구)."""
    try:
        url = urllib.parse.urlsplit(raw.strip())
        port = url.port
    except ValueError as exc:
        raise ValueError("주소 형식이 틀려요") from exc
    scheme = url.scheme.lower()
    if scheme not in ("http", "https") or not url.hostname:
        raise ValueError("http:// 또는 https:// 로 시작하는 주소를 넣어 주세요")
    if any(ch.isspace() for ch in raw.strip()):
        raise ValueError("주소에 띄어쓰기가 있어요. 주소만 붙여 넣어 주세요")
    netloc = url.hostname.lower() + (f":{port}" if port else "")
    return urllib.parse.urlunsplit((scheme, netloc, url.path or "/", url.query, ""))


def normalize_url(raw: str) -> str:
    try:
        return _normalize(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def manual_key(url: str) -> str:
    """직접 등록한 체험단의 source_key: 정규화한 주소(200자를 넘으면 해시)."""
    if len(url) <= SOURCE_KEY_MAX:
        return url
    return "sha256:" + hashlib.sha256(url.encode()).hexdigest()


def identify(raw: str) -> tuple[str, str, str]:
    """주소에서 (source, source_key, 정리한 url). 무신사 체험단이면 이벤트 번호로, 그 외는 manual 규칙.

    틀린 주소는 ValueError.
    """
    url = _normalize(raw)
    parts = urllib.parse.urlsplit(url)
    if parts.hostname in MUSINSA_HOSTS and (match := _MUSINSA_EVENT.search(parts.path)):
        event_id = str(int(match.group(1)))  # 앞의 0 정리
        return models.TRIAL_SOURCE_MUSINSA, event_id, MUSINSA_EVENT_URL.format(event_id)
    if len(url) > MAX_URL_CHARS:
        raise ValueError("주소가 너무 길어요")
    return models.TRIAL_SOURCE_MANUAL, manual_key(url), url


def _find(session: Session, source: str, key: str, url: str, lock: bool = False) -> models.Trial | None:
    query = select(models.Trial).where(
        or_(models.Trial.url == url, (models.Trial.source == source) & (models.Trial.source_key == key))
    )
    if lock:
        query = query.with_for_update()
    return session.scalars(query.order_by(models.Trial.id)).first()


def _default_title(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip("/")
    return f"{parts.hostname}{path}"[:80]


def _is_placeholder_title(trial: models.Trial) -> bool:
    """제목을 못 받아 주소로 채워 둔 제목인지(가져오기가 제목을 채워도 되는지)."""
    title = (trial.title or "").strip()
    return not title or title in (_default_title(trial.url), trial.url)


def _one_line(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


def _image_url(raw: str) -> str:
    """http(s) 이미지 주소만 남긴다("//"로 시작하면 https). 아니면 빈 값."""
    value = (raw or "").strip()
    if value.startswith("//"):
        value = "https:" + value
    if not value.lower().startswith(("http://", "https://")) or any(ch.isspace() for ch in value):
        return ""
    return value if len(value) <= 1000 else ""


def _out(session: Session, trial: models.Trial) -> TrialOut:
    return rules.annotate(trial, rules.load_context(session))


def _outs(session: Session, trials: list[models.Trial]) -> list[TrialOut]:
    return rules.annotate_all(trials, rules.load_context(session))


def _get(session: Session, trial_id: int, lock: bool = False) -> models.Trial:
    trial = session.get(models.Trial, trial_id, with_for_update=lock)
    if trial is None:
        raise HTTPException(404, "체험단을 찾지 못했어요")
    return trial


def _mark(trial: models.Trial, ok: bool, detail: str) -> None:
    if ok:
        trial.status = models.TRIAL_APPLIED
        trial.applied_at = _now()
        trial.last_error = ""
    else:
        trial.status = models.TRIAL_FAILED
        trial.last_error = detail.strip() or "신청하지 못했어요"


@router.get("", response_model=list[TrialOut])
def list_trials(
    status: str | None = Query(None, description="쉼표로 구분한 상태. 생략하면 skipped 빼고 전부"),
    session: Session = Depends(get_session),
) -> list[TrialOut]:
    query = select(models.Trial)
    if status:
        wanted = [part.strip() for part in status.split(",") if part.strip()]
        unknown = [part for part in wanted if part not in models.TRIAL_STATUSES]
        if unknown:
            raise HTTPException(422, f"모르는 상태예요: {', '.join(unknown)}")
        query = query.where(models.Trial.status.in_(wanted))
    else:
        query = query.where(models.Trial.status != models.TRIAL_SKIPPED)
    # 마감 빠른 순(마감 모름은 뒤), 같으면 최근 등록 먼저
    query = query.order_by(models.Trial.apply_end.is_(None), models.Trial.apply_end, models.Trial.id.desc())
    return _outs(session, list(session.scalars(query)))


@router.post("", status_code=201, response_model=TrialOut)
def create_trial(data: TrialCreate, session: Session = Depends(get_session)) -> TrialOut:
    try:
        source, key, url = identify(data.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if _find(session, source, key, url) is not None:
        raise HTTPException(409, "이미 등록한 주소예요")
    trial = models.Trial(
        source=source,
        source_key=key,
        url=url,
        title=data.title.strip() or _default_title(url),
        brand="",
        image_url="",
        option_hint="",
        status=models.TRIAL_NEW,
        options=data.options.strip(),
        note="",
        last_error="",
    )
    session.add(trial)
    session.commit()
    return _out(session, trial)


@router.get("/settings", response_model=TrialSettingsOut)
def get_settings(session: Session = Depends(get_session)) -> models.TrialSettings:
    row = trial_settings.get_row(session)
    session.commit()
    return row


@router.put("/settings", response_model=TrialSettingsOut)
def put_settings(data: TrialSettingsIn, session: Session = Depends(get_session)) -> models.TrialSettings:
    row = trial_settings.get_row(session, lock=True)
    if data.default_options is not None:
        row.default_options = data.default_options.strip()
    if data.rules is not None:
        row.rules = data.rules.model_dump()
    if data.auto_refresh is not None:
        row.auto_refresh = data.auto_refresh
    if data.refresh_minutes is not None:
        row.refresh_minutes = data.refresh_minutes
    if data.apply_consent is not None:
        row.apply_consent = data.apply_consent
    if data.delivery_request is not None:
        row.delivery_request = data.delivery_request
    session.commit()
    return row


@router.post("/import", response_model=ImportOut)
def import_trials(data: ImportIn, session: Session = Depends(get_session)) -> dict:
    """북마크릿(또는 붙여 넣은 링크)으로 받은 체험단을 넣는다. 서버는 그 주소를 읽지 않는다.

    이미 있으면 비어 있는 제목·브랜드·이미지만 채운다(updated). 상태·옵션·메모는 건드리지 않는다.
    바꿀 것이 없거나 같은 요청 안에서 겹치면 skipped. 주소가 틀린 항목은 errors에 문구로.
    """
    added = updated = skipped = 0
    errors: list[str] = []
    for number, item in enumerate(data.items, start=1):
        try:
            source, key, url = identify(item.url)
        except ValueError as exc:
            shown = _one_line(item.url, 80) or "(빈 주소)"
            errors.append(f"{number}번째 {shown}: {exc}")
            continue
        title = _one_line(item.title, 300)
        brand = _one_line(item.brand, 200)
        image_url = _image_url(item.image_url)
        trial = _find(session, source, key, url, lock=True)
        if trial is None:
            session.add(
                models.Trial(
                    source=source, source_key=key, url=url, title=title or _default_title(url), brand=brand,
                    image_url=image_url, option_hint="", status=models.TRIAL_NEW, options="", note="",
                    last_error="",
                )
            )
            session.flush()  # 같은 요청 안의 중복도 찾게
            added += 1
            continue
        changed = False
        if title and _is_placeholder_title(trial):
            trial.title, changed = title, True
        if brand and not trial.brand:
            trial.brand, changed = brand, True
        if image_url and not trial.image_url:
            trial.image_url, changed = image_url, True
        if changed:
            updated += 1
        else:
            skipped += 1
    session.commit()
    logger.info(
        "trials imported: %d added, %d updated, %d skipped, %d errors", added, updated, skipped, len(errors),
        extra={"job_id": "trials", "stage": "import"},
    )
    return {"added": added, "updated": updated, "skipped": skipped, "errors": errors}


@router.post("/bulk", response_model=BulkOut)
def bulk_status(data: BulkIn, session: Session = Depends(get_session)) -> dict:
    """여러 체험단의 상태를 한꺼번에 바꾼다. 새로 올라옴·신청 예정·관심 없음 사이에서만."""
    trials = [_get(session, trial_id, lock=True) for trial_id in data.ids]
    blocked = [trial for trial in trials if trial.status not in BULK_STATUSES]
    if blocked:
        names = ", ".join(f"#{trial.id}({trial.status})" for trial in blocked)
        raise HTTPException(422, f"새로 올라옴·신청 예정·관심 없음 상태끼리만 한꺼번에 바꿀 수 있어요: {names}")
    for trial in trials:
        trial.status = data.status
    session.commit()
    return {"updated": _outs(session, trials)}


# 한꺼번에 지울 수 있는 상태: 아직 신청하지 않은 것만. 신청함·선정 이후 기록은 남긴다
CLEARABLE = (models.TRIAL_NEW, models.TRIAL_PLANNED, models.TRIAL_SKIPPED)


@router.post("/clear")
def clear_unapplied(session: Session = Depends(get_session)) -> dict:
    """가져온 목록 비우기: 신청 전(새로 올라옴·신청 예정·관심 없음) 체험단을 모두 지운다.

    신청 기록(신청 중·신청함·실패·선정 이후)은 남긴다. 진행 중인 실제 신청 묶음에 들어 있는 상품도 남긴다.
    지운 뒤 같은 목록을 다시 가져오면 새로 등록된다.
    """
    busy: set[int] = set()
    for job in session.scalars(select(models.TrialExecution).where(models.TrialExecution.active_slot == 1)):
        busy.update(int(item["trial_id"]) for item in job.items or [])
    targets = list(session.scalars(select(models.Trial).where(models.Trial.status.in_(CLEARABLE))))
    deleted = 0
    for trial in targets:
        if trial.id in busy:
            continue
        session.delete(trial)
        deleted += 1
    session.commit()
    kept = session.scalar(select(func.count()).select_from(models.Trial)) or 0
    logger.info("trials cleared: %d deleted", deleted, extra={"stage": "trials"})
    return {"deleted": deleted, "kept": kept}


@router.post("/apply", response_model=ApplyOut)
def apply(data: ApplyIn, session: Session = Depends(get_session)) -> dict:
    """고른 체험단을 '신청 중'으로 바꾸고 Aside 지시문을 만든다. 실제 신청은 Aside(사용자)가 한다.

    옵션 확인이 필요한 체험단은 지시문에 넣지 않고 상태도 바꾸지 않는다(skipped_ids).
    넣을 것이 하나도 없으면 instruction은 "".
    """
    trials = [_get(session, trial_id, lock=True) for trial_id in data.ids]
    blocked = [trial for trial in trials if trial.status not in APPLYABLE]
    if blocked:
        names = ", ".join(f"#{trial.id}({trial.status})" for trial in blocked)
        raise HTTPException(422, f"새로 올라옴·신청 예정·신청 중·실패 상태만 신청할 수 있어요: {names}")
    context = rules.load_context(session)
    chosen: list[tuple[models.Trial, str]] = []
    skipped_ids: list[int] = []
    for trial in trials:
        plan = rules.make_plan(trial, context.rules, context.default_options)
        if plan.needs_check:
            skipped_ids.append(trial.id)
        else:
            chosen.append((trial, plan.text))
    for trial, _ in chosen:
        trial.status = models.TRIAL_APPLYING
        trial.last_error = ""
    instruction = aside.build_instruction(chosen) if chosen else ""
    session.commit()
    logger.info(
        "trials apply instruction built for %d (skipped %d)", len(chosen), len(skipped_ids),
        extra={"job_id": "trials", "stage": "apply"},
    )
    return {
        "instruction": instruction,
        "trials": rules.annotate_all([trial for trial, _ in chosen], context),
        "skipped_ids": skipped_ids,
    }


@router.post("/results", response_model=ResultsOut)
def paste_results(data: ResultsIn, session: Session = Depends(get_session)) -> dict:
    """Aside가 돌려준 결과 보고를 읽어 상태를 바꾼다. 형식에 맞지 않거나 해당 체험단이 없으면 unmatched."""
    unmatched: list[str] = []
    updated: dict[int, models.Trial] = {}
    for line, parsed in aside.scan_results(data.text):
        if parsed is None:
            unmatched.append(line)
            continue
        trial_id, ok, detail = parsed
        trial = session.get(models.Trial, trial_id, with_for_update=True)
        if trial is None or trial.status not in RESULTABLE:
            unmatched.append(line)
            continue
        _mark(trial, ok, detail)
        if ok and detail:
            result_note = f"신청 결과: {detail}"
            if result_note not in trial.note:
                trial.note = f"{trial.note.rstrip()}\n{result_note}".strip()
        updated[trial.id] = trial
    session.commit()
    return {"updated": _outs(session, list(updated.values())), "unmatched": unmatched}


@router.post("/refresh", response_model=RefreshOut)
def refresh(session: Session = Depends(get_session)) -> dict:
    """자동 갱신 어댑터를 지금 한 번 돌린다."""
    added, error = sources.run_refresh(session)
    return {"added": added, "error": error}


@router.patch("/{trial_id}", response_model=TrialOut)
def update_trial(trial_id: int, changes: TrialUpdate, session: Session = Depends(get_session)) -> TrialOut:
    trial = _get(session, trial_id, lock=True)
    if changes.title is not None:
        trial.title = changes.title.strip()
    if changes.options is not None:
        trial.options = changes.options.strip()
    if changes.note is not None:
        trial.note = changes.note.strip()
    if changes.status is not None and changes.status != trial.status:
        trial.status = changes.status
        if changes.status == models.TRIAL_APPLIED and trial.applied_at is None:
            trial.applied_at = _now()
    session.commit()
    return _out(session, trial)


@router.delete("/{trial_id}", status_code=204)
def delete_trial(trial_id: int, session: Session = Depends(get_session)) -> None:
    session.delete(_get(session, trial_id, lock=True))
    session.commit()


@router.post("/{trial_id}/result", response_model=TrialOut)
def mark_result(trial_id: int, data: ResultIn, session: Session = Depends(get_session)) -> TrialOut:
    """신청 결과를 손으로 표시한다(신청함 또는 실패 + 이유)."""
    trial = _get(session, trial_id, lock=True)
    _mark(trial, data.ok, data.error)
    session.commit()
    return _out(session, trial)
