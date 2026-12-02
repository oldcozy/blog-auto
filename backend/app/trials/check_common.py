"""결과 확인 모듈들(checks·history_match·check_report·check_schedule)이 함께 쓰는 것: 시계, 작업 방식 이름.

2026-12-02 checks.py를 나누면서 만들었다(동작 그대로). 결과 확인 쪽 코드는 모두 `check_common.now()`로 시각을 읽는다.
테스트는 이 모듈의 `now`만 바꿔 끼우면 네 모듈에 같은 가짜 시계가 닿는다(예전의 `checks.now`와 같은 범위).
이 모듈은 다른 체험단 모듈을 가져오지 않는다.
"""

from app import models
from app.agent_common import now  # noqa: F401  (check_common.now()로 부른다. 테스트가 바꿔 끼우는 자리)


MODES = ("incremental", "full", "sync")
SYNC_MODE = "sync"
# [다시 로그인했어요]: 무신사 로그인만 확인하는 1분짜리 작업(읽기만). 결과 확인 작업 표를 trigger="login"으로 같이 쓴다
LOGIN_TRIGGER = "login"
LOGIN_MODE = "login"
AFTER_STATUSES = (models.TRIAL_SELECTED, models.TRIAL_NOT_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED)


def _mode(check: models.TrialCheck) -> str:
    if check.trigger == LOGIN_TRIGGER:
        return LOGIN_MODE
    mode = (check.result or {}).get("mode")
    return mode if mode in MODES else "full"  # 예전 작업(mode 없음)은 예전 방식
