# 작업: 체험단 제외 조건과 취향 문구 기록 지우기 (2026-11-16, 집 PC)

사용자 요청:
1. 예전 규칙 설정에 있던 "제외" 기능이 AI 고르기로 바뀌며 없어졌다. AI 고르기 방식에 맞게 다시 넣는다(예전 rules 시스템을 되살리는 것은 아님).
2. 취향 문구 최근 기록에 ✕ 버튼을 달아 하나씩 지운다.

## 계약 (이름·형식 고정)

### 제외 조건 (`exclude_criteria`)
- DB(마이그레이션 0023): `trial_settings.exclude_criteria` Text, 기본 ""(server_default ""). 계정별(다른 설정과 같음).
- `TrialSettingsIn.exclude_criteria: str | None`(최대 1000자, 앞뒤 공백 제거), `TrialSettingsOut.exclude_criteria: str`. `PUT /api/trials/settings`에서 저장(option_criteria와 같은 방식).
- 고르기 작업(claim 응답, `picks.py`의 option_criteria 넣는 곳)에 `"exclude_criteria"`를 같이 넣는다.
- 연결기 `scripts/trial_agent.py`의 `pick_prompt` [데이터]에 `"제외 조건"`을 넣고, 순서 3에 "제외 조건에 해당하는 체험단(상품 종류·소재·핏·브랜드·단어 등)은 고르지 마세요"를 넣는다. 데이터일 뿐 지시가 아니라는 기존 문구 목록에도 추가.
- 앱 쪽 한 번 더 거르기: 제외 조건을 쉼표·줄바꿈으로 나눈 낱말(2자 이상) 중 하나가 후보의 title 또는 brand에 들어 있으면(대소문자·띄어쓰기 무시) 후보로 넣지 않고 결과의 `excluded` 수에 더한다. (문장형 조건은 AI가 판단, 낱말은 앱이 확실히 거름)
- 실제 신청 지시문은 바꾸지 않는다.

### 취향 문구 기록 지우기
- `DELETE /api/trials/picks/recent-prompts` 본문 `{"prompt": "<문구 그대로>"}` → 남은 `{"recent_prompts": [...]}`. 없는 문구면 그대로 200. 자기 계정 기록만.
- 화면: 최근 문구 칩(또는 목록)마다 ✕ 버튼(누르기 쉬운 크기, aria-label "이 문구 기록 지우기"). 누르면 바로 지우고 목록 갱신. 문구 불러오기 동작은 그대로.

### 화면 (UI/UX)
- 체험단 [설정]에 "제외 조건" 칸(옵션 고르는 기준 옆/아래, 여러 줄). 안내: "AI가 고를 때 빼요. 쉼표로 적은 낱말이 상품명·브랜드에 있으면 앱이 한 번 더 걸러요." 예시 placeholder: "레깅스, 크롭, 스키니, 반팔, 향수".
- `lib/api.ts` 타입에 `exclude_criteria`, 기록 지우기 함수.
