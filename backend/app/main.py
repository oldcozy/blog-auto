import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.db import init_db
from app.logging_config import setup_logging
from app.routes import router

settings = get_settings()
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # uvicorn이 자기 로그 설정을 끝낸 뒤에 덮어써야 형식이 통일된다.
    setup_logging(settings.log_level)
    try:
        init_db()
    except Exception:
        # DB가 잠시 내려가 있어도 /health 는 응답해야 하므로 기동은 계속한다.
        logger.exception("init_db failed")
    logger.info("backend started")
    yield


app = FastAPI(title="blog-auto", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health() -> dict:
    """가동 감시용. 프로세스가 살아 있으면 ok."""
    return {"status": "ok"}
