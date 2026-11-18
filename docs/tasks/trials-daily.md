# 작업: 매일 체험단 소식 (2026-11-17)

## 사용자 요청
매일 신청을 하지 않는 날도 있으니, **매일** 우리 앱 기준으로 (1) 무신사에 새로 올라온 체험단이 몇 개인지, (2) AI가 그중 몇 개를 후보로 골랐는지 알려 달라.

## 결정
- **하루 한 번 자동 고르기**(신청은 하지 않음)를 돌려 그날 소식을 만든다. 기본 켜짐(계정별 설정 `auto_pick`). 고르기 결과는 지금처럼 AI 후보 탭에 쌓인다.
- 취향 문구: 설정 `auto_pick_prompt`, 비어 있으면 최근 취향 문구(`recent_prompts[0]`). 둘 다 없으면 자동 고르기를 만들지 않고 화면에 "취향 문구를 한 번 적고 고르기를 돌리면 매일 소식이 시작돼요" 안내.
- 최대 후보 수 150(지금 기본값), 제외 조건·옵션 기준·이미 신청/관심 없음 제외는 수동 고르기와 같다.
- "새로 올라온 수"는 Aside가 목록에서 본 체험단 번호를 계정별로 기록(`trial_seen`)해서, **그날(한국 날짜) 처음 본 번호 수**로 센다. 수동 고르기도 기록한다(어느 쪽이 먼저 보든 한 번만 셈).
- 기록을 처음 시작한 날은 목록 전체가 "처음 본 것"이라 새로 올라온 수로 보지 않고 "기준으로 삼은 날, 열려 있던 체험단 N개"로 보여 준다.

## DB (메인이 넣음, Alembic 0024, 이미 main에 있음)
- `trial_settings.auto_pick` Boolean 기본 true, `trial_settings.auto_pick_prompt` Text 기본 "".
- `trial_picks.trigger` String(10) `manual`|`daily`, 기본 `manual`.
- `trial_seen`(id, owner_id, source, source_key, first_seen_at, last_seen_at), 유일 (owner_id, source, source_key). `models.TrialSeen`, 첫 관리자 데이터 옮기기(`OWNED_MODELS`)에 포함됨.

## 체험단 담당이 할 일
### 백엔드
1. 설정 GET/PUT에 `auto_pick`, `auto_pick_prompt`(최대 길이는 취향 문구와 같게).
2. **하루 한 번 자동 고르기 만들기**(`ensure_daily_pick`, 결과 확인의 `ensure_daily`처럼 연결기 claim 시점): 계정마다 `auto_pick` 켜짐 + Aside 프로필 있음 + 취향 문구 있음 + 진행 중 고르기 없음 + **오늘(한국 날짜) daily 고르기를 아직 안 만들었고 지금이 09:00 KST 이후**(상수 `DAILY_PICK_HOUR = 9`)면 `trigger="daily"`, max_count 150으로 만든다. 연결기 작업 순서: 신청 → 고르기(수동 먼저, 그다음 daily) → 결과 확인. 실패한 daily는 그날 다시 만들지 않는다.
3. 고르기 결과에 `scanned_ids`(Aside가 목록에서 본 체험단 번호 목록, 숫자 문자열, 최대 1000개) 받기 → `trial_seen` upsert(처음 보면 first_seen_at=지금, 이미 있으면 last_seen_at만). 고르기 result에 `new`(이번에 처음 본 수)·`seen_total` 저장. 메시지에 "새로 본 체험단 N개"를 더한다.
4. **소식 API** `GET /api/trials/daily?days=7` → `{auto_pick, prompt_source: "setting"|"recent"|"none", next_daily_at, today: {...}, days: [{date: "2026-11-17", new: int, picked: int, scanned: int|null, baseline: bool, pick_ids: [..], status: "done"|"running"|"queued"|"failed"|"none", message}]}`.
   - new = 그 날짜(KST)에 first_seen_at인 trial_seen 수. baseline = 그 계정의 trial_seen 첫 기록 날짜와 같은 날.
   - picked = 그 날짜에 만든 고르기(수동·자동 모두)로 앱에 추가된 후보 수(`trials.pick_id`가 그날 고르기, 상태 무관).
   - scanned = 그날 고르기들의 scanned 최대값.
