"""0047 숏폼 표(이슈 #71): 올리면 세 표가 생기고 되돌리면 지워진다(다른 표·클립은 그대로)."""

import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.db import ALEMBIC_INI

TABLES = {"shortforms", "shortform_assets", "ai_usage"}


def _check_0047(engine) -> None:
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0046")
        assert not TABLES & set(inspect(conn).get_table_names())
        command.upgrade(config, "0047")
        conn.execute(text(
            "INSERT INTO shortforms (id, status, error, seed, topic, title, angle, target_seconds, voice_path, voice_seconds,"
            " video_path, video_seconds, description, cost_estimate_krw, cost_usd, created_at, updated_at)"
            " VALUES (1, 'topic_queued', '', '', '', '', '', 60, '', 0, '', 0, '', 0, 0,"
            " '2026-12-21 00:00:00', '2026-12-21 00:00:00')"
        ))
        conn.execute(text(
            "INSERT INTO shortform_assets (id, shortform_id, scene_no, kind, status, error, provider, model, prompt, path,"
            " seconds, op_id, cost_usd, license, attribution, source_url, created_at, updated_at)"
            " VALUES (1, 1, 1, 'card', 'done', '', '', '', '', '', 0, '', 0, '', '', '',"
            " '2026-12-21 00:00:00', '2026-12-21 00:00:00')"
        ))
        conn.execute(text(
            "INSERT INTO ai_usage (id, feature, provider, model, unit, quantity, cost_usd, created_at)"
            " VALUES (1, 'shortform', 'fake', 'm', 'image', 1, 0.0336, '2026-12-21 00:00:00')"
        ))
    names = set(inspect(engine).get_table_names())
    assert TABLES <= names and {"clips", "posts"} <= names
    with engine.connect() as conn:  # ai_generated 기본값 false
        assert not conn.execute(text("SELECT ai_generated FROM shortform_assets WHERE id = 1")).scalar_one()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0046")
    names = set(inspect(engine).get_table_names())
    assert not TABLES & names and {"clips", "posts"} <= names
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0047_shortforms_sqlite(tmp_path):
    _check_0047(create_engine(f"sqlite:///{tmp_path / 'shortform.db'}"))


def test_0047_shortforms_postgres():
    """TEST_POSTGRES_URL(빈 DB)이 있을 때만. 표를 모두 지우고 시작한다."""
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL 없음")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    _check_0047(engine)


# ---------- 0049 움직임(이슈 #128) ----------

MOTION_TABLES = {"shortform_motions", "shortform_motion_runs", "shortform_motion_samples", "motion_agent_connection"}


def _check_0049(engine) -> None:
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0048")
        assert not MOTION_TABLES & set(inspect(conn).get_table_names())
        command.upgrade(config, "0049")
        conn.execute(text("INSERT INTO shortform_motion_samples (id, recipe_hash, picture, effects, recipe, created_at)"
                          " VALUES (1, 'h', '', '', '{}', '2026-12-23 00:00:00')"))
    assert MOTION_TABLES <= set(inspect(engine).get_table_names())
    with engine.connect() as conn:  # good 기본값 true
        assert conn.execute(text("SELECT good FROM shortform_motion_samples WHERE id = 1")).scalar_one()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0048")
    names = set(inspect(engine).get_table_names())
    assert not MOTION_TABLES & names and {"shortforms", "clips"} <= names
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0049_motion_sqlite(tmp_path):
    _check_0049(create_engine(f"sqlite:///{tmp_path / 'motion.db'}"))


def test_0049_motion_postgres():
    """TEST_POSTGRES_URL(빈 DB)이 있을 때만. 표를 모두 지우고 시작한다."""
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL 없음")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    _check_0049(engine)


# ---------- 0050 대기 줄 차례(이슈 #154) ----------

def test_0050_queued_at_backfilled(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'queue.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0049")
        columns = {c["name"]: c for c in inspect(conn).get_columns("shortforms")}
        required = [n for n, c in columns.items() if not c["nullable"] and n != "id"]
        values = {n: "2026-12-24 05:00:00" if n.endswith("_at") else "0" for n in required}
        conn.execute(text(f"INSERT INTO shortforms (id, {', '.join(values)}) VALUES (1, {', '.join(':' + n for n in values)})"), values)
        command.upgrade(config, "0050")
        assert conn.execute(text("SELECT queued_at = updated_at FROM shortforms WHERE id = 1")).scalar_one()
        command.downgrade(config, "0049")
        assert "queued_at" not in {c["name"] for c in inspect(conn).get_columns("shortforms")}
    engine.dispose()


# ---------- 0052 유튜브 올리기(이슈 #226) ----------

SOCIAL_TABLES = {"social_apps", "social_accounts", "shortform_uploads"}


def _check_0052(engine) -> None:
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0051")
        before = set(inspect(conn).get_table_names())
        columns = {name: [c["name"] for c in inspect(conn).get_columns(name)] for name in before}
        conn.execute(text("INSERT INTO shortforms (id, status, error, seed, topic, title, angle, target_seconds, voice_path, voice_seconds,"
                          " video_path, video_seconds, description, cost_estimate_krw, cost_usd, created_at, updated_at)"
                          " VALUES (1, 'approved', '', '', '', '', '', 60, '', 0, '', 0, '', 0, 0,"
                          " '2026-12-31 00:00:00', '2026-12-31 00:00:00')"))
        command.upgrade(config, "0052")
        assert set(inspect(conn).get_table_names()) - before == SOCIAL_TABLES
        assert {name: [c["name"] for c in inspect(conn).get_columns(name)] for name in before} == columns  # 있던 칸은 그대로
    names = [c["name"] for c in inspect(engine).get_columns("shortform_uploads") if not c["nullable"]]
    values = {n: "2026-12-31 00:00:00" if n.endswith("_at") else "" for n in names}
    values |= {n: 1 for n in ("id", "shortform_id", "version", "video_size", "sent_bytes", "checks")} | {"platform": "youtube"}
    values = {n: v for n, v in values.items() if n not in ("synthetic", "final_sent")}
    insert = text(f"INSERT INTO shortform_uploads ({', '.join(values)}) VALUES ({', '.join(':' + n for n in values)})")
    with engine.begin() as conn:
        conn.execute(insert, values)
        assert tuple(conn.execute(text("SELECT synthetic, final_sent FROM shortform_uploads")).one()) == (True, False)
    with pytest.raises(IntegrityError), engine.begin() as conn:  # 같은 편·같은 곳은 하나만
        conn.execute(insert, {**values, "id": 2})
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0051")
        assert set(inspect(conn).get_table_names()) == before
        assert conn.execute(text("SELECT count(*) FROM shortforms")).scalar_one() == 1
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0052_social_sqlite(tmp_path):
    _check_0052(create_engine(f"sqlite:///{tmp_path / 'social.db'}"))


def test_0052_social_postgres():
    """TEST_POSTGRES_URL(빈 DB)이 있을 때만. 표를 모두 지우고 시작한다."""
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL 없음")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    _check_0052(engine)
