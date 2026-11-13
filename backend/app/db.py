from sqlalchemy import create_engine, text

from app.config import get_settings

# DB가 내려가 있어도 상태 확인이 오래 멈추지 않도록 연결 시도는 3초로 제한한다.
engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 3},
)


def check_db() -> None:
    """DB에 연결할 수 없으면 예외를 던진다."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
