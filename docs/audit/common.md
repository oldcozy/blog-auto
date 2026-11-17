# 공통 영역 점검 목록 + 서버 이전 준비 (2026-11-18)

메인(공통) 담당 파일을 읽고 일부를 로컬에서 실행해 적었다. 코드와 테스트는 고치지 않았다. 확인에 쓴 임시 코드는 저장소 밖(임시 폴더)에서 돌리고 지웠다.

범위: `backend/app/models.py`, `backend/alembic/**`·`alembic.ini`, `auth.py`, `users.py`, `config.py`, `db.py`, `main.py`, `logging_config.py`, `worker_state.py`, `backend/tests/conftest.py`·`test_auth.py`·`test_accounts.py`·`test_migrations.py`, Dockerfile 2개, `docker-compose.yml`·`docker-compose.override.yml`, `.env.example`, requirements, `frontend/app/layout.tsx`·`globals.css`, `AppBar.tsx`·`SettingsLink.tsx`·`NewLink.tsx`·`ScopeSwitch.tsx`·`WorkerNotice.tsx`, `frontend/proxy.ts`·`next.config.ts`, `frontend/lib/session.ts`·`storage.ts`·`theme.ts`(그리고 `lib/api.ts`의 계정·요청 부분), `frontend/app/login`·`account`·`admin`, 문서(`CLAUDE.md`, `docs/INFRA.md`, `.claude/agent-rules.md`)와 코드의 일치.

## 0. 실행한 확인

- `pytest tests/test_migrations.py tests/test_auth.py tests/test_accounts.py` → **54개 통과**(회사 PC, SQLite). 모델과 마이그레이션 차이 검사(`test_migrations_match_models`)도 통과 → SQLite 기준으로는 `models.py`와 Alembic 머리(0029)가 같다. 리비전 사슬 0001→0029는 끊긴 데 없이 한 줄이다.
- 전체 백엔드 테스트(`pytest -q`, 기본 순서): **894 통과, 1 건너뜀**, 4분 43초. 기본(알파벳) 순서에서는 `test_accounts.py`가 카드뉴스 테스트보다 먼저 돌아 M2가 드러나지 않는다. 순서를 바꾸면 실패한다(M2 재현).
- 연결기 경로 점검(앱의 라우트를 읽어 의존성 확인): `/api/trials/agent/*` 15개, `/api/reviews/agent/*` 8개 **모두** `authenticate_agent`가 걸려 있다. 나머지 `/api/*`는 미들웨어가 로그인을 강제한다(의존성에 `current_user`가 없는 것은 `/api/cover/styles`, `/api/cards/styles` 두 개뿐이고 이것도 미들웨어에 막힌다). 로그인 없이 열린 것은 `/health`, `/docs`, `/redoc`, `/openapi.json`, `/api/session`·`/api/login`·`/api/logout`.
- 잠금 해제 모드 측정: `/api/session` 평균 11.4ms, `/health` 2.5ms, `users.local_user()` 한 번 7.3ms(M6).
- 문제 없음으로 본 것: 사진·대표 이미지·카드 파일은 DB id로 찾고 파일 이름은 서버가 만든다(경로 조작 여지 없음). 로그인 뒤 돌아갈 주소(`next`)는 `proxy.ts:20-25`와 `lib/api.ts:222-230` 두 곳에서 같은 출처만 허용한다. 쿠키는 HttpOnly·SameSite=Lax·호스트 전용(Domain 없음), 비밀번호를 바꾸면 그 계정의 기존 쿠키가 모두 무효, 사용 중지 계정은 쿠키가 있어도 막힌다. 연결기 토큰은 32바이트 이상일 때만 켜지고 상수 시간 비교다.

## 1. 점검 목록 (영향 높은 순)

