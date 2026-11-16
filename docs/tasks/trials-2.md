# 작업: 체험단 2차 — 목록 가져오기, 규칙 분류·옵션, 차례로 신청 (2026-11-16)

> 2026-11-16 정리: 자동 갱신·Aside 지시문 복사·Codex 실행 제거, 현재는 [trials-agent.md](trials-agent.md).
> 2026-11-16 AI 고르기로 변경: 북마크 가져오기·링크로 추가·규칙 분류·차례로 신청도 지웠다. 되살리는 방법은 [trials-removed.md](trials-removed.md).

> 후속 사용자 결정: Aside 없이 현재 Orca 에이전트가 기존 Chrome에서 실제 신청하는 연결을 추가했다.
> 아래의 "앱에서 에이전트 호출 안 함"은 2차 당시 범위이며, 새 흐름·운영 조건은 [trials-agent.md](trials-agent.md)를 따른다.

1차(`docs/tasks/trials.md`, 브랜치 `trials`)를 바탕으로 한다. 사용자와 정한 구성:

| 단계 | 자동? | 내용 |
|---|---|---|
| ① 목록 가져오기 | 반자동 | 사용자가 무신사 체험단 목록 화면에서 북마크릿 "앱으로 보내기"를 누르면 보이는 체험단(링크·이름·브랜드·이미지)이 우리 앱으로 들어온다. 서버가 무신사를 주기적으로 읽지 않는다(robots.txt가 금지). |
| ② 분류 | 자동 | 사용자 규칙으로 추천 / 확인 필요 / 제외 |
| ③ 옵션 정하기 | 자동 | 규칙(사이즈·색상 우선순위)으로 상품마다 고를 옵션 문구를 정한다. 모르면 확인 필요 |
| ④ 신청 | 사람 | "차례로 신청": 상품 페이지를 하나씩 열고 정해 둔 옵션을 보여 준다. 사용자가 무신사에서 직접 고르고 신청 → 앱에서 "신청함" → 다음 상품 |
| ⑤ 기록·선정·후기 | 자동 | 1차 그대로 |

## 지킬 것
- 무신사·카카오 로그인 세션을 서버가 쓰지 않는다. 서버가 무신사 페이지·API를 직접 읽지 않는다(자동 갱신 어댑터에 무신사를 넣지 않는다). 탐지 회피 없음.
- 앱이 Aside를 호출·실행하는 연결은 만들지 않는다. 1차의 "Aside용 지시문 복사"는 남기되 보조 기능으로 이름을 바꾼다("Aside용 지시문 복사").
- 카카오 선물하기 체험단은 이번 범위가 아니다(모바일 전용 제한).

## 계약

### 백엔드
1. **규칙 저장**: `trial_settings.rules` JSON 컬럼 추가(Alembic 0014, 기본 `{}`). 형식:
   ```json
   {
     "sizes": {"top": ["M", "L"], "bottom": ["30", "32"], "shoes": ["270"]},
     "colors": ["블랙", "화이트"],
     "include_keywords": [], "exclude_keywords": ["키즈"],
     "like_brands": [], "exclude_brands": [],
     "exclude_categories": ["beauty"]
   }
   ```
   `GET/PUT /api/trials/settings` 응답·입력에 `rules` 추가(검증: 목록 길이·글자 수 제한, 모르는 키는 무시). 기존 `default_options`는 남기되 규칙이 있으면 규칙이 우선.
