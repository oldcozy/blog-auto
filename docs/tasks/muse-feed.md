# 뮤즈 피드 계약 (뮤즈로 영상 만들기 1단계)

2026-12-12 사용자 요청. 사용자가 고른 블로그 글만 **Meta Muse**(사용자의 개인 AI 에이전트)가 주기적으로 읽어 가서 영상을 만든다.
Muse는 바깥에서 부를 API가 없고, 대신 주소를 주기적으로 읽을 수 있다. 그래서 써봄이 **읽기 전용 피드 주소**를 열어 둔다.
클립의 "지어낸 장면 금지"(`docs/tasks/clips.md` 12-03 결정)는 뮤즈 연동에 한해 풀었다(사용자 결정). 전체 설계는 infra(확정안), 써봄 세부는 이 문서.

코드: `backend/app/muse.py`(API·피드·서명·제한), 표 `muse_requests`·`muse_feed_tokens`(리비전 0042), 로그 가리기 `backend/app/logging_config.py`,
화면 `frontend/components/MusePanel.tsx`(글 화면)·`MuseConnect.tsx`(계정 화면), 시험 `backend/tests/test_muse_feed.py`.

## 흐름
1. 계정 화면 **"뮤즈 연결"** 에서 [피드 주소 만들기] → `https://sseobom.oldcozy.com/api/muse/feed/<열쇠>`가 **한 번만** 보인다. 복사해 뮤즈에 알려 준다(아래 지시 예시).
2. 글 화면(내 글, 초안·승인·발행)에서 **"뮤즈로 보내기"**(메모 200자까지 선택) → 요청이 `waiting`.
3. 뮤즈가 피드를 읽으면 그 요청이 피드에 한 번 나오고 `taken`이 된다(글 화면: "뮤즈가 가져감 · 시각").
4. 다시 가져가게 하려면 [다시 보내기](`taken` → `waiting`). 그만두려면 [취소](`cancelled`, 사진 주소도 바로 막힘).
5. 2단계(예정): 뮤즈가 만든 영상을 받아 `done`으로 바꾸는 길. 1단계에는 없다.

## 상태
| 상태 | 뜻 |
|---|---|
| `waiting` | 보냄, 뮤즈가 아직 안 가져감. 피드에 나온다 |
| `taken` | 피드로 내보냄(`taken_at`). 다시 나오지 않는다. 사진 주소는 열려 있다 |
| `done` | 2단계용(1단계에서는 만들지 않음) |
| `cancelled` | 사용자가 취소. 사진 주소도 막힌다 |

한 글에 `waiting`/`taken`은 하나만이다(두 번 보내면 409). 글을 지우면 요청도 지운다.

## 경로
로그인 필요(일반 쿠키 인증):
- `GET /api/posts/{id}/muse` → `{request: {id, post_id, status, note, created_at, taken_at, updated_at} | null}`(이 글의 가장 최근 요청)
- `POST /api/posts/{id}/muse` `{note}` → 201. 자기 글만(남의 글 403), 본문 없는 글 400, 이미 열린 요청 409
- `POST /api/muse/requests/{id}/cancel`(waiting·taken만) / `POST /api/muse/requests/{id}/resend`(taken만 → waiting)
- `GET /api/muse/token` → `{exists, enabled, created_at, last_read_at}`(열쇠 원문은 없다)
- `POST /api/muse/token` → 만들기·바꾸기. 응답에만 `token`, `feed_path`가 한 번 들어 있다. 바꾸면 옛 열쇠와 옛 사진 주소가 바로 막힌다
- `DELETE /api/muse/token` → 끄기

로그인 없이 여는 경로는 **딱 둘**(미들웨어 예외는 이 두 접두사뿐. `/api/muse/token`·`/api/muse/feedx` 등은 쿠키 없으면 401):
- `GET /api/muse/feed/{열쇠}`
- `GET /api/muse/photo/{사진 id}.{만료 unix}.{서명}`

