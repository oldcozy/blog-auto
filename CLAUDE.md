# blog-auto (앱 이름: 써봄)

> **서버 노트북은 운영 전용(2026-11-19 사용자 결정, 2026-11-26 보완): 개발은 개발 PC(집 PC 또는 회사 PC, 둘 다 WSL/Docker 개발 환경)에서 하고 `main`에 push하면, GitHub Actions가 시험한 뒤 서버 노트북에 자동으로 반영한다(2026-12-02부터, `docs/SERVER_SETUP.md` 10절. `scripts/server/deploy.ps1`은 비상용 손 배포).**
> - **push가 곧 운영 반영이다.** push는 사용자에게 직접 묻고 한다(다른 세션이 전한 승인으로는 올리지 않는다). 문서만 올릴 때는 마지막 커밋 메시지에 `[skip ci]`를 넣어 시험·배포가 돌지 않게 한다.
> - 서버에서 하는 일: 운영 DB 조회·원인 조사, 사용자 확인을 받은 데이터 정리(중복 합치기 등), 배포, 상태 확인. 원인을 찾으면 인계 기록에 적고, 고치는 건 개발 PC에서 한다.
> - 예외: 급한 운영 장애(사용자가 서버에서 고치라고 할 때 포함)만 서버에서 바로 고친다. 이때도 반드시 커밋·push하고 인계 기록에 남긴다. 전체 테스트(회사 PC에서 6~8분, 메모리를 씀)는 가능하면 개발 PC에서 돌리고, 서버에서는 고친 부분의 테스트만 돌린다.
> - 집 PC가 꺼져 있고 회사 PC에서 서버에 원격 접속한 경우에도 같다: 코드 수정은 회사 PC 저장소에서 한다.
> **서버 노트북(`D:\prod\app` 아래 저장소)에서 처음 연 경우: 다른 일보다 먼저 `docs/SERVER_SETUP.md`를 따라 한다: PC 사양 확인(A) → 정리(0, 게임만 지우고 개인 파일은 절대 건드리지 않음) → 최적화(B) → 설치(1절~)**(2026-11-18 사용자 결정). 서버 설치가 끝나면 이 줄을 지운다.
> **⚠ 서버 노트북에는 결혼식 사진 등 다시 구할 수 없는 사진·영상·문서가 있다. 파일·폴더를 지우거나 옮기거나 덮어쓰는 명령, 포맷·파티션 변경, 자동 삭제 기능은 절대 쓰지 않는다. `D:\prod` 밖의 개인 폴더는 읽지도 쓰지도 않는다. 예외는 C 드라이브의 불필요한 큰 파일(Windows 업데이트 찌꺼기·임시 파일·제거한 게임 잔여 폴더)뿐이고, `SERVER_SETUP.md` 0절 4번 절차로 목록을 보여 주고 확인받은 경로만 지운다(사진·영상이 하나라도 있으면 지우지 않음). 애매하면 멈추고 묻는다**(사용자 당부, 상세는 `docs/SERVER_SETUP.md` 맨 위).

화면에 보이는 앱 이름은 **써봄**(2026-11-17 사용자 결정: 체험단으로 써 보고, 블로그 후기를 쓰고, 카드뉴스로 올린다). 저장소·폴더·Docker 프로젝트 이름은 `blog-auto` 그대로(볼륨 이름은 `docker-compose.yml`의 `name: blog-auto`를 따른다). 사진과 메모를 올리면 AI가 블로그 초안을 작성하고, 사용자가 미리보기에서 수정·승인한 뒤 네이버 블로그에 올리는 개인용 서비스. 사용자는 2명(사용자 본인과 한 명, 2026-11-16 결정)이고 계정마다 로그인한다.

