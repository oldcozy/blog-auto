"""체험단 잠시 멈춤 스위치(2026-12-03 사용자 결정, docs/tasks/trials-flow.md '잠시 멈춤').

무신사 보안 확인(Cloudflare '사람인지 확인')이 강해져 체험단 작업이 계속 막힌다. 우회하지 않고 앱 전체에서 체험단의
무신사 작업을 멈춘다. 설정 TRIALS_PAUSED(코드 기본값 켬: push만으로 운영이 멈춘다).

멈춘 동안:
- 무신사에 닿는 작업을 새로 만들지 않는다: 고르기(수동·매일 자동), 결과 확인(수동·매일 자동·밀린 일·연결기 재시작 뒤),
  로그인 확인([다시 로그인했어요]·[체크 통과했어요]), 신청. 사용자가 누른 요청은 PAUSED_MESSAGE로 거절(409)하고
  자동으로 만드는 곳(auto_pick_allowed·auto_check_allowed)은 조용히 건너뛴다.
- 연결기 claim이 체험단 작업(신청·고르기·결과 확인)을 내주지 않는다. 이미 대기 중인 작업은 그대로 둔다(풀면 이어 감).
- 그대로: 기록 보기, 사람이 하는 기록([선정됐어요]·받은 날·후기 마감·글 연결), 후기 마감 알림, 설정 저장, 연결기 연결 상태,
  후기 줄(쿠팡·무신사 상품 후기).
화면은 /api/trials/executions의 paused 하나만 본다.
"""

from fastapi import HTTPException

from app.config import get_settings

PAUSED_MESSAGE = "체험단은 잠시 멈췄어요. 무신사 보안 확인이 강해져 고르기, 결과 확인, 로그인 확인, 신청을 모두 쉬어요"


def paused() -> bool:
    return get_settings().trials_paused


def refuse_if_paused() -> None:
    """사용자가 누른 무신사 작업 요청을 거절한다(다른 거절과 같은 409 + 안내 문구)."""
    if paused():
        raise HTTPException(409, PAUSED_MESSAGE)
