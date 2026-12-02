# 작업: 인스타 카드뉴스 모음 (2026-11-15)

## 사용자 결정
- 맛집 글 N개를 골라 **모음**을 만들고, 모음 하나로 **인스타 카드뉴스(캐러셀) + 캡션**을 만든다. 네이버 모음 글은 만들지 않는다.
- 데이터는 **A안**: 기존 글(가게 1곳 = 글 1편)을 묶는다. 하루 코스처럼 글 하나에 가게 여러 곳을 처음부터 넣는 B안은 글이 쌓인 뒤 검토.
- 인스타 업로드는 **직접**(카드 이미지 여러 장 공유 + 캡션 복사 → 인스타 앱). Instagram Graph API 자동 게시는 나중에 검토. 비공식 로그인 자동화는 하지 않는다.
- 디자인 참고: 아이즈매거진, 뉴뉴 같은 **매거진 카드뉴스 느낌**. 로고, 매체 이름, 고유 디자인을 베끼지 않고 분위기만 가져온다.
- 대표 이미지와 같은 원칙: 가게를 부르는 큰 글씨는 **가게 이름**(AI가 바꾸지 않음). AI는 한 줄 소개, 추천 메뉴, 표지 문구, 캡션만 쓴다. 메모·가게 정보·본문에 없는 사실은 지어내지 않는다.

## 카드 구성 (세로 4:5, 1080×1350 JPEG)
1. 표지: `kicker`(작은 머리말, 예: 지역) + `title`(주제, 예: "디저트 맛집 3곳") + `subtitle`(선택). 배경은 고른 가게 사진들.
2. 가게마다 1장(최대 8곳): 고른 사진 1장 + 가게 이름 + 한 줄 + 추천 메뉴 + 별점(맛, 매긴 경우) + 동네(주소에서 시/구/동 정도).
3. 마무리(선택): 한 줄(예: "자세한 후기는 블로그에서") + 가게 목록.
- 표지 + 8곳 + 마무리 = 최대 10장.

## 계약 (이름·형식 고정)

### DB (백엔드, 마이그레이션 0010)
- `collections`: id, title String(100)(사용자가 적은 주제), status String(20)(`queued`/`generating`/`draft`/`failed`, posts와 같은 뜻), error Text, cards JSON(아래 형식, 비어 있으면 {}), caption Text, hashtags JSON(list[str]), card_style String(40) 기본 "", created_at, updated_at.
- `collection_items`: id, collection_id(FK CASCADE, index), post_id(FK posts.id CASCADE), position int, photo_id int nullable(카드에 쓸 사진, photos.id. 비면 그 글의 첫 사진).
- 글이 지워지면 그 항목도 사라진다.

### cards JSON 형식
```json
{
  "cover": {"kicker": "구미 송정동", "title": "디저트 맛집 3곳", "subtitle": ""},
  "items": [{"post_id": 2, "line": "앙버터는 따로 주문 필수", "menu": "고구마 · 앙버터"}],
  "outro": {"line": "자세한 후기는 블로그에서", "show": true}
}
```
- 글자 수 기준: kicker 12자, title 16자, subtitle 24자, line 24자, menu 20자, outro.line 24자 이내.
- 가게 이름, 별점, 동네는 cards에 넣지 않는다. 렌더링할 때 그 글의 `store_name`(없으면 `place`), `rating_taste`, `store_address`에서 가져온다.
  - 모음 응답의 항목마다 `area`(카드에 찍히는 동네, `short_area(store_address)`)를 내려 준다(2026-12-03). 편집 화면은 주소를 따로 해석하지 않고 이 값을 보여 준다.
  - 서명과 카드 입력은 `collections_api._store_picks` 한 곳에서 메인 사진·메뉴 사진·이름·동네·별점·이름표를 고른다(한쪽만 바꾸지 않는다).