기획 배경, 결정 이유, 검토하고 버린 선택지, 다음 작업 후보, 사용자에게 받아야 할 것은 `docs/HANDOFF.md`에 있다. 다음 작업을 정하기 전에 읽는다. **가장 최근 기록은 맨 아래 "인계 기록 18"의 10~15절(2026-12-02 회사 PC: 리팩토링 점검과 1~3단계, 커밋 규칙, 자동 시험·배포를 넣음, 첫 자동 배포가 C 드라이브 가득으로 실패해 운영이 25분 내려갔다가 복구, 고친 틀로 다시 배포 성공). 그 앞 절들은 "인계 기록 18"(2026-11-25 개발 PC: 무신사 체험단 신청이 앱 전용이 돼 웹 신청을 끄고(`TRIAL_WEB_APPLY`) 휴대폰 무신사 앱에서 신청하는 A안, 서버 반영 요청). 그 앞 "인계 기록 17"(11-19~25 서버 노트북: 관리 명령, 중복 정리, WSL·메모리 감시, 앱 전용 발견). 그 앞 "인계 기록 15"(2026-11-19 밤: 서버 노트북은 운영 전용, 개발은 개발 PC → push → 서버 `scripts/server/deploy.ps1`. 서버에서 발견한 고칠 것 목록). 그 앞 "인계 기록 14"(2026-11-19 서버 노트북: 설치 단계, WSL virtioproxy로 HTTPS 해결, 빈 컨테이너가 한 번 뜸, Cloudflare 바깥 접속 준비). 그 앞 "인계 기록 13"(2026-11-19 아침 회사 PC: 회사 PC 연결기 끔). 그 앞 "인계 기록 12"(2026-11-18 밤 집 PC: 마감 지난 후보 신청 막기, seul 개수 맞추기·밤 신청 결과, full 결과 확인 중복 발견). 서버 노트북 준비는 "인계 기록 11"(`docs/SERVER_SETUP.md`, `docker-compose.server.yml`, `scripts/server/`).**
서버 인프라(도메인, 서브도메인, Caddy, Tailscale, 모니터링, 백업) 설계는 `docs/INFRA.md`.

## 결정사항

- **플랫폼**: 네이버 블로그(2026-11-13 워드프레스에서 변경, 사용자 결정). 공식 글쓰기 API가 없다.
- **발행 방식**: 우리 앱에서 제목/본문(서식 포함)/태그를 복사해 사용자가 네이버 에디터(PC 또는 휴대폰 앱)에 직접 붙여넣고 사진을 넣어 발행한다(2026-11-13 사용자 결정). PC와 휴대폰 모두에서 올릴 수 있어야 한다. 원래는 브라우저 자동화로 임시저장까지 하려 했으나, Playwright가 띄운 Chrome에서 네이버에 로그인하자 계정이 '아이디 보호조치'를 받아 접었다. **자동화 브라우저(Playwright/CDP/웹드라이버)로 네이버에 로그인하거나 글을 넣지 않는다. 탐지 회피도 하지 않는다.** 발행 자동화도 하지 않는다(계정 제재, 검색 저품질 위험).
- **스택**: 백엔드 Python 3.12 + FastAPI, 프런트 Next.js(반응형, 휴대폰 우선), DB Postgres, 전부 Docker Compose.
- **흐름**: 업로드 → 초안 생성 → 미리보기/수정 → 승인 → 네이버에 올림. 승인 없는 자동 발행은 하지 않는다.
- **AI**: 제공자를 `AI_PROVIDER` 설정으로 교체한다. 현재 구현은 `codex`와 `fake`.
  - `codex`: ChatGPT 계정으로 로그인한 Codex CLI를 비대화형으로 실행한다(`backend/app/ai/codex.py`). 사용 가능한 계정은 회사 ChatGPT Business와 Claude Team뿐이고 개인 구독은 없어서, 추가 비용 없이 쓰려고 이 방식을 1순위로 정했다. 사용량은 그 계정의 Codex 한도에서 차감된다.
  - 구독 방식은 한도나 정책이 바뀌면 멈출 수 있으므로 API 제공자(anthropic, gemini)를 추가할 수 있는 구조를 유지한다. 아직 구현하지 않았다.
  - "Sign in with ChatGPT" 직접 연동은 Business도 대상이지만(2026-11-13 OpenAI 도움말 기준) 참여 앱과 등록된 오픈소스 클라이언트만 가능하고 워크스페이스 관리자가 앱별로 허용해야 한다. 자체 제작 비공개 앱의 등록 가능 여부는 미확인이라 보류.
  - Ollama(개발 PC의 RTX 5060 8GB)는 보조 실험용 후보일 뿐이다. 서버 노트북에는 GPU가 없다.
