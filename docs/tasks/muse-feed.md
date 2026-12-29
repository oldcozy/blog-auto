# 뮤즈 피드 계약 (뮤즈로 영상 만들기 1단계)

2026-12-12 사용자 요청. 사용자가 고른 **완성된 블로그 글**(승인·발행)만 **Meta Muse**(사용자의 개인 AI 에이전트)가 10분마다 읽어 가서 영상을 만든다.
Muse는 바깥에서 부를 API가 없고, 대신 주소를 주기적으로 읽을 수 있다. 그래서 써봄이 **읽기 전용 피드**를 열어 둔다.
클립의 "지어낸 장면 금지"(`docs/tasks/clips.md` 12-03 결정)는 뮤즈 연동에 한해 풀었다(사용자 결정). 전체 설계는 infra(확정안), 써봄 세부는 이 문서.
이 경로에는 써봄 자막·목소리 처리를 넣지 않는다. 결과 받기는 2단계(12-12, 아래 "2단계")다.

코드: `backend/app/muse.py`(API·피드·서명·제한), `backend/app/muse_results.py`(2단계 결과 받기), 표 `muse_requests`·`muse_feed_tokens`(리비전 0042)·`muse_results`(0043), 로그 가리기 `backend/app/logging_config.py`,
화면 `frontend/components/MusePanel.tsx`(클립 화면 조각)·`MuseConnect.tsx`(계정 화면), 시험 `backend/tests/test_muse_feed.py`·`test_muse_results.py`.

## 흐름
1. 계정 화면 **"뮤즈 연결"** 에서 [열쇠 만들기] → 피드 주소 `https://sseobom.oldcozy.com/api/muse/feed`(늘 보임)와 **열쇠(한 번만 보임)** 를 따로 보여 준다. 둘 다 뮤즈에 알려 준다(아래 지시 예시).
2. 새 클립 화면(`/clips/new`)의 글마다 [클립 만들기] 옆 **"뮤즈로 보내기"**(내 글, 상태가 **승인 `approved` 또는 발행 `published`** 일 때만, 메모 200자까지 선택) → 요청이 `waiting`. 2단계부터 글 화면에는 없다.
3. 뮤즈가 피드를 읽으면 그 요청이 피드에 한 번 나오고 `taken`이 된다(클립 목록 "뮤즈 요청": "가져감 · 시각").
4. 다시 가져가게 하려면 [다시 보내기](`taken`·`done` → `waiting`, 받은 결과는 남음). 그만두려면 [취소](`waiting`·`taken`만, `cancelled`, 사진·영상 주소도 바로 막힘).
5. 뮤즈가 만든 영상을 `POST /api/muse/results`로 돌려주면 `done`. 클립 목록·클립 화면에서 보고 내려받는다.

## 상태
| 상태 | 뜻 |
|---|---|
| `waiting` | 보냄, 뮤즈가 아직 안 가져감. 피드에 나온다(글이 승인·발행 상태일 때만. 아니면 그대로 waiting으로 기다림) |
| `taken` | 피드로 내보냄(`taken_at`). 다시 나오지 않는다. 사진·영상 주소는 열려 있다 |
| `done` | 뮤즈가 결과 영상을 돌려줌(같은 칸을 다시 받을 수 있다) |
| `cancelled` | 사용자가 취소. 사진·영상 주소도 막힌다 |

한 글에 `waiting`/`taken`은 하나만이다(두 번 보내면 409). 글을 지우면 요청도 지운다.

## 경로
로그인 필요(일반 쿠키 인증):
- `GET /api/posts/{id}/muse` → `{request: {id, post_id, status, note, created_at, taken_at, updated_at} | null}`(이 글의 가장 최근 요청)
- `POST /api/posts/{id}/muse` `{note}` → 201. 자기 글만(남의 글 403), 승인·발행이 아닌 글 400, 본문 없는 글 400, 이미 열린 요청 409
- `GET /api/muse/requests` → `{requests: [...]}`(내 요청 waiting·taken·done, 최근 것부터 100개, 각 항목에 `post_title`)
- `POST /api/muse/requests/{id}/cancel`(waiting·taken만) / `POST /api/muse/requests/{id}/resend`(taken·done → waiting. 같은 글에 열린 요청이 따로 있으면 409)
- 요청 응답마다 `results: [{id, variant, seconds, size_bytes, width, height, updated_at}]`(자막 있는 판 먼저)
- `GET /api/muse/token` → `{exists, enabled, created_at, last_read_at}`(열쇠 원문은 없다)
- `POST /api/muse/token` → 만들기·바꾸기. 응답에만 `token`이 한 번 들어 있다(`feed_path`는 늘 `/api/muse/feed`). 바꾸면 옛 열쇠와 옛 미디어 주소가 바로 막힌다
- `DELETE /api/muse/token` → 끄기

로그인 쿠키 없이 여는 경로는 **딱 넷**이다. 상태 주소를 뺀 셋은 **`Authorization: Bearer <열쇠>` 헤더가 필수**다:
- `GET /api/muse/feed` (정확히 이 경로. `/api/muse/feed/abc`, `/api/muse/feedx`, `/api/muse/token` 등은 쿠키 없으면 401)
- `GET /api/muse/media/{p|v}{id}.{만료 unix}.{서명}` (사진 `p`·영상 `v` 공용, 서명 주소 + 같은 Bearer 헤더 둘 다 맞아야 통과)
- `POST /api/muse/results` (정확히 이 경로. 2단계, 아래)
- `GET /api/muse/status/{status_id}` (그 아래 한 단계만. 열쇠 없음, `{version, pending}`만. 아래 "상태 주소")

Cloudflare는 12-12에 서비스 토큰(Service Auth) 대신 **Bypass + Bearer**로 열었다(뮤즈는 비밀값을 하나만 보낼 수 있어 Cloudflare 헤더를 못 붙임). Access 앱 `muse-public`이 `/api/muse/feed`와 `/api/muse/media/`만 로그인 없이 통과시키고(2단계 `/api/muse/results`·`/api/muse/status/`는 더해야 함), 그 밖의 `/api/muse/*`(열쇠·요청 관리)와 나머지 화면은 그대로 Access 로그인 뒤다. 그래서 **앱의 Bearer 확인이 유일한 문**이다: 열쇠 비교(해시·`compare_digest`), 분당 한도(피드 30·미디어 300·결과 10·상태 IP 120/전체 600), 로그 가리기를 빼거나 약하게 바꾸지 않는다. `Cf-Access-Jwt-Assertion`은 검사하지 않는다.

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

