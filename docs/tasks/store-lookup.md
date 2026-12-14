# 가게 찾기 (2026-12-14, 이슈 #34)

새 글·다시 쓰기·글 화면의 "가게 정보"에 [가게 찾기]와 "플레이스에서 복사한 글자 붙여 넣기"를 둔다.

- `GET /api/store-lookup?q=`: 네이버 검색 API 지역검색(공식, `NAVER_SEARCH_CLIENT_ID/SECRET`). 후보 최대 5곳 `{name, category, address(도로명 우선), phone, link}`, 태그·엔티티 제거. 키가 없으면 503 "네이버 검색 키가 없어요", 연결 실패 502.
- `POST /api/store-lookup/parse {text}`: 붙여 넣은 글자를 **규칙으로** 나눈다(`app/store_lookup.py`, AI 호출 없음). `hours`·`parking`·`transit`·`menus[{name,price}]`. 글자에 없는 값은 만들지 않는다.
- 하지 않는 것: 네이버 로그인·자동화 브라우저·플레이스 페이지 수집·비공식 내부 API(CLAUDE.md "발행 방식").
- 화면: `frontend/components/StoreLookup.tsx`를 `StoreInputs`(DecorFields.tsx)가 맨 위에 그린다. 입력 칸은 항상 그린다(2026-11-29 키패드 결함). 이미 적은 칸이 다르면 바꿀지 확인.
- 메뉴·가격 체크 목록은 `StoreInputs`의 `onMenus` 속성이 있을 때만 보인다(체크한 줄을 메모 `highlights`에 덧붙임). 새 글·다시 쓰기 페이지에서 이 속성을 연결해야 한다(글 화면 가게 정보 카드는 메모가 없어 메뉴 없이 칸만 채움).
- 시험: `backend/tests/test_store_lookup.py`.

## AI 웹 검색 찾기 (2026-12-14, 이슈 #34 [메인] 범위 바꿈)

영업시간·주차·교통·메뉴·가격은 써봄 AI(Codex)가 **웹 검색으로 찾아 후보로** 적는다. 붙여 넣기 나누기는 못 찾았을 때의 예비다.

