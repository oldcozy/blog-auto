"""운영 명령 `python -m app.ops busy`(배포가 기다릴 '진행 중 작업')와 `restart-block`(WSL을 껐다 켜면 끊길 일)."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import db, models, ops, worker_state
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import motion
from app.timeutil import now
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


def test_shortform_left_working_does_not_block_deploy(rows):
    """숏폼 걸음은 워커 칸이 덮는다. 걸음이 예외로 끝나 '하는 중' 상태가 표에 남아도 배포가 기다리지 않는다(이슈 #75)."""
    worker_state.beat(models.WORKER_IDLE)
    before = _busy()
    _add(rows, models.Shortform(status=models.SF_RENDERING, options={}))
    _add(rows, models.Shortform(status=models.SF_ASSETS_WORKING, options={}))
    assert _busy() == before
    worker_state.beat(models.WORKER_WORKING, "숏폼 1 영상 만드는 중")
    assert _busy()["워커"] == 1


# ---------- restart-block ----------

@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """빈 DB. '아무 일도 없으면 0'을 다른 테스트가 남긴 줄 없이 본다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'ops.db'}")
    models.Base.metadata.create_all(engine)
    made = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", made)
    yield made
    engine.dispose()


def _put(fresh, row):
    with fresh() as session:
        session.add(row)
        session.commit()
    return row


def _run_cli(capsys, *args) -> list[str]:
    assert ops.main([*args]) == 0
    return capsys.readouterr().out.strip().splitlines()


def _blocks(fresh) -> dict[str, int]:
    with fresh() as session:
        return ops.restart_block_jobs(session)


def _ago(**delta):
    return now() - timedelta(**delta)


def _motion(fresh, sf_status=models.SF_RENDER_QUEUED, level=models.MOTION_LEVEL_RECIPE,
            status=models.MOTION_FINAL_RUNNING, started=None, finished=None, **row):
    """숏폼 한 편과 걸음, 장면 한 줄. 대기 걸음으로는 세지 않게 queued_at은 오래전으로."""
    sf = _put(fresh, models.Shortform(status=sf_status, options={}, queued_at=_ago(days=1)))
    run = _put(fresh, models.ShortformMotionRun(shortform_id=sf.id, started_at=started or now(), finished_at=finished))
    return _put(fresh, models.ShortformMotion(run_id=run.id, shortform_id=sf.id, scene_no=1, level=level, status=status, **row))


def test_restart_block_is_zero_when_nothing_runs(fresh, capsys):
    assert _run_cli(capsys, "restart-block") == ["0"]
    lines = _run_cli(capsys, "restart-block", "--detail")
    assert lines == ["0", "진행 중: 0", "움직임 장면: 0", "대기 걸음: 0", "뮤즈 목소리: 0"]


def test_restart_block_includes_busy_jobs(fresh):
    _put(fresh, models.TrialCheck(status="running"))
    _put(fresh, models.ReviewSync(status="running"))
    assert _blocks(fresh)["진행 중"] == 2


def test_doll_high_drawing_for_two_hours_blocks_restart_but_not_deploy(fresh, capsys):
    """워커는 쉬고 노트북 프로그램만 그리는 중: busy는 0(배포는 진행), restart-block은 1 이상."""
    _put(fresh, models.WorkerState(id=worker_state.ROW_ID, state=models.WORKER_IDLE, message="", last_seen_at=now()))
    _motion(fresh, level=models.MOTION_LEVEL_DOLL_HIGH, started=_ago(hours=2))
    assert _run_cli(capsys, "busy") == ["0"]
    assert int(_run_cli(capsys, "restart-block")[0]) >= 1


@pytest.mark.parametrize("level,setting", [
    (models.MOTION_LEVEL_RECIPE, "shortform_motion_budget_minutes"),
    (models.MOTION_LEVEL_DOLL_DRAFT, "shortform_motion_budget_minutes"),
    (models.MOTION_LEVEL_DOLL_HIGH, "shortform_doll_high_minutes"),
])
def test_motion_scene_counts_until_the_run_is_too_old(fresh, level, setting):
    limit = getattr(get_settings(), setting) * 60 + motion.HARD_EXTRA_SECONDS
    _motion(fresh, level=level, started=_ago(seconds=limit - 60))
    _motion(fresh, level=level, started=_ago(seconds=limit + 60))
    assert _blocks(fresh)["움직임 장면"] == 1


@pytest.mark.parametrize("status", models.MOTION_RUNNING)
def test_scene_being_drawn_counts_however_old_the_run_is(fresh, status):
    """인형 걸음의 상한은 그린 시간만 세어, 프로그램이 꺼져 있던 걸음은 5시간 뒤에도 그리는 중일 수 있다."""
    _motion(fresh, level=models.MOTION_LEVEL_DOLL_HIGH, status=status, started=_ago(hours=5),
            claimed_at=_ago(minutes=10), lease_at=now(), claim_token="t")
    assert _blocks(fresh)["움직임 장면"] == 1


def test_old_run_whose_program_lost_contact_stops_blocking(fresh):
    _motion(fresh, level=models.MOTION_LEVEL_DOLL_HIGH, started=_ago(hours=5),
            claimed_at=_ago(minutes=10), lease_at=_ago(seconds=motion.LEASE_SECONDS + 60), claim_token="t")
    assert _blocks(fresh)["움직임 장면"] == 0


@pytest.mark.parametrize("stopped", [
    {"sf_status": models.SF_CANCELLED}, {"sf_status": models.SF_APPROVED}, {"sf_status": models.SF_VOICE_WAIT},
    {"finished": now()},
])
def test_live_contact_does_not_revive_work_no_longer_needed(fresh, stopped):
    _motion(fresh, level=models.MOTION_LEVEL_DOLL_HIGH, started=_ago(hours=5), lease_at=now(), claim_token="t", **stopped)
    assert _blocks(fresh)["움직임 장면"] == 0


def test_motion_counts_unfinished_scenes_of_open_runs_only(fresh):
    for status in (models.MOTION_PLAN, models.MOTION_PREVIEW_QUEUED, models.MOTION_REVIEW, models.MOTION_FINAL_QUEUED):
        _motion(fresh, status=status)
    for status in models.MOTION_ENDED:
        _motion(fresh, status=status)
    _motion(fresh, finished=now())
    assert _blocks(fresh)["움직임 장면"] == 4


def test_doll_still_is_drawn_in_the_picture_step(fresh):
    _motion(fresh, sf_status=models.SF_ASSETS_QUEUED, level=models.MOTION_LEVEL_DOLL_STILL)
    assert _blocks(fresh)["움직임 장면"] == 1


@pytest.mark.parametrize("sf_status,level", [
    (models.SF_CANCELLED, models.MOTION_LEVEL_RECIPE),
    (models.SF_APPROVED, models.MOTION_LEVEL_RECIPE),
    (models.SF_CANCELLED, models.MOTION_LEVEL_DOLL_HIGH),
    (models.SF_APPROVED, models.MOTION_LEVEL_DOLL_HIGH),
    (models.SF_SCRIPT_REVIEW, models.MOTION_LEVEL_RECIPE),  # 대본을 고치러 돌아갔다
    (models.SF_VOICE_WAIT, models.MOTION_LEVEL_DOLL_DRAFT),
    (models.SF_RENDER_QUEUED, models.MOTION_LEVEL_DOLL_STILL),  # 그림 단계를 떠났다
])
def test_motion_the_user_stopped_does_not_block(fresh, sf_status, level):
    _motion(fresh, sf_status=sf_status, level=level)
    assert sum(_blocks(fresh).values()) == 0


def test_queued_step_counts_for_thirty_minutes(fresh):
    for status in models.SF_QUEUED_STATUSES:
        _put(fresh, models.Shortform(status=status, options={}, queued_at=_ago(minutes=29)))
        _put(fresh, models.Shortform(status=status, options={}, queued_at=_ago(minutes=31)))
    _put(fresh, models.Shortform(status=models.SF_SCRIPT_REVIEW, options={}))  # 사람 차례
    assert _blocks(fresh)["대기 걸음"] == len(models.SF_QUEUED_STATUSES)


def test_muse_voice_counts_for_an_hour(fresh):
    old, young = _ago(minutes=61), _ago(minutes=59)
    _put(fresh, models.MuseRequest(status=models.MUSE_TAKEN, taken_at=young, updated_at=old))
    _put(fresh, models.MuseRequest(status=models.MUSE_TAKEN, taken_at=old, updated_at=young))  # 버린 요청
    for status in (models.MUSE_RECEIVED, models.MUSE_CHECKING):
        _put(fresh, models.MuseRequest(status=status, updated_at=young))
        _put(fresh, models.MuseRequest(status=status, updated_at=old))
    for status in (models.MUSE_WAITING, models.MUSE_DONE, models.MUSE_CANCELLED):
        _put(fresh, models.MuseRequest(status=status, taken_at=young, updated_at=young))
    assert _blocks(fresh)["뮤즈 목소리"] == 3


def test_restart_block_prints_no_number_when_db_is_unreadable(tmp_path, monkeypatch, capsys):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")  # 표가 없다
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine))
    assert ops.main(["restart-block", "--detail"]) != 0
    out = capsys.readouterr()
    assert out.out == "" and out.err
    engine.dispose()


def test_upload_name_follows_where_it_goes(rows):
    before = _busy()
    _add(rows, models.ShortformUpload(shortform_id=987654, platform=models.SOCIAL_INSTAGRAM,
                                      status=models.UPLOAD_UPLOADING, beat_at=now()))
    after = _busy()
    assert after["인스타 올리기"] - before["인스타 올리기"] == 1
    assert after["유튜브 올리기"] == before["유튜브 올리기"]
    assert sum(after.values()) - sum(before.values()) == 1