### API (백엔드, `routes.py`/`schemas.py`)
- `POST /api/collections` `{title, post_ids: int[] (1~8개, 순서대로)}` → 201 CollectionOut, status queued(워커가 문구를 만든다).
- `GET /api/collections` → CollectionOut 목록(최신순).
- `GET /api/collections/{id}` → CollectionOut.
- `PATCH /api/collections/{id}` `{title?, cards?, caption?, hashtags?, items?: [{post_id, photo_id?}] (새 순서), base_updated_at?}` → CollectionOut. draft에서만. base_updated_at 규칙은 posts와 같다(다르면 409).
- `POST /api/collections/{id}/regenerate` `{base_updated_at?}` → queued로(draft/failed에서).
- `POST /api/collections/{id}/cancel` → posts의 cancel과 같은 규칙.
- `POST /api/collections/{id}/manual` → AI 없이 직접 쓰기(2026-11-18, BACKLOG C3, `docs/tasks/login-state.md`). queued·generating·failed에서 draft로. 문구가 없으면 빈 문구(표지 제목 = 모음 주제, 가게 한 줄·추천 메뉴 빈 값, 마무리 켬)와 브랜드 고정 해시태그·캡션 끝 문구만, 문구가 있으면(다시 만들기 대기) 그대로. 남은 글이 없으면 409. 작성 중이던 AI 결과는 워커가 상태를 보고 버린다. 화면은 대기(멈춤·오래 걸림·Codex 풀림)와 실패 칸에 버튼을 두고, 카드뉴스 목록·새 카드뉴스·상세 화면 위에 `/api/logins`의 Codex 풀림 안내(`CodexLoginNotice`)를 보여 준다. `apply_brand`는 `insta_brand.py`로 옮겼다(`worker.apply_brand` 이름은 남김).
- `DELETE /api/collections/{id}` → 204(generating이면 409). 카드 이미지 폴더도 지운다.
- `POST /api/collections/{id}/render` `{style: "random", previous_style: "", seed: int|null}` → `{"cards": [{"index": 0, "kind": "cover"|"item"|"outro", "url": "/api/collections/{id}/cards/0?v=..."}], "style": id, "style_label": 이름}`. draft에서만. 결과는 업로드 볼륨 `collections/{id}/card-{index}.jpg`에 저장, 이전 파일은 지운다. `card_style` 갱신.
  - 카드 서명(2026-11-18, BACKLOG C1·C2, DB 0030): 만들 때 카드에 그리는 내용(표지·마무리 문구, 가게 순서, 가게 이름·동네·별점, 메인·메뉴 사진과 얼굴 가리기, 한 줄·추천 메뉴·이름표, 회차, 스타일)의 sha256을 `cards_signature`에, 장수를 `cards_count`, 만든 때를 `cards_rendered_at`에 남긴다. 캡션·해시태그·브랜드는 넣지 않는다. 카드 만들기는 `updated_at`을 바꾸지 않는다(다른 기기 저장이 409가 되지 않게).
  - 모음 응답 `cards_count`·`cards_stale`(지금 서명 ≠ 저장 서명)·`cards_signed`·`cards_rendered_at`. 화면은 이 값만으로 카드 목록과 '다시 만들어 주세요'를 보여 준다(예전 기기별 localStorage 기록은 없앰). `publish`는 카드 0장이면 "카드를 먼저 만들어 주세요", 예전 카드면 409 "카드를 만든 뒤 내용이 바뀌었어요. 카드를 다시 만들어 주세요".
  - 서명 전에 만든 예전 카드(`cards_signature` 빈 값): 장수는 `card-*.jpg` 파일 수, `cards_stale=false`, `cards_signed=false`(화면은 "다시 만들면 정확해요" 안내, 올림 완료는 막지 않음).
- `GET /api/collections/{id}/cards/{index}` → JPEG(없으면 404).
- `GET /api/cards/styles` → `[{"id":"random","label":"랜덤"}, ...cards.STYLES]`.
- CollectionOut: `{id, title, status, error, cards, caption, hashtags, card_style, created_at, updated_at, items: [{post_id, position, photo_id, store_name, place, rating_taste, store_address, photos: [{id, url}]}]}` (photos는 그 글의 사진 전부, 카드 사진 고르기용).