## 상태 주소 (12-12, 이슈 #8 덧붙임)
뮤즈의 가벼운 확인 스크립트는 열쇠를 못 든다. 그래서 열쇠 없이 여는 **상태 주소**를 보고, 바뀔 때만 피드를 읽는다.
- `GET /api/muse/status/{status_id}` → 정확히 `{"version": n, "pending": k}`(다른 키 없음).
  - `version`: 그 계정의 뮤즈 요청이 새로 생기거나 다시 보내질 때마다 1 오른다(취소·가져감에는 그대로).
  - `pending`: 그 계정의 `waiting` 요청 수.
- `status_id`: 열쇠와 별개의 `secrets.token_urlsafe(32)`. DB(`muse_status`, 계정당 한 행)에는 sha256 hex만. 계정 화면 "뮤즈 연결"의 [상태 주소 만들기]·[새로 만들기]에서 전체 주소를 한 번만 보여 준다. 새로 만들면 옛 주소는 404. 열쇠를 바꾸거나 꺼도 상태 주소는 따로 동작한다.
- 관리(로그인 필요): `GET /api/muse/status-id` → `{exists, created_at}`, `POST /api/muse/status-id` → `{exists, created_at, status_id, status_path}`.
- 모르는 id·형식 틀림은 404(늘 같은 본문). 헤더 `Cache-Control: no-store`, `X-Robots-Tag: noindex`.
- 한도: IP마다 분당 120(IP는 `CF-Connecting-IP`, 없으면 접속 주소. IPv6는 /64로 묶어 한 칸) + 전체 분당 600 칸 하나(헤더 위조로 IP 칸을 바꿔도 못 넘게). 전체 칸은 **맞는 id 요청만** 센다(모르는 id를 쏟아부어 남의 확인을 막지 못하게). 피드·미디어·결과 한도와 칸이 따로다. 넘으면 429(`Retry-After: 60`).
- 공개 판정은 `/api/muse/status/` 아래 한 단계만(`/api/muse/status`·`/api/muse/statusx`·`/api/muse/status/a/b`는 쿠키 없으면 401). 로그에는 `/api/muse/status/***`로 가린다.
- 사용자 구분 없는 전체 숫자(`/api/muse/feed/status` 같은 것)는 만들지 않는다.
- **Cloudflare Access 앱 `muse-public`에 `/api/muse/status/`도 Bypass로 더해야** 바깥에서 닿는다(infra 담당).

## 뮤즈에 줄 지시 (계정 화면의 [지시 복사]와 같다)
```
30초마다 상태 주소를 헤더 없이 GET으로 봐: https://sseobom.oldcozy.com/api/muse/status/<상태 id>
응답 {"version", "pending"}의 version이 지난번과 달라지면(그리고 10분마다 한 번은) 이 주소를 GET으로 읽어 줘: https://sseobom.oldcozy.com/api/muse/feed
읽을 때와 media의 url을 내려받을 때 모두 헤더 `Authorization: Bearer <열쇠>`를 붙여.
응답의 items 하나가 영상 요청 하나야(id는 바뀌지 않는 요청 번호). 각 항목의 title·body_text·place·store_name·store_address와 media(사진 photo·영상 video, url)로 세로 짧은 영상(9:16, 15~30초)을 만들어 줘.
request_note가 있으면 그 요청을 따라 줘.
한 번 읽은 항목은 다시 나오지 않으니 받은 즉시 저장해 둬. media 주소는 48시간 뒤에 막히니 그 안에 내려받아.
영상을 다 만들면 https://sseobom.oldcozy.com/api/muse/results 로 POST 해 줘(같은 Authorization 헤더). multipart 칸: request_id(항목 id), with_subs(자막이 들어간 mp4 하나). h264+aac, 120초 이하, 한 번에 95MB까지라 크면 파일을 하나씩 따로 보내.
items가 비어 있으면 아무것도 하지 마. 열쇠와 상태 주소는 비밀이니 다른 사람에게 보여 주지 마.
```

## 2단계: 결과 받기 (12-12, 이슈 #8)
뮤즈가 만든 영상을 써봄으로 돌려준다. **Cloudflare Access 앱 `muse-public`에 `/api/muse/results`를 Bypass로 더해야** 바깥에서 닿는다(infra 담당).

`POST /api/muse/results` — 피드와 같은 Bearer(같은 함수, 같은 401·`WWW-Authenticate: Bearer`, sha256 + `compare_digest`).
- 본문: `multipart/form-data`. 칸 `request_id`(피드 항목 `id`), `with_subs`(자막이 들어간 mp4 하나, 화면에는 "뮤즈 영상"). `no_subs`는 12-12부터 새로 만들지 않지만 예전 요청 호환으로 받는다(오류 없이 200, 받기·검사 규칙 그대로, 화면은 새 요청의 no_subs를 숨기고 예전 것은 "예전 자막 없는 판"으로 접는다). 하나 이상 필수. 빈 파일은 안 보낸 것으로 친다. 받은 파일 이름은 쓰지 않는다.
- 크기: 요청 하나 **95MB**(95×1024×1024)까지. 본문은 메모리에 올리지 않고 업로드 폴더 `muse/.incoming/`에 흘려 쓰며 센다. 끊기거나 서버가 꺼질 때도 받던 `.part`를 지우고, 백엔드가 시작할 때 `muse/.incoming/`의 `.part`를 비운다.
- `request_id`: 없으면 400. 숫자 10자리 이하·2^31-1 이하가 아니면(문자·음수·너무 큰 수) 없는 요청과 같은 404.
- ffprobe는 `-protocol_whitelist file -f mov`로만 연다(mp4/mov 밖의 형식·다른 프로토콜을 따라가지 않게).
- 검사 순서: 인증 → 한도 → 크기 → `request_id`가 그 열쇠 주인의 `taken`·`done` 요청인가 → ffprobe(파일마다).
- 저장: `muse/<request_id>/<variant>-<무작위>.mp4`, 표 `muse_results`((request_id, variant) 유일). 같은 칸을 다시 받으면 새 파일을 다 받은 뒤 행을 바꾸고 옛 파일을 지운다. 성공하면 요청은 `done`.
- 성공 200: `{"id": <첫 결과 id>, "request_id": 12, "files": [{"variant": "with_subs", "id": 3, "seconds": 24.5, "size_bytes": 31457280}]}`(이번에 올린 것만).

