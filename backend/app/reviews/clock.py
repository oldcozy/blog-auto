"""후기 연결기·가져오기 코드(agent_api.py, syncs.py, syncs_api.py, daily.py)가 함께 보는 시계.

예전에는 이 코드가 모두 app/review_agent.py 한 파일에 있어서, 테스트가 `review_agent.now`를 바꿔 끼우면 전부 가짜 시각을
봤다. 파일을 나눈 뒤에도 같은 범위가 한 시계를 보도록 모두 이 모듈의 now()를 부른다.
테스트는 `monkeypatch.setattr(clock, "source", 가짜)`로 바꿔 끼운다(now를 바꾸면 이미 가져간 모듈에는 효과가 없다).
후기 사용자 API(api.py)의 `_now`와 연결 확인(agent_common.online)은 예전처럼 이 시계를 보지 않는다.
"""

from datetime import datetime

from app import agent_common

source = agent_common.now


def now() -> datetime:
    return source()
