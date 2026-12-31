# 작업: 상품 후기(쿠팡 먼저, 무신사 다음) (2026-11-17)

## 사용자 결정
- 상단 메뉴 **"후기"**(`/reviews`). 블로그(네이버 긴 글)와 따로, 쇼핑몰 상품평을 다룬다.
- 흐름: 사용자가 **초안 + 사진**을 올림 → 앱이 **첨삭**(회사 Codex) → 사용자가 전/후를 보고 고친 뒤 **[이대로 등록]** → PC의 **Aside가 그 계정으로 쇼핑몰에 후기 등록**(사진 첨부 포함) → 등록 완료 확인 후 앱에 결과.
- **쿠팡부터**(무신사는 당첨된 상품이 생기면). 쿠팡은 내가 산 물건 후기를 쌓아 체험단이 되는 구조라 `kind=purchase`가 기본, 나중에 쿠팡 체험단 상품은 `kind=trial`.
- 쿠팡 **상품 링크**를 붙여넣어 상품을 지정할 수 있다. 서버는 쿠팡 페이지를 읽지 않는다(자동화 차단·원칙). 상품명은 사용자가 적거나 비워 두면 Aside가 등록할 때 화면에서 본 이름을 돌려주고 서버가 채운다.
- 등록 전 확인은 필수(나중에 '확인 없이 바로 등록' 설정은 따로 결정).
- 안전: 체험단 신청과 같은 원칙. 그 상품의 리뷰 작성 화면만, 결제·주소·다른 상품 금지, 로그인·보안 확인이면 멈춤, 한 번에 1건, 등록 완료 화면을 못 보면 `needs_review`로 두고 다시 누르지 않음(중복 등록 방지). AI는 사용자가 적은 경험 밖의 내용을 지어내지 않는다.

## DB (메인, Alembic 0025, main에 있음)
- `product_reviews`(`models.ProductReview`): owner_id, platform(`coupang`|`musinsa`), kind(`purchase`|`trial`), trial_id, product_url, product_name, option_text, purchased_at, rating(1~5), answers(JSON: 쇼핑몰 문항 답·빠른 체크, 형식은 기능 담당이 정함), draft(사용자 초안), polished(AI 첨삭), final_text(사용자가 확인한 등록용 글), title, status, error, claim_token, claimed_at, aside_session, post_detail, posted_at, created_at, updated_at.
- status: `draft` → `polishing` → `polished`(확인 대기) → `approved`(등록 대기) → `posting` → `posted` / `failed` / `needs_review`.
- `product_review_photos`(`models.ProductReviewPhoto`): review_id, position, filename(업로드 폴더 기준), original_name, width, height, blur_faces.
- `review_settings`(`models.ReviewSettings`): 계정당 한 줄, height_cm, weight_kg, usual_size(선택).
- DB를 더 바꿔야 하면 ask로 메인에.