5. 테스트: daily 생성 조건(시간, 하루 한 번, 프로필·문구 없음, 끔), claim 순서, scanned_ids → new 계산(두 번째 고르기에서 이미 본 번호는 안 셈), baseline, 소식 API 집계, 계정 분리.

### 연결기(`scripts/trial_agent.py`)
- 고르기 지시문: 목록을 훑으며 본 **모든** 체험단 번호를 `scanned_ids`로 돌려 달라(후보로 고르지 않은 것도). `scanned`는 그 개수와 같게. 결과 전송에 `scanned_ids` 포함(숫자만, 최대 1000개).

### 화면(`/trials`)
- 맨 위(고르기 카드 위)에 **"매일 체험단 소식"** 카드: 오늘 "새로 올라온 N개 · AI가 고른 M개"와 [후보 보기](AI 후보 탭), 진행 중이면 "오늘 소식을 모으는 중"(Aside 고르기 진행), 아직이면 "다음 자동 확인 HH:MM 이후(PC·연결기·Aside 무신사 로그인이 켜져 있을 때)".
- 최근 7일 작은 표(날짜 · 새로 · AI 고름). baseline 날은 "기준(열려 있던 N개)".
- 신청 설정에 "매일 자동 고르기" 켜기와 "자동 고르기 취향 문구(비우면 최근 문구)".
- 휴대폰 폭에서 한 줄 요약이 먼저 보이게.

## 제약
- 신청은 하지 않는다(후보만). 서버는 무신사를 읽지 않는다. 계정마다 그 계정 Aside 프로필로만.
- Aside 사용량: 자동 고르기는 계정당 하루 최대 약 23분.
- 실제 Aside는 부르지 않는다(가짜 aside 테스트).

## 구현 결과 (2026-11-17, 체험단 담당)
- 코드: `backend/app/trials/daily.py`(자동 고르기 만들기 `ensure_daily_pick`, 본 번호 기록 `record_seen`, 소식 집계 `news`),
  `picks.py`(claim 때 `ensure_daily_pick`, 수동 → daily 순서, 결과의 `scanned_ids`), `routes.py`(`GET /api/trials/daily`, 설정 두 칸),
  연결기 `scripts/trial_agent.py`(지시문·결과 전송), 화면 `frontend/components/TrialDailyPanel.tsx`·`TrialTools.tsx`(설정).
- 설정: `GET/PUT /api/trials/settings`에 `auto_pick`(bool), `auto_pick_prompt`(앞뒤 공백 지움, 최대 2000자).
- 고르기 결과(연결기 → 서버): `scanned_ids`(숫자 문자열·정수 목록, 최대 1000개, 넘으면 422). 숫자가 아닌 값은 버린다.
  고른 후보 번호도 본 것으로 함께 기록한다. 번호가 하나도 없으면(예전 연결기) 기록하지 않고 `new`도 없다.
  `scanned`를 안 보내면 받은 번호 수를 `scanned`로 쓴다.
- 고르기 `result`에 `new`(이번에 처음 본 수)·`seen_total`(이번에 본 수), 계정의 첫 기록이면 `baseline: true`.
  메시지 끝에 "새로 본 체험단 N개"(첫 기록이면 "처음 기록: 열려 있던 체험단 N개"). 고르기 응답에 `trigger`(manual|daily).
- `GET /api/trials/daily?days=7`(1~31): `{auto_pick, prompt_source, has_aside_profile, daily_pick_hour, next_daily_at,
  no_prompt_message, today, days}`. `today`는 `days[0]`과 같다. 날마다 `{date, new, picked, scanned, baseline, pick_ids,
  status, message}`. status는 그날 고르기 중 running > queued > done > failed 순, 없거나 중단만 있으면 none.
  message는 그날 마지막 고르기의 메시지. `next_daily_at`은 오늘 daily를 안 만들었으면 오늘 09:00 KST(지났어도 그 값,
  PC가 켜지는 대로 만든다), 만들었으면 내일 09:00 KST. 자동 고르기 끔·프로필 없음·문구 없음이면 null.