### 워커와 AI (AI 글 품질)
- 워커는 대기 글(posts)을 먼저 처리하고, 없으면 대기 모음(collections)을 처리한다. 취소·삭제 확인, Codex 로그인/한도 일시 정지, heartbeat는 글과 같은 방식.
- 제공자 메서드 `collect(request: CollectionRequest) -> CollectionDraft`. 입력: 주제(title), 가게마다 {post_id, 가게 이름, 동네, 메모(감상/강조/사진별 메모), 본문(서식 표시 제거, 앞 1200자), 별점}. 출력: cards(위 형식), caption, hashtags(5~15개, '#' 없이). **사진은 보내지 않는다**(글자만, 사용량 절약). fake 제공자도 구현.
- 캡션: 첫 줄 훅 1줄, 가게마다 이모지 하나 + 가게 이름 + 한 줄, 마지막에 저장/공유 유도 한 줄. 과장, 광고 문구 금지.
- 렌더러 `backend/app/cards.py`:
  - `STYLES: dict[str, str]` (예: "editorial" 매거진 지면, "fullbleed" 사진 꽉 채움 + 아래 글, "frame" 흰 테두리 미니멀 등 3~4종)
  - `render_cards(collection: CardDeck, style="random", previous_style="", seed=None, font_path="") -> tuple[list[tuple[str, bytes]], str]` — (kind, JPEG) 목록과 실제 스타일. `CardDeck`은 cards.py에 정의하는 dataclass(표지/가게별(사진 경로, 가게 이름, 동네, 별점, line, menu)/마무리).
  - 글꼴: Docker에 있는 나눔명조(매거진 제목), 나눔스퀘어, Black Han Sans, Do Hyeon 등. 없으면 find_font로 대체.
  - 모든 카드가 같은 스타일로 통일된 한 세트처럼 보여야 한다(쪽 번호 "02 / 05" 같은 매거진 요소 환영).

### 화면 (UI/UX)
- 목록(`/`)에 "모음 만들기": 글을 여러 개 골라(사진 있고 store_name이나 place가 있는 글) 순서 정하고 주제 입력 → 생성.
- 새 페이지 `/collections`(모음 목록), `/collections/[id]`(모음 화면). 상단 막대에 "모음" 이동.
- 모음 화면: 생성 대기·작성 중·실패 표시(글 화면과 같은 방식), 카드 문구 편집(표지, 가게별 line/menu, 마무리), 가게 순서 바꾸기, 가게별 카드 사진 고르기, 캡션·해시태그 편집, "카드 만들기"(스타일 칩 + 다른 스타일로 다시 만들기), 카드 미리보기(가로 넘김), "카드 N장 한 번에 공유", 캡션 복사(해시태그 포함), 인스타 올리기 순서 체크(카드 저장/공유 → 캡션 복사 → 인스타 앱에서 게시).
- 문구를 고치면 카드는 다시 만들어야 한다는 표시.

## 2차: 매거진 사진 스타일 붙이기 (2026-11-15)

사용자 결정: 카드는 사진을 꽉 채우고 흰 글씨, 카드마다 배치를 바꾸는 "매거진 사진"(`magazine`) 스타일을 기본으로. 통일감은 글꼴·흰 글씨·포인트 색 하나·계정 이름·쪽 번호·회차로 잡는다.

### 계약 (이름·형식 고정)
**브랜드 설정 (백엔드, 마이그레이션 0011)**
- 테이블 `insta_brand`(한 줄, id=1): handle String(40) 기본 ""(예 "@yourmagazine", 비면 카드에 안 찍힘), accent String(7) 기본 "#F5BA28"(머스터드), default_style String(40) 기본 "magazine", next_issue int 기본 1, fixed_hashtags JSON 기본 [], caption_footer Text 기본 "".
- `GET /api/insta/brand` → 위 필드 JSON(행이 없으면 기본값). `PUT /api/insta/brand` 같은 형식(부분 아님, 전체) → 저장 후 같은 JSON. 검증: accent는 `#RRGGBB`, default_style은 cards.STYLES의 id, next_issue 1 이상, 해시태그 정리 규칙은 모음과 같다(최대 10개).
- 모음을 만들 때 `collections.issue`(int, nullable)에 next_issue를 넣고 next_issue를 1 올린다(같은 트랜잭션). PATCH로 issue를 고칠 수 있다(1 이상 또는 null).