- **작업 큐**: 별도 큐 서버 없이 `posts.status`를 대기열로 쓴다. 워커는 1개만 실행한다.
- **계정**(2026-11-16 사용자 결정, `docs/tasks/accounts.md`): 계정별 아이디·비밀번호 로그인. 첫 계정은 관리자(서버 명령으로 만듦)이고 관리자가 다른 계정을 만든다. 바깥 접속은 `sseobom.oldcozy.com`(Cloudflare Tunnel + Cloudflare Access로 허용 이메일 2개만 통과, 그다음 써봄 로그인. 2026-11-19 사용자 결정, `docs/INFRA.md` 0-3절. 그 전까지는 Tailscale).
  - 블로그 글·카드뉴스는 계정별이고 "내 것 / 다른 사람 것"으로 나눠 보며, 다른 사람 것은 보기만 한다(사진 보기·저장, 복사는 허용). 카드뉴스에는 자기 글만 넣는다.
  - 체험단(후보·신청 기록·취향 문구·신청 설정·옵션 고르는 기준·중복 방지·작업), 상품 후기(후기·가져오기·후기 설정), 문체 샘플, 참고 블로그, 인스타 브랜드 설정은 계정별이고 다른 사람 것은 보이지 않는다.
  - 블로그 초안은 두 계정 모두 같은 Codex(회사 계정)로 쓴다. 체험단 신청과 쿠팡 후기 등록·가져오기는 같은 PC의 Aside에서 **계정마다 다른 브라우저 프로필**(`users.aside_profile`)로 하고, 연결기는 작업 주인의 프로필로만 실행한다. 프로필이 없는 계정의 작업은 실행하지 않는다(다른 사람 무신사 계정으로 신청되는 사고 방지). Aside의 AI 구독은 공유해도 된다.
  - 예전 `APP_PASSWORD` 단일 비밀번호 로그인은 없앴다. 지금은 "계정이 없을 때도 잠가 둔다"는 표시로만 쓴다. 계정도 `APP_PASSWORD`도 없으면 잠금 해제(개발·테스트용 기본 사용자 `_local`).

## 구조