| ID | 종류 | 위치(파일:줄) | 내용 | 재현/근거 | 영향 | 크기 | 제안 |
|---|---|---|---|---|---|---|---|
| M1 | 버그 | `backend/app/auth.py:291-302`, `frontend/app/admin/users/page.tsx:66-70`, `125-145` | 관리자가 **사용자 관리 화면에서 자기 비밀번호를 '새로 정하기'** 하면 그 자리에서 로그인이 풀린다. `PATCH /api/users/{id}`는 비밀번호 해시만 바꾸고 쿠키를 다시 주지 않는다(서명 키가 비밀번호 해시라 지금 쿠키가 바로 무효). 화면은 "그 사람에게 알려 주고…"라고 안내한다. `/api/me`(계정 관리)는 같은 일을 하면서 쿠키를 다시 준다(`auth.py:328-329`). | 관리자로 로그인 → 사용자 관리 → 내 카드 '고치기' → 비밀번호 새로 정하기 → 다음 화면 이동이나 요청에서 401 → 로그인 화면. 현재 비밀번호 확인도 건너뛴다. | 중간 | S | 내 카드(`isMe`)에서는 비밀번호 칸 대신 "계정 관리에서 바꾸기" 링크를 보이고, 백엔드도 `user.id == admin.id`면 `set_cookie`를 하거나 409로 `/api/me`를 쓰라고 돌려준다. |
| M2 | 버그(테스트) | `backend/tests/test_accounts.py:300-303` | `test_collections_only_take_own_posts_and_others_read_only`가 테스트 순서에 따라 실패한다(인계 기록 9의 '원인 미확인' 실패). 테스트 DB는 세션 전체가 같이 쓰는데, `test_collections.py`·`test_collection_publish.py`가 잠금 해제 사용자(`_local`) 카드뉴스를 남기고, 이 테스트는 `scope=others`·`scope=all` 결과가 자기가 만든 1개뿐이라고 단정한다. | `pytest tests/test_collections.py "tests/test_accounts.py::test_collections_only_take_own_posts_and_others_read_only"` → 실패(`[16, 15, 14, …] == [16]`). `test_collection_publish.py`를 앞에 둬도 실패, `test_home_cards.py`는 통과. | 중간 | S | 단정을 "만든 id가 들어 있고 bob 것은 없다"로 바꾸거나, `accounts` 픽스처의 `_cleanup`에서 `_local` 카드뉴스·글도 지운다. 메인이 `main`에 합치기 전 테스트를 돌리므로 우연한 실패가 합치기를 막는다. |
| M3 | 버그(보안, 추정) | `docker-compose.yml:33-34`, `64-65`, `backend/app/main.py:38`, `auth.py:31-33`, `users.py:31` | 백엔드 8000·프런트 3000이 **모든 주소(0.0.0.0)** 에 열린다. 집 PC(Docker Desktop)는 같은 와이파이의 다른 기기에서 접속될 수 있고(추정, Windows 방화벽 허용 여부에 따라), 회사 PC도 WSL `networkingMode=mirrored`를 켜면 같다. 로그인 없이 `/docs`·`/openapi.json`이 보이고, 비밀번호는 1자부터 허용(사용자 결정)인데 로그인 제한은 아이디별 5회/분·전체 20회/분뿐이라 짧은 비밀번호는 하루 안에 맞출 수 있다. | 집 PC에서 `docker compose up` 뒤 같은 와이파이 휴대폰으로 `http://<PC 내부 IP>:8000/docs` 열기(확인 안 함). | 중간 | S | 기본 compose의 포트를 `127.0.0.1:3000:3000`, `127.0.0.1:8000:8000`으로 바꾼다. 휴대폰 시험의 `tailscale serve`는 `localhost:3000`으로 넘기고, 연결기는 `127.0.0.1:8000`을 쓰므로 지금 흐름은 그대로 된다(회사 PC WSL에서 Windows → WSL 127.0.0.1 전달은 한 번 확인). 서버 표 1번과 같이 처리. |
| M4 | 개선(배포 위험) | `backend/app/main.py:28-34`, `81-84`, `backend/app/worker.py:565-568` | 백엔드는 시작할 때 마이그레이션(`init_db`)이 실패해도 예외를 로그로만 남기고 계속 뜬다. `/health`는 프로세스만 보므로 계속 ok. 서버에서 `up -d --build` 때 마이그레이션이 깨지면 백엔드는 옛 스키마로 500을 내고, 감시(Uptime Kuma)는 초록, 워커만 재시작을 반복한다. DB가 잠시 내려가 실패한 경우에도 백엔드는 다시 시도하지 않는다(워커가 대신 올려 주긴 함). | `main.py:30-33`의 `except Exception: logger.exception("init_db failed")`. `/health`는 `{"status": "ok"}` 고정. | 중간 | S | 시작 때 실패하면 잠시 뒤 다시 시도하고, 끝내 실패하면 `/health/ready`(서버 표 6번)가 503을 내게 한다. 서버에 올리기 전 `pg_dump`를 남기는 순서를 문서에 적는다(서버 표 11번). |
| M5 | 개선(재현성) | `backend/Dockerfile:55`, `backend/requirements.txt:1-10`, `frontend/package.json:11-13` | 버전을 고정하지 않는다. Codex CLI는 `npm install -g @openai/codex`(최신), 파이썬 패키지는 전부 `>=`만. 서버에서 새로 빌드하면 개발 PC와 다른 버전이 깔린다. 지금 회사 PC venv도 FastAPI 0.162.5·Starlette 1.10·SQLAlchemy 2.1.8로 요구 사항(`fastapi>=0.115`)과 한참 다르고, 테스트 때 "httpx 대신 httpx2를 깔라"는 경고가 나온다. Codex 출력·옵션이 바뀌면 `classify_failure`가 틀어져 워커가 멈출 수 있다. | `pip list`와 `requirements.txt` 비교, 테스트 경고(`StarletteDeprecationWarning`). | 중간 | S | Codex는 `@openai/codex@<확인한 버전>`으로, 파이썬은 지금 venv 기준 잠금 파일(`requirements.lock` 또는 `pip-compile`)을 만들어 Dockerfile이 그것을 쓰게 한다. 올릴 때는 일부러 올리고 테스트한다. |
| M6 | 개선(성능) | `backend/app/auth.py:109-113`, `backend/app/users.py:166-180` | 잠금 해제 모드(계정도 `APP_PASSWORD`도 없음)에서는 **API 요청마다** `local_user()`가 계정별 표 14개에 `UPDATE … WHERE owner_id IS NULL`을 날리고 커밋한다. 테스트 전체가 이 모드로 돌아 느려지고, SQLite(회사 PC Docker 없이)에서는 워커와 쓰기 경합이 생긴다. | 측정: `/api/session` 11.4ms vs `/health` 2.5ms, `local_user()` 7.3ms(쓰기+커밋). `proxy.ts`가 화면 이동마다 `/api/session`을 부르므로 이동마다 한 번 더. | 낮음 | S | 기본 사용자를 **처음 만들 때만** `adopt`하거나, 주인 없는 행이 있을 때만(가벼운 EXISTS) 옮긴다. |
| M7 | 버그(종료) | `docker-compose.yml:45`, `backend/app/worker.py:565-584` | 워커는 컨테이너의 1번 프로세스(`python -m app.worker`)인데 SIGTERM 처리기가 없다. 리눅스는 1번 프로세스에 처리기 없는 SIGTERM을 전달하지 않으므로 `docker compose restart/stop/down` 때마다 10초를 기다린 뒤 강제 종료(SIGKILL)되고, 실행 중인 Codex 자식 프로세스도 같이 끊긴다(다음 시작 때 `recover_interrupted`가 되살리긴 함). 프런트도 `npm run start` 경유라 신호 전달이 불확실하다(추정). | `docker compose restart worker`가 매번 10초 넘게 걸리는지 보면 된다(확인 안 함). 코드에 `signal`·`init:` 없음. | 낮음 | S | compose의 `worker`·`frontend`에 `init: true`, 워커에 SIGTERM → 지금 작업 끝내고(또는 바로) 종료하는 처리기, `stop_grace_period`. 프런트는 `next start`를 직접 실행. |
| M8 | 정리(성능) | `frontend/app/layout.tsx:39-46`, `frontend/app/globals.css:32`, `2352` | 나눔고딕을 구글 글꼴 **외부 스타일시트**로 매 화면 받지만, 모노 디자인 블록(`globals.css:2352`)이 `--font`를 노토 산스 KR(`--font-ui`)로 덮어 실제로는 쓰이지 않는다. 화면 그리기를 막는 외부 요청 하나와 연결 2개가 남고, `layout.tsx:10`의 "브라우저가 구글에 따로 요청하지 않음" 주석과도 어긋난다. | `globals.css`에서 `--font`는 32줄(나눔)과 2352줄(노토) 두 번, 뒤가 이김. | 낮음 | S | `<link>`·`preconnect` 3줄을 지우고 32줄 `--font`의 나눔 이름도 정리한다(되돌리기는 `design-before-mono` 태그). |
| M9 | 개선(사용성) | `frontend/lib/api.ts:946`, `backend/app/users.py:29-30`, `frontend/app/admin/users/page.tsx:190`, `222` | 아이디 규칙이 화면(`/^[a-z0-9_]{3,30}$/`)과 서버(`[a-z0-9][a-z0-9_]{2,29}`, 첫 글자 밑줄 불가)가 다르다. `_minji`는 화면 검사를 통과하고 서버에서 422. 화면 안내 문구에도 '소문자나 숫자로 시작' 규칙이 없다. | 사용자 관리 → 아이디 `_minji`로 만들기. | 낮음 | S | 화면 정규식을 `/^[a-z0-9][a-z0-9_]{2,29}$/`로, 안내 문구에 첫 글자 규칙을 넣는다. |
| M10 | 개선(문구) | `frontend/app/account/page.tsx:170-186`, `frontend/app/admin/users/page.tsx:10`, `91`, `218` | Aside 프로필 안내가 체험단(무신사)만 말한다. 지금은 후기(쿠팡 등록·가져오기·다른 구매자 리뷰 읽기)도 같은 프로필로 돈다(`aside-lanes.md`). '사용자 만들기' 설명("자기 글, 카드뉴스, 체험단, 문체만 고칠 수 있어요")에도 후기가 빠졌다. | 화면 문구와 `docs/tasks/aside-lanes.md` 비교. | 낮음 | S | "체험단 신청·고르기와 쇼핑몰 후기 등록·가져오기는 내 Aside 프로필(내 무신사·쿠팡 로그인)로만 해요"처럼 고친다. |
| M11 | 개선(오류 처리) | `frontend/lib/session.ts:39`, `frontend/app/account/page.tsx:82`, `frontend/app/admin/users/page.tsx:302-317` | 세션을 못 받으면(백엔드 재시작 중 등) 오류를 버리고 `null`로 남아 계정 화면은 '불러오는 중…', 관리 화면은 빈 화면에서 멈춘다. 다시 시도 길이 없다. | 백엔드를 끈 채 화면 안에서 계정 관리로 이동(프록시가 먼저 503을 낼 수도 있음, 확인 안 함). | 낮음 | S | `useSession`이 실패 상태도 돌려주게 하고 "다시 불러오기" 버튼을 둔다. |
| M12 | 개선(보안) | `backend/app/auth.py:188-198`, `318-319` | 로그인 제한이 아이디별 5회/분 + 전체 20회/분이고 접속자를 구분하지 않는다. 기기 하나가 틀린 비밀번호 20번으로 **모든 사람의 로그인을 60초 막을 수 있고**, 아이디를 알면 그 사람만 계속 막을 수도 있다. `PATCH /api/me`의 현재 비밀번호 확인은 횟수 제한이 없다(세션을 가진 사람만 가능). 제한 기록은 프로세스 메모리라 uvicorn 작업자를 2개 이상으로 늘리면 나뉜다. | 코드 읽기. | 낮음 | M | 서버 표 4번(접속자 기준 키)과 같이 한다. `/api/me` 비밀번호 확인 실패도 같은 제한에 넣는다. |
| M13 | 개선(보안, 추정) | `backend/app/auth.py:96`, `backend/app/main.py:60-78` | 쿠키는 SameSite=Lax만으로 요청 위조를 막는다. 서버에서는 `blog.home.도메인`과 `status.`·`grafana.`·다른 프로젝트가 **같은 사이트**라 Lax가 막지 못한다. JSON 본문 API는 FastAPI가 Content-Type을 검사해 괜찮지만, 멀티파트 업로드(`POST /api/posts` 등)와 본문 없는 POST(로그아웃, 승인 같은 동작)는 형제 서브도메인 페이지에서 위조할 수 있다(추정). | 코드 읽기, INFRA 3절 서브도메인 구조. | 낮음 | S | 미들웨어에서 GET이 아닌 요청은 `Origin`(없으면 `Sec-Fetch-Site`)이 자기 주소일 때만 받는다. 연결기 경로(Bearer)는 제외. |
| M14 | 개선(성능, 추정) | `frontend/proxy.ts:6-10`, `37` | `proxy.ts`가 API·정적 파일을 뺀 모든 요청에서 백엔드 `/api/session`을 부른다. 운영 빌드에서는 화면의 링크를 미리 읽는(prefetch) 요청마다 백엔드·DB 확인이 한 번씩 더 생긴다(글 목록처럼 링크가 많은 화면). | Next 16 동작 기준 추정. 백엔드 접근 로그에서 화면 하나 열 때 `/api/session` 개수로 확인 가능. | 낮음 | S | matcher에 `missing: [{ type: "header", key: "next-router-prefetch" }]`를 더해 미리 읽기는 건너뛴다(실제 이동 때는 여전히 확인). |
| M15 | 개선(메모리, 추정) | `frontend/next.config.ts:12-16` | `proxyClientMaxBodySize`가 300MB다. Next는 프록시가 있으면 요청 본문을 복제해 메모리에 들고 있으므로(`next/dist/server/body-streams.js`의 `getCloneableBody`) 큰 업로드 한 번이 프런트 컨테이너 메모리를 그만큼 쓴다. 8GB 노트북에서 프런트에 메모리 한도를 걸면 큰 업로드가 프런트를 죽일 수 있다. | 11-15 업로드 500 수정 기록(`308e1ad`)과 Next 코드. | 낮음 | S | 화면이 사진을 긴 변 2000px로 줄여 올리므로 실제 크기(20장 기준)를 재고 100MB 안팎으로 낮춘다. 서버 표 8번 메모리 한도와 같이 정한다. |
| M16 | 개선(검증) | `backend/tests/test_migrations.py:106-116`, `backend/alembic/env.py:26-33` | 모델-마이그레이션 차이 검사는 SQLite에서만 돈다. Postgres(실제 운영 DB)에서의 차이(서버 기본값, 제약 이름, 형식)는 확인하는 곳이 없다. 0029는 올리기·되돌리기 개별 테스트가 없다(0028까지는 있음). | 테스트 목록. Postgres 확인은 이번에 하지 않음(미확인). | 낮음 | S | 서버에 올리기 전 개발 PC Postgres 컨테이너에서 `alembic check`를 한 번 돌리는 단계를 넣고, 0029 테스트를 다른 리비전과 같은 모양으로 추가한다. |
| M17 | 정리 | `frontend/components/AppBar.tsx:173-197`, `frontend/app/account/page.tsx:65-74`, `frontend/lib/api.ts:928-930` | **계정 기능 이전 서버 호환 코드**가 남아 있다: 로그인했는데 `user`가 없을 때의 '로그아웃 버튼만' 분기, "서버가 아직 계정 기능을 지원하지 않아요" 안내, `Session`의 `locked?`·`setup_required?`·`user?` 선택 필드. 프런트와 백엔드는 같은 저장소에서 같이 배포되므로 이 경우는 생기지 않는다. `lib/api.ts`에는 다른 기능의 "예전 서버에는 없다" 선택 필드도 20곳 가까이 있다. | `grep "예전 서버\|계정 기능 이전"`. | 낮음 | S | 공통 부분(세션·계정)만 메인이 지우고, 기능 타입의 호환 필드는 각 담당에 알린다. |
| M18 | 정리 | `backend/app/config.py:20`, `backend/app/auth.py:102-106`, `backend/app/main.py:60-61`, `.env.example:12-15` | `APP_PASSWORD`는 이제 비밀번호가 아니라 '계정이 없어도 잠가 둔다'는 표시인데 이름은 예전 그대로다(아무 값이나 넣으면 됨). 미들웨어 이름도 `password_lock`. 처음 서버를 올리는 사람이 무엇을 넣어야 할지 헷갈린다. | 코드·`.env.example` 설명. | 낮음 | S | `REQUIRE_LOGIN=true`를 새로 받고 `APP_PASSWORD`는 한동안 같은 뜻으로 읽는다. 미들웨어는 `require_login`으로. |
| M19 | 정리 | `frontend/app/globals.css:376-396`, `622`, `697`, `1654-1666`, `1681-1683`, `1697-1699`, `6-124` | 쓰지 않는 CSS: `.appbar-new`·`.appbar-new-full`·`.appbar-new-short`(새 글 버튼이 2026-11-17 각 목록 머리의 `NewLink`로 옮겨진 뒤 남음, 약 40줄), `.field-hint`. 첫 색 묶음(6-124줄)의 변수 26개 중 18개는 모노 블록(2332줄~)이 다시 정의해 쓰이지 않는다(되돌리기용으로 남긴 것으로 보임). | 클래스 이름을 `app`·`components`·`lib` 전체에서 찾아 0건(163개 중 4개). | 낮음 | S | 위 클래스는 지운다. 첫 색 묶음은 되돌리기가 필요 없으면 모노 값으로 합치고, 남길 거면 "모노 블록이 덮음" 주석을 단다. |
| M20 | 정리 | `Microsoft/Windows/PowerShell/ModuleAnalysisCache`, `frontend/core.30` | 실수로 커밋된 파일 두 개. 앞은 PowerShell 캐시(바이너리), 뒤는 0바이트(`fc5e20f`에서 들어옴). | `git ls-files`. | 낮음 | S | `git rm` 하고 `.gitignore`에 `Microsoft/`, `core.*`를 더한다. |
| M21 | 정리(주석) | `backend/app/config.py:24`, `backend/app/main.py:49-50`, `frontend/components/NewLink.tsx:5`, `.env.example:19-20` | 오래된 주석: "로컬 Orca 연결 전용"(실제는 Windows 연결기 토큰), "/api/reviews/syncs/*(체험단 담당)"(지금 후기 담당), "이쪽이 주 동작(초록)"(지금 강조색은 파랑), "Tailscale HTTP 접속을 위해 기본은 false"(휴대폰 시험은 `tailscale serve` HTTPS, 서버는 Caddy HTTPS). | 코드 읽기. | 낮음 | S | 문구만 고친다. |
| M22 | 정리(문서) | `CLAUDE.md:3`, `22-23`, `26-46`, `31`, `34`·`38`, `41`, `53-62`, `86`, `98`, `115` | CLAUDE.md와 코드가 어긋난 곳: (1) `cover.py`가 34줄과 38줄에 두 번(34줄 "900×900 생성"은 38줄에 흡수 가능). (2) 31줄 목록 `?scope=mine\|others` → 실제는 `all\|mine\|others`, 화면 기본은 '전체'(`ScopeSwitch.tsx`). (3) 22-23줄 계정별 데이터·Aside 설명에 **후기**(`ProductReview`·`ReviewSettings`·`ReviewSync`는 `OWNED_MODELS`)가 없다. (4) 구조 목록에 `reviews.py`·`review_agent.py`·`ai/reviews.py`·`scripts/review_jobs.py`·`schemas.py`·`frontend/lib/session.ts`가 없고, 41줄 연결기 설명에 결과 확인·후기 작업·`--lane`이 없다. (5) 53-62줄 실행 순서에 `SESSION_SECRET` 설정과 첫 관리자 만들기(`python -m app.users create … --admin`)가 없다(빠뜨리면 잠금 해제 모드로 뜸). (6) 62줄 서버 명령은 기본 파일만 쓰는데 INFRA 10절은 `docker-compose.server.yml`을 쓴다. (7) 86줄 "진행 상황 (2026-11-16)"에 후기 기능이 없고, 98줄 "접속 보호(`APP_PASSWORD`) — 완료"는 계정 로그인으로 바뀐 옛 내용. (8) 115줄 리비전 명령에 `--rev-id 00NN`이 없어 그대로 치면 무작위 16진 id가 생긴다(지금 규칙은 0001~0029 번호). (9) 3줄 "볼륨 이름이 폴더 이름을 따름" → 실제로는 `docker-compose.yml:4`의 `name: blog-auto`를 따른다(다른 폴더에서 compose를 실행해도 같은 프로젝트·볼륨). | 코드·`git branch`·`models.OWNED_MODELS` 비교. | 낮음 | S | 메인이 문서만 고친다. |
| M23 | 정리(문서) | `docs/INFRA.md:162`, `329`, `331`, `334`, `docker-compose.yml:1-3`, `.claude/agent-rules.md:7`, 루트 `AGENTS.md`(추적 안 됨) | INFRA 6절 "비밀번호 하나로만 잠겨 있고"(지금 계정 로그인), 10절 "로그인 실패 제한: 전체 기준"(지금 아이디별+전체), "이 항목들은 백엔드 담당"(지금 메인). `docker-compose.yml` 머리 주석의 서버 명령과 INFRA 10절 명령이 다르다. `agent-rules.md:7`은 "Orca 워커는 `ask`"라고 하지만 CLAUDE.md:128은 `orca terminal send`로 일을 준다(`ask`는 orchestration 방식에서만 된다). 루트 `AGENTS.md`(git에 없음)는 예전 CLAUDE.md 사본("사용자는 1명이다")이라 Codex 담당이 읽으면 틀린 규칙을 따른다. | 문서 비교, `git status`. | 낮음 | S | INFRA 6·10절 문구를 고치고, 서버 명령을 한 곳(INFRA 10절)으로 모은다. agent-rules는 실제 방식(terminal send면 "메인 대화에 남기기")에 맞춘다. 루트 `AGENTS.md`는 지우거나 CLAUDE.md를 가리키게 한다. |
| M24 | 개선(접근성) | `frontend/components/AppBar.tsx:141-170` | 계정 메뉴가 `role="menu"`인데 안에 메뉴 항목이 아닌 요소(이름 표시, 화면 밝기 버튼 묶음)가 있고, 화살표 키 이동이 없다. 화면 읽기 프로그램에서 메뉴로 안내되지만 메뉴처럼 움직이지 않는다. | 코드 읽기. | 낮음 | S | `role="menu"`/`menuitem`을 빼고 보통 펼침 영역(`aria-expanded` + 목록)으로 둔다. |

