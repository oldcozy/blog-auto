# 모든 에이전트 공통 규칙

구성(2026-11-17 사용자 결정): **메인 세션 = 조정 + 공통 담당**, 그 아래 **기능별 에이전트 5개(블로그, 카드뉴스, 체험단, 후기, 클립)**(클립은 2026-12-03 사용자 결정으로 추가). Orca에서 기능 에이전트는 메인 작업 폴더 아래의 고정 작업 폴더(worktree)에 하나씩 떠 있다.

## 모두 지킬 것
- 작업 전에 `CLAUDE.md`를 읽는다. 대화와 보고는 한국어로 한다. 사용자에게 보이는 문구는 쉬운 한국어로 쓴다.
- **자기 기능 파일만 고친다.** 공통 파일(아래 "메인 담당")을 바꿔야 하면 고치지 말고 메인에 무엇이 왜 필요한지 보낸다(Orca 워커는 `ask`). 메인이 고쳐 `main`에 넣으면 받아서 이어 간다.
- **자기 작업 폴더에서만** 일한다. `D:\dev\blog-auto`(메인 폴더, 실행 중인 앱이 연결됨)의 파일을 고치지 않는다.
- 실행 중인 앱(http://localhost:3000, :8000)에 요청하지 않는다. 컨테이너·연결기를 재시작·재빌드하지 않는다(메인만 한다). 실제 Codex(`codex exec`)와 실제 Aside(`aside exec`)를 부르지 않는다(사용량·계정 위험).
- 네이버에 자동화 브라우저로 접속하거나 로그인하지 않는다. 무신사·카카오 사이트를 직접 읽지 않는다. 탐지 회피 기능을 넣지 않는다.
- **커밋은 자기 브랜치에만** 한다(작성자 oldcozy, 메시지 끝에 Co-Authored-By 줄). 제목은 `종류(영역): 한 일`(아래 "커밋·브랜치 규칙"). `main` 합치기와 푸시는 메인만 한다.
- 일을 시작할 때 `git merge main`으로 최신 `main`을 받는다. 충돌이 자기 기능 파일이면 직접 풀고, 공통 파일이면 메인에 알린다.
- **DB 스키마(모델·Alembic) 변경은 메인이 한다.** 필요한 칸·표를 메인에 보내면 메인이 리비전 번호를 정하고 `main`에 넣는다(두 에이전트가 같은 번호를 만들면 꼬인다).
- 여러 기능이 같이 쓰는 파일(`backend/app/worker.py`)은 **자기 기능 부분만** 고친다. API는 기능별 파일로 나뉘어 있다(2026-12-02): `routes_common.py`·`routes.py`(묶는 파일)는 메인 담당이다. 다른 기능 부분이나 공용 함수는 메인에 요청한다.
- **화면 모양은 공용 부품·공용 클래스만 쓴다**(`docs/ui-guide.md`). 버튼·탭·쪽 넘기기·설정 버튼·범위 전환처럼 여러 화면에 나오는 모양을 자기 화면 안에서 새로 만들지 않는다. 공용에 없으면 메인에 요청한다.

## 커밋·브랜치 규칙 (2026-12-02부터, infra 저장소와 같은 규칙)
- 제목: `종류(영역): 한 일` 한 줄, 72자 안쪽, 쉬운 한국어, 끝에 마침표 없음. 예) `fix(trials): 아무것도 못 읽은 결과는 실패로 닫기`
- 종류: `feat`(새 기능) `fix`(고침) `docs`(문서만) `test`(시험만) `refactor`(동작 그대로 정리) `ci`(워크플로) `chore`(설정·그 밖)
- 영역(담당 표와 같다. 여러 영역이면 가장 큰 것 하나)
  - `blog`: 글·문체·참고 블로그·대표 이미지·사진(`posts_api.py`, `style_api.py`, `ai/`, `cover.py`, `images.py`, 글 화면)
  - `cards`: 카드뉴스(`cards/`, `collections_api.py`, `insta_brand.py`, 카드뉴스 화면)
  - `trials`: 체험단(`trials/`, `scripts/trial_agent.py`, 체험단 화면)
  - `reviews`: 상품 후기(`reviews/`, `ai/reviews.py`, `scripts/review_jobs.py`, 후기 화면)
  - `clips`: 클립(세로 짧은 영상)(`clips/`, `ai/claude_code.py`, 클립 화면)
  - `common`: 공통 코드(모델·Alembic·인증·계정·설정·워커·`routes_common.py`·`agent_common.py`·`timeutil.py`, 공용 화면 틀·`lib/api/core.ts`, 테스트 틀)
  - `server`: 운영(`scripts/server/**`, Docker·compose, `.env.example`)
  - `cicd`: 자동 시험·배포 설정(`.github/**`)
  - `docs`: 문서만(`docs/**`, `CLAUDE.md`의 설명)
  - `repo`: 규칙·설정 파일(`.claude/**`, `.githooks/**`, `.gitignore` 등)
