# 체험단 예비 기능 기록 (지운 기능과 되살리는 방법)

체험단 탭에서 지운 기능을 나중에 예비로 되살릴 수 있게 남기는 기록이다. 현재 흐름은 `docs/tasks/trials-agent.md`
(AI가 고르기 → 후보 확인 → 에이전트가 신청)를 본다.

기준점:

- 태그 `trials-before-ai-pick` = 커밋 `26928b9`. AI 고르기로 바꾸기 **직전** 상태(북마크 가져오기·링크로 추가·규칙 분류·
  차례로 신청이 모두 있음). 아래 1~4번 기능은 이 태그에서 되살린다.
- 커밋 `37b725f`(= `26928b9^`). Codex 실행·옛 Aside 지시문 복사·자동 갱신·기본 옵션을 지우기 **직전** 상태. 5~8번은 여기서 되살린다.

공통 주의:

- 파일을 통째로 되돌리면 그 뒤에 들어간 변경(Aside 연결기, 동의 대행, AI 고르기)이 함께 사라질 수 있다. 백엔드 파일
  (`routes.py`, `schemas.py`, `executions.py`, `models.py`, `api.ts`, `page.tsx`)은 `git show <기준>:<파일>`로 꺼내 보고
  필요한 함수만 옮겨 붙이는 쪽이 안전하다. 통째로 되돌려도 되는 것은 그 기능 전용 파일(아래 "전용 파일")뿐이다.
- DB 칸을 되살릴 때는 새 Alembic 리비전(0021 이후)을 만든다. 지난 리비전 파일을 고치지 않는다.
  `cd backend && .venv\Scripts\alembic revision --autogenerate -m "restore_xxx"` 후 내용을 검토한다.
- 테스트도 같은 기준에서 꺼낸다(`backend/tests/test_trials_rules.py`, `test_trials.py`의 해당 부분 등).

## 2026-11-16 AI 고르기로 바꾸며 지운 것 (사용자 결정 C)

지운 이유(공통): 체험단 고르기를 Aside에게 말로 된 취향 문구로 맡기는 두 단계(AI 고르기 → 에이전트 신청)로 바꾸면서
목록을 사람이 가져오고 규칙으로 나누던 기능이 필요 없어졌다. 화면과 코드가 두 갈래로 남으면 헷갈리고 고칠 곳이 늘어서 지웠다.

### 1. 목록 가져오기(북마크릿 "앱으로 보내기")와 `/trials/import`

- 하던 일: 무신사 체험단 목록 화면에서 북마크 "앱으로 보내기"를 누르면 보이는 카드의 링크·이름·브랜드·사진을 모아
  `/trials/import#d=<데이터>`로 넘기고, 화면에서 확인 후 `POST /api/trials/import`(1~500개)로 넣었다. 서버는 무신사를 읽지 않았다.
  이미 있는 항목은 비어 있는 제목·브랜드·이미지만 채웠다.
- 들어 있던 커밋: `fc5e20f`(북마크릿·가져오기 화면·API), `210dd68`(무신사 카드 `data-content-id` 읽기, 가상 스크롤 대응 수집 창).
- 전용 파일: `frontend/app/trials/import/page.tsx`, `frontend/lib/trialImport.ts`.
- 함께 고칠 곳: `backend/app/trials/routes.py`의 `import_trials`·`identify`·`_find`·`_image_url`·`_is_placeholder_title`,
  `schemas.py`의 `ImportItem`·`ImportIn`·`ImportOut`·`MAX_IMPORT_ITEMS`, `frontend/lib/api.ts`의 `importTrials`·`TrialImportItem`·
  `TrialImportResult`·`TRIAL_IMPORT_LIMIT`, `Trials.module.css`의 `.bookmarklet*`·`.instruction`·`.previewList`·`.summary*` 등(아직 남아 있음).