**가게별 메뉴 사진 (백엔드)**
- `collection_items.extra_photo_ids` JSON 기본 [] — 그 글의 사진 id 최대 3개, 중복 금지, photo_id(메인)와 같으면 안 됨.
- PATCH의 `items: [{post_id, photo_id?, extra_photo_ids?}]`.
- cards JSON의 items 항목에 선택 필드 `menu_labels: list[str]`(최대 3개, 각 12자, 메뉴 사진 순서와 짝).
- CollectionOut: `issue` 추가, items[]에 `extra_photo_ids`, items[].photos[]에 `note`(사진별 메모) 추가.

**렌더링 연결 (백엔드 → cards.py)**
- `CardDeck.handle` = 브랜드 handle, `issue` = str(collection.issue) 또는 "", `accent` = 브랜드 accent를 (r,g,b)로.
- `CardStore.extra_photos` = extra_photo_ids 사진 경로, `menu_labels` = cards 항목의 menu_labels가 있으면 그것, 없으면 메뉴 사진들의 사진별 메모(빈 건 빼지 말고 "" 유지), 그것도 없으면 빈 목록(렌더러가 추천 메뉴를 나눠 씀).
- render 요청의 style 기본값은 브랜드 default_style(요청이 "random"이면 지금처럼 랜덤).

**렌더러 다듬기 (AI 글 품질, cards.py)**
- handle이 ""이면 계정 이름을 그리지 않는다(임시 `@yourmagazine` 대체 제거). issue가 ""이면 회차 표시를 뺀다.
- 큰 번호 배치: 밝은 사진에서도 보이게(외곽선이나 그림자, 사진 밝기에 따라 조절).
- 설명선 배치: 무작위 지점을 가리키는 선을 없애고 동그란 메뉴 사진 + 이름표만.
- 표지 배치 3종 이상(예: 큰 제목 아래/위, 가게 사진 3장 콜라주 표지, 큰 회차 번호 표지), 마무리 2종 이상. seed로 고른다.

**캡션 (AI 글 품질, worker)**
- 모음 문구를 저장할 때 브랜드 fixed_hashtags를 해시태그 앞에 합치고(중복 제거, 전체 30개 이내), caption_footer가 있으면 캡션 끝에 빈 줄 하나 두고 붙인다.

**화면 (UI/UX)**
- `/collections/settings`(카드뉴스 설정, 카드뉴스 목록 머리의 [카드뉴스 설정] 버튼으로 들어감. 2026-11-17 `/style`에서 옮김)의 "인스타 브랜드" 칸: 계정 이름, 포인트 색(색 고르기 + 머스터드/코랄/살구 바로 고르기), 기본 카드 스타일, 다음 회차 번호, 고정 해시태그, 캡션 끝 고정 문구.
- 모음 화면: 가게마다 메인 사진 1장 + 메뉴 사진 최대 3장 고르기, 메뉴 이름표 칸(사진별 메모로 미리 채움), 회차 번호 표시·수정, 스타일 칩 기본값은 브랜드 default_style.

## 3차: 한 묶음 디자인 통일 (2026-11-17)

사용자 요청: 다시 만들면 1장과 2장이 서로 안 맞는다(1장보다 2장 숫자가 갑자기 커지는 등). 한 묶음은 표지 → 내용 1~N → 마무리(전체 정리 + 블로그 안내) 흐름이고, 묶음 안에서는 디자인이 통일되어야 하며 다시 만들 때 바뀌는 것도 그 범주 안에서만.

**원인**: 내용 장마다 배치를 따로 무작위로 골랐고(같은 배치 연속 금지까지 있었음, 매거진 사진은 한 장만 큰 번호 560px), 가게 이름·소개 글자 크기를 장마다 그 가게 문구 길이에 맞춰 따로 줄였으며, 메뉴 사진 모양·정렬·자르는 자리도 장마다 무작위였다.

