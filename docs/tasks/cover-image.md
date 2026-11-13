# 작업: 대표 이미지(커버) 자동 생성 (blog-auto)

먼저 저장소의 `CLAUDE.md`와 `frontend/AGENTS.md`를 읽는다. 대화와 커밋 메시지, 코드 주석은 한국어로 쓴다.
이 Next.js(16.x)는 학습 데이터와 다를 수 있다. 프런트 코드를 쓰기 전에 `frontend/node_modules/next/dist/docs/`의 관련 문서를 확인한다.

## 배경
네이버 맛집 블로그에서 흔한 "대표 이미지": 올린 사진 4장을 2×2로 붙인 정사각형(900×900) 위 가운데에
큰 흰 글씨 제목(가게 이름)과 그 아래 작은 흰 글씨 한 줄(특징, 예: "미나리·야채·볶음밥 무한리필")을 얹은 이미지.
글자는 그림자나 반투명 어두운 띠로 어떤 사진 위에서도 읽혀야 한다. 사용자는 이 이미지를 저장해 네이버 글 맨 앞에 직접 넣는다.

## 요구사항
백엔드(`backend/app/`):
- 새 모듈 `cover.py`: Pillow로 커버를 만든다. 입력은 사진 파일 경로 1~4장, 제목, 부제. 1장이면 꽉 채움, 2장이면 좌우, 3장이면 위 1장+아래 2장, 4장이면 2×2. 각 칸은 비율을 유지하며 가운데를 잘라 채운다(찌그러뜨리지 않음). 제목이 길면 글자 크기를 줄이거나 두 줄로 나눈다. 결과는 JPEG.
- 한글 글꼴: 설정 `COVER_FONT_PATH`(환경변수, `config.py`). 비어 있으면 알려진 위치를 차례로 찾는다: Docker 이미지의 나눔 글꼴(아래 Dockerfile에서 설치), Windows `C:\Windows\Fonts\malgunbd.ttf`·`malgun.ttf`. 하나도 없으면 명확한 오류 메시지(500이 아닌 4xx/5xx 중 적절한 것과 한국어 설명).
- `backend/Dockerfile`: 한글 굵은 글꼴 설치(예: `apt-get install -y --no-install-recommends fonts-nanum` 후 apt 목록 정리). 이미지 크기 증가를 최소화.
- API(`routes.py`에 추가, 기존 엔드포인트 동작은 바꾸지 않음):
  - `POST /api/posts/{id}/cover` 본문 `{ "photo_ids": [..최대 4개, 이 글의 사진만], "title": str, "subtitle": str }` → 커버를 만들어 업로드 폴더의 `{post_id}/cover.jpg`에 저장하고 `{ "url": "/api/posts/{id}/cover?v=<수정시각>" }` 반환. `photo_ids`가 비면 앞에서부터 4장. 제목 기본값은 가게 이름(`store_name`, 아직 없을 수 있으니 `getattr`로 안전하게) → 없으면 `place`. 제목·부제 길이 제한.
  - `GET /api/posts/{id}/cover` → 저장된 커버 JPEG(없으면 404). 기존 사진 내려주기(`/api/photos/{id}`)와 같은 방식.
  - 글을 지우면 커버 파일도 함께 지워지는지 확인(글 폴더째 지운다면 이미 됨).
- 커버 생성 로그는 `extra={"job_id": post_id, "stage": "cover"}`.

프런트(`frontend/`):
- 글 화면(`frontend/app/posts/[id]/page.tsx`)의 **승인 뒤 복사 영역 근처**에 "대표 이미지" 카드를 추가한다. 새 컴포넌트 `frontend/components/CoverMaker.tsx`에 대부분을 두고 page.tsx에는 끼워 넣는 몇 줄만 추가한다.
  - 사진 썸네일 중 최대 4장 고르기(기본 앞 4장, 순서는 고른 순서), 제목·부제 입력(제목 기본값은 가게 이름 또는 장소), "만들기" 버튼 → 미리보기 이미지 → "저장" 링크/버튼(휴대폰에서도 저장 가능하게: `<a download>` 우선, 가능하면 Web Share API로 파일 공유).
  - 휴대폰 화면 우선.
- `frontend/lib/api.ts`에 커버 API 함수 추가.

## 수정해도 되는 곳 / 건드리지 말 것
수정 가능: `backend/app/cover.py`(새 파일), `backend/app/routes.py`(커버 엔드포인트 추가만), `backend/app/config.py`(설정 한 줄), `backend/Dockerfile`, `backend/tests/test_cover.py`(새 파일), `.env.example`(설정 설명), `frontend/components/CoverMaker.tsx`(새 파일), `frontend/app/posts/[id]/page.tsx`(카드 끼워 넣기만), `frontend/lib/api.ts`(함수 추가만), `CLAUDE.md`(구조 목록에 한 줄).
**건드리지 말 것**: `backend/app/ai/`, `models.py`, `schemas.py`의 기존 모델, `alembic/`, `frontend/components/BodyPreview.tsx`, `frontend/components/DecorFields.tsx`, 업로드 화면. 코디네이터가 같은 시간에 이 파일들을 고친다.

## 실행과 확인
- 이 작업 폴더는 별도 worktree다. 백엔드 테스트는 worktree의 `backend`에서 `D:\dev\blog-auto\backend\.venv\Scripts\python -m pytest`(원래 저장소 가상환경 사용).
- 프런트는 worktree의 `frontend`에서 `npm ci` 후 `npm run build`.
- **`docker compose`는 실행하지 않는다. 원래 저장소의 Docker 앱(localhost:3000/8000)에 요청을 보내지 않는다**(지난번 다른 작업자가 실수로 실제 앱에 글을 올려 AI 사용량을 썼다). 코디네이터가 합친 뒤 Docker로 확인한다.

## 끝났다는 근거 (worker_done에 담을 것)
1. 테스트: 1·2·3·4장 배치 크기와 900×900 결과, 다른 글의 사진 id 거절, 사진 없는 경우, 글꼴 없을 때 오류 메시지, GET 404/200, 긴 제목 처리.
2. 생성 예시 이미지 1장을 `backend/tests/` 밖 임시 폴더에 저장하고 경로를 알려준다(눈으로 확인용, 커밋하지 않음).
3. `pytest` 전체 통과, `npm run build` 성공 출력.
4. 변경 파일 목록과 설계 판단.
5. 브랜치에 커밋(한국어 메시지, 마지막 줄 `Co-Authored-By: Codex <noreply@openai.com>`). 푸시하지 않는다.
테스트나 빌드가 실패한 채 끝나면 실패로 보고한다.
