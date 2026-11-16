"""/api/trials: 체험단 등록, 상태 바꾸기, 일괄 신청 지시문, 결과 기록, 설정, 새로 고침.

로그인 잠금은 main.py의 미들웨어가 /api/* 전체에 건다. 고정 경로(settings, apply, results, refresh)는
/{trial_id} 경로보다 먼저 등록한다(trial_id가 int라 섞이지 않지만 순서도 지킨다).
"""

import hashlib
import logging
import urllib.parse
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import models
from app.db import get_session
from app.trials import aside, sources
from app.trials import settings as trial_settings
from app.trials.schemas import (
    ApplyIn,
    ApplyOut,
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


def _now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_url(raw: str) -> str:
    """http(s) 주소만 받는다. 스킴·호스트는 소문자로, '#' 뒤는 버린다."""
    url = urllib.parse.urlsplit(raw.strip())
    scheme = url.scheme.lower()
    if scheme not in ("http", "https") or not url.hostname:
        raise HTTPException(422, "http:// 또는 https:// 로 시작하는 주소를 넣어 주세요")
    if any(ch.isspace() for ch in raw.strip()):
        raise HTTPException(422, "주소에 띄어쓰기가 있어요. 주소만 붙여 넣어 주세요")
    netloc = url.hostname.lower() + (f":{url.port}" if url.port else "")
    return urllib.parse.urlunsplit((scheme, netloc, url.path or "/", url.query, ""))


def manual_key(url: str) -> str:
    """직접 등록한 체험단의 source_key: 정규화한 주소(200자를 넘으면 해시)."""
    if len(url) <= SOURCE_KEY_MAX:
        return url
    return "sha256:" + hashlib.sha256(url.encode()).hexdigest()


def _default_title(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip("/")
    return f"{parts.hostname}{path}"[:80]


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
) -> list[models.Trial]:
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
    return list(session.scalars(query))


@router.post("", status_code=201, response_model=TrialOut)
def create_trial(data: TrialCreate, session: Session = Depends(get_session)) -> models.Trial:
    url = normalize_url(data.url)
    if len(url) > 1000:
        raise HTTPException(422, "주소가 너무 길어요")
    key = manual_key(url)
    exists = session.scalars(
        select(models.Trial.id).where(
            or_(
                models.Trial.url == url,
                (models.Trial.source == models.TRIAL_SOURCE_MANUAL) & (models.Trial.source_key == key),
            )
        )
    ).first()
    if exists is not None:
        raise HTTPException(409, "이미 등록한 주소예요")
    trial = models.Trial(
        source=models.TRIAL_SOURCE_MANUAL,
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
    return trial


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
    if data.auto_refresh is not None:
        row.auto_refresh = data.auto_refresh
    if data.refresh_minutes is not None:
        row.refresh_minutes = data.refresh_minutes
    session.commit()
    return row


@router.post("/apply", response_model=ApplyOut)
def apply(data: ApplyIn, session: Session = Depends(get_session)) -> dict:
    """고른 체험단을 '신청 중'으로 바꾸고 Aside 지시문을 만든다. 실제 신청은 Aside(사용자)가 한다."""
    trials = [_get(session, trial_id, lock=True) for trial_id in data.ids]
    blocked = [trial for trial in trials if trial.status not in APPLYABLE]
    if blocked:
        names = ", ".join(f"#{trial.id}({trial.status})" for trial in blocked)
        raise HTTPException(422, f"새로 올라옴·신청 예정·신청 중·실패 상태만 신청할 수 있어요: {names}")
    default_options = trial_settings.get_row(session).default_options
    for trial in trials:
        trial.status = models.TRIAL_APPLYING
        trial.last_error = ""
    instruction = aside.build_instruction(trials, default_options)
    session.commit()
    logger.info("trials apply instruction built for %d", len(trials), extra={"job_id": "trials", "stage": "apply"})
    return {"instruction": instruction, "trials": trials}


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
    return {"updated": list(updated.values()), "unmatched": unmatched}


@router.post("/refresh", response_model=RefreshOut)
def refresh(session: Session = Depends(get_session)) -> dict:
    """자동 갱신 어댑터를 지금 한 번 돌린다."""
    added, error = sources.run_refresh(session)
    return {"added": added, "error": error}


@router.patch("/{trial_id}", response_model=TrialOut)
def update_trial(trial_id: int, changes: TrialUpdate, session: Session = Depends(get_session)) -> models.Trial:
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
    return trial


@router.delete("/{trial_id}", status_code=204)
def delete_trial(trial_id: int, session: Session = Depends(get_session)) -> None:
    session.delete(_get(session, trial_id, lock=True))
    session.commit()


@router.post("/{trial_id}/result", response_model=TrialOut)
def mark_result(trial_id: int, data: ResultIn, session: Session = Depends(get_session)) -> models.Trial:
    """신청 결과를 손으로 표시한다(신청함 또는 실패 + 이유)."""
    trial = _get(session, trial_id, lock=True)
    _mark(trial, data.ok, data.error)
    session.commit()
    return trial
