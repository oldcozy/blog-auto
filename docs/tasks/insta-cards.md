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

### API (백엔드, `routes.py`/`schemas.py`)
- `POST /api/collections` `{title, post_ids: int[] (1~8개, 순서대로)}` → 201 CollectionOut, status queued(워커가 문구를 만든다).
- `GET /api/collections` → CollectionOut 목록(최신순).
- `GET /api/collections/{id}` → CollectionOut.
- `PATCH /api/collections/{id}` `{title?, cards?, caption?, hashtags?, items?: [{post_id, photo_id?}] (새 순서), base_updated_at?}` → CollectionOut. draft에서만. base_updated_at 규칙은 posts와 같다(다르면 409).
- `POST /api/collections/{id}/regenerate` `{base_updated_at?}` → queued로(draft/failed에서).
- `POST /api/collections/{id}/cancel` → posts의 cancel과 같은 규칙.
- `DELETE /api/collections/{id}` → 204(generating이면 409). 카드 이미지 폴더도 지운다.
- `POST /api/collections/{id}/render` `{style: "random", previous_style: "", seed: int|null}` → `{"cards": [{"index": 0, "kind": "cover"|"item"|"outro", "url": "/api/collections/{id}/cards/0?v=..."}], "style": id, "style_label": 이름}`. draft에서만. 결과는 업로드 볼륨 `collections/{id}/card-{index}.jpg`에 저장, 이전 파일은 지운다. `card_style` 갱신.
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
- `/style` 화면 아래에 "인스타 브랜드" 칸: 계정 이름, 포인트 색(색 고르기 + 머스터드/코랄/살구 바로 고르기), 기본 카드 스타일, 다음 회차 번호, 고정 해시태그, 캡션 끝 고정 문구.
- 모음 화면: 가게마다 메인 사진 1장 + 메뉴 사진 최대 3장 고르기, 메뉴 이름표 칸(사진별 메모로 미리 채움), 회차 번호 표시·수정, 스타일 칩 기본값은 브랜드 default_style.
