# 작업: 멈춘 체험단 신청 작업 이어서 하기 (2026-11-16, 집 PC)

사용자 요청: 신청 작업이 중간에 멈추면(Aside 크레딧 부족, 필수 동의 대행 꺼짐, 확인 필요 등) 남은 상품을 다시 시작할 방법이 없다.
실제 사례: 94개 중 22개 신청 완료, #98이 Aside 402(크레딧 부족)로 `unknown` → 작업 `needs_review`, 남은 71개 `pending`.

## 계약 (이름·형식 고정)

### API (백엔드, `backend/app/trials/executions.py`)
`POST /api/trials/executions/{job_id}/resume` 본문 `{request_id: 32자리 hex, retry_ids: int[] (기본 []), pilot_confirmed: bool}` → 201 새 작업 `output(job)`.
- 자기 계정 작업만(아니면 404). `pilot_confirmed`가 false면 422(시작과 같은 문구).
- 대상 작업 상태: `needs_review`, `cancelled`, `completed`, `preflight_failed` 중 하나이고 남은 것이 있어야 한다. `queued`/`starting`/`running`이면 409("진행 중인 작업은 이어서 할 수 없어요").
- 대상 작업이 `needs_review`이면 먼저 지금 `cancel`과 같은 방식으로 닫는다(`running` 항목 → `unknown`, `cancelled`, active_slot 해제).
- 새 작업 항목 = 예전 작업 순서대로
  - `pending` 항목 전부 + `retry_ids`에 든 `unknown`/`blocked`/`failed` 항목(사용자가 "다시 시도"를 고른 것). retry_ids에 그 밖의 id가 있으면 422.
  - 단, 상품(trial)의 지금 상태가 `applied`(이미 신청됨)면 빼고, 마감이 지났거나 지원하지 않는 주소면 뺀다(빠진 수는 새 작업 message에 "마감이 지난 N개는 빼고 신청해요 · M개는 이미 신청했거나 신청할 수 없어 뺐어요". 마감만 지난 것은 처음 신청(start)과 같은 규칙).
  - 다시 시도하는 상품의 trial.status가 `applying`이면 그 항목의 `previous_status`(없으면 "new")로 되돌린 뒤 넣는다.
- 설정은 **지금 설정**(apply_consent, delivery_request, option_criteria)을 새로 읽고, 대기 시간은 예전 작업 값을 그대로 쓴다. `start`와 같은 검사(Aside 프로필, 연결기 온라인, 진행 중 작업 없음, 옵션 또는 기준 필요)를 거친다. 공통 부분은 함수로 빼서 `start`와 같이 쓴다.
- 남는 항목이 0개면 422("이어서 할 상품이 없어요", 모두 마감 때문이면 "이어서 할 상품이 모두 신청 마감이 지났어요").
- `output(job)`에 예전 작업에서 몇 개가 남았는지 알 수 있도록 각 작업 출력에 `remaining`(pending 수)과 `retryable`(`unknown`/`blocked`/`failed` 항목의 `[{trial_id, title, status, detail}]`)을 더한다.

### 화면 (UI/UX, 체험단 신청 진행 상자 `TrialAgentPanel.tsx` 등)
- 작업이 `needs_review`/`cancelled`/`completed`/`preflight_failed`이고 `remaining > 0` 또는 `retryable`가 있으면 **[남은 N개 이어서 신청]** 버튼.
- 누르면 확인 상자: 남은 개수, 지금 설정 요약(동의 대행 켜짐/꺼짐, 배송 문구), `retryable` 목록에 상품마다 "다시 시도" 체크(기본: Aside 실행 실패·크레딧 같은 `unknown`은 체크, `blocked`는 체크 안 함. 상세 문구 한 줄 표시), "고른 상품을 확인했고 실제 신청에 동의해요" 체크 → [이어서 신청].
- `unknown` 항목 옆 안내: "실제로 신청됐을 수 있어요. 무신사 응모 내역에서 확인한 뒤 다시 시도하세요."
- 시작 후에는 새 작업 진행 상자로 바뀐다(기존 폴링 그대로).
- `lib/api.ts` 타입·함수(`resumeExecution`).
