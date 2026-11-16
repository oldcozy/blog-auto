"""0016의 미착수 작업을 보존해 0017로 올리고, 재실행 없이 종료할 수 있는지 검증한다."""

from datetime import datetime, timedelta, timezone

from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, create_engine, inspect, text
from sqlalchemy.orm import Session

from app import models
from app.db import ALEMBIC_INI
from app.trials.executions import cancel, expire_unstarted


def migrate(engine, revision, downgrade=False):
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        (command.downgrade if downgrade else command.upgrade)(config, revision)


def test_legacy_pending_job_upgrade_pause_cancel_and_downgrade(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "legacy.db"))
    try:
        migrate(engine, "0016")
        job_id = "b" * 32
        old = datetime.now(timezone.utc) - timedelta(minutes=10)
        items = [{"trial_id": 1, "status": "pending", "title": "기존 상품"}]
        with engine.begin() as connection:
            jobs = Table("trial_executions", MetaData(), autoload_with=connection)
            bridge = Table("trial_agent_connection", MetaData(), autoload_with=connection)
            connection.execute(jobs.insert(), dict(id=job_id, active_slot=1, status="running", items=items,
                cancel_requested=False, message="", claim_token="c" * 64, version=1,
                delay_min_seconds=5, delay_max_seconds=10, created_at=old, updated_at=old))
            connection.execute(bridge.insert(), dict(id=1, last_seen_at=old))
        migrate(engine, "head")
        with Session(engine) as session:
            row = session.get(models.TrialExecution, job_id)
            assert row.status == "running" and row.items == items
            assert row.claimed_at is None and row.started_at is None
            assert session.get(models.TrialAgentConnection, 1).protocol_version == 1
            expire_unstarted(session)
            assert row.status == "needs_review" and row.items == items and row.active_slot == 1
            result = cancel(job_id, session)
            assert result["status"] == "cancelled" and row.active_slot is None
        migrate(engine, "0016", downgrade=True)
        assert "started_at" not in {c["name"] for c in inspect(engine).get_columns("trial_executions")}
        with engine.connect() as connection:
            assert connection.execute(text("select status from trial_executions where id=:id"), {"id": job_id}).scalar_one() == "cancelled"
    finally:
        engine.dispose()


def test_consent_columns_default_off_for_existing_rows_and_downgrade(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "consent.db"))
    try:
        migrate(engine, "0017")
        now = datetime.now(timezone.utc)
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO trial_settings (id, default_options) VALUES (1, '사이즈 M')"))
            jobs = Table("trial_executions", MetaData(), autoload_with=connection)
            connection.execute(jobs.insert(), dict(id="d" * 32, active_slot=None, status="completed", items=[],
                cancel_requested=False, message="", claim_token="", version=1,
                delay_min_seconds=5, delay_max_seconds=10, created_at=now, updated_at=now))
        migrate(engine, "0018")
        with engine.connect() as connection:
            assert tuple(connection.execute(text("select apply_consent, delivery_request from trial_settings")).one()) == (0, "문앞에 놔주세요")
            assert tuple(connection.execute(text("select apply_consent, delivery_request from trial_executions")).one()) == (0, "")
        migrate(engine, "0017", downgrade=True)
        for table in ("trial_settings", "trial_executions"):
            names = {c["name"] for c in inspect(engine).get_columns(table)}
            assert "apply_consent" not in names and "delivery_request" not in names
    finally:
        engine.dispose()