- 본문(필요할 때만): 한 줄 띄우고 **왜** 바꿨는지, 실제 서버·Codex·Aside에서 확인했는지. 긴 설명은 제목이 아니라 본문에 쓴다. 끝에 Co-Authored-By 줄.
- 한 커밋에는 한 가지 일만. 비밀값·`.env`는 넣지 않는다.
- 브랜치: 기능 담당은 `oldcozy/blog`, `oldcozy/cards`, `oldcozy/trials`, `oldcozy/reviews`, `oldcozy/clips`. 메인이 `main`에 합친다(합치는 커밋 제목은 git 기본 그대로).
- 제목 형식은 `.githooks/commit-msg`가 확인한다. 저장소를 새로 받으면 한 번: `git config core.hooksPath .githooks`(작업 폴더(worktree)들은 같은 설정을 같이 쓴다. `main`을 받아야 훅 파일이 생긴다).
- 지난 커밋(이 규칙을 넣기 전 것)은 고치지 않는다.

## 담당 나누기
| 담당 | 파일 |
|---|---|
| **메인(공통)** | `backend/app/drawing.py`(카드·대표 이미지 공통 그리기 도구), `agent_common.py`, `timeutil.py`, `ops.py`, `routes_common.py`, `backend/app/models.py`, `backend/alembic/**`, `alembic.ini`, `auth.py`, `users.py`, `config.py`, `db.py`, `main.py`, `logging_config.py`, `worker_state.py`, `backend/tests/conftest.py`, `test_auth.py`, `test_accounts.py`, `test_migrations.py`, Docker·`.env.example`·requirements, `frontend/app/layout.tsx`, `globals.css`, `AppBar.tsx`, `proxy.ts`, `next.config.ts`, `frontend/lib/session.ts`·`storage.ts`, `app/login`·`account`·`admin`, `CLAUDE.md`, `docs/HANDOFF.md`, `.claude/**` |
| **블로그** | `backend/app/ai/**`, `images.py`, `cover.py`, `references.py`, `posts_api.py`(글·버전·검토·사진·대표 이미지)·`style_api.py`(문체 샘플·참고 블로그), `worker.py`의 글(posts)·문체·참고 블로그 부분, `frontend/app/page.tsx`·`new`·`posts`·`style`·`paste-test`, `BodyPreview.tsx`·`PublishSteps.tsx` 등 글 화면 컴포넌트, `lib/clipboard.ts`·`draftStore.ts`, 관련 테스트 |
| **카드뉴스** | `backend/app/cards/`, `insta_brand.py`, `collections_api.py`(모음·카드 만들기·브랜드), `worker.py`의 모음(collections)·카드 부분, `frontend/app/collections/**`, `InstaSteps.tsx` 등 카드 화면 컴포넌트, `docs/tasks/insta-cards.md`, 관련 테스트 |
| **체험단** | `backend/app/trials/**`, `scripts/trial_agent.py`(체험단 작업과 연결기 실행 반복), `scripts/aside_common.py`(연결기 공용 뼈대: API·재시도·Aside 실행·세션 제어·기록, 2026-12-03 분리), `scripts/trial_prompts.py`(Aside 지시문, 고정 테스트 `tests/agent_prompts/`)·`run_trial_agent.ps1`·`install_trial_agent_task.ps1`, `frontend/app/trials/**`, `Trial*.tsx`·`Trials.module.css`, `docs/tasks/trials*.md`, 관련 테스트 |
| **후기** | `backend/app/reviews/`(패키지: `api`·`agent_api`·`syncs`·`daily`·`polishing` 등. `app/review_agent.py`는 예전 이름을 다시 내보내는 얇은 파일), `backend/app/ai/reviews.py`(첨삭 지시문), `scripts/review_jobs.py`·`scripts/review_prompts.py`(연결기의 후기 작업과 쿠팡 Aside 지시문), `worker.py`의 후기 첨삭 부분, `frontend/app/reviews/**`, 후기 화면 컴포넌트, `docs/tasks/product-reviews.md`, 연결기의 후기 작업(`scripts/review_jobs.py`로 분리, `trial_agent.py`에는 부르는 자리만), 관련 테스트. **후기의 Aside 작업(쿠팡 등록·가져오기·다른 구매자 리뷰 읽기)까지 전부 후기 담당**(2026-11-17 사용자 지적: 체험단 담당이 후기 일을 하지 않는다) |
| **클립** | `backend/app/clips/`(패키지: API·대본·영상 만들기·음악), `backend/app/ai/claude_code.py`(Claude Code 실행, 다른 기능도 쓸 수 있게 일반 함수로), `worker.py`의 클립 부분, `frontend/app/clips/**`, `Clip*.tsx`·클립 화면 CSS 모듈, `frontend/lib/api/clips.ts`, `docs/tasks/clips.md`, 관련 테스트 |