- 흐름(맞춤법 검토와 같은 대기열 꼴): `POST /api/store-lookup/find {name, address?, post_id?}` → `store_lookups`(0046) 한 줄 queued → 워커 `process_store_lookup`이 Codex를 **1번** 부름 → 화면이 3초마다 `GET /api/store-lookup/find/{id}`를 읽어 done이 되면 후보를 보여 준다. 같은 가게가 이미 대기·진행 중이면 그것을 돌려주고, 한 사람이 동시에 3개까지(넘으면 429). 남의 글 `post_id`는 403, 남의 찾기 보기도 403. 새 글(글 없음)에서는 `post_id` 없이 owner 기준.
- 웹 검색 켜기: `codex exec ... -c web_search="live"`를 **이 호출에만** 붙인다(`ai/codex.py find_store`). 근거: infra 확인(My GPT 운영 코드 `exec_cli.py`, codex 0.172.0, 12-08부터 운영)과 이 작업에서 Codex 0.177.4 실행 파일로 `exec --strict-config -c 'web_search="live"'`가 오류 없이 받아들여지고 없는 키(`web_searchh`)는 "unknown configuration field"로 거절되는 것을 확인(`exec`에는 `--search` 플래그가 없다). `-s read-only`와 같이 쓴다. `STORE_WEB_SEARCH=0`이면 검색을 끄고 부른다(값에 출처가 없어 모두 버려진다).
- `codex-code-mode-host`: `@openai/codex@0.177.4-linux-x64` 꾸러미의 `vendor/.../bin/`에 `codex`와 나란히 들어 있는 것을 확인했다(`backend/Dockerfile`의 `npm install -g @openai/codex` 그대로, 수정 없음, 이미지 크기 변화 없음). 운영에서 볼 확인: `docker compose exec worker find / -name codex-code-mode-host -not -path '/proc/*'`로 파일이 나오는지, 안 보이면 [가게 정보 AI로 찾기]가 "failed to spawn code-mode host"로 실패한다(화면에는 "찾지 못했어요. 칸에 직접 적어 주세요").
- 지어내지 않기: 값마다 출처 링크(http/https)가 있어야 한다. 없는 값은 `finish_find`(app/store_lookup.py)가 버리고 "못 찾음"으로 보인다. 지시문도 짐작 금지·출처 필수. 태그·엔티티는 제거, 날짜는 `YYYY-MM-DD` 꼴만. 시험 `tests/test_store_find.py`.
- 반영: 화면은 칸마다 값·출처 링크·날짜를 보여 주고 사용자가 체크한 것만 칸에 넣는다(이미 적은 칸이 다르면 바꿀지 확인). 메뉴·가격은 `onMenus`가 있는 화면(새 글·다시 쓰기)에서 메모(`highlights`)에 덧붙는다. 글 화면의 가게 정보 카드는 메뉴 없이 칸만.
- 네이버 플레이스·지도 페이지를 직접 긁지 않고, 자동화 브라우저·로그인이 없다. 일반 웹 검색 결과를 AI가 읽고 정리한다.
- 노트북 부담: 가게 1곳당 Codex 1번(웹 검색 포함). 한 번에 보통 30초~2분(Codex 글쓰기 호출과 같은 수준, 시간 제한은 `CODEX_TIMEOUT_SECONDS` 300초). 워커는 1개라 초안 작성과 같은 줄에 선다(그동안 다음 초안이 기다린다). 새 컨테이너·브라우저·의존성 없음, 메모리는 Codex 프로세스 하나(초안 작성과 같음), 이미지 크기 그대로. 화면 읽기는 3초마다 한 줄 조회.
- 표 `store_lookups`는 후보를 잠깐 두는 용도라 계정 이전(`OWNED_MODELS`)에는 넣지 않았다. 지우기 기능 없음(필요하면 나중에 오래된 줄 정리).

## 주소·전화·지도 더하기, 키 없으면 검색칸 숨김 (2026-12-14, 이슈 #41)

- AI 찾기가 이제 주소(도로명)·전화·지도 링크도 찾는다(`FIND_FIELDS`에 address·phone, 별도 `map`). 칸마다 출처 링크 필수, 없으면 버림(같은 규칙). 호출은 그대로 Codex 1번.
- **지도 링크 규칙**(`finish_find`): 호스트가 `MAP_HOSTS`(map.naver.com, naver.me, place.map.kakao.com, map.kakao.com, 정확히 일치)이고 **값이 그 칸의 출처 링크와 같을 때만** 받는다. 아니면 버림. 시험 `test_finish_find_address_phone_and_map_rules`.
- 화면: 결과 맨 위에 "찾은 가게: 이름 · 주소"(주소 못 찾으면 그렇다고 표시). 주소·전화는 체크해서 기존 칸에 넣는다. 지도 링크는 확인용으로 보여 주기만 한다(가게 정보에 지도 링크 칸이 없고 DB 칸은 만들지 않기로 함).
- `GET /api/store-lookup/options` → `{naver_enabled}`(키 있음/없음만). 키가 없으면 [가게 찾기](네이버 API) 검색칸을 숨긴다. 키(`NAVER_SEARCH_CLIENT_ID/SECRET`)가 생기면 다시 보인다.

## 초안 만들기 한 번에 (2026-12-14, 이슈 #46)

새 글 [초안 만들기] 하나로 "가게 정보 찾기 → 빈 칸만 채움 → 초안"이 끝난다.

