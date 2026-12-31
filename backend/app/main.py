import logging
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from starlette.concurrency import run_in_threadpool

from app import worker_watch
from app.auth import request_user_id, router as auth_router, via_cloudflare
from app.config import get_settings
from app.db import init_db
from app.logging_config import setup_logging
from app.logins import router as logins_router
from app.muse import RESULTS_PATH as MUSE_RESULTS_PATH, is_public_path as is_muse_public_path
from app.muse_results import clear_incoming as clear_muse_incoming
from app.review_agent import router as review_agent_router, sync_router as review_sync_router
from app.reviews import router as reviews_router
from app.routes import router
from app.shortform.api import router as shortform_router
from app.shortform.motion_agent_api import router as motion_agent_router
from app.social import logs as social_logs
from app.social.api import router as social_router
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
    social_logs.install()  # 구글이 돌려보낸 code가 접속 기록에 남지 않게
    try:
        init_db()
    except Exception:
        # DB가 잠시 내려가 있어도 /health 는 응답해야 하므로 기동은 계속한다.
        logger.exception("init_db failed")
    clear_muse_incoming()  # 지난번에 받다가 꺼져 남은 뮤즈 결과 임시 파일(.part)을 비운다
    stop_worker_watch = worker_watch.start()  # 워커가 멈추면 메일로(이슈 #273)
    logger.info("backend started")
    yield
    stop_worker_watch()


_docs = settings.api_docs  # 서버에서는 API_DOCS=false로 /docs·/redoc·/openapi.json을 닫는다
app = FastAPI(title="blog-auto", lifespan=lifespan, docs_url="/docs" if _docs else None,
              redoc_url="/redoc" if _docs else None, openapi_url="/openapi.json" if _docs else None)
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
# 숏폼(docs/tasks/shortform-design.md). 블로그 클립(/api/clips)과 따로
app.include_router(shortform_router)
app.include_router(motion_agent_router)  # 노트북 움직임 프로그램용(이슈 #128)
app.include_router(social_router)  # 유튜브 연결·올리기(이슈 #226)


# 로그인 잠금을 거치지 않는 PC 실행기 경로(목록과 인증은 app/agent_common.py)
from app.agent_common import AGENT_PATHS  # noqa: E402


def _same_origin(origin: str) -> bool:
    expected = urlsplit(settings.public_base_url.strip())
    actual = urlsplit(origin.strip())
    return bool(expected.netloc) and (actual.scheme, actual.netloc.lower()) == (expected.scheme, expected.netloc.lower())


@app.middleware("http")
async def password_lock(request: Request, call_next):
    path = request.url.path
    if via_cloudflare(request):
        # 바깥(Cloudflare Tunnel)에서 온 요청: 연결기 경로는 아예 없는 것처럼, 변경 요청은 우리 주소에서 온 것만(M13)
        if path.startswith(AGENT_PATHS):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        # 뮤즈 결과 받기(정확히 POST /api/muse/results)는 쿠키가 아닌 Bearer 열쇠로만 받으므로 CSRF 걱정이 없다.
        # 뮤즈가 Origin(https://meta.ai 등)을 붙여 보내 403이 나던 것을 이 경로만 뺀다(12-12 infra 확인)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and path != MUSE_RESULTS_PATH:
            origin = request.headers.get("origin")
            if origin is None and request.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
                origin = ""
            if origin is not None and not _same_origin(origin):
                logger.warning("다른 사이트에서 온 변경 요청을 막음", extra={"stage": "auth"})
                return JSONResponse({"detail": "허용되지 않은 요청이에요"}, status_code=403)
    # PC 실행기 경로는 세션 쿠키 대신 자체 Bearer 인증을 각 경로에서 강제한다(체험단·후기 연결기 모두 authenticate_agent).
    if path.startswith(AGENT_PATHS):
        return await call_next(request)
    # 뮤즈 피드(정확히 /api/muse/feed), 미디어 서명 주소(/api/muse/media/ 아래), 결과 받기(정확히 /api/muse/results),
    # 상태 주소(/api/muse/status/ 아래 한 단계, 열쇠 없이 {version, pending}만):
    # 상태 주소 밖의 셋은 쿠키 대신 Bearer 열쇠와 서명(미디어)을 각 경로에서 확인한다(app/muse.py·muse_results.py). 예외는 이 넷뿐
    if is_muse_public_path(path):
        return await call_next(request)
    if (path == "/api" or path.startswith("/api/")) and path not in {"/api/login", "/api/session", "/api/logout", "/api/healthz"}:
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


@app.get("/api/healthz")
def healthz() -> PlainTextResponse:
    """바깥 감시용(Cloudflare Tunnel 너머에서 로그인 없이). DB를 읽지 않고 본문 `ok`만 낸다.

    인증 예외는 정확히 이 경로 하나(password_lock 의 집합)뿐이다.
    """
    return PlainTextResponse("ok", headers={"Cache-Control": "no-store"})


@app.get("/health/agent.txt")
def health_agent(request: Request) -> PlainTextResponse:
    """노트북 감시용: 연결기가 서버에 붙어 있는지 숫자 한 줄(여섯 개, app.ops.agent_status_text).

    로그인 없이 본다. `/api` 아래가 아니라서 프런트가 넘겨 주지 않고(바깥에서는 닿지 않음), 노트북 안의 8000번에서만 보인다.
    그래도 Cloudflare를 거쳐 온 요청이면 없는 주소처럼 답한다. 숫자만 내고 이름·비밀값은 내지 않는다.
    DB를 읽지 못하면 503과 `-1 -1 -1 -1 -1 -1`(감시는 200이 아니면 '모름'으로 본다).
    """
    from app import ops
    from app.db import SessionLocal

    if via_cloudflare(request):
        return PlainTextResponse("Not Found\n", status_code=404)
    headers = {"Cache-Control": "no-store"}
    try:
        with SessionLocal() as session:
            return PlainTextResponse(ops.agent_status_text(session), headers=headers)
    except Exception:
        logger.exception("agent status failed", extra={"stage": "health"})
        return PlainTextResponse(ops.AGENT_STATUS_UNKNOWN + "\n" + ops.AGENT_STATUS_HELP + "\n", status_code=503, headers=headers)
