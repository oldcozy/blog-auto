# 뮤즈 피드 계약 (뮤즈로 영상 만들기 1단계)

2026-12-12 사용자 요청. 사용자가 고른 **완성된 블로그 글**(승인·발행)만 **Meta Muse**(사용자의 개인 AI 에이전트)가 10분마다 읽어 가서 영상을 만든다.
Muse는 바깥에서 부를 API가 없고, 대신 주소를 주기적으로 읽을 수 있다. 그래서 써봄이 **읽기 전용 피드**를 열어 둔다.
클립의 "지어낸 장면 금지"(`docs/tasks/clips.md` 12-03 결정)는 뮤즈 연동에 한해 풀었다(사용자 결정). 전체 설계는 infra(확정안), 써봄 세부는 이 문서.
이 경로에는 써봄 자막·목소리 처리를 넣지 않는다. 결과 받기는 2단계다.

코드: `backend/app/muse.py`(API·피드·서명·제한), 표 `muse_requests`·`muse_feed_tokens`(리비전 0042), 로그 가리기 `backend/app/logging_config.py`,
화면 `frontend/components/MusePanel.tsx`(글 화면)·`MuseConnect.tsx`(계정 화면), 시험 `backend/tests/test_muse_feed.py`.

## 흐름
1. 계정 화면 **"뮤즈 연결"** 에서 [열쇠 만들기] → 피드 주소 `https://sseobom.oldcozy.com/api/muse/feed`(늘 보임)와 **열쇠(한 번만 보임)** 를 따로 보여 준다. 둘 다 뮤즈에 알려 준다(아래 지시 예시).
2. 글 화면(내 글, 상태가 **승인 `approved` 또는 발행 `published`** 일 때만)에서 **"뮤즈로 보내기"**(메모 200자까지 선택) → 요청이 `waiting`.
3. 뮤즈가 피드를 읽으면 그 요청이 피드에 한 번 나오고 `taken`이 된다(글 화면: "뮤즈가 가져감 · 시각").
4. 다시 가져가게 하려면 [다시 보내기](`taken` → `waiting`). 그만두려면 [취소](`cancelled`, 사진·영상 주소도 바로 막힘).
5. 2단계(예정): 뮤즈가 만든 영상을 받아 `done`으로 바꾸는 길. 1단계에는 없다.

## 상태
| 상태 | 뜻 |
|---|---|
| `waiting` | 보냄, 뮤즈가 아직 안 가져감. 피드에 나온다(글이 승인·발행 상태일 때만. 아니면 그대로 waiting으로 기다림) |
| `taken` | 피드로 내보냄(`taken_at`). 다시 나오지 않는다. 사진·영상 주소는 열려 있다 |
| `done` | 2단계용(1단계에서는 만들지 않음) |
| `cancelled` | 사용자가 취소. 사진·영상 주소도 막힌다 |

한 글에 `waiting`/`taken`은 하나만이다(두 번 보내면 409). 글을 지우면 요청도 지운다.

## 경로
로그인 필요(일반 쿠키 인증):
- `GET /api/posts/{id}/muse` → `{request: {id, post_id, status, note, created_at, taken_at, updated_at} | null}`(이 글의 가장 최근 요청)
- `POST /api/posts/{id}/muse` `{note}` → 201. 자기 글만(남의 글 403), 승인·발행이 아닌 글 400, 본문 없는 글 400, 이미 열린 요청 409
- `POST /api/muse/requests/{id}/cancel`(waiting·taken만) / `POST /api/muse/requests/{id}/resend`(taken만 → waiting)
- `GET /api/muse/token` → `{exists, enabled, created_at, last_read_at}`(열쇠 원문은 없다)
- `POST /api/muse/token` → 만들기·바꾸기. 응답에만 `token`이 한 번 들어 있다(`feed_path`는 늘 `/api/muse/feed`). 바꾸면 옛 열쇠와 옛 미디어 주소가 바로 막힌다
- `DELETE /api/muse/token` → 끄기

로그인 쿠키 없이 여는 경로는 **딱 둘**이고, 둘 다 **`Authorization: Bearer <열쇠>` 헤더가 필수**다:
- `GET /api/muse/feed` (정확히 이 경로. `/api/muse/feed/abc`, `/api/muse/feedx`, `/api/muse/token` 등은 쿠키 없으면 401)
- `GET /api/muse/media/{p|v}{id}.{만료 unix}.{서명}` (사진 `p`·영상 `v` 공용, 서명 주소 + 같은 Bearer 헤더 둘 다 맞아야 통과)