프런트 API는 기능별 파일이다(2026-12-02에 `lib/api.ts`를 나눔): `frontend/lib/api/posts.ts`(블로그), `collections.ts`(카드뉴스), `trials.ts`(체험단), `reviews.ts`(후기), `clips.ts`(클립), `core.ts`·`account.ts`(메인). 화면은 지금처럼 `@/lib/api`에서 가져다 쓴다(`lib/api.ts`는 다시 내보내기만 한다). 다른 기능 파일의 타입이 필요하면 `import type`으로 가져오고, 값(함수·상수)은 `core.ts`의 것만 가져다 쓴다(서로 물리는 import를 막으려고). 어디에도 안 맞는 파일은 메인에 묻는다.

## 확인 명령 (자기 작업 폴더 루트에서)
- 백엔드 테스트(회사 PC, 호스트 Python): `cd backend && D:\dev\blog-auto\backend\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
- 백엔드 테스트(집 PC, 호스트 Python 없음, Git Bash, 작업 폴더에 `.env`가 없어도 됨): `MSYS_NO_PATHCONV=1 docker run --rm -v "<작업폴더>/backend:/app" -v "<작업폴더>/scripts:/scripts" -w /app blog-auto-backend sh -c "pip install -q -r requirements-dev.txt >/dev/null 2>&1; python -m pytest -q -p no:cacheprovider"` (전체: 회사 PC 6~8분, 집 PC 컨테이너 약 10분)
- 프런트 타입 검사: `frontend\node_modules`가 없으면 메인 폴더 것을 연결한다(PowerShell) `New-Item -ItemType Junction -Path frontend\node_modules -Target D:\dev\blog-auto\frontend\node_modules`, 그다음 `cd frontend && node node_modules\typescript\bin\tsc --noEmit -p .`. 작업 폴더를 지울 때는 이 연결부터 `cmd /c rmdir frontend\node_modules`로 끊는다(원본이 지워지지 않게). 집 PC는 호스트에 node가 없으므로 `docker run --rm -v "<작업폴더>/frontend:/app" -w /app node:22 sh -c "npm ci --silent && npx tsc --noEmit"`.
- 화면 확인(`next dev`): 작업 폴더에서는 위의 node_modules 연결 때문에 `.next/.../manifest.json`이 없다며 500이 난다(2026-12-03 체험단·클립 워커가 겪음). `frontend`를 node_modules까지 임시 폴더(예: `D:\tmp\<이름>-ui`)에 복사해서 띄우고, 끝나면 그 폴더를 지운다. 백엔드는 임시 SQLite·`AI_PROVIDER=fake`로 띄운다.

## 보고 형식
1. 바꾼 파일과 바꾼 이유(짧게), 커밋 해시
2. 실행한 확인과 결과(실패가 있으면 그대로)
3. 확인하지 못한 것, 메인이나 사용자에게 필요한 것(공통 파일 변경 요청 포함)
4. `발견:` 일하다 본 다른 문제(자기 기능 밖 포함). 버그는 재현 조건, 정리 거리는 파일:줄을 한 줄씩 적는다. 메인이 `docs/BACKLOG.md`에 올린다. 없으면 '발견: 없음'으로 적는다.
