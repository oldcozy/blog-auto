"""운영 명령(서버 스크립트가 부른다). 읽기만 하고 DB를 바꾸지 않는다.

    python -m app.ops busy            지금 Aside·워커가 하고 있는 일의 수를 한 줄로 출력
    python -m app.ops busy --detail   종류별 수도 함께 출력
    python -m app.ops restart-block   WSL을 껐다 켜면 끊길 일의 수. 0이면 껐다 켜도 된다(--detail 가능)

`agent_status`는 `GET /health/agent.txt`(main.py)가 쓴다: 노트북 감시(infra 저장소 laptop/watchdog)가 연결기가 서버에
붙어 있는지 로그인 없이 숫자로 본다(2026-12-03, 12-02에 작업은 '실행 중'인데 서버에 안 붙어 있던 일).

`scripts/server/deploy.ps1`이 반영 전에 '진행 중 작업이 끝나길 기다릴 때' 쓴다(2026-12-02). 예전에는 PowerShell 안의
SQL이 상태 이름을 따로 적어 두어 틀리거나 빠졌다(신청의 'starting' 빠짐, 카드뉴스·검토·후기 첨삭 빠짐).
새 작업 종류를 만들면 `busy_jobs`에 더하고 `tests/test_ops.py`에 넣는다.

`restart-block`은 노트북 감시(watchdog)가 WSL을 미리 껐다 켜기 전에 읽는다. `busy`는 워커·Aside가 지금 하는 일만 세어
장면을 그리는 노트북 프로그램, 숏폼 걸음 사이, 뮤즈를 놓친다. `busy`에 더하면 배포가 몇 시간씩 막히므로 따로 센다.
DB를 못 읽으면 숫자 없이 0이 아닌 종료 코드로 끝난다(0으로 잘못 읽지 않게).
"""

import argparse
import sys
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import agent_common, logins, models, worker_state
from app.timeutil import as_utc, now


UPLOAD_FRESH = timedelta(minutes=5)  # 조각(4MB) 하나를 보내는 데 이보다 오래 걸리지 않는다고 본다


def busy_jobs(session: Session) -> dict[str, int]:
    """지금 하고 있어서 중간에 끊기면 다시 해야 하는 일의 수(종류별). 기다리는 일(queued)은 세지 않는다.

    - Aside 작업: 연결기가 맡아 실행 중인 것(상태 이름은 각 기능의 claim과 같다).
    - 숏폼 걸음은 워커 칸이 덮는다(걸음마다 _Heartbeat로 '작성 중'을 남긴다). 표의 *_working으로 따로 세지 않는다:
      걸음이 예외로 끝나 하는 중 상태가 남으면 배포가 그것을 기다리다 실패한다(이슈 #75 [메인] PR #82 검토).
    - 워커 작업(글·카드뉴스·맞춤법 검토·후기 첨삭): 워커가 30초 안에 '작성 중'을 남겼으면 1.
      후기 첨삭은 대기와 진행이 같은 상태(polishing)라 표로는 가릴 수 없고, 워커가 쉬는 동안(한도 초과)에도 남는다.
    """

    def count(model, *where) -> int:
        return session.scalar(select(func.count()).select_from(model).where(*where)) or 0

    jobs = {
        "체험단 신청": count(models.TrialExecution, models.TrialExecution.status.in_(("starting", "running"))),
        "체험단 고르기": count(models.TrialPick, models.TrialPick.status == "running"),
        "체험단 결과 확인": count(models.TrialCheck, models.TrialCheck.status == "running"),
        "쇼핑몰 가져오기": count(models.ReviewSync, models.ReviewSync.status == "running"),
        "후기 등록": count(models.ProductReview, models.ProductReview.status == "posting",
                       models.ProductReview.claim_token != ""),
    }
    # 숏폼 올리기(#226 유튜브, #262 인스타)는 워커의 다른 줄에서 돌아 워커 칸이 덮지 않는다. 지금 보내는 것만 센다: 올라갔는지 확인하는 중(checking)은
    # 껐다 켜도 이어지므로 배포를 막지 않고, 도중에 죽은 것은 UPLOAD_FRESH가 지나면 빠진다
    for platform, name in ((models.SOCIAL_YOUTUBE, "유튜브 올리기"), (models.SOCIAL_INSTAGRAM, "인스타 올리기")):
        jobs[name] = count(models.ShortformUpload, models.ShortformUpload.platform == platform,
                           models.ShortformUpload.status == models.UPLOAD_UPLOADING,
                           models.ShortformUpload.beat_at >= now() - UPLOAD_FRESH)
    worker = worker_state.read(session)
    jobs["워커"] = 1 if worker["alive"] and worker["state"] == models.WORKER_WORKING else 0
    return jobs