Cloudflare는 12-12에 서비스 토큰(Service Auth) 대신 **Bypass + Bearer**로 열었다(뮤즈는 비밀값을 하나만 보낼 수 있어 Cloudflare 헤더를 못 붙임). Access 앱 `muse-public`이 `/api/muse/feed`와 `/api/muse/media/`만 로그인 없이 통과시키고, 그 밖의 `/api/muse/*`(열쇠·요청 관리)와 나머지 화면은 그대로 Access 로그인 뒤다. 그래서 **앱의 Bearer 확인이 유일한 문**이다: 열쇠 비교(해시·`compare_digest`), 분당 한도(피드 30·미디어 300), 로그 가리기를 빼거나 약하게 바꾸지 않는다. `Cf-Access-Jwt-Assertion`은 검사하지 않는다.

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
      "media": [
        {"kind": "photo", "url": "https://sseobom.oldcozy.com/api/muse/media/p31.1765700000.<서명>", "seconds": 0},
        {"kind": "video", "url": "https://sseobom.oldcozy.com/api/muse/media/v7.1765700000.<서명>", "seconds": 12.5}
      ],
      "request_note": "30초 안으로",
      "created_at": "2026-12-12T06:00:00+00:00"
    }
  ]
}
```
- `id`는 요청 id(바뀌지 않음), `created_at`은 ISO 8601 UTC. 항목 키는 정확히 위 9개다. 계정 이름·아이디, 사용자 메모(감상·강조할 점·방향), 전화번호, 파일 경로, 영상 원본, 다른 글은 넣지 않는다.
- `body_text`는 본문 서식 표시(`## `, `[사진N]`, `[가게정보]`, `[지도]`, `:::…`, `**`, `==`, `{색:…}`, `>`)를 걷어 낸 일반 글.
- `media`: 글 사진(글 사진 순서) 다음에 **이 글에 붙은 영상**. 영상은 이 글의 클립(클립 주인 = 글 주인)에 올린 소재 중 `kind=video`, 변환이 끝난 것(`status=ready`, `filename` 있음)만. 같은 파일이 여러 클립에 있으면 한 번만. `seconds`는 영상 길이(사진은 0).
- 주소 앞부분은 `PUBLIC_BASE_URL`(없으면 요청 주소).
- 응답 헤더 `Cache-Control: no-store`, `X-Robots-Tag: noindex`. 열쇠의 `last_read_at`을 남긴다.

### 응답 코드
| 경우 | 피드 | 미디어 |
|---|---|---|
| Authorization 헤더 없음·형식 틀림·틀린 열쇠·꺼진(바뀐) 열쇠 | 401(본문 같음, `WWW-Authenticate: Bearer`) | 401 |
| 서명 틀림·만료·종류 바꿔치기(p↔v)·다른 계정 것·요청 취소·글이 승인·발행 아님·변환 안 끝난 영상 | — | 404(모두 같음) |
| 한도 넘음(피드 분당 30번, 미디어 분당 300번) | 429(`Retry-After: 60`) | 429 |

## 보안 규칙
- 열쇠는 `secrets.token_urlsafe(32)`. DB에는 sha256 hex만 저장한다(해시로 찾고 `hmac.compare_digest`로 비교). 원문은 만들기·바꾸기 응답에서 한 번만. 주소에는 열쇠를 넣지 않는다.
- 피드는 열쇠 해시로 계정을 찾고 **그 계정의 승인·발행 글에 걸린 waiting 요청만** 낸다(글 주인 = 열쇠 주인을 한 번 더 확인).
- 미디어 서명: HMAC-SHA256, 키는 `SESSION_SECRET`에서 `muse-media` 용도로 만들고 열쇠 해시를 섞는다(열쇠를 바꾸면 옛 주소도 막힘). 서명 대상에 종류(`p`/`v`)를 넣는다. 만료 48시간(그보다 먼 만료도 거절).
  - 사진은 `display_path(photo)`만, `image/jpeg`. 얼굴 모자이크는 **사용자가 모자이크를 켠 사진만**(`blur_faces`) 된다. 꺼져 있으면 EXIF·GPS를 뺀 저장본(모자이크 없음)이 나간다(`images.py` `display_path`).
  - 영상은 처리본 `filename`만(`clips/media.py`가 `-map_metadata -1`로 위치 정보 등을 지운 것), `video/mp4`, Range 요청에 응답한다. 원본 `source`는 절대 내지 않는다.
- 요청 제한: 열쇠마다 피드 분당 30번, 미디어 분당 300번을 **따로** 센다(사진이 많은 글도 피드 한 번 뒤 미디어를 다 받게. 피드가 이미 taken으로 바꿨으니 미디어가 막히면 사진이 빠진다). 헤더 없음·틀린 열쇠는 두 경로가 같이 쓰는 공통 칸 하나에 분당 30번. 백엔드 프로세스가 1개라 메모리로 센다. 뮤즈는 10분마다 읽으므로 넉넉하다.
- 동시 읽기: SQLite에서는 `with_for_update`가 동작하지 않아 피드를 동시에 두 번 읽으면 같은 항목이 두 번 나갈 수 있다. 뮤즈가 `id`로 거르므로 그대로 둔다(Postgres에서는 잠금이 걸린다).
- 로그: 미디어 서명 부분을 `/api/muse/media/***`로 가린다(uvicorn.access와 앱 로그 모두). `Authorization` 헤더는 어떤 로그에도 남기지 않는다. 피드 읽기는 `stage=muse_feed`로 항목 수만 남긴다.
- `SESSION_SECRET`이 32바이트보다 짧으면 피드·미디어는 401(경고 로그).

## 뮤즈에 줄 지시 (계정 화면의 [지시 복사]와 같다)
```
이 주소를 10분마다 GET으로 읽어 줘: https://sseobom.oldcozy.com/api/muse/feed
읽을 때와 media의 url을 내려받을 때 모두 헤더 `Authorization: Bearer <열쇠>`를 붙여.
응답의 items 하나가 영상 요청 하나야(id는 바뀌지 않는 요청 번호). 각 항목의 title·body_text·place·store_name·store_address와 media(사진 photo·영상 video, url)로 세로 짧은 영상(9:16, 15~30초)을 만들어 줘.
request_note가 있으면 그 요청을 따라 줘.
한 번 읽은 항목은 다시 나오지 않으니 받은 즉시 저장해 둬. media 주소는 48시간 뒤에 막히니 그 안에 내려받아.
items가 비어 있으면 아무것도 하지 마. 열쇠는 비밀이니 다른 사람에게 보여 주지 마.
```

## 2단계 예정(아직 없음)
- 뮤즈가 만든 영상(또는 링크)을 써봄으로 돌려받아 요청을 `done`으로 바꾸는 길. 받는 방법은 infra 설계가 정해지면 정한다.
