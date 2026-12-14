# 가게 찾기 (2026-12-14, 이슈 #34)

새 글·다시 쓰기·글 화면의 "가게 정보"에 [가게 찾기]와 "플레이스에서 복사한 글자 붙여 넣기"를 둔다.

- `GET /api/store-lookup?q=`: 네이버 검색 API 지역검색(공식, `NAVER_SEARCH_CLIENT_ID/SECRET`). 후보 최대 5곳 `{name, category, address(도로명 우선), phone, link}`, 태그·엔티티 제거. 키가 없으면 503 "네이버 검색 키가 없어요", 연결 실패 502.
- `POST /api/store-lookup/parse {text}`: 붙여 넣은 글자를 **규칙으로** 나눈다(`app/store_lookup.py`, AI 호출 없음). `hours`·`parking`·`transit`·`menus[{name,price}]`. 글자에 없는 값은 만들지 않는다.
- 하지 않는 것: 네이버 로그인·자동화 브라우저·플레이스 페이지 수집·비공식 내부 API(CLAUDE.md "발행 방식").
- 화면: `frontend/components/StoreLookup.tsx`를 `StoreInputs`(DecorFields.tsx)가 맨 위에 그린다. 입력 칸은 항상 그린다(2026-11-29 키패드 결함). 이미 적은 칸이 다르면 바꿀지 확인.
- 메뉴·가격 체크 목록은 `StoreInputs`의 `onMenus` 속성이 있을 때만 보인다(체크한 줄을 메모 `highlights`에 덧붙임). 새 글·다시 쓰기 페이지에서 이 속성을 연결해야 한다(글 화면 가게 정보 카드는 메모가 없어 메뉴 없이 칸만 채움).
- 시험: `backend/tests/test_store_lookup.py`.