- `backend/app/main.py` — FastAPI 앱. `/health`(가동 감시용).
- `backend/app/agent_common.py` — PC 연결기 공통(인증, 연결 상태, 작업 주인의 Aside 프로필, 연결기 경로 목록). `backend/app/timeutil.py` — 시간 도우미(UTC·한국 날짜). `backend/app/ops.py` — 운영 명령(`python -m app.ops busy`: 배포가 기다릴 진행 중 작업 수).
- `backend/app/auth.py` — 계정 로그인(서명 쿠키: 사용자 id + 비밀번호 해시로 만든 서명, 비밀번호를 바꾸면 기존 세션 무효), 아이디별·전체 로그인 실패 제한, 현재 사용자 의존성(`current_user`), 계정 관리 API(`/api/users`, `/api/me`). 프런트 요청 가로채기는 `frontend/proxy.ts`.
- `backend/app/users.py` — 비밀번호 해시(scrypt), 아이디 규칙, 첫 관리자 만들 때 기존 데이터 옮기기(`adopt`), 관리 명령 `python -m app.users create|list|set-password|set-aside-profile`.
- `/api/*`는 기능별 파일이다(2026-12-02에 `routes.py`를 나눔): `backend/app/posts_api.py`(글·버전·검토·사진·대표 이미지), `style_api.py`(문체 샘플·참고 블로그), `collections_api.py`(카드뉴스 모음·카드·브랜드), `routes_common.py`(공용 도우미·상태·Codex 로그인), `routes.py`는 이들을 묶기만 한다. 글 API: 업로드, 목록(`?scope=all|mine|others`, 화면 기본은 '전체', 응답에 `owner`·`can_edit`), 수정, 승인, 삭제, 사진 내려주기. 남의 글·카드뉴스를 바꾸려 하면 403.
- `backend/app/images.py` — 사진 전처리(회전 보정, 리사이즈, HEIC 변환, EXIF/GPS 제거), 얼굴 모자이크(OpenCV YuNet, 없으면 Haar. 원본은 두고 `<이름>.blur.jpg`를 따로 만들며 `display_path(photo)`가 앱 전체에서 쓸 사진 경로를 고른다).
- `backend/app/cards/` — 인스타 카드뉴스 렌더러(패키지: `common`·스타일별 파일·`render`)(1080×1350, 스타일 5종, 기본 `magazine`). 모음 API는 `collections_api.py`의 `/api/collections`, 브랜드 설정은 `insta_brand.py`.
- `backend/app/worker.py` — 대기 글을 꺼내 초안을 만든다. 백엔드와 같은 이미지를 명령만 바꿔 쓴다.
- `backend/app/ai/` — 제공자와 지시문(`base.py`의 `build_prompt`). 문체 샘플(`style_samples` 테이블, 최대 5편, 편당 앞 2000자)이 있으면 기본 말투 규칙 대신 샘플 말투를 따르게 한다.
- `backend/app/worker_state.py` — 워커가 10초마다 남기는 상태(`worker_state` 테이블). `/api/status`의 `worker`(30초 넘게 신호가 없으면 꺼짐으로 표시).
- `backend/app/cover.py` — 사진 1~4장과 한글 문구로 900×900 대표 이미지. 꾸밈 스타일 15종(`STYLES`: 새 6·기본 띠 4·예전 5, `docs/tasks/cover-styles.md`), 다시 만들 때 직전과 다른 스타일. 글 사진 외에 기기 사진을 섞어 만들 수 있다(`/cover/with-photos`, 저장 안 함). 글꼴(OFL 5종)은 Dockerfile이 google/fonts 커밋 고정 주소에서 받는다. 제목은 가게 이름(사용자 결정, AI 문구 제안은 하지 않음).
- 글 버전 기록(`post_versions`, 글당 20개)과 덮어쓰기 방지(`base_updated_at`이 다르면 409)는 `posts_api.py`.
- `backend/app/trials/` — 체험단: AI 고르기(`picks.py`, Aside가 취향 문구로 후보만 고름), Aside 실제 신청 큐(`executions.py`), 선정 결과 확인(`checks.py`와 `history_match.py`·`check_report.py`·`check_schedule.py`, Aside가 무신사 응모 내역을 읽기만 해서 당첨/미당첨 반영, 하루 한 번 자동). 발표일·받은 날·후기 마감(받은 날+10일)·글 연결은 `docs/tasks/trials-after.md`. 문서 `docs/tasks/trials-agent.md`.
- `scripts/trial_agent.py` — Windows PC에서 실행하는 연결기(`serve`, 작업 스케줄러 자동 실행). 체험단 줄(신청·고르기·결과 확인)과 후기 줄(`scripts/review_jobs.py`: 쿠팡 등록·가져오기·상품 페이지 읽기)이 동시에 돈다(`--lane all|trials|reviews`, `docs/tasks/aside-lanes.md`). 작업 주인의 Aside 프로필로 `aside exec --profile <id>`를 실행한다(프로필 없으면 실행하지 않고 실패 보고).
- 상품 후기: `backend/app/reviews/`(패키지. `api.py` 사용자 API·첨삭 큐, `agent_api.py` 연결기용 API, `syncs*.py`·`daily.py` 가져오기와 하루 한 번 자동), `backend/app/ai/reviews.py`(첨삭 지시문: 상품 정보 → 사용자 입력 → 다른 구매자 리뷰), 화면 `frontend/app/reviews/`. 계약 `docs/tasks/product-reviews.md`·`review-daily-sync.md`.
- 체험단 예비 기능 기록: docs/tasks/trials-removed.md
- `frontend/app/style/` — 문체 샘플 관리 화면(`/style`).
- `frontend/lib/clipboard.ts` — 복사. 본문은 HTML(소제목 굵게, 인라인 스타일)과 일반 글자를 함께 복사한다.
- `frontend/` — Next.js. 브라우저의 `/api/*` 요청은 프런트가 백엔드로 넘긴다(`next.config.ts`).
- `docker-compose.yml` — 서버에서도 그대로 쓰는 기본 구성. `docker-compose.override.yml` — 개발 전용(코드 즉시 반영).