- 자동 고르기 메시지 "하루 한 번 자동 고르기를 기다리는 중이에요". 진행 중인 고르기가 있으면 그 계정은 다음 claim 때 다시 본다.
- 2026-11-17 추가: 날마다 `recorded`(bool). 그날 고르기 중 본 번호를 받은 것(result `seen_recorded: true` 또는 `new` 있음)이 있거나 그날 처음 본 번호가 있으면 true. false면 화면은 new를 0이 아니라 "기록 전(다음 고르기부터 셈)"으로 보인다(연결기가 scanned_ids를 보내기 전 코드로 돈 고르기). 고르기 result에 `seen_recorded: true`를 남긴다.

## 신규 중 고른 수 (2026-11-18)

- 고르기 결과 `result.added_new`: 이번에 추가한 후보(이 고르기가 만든 체험단) 중 이번 고르기에서 처음 본 것(`trial_seen`에 새로 들어간 번호, `new`와 같은 기준). 본 번호(scanned_ids)를 보낸 고르기만 센다.
- 완료 문구: `신규 N건 중 M건 골랐어요 · 전체 X건 중 Y건`. 첫 기록(baseline)은 모두 처음 본 것이라 `처음 기록(열려 있던 체험단 N건) · 전체 X건 중 Y건 골랐어요`. 예전 고르기(added_new 없음)는 예전 문구.
- 화면: AI가 고르기 카드의 지난 고르기 줄(`pickSummaryLine`), 매일 소식 오늘 줄(`days[].picked_new` = 그날 고르기들의 added_new 합, 셀 수 없으면 null). 홈 요약은 '오늘 새로'(new)만 보여 바꿀 것 없음.
- 매일 소식의 `picked`는 지금 앱에 남은 그날 후보 수(지우면 줄어듦)이고 `picked_new`는 고를 때 센 값이라, 후보 목록을 비운 날은 둘이 어긋날 수 있다.

## 자동 고르기 실패 뒤 한 번 더 (2026-11-18 사용자 결정)

- 자동(daily) 고르기가 로그인 풀림이 아닌 이유(시간 초과·Aside 실행 실패·PC 실행기 오류·연결기가 결과를 안 보냄)로 실패하면 **그날 한 번만, 실패 1시간 뒤** 다시 만든다(`daily.retry_at`, 실패 시각은 고르기의 `updated_at`). 다시 한 것도 실패하면 그날은 끝. 실패 뒤 성공(done)한 고르기가 하나라도 있으면(수동 포함) 다시 하지 않고, '다음 자동' 문구에서도 다시 하기 예정이 사라진다(2026-11-18 pick-7 실패 → 수동 성공 뒤 pick-10이 또 돈 일).
- 다시 하지 않는 실패: 메시지에 '로그인'·'본인 인증'·'Aside 프로필'이 있는 것, 사용자가 중단한 것. 수동 고르기는 다시 하지 않는다.
- 소식 API의 `next_daily_retry`가 true면 화면은 "앞선 자동 고르기가 실패해 … 이후 한 번 더 골라요".
- 시간 제한은 후보 100개당 40분(자동 150개 = 60분). 서버 정리 시간은 최대 60분 + 10분(`picks.STALE_SECONDS`).

## 홈 '오늘 새로' (2026-11-18)

- 값: 오늘(한국 날짜) `trial_seen`에 처음 기록된 체험단 번호 수(고르기가 목록에서 본 번호 기준).
- 숫자가 아닐 때는 값 없이(–) 숫자 아래 작게 이유(`HomeStat.note`, `routes.new_today_stat`): 첫 기록인 날 `처음 기록`(열려 있던 것을 처음 다 기록한 날이라 '새로 올라온 수'가 아님), 오늘 고르기 전 `아직 안 훑음`, 도는 중 `훑는 중`, 본 번호를 안 보낸 예전 연결기 `기록 전`. 이름은 늘 '오늘 새로'.
- 체험단 화면 매일 소식의 오늘 줄도 같은 말(`오늘 새로: 처음 기록(…)`, `오늘 새로: 아직 안 훑음`, `오늘 새로: 훑는 중`, `오늘 새로: 기록 전`). 표의 첫 기록 날은 `처음 기록(열려 있던 N개)`.