- DB: 새 칸 없음(`trials` 그대로). AI 고르기의 `picks.py`에 비슷한 정리 함수(`_image_url`, 무신사 주소 해석)가 있다.
- 되살리기:
  ```
  git checkout trials-before-ai-pick -- frontend/app/trials/import/page.tsx frontend/lib/trialImport.ts
  git show trials-before-ai-pick:backend/app/trials/routes.py   # import_trials와 도우미 함수를 옮겨 붙임
  ```
  화면: `/trials`의 도구 줄(`frontend/components/TrialTools.tsx`)에 `<Link href="/trials/import">목록 가져오기</Link>`를 다시 붙인다.
  가져온 항목은 `pick_id`가 없고 옵션이 비어 있으므로, 신청 전에 카드에서 옵션을 적어야 한다(지금 신청 규칙).

### 2. 링크로 추가

- 하던 일: 체험단 페이지 주소 하나를 붙여 넣어 등록(`POST /api/trials {url, title?, options?}`). 무신사 체험단 주소면 번호로,
  그 밖의 주소는 `source=manual`(정리한 주소, 200자 넘으면 해시)로 저장했고 같은 주소는 409.
- 들어 있던 커밋: `8c00ef7`(처음 추가), `fc5e20f`(무신사 주소 번호 규칙 공유).
- 관련 파일: `backend/app/trials/routes.py`의 `create_trial`·`_normalize`·`normalize_url`·`manual_key`·`identify`·`_default_title`,
  `schemas.py`의 `TrialCreate`, `frontend/components/TrialTools.tsx`의 `AddForm`, `api.ts`의 `createTrial`.
- 지금 상태: `POST /api/trials`는 405. 예전에 링크로 넣은 `manual` 행은 DB에 남아 목록에 보일 수 있지만 실제 신청은 무신사 주소만 된다.
- 되살리기: `git show trials-before-ai-pick:backend/app/trials/routes.py`에서 위 함수를, `...:frontend/components/TrialTools.tsx`에서
  `AddForm`을 옮긴다. 화면은 도구 줄에 "+ 링크로 추가" 버튼과 빈 목록 안내에 같은 버튼을 붙인다. 새 DB 칸은 필요 없다.

### 3. 규칙 설정과 추천/확인 필요/제외 자동 분류

- 하던 일: 규칙(사이즈 상의·하의·신발, 색상 우선순위, 관심/제외 키워드, 관심/제외 브랜드, 제외 종류)으로 체험단마다
  종류를 추정하고(제목 키워드), 고를 옵션 문구를 만들고, 추천·확인 필요·제외로 나눴다. 결과는 DB에 저장하지 않고 목록을 읽을 때 계산했다
  (`TrialOut`의 `category`, `planned_option`, `verdict`, `verdict_reason`). 실제 신청의 옵션도 이 계산으로 정했다.
- 설계 문서: `docs/tasks/trials-2.md`. 들어 있던 커밋: `fc5e20f`(규칙·분류·Alembic 0014), `26928b9`(기본 옵션 칸 제거).
- 전용 파일: `backend/app/trials/rules.py`, `backend/tests/test_trials_rules.py`.
- 함께 고칠 곳: `schemas.py`의 `TrialRules`·`TrialSizeRules`·`_clean_list`·`CATEGORY_VALUES`·`VERDICT_VALUES`와 `TrialOut` 계산 칸,
  `TrialSettingsIn/Out.rules`, `routes.py`의 `_out`·`_outs`(rules.annotate)와 `put_settings`의 rules 저장,
  `executions.py`의 옵션 계산(`rules.make_plan`·`rules.judge` — 지금은 `option_of(trial)`로 저장된 옵션만 씀),
  `TrialTools.tsx`의 규칙 입력 칸, `TrialCard.tsx`의 분류별 모양(추천 옵션 크게·확인 필요 이유·"그래도 신청 대상에 넣기"),
  `page.tsx`의 추천/확인 필요/제외 탭, `api.ts`의 `TrialRules`·`normalizeTrialRules`·`TrialCategory`·`TRIAL_CATEGORY_LABEL`·`TrialVerdict`.