# 대기는 DB에 남아 껐다 켜도 이어진다. 곧 시작할 일만 지킨다(30분 넘게 안 집어 간 것은 AI 한도나 앞의 일을 기다리는 것).
QUEUED_BLOCK = timedelta(minutes=30)
# 뮤즈가 버린 요청은 스스로 닫히지 않아, 오래된 것을 빼지 않으면 영영 껐다 켜지 못한다.
MUSE_BLOCK = timedelta(minutes=60)


def _motion_scenes(session: Session) -> int:
    """열린 움직임 걸음의 끝나지 않은 장면 가운데 지금도 필요한 것. 그만둔·완성한 편과 대본을 고쳐 필요 없어진 줄은
    motion._needed(인형 편은 doll.wants)가 뺀다."""
    from app.shortform import doll, motion  # 이 명령에서만 쓴다

    rows = session.execute(
        select(models.ShortformMotion, models.Shortform, models.ShortformMotionRun.started_at)
        .join(models.ShortformMotionRun, models.ShortformMotionRun.id == models.ShortformMotion.run_id)
        .join(models.Shortform, models.Shortform.id == models.ShortformMotion.shortform_id)
        .where(models.ShortformMotionRun.finished_at.is_(None),
               models.ShortformMotion.status.not_in(models.MOTION_ENDED)))
    # 걸음에 허락된 시간과 여유가 지나도 열려 있으면 정리가 못 닫은 것이라, 그것 때문에 계속 막지 않는다.
    # 다만 인형 걸음의 상한은 그린 시간만 세어(doll.spent) 나이가 넘어도 정상일 수 있으니, 지금 그리는 줄은 나이와 상관없이
    # 센다. 연락이 LEASE_SECONDS 넘게 끊기면 빠져 영영 막지 않는다. motion._age는 켜진 지 얼마 안 된 이 명령에서는 못 쓴다.
    def drawing_now(row) -> bool:
        return (row.status in models.MOTION_RUNNING and row.lease_at is not None
                and now() - as_utc(row.lease_at) <= timedelta(seconds=motion.LEASE_SECONDS))

    def young(row, started_at) -> bool:
        return now() - as_utc(started_at) <= timedelta(seconds=doll.budget(row.level) + motion.HARD_EXTRA_SECONDS)

    return sum(1 for row, sf, started_at in rows
               if motion._needed(sf, row) and (drawing_now(row) or young(row, started_at)))

def restart_block_jobs(session: Session) -> dict[str, int]:
    """WSL을 껐다 켜면 끊길 일의 수(종류별). 같은 일이 두 종류에 세어질 수 있다(0인지 아닌지만 중요하다)."""

    def count(model, *where) -> int:
        return session.scalar(select(func.count()).select_from(model).where(*where)) or 0

    muse = models.MuseRequest
    muse_since = now() - MUSE_BLOCK
    return {
        "진행 중": sum(busy_jobs(session).values()),
        "움직임 장면": _motion_scenes(session),
        "대기 걸음": count(models.Shortform, models.Shortform.status.in_(models.SF_QUEUED_STATUSES),
                       models.Shortform.queued_at >= now() - QUEUED_BLOCK),
        "뮤즈 목소리": count(muse, or_(
            and_(muse.status == models.MUSE_TAKEN, muse.taken_at >= muse_since),
            and_(muse.status.in_((models.MUSE_RECEIVED, models.MUSE_CHECKING)), muse.updated_at >= muse_since))),
    }


