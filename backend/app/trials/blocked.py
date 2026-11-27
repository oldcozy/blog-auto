"""무신사 보안 확인 막힘(2026-11-27 사용자 결정, docs/tasks/trials-flow.md ④-보안 확인).

무신사가 Cloudflare '사람인지 확인'으로 자동 접근을 막는다. 우회하지 않고, 막힌 동안 자동 결과 확인·자동 고르기를 쉰다.
DB 칸을 늘리지 않고 작업 기록으로 판정한다(계정별):

- 막힘: 그 계정의 무신사 작업(결과 확인의 모든 trigger와 고르기) 중 보안 확인 실패(result.challenge)가 있고,
  그 뒤에 성공한 작업이 하나도 없음. 성공 = 결과 확인 done(로그인 확인 done = 로그인됨이고 보안 확인 아님 포함), 고르기 done.
- 시작 시각: 마지막 성공 뒤 첫 보안 확인 실패가 끝난 때.
- 메일은 막힘이 시작될 때 한 번만(풀렸다가 다시 막히면 또 한 번). 끝나는 작업이 막힘을 시작하는지는 그 작업을
  닫기 전에 `blocked_since`를 보고 정한다(`starts_block`).

시각은 결과 확인은 finished_at, 고르기는 updated_at(끝날 때 바뀜)을 쓴다. checks·daily·picks가 모두 쓰므로
models만 가져온다(순환 import 방지).
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import logins, models
from app.trials.schemas import _utc

SCAN_LIMIT = 50  # 마지막 성공 뒤 실패 작업을 이만큼만 본다(막힘 시작 시각을 찾는 데 충분)
MAIL_SUBJECT = "체험단 · 무신사 보안 확인에 막혀 자동 확인을 쉬어요"
MAIL_TEXT = ("자동 결과 확인과 고르기를 쉬고 있어요. 무신사 보안 확인(사람인지 확인)에 막혔어요.\n"
             "무신사 당첨 알림을 받으면 써봄 카드에서 [선정됐어요]를 눌러 주세요.\n"
             "서버 노트북의 Aside 브라우저(이 계정 프로필)에서 무신사 체험단 내역을 열어 체크를 직접 누른 뒤 "
             "써봄 체험단 화면의 [체크 통과했어요]를 누르면 밀린 일을 한 번에 돌려요.\n"
             "무신사 로그인은 풀리지 않았어요. Aside는 보안 확인을 대신 누르지 않아요.\n"
             "막힌 동안 이 메일은 다시 보내지 않아요.")


def _is_challenge(result) -> bool:
    return isinstance(result, dict) and bool(result.get("challenge"))


def last_success_at(session: Session, owner_id: int | None) -> datetime | None:
    check = session.scalar(select(models.TrialCheck.finished_at).where(
        models.TrialCheck.owner_id == owner_id, models.TrialCheck.status == "done",
    ).order_by(models.TrialCheck.finished_at.desc()).limit(1))
    pick = session.scalar(select(models.TrialPick.updated_at).where(
        models.TrialPick.owner_id == owner_id, models.TrialPick.status == "done",
    ).order_by(models.TrialPick.updated_at.desc()).limit(1))
    times = [_utc(t) for t in (check, pick) if t is not None]
    return max(times) if times else None


def blocked_since(session: Session, owner_id: int | None) -> datetime | None:
    """막혔으면 시작 시각(UTC), 아니면 None."""
    after = last_success_at(session, owner_id)
    checks = select(models.TrialCheck.finished_at, models.TrialCheck.result).where(
        models.TrialCheck.owner_id == owner_id, models.TrialCheck.status == "failed",
        models.TrialCheck.finished_at.is_not(None))
    picks = select(models.TrialPick.updated_at, models.TrialPick.result).where(
        models.TrialPick.owner_id == owner_id, models.TrialPick.status == "failed")
    if after is not None:
        checks = checks.where(models.TrialCheck.finished_at > after)
        picks = picks.where(models.TrialPick.updated_at > after)
    times = [_utc(at) for at, result in session.execute(
        checks.order_by(models.TrialCheck.finished_at.desc()).limit(SCAN_LIMIT)) if _is_challenge(result)]
    times += [_utc(at) for at, result in session.execute(
        picks.order_by(models.TrialPick.updated_at.desc()).limit(SCAN_LIMIT)) if _is_challenge(result)]
    # 같은 트랜잭션에서 방금 바꾼 시각이 마지막 성공과 같을 수 있다: 성공보다 늦은 것만
    times = [t for t in times if after is None or t > after]
    return min(times) if times else None


def is_blocked(session: Session, owner_id: int | None) -> bool:
    return blocked_since(session, owner_id) is not None


def view(session: Session, owner_id: int | None) -> dict:
    since = blocked_since(session, owner_id)
    return {"challenge_blocked": since is not None, "challenge_since": since.isoformat() if since else None}


def starts_block(session: Session, owner_id: int | None) -> bool:
    """지금 끝내려는 보안 확인 실패가 막힘을 새로 시작하는가(작업을 닫기 전에 부른다)."""
    return not is_blocked(session, owner_id)


def mail(session: Session, owner_id: int | None) -> None:
    """막힘이 시작될 때 한 번 보내는 메일(commit 뒤에 부른다)."""
    logins.notify_user(session, owner_id, MAIL_SUBJECT, MAIL_TEXT, href="/trials")
