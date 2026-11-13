"""Alembic 실행 환경.

- DB 주소는 환경변수(DATABASE_URL, app/config.py)에서만 읽는다.
- 앱의 init_db()가 연결을 넘겨주면(config.attributes["connection"]) 그 연결을 그대로 쓴다.
  init_db()는 그 연결에서 동시 실행 잠금을 잡은 뒤 마이그레이션한다.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app import models  # noqa: F401  테이블 정의를 등록한다
from app.config import get_settings
from app.db import Base

config = context.config

# 명령줄에서 실행할 때만 alembic.ini의 로그 설정을 쓴다.
if config.config_file_name is not None and not config.attributes.get("from_app"):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _configure(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite는 컬럼 변경/삭제를 ALTER로 못 하므로 자동 생성 시 테이블 재작성(batch) 방식으로 만든다.
        render_as_batch=connection.dialect.name == "sqlite",
        compare_type=True,
    )


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(get_settings().database_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
