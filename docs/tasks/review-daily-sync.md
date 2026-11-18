# 작업: 쿠팡 리뷰 가져오기 하루 한 번 자동 + 기간 지남 표시 (2026-11-17, 집 PC)

사용자 요청: 새로 주문한 상품과 리뷰 기간이 지난 상품이 하루 단위로 자동 갱신되면 좋겠다. 시각은 **한국 시간 오전 10시 이후**(처음 9시였으나 2026-11-18 체험단 자동 고르기 9시와 같은 Aside 프로필에서 겹쳐 고르기가 23분 제한을 넘겨 10시로 옮김, BACKLOG T11. `DAILY_SYNC_HOUR`).
곧 서버 노트북(도메인 등록)으로 옮기므로 **예약은 서버(DB)에서** 정한다. PC 쪽 예약 작업(작업 스케줄러·cron)은 쓰지 않는다.
연결기(Aside가 있는 PC)는 지금처럼 claim하러 올 뿐이고, 서버가 그때 조건을 보고 daily 작업을 만든다(체험단 `checks.ensure_daily`·`daily.ensure_daily_pick`과 같은 방식).

## DB (메인이 넣음, 0029 — 이미 main에 있음)
- `review_syncs.trigger` String(16), `manual`(기본) | `daily`
- `review_settings.auto_sync` Boolean, 기본 true(계정별 켜고 끄기)
- `product_reviews.missing_since` DateTime nullable: 가져오기 목록에서 사라진 때

## 계약 (후기 담당)

### 1. 하루 한 번 자동 가져오기
- `review_agent.py`에 `ensure_daily_sync(session) -> int`. 가져오기 claim(`/api/reviews/agent/syncs/claim`) 때 맨 먼저 부른다.
- 조건(계정마다): 사용자 `aside_profile` 있음·`disabled` 아님 + `review_settings.auto_sync`가 true(설정 행이 없으면 true로 본다) + **쿠팡 가져오기를 한 번이라도 한 계정**(그 계정의 coupang ReviewSync가 하나라도 있음 — 쿠팡 로그인이 없는 계정에서 매일 실패하지 않게) + 끝나지 않은 가져오기 없음(active_slot) + 지금이 한국 날짜 기준 오전 9시(`DAILY_SYNC_HOUR = 9`) 이후 + 오늘(한국 날짜) 0시 이후 시작된 가져오기(수동·자동, 성공·실패 상관없이)가 없음.
- 만들 때: `ReviewSync(platform="coupang", trigger="daily", status="queued", active_slot=1, message="하루 한 번 자동 가져오기를 기다리는 중이에요")`. 동시 생성은 유일 제약 IntegrityError로 막고 넘어간다.
- 후기 줄 우선순위는 그대로(등록 대기 후기가 먼저).

### 2. 기간 지남 표시
- 가져오기 결과 반영(`/syncs/{id}/result` 쪽)에서 **목록을 끝까지 읽었다고 보고한 경우에만**(결과에 `complete: true` — 연결기 지시문에 "목록을 끝까지 읽었으면 complete true, 중간에 멈췄거나 확실치 않으면 false"를 넣는다. 없으면 false로 본다):
  - 그 계정의 쿠팡 `kind="purchase"` 후기 중 `source_key`가 있고, 아직 등록 안 한 상태(사용자가 쓰기 전·초안 단계 — 등록 중/등록됨/실패 등 이미 진행한 것은 빼고, 정확한 상태 목록은 후기 담당이 코드 기준으로 정함)인데 이번 목록에 없는 것 → `missing_since`가 비어 있으면 지금 시각으로 채운다.
  - 이번 목록에 다시 보인 것 → `missing_since`를 비운다.
  - 결과 message에 "목록에서 사라짐 N개"를 더한다.
- `complete`가 false면 사라짐 판정은 하지 않는다(일부만 읽고 나머지를 지남으로 잘못 표시하지 않게).
- 후기 목록 API 응답에 `missing_since`. 화면: 후기 목록 기본에서 숨기고, "기간 지남(목록에서 사라짐) N개" 접힌 묶음이나 필터로 볼 수 있게. 안내 문구: "쿠팡 '리뷰 쓸 수 있는 상품'에서 사라졌어요. 기간이 지났거나 이미 리뷰를 썼을 수 있어요." 지우기는 지금 후기 지우기 그대로.

### 3. 기한 채우기(가능하면)
- 연결기 가져오기 지시문(`review_jobs.py`)에서 목록 카드에 기한이 없으면 **읽기만** 해서 알 수 있는 곳(카드를 펼치거나 상세·주문 화면의 "작성 가능 기간" 문구 등)에서 `deadline`을 채우게 한다. 리뷰 작성 버튼은 누르지 않는다(지금 규칙 그대로). 못 찾으면 빈 값. 상품이 많으면 시간이 늘어나니 상품마다 상세를 여는 것은 하지 않고, 목록 화면 안에서 볼 수 있는 것만.

### 4. 설정·화면
- 후기 설정(`/reviews/settings`)에 "쿠팡 리뷰 상품 하루 한 번 자동 가져오기(오전 10시 이후, PC가 켜져 있을 때)" 켜기/끄기 → `review_settings.auto_sync`. 설정 API 입출력에 `auto_sync`.
- 가져오기 상태에 다음 자동 가져오기 예정(`next_daily_at`, 체험단 결과 확인과 같은 식)과 마지막 가져오기가 자동인지(`trigger`) 표시.

### 테스트
- 10시 전에는 안 만들고 10시 후 하루 한 번만, 수동 가져오기를 이미 했으면 그날 안 만듦, auto_sync 꺼짐·프로필 없음·쿠팡 가져오기 한 번도 안 한 계정은 안 만듦.
- complete true일 때만 사라짐 표시, 다시 보이면 비움, 이미 진행한 후기는 건드리지 않음.
- 설정 저장.

## 메인 몫
- 0029 마이그레이션·모델(완료). 합친 뒤 워커·연결기 재시작은 메인이 한다.
