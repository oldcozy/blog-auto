"""0016의 미착수 작업을 보존해 0017로 올리고, 재실행 없이 종료할 수 있는지 검증한다."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, create_engine, inspect, text
from sqlalchemy.orm import Session

from app import models
from app.db import ALEMBIC_INI
from app.trials.executions import cancel, expire_unstarted
from tests.trial_logins import reset_logins  # noqa: F401,E402  (무신사 로그인 상태 비우기·메일 막기)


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
            result = cancel(job_id, session, SimpleNamespace(id=None))  # 주인 없는 옛 작업(첫 관리자 만들기 전)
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


def test_cleanup_drops_refresh_and_default_options_but_keeps_data(tmp_path):
    """0019: 자동 갱신·기본 옵션 칸만 지운다. 규칙·동의 설정과 체험단·실행 기록은 남고, 되돌리면 기본값으로 되살린다."""
    engine = create_engine("sqlite:///" + str(tmp_path / "cleanup.db"))
    removed = {"default_options", "auto_refresh", "refresh_minutes", "last_refreshed_at", "last_refresh_error"}
    try:
        migrate(engine, "0018")
        now = datetime.now(timezone.utc)
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO trial_settings (id, default_options, auto_refresh, rules, apply_consent, delivery_request)"
                " VALUES (1, '사이즈 M', 1, '{\"colors\": [\"블랙\"]}', 1, '경비실에 맡겨 주세요')"))
            connection.execute(text(
                "INSERT INTO trials (source, source_key, url, title, status, created_at, updated_at)"
                " VALUES ('musinsa', '1', 'https://www.musinsa.com/preuser/events/1', '상품', 'applied', :now, :now)"),
                {"now": now.isoformat()})
            jobs = Table("trial_executions", MetaData(), autoload_with=connection)
            connection.execute(jobs.insert(), dict(id="e" * 32, active_slot=None, status="completed", items=[],
                cancel_requested=False, message="", claim_token="", version=1, apply_consent=True,
                delivery_request="경비실에 맡겨 주세요", delay_min_seconds=5, delay_max_seconds=10,
                created_at=now, updated_at=now))
        migrate(engine, "0019")
        assert not removed & {c["name"] for c in inspect(engine).get_columns("trial_settings")}
        with engine.connect() as connection:
            row = connection.execute(text("select rules, apply_consent, delivery_request from trial_settings")).one()
            assert tuple(row) == ('{"colors": ["블랙"]}', 1, "경비실에 맡겨 주세요")
            assert connection.execute(text("select status from trials")).scalar_one() == "applied"
            assert connection.execute(text("select delivery_request from trial_executions")).scalar_one() == "경비실에 맡겨 주세요"
        migrate(engine, "0018", downgrade=True)
        with engine.connect() as connection:
            row = connection.execute(text(
                "select default_options, auto_refresh, refresh_minutes, last_refreshed_at, last_refresh_error,"
                " delivery_request from trial_settings")).one()
            assert tuple(row) == ("", 0, 60, None, "", "경비실에 맡겨 주세요")
    finally:
        engine.dispose()


def test_ai_pick_migration_upgrades_downgrades_and_keeps_data(tmp_path):
    """0020: trial_picks 추가, trials.pick_id/pick_reason 추가, trial_settings.rules → recent_prompts. 기존 데이터는 남는다."""
    engine = create_engine("sqlite:///" + str(tmp_path / "pick.db"))
    try:
        migrate(engine, "0019")
        now = datetime.now(timezone.utc)
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO trial_settings (id, rules, apply_consent, delivery_request)"
                " VALUES (1, '{\"colors\": [\"블랙\"]}', 1, '경비실에 맡겨 주세요')"))
            connection.execute(text(
                "INSERT INTO trials (source, source_key, url, title, status, options, note, created_at, updated_at)"
                " VALUES ('musinsa', '7', 'https://www.musinsa.com/preuser/events/7', '상품', 'applied', 'M', '메모', :now, :now)"),
                {"now": now.isoformat()})
        migrate(engine, "0020")
        inspector = inspect(engine)
        assert "trial_picks" in inspector.get_table_names()
        assert {"pick_id", "pick_reason"} <= {c["name"] for c in inspector.get_columns("trials")}
        assert any(fk["referred_table"] == "trial_picks" for fk in inspector.get_foreign_keys("trials"))
        settings_columns = {c["name"] for c in inspector.get_columns("trial_settings")}
        assert "rules" not in settings_columns and "recent_prompts" in settings_columns
        with engine.begin() as connection:
            assert tuple(connection.execute(text(
                "select status, options, note, pick_id, pick_reason from trials")).one()) == ("applied", "M", "메모", None, "")
            assert tuple(connection.execute(text(
                "select apply_consent, delivery_request, recent_prompts from trial_settings")).one()) == (1, "경비실에 맡겨 주세요", "[]")
            connection.execute(text(
                "INSERT INTO trial_picks (id, prompt, max_count, status, created_at, updated_at)"
                " VALUES (1, '니트', 30, 'done', :now, :now)"), {"now": now.isoformat()})
            connection.execute(text("UPDATE trials SET pick_id = 1, pick_reason = '니트 취향'"))
        with engine.connect() as connection:  # 0020 시점이라 ORM 모델(0021 이후 칸 포함)로는 읽지 않는다
            assert tuple(connection.execute(text("select pick_id, pick_reason from trials")).one()) == (1, "니트 취향")
        migrate(engine, "0019", downgrade=True)
        inspector = inspect(engine)
        assert "trial_picks" not in inspector.get_table_names()
        assert not {"pick_id", "pick_reason"} & {c["name"] for c in inspector.get_columns("trials")}
        with engine.connect() as connection:
            assert tuple(connection.execute(text("select rules, apply_consent from trial_settings")).one()) == ("{}", 1)
            assert connection.execute(text("select status from trials")).scalar_one() == "applied"
        migrate(engine, "head")  # 다시 올려도 된다
    finally:
        engine.dispose()