| 경우 | 코드 |
|---|---|
| 헤더 없음·틀린 열쇠·꺼진 열쇠 | 401(피드와 같은 본문) |
| 한도 넘음(열쇠마다 분당 **10**, 피드·미디어와 따로 칸. 틀린 열쇠는 기존 공통 칸 30) | 429(`Retry-After: 60`) |
| multipart 아님·`request_id` 없음·파일 없음 | 400 |
| `Content-Length`가 95MB 넘음(본문 읽기 전) 또는 흘려 받다가 넘음(받던 파일 지움) | 413 `{"detail": "파일을 하나씩 올려 주세요(요청 한 번에 95MB까지)"}` |
| 서버 디스크 남은 공간 2GB 아래 | 507 |
| 남의 요청·`waiting`·`cancelled`·없는 id | 404(모두 같은 `{"detail": "Not Found"}`) |
| mp4/mov 아님·영상 h264 아님·소리 aac 아님·120초 넘음 | 422 `{"detail": "no_subs: 영상이 h264가 아니에요"}`처럼 칸과 까닭. 하나라도 걸리면 이번 파일 모두 지움 |
| 서버에 ffprobe 없음 | 503 |

결과 보기(로그인 필요, 공개 경로 아님): `GET /api/muse/results/{id}/file` — 자기 것만(남의 것·없는 것 404), `video/mp4`, Range 응답, `?download=1`이면 `Content-Disposition: attachment`.
글을 지우면 요청·결과 행과 `muse/<request_id>/` 폴더를 같이 지운다(업로드 폴더 밖이면 지우지 않음).
로그: `/api/muse/results/…`도 가리기 대상(`/api/muse/results/***`). 성공 때 `stage=muse_result`로 request_id·variant·크기만 남긴다(열쇠·파일 이름·내용은 남기지 않음).

### 화면 자리
- 글 화면(`/posts/[id]`): 뮤즈 칸 없음(2단계에서 뺌).
- `/clips/new`: 후보 글마다 [클립 만들기] 옆 [뮤즈로 보내기](메모 칸). 승인·발행 글만. 요청이 있으면 상태(대기·가져감·완료)와 시각.
- `/clips` 위 "뮤즈 요청": 요청마다 글 제목·상태·시각·메모, [취소](대기·가져감), [다시 보내기](가져감·완료), 결과 영상 두 개 재생(`<video controls playsinline preload="metadata">`)과 내려받기.
- `/clips/[id]` 영상 탭: 이 글에 결과가 있으면 써봄 영상 옆(760px 이상 2열, 휴대폰은 아래로)에 "뮤즈가 만든 영상".
- 계정 화면 "뮤즈 연결": 열쇠는 그대로, 옆에 "상태 주소" 만들기·새로 만들기(위 "상태 주소").

## 3단계: 만들 곳 고르기와 장면표·글꼴·견본 넘기기 (12-12, 이슈 #10)
12-12 사용자(infra 경유): 뮤즈 첫 영상은 자연스러웠지만 제목 자막·글꼴은 써봄(손글씨)이 낫다. 말 설명 대신 정해진 재료(장면표·글꼴·견본)를 줘서 뮤즈가 최대한 똑같이 만들게 한다.

코드: `backend/app/muse_spec.py`(굳히기·피드 칸·견본·글꼴), `muse.py`(맡기기 `entrust_clip`, 미디어 종류 s·t·f·g), `muse_results.py`(notes),
`clips/api.py`(`clips.maker`, `POST /api/clips/{id}/muse`), `clips/captions.py`(`describe`·`fonts_of`: 그리는 값을 그대로 풀어 적음), 리비전 0044, 시험 `tests/test_muse_spec.py`.
화면 `/clips/new`·`/clips/[id]`(`MakerPicker.tsx`, `progress.ts`), 점검 사진 `docs/tasks/muse-flow/`.

### 흐름
1. `/clips/new` 2단계 마지막 칸 **"만들 곳: 써봄 / 뮤즈"**(`clips.maker`, 기본 `sseobom`). 뮤즈를 고르면 자막 모양을 `hand`(손글씨)로 미리 골라 둔다(써봄 기본 clean은 그대로).
   뮤즈는 승인·발행 글, 해설형·쇼츠 자막형(자막 모양을 고르는 스타일)만, 열쇠가 켜져 있을 때만 고를 수 있다(아니면 까닭을 보이고 막음).
2. 클립은 써봄과 똑같이 만든다(대본 만들기 또는 장면 직접 쓰기, 장면표 편집, 디자인). 클립 화면 영상 단계에서도 만들 곳을 바꿀 수 있다.
3. 영상 단계 주 버튼: 써봄 [영상 만들기], 뮤즈 **[뮤즈에게 맡기기]**(보통 10분~1시간, 열쇠가 없으면 "뮤즈 연결 안 됨 — 계정 화면에서 열쇠를 만들어 주세요"로 막음, 메모 200자 선택).
   누른 순간의 장면표·디자인을 `muse_requests.spec`(JSON)에 **굳히고** `clip_id`를 단다. 보낸 뒤 클립을 고쳐도 피드는 그대로(다시 맡기면 새 요청·새 spec).
   - 같은 클립의 `waiting` 요청이 있으면 그것을 취소하고 새 spec으로 낸다. `taken`이면 409(결과가 오거나 취소한 뒤). 다른 클립·예전 방식의 열린 요청이 있으면 409.
   - 클립을 지워도 요청·spec은 남는다(`clip_id`만 비움).
4. 뮤즈를 고른 동안 음악·소리 칸 옆에 "뮤즈는 비슷하게만 맞춤". 피드에는 `reference` 아래 참고용으로만.
5. 진행 상태는 써봄·뮤즈가 같은 자리·같은 말투: **대기 · 만드는 중 · 완료 · 실패/취소**(뮤즈 `taken` = 만드는 중).
6. 결과: 클립 목록에 "써봄 …/뮤즈 …" 배지. 뮤즈 클립의 영상 단계는 같은 글의 써봄 영상(이 클립 것 또는 같은 글의 다른 써봄 클립)과 뮤즈 결과를 나란히(760px 이상 2열, 휴대폰은 위아래). 뮤즈가 보낸 notes도 보인다.
7. 예전 `/clips/new` 후보 옆 [뮤즈로 보내기]는 없앴다(`POST /api/posts/{id}/muse`는 남아 있고, 그 요청은 피드에 예전 모양 그대로 나간다).

