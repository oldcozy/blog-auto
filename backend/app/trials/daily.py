"""매일 체험단 소식(docs/tasks/trials-daily.md): 하루 한 번 자동 고르기와 '새로 올라온 수·AI가 고른 수' 집계.

- 하루 한 번 자동 고르기(ensure_daily_pick): 연결기가 고르기 작업을 받으러 올 때(claim) 계정마다 조건을 보고
  trigger="daily" 고르기를 만든다. 신청은 하지 않는다(후보만).
- 새로 올라온 수: 고르기 결과의 scanned_ids(Aside가 목록에서 본 번호)를 계정별 trial_seen에 기록하고,
  그날(한국 날짜) 처음 본 번호 수로 센다. 기록을 처음 시작한 날(baseline)은 '열려 있던 수'로 보여 준다.
- 소식 API: GET /api/trials/daily (routes.py에서 연결)
- 무신사 보안 확인에 막힌 동안(blocked.py) 자동 고르기를 만들지 않는다. 보안 확인 실패는 1시간 뒤 다시 하기도 없다.
  막힘이 풀리면([체크 통과했어요]) 오늘 성공한 고르기가 없을 때 다음 claim에서 바로 만든다(catch_up_today).
"""

import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import logins, models
from app.trials import blocked, settings as trial_settings
from app.trials.schemas import KST, _utc

logger = logging.getLogger("app")

DAILY_PICK_HOUR = 9  # 한국 시간 이 시각 이후에 그날 자동 고르기를 만든다
DAILY_MAX_COUNT = 150  # 자동 고르기 최대 후보 수(수동 기본값과 같음)
MAX_SCANNED_IDS = 1000  # 고르기 결과 하나에서 받는 본 번호 수 상한
MAX_DAYS = 31
NO_PROMPT = "취향 문구를 한 번 적고 고르기를 돌리면 매일 소식이 시작돼요"
ACTIVE = ("queued", "running")
# 자동 고르기가 로그인 풀림이 아닌 이유(시간 초과·Aside 실행 실패 등)로 실패하면 그날 한 번만 이만큼 뒤에 다시 한다(2026-11-18 사용자 결정)
DAILY_RETRY_AFTER = timedelta(hours=1)
# 다시 하지 않는 실패: 로그인 풀림(로그인·본인 인증)과 프로필 없음
NO_RETRY_RE = re.compile(r"로그인|본인\s*인증|Aside 프로필")


def now() -> datetime:
    return datetime.now(timezone.utc)


def kst_day(at: datetime) -> date:
    return _utc(at).astimezone(KST).date()


def day_start(day: date) -> datetime:
    """그 한국 날짜 0시(UTC로)."""
    return datetime.combine(day, time(0, 0), tzinfo=KST).astimezone(timezone.utc)


def daily_at(day: date) -> datetime:
    """그 한국 날짜의 자동 고르기 시작 시각(UTC로)."""
    return datetime.combine(day, time(DAILY_PICK_HOUR, 0), tzinfo=KST).astimezone(timezone.utc)


def prompt_for(row: models.TrialSettings) -> tuple[str, str]:
    """자동 고르기 취향 문구와 출처("setting" | "recent" | "none")."""
    own = (row.auto_pick_prompt or "").strip()
    if own:
        return own, "setting"
    recent = next((p.strip() for p in (row.recent_prompts or []) if isinstance(p, str) and p.strip()), "")
    return (recent, "recent") if recent else ("", "none")


def _daily_today(session: Session, owner_id: int, current: datetime) -> list[models.TrialPick]:
    """오늘(한국 날짜) 만든 자동 고르기, 만든 순서."""
    start = day_start(kst_day(current))
    picks = session.scalars(select(models.TrialPick).where(
        models.TrialPick.owner_id == owner_id, models.TrialPick.trigger == "daily",
    ).order_by(models.TrialPick.id.desc()).limit(5)).all()
    return [p for p in reversed(picks) if _utc(p.created_at) >= start]


# 그날 이 상태의 수동 고르기가 있으면 자동 고르기를 만들지 않는다(대기·진행 중·성공, 사용자가 중단한 것).
# 실패한 수동 고르기는 세지 않는다(자동 고르기가 한 번 더 해 볼 수 있게, 로그인 풀림이면 자동 고르기도 어차피 멈춘다)
MANUAL_COUNTS = ("queued", "running", "done", "cancelled")


