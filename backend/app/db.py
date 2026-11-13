from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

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


def init_db() -> None:
    """테이블이 없으면 만든다. (스키마 변경 관리 도구는 아직 쓰지 않는다)"""
    from app import models  # noqa: F401  테이블 정의를 등록한다

    if _is_sqlite and engine.url.database:
        Path(engine.url.database).parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def check_db() -> None:
    """DB에 연결할 수 없으면 예외를 던진다."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