2. **종류 추정** `classify_category(title, brand) -> "top"|"bottom"|"shoes"|"outer"|"bag"|"acc"|"beauty"|"etc"`: 제목 키워드(예: 티셔츠·니트·셔츠·맨투맨·후드·가디건 → top, 자켓·코트·패딩·점퍼 → outer(사이즈는 top 규칙), 팬츠·바지·데님·슬랙스·스커트·쇼츠 → bottom, 스니커즈·운동화·신발·부츠·로퍼·샌들·슬리퍼 → shoes, 가방·백팩·토트·크로스백 → bag, 모자·양말·지갑·벨트 등 → acc, 화장품·크림·세럼·향수·샴푸 등 → beauty). 키워드 표는 한 곳(상수)에 모으고 테스트로 고정.
3. **옵션 정하기** `plan_option(trial, rules) -> (text, needs_check: bool)`:
   - 사용자가 카드에 직접 적은 `options`가 있으면 그대로(needs_check=false).
   - top/outer/bottom/shoes면 해당 사이즈 우선순위로 "사이즈 M, 없으면 L" + 색상 규칙이 있으면 " / 색상 블랙, 없으면 화이트". 해당 사이즈 규칙이 비어 있으면 needs_check=true.
   - bag/acc/beauty/etc는 사이즈 없이 색상만(색상 규칙도 없으면 "옵션이 하나면 그대로, 여러 개면 확인 필요" 문구, needs_check=false). 단 종류를 알 수 없는 etc는 needs_check=true.
   - **1차의 "기본 옵션이 비면 페이지에 처음 선택된 옵션" 동작은 없앤다**(원치 않는 사이즈 신청 위험, Codex 검토 지적).
4. **분류** `verdict(trial, rules) -> ("recommend"|"check"|"exclude", reason)`: 제외 키워드·브랜드·종류에 걸리면 exclude(이유: "제외 키워드: 키즈" 등), 마감 지남이면 exclude("마감 지남"), include_keywords나 like_brands가 있는데 하나도 안 맞으면 check("관심 키워드에 없음"), plan_option이 needs_check면 check("옵션 확인 필요: 종류를 알 수 없음" 등), 나머지 recommend.
   `TrialOut`에 계산 필드 추가: `category`, `planned_option`, `verdict`, `verdict_reason`(DB에 저장하지 않고 읽을 때 계산).
5. **가져오기** `POST /api/trials/import` `{items: [{url, title?, brand?, image_url?}] (1~500개)}` → `{added: int, updated: int, skipped: int, errors: str[]}`.
   - 무신사 체험단 URL(`https://www.musinsa.com/preuser/events/<id>` 등, 호스트 www.musinsa.com/m.musinsa.com, 경로에서 숫자 id)이면 `source="musinsa"`, `source_key=<id>`, url은 `https://www.musinsa.com/preuser/events/<id>`로 정리. 그 외 http(s) URL은 1차의 manual 규칙.
   - 이미 있으면 제목·브랜드·이미지만 비어 있을 때 채우고(updated), 사용자 값(status/options/note)은 건드리지 않는다. 형식이 틀린 항목은 errors.
   - 1차 `POST /api/trials`(한 개 등록)도 무신사 URL이면 같은 정리 규칙을 쓴다.
6. **일괄 상태 변경** `POST /api/trials/bulk` `{ids: int[] (1~500), status}` → `{updated: TrialOut[]}`(new/planned/skipped 사이 이동만 허용, 그 외 422).
7. **지시문 수정**(`aside.py`): 옵션 줄에 `planned_option`을 쓰고, needs_check인 상품은 지시문에 넣지 않는다(apply 응답에 `skipped_ids`로 알림). 1차의 `/apply`가 상태를 `applying`으로 바꾸는 것은 그대로 두되, 화면 이름은 "지시문 보냄"으로 한다.
8. 테스트 `backend/tests/test_trials_rules.py`: 종류 추정 표, 옵션 정하기(직접 입력 우선·사이즈·색상·확인 필요), 분류 이유, 가져오기(무신사 URL 정리·중복·사용자 값 보존·errors), bulk 허용/거절, 지시문에서 확인 필요 제외. 기존 test_trials.py 중 "처음 선택된 옵션" 기대는 새 동작으로 고친다.

