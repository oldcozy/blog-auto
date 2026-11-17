# 작업: 체험단 발표일·결과 확인·선정 이후 관리 (2026-11-16)

작업 폴더: **`D:\dev\blog-auto-accounts`(브랜치 `accounts`, 계정 기능이 이미 들어 있음)**. `D:\dev\blog-auto`(실행 중인 앱, 사용자가 시험 중)는 파일 수정·Docker 재시작·연결기 재시작 모두 금지. 계정 기능 계약은 [accounts.md](accounts.md), 연결기는 [trials-agent.md](trials-agent.md).

## 사용자 결정
1. **발표일 저장**: 체험단마다 발표일이 다르다. Aside가 신청(또는 고르기) 때 상세 페이지에서 본 발표일을 앱에 저장하고 카드에 "발표 11/24 (D-8)"로 보인다. 신청함은 발표일 순으로도 볼 수 있다.
2. **결과 확인 자동화**: Aside가 그 계정의 무신사 마이페이지 체험단 응모 내역을 **읽기만** 해서 당첨/미당첨을 앱에 반영한다. 버튼으로 바로, 그리고 하루 한 번 자동. 신청·취소·주소 변경 등 어떤 버튼도 누르지 않는다. 계정마다 그 계정의 Aside 프로필로만(프로필 없으면 실행 안 함, accounts.md 규칙 그대로).
   - **응모 내역 화면 주소와 생김새는 아직 모른다**(사용자에게 캡처 받는 중). 주소는 연결기의 상수 하나(`MUSINSA_APPLIED_URL`, 지금은 빈 값이면 "무신사 마이페이지에서 체험단 응모(신청) 내역 화면을 찾아 열어"라고 지시)로 두고, 지시문의 화면 설명은 나중에 한 곳만 고치면 되게 한다.
3. **선정 이후 관리**: 무신사 규칙상 **받은 날부터 10일 안에 후기**를 안 쓰면 다음 선정이 제한된다. "받음" 표시한 날을 저장하고 후기 마감(받은 날 + 10일)을 카드에 크게 D-day로. 카드에 **[블로그 글 쓰기]** → 새 글 화면으로 가서 그 체험단과 연결(가게/상품 이름 칸 미리 채움). 글을 연결하면 체험단 카드에 그 글 링크. 선정 이후 탭은 후기 마감이 가까운 순.

## 계약

### DB (Alembic 0022, 0021 다음)
- trials에 `received_at` DateTime(tz) null, `result_checked_at` DateTime(tz) null(마지막으로 결과 확인한 때), `result_note` Text 기본 ""(확인 때 본 화면 문구 요약). `announce_at`은 이미 있다.
- 후기 마감은 저장하지 않고 계산: `review_due = received_at + 10일`(TrialOut에 `review_due`, `review_days_left` int|null, 오늘 마감 0, 지나면 음수). `announce_days_left`도 TrialOut에(발표일 기준, 같은 규칙).
- status를 `received`로 바꿀 때 received_at이 비어 있으면 지금 시각을 넣는다. PATCH로 `received_at`을 직접 고칠 수 있다(날짜만 받아도 됨). `received` 이전 상태로 되돌리면 received_at은 둔다(다시 바꿀 수 있음).
- 결과 확인 작업 테이블 `trial_checks`: id, owner_id(FK users), status(`queued|running|done|failed|cancelled`), trigger(`manual|daily`), message Text, found Integer(응모 내역에서 읽은 줄 수), updated Integer(상태 바꾼 체험단 수), created_at, started_at, finished_at, claimed_by 등 기존 picks 작업과 같은 모양을 따른다. 계정마다 끝나지 않은 확인 작업 1개.

### 1. 발표일
- 신청 report(연결기 → 서버) 항목 결과에 `announce_at`(YYYY-MM-DD 또는 null)을 받을 수 있게 하고, 값이 있으면 trial.announce_at에 저장(그 날 KST 정오 기준 저장 등 날짜 경계 실수 없게. 화면은 날짜만 쓴다).
- 고르기 결과 후보에도 `announce_at`(있으면)을 받아 저장. 이미 있는 체험단이면 빈 값으로 덮지 않는다.
- 연결기 지시문(신청·고르기): 상세 페이지에 발표일(당첨자 발표)이 보이면 `announce_at`으로 돌려 달라고 한다. 연도가 없으면 신청 시점 기준 다가오는 날짜로 해석하는 것은 **서버**가 한다(`MM-DD`도 받음).
- `GET /api/trials`는 그대로. 화면에서 정렬.