글 상태: `queued` → `generating` → `draft`(또는 `failed`) → `approved` → `published`.
본문 표시 형식: `## 소제목`, `[사진1]`, `[가게정보]`(업로드 때 적은 가게 정보로 정보 블록을 그림, AI가 정보를 지어내지 않게), `[지도]`, `:::center`/`:::title`/`:::rating` ~ `:::`, `> 강조 문장`, `---`, `**굵게**`, `==형광펜==`, `{파랑:…}` `{분홍:…}` `{보라:…}` `{회색:…}`. 해석은 `frontend/components/BodyPreview.tsx`(미리보기, 서식 복사, 글자 복사 공용), AI 규칙은 `backend/app/ai/base.py`의 `FORMAT_RULES`와 컨셉별 규칙(`STYLE_RULES`, 참고 블로그는 `REFERENCE_STYLE_RULES`). 수정 요청 지시문은 `build_revise_prompt`, 참고 글 뼈대 추출은 `backend/app/references.py`. 쓰는 서식은 `/paste-test`(붙여넣기 시험 화면)에서 PC 네이버 에디터에 살아남는 것만 골랐다(취소선은 빠짐). `[해시태그]`는 2026-11-15부터 본문에 넣지 않는다(예전 글의 줄은 미리보기·복사에서 무시). 제목은 `장소 | 문구`(장소 = 지역 + 업종 + 가게 이름) 형식으로 고정하고 워커가 `fix_title`로 보정한다.

## 실행

Docker(집 개발 PC, 서버):

```
copy .env.example .env                                  # SESSION_SECRET 등을 채운다
docker compose up --build
docker compose exec -it backend python -m app.users create --username <아이디> --display-name <이름> --admin   # 첫 관리자, 비밀번호는 입력(없으면 잠금 해제 모드로 뜸)
docker compose exec worker codex login --device-auth   # 최초 1회
```

- 프런트 http://localhost:3000 · 백엔드 http://localhost:8000
- 프런트·백엔드 포트는 이 PC 안(`127.0.0.1`)에서만 열린다(같은 와이파이의 다른 기기에서는 안 보임). 휴대폰은 Tailscale로.
- 서버 배포는 `docs/SERVER_SETUP.md` 10절(`main`에 push하면 자동, `scripts/server/deploy.ps1`은 비상용). 서버는 `.env`의 `COMPOSE_FILE=docker-compose.yml:docker-compose.server.yml`로 서버용 구성(메모리 한도, 로그 회전, cloudflared)을 함께 쓴다. `-f docker-compose.yml`만 주면 그것들이 빠지니 서버에서는 `docker compose ...`만 친다.

Docker 없이(회사 PC). DB는 SQLite(`backend/data/`)를 쓴다:

```
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m uvicorn app.main:app --port 8000     # 터미널 1
.venv\Scripts\python -m app.worker                            # 터미널 2
cd ..\frontend && npm install && npm run dev                  # 터미널 3
```

테스트: `cd backend && .venv\Scripts\python -m pytest`. 호스트에 Python이 없는 집 PC에서는 일회용 컨테이너로 돌린다(명령은 `.claude/agent-rules.md`).

## 지킬 것 (서버 노트북 이전 대비)

서비스는 나중에 GPU 없는 상시 가동 서버 노트북으로 옮긴다. 코드 수정 없이 옮길 수 있도록:

- 설정은 전부 환경변수로(`config.py`). `.env`는 커밋하지 않고 `.env.example`만 갱신한다.
- 로그는 표준 출력에 JSON으로(`logging_config.py`). 작업 관련 로그에는 `extra={"job_id": ..., "stage": ...}`를 넣는다.
- `/health`는 가동 감시용으로 유지한다.
- 데이터(DB, 업로드 사진, Codex 로그인 정보)는 Docker 볼륨에만 둔다.

## 진행 상황 (2026-11-16)