### 피드 항목에 더하는 칸(spec이 있을 때만. 없으면 1단계의 9개 그대로)
- `follow: "strict"`, `instructions`(12-12 이후 문구는 맨 아래 덧붙임): "scenes·caption·fonts·samples를 그대로 따르고, 바꾼 것은 결과 올릴 때 notes로 알려 주세요"
- `style`(story|shorts), `total_seconds`
- `headline`: 쇼츠만 `{small, big: [줄], from: 0, until: 전체 초}`(해설형은 null)
- `caption`: `captions.describe(key, style)` 그대로 — `key`, `label`, `font`(글꼴 이름), `google_fonts`, `color`·`keyword_color`·`stroke_color`(hex, 알파가 있으면 `#rrggbbaa`), `stroke_width`, `shadow`, `size`, `roles`(자리마다 글꼴·크기·색·테두리·그림자·상자). 크기는 1080×1920 기준 px.
- `scenes`(순서대로): `index`, `kind`(photo|video), `media_id`(`p31`·`v7`), `url`(서명 주소), `at`(영상 안 시작 초), `seconds`, `source_start`(영상 소재 시작 초), `text`(` / `·`==핵심어==` 그대로), `narration`(표시를 뺀 말), 해설형은 `captions`(자막 덩어리 `{from, until, text}`, 써봄이 읽는 속도로 정한 시간)
- `ending`: 해설형 `{"text": "자세한 후기는 블로그에", at, seconds: 2, place: "bottom_small"}`(블로그 안내를 껐으면 null), 쇼츠 `{text: 끝 장면 + "자세한 후기는 블로그에서", place: "center_outro"}`
- `fonts`: `[{family, google_fonts, weight, file, url}]`(그 자막 모양이 쓰는 글꼴, 최대 2개)
- `samples`: `[{scene: "title", url}, {scene: "caption", url}]`(견본 PNG 1080×1920)
- `reference`: `{note, music, sound, voice, effects}` — 참고용(비슷하게만)

### 새 미디어 종류(서명 형식 `{kind}{id}.{만료}.{서명}` 그대로, Bearer·서명·주인·취소·열쇠 바꾸기·로그 가리기 규칙은 p·v와 같다)
| 종류 | id | 내는 것 |
|---|---|---|
| `s` | 요청 id | 제목 장면 견본 PNG(첫 장면 + 첫 자막 덩어리, 쇼츠는 위 제목 + 첫 자막) |
| `t` | 요청 id | 자막 장면 견본 PNG(핵심어가 든 가운데 장면, 핵심어 덩어리) |
| `f`·`g` | 요청 id | spec `fonts`의 첫째·둘째 글꼴 파일(`font/ttf`·`font/otf`). 파일은 서버 이미지의 OFL 글꼴 폴더(`/usr/share/fonts/truetype/cover`, `.../nanum`) 안만, 경로는 서버가 정함 |
| `v`(넓힘) | 클립 소재 id | 영상 소재에 더해, **열린 요청의 spec 장면이 쓰는** 클립 소재 사진(처리본 jpg, `image/jpeg`) |
- 열쇠 주인의 열린(waiting·taken) 요청이고 spec이 있고 글이 승인·발행일 때만. 종류 바꿔치기·남의 요청·spec 없는 요청·취소 뒤·spec에 없는 글꼴은 모두 404, 열쇠 없음은 401.
- 견본은 처음 요청될 때 써봄 렌더러(`style_story.chunk_png`·`style_shorts.caption_png`)의 자막 그림을 장면 사진 위에 얹어 `muse/<request_id>/sample-title-<지문>.png`·`sample-caption-<지문>.png`에 두고 다시 쓴다(동기 경로라 스레드에서 그린다). 그리기 결과는 바꾸지 않는다. 영상 장면의 바탕은 작은 그림(thumb).
- 견본 캐시(12-12 [메인] 보안 검토): 지문 = 견본 소재의 (종류, id, `display_path`로 고른 실제 파일, mtime·크기, 얼굴 가림)의 sha256 앞 16자. 얼굴 가림을 켜거나 사진을 바꾸면 새로 그리고 같은 요청의 옛 견본은 지운다(가리기 전 얼굴이 든 PNG가 남지 않게). 실패는 (요청, 종류)별로 5분 기억해 그동안 그리지 않고 바로 503(로그는 처음 실패 때 한 번), 같은 견본은 (요청, 종류)별 잠금으로 한 번에 하나만 그린다.
- 클립을 지우면 그 클립에 걸린 열린(waiting·taken) 요청은 cancelled로 바꾸고 견본 PNG를 지운다(피드에서 빠지고 s·t·f·g 404). done 요청과 받은 결과 영상은 그대로.

### 결과 notes
`POST /api/muse/results`에 선택 칸 `notes`(500자, 넘거나 UTF-8이 아니면 400). 요청에 최근 것만 저장(`muse_requests.notes`, 안 보내면 그대로), 클립 화면·뮤즈 요청 묶음에 "뮤즈가 바꾼 점". 로그에는 남기지 않는다.

### 뮤즈에 줄 지시에 더할 줄(계정 화면 [지시 복사]는 아직 그대로, 메인이 정하면 더한다)
```
항목에 follow가 "strict"이면 scenes 순서·길이·자막 글(text, ' / '는 자막 끊는 곳, ==낱말==은 keyword_color), caption의 글꼴·색·크기, fonts의 글꼴 파일, samples의 견본 그림을 그대로 따라 줘. reference는 참고만.
바꾼 것이 있으면 결과를 올릴 때 multipart 칸 notes(500자까지)에 적어 줘.
```

### 흐름 다듬기(12-12, 이슈 #12)
- 클립 응답에 읽기 전용 칸 `muse_result`: 그 클립으로 맡긴 요청 중 결과 영상이 있는 가장 최근 것(자기 클립만). 목록의 클립 칸 안에서 '써봄/뮤즈' 비교에 쓴다. `muse`(가장 최근 요청, 취소 포함)는 그대로.
- `/clips`의 "뮤즈 요청" 묶음에는 `clip_id`가 없는 예전 요청만 남고, 최근 3개만 보이며 [더 보기]로 펼친다. 결과는 썸네일+▶로 작게, 누르면 플레이어.
- 피드 `fonts[]`의 family·google_fonts·weight는 실제로 내주는 파일 기준이다(꾸밈 글꼴이 없어 대체되면 대체 글꼴 이름, Google Fonts 이름은 null). `muse_spec.served_font_info`.
- 해설형 대본 첫 장면: 음식·대표 메뉴 사진 우선, 바깥·간판·입구는 피함(`script.FIRST_SCENE_RULE`, 사진 메모·글 속 [사진N] 앞 80자로 점수). 지시문 바뀐 줄: `2. 첫 장면(0초): 먹음직스러운 음식·대표 메뉴 사진(또는 영상)으로 시작합니다. 사진 메모와 글 속 위치(어느 소제목·문장 아래에 있는 사진인지)를 보고 고르고, 가게 바깥·간판·입구·건물 사진은 첫 장면에 쓰지 않습니다(음식 사진이 하나도 없을 때만 마지막 수단). [단서가 있으면: 서버가 메모·글 위치로 본 추천: 사진N(더 알맞은 음식 사진이 있으면 그것을).] text는 …`