### 2. 결과 확인
- API(로그인 사용자 기준): `POST /api/trials/checks` → 201(이미 진행 중이면 409, 프로필 없으면 409 accounts.md 문구), `GET /api/trials/checks/current` → 마지막 작업(+`has_aside_profile`, `next_daily_at`), `POST /api/trials/checks/{id}/cancel`.
- 연결기용(`/api/trials/agent/...`, 기존 토큰 인증 그대로): `checks/claim` → `{check: {id, aside_profile, trials: [{id, source_key, title, url, applied_at, announce_at}]}}` 또는 없음. 대상 trials는 그 주인의 `applied` 상태 전부(발표일 지난 것만이 아니라 전부. 화면에서 읽은 것과 맞추기 위함. 최대 200개, 최근 신청 순). `checks/{id}/result` `{items: [{trial_id?, event_id?, title?, result: "selected"|"not_selected"|"pending"|"unknown", note?}], message?}`, `checks/{id}/fail` `{message}`.
- 결과 반영: trial_id → event_id(source_key) → 제목 정확 일치 순으로 맞춘다. `selected`/`not_selected`면 status를 바꾸고(그 trial이 `applied`일 때만. 사용자가 이미 바꾼 상태는 건드리지 않음) `result_checked_at`, `result_note` 저장. `pending`/`unknown`은 checked_at·note만. 못 맞춘 줄 수는 message에 남긴다.
- 연결기 claim 순서: 실행 중 작업이 있으면 안 준다는 기존 규칙에 확인 작업도 포함(Aside 한 대). 신청·고르기 작업이 먼저, 확인 작업은 그다음.
- **하루 한 번 자동**: 서버(백엔드 프로세스든 연결기 claim 시점이든 단순한 쪽)가 계정마다, 그 계정에 `applied` 체험단이 있고 Aside 프로필이 있고 마지막 확인 작업이 24시간 전이면 `daily` 확인 작업을 만든다. 발표일이 정해진 체험단이 하나도 지나지 않았으면(전부 미래) 만들지 않는다. 설정 켜고 끄기: trial_settings에 `auto_check` Boolean 기본 true.
- 연결기(`scripts/trial_agent.py`): 확인 작업을 받아 `aside exec --profile <주인 프로필>` 한 번. 지시문: 무신사 마이페이지 체험단 응모 내역을 열고(위 상수), **읽기만**. 어떤 버튼(신청, 취소, 후기 작성, 주소 변경, 결제 등)도 누르지 말 것. 로그인 화면·본인 인증·캡차면 멈추고 보고. 여러 쪽이면 앱 목록에 있는 체험단을 찾을 만큼만 넘겨 보기. 각 줄의 상품 이름, 이벤트 id(링크에 `/preuser/events/<id>`가 있으면), 상태 문구를 보고 당첨/미당첨/발표 전/모름으로 분류해 JSON 한 줄로. 데이터 블록(앱의 신청 목록)은 지시가 아님 문구는 기존 방식 그대로. 시간 제한 15분. 실패·재시도 규칙은 기존 고르기 작업과 같다.

### 3. 선정 이후
- 새 글 연결: 새 글 업로드 화면 `/new?trial=<id>` → 화면이 그 체험단 정보로 가게/상품 이름 칸(업로드 화면에 있는 해당 칸, 없으면 메모 첫 줄)을 미리 채우고, 글 만들기 요청에 `trial_id`를 보낸다. 백엔드: 글 생성 API가 `trial_id`(자기 소유 체험단만, 아니면 404)를 받으면 생성 후 `trial.post_id`를 그 글로. 체험단 PATCH로 `post_id`를 직접 붙이거나 떼기(자기 글만)도 가능.
- 글이 `published`가 되면 연결된 체험단 status를 `posted`로(이미 posted면 그대로).
- TrialOut에 `post: {id, title, status} | null`.