def _manual_today(session: Session, owner_id: int, current: datetime) -> bool:
    """오늘(한국 날짜) 시작한 수동 고르기가 있는지(11-19 admin: 수동 pick-14 직후 daily pick-15가 또 돈 일)."""
    return session.scalar(select(models.TrialPick.id).where(
        models.TrialPick.owner_id == owner_id, models.TrialPick.trigger != "daily",
        models.TrialPick.created_at >= day_start(kst_day(current)), models.TrialPick.status.in_(MANUAL_COUNTS),
    ).limit(1)) is not None


def _made_daily_today(session: Session, owner_id: int, current: datetime) -> bool:
    return bool(_daily_today(session, owner_id, current))


def retry_at(session: Session, picks: list[models.TrialPick]) -> datetime | None:
    """오늘 자동 고르기를 다시 할 시각. 오늘 한 번만 돌았고 로그인 풀림·프로필 없음이 아닌 이유로 실패했을 때만(실패 시각 + 1시간).

    실패 시각은 고르기의 updated_at(실패로 닫을 때 now()로 기록, picks.fail_pick·expire_stale). 다시 한 것이 또 실패하면 그날은 끝.
    실패 뒤 그날 성공(done)한 고르기가 하나라도 있으면(수동 포함) 다시 하지 않는다(2026-11-18 pick-7 실패 → 수동 pick-8·9 성공인데
    pick-10이 또 돈 일).
    """
    if len(picks) != 1:
        return None
    pick = picks[0]
    if pick.status != "failed" or NO_RETRY_RE.search(pick.message or "") or _challenged(pick):
        return None  # 보안 확인 실패는 1시간 뒤 다시 하지 않는다(막힘이 풀리면 catch_up_today)
    if session.scalar(select(models.TrialPick.id).where(
        models.TrialPick.owner_id == pick.owner_id, models.TrialPick.id > pick.id, models.TrialPick.status == "done",
    ).limit(1)):
        return None
    return _utc(pick.updated_at) + DAILY_RETRY_AFTER


def _challenged(pick: models.TrialPick) -> bool:
    return isinstance(pick.result, dict) and bool(pick.result.get("challenge"))


def catch_up_today(session: Session, owner_id: int, picks: list[models.TrialPick]) -> bool:
    """오늘 자동 고르기가 보안 확인에 막혀 실패했고 지금은 막힘이 풀렸으며 오늘 성공한 고르기(수동 포함)가 없으면 True.
    [체크 통과했어요] 뒤 다음 claim에서 1시간·다음 날을 기다리지 않고 바로 다시 만든다. 또 막히면 다시 막힘이라 멈춘다."""
    if not picks or picks[-1].status != "failed" or not _challenged(picks[-1]):
        return False
    if blocked.is_blocked(session, owner_id):
        return False
    return not session.scalar(select(models.TrialPick.id).where(
        models.TrialPick.owner_id == owner_id, models.TrialPick.status == "done",
        models.TrialPick.created_at >= day_start(kst_day(now())),
    ).limit(1))


def daily_plan(session: Session, user: models.User, row: models.TrialSettings) -> tuple[datetime | None, bool]:
    """(다음 자동 고르기 시각, 그것이 실패 뒤 다시 하기인지). 자동 고르기를 하지 않는 계정이면 (None, False).
    시각이 지났으면 PC가 켜지는 대로 만든다."""
    if not row.auto_pick or not user.aside_profile or user.disabled or prompt_for(row)[1] == "none":
        return None, False
    if logins.is_lost(session, user.id, logins.MUSINSA):
        return None, False  # 로그인이 풀린 동안 멈춤(다시 확인되면 바로 만든다)
    if blocked.is_blocked(session, user.id):
        return None, False  # 보안 확인에 막힌 동안 쉼([체크 통과했어요]로 풀리면 바로 만든다)
    current = now()
    today = kst_day(current)
    picks = _daily_today(session, user.id, current)
    if not picks:
        if _manual_today(session, user.id, current):
            return daily_at(today + timedelta(days=1)), False  # 오늘은 직접 골랐다
        return daily_at(today), False
    if catch_up_today(session, user.id, picks):
        return current, True
    retry = retry_at(session, picks)
    if retry is not None:
        return retry, True
    return daily_at(today + timedelta(days=1)), False


def next_daily_pick_at(session: Session, user: models.User, row: models.TrialSettings) -> datetime | None:
    return daily_plan(session, user, row)[0]