## 12-12 덧붙임: 자막 있는 판 하나만 · 요청 지우기
- 사용자 결정: 뮤즈는 앞으로 **자막 있는 판 하나**만 만든다. 피드 항목(클립에서 맡긴 요청)에 `"outputs": ["with_subs"]`가 들어가고 `instructions`에서 자막 없는 판 이야기를 뺐다. 새 spec에도 `outputs`를 굳히며, 요청 응답의 `subs_only`는 그 칸이 있는 요청이다. `with_subs`만 올려도 `done`이 된다.
- 화면: 뮤즈 결과는 "뮤즈 영상" 하나. `subs_only`가 아닌 예전 요청에 이미 받은 `no_subs`는 "예전 자막 없는 판"으로 접어 둔다.
- `DELETE /api/muse/requests/{id}`(로그인 필요, 204): 주인만, 남의 것·없는 것은 404. 대기·가져감이면 같은 트랜잭션에서 취소로 바꾼 뒤 행과 결과 행을 지우고(상태 버전도 올림), 커밋이 끝나면 `muse/<id>/` 폴더(결과 영상·견본·임시 파일)를 지운다(업로드 폴더 안일 때만). 지운 요청의 media(p·v·s·t·f) 주소는 404. 공개 경로는 늘지 않았다.
- 화면: "뮤즈 요청" 묶음과 클립 안 뮤즈 결과 항목마다 [지우기](두 단계 확인). 클립 목록 카드의 점 세 개 메뉴 > 지우기도 같은 확인이며, 클립을 지우면 열린 요청은 취소·견본 삭제(받은 결과는 남음, 지우려면 위 [지우기]).

## 12-12 덧붙임: 위 고정 제목 · 한 흐름 대본 (이슈 #14, SPEC_VERSION 2)
- 문제: 뮤즈 영상에 써봄의 위쪽 고정 제목이 빠졌고, 해설형은 장면마다 문장을 끊어 넣어서 뮤즈가 조각마다 읽거나 다시 쓰면 대본이 어색해졌다.
- `instructions`: 따를 것이 "scenes·headline·caption·fonts·samples"가 되었고, "headline이 있으면 영상 처음부터 끝까지 위쪽에 고정(견본 s 모양 그대로)", "목소리는 `script`를 한 흐름으로 낱말 그대로 읽고 장면 전환만 scenes의 at·seconds에 맞추세요. 문장을 고치거나 줄이거나 더하지 마세요. 자막 글도 scenes 그대로"가 더해졌다. 끝 문장은 "바꾼 것은 결과 올릴 때 notes로 알려 주세요. 바꾼 것이 없어도 notes에 '바꾼 것 없음'이라고 적어 주세요"(시험이 확인). `follow: "strict"`는 그대로.
- `headline.draw`(위 제목이 있을 때, 쇼츠 자막형): 1080×1920 기준 px. `top`(위 여백), `left`·`width`(글 상자, 가운데 정렬), `line_gap`(작은 줄과 큰 줄 사이), `small`·`big`(`max_lines`, `font_index`(피드 `fonts[]`의 몇 번째 글꼴인지), `font`, `size`·`min_size`(글이 길면 min_size까지 줄임), `color`, `stroke`{width,color}, `shadow`{color,blur,offset_y}, `box`, `line_gap`(글자 크기 배율)). 값은 `style_shorts.py`의 상수(`TOP_Y`·`TOP_GAP`·`TOP_SMALL_LINES`·`TOP_BIG_LINES`)와 `captions.py`의 `top_small`·`top_big`에서 바로 뽑는다(시험이 같은지 본다). 해설형은 위 제목이 없어 `headline`이 null.
- `script`: 장면 글(`narration`, 표시를 걷은 말)을 순서대로 띄어쓰기 하나로 이은 글. ` / `와 `==`는 없다. 장면마다 `script_from`·`script_until`(0부터 센 글자 자리, 끝은 포함 안 함, 글이 빈 장면은 같은 값)이 있어 `script[script_from:script_until] == narration`. 끝 안내(`ending`)는 script에 넣지 않는다.
- 예전 spec(version 1, 이 칸들 없음)도 피드가 정상이다: 읽을 때 `script`·`script_from/until`을 장면 글에서, `headline.draw`를 저장된 자막 모양 키로 만들어 낸다. 새로 맡긴 요청은 spec에 굳힌다.

### 피드 응답 예(값은 가짜, 해설형)
```json
{"id": 21, "follow": "strict", "style": "story", "outputs": ["with_subs"], "total_seconds": 7.5,
 "instructions": "scenes·headline·caption·fonts·samples를 그대로 따르고, … 목소리는 script를 한 흐름으로 낱말 그대로 읽고, 장면 전환만 scenes의 at·seconds에 맞추세요. 문장을 고치거나 줄이거나 더하지 마세요. … 바꾼 것이 없어도 notes에 '바꾼 것 없음'이라고 적어 주세요",
 "headline": null,
 "script": "구미에서 칼국수 찾으면 바지락이 가득 들어가요 국물이 시원해요",
 "scenes": [
  {"index": 1, "at": 0, "seconds": 2.5, "text": "구미에서 / ==칼국수== 찾으면", "narration": "구미에서 칼국수 찾으면", "script_from": 0, "script_until": 12, "kind": "photo", "media_id": "p31", "url": "https://sseobom.oldcozy.com/api/muse/media/p31.1765700000.<서명>", "source_start": 0, "captions": [{"from": 0.1, "until": 0.9, "text": "구미에서"}]},
  {"index": 2, "at": 2.5, "seconds": 3.0, "text": "바지락이 / ==가득== 들어가요", "narration": "바지락이 가득 들어가요", "script_from": 13, "script_until": 25, "kind": "photo", "media_id": "p32", "url": "…", "source_start": 0, "captions": ["…"]},
  {"index": 3, "at": 5.5, "seconds": 2.0, "text": "국물이 시원해요", "narration": "국물이 시원해요", "script_from": 26, "script_until": 34, "kind": "photo", "media_id": "p31", "url": "…", "source_start": 0, "captions": ["…"]}
 ],
 "ending": {"text": "자세한 후기는 블로그에", "at": 5.5, "seconds": 2.0, "place": "bottom_small"},
 "…": "caption·fonts·samples·reference는 그대로"}
```