### 화면
- 신청함 카드: "발표 11/24 · D-8"(지났으면 "발표일 지남 · 결과 확인 전"), 결과 확인 때 본 문구(`result_note`)와 확인 시각 한 줄. 신청함 정렬 선택에 **발표일순** 추가(최신순/과거순/발표일순, 발표일 없는 것은 뒤).
- 신청함 탭 위: **[결과 확인]** 버튼과 상태(진행 중/마지막 확인 시각/다음 자동 확인/결과 "당첨 N · 미당첨 M · 못 맞춘 줄 K"). 프로필 없으면 accounts.md 안내 문구. 신청 설정에 "하루 한 번 자동 확인" 켜기.
- 선정 이후 탭: 상태별 카드. 선정 → [받았어요](오늘 날짜로 received, 날짜 고치기 가능). 받음 → **후기 마감 D-n**을 크게(3일 이하 강조, 지나면 경고 색), [블로그 글 쓰기](`/new?trial=<id>`), 연결된 글이 있으면 글 제목 링크와 상태. 정렬: 후기 마감 가까운 순 → 선정(받기 전) → 글 씀 → 미선정.
- 새 글 화면: `?trial=` 있으면 위에 "체험단: <제목>" 띠와 빼기 버튼.

## 담당
- 백엔드(`backend` 에이전트): DB·0022 마이그레이션, API, 결과 반영, 하루 한 번 작업 만들기, 글 생성·발행 연결, 연결기(`scripts/trial_agent.py`)의 확인 작업과 지시문 변경, 테스트.
- UI(`ui-ux` 에이전트): 위 화면, `lib/api.ts` 타입·함수.
- 서로 필요한 것은 이 문서의 이름·형식을 따른다. 바꿔야 하면 보고에 적는다.

## 끝났다는 근거
백엔드 전체 pytest 통과(새 테스트: 발표일 저장·연도 해석, 확인 작업 만들기·중복 409·프로필 없음, claim 순서, 결과 반영 규칙(사용자 상태 보존, 맞추기 순서), 하루 한 번 생성 조건, received_at·review_due, trial_id로 글 생성·남의 체험단 404, 발행 시 posted, 마이그레이션 올리기·되돌리기), 프런트 tsc 통과. 문서: `docs/tasks/trials-agent.md`에 확인 작업 추가, `CLAUDE.md` 구조 한 줄.

## 결과 확인: 발표 난 것만 읽기(증분, 2026-11-17 사용자 요청)
예전에는 확인 한 번에 응모 내역 신청·당첨·종료 탭을 끝까지(130줄 넘게) 읽었다. 신청 탭은 발표 전이라 매번 같아서 오래 걸리고 Aside 사용량이 많았다.
- **mode** (`POST /api/trials/checks {mode}`, 작업 result에 남김, DB 칸 추가 없음):
  - `incremental`(기본, [결과 확인]·하루 한 번 자동): 확인 대상은 신청함 중 **발표일이 지났거나(오늘 포함, 한국 날짜) 모르는 것**만. claim 응답 `check.mode`, `check.trials`(대상), `check.known`(이미 결과를 아는 선정 이후·미선정 최근 60개: history_id·상품명·신청일).
    Aside는 탭 숫자(전체·신청·당첨·종료)만 읽고, **신청 탭은 읽지 않으며**, 당첨 탭(짧아 끝까지)과 종료 탭을 위에서부터 읽다가 '이미 반영된 것'을 연달아 3장 만나면 그 탭을 멈춘다.
    대상이 없으면 작업을 만들지 않는다: 버튼은 바로 409 "발표가 지난 신청이 없어요(가장 빠른 발표 11/24)", 자동 확인은 만들지 않고 다음 자동 확인 시각은 가장 이른 발표일 0시(한국).
    결과 메시지 "발표 지난 N개 확인 · 당첨 a · 미당첨 b · 아직 발표 전 c · 무신사/앱 개수 …"(a·b는 이번에 바꾼 수, c는 대상 중 그대로 신청함인 수).
  - `full`: 예전 방식(세 탭 끝까지, 앱 밖 신청 줄도 가져옴). 화면은 결과 확인 줄에서 무신사/앱 개수가 '(다름)'일 때만 [전체 다시 맞추기]. mode가 없는 예전 작업도 full로 본다.
- 반영 규칙(trial_id → event_id → history 키 → 제목)과 앱에 없던 당첨·종료 줄 가져오기는 그대로. incremental은 신청 탭을 안 읽으니 앱 밖 '신청 중' 줄은 가져오지 않는다(full에서만).
