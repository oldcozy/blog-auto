# 작업: 체험단 탭 (2026-11-16)

> 2026-11-16 정리: 자동 갱신·Aside 지시문 복사·Codex 실행 제거, 현재는 [trials-agent.md](trials-agent.md).
> 2026-11-16 AI 고르기로 변경: 북마크 가져오기·링크로 추가·규칙 분류·차례로 신청도 지웠다. 되살리는 방법은 [trials-removed.md](trials-removed.md).

사용자 요청 요약:
- 우리 앱에 "체험단" 탭을 만든다. 체험단 상품이 주기적으로 자동 갱신되어 올라오고, 고른 상품을 **버튼 하나로 일괄 신청**하고 싶다.
- 대상: 카카오톡 선물하기 체험단(이후 무신사 등 추가 가능). 선착순이 아니라 **기간 안에 신청 → 선정** 방식. 결제 없음.
- 신청 화면은 제품 클릭 → 사이즈·항목 같은 **선택 항목만** 고르고 → 신청 버튼. 입력 칸(신청 사유 등)은 없다.

## 결정과 제약 (바꾸지 않는다)

- **우리 서버는 무신사·카카오 로그인 세션을 쓰지 않는다.** 서버가 하는 일은 공개 페이지(로그인 없이 열리는 것) 읽기뿐이다. 네이버 계정 보호조치(인계 기록 2) 이후의 원칙이다. 탐지 회피는 하지 않는다.
- **실제 신청 클릭은 Aside(사용자가 직접 로그인한 AI 브라우저, 사용자 책임)** 가 한다. 우리 앱은 "무엇을, 어떤 옵션으로" 신청할지 정리해 Aside 지시문을 만들고, 결과를 기록한다. Aside는 아직 설치 전이라 이번 작업은 **지시문 복사 방식**까지만 한다(`aside exec` 연결은 설치 후 별도 작업).
- 지시문에는 항상 "신청 버튼까지만. 결제·구매·선물하기·주소/개인정보 변경·쿠폰 등 다른 버튼은 누르지 말 것, 애매하면 멈추고 보고"를 넣는다.
- **자동 갱신 출처(카카오 선물하기 체험단 목록 주소)는 아직 모른다.** 사용자에게 받는 중. 그래서 출처는 교체 가능한 어댑터로 만들고, 이번에는 "링크로 직접 등록"과 빈 어댑터 틀까지만 만든다. 주소를 받으면 어댑터만 채운다.

## 계약 (이름·형식 고정)

### DB (Alembic 0013)
`trials` 테이블:
| 컬럼 | 형식 | 설명 |
|---|---|---|
| id | int PK | |
| source | String(30) | `manual`(링크로 직접 등록) 또는 어댑터 이름(예: `kakao_gift`) |
| source_key | String(200) | 출처 안에서의 고유값(상품/캠페인 id, manual은 정규화한 URL). `(source, source_key)` 유일 |
| url | String(1000) | 신청 페이지 주소 |
| title | String(300) | 상품/체험단 이름 |
| brand | String(200) | 기본 "" |
| image_url | String(1000) | 기본 "" (외부 이미지 주소. 서버가 받아 저장하지 않는다) |
| option_hint | Text | 출처에서 읽은 선택 항목 설명(예: "사이즈: S/M/L, 색상: 블랙/화이트"), 모르면 "" |
| apply_start / apply_end | DateTime(tz) nullable | 신청 기간. 모르면 null |
| announce_at | DateTime(tz) nullable | 발표일 |
| status | String(20) | `new`(새로 올라옴) → `planned`(신청 예정) → `applying`(신청 중: 지시문을 만들어 Aside로 넘김) → `applied`(신청함) / `failed`(신청 실패) → `selected`(선정) / `not_selected`(미선정) → `received`(받음) → `posted`(글 씀). 그 밖에 `skipped`(관심 없음). 기본 `new` |
| options | Text | 사용자가 고른 옵션과 우선순위(자유 형식 한두 줄, 예: "사이즈 M, 없으면 L / 색상 블랙"). 비면 기본 옵션을 쓴다 |
| note | Text | 메모 |
| last_error | Text | 신청 실패 이유 등 |
| applied_at | DateTime(tz) nullable | |
| post_id | int FK posts.id nullable, ON DELETE SET NULL | 이 체험단으로 쓴 블로그 글(다음 작업) |
| created_at / updated_at | DateTime(tz) | |

