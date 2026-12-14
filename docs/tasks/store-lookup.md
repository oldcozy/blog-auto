# 가게 찾기 (2026-12-14, 이슈 #34)

새 글·다시 쓰기·글 화면의 "가게 정보"에 [가게 찾기]와 "플레이스에서 복사한 글자 붙여 넣기"를 둔다.

- `GET /api/store-lookup?q=`: NAVER API HUB 지역 검색(공식, `NAVER_SEARCH_CLIENT_ID/SECRET`, 이슈 #40에서 옛 openapi.naver.com에서 옮김). 후보 최대 5곳 `{name, category, address(도로명 우선), phone, link}`, 태그·엔티티 제거. 키가 없으면 503 "네이버 검색 키가 없어요", 연결 실패 502.
- `POST /api/store-lookup/parse {text}`: 붙여 넣은 글자를 **규칙으로** 나눈다(`app/store_lookup.py`, AI 호출 없음). `hours`·`parking`·`transit`·`menus[{name,price}]`. 글자에 없는 값은 만들지 않는다.
- 하지 않는 것: 네이버 로그인·자동화 브라우저·플레이스 페이지 수집·비공식 내부 API(CLAUDE.md "발행 방식").
- 화면: `frontend/components/StoreLookup.tsx`를 `StoreInputs`(DecorFields.tsx)가 맨 위에 그린다. 입력 칸은 항상 그린다(2026-11-29 키패드 결함). 이미 적은 칸이 다르면 바꿀지 확인.
- 메뉴·가격 체크 목록은 `StoreInputs`의 `onMenus` 속성이 있을 때만 보인다(체크한 줄을 메모 `highlights`에 덧붙임). 새 글·다시 쓰기 페이지에서 이 속성을 연결해야 한다(글 화면 가게 정보 카드는 메모가 없어 메뉴 없이 칸만 채움).
- 시험: `backend/tests/test_store_lookup.py`.

## AI 웹 검색 찾기 (2026-12-14, 이슈 #34 [메인] 범위 바꿈)

영업시간·주차·교통·메뉴·가격은 써봄 AI(Codex)가 **웹 검색으로 찾아 후보로** 적는다. 붙여 넣기 나누기는 못 찾았을 때의 예비다.

- 흐름(맞춤법 검토와 같은 대기열 꼴): `POST /api/store-lookup/find {name, address?, post_id?}` → `store_lookups`(0046) 한 줄 queued → 워커 `process_store_lookup`이 Codex를 **1번** 부름 → 화면이 3초마다 `GET /api/store-lookup/find/{id}`를 읽어 done이 되면 후보를 보여 준다. 같은 가게가 이미 대기·진행 중이면 그것을 돌려주고, 한 사람이 동시에 3개까지(넘으면 429). 남의 글 `post_id`는 403, 남의 찾기 보기도 403. 새 글(글 없음)에서는 `post_id` 없이 owner 기준.
- 웹 검색 켜기: `codex exec ... -c web_search="live"`를 **이 호출에만** 붙인다(`ai/codex.py find_store`). 근거: infra 확인(My GPT 운영 코드 `exec_cli.py`, codex 0.172.0, 12-08부터 운영)과 이 작업에서 Codex 0.177.4 실행 파일로 `exec --strict-config -c 'web_search="live"'`가 오류 없이 받아들여지고 없는 키(`web_searchh`)는 "unknown configuration field"로 거절되는 것을 확인(`exec`에는 `--search` 플래그가 없다). `-s read-only`와 같이 쓴다. `STORE_WEB_SEARCH=0`이면 검색을 끄고 부른다(값에 출처가 없어 모두 버려진다).
- `codex-code-mode-host`: `@openai/codex@0.177.4-linux-x64` 꾸러미의 `vendor/.../bin/`에 `codex`와 나란히 들어 있는 것을 확인했다(`backend/Dockerfile`의 `npm install -g @openai/codex` 그대로, 수정 없음, 이미지 크기 변화 없음). 운영에서 볼 확인: `docker compose exec worker find / -name codex-code-mode-host -not -path '/proc/*'`로 파일이 나오는지, 안 보이면 [영업시간·주차·메뉴 AI로 찾기]가 "failed to spawn code-mode host"로 실패한다(화면에는 "찾지 못했어요. 칸에 직접 적어 주세요").
- 지어내지 않기: 값마다 출처 링크(http/https)가 있어야 한다. 없는 값은 `finish_find`(app/store_lookup.py)가 버리고 "못 찾음"으로 보인다. 지시문도 짐작 금지·출처 필수. 태그·엔티티는 제거, 날짜는 `YYYY-MM-DD` 꼴만. 시험 `tests/test_store_find.py`.
- 반영: 화면은 칸마다 값·출처 링크·날짜를 보여 주고 사용자가 체크한 것만 칸에 넣는다(이미 적은 칸이 다르면 바꿀지 확인). 메뉴·가격은 `onMenus`가 있는 화면(새 글·다시 쓰기)에서 메모(`highlights`)에 덧붙는다. 글 화면의 가게 정보 카드는 메뉴 없이 칸만.
- 네이버 플레이스·지도 페이지를 직접 긁지 않고, 자동화 브라우저·로그인이 없다. 일반 웹 검색 결과를 AI가 읽고 정리한다.
- 노트북 부담: 가게 1곳당 Codex 1번(웹 검색 포함). 한 번에 보통 30초~2분(Codex 글쓰기 호출과 같은 수준, 시간 제한은 `CODEX_TIMEOUT_SECONDS` 300초). 워커는 1개라 초안 작성과 같은 줄에 선다(그동안 다음 초안이 기다린다). 새 컨테이너·브라우저·의존성 없음, 메모리는 Codex 프로세스 하나(초안 작성과 같음), 이미지 크기 그대로. 화면 읽기는 3초마다 한 줄 조회.
- 표 `store_lookups`는 후보를 잠깐 두는 용도라 계정 이전(`OWNED_MODELS`)에는 넣지 않았다. 지우기 기능 없음(필요하면 나중에 오래된 줄 정리).

## NAVER API HUB로 옮김 (2026-12-14, 이슈 #40)

- 주소 `GET https://naverapihub.apigw.ntruss.com/search/v1/local`, 인자 `query`·`display=5`·`start=1`·`sort=random`·`format=json`, 헤더 `X-NCP-APIGW-API-KEY-ID`(= `NAVER_SEARCH_CLIENT_ID`)·`X-NCP-APIGW-API-KEY`(= `NAVER_SEARCH_CLIENT_SECRET`). 옛 `X-Naver-Client-*` 헤더는 없앴다. 키는 NAVER API HUB 애플리케이션에서 받은 것이어야 한다.
- 오류 안내: 401 "키를 확인해 주세요" / 403 "API 사용 허용을 확인해 주세요" / 429 "오늘 검색 한도를 다 썼어요" / 본문 SE01~SE06·SE99는 `store_lookup.BODY_ERRORS`의 쉬운 말, 모르는 코드는 "검색 실패". 로그에는 상태 코드·오류 코드만.
- 응답 칸: `name`·`category`·`address`(도로명 우선)·`phone`·`link`에 `description`·`mapx`·`mapy`(받은 그대로)를 더했다. `telephone`은 문서상 늘 비므로 전화는 AI 찾기의 `phone` 후보(출처 링크 필수, 없으면 "못 찾음")로 보여 준다.
- 하루 상한 `STORE_LOOKUP_DAILY_MAX`(기본 200, 0이면 막지 않음): 한국 날짜 기준 메모리 셈(재시작하면 0부터), 넘으면 네이버를 부르지 않고 429 안내와 같은 문구. 키가 없을 때·상한에 막힌 호출은 세지 않는다.
- 클라우드에서 근거 문서 사이트(api.ncloud-docs.com 등)를 읽지 못해(네트워크 허용 목록 밖) 배정서의 적힌 값대로 만들었다. SE 코드 뜻은 옛 네이버 검색 API 규칙을 따랐고, 응답 필드·오류 본문 모양은 실제 키로 한 번 확인해야 한다.
- Codex 잠금(`LOCKED_CONFIG`): `approval_policy="never"`, `project_doc_max_bytes=0` 추가. my-gpt의 `features.apps/plugins/hooks/multi_agent/…` 줄은 0.177.4에서 받아들이는지 확인하지 못해 넣지 않았다.