AGENT_STATUS_HELP = "붙음(1/0) 연결기수 마지막응답뒤초 진행중작업수 로그인풀린서비스수(무신사·쿠팡) Codex로그인(1/0/-1모름)"
AGENT_STATUS_UNKNOWN = "-1 -1 -1 -1 -1 -1"  # DB를 못 읽을 때(main.py가 503과 함께 낸다)


def agent_status(session: Session) -> tuple[int, int, int, int, int, int]:
    """(붙음 1/0, 연결기 수, 마지막 응답 뒤 초, 진행 중 작업 수, 로그인 풀린 서비스 수, Codex 로그인). 숫자만이고 이름·비밀값은 없다.

    - 붙음: 화면의 '연결됨'과 같은 기준(agent_common.online, heartbeat가 45초 안).
    - 연결기 수: 써봄은 연결 기록이 한 줄이라 0 또는 1.
    - 마지막 응답 뒤 초: 연결 기록이 없으면 -1.
    - 진행 중 작업 수: busy_jobs의 합(`python -m app.ops busy`와 같다).
    - 로그인 풀린 서비스 수: 무신사·쿠팡만(계정별 줄 수). Codex는 여섯째 칸이 따로 본다(2026-12-15).
    - Codex 로그인: service_logins의 codex 줄이 정상이면 1, 풀림이면 0, 줄이 없으면 -1(모름).
    """
    connected = 1 if agent_common.online(session) else 0
    row = session.get(models.TrialAgentConnection, 1)
    last_seen = -1 if row is None or row.last_seen_at is None else max(0, int((now() - as_utc(row.last_seen_at)).total_seconds()))
    lost = session.scalar(select(func.count()).select_from(models.ServiceLogin).where(
        models.ServiceLogin.state == models.LOGIN_LOST,
        models.ServiceLogin.service.in_((logins.MUSINSA, logins.COUPANG)))) or 0
    codex = logins.get(session, None, logins.CODEX)
    if codex is None:
        codex_state = -1
    else:
        codex_state = 0 if codex.state == models.LOGIN_LOST else 1 if codex.state == models.LOGIN_OK else -1
    return connected, connected, last_seen, sum(busy_jobs(session).values()), int(lost), codex_state


def agent_status_text(session: Session) -> str:
    """첫 줄에 숫자 여섯 개(빈칸으로 나눔), 둘째 줄에 칸 설명. 감시는 첫 줄만 읽는다."""
    return " ".join(str(n) for n in agent_status(session)) + "\n" + AGENT_STATUS_HELP + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ops", description="운영 명령(읽기만)")
    sub = parser.add_subparsers(dest="command", required=True)
    busy = sub.add_parser("busy", help="지금 하고 있는 일의 수")
    busy.add_argument("--detail", action="store_true", help="종류별 수도 출력")
    block = sub.add_parser("restart-block", help="WSL을 껐다 켜면 끊길 일의 수(0이면 껐다 켜도 된다)")
    block.add_argument("--detail", action="store_true", help="종류별 수도 출력")
    args = parser.parse_args(argv)

    from app.db import SessionLocal

    count = busy_jobs if args.command == "busy" else restart_block_jobs
    try:
        with SessionLocal() as session:
            jobs = count(session)
    except Exception as exc:  # 감시가 0으로 읽지 않게 숫자를 쓰지 않는다
        if args.command == "busy":
            raise
        print(f"DB를 읽지 못했어요: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(sum(jobs.values()))
    if args.detail:
        for name, value in jobs.items():
            print(f"{name}: {value}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