### 피드 응답 예(값은 가짜, 쇼츠형, 일부만)
```json
{"id": 22, "follow": "strict", "style": "shorts",
 "headline": {"small": "연말에 가기 좋은 곳", "big": ["구미 칼국수 맛집"], "from": 0, "until": 7.5,
  "draw": {"top": 274, "left": 150, "width": 780, "align": "center", "line_gap": 16,
   "small": {"max_lines": 1, "font_index": 1, "font": {"key": "pen", "family": "Nanum Pen Script", "google_fonts": "Nanum Pen Script", "weight": 400},
             "size": 64, "min_size": 44, "color": "#ffffff", "stroke": null, "shadow": {"color": "#000000c8", "blur": 8, "offset_y": 3}, "box": null, "line_gap": 0.1},
   "big": {"max_lines": 2, "font_index": 0, "font": {"key": "hand", "family": "Gaegu Bold", "google_fonts": "Gaegu", "weight": 700},
           "size": 104, "min_size": 70, "color": "#ffffff", "stroke": {"width": 2, "color": "#000000aa"}, "shadow": {"color": "#000000dc", "blur": 10, "offset_y": 4}, "box": null, "line_gap": 0.0}}},
 "script": "구미에서 칼국수 찾으면 바지락이 가득 들어가요 국물이 시원해요",
 "scenes": ["… (위와 같은 모양, script_from·script_until 포함)"],
 "ending": {"text": "바다칼국수 · 구미\n자세한 후기는 블로그에서", "place": "center_outro"}}
```


## 12-12 덧붙임 2: 해설형도 위 고정 제목 · 끝 큰 강조 (이슈 #18)
12-12 사용자 결정: 해설형에도 쇼츠 자막형처럼 위 고정 제목(A)과 끝의 큰 가운데 '자세한 후기는 블로그에서'(B)를 넣는다(써봄 렌더와 뮤즈 spec 모두. 써봄 쪽은 `docs/tasks/clips.md` "끝 블로그 안내").
- `headline`: 해설형도 쇼츠와 같은 모양 `{small, big, from: 0, until, draw}`(대본이 `top_title`을 줬거나 사용자가 적었을 때만, 없으면 null = 예전 해설형 클립). `draw`는 쇼츠와 같은 값(`style_shorts.TOP_Y` 등 + `captions.py`의 `top_small`·`top_big`). 끝 강조가 있으면 `until`은 마지막 장면 끝 + 강조 시간(영상 끝까지).
- `ending`(해설형): 예전 `{text: "자세한 후기는 블로그에", place: "bottom_small"}`(끝 2초 작은 안내)를 **바꿨다**: `{text: "자세한 후기는 블로그에서", at: total_seconds, seconds: 2.0, fade: 0.3, place: "center_outro", draw}`. 마지막 장면(추천 한 문장)이 끝난 **뒤** 붙는 카드라 영상 길이는 `total_seconds + ending.seconds`(`total_seconds`는 장면 합 그대로). 블로그 안내를 껐으면 null. 쇼츠의 `ending`도 `draw`가 생겼다(끝 장면 전체의 가게 이름 줄 + 안내).
- `ending.draw`(1080×1920 기준 px, `style_shorts.OUTRO_DIM`·`tagline_ink`·`style_story.OUTRO_CENTER`에서 바로 뽑음): `left`·`width`·`align`(글 상자 가운데 정렬), `dim`([r,g,b,a], 끝 장면 전체를 이 색으로 덮어 사진을 조금 어둡게. 알파 0~255), `tagline`(글 모양: `max_lines`, `font_index`, `font`, `size`, `color`, `stroke`, `shadow`, `box`, `line_gap`…, 위 제목 `small`과 같은 모양), `center_y`(해설형: 글 가운데 높이 960). 쇼츠는 `center_y` 대신 `name_top`(가게 이름 줄 위 y)·`name`(가게 이름 글 모양)이 있고 안내 글은 그 아래 이어진다.
- 견본 `u`(`samples[2]`, `scene: "outro"`): 마지막 장면 사진을 어둡게 하고 끝 강조(해설형은 가운데 안내 + 위 제목, 쇼츠는 가게 이름 + 안내 + 위 제목)를 그린 1080×1920 PNG. 서명·주인 확인·취소 뒤 404·열쇠 바꾸기·로그 가리기·위조 시험은 `s`·`t`와 똑같다(`muse.py`의 서명 주소 정규식에 `u` 한 글자만 더함: 허용 파일 밖이지만 배정서가 새 종류 `u`를 허락해서, 하는 일은 그것 하나). 견본 캐시 지문·실패 기억·잠금도 같다.
- `fonts`: 해설형은 자막 글꼴 다음에 끝 강조(쇼츠 안내와 같은 글자) 글꼴과, 위 제목이 있으면 그 글꼴이 더해진다(파일은 `f`·`g` 둘까지, 셋째부터는 쇼츠처럼 이름만).
- `instructions`에 한 문장: "ending이 있으면 마지막에 그 글을 draw대로 가운데 크게 보여 주세요(견본 u 모양 그대로, 장면이 끝난 뒤 ending.seconds 동안)."
- 예전 spec(해설형 `bottom_small`, `draw` 없음)과 예전 쇼츠 spec(`draw` 없는 `center_outro`)도 피드가 정상이다: `center_outro`면 `draw`를 읽을 때 만들어 낸다(시험 `test_old_story_spec_still_feeds`).

### 피드 응답 예(값은 가짜, 해설형 + 위 제목, 일부만)
```json
{"id": 23, "follow": "strict", "style": "story", "total_seconds": 7.5,
 "headline": {"small": "연말에 가기 좋은 곳", "big": ["구미 칼국수 맛집"], "from": 0, "until": 9.5,
  "draw": {"top": 274, "left": 150, "width": 780, "align": "center", "line_gap": 16, "small": "… (쇼츠와 같은 모양)", "big": "…"}},
 "ending": {"text": "자세한 후기는 블로그에서", "at": 7.5, "seconds": 2.0, "fade": 0.3, "place": "center_outro",
  "draw": {"left": 150, "width": 780, "align": "center", "dim": [0, 0, 0, 80], "center_y": 960,
   "tagline": {"max_lines": 2, "font_index": 0, "font": {"key": "hand", "family": "Gaegu Bold", "google_fonts": "Gaegu", "weight": 700},
               "size": 40, "min_size": 40, "color": "#ffffff", "stroke": {"width": 2, "color": "#000000aa"},
               "shadow": {"color": "#000000eb", "blur": 8, "offset_y": 3}, "box": null, "line_gap": 0.05, "letter_spacing": 0.05}}},
 "samples": [{"scene": "title", "url": "…/api/muse/media/s23.…"}, {"scene": "caption", "url": "…/media/t23.…"}, {"scene": "outro", "url": "…/media/u23.…"}],
 "…": "scenes·script·caption·fonts·reference는 그대로"}
```

