"""서비스 로그인 상태와 알림(docs/tasks/login-state.md, docs/INFRA.md 14절). 메인 담당 공통 모듈.

- 무신사·쿠팡은 계정별, Codex는 앱 전체(owner_id None).
- 각 기능은 작업 결과로 `report(session, owner_id, service, ok, detail)`를 부른다. ok=None은 '판단 못 함'(상태를 바꾸지 않고 확인 시각만).
- 상태가 풀림(lost)으로 바뀌면 그 계정(또는 공용) 메일로 한 번 알리고, 하루 지나도 그대로면 한 번 더 알린다(`send_reminders`).
- 다시 ok가 되면 '다시 로그인 확인됨'을 알린다(풀림을 알린 적이 있을 때만).
- 기능은 `is_lost`로 그 서비스 작업을 멈출지 정한다. 화면은 GET /api/logins를 본다.
- 메일은 요청을 붙잡지 않게 따로 보낸다(`dispatch`). 테스트는 dispatch를 바꿔 끼운다.
- 상태 알림(풀림·다시 확인됨)은 부르는 쪽이 commit한 뒤에 나간다(2026-12-02). 그 전에는 commit 전에 보내서, 부르는 쪽이
  뒤 처리에서 롤백하면 상태는 안 바뀌고 메일만 나가 다음 작업 때 같은 메일이 또 갔다.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, notify
from app.config import get_settings
from app.db import get_session

logger = logging.getLogger("app.logins")

MUSINSA = "musinsa"
COUPANG = "coupang"
CODEX = "codex"
SERVICES = {
    MUSINSA: {"label": "무신사", "global": False, "href": "/trials",
              "pauses": "체험단 자동 고르기·결과 확인·신청",
              "how": "서버(또는 연결기가 켜진 PC)의 Aside에서 이 계정 프로필로 무신사에 로그인해 주세요('로그인 상태 유지' 체크)."},
    COUPANG: {"label": "쿠팡", "global": False, "href": "/reviews",
              "pauses": "쿠팡 리뷰 자동 가져오기·후기 등록",
              "how": "서버(또는 연결기가 켜진 PC)의 Aside에서 이 계정 프로필로 쿠팡에 로그인해 주세요('로그인 상태 유지' 체크)."},
    CODEX: {"label": "Codex(AI 글쓰기)", "global": True, "href": "/blog",
            "pauses": "블로그 초안·후기 첨삭·카드뉴스 문구",
            "how": "관리자가 블로그 화면(또는 블로그 설정)의 [Codex 다시 로그인]을 누르고, 나온 코드를 휴대폰에서 승인해 주세요."},
}
REMIND_AFTER = timedelta(hours=24)
MAX_NOTIFY = 2  # 처음 한 번 + 하루 뒤 한 번
_PENDING = "login_alerts"  # session.info 안의 '아직 안 보낸 상태 알림' 목록 이름


def now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _owner_key(service: str, owner_id: int | None) -> int | None:
    return None if SERVICES[service]["global"] else owner_id


def get(session: Session, owner_id: int | None, service: str) -> models.ServiceLogin | None:
    owner_id = _owner_key(service, owner_id)
    query = select(models.ServiceLogin).where(models.ServiceLogin.service == service)
    query = query.where(models.ServiceLogin.owner_id.is_(None) if owner_id is None
                        else models.ServiceLogin.owner_id == owner_id)
    return session.scalar(query.limit(1))


def is_lost(session: Session, owner_id: int | None, service: str) -> bool:
    row = get(session, owner_id, service)
    return bool(row and row.state == models.LOGIN_LOST)


def _row(session: Session, owner_id: int | None, service: str) -> models.ServiceLogin:
    row = get(session, owner_id, service)
    if row is not None:
        return row
    row = models.ServiceLogin(owner_id=_owner_key(service, owner_id), service=service, state=models.LOGIN_UNKNOWN)
    try:
        with session.begin_nested():
            session.add(row)
    except IntegrityError:  # 동시에 만든 경우
        row = get(session, owner_id, service)
    return row


def report(session: Session, owner_id: int | None, service: str, ok: bool | None, detail: str = "",
           *, at: datetime | None = None) -> str:
    """작업 결과로 로그인 상태를 갱신한다(호출한 쪽이 commit). 바뀐 뒤 상태를 돌려준다.

    ok=True: 로그인 확인됨, False: 풀림(로그인 화면·인증 요구), None: 판단 못 함(시간 초과·Aside 실행 실패 등).
    """
    if service not in SERVICES:
        raise ValueError(f"모르는 서비스: {service}")
    current = at or now()
    row = _row(session, owner_id, service)
    row.checked_at = current
    if ok is None:
        return row.state
    new_state = models.LOGIN_OK if ok else models.LOGIN_LOST
    if detail or not ok:
        row.detail = (detail or "").strip()[:1000]
    if row.state == new_state:
        return new_state
    previous = row.state
    row.state = new_state
    row.changed_at = current
    if new_state == models.LOGIN_LOST:
        row.notified_at = current
        row.notify_count = 1
        _alert(session, row, reminder=False)
    elif previous == models.LOGIN_LOST and row.notify_count:
        _alert(session, row, reminder=False, recovered=True)
        row.notified_at = None
        row.notify_count = 0
    else:
        row.notify_count = 0
    logger.info("로그인 상태 바뀜", extra={"stage": "login", "service": service, "owner_id": row.owner_id,
                                          "state": new_state, "previous": previous})
    return new_state


def send_reminders(session: Session, *, at: datetime | None = None) -> int:
    """풀린 채 하루가 지난 것에 한 번 더 알린다(워커가 가끔 부른다). 보낸 수."""
    current = at or now()
    sent = 0
    rows = session.scalars(select(models.ServiceLogin).where(
        models.ServiceLogin.state == models.LOGIN_LOST, models.ServiceLogin.notify_count < MAX_NOTIFY,
    )).all()
    for row in rows:
        last = _utc(row.notified_at)
        if last is not None and current - last >= REMIND_AFTER:
            row.notified_at = current
            row.notify_count += 1
            _alert(session, row, reminder=True)
            sent += 1
    if sent:
        session.commit()
    return sent


# ---------------------------------------------------------------- 알림

def recipient(session: Session, owner_id: int | None) -> str | None:
    """그 계정의 알림 메일(없으면 None → notify가 공용 NOTIFY_EMAIL_TO로)."""
    if owner_id is None:
        return None
    user = session.get(models.User, owner_id)
    email = (user.notify_email or "").strip() if user else ""
    return email or None


def _who(session: Session, owner_id: int | None) -> str:
    if owner_id is None:
        return ""
    user = session.get(models.User, owner_id)
    return f" ({user.display_name or user.username})" if user else ""


def _link(path: str) -> str:
    base = get_settings().public_base_url.strip().rstrip("/")
    return f"\n\n앱에서 보기: {base}{path}" if base else ""


def _alert(session: Session, row: models.ServiceLogin, *, reminder: bool, recovered: bool = False) -> None:
    info = SERVICES[row.service]
    who = _who(session, row.owner_id)
    if recovered:
        subject = f"{info['label']} 로그인 다시 확인됨{who}"
        text = f"{info['label']} 로그인이 다시 확인됐어요{who}. 멈췄던 작업({info['pauses']})을 이어 갑니다." + _link(info["href"])
    else:
        subject = f"{info['label']} 로그인이 풀렸어요{who}" + (" (아직 그대로예요)" if reminder else "")
        lines = [
            f"{info['label']} 로그인이 풀린 것 같아요{who}." + (" 하루가 지났는데 아직 그대로예요." if reminder else ""),
            f"멈춘 작업: {info['pauses']}",
            f"다시 로그인하는 법: {info['how']}",
            "로그인한 뒤 앱 화면에서 [다시 로그인했어요]를 누르면 바로 확인하고 이어 가요.",
        ]
        if row.detail:
            lines.append(f"확인한 내용: {row.detail[:300]}")
        text = "\n".join(lines) + _link(info["href"])
    # 바로 보내지 않고 모아 둔다. 이 세션이 commit되면 보내고(_send_pending), 롤백되면 버린다(_drop_pending)
    session.info.setdefault(_PENDING, []).append((text, subject, recipient(session, row.owner_id)))


@event.listens_for(Session, "after_commit")
def _send_pending(session: Session) -> None:
    for text, subject, to in session.info.pop(_PENDING, []):
        dispatch(text, subject=subject, to=to)


@event.listens_for(Session, "after_rollback")
def _drop_pending(session: Session) -> None:
    session.info.pop(_PENDING, None)


def notify_user(session: Session, owner_id: int | None, subject: str, text: str, *, href: str = "") -> None:
    """기능이 쓰는 일반 알림(자동 고르기 결과 등). 같은 일로 여러 번 부르지 않는 것은 부르는 쪽 책임."""
    dispatch(text.strip() + (_link(href) if href else ""), subject=subject, to=recipient(session, owner_id))


def _send(text: str, subject: str, to: str | None) -> None:
    try:
        notify.send(text, subject=subject, to=to)
    except Exception:  # 알림 실패로 앱이 멈추지 않게
        logger.exception("알림 보내기 실패", extra={"stage": "notify"})


def dispatch(text: str, *, subject: str, to: str | None) -> None:
    """요청·작업을 붙잡지 않게 따로 보낸다. 알림 설정이 없으면 아무것도 안 한다."""
    if not notify.enabled():
        return
    threading.Thread(target=_send, args=(text, subject, to), daemon=True).start()


# ---------------------------------------------------------------- API

router = APIRouter(prefix="/api", tags=["logins"])


def _view(service: str, row: models.ServiceLogin | None) -> dict:
    info = SERVICES[service]
    return {
        "service": service, "label": info["label"], "global": info["global"], "href": info["href"],
        "state": row.state if row else models.LOGIN_UNKNOWN,
        "detail": row.detail if row else "",
        "pauses": info["pauses"], "how": info["how"],
        "checked_at": _utc(row.checked_at).isoformat() if row and row.checked_at else None,
        "changed_at": _utc(row.changed_at).isoformat() if row and row.changed_at else None,
    }


def _current_user_dep():
    from app.auth import current_user  # auth가 이 모듈을 쓰지 않게 늦게 가져온다

    return current_user


@router.get("/logins")
def list_logins(session: Session = Depends(get_session), user: models.User = Depends(_current_user_dep())) -> dict:
    """내 무신사·쿠팡 로그인 상태와 앱 전체 Codex 상태. 화면 배너·홈이 본다."""
    items = [_view(service, get(session, user.id, service)) for service in SERVICES]
    return {"items": items, "lost": [item["service"] for item in items if item["state"] == models.LOGIN_LOST]}