영향별 개수: 높음 0, 중간 5(M1~M5), 낮음 19(M6~M24).

## 서버 이전 준비

기준: 서버 노트북(램 8GB, GPU 없음, 상시 가동, Windows 11 + WSL2 Docker Engine, Caddy가 `blog.home.도메인`을 HTTPS로 받아 Tailscale 안에서만 연다, `docs/INFRA.md` 0절·10절).

| 항목 | 지금 | 서버에서 필요 | 근거 | 크기 |
|---|---|---|---|---|
| 1. 포트 | 백엔드 `8000:8000`, 프런트 `3000:3000`을 모든 주소에 연다. WSL `networkingMode=mirrored`(INFRA 0-1에서 권함)를 켜면 Windows의 LAN·Tailscale 주소에 그대로 열린다. | 프런트는 호스트 포트를 닫고 `edge` 네트워크로만 Caddy와 연결. 백엔드는 **완전히 닫지 말고** `127.0.0.1:8000:8000`(같은 노트북의 Windows 연결기가 `TRIAL_AGENT_API_BASE=http://127.0.0.1:8000`로 붙음). 연결기를 다른 PC에서 돌리면 HTTPS 주소(`/api/*/agent/*`는 Next 재작성을 거쳐 그대로 통과). 포트는 기본 파일에서 빼고 개발용 override·서버용 파일에서 각각 정하는 편이 깔끔하다. | `docker-compose.yml:33-34`, `64-65`, `.env.example:26`, `INFRA.md:17`, `327` | S |
| 2. 서버용 compose 파일 | 없다. CLAUDE.md:62와 `docker-compose.yml:3`은 기본 파일만 쓰라 하고, INFRA 10절은 `docker-compose.server.yml`을 쓴다. | `docker-compose.server.yml`을 만든다: 포트(1번), `edge` 외부 네트워크와 별칭(`blog-auto-web`), 로그 회전(9번), 메모리 한도(8번), `init: true`(13번). 아래 초안 참고. 명령은 `docker compose -f docker-compose.yml -f docker-compose.server.yml up -d --build` 하나로 문서를 맞춘다. | `INFRA.md:331`, `CLAUDE.md:62` | S |
| 3. 쿠키 Secure | `SESSION_COOKIE_SECURE=false`가 기본, `.env.example` 설명은 "Tailscale HTTP 접속용". | 서버 `.env`에 `true`. 원하면 쿠키 이름을 `__Host-` 접두어로(Secure·Path=/·Domain 없음이 이미 맞음). `SESSION_SECRET`은 48바이트 무작위(`python -c "import secrets;print(secrets.token_urlsafe(48))"`)를 `.env.example`에 적어 둔다. | `config.py:23`, `auth.py:92-97`, `.env.example:17-20` | S |
| 4. 로그인 실패 제한(프록시 뒤) | 아이디별 5회/분 + 전체 20회/분, 프로세스 메모리, 접속자 구분 없음("프록시 헤더를 신뢰하지 않는다" 주석). 지금은 모든 요청이 프런트 컨테이너에서 오므로 IP를 써도 하나로 보인다. | 접속자 기준 키를 더한다. 경로: Caddy가 `X-Forwarded-For`를 접속자 Tailscale IP로 **덮어쓰고**(신뢰 프록시 미설정 시 기본), Next는 이미 있는 값을 그대로 넘긴다(`next/dist/server/base-server.js`의 `x-forwarded-for ??=`). 백엔드는 **직접 연결한 곳이 프런트 컨테이너일 때만** 첫 값을 믿고, 아니면 연결 주소를 쓴다. 8000이 Tailscale에 열려 있으면 이 헤더를 위조할 수 있으므로 1번이 먼저다. 전체 제한은 비상용으로 높여 둔다(예: 100회/분). | `auth.py:31-36`, `188-198`, `INFRA.md:329` | M |
| 5. 운영 프런트 빌드 | 기본 compose가 이미 `target: prod`(`npm ci` → `next build` → `npm run start`). 개발 의존성·소스 전체가 이미지에 남고 root로 실행. | 지금 그대로도 된다. 메모리를 아끼려면 `output: "standalone"`으로 `node server.js`만 담은 작은 이미지, `node` 사용자로 실행, `next start`/`server.js`를 직접 실행(신호 전달). `BACKEND_URL`은 빌드 때 들어가므로 서비스 이름(`backend`)을 바꾸지 않는다. | `docker-compose.yml:57-60`, `frontend/Dockerfile:15-20`, `next.config.ts:5` | M |
| 6. 상태 확인(헬스 체크) | 백엔드 `/health`는 프로세스만 본다(DB·마이그레이션·워커 무관). Postgres·백엔드에만 compose healthcheck가 있고 워커·프런트는 없다. 워커 상태는 `/api/status`에만 있는데 **로그인이 필요**해서 INFRA 10절 계획(Uptime Kuma가 `worker.alive` 키워드 감시)이 그대로는 안 된다. 프런트만 `edge`에 붙이면 Uptime Kuma는 백엔드 `/health`에도 닿지 못한다. | 로그인 없는 `/health/ready`(DB 연결, 마이그레이션 머리 여부, 워커 마지막 신호 60초 이내 → 아니면 503, 민감 정보 없이 `ok/fail`만). 워커 healthcheck는 `python -c`로 `worker_state` 나이를 보는 짧은 명령. 프런트 healthcheck는 프록시를 거치지 않는 가벼운 경로(예: `app/healthz/route.ts`, `proxy.ts` matcher에서 제외). Uptime Kuma가 백엔드에 닿는 길: 백엔드도 `edge`에 붙이거나 프런트 경로가 백엔드 준비 상태를 대신 묻게 한다. | `main.py:81-84`, `routes.py:180-181`, `docker-compose.yml:16-20`, `35-39`, `INFRA.md:332` | M |
| 7. 재시작 정책 | 네 서비스 모두 `restart: unless-stopped`. 워커는 1개만(주석). | 유지. WSL 안 Docker Engine이 Windows 재부팅 뒤 자동으로 뜨는지(systemd), 자동 로그인 → WSL 시작 순서를 한 번 시험한다(INFRA 0-1). | `docker-compose.yml:9`, `24`, `41-44`, `61` | S |
| 8. 컨테이너 메모리 한도 | 없음. WSL 전체가 `memory=3GB`(INFRA 0-1)라 한 컨테이너가 넘치면 WSL 안 전체(Postgres 포함)가 위험하다. | `mem_limit` 시작값(재서 고침): postgres 384m, backend 768m(업로드 사진 전처리·대표 이미지·카드 렌더가 요청 안에서 돈다), worker 1g(Codex Node + Pillow·OpenCV), frontend 384m. 프런트 본문 복제 한도(M15)를 같이 낮춘다. | `INFRA.md:20-29`, `next.config.ts:15` | S |
| 9. Docker 로그 회전 | compose에 `logging` 설정이 없다. 기본 `json-file`은 크기 제한이 없다. 화면이 몇 초마다 상태를 다시 읽고 uvicorn 접근 로그가 요청마다 JSON 한 줄을 남겨 계속 쌓인다. | 서버 파일에 `logging: {driver: json-file, options: {max-size: "10m", max-file: "5"}}`(모든 서비스), 또는 WSL `/etc/docker/daemon.json`에 같은 기본값. Dozzle은 json-file을 그대로 읽으므로 드라이버는 바꾸지 않는다. | `docker-compose.yml` 전체, `logging_config.py:36-40` | S |
| 10. Postgres 작은 램 조정 | `postgres:17` 기본값(shared_buffers 128MB, max_connections 100). 백엔드·워커는 SQLAlchemy 기본 풀(각 5+10). | 데이터가 작아 기본값으로 충분하다. 줄이고 싶으면 `command: ["postgres", "-c", "max_connections=30", "-c", "shared_buffers=128MB", "-c", "work_mem=4MB"]`. 이미지는 `postgres:17.x`로 부 버전까지 고정. | `docker-compose.yml:7-20`, `db.py:17-22` | S |
| 11. 백업과 배포 전 덤프 | 저장소 안에는 백업 장치가 없다. 지금까지는 손으로 `pg_dump -Fc`(인계 기록 5). 마이그레이션은 백엔드·워커가 시작할 때 자동으로 돈다. | infra의 restic(INFRA 9절)이 쓸 수 있게 저장소에 `scripts/backup.sh`(또는 문서 명령): `docker compose exec -T postgres pg_dump -U … -Fc` + `uploads` 볼륨 묶기, 복원 명령. **`up -d --build` 전에 덤프**를 남기는 순서를 배포 절차에 넣는다(M4). `codex_home`은 백업하지 않는다(다시 로그인). | `docs/HANDOFF.md:360`, `368`, `INFRA.md:316-321`, `db.py:37-56` | M |
| 12. 버전 고정 | Codex CLI 최신, 파이썬 `>=`만(M5). | 서버 첫 빌드 전에 고정. 서버와 개발 PC가 같은 버전으로 테스트된 상태여야 한다. | `backend/Dockerfile:55`, `requirements.txt` | S |
| 13. 종료 신호 | 워커가 SIGTERM을 무시(M7). Windows 업데이트 재부팅 때 WSL 종료 → 강제 종료. | `init: true`(워커·프런트), 워커 SIGTERM 처리기, `stop_grace_period: 30s`. | `docker-compose.yml:42-45`, `worker.py:565-584` | S |
| 14. 첫 관리자와 잠금 | `APP_PASSWORD`가 비어 있고 계정이 없으면 잠금 해제 모드로 뜬다(누구나 '나'로 접속). | 서버 `.env`에 `APP_PASSWORD`(아무 값, M18 뒤에는 `REQUIRE_LOGIN=true`)와 `SESSION_SECRET`을 먼저 넣고 `up` → `docker compose exec backend python -m app.users create --username … --admin` → seul 계정은 화면에서. 개발 PC 데이터를 옮기면 계정도 같이 옮겨진다. | `auth.py:102-106`, `users.py:183-207`, `.env.example:12-17` | S |
| 15. `/docs` 노출 | FastAPI 기본 문서(`/docs`, `/redoc`, `/openapi.json`)가 로그인 없이 열린다. | 1번으로 바깥에서는 닫힌다. 확실히 하려면 환경변수(예: `API_DOCS=false`)로 `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`. | `main.py:38` | S |
| 16. 요청 위조 방어 | SameSite=Lax뿐(M13). 서버에서는 `*.home.도메인` 형제 서비스가 같은 사이트가 된다. | 변경 요청의 `Origin` 확인 미들웨어(연결기 경로 제외). Caddy에서 보안 헤더(HSTS, `X-Content-Type-Options`, `Referrer-Policy`, `frame-ancestors 'none'`)를 붙인다(infra 쪽). | `auth.py:96`, `INFRA.md:116-146` | S |
| 17. 모델-마이그레이션 차이(Postgres) | SQLite에서만 검사(M16). | 개발 PC Postgres 컨테이너에서 `alembic check`를 돌려 0029까지 차이가 없는지 확인하고 서버에 올린다. | `test_migrations.py:106-116` | S |