### 해설형 끝 카드(12-12 사용자 답: 마지막 화면 전체가 어둡고 가운데 틀 안에 글자)
- `ending`(해설형)에 `kind: "end_card"`가 생겼다. 위 `center_outro`의 가운데 안내 한 줄은 **정보형 끝 카드와 같은 카드**로 바뀌었다(`center_y`·`dim`·`tagline`은 해설형에서 사라짐. 쇼츠 `ending.draw`는 그대로).
- `ending.draw`(해설형, 1080×1920 기준 px, `app/clips/end_card.py`의 계획에서 바로 뽑음): `kind: "end_card"`, `align: "left"`(줄은 왼쪽 정렬, x가 글 왼쪽 끝), `left`·`width`, `shade`(`{box: [0,0,1080,1920], color: "#0e0e0e", alpha: 185}` 화면 전체를 이 색·알파로 덮음), `lines`(위에서 아래 순서 — 각 줄 `kind`: `name`·`area`·`rule`·`label`·`value`·`tag`, `x`·`y`(줄 위)·`width`, 글이 있는 줄은 `text`·`lines`(미리 나눈 줄)·`font`·`font_index`·`size`·`color`·`line_gap`, `rule`은 `color`·`height`(2), `tag`는 `box`(`x`·`y`·`width`·`height`·`radius`·`color` 노란 둥근 상자)), `store`(`name`·`area`·`info`: 만든 때 굳힌 가게 정보. 견본이 이걸로 그린다).
- 가게 주소·영업시간·전화가 없으면 `lines`에 `name`·`area`·`rule`·`tag`만 있다. 위 제목이 있으면 카드는 제목 아래에서 시작한다. 블로그 주소(URL)는 카드에 없다.
- 견본 `u`는 이 끝 카드 프레임(사진 어둡게 + 카드 + 위 제목)이다. 서명·주인·취소·지문 캐시 규칙은 그대로.
- `fonts`(해설형): 자막 글꼴 다음에 위 제목 글꼴(있으면), 끝 카드를 켰으면 `display`(가게 이름)·`strong`(나머지)가 더해진다(파일은 둘까지, `lines[].font`에 글꼴 이름이 다 적혀 있다).
- `instructions`: "ending이 있으면 마지막에 화면을 어둡게 하고 견본 u의 카드 모양 그대로 보여 주세요(ending.draw의 줄들, 장면이 끝난 뒤 ending.seconds 동안)."

### 쇼츠 끝 카드(12-13 사용자 결정: 끝 카드를 모든 형에, 모양은 형마다)
- 쇼츠 `ending`도 `kind: "end_card"`가 생겼다. `text`는 `자세한 후기는 블로그에서`, `at`·`seconds`는 마지막 장면 그대로(해설형처럼 뒤에 붙지 않고 마지막 장면 위에 보인다). 예전 쇼츠 `ending.draw`의 `dim`·`name_top`·`name`·`tagline`은 새 spec에서 사라졌다(예전 spec은 읽을 때 만들어 내므로 피드는 그대로 정상).
- `ending.draw`는 해설형과 같은 `card_draw` 모양이다(`lines`·`shade`·`store`). 다른 점: `align: "left"`는 정보 줄(라벨·값)만, 이름·지역·꼬리 문구 줄은 줄마다 `align: "center"`(x가 가운데 좌표)이고 글자 모양이 `stroke`(`{width, color}`)·`shadow`·`text_box`(자막 띠 상자)·`letter_spacing`으로 적혀 있다. `tag`는 노란 상자 `box`가 아니라 `text_box`(자막 모양의 띠, 없을 수도). `shade`는 모든 형 공통 값(`#0E0E0E`, 알파 185)이다. `tag`는 흰 둥근 `text_box`(검은 글자, 42px 이상)이다(2026-12-13 보정). 카드는 위 고정 제목 아래 안전 영역 가운데에서 시작한다.
- 견본 `u`는 쇼츠 카드 프레임(어둡게 + 카드 + 위 제목)이다. 서명·주인·취소·지문 캐시 규칙은 그대로.
- 기본형·정보형은 뮤즈 맡기기 대상이 아니다(`muse_spec.STYLES` = 해설형·쇼츠 자막형만). 그래서 spec은 바뀌지 않는다.

## 12-15: 목소리 입히기(`kind: "voice"`, `with_voice`) (이슈 #51, 뮤즈 답 `docs/muse/2026-12-15-voice-answers.md`)
써봄이 만든 클립 MP4(자막·음악·효과 그대로)에 뮤즈가 **목소리만 입혀 같은 길이 MP4로** 돌려준다. **DB 리비전 없음**: `muse_requests.spec` JSON에 `kind`("voice", 없으면 `clip`)·`voice`를 담고, 결과 칸 `variant`(String(12))에 `with_voice`를 더했다.

### 흐름
1. 클립 화면(만들 곳 = 써봄, 영상 완성) "뮤즈 목소리" 카드 → 목소리 8개 중 고르기(지난번 고른 것이 기본 = 내 최근 voice 요청의 `spec.voice`, 없으면 `bright-female`) → [뮤즈에게 목소리 입히기] = `POST /api/clips/{id}/muse-voice` `{base_updated_at, voice, note}`(voice를 비우면 지난번 목소리).
2. 막는 조건: 남의 클립 403 · 영상 완성이 아님 409 · 켜진 열쇠 없음 409 · **녹음한 목소리가 들어 있음(`voice_status=ready`) 409**(화면은 `muse_voice_blocked`로 버튼을 막고 까닭을 보임) · 모르는 voice 400 · 같은 글에 가져간(taken)·다른 종류·다른 클립의 열린 요청이 있음 409. 대기 중인 같은 클립의 voice 요청만 취소하고 새로 낸다.
3. 뮤즈는 피드로 가져가 써봄 영상을 받고, 오디오만 합성해(영상은 stream copy) `POST /api/muse/results`로 `with_voice` 칸에 올린다.