`trial_settings` 테이블(행 1개): `default_options` Text 기본 "", `auto_refresh` Boolean 기본 false, `refresh_minutes` Integer 기본 60(최소 30), `last_refreshed_at` DateTime nullable, `last_refresh_error` Text 기본 "".

### API (`/api/trials`, 로그인 잠금 그대로 적용)
- `GET /api/trials?status=new,planned` → `TrialOut[]` (status 생략 시 `skipped` 제외 전부). 정렬: 마감 빠른 순(null은 뒤), 같으면 id 역순.
- `POST /api/trials` `{url, title?, options?}` → 201 `TrialOut`. source=`manual`. URL은 http(s)만, 길이 제한. 같은 URL이 있으면 409. 등록할 때 공개 페이지를 읽어 제목·이미지를 채우는 것은 **하지 않는다**(출처 정해지면 어댑터가 함). title이 비면 URL의 호스트+경로 일부.
- `PATCH /api/trials/{id}` `{title?, options?, note?, status?}` → `TrialOut`. status는 위 값 중 하나만.
- `DELETE /api/trials/{id}` → 204.
- `POST /api/trials/apply` `{ids: int[] (1~20개)}` → `{instruction: str, trials: TrialOut[]}`. 고른 체험단을 `applying`으로 바꾸고 Aside 지시문을 만든다. `new/planned/failed/applying` 상태만 가능(그 밖이면 422). 옵션이 빈 체험단은 `default_options`를 쓴다.
- `POST /api/trials/results` `{text: str}` → `{updated: TrialOut[], unmatched: str[]}`. Aside가 돌려준 결과 보고(아래 형식)를 붙여넣으면 상태를 바꾼다. 형식에 맞지 않는 줄은 `unmatched`.
- `POST /api/trials/{id}/result` `{ok: bool, error?: str}` → `TrialOut`. 결과를 손으로 표시(applied 또는 failed + last_error). ok면 applied_at 기록.
- `GET /api/trials/settings` / `PUT /api/trials/settings` `{default_options?, auto_refresh?, refresh_minutes?}`.
- `POST /api/trials/refresh` → `{added: int, error: str}`. 어댑터를 지금 한 번 돌린다(어댑터가 없거나 설정 안 됐으면 `added=0, error="자동 갱신 출처가 아직 설정되지 않았어요"`).

`TrialOut`: 위 컬럼 전부(+ `days_left: int | null`, 마감까지 남은 날, 오늘 마감이면 0, 지났으면 음수).

### Aside 지시문 (`backend/app/trials/aside.py`의 `build_instruction(trials, default_options) -> str`)
한국어. 형식 예:
```
아래 체험단을 차례로 신청해 줘. 각 페이지는 이미 로그인된 상태야.
규칙:
- 각 상품 페이지를 열고, 적힌 옵션을 고른 뒤 "신청" 버튼까지만 눌러.
- 결제, 구매, 선물하기, 장바구니, 주소·연락처 등 개인정보 변경, 쿠폰, 구독, 알림 동의 같은 다른 버튼은 절대 누르지 마.
- 원하는 옵션이 없으면 우선순위의 다음 옵션을 고르고, 다 없으면 신청하지 말고 넘어가.
- 이미 신청한 상품이면 다시 신청하지 말고 "이미 신청"으로 보고해.
- 로그인 화면, 본인 인증, 보안 문자(캡차)가 나오면 그 상품은 멈추고 보고해.
- 끝나면 아래 형식으로 한 줄씩 보고해.

1. [#12] 상품 이름
   주소: https://...
   옵션: 사이즈 M, 없으면 L / 색상 블랙
2. ...

보고 형식(한 줄에 하나):
#12 신청완료 (고른 옵션: M / 블랙)
#13 실패: 원하는 옵션 품절
#14 이미신청
```
- 결과 해석(`parse_results(text) -> list[(id, ok, detail)]`): `#<id>` 다음 `신청완료|완료|성공` → applied, `이미신청|이미 신청` → applied(detail에 남김), `실패|못함|멈춤` → failed(+이유). 줄 앞뒤 공백·번호·기호는 무시.