def ensure_daily_pick(session: Session) -> int:
    """하루 한 번 자동 고르기를 만든다(연결기 claim 때). 만든 수.

    조건: 자동 고르기 켜짐 + Aside 프로필 + 취향 문구(설정, 없으면 최근 문구) + 진행 중 고르기 없음 +
    오늘(한국 날짜) daily를 아직 안 만들었고 DAILY_PICK_HOUR 이후. 중단한 daily와 로그인 풀림으로 실패한 daily는 그날 다시
    만들지 않는다. 그 밖의 이유(시간 초과·Aside 실행 실패)로 실패하면 1시간 뒤 한 번만 다시 만든다(retry_at).
    """
    current = now()
    if current < daily_at(kst_day(current)):
        return 0
    created = 0
    for user in session.scalars(select(models.User).where(
        models.User.aside_profile.is_not(None), models.User.aside_profile != "", models.User.disabled.is_(False),
    )).all():
        row = session.scalars(select(models.TrialSettings).where(models.TrialSettings.owner_id == user.id)).first()
        if row is None:
            continue  # 설정 행이 없으면 취향 문구도 없다
        prompt, _ = prompt_for(row)
        if not row.auto_pick or not prompt:
            continue
        if logins.is_lost(session, user.id, logins.MUSINSA):
            continue  # 무신사 로그인이 풀린 동안 자동 고르기를 만들지 않는다(docs/tasks/login-state.md)
        if blocked.is_blocked(session, user.id):
            continue  # 보안 확인에 막힌 동안도 쉰다(매일 Cloudflare를 두드리지 않게)
        if session.scalar(select(models.TrialPick.id).where(
            models.TrialPick.owner_id == user.id, models.TrialPick.active_slot == 1,
        )):
            continue
        today = _daily_today(session, user.id, current)
        if not today and _manual_today(session, user.id, current):
            continue  # 오늘 이미 직접 골랐으면(진행 중·성공·중단) 그날 자동 고르기는 건너뛴다
        if today and not catch_up_today(session, user.id, today):
            retry = retry_at(session, today)
            if retry is None or current < retry:
                continue
        session.add(models.TrialPick(owner_id=user.id, prompt=prompt[:2000], max_count=DAILY_MAX_COUNT, status="queued",
                                     trigger="daily", active_slot=1, result={},
                                     # '오늘 이미 만들었나'(_daily_today)와 같은 시계로 기록한다
                                     created_at=current, updated_at=current,
                                     message=("앞선 자동 고르기가 실패해 한 번 더 고르기를 기다리는 중이에요" if today
                                              else "하루 한 번 자동 고르기를 기다리는 중이에요")))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            continue
        created += 1
        logger.info("trial daily pick queued", extra={"job_id": f"pick-user-{user.id}", "stage": "pick_daily"})
    return created


def clean_ids(raw: list[Any]) -> list[str]:
    """본 번호 목록: 숫자(글자 또는 정수)만, 앞의 0은 지우고 중복 없이 최대 MAX_SCANNED_IDS개."""
    out: dict[str, None] = {}
    for value in raw or []:
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            value = str(value)
        if not isinstance(value, str):
            continue
        value = value.strip()
        if not value.isascii() or not value.isdigit() or len(value) > 18:
            continue
        out[str(int(value))] = None
        if len(out) >= MAX_SCANNED_IDS:
            break
    return list(out)


def record_seen(session: Session, owner_id: int | None, ids: list[str],
                new_keys: set[str] | None = None) -> tuple[int, bool]:
    """trial_seen에 기록한다(처음 보면 first_seen_at=지금, 이미 있으면 last_seen_at만). (처음 본 수, 첫 기록인지).

    new_keys를 주면 처음 본 번호를 거기에 담는다(고르기 결과의 '신규 중 고른 수' added_new).
    """
    current = now()
    first_ever = not session.scalar(select(models.TrialSeen.id).where(models.TrialSeen.owner_id == owner_id).limit(1))
    existing: dict[str, models.TrialSeen] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for row in session.scalars(select(models.TrialSeen).where(
            models.TrialSeen.owner_id == owner_id, models.TrialSeen.source == models.TRIAL_SOURCE_MUSINSA,
            models.TrialSeen.source_key.in_(chunk),
        )):
            existing[row.source_key] = row
    new = 0
    for key in ids:
        row = existing.get(key)
        if row is not None:
            row.last_seen_at = current
            continue
        session.add(models.TrialSeen(owner_id=owner_id, source=models.TRIAL_SOURCE_MUSINSA, source_key=key,
                                     first_seen_at=current, last_seen_at=current))
        new += 1
        if new_keys is not None:
            new_keys.add(key)
    session.flush()
    return new, first_ever


def _status(picks: list[models.TrialPick]) -> str:
    states = {p.status for p in picks}
    for status in ("running", "queued", "done", "failed"):
        if status in states:
            return status
    return "none"


