# 작업: 홈 "한눈에 보기" (2026-11-17)

## 사용자 결정
첫 화면(`/`)을 **오늘 할 일 + 기능별 요약 카드 3개(체험단·블로그·카드뉴스)** 로 만든다. 블로그 목록은 `/blog`로 옮겼다(메인, 상단 메뉴: 홈 · 블로그 · 카드뉴스 · 체험단). 화면 모양은 메인이 한 곳(`app/page.tsx`, `components/home/*`)에서 그려 세 카드가 같은 디자인이 되게 하고, **각 기능 담당은 자기 요약 데이터 API만** 만든다.

## 공통 응답 모양 (`HomeSummary`)
모든 숫자·할 일은 **로그인한 사용자 자신의 것**만(계정 규칙).
```json
{
  "stats": [ {"key": "drafts", "label": "확인할 초안", "value": 2, "href": "/blog?tab=todo"} ],
  "todos": [ {"key": "post-12", "title": "앙호두 초안 확인", "detail": "초안이 다 됐어요", "href": "/posts/12",
              "action": "확인하기", "due_days": null, "priority": 20} ],
  "updated_at": "2026-11-17T10:00:00+09:00"
}
```
- `stats`: 카드에 보일 숫자 2~4개(순서대로 보임). `value`는 정수, 값이 없으면 `null`(화면은 "–"). `href`는 누르면 갈 곳(없으면 null). `label`은 짧게(6자 안팎).
- `todos`: 지금 해야 할 일(최대 5개). `priority`가 작을수록 위(마감 임박 0~9, 확인 필요 10~19, 그 밖 20~). `due_days`는 마감까지 남은 날(오늘 0, 지나면 음수, 없으면 null). `action`은 버튼 글자(4~6자).
- 실패해도 다른 카드가 보이도록 각 API는 독립.

## 기능 담당이 만들 것
| API | 담당 | stats(예) | todos(예) |
|---|---|---|---|
| `GET /api/home/blog` | 블로그 | 확인할 초안(draft) · 올릴 글(approved) · 이번 주 올림(최근 7일 published) · 쓰는 중(queued/generating) | 초안 확인(draft, 최근 것부터 최대 3, priority 20), 실패한 글 다시 쓰기(priority 15) |
| `GET /api/home/cards` | 카드뉴스 | 완성(draft) · 올림 완료 · 쓰는 중 | 완성됐는데 아직 안 올린 카드뉴스(priority 25), 실패(priority 15) |
| `GET /api/home/trials` | 체험단 | 오늘 새로 올라옴(매일 소식 today.new, 기록 전이면 null) · AI 후보(new/planned) · 발표 대기(applied) · 받기 전(selected) | 후기 마감 임박(received, review_days_left ≤ 5, priority = 남은 날, 버튼 '글 쓰기' → `/new?trial=<id>`), 발표 지남 결과 확인(발표일 지난 applied가 있으면 1줄, priority 12, → `/trials?tab=applied`), Aside 로그인 풀림(마지막 작업이 로그인 화면이라 멈춤, priority 5, → `/trials`) |

- 응답 스키마는 백엔드 공용 `HomeSummary`(메인이 `backend/app/schemas.py`에 둔다: `HomeStat`, `HomeTodo`, `HomeSummary`)를 쓴다. 각 기능은 자기 라우터 파일에 엔드포인트만 더한다(블로그·카드뉴스는 `routes.py`의 자기 부분, 체험단은 `app/trials/routes.py`).
- 테스트: 내 것만 셈(다른 계정 것 제외), 숫자·할 일 규칙, 빈 상태.
- 화면 `href`의 탭 지정(`/blog?tab=todo`, `/trials?tab=applied` 등)은 각 목록 화면이 주소의 `tab`을 읽어 그 탭을 열게 한다(각 담당, 지금 기억된 탭보다 주소가 먼저).

## 메인이 만드는 것
- `app/page.tsx` 홈: 인사("○○님, 오늘의 써봄") + 날짜, **오늘 할 일**(세 API의 todos를 priority·due_days로 합쳐 최대 6개), **요약 카드 3개**(체험단·블로그·카드뉴스, stats + 주 버튼: [후보 보기] [+ 새 글] [+ 새 카드뉴스]). 휴대폰 세로 쌓기, PC 3열. 제목에만 고운바탕(`--font-brand`).
- `components/home/` 공용 조각, `lib/api.ts`의 `homeApi`와 타입.
- 상단 메뉴 '홈', 블로그 목록 `/blog` 이동(완료).

## 숏폼 할 일과 묵은 줄 (2026-12-31, 이슈 #228)
- `GET /api/home/shortforms`(`HomeSummary`): 로그인한 사용자 자기 편만. 요약 카드는 없어 `stats`는 빈 목록이고, 홈은 `todos`만 할 일에 합친다(실패해도 다른 것은 보임).
  - 사람 차례인 편(`states.NEXT_ACTION`: 주제 고르기·대본 확인·그림·목소리 고르기·영상 확인). 일하는 중·완성·그만둔 편은 뺀다.
  - 제목 칸은 편 이름만(긴 제목에 할 일이 잘리지 않게), 아랫줄(`detail`)에 할 일: "주제를 고를 차례예요" · "대본을 확인할 차례예요" · "그림과 목소리를 고를 차례예요" · "영상이 다 됐어요, 확인해 주세요". 버튼 `확인하기`, 누르면 `/shortform/<id>`. 최근 것부터 합쳐 최대 4개.
  - priority: 영상 확인 13, 나머지 18. 오류가 남아 있는 편은 15이고 아랫줄은 까닭 첫 줄(`doll.plain`).
  - `research`·`candidates`·`description` 같은 큰 칸은 DB에서 읽지 않는다.
- 묵은 줄: 클립의 '대본 확인'과 카드뉴스의 '올리기'는 `updated_at`이 14일 넘게 지났으면 할 일에 넣지 않는다. 실패 줄, 숫자(`stats`), 목록 화면은 그대로이고 자료도 바꾸지 않는다.