## 블로그 담당: 후기 API·첨삭·화면
- 새 모듈 `backend/app/reviews.py`(라우터 `/api/reviews`, 메인이 main.py에 연결; 연결이 필요하면 보고). 계정 규칙: 자기 것만(남의 것 404).
  - `GET /api/reviews?status=` 목록, `GET /{id}`, `POST`(multipart: platform, kind, product_url, product_name, option_text, purchased_at, rating, answers JSON, draft, photos[], trial_id), `PATCH /{id}`(posting·posted 중에는 막음), `DELETE /{id}`, 사진 GET(얼굴 가리기 규칙은 블로그 사진과 같게), 사진 추가·빼기·순서.
  - `POST /{id}/polish` → status `polishing`, 워커가 첨삭 → `polished`(실패면 `failed`+error, 초안 유지). 첨삭의 준비·저장이 같은 후기에서 연달아 3번 터지면 `failed`로 닫고 다음 일로 넘어간다(DB가 내려가 있던 동안은 세지 않음, 횟수는 워커 메모리, 이슈 #274).
  - `POST /{id}/approve {final_text, title?}` → `approved`(등록 대기). `POST /{id}/cancel`(approved이고 아직 claim 전이면 polished로).
  - `GET/PUT /api/reviews/settings`(체형 정보).
- 첨삭(워커, `backend/app/ai/`): 입력은 초안·별점·answers·플랫폼·(무신사면) 체형 정보. 규칙: 사용자의 사실만 쓰고 새 경험·수치를 지어내지 않음, 맞춤법·문장 다듬기, 쇼핑몰 형식(쿠팡: 사용 기간·장단점·추천 대상, 사진 순서와 맞는 짧은 문단, 너무 길지 않게 / 무신사: 사이즈·착용감·색감, 체형 정보), kind=trial이면 무상 제공 문구. fake 제공자로 테스트.
- 화면: `/reviews`(탭: 작성 중·확인 대기·등록 대기/중·등록 완료·실패, 공용 부품 `docs/ui-guide.md`), `/reviews/new`(플랫폼 선택 쿠팡 기본, 상품 링크, 상품명(선택), 옵션, 별점, 빠른 체크, 초안, 사진 1~10장, HEIC·줄이기는 블로그 업로드와 같은 방식), `/reviews/[id]`(첨삭 전/후 나란히, 고치기, [이대로 등록], 등록 상태·결과·Aside 메모). 머리에 공용 `SettingsLink`로 [후기 설정](체형) + `NewLink`로 [+ 새 후기].
- 테스트: 계정 분리, 상태 전이(posting 중 수정 막음), 첨삭 워커(fake), 사진 처리.

## 체험단 담당: 연결기 '후기 등록' 작업
- 서버(`backend/app/trials/` 옆 새 파일 또는 reviews 쪽과 맞춰서, 이름은 협의 없이 `backend/app/review_agent.py` 권장): 연결기용 `/api/reviews/agent/claim`(토큰 인증, 주인 Aside 프로필 규칙 그대로, approved 가장 오래된 것 1건, 다른 Aside 작업 실행 중이면 안 줌) → `{review: {id, platform, product_url, product_name, option_text, rating, answers, final_text, title, photos: [{id, url}]}, claim_token, aside_profile}`, `/api/reviews/agent/{id}/photos/{photo_id}`(토큰 인증 내려받기), `/{id}/result {status: posted|blocked|not_found|unknown, evidence, product_name?, note}`, `/{id}/fail`. posted → posted_at, product_name 비었으면 채움 / blocked·not_found → failed / unknown → needs_review.
- 연결기 작업 순서: 신청 → **후기 등록** → 고르기(수동 → 매일) → 결과 확인. 한 번에 하나.
- 연결기(`scripts/trial_agent.py`): 사진을 `%LOCALAPPDATA%\blog-auto\trial-agent\review-<id>\`에 받아 절대 경로를 지시문에 넣고, 끝나면 폴더를 지운다. `aside exec --profile <주인 프로필>` 한 번(시간 제한 10분).
- 지시문(쿠팡): 마이쿠팡의 리뷰 작성 가능 상품에서 상품명·옵션·(있으면) 상품 링크와 맞는 상품을 찾아 리뷰 쓰기 → 별점 → 문항은 answers에 있는 것만 고르고 없으면 건드리지 않음 → 본문에 final_text 그대로 → 제목 칸이 있으면 title → 사진 첨부는 **화면의 사진 추가 버튼과 파일 선택 창으로, 아래 경로의 파일만** → 등록 → 등록 완료 문구 확인 → JSON 한 줄. 금지: 결제·주소·다른 상품·다른 리뷰 수정/삭제, 로그인·보안 확인이면 멈춤(blocked), 맞는 상품이 없으면 not_found, 등록 결과를 확인 못 하면 unknown(다시 누르지 않음). NO_SANDBOX 규칙과 사진 파일 첨부가 부딪히지 않게 문구를 다듬는다(파일 선택 창 외의 파일 읽기·명령 실행 금지).
- 화면 생김새 설명은 상수 `COUPANG_REVIEW_GUIDE` 한 곳에(사용자 캡처를 받으면 메인이 내용을 넘김).
- 테스트: 가짜 aside로 claim·사진 내려받기·지시문 내용·결과 반영·폴더 정리·프로필 없음.
- claim 번호(2026-12-03, 연결기 주소 여러 개): 등록 `/claim`·가져오기 `/syncs/claim`은 체험단과 같은 `request_id`(hex 32자)를 받는다(`app/agent_claims.py`, 종류 `review`·`sync`). 연결기는 `aside_common.claim`으로 보내고, 대답을 잃으면 같은 번호로 다시 보내 같은 작업·같은 표시를 받는다(등록은 posting, 가져오기는 목록 읽기 중일 때만). 번호 없는 예전 연결기는 그대로. 보고(result·fail·peers·login)는 두 번 와도 다시 반영하지 않는다. 가져오기 결과를 다시 보내면 `resent: true`와 아직 읽을 다른 구매자 리뷰 대상을 다시 돌려준다(테스트 `tests/test_review_agent_failover.py`).

## 나중(2단계)
- 무신사 후기(체험단 선정결과 카드 [무신사 후기 쓰기] → `/reviews/new?trial=<id>`), 홈 요약·할 일, 쿠팡 체험단(kind=trial, 마감), '확인 없이 바로 등록' 설정.

## 쿠팡 리뷰 작성 화면 (2026-11-17 Aside가 읽기만 해서 확인)
- 경로: 마이쿠팡 > MY 활동 > 리뷰관리 > 리뷰 작성. 주소 형태 `https://my.coupang.com/productreview/register?completedOrderVendorItemId=…&productId=…&deliveryDate=YYYY-MM-DD&vendorItemId=…`. 리뷰관리 목록 화면(작성 가능 상품 탭 이름)은 아직 확인 못 함.
- 리뷰관리 목록(2026-11-17 첫 가져오기에서 확인): 탭 이름은 **'리뷰 작성'**(옆에 숫자, 예: '리뷰 작성 3'). 상품마다 [리뷰 작성] 버튼이 있는데 **링크(href)가 없는 button**이고, 버튼의 **`data-reference` 값이 completedOrderVendorItemId**다. 그래서 가져오기의 key는 data-reference로 읽고, 작성 화면 주소(review_url)는 링크가 있을 때만 채운다(없어도 상품은 가져옴). 후기 등록은 review_url이 없으면 '리뷰 작성' 탭에서 data-reference가 key와 같은 버튼을 눌러 들어가고(없으면 상품명·배송일로, 애매하면 not_found), 들어간 작성 화면 주소를 evidence로 돌려줘 서버가 review_url에 채운다.
- 가져오기 결과 문구(서버 `review_syncs.message`, 화면은 이 문구를 그대로 보이면 됨): '새 상품 N개 가져옴 · 이미 있음 M개(서버가 같은 key를 찾아 건너뛴 수만)' + 있으면 ' · 읽었지만 못 가져온 K개'(key를 못 구한 상품) + ' · Aside 메모: …'.
- 작성 기간(2026-11-17): 가져오기 때 목록에 다시 나오지 않은 기존 '작성할 상품'(todo)은 `status=failed`, `error='쿠팡 리뷰 작성 목록에서 사라졌어요(작성 기간이 지났거나 이미 작성됨)'`로 바꾸고 문구에 ' · 목록에서 사라진 N개(…)'. 초안이 있는 상품(draft·polishing·polished·approved)은 그대로 두고 ' · 작성 중인 N개가 목록에 없어요(작성 기간 확인)'만. 다시 나타나면 todo로 되돌린다(' · 다시 나타난 N개'). key를 못 구한 상품이 있으면 사라짐 판단을 하지 않는다. 카드에 작성 기한·남은 기간 문구가 있으면 `answers.deadline`(날짜면 `YYYY-MM-DD`, 아니면 화면 문구, 없으면 키 없음)으로 저장하고 가져올 때마다 최신 값으로 바꾼다(등록 중·등록 완료는 제외).
- 상품 표시: 썸네일 + 굵은 한 줄 '상품명, 옵션들, 수량'(예: '바디인솔 1+1 아치 기능성 발편한 깔창, 옐로우, 275-280, 2개'). 옵션 칸이 따로 없다.
- **상품 품질 리뷰(필수)**: '이 상품의 품질에 대해서 얼마나 만족하시나요?' 별 5개 버튼(이름 없음). → `rating`.
- **판매자 서비스 리뷰(선택)**: '판매자명의 상품 정보, 문의 응대, 가격 등 만족도' 싫어요/좋아요 아이콘 두 개. → `answers.seller` = `up`|`down`|없음(없으면 건드리지 않음).
- **상세리뷰**(본문): 안내 '다른 고객님에게 도움이 되도록 상품에 대한 솔직한 평가를 남겨주세요.', 글자 수 표시만 있고 최소·최대 안내 없음. 안내: 상품 품질과 관계 없는 내용은 비공개 처리될 수 있음. → `final_text`.
- **사진첨부**: [사진 첨부하기] 버튼, 최대 10장, JPG·PNG·GIF 20MB 이하(동영상 없음). → 우리 사진은 JPEG로 저장되므로 그대로.
- **한줄 요약**: 최대 30자. → `title`(첨삭이 30자 이하로 만든다).
- 맨 아래 [취소하기] [등록하기(파랑)]. 동의 체크 없음. 머리글 오른쪽 '리뷰 운영원칙'.
- 첨삭 규칙에 추가: 상품 품질과 관계 없는 내용(배송·포장 불만 등)은 본문에서 줄이거나 판매자 만족도 쪽으로(본문은 품질 중심).

## 추가: 쿠팡에서 '리뷰 쓸 상품' 가져오기 (2026-11-17 사용자 요청, DB 0026)
- 후기 화면의 **[쿠팡에서 가져오기]** 버튼 → Aside가 마이쿠팡 > 리뷰관리의 **리뷰 쓸 수 있는 상품 목록을 읽기만** 한다(어떤 버튼도 누르지 않음). 서버가 **이미 있는 상품(같은 source_key)은 빼고 새 상품만** `status=todo`(작성할 상품) 후기로 만든다.
- DB 0026(main에 있음): `product_reviews.source_key`(쿠팡은 completedOrderVendorItemId), `review_url`(리뷰 작성 화면 주소 `my.coupang.com/productreview/register?...`), `image_url`(상품 썸네일, 서버가 받아 저장하지 않음), `delivered_at`; (owner_id, platform, source_key) 유일. `review_syncs` 표(`models.ReviewSync`, 계정마다 진행 중 1개, status queued→running→done/failed/cancelled, found·added·message).
- 상태 `todo` 추가(가져온 상품, 초안 없음) → 사용자가 초안·사진을 넣으면 `draft`.
- **체험단 담당(서버+연결기)**: 사용자 API `POST /api/reviews/syncs`(프로필 없으면 409, 진행 중이면 409), `GET /api/reviews/syncs/current`(+connected·has_aside_profile), `POST /api/reviews/syncs/{id}/cancel` / 연결기 `/api/reviews/agent/syncs/claim` → `{sync:{id, platform, known_keys:[이미 있는 source_key 최근 200개]}, claim_token, aside_profile}`, `/result {items:[{key, product_name, option_text, quantity, delivered_at(YYYY-MM-DD), review_url, image_url}], scanned, note}`, `/fail`. 서버 반영: key가 이미 있으면 건너뜀(이미 posted든 아니든), 없으면 todo 후기 생성(product_name·option_text·delivered_at·review_url·image_url, kind=purchase). 연결기 작업 순서: 신청 → 후기 등록 → **후기 가져오기** → 고르기 → 결과 확인. 지시문: 리뷰관리에서 리뷰 쓸 수 있는 상품 목록(탭 이름은 화면에서 확인해 note에 적기), 끝까지 스크롤(여러 쪽이면 넘기며), 각 상품의 리뷰 쓰기 링크 주소에서 completedOrderVendorItemId를 key로, 상품명·옵션·수량은 '상품명, 옵션들, 수량' 줄을 나눠서, 배송(완료)일; known_keys에 있는 것은 읽고 넘어가도 됨. 읽기만·클릭은 탭·쪽 넘기기만, NO_SANDBOX, 로그인·보안 확인이면 blocked, 개인정보 금지. 시간 제한 10분. 그리고 **후기 등록 지시문은 review_url이 있으면 그 주소로 바로 가서** 작성(목록에서 찾지 않음).
- **후기 담당(화면)**: 후기 목록에 **'작성할 상품'** 탭(todo, 상품 이미지·상품명·옵션·배송일, [후기 쓰기] → 그 후기 편집으로), 머리에 [쿠팡에서 가져오기] 버튼과 진행 상태·결과("새 상품 N개 가져옴 · 이미 있음 M개", 실패 이유), 프로필 없음·연결기 꺼짐 안내. todo 후기에서 초안·사진 넣고 [첨삭하기]로 이어짐(상품명·옵션은 미리 채워짐). 직접 [+ 새 후기]도 그대로.

## 후기 담당 구현 메모 (2026-11-17)
- 라우터: `app.reviews.router`(prefix `/api/reviews`). main.py 연결은 메인. 경로 `/settings`가 `/{review_id}`보다 먼저. 체험단 담당의 `/api/reviews/agent/*`·`/api/reviews/syncs*`와 겹치는 모양 없음(`GET /syncs`는 만들지 않는다: `GET /{review_id}`와 겹침).
- 응답(ReviewOut): id, platform, kind, trial_id, product_url, product_name, option_text, purchased_at, rating, answers, draft, polished, final_text, title, status, error, source_key, review_url, image_url, delivered_at, post_detail, posted_at, created_at, updated_at, photos[{id, position, url(`/api/reviews/{id}/photos/{pid}?b=0|1`), width, height, blur_faces, original_name}]. claim_token·aside_session은 내보내지 않는다.
- answers 형식: `seller`(up|down, 없으면 연결기가 판매자 만족도를 건드리지 않음), `usage_period`(글자), `checks`([글자]), `size_fit`(무신사, 글자), `recommend_for`(글자). seller는 첨삭 지시문에 넣지 않는다.
- 한줄 요약(title)은 30자 이하(approve·PATCH 422, 첨삭 결과는 finish_review가 낱말 경계에서 자름).
- 상태: todo/draft/polished/failed/needs_review에서 고치기 가능. todo에 초안을 적으면(PATCH draft) draft. 첨삭 중에도 [첨삭 취소](cancel → 첨삭본 있으면 polished, 없으면 draft, 워커가 늦게 낸 결과는 버림). approved+claim_token·posting은 취소·삭제 409.
- 워커: `worker.process_review()`(polishing이 곧 대기열, 오래된 것부터). 한도·로그인 오류면 polishing 그대로 두고 쉼, 그 밖의 오류면 failed + error(초안 유지). 성공하면 polished = final_text = 첨삭본, title = 한줄 요약.

## 첨삭 규칙 개정 (2026-11-17 사용자: "AI 초안이 너무 성의가 없어. 700자 이상, 블로그처럼 말투")
- 사례: 후기 #3(깔창, 별 5, 사진 0, 사용 기간 1주·추천 평발·빠른 체크 4개) 초안 60자 → 첨삭 68자. 원인은 '초안 길이의 1~1.5배', '초안이 짧으면 결과도 짧게' 규칙 → 없앰.
- 길이: 본문 공백 포함 **700자 이상**, 1200자 안팎(최대 2000, 무상 제공 문구 제외). 워커는 결과가 700자 미만이면 직전 결과를 넘겨 **한 번만** 보강 요청(`ReviewRequest.short_result`), 그래도 짧으면 긴 쪽을 저장하고 화면이 '초안을 조금 더 적으면 길어져요' 안내.
- 말투·구성: 블로그 후기처럼 1인칭 해요체. 산 계기 → 처음 받았을 때 → 써 보면서 느낀 점 → 좋은 점 → 아쉬운 점 → 추천(사실이 없는 문단은 생략). 감정 표현·짧은 맞장구, 이모지 0~3개.
- 지어내기 선: 초안·answers·상품명·옵션·별점·체형의 사실을 풀어 쓰고 연결하는 것은 허용(평발 → 산 계기, 1주 → 일주일 써 보니, '설명과 같아요' → 상세 설명 그대로). 말하지 않은 성능·느낌·수치·사건(폭신함, 통증이 사라짐, 몇 시간 걸어도 등)은 금지. 사실이 모자라면 일반 감상으로 채우지 않고 짧게 끝낸다.
- 말투 샘플 순서: (1) 이 후기의 `peer_reviews`(다른 구매자 리뷰, DB 0027, 연결기가 채움; 칸이 없으면 건너뜀) 본문 긴 것부터 최대 5편·편당 앞 800자 — 말투·문단 길이·흐름·자주 나오는 항목만 참고, 문장 복사 금지, 남의 경험·수치·효과를 사용자 것처럼 쓰지 않음 (2) 작업 주인의 블로그 문체 샘플 (3) 기본 말투.
- 자주 나오는 항목: `ai/reviews.peer_topics`(쿠션감·두께·사이즈·냄새·착용감·재질·마감·색감·내구성·무게·가성비·세탁 낱말 세기, 2편 이상에 나온 것 최대 3개). 지시문과 화면 질문에 쓴다.
- 응답 `style_ref`(목록 제외 단일 후기 응답): `{source: peers|blog|none, count, peer_count, topics}`. 화면: 첨삭 확인에 '다른 구매자 리뷰 N개를 참고했어요'(없으면 쿠팡은 '[쿠팡에서 가져오기] 때 읽어 와요'), 초안 250자 미만이면 초안 칸 아래 '조금만 더 적어 주시면 좋아요' 질문 칩(누르면 초안 끝에 질문이 붙고 이어서 답을 적음, DB 변경 없음).

## 담당 변경과 다른 구매자 리뷰 읽기 (2026-11-17)
- 후기의 Aside 작업(쿠팡 등록·가져오기·다른 구매자 리뷰 읽기), `backend/app/review_agent.py`, `test_review_agent.py`는 **후기 담당**.
- 연결기 분리: 후기 작업은 `scripts/review_jobs.py`(등록 `serve_review`/`run_review_job`/`review_prompt`, 가져오기 `serve_sync`/`run_sync_job`/`sync_prompt`, 다른 구매자 리뷰 `run_peer_job`/`peers_prompt`). `trial_agent.py`는 이 파일을 보통의 `import review_jobs`로 불러오고, 두 파일이 같이 쓰는 도우미(`log`·`post_retry`·`run_aside`·`Heartbeat` 등)는 `scripts/aside_common.py`에서 가져온다(2026-12-03, 예전의 `ta` 주입은 없앰). 쿠팡 로그인 확인은 `run_coupang_login_check`·`coupang_login_check_prompt`·`COUPANG_LOGIN_CHECK_TIMEOUT`(무신사 것과 이름을 나눔). 쿠팡 Aside 지시문(`review_prompt`·`sync_prompt`·`peers_prompt`·`coupang_login_check_prompt`, 화면 설명 `COUPANG_REVIEW_GUIDE`)은 `scripts/review_prompts.py`에 있고 `backend/tests/test_agent_prompts_frozen.py`가 출력 전체를 고정한다. 테스트는 `bridge.review_jobs.<이름>`을 바꿔 끼운다. 작업 순서 그대로(신청 → 후기 등록 → 후기 가져오기 → 고르기 → 결과 확인).
- 다른 구매자 리뷰(DB 0027 `peer_reviews` [{rating, text, option?}], `peer_reviews_at`):
  - 연결기가 가져오기 결과에 `peers: true`를 붙이면 서버가 `peer_targets`(이 계정 쿠팡 후기 중 todo·draft·polished, `peer_reviews_at` 비어 있음, 상품 번호를 아는 것(product_url의 /vp/products/N 또는 review_url의 productId), 최근에 바뀐 것부터 상품 5개)를 돌려주고 가져오기는 `running`(메시지 끝 ' · 다른 구매자 리뷰 읽는 중', 시간 제한 15분을 이때부터 다시 셈).
  - 연결기는 `aside exec` 한 번 더(10분)로 상품 페이지 상품평에서 베스트·도움순 리뷰 최대 5개를 읽기만(누르는 건 상품평 탭·정렬·더보기·리뷰 쪽 넘기기, 도움이 돼요·좋아요·신고·구매 금지, 리뷰 쓴 사람 이름 금지) → `POST /api/reviews/agent/syncs/{id}/peers {claim_token, products:[{review_id, reviews:[{rating, text(1000자), option}]}], note}`. 서버는 이 계정·쿠팡 후기에만 저장(리뷰 없는 상품도 읽은 것으로), 요약에 ' · 다른 구매자 리뷰 N개 상품 읽음'을 붙여 done.
  - 이 단계의 실패(`/fail`)·시간 초과는 목록 결과를 살린 채 done + ' · 다른 구매자 리뷰는 읽지 못했어요…'. `peers` 없이 보내는 예전 연결기는 지금처럼 바로 done.
  - **쿠팡 상품 페이지의 리뷰 영역 생김새는 아직 Aside로 확인하지 못했다.** 지시문은 일반적인 설명이고 첫 실행 note를 보고 다듬는다.
  - 후기 상세 [다른 구매자 리뷰 다시 읽기] = `POST /api/reviews/{id}/peers/refresh`: `peer_reviews_at`을 비우고 updated_at을 바꿔(대상 맨 앞) 쿠팡 가져오기를 시작한다(이미 진행 중이면 그 작업에서 읽음). 응답 `{review, started, message}`. 쿠팡·등록 전·상품 번호를 아는 후기만.

## 하루 한 번 자동 가져오기·기간 지남 (2026-11-17, 계약 `docs/tasks/review-daily-sync.md`, DB 0029)
- `review_agent.ensure_daily_sync`: 가져오기 claim 때 맨 먼저. 조건은 계약 그대로(프로필·사용 중·`auto_sync`(행 없으면 켜짐)·쿠팡 가져오기 이력·진행 중 없음·한국 9시 이후·오늘 시작된 가져오기 없음). 등록 대기 후기가 있으면 daily는 queued로 기다린다.
- `/api/reviews/syncs/current`에 `auto_sync`·`daily_sync_hour`·`next_daily_at`, sync에 `trigger`. 목록 화면 가져오기 칸에 '마지막 …(자동) · 다음 자동 …'.
- 사라짐: 연결기 결과의 `complete`(Aside가 JSON에 `complete: true`라고 분명히 답했을 때만 true) + key 못 구한 상품 없음 + 상한 미만일 때만 판정. 대상은 쿠팡 `kind=purchase`이고 상태 `todo·draft·polishing·polished`(`MISSING_STATUSES`). 상태는 바꾸지 않고 `missing_since`만 채우며(처음 사라진 때 유지), 목록에 다시 보이면(complete가 아니어도) 비운다. 메시지 ' · 목록에서 사라짐 N개(…)'(지금 사라져 있는 수), ' · 다시 나타난 N개'.
- 예전 방식(failed + `VANISHED` 문구)은 다음 판정 때 todo + missing_since로 옮기고, 다시 보이면 todo로.
- 사라진 후기는 다른 구매자 리뷰 읽기 대상에서 뺀다.
- 화면: 기본 탭에서 숨기고 '기간 지남' 탭에 모은다(후기 응답의 `vanished`, 서버 `syncs.is_vanished`). 후기 설정에 자동 가져오기 켜기/끄기(`auto_sync`, 보내지 않으면 서버가 그대로 둠).
- 기한: 가져오기 지시문이 목록 화면 안에서만(펼치기·안내) 기한을 찾게 했다. 상세·주문 화면은 열지 않는다.

## 상품 정보 먼저 읽고 쓰기 (2026-11-17 사용자 결정, DB 0028 `product_info`)
후기를 쓸 때 **상품 정보를 먼저 읽고 → 사용자가 입력한 내용을 읽고 → 쓴다.**
- **상품 주소 채우기**: 가져오기 지시문이 [리뷰 작성] 버튼 `data-reference`의 completedOrderVendorItemId(key)와 함께 productId·vendorItemId·deliveryDate를 `product_id`·`vendor_item_id`·`delivery_date`로 돌려준다. 연결기 `sync_item`은 숫자(1~20자리)·날짜(YYYY-MM-DD로 맞춤)만 넘기고, 서버 `review_agent.coupang_urls`가 다시 검증해
  - `review_url` = `https://my.coupang.com/productreview/register?completedOrderVendorItemId=…&productId=…&deliveryDate=…&vendorItemId=…`(네 값이 모두 맞을 때만. Aside가 작성 화면 주소를 직접 줬으면 그 주소)
  - `product_url` = `https://www.coupang.com/vp/products/<productId>`(+ `?vendorItemId=…`가 있으면)
  를 채운다. 이미 있는 후기는 **비어 있는 주소만** 채운다(사용자가 넣은 상품 링크는 그대로). 결과 메시지에 ' · 상품 주소 채움 N개'. 주소가 채워진 후기는 같은 가져오기의 상품 페이지 읽기 대상이 된다.
- **상품 페이지 읽기**(예전 '다른 구매자 리뷰 읽기' 단계): 같은 상품 페이지에서 상품명·주요 특징·소재·크기·구성·사용법 같은 판매자 설명을 1500자 안팎으로 요약해 `product_info`에 넣는다(연결기는 줄마다 주소·연락처를 지우고 2000자까지, 서버도 2000자). 누르는 것은 상세 펼치기·더보기·상품평 탭·정렬·리뷰 쪽 넘기기뿐(구매·장바구니·좋아요·신고 금지). 가격·쿠폰·배송·광고 문구는 적지 않는다. 이미지로만 된 설명은 읽을 수 있는 글자만, 없으면 빈 값(다시 읽을 때 빈 값이면 비운다). `peer_reviews_at`은 '상품 페이지를 읽은 때'. 메시지 끝 ' · 다른 구매자 리뷰 N개 상품 읽음 · 상품 정보 M개 읽음'.
- **첨삭 지시문 순서**(`ai/reviews.py` `build_review_prompt`): 1. 상품 정보(쇼핑몰·상품·옵션·판매자 설명 요약) → 2. 사용자 입력(별점·사용 기간·빠른 체크·사이즈 체감·추천 대상·체형·사진 수, 사용자 초안) → 3. 다른 구매자 리뷰(말투·분량·자주 나오는 항목 참고, 없으면 블로그 문체 샘플) → 사실 규칙·상품 정보 쓰는 법(`PRODUCT_INFO_RULES`, 상품 정보가 있을 때만)·길이(700자 이상)·쇼핑몰 형식.
  - 상품 정보는 상품을 바르게 부르고 사용자 입력과 이어 줄 때만 쓴다(예: '설명에 아치형 깔창이라고 되어 있는데 평발인 저한테 잘 맞았어요'). 사용자가 겪지 않은 효과·수치를 경험처럼 쓰지 않고 판매자 문구를 그대로 옮기지 않는다.
- **화면**: 후기 상세 '내 경험'의 다른 구매자 리뷰 줄 바로 아래에 '읽어 온 상품 정보'(접기, `style_ref.product_info`). 없으면 '상품 정보는 [쿠팡에서 가져오기] 때 읽어 와요'(읽었는데 없으면 이미지로만 된 설명일 수 있다는 안내). 다시 읽기 버튼 이름은 '상품 정보·리뷰 다시 읽기'.
- **아직 확인 못 함**: 쿠팡 상품 페이지(상품 상세·상품평 영역)와 리뷰관리 버튼 `data-reference`의 실제 형식은 Aside로 직접 보지 않았다(2026-11-17 Aside 메모만). 다음 [쿠팡에서 가져오기]의 note·결과 메시지(주소 채움 수, 상품 정보 읽은 수)로 확인하고 지시문을 다듬는다.

## 등록 전 검사·자동 가져오기 시각·첫 상품 페이지 읽기 반영 (2026-11-18, BACKLOG R2·R3·T11·R13)
- **R2 무신사는 직접 등록**: 연결기는 쿠팡만 올린다(`review_agent.PLATFORMS`). 무신사 후기의 `POST /api/reviews/{id}/approve`는 409(안내 문구 `MANUAL_ONLY_MESSAGE`). 대신 `POST /{id}/manual-posted {final_text, title}`(작성 중·확인 대기·실패에서) → posted, post_detail '사용자가 쇼핑몰에 직접 등록함'. 화면은 무신사면 [이대로 등록] 대신 [한줄 요약 복사]·[등록할 글 복사]·[직접 등록했어요]. 예전에 승인돼 대기 중인 무신사 후기는 [등록 취소] 뒤 같은 흐름으로 안내한다.
- **R3 쿠팡은 별점 필수**: approve에서 별점이 없으면 422('별점을 골라 주세요…'). 화면도 입력 칸 별점이 없으면 [이대로 등록]을 막고 이유를 보인다.
- **T11 자동 가져오기 10시**: `DAILY_SYNC_HOUR = 10`(체험단 자동 고르기 9시와 겹치지 않게). 후기 설정 안내는 서버 값(`/api/reviews/settings`의 `daily_sync_hour`)을 쓰고, 목록의 '다음 자동'은 원래 서버의 `next_daily_at`을 쓴다.
- **R13 첫 실제 상품 페이지 읽기(2026-11-18 9시 sync 5)**: 상품 주소 3개 채움, 다른 구매자 리뷰 3개 상품, 상품 정보 3개. Aside 메모와 반영:
  - 상세 설명이 대부분 이미지라 Aside가 이미지 속 글자를 읽어 요약했다(지시문 그대로 둠).
  - 사진형 리뷰는 text가 비었다. 글 없는 리뷰는 연결기(`peer_review`)·서버(`_clean_peer`)·첨삭 샘플(`peer_texts`) 세 곳에서 이미 빠진다. 지시문에 '글 없이 사진·별점만 있는 리뷰는 건너뛰고 글 있는 리뷰로 채우기'를 더했다.
  - 여러 기종 공통 상품은 리뷰 옵션이 제각각이다. 첨삭 샘플 머리에 `(별 N · 옵션: …)`을 붙이고(자주 나오는 항목 세기에는 옵션을 넣지 않음), `PEER_SAMPLE_RULES`에 '옵션이 이 사용자 옵션과 다르면 기종·색·사이즈·구성 이야기는 참고하지 않는다'를 넣었다. 연결기 지시문도 option을 빠뜨리지 말게 했다.

## 쿠팡 로그인 상태 (2026-11-18, 계약 `docs/tasks/login-state.md` 후기 1~4, BACKLOG R5·R6)
- **상태 보고**(`logins.report(owner, COUPANG, …)`):
  - 가져오기 결과를 받으면 True(리뷰관리 목록을 읽음).
  - 가져오기 `/fail`의 `login: false`면 False. 연결기는 Aside가 `blocked`(지시문상 로그인·본인 인증·보안 문자 화면일 때만)로 답하면 false를 보낸다. 실행 실패·시간 초과·해석 실패는 `login` 없이 보내 상태를 바꾸지 않는다.
  - 등록 결과: posted·not_found면 True. blocked이면서 `login: false`(Aside 답의 `login_required: true`)면 False. 상품 페이지 읽기는 로그인이 필요 없어 보고하지 않는다.
- **멈춤**(쿠팡이 `lost`인 동안):
  - `ensure_daily_sync`가 그 계정의 자동 가져오기를 만들지 않는다. `/syncs/current`의 `next_daily_at`은 null, `coupang_login`은 lost.
  - 등록 claim은 그 계정의 승인 후기를 건너뛴다(`lost_owners()`). 하나씩 실패시키지 않고 approved로 기다린다.
  - 가져오기 줄의 '등록 대기 먼저'(`waiting_clause`)도 그 후기를 세지 않는다. 그래서 로그인 확인·수동 가져오기는 막히지 않는다.
  - 등록 중 로그인 화면이 나오면 failed 대신 approved로 되돌리고 error는 `LOGIN_WAIT_MESSAGE`. [등록하기] 전이라 쓴 것이 없다.
  - 수동 [쿠팡에서 가져오기]는 그대로 된다(성공하면 다시 확인된다).
- **[다시 로그인했어요]** = `POST /api/reviews/syncs/login-check`:
  - `trigger="login_check"` 가져오기 행을 만든다(진행 중인 쿠팡 작업이 있으면 409). 연결기는 claim의 `check: true`를 보고 `run_login_check`를 실행한다(3분, 리뷰관리를 열어 보기만, 로그인 버튼·입력 금지). 결과는 `POST /api/reviews/agent/syncs/{id}/login {logged_in, note}`로 보낸다.
  - true면 ok로 바꾼다. 멈춘 등록은 다음 claim이 이어 맡는다. 오늘 자동 시각(10시)이 지났고 오늘 끝난·진행 중인 가져오기가 없으면 자동 가져오기를 바로 하나 만든다(`_resume_today`). false면 lost 그대로 두고 확인 작업은 failed.
  - 확인 작업은 '오늘 가져옴'(`_synced_today`)과 '가져오기를 해 본 계정'(`_ever_synced`)에 세지 않는다. `/result`로 목록 결과를 보내도 반영하지 않는다.
- **알림**(`logins.notify_user`):
  - 자동 가져오기에서 새 상품이 생기면 '쿠팡 리뷰 쓸 상품 N개가 새로 생겼어요'를 한 번 보낸다.
  - 자동 가져오기가 실패하면 이유를 보낸다(로그인 풀림이면 공통 모듈의 풀림 알림만, 응답 없음 정리 포함). 수동 가져오기는 알리지 않는다.
- **화면**:
  - 후기 목록 위에 풀림 안내와 [다시 로그인했어요]를 보여 주고, 확인 작업 진행·결과를 가져오기 칸에 표시한다.
  - 후기 상세의 등록 대기에는 '쿠팡 로그인을 기다려요'를 보여 준다(`/api/logins`의 lost).


## 무신사 체험단 후기 (2026-11-27, 계약 `docs/tasks/musinsa-trial-review.md` '후기 담당')
- `POST /api/reviews/from-trial/{trial_id}`: 내 무신사 체험단이면 연결된 가장 최근 후기를 열거나(200, `created: false`) `platform=musinsa`·`kind=trial`·`status=todo`로 새로 만든다(201). 상품명은 체험단 제목, 옵션은 `options`의 첫 옵션, `answers.survey`는 의류 기본 두 질문(`MUSINSA_SURVEY_DEFAULT`). 남의 것 404, 무신사가 아니면 409.
- 첨삭(`ai/reviews.py`의 `build_musinsa_trial_prompt`, musinsa+trial일 때만): 200~500자(문구 포함, 목표 300~450), 한줄 요약 없음, 끝에 `체험단으로 제품을 제공받아 작성했어요.`(예전 긴 문구는 바꿔 끼움), 구성 좋았던 점 → 써 보니(만족도 고른 칸과 맞게) → 나만의 팁(있을 때만) → 한 줄 추천, 도용 금지를 따로 강조. 200자 미만이면 한 번 보강, 500자 넘으면 `clip_sentences`로 문장 끝에서 자른다. 쿠팡·무신사 일반 구매 후기 지시문은 그대로.
- `answers.survey`(질문·양 끝 이름·step 1~5)와 `answers.tip`(500자까지)을 서버가 검사해 저장한다. `ReviewOut.trial`에 연결된 체험단의 마감(`review_due_at`, 없으면 받은 날+10일)을 실어 화면 머리에 D-day로 보인다.
- 화면(`/reviews/[id]`): 입력은 별점·만족도 동그라미·빠른 체크·나만의 팁·메모, 사진 올리기는 숨기고 안내만. 결과는 무신사 화면 순서(별점 → 만족도 '왼쪽에서 k번째' → 본문 `n/500`(200 미만·500 초과 빨강)·[본문 복사] → 사진 안내 → 동의 1개), [무신사에서 열기](PC 당첨 탭 주소, 휴대폰 `musinsaad://web?link=`), [직접 등록했어요].
- [직접 등록했어요]는 연결된 체험단이 선정·받음이면 `posted`로 바꾼다. 등록·사진·동의는 사람이 한다(연결기 자동 등록 없음, BACKLOG R2).


## 규칙 표·자동 가져오기 조건·할 수 있는 일 (2026-12-03, `docs/audit/refactor-2026-12-02.md` 후기 1·5·6·7번)
- **규칙 표**: 쿠팡 구매·쿠팡 체험단·무신사 구매·무신사 체험단의 차이는 `backend/app/reviews/rules.py`의 `ReviewRules` 표 한 곳에만 있다(대신 등록 `agent_post`, 별점 필수 `rating_required`, 한줄 요약 `title_max`(0이면 칸 없음), 무상 제공 문구 `notice`, 글자 수 `text_min`·`target_min`·`target_max`·`text_max`, 칸이 정해진 후기 `fixed_box`, 후기 틀 `form`, 체형 정보 `body_info`, 가져오기 `sync`, 다른 구매자 리뷰 `peers`, 입력 칸 `fields`·`survey_default`·`tip_max`·`draft_help_chars`). 쇼핑몰 규칙이 바뀌면 이 표만 고친다.
  - 서버: 첨삭 지시문·결과 정리(`ai/reviews.py`), 승인·다른 구매자 리뷰 다시 읽기(`api.py`), 연결기가 올리는 쇼핑몰·가져오기 쇼핑몰(`agent_api.PLATFORMS`·`syncs.SYNC_PLATFORMS`), 체형 정보(`polishing.py`)가 이 표를 본다. 지시문의 문장은 `ai/reviews.py`에 그대로 있고 숫자·문구만 표에서 가져간다.
  - 화면: 후기 응답의 `rules`(표의 한 줄 그대로)와 `GET /api/reviews/rules`(표 전체, 새 후기 화면용)를 쓴다. 화면에는 글자 수·문구 상수와 쇼핑몰·종류 분기를 두지 않는다(쇼핑몰별 보기 글·질문 목록만 화면에 있다).
  - **지시문은 한 글자도 바뀌면 안 된다**: `backend/tests/test_review_prompts.py`가 네 경우 × 입력 4가지의 지시문 전체를 `tests/review_prompts/*.txt`와 비교한다. 지시문을 일부러 바꿀 때만 `REVIEW_PROMPTS_WRITE=1`로 다시 만들고 바뀐 줄을 읽는다. 표의 값은 `test_review_rules.py`가 지킨다.
- **자동 가져오기 조건**: '이 계정이 하루 한 번 자동 가져오기를 하는가'는 `daily.daily_sync_eligible(session, user)` 하나(프로필 + 사용 중 + 자동 켜짐 + 가져온 적 있음 + 쿠팡 로그인 안 풀림). 화면 안내(`next_daily_sync_at`), 만들기(`ensure_daily_sync`), 로그인 뒤 이어 만들기(`_resume_today`)가 이것만 본다. 가져오기 작업 만들기는 `syncs._new_sync` 하나(수동·자동·로그인 확인).
- **할 수 있는 일**: 후기 응답의 `can_edit`·`can_polish`·`can_approve`·`can_refresh_peers`(서버의 `EDITABLE`·`POLISHABLE`·`APPROVABLE`·`PEER_STATUSES`). 화면은 상태 묶음을 따로 두지 않는다.
- **그 밖에 서버가 내려주는 값**(2026-12-03, 프런트 복사본을 없앰): 후기 응답의 `vanished`(기간 지남), 규칙의 `max_photos`·`draft_min`·`final_max`(사진 수·첨삭 최소 초안·등록할 글 길이, 쇼핑몰과 상관없이 같음), 가져오기 응답의 `peer_stage`(다른 구매자 리뷰를 읽는 단계). 화면은 상태·문구를 글자로 비교하지 않는다.
- **가져오기 만들기**: 사용자가 누른 가져오기([쿠팡에서 가져오기]·[다시 로그인했어요]·[다른 구매자 리뷰 다시 읽기])는 `syncs.start_user_sync` 하나로 만든다(만들 수 없으면 `SyncRefused`, 라우트가 409로 바꿈). 하루 한 번 자동은 `daily.py`.
- **후기 사진 파일 경로**: `reviews/photos.py`의 `photo_path` 하나(API·연결기 내려받기·워커). 후기 사진 표에는 `faces_found` 칸이 없어 블로그의 `images.display_path`를 쓰지 못한다.