### `docker-compose.server.yml` 초안 (제안, 숫자는 재서 고친다)

```yaml
# 서버 노트북 전용: docker compose -f docker-compose.yml -f docker-compose.server.yml up -d --build
# (포트는 기본 파일에서 빼고 override(개발)와 이 파일에서 따로 정한다는 전제)
x-logging: &logging
  driver: json-file
  options: {max-size: "10m", max-file: "5"}

services:
  postgres:
    logging: *logging
    mem_limit: 384m
  backend:
    logging: *logging
    mem_limit: 768m
    ports: ["127.0.0.1:8000:8000"]   # 같은 노트북 Windows 연결기용
  worker:
    logging: *logging
    mem_limit: 1g
    init: true
    stop_grace_period: 30s
  frontend:
    logging: *logging
    mem_limit: 384m
    init: true
    networks:
      default: {}
      edge: {aliases: [blog-auto-web]}

networks:
  edge: {external: true}
```

`SESSION_COOKIE_SECURE=true`, `SESSION_SECRET`, `APP_PASSWORD`(또는 `REQUIRE_LOGIN`)는 서버 `.env`에 둔다(설정은 환경변수로, CLAUDE.md '지킬 것').

### 권하는 순서

1. M1·M2(작고 바로 체감) → M3(기본 compose 포트를 127.0.0.1로) → M5(버전 고정).
2. 서버 배포 직전 묶음: 서버 표 2·6·8·9·13(compose 파일 하나로 대부분), 4(접속자 기준 제한), 11(백업 스크립트와 배포 전 덤프), 17(`alembic check`).
3. 나머지 정리(M17~M24)는 문서 갱신 때 같이.
