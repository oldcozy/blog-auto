import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from starlette.concurrency import run_in_threadpool

from app.auth import request_user_id, router as auth_router
from app.config import get_settings
from app.db import init_db
from app.logging_config import setup_logging
from app.logins import router as logins_router
from app.review_agent import router as review_agent_router, sync_router as review_sync_router
from app.reviews import router as reviews_router
from app.routes import router
from app.trials.routes import home_router as trial_home_router, router as trials_router
from app.trials.executions import router as trial_execution_router, agent_router as trial_agent_router
from app.trials.picks import router as trial_pick_router, agent_router as trial_pick_agent_router
from app.trials.checks import router as trial_check_router, agent_router as trial_check_agent_router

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
app.include_router(auth_router)
app.include_router(logins_router)
app.include_router(router)
app.include_router(trial_execution_router)
app.include_router(trial_pick_router)
app.include_router(trial_pick_agent_router)
app.include_router(trial_check_router)
app.include_router(trial_check_agent_router)
app.include_router(trial_agent_router)
app.include_router(trials_router)
app.include_router(trial_home_router)
# 상품 후기(docs/tasks/product-reviews.md). 연결기용 /api/reviews/agent/*·가져오기 /api/reviews/syncs/*(체험단 담당)를
# 먼저 붙인다: /api/reviews/{review_id}가 'agent'·'syncs'를 숫자로 읽으려다 422를 내기 때문
app.include_router(review_agent_router)
app.include_router(review_sync_router)
app.include_router(reviews_router)


# 로그인 잠금을 거치지 않는 PC 실행기 경로. 새 연결기 경로를 만들면 여기에도 더하고, 그 경로마다 authenticate_agent를 건다
AGENT_PATHS = ("/api/trials/agent/", "/api/reviews/agent/")


@app.middleware("http")
async def password_lock(request: Request, call_next):
    path = request.url.path
    # PC 실행기 경로는 세션 쿠키 대신 자체 Bearer 인증을 각 경로에서 강제한다(체험단·후기 연결기 모두 authenticate_agent).
    if path.startswith(AGENT_PATHS):
        return await call_next(request)
    if (path == "/api" or path.startswith("/api/")) and path not in {"/api/login", "/api/session", "/api/logout"}:
        # 계정 확인은 DB를 읽으므로 스레드에서 한다. 확인한 사용자 id는 라우트의 current_user가 쓴다
        try:
            user_id = await run_in_threadpool(request_user_id, request)
        except Exception:
            logger.exception("auth check failed", extra={"stage": "auth"})
            return JSONResponse({"detail": "DB에 연결할 수 없어 로그인을 확인하지 못했어요"}, status_code=503,
                                headers={"Cache-Control": "no-store"})
        if user_id is None:
            return JSONResponse({"detail": "로그인이 필요합니다"}, status_code=401,
                                headers={"Cache-Control": "no-store"})
        request.state.user_id = user_id
    return await call_next(request)


@app.get("/health")
def health() -> dict:
    """가동 감시용. 프로세스가 살아 있으면 ok."""
    return {"status": "ok"}