**규칙 (cards.py)**
- `TOKENS[style]`: 스타일 디자인 규칙. 여백 `m`, 머리줄 `head_y`, 크기 단계(`small` 머리말·쪽 번호, `num` 내용 번호, `name`/`line`/`menu` (최대, 최소, 줄 수), `title`/`sub` 표지, `head` 마무리 제목, `list` 마무리 목록), 줄 간격 `lead_*`, 자간 `track_*`(큰 글씨만 살짝 좁힘), 간격 `gap_*`. 표지·내용·마무리와 같은 스타일의 모든 변형이 이 값만 쓴다. 본문(한 줄 소개) 최소 28px.
- 덱 단위 맞춤: `_deck_fit`은 묶음의 모든 가게 문구가 들어가는 가장 큰 크기 하나를 정해 모든 내용 장에 쓴다. `_deck_height`는 글자 묶음 자리를 가장 긴 가게에 맞춰 사진 틀과 글자 시작선이 모든 장에서 같게 한다(동네가 없는 가게도 그 줄 자리를 비워 둠).
- 역할 고정: 표지 1장 / 내용(가게마다 1장, 같은 틀 반복, 쪽 번호 `NN / 전체`) / 마무리 1장. 마무리는 모든 스타일이 "한눈에 보기" 정리 제목(표지 제목) + 가게 목록 + 아래 블로그 안내(`outro.line`, 비면 "자세한 후기는 블로그에서", 끝에 →).
- 다시 만들기 변형은 묶음 단위: 내용 장 배치(`ctx.plan`, 모든 장 같음)와 세부(정렬, 좌우, 여백, 머리줄, 메뉴 사진 모양·자리·기울기, 나누는 선, 큰 번호 쪽, 확대 자르기 자리 = `ctx.variant`)를 렌더 전에 한 번 고른다. 내용 장을 그리는 동안에는 무작위를 쓰지 않는다(테스트로 확인). 메뉴 사진 배치(두 장, 콜라주, 동그란 메뉴 사진)는 모든 가게에 메뉴 사진이 있을 때만 후보.
- 카드 문구 지시문: `outro.line`은 블로그 안내 한 줄로만(정리 문장·가게 이름 금지).

**스타일별 다듬기**
- 매거진 지면: 여백 80, 머리줄 선 1px, 명조 제목 자간 -3.5%, 본문 명조 행간 1.45, 번호 옆 가는 선, 포인트 막대 56×5. 세로 한쪽 사진 배치의 좌우는 묶음 전체가 같다.
- 사진 꽉 채움: 번호 60, 이름 108~56, 표지·마무리의 오른쪽 아래 안내 줄 자리·크기 통일, 마무리에 정리 제목 + 막대.
- 흰 테두리: 여백 88/104/120, 이름 64~40, 마무리 제목 64·목록 38로 키움, 아래 줄은 머리말(표지·내용)과 블로그 안내(마무리)로 같은 자리.
- 컬러 블록: 큰 번호 156px를 모든 배치에서 같은 크기로(예전 130/150/230), 마무리 아래에 블로그 안내 알약.
- 매거진 사진: 내용 장 배치 하나를 반복(큰 번호 배치면 모든 장에 큰 번호 520px), 이름 최대 112로 통일(예전 배치마다 100~124), 메뉴 사진 크기는 묶음에서 가장 많은 메뉴 사진 수에 맞춤, 마무리는 정리 제목 + 목록/바둑판 + 블로그 안내.

## 홈 요약 (2026-11-17)

- `GET /api/home/cards` → `HomeSummary`(docs/tasks/home.md). 로그인 사용자 자기 것만. stats: 완성(draft) · 올림 완료(published) · 쓰는 중(queued/generating), href는 `/collections?tab=done|published|working`. todos: 실패(priority 15, "다시 만들기", detail은 오류 첫 줄 60자)가 먼저, 완성됐는데 안 올린 것(priority 25, "올리러 가기"), 각각 최근 수정 순, 합쳐 최대 5개.
- 카드뉴스 목록은 주소의 `?tab=`이 기억된 탭보다 먼저다.