- 가게 이름 칸은 새 글 화면에 바로 보인다(선택, 예 "수원 행궁동 ○○카페"). 나머지 칸은 접힌 '가게 정보 직접 적기'.
- 워커 초안 작업(`worker._PostJob`) 안에서: **첫 초안**(수정 요청·다시 쓰기 아님, 본문이 아직 없음)이고 가게 이름이 있고 주소·전화·영업시간·교통·주차 중 빈 칸이 있고 `STORE_WEB_SEARCH`가 켜져 있을 때만 `find_store`를 1번 부른 뒤 같은 작업에서 초안을 만든다. AI 호출은 최대 2번(찾기 + 초안), Codex 시간 제한은 각각 `CODEX_TIMEOUT_SECONDS`.
- 찾은 값은 체크 없이 **저장하는 순간 비어 있는 칸에만** 넣는다(초안을 쓰는 사이 사용자가 적은 칸도 덮어쓰지 않는다). 지도 링크는 글 칸이 없어 찾기 결과에만 남는다. 메뉴·가격은 칸에 넣지 않고 초안 지시문의 `[웹에서 찾은 메뉴·가격(출처 확인됨)]`로만 넘긴다(`Memo.found_menus`).
- 찾기가 실패(예외·시간 초과)하거나 아무것도 못 찾아도 초안은 만든다. 글 화면에 "가게 정보를 못 찾았어요. 가게 정보 카드에서 다시 찾거나 직접 적어 주세요."(`post.error` 알림). 로그인·한도 오류만 글 전체를 대기로 되돌린다(어차피 초안도 못 쓰므로).
- 진행 문구: 글 상태는 그대로 `generating`이고 워커 상태 문구(`worker_state.message`)가 "가게 정보 찾는 중…" → "초안 쓰는 중…"으로 바뀐다(DB 칸 추가 없음). 글 화면이 `worker.post_id`가 이 글일 때 보여 준다.
- 찾은 결과는 `store_lookups`에 `post_id`를 달아 한 줄 남기고(`GET /api/posts/{id}/store-lookup`), 글 화면 가게 정보 카드가 "찾은 가게: 이름 · 주소"와 칸별 출처 링크(찾은 값 그대로인 칸만)를 보여 준다. 고치기·지우기(이름은 남김)·다시 찾기(편집창의 AI 찾기).
- 꾸미기 기본값: 따로 저장하는 칸 없이 내 가장 최근 글의 꾸미기를 쓴다(`GET /api/decor-default`, 지금도 있는 내 참고 블로그만 남기고 없으면 담백하게). DB 리비전 없음.
- Codex 잠금(`LOCKED_CONFIG`)을 my-gpt와 같은 목록으로 넓혔다(`sandbox_mode`는 `-s read-only`와 겹쳐 뺌, 사진을 `-i`로 넣으므로 `features.view_image=false`는 뺌). 실제 codex 0.177.4가 이 이름들을 받는지는 배포 뒤 메인이 확인.
- 시험: `backend/tests/test_draft_one_go.py`.

## 새 글 화면 순서·참고 메뉴 길 (2026-12-14, #49)
- 새 글 화면: 가게 이름 → 사진 → 메모 4칸(한 줄 감상·강조할 점·글 방향·기타 요청) → 참고 블로그 선택(접지 않음, 기본값은 지난번 고른 것) → [초안 만들기]. '장소 / 주제' 칸과 '가게 정보 직접 적기'는 뺐다(고치기는 글 화면 가게 정보 카드). 가게 이름을 `place`로도 보낸다. 체험단 글은 체험단 이름이 place이고 가게 이름은 비어 가게 찾기가 돌지 않는다. 글 화면의 '메모 고쳐서 다시 쓰기'는 장소 칸을 그대로 둔다.
- 글 화면에서 직접 찾아 체크한 메뉴는 `StoreLookupJob.result["picked"]`(`PUT /api/store-lookup/find/{id}/picked`)에 남고, 글을 다시 쓸 때 '웹에서 찾은 메뉴·가격(참고)'으로 초안 AI에 넘어간다. 메모 '강조할 점'에는 붙지 않는다. DB 리비전 없음.