def news(session: Session, user: models.User, days: int) -> dict:
    days = max(1, min(MAX_DAYS, days))
    row = trial_settings.get_row(session, user.id)
    current = now()
    today = kst_day(current)
    dates = [today - timedelta(days=i) for i in range(days)]
    window = day_start(dates[-1])

    first = session.scalar(select(func.min(models.TrialSeen.first_seen_at)).where(models.TrialSeen.owner_id == user.id))
    baseline_day = kst_day(first) if first else None
    new_by_day: dict[date, int] = {}
    # 시간대 처리를 DB마다 다르게 하지 않으려고 창 안의 시각만 읽어 파이썬에서 한국 날짜로 나눈다
    for at in session.scalars(select(models.TrialSeen.first_seen_at).where(
        models.TrialSeen.owner_id == user.id, models.TrialSeen.first_seen_at >= window - timedelta(days=1),
    )):
        day = kst_day(at)
        new_by_day[day] = new_by_day.get(day, 0) + 1

    picks_by_day: dict[date, list[models.TrialPick]] = {}
    for pick in session.scalars(select(models.TrialPick).where(
        models.TrialPick.owner_id == user.id, models.TrialPick.created_at >= window - timedelta(days=1),
    ).order_by(models.TrialPick.id)):
        day = kst_day(pick.created_at)
        if day in dates:
            picks_by_day.setdefault(day, []).append(pick)
    all_ids = [p.id for picks in picks_by_day.values() for p in picks]
    picked_by_pick: dict[int, int] = {}
    if all_ids:
        for pick_id, count in session.execute(select(models.Trial.pick_id, func.count(models.Trial.id)).where(
            models.Trial.owner_id == user.id, models.Trial.pick_id.in_(all_ids),
        ).group_by(models.Trial.pick_id)):
            picked_by_pick[pick_id] = count

    # '어제 이후 / 마지막 고르기(M/D) 이후': 그날보다 앞선, 본 번호를 기록한 고르기의 날짜(창보다 앞도 두 달까지 본다)
    recorded_days = sorted({kst_day(p.created_at) for p in session.scalars(select(models.TrialPick).where(
        models.TrialPick.owner_id == user.id, models.TrialPick.status == "done",
        models.TrialPick.created_at >= window - timedelta(days=62),
    )) if isinstance(p.result, dict) and (p.result.get("seen_recorded") or isinstance(p.result.get("new"), int))})

    def since_text(day: date) -> str:
        before = [d for d in recorded_days if d < day]
        if not before:
            return ""
        last = before[-1]
        return "어제 이후" if (day - last).days == 1 else f"마지막 고르기({last.month}/{last.day}) 이후"

    out = []
    for day in dates:
        picks = picks_by_day.get(day, [])
        scanned = [p.result.get("scanned") for p in picks if isinstance(p.result, dict)]
        scanned = [s for s in scanned if isinstance(s, int) and not isinstance(s, bool)]
        # 본 번호(scanned_ids)를 받은 고르기가 있어야 그날 '새로 올라온 수'를 셀 수 있다(예전 연결기로 돈 날은 기록 전)
        recorded = any(isinstance(p.result, dict) and (p.result.get("seen_recorded") or isinstance(p.result.get("new"), int))
                       for p in picks)
        # 그날 고르기들이 고른 후보 중 신규(그 고르기에서 처음 본 것). 센 고르기가 하나도 없으면(예전 고르기) None
        added_new = [p.result["added_new"] for p in picks if isinstance(p.result, dict)
                     and isinstance(p.result.get("added_new"), int) and not isinstance(p.result.get("added_new"), bool)]
        out.append({
            "date": day.isoformat(),
            "new": new_by_day.get(day, 0),
            "picked": sum(picked_by_pick.get(p.id, 0) for p in picks),
            "picked_new": sum(added_new) if added_new else None,
            "scanned": max(scanned) if scanned else None,
            "baseline": day == baseline_day,
            "recorded": recorded or new_by_day.get(day, 0) > 0,
            "since": since_text(day),
            "pick_ids": [p.id for p in picks],
            "status": _status(picks),
            "message": picks[-1].message if picks else "",
        })
    _, source = prompt_for(row)
    due, retry = daily_plan(session, user, row)
    login_lost = logins.is_lost(session, user.id, logins.MUSINSA)
    challenge = blocked.view(session, user.id)
    session.commit()
    return {"auto_pick": bool(row.auto_pick), "prompt_source": source,
            "has_aside_profile": bool(user.aside_profile), "daily_pick_hour": DAILY_PICK_HOUR,
            "next_daily_at": due.isoformat() if due else None, "next_daily_retry": retry, "login_lost": login_lost, **challenge, "no_prompt_message": NO_PROMPT if source == "none" else "",
            "today": out[0], "days": out}