체험단(무신사, 2026-11-17부터 `main`에 합침): AI 고르기(취향 문구 → Aside가 후보) → 확인 → Aside 실제 신청 → 선정 이후 관리. 실제 신청은 회사 PC(본인 계정)와 집 PC(seul, 94건, 2026-11-16 밤)에서 성공했고 결과 확인(응모 내역 읽기)도 회사 PC에서 첫 실행 성공. 경위와 결정은 `docs/HANDOFF.md` 인계 기록 4~7. 카카오 선물하기 체험단은 하지 않는다(PC 접속 차단, 계정 위험).

1. 뼈대 — 완료. 2026-11-13 회사 PC(WSL2 Ubuntu + Docker Engine)에서 `docker compose up --build`로 확인: 이미지 빌드, Postgres, 컨테이너 안 Codex 로그인(`--device-auth`)과 `codex exec`, 업로드부터 초안까지(사진 2장, 약 42초), 백엔드 코드 즉시 반영.
2. 사진 업로드와 전처리 — 완료. 테스트로 확인.
3. AI 초안 생성 — 완료. 회사 PC에서 Docker 없이 실제 Codex로 업로드부터 초안까지 확인(사진 2장, 약 32초, 토큰 약 2만).
4. 미리보기, 수정, 승인 화면 — 완료. 2026-11-13 집 PC에서 frontend design 플러그인으로 네이버 블로그 느낌 재디자인, 사용자가 화면 확인 후 만족.
   - 사용성 점검(`docs/tasks/usability-audit.md`) 묶음 A~D 반영: 작성/올림 취소, 다시 쓰기 실패 시 초안 유지, Codex 로그인·한도 오류 시 대기열 일시 정지, 워커 상태 표시, 버전 기록, 충돌 방지, 올리기 5단계 체크, 사진 여러 장 공유, 목록 상태 탭. 남은 것은 묶음 E.
   - 글 분량을 메모 양과 사진 수로 정하고 반복·사진 묘사·해설 문장을 금지, 참고 뼈대를 사진 수에 맞게 압축(앙호두 사례: 1747자 → 목표 600~950자). **실제 Codex로 전후 비교는 아직.**
   - 문체 샘플, 메모 고쳐서 다시 쓰기 화면 — 완료(fake 제공자로 브라우저 확인). 실제 샘플로 Codex 결과 말투는 아직 확인 안 함.
   - 업로드 화면 사진 순서 바꾸기, 빼기, 사진별 메모(지시문 반영) — 완료. Alembic 도입, Postgres에서 기존 DB stamp 후 마이그레이션 확인.
   - 접속 보호 — 완료. 지금은 계정 로그인(2026-11-16, `APP_PASSWORD`는 '계정이 없어도 잠금' 표시로만 남음).
   - 컨셉(꾸미기): 네이버 감성(기본), 담백하게, 맛집 리뷰형, 참고 블로그(`ref:<id>`, 여러 개 `ref:a,b,…`는 글마다 무작위 하나. `ref:auto`는 예전 글용) — 완료. 업로드 때 기타 요청(`extra_request`)과 사진별 얼굴 가리기도 받는다(2026-11-15). 가게 정보(찾아가는 길, 주차 포함)와 별점은 사용자가 적은 값만 쓴다. 실제 Codex로 리뷰형 초안 확인.
   - 수정 요청(전체/부분 다시 쓰기)과 되돌리기 — 완료(가짜 제공자 테스트). 실제 Codex로는 아직 안 돌려 봄.
   - 참고 블로그 등록(`/style` 아래, 구성 뼈대만 저장) — 완료. 컨테이너에서 실제 글 읽기 확인.
   - 새 글 입력 보호 — 완료(2026-11-15). 글자는 localStorage, 사진은 IndexedDB에 자동 임시 저장(7일), 실패 시 화면 유지와 다시 올리기, 올리기 전 사진 줄이기(긴 변 2000px). `proxy.ts`를 거치는 본문 한도를 300MB로(`next.config.ts`, 기본 10MB라 휴대폰 업로드가 500).
   - 인스타 카드뉴스 — 완료(2026-11-15, 계약은 `docs/tasks/insta-cards.md`). 글 N개를 묶어 카드(1080×1350, `backend/app/cards/`, 기본 매거진 사진 스타일)와 캡션 생성, 브랜드 설정(`/style` 아래, 계정 이름은 임시 `@yourmagazine`), 올림 완료. 인스타 업로드는 직접. **실제 Codex로 카드 문구 생성은 아직.**
   - 대표 이미지 자동 생성 — 완료. 집 PC에서 재빌드(글꼴 포함)와 꾸밈 스타일 샘플 확인. **휴대폰 저장·공유는 아직 확인 안 함.**