- DB: `trial_settings.rules`(JSON, 기본 `{}`)를 Alembic 0020에서 지웠다. 되살리려면 새 리비전에서
  `op.add_column("trial_settings", sa.Column("rules", sa.JSON(), nullable=False, server_default="{}"))`(SQLite는 batch).
  0020을 되돌리면(`alembic downgrade 0019`) 빈 규칙으로 칸만 생기고 예전 규칙 값은 돌아오지 않는다.
- 되살리기:
  ```
  git checkout trials-before-ai-pick -- backend/app/trials/rules.py backend/tests/test_trials_rules.py
  git show trials-before-ai-pick:backend/app/trials/schemas.py   # TrialRules 등 옮겨 붙임
  ```
  AI 후보와 함께 쓰려면, 규칙 옵션은 후보의 `options`가 비었을 때만 채우는 보조로 두는 편이 맞다(지금 신청은 저장된 옵션만 씀).

### 4. 차례로 신청(직접 신청) 패널

- 하던 일: 체크한 상품을 하나씩 새 탭으로 열고, 사용자가 무신사에서 직접 신청한 뒤 "신청함/건너뜀/실패"를 눌러
  `POST /api/trials/{id}/result`로 기록했다. 진행은 브라우저 저장소에 보관해 새로 고침해도 이어 했다. Aside가 막힐 때의 예비 수단이었다.
- 들어 있던 커밋: `fc5e20f`.
- 전용 파일: `frontend/components/TrialSequencePanel.tsx`, `frontend/lib/trialSequence.ts`(진행 저장, `effectiveVerdict`, `optionToPick`,
  `openProductTab`, 탭 저장 키 `TRIALS_TAB_KEY` — 탭 키는 지금 `page.tsx` 안에 있음).
- 남긴 것: `POST /api/trials/{id}/result`는 카드의 **신청됨/실패** 버튼(에이전트 결과 미확인 `applying` 상품 기록)에서 쓰므로 그대로 있다.
- 지운 것: `POST /api/trials/bulk`(여러 개 상태 한꺼번에 바꾸기, 독 메뉴 "고른 것 관심 없음으로"에서 썼음. `schemas.py`의 `BulkIn`·`BulkOut`·
  `BULK_STATUSES`, `api.ts`의 `bulkTrials`).
- 되살리기:
  ```
  git checkout trials-before-ai-pick -- frontend/components/TrialSequencePanel.tsx frontend/lib/trialSequence.ts
  git show trials-before-ai-pick:frontend/app/trials/page.tsx    # startSequence, 독의 "선택한 N개 직접 신청" 버튼 부분
  ```
  `trialSequence.ts`의 `effectiveVerdict`·`optionToPick`은 규칙 분류(3번)를 전제로 하므로, 규칙 없이 쓰려면 `trial.options`만 보게 고친다.
  화면은 `page.tsx` 아래쪽 독에 "직접 신청" 버튼을 다시 붙인다. 새 DB 칸은 필요 없다.

## 남긴 것 (지우지 않음)

- **후보 목록 비우기**(`POST /api/trials/clear`, 커밋 `79e3efc`에서 "가져온 목록 비우기"로 추가): 범위를 신청 전 후보(new, planned)로 줄였다.
  관심 없음(skipped)은 다음 고르기에서 빼는 기록이라 남긴다(예전에는 skipped도 지웠음).
- 에이전트가 신청(Aside) + 배송 요청사항 + 필수 동의 대행 + 무작위 대기 + 중단, 신청 기록·선정·미선정·받음·글 씀 상태 관리.

## 2026-11-16 앞선 정리(`26928b9`)에서 지운 것

### 5. Codex 실행(Orca 워커 + computer-use + 화면 좌표 진단)

- 하던 일: 신청 작업을 전용 Orca 워커의 Codex가 computer-use로 화면을 눌러 처리했다. 창 좌표·배율을 검증하는 `scripts/trial_display.py`,
  연결기 하위 명령(display/guard/preflight-ok/next 등)과 `--runner`, `TRIAL_AGENT_RUNNER`·`TRIAL_AGENT_TERMINAL` 설정이 있었다.
