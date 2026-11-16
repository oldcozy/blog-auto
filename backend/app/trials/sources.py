"""체험단 자동 갱신 출처(어댑터)와 합치기.

서버는 로그인 없이 열리는 공개 페이지만 일반 HTTP로 읽는다(참고 블로그와 같은 방식: 타임아웃, 크기 제한,
호스트 허용 목록). 무신사·카카오 로그인 세션은 쓰지 않고 탐지 회피도 하지 않는다.

출처 주소는 아직 정해지지 않아 SOURCES는 비어 있다. 주소를 받으면 TrialSource를 구현한 어댑터를 만들어
SOURCES에 넣는다(예: "kakao_gift").
"""

import logging
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.trials import settings as trial_settings

logger = logging.getLogger("app")

NOT_CONFIGURED = "자동 갱신 출처가 아직 설정되지 않았어요"

FETCH_TIMEOUT_SECONDS = 15
MAX_PAGE_BYTES = 3 * 1024 * 1024
USER_AGENT = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Mobile Safari/537.36"


@dataclass
class FoundTrial:
    """어댑터가 공개 페이지에서 읽은 체험단 하나."""

    source_key: str
    url: str
    title: str
    brand: str = ""
    image_url: str = ""
    option_hint: str = ""
    apply_start: datetime | None = None
    apply_end: datetime | None = None
    announce_at: datetime | None = None


class TrialSource(Protocol):
    name: str

    def fetch(self) -> list[FoundTrial]: ...


# 등록된 어댑터. 지금은 비어 있다(출처 주소를 받으면 추가).
SOURCES: dict[str, TrialSource] = {}


class FetchError(ValueError):
    """공개 페이지를 읽지 못함. 메시지는 화면에 그대로 보인다."""


def fetch_public(url: str, allowed_hosts: set[str]) -> str:
    """허용한 호스트의 공개 페이지를 로그인 없이 읽는다. 어댑터가 쓴다."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in allowed_hosts:
        raise FetchError(f"허용하지 않은 주소예요: {host or url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            final_host = (urllib.parse.urlparse(response.geturl()).hostname or "").lower()
            if final_host not in allowed_hosts:
                raise FetchError(f"허용하지 않은 주소로 넘어갔어요: {final_host}")
            return response.read(MAX_PAGE_BYTES).decode("utf-8", errors="replace")
    except OSError as exc:
        raise FetchError(f"페이지를 불러오지 못했어요: {exc}") from exc


# 어댑터가 갱신하는 정보 칸. status, options, note 등 사용자가 바꾸는 칸은 건드리지 않는다
_INFO_LIMITS = {"url": 1000, "title": 300, "brand": 200, "image_url": 1000, "option_hint": 20000}
_DATE_FIELDS = ("apply_start", "apply_end", "announce_at")


def _info(found: FoundTrial) -> dict:
    values = {key: (getattr(found, key) or "").strip()[:limit] for key, limit in _INFO_LIMITS.items()}
    values.update({key: getattr(found, key) for key in _DATE_FIELDS})
    return values


def _merge(session: Session, source: str, found_list: list[FoundTrial]) -> int:
    """한 출처의 결과를 (source, source_key)로 합친다. 새로 넣은 개수를 돌려준다."""
    added = 0
    seen: set[str] = set()
    for found in found_list:
        key = (found.source_key or "").strip()[:200]
        if not key or key in seen:
            continue
        seen.add(key)
        values = _info(found)
        if not values["url"].startswith(("http://", "https://")):
            continue
        trial = session.scalars(
            select(models.Trial).where(models.Trial.source == source, models.Trial.source_key == key)
        ).first()
        if trial is None:
            session.add(
                models.Trial(
                    source=source, source_key=key, status=models.TRIAL_NEW, options="", note="", last_error="",
                    **{**values, "title": values["title"] or values["url"][:300]},
                )
            )
            added += 1
        else:
            for field, value in values.items():
                if field == "title" and not value:
                    continue  # 제목을 못 읽었으면 지금 제목을 둔다
                if getattr(trial, field) != value:
                    setattr(trial, field, value)
    return added


def refresh_all(session: Session) -> tuple[int, str]:
    """등록된 어댑터를 모두 돌려 합친다. (새로 넣은 개수, 오류 문구). 커밋은 부르는 쪽이.

    한 출처가 실패해도 다른 출처는 계속한다. 어댑터가 없으면 (0, NOT_CONFIGURED).
    """
    if not SOURCES:
        return 0, NOT_CONFIGURED
    added = 0
    errors: list[str] = []
    for name, source in SOURCES.items():
        try:
            found_list = source.fetch()
            with session.begin_nested():
                added += _merge(session, name, found_list)
        except Exception as exc:  # noqa: BLE001  출처 하나의 실패는 문구로만 남긴다
            logger.warning("trial source %s failed: %s", name, exc, extra={"job_id": f"trials-{name}", "stage": "refresh"})
            errors.append(f"{name}: {exc}")
    return added, "; ".join(errors)


def run_refresh(session: Session) -> tuple[int, str]:
    """refresh_all을 돌리고 마지막 갱신 시각과 오류를 설정에 남긴 뒤 커밋한다."""
    try:
        added, error = refresh_all(session)
        session.flush()
    except IntegrityError:
        # 화면의 '지금 새로 고침'과 워커가 동시에 같은 상품을 넣은 경우. 다음 주기에 다시 합친다
        session.rollback()
        added, error = 0, "다른 새로 고침과 겹쳤어요. 잠시 뒤 다시 해 주세요"
    row = trial_settings.get_row(session, lock=True)
    row.last_refreshed_at = datetime.now(timezone.utc)
    row.last_refresh_error = error
    session.commit()
    logger.info("trials refreshed: %d added", added, extra={"job_id": "trials", "stage": "refresh"})
    return added, error


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def is_due(row: models.TrialSettings, now: datetime | None = None) -> bool:
    if not row.auto_refresh:
        return False
    if row.last_refreshed_at is None:
        return True
    now = now or datetime.now(timezone.utc)
    minutes = max(row.refresh_minutes or models.DEFAULT_TRIAL_REFRESH_MINUTES, models.MIN_TRIAL_REFRESH_MINUTES)
    return now - _as_utc(row.last_refreshed_at) >= timedelta(minutes=minutes)


def auto_refresh_if_due() -> bool:
    """워커가 글 처리 사이에 부른다. 자동 갱신이 켜져 있고 주기가 지났으면 한 번 돌린다(돌렸으면 True).

    예외는 밖으로 내보내지 않는다. 실패하면 last_refresh_error에 남기고 다음 주기에 다시 한다.
    """
    from app.db import SessionLocal

    try:
        with SessionLocal() as session:
            row = session.get(models.TrialSettings, trial_settings.SETTINGS_ID)
            if row is None or not is_due(row):
                return False
            run_refresh(session)
            return True
    except Exception as exc:  # noqa: BLE001
        logger.exception("trials auto refresh crashed", extra={"job_id": "trials", "stage": "refresh"})
        try:
            with SessionLocal() as session:
                row = trial_settings.get_row(session, lock=True)
                row.last_refreshed_at = datetime.now(timezone.utc)
                row.last_refresh_error = f"자동 갱신 중 오류가 났어요: {exc}"[:2000]
                session.commit()
        except Exception:  # noqa: BLE001  DB 장애면 기록도 못 한다
            pass
        return False
