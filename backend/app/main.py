import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.config import get_settings
from app.db import check_db
from app.logging_config import setup_logging

settings = get_settings()
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # uvicorn이 자기 로그 설정을 끝낸 뒤에 덮어써야 형식이 통일된다.
    setup_logging(settings.log_level)
    logger.info("backend started")
    yield


app = FastAPI(title="blog-auto", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    """가동 감시용. 프로세스가 살아 있으면 ok."""
    return {"status": "ok"}


def _db_status() -> str:
    try:
        check_db()
        return "ok"
    except Exception:
        logger.exception("db check failed")
        return "error"


def _wordpress_status() -> str:
    if not settings.wordpress_url:
        return "not_configured"
    try:
        # 설치 전이면 설치 화면으로 넘어가므로, 응답이 오기만 하면 연결된 것으로 본다.
        httpx.get(f"{settings.wordpress_url.rstrip('/')}/wp-json/", timeout=3)
        return "ok"
    except httpx.HTTPError:
        return "unreachable"


@app.get("/api/status")
def status() -> dict:
    """화면에 보여줄 연결 상태."""
    return {
        "backend": "ok",
        "db": _db_status(),
        "wordpress": _wordpress_status(),
    }
