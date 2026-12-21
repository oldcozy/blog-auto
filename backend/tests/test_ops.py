"""운영 명령 `python -m app.ops busy`: 배포 스크립트가 기다릴 '진행 중 작업'을 빠짐없이 세는지."""

import uuid

import pytest

from app import models, ops, worker_state
from app.db import SessionLocal
from app.trials.executions import IN_AGENT


@pytest.fixture
def rows():
    """테스트가 만든 줄을 끝나고 지운다(다른 테스트와 DB를 같이 쓴다)."""
    made = []
    yield made
    with SessionLocal() as session:
        for model, key in made:
            row = session.get(model, key)
            if row is not None:
                session.delete(row)
        session.commit()
    worker_state.beat(models.WORKER_IDLE)


def _add(rows, row):
    with SessionLocal() as session:
        session.add(row)
        session.commit()
        rows.append((type(row), row.id))


def _busy() -> dict[str, int]:
    with SessionLocal() as session:
        return ops.busy_jobs(session)


def test_counts_every_running_aside_job(rows):
    worker_state.beat(models.WORKER_IDLE)
    before = _busy()
    for status in IN_AGENT:  # 신청은 연결기가 맡은 두 상태 모두(예전 스크립트는 'starting'을 빠뜨렸다)
        _add(rows, models.TrialExecution(id=uuid.uuid4().hex, status=status, items=[]))
    _add(rows, models.TrialPick(prompt="테스트", status="running"))
    _add(rows, models.TrialCheck(status="running"))
    _add(rows, models.ReviewSync(status="running"))
    _add(rows, models.ProductReview(platform="coupang", status="posting", claim_token="t" * 32))
    after = _busy()
    assert after["체험단 신청"] - before["체험단 신청"] == len(IN_AGENT)
    for name in ("체험단 고르기", "체험단 결과 확인", "쇼핑몰 가져오기", "후기 등록"):
        assert after[name] - before[name] == 1, name


def test_waiting_jobs_are_not_busy(rows):
    worker_state.beat(models.WORKER_IDLE)
    before = _busy()
    _add(rows, models.TrialExecution(id=uuid.uuid4().hex, status="queued", items=[]))
    _add(rows, models.TrialPick(prompt="테스트", status="queued"))
    _add(rows, models.TrialCheck(status="queued"))
    _add(rows, models.ReviewSync(status="queued"))
    # 등록 대기(연결기가 아직 안 맡음)와 첨삭 대기는 표만으로는 '하는 중'이 아니다
    _add(rows, models.ProductReview(platform="coupang", status="posting", claim_token=""))
    _add(rows, models.ProductReview(platform="coupang", status="polishing"))
    assert _busy() == before


def test_worker_counts_only_while_working(rows):
    worker_state.beat(models.WORKER_IDLE)
    assert _busy()["워커"] == 0
    # 글·카드뉴스·맞춤법 검토·후기 첨삭 모두 워커가 '작성 중'을 남긴다
    worker_state.beat(models.WORKER_WORKING, "후기 1 첨삭 중")
    assert _busy()["워커"] == 1
    worker_state.beat(models.WORKER_PAUSED, "한도 초과")
    assert _busy()["워커"] == 0


def test_stale_worker_beat_is_not_busy(rows, monkeypatch):
    worker_state.beat(models.WORKER_WORKING)
    monkeypatch.setattr(worker_state, "ALIVE_SECONDS", -1)  # 마지막 신호가 오래된 것으로 본다(워커가 죽음)
    assert _busy()["워커"] == 0


def test_cli_prints_total_first(rows, capsys):
    worker_state.beat(models.WORKER_IDLE)
    assert ops.main(["busy", "--detail"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].isdigit()
    assert any(line.startswith("워커:") for line in lines[1:])


def test_shortform_working_steps_are_busy(rows):
    """숏폼 걸음(하는 중 *_working·researching·scripting·checking·rendering)은 배포가 기다린다. 대기·사람 차례는 세지 않는다(이슈 #75)."""
    from app.shortform import states

    worker_state.beat(models.WORKER_IDLE)
    before = _busy()["숏폼"]
    for status in (*states.QUEUED, *states.HUMAN, models.SF_APPROVED, models.SF_CANCELLED):
        _add(rows, models.Shortform(status=status, options={}))
    assert _busy()["숏폼"] == before
    for status in states.WORKING:
        _add(rows, models.Shortform(status=status, options={}))
    assert models.SF_RENDERING in states.WORKING and models.SF_ASSETS_WORKING in states.WORKING
    assert _busy()["숏폼"] - before == len(states.WORKING)


def test_shortform_rows_left_by_dead_worker_do_not_block_deploy(rows, monkeypatch):
    """워커가 죽어 '하는 중'으로 남은 숏폼은 세지 않는다(워커를 다시 띄워야 recover가 풀므로 기다리면 배포가 끝나지 않는다)."""
    from app.shortform import states

    worker_state.beat(models.WORKER_IDLE)
    before = _busy()["숏폼"]
    _add(rows, models.Shortform(status=models.SF_RENDERING, options={}))
    assert _busy()["숏폼"] == before + 1
    monkeypatch.setattr(worker_state, "ALIVE_SECONDS", -1)
    assert _busy()["숏폼"] == 0 and states.WORKING
