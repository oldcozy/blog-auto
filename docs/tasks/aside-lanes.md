# 작업: Aside 작업 동시 실행(줄 나누기) (2026-11-17, 집 PC)

사용자 요청: Aside는 여러 세션을 동시에 돌릴 수 있는데, 체험단 신청(93개, 약 1시간 반)이 도는 동안 쿠팡 리뷰 가져오기가 "PC 실행기가 맡기를 기다려요"에서 멈춰 있다.
지금은 서버(claim의 busy 조건)와 연결기(serve 반복 하나) 모두 "Aside는 한 번에 하나"로 막는다.

## 결정
Aside 작업을 **두 줄(lane)** 로 나눈다. 같은 줄 안에서는 지금처럼 하나씩, 다른 줄끼리는 동시에 돈다.
- `trials` 줄: 체험단 신청(executions), AI 고르기(picks), 결과 확인(checks). 셋은 서로 계속 막는다(지금 순서·우선순위 그대로).
- `reviews` 줄: 후기 등록(ProductReview `posting`), 후기 가져오기(ReviewSync `running`, 다른 구매자 리뷰 읽기 포함). 둘은 서로 계속 막는다.

## 계약 (이름·형식 고정)

### 서버 (claim 조건)
- `backend/app/trials/executions.py` claim의 `busy`, `picks.py` claim의 `busy`, `checks.py`의 `_busy`: `ProductReview.status == "posting"`, `ReviewSync.status == "running"` 조건을 뺀다(체험단 줄 조건만 남김). — **체험단 담당**
- `backend/app/review_agent.py`의 `busy_clause()`: `TrialExecution`(IN_AGENT·queued), `TrialPick` running, `TrialCheck` running 조건을 뺀다(후기 줄 조건만: posting, sync running). 가져오기 claim의 `waiting_clause()`도 후기 줄 것만 남는지 확인. — **후기 담당**
- 각 docstring·주석의 "Aside 한 대" 문구를 "줄마다 하나(docs/tasks/aside-lanes.md)"로 고친다.
- 테스트: 신청 작업이 running이어도 후기 등록·가져오기 claim이 된다 / 후기가 posting·running이어도 신청·고르기·결과 확인 claim이 된다 / 같은 줄 안에서는 여전히 막힌다.

### 연결기 (`scripts/trial_agent.py`, 체험단 담당. `review_jobs.py`는 후기 담당이 필요하면 고침)
- `serve`에 `--lane all|trials|reviews`(기본 `all`).
  - `trials` 줄 반복: heartbeat → `claim` → 신청(serve_job), 없으면 `serve_pick`, 없으면 `serve_check`(지금 순서에서 후기 두 개만 뺀 것).
  - `reviews` 줄 반복: heartbeat → `review_jobs.serve_review`, 없으면 `review_jobs.serve_sync`.
  - `all`은 두 줄을 **스레드 두 개**로 같이 돌린다. 한 줄의 예외가 다른 줄을 죽이지 않게 하고, 일시 오류 재시도(transient, 대기 간격)는 줄마다 따로. 401/403 같은 치명 오류는 지금처럼 프로세스를 끝낸다(종료 코드 유지).
- 잠금: 지금의 `bridge-lock.db` 하나 대신 **줄마다** `<state-dir>/lane-<줄>.db`(BEGIN EXCLUSIVE). 같은 줄을 맡은 실행기가 이미 있으면 "이미 실행 중" 오류로 끝낸다(지금과 같은 방식). 이전 `bridge-lock.db`는 더 쓰지 않는다.
- 로그 줄마다 `"lane": "trials"|"reviews"`를 넣는다. 시작 문구에 맡은 줄을 적는다.
- 줄마다 쓰는 파일(일시 정지 기록 pending_pauses 등)이 섞이지 않게 한다. 출력(print)은 줄 단위로 한 번에 써서 두 스레드 로그가 한 줄 안에서 섞이지 않게.
- `run_trial_agent.ps1`·작업 스케줄러는 바꾸지 않는다(기본 `all`).
- 테스트(`backend/tests`의 연결기 테스트): 줄별 반복이 자기 작업만 부르는지, `--lane` 인자, 줄 잠금이 줄마다 따로인지.

## 적용 순서 (메인)
지금 돌고 있는 연결기(옛 코드, `bridge-lock.db`)와 신청 작업은 건드리지 않는다.
1. 합친 뒤 백엔드는 자동 반영(uvicorn reload).
2. 후기 줄만 맡는 실행기를 따로 띄운다: `python scripts/trial_agent.py serve --lane reviews`(로그 `connector-reviews.log`). 옛 연결기는 신청을 계속한다.
3. 신청 작업이 끝나면 따로 띄운 것을 끄고 작업 스케줄러 연결기를 다시 시작한다(새 코드, 기본 `all`).
