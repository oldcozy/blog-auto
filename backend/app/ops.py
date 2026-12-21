"""운영 명령(서버 스크립트가 부른다). 읽기만 하고 DB를 바꾸지 않는다.

    python -m app.ops busy            지금 Aside·워커가 하고 있는 일의 수를 한 줄로 출력
    python -m app.ops busy --detail   종류별 수도 함께 출력

`agent_status`는 `GET /health/agent.txt`(main.py)가 쓴다: 노트북 감시(infra 저장소 laptop/watchdog)가 연결기가 서버에
붙어 있는지 로그인 없이 숫자로 본다(2026-12-03, 12-02에 작업은 '실행 중'인데 서버에 안 붙어 있던 일).

`scripts/server/deploy.ps1`이 반영 전에 '진행 중 작업이 끝나길 기다릴 때' 쓴다(2026-12-02). 예전에는 PowerShell 안의
SQL이 상태 이름을 따로 적어 두어 틀리거나 빠졌다(신청의 'starting' 빠짐, 카드뉴스·검토·후기 첨삭 빠짐).
새 작업 종류를 만들면 `busy_jobs`에 더하고 `tests/test_ops.py`에 넣는다.
"""

import argparse
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import agent_common, logins, models, worker_state
from app.shortform import states as shortform_states
from app.timeutil import as_utc, now


def busy_jobs(session: Session) -> dict[str, int]:
    """지금 하고 있어서 중간에 끊기면 다시 해야 하는 일의 수(종류별). 기다리는 일(queued)은 세지 않는다.

    - Aside 작업: 연결기가 맡아 실행 중인 것(상태 이름은 각 기능의 claim과 같다).
    - 숏폼: 워커가 하는 중인 걸음(app/shortform/states.py WORKING: *_working·researching·scripting·checking·rendering).
      워커가 살아 있을 때만 센다(죽은 워커가 남긴 줄은 워커를 다시 띄워야 풀린다).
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
    worker = worker_state.read(session)
    # 숏폼 걸음(주제·조사·대본·검증·그림 한 장·목소리·영상, *_working·rendering). 끊기면 다시 하는데 그림 한 장은
    # 돈이 들 수 있다(PR #72 5절). 워커가 살아 있을 때만 센다: 워커가 죽어 '하는 중'으로 남은 줄은 워커를 다시 띄워야
    # recover가 대기로 돌리므로, 그것을 기다리면 배포가 끝나지 않는다. 워커 칸과 겹쳐 셀 수 있다(배포는 합이 0이 되길 기다린다)
    jobs["숏폼"] = count(models.Shortform, models.Shortform.status.in_(shortform_states.WORKING)) if worker["alive"] else 0
    jobs["워커"] = 1 if worker["alive"] and worker["state"] == models.WORKER_WORKING else 0
    return jobs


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
    args = parser.parse_args(argv)

    from app.db import SessionLocal

    with SessionLocal() as session:
        jobs = busy_jobs(session)
    print(sum(jobs.values()))
    if args.detail:
        for name, value in jobs.items():
            print(f"{name}: {value}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