### 자동 갱신 어댑터 (`backend/app/trials/sources.py`)
- `class TrialSource(Protocol): name: str; def fetch(self) -> list[FoundTrial]` (FoundTrial: source_key, url, title, brand, image_url, option_hint, apply_start, apply_end, announce_at).
- 등록된 어댑터 목록 `SOURCES: dict[str, TrialSource]`. 지금은 비어 있다(카카오 선물하기 주소를 받으면 `kakao_gift` 추가). 공개 페이지만 일반 HTTP로 읽는다(참고 블로그와 같은 방식, 타임아웃, 크기 제한, 호스트 허용 목록).
- `refresh_all(session) -> (added, error)`: 어댑터 결과를 `(source, source_key)`로 합친다. 이미 있으면 제목·기간 같은 정보만 갱신하고 **사용자가 바꾼 status/options/note는 건드리지 않는다**. 새것은 `new`.
- 워커: `auto_refresh`가 켜져 있고 `last_refreshed_at`에서 `refresh_minutes`가 지났으면 글 처리 사이에 `refresh_all`을 돌린다. 실패하면 `last_refresh_error`에 남기고 다음 주기에 다시.

### 화면 (`/trials`, 상단 메뉴 "체험단")
- 휴대폰 우선. 상단 탭: **새로 올라옴(new) / 신청 예정(planned) / 신청함(applying·applied·failed) / 선정 이후(selected·not_selected·received·posted)**. 각 탭에 개수.
- 상품 카드: 이미지(있으면), 제목, 브랜드, 마감 D-day(오늘 마감·지남 강조), 옵션 입력(한 줄, placeholder에 기본 옵션), 체크박스. 카드 메뉴: 신청 예정으로 / 관심 없음 / 삭제 / 원래 페이지 열기.
- 아래 고정 막대: "선택한 N개 일괄 신청" → `POST /apply` → **지시문 보기 화면**(복사 버튼, "Aside에 붙여넣고 실행하세요" 안내, 위험 안내 한 줄) → "결과 붙여넣기" 칸(`POST /results`) 또는 카드별 "신청됨/실패" 표시.
- "링크로 추가"(주소 붙여넣기 + 제목 선택 입력), "지금 새로 고침"(마지막 갱신 시각, 오류 문구), 설정(기본 옵션, 자동 갱신 켜기/주기).
- 신청함 탭의 카드에서 선정/미선정/받음 표시. (선정 후 블로그 글 만들기 버튼은 다음 작업, 이번엔 자리만.)

## 담당
- 백엔드(`backend` 에이전트): DB·마이그레이션, API, `backend/app/trials/` 패키지(aside.py, sources.py), 워커 연결은 한 줄 훅만(워커 파일은 AI 글 품질 담당이지만 이번엔 백엔드가 `worker.py`에 갱신 훅 호출 한 곳만 추가해도 된다), 테스트 `backend/tests/test_trials.py`.
- UI(`ui-ux` 에이전트): `/trials` 화면, 상단 메뉴, `lib/api.ts` 타입·함수. 새 페이지라 Docker 개발 환경에서는 `docker compose restart frontend`가 필요하다(조정 담당이 함).

## 끝났다는 근거
- 백엔드: 테스트(등록·중복 409·상태 변경·apply 지시문 내용(금지 버튼 문구 포함)·결과 붙여넣기 해석·어댑터 합치기 시 사용자 값 보존·refresh 미설정 메시지), 전체 pytest 통과.
- UI: `tsc` 통과, 휴대폰 폭에서 화면 흐름(등록 → 체크 → 일괄 신청 → 지시문 복사 → 결과 붙여넣기)이 막힘 없이 이어짐.
