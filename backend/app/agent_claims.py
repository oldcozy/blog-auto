"""연결기 claim의 요청 번호(request_id) → 맡김 표시(claim_token). docs/tasks/trials-agent.md '주소 여러 개'.

연결기 공용(2026-12-03 `app/trials/claim_keys.py`에서 옮김): 체험단 claim(신청·고르기·결과 확인)이 쓰고, 후기 claim도 같은 방법을 쓴다.
HMAC 문자열의 'trials-claim:' 머리는 옮기기 전과 같은 표시가 나오게 그대로 둔다(종류 kind로 기능을 나눈다).

연결기는 주소가 여러 개면 연결 오류·시간 초과 때 같은 요청을 다음 주소로 다시 보낸다(scripts/aside_common.py Api).
claim이 서버에 닿아 작업을 '진행 중'으로 바꿨는데 대답을 잃으면, 다시 보낸 claim이 다른 작업을 받거나 빈손이 되고
처음 작업은 시간 초과까지 줄을 막는다. 그래서 연결기는 논리 claim마다 번호를 만들어 재전송 때 같은 번호를 보내고,
서버는 claim_token을 그 번호에서 정해진 값으로 만든다(HMAC). 같은 번호가 다시 오면 그 표시로 맡긴 작업이 아직
진행 중인지 찾아 같은 작업을 다시 준다. DB 칸을 새로 만들지 않는다(claim_token 칸 그대로).

번호가 없는 예전 연결기는 예전처럼 무작위 표시를 받는다.
"""

import hashlib
import hmac
import secrets

from pydantic import BaseModel, Field

from app.config import get_settings


class ClaimInput(BaseModel):
    # 연결기가 만든 무작위 16바이트(hex 32자). 빈 값이면 예전 연결기
    request_id: str = Field(default="", pattern=r"^([0-9a-f]{32})?$")


def request_of(data: ClaimInput | None) -> str:
    return data.request_id if data is not None else ""


def token_for(kind: str, request_id: str) -> str:
    """claim_token(hex 64자). 번호가 있으면 (종류, 번호)로 정해진 값, 없으면 무작위.

    키는 연결기 토큰(TRIAL_AGENT_TOKEN): 번호만 아는 쪽은 표시를 만들 수 없다(번호와 표시는 같은 인증된 연결로만 오간다)."""
    if not request_id:
        return secrets.token_hex(32)
    key = get_settings().trial_agent_token.encode()
    return hmac.new(key, f"trials-claim:{kind}:{request_id}".encode(), hashlib.sha256).hexdigest()