5. 네이버에 올리기 — 복사 방식으로 확정. 승인 화면의 제목/본문/태그 복사, 사진 저장. PC 네이버 에디터에 붙여넣으면 소제목(굵게), 문단, 문단 사이 빈 줄이 유지되는 것을 확인. **휴대폰 네이버 블로그 앱에 붙여넣었을 때 서식 유지 여부는 미확인.**
6. 휴대폰 전체 흐름 테스트 — 진행 중(2026-11-15 집 PC Tailscale로 휴대폰 접속·업로드 확인, 네이버 앱 붙여넣기와 저장·공유는 아직). 집 PC에서 한다(회사 PC에는 VPN인 Tailscale을 깔지 않는다). 집 PC 호스트(Windows)에 Tailscale을 설치하고 `tailscale serve`로 `localhost:3000`을 HTTPS로 연다(휴대폰 브라우저 복사 기능은 HTTPS가 필요).
7. 서버 노트북 배포 — 완료(2026-11-19, 바깥 접속은 Cloudflare Tunnel + Access). 2026-12-02부터 push하면 자동으로 시험·반영된다(GitHub Actions). 백업 자동화(노트북 밖 보관)는 아직이고, DB 변경이 들어오는 배포 때만 받기 전에 `D:\prod\backups`에 덤프를 남긴다.

### 이어서 할 일

- 앙호두 글을 같은 메모로 다시 써서 바뀐 지시문 효과 비교(참고 컨셉의 "굵게 7줄" 요약 블록이 여전히 반복을 만드는지).
- Codex 로그인 만료·한도 초과 오류 문구 분류(`codex.py`의 `classify_failure`)는 실제 출력으로 확인 못 함. 실제로 겪으면 로그로 확인.
- 휴대폰에서 복사 → 네이버 블로그 앱 붙여넣기 확인. 서식이 깨지면 앱용으로 글자만 복사를 기본으로 하는 등 휴대폰 흐름을 다듬는다.
- 본인 글 샘플을 받아 지시문에 반영(AI 글 느낌 줄이기).
- 스키마 변경은 Alembic(`backend/alembic/`)으로 한다. `models.py`를 고친 뒤 `cd backend && .venv\Scripts\alembic revision --autogenerate --rev-id 00NN -m "영문_요약"`(번호는 메인이 정한 다음 번호, 파일 이름은 `YYYYMMDD_00NN_요약.py`)으로 리비전을 만들고 내용을 검토한다(개발용 override가 `backend/alembic`도 연결하므로 리비전 파일을 호스트에서 만들면 컨테이너 재시작만으로 반영된다). 적용은 백엔드/워커 시작 시 `init_db()`가 자동으로 한다(`alembic upgrade head`, 동시 실행 잠금 포함). `alembic.ini`는 ASCII로만 쓴다(Windows에서 cp949로 읽힘).

## 작업 환경

