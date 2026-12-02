"""운영 명령(서버 스크립트가 부른다). 읽기만 하고 DB를 바꾸지 않는다.

    python -m app.ops busy            지금 Aside·워커가 하고 있는 일의 수를 한 줄로 출력
    python -m app.ops busy --detail   종류별 수도 함께 출력

`scripts/server/deploy.ps1`이 반영 전에 '진행 중 작업이 끝나길 기다릴 때' 쓴다(2026-12-02). 예전에는 PowerShell 안의
SQL이 상태 이름을 따로 적어 두어 틀리거나 빠졌다(신청의 'starting' 빠짐, 카드뉴스·검토·후기 첨삭 빠짐).
새 작업 종류를 만들면 `busy_jobs`에 더하고 `tests/test_ops.py`에 넣는다.
"""

import argparse
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models, worker_state


def busy_jobs(session: Session) -> dict[str, int]:
    """지금 하고 있어서 중간에 끊기면 다시 해야 하는 일의 수(종류별). 기다리는 일(queued)은 세지 않는다.

    - Aside 작업: 연결기가 맡아 실행 중인 것(상태 이름은 각 기능의 claim과 같다).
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
    jobs["워커"] = 1 if worker["alive"] and worker["state"] == models.WORKER_WORKING else 0
    return jobs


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