### 화면
1. **북마크릿 "앱으로 보내기"** (`/trials/import` 페이지):
   - 페이지 위쪽에 안내와 끌어다 놓을 북마크 링크(`javascript:` URL). 휴대폰에서는 "북마크 추가 → 주소를 이 코드로 바꾸기" 안내와 코드 복사 버튼.
   - 북마크릿 동작(무신사 페이지에서 사용자가 누를 때): 현재 문서에서 `href`에 `/preuser/events/<숫자>`가 있는 링크를 모아 id로 중복 제거, 각 링크 영역의 글자에서 브랜드·상품명을 최대한 추출(줄 단위 텍스트를 그대로 `title`에 넣고 첫 줄이 짧으면 `brand`), 안의 `img`의 src를 `image_url`. 네트워크 요청은 하지 않는다. 결과를 JSON → base64url로 만들어 `<우리 앱 주소>/trials/import#d=<데이터>`를 새 탭으로 연다. 우리 앱 주소는 북마크릿을 만들 때 `window.location.origin`으로 넣는다. 링크를 못 찾으면 "체험단 링크를 찾지 못했어요" alert 대신 우리 앱 가져오기 화면을 `#d=` 없이 열어 안내.
   - `/trials/import`가 `#d=`를 받으면: "체험단 N개를 찾았어요" 미리보기(이름 목록) → [가져오기] → `POST /api/trials/import` → 결과(추가 n, 이미 있음 m, 오류) → [체험단 목록으로]. hash는 처리 뒤 지운다.
   - 대안: 링크 여러 개를 줄바꿈으로 붙여넣는 칸(같은 import API).
2. **규칙 설정**(체험단 탭 설정 안): 사이즈(상의·하의·신발, 쉼표로 우선순위), 색상 우선순위, 관심/제외 키워드, 관심/제외 브랜드, 제외 종류(체크). 1차의 "자동 갱신" 설정은 화면에서 숨긴다(코드는 둔다).
3. **목록 탭 재구성**: 추천 / 확인 필요 / 신청함 / 선정 이후 (+ "제외 N개 보기" 링크). 상태 `new`·`planned` 중 verdict로 앞의 두 탭과 제외를 나눈다(skipped는 제외 쪽에 함께). 카드에 `planned_option`을 크게, 확인 필요는 `verdict_reason`과 옵션 입력 칸, 제외는 이유와 "그래도 신청 대상에 넣기"(options 입력 또는 status planned).
4. **전체 선택**: 추천 탭에 [전체 선택]/[선택 해제].
5. **차례로 신청**(주 기능): 아래 막대 [선택한 N개 차례로 신청] → 패널(휴대폰은 화면 아래 시트). 현재 i/N, 이미지·이름, **고를 옵션(크게)**, [페이지 열기](새 탭), [신청함 ✓] [건너뜀] [실패(이유 선택 입력)]. [신청함]/[건너뜀]/[실패]를 누르면 결과를 저장(`POST /api/trials/{id}/result` 또는 PATCH)하고 **같은 클릭으로 다음 상품 페이지를 새 탭에 연다**(팝업 차단을 피하려고 사용자 클릭 안에서 window.open). 마지막이면 요약(신청 n, 건너뜀 m, 실패 k). 진행 중인 순서는 localStorage에 남겨 새로 고침해도 이어서.
6. Aside용 지시문은 아래 막대의 보조 메뉴 "Aside용 지시문 복사"로 옮긴다(1차 패널 재사용, 확인 필요 상품은 빠졌다는 안내).
7. `lib/api.ts`: 계산 필드(`category`, `planned_option`, `verdict`, `verdict_reason`), `rules` 타입, `importTrials`, `bulkTrials` 추가.

## 끝났다는 근거
- 백엔드: 새 테스트와 전체 pytest 통과.
- 화면: `tsc` 통과, 북마크릿 코드를 만드는 함수와 hash 해석 함수가 짝이 맞음(가능하면 순수 함수로 분리), 휴대폰 폭에서 ①~④ 흐름이 막힘 없음.