- 집 개발 데스크톱(RTX 5060 8GB, Docker 있음)과 회사 PC를 같은 개발 환경으로 본다(2026-11-13 사용자 결정). 어느 쪽에서든 Docker 실행, 네이버 로그인, 자동화 작업을 한다.
- 회사 PC: WSL2 Ubuntu 26.04 안에 Docker Engine(Docker Desktop 아님, 라이선스 때문). `wsl -d Ubuntu --cd /mnt/d/dev/blog-auto -- docker compose ...`로 실행한다. 열린 WSL 창이 없으면 Ubuntu가 꺼지므로 `%USERPROFILE%\.wslconfig`에 `instanceIdleTimeout=-1`, `vmIdleTimeout=-1`을 넣었다. Docker 볼륨은 C(SSD)에 있다.
- 워커는 코드를 저장해도 자동 재시작되지 않는다. 워커 코드를 고치면 `docker compose restart worker`.
- 프런트에 새 페이지(폴더)를 추가하면 Docker 개발 환경에서는 `docker compose restart frontend`를 해야 인식된다(기존 파일 수정은 바로 반영).
- Claude Code 플러그인 context mode, frontend design을 PC마다 설치해서 쓴다(`/plugin install frontend-design@claude-plugins-official`, context mode는 `/plugin marketplace add mksglu/context-mode` → `/plugin install context-mode@context-mode`). 집 PC는 frontend design만, 회사 PC는 context mode 설치됨(2026-11-16).
- 체험단 실제 신청·AI 고르기는 PC에 **Aside**(무신사 로그인, Claude 구독 연결, Aside CLI)와 연결기(`python scripts/trial_agent.py serve`)가 켜져 있어야 한다. 지금 연결기는 서버 노트북에서만 돈다(회사 PC 연결기는 2026-11-19에 껐고 작업 스케줄러에서 '사용 안 함'). 집 PC 설정 순서는 `docs/HANDOFF.md` 인계 기록 4.
- Docker 개발 환경에서 프런트가 옛 코드를 보이면 `.next` 캐시를 지우고 재시작, 워커가 지운 코드를 실행하면 `.pyc`를 지우고 재시작(인계 기록 4의 4절).
- 커밋 제목은 `종류(영역): 한 일`(예: `fix(trials): ...`, 2026-12-02 사용자 결정, infra 저장소와 같은 규칙). 자세한 규칙은 `.claude/agent-rules.md`의 "커밋·브랜치 규칙". PC마다 한 번 `git config core.hooksPath .githooks`로 제목 확인 훅을 켠다.
- 커밋 작성자는 PC와 상관없이 개인 계정 `oldcozy <young1007450@gmail.com>`(GitHub 연동 계정, 2026-11-13 사용자 결정). 저장소 로컬 설정이라 PC마다 한 번 `git config user.name oldcozy` / `git config user.email young1007450@gmail.com`. 회사 PC도 이 저장소에서 설정해야 한다(그 전 회사 PC 커밋은 회사 계정으로 남아 있음).
- 집 PC: Windows + Docker Desktop. 호스트에 Python, Node, Codex CLI 없음(전부 컨테이너에서). GitHub는 `gh auth login` + `gh auth setup-git`으로 로그인됨. Docker Desktop 자동 시작 켬. Tailscale serve로 `https://ahn.tail3c793c.ts.net` → `localhost:3000`(휴대폰 시험).
- 에이전트 분담(2026-11-17 사용자 결정, 기능별로 바꿈): **메인 세션 = 조정 + 공통 담당**(모델·Alembic·인증·계정·설정·Docker·공용 화면 틀·문서, `main` 합치기·푸시, 실행 중인 앱과 연결기 재시작). 그 아래 **기능 에이전트 4개**: `blog`(블로그 글), `cards`(카드뉴스), `trials`(체험단), `reviews`(상품 후기) — 정의는 `.claude/agents/`, 담당 파일·규칙은 `.claude/agent-rules.md`. Orca에서는 메인 작업 폴더 아래 고정 작업 폴더(worktree, 브랜치 `oldcozy/<이름>`, Orca 이름 블로그·카드뉴스·후기·체험단, 회사 PC와 집 PC에 각각)에 하나씩 띄워 두고 메인이 `orca terminal send`로 일을 준다. 기능 에이전트는 자기 브랜치에 커밋하고, 공통 파일·DB 변경은 메인에 요청한다(리비전 번호는 메인이 정함). 에이전트가 끝나면 메인이 묻지 않고 테스트·`main` 합치기·앱 재시작까지 반영하고, 푸시는 사용자에게 묻는다. 중간에 '공통 담당 에이전트'를 따로 두는 안은 전달 단계가 늘어 병목이 되므로 쓰지 않는다(메인 대화가 너무 길어지면 기능 에이전트와 나란히 두는 안을 다시 검토).