### 피드 voice 항목(값은 가짜. 자막 요청 항목과 달리 `media`는 빈 배열, `samples`·`fonts`·`headline`·`ending` 없음)
```json
{"id": 31, "kind": "voice", "follow": "strict", "outputs": ["with_voice"], "voice": "warm-female",
 "title": "…", "body_text": "…", "place": "…", "store_name": "…", "store_address": "…", "media": [],
 "request_note": "", "created_at": "2026-12-15T09:00:00+00:00",
 "instructions": "영상의 그림·자막·음악·길이는 바꾸지 말고 목소리만 더한다. 음악은 목소리가 나올 때 줄인다. …",
 "video": {"url": "…/api/muse/media/w31.1797463037.<서명>", "seconds": 7.5}, "total_seconds": 7.5,
 "script": "구미에서 칼국수 찾으면 바지락이 가득 들어가요 국물이 시원해요",
 "scenes": [{"index": 1, "at": 0.0, "seconds": 2.5, "text": "구미에서 / ==칼국수== 찾으면", "narration": "구미에서 칼국수 찾으면", "script_from": 0, "script_until": 14},
            {"index": 2, "at": 2.5, "seconds": 3.0, "…": "…"}]}
```
- 자막 요청 항목은 그대로다(`kind` 칸 없음 = clip).
- 새 미디어 종류 `w`: `/api/muse/media/w{요청 id}.{만료}.{서명}` = 그 voice 요청의 써봄 완성 MP4(서명·Bearer·주인·열쇠 바꾸기 규칙은 p·v와 같다). 요청이 열려 있고(waiting·taken) 글이 완성 상태이며, **요청한 뒤 영상을 다시 만들지 않았을 때만**(`video_stamp`) 열린다. 아니면 같은 404. voice가 아닌 요청 id로 만든 `w` 주소도 404.
- `voice`: `bright-female`(기본), `lively-female`, `warm-female`, `nasal-female`, `comic-male`, `rough-male`, `resonant-male`, `deep-narrator`. 숏폼 요청만 `shortform-1`·`shortform-2`·`shortform-3`(ElevenLabs 디자인 목소리, 크레딧 사용 1편 약 300~400, 12-23 #117)도 온다. 숏폼 기본값은 `resonant-male`(12-29 #194, 무료. 이 편에 맡긴 적이 있으면 그 목소리, 목소리가 안 적힌 옛 요청은 `shortform-3`), 클립은 이 이름을 모르는 목소리로 400.

### 결과 받기 규칙(`POST /api/muse/results`, 인증·한도·크기·mp4·h264/aac·120초·95MB 검사는 그대로)
| 요청 종류 | 받는 칸 | 그 밖 칸 | 길이 |
|---|---|---|---|
| voice | `with_voice`만 | `with_subs`·`no_subs`면 400 | 원본(`video.seconds`)과 ±0.5초 넘게 다르면 422 |
| clip(예전 포함) | `with_subs`(+예전 `no_subs`) | `with_voice`면 400 | 지금처럼 |
- 칸 이름 검사는 영상을 읽기 전에, 길이는 ffprobe 뒤에 한다. 걸리면 이번에 받은 파일을 모두 지우고 요청 상태는 그대로.
- voice 요청의 결과·`notes`는 클립 화면 "뮤즈 목소리" 카드에 "써봄 영상 / 목소리 입힌 영상"으로 나란히 보인다. 클립 응답의 `muse`·`muse_result`는 이제 자막 요청만, 목소리 요청은 `muse_voice`·`muse_voice_result`(+`muse_voice_last`·`muse_voice_blocked`)로 따로 간다. 지우기는 기존 뮤즈 영상 지우기(`DELETE /api/muse/requests/{id}`)와 같다.

## 12-23: 숏폼은 새 영상이 나오면 예전 목소리 판을 지운다 (이슈 #126)
- 영상 만들기가 저장되는 커밋에서, 예전 영상(`spec.video_stamp`가 새 `video_path`와 다름)의 `voice` 요청을 `cancelled`로 닫고 `with_voice` 결과 행을 지운다. 파일은 커밋 뒤에 지운다. 늦게 온 결과는 404. 클립·`narration`·지금 목소리는 그대로.
- 화면: 완성 영상에 목소리가 들어 있으면 "뮤즈 목소리" 카드는 없고, 남은 예전 판(과 열린 요청의 취소)만 접어서 보인다.

## 12-23: 목소리 먼저(`kind: "narration"`, `narration`) (이슈 #122)
숏폼 대본을 뮤즈가 자연스러운 속도로 읽어 **소리 파일 하나**로 돌려준다. 써봄이 영상을 그 목소리에 맞춘다. 앱 안의 흐름·검사·겹침 규칙은 `docs/tasks/shortform-design.md` 3-8. 예전 `voice`·`clip` 항목은 한 글자도 바뀌지 않았다. DB 리비전 없음(`muse_requests.status`에 `received`·`checking` 값이 생겼고 이 종류만 쓴다).

### 피드 narration 항목(값은 가짜)
```json
{"id": 57, "kind": "narration", "source": "shortform", "follow": "strict", "outputs": ["narration"],
 "formats": ["m4a", "mp3", "wav", "mp4"], "voice": "shortform-3",
 "title": "바나나가 베리라고?", "body_text": "(script와 같음)", "place": "", "store_name": "", "store_address": "", "media": [],
 "request_note": "", "created_at": "2026-12-23T09:00:00+00:00",
 "instructions": "…", "reading": "…",
 "script": "바나나는 베리예요 딸기는 베리가 아니에요",
 "scenes": [{"n": 1, "text": "바나나는 / ==베리==예요", "narration": "바나나는 베리예요", "script_from": 0, "script_until": 9},
            {"n": 2, "…": "…"}],
 "total_seconds": {"min": 14.0, "max": 17.8, "limit": 120},
 "attempt": 2, "max_attempts": 3,
 "previous_issues": [{"scene": 2, "issue": "너무 빨라요(초당 9.8음절). 서두르지 말고 자연스럽게 읽어 주세요"}]}
```
- 영상 주소(`video`)가 없다. 낡음은 `video_stamp`가 아니라 대본으로 본다.
- `previous_issues`의 `scene`이 `null`이면 전체에 대한 까닭이다. 첫 부탁이면 빈 배열.
- `total_seconds`의 `min`~`max`는 이 대본을 자연스럽게 읽은 길이(초당 5.5~7음절 + 장면 사이 쉼)라 60초를 넘을 수 있다. `limit`은 받을 수 있는 가장 긴 길이.
- 다시 부탁은 **새 `id`**로 온다. 앞 `id`로 보내면 404.

### 결과 받기 규칙(`POST /api/muse/results`, 인증·크기·한도는 그대로)
| 경우 | 응답 |
|---|---|
| `narration` 칸에 m4a·mp3·wav 또는 소리 든 mp4(내용은 ffprobe로 본다, 확장자는 안 본다), 120초 이하 | 200, 요청은 `received`(곧 자동 검사) |
| 소리 트랙 없음·모르는 형식·읽을 수 없음·120초 넘음 | 422 |
| narration 요청에 다른 칸, 또는 다른 요청에 `narration` 칸 | 422 |
| 취소·낡음·앞 `id`·남의 요청 | 404 |
- 길이 ±0.5초 규칙은 쓰지 않는다(예전 `voice`에는 그대로).
- 검사 중·검사 뒤에 같은 `id`로 다시 보내면 파일을 바꾸고 다시 검사한다.
