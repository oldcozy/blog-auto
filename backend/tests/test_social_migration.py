"""0053 인스타 연결(이슈 #262): 칸 둘만 더하고, 올리고 내리고 다시 올려도 유튜브 연결과 올린 기록이 그대로다."""

import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.db import ALEMBIC_INI

AT = "2026-12-31 00:00:00"
TABLES = ("social_apps", "social_accounts", "shortform_uploads")


def _insert(conn, table: str, **values) -> None:
    """비울 수 없는 칸은 빈 값으로 채워 한 줄을 넣는다."""
    row = {}
    for column in inspect(conn).get_columns(table):
        if column["nullable"] or column["default"] is not None or column["name"] == "id":
            continue
        kind = str(column["type"])
        row[column["name"]] = AT if "DATE" in kind or "TIMESTAMP" in kind else False if "BOOL" in kind else 0 if "INT" in kind or "FLOAT" in kind or "DOUBLE" in kind else ""
    row |= values
    conn.execute(text(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})"), row)


def _check(engine) -> None:
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    def move(how, to):
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            how(config, to)

    def rows() -> dict:
        with engine.connect() as conn:
            return {t: [{k: v for k, v in r._mapping.items() if k not in ("config_id", "token_expires_at")}
                        for r in conn.execute(text(f"SELECT * FROM {t} WHERE platform = 'youtube' ORDER BY id"))] for t in TABLES}

    def columns() -> dict:
        return {t: {c["name"] for c in inspect(engine).get_columns(t)} for t in inspect(engine).get_table_names()}

    move(command.upgrade, "0052")
    with engine.begin() as conn:
        _insert(conn, "users", id=7, username="u", display_name="u", password_hash="x")
        _insert(conn, "shortforms", id=1, status="approved")
        _insert(conn, "social_apps", id=1, platform="youtube", client_id="c", client_secret_enc="v1.app")
        _insert(conn, "social_accounts", id=1, user_id=7, platform="youtube", status="connected", token_enc="v1.token", channel_title="채널")
        _insert(conn, "shortform_uploads", id=1, shortform_id=1, platform="youtube", status="done", url="https://www.youtube.com/shorts/x")
    before, was = rows(), columns()
    assert all(before.values())

    move(command.upgrade, "0053")
    added = {t: names - was[t] for t, names in columns().items() if names != was[t]}
    assert added == {"social_apps": {"config_id"}, "social_accounts": {"token_expires_at"}} and rows() == before
    with engine.begin() as conn:
        assert conn.execute(text("SELECT config_id FROM social_apps")).scalar_one() == ""
        assert conn.execute(text("SELECT token_expires_at FROM social_accounts")).scalar_one() is None
        _insert(conn, "social_apps", id=2, platform="instagram", config_id="123")
        _insert(conn, "social_accounts", id=2, user_id=7, platform="instagram", token_expires_at=AT)

    move(command.downgrade, "0052")
    assert columns() == was and rows() == before
    with pytest.raises(IntegrityError), engine.begin() as conn:  # 한 사람·한 곳에 하나인 약속도 남아 있다
        _insert(conn, "social_accounts", id=3, user_id=7, platform="youtube")
    move(command.upgrade, "head")
    assert rows() == before
    engine.dispose()


def test_0053_sqlite(tmp_path):
    _check(create_engine(f"sqlite:///{tmp_path / 'instagram.db'}"))


def test_0053_postgres():
    """TEST_POSTGRES_URL(빈 DB)이 있을 때만. 표를 모두 지우고 시작한다."""
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL 없음")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    _check(engine)