- 지운 이유: 실제 신청을 Aside CLI로 바꾸면서(사용자 결정 2026-11-16, `37b725f`) Orca·Codex 없이 연결기 단독으로 동작하게 했다.
- 들어 있던 커밋: `e07dc5e`(Orca 워커 연결, Alembic 0015~0017), `144b831`(FREE 옵션·클릭 경로), `04453f3`(창 좌표 검증·시작 전 실패),
  `06fa35e`(실행 환경 검증·워커 시작 오류 표시).
- 관련 파일: `scripts/trial_agent.py`(그때 버전), `scripts/trial_display.py`, `backend/tests/test_trial_display.py`,
  `backend/tests/test_trial_agent_bridge.py`(그때 버전).
- DB: 남아 있음(`trial_executions`, `trial_agent_connection`, 0015~0018). 지금 Aside 연결기가 같은 큐를 쓴다.
- 되살리기: `git show 37b725f:scripts/trial_agent.py`, `git checkout 37b725f -- scripts/trial_display.py backend/tests/test_trial_display.py`.
  지금 연결기와 같은 이름이라 통째로 덮어쓰지 말고 다른 이름으로 꺼내 비교한다. 실제 Codex(`codex exec`)는 회사 계정 사용량이 차감된다.

### 6. 옛 Aside 지시문 복사·결과 붙여넣기

- 하던 일: 앱이 고른 상품의 일괄 신청 지시문을 만들어 주면 사용자가 Aside에 붙여 넣고, Aside 답을 앱에 붙여 넣어 결과를 기록했다
  (`POST /api/trials/apply`, `POST /api/trials/results`, `backend/app/trials/aside.py`, `frontend/components/TrialApplyPanel.tsx`).
- 지운 이유: 연결기가 `aside exec`를 직접 실행하게 되어 복사·붙여넣기 단계가 필요 없어졌다. 화면 패널은 `79e3efc`에서, 코드는 `26928b9`에서 지웠다.
- 들어 있던 커밋: `8c00ef7`.
- 되살리기: `git show 37b725f:backend/app/trials/aside.py`, `git show 79e3efc^:frontend/components/TrialApplyPanel.tsx`,
  `git show 37b725f:backend/app/trials/routes.py`(apply/results 경로). 새 DB 칸은 필요 없다.

### 7. 자동 갱신 어댑터

- 하던 일: 설정한 주기로 출처 어댑터(`backend/app/trials/sources.py`)를 돌려 목록을 갱신하는 틀(워커에서 호출, `POST /api/trials/refresh`).
  실제 사이트를 서버가 읽지 않기로 해서 동작하는 어댑터는 없었다.
- 지운 이유: 서버가 무신사를 직접 읽지 않는다는 원칙과 맞지 않고 쓰이지 않았다. 지금은 AI 고르기가 그 역할을 한다.
- 들어 있던 커밋: `8c00ef7`. DB: `trial_settings.auto_refresh`, `refresh_minutes`, `last_refreshed_at`, `last_refresh_error`(Alembic 0019에서 삭제).
- 되살리기: `git show 37b725f:backend/app/trials/sources.py`, `git show 37b725f:backend/app/worker.py`(체험단 갱신 호출 부분),
  새 리비전에서 위 칸을 다시 추가(0019의 downgrade 참고).

### 8. 기본 옵션

- 하던 일: 상품마다 옵션을 안 적었을 때 쓰는 기본 옵션 문구(`trial_settings.default_options`). 규칙(3번)이 생기며 대체됐다.
- 들어 있던 커밋: `8c00ef7`. 지운 커밋: `26928b9`(Alembic 0019).
- 되살리기: 새 리비전에서 `default_options` Text 칸 추가, `executions.option_of`에서 후보 옵션이 비면 이 값을 쓰게 한다.
