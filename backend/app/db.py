import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

logger = logging.getLogger("app")

_url = get_settings().database_url
_is_sqlite = _url.startswith("sqlite")

engine = create_engine(
    _url,
    pool_pre_ping=True,
    # Postgres: DB가 내려가 있어도 상태 확인이 오래 멈추지 않도록 연결 시도를 3초로 제한한다.
    connect_args={"check_same_thread": False} if _is_sqlite else {"connect_timeout": 3},
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"
# Alembic 도입 전 create_all로 만들던 스키마와 같은 리비전
INITIAL_REVISION = "0001"
# Postgres 권고 잠금(advisory lock) 번호. 이 앱의 마이그레이션 전용으로 아무 값이나 고정해 둔다.
_PG_MIGRATION_LOCK = 0x626C6F67  # "blog"


def init_db(bind: Engine | None = None) -> None:
    """스키마를 최신 리비전으로 올린다(alembic upgrade head).

    - 테이블은 있는데 alembic_version이 없으면(Alembic 도입 전 create_all로 만든 DB) 초기 리비전으로
      stamp한 뒤 올린다.
    - 백엔드와 워커가 동시에 시작해 둘 다 이 함수를 부르므로, 상태 확인부터 마이그레이션까지를 잠금 안에서 한다.
      먼저 잡은 쪽이 끝내고 나면 다른 쪽은 이미 최신인 것을 보고 아무것도 하지 않는다.
      Postgres: 트랜잭션 단위 권고 잠금(커밋 때 풀림). DDL도 같은 트랜잭션이라 중간에 실패하면 통째로 되돌아간다.
      SQLite: DB 파일 옆의 잠금 파일에 배타 트랜잭션을 건다(DDL이 트랜잭션에 묶이지 않아 DB 파일 자체로는 못 막는다).
    """
    bind = bind or engine
    is_sqlite = bind.dialect.name == "sqlite"
    db_file = bind.url.database if is_sqlite and bind.url.database not in (None, "", ":memory:") else None
    if db_file:
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)

    with _sqlite_lock(db_file) if db_file else nullcontext(), bind.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _PG_MIGRATION_LOCK})
        _upgrade(connection)


def _upgrade(connection: Connection) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(ALEMBIC_INI))
    config.attributes["connection"] = connection  # env.py가 이 연결(잠금을 잡은 트랜잭션)을 그대로 쓴다
    config.attributes["from_app"] = True  # 앱의 JSON 로그 설정을 덮어쓰지 않게 한다

    tables = set(inspect(connection).get_table_names())
    if "alembic_version" not in tables and "posts" in tables:
        logger.info("existing schema without alembic_version: stamping %s", INITIAL_REVISION)
        command.stamp(config, INITIAL_REVISION)
    command.upgrade(config, "head")


@contextmanager
def _sqlite_lock(db_file: str) -> Iterator[None]:
    """SQLite용 프로세스 간 잠금. 다른 쪽이 잡고 있으면 최대 60초 기다린다."""
    lock = sqlite3.connect(f"{db_file}.migrate-lock", timeout=60, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        yield
    finally:
        lock.close()  # 열린 트랜잭션은 닫힐 때 되돌려지고 잠금이 풀린다


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def check_db() -> None:
    """DB에 연결할 수 없으면 예외를 던진다."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
