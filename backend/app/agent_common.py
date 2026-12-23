"""PC 연결기(scripts/trial_agent.py, Aside)와 서버 사이의 공통 부분: 인증, 연결 상태, 작업 주인의 Aside 프로필.

체험단 연결기 API(app/trials)와 후기 연결기 API(app/review_agent.py)가 같이 쓴다.
2026-12-02 리팩토링: 지금은 꺼 둔 웹 신청 모듈(trials/executions.py)에 있던 것을 옮겼다. 후기 기능이 체험단 내부에
묶이지 않게 하려는 것. 예전 이름(`executions.authenticate_agent` 등)도 그대로 쓸 수 있다.

연결기 경로를 새로 만들 때:
- 주소는 AGENT_PATHS 아래에 둔다(이 경로는 로그인 검사를 거치지 않는다, main.py).
- 라우터를 `APIRouter(prefix=..., dependencies=[Depends(authenticate_agent)])`로 만든다(경로마다 붙이다 빠뜨리지 않게).
  `tests/test_agent_auth.py`가 AGENT_PATHS 아래 모든 경로가 인증 없이는 401인지 확인한다.
"""

import hmac

from fastapi import Header, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.timeutil import as_utc, now

# 로그인 잠금을 거치지 않는 PC 실행기 경로(연결기는 계정 쿠키가 없다). 대신 authenticate_agent가 지킨다
AGENT_PATHS = ("/api/trials/agent/", "/api/reviews/agent/", "/api/motion/agent/")
NO_PROFILE = "Aside 프로필이 연결되지 않았어요. 관리자에게 요청하세요"
# 연결기 heartbeat가 이 시간 안에 왔으면 '연결됨'. 연결기는 쉴 때 6초마다(작업 중 10초마다) 보내고 일시 오류면 최대 10초 뒤 다시 보낸다.
# 예전 30초는 요청 1~2번 실패(시간 초과 15초 포함)로도 '연결 안 됨'이 깜박였다(2026-11-19 서버)
ONLINE_SECONDS = 45


def enabled() -> bool:
    return len(get_settings().trial_agent_token.encode()) >= 32


def authenticate_agent(authorization: str = Header(default="")) -> None:
    token = get_settings().trial_agent_token
    if not enabled() or not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "PC 실행기 인증이 필요해요")


def online(session: Session) -> bool:
    row = session.get(models.TrialAgentConnection, 1)
    return bool(enabled() and row and row.protocol_version == 2
                and (now() - as_utc(row.last_seen_at)).total_seconds() < ONLINE_SECONDS)


def owner_profile(session: Session, owner_id: int | None) -> str:
    """작업 주인의 Aside 프로필. 주인이 없거나 사용 중지거나 프로필이 없으면 ""."""
    owner = session.get(models.User, owner_id) if owner_id is not None else None
    if owner is None or owner.disabled or not owner.aside_profile:
        return ""
    return owner.aside_profile