### 피드 응답 예
```json
{
  "items": [
    {
      "id": 12,
      "title": "구미 칼국수 바다칼국수 | 시원한 국물",
      "body_text": "첫 방문\n바지락이 가득한 칼국수예요.\n국물이 시원해요",
      "place": "구미 칼국수",
      "store_name": "바다칼국수",
      "store_address": "경북 구미시 1번길",
      "photos": [{"url": "https://sseobom.oldcozy.com/api/muse/photo/31.1765700000.<서명>"}],
      "request_note": "30초 안으로",
      "created_at": "2026-12-12T06:00:00+00:00"
    }
  ]
}
```
- `id`는 요청 id. 항목 키는 정확히 위 9개다. 계정 이름·아이디, 사용자 메모(감상·강조할 점·방향), 전화번호, 파일 경로, 다른 글은 넣지 않는다.
- `body_text`는 본문 서식 표시(`## `, `[사진N]`, `[가게정보]`, `[지도]`, `:::…`, `**`, `==`, `{색:…}`, `>`)를 걷어 낸 일반 글.
- `photos`는 글 사진 순서. 주소 앞부분은 `PUBLIC_BASE_URL`(없으면 요청 주소).
- 응답 헤더 `Cache-Control: no-store`, `X-Robots-Tag: noindex`. 열쇠의 `last_read_at`을 남긴다.

## 보안 규칙
- 열쇠는 `secrets.token_urlsafe(32)`. DB에는 sha256 hex만 저장한다. 원문은 만들기·바꾸기 응답에서 한 번만.
- 피드는 열쇠 해시로 계정을 찾고 **그 계정 글의 waiting 요청만** 낸다(글 주인 = 열쇠 주인을 한 번 더 확인). 꺼진 열쇠·바뀐 열쇠·없는 열쇠·사용 중지 계정은 모두 같은 404.
- 사진 서명: HMAC-SHA256, 키는 `SESSION_SECRET`에서 `muse-photo` 용도로 만들고 열쇠 해시를 섞는다(열쇠를 바꾸면 옛 사진 주소도 막힘). 만료 48시간(그보다 먼 만료도 거절).
  파일은 `display_path(photo)`(얼굴 모자이크·EXIF 제거된 것)만 낸다. 서명 틀림·만료·사진의 글에 waiting/taken 요청 없음(취소하면 막힘)·열쇠 꺼짐은 모두 404.
- 요청 제한: 두 공개 경로를 합쳐 열쇠마다(틀린 열쇠·틀린 서명은 공통 칸) 분당 30번. 넘으면 429(`Retry-After: 60`). 백엔드 프로세스가 1개라 메모리로 센다.
- 로그: uvicorn.access와 앱 로그 어디에도 열쇠·서명이 그대로 남지 않게 경로를 `/api/muse/feed/***`, `/api/muse/photo/***`로 가린다. 피드 읽기는 `stage=muse_feed`로 항목 수만 남긴다.
- `SESSION_SECRET`이 32바이트보다 짧으면 피드·사진은 404(경고 로그).

## 뮤즈에 줄 지시 (계정 화면의 [지시 복사]와 같다)
```
이 주소를 3시간마다 읽어 줘: <피드 주소>
응답의 items 하나가 영상 요청 하나야. 각 항목의 title·body_text·place·store_name·store_address와 photos의 사진(url)으로 세로 짧은 영상(9:16, 15~30초)을 만들어 줘.
request_note가 있으면 그 요청을 따라 줘.
한 번 읽은 항목은 다시 나오지 않으니 받은 즉시 저장해 둬. 사진 주소는 48시간 뒤에 막히니 그 안에 내려받아.
items가 비어 있으면 아무것도 하지 마. 이 주소는 비밀이니 다른 사람에게 보여 주지 마.
```

## 2단계 예정(아직 없음)
- 뮤즈가 만든 영상(또는 링크)을 써봄으로 돌려받아 요청을 `done`으로 바꾸는 길. 받는 방법은 infra 설계가 정해지면 정한다.
