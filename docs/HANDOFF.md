# 인계 기록 (2026-11-13)

이 프로젝트를 처음 기획하고 1~4단계를 만든 세션의 내용을 정리한 문서다. 새 세션은 `CLAUDE.md`를 먼저 읽고, 배경과 이유가 필요할 때 이 문서를 본다. 결정이 바뀌면 `CLAUDE.md`를 고치고, 이 문서는 당시 기록으로 둔다.

## 1. 사용자가 원하는 것

- 사진을 올리고 간단한 방향성을 적으면 블로그 글이 자동으로 작성되고 포스팅되는 서비스.
- 블로그는 개인용이다(읽는 사람은 누구나, 쓰는 사람은 본인 1명). 수익도 기대한다.
- 서버를 항상 켜두고 휴대폰과 데스크톱 어디서든 접속해 작업하고 싶다.
- 서버에는 서비스 상시 실행, 로그 모니터링(나중에 다른 프로젝트로 확장), 스토리지 역할을 맡기고 싶다.
- 형상관리는 GitHub. Claude Code 플러그인 context mode(토큰 절약)와 frontend design(디자인)을 꼭 쓰고 싶다.
- 대화는 한국어로 한다.

## 2. 기기와 계정

| 기기 | 사양 / 상태 | 역할 |
|---|---|---|
| 집 개발 데스크톱 | 라이젠5 7500F, RAM 32GB, RTX 5060(8GB), Windows | 메인 개발, Docker 실행, 네이버 자동화 개발 |
| 집 서브 노트북 | Windows, 사양 미확인 | 필요할 때 클론해서 사용. 아직 안 씀 |
| 집 서버용 노트북 | Windows, 사양 미확인(RAM, 저장 공간을 물어봤으나 답 없음), GPU 없음 | 7단계에서 상시 가동 서버 |
| 회사 PC | Windows 11, Git/Node 24/Python 3.12 있음, Docker 없음 | 코드 작성과 개별 실행만. 지금까지의 작업 장소 |

- AI 계정: 회사 ChatGPT Business(구 Team)와 Codex, Claude Team. 개인 구독은 없다. 사용자는 회사 계정을 이 프로젝트에 써도 괜찮다고 했다.
- GitHub: `https://github.com/oldcozy/blog-auto` (private, 라이선스 없음). 회사 PC에 로그인 정보가 저장되어 푸시 가능.
- 커밋 작성자는 회사 PC의 git 전역 설정으로 기록되어 있다. 개인 이메일로 바꿀지 두 번 물었으나 답이 없어 그대로 두었다.

## 3. 결정과 이유

### 플랫폼: 네이버 블로그

- 처음에는 워드프레스(자체 호스팅 + 애드센스)를 권했다. 공식 API로 완전 자동 발행이 되고 수익화 제약이 적어서였다.
- 사용자가 네이버 블로그로 하고 싶다고 해서 변경했다. 네이버는 공식 글쓰기 API가 없다.
- 발행 방식은 세 가지 중 (b)로 정했다(사용자가 "권장 사항으로 진행"이라고 함).
  - (a) 초안만 만들고 직접 붙여넣기 — 구현 완료. 자동화가 깨졌을 때의 대비책으로 유지한다.
  - (b) 브라우저 자동화로 임시저장까지, 발행 버튼은 사용자가 직접 — **결정, 미구현**.
  - (c) 발행까지 자동 — 계정 제재와 검색 저품질 위험 때문에 하지 않는다.
- 네이버 수익(애드포스트)은 운영 기간, 글 수, 방문자 수 조건이 있다. 정확한 기준은 신청 시점에 확인한다.
- AI가 양산한 글은 검색에서 불리하다. 직접 찍은 사진과 본인 경험 메모, 발행 전 검수가 이 서비스의 강점이므로 유지한다.

### AI 호출: Codex CLI 우선

- 사용자는 무료로 쓰고 싶어 했다. 검토한 것:
  - **Ollama(로컬)**: RTX 5060 8GB로는 4B~8B급 모델까지 무난하다. 사진 분류나 태그 추출 같은 보조 작업은 가능하지만 한국어 본문 품질이 부족하고, 서버 노트북에는 GPU가 없다. 본문 작성에는 쓰지 않기로 했다.
  - **Sign in with ChatGPT(구독 사용량을 앱에서 직접 사용)**: 처음에 Plus/Pro 전용이라고 잘못 답했다가, OpenAI 도움말 원문(2026-11-13 갱신)을 확인하고 Business도 대상임을 정정했다. 다만 참여 앱과 등록된 오픈소스 클라이언트만 되고, Business는 워크스페이스 관리자가 앱별로 허용해야 한다. 개발 문서는 오픈소스 앱의 사용량 연동을 아직 Plus/Pro로 적고 있어 문서 간 불일치가 있다. 자체 제작 비공개 앱이 등록 가능한지는 확인하지 못해 보류했다.
    - https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites
    - https://developers.openai.com/siwc/quickstart
  - **Codex CLI**: Business에 포함. 등록이나 앱별 승인이 필요 없다. **1순위로 결정하고 구현했다.**
  - **유료 API / Gemini 무료 등급**: Codex가 막혔을 때의 대비책. 구조만 열어두고 구현하지 않았다.
- Codex 방식의 주의점: 사용량이 업무용 Codex 한도와 공유된다. 워크스페이스 관리자가 사용 내역을 볼 수 있다. 계정이 회수되면 멈춘다. 로그인이 풀리면 다시 로그인해야 한다.

### 개발과 배포

- 개발은 집 개발 PC에서 먼저 하고, 서버 노트북 배포는 나중에 한다. 서버로 옮길 때는 레포를 클론해 `docker compose -f docker-compose.yml up -d --build`를 실행한다.
- 이미지에 들어가지 않는 것은 따로 처리한다: `.env`, DB 데이터와 사진(필요할 때만 이전), Docker 설치, 상시 가동 설정, Codex 로그인.
- 로그 모니터링과 인프라는 앱과 분리된 별도 묶음으로 서버에 둔다(모든 프로젝트가 공유). 처음에는 Dozzle + Uptime Kuma + Caddy로 가볍게 시작하고, 프로젝트가 늘면 Loki + Grafana로 바꾼다.
- 서버의 인프라를 개발 PC의 앱과 연결하지는 않는다(개발 PC는 상시 가동이 아니어서 장애 알림만 생긴다). 개발 중 로그는 터미널로 본다.
- 서버 기본 세팅(상시 가동 설정, Docker, Tailscale, 인프라 묶음)은 앱과 무관해서 미리 해둬도 된다. 우선순위는 앱 개발.
- 원격 접속은 Tailscale. 회사 PC에서 집 서버로 VPN을 연결하는 것은 회사 보안 정책에 걸릴 수 있어 피한다.
- 블로그 자체를 집 서버에 올리는 것은 권하지 않았다(워드프레스 검토 당시). 네이버로 바뀌어 지금은 해당 없다.

## 4. 회사 PC에서 확인한 것

- 프런트 빌드(Next.js 16.4.6), 백엔드 테스트 6개 통과.
- Docker 없이 백엔드 + 워커 + 프런트를 띄워 프런트(프록시) → 백엔드 → SQLite → Codex까지 전체 흐름 실행.
- Codex CLI 0.168.0, 기본 모델 `gpt-6.1-sol`. 사진 2장으로 초안 생성에 약 32초, 토큰 약 2만 2천. 합성 이미지 1장 분석은 약 9초, 토큰 약 2만(대부분 Codex 기본 지시문으로 보인다).
- 메모가 한 줄뿐이면 글이 사진 묘사에 머문다. 메모에 감상과 강조할 점을 넣으니 메모 내용이 글의 중심이 됐다. 그래서 업로드 화면에 장소, 한 줄 감상, 강조할 점, 글 방향을 따로 받는다.
- 저장된 사진의 촬영 정보(EXIF, GPS)가 0건인 것을 확인.
- 화면은 브라우저에서 폭 480px로 확인(글 보기, 승인 후 화면, 목록, 새 글).

### 확인하지 못한 것

- Docker 실행 전체(한 번도 안 돌렸다). 특히 백엔드 이미지에 Node를 복사해 Codex CLI를 설치하는 방식, 컨테이너 안에서의 `codex login --device-auth`, `codex exec` 읽기 전용 샌드박스.
- Postgres에서의 동작(SQLite로만 확인).
- 코드 저장 시 컨테이너 즉시 반영(폴링 설정).
- 아이폰 HEIC 실제 파일(코드는 있으나 샘플 파일로 확인하지 않음).
- 휴대폰 실제 접속(큰 사진 여러 장 업로드, 복사 버튼).
- Codex 사용량이 Business 한도에서 실제로 얼마나 차감되는지(ChatGPT 사용량 화면에서 사용자가 확인해야 한다).

## 5. 회사 PC에 남아 있는 것

- Codex CLI를 npm 전역으로 설치했다(`npm uninstall -g @openai/codex`로 제거 가능). 로그인 정보는 원래 있던 Codex 데스크톱 앱의 것이다.
- `D:\dev\blog-auto\backend\.venv`, `frontend\node_modules`, `frontend\.next` (모두 git 제외).
- 테스트로 만든 글과 사진(`backend\data`)은 삭제했다. 실제 시크릿은 없다.

## 6. 다음에 할 일 후보

`CLAUDE.md`의 "집 개발 PC에서 이어서 할 일"이 우선이다. 그 밖에 사용자에게 제안했고 아직 답을 받지 못한 것:

Docker와 네이버 로그인 없이 가능한 것(회사 PC에서도 가능):

1. **문체 샘플 반영** — 본인이 쓴 글 몇 편을 저장해 두고 지시문에 넣어 말투를 따라 쓰게 한다. 샘플은 사용자에게 받아야 한다. (추천 1순위)
2. **서식 유지 복사** — 본문 복사 시 소제목과 문단 서식이 네이버 에디터에 그대로 붙게 한다. (추천)
3. **메모 고쳐서 다시 쓰기** — 서버 쪽(`POST /api/posts/{id}/regenerate`에 메모 전달)은 있고 화면만 없다. (추천)
4. 업로드 화면 보강 — 사진 순서 바꾸기, 빼기, 사진별 한 줄 메모.
5. 접속 보호 — 와이파이나 Tailscale로 열기 전에 간단한 비밀번호 잠금.
6. 화면 다듬기 — frontend design 플러그인 사용.
7. HEIC 실제 파일 확인.

작성은 되지만 확인에 조건이 필요한 것:

- API 제공자(Gemini, Claude) — API 키가 있어야 확인 가능.
- 서버 인프라 구성 파일(Dozzle, Uptime Kuma, Caddy) — Docker가 있어야 확인 가능.
- 네이버 임시저장 자동화 — 네이버에 로그인한 브라우저가 필요. 회사 PC에 개인 로그인 세션을 남기지 않으려고 집 PC 작업으로 정했다.

## 7. 사용자에게 받아야 할 것

- 서버 노트북 사양(RAM, 저장 공간) — 인프라 묶음을 어디까지 올릴지 정하는 데 필요.
- 본인 글 샘플 두세 편 — 문체 반영용.
- (선택) Gemini 무료 API 키 — 대비용 제공자 확인.
- (선택) 커밋 작성자 이메일을 개인 것으로 바꿀지.

## 8. 서버 노트북 적용 순서 (7단계)

기본 세팅(앱과 무관, 미리 가능):

1. 상시 가동 설정: 절전 해제, 덮개 닫힘 동작, 충전 제한(60~80%), 정전 후 자동 부팅, Windows 업데이트 재부팅 시간.
2. WSL2 + Docker 설치, 부팅 시 자동 시작.
3. Tailscale.

인프라 묶음(별도 레포 또는 별도 compose, 모든 프로젝트 공유):

1. Caddy(서비스별 주소), Dozzle(로그), Uptime Kuma(가동 감시, 텔레그램이나 디스코드 알림).
2. 백업: DB와 사진을 외장 디스크나 클라우드로 주기 백업. 노트북 디스크 하나는 백업이 아니다.

앱 배포:

1. 레포 클론, 서버용 `.env` 작성.
2. `docker compose -f docker-compose.yml up -d --build`.
3. `docker compose exec worker codex login --device-auth`.
4. Uptime Kuma에 `/health` 등록.
5. 휴대폰에서 Tailscale로 접속해 확인.
6. 네이버 자동화를 서버에서 돌리려면 브라우저와 네이버 로그인 세션 유지가 필요하다. 방식은 5단계 구현 때 정한다.

필요해지면: GitHub Actions 자동 배포, Loki + Grafana.

---

# 인계 기록 2 (2026-11-13 오후, 회사 PC 세션)

이 세션에서 바뀐 결정은 `CLAUDE.md`에 반영했다. 여기에는 경위, 겪은 문제, 집에서 이어서 할 순서를 남긴다.

## 1. 이 세션에서 한 일 (커밋 순서)

| 내용 | 비고 |
|---|---|
| 회사 PC에 WSL2 Ubuntu 26.04 + Docker Engine 설치, Docker 전체 실행 확인 | Docker Desktop은 회사 라이선스 조건 때문에 쓰지 않음 |
| 접속 보호(`APP_PASSWORD`), 업로드 화면 보강(사진 순서/빼기/사진별 메모), Alembic 도입 | Orca 워커 2개(Codex, Claude)로 병렬 작업 후 합침 |
| 복사 HTML: 문단 사이 빈 줄, 모든 글자에 크기 지정 | 네이버 에디터가 크기 없는 글자를 커서 위치 크기로 붙임 |
| 꾸미기 블록과 컨셉: 네이버 감성(기본), 담백하게, **맛집 리뷰형**, **참고 블로그** | 참고 글: https://m.blog.naver.com/khjrich99/224475466552 를 분석해 맛집 리뷰형을 만듦 |
| 수정 요청(전체/부분 다시 쓰기), 되돌리기 | 부분 수정은 사진을 첨부하지 않아 사용량을 아낌 |
| 참고 블로그 등록(구성 뼈대만 저장) | `/style` 화면 아래쪽 |
| 대표 이미지 자동 생성(사진 2×2 + 가게 이름/특징 글자) | Codex 워커가 `cover-image` 브랜치에서 작업, 퇴근 직전 main에 합침. Docker 재빌드 후 화면 확인은 아직 |
| 붙여넣기 시험 화면 `/paste-test` | 어떤 서식이 네이버 에디터에 살아남는지 확인용 |

## 2. 겪은 문제와 교훈

- **네이버 계정 보호조치**: Playwright가 띄운 Chrome(원격 디버깅 포트, "자동화 소프트웨어가 제어 중")에서 사용자가 네이버에 로그인하자 '아이디 보호조치'가 걸렸다. 사용자가 해제하고 비밀번호를 바꿨다. 이후 브라우저 자동화를 접고 복사 방식으로 확정했다. 다시 제안하지 않는다.
- Chrome 확장(Claude in Chrome)은 `blog.naver.com` 접근이 정책상 막혀 있다.
- **WSL 설치**: `wsl --install` 뒤 일반 "다시 시작"을 누르면 Windows 업데이트와 함께 밀린 VirtualMachinePlatform 켜기가 적용되지 않았다. "업데이트 및 다시 시작"으로 해결했다.
- **WSL 유휴 종료**: 열린 WSL 창이 없으면 Ubuntu가 몇 초 뒤 꺼져 컨테이너도 같이 내려갔다. `%USERPROFILE%\.wslconfig`에 `instanceIdleTimeout=-1`, `vmIdleTimeout=-1`.
- **Orca 워커를 코디네이터 탭에 띄우기**: `orca terminal create`로 현재 작업 공간에 탭을 만들고 다른 worktree로 `cd` 한 뒤 Codex를 실행하는 방식을 시도했다. Orca는 터미널과 작업 공간이 다르면 `worker-start --worktree <그 worktree>`를 거부하고, `--worktree current`로 붙이면 Codex 샌드박스 안에서 `orca`(PATH 밖)를 실행하지 못해 보고를 못 한다. **워커는 `worker-start --worktree new-child`(또는 해당 worktree 경로)로 Orca가 직접 띄우게 한다.** 또 Codex는 새 폴더에서 처음 실행할 때 "Trust this folder?"를 묻는다(사용자가 직접 선택).
- 워커가 브라우저 시험 중 실제 Docker 앱(3000/8000)에 글을 올려 Codex 사용량을 쓴 일이 있었다. 작업 지시서에 "원래 저장소의 Docker 앱에 요청하지 말 것"을 넣는다.
- Windows 터미널의 curl로 한글 폼 값을 보내면 깨진다. 시험할 때는 UTF-8 파일(`-F "field=<file"`)로 보낸다.

## 3. 집 PC에서 이어서 할 순서

1. `git pull`
2. `.env` 만들기: `copy .env.example .env` 후 `APP_PASSWORD`(원하는 비밀번호), `SESSION_SECRET`(32바이트 이상 무작위, 예: `python -c "import secrets;print(secrets.token_hex(32))"`)을 채운다. 회사 PC `.env`의 `testpass123`은 시험용이다.
3. `docker compose up --build` → 백엔드가 시작하면서 Alembic 마이그레이션(0001~0006)을 자동 적용한다.
4. `docker compose exec worker codex login --device-auth` (최초 1회, 회사 ChatGPT Business 계정)
5. 브라우저 http://localhost:3000 → 로그인 → 새 글 → 컨셉 "맛집 리뷰형"으로 실제 사진 몇 장 올려 보기
6. `/style` 아래 "참고 블로그"에 마음에 드는 글 주소 등록 → 컨셉 "참고: …"로 써 보기
7. 대표 이미지: 승인 화면의 "대표 이미지" 카드에서 만들고 저장해 보기(작업 지시서는 `docs/tasks/cover-image.md`, 기록용)
8. 휴대폰 테스트: 집 PC 호스트(Windows)에 Tailscale 설치 → `tailscale serve`로 `localhost:3000`을 HTTPS로 → 휴대폰 Tailscale 앱으로 접속 → `/paste-test`와 실제 글을 네이버 블로그 앱에 붙여넣어 서식 확인

## 4. 남은 작업 후보

- 휴대폰 네이버 블로그 앱 붙여넣기 결과에 따라 휴대폰용 복사 방식 조정(서식이 깨지면 글자 복사 기본 등)
- 실제 사진으로 맛집 리뷰형/참고 블로그 컨셉 결과 다듬기(지시문 `backend/app/ai/base.py`)
- 참고 블로그 컨셉의 정렬: 지금은 AI가 `:::center`로 감싸야 가운데 정렬이 된다. 참고 글이 전부 가운데면 맛집 리뷰형처럼 앱이 전체를 가운데로 그리게 할 수 있다(참고 글 저장 시 가운데 비율 계산)
- 본인 글 샘플(문체) 받아서 반영
- 화면 다듬기(frontend design 플러그인)
- 서버 노트북 배포(인계 기록 1의 8절)

## 5. 회사 PC에 남아 있는 것

- WSL2 Ubuntu(사용자 `jyahn`) + Docker Engine, `.wslconfig`, Docker 볼륨(시험 글 1~7번, 컨테이너 안 Codex 로그인)
- Orca worktree: `C:\Users\jy.ahn\orca\workspaces\blog-auto\{upload-photos,auth-lock,cover-image}` 와 같은 이름의 브랜치(합친 뒤에는 지워도 됨)
- 메모리: `C:\Users\jy.ahn\.claude\projects\D--dev-blog-auto\memory\` (네이버 자동화 보호조치 기록)

---

# 인계 기록 3 (2026-11-13 저녁 ~ 11-15, 집 PC 주말 세션)

> 2026-11-16 정리: 아래 Codex 워커(Orca) 방식은 제거했고 지금은 Aside 연결기만 쓴다. 현재 방식은 [trials-agent.md](tasks/trials-agent.md).
> 2026-11-16 체험단 실제 신청 연결 후속: [체험단 에이전트 연결](tasks/trials-agent.md).
> 앱에서 실제 신청 작업을 만들고 Windows 연결기가 작업마다 전용 Codex 워커를 시작하도록 수정했다.
> 일반 대화 우편함 방식은 미착수 문제가 있어 제거했다. Alembic 0015~0017이며 서버는 대상 사이트의 세션을 쓰지 않는다.
> 전용 워커의 화면 조작 도구는 읽기 전용 창 목록 조회로 확인했다. 구 연결기는 종료하고 새 버전으로 시작해야 한다.
> `TRIAL_AGENT_TERMINAL`은 실행 보고용 전용 대화 또는 실행용 Codex 대화로 설정하며 개발 조정 담당 Claude는 지정하지 않는다.
> 멈춘 32개 작업은 종료되었다. 사용자 결정으로 첫 실행 2개 제한은 제거했으며, 한 묶음 최대 100개·동시 한 묶음·사용자 동의를 유지한다.
> 실제 계정의 체험단 신청은 아직 실행하지 않았다. PC·Orca 대화·연결기가 켜져 있어야 하며 카카오는 미지원.

회사 PC의 Claude가 바로 이어받도록 남긴다. 바뀐 결정은 `CLAUDE.md`에도 반영했다. 이 세션의 작업은 전부 main에 합쳐 푸시했다(마지막 `09992f7`). 작업 브랜치는 지웠다.

## 1. 한 일 (main 커밋 순서)

| 내용 | 계약/문서 |
|---|---|
| 글 분량을 메모 양·사진 수로 정함, 반복·사진 묘사·해설 금지, 참고 뼈대 압축, 참고 글 제목 기록(`posts.reference_title`) | 계기: 앙호두 글(참고 3개)이 어색함 |
| 막다른 길 없애기(묶음 A): 작성/올림 취소, 다시 쓰기 실패 시 초안 유지, Codex 로그인·한도 오류 시 대기열 일시 정지, 워커 상태(`worker_state`) | `docs/tasks/usability-audit.md` (남은 것 묶음 E) |
| 네이버 블로그 느낌 재디자인(frontend-design 플러그인), 버전 기록(`post_versions`), 충돌 방지(`base_updated_at` → 409), 올리기 5단계 체크, 대표 이미지 꾸밈 스타일 6종(제목은 항상 가게 이름) | 사용자가 화면 확인 후 만족 |
| 인프라 설계 초안 | `docs/INFRA.md` |
| 인스타 카드뉴스: 글 N개(1~8) → 카드(1080×1350) + 캡션, 매거진 사진 스타일 기본, 브랜드 설정(계정 이름 임시 `@yourmagazine`, 포인트 색 `#F5BA28`, 회차, 고정 해시태그), 가게별 메뉴 사진, 같은 스타일로 새로 만들기, 올림 완료 | `docs/tasks/insta-cards.md` |
| 상단 메뉴: 내 글 / 카드뉴스 / 내 문체, 카드뉴스 탭에서는 "+ 새 카드뉴스" | |
| 휴대폰 업로드 500 수정: `proxy.ts`를 거치는 요청 본문 한도 10MB → 300MB(`next.config.ts`의 `proxyClientMaxBodySize`) | |
| 새 글 입력 보호: 글자 localStorage + 사진 IndexedDB 자동 임시 저장(7일), 실패 시 화면 유지·다시 올리기, 올리기 전 사진 긴 변 2000px로 줄이기, 진행률 | 계기: 휴대폰에서 다 쓴 글이 실패 후 사라짐(복구 불가였음) |
| 글 옵션 6가지: 기타 요청(`posts.extra_request`), 참고 글 여러 개(`ref:a,b,…` 중 무작위 하나, `ref:auto`는 예전 글용), 얼굴 모자이크(사진별 체크, OpenCV YuNet, 원본 보존, `<이름>.blur.jpg`), 본문 `[해시태그]` 제거, 가게 정보 이모지 형식(📍위치/📍찾아가는 길/⏰영업시간/📞전화번호/🅿️주차), 제목 `장소 \| 문구` 고정(워커가 `fix_title`로 보정) | `docs/tasks/post-options.md` |

마이그레이션은 0007~0012까지 늘었다(백엔드/워커 시작 시 자동 적용).

## 2. 일하는 방식 (사용자 결정, 이 PC 메모리에만 있던 것)

- **에이전트 3개 분담**: `.claude/agents/`의 `ui-ux`, `backend`, `ai-writing`을 동시에 백그라운드로 돌린다. 메인 세션은 계약 문서(`docs/tasks/*.md`) 작성 → 에이전트 배분 → 반영·커밋. 공통 규칙 `.claude/agent-rules.md`.
- **에이전트가 끝나면 묻지 않고 바로 반영**: 백엔드 테스트 + 프런트 `tsc` → 필요한 재빌드/재시작 → 동작 확인 → 작업 브랜치에 커밋. **main 합치기와 푸시는 사용자에게 묻는다.**
- 프런트를 크게 바꾼 뒤에는 Next 개발 캐시를 지우고 재시작한다(`docker compose exec -T frontend sh -c 'rm -rf .next/* .next/.[!.]*'` → `docker compose restart frontend`). 안 그러면 "Export … doesn't exist" 오류가 났다.
- 테스트는 `.env`의 `APP_PASSWORD`와 상관없이 돈다(`conftest.py`가 비움).
- 커밋 작성자 `oldcozy <young1007450@gmail.com>`.

## 3. 회사 PC에서 이어서 시작하는 순서

1. `git pull` (main). 회사 PC 저장소에서 `git config user.name oldcozy`, `git config user.email young1007450@gmail.com`이 되어 있는지 확인.
2. **Docker 이미지 재빌드가 필요하다**: 백엔드에 `opencv-python-headless`와 얼굴 찾기 모델(YuNet, Dockerfile이 커밋 고정 주소 + SHA-256 확인으로 받음), 글꼴이 추가됐다.
   `wsl -d Ubuntu --cd /mnt/d/dev/blog-auto -- docker compose up -d --build`
   → 시작하면서 마이그레이션 0007~0012 자동 적용. 회사 PC의 DB·사진·Codex 로그인은 회사 PC Docker 볼륨에 있어 집 데이터와는 별개다.
3. Docker 없이(SQLite) 돌릴 때: `pip install -r requirements-dev.txt`로 opencv가 깔린다. YuNet 모델 파일이 없으면 Haar cascade로 대체된다(정확도 낮음). 모델을 쓰려면 받아서 `.env`의 `FACE_MODEL_PATH`에 경로를 적는다(주소와 SHA는 `backend/Dockerfile`).
4. 회사 PC에는 Tailscale을 깔지 않는다(사용자 결정). 휴대폰 시험은 집 PC(`https://ahn.tail3c793c.ts.net`, `tailscale serve --bg 3000`)에서만.

## 4. 확인하지 못한 것 (실제 Codex·실기기)

- 실제 Codex로: 바뀐 지시문의 앙호두 전후 비교, 제목 `장소 | 문구` 형식 준수, 기타 요청 반영, 카드뉴스 문구 생성, 수정 요청.
- 실제 사람 얼굴 사진으로 모자이크 정도(사용자 휴대폰 사진으로 확인 필요).
- 가게 정보 이모지 형식을 PC 네이버 에디터에 붙였을 때 빈 줄과 🅿️ 유지.
- 휴대폰 네이버 블로그 앱 붙여넣기, 대표 이미지·카드 휴대폰 저장/공유, 새 글 임시 저장(비행기 모드 실패 → 다시 올리기).

## 5. 남은 일과 열린 제안

- 제목 예시의 "내돈내산"을 협찬 글에도 따라 쓸 수 있음 → 메모에 있을 때만 쓰게 할지 사용자에게 제안해 둠(답 없음).
- 집 PC 보안: 집 PC 이더넷이 공인 IP라 3000/8000 포트가 Windows 방화벽만으로 막혀 있다. compose 포트를 `127.0.0.1:`로 묶자고 제안(아직 안 함). Tailscale serve는 localhost로 넘기므로 묶어도 휴대폰 접속은 된다.
- 블로그를 같이 관리하는 사람 1명 공유: 그 사람이 Tailscale 앱 설치(3안). tailnet 멤버 초대가 "Needs Approval" 상태였다. 멤버 대신 기기 공유(Share)를 권했고, 멤버로 승인하면 ACL로 `ahn:443`만 허용하자고 제안.
- 카드뉴스: 스크린샷 검은 띠 자동 자르기, 가게 4곳 마무리 카드 샘플, 빈 목록의 "글 골라서 카드뉴스 만들기" 버튼 정리(제안만).
- 사용성 점검 묶음 E, 본인 글 문체 샘플 받기, 서버 노트북 배포와 도메인(`docs/INFRA.md`).
- 하지 않기로 한 것: 피클 AI 등 제3자 에이전트로 네이버 자동 발행(계정 위험, 결정사항 위배), 인스타 비공식 로그인 자동화.

---

# 인계 기록 4 (2026-11-16, 회사 PC 세션: 체험단 기능)

집 PC의 Claude가 이어받도록 남긴다. 브랜치는 **`trials`**(main에 아직 안 합침). 되살리기용 태그 **`trials-before-ai-pick`**(26928b9).

## 1. 만든 것: 체험단 탭 (무신사)

최종 흐름(사용자 결정):
1. **AI가 고르기**: 취향 문구(매번 수정, 최근 문구 불러오기)와 최대 후보 수를 적고 [Aside에게 고르게 하기] → Aside가 무신사 체험단 목록을 훑어 **신청 없이** 후보만 돌려줌 → "AI 후보" 탭에 고른 이유·옵션 표시. 이미 신청·선정 이후·후보에서 뺀 상품은 제외(명령에 번호 목록 전달 + 앱에서 한 번 더 거름).
2. **확인 후 실제 신청**: 후보를 100개 단위로 선택·제외·옵션 수정 → 동의 체크 → [실제 신청] → PC의 **연결기**(`scripts/trial_agent.py serve`)가 상품마다 `aside exec --json`으로 Aside에 신청을 맡기고 결과(JSON 한 줄)를 앱에 기록.
3. 신청함 → 선정/미선정 → 받음 → 글 씀 관리.

설정(체험단 탭 [설정]): 배송 요청사항(기본 "문 앞에 놔주세요", 띄어쓰기 차이는 같은 문구로 봄), **필수 동의 대행**(기본 꺼짐, 켜면 개인정보 수집·이용/제3자 제공/패널티 정책/0원 명시 결제만 체크, 선택 동의·실금액·결제수단·목록 밖 동의는 멈춤), 상품 사이 무작위 대기(사용자 결정으로 무작위 유지).

자세한 계약: `docs/tasks/trials-agent.md`(현재 기준), 지운 기능과 되살리는 방법: `docs/tasks/trials-removed.md`, 옛 계약: `trials.md`, `trials-2.md`.

## 2. 거쳐 온 결정 (다시 제안하지 말 것)
- **카카오 선물하기 체험단은 하지 않는다.** PC 접속을 카카오가 막아 두었고(모바일 전용), 우회는 계정 제재 위험.
- **우리 서버는 무신사를 직접 읽지 않는다**(robots.txt가 수집 금지). 목록 읽기와 클릭은 사용자 브라우저(Aside)에서만.
- 무신사 체험단 페이지에는 자동화 감지가 켜져 있다(`isAutomationGuardEnabled`, `/preuser/api/v1/automation-signals`, 관찰 모드, 블랙리스트 엔드포인트 존재). 사용자가 위험을 알고 자기 계정으로 쓰기로 결정. **감지 회피 장치는 넣지 않는다**(무작위 대기만 사용자 결정으로 유지).
- 실행 주체: Codex 워커(Orca + computer-use) → **Aside CLI**로 교체. Codex 방식은 화면 캡처·좌표 계산이라 느리고 다중 모니터 좌표 오류가 반복됐다. Aside는 로그인 확인 시험이 6초.
- 북마크 가져오기·규칙 분류·차례로 신청·Codex 실행·옛 Aside 지시문 복사·자동 갱신은 지웠다(되살리기는 `trials-removed.md`).
- 역할 분담(사용자 결정): 코드 수정은 Claude(+서브에이전트), Codex에는 맡기지 않는다.

## 3. 집 PC에서 똑같이 쓰는 순서
1. 코드: `git fetch` → `git checkout trials` (main에 합쳤다면 main). `git config user.name oldcozy`, `git config user.email young1007450@gmail.com` 확인.
2. `.env`에 추가(값은 회사 PC와 달라도 됨, 커밋 금지):
   - `TRIAL_AGENT_TOKEN=` 32바이트 이상 무작위(`python -c "import secrets;print(secrets.token_hex(32))"`)
   - `TRIAL_AGENT_API_BASE=http://127.0.0.1:8000`
   - (선택) `TRIAL_AGENT_ASIDE=`(aside.exe 경로, 비우면 PATH → `%LOCALAPPDATA%\Aside\CLI\current\aside.exe`), `TRIAL_AGENT_ASIDE_PROFILE=`(브라우저 프로필 id)
3. `docker compose up -d --build` → 마이그레이션이 0020까지 자동 적용. 확인: `docker compose exec -T postgres psql -U blog -d blog -tc "select version_num from alembic_version"`.
4. **Aside 설치**(Windows) → 첫 설정에서 Chrome 데이터 가져오기와 비밀번호 가져오기는 **Skip** → AI 구독은 **Claude** 연결 → **Set up Aside CLI** 실행(사용자 PATH에 `%LOCALAPPDATA%\Aside\CLI\current` 추가됨, 새 터미널부터 인식) → 기본 브라우저 지정·사용 통계는 꺼도 됨 → **Aside 브라우저에서 무신사 로그인**.
5. 확인: `aside host profiles`(프로필이 connected), `aside exec --json --timeout 3m "https://www.musinsa.com/preuser/main 을 열고 로그인 상태만 확인해. 아무것도 누르지 마."` → `"outcome":"completed"`, 로그인됨.
6. **연결기 실행**(Windows 호스트, Orca 불필요): `python scripts/trial_agent.py serve`. 표준 라이브러리만 쓴다. **집 PC는 호스트에 Python이 없으므로 Python 3.12를 설치**하거나 `backend/.venv`를 만든다. 백그라운드로 두려면 PowerShell `Start-Process ... -WindowStyle Hidden -RedirectStandardOutput "$env:LOCALAPPDATA\blog-auto\trial-agent\connector.log"`. 한 PC에 하나만(로컬 잠금). 체험단 화면에 "PC 실행기 연결됨"이 보이면 정상.
7. 체험단 화면 [설정]에서 배송 요청사항·필수 동의 대행을 다시 정한다(DB가 PC마다 따로라 설정도 따로).
8. **연결기 자동 실행 등록**(로그인할 때 자동으로 켜지고, 비정상 종료되면 다시 켬. 관리자 권한 불필요):
   ```
   powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1
   Start-ScheduledTask -TaskName "blog-auto 체험단 연결기"
   ```
   - `scripts/run_trial_agent.ps1`이 연결기를 감싸 실행한다. Python은 `backend\.venv` → `py` → `python` 순서로 찾고, 다른 경로면 `-Python "경로"`.
   - 해제: `powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1 -Uninstall`
   - 로그: `%LOCALAPPDATA%log-auto	rial-agent\connector.log`(실행 중 출력은 `connector.log.tmp`, 끝나면 합쳐짐)
   - 이미 다른 방법으로 띄운 연결기가 있으면 먼저 끈다(단일 실행 잠금).
9. **휴대폰에서 쓰기**: 집 PC Tailscale 주소(`https://ahn.tail3c793c.ts.net`)로 체험단 화면을 열어 AI 고르기·신청을 누르면 집 PC의 Aside가 처리한다. PC는 절전 끄기, Docker·Aside(무신사 로그인)·연결기가 켜져 있어야 한다. **화면 잠금 상태에서 Aside가 동작하는지는 미확인** — 처음 한 번 잠근 채 1~2개로 시험.

집 PC와 회사 PC는 Docker DB가 따로라 **체험단 기록(중복 방지 목록)도 따로**다. 같은 계정으로 양쪽에서 신청하면 앱의 중복 방지는 서로 모른다(Aside가 페이지의 "이미 신청"을 보고 거르는 것만 공통).

## 4. 겪은 문제와 해결
- **프런트가 옛 코드를 계속 보여 줌**(Docker 개발 서버가 파일 변경을 놓침, 여러 번): `docker compose exec -T frontend sh -c "rm -rf .next/* .next/.[!.]*"` → `docker compose restart frontend`.
- **워커가 지운 코드를 계속 실행**(옛 `.pyc` 캐시): `docker compose exec -T worker sh -c "find /app/app -name '*.pyc' -delete"` → `docker compose restart worker`.
- **연결기를 다른 Orca 대화에서 띄우면 워커 시작 실패**(Codex 방식 시절). Aside 방식은 Orca와 무관.
- **Codex 로그인 토큰 무효화(token_revoked)**: 회사 PC에서 블로그 초안 생성이 "로그인 풀림"으로 멈춤 → 컨테이너에서 `codex logout` 후 `codex login --device-auth`. 집/회사 번갈아 로그인 때문으로 추정(미확정). 앱의 로그인 풀림 감지(`classify_failure`)는 실제 출력으로 동작 확인됨.
- Windows의 Git Bash curl로 한글 폼 값을 보내면 깨진다 → UTF-8 파일로 `-F "x=<file"`.
- 무신사 목록 카드는 `<a>`가 아니라 `div.gtm-impression-content[data-content-type=preuser][data-content-id]`이고 가상 스크롤이다(북마크 시절 정보, 다시 필요하면 참고).

## 5. 회사 PC에 설치·설정된 것
- WSL2 Docker(그대로), **Aside + Aside CLI**(Claude 구독 연결, 무신사 로그인), **context-mode 플러그인**(`/plugin marketplace add mksglu/context-mode` → `/plugin install context-mode@context-mode`, `ctx-doctor` 전부 PASS).
- `.env`에 `TRIAL_AGENT_TOKEN` 등(시험용 `APP_PASSWORD=testpass123`도 그대로).
- 연결기는 숨김 프로세스로 실행 중(PC를 끄면 꺼짐, 다시 켤 때 6번처럼 실행).
- Orca의 끝난 대화·작업 폴더(upload-photos, auth-lock, cover-image)는 정리함.

## 6. 남은 일과 확인 못 한 것
- AI 고르기(2차 작업)의 실제 Aside 실행 결과, 실제 신청 성공(아직 실제 신청 성공 0건), 필수 동의 화면에서의 실제 동작.
- Aside 창 최소화·화면 잠금 상태에서 동작하는지.
- 선정/미선정을 Aside로 읽어 자동 반영 → 인계 기록 5에서 구현.
- `trials` 브랜치를 main에 합치고 푸시(사용자 확인 필요).
- 루트의 커밋 안 된 `AGENTS.md`(옛 CLAUDE.md 사본) 정리.

# 계정 기능 적용 순서 (2026-11-16, `accounts` 브랜치)

계정 2개(관리자 + 한 명)와 계정별 데이터 분리. 계약과 결정은 `docs/tasks/accounts.md`. 실행 중인 앱에 적용할 때 이 순서대로 한다.

1. **코드 반영 후 마이그레이션**: `docker compose up -d --build backend worker` → 백엔드·워커 시작 때 Alembic **0021**(users, owner_id, 계정 단위 유일 제약, 체험단 마지막 신청 결과 `last_result_*`, 옵션 고르는 기준 `option_criteria`)이 자동 적용된다. 확인: `docker compose exec -T postgres psql -U blog -d blog -tc "select version_num from alembic_version"` → `0021`. 기존 행의 `owner_id`는 비어 있다.
   - 적용 직후 `.env`에 `APP_PASSWORD`가 있으면 첫 관리자를 만들 때까지 모든 API가 401이고 로그인 화면에 "첫 관리자를 만들어 주세요"가 뜬다(예전 단일 비밀번호로는 더 이상 로그인되지 않는다). `APP_PASSWORD`가 비어 있으면 그동안은 잠금 없이 기본 사용자로 동작한다.
   - `SESSION_SECRET`이 32바이트 이상이어야 로그인할 수 있다.
2. **첫 관리자 만들기**(기존 데이터가 전부 이 계정으로 옮겨진다):
   `docker compose exec backend python -m app.users create --username <아이디> --display-name <이름> --admin`
   → 비밀번호를 두 번 묻는다(화면에 안 찍힘). 파이프로 넣으려면 `--password-stdin`. Docker 없이: `cd backend && .venv\Scripts\python -m app.users create ...`.
   아이디는 영문 소문자·숫자·밑줄 3~30자, 비밀번호는 길이 제한 없음(빈 값만 안 됨). 목록 `python -m app.users list`, 비밀번호 재설정 `set-password --username <id>`.
3. **두 번째 계정**: 관리자로 로그인 → 상단 [사용자 관리](`/admin/users`) → 만들기(아이디·이름·임시 비밀번호). 상대방은 로그인 후 [계정]에서 비밀번호를 바꾼다.
4. **Aside 프로필 만들기·연결**(계정마다 다른 무신사 로그인):
   - 같은 PC의 Aside에서 상대방용 브라우저 프로필을 새로 만들고, 상대방이 그 프로필에서 직접 무신사에 로그인한다.
   - `aside host profiles`로 각 프로필의 PROFILE 값을 확인한다.
   - [사용자 관리]에서 계정마다 Aside 프로필 id를 넣는다(또는 `python -m app.users set-aside-profile --username <id> --profile <PROFILE>`). 관리자 자신의 계정에도 지금 쓰던 프로필 id를 넣어야 한다.
   - 프로필이 없는 계정은 체험단 고르기·신청을 만들 수 없고, 이미 대기 중인 작업은 실행하지 않고 닫힌다.
5. **연결기 다시 시작**: 새 연결기가 작업마다 주인의 프로필로 `--profile`을 붙인다. `.env`의 `TRIAL_AGENT_ASIDE_PROFILE`과 `--aside-profile` 인자는 없앴다(남아 있으면 무시, 인자는 오류). 작업 스케줄러로 돌고 있으면 로그오프·로그인하거나 작업을 끝냈다가 다시 실행한다.
6. 각 계정에서 체험단 [설정](배송 요청사항·필수 동의 대행·옵션 고르는 기준)과 문체 샘플·참고 블로그·인스타 브랜드 설정을 확인한다(계정별이라 두 번째 계정은 비어 있다).

되돌리기(`alembic downgrade 0020`)는 두 계정이 같은 체험단·같은 참고 글을 갖고 있거나 둘 다 진행 중 작업이 있으면 예전 유일 제약을 만들지 못해 실패한다. 계정 정보와 주인 정보는 지워진다.

# 인계 기록 5 (2026-11-16 저녁, 회사 PC → 집 PC)

## 1. 오늘 회사 PC에서 끝낸 것 (`trials` 브랜치, 아직 main에 안 합침)
- 계정 기능(위 "계정 기능 적용 순서")과 체험단 선정 이후 기능(`docs/tasks/trials-after.md`): Alembic **0022**까지.
  - 발표일 저장·D-day, 신청함 기본 정렬 **발표 임박순** + 보기 **전체 / 발표 남 / 발표 전**, 10개씩 쪽 넘기기.
  - [결과 확인](하루 한 번 자동): Aside가 `https://www.musinsa.com/preuser/history`(체험단 활동, 탭 전체/신청/당첨/종료) 목록만 읽어 당첨/미당첨 반영, 빈 발표일 채움. 신청 상세(배송지·전화가 보임)는 열지 않는다. **실제 Aside로는 아직 안 돌려 봄.**
  - 선정 이후: [받았어요] → 후기 마감 D-10, [블로그 글 쓰기](`/new?trial=<id>`), 글 올림 완료 시 체험단 "글 씀".
  - 체험단과 연결된 글은 초안 끝에 "이 글은 무신사 체험단으로 제품을 무상으로 제공받아 … 후기입니다." 문구를 한 번 붙인다(`worker.py`의 `_with_trial_notice`).
- 신청 지시문: 전체 동의 아래가 전부 허용된 [필수]면 "전체 동의" 한 번, [선택]이 섞이면 하나씩.
- 비밀번호 길이 제한 없음(빈 값만 거절).
- 연결기 실행기(`run_trial_agent.ps1`)·자동 실행 등록 스크립트: Windows PowerShell 5.1에서 백틱 줄 잇기가 깨져 연결기를 못 띄우던 문제 수정.

## 2. 회사 PC 상태
- 실행 중인 앱에 0022까지 적용함. 적용 전 DB 백업: `D:\dev\blog-auto-backup\blog-20261116-164313.dump`(pg_dump -Fc).
- **첫 관리자 계정은 아직 안 만듦**(사용자가 직접 비밀번호를 정함). 그래서 앱은 "첫 관리자를 만들어 주세요" 잠금 상태.
- 연결기는 실행기로 숨김 실행 중(작업 스케줄러 등록은 안 함).
- worktree `D:\dev\blog-auto-accounts`(브랜치 `accounts`, 지금 `trials`와 같은 커밋)는 작업이 끝나 지워도 된다(`git worktree remove ../blog-auto-accounts`).

## 3. 집 PC에서 이어서 하는 순서
1. `git fetch && git checkout trials && git pull`.
2. `docker compose up -d --build` → 백엔드 시작 때 0021·0022가 자동 적용된다. 집 PC DB는 회사 PC와 따로라 데이터는 집 PC 것 그대로다. 먼저 백업을 권장:
   `docker compose exec -T postgres pg_dump -U <POSTGRES_USER> -d <POSTGRES_DB> -Fc > blog-before-0021.dump`
3. 프런트가 옛 화면이면 `.next` 지우고 재시작(인계 기록 4의 4절). 새 페이지(`/account`, `/admin/users`)가 있으니 frontend 재시작은 필수.
4. 위 "계정 기능 적용 순서" 2~6: 관리자 만들기 → (집 PC의) Aside 프로필 id를 관리자 계정에 연결(`aside host profiles`로 확인, 회사 PC 프로필 id와 다르다) → 연결기 다시 시작.
5. 자동 실행을 원하면 `powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1`.

## 4. 남은 일
- 실제 Aside로 [결과 확인] 한 번 돌려 보고 `CHECK_SCREEN_GUIDE`(scripts/trial_agent.py) 다듬기. 당첨 표시 문구는 첫 당첨 때 확인.
- 두 번째 사람 계정과 그 사람 Aside 프로필 만들기.
- 휴대폰 폭에서 새 화면(결과 확인 상자, 후기 마감 상자, 새 글 화면 체험단 띠) 확인.
- `trials`를 main에 합치기(사용자 확인 필요), 루트 `AGENTS.md` 정리.

---

# 인계 기록 6 (2026-11-16 밤, 집 PC → 회사 PC)

인계 기록 5의 순서대로 집 PC에 계정·체험단을 적용하고, 아내 계정(seul)으로 실제 체험단 신청을 처음 성공시켰다. 모든 작업은 main에 있다(브랜치 없음).

## 1. 집 PC 적용 상태
- DB 0023까지(0021·0022는 PC를 켤 때 백엔드가 새 코드로 자동 적용, 0023은 아래 제외 조건). 백업: `D:\dev\blog-auto-backup\blog-home-20261116-0022.dump`, `...-before-move-to-seul.dump`.
- 계정: `admin`(사용자 본인, 관리자), `seul`(아내). **집 PC의 기존 데이터(글 2·카드뉴스 1·문체 1·참고 블로그 4·인스타 브랜드)는 사용자 요청으로 전부 seul로 옮김.**
- Aside: 집 PC 프로필 `af491107-c9ea-4301-9067-f7e1ecbd4df5`(이름은 "안재영 (직장)"이지만 **무신사는 아내 계정으로 로그인**) → seul 계정에 연결. admin에는 프로필 없음(본인 신청은 회사 PC에서).
- Python 3.12(winget, 사용자 범위) 설치, 연결기 작업 스케줄러 등록(`-Python %LOCALAPPDATA%\Programs\Python\Python312\python.exe`).
- `.env`에 `TRIAL_AGENT_TOKEN` 등 추가.

## 2. 겪은 문제와 해결
- **고르기에서 옵션이 비어 있음**: 무신사 상세는 신청 버튼을 눌러야 옵션 목록이 나와 고르기 단계(누르지 않음)에서 못 봄. 신청 단계에는 취향 문구가 아니라 [설정]의 "옵션 고르는 기준"만 넘어가는데 seul은 비어 있었다 → seul 기준을 채우고(사이즈 M/95, 신발 240, 모자·화장품 FREE, 무난한 색), 지시문은 옵션이 안 보이면 기준의 희망 옵션을 적게 함.
- **후보가 적음**: Aside가 235개쯤 훑고 16개만 고름(지시문이 "맞지 않으면 채우지 마라"로 엄격). → 범주마다 최소 3개, 범주에 맞으면 기본으로 고르고 분명히 어긋나는 것만 빼게(애매하면 고르고 reason에), 시간이 부족하면 상세 열기 건너뛰기. 결과에 "전체 N개 중 M개" 표시(`scanned`).
- **필수 동의 대행 켰는데 blocked**: 스위치만 켜고 [설정 저장]을 안 누름(PUT 요청 없음). 저장 안 됨 표시는 아직 없음(개선 후보).
- **Aside `402 Insufficient credits`**: 집 PC Aside가 Claude 구독에 연결되지 않아 Aside 무료 크레딧을 쓰다 22개 신청 후 멈춤. Settings › Models에서 Claude(Subscription) 연결 후 정상. (`aside account list`의 `provider: google`은 Aside 로그인 방식이지 AI 제공자가 아니다.)
- 무신사 체험단 패널티 정책: **1.5만 원 초과 상품 당첨 시 22% 제세공과금**. 동의 대행을 켜면 이 동의도 체크된다. 사용자에게 알림.

## 3. 오늘 추가한 기능 (main 커밋)
- 체험단 **제외 조건**(`trial_settings.exclude_criteria`, 0023): AI 고르기 지시에 넣고, 쉼표 낱말은 앱이 상품명·브랜드로 한 번 더 거름. 계약 `docs/tasks/trials-exclude.md`.
- 최근 취향 문구 **✕ 지우기**(`DELETE /api/trials/picks/recent-prompts`).
- 고르기 지시문 다듬기(위 2절), `scanned` 표시.
- **멈춘 신청 작업 이어서 하기**(`POST /api/trials/executions/{id}/resume`, 작업 출력에 `remaining`·`retryable`, 화면의 [남은 N개 이어서 신청]). 계약 `docs/tasks/trials-resume.md`. 실제 앱 화면으로는 아직 안 눌러 봄.
- 테스트 명령에 `-v "D:/dev/blog-auto/scripts:/scripts"` 추가(`.claude/agent-rules.md`, 연결기 테스트가 필요).

## 4. 오늘 밤 신청 진행 (seul)
- 1차 94개 작업: 22개 신청 성공 후 크레딧 부족으로 중단. #98(페르메논 머슬핏 크롭 피그먼트 긴팔 블랙)은 결과 불명확(applying/unknown).
- 2차 71개 작업을 사용자가 돌려 두고 잠. 메인 세션이 감시 스크립트(일회성, 저장소 밖 scratchpad)로 작업이 멈추면 남은 상품을 새 작업으로 이어 가고(최대 3번, 크레딧·한도 오류면 중단), 마지막에 #98을 다시 신청하도록 함. 결과는 아래 5절.

## 5. 밤사이 결과
- 2차 작업 `7041f749…`(71개): 22:21경 시작 → 23:34경 끝까지 멈추지 않고 `completed`. 신청 70개, 이미 신청됨 1개. 이어서 하기(resume)는 쓸 일이 없었다.
- #98(페르메논 머슬핏 크롭 피그먼트 긴팔 블랙): 23:36 마지막 작업 `19236f12…`로 다시 신청 → `applied`.
- seul 계정 체험단 합계: `applied` 94개, `new` 54개(고르기 후보 중 아직 신청하지 않은 것). 실패·확인 필요 0개.
- Aside Claude 구독으로 약 75개를 1시간 15분 동안 돌렸고 한도 오류는 없었다.

## 6. 회사 PC에서 할 일
1. `git pull` → 프런트 `.next` 지우고 재시작, 백엔드·워커 재시작(0023 자동 적용). 연결기는 다시 시작(지시문 변경).
2. 회사 PC admin 계정 [설정]에 제외 조건을 필요하면 적는다.
3. 남은 개선 후보: 설정 스위치를 바꾸고 저장하지 않으면 "저장 안 됨" 표시, 이어서 하기 화면 실제 확인, 휴대폰 폭 확인, 당첨 결과 확인(Aside로 응모 내역 읽기) 실제 실행.

# 인계 기록 7 (2026-11-17 아침, 회사 PC)
- 집 PC 커밋(인계 기록 6)을 받아 회사 PC 앱에 반영: DB 0023(백업 `D:\dev\blog-auto-backup\blog-20261117-081748-before-0023.dump`), 백엔드·워커·프런트 재시작, 연결기 재시작. pytest 582 passed.
- 회사 PC 계정: `admin`(사용자 본인, 관리자) 생성 → Aside 프로필 `0b52d5ae-4d78-438c-9cfe-6d476a101752`(본인 무신사) 연결. 기존 회사 PC 데이터는 admin으로 옮겨짐.
- **결과 확인 첫 실제 실행**: 처음 두 번은 Aside 브라우저의 무신사 로그인이 풀려 있어 로그인 화면에서 멈춤(정상 동작, 입력·우회 없음). 사용자가 다시 로그인한 뒤 성공: 응모 내역 85줄 확인, 발표 전 83, 확인 못 함 1, 못 맞춘 줄 1.
  - 무신사 로그인은 **자동 로그인(로그인 상태 유지)을 체크**해야 오래 유지된다. 하루 한 번 자동 확인은 PC 켜짐 + 연결기 + Aside 무신사 로그인 세 가지가 다 있어야 돈다.
- 회사 PC도 연결기 **작업 스케줄러 자동 실행 등록**(`scripts\install_trial_agent_task.ps1`, backend\.venv의 Python 사용). 집 PC는 인계 기록 6에서 이미 등록(`-Python %LOCALAPPDATA%\Programs\Python\Python312\python.exe`). 두 PC 모두 Windows 로그인 때 연결기가 켜진다. Aside 앱은 두 PC 모두 로그인 때 스스로 켜진다(회사 PC 재부팅 후 확인).
- 남은 후보: 로그인 풀림을 앱에서 크게 알리기(제안만, 사용자 답 전).

# 인계 기록 8 (2026-11-17 오후, 회사 PC)

## 1. 오늘 바뀐 것 (main에 들어감)
- **에이전트 구성**: 메인(조정+공통) 아래 Orca 고정 기능 담당 4개 — 블로그·카드뉴스·체험단·후기(`.claude/agents/`, 규칙 `.claude/agent-rules.md`, 화면 공통 규칙 `docs/ui-guide.md`). 작업 폴더 `C:\Users\jy.ahn\orca\workspaces\blog-auto\<blog|cards|trials|reviews>`, 브랜치 `oldcozy/<이름>`. Orca 담당은 이 회사 PC에만 있다(집 PC에서는 새로 띄워야 함).
- **디자인**: 모노 셀렉트(흰 바탕·검은 굵은 글자·노토 산스 KR, 주 버튼 파랑, 알약 버튼). 되돌리기 태그 `design-before-mono`. 앱 이름 **써봄**(글꼴 함렛), 홈 인사도 함렛. 계정 메뉴에 **화면: 자동/밝게/어둡게**. 공용 부품 `SettingsLink`·`NewLink`·`ScopeSwitch`. frontend-design 플러그인을 회사 PC에 설치(집 PC는 이미 있음).
- **홈 한눈에 보기**(`/`): 무작위 인사, 오늘 할 일(세 기능 합침), 체험단·블로그·카드뉴스 요약(`/api/home/<기능>`, 공용 스키마 `HomeSummary`). 블로그 목록은 `/blog`.
- **블로그·카드뉴스**: 목록 범위 '전체/내 것'(전체 기본), 블로그 설정(`/style`)·카드뉴스 설정(`/collections/settings`) 분리, 상단의 새 글 버튼은 각 목록 머리로. 카드뉴스 한 묶음 디자인 통일. **대표 이미지 15종**(새 6·기본 띠 4·예전 5) + 기기 사진 섞어 만들기.
- **체험단**: 탭 'AI Pick / 신청완료 / 선정결과', 신청완료 보기 '발표 완료 / 발표 대기', 선정결과 보기 '선정/미선정', 체험단 설정 화면(`/trials/settings`), 신청은 하단 확인 창, 진행·이어서 신청은 맨 위 상태 줄, 모든 탭 쪽 넘기기, 카드 결과 배지는 상품명 오른쪽·긴 상품명 한 줄(…). 최대 후보 기본 150. 동의는 '전체 동의' 한 번이 기본. Aside 지시문에 셸·localhost 금지(NO_SANDBOX). 결과 확인은 발표 지난 것만 읽는 증분(필요 시 '전체 다시 맞추기'), 앱 밖 응모 내역 가져오기로 무신사/앱 개수 일치. **매일 체험단 소식**(하루 한 번 자동 고르기, 새로 올라온 수·AI가 고른 수, DB 0024).
- **계정(회사 PC)**: `admin` 생성, Aside 프로필 `0b52d5ae-…`(본인 무신사) 연결. 연결기는 작업 스케줄러로 자동 실행.
- **DB**: 회사 PC는 **0026**까지(0024 매일 소식, 0025 상품 후기, 0026 쿠팡 '리뷰 쓸 상품' 가져오기). 백업 `D:\dev\blog-auto-backup\blog-20261117-081748-before-0023.dump`.

## 2. 진행 중 (담당 브랜치에만 있음, main에 아직 없음)
- **상품 후기(쿠팡 먼저)**: 계약 `docs/tasks/product-reviews.md`(쿠팡 리뷰 화면 구조 포함), DB 0025는 main에 있음. 후기 담당이 `/api/reviews`·첨삭·화면(블로그 담당이 시작한 것을 stash `716706a3`에서 이어받음), 체험단 담당이 연결기 '후기 등록' 작업(`review_agent.py`, Aside가 사진 첨부·등록). 흐름: 초안+사진 → 첨삭 → [이대로 등록] → Aside 등록. 첫 시험은 쿠팡 1건을 지켜보며.
- **대표 이미지 꾸밈 위치 끌기**(블로그 담당).
- **쿠팡 '리뷰 쓸 상품' 가져오기**(사용자 요청): [쿠팡에서 가져오기] → Aside가 리뷰관리 목록을 읽기만 → 새 상품만 '작성할 상품'(todo). 등록은 그 상품의 review_url로 바로. 체험단 담당(서버·연결기)·후기 담당(화면). 계약 `docs/tasks/product-reviews.md` 끝 절.

## 3. 집 PC에서 이어 하는 순서
1. `git checkout main && git pull`. 백업 후 `docker compose up -d --build`(0024·0025 자동). 프런트 `.next` 지우고 재시작(새 페이지 폴더 많음).
2. 연결기 다시 시작(지시문이 많이 바뀜). 집 PC 연결기는 seul 계정용 프로필.
3. Orca 담당이 필요하면 집 PC에서 새로 띄운다(규칙·정의는 저장소에 있음). 회사 PC 담당 브랜치의 진행 중 작업은 회사 PC에서 마무리해 main에 넣은 뒤 가져간다.
4. Aside가 'sandboxed agent commands access localhost' 관리자 권한을 물으면 **거절**(필요 없음).

## 4. 확인 못 한 것
- 휴대폰 폭 실제 화면(체험단 카드 배지·상품명 펼침, 하단 확인 창, 홈 카드), 밝은 모드 일부 화면.
- 실제 음식 사진으로 대표 이미지 15종, HEIC 미리보기.
- 쿠팡 리뷰관리 목록 탭 이름, 별점 누를 때 문구, Aside의 사진 첨부 가능 여부(첫 등록 시험에서).
- '이번 주 올림'은 올린 날짜 칸이 없어 수정일 기준(정확히 하려면 published_at 칸 추가).

## 5. 추가 (2026-11-17 저녁, 회사 PC)
- **상품 후기(쿠팡) main에 들어감**: 상단 메뉴 '후기'(`/reviews`). 후기 담당(화면·첨삭 `reviews.py`, `ai/reviews.py`, 워커 첨삭)과 체험단 담당(연결기 `review_agent.py`: 후기 등록·'리뷰 쓸 상품' 가져오기)을 합쳤다. 흐름: [쿠팡에서 가져오기](Aside가 리뷰관리 목록을 읽기만) → '작성할 상품' → 초안·사진 → 첨삭 → [이대로 등록] → Aside가 review_url로 바로 가서 별점·본문·한줄 요약·사진 첨부 후 등록. **실제 쿠팡으로는 아직 한 번도 안 돌려 봄**(첫 시험은 1건을 지켜보며, 사진 첨부 가능 여부 확인).
- 고친 것: 로그인 잠금이 `/api/reviews/agent/*`를 막아 연결기가 401로 멈춤 → `main.AGENT_PATHS`에 더함(새 연결기 경로를 만들면 여기도). 라우터 순서: review_agent·sync 라우터를 `/api/reviews/{id}`보다 먼저 include.
- **대표 이미지**: 꾸밈 위치 끌기(스타일별 자유/위아래/모서리/자리 버튼), 사진 고르기는 누른 순서대로·[+] 칸 같은 줄, 만든 뒤 [공유] 아래 세 버튼 [이미지 새로 만들기]·[꾸밈 스타일 새로 만들기]·[같은 꾸밈 스타일로 새로 만들기], 스타일 직접 고르기는 접힘.
- 집 PC: `git pull` 후 재빌드·재시작이면 0025·0026 자동. 연결기도 재시작(후기 작업 추가). 집 PC 연결기는 seul 프로필이라 쿠팡 후기는 그 Aside 프로필의 쿠팡 로그인이 필요.

- **추가 2 (16시, main d19bc15)**: 대표 이미지 무작위 값을 사진용(`photo_seed`)과 꾸밈용(`decor_seed`)으로 나눔 → [이미지 새로 만들기]는 사진 배치·자르기만, [꾸밈 스타일 새로 만들기]는 스타일만, [같은 꾸밈 스타일로 새로 만들기]는 꾸밈 색·변형만(`docs/tasks/cover-styles.md`). 쿠팡 가져오기는 '리뷰 작성' 탭 [리뷰 작성] 버튼의 `data-reference`(completedOrderVendorItemId)를 key로 읽음(버튼에 링크가 없음, 첫 실제 가져오기에서 3개 모두 빠졌던 원인). 등록 때 review_url이 비면 그 버튼으로 들어감. 다시 가져올 때 목록에서 사라진 '작성할 상품'은 '기간 지남'(failed + 고정 문구, 초안 있는 건 그대로), 작성 기한은 `answers.deadline`(D-day 표시). 후기 화면에 '기간 지남' 탭, 가져오기 결과 문구 중복 수정.
- 다음: 사용자가 [쿠팡에서 가져오기]를 다시 눌러 3개(휴대폰 케이스·다꾸 스티커·깔창)가 들어오는지 확인 → 쿠팡 1건 첫 등록 시험(사진 첨부 확인).
- **추가 3 (16시 반, 회사 PC)**: 후기 첨삭을 최소 700자(1200 안팎)·블로그 후기 말투(해요체, 산 계기→받았을 때→써 보며→좋은 점→아쉬운 점→추천)로. 사실은 풀어 쓰고 연결만, 말 안 한 성능·수치는 금지. 700자 미만이면 워커가 한 번 보강. 말투 참고는 **다른 구매자 리뷰**(사용자 정정: 내 리뷰가 아님) → 블로그 문체 샘플 → 기본. **DB 0027**: `product_reviews.peer_reviews`(JSON)·`peer_reviews_at`. [쿠팡에서 가져오기]가 목록을 읽은 뒤 상품 5개까지 상품평 베스트 리뷰 5개를 읽기만 함(실패해도 목록 결과는 유지), 후기 상세 [다른 구매자 리뷰 다시 읽기]. 짧은 초안이면 자주 나오는 항목으로 질문 칩.
- **담당 변경**(사용자 지적 "체험단 담당이 왜 일을 하는거야?"): 후기의 Aside 작업(쿠팡 등록·가져오기·다른 구매자 리뷰)과 `review_agent.py`는 **후기 담당**. 연결기의 후기 절은 `scripts/review_jobs.py`로 분리(`trial_agent.py`가 불러 씀). 규칙 `.claude/agent-rules.md`.
- 확인 못 한 것: 쿠팡 상품평 영역 생김새(첫 실행 note로 다듬기), 실제 Codex 700자 결과.
- 집 PC: `git pull` 후 재시작이면 0027 자동. 연결기 재시작 필수(`review_jobs.py` 새 파일).
- **16시 50분 가져오기 확인(마지막)**: 결과 '새 상품 0개 · 이미 있음 3개'로 정상(작성할 상품 3개: 휴대폰 케이스·다꾸 스티커·깔창 #1~3, 기한 문구 없음). 그러나 **다른 구매자 리뷰는 0개** — 세 후기 모두 `product_url`·`review_url`이 비어 peer 대상에서 빠졌다. Aside 메모: [리뷰 작성하기] 버튼 `data-reference`에 `productId`·`deliveryDate`·`vendorItemId`도 들어 있음.
  - **다음 할 일(후기 담당)**: 가져오기 때 data-reference의 productId·vendorItemId·deliveryDate까지 받아 `review_url`(`https://my.coupang.com/productreview/register?completedOrderVendorItemId=…&productId=…&deliveryDate=…&vendorItemId=…`)과 `product_url`(`https://www.coupang.com/vp/products/<productId>?vendorItemId=…`)을 채우고, 이미 있는 후기도 빈 주소면 다시 가져올 때 채운다. 그 뒤 [쿠팡에서 가져오기] → 다른 구매자 리뷰 읽힘 확인(상품평 영역 생김새는 첫 실행 note로 지시문 다듬기) → 깔창 #3 다시 첨삭해 700자·말투 비교(지금 #3은 예전 규칙의 68자 첨삭 결과).
  - **첨삭 순서(사용자 결정 17시)**: 후기를 쓸 때 **상품 정보를 먼저 읽고 → 사용자가 입력한 내용(초안·별점·빠른 체크·사용 기간·추천 대상·사진 수)을 읽고 → 쓴다.** DB 0028 `product_reviews.product_info`(Text, main에 들어감). 후기 담당 할 일: (1) 다른 구매자 리뷰를 읽을 때 같은 상품 페이지에서 상품 정보(상품명·주요 특징·소재·크기·구성·사용법, 판매자 설명 요약 1500자 안팎)도 읽어 product_info에 저장(`peer_reviews_at`은 "상품 페이지를 읽은 때"), (2) 첨삭 지시문을 [상품 정보] → [사용자 입력] → [다른 구매자 리뷰(말투 참고)] 순으로 넣고, 상품 정보는 상품을 바르게 부르고 사용자 경험과 이어 주는 데만 쓴다(사용자가 겪지 않은 효과를 경험처럼 쓰지 않음, 예: "설명에 아치 높이 ~라고 되어 있는데 평발인 제게 맞았어요"처럼 사용자 입력과 연결될 때만), (3) 후기 상세에 읽어 온 상품 정보 접힘 보기, (4) 테스트·문서.
  - 집 PC에는 Orca 담당이 없으니 새로 띄운다(정의 `.claude/agents/`, 규칙 `.claude/agent-rules.md`). 회사 PC 담당 브랜치는 모두 main과 같음(남은 작업 없음).

# 인계 기록 9 (2026-11-17 밤, 집 PC → 회사 PC)

## 1. 한 일
- **회사 PC 작업 받기**: `git pull`(인계 기록 8까지, 0028) → 백업(`D:\dev\blog-auto-backup\blog-home-20261117-before-pull.dump`) → 재빌드·`.next` 지우기·재시작·연결기 재시작. 모두 정상.
- **집 PC에도 Orca 기능 담당 4개**: Orca 이름 블로그·카드뉴스·후기·체험단(작업 폴더 `C:\Users\young\orca\workspaces\blog-auto\<blog|cards|reviews|trials>`, 브랜치 `oldcozy/<이름>`, `--setup skip`). 일은 메인이 `orca terminal send`로 주고 `orca terminal wait --for tui-idle`로 끝을 기다렸다.
  - 집 PC는 작업 폴더에 `.env`가 없어 테스트를 `docker compose run` 대신 `docker run ... blog-auto-backend`로 돌린다(전체 약 10분). 메인 폴더에 `frontend\node_modules`가 없어 타입 검사는 `blog-auto-frontend` 이미지 안에서.
- **Aside 작업 동시 실행(줄 나누기)** — 사용자 요청("Aside는 다중 세션인데 왜 하나씩?"), 계약 `docs/tasks/aside-lanes.md`.
  - 체험단 줄(신청·고르기·결과 확인)과 후기 줄(후기 등록·쿠팡 가져오기)이 **동시에** 돈다. 같은 줄 안에서는 하나씩.
  - 서버 claim 조건에서 다른 줄 조건을 뺐다(`trials/executions.py`·`picks.py`·`checks.py`, `review_agent.py`).
  - 연결기 `serve --lane all|trials|reviews`(기본 all = 스레드 두 개). 잠금은 줄마다 `<state-dir>/lane-<줄>.db`(옛 `bridge-lock.db`는 안 씀). 로그 줄마다 `lane`. 한 줄의 예상 못 한 오류는 그 줄만 30초 쉬고 다시(401/403은 프로세스 종료). 작업 스케줄러·`run_trial_agent.ps1`은 그대로.
  - 실제 확인: 체험단 신청이 도는 동안 쿠팡 가져오기가 3분 만에 끝남(새 상품 33개).
- **쿠팡 리뷰 가져오기 하루 한 번 자동** — 사용자 요청, 계약 `docs/tasks/review-daily-sync.md`, **DB 0029**(`review_syncs.trigger`, `review_settings.auto_sync`, `product_reviews.missing_since`).
  - 예약은 **서버**가 한다(서버 노트북 이전 대비, PC 예약 작업 없음): 가져오기 claim 때 `ensure_daily_sync` — 한국 시간 **오전 9시 이후**, 그날 가져오기(수동 포함)가 없고, 자동 가져오기 켜짐, 쿠팡 가져오기를 한 번이라도 한 계정만.
  - 목록에서 사라진 등록 전 후기(todo·draft·polishing·polished)는 `missing_since`만 채워 '기간 지남' 탭으로(상태는 그대로, **예전엔 failed로 바꿨던 동작을 바꿈**, 초안 있는 것도 대상). Aside가 `complete: true`(목록 끝까지 읽음)라고 할 때만 판정. 다시 보이면 비움.
  - 기한은 목록 화면 안에서 보이는 것만 읽음(상세 안 열고 [리뷰 작성] 안 누름).
  - 후기 설정에 자동 가져오기 켜기/끄기, 가져오기 칸에 '마지막(자동) · 다음 자동'.
- 자동 체험단 동작 확인(사용자 질문): 결과 확인 하루 한 번(24시간 간격), 자동 고르기 오전 9시 이후 하루 한 번(설정 문구 없으면 최근 취향 문구). **자동으로는 고르기까지만, 신청은 사람이 확인 후**(사용자 결정 유지).

## 2. seul 신청 결과 (집 PC)
- 작업 `f3c6f149…`(93개, 21:24 시작 → 23:13 `completed`): **93개 모두 신청**, 실패·확인 필요 0개. 도중에 쿠팡 가져오기가 동시에 돌았다.
- seul 체험단 합계: `applied` 187개, `new` 26개(아직 신청 안 한 후보).
- 신청이 끝난 뒤 따로 띄웠던 후기 전용 실행기(`--lane reviews`)를 끄고 작업 스케줄러 연결기를 새 코드(기본 `all`, 두 줄)로 다시 시작해 확인함.
- seul 결과 확인(당첨/미당첨)은 집 PC에서 아직 한 번도 안 돌았다(신청이 Aside를 쓰고 있었음). 다음에 집 PC 연결기가 켜지면 하루 한 번 자동으로 돈다.

## 3. 회사 PC에서 할 일
1. `git pull` → 백엔드·워커 재시작(0029 자동), 프런트는 기존 파일만 바뀜(그대로 반영, 이상하면 `.next` 지우고 재시작).
2. **연결기 재시작 필수**(줄 나누기·새 가져오기 지시문). 새 코드는 기본 `all`이라 한 프로세스가 두 줄을 같이 돈다. 회사 PC 연결기 프로필(본인 계정)로 쿠팡 가져오기를 쓰려면 그 Aside 프로필에 쿠팡 로그인.
3. 내일 오전 9시 이후 첫 **자동 가져오기**가 도는지 확인: `review_syncs`에 `trigger='daily'` 행, 결과 메시지에 `complete`로 '목록에서 사라짐 N개' 판정이 됐는지, 기한(`answers.deadline`)이 채워졌는지. complete가 안 오면 사라짐 판정은 하지 않는다(안전).
4. 회사 PC Orca 담당 브랜치는 `git merge main`으로 최신을 받은 뒤 일한다(집 PC 담당 브랜치 `oldcozy/reviews`·`oldcozy/trials`는 main에 합쳐짐).

## 4. 확인 못 한 것
- 후기 화면(기간 지남 탭, 자동 가져오기 설정) 브라우저 확인.
- 전체 테스트에서 `test_accounts.py::test_collections_only_take_own_posts_and_others_read_only`(카드뉴스)가 한 번 실패, 따로 돌리면 통과(원인 미확인, 순서·시간 문제로 보임).
- 서버 노트북 이전 시: 연결기는 Aside가 있는 Windows PC에서 서버 주소(`--api-base` 또는 `.env`)로 붙는다. 자동 작업 예약은 서버 쪽이라 그대로.

# 인계 기록 10 (2026-11-18 오전, 회사 PC)

## 1. 한 일
- 집 PC 작업(인계 기록 9, DB 0029) 받아 재시작, 회사 PC 담당 4곳 작업 폴더를 main으로 맞춤. 밤사이 Orca가 업데이트로 다시 시작돼 담당 창이 닫혀 있었다. 4곳 모두 다시 띄움(작업 폴더는 그대로).
- 후기: 쿠팡 가져오기 때 `data-reference`로 상품 주소·리뷰 작성 주소 채우기, 상품 페이지에서 상품 정보(`product_info`) 읽기, 첨삭 순서 '상품 정보 → 사용자 입력 → 다른 구매자 리뷰'. **실제 쿠팡으로는 아직 안 돌려 봄**(사용자가 [쿠팡에서 가져오기]를 누른 뒤 확인).
- 날짜 의존 버그: 체험단 매일 고르기·결과 확인, 후기 하루 한 번 가져오기의 기록 시각을 판단과 같은 시계로(테스트가 실제 오늘 날짜와 겹치면 실패하던 것).
- **점검 목록 체계**(사용자 요청: 메인이 이끌며 개선점·자잘한 버그·불필요한 코드를 계속 찾아 목록으로): 담당별 점검 `docs/audit/{blog,cards,trials,reviews,common}.md`, 종합 목록 **`docs/BACKLOG.md`**(지금/다음/나중). 담당 보고에 `발견:` 줄을 넣는 규칙(`.claude/agent-rules.md` 보고 형식 4).
- **서버 노트북 계획**(램 8GB·SSD 256GB·내장 그래픽, 가비아 도메인): `docs/INFRA.md` 0절 — Aside 때문에 Windows 11 + WSL2, 램 예산·증설 확인, 가비아 → 네임서버 Cloudflare, 텔레그램 알림, 원격 데스크톱으로 다시 로그인, 진행 순서. 14절 — 로그인 유지 종합(자동 로그인은 하지 않음, 계정·서비스별 로그인 상태 + 하루 한 번 확인 + 풀리면 멈춤·알림 + 사람이 다시 로그인).

## 2. 다음
- 사용자 확인 뒤 BACKLOG '지금' 칸을 담당들에게 넘긴다(메인 몫 M1·M2·M3·M7·문서).
- 서버 사기 전에 '서버 이전 준비 묶음'(S)과 '로그인 상태 묶음'(L)·공통 알림(N).
- 9시 이후 첫 자동 고르기·쿠팡 자동 가져오기 결과 확인.
- 루트의 추적 안 된 `AGENTS.md`·`.codex/`는 예전 CLAUDE.md 사본 등이다. 사용자에게 묻고 정리한다.

## 3. 추가 (2026-11-18 오전~점심, 회사 PC)
- **9시 자동 고르기 실패 원인**: 쿠팡 자동 가져오기와 같은 Aside 프로필에서 동시에 돌다 23분 제한을 넘겼고, 시간 초과 뒤에도 세션이 남아(T1) 연결기가 68분 붙잡혔다. 고침: Aside 출력은 파일로 받아 시간 초과 즉시 돌아오고, 이 작업의 세션이라고 확실할 때만 `aside session stop`. 쿠팡 가져오기는 10시로 옮김. 고르기는 **사용자 결정(느려도 끝까지)**: 화면을 넘겨 보며 읽기만(페이지 API 직접 읽기 금지), 150개 기준 60분 제한, 자동 고르기가 로그인 외 이유로 실패하면 그날 1시간 뒤 한 번 더.
- **쿠팡 9시 자동 가져오기 정상**: 상품 주소 3개 채움, 다른 구매자 리뷰·상품 정보 3개 상품 읽음(상세 설명은 대부분 이미지라 이미지 속 글자로 요약).
- **BACKLOG '지금' 11개 완료**: T1·T4·T8·T10·T11, R2(무신사 후기는 직접 등록)·R3(쿠팡 승인 때 별점 필수)·R13, B4(제목 장소 중복)·B5(큰 JPEG 메모리 391→112MB), C1·C2(예전 카드 판단을 서버로, **DB 0030**), 메인 M1·M2·M3(포트 127.0.0.1)·M7(워커 init)·문서. 순서 따라 실패하던 테스트 3개도 고침. 전체 테스트 936개 통과.
- 고르기 결과 '신규 N건 중 M건 골랐어요 · 전체 X건 중 Y건', 홈 '오늘 새로'는 오늘 처음 본 번호 수(첫 기록 날은 '처음 기록' 설명, `HomeStat.note`). 오늘 10:12 고르기가 첫 기록이라 179개(열려 있던 전체)가 기준이 됐고 내일부터 진짜 신규가 나온다.
- 알림은 **슬랙**(개인 워크스페이스, 공용 채널 + 계정별 DM, INFRA 0-4). 루트 `AGENTS.md`·`.codex/`는 `D:\dev\blog-auto-backup\untracked-20261118\`로 옮김.
- 집 PC: `git pull` 후 재시작이면 0030 자동. 포트가 `127.0.0.1`로 바뀌어도 `tailscale serve`(localhost:3000)는 그대로 된다. 집 PC `.env`에 `TRIAL_AGENT_PICK_TIMEOUT`이 있으면 그 값이 60분 기본값보다 우선한다(없애는 것을 권함). 연결기 재시작 필수.

## 4. 추가 (2026-11-18 오후, 회사 PC) — 알림·로그인 상태 묶음
- **알림은 Gmail**(슬랙은 회사 계정이라 접음): `backend/app/notify.py`(SMTP + 앱 비밀번호, 슬랙은 선택). 회사 PC `.env`에 `NOTIFY_EMAIL_USER`·`NOTIFY_EMAIL_APP_PASSWORD`·`NOTIFY_EMAIL_TO` 넣었고 시험 메일 도착 확인. **집 PC `.env`에도 같은 세 줄을 넣어야** 집에서 알림이 간다(값은 사용자가 직접). 시험: `docker compose exec backend python -m app.notify test`.
- **로그인 상태 묶음**(계약 `docs/tasks/login-state.md`, DB **0031** `service_logins`·`users.notify_email`):
  - 공통(메인): `app/logins.py`(상태 보고·바뀔 때 메일·하루 뒤 한 번 더·다시 확인됨), `GET /api/logins`, 계정 화면·사용자 관리 '알림 메일' 칸, 홈 빨간 안내, 워커가 10분마다 다시 알림 확인. 테스트는 conftest의 `reset_logins`가 상태를 비우고 메일을 막는다.
  - 체험단: 점검·고르기(`logged_in`)·결과 확인·신청 결과로 보고, 풀리면 자동 고르기·결과 확인 멈춤·신청 409, [다시 로그인했어요] → 2분 확인 → 미뤄진 자동 작업 이어 감, 자동 고르기 결과 메일.
  - 후기: 쿠팡 보고, 풀리면 자동 가져오기 멈춤·등록은 '로그인 기다림', [다시 로그인했어요] → 3분 확인, 새로 쓸 상품 메일.
  - 블로그: Codex 만료 즉시 메일, **블로그 화면 [Codex 다시 로그인]**(기기 코드, 관리자만, 15분), 한도 초과는 풀리는 시각까지 쉼.
  - 카드뉴스: 'AI 없이 직접 쓰기', Codex 풀림 안내.
- 무신사·쿠팡 다시 로그인은 사람이 직접: 서버 노트북에 **Chrome 원격 데스크톱**(회사 PC에는 깔지 않음). INFRA 0-5절.
- 확인 못 한 것: 실제 쿠팡·무신사 로그인 화면에서 Aside가 '로그인 필요'로 답하는지, 실제 Codex 기기 코드 로그인, 화면들 브라우저 확인. 마지막 전체 테스트(b63effe 기준): 1001 통과·1 건너뜀, tsc 통과. 17:01 앱·연결기 새 코드로 재시작, 그 뒤 회사 PC 종료(사용자 요청).
- 집 PC 순서: `git pull` → 재시작(0031 자동) → `.env`에 알림 세 줄 → **연결기 재시작 필수**(로그인 확인 작업 새로 생김) → 계정 화면에서 알림 메일 확인.

# 인계 기록 11 (2026-11-18 저녁, 집 PC — 서버 노트북 준비)

## 1. 한 일
- 회사 PC 작업(인계 기록 10, 0030·0031) 받아 적용: 백업 `D:\dev\blog-auto-backup\blog-home-20261118-before-pull.dump`, `docker compose up -d`(포트 127.0.0.1), 집 `.env`의 `TRIAL_AGENT_PICK_TIMEOUT=15m`은 주석 처리(60분 기본값), 부팅 직후 돌던 seul 자동 고르기(신규 23건 중 14건, 전체 310건)·쿠팡 자동 가져오기가 끝난 뒤 연결기 재시작.
- seul 쿠팡 자동 가져오기는 **쿠팡 로그인 풀림**으로 실패 → 사용자가 Aside seul 프로필에서 다시 로그인 후 [다시 로그인했어요] 필요.
- 집 PC Tailscale은 부팅 직후라 "starting"으로 보였을 뿐, 곧 연결됨(`ahn`·`iphone171`, serve `https://ahn.tail3c793c.ts.net` 정상 — 인계 기록 12에서 바로잡음). 집 PC `.env`에 알림 세 줄 없음(값을 안 가져옴).
- **서버 노트북 준비**(사용자: Windows 11 Home, 램 12GB, i7-8750H, GTX 1050, 와이파이, 포맷 안 함, 집 PC 데이터만 옮김, 도메인 아직 없음, 노트북에 Claude Code 설치해 이어 함):
  - `docker-compose.server.yml`(로그 회전, 메모리 한도, 프런트 healthcheck), `docker-compose.yml` 포트를 `BACKEND_PORT`·`FRONTEND_PORT`로 바꿀 수 있게(기본 8000/3000 그대로).
  - `scripts/server/export-data.sh`·`import-data.sh`(DB 덤프 + 사진 볼륨, SHA256 확인). 집 PC에서 별도 프로젝트로 내보내기 → 넣기 → 운영 빌드로 띄우기까지 시험 통과(0031, seul 체험단 247건, 사진 16MB, 메모리 약 190MB).
  - 노트북 설치 순서 `docs/SERVER_SETUP.md`(0절 노트북 정리: **게임만 지우고 문서·영상·사진은 절대 지우지 않음, 지우기 전 목록 확인**, 1~8절).
## 2. 다음
- 노트북의 Claude가 `docs/SERVER_SETUP.md`를 0절부터 따라 한다. 데이터 옮기기 직전에 집 PC 연결기를 멈춘다(4절).

# 인계 기록 12 (2026-11-18 밤, 집 PC)

## 1. 한 일
- **마감 지난 후보 신청 막기**(사용자 보고: seul 신청 시 "#259: 신청 전이고 마감 전인 무신사 체험단만…" 422). 원인: 카드에 '마감 지남' 표시만 있고 체크 칸·전체 선택·N개씩 선택은 마감을 안 봄(체크는 쪽을 넘어 유지) + 서버 start는 하나라도 섞이면 요청 전체 거절. 체험단 담당이 고침(`5cd3112`, main `b94790c`, 푸시함):
  - 화면: 마감 지난 후보는 체크 칸 꺼짐(이유 표시), 선택 대상·개수에서 빠짐, 30초마다 다시 봐서 켜 둔 사이 지난 것도 체크 풀림, [신청 시작] 직전에 다시 확인. 마감 시각이 지나면 같은 날이어도 '마감 지남'.
  - 서버: start는 마감만 지난 상품은 빼고 작업 생성(message "마감이 지난 N개는 빼고 신청해요"), 전부 마감이면 422, 다른 이유는 여전히 422. 같은 요청 번호 재전송은 `same_start`. resume 안내 문구를 마감/기타로 나눔.
  - 백엔드 테스트 1006 통과, tsc 통과. 브라우저 확인은 아직.
- **seul 무신사/앱 개수 차이**(사용자 보고: 무신사 활동 내역 217개). 20:22 자동 결과 확인(incremental)이 전체 217/203, 신청 175/161로 다름 — incremental은 당첨·종료 탭만 읽어 앱 밖 신청(발표 전 14개)을 못 가져옴. 사용자가 [전체 다시 맞추기](full) 눌러 23:23 끝남: 신청 175/175로 맞음, 앱에 없던 40개 가져옴.
- seul 후보: 사용자가 기존 후보 44개(마감 지난 8개 포함)를 지우고 23:03 직접 고르기 → 전체 309건 중 33건.
- **오늘 밤 seul 신청(사용자 1회 요청, 자동 신청 정책은 그대로 '고르기까지만')**: 고르기·전체 맞추기가 끝난 뒤 메인이 후보 33개 전부를 신청 작업으로 만듦(작업 `eabece49…`, 23:23 시작, 대기 1~5초). 결과는 아래 2절.
- 서버 노트북: 사양 확인(A절) 시작 후 윈도우 업데이트 중이라 멈춤. 내일 사용자가 이어서 진행 상황을 알려 줌. 데이터는 USB 대신 **Taildrop**(노트북이 같은 tailnet에 로그인하면 집 PC에서 `tailscale file cp`로 zip 전송, git·클라우드·메신저 금지).
- 집 PC는 재부팅으로 Orca 담당 터미널이 닫혀 있었다(작업 폴더는 그대로). 이번엔 메인 세션에서 체험단 담당을 하위 에이전트로 띄워 같은 작업 폴더에서 일하게 함.

## 2. seul 신청 결과
- 작업 `eabece49…`(33개, 11/18 23:23 시작 → 11/19 00:00 `completed`, 약 37분): **33개 모두 신청**, 실패·확인 필요 0개.
- seul 합계: `applied` 208개, `not_selected` 68개(이 중 26개는 3절의 중복), 후보 0개. 무신사 기준으로는 신청 175 + 33 = 208이 맞아야 한다(다음 결과 확인에서 대조).

## 3. 발견 (BACKLOG 후보)
- **T: full 결과 확인이 미당첨을 중복으로 가져옴.** full 뒤 앱 '종료' 68개 vs 무신사 42개. 11/16 앱으로 신청해 이미 미당첨이 된 26개(체험단 번호 키)를 Aside가 맞추지 못하고(full은 '신청' 카드 대상만 넘김) 응모 내역 키(`history-…`)로 26개를 다시 만듦. 고칠 것: full에도 결과가 난 앱 카드(known)를 넘기거나, 가져올 때 제목·옵션·신청일로 기존 카드와 맞추기. 중복 26개 정리는 사용자 확인 후(seul 데이터라 그대로 둠).
- **T: 가져온 카드의 키가 응모 내역 번호(`history-…`)라 고르기 제외 번호(체험단 번호)와 안 맞음.** 앱 밖 신청 14개가 고르기에서 다시 후보가 될 수 있다(신청 단계에서 Aside가 '이미 신청'으로 넘기긴 함). 가져올 때 체험단 번호도 읽어 두면 해결.

## 4. 회사 PC에서 할 일
1. `git pull` → 프런트·백엔드 반영(DB 변경 없음, 기존 파일 수정만). 이상하면 `.next` 지우고 재시작.
2. 회사 PC 담당 작업 폴더는 `git merge main` 후 일한다(`oldcozy/trials`는 main에 합쳐짐).
3. 체험단 화면에서 마감 지난 후보 체크 칸이 꺼지는지 브라우저로 확인.
4. 위 3절 두 항목을 BACKLOG에 넣고 체험단 담당에게.

## 5. 집 PC 서버 이전 때(SERVER_SETUP 4절)
- 집 PC 연결기 작업 끄기 → 진행 중 Aside 작업 끝나길 기다림 → `sh scripts/server/export-data.sh` → 결과 폴더와 `.env`를 zip → Taildrop으로 노트북에 → 집 PC `tailscale serve reset`.

# 인계 기록 13 (2026-11-19 아침, 회사 PC)

## 1. 한 일
- 집 PC 작업(인계 기록 11·12) 받아 회사 PC 앱에 반영(DB 변경 없음).
- **회사 PC 연결기 끔**(사용자 확인: 서버가 무신사·쿠팡을 맡으므로 회사 PC에서는 연결하지 않음). 07:59에 작업 스케줄러 'blog-auto 체험단 연결기'를 **사용 안 함**으로 바꾸고 실행 중인 연결기를 멈춤(그때 돌던 Aside 작업 없음). 회사 PC 앱(Docker)은 개발용으로 그대로 켜 둠. 이제 회사 PC 앱에서 체험단 고르기·신청·결과 확인·쿠팡 가져오기·등록을 눌러도 처리되지 않는다(대기로 남음).
  - 다시 켜려면(PowerShell): `Enable-ScheduledTask -TaskName "blog-auto 체험단 연결기"; Start-ScheduledTask -TaskName "blog-auto 체험단 연결기"`.
- 회사 PC Aside의 본인 무신사·쿠팡 로그인은 그대로 둠(연결기가 없으니 자동 작업은 안 돎). 서버 Aside에서 같은 계정으로 로그인하면 된다.
- 인계 기록 12 3절의 두 항목을 BACKLOG에 올림(T-full 중복, T-history 키).

## 2. 정함
- **회사 PC 데이터는 서버로 옮기지 않는다**(사용자 결정 2026-11-19). 서버 노트북에는 집 개발 PC 데이터만 옮긴다. 본인 무신사 체험단은 서버에서 [전체 다시 맞추기], 쿠팡은 [쿠팡에서 가져오기]로 다시 채운다.
- 서버 Aside 로그인(사용자 진행 중): 계정마다 프로필을 따로 쓴다(본인·seul). 무신사 '로그인 상태 유지'를 체크하고, 쿠팡도 같은 프로필에서 로그인한다. 서버 Aside 프로필 id는 집 PC와 달라서 `aside host profiles`로 확인해 서버 앱 사용자 관리에서 계정마다 다시 연결한다. 집 PC 데이터의 admin은 프로필이 비어 있었다. 확인은 체험단 [다시 로그인했어요] 또는 결과 확인.
- **08:12 회사 PC 연결기 다시 켬**(사용자: 집 PC → 서버 노트북 데이터 옮기기가 아직 안 돼서 오늘 체험단은 회사 PC 앱으로). 서버 Aside에는 본인 무신사 로그인만 해 둠(서버 앱·연결기는 아직 안 씀). **서버가 데이터를 받아 무신사·쿠팡을 맡는 날 회사 PC 연결기를 다시 끈다**(위 1절 방법, 반대로 `Disable-ScheduledTask` + 프로세스 종료).

## 3. 체험단 흐름 점검 (2026-11-19 오전, 사용자 승인)
- 계기: 하루에 허점이 여러 번 드러남 — 결과 확인이 대상 2개를 놓침(check-7), 9시 고르기가 bash 도구 → Aside 관리자 권한 질문으로 12분 멈춤, 실행기가 연결기가 띄운 Aside 앱을 기다리며 멈춤, 고르기가 본 번호 일부(106)만 기록해 신규 4건으로 적게 잡힘.
- 한 일: 흐름 문서 `docs/tasks/trials-flow.md`(단계별 시작 조건·지시문의 화면 가정 A1~A20·서버 저장·허점 표). 메인이 회사 PC 본인 프로필로 **읽기 전용 화면 조사** 1회(Aside 세션 `JOFdqxNpiSEhOIzD`, 무신사 목록·상세 2개·응모 내역 탭) → 결과로 지시문·서버를 맞춤:
  - 목록은 기본 남성(gf=M 177) → 전체 gf=A(311)로 바꿔 번호 모으기, 번호는 카드 요소의 `data-content-id`(링크 없음).
  - 상세엔 옵션 없음, 발표일 두 자리 연도('26.11.27 (금) 예정'), 모집기간 끝 = 마감, 신청한 것은 비활성 '신청 완료'.
  - 응모 내역 탭 주소 `?tab=request|win|end`, **종료 탭은 신청일 최신순·발표일 없음·'미 당첨'**, **체험단 번호가 어디에도 없음** → 결과 확인은 대상의 가장 이른 신청일까지 읽고, 앱 밖 신청 카드는 상품명·옵션·신청일로 맞춤.
  - T-full(전체 맞추기 미선정 중복) 고침, T-history(가져온 카드는 상품명으로 고르기에서 뺌) 고침, 무신사/앱 개수가 다르면 그 계정에 메일(하루 한 번).
  - 고르기 결과 문구: '어제 이후 새로 올라온 체험단 N건 · 그중 M건 골랐어요 / (열려 있는 전체 X건 · 오늘 후보로 담은 것 Y건)'.
  - Aside 지시문 공통: **bash 도구 금지**(관리자 권한 질문 원인), 긴 결과는 read_file로. 실행기는 연결기만 기다림(`WaitForExit`).
- 회사 PC 연결기 10:11 새 코드로 재시작. 백엔드 1018 통과.
- 확인할 것: 내일 9시 자동 고르기에서 scanned가 무신사 '총 N개'(오늘 311)와 비슷한지, 결과 문구·메일. seul 중복 26개 정리는 사용자 확인 후(집 PC/서버 데이터).
- 서버 노트북: `git pull` → SERVER_SETUP 6절 8번(연결기 다시 켜기).

## 4. 저녁 서버 이전 준비 (2026-11-19 오후)
- **admin은 회사 PC 데이터를 옮기지 않고 서버에서 새로 시작**(사용자 결정). seul은 집 PC 데이터를 SERVER_SETUP 4절로 옮긴다.
- 빈 계정에서 무신사 응모 내역을 처음 가져오는 길이 없어서(신청함 0건이면 결과 확인 자체가 409) 체험단 담당이 고침(462e528, main 354a5ca): full은 신청함 0건이어도 시작, 체험단 기록 0건이면 결과 확인 자리에 **[무신사 신청 내역 가져오기]**, full 시간 제한 40분(서버 정리 50분). 체험단 테스트 222 통과, tsc 통과.
- 서버에서 admin 순서: Aside 프로필 연결 → 체험단 설정 다시 넣기(회사 PC 값은 채팅으로 전달) → [무신사 신청 내역 가져오기] 1회(약 210장, 개수 '일치' 확인) → 후기 [쿠팡에서 가져오기] → 계정 화면 알림 메일. SERVER_SETUP 6절 5번에 적음.
- 회사 PC에만 있고 서버로 안 가는 것: 블로그 글 5·카드뉴스 1·참고 블로그 1·인스타 브랜드, 체험단 trial_seen 240(첫 고르기는 '처음 기록'으로 나옴).
- **회사 PC 연결기 다시 끔**(사용자 요청): 작업 스케줄러 사용 안 함 + 프로세스 종료. 하루 한 번 작업(고르기·결과 확인·쿠팡 가져오기)은 연결기가 받으러 올 때만 만들어지므로 회사 앱·워커는 그대로 둬도 내일 9시에 겹치지 않는다.
- 남은 확인: 서버에서 가져오기 210장이 40분 안에 끝나는지, 내일 9시 서버 자동 고르기(두 계정)와 결과 문구·메일.

# 인계 기록 14 (2026-11-18 밤 ~ 11-19, 서버 노트북)

서버 노트북(Lenovo 81FK, Windows 11 Home 23H2, 램 12GB, 와이파이 Intel AC 9560, 저장소 `D:\prod\app`)에서 `docs/SERVER_SETUP.md`를 진행한 기록. 사용자는 사진 백업을 하지 않아 개인 파일은 건드리지 않았다.

## 1. 끝난 단계
- A(사양)·0(정리)·B(최적화)·1절(상시 가동) 완료. C 빈 공간 18→50GB(게임·런처·Docker Desktop·개발 도구·은행 보안 모듈 제거). SourceTree는 실수로 지웠다가 재설치(제거 전 목록 확인을 받을 것).
- 2절: gh 로그인·`setup-git`, Python 3.12, Tailscale(로그인됨, 기기 이름 `desktop-fmb81i0`, `100.118.184.104`), Chrome 원격 데스크톱(실행 중), WSL **2.6.3**(커널 6.6) + Ubuntu 26.04(C 드라이브, 사용자 young, systemd), Docker Engine 29.10 + Compose v5.8(공식 apt 저장소), 작업 스케줄러 "WSL 시작", Windows 방화벽 켬(개인·공용이 꺼져 있었음).
- Aside 설치·Claude 연결·CLI 1.26. 본인 프로필 `d3ee1b67-61ac-4bc2-8052-6d3fb7032f8d`(안재영 (직장)), 무신사 로그인 확인(읽기 전용 시험 성공, 응모 내역 206건). **쿠팡 로그인·seul 프로필은 아직.**
- 3절 `.env`: 회사 PC `.env`를 원격 데스크톱 파일 전송으로 받아 넣음(내용은 출력 안 함, CRLF→LF). 서버용 줄 추가: `COMPOSE_FILE`, `PUBLISH_HOST=0.0.0.0`, `PUBLIC_BASE_URL=https://desktop-fmb81i0.tail3c793c.ts.net`, `TRUST_CF_CONNECTING_IP=true`, `API_DOCS=false`. 옛 `TRIAL_AGENT_TERMINAL`은 주석으로.
- 이미지 빌드 완료(main f02d266 + 아래 변경 기준, backend·worker·frontend, postgres:17, cloudflared:2026.10.2).

## 2. 막혔던 것: WSL 안 HTTPS (해결)
- 증상: WSL에서 거의 모든 HTTPS가 실패(`curl https://github.com` → 000, 서버가 decode error). Windows 자체와, WSL → Windows 중계(작은 CONNECT 프록시)를 거치면 정상. WSL이 만든 ClientHello를 Windows에서 그대로 보내도 정상.
- 결론: 이 와이파이 노트북에서 WSL NAT·mirrored 모드의 가상 스위치 경로가 큰 패킷을 깨뜨린다. **`.wslconfig`에 `networkingMode=virtioproxy`로 해결**(되돌리면 다시 실패해 확인).
- 배제: nProtect 방화벽 드라이버(INCA_TKFWFV, 사용자가 해제), MTU, 오프로드, TCP 옵션, 프록시, Hyper-V 방화벽, 와이파이 드라이버 업데이트, Tailscale, WSL 3.0.1/3.0.5 → 2.6.3.
- 부작용: virtioproxy에서는 WSL의 `127.0.0.1` 바인드가 Windows로 안 넘어온다 → `docker-compose.yml` 포트를 `${PUBLISH_HOST:-127.0.0.1}`로(다른 PC는 그대로), 노트북만 `0.0.0.0` + 방화벽.
- 25H2 업데이트는 0x80070057(Safe OS 단계 KB5043080 추가 실패)로 되돌아감. 23H2 그대로, 급하지 않음.

## 3. 서버에만 있는 것 / 이번에 바꾼 것
- 노트북 전용: `.wslconfig`(virtioproxy, memory 4GB), `.env` 위 줄들, 방화벽 켬, WSL 2.6.3.
- 코드(main): `PUBLISH_HOST`(51d0529). Cloudflare 대비(e9d3dde): `TRUST_CF_CONNECTING_IP`일 때 접속자별 로그인 제한(접속자+아이디 5, 접속자 20, 전체 100/분, `/api/me` 비밀번호 확인 포함, M12), 터널 요청의 연결기 경로 404·Origin 확인(M13), `API_DOCS=false`. `docker-compose.server.yml`에 `cloudflared`(프로필 `tunnel`).
- 결정(사용자, 11-19): 도메인 `oldcozy.com`(미구매), 써봄 주소 `sseobom.oldcozy.com`, **Cloudflare Tunnel + Access(이메일 2개, 30일) → 써봄 로그인**으로 바깥 접속. Caddy 불필요. 순서는 SERVER_SETUP 9절, 이유는 INFRA 0-3.

## 4. 주의: 컨테이너가 이미 한 번 떴다
- 11-19 08:08 Claude가 `docker compose up -d --build`를 실행하다 사용자가 중단했지만 컨테이너가 떠서 9시간 돌았다. DB는 빈 표만(0031, 계정·글·체험단 0건), 사진·Codex 볼륨 파일 0개, 워커는 안 뜸. 16:58 `docker compose stop`.
- `import-data.sh`는 '한 번도 안 띄운 DB' 전제라 **메인 확인을 받은 뒤** `docker compose down` → `docker volume rm blog-auto_pgdata blog-auto_uploads`(빈 볼륨)로 되돌리고 넣는다(SERVER_SETUP 4절에 적음).

## 5. 남은 순서(오늘 저녁)
1. 집 PC: 연결기 끄기·`tailscale serve` 끄기·`export-data.sh` → USB로 `D:\prod\server-move`.
2. 노트북: 4절의 빈 볼륨 정리(확인 후) → `import-data.sh` → `docker compose up -d` → health → Codex 로그인(사용자).
3. 5절 `tailscale serve --bg 3000`, 6절 Aside 프로필 연결(admin `d3ee1b67-…`, seul은 프로필 만든 뒤) → 연결기 등록 → admin 새로 시작 순서(6절 5번) → seul 미당첨 중복 26개는 개수만 확인(정리는 메인 확인 뒤).
4. 7절 재부팅 시험. 도메인은 구매 뒤 9절.
## 6. 집 PC(개발 PC)에서 할 일 (11-19 저녁, 이 절만 따라 한다)
사용자가 집 PC Claude에게 이 절을 맡긴다. 노트북 쪽은 서버 노트북 Claude가 한다.
1. `git pull`(main). 집 PC 고유 변경이 있으면 먼저 사용자에게 알린다.
2. **연결기 끄기**: `Get-ScheduledTask -TaskName "blog-auto 체험단 연결기"`로 상태 확인 → 앱의 체험단·후기 작업 중 `running`이 있으면 끝날 때까지 기다린다 → `Stop-ScheduledTask` 후 `Disable-ScheduledTask -TaskName "blog-auto 체험단 연결기"`(지우지 않는다).
3. **`tailscale serve` 끄기**: `tailscale serve reset` → `tailscale serve status`로 비었는지 확인.
4. **내보내기**: 저장소 루트(Git Bash)에서 `sh scripts/server/export-data.sh`. 끝나면 `D:\dev\blog-auto-backup\server-move-<시각>\`의 `db.dump`·`uploads.tgz`·`SHA256SUMS` 크기와, 스크립트가 출력한 계정·글·체험단 수를 사용자에게 보여 준다(노트북 import 결과와 맞춰 본다).
5. **집 PC 앱 멈추기**: 내보낸 뒤 집 DB에 새 데이터가 생기면 서버와 갈라지므로 `docker compose stop`(볼륨은 지우지 않는다. 옮긴 데이터가 확인될 때까지 백업 역할).
6. 사용자에게 "폴더 안 파일 3개를 USB로 노트북 `D:\prod\server-move\`에 복사"라고 안내하고 끝. 집 PC에서 노트북 쪽 작업(import 등)은 하지 않는다.
- 이후 집 PC는 개발 전용. 앱을 다시 띄워도 연결기는 켜지 않는다(같은 무신사·쿠팡 계정으로 서버와 겹쳐 실행되는 사고 방지).

### 6절 결과 (2026-11-19 20:20경, 집 PC)
- 1 `git pull`(62ff82b) — 집 PC 고유 변경 없음.
- 2 연결기: 체험단·후기 작업 running 0개 확인 → `Stop-ScheduledTask` + `Disable-ScheduledTask`(상태 Disabled, 지우지 않음).
- 3 `tailscale serve`: 부팅 직후 Tailscale "starting"이라 처음엔 실패, 연결된 뒤 `serve reset` → `No serve config` 확인.
- 4 내보내기: `D:\dev\blog-auto-backup\server-move-20261119-2021\` — `db.dump` 219KB, `uploads.tgz` 16MB, `SHA256SUMS`, `alembic_version.txt`(0031). 집 DB 개수: **계정 2, 글 4, 체험단 276(전부 seul), 상품 후기 33, 카드뉴스 1**(노트북 import 결과와 맞춰 볼 값).
- 5 집 PC 앱 `docker compose stop`(볼륨 그대로, 백업 역할).
- 6 USB 대신 **Taildrop**으로 파일 4개를 노트북(`desktop-fmb81i0`)에 보냄(사용자 요청). 노트북에서 `tailscale file get D:\prod\server-move`로 꺼낸 뒤 SERVER_SETUP 4절(빈 볼륨 정리는 확인 후 → `import-data.sh`). `.env`는 노트북에 이미 있어 보내지 않음.
- 이후 집 PC는 개발 전용, 연결기는 켜지 않는다.

### 노트북 진행 (11-19 20:25~21:00)
- 빈 볼륨 정리(사용자 확인) → `import-data.sh` 해시 OK → 개수 일치(계정 2, 글 4, 체험단 276, 후기 33, 카드뉴스 1, 사진 파일 52) → `up -d` 4개 healthy → Codex 로그인(사용자) → `tailscale serve --bg 3000`(`https://desktop-fmb81i0.tail3c793c.ts.net`, tailnet 전용) → 연결기 등록·시작.
- seul 미당첨 68 = 앱 키 26 + 응모 내역 키(`history-`) 42. 기록된 중복 26개와 맞음, **정리 안 함**(사용자 확인 대기).
- **Aside 계정이 둘**: u0 `young…`(재영 프로필 `d3ee1b67…`, 무신사만) / u1 `kim…`(슬기 프로필 `20cbd2ce…` "김슬기 (seul)", 무신사·쿠팡). `--profile`은 기본 계정 u0의 프로필만 찾아 'not available for account u0'로 실패 → 연결기(`trial_agent.py`)가 `users.aside_profile`의 `u1:<id>` 형식을 받아 `--account u1:<id>`로 실행하게 고침(그냥 id면 예전처럼 `--profile` + 세션 조작 `u0:`). seul = `u1:20cbd2ce-…`로 연결. 읽기만 시험: 슬기 무신사·쿠팡 로그인됨, **재영 무신사 로그인 안 됨**(사용자가 다시 로그인해야 함).
- 연결기 첫 실행 때 seul 자동 작업(쿠팡 가져오기 sync 3, AI 고르기 pick 12)이 옛 프로필로 돌아 failed(신청 없음).
- 주의: `Stop-ScheduledTask`는 연결기 python을 끄지 못한다(남은 연결기가 단일 실행 잠금을 잡아 새 연결기가 코드 1로 끝남). 다시 켤 때는 진행 중 작업이 없는지 보고 `py`/`python` 프로세스도 끈 뒤 `Start-ScheduledTask`(SERVER_SETUP 6절 8번 보완 필요).

### 바깥 접속 완료 (11-19 21:00~22:00)
- `oldcozy.com`을 Cloudflare Registrar에서 구매(가비아 대신, 원가·네임서버 변경 불필요). Zero Trust Free, 터널 `sseobom-laptop`(cloudflared 컨테이너), Access 앱 `sseobom.oldcozy.com`(이메일 2개, 1개월, 일회용 PIN), 경로 `http://frontend:3000`. 순서·오류는 SERVER_SETUP 9절.
- 노트북 `.env`: `CLOUDFLARE_TUNNEL_TOKEN`(사용자 입력), `COMPOSE_PROFILES=tunnel`, `PUBLIC_BASE_URL=https://sseobom.oldcozy.com`, `SESSION_COOKIE_SECURE=true`.
- 사용자·슬기 휴대폰(LTE)으로 메일 코드 → 써봄 로그인 확인(ID 공급자에 One-time PIN 추가 후, SERVER_SETUP 9절 주의). 남은 것: 재부팅 시험(터널 포함), admin 체험단 새로 시작, 알림 시험, seul 중복 26개(확인 대기).

# 인계 기록 15 (2026-11-19 밤, 서버 노트북 → 개발 PC)

**사용자 결정(11-19 밤): 서버 노트북은 이제 운영만 한다. 개발(사용 불편 개선 등)은 개발 PC에서 하고 `main`에 push → 서버에서 `scripts/server/deploy.ps1`로 반영(SERVER_SETUP 10절).** 서버 저장소에는 커밋 안 된 변경을 두지 않는다.

## 1. 운영 서버 현재 상태
- 주소: 바깥 `https://sseobom.oldcozy.com`(Cloudflare Access 메일 코드 → 써봄 로그인, 본인·슬기 휴대폰 확인), 관리용 `https://desktop-fmb81i0.tail3c793c.ts.net`(Tailscale).
- 컨테이너 5개: postgres·backend·worker·frontend·cloudflared(`COMPOSE_PROFILES=tunnel`). 데이터는 집 PC에서 이관(계정 2, 글 4, 체험단 276, 후기 33, 카드뉴스 1). admin은 체험단을 새로 시작하는 중(사용자가 휴대폰으로).
- 연결기: 작업 스케줄러 "blog-auto 체험단 연결기"(Windows 로그인 때 자동). Aside 계정 2개: admin = u0 프로필 `d3ee1b67-…`(무신사만), seul = `u1:20cbd2ce-…`(무신사·쿠팡). 둘 다 읽기 시험으로 로그인 확인.
- `.env`(서버 전용, 출력 금지): `COMPOSE_FILE`, `COMPOSE_PROFILES=tunnel`, `PUBLISH_HOST=0.0.0.0`, `PUBLIC_BASE_URL=https://sseobom.oldcozy.com`, `SESSION_COOKIE_SECURE=true`, `TRUST_CF_CONNECTING_IP=true`, `API_DOCS=false`, `CLOUDFLARE_TUNNEL_TOKEN`.
- 남은 운영 일: 재부팅 시험(7절, 터널·두 Aside 프로필·연결기 자동 시작), 서버 Claude Code Remote Control, 알림 메일 시험, seul 미당첨 중복 26개(개수만 확인, 정리는 사용자 확인 뒤).

## 2. 개발 PC에서 고칠 것 (서버에서 발견, 우선순위 순)
1. **[버그] 결과 확인 full이 Windows 명령줄 길이 초과로 실패**: seul `trial_checks` 3(manual, full, 대상 200개) → `Aside 실행 실패: [WinError 206] 파일 이름이나 확장명이 너무 깁니다`. `run_aside`가 지시문을 `aside exec` 인자로 넘기는데 Windows 명령줄 한도(32767자)를 넘는다. 지시문을 파일·stdin으로 넘기거나(Aside CLI가 지원하는지 확인), 대상 목록을 나눠 실행. 체험단이 많은 계정의 결과 확인·신청 내역 가져오기(admin 약 210장)가 같은 문제를 겪을 수 있다.
2. **[운영] 연결기 → 백엔드 `127.0.0.1:8000`이 가끔 끊김**(앱에 "PC 실행기 연결 안 됨"). 서버 WSL이 `networkingMode=virtioproxy`라 Windows 포트 전달을 dllhost가 한다.
   - 컨테이너를 다시 만들면(`up -d`로 backend 재생성) 8000 전달이 옛 컨테이너를 붙잡아 계속 거부(10061) → `docker compose restart backend`로 회복. `deploy.ps1`이 이 확인·재시작을 한다.
   - 재생성 없이도 몇 초~40초 끊김(10053 → timed out). 같은 시각 `100.118.184.104:8000`(Tailscale IP)·`127.0.0.1:3000`은 정상(150초 시험에서 127.0.0.1:8000만 3번 실패). 연결기 요청이 많아(줄 2개가 1~3초마다 heartbeat·claim, TIME_WAIT 300여 개) 루프백 8000 전달이 밀리는 것으로 추정.
   - 후보: 연결기 HTTP 연결 재사용(keep-alive), 폴링 간격 늘리기, 재연결 대기 상한(지금 최대 60초라 짧은 끊김도 1분 넘게 '연결 안 됨')을 10초 안팎으로, 앱의 '연결 안 됨' 판정(30초)을 여유 있게. 운영 임시책으로 `TRIAL_AGENT_API_BASE=http://100.118.184.104:8000`도 검토(Tailscale 의존).
3. **[운영] `Stop-ScheduledTask`가 연결기 python을 끄지 못함** → 새 연결기가 단일 실행 잠금으로 코드 1 종료. `run_trial_agent.ps1`이 멈춤 신호에 자식 python도 끄게 하거나 SERVER_SETUP 6절 8번 보완(`deploy.ps1`은 python까지 끔).
4. (이번에 고침) Aside 계정이 둘 이상이면 `--profile`이 기본 계정 프로필만 찾는다 → `users.aside_profile`에 `u1:<id>` 형식 허용, 연결기가 `--account`로 실행(c98024c, 테스트 포함). 사용자 관리 화면 안내 문구에 이 형식을 적을지 검토.
- 사용자 요청: 앱 **사용 불편 개선**을 개발 PC에서 진행(구체 목록은 사용자에게 받기).

## 3. 이번 서버 작업에서 커밋한 것
- c98024c 연결기 `u1:<id>` 지원·이관 기록 / faa6764·ec54ba4 바깥 접속(SERVER_SETUP 9절) / 이 커밋: `scripts/server/deploy.ps1`, SERVER_SETUP 10절, 이 기록.

## 4. 운영 조치 (11-19 22:13)
- 루프백 `127.0.0.1:8000`이 22:05~22:11에 계속 거부(10061)돼 seul 신청 작업 `896490…`이 연결기 안전장치로 멈춤 → `needs_review`(4개 신청, 6개 남음, 다시 누르지 않음). 사용자/슬기가 앱에서 남은 6개를 확인 후 다시 신청.
- **서버 `.env`를 `TRIAL_AGENT_API_BASE=http://127.0.0.1:3000`으로 바꿈**(프런트가 `/api/*`를 백엔드로 넘김, 3000은 시험 중 한 번도 안 끊김) → 연결기 재시작, heartbeat 정상. 연결기는 http를 localhost만 허용해 Tailscale IP(http)는 못 씀. 2절 2번의 근본 해결 뒤 8000으로 되돌릴지 결정.
- **22:20 원인 좁힘·재조치**: Aside가 **상품 신청(apply)을 하는 동안** 연결기가 쓰는 `127.0.0.1:<포트>`(8000이든 3000이든)가 거부(10061)·끊김(10053)된다. 같은 시각 같은 포트를 **이 PC의 Tailscale IP(`100.118.184.104`)로는 계속 정상**(2초 간격 25회 시험: 루프백 0/25, Tailscale 25/25). 짐작: Aside 샌드박스나 virtioproxy의 127.0.0.1 전용 리스너 문제(0.0.0.0 리스너는 멀쩡).
  - 연결기(`trial_agent.py` `Api`)가 http를 localhost만 허용하던 것을 **Tailscale 대역(100.64.0.0/10)도 허용**(테스트 포함), 서버 `.env` **`TRIAL_AGENT_API_BASE=http://100.118.184.104:8000`**. 22:21 재시작 후 heartbeat 정상(백엔드 로그 클라이언트가 100.x). Tailscale이 꺼지면 연결기도 못 붙는다(재부팅 시험에서 확인).
  - seul 작업 `c419e3…`(2개 신청)·`896490…`(4개 신청)은 앱에서 '이어서 신청'으로 취소됨. `52d514…`는 연결기 재시작 때 끊겨 `running`으로 남음(재시작한 연결기가 이어받지 않음) → 앱에서 '이어서 신청'으로 정리 필요. **연결기가 재시작되면 진행 중 신청을 이어받지 못하는 것도 개발 PC 확인 거리.**

# 인계 기록 16 (2026-11-19 밤, 개발 PC → 서버 노트북 요청)

서버 노트북 Claude가 할 일(사용자 요청, 이 절만 따라 한다. 코드는 고치지 않는다).
1. **seul 신청 작업 `52d514…` 정리**: 연결기 재시작 뒤 앱에 "0/4 신청 진행 중"으로 멈춰 있고 '이어서 신청' 버튼이 안 나온다(연결기가 이어받지 않음 — 개발 PC에서 고치는 중).
   - 먼저 연결기가 그 작업을 맡고 있지 않은지 확인(connector.log, 그 작업 `claim_token`·`updated_at`).
   - 앱에서 [그만두기]로 풀리면 그걸로 끝. 안 풀리면 **그 작업만** `status='needs_review'`로 바꾼다(실행 중 항목은 다시 누르지 않게, 닫을 때 unknown이 된다 — `executions.close_reviewed`). 그 뒤 앱에서 '작업 종료' 또는 '이어서 신청'이 되는지 확인. 다른 작업·코드는 건드리지 않는다.
   - 실행 중이던 상품이 실제로 신청됐는지는 다음 결과 확인(incremental)이나 무신사 응모 내역에서 확인(다시 누르지 않는다).
2. 이 작업이 정리돼야 체험단 줄이 풀려 **admin [무신사 신청 내역 가져오기]**가 시작된다. 사용자가 누르면 진행·결과(무신사/앱 개수 일치)를 지켜본다.
3. 한 일을 이 절 아래에 적고 커밋·push.

## 16 결과 (서버 노트북, 11-19 22:40)
1. `52d514…`: 연결기 로그에 이 작업이 없음(재시작한 연결기가 맡지 않음), 앱에 [그만두기] 없음 → 사용자가 직접 실행(자동 권한이 운영 DB 수정을 막아 `!` 명령으로)해 **그 작업만** `running → needs_review`(UPDATE 1). 진행 중이던 trial 461은 다시 누르지 않음, 다음 결과 확인에서 판정.
2. admin [무신사 신청 내역 가져오기]는 사용자가 누르면 지켜볼 예정(인계 기록 15 2절 1번 명령줄 길이 버그가 고쳐졌는지 먼저 확인).
- 연결 상태 추가 관찰: 연결기를 `http://100.118.184.104:8000`으로 바꾼 뒤에도 신청이 없을 때 10053이 자주 나지만 3~6초 안에 회복(예전 루프백은 신청 중 수 분 끊김). 신청 없을 때 75초 비교(0.5초 간격 Python urllib): `127.0.0.1:8000` 0/129 실패, `100.118.184.104:8000` 2/129, `https://desktop-fmb81i0.tail3c793c.ts.net`(tailscale serve → 3000) 0/129. 신청 중 비교는 아직. 근본 해결은 개발 PC(연결기 keep-alive·재시도, 또는 경로 선택).
- **seul 개수 불일치(11-19 22:45, 사용자 질문)**: 무신사 seul 활동 내역 **254건** vs 앱 **286건**(+32). 앱: 신청함 217(앱 키 203 + `history-` 14), 미당첨 68(앱 키 26 + `history-` 42), 신청 확인 중 1(trial 461, 22:1x 연결 끊김 때 결과 모름). 22:33 이어서 신청 `06cd0ccd…` 3개 completed.
  - 차이 중 **26 = 알려진 중복**(앱으로 신청했다 미당첨된 26개를 full 결과 확인이 못 맞추고 `history-` 카드로 다시 만듦, 인계 기록 12 3절). 나머지 약 6은 원인 미확인(461 실제 신청 여부, 앱 '신청함'인데 무신사 내역에 없는 것, 반영 시차).
  - 개발 PC 순서(사용자 동의): ① 인계 기록 15 2절 1번 명령줄 길이 버그(WinError 206) 고침 → ② seul 결과 확인(full)로 무신사와 대조 → ③ 중복 26개 정리 기능·스크립트를 개발 PC에서 만들고 시험한 뒤 서버에 적용(운영 데이터 삭제라 사용자 확인 후). 서버에서는 지금 정리하지 않는다.
- **admin [무신사 신청 내역 가져오기] 결과(11-19 22:42~22:46, `trial_checks` 4)**: 4분 30초에 done. 응모 내역 210줄(당첨 0, 미당첨 73, 발표 전 137) → 앱에 209개 생성. 무신사/앱 개수 **전체 210/209 · 신청 137/136 · 종료 73/73 (다름)**. 신청 1개가 빠짐 — 같은 날 같은 상품(또는 같은 `history-<날짜>-<digest>` 키)인 줄 2개가 한 카드로 합쳐진 것으로 추정(`checks.py` 키 생성 432~438행). 개발 PC에서 확인. 대상 목록이 비어 명령줄 길이 버그는 안 겪음.
- **admin 새로 시작 끝(11-19 22:50)**: 체험단 설정(사용자), 신청 내역 가져오기(위), 계정 알림 메일(사용자), `app.notify test` 메일 도착 확인. 남은 운영 일: **재부팅 시험**(사용자가 노트북 앞에 있을 때 — 자동 로그인·WSL·컨테이너 5개·Tailscale(연결기가 Tailscale IP 사용)·Aside 두 프로필·연결기), 서버 Claude Code Remote Control.
- **admin 1개 누락 후속(11-19 23:20)**: 배포 `ca90d73`에는 `checks.py`(응모 내역 키 생성 432~438행) 변경이 없어 [전체 다시 맞추기]를 눌러도 두 줄이 같은 `history-<날짜>-<digest>` 키로 다시 합쳐져 210/209 그대로일 것으로 판단(사용자에게 안내, 누르지 않음). **개발 PC: 같은 날·같은 내용 줄이 여럿이면 순번을 붙이는 등 키가 겹치지 않게 고친 뒤 반영 → admin [전체 다시 맞추기]로 채움.** 기존 카드 키와 호환(이미 만든 209개가 새 키로 중복 생성되지 않게) 주의.
- 같은 날 확인: admin 수동 고르기(pick-14, 후보 8) 직후 3초 만에 **daily 고르기(pick-15)가 자동으로 또 시작**(admin 설정을 오늘 처음 넣어 오늘 자동 고르기가 아직 안 돈 상태, 수동 고르기를 친 날도 daily가 돈다). 사용자가 취소. 개발 PC 검토: 그날 수동 고르기를 했으면 daily를 건너뛸지.

# 인계 기록 17 (2026-11-19 23:30, 서버 노트북 → 개발 PC 요청)
사용자 요청: 개발 PC가 push하면 서버 Claude가 밤사이 자동 반영(`deploy.ps1`, 새 커밋 후 10분 조용하면) 뒤 **검증까지** 한다. 서버 Claude가 사람 로그인 없이 할 수 있도록 다음을 같은 push에 넣어 주세요.
1. **관리 명령(서버 `docker compose exec backend python -m ...`)**:
   - 계정 지정 결과 확인 시작: 예) `python -m app.trials.checks start --username admin --mode full` (화면 [전체 다시 맞추기]와 같은 작업을 만든다. 이미 진행 중이면 거절).
   - seul 중복 정리: 예) `python -m app.trials.dedupe --username seul --dry-run`(합칠 쌍 목록: 앱 키 카드 ↔ `history-` 카드, 근거 필드) / `--apply`(삭제보다 **하나로 합치기**·보관 권장, 되돌릴 수 있게 기록).
2. admin 1개 누락: 응모 내역 키(`checks.py` 432~438행) 겹침 수정, 기존 209개와 호환.
3. 테스트 통과 확인 후 `main` push.
서버 Claude의 안전 조건: 중복 정리는 dry-run 결과가 **알려진 26쌍과 정확히 같을 때만** apply, 아니면 멈추고 아침에 사용자 확인. 결과는 이 기록 아래에 적는다.

## 17 결과 (개발 PC, 11-20 0시경) — 요청 1~3 모두 반영해 push
체험단 담당(Orca, `oldcozy/trials`) 커밋 3개를 main에 합침. 합친 main 백엔드 전체 테스트 **1048 통과**(프런트는 담당이 tsc 통과, 브라우저 확인은 안 함).
1. **신청 진행 중에는 [N개 신청하기]·[새로 고르기]·체크 칸을 끈다**(26d5571, 사용자 보고: 신청 중에도 버튼이 켜져 2~3번 누르게 됨). 신청을 만들면 체크를 모두 풀고, 작업에 든 상품은 '신청 대기 중'. 서버: 신청이 대기·시작 중·진행 중이면 새 고르기 409("신청이 진행 중이에요…"), 새 신청은 원래도 409. '확인 필요'에서는 고르기 허용. 결과 확인 버튼은 그대로(읽기 전용, 같은 줄이라 신청 뒤에 돈다).
2. **응모 내역 키 겹침**(1b72071): 신청 번호 없는 줄이 같은 날·같은 상품이면 둘째 줄부터 `history-<날짜>-<digest>-2, -3…`. 첫 줄은 옛 키 그대로라 admin 기존 209개와 맞고 빠진 1개만 생긴다. **수동 고르기 한 날은 자동 고르기를 건너뜀**(그날 한국 날짜 수동 고르기가 대기·진행·성공·중단이면. 실패한 수동 고르기는 세지 않음).
3. **관리 명령**(b2e8a9c):
   - `docker compose exec backend python -m app.trials.checks start --username admin --mode full` — 화면 버튼과 같은 검사 + 무신사 로그인 풀림·사용 중지 계정도 거절. 만들면 마지막 줄에 작업 번호, 종료 코드 0. 거절이면 "거절: 이유", 코드 1.
   - `docker compose exec backend python -m app.trials.dedupe --username seul --dry-run` → 쌍 목록·근거·건너뜀.
   - `docker compose exec backend python -m app.trials.dedupe --username seul --apply --expect 26` — 앱 카드를 남기고 빈 칸만 history 카드 값으로 채운 뒤 history 카드 삭제(그 카드를 가리키던 상품 후기는 앱 카드로). 되돌리기 기록 `/data/uploads/_backups/trials-dedupe-<아이디>-<시각>.json`. `--expect`와 쌍 수가 다르면 아무것도 안 바꾸고 코드 1.
   - 같은 응모 기준: 같은 계정·같은 신청일(한국 날짜)·느슨한 제목(괄호·'체험단 N명 모집' 뺌)·옵션은 둘 다 있을 때만 비교·결과 상태 같음. 실제 seul에서 정확히 26이 나올지는 모름(옵션 다름·앱 카드 신청일 없음·상태 다름이면 건너뜀) → 26이 아니면 서버 안전 조건대로 멈추고 아침에 사용자 확인.
- 서버 반영 뒤 확인: admin `checks start --mode full` → 신청 137/137 '일치'. 화면에서 신청 중 버튼이 꺼지는지.
- 발견(다음에): 화면 [결과 확인]·[전체 다시 맞추기]는 무신사 로그인이 풀려 있어도 작업을 만든다(관리 명령만 거절) — 화면도 같게 할지 사용자 결정. dedupe 기록 파일이 uploads 볼륨 `_backups`에 쌓임 — 백업 대상 포함 여부 확인. 후기 지시문(`review_jobs.py`) 길이 줄이기 없음(길면 안전장치로 실패).
- `.claude/agent-rules.md` 집 PC 테스트 명령을 `docker run` 방식으로 고침(작업 폴더에 `.env`가 없어 `docker compose run`이 안 됨).
- **개발 PC는 11-20부터 4일간 꺼 둠**(사용자 부재, 회사 PC도 안 씀). 그동안 새 push는 없다.

## 17-1. 보안·해외 접속 점검 (서버 노트북, 11-19 23:45, 읽기만·설정 안 바꿈)
- **해외(일본) 접속**: Access 정책 `허용 2명` = 포함 규칙 이메일 2개뿐(국가·IP 조건 없음). 영역 보안 규칙: 사용자 지정 0, 속도 제한 0, 영역 잠금 없음 → 국가 차단 없음. 메일 코드(일회용 PIN)는 해외에서도 받음.
- **Cloudflare**: DNS는 `sseobom.oldcozy.com`(터널 `sseobom-laptop`, 프록시) 1개뿐. Access 앱 1개(로그인 One-time PIN만, 세션 1개월). HTTP → HTTPS 301 확인. **최소 TLS 1.0(기본값)** — TLS 1.1 연결이 됨. HSTS 꺼짐(추정).
- **서버**: CF 헤더를 단 요청의 연결기 경로 404, 다른 Origin의 POST 403, `/docs`·`/openapi.json` 404, 로그인 없는 API 401, 같은 와이파이 IP로 3000·8000·5432 응답 없음, Windows 방화벽 3개 프로필 켬, `.env`는 git에 없음.
- **권하는 것(사용자 확인 대기)**: ① Cloudflare 계정 **2단계 인증**(계정이 털리면 Access·터널 전부 넘어감) ② **Tailscale 서버 노트북 키 만료 끄기**(admin 콘솔 → 기기 → Disable key expiry. 연결기가 Tailscale IP에 의존, 만료되면 연결기·관리 접속 끊김) ③ 최소 TLS 1.2 ④ 나중에 `SESSION_SECRET`·`TRIAL_AGENT_TOKEN` 교체(회사·집 PC `.env`에 같은 값이 남아 있음, 교체하면 모두 다시 로그인) ⑤ HSTS는 선택.

## 17-2. 서버 반영·검증 결과 (서버 노트북, 11-20 0시~1시)
- `deploy.ps1`로 `810be4a` 반영(00:15, 백엔드·워커·프런트 재빌드, 연결기 코드 변경 없음). 일회용 컨테이너 백엔드 전체 테스트 **1048 통과**. 포트 8000(루프백·Tailscale)·3000·Tailscale serve·바깥 주소(Access 302)·연결기 heartbeat·Codex 로그인 정상.
- **admin** `checks start --mode full`(작업 5): 218/218 **일치**(신청 145/145, 종료 73/73). 빠졌던 1개('노티스 하프집 플리스 풀오버 [BROWN]', 11-18 신청) 가져옴.
- **seul** `checks start --mode full`(작업 6): 무신사 260 vs 앱 290 **(다름)** — 신청 203/207, 종료 57/83. 상태 바꿈 12개, 새로 가져옴 4개.
- **seul `dedupe --dry-run`: 합칠 쌍 0, 건너뜀 0 → apply 안 함(안전 조건).** 원인: 앱 카드 제목은 '브랜드 + 상품명'(예 '바디오라 핑크 테라피 마사지기'), `history-` 카드 제목은 무신사 응모 내역 상품명(예 '비건 스웨이드 퍼 후드집업_ASH GRAY')이라 느슨한 제목 비교로도 한 쌍도 안 맞음(SQL로 같은 정규화 제목 쌍 0 확인). 개수로는 종료 +26이 그대로 중복으로 보임, 신청 +4(오늘 새로 가져온 4개가 앱 카드와 겹친 것으로 추정).
- **개발 PC 다음 할 일**: dedupe가 제목 대신 다른 근거로 짝짓기(응모 내역 이미지·상품 URL·브랜드 포함 비교·신청일+옵션 등)를 쓰도록 고치고, seul 데이터로 dry-run이 26(종료)·4(신청)에 가깝게 나오는지 확인. 실제 짝 예시는 서버 DB에서 `trials` owner 2, `status='not_selected'`를 앱 키/`history-` 키로 나눠 보면 된다.

## 17-3. seul 중복 정리 기능 고침 (서버 노트북, 11-20 아침, 사용자 요청으로 서버에서 직접 개발)
- 사용자 지시("개발 PC 말고 우선 너가 개발 수정해서 반영해")로 개발 PC가 꺼진 동안 서버 노트북에서 `backend/app/trials/dedupe.py`를 고쳤다. 개발 PC는 돌아오면 pull만 하면 된다.
- 짝짓기: 같은 신청일 안에서 '응모 내역 제목의 두 글자 묶음이 앱 카드 제목에 들어 있는 비율'(`score`, 브랜드가 앞에 붙어도 됨)로 본다. 응모 내역 제목은 `norm_title`로 정리(대괄호 꾸밈·모델 번호·용량·% 빼고, 흔한 영어 옷 이름·색을 한글로). 응모 내역 쪽 숫자는 앱 카드에 다 있어야 한다. 0.6 이상, 2등보다 0.2 이상 앞서고, 서로가 서로의 1등이어야 자동 쌍. 옵션은 안 본다(앱 옵션은 고르는 기준이라).
- 상태: 앱 '신청함' + 응모 내역 결과(선정·미선정) → 응모 내역 결과로. 앱 '신청 진행 중'(연결기가 끊겨 결과 못 받은 카드, 신청일 없음, 날짜 상관없이 후보) → 응모 내역 상태로, 신청일도 채움. 그 밖의 차이는 '상태 충돌'로 건너뜀.
- 자동으로 못 찾는 쌍은 `--pair <history 번호>:<앱 번호>`(사람 확인). 자동 쌍이 아닌 비슷한 후보는 '참고' 줄로 보여 준다.
- seul dry-run(실제 DB): 자동 28쌍 + 사람 확인 3쌍(`--pair 432:98 --pair 438:101 --pair 455:226`) = 31쌍. 미당첨 26쌍(종료 83→57, 무신사와 같음), 신청함→미당첨 3쌍(아트클래스 라이너·비터버터 바디워시·쉐이브 더 데이), 신청함끼리 1쌍(캐시미어 발마칸 코트), 신청 진행 중→신청함 1쌍(알파테크 자켓 우먼, 처음 버전은 남성용 카드와 잘못 짝지어 고침).
- 07:01 사용자 승인 후 `dedupe --apply --expect 31 --pair 432:98 --pair 438:101 --pair 455:226` 실행: 31쌍 합침, 되돌리기용 기록 `/data/uploads/_backups/trials-dedupe-seul-20261119T220156Z.json`. 직후 신청함 202·미당첨 57.
- 이어서 seul full 결과 확인(작업 7, 07:11 끝): **무신사/앱 260/260 일치**(신청 195/195, 종료 65/65, 당첨 0). 확인 도중 오늘 발표가 나서 신청 203→195, 종료 57→65로 바뀜. 상태 바꿈 8개, 새로 가져옴 1개.

## 17-4. WSL이 저절로 꺼짐 → 5분마다 켜기 (서버 노트북, 11-21)
- 11-21 08:51 WSL VM이 정상 종료 기록 없이 꺼져 10:42까지 바깥 주소(Cloudflare 1033)·Tailscale 8000·연결기가 모두 멈춤. Windows는 재부팅 안 됨(부팅 11-19 00:48), `.wslconfig` 유휴 종료는 -1. Windows·리눅스 로그에 원인 없음.
- 대책(사용자 승인): 작업 스케줄러 "WSL 시작"(`wsl.exe -d Ubuntu --exec /bin/true`)에 로그온 트리거 외에 **5분마다 반복** 트리거 추가, 배터리 조건 끔, 겹치면 새 실행 무시. 켜져 있으면 아무 일 없고, 꺼져 있으면 WSL과 컨테이너(재시작 정책)가 다시 뜬다.

## 17-5. 메모리 부족으로 2일 반 중단 → 감시 스크립트 (서버 노트북, 11-24)
- 11-21 13:52쯤부터 WSL이 죽고 켜지기를 반복하다 15:55부터 굳음(`Wsl/Service/0x80072745`). System 로그에 5분마다 Resource-Exhaustion-Detector 2004 "low virtual memory". Aside·연결기도 같이 꺼짐. 17-4의 '5분마다 WSL 켜기'로는 못 살림(굳은 상태는 `wsl --shutdown`이 필요). 11-24 07:49 수동 `wsl --shutdown` 후 복구, 연결기 다시 켬.
- 메모리를 무엇이 다 썼는지는 기록 없음. RAM 11.9GB, 커밋 한도 약 20GB(C 페이지 파일 시스템 관리 약 5GB + D 고정 2.4GB). 페이지 파일 자동 관리는 관리자 권한이 필요해 사용자가 직접(sysdm.cpl) 바꾸고 재부팅하기로.
- "WSL 시작" 작업(5분마다)의 실행을 `scripts/server/watchdog.ps1`로 바꿈: WSL 응답 없음(60초) → `wsl --shutdown` 후 켬. 백엔드 /health(Tailscale IP) 3분 넘게 실패 → 컨테이너 다시 띄움, 12분 넘으면 WSL 다시 켬. 연결기 작업이 꺼져 있으면 켬. 기록 `%LOCALAPPDATA%\blog-auto\watchdog.log`(문제가 있을 때만 남음).
- 11-24 사용자가 페이지 파일 자동 관리 + Windows 업데이트 재부팅(12:05). 재부팅 점검: 자동 로그인, Tailscale(키 만료 꺼짐), 크롬 원격 데스크톱, WSL·컨테이너 5개, 바깥 주소·Tailscale serve, 연결기, Codex 로그인 정상. Aside는 꺼진 채 시작되지만 `aside` 명령이 부르면 저절로 켜짐. 커밋 한도 20GB → 26GB. 감시 스크립트가 부팅 직후 '백엔드 응답 없음(지켜봄)' 한 번 남기고 정상으로 돌아옴. Claude Code·원격 제어는 자동 시작 안 함(원격 데스크톱으로 들어와 직접 실행).

## 17-6. 무신사 체험단 신청 앱 전용 + 개수 안 맞음 정리 (서버 노트북, 11-24~25)
- **11-21~24 사이 무신사가 체험단 신청을 앱 전용으로 바꿈.** 웹에서 [신청하기]를 누르면 "체험단 신청은 무신사 앱에서만 가능합니다." 팝업(휴대폰 웹은 "지금 앱으로 이동할까요?"). 공지·FAQ에 이유 없음. 페이지 코드에 앱 안인지 검사 + `isAutomationGuardEnabled: true`. `app_ver` 주소 붙이기는 효과 없음. 브라우저 정보 바꾸기·앱 위장으로 우회하지 않기로 함(계정 위험). 응모 내역 읽기(결과 확인)는 웹에서 됨.
- 11-24 연결기 실제 신청 7건이 모두 첫 상품에서 막힘(blocked). 남은 작업 정리: admin `5ec5…` 닫음, 막혀 '신청 중'으로 남은 카드 4개(admin 1148·1115·1057, seul 947)를 후보(new)로 되돌림. 신청 작업은 사람이 화면에서 만들 때만 생김(자동 생성 없음).
- **개수 안 맞음 원인 3가지**(11-25 결과 확인 기준 admin 326/316, seul 386/357):
  1. 결과 확인이 응모 내역을 300줄까지만 받음(`checks.py` `MAX_ITEMS_IN = 300`). 응모 내역이 admin 316·seul 357줄이 돼 오래된 줄을 못 읽음 → seul 11-14~16 신청 15개가 '신청함'에 남음. **개발 PC: 한도 늘리기 또는 최근 것만 읽기.**
  2. 11-25 07:51 자동 확인이 응모 내역 상품명(영문·옵션 붙은 이름)을 앱 카드와 못 짝지어 새 카드를 만듦(seul 28, admin 7). `dedupe.py`로 자동 쌍 seul 9·admin 3 합침(백업 `/data/uploads/_backups/trials-dedupe-{seul-20261125T010818Z,admin-20261125T010820Z}.json`). 남은 중복(seul 약 19, admin 4)은 수동 `--pair` 필요. **개발 PC: 결과 확인 가져오기에도 `dedupe.score` 짝짓기를 넣기(17-3과 같은 문제).**
  3. 막힌 신청 카드가 '신청 중'으로 세어짐 → 위에서 되돌림.
- 정리 뒤 앱: admin 신청 107/107·당첨 1/1·종료 212/208, seul 신청 136/121·종료 240/236.
- **개발 PC 할 일: A안** — 실제 신청 기능을 끄거나 숨기고, 후보마다 휴대폰 무신사 앱으로 여는 링크 + '앱에서 신청함' 표시 버튼. 결과 확인은 그대로.
- **후속(11-25 오전, 사용자 허락으로 서버에서 코드 수정)**: 결과 확인 줄 수 상한 300→1000(`checks.py` `MAX_ITEMS_IN`, `trial_agent.py` `MAX_CHECK_ITEMS`), incremental 종료 탭 200→400장(`CHECK_MAX_ENDED`), 테스트 추가(`b80b0b2`, deploy.ps1 -Force). 사용자가 두 계정 [전체 다시 맞추기](check 20·21): seul 357줄 다 읽고 15개 미당첨으로 바꿈, 새 중복 0. 남은 중복 23쌍을 사용자 확인 후 수동 쌍으로 합침(admin `--pair` 4, seul 19는 자동 쌍 #161↔#690이 같이 잡혀 plan에서 수동 쌍만 남겨 apply — 둘은 다른 코트, 합치면 무신사보다 1개 적어짐). 백업 `trials-dedupe-admin-20261125T023521Z.json`, `trials-dedupe-seul-20261125T023535Z.json`. **결과: admin 316/316(신청 107·당첨 1·종료 208), seul 357/357(신청 121·당첨 0·종료 236) 모두 일치.**
- 결과 확인 가져오기 전에 같은 신청일 앱 카드와 제목 닮음(`dedupe.score`)으로 맞추기 추가(`e3860a2`, 11:50 배포). 영어로만 된 이름은 닮음이 낮아 여전히 가져올 수 있음(가끔 `dedupe.py --pair`로 정리). 11:46 seul 확인 357/357 일치.
- 남은 개발 PC 일: `dedupe.py`에 자동 쌍 끄기 옵션(`--manual-only`), A안.
- **A안 일부(11-25 오후, 서버에서 코드 수정, 사용자 요청으로 커밋·푸시만, 서버 배포 안 함)**: 후보·실패 카드에 [무신사에서 열기]·[앱에서 신청함] 버튼(`TrialCard.tsx`). 응모 내역에는 체험단 번호가 없어 결과 확인이 '새로 올라옴' 카드를 정확히 찾지 못하므로(신청일+제목으로만 맞춤), 신청한 날 사용자가 눌러 신청일을 남기는 방식. PATCH로 후보·실패·관심 없음 → 신청함이면 예전 실패 날짜가 있어도 신청일을 오늘로(`routes.py`, 결과 표시 취소는 그대로). 테스트 `test_app_applied_card_gets_today_and_check_matches_it`. 프런트 타입 검사·화면 확인은 안 함(개발 PC에서). 남은 것: 실제 신청 체크·신청 큐 숨기기, 버튼 문구 다듬기.

# 인계 기록 18 (2026-11-25, 개발 PC(회사) → 서버 노트북)

## 1. 한 일: A안 마무리(인계 기록 17-6) — main `f87ab94`
- 체험단 담당 커밋 `85a6c5e`·`c771392`를 합침. 담당이 백엔드 전체 1056 통과·tsc 통과, 메인이 합친 main에서 체험단·계정 테스트 280 통과·tsc 통과. **화면은 브라우저로 아직 안 봄.**
- **웹 실제 신청 끔**: 설정 `TRIAL_WEB_APPLY`(기본 false). 서버는 새 신청·이어서 신청을 409로 거절하고, 끄기 전에 대기 중이던 묶음은 연결기가 받을 때 닫는다. 화면은 체크 칸·전체 선택·[N개 신청하기]·이어서 신청·옵션 경고를 숨기고, [작업 종료]·[중단]·[무신사에서 열기]·[앱에서 신청함]은 남김. 무신사가 웹 신청을 되돌리면 `.env`에 `TRIAL_WEB_APPLY=true`.
- [무신사에서 열기]: 체험단 번호로 `/preuser/events/<번호>`를 만든다(상세 모양이 아니면 숨김). PC(마우스)에서는 '휴대폰 무신사 앱에서만' 안내. 휴대폰에서는 무신사 상세의 [체험단 신청]이 앱(`musinsaad://`)으로 넘긴다(사용자가 크롬 개발자 도구 아이폰 화면에서 확인: PC라 앱이 없어 실패하는 것이 정상).
- **[앱에서 신청함]을 깜빡해도**: 결과 확인이 가져오기 전에 후보·신청 예정·실패 카드와 제목 닮음(`dedupe.score`, 같은 엄격함)으로 한 장만 확실하면 그 카드를 신청함(응모 내역 신청일)으로 바꾼다. 애매하면 예전처럼 가져온다.
- 카드 안내 '앱에서 신청하고 눌러 주세요. 깜빡해도 결과 확인이 맞춰요.', 자동 고르기 메일에 앱 신청 안내, `dedupe.py --manual-only`(자동 쌍 끄고 `--pair`만).
- 넣지 않음: 여러 장 한꺼번에 '앱에서 신청함'(몰아 누르면 신청일이 오늘로 찍혀 같은 신청일 맞추기가 빗나감).
- 사용자가 무신사 앱을 스크립트로 조작해 자동 신청하는 도구를 요청했으나 만들지 않음(무신사가 자동 신청을 막으려 앱 전용으로 바꾼 것을 우회하는 일). 신청은 사람이 휴대폰 앱에서 한다.

- **휴대폰에서 무신사 앱 바로 열기**(d6b8da6·0a9dbde, 사용자 보고: 사파리 웹을 거쳐 [체험단 신청]을 또 눌러야 앱으로 감): 휴대폰 카드 주 버튼 [무신사 앱에서 열기] = `musinsaad://web?link=<인코딩한 상세 주소>`(무신사 웹이 앱으로 넘길 때 쓰는 주소, 추적 값 뺌), 보조 [웹에서 보기]. www.musinsa.com에 apple-app-site-association이 없어 https로는 앱이 바로 안 열린다. 아이폰은 '무신사에서 열까요?' 확인 창이 한 번 뜨는 게 정상. 형식은 `docs/tasks/trials-flow.md` '무신사 앱 주소'.

## 2. 서버 노트북이 할 일
1. `scripts/server/deploy.ps1`로 main 최신 반영(SERVER_SETUP 10절). DB 리비전 변화 없음. `.env`에 `TRIAL_WEB_APPLY`를 적지 않으면 꺼짐(의도).
2. 휴대폰으로 확인: 체험단 화면에 체크 칸·[N개 신청하기]가 없는지, 후보 카드 [무신사 앱에서 열기] → 확인 창 [열기] → 무신사 앱의 그 체험단 화면이 바로 열리는지([웹에서 보기]는 사파리 상세), [앱에서 신청함]을 누르면 '신청함'으로 가는지.
3. 서버 DB에 상세 주소가 없는 후보(버튼이 숨는 카드)가 있는지 개수만 확인.
4. 결과를 이 절 아래에 적고 커밋·push.

## 3. 서버 노트북 결과 (11-25 14:20~)
- `git pull`(`2bd8021`) 뒤 확인·결과 확인 작업이 돌고 있지 않음을 보고(대기·진행 중 0) `deploy.ps1 -Force`. 스크립트는 이번에도 "백엔드=False"(포트 확인 오탐)였지만 백엔드 `/health` 200(127.0.0.1·100.118.184.104), 프런트 200, 연결기 작업 Running(14:26 다시 켬). `.env`에 `TRIAL_WEB_APPLY` 없음 → 컨테이너 설정 `trial_web_apply False`.
- 화면: 배포된 프런트 빌드에 '앱에서 신청함'·'무신사에서 열기'·'깜빡해도 결과 확인이 맞춰요'·`web_apply` 판단이 들어간 것을 확인. 서버 Aside 프로필은 써봄에 로그인돼 있지 않아(로그인 화면에서 멈춤, 비밀번호는 넣지 않음) 브라우저로 카드 모양은 못 봄. **휴대폰 확인(2절 2번: 체크 칸·[N개 신청하기] 없음, [무신사에서 열기] → 무신사 앱, [앱에서 신청함] → 신청함)은 사용자가 할 일로 남음.**
- 상세 주소가 없는 후보(버튼이 숨는 카드): **0개**. 후보·신청 예정·실패 카드는 admin 새로 올라옴 132, seul 새로 올라옴 202이고 전부 무신사 체험단 번호가 있음.
- **11-25 14:41 `527379e` 반영(휴대폰 무신사 앱 바로 열기, 프런트만)**: `git pull` 뒤 진행 중 작업 0을 보고 `deploy.ps1 -Force`. 이번엔 스크립트가 "반영 끝: 527379e · 백엔드·프런트 응답 OK"(오탐 없음). 프런트 컨테이너만 다시 만들어지고 백엔드·워커는 그대로 실행, `/health` 200(127.0.0.1·100.118.184.104), 프런트 200, 연결기 Running(14:42 다시 켬). 배포된 빌드에 `musinsaad://web?link=`·'웹에서 보기'가 들어간 것 확인. 휴대폰 확인(2절 2번, 새 흐름: [무신사 앱에서 열기] → 확인 창 [열기] → 앱의 그 체험단)은 여전히 사용자 몫.
- **11-25 사용자 요청으로 휴대폰 [웹에서 보기] 버튼 뺌**(서버에서 코드 수정·반영, `TrialCard.tsx`·`docs/tasks/trials-flow.md`). 휴대폰은 [무신사 앱에서 열기]·[앱에서 신청함]만, PC는 그대로 [무신사에서 열기].
- **11-25 오후 admin 전체 다시 맞추기 443/455(다름) 원인과 근본 수정**(사용자 요청으로 서버에서 코드 수정): admin 신청함이 107→246장으로 늘어 Aside에 넘기는 신청함 목록(최근 200장, 명령줄 한도로 더 줄임)에서 11-19~20 카드 12장이 빠졌고, 응모 내역 이름이 영어·'PDRN'·브랜드 빠짐이라 제목 닮음도 못 맞춰 새 카드 12장(#1255~1266)을 가져옴(check 23·24). 수정: `trials.history_id`(Alembic `0032`, 응모 내역 신청 번호) — 결과 확인이 맞춘 카드에 번호를 남기고 다음부터 번호로 먼저 맞춤(목록·제목과 상관없이), 번호가 다른 카드는 trial_id·제목·닮음 짝 후보에서 뺌, 가져온 카드에도 번호, `dedupe` 합치기 때 번호를 앱 카드로 옮김, Aside 목록은 번호 모르는 카드 먼저. 마이그레이션이 이미 아는 번호(history- 키·주소·합친 카드 메모)를 채움. 테스트 `test_check_remembers_history_number_and_matches_without_list`, `test_applied_trials_lists_unlinked_cards_first`.
- 11-25 17:07 `542b007` 반영(마이그레이션 0032 적용, 번호 채움 admin 229·seul 88). 11-26 사용자 확인 후 admin 12쌍 합침(`dedupe --manual-only --pair` ×12, 백업 `trials-dedupe-admin-20261125T233018Z.json`), 앱 카드 12장에 신청 번호가 옮겨짐. **admin 앱 개수 443(신청 234·당첨 1·종료 208) = 무신사(check 24 탭 숫자).**
- **11-26 아침 회귀 수정**: admin이 결과 확인을 누르자 '발표 완료된 신청이 없어요'(오늘 발표 7장). 원인은 위 수정에서 `applied_trials`를 '번호 모르는 카드 먼저'로 정렬했는데 `due_trials`가 그 목록(한도 200장)에서 발표일을 걸러, 번호를 아는 오늘 발표 7장(228~234번째)이 잘림. `due_trials`가 발표일 조건을 DB에서 먼저 걸게 고침, 테스트 `test_due_trials_not_cut_by_list_limit`.
- **11-26 오전 seul 357/416·admin 453/455 불일치 — 반복 원인과 재발 방지**(사용자 요청 "원인 명확하게 파악하고 더이상 이런일이 없도록", 서버에서 코드 수정):
  - 경위: 0032 전 결과 확인은 카드에 신청 번호를 남기지 않아 seul은 88장만 번호가 있었다. 11-26 09:04 하루 한 번 incremental은 Aside에게 앱 카드를 발표 지난 14장 + 최근 결과 60장만 넘기면서 종료 탭을 194줄 읽었고, 목록에 없던 11-16~18 카드의 줄은 trial_id가 없고 이름이 영어·다른 표기(`Throat Latch Trench Coat` ↔ `스루우 래치 트렌치 코트`)라 닮음도 실패 → **58장을 새 카드로 가져옴**(+ check 29에서 신청일이 다른 PDRN 마스크 1장). 새 카드에 번호가 붙어 이후 full도 원래 카드가 아닌 새 카드에 맞춰 계속 다름. admin 2장(check 28, `세라 바디로션 600ml (6종향)`·`쌀반죽 팩 클렌저 130ml (+…)`)은 닮음 점수의 숫자 규칙(응모 내역 제목의 숫자가 앱 제목에 없으면 0점)에 걸려 0점 → 가져옴.
  - **공통 원인: 못 맞춘 줄은 무조건 '앱에 없던 카드'로 만들었다.** 짝 찾기는 Aside가 받은 목록(한도로 잘림)과 제목 닮음(표기 차이)에 기대는데 실패하면 중복이 생긴다(11-17 seul 26장, 11-25 admin 12장, 11-26 seul 59장·admin 2장 모두 같은 구조).
  - 수정(`checks.py` `_settle_orphans`·`_pair_by_elimination`, `dedupe.py` `_key_numbers`): ① 같은 날 아직 번호가 없는(=짝 없는) 앱 카드가 있으면 그 줄로 새 카드를 만들지 않는다('새로 만들지 않은 줄 N개(중복 방지)'). ② full(세 탭 끝까지)에서 그날 남은 줄 수 = 남은 카드 수면 남은 것끼리 잇는다(여럿이면 제목 닮은 순, 결과와 안 맞는 상태는 제외) → 번호가 남아 다음부터 번호로 맞음. ③ 그날 남은 카드가 없을 때만 앱 밖 신청으로 보고 가져온다. ④ 닮음 숫자 규칙에서 괄호 설명·개수·색 수(2개·3종·(6종향)·2+1EA)는 빼고 상품 숫자(리쥬 2000/10000)만 본다. ⑤ full이 넘기는 결과 카드 목록(300장)도 번호 모르는 카드 먼저. 테스트 `test_incremental_does_not_import_rows_of_cards_aside_did_not_see`, `test_full_pairs_leftovers_of_a_day_and_holds_when_counts_differ`, `test_score_ignores_counts_and_notes_but_keeps_product_numbers`.
  - 데이터(사용자 확인): seul #214 신청일 11-16→11-14(무신사 기준), seul 59쌍·admin 2쌍 합침(백업 `trials-dedupe-seul-20261126T012411Z.json`·`trials-dedupe-admin-20261126T012414Z.json`). **결과: seul 357(신청 107·당첨 0·종료 250), admin 453(신청 237·당첨 1·종료 215) = 무신사, 두 계정 모두 번호 없는 카드 0** → 이제 모든 줄이 번호로 바로 맞는다.
  - 11-26 10:53 `bb8b9ae` 반영(전체 테스트 1063 통과, deploy.ps1 "백엔드=False" 오탐 재발, `/health` 200 두 주소·연결기 Running).
  - 11-26 11:27 사용자가 seul 전체 다시 맞추기(#31), 11:28 admin(#32)을 돌림. 결과는 아직 확인 못 함(회사 PC로 넘어감). **다음 세션: #31·#32 메시지가 "(일치)"이고 "가져옴"·"새로 만들지 않은 줄"이 없는지 확인.**
  - 11-26 11:40 회사 PC에서 확인(크롬 seul 로그인, `/api/trials/checks/current`): **seul #31 done 11:40:19, 357줄 · 전체 357/357 · 신청 107/107 · 당첨 0/0 · 종료 250/250 (일치), 가져옴·새로 만들지 않은 줄 없음, 바꾼 카드 0**(Aside 메모: 종료 카드는 history_id로 맞춤). 약 13분 걸림. admin #32는 #31 다음 차례라 11:40부터 돎 — 이 크롬은 seul이라 결과는 admin 화면에서 봐야 함.
  - 남은 위험: 무신사에 없는 신청을 앱이 '신청함'으로 갖고 있는 카드(실제로 신청 안 됨)가 생기면 그날 줄이 미뤄질 수 있다 → 결과 메시지 '새로 만들지 않은 줄'과 개수 불일치 메일로 드러나고 `dedupe --pair`로 정리.

## 4. 개발 PC(회사) 11-26 오후: 메모리 줄이기 첫 단계
사용자 질문 "스왑으로 메모리를 아낄 수 있나 → 앱이 쓸데없이 메모리를 쓰는지부터"에서 나온 일. 스왑(WSL `swap=2GB`)과 페이지 파일 자동 관리는 이미 켜져 있고, 스왑은 사용량을 줄이지 않는다(바닥날 때 버티게만 함). Grafana 묶음(1~1.5GB)은 램 16GB 전에는 올리지 않기로(INFRA 0-2와 같음, WSL 안이라 Windows 쪽 Aside·Claude Code도 못 봄).
- **결과 확인 '차이만 맞추기'(mode `sync`)** — 체험단 담당 `08ea391`, main `132c1d2`. 개수가 다르면 화면·메일이 [전체 다시 맞추기] 대신 [차이만 맞추기]를 보인다. claim이 앱 탭별 개수·탭별 신청 번호를 넘기고, Aside는 무신사 숫자가 큰 탭만 열어 앱 번호 목록에 없는 카드를 차이만큼 찾으면 멈춘다(세 탭 끝까지 읽지 않음). 전체도 무신사 < 앱이면 작은 탭을 끝까지 읽어 못 본 앱 번호(`not_seen`)를 메시지·메일에만 보인다(자동으로 안 바꿈, `dedupe --pair`). sync는 '그날 남은 것끼리 잇기'를 쓰지 않는다. 예전 연결기가 받으면 full처럼 읽고 서버도 full처럼 반영. 그래도 다르면 그때 [전체 다시 맞추기]. 관리 명령 `--mode sync`. 남은 위험: 한 탭 안에서 새 카드와 앱에만 있는 카드가 같은 수면 숫자가 같아 sync가 그 탭을 안 읽음(그때는 full). 체험단 테스트 284(새 `test_trial_check_sync.py` 10)·tsc 통과. **실제 Aside 실행은 아직.**
- **서버 감시 메모리 기록** — `cf1dbeb`. `watchdog.ps1`이 5분마다(WSL 확인보다 먼저) `%LOCALAPPDATA%\blog-auto\memory.log`에 한 줄: 램 여유, 커밋 사용/한도(%), WSL(vmmem 작업 집합), 커밋 상위 8개 프로그램(이름별 합계x프로세스 수). 커밋 90% 이상이면 `watchdog.log`에 경고(1시간에 한 번). 1MB 넘으면 `memory.prev.log`로 바꿔 둠(약 2주치). 회사 PC에서 함수만 따로 PowerShell 5.1로 시험(0.4초).
- 의심(확인 전): 연결기는 Aside 작업이 실패·시간 초과일 때만 `aside session stop`을 부르고(`trial_agent.py` `run_aside`) 정상 완료 세션은 닫지 않는다. Aside가 끝난 세션의 탭을 열어 두면 결과 확인·고르기·쿠팡 가져오기마다 메모리가 쌓일 수 있다(11-21처럼 서서히 바닥).

### 서버 노트북이 할 일
1. `deploy.ps1`로 main 최신 반영(DB 리비전 변화 없음, 연결기 다시 켜짐). 감시 작업이 저장소의 `scripts/server/watchdog.ps1`을 실행하는지 확인하고, 5분 뒤 `memory.log`에 줄이 생기는지 본다.
2. 측정(읽기만): Aside 세션 수(`aside session list --json`, 프로필별)와 Aside 관련 프로세스 메모리 합계를, 결과 확인 1회를 돌리며 시작 전·도는 중·끝난 뒤 10분 세 번 기록. 끝난 뒤에도 안 내려가거나 세션이 쌓이면 개발 PC에서 '정상 완료 세션도 닫기'를 만든다.
3. 다음에 개수가 다르면 [차이만 맞추기]를 한 번 돌려 메시지("차이만 맞추기: ○ 탭 N장 읽음 … (일치)")와 걸린 시간을 적는다.
4. 결과를 이 절 아래에 적고 커밋·push.

## 5. 개발 PC(회사) 11-27: 무신사 체험단 후기 (계약 `docs/tasks/musinsa-trial-review.md`)
admin 무신사 체험단 1건 당첨('[액티브히트] 남성 기모 발열 내의 상하세트' 110, 무신사 마감 12.07). 사용자 질문 "후기 쓰는 페이지에 꾸미기는 왜 있지? 실제 후기 작성 화면 형식에 맞춰 간단히 적으면 AI가 써 주게".
- 원인: 체험단 카드 [블로그 글 쓰기]가 네이버 블로그 새 글 화면(`/new?trial=`)으로 가서 블로그 꾸미기가 보였다. 무신사 후기(후기 메뉴)는 쿠팡 규칙(700자·한줄 요약)이라 무신사 칸에 안 맞았고 카드와 연결도 없었다.
- **실제 화면 확인**(회사 PC 크롬, 사용자가 Cloudflare 확인을 직접 통과한 탭에서 읽기만): 웹 `musinsa.com/mypage/myreview/write/experience/<주문옵션번호>`(앱 전용 아님). 별점, 만족도 2개(5단계: 착용감·품질/마감), '어떤 점이 좋았나요?' **200~500자**, 사진 5~10장(착용 1장, 직접 찍은 것만), 동의 체크 1개. 한줄 요약·체형 칸 없음. 미션: 상세 후기·**나만의 팁**, 마감 안 지키면 이후 당첨 제외, 후기 도용 적발 시 1년 차단. 당첨 탭 카드에 '26.12.07까지 후기 등록 필수'.
- 사용자 결정(추천안): 카드 주 버튼 [무신사 후기 쓰기], [블로그 글 쓰기]는 작은 링크로 남김 / 무상 제공 문구는 짧게 '체험단으로 제품을 제공받아 작성했어요.' / 결과 확인이 당첨 카드의 후기 마감 날짜를 읽어 저장.
- 반영(main):
  - 메인 `7e931a5`(계약 문서, **DB 0033 `trials.review_due_at`**, api.ts 공용 이름 `reviewApi.fromTrial`·`ReviewSurveyItem`·`survey`·`tip`).
  - 체험단 담당 `4d24919`(TrialOut `review_due_at`·`review`, 마감은 무신사 날짜 먼저, 결과 확인 모든 mode가 당첨 카드 `review_due`를 읽음(sync는 숫자가 같아도 당첨 탭을 엶), 카드 버튼, 홈 할 일).
  - 후기 담당 `df7e1cd`(`POST /api/reviews/from-trial/{id}`, 무신사 체험단 전용 첨삭 200~500자·제목 없음·만족도 풀이·팁·도용 금지, 무신사 칸 순서대로 보이는 화면·n/500·[무신사에서 열기]·[직접 등록했어요] → 체험단 posted).
  - 메인 `530b01d`(후기 화면 마감 계산을 체험단과 같은 함수로), `0102a9b`(상태 이름 '글 씀' → '후기 씀').
- 확인: 회사 PC 임시 앱(SQLite·fake AI, 포트 3100/8100)에서 카드 'D-10 12/7까지' → [무신사 후기 쓰기] → 입력 → 첨삭 → 결과 화면 → [직접 등록했어요] → 카드 '후기 씀'까지 눌러 봄. **실제 Codex 결과(길이·말투)는 아직** — 첫 실제 첨삭에서 300~450자인지 본다.
- 남은 것: 만족도 질문은 의류 기본값만(다른 종류 상품이면 무신사 화면 질문을 보고 추가). 이미 선정된 admin 카드의 무신사 마감은 다음 결과 확인(하루 한 번 자동 또는 수동)에서 채워진다. 연결기 지시문이 바뀌어 서버 반영 때 연결기 다시 켜짐(deploy.ps1).
- **상품 링크·상품명·옵션 기본값**(사용자 요청, 체험단 담당 `6798902`): 무신사 상품 이미지 주소 `goods_img/<날짜>/<상품 번호>/`에서 `https://www.musinsa.com/products/<번호>`를 만든다(`trials.schemas.musinsa_product_url`, 2026-11-27 크롬으로 7742885 확인). 결과 확인이 당첨 카드의 썸네일 주소(image_url)와 무신사가 정한 옵션을 읽어 체험단에 저장(옵션은 `options`를 실제 옵션으로 바꿈, 빈 값으로 안 덮음). [무신사 후기 쓰기]가 세 칸을 채우고, 이미 만든 후기는 열 때 빈 칸만 채운다. `first_option`이 '/'에서 자르지 않음('BLACK(39) / 055' 그대로). **이미 선정된 카드는 다음 결과 확인 뒤에 링크가 채워진다.**

## 6. 서버 노트북 11-27 오전: 4절·5절 반영과 확인
- **반영**: 10:24 `git pull`(876a173) 후 `deploy.ps1 -Force`(pull을 먼저 해서 새 커밋 없음 → -Force). DB `0033`, 백엔드·프런트 응답 OK, `/health` 200(Tailscale 주소), 연결기 다시 켬(Running). 이번엔 "백엔드=False" 오탐 없음.
- **4절-1 감시 메모리 기록**: 작업 'WSL 시작'이 저장소의 `scripts\server\watchdog.ps1`을 실행함(확인). `memory.log` 10:25:44부터 5분마다 줄이 생김, 첫 줄부터 `memory.warn`·`watchdog.log`에 **커밋 96% 경고**.
- **4절-2 측정(admin 결과 확인 #39 기준, 읽기만)**:
  | 시각 | Aside 프로세스 | Aside 작업 집합/개인 | 램 여유 | 커밋 | admin Aside 세션 |
  |---|---|---|---|---|---|
  | 10:2x 시작 전 | 23 | 2.9GB / 2.4GB | 1.9GB | 37.8/40.2GB | 0(내가 `aside profile list`로 만든 'Profile list' aborted 1개만) |
  | 10:26:57 도는 중 | 26 | 3.4GB / 2.7GB | 1.5GB | 38.2GB | 결과 확인=running |
  | 10:29:55 끝난 직후 | 23 | 2.9GB / 2.3GB | 1.8GB | 37.9GB | 결과 확인=**idle**(닫히지 않음) |
  | 10:40:05 10분 뒤 | 26 | 3.3GB / 2.5GB | 2.0GB | 38.1GB | 로그인 확인=idle, 결과 확인=idle |
  - Aside 메모리는 작업 뒤 다시 내려온다(작업당 +0.4GB쯤 올랐다 내려옴). 세션은 idle로 남아 쌓이지만(세션 목록 3개) 메모리는 크게 늘지 않음 → '정상 완료 세션 닫기'는 급하지 않다(하루 몇 번이라 남는 세션이 메모리를 쥐는지는 며칠 `memory.log`로 더 본다).
  - **진짜 문제는 Aside가 아님**: 커밋 38GB인데 모든 프로세스 개인 메모리 합 9.5GB(274개, vmmemWSL 2.3GB 포함) + 커널 풀 1.5GB(페이지 0.8·비페이지 0.7)뿐. **약 27GB가 어느 프로세스에도 안 잡힘**(공유 메모리 영역/예약만 된 커밋으로 보임). 페이지 파일(`D:\pagefile.sys` 28GB 할당)은 실제 0.6GB만 씀, 마지막 부팅 11-25 03:14(약 2일). 11-21처럼 커밋 한도에 닿으면 새 메모리를 못 받아 멈출 수 있다. 다음: Sysinternals RAMMap(설치 필요, 사용자 확인 후)으로 'Shareable/Page File Backed'를 보거나, 재부팅 직후부터 `memory.log`로 커밋이 하루에 얼마씩 느는지 본다.
- **4절-3·5절 확인(admin 결과 확인 → 당첨 카드 514 마감·사진 주소·옵션)**: **못 함, Cloudflare에 막힘.**
  - `start --mode incremental`은 "발표 완료된 신청이 없어요(가장 빠른 발표 11/30)"로 거절 → 숫자가 같아도 당첨 탭을 여는 `--mode sync`로 돌림.
  - #39(10:26) 실패: 응모 내역 주소가 Cloudflare '보안 확인 수행 중'에서 3분 넘게 안 넘어감. 10:30 사용자가 로그인 확인(#40) 통과 → #41(10:40) 다시 실패: 이번엔 **'사람인지 확인' 체크박스**. 우회하지 않음(Aside도 멈춤). 아침에도 같은 모양(#36 실패 → #37 로그인 확인 → #38 성공).
  - 카드 514는 그대로: `review_due_at` 비어 있음, `image_url` 비어 있음, `options`=110.
  - **다음**: 사용자가 서버 노트북의 admin Aside 브라우저에서 무신사 체험단 내역 페이지를 열어 체크박스를 직접 통과한 뒤, 화면 [차이만 맞추기] 또는 `docker compose exec -T backend python -m app.trials.checks start --username admin --mode sync`. 그 뒤 514의 세 칸 확인.
- **개발 PC에 넘길 것(고칠 것 후보)**:
  1. 하루 한 번 자동 결과 확인(incremental)은 발표 예정이 없으면 거절되므로, 이미 당첨된 카드의 무신사 마감·사진 주소는 **다음 발표일(admin 11/30)까지 안 채워진다**. 당첨 카드에 `review_due_at`이나 `image_url`이 비어 있으면 incremental도 당첨 탭만 읽도록 허용하는 안.
  2. Cloudflare 체크박스가 뜨면 결과 확인이 실패로만 끝난다. 메시지·메일에 "서버 Aside 브라우저에서 직접 확인 체크 후 다시"를 보이면 좋겠다.

## 7. 개발 PC(회사) 11-27 오후: 6절 받은 것
- **감시 메모리 기록에 '프로세스 밖' 추가**(메인): `memory.log` 줄에 `프로세스 밖 X(커널 풀 Y)`(= 커밋 사용 − 모든 프로세스 개인 메모리 − 커널 풀)와 `핸들 상위 3`을 더했다. 6절의 27GB가 언제 늘어나는지(어떤 작업·시각 뒤인지)와 핸들이 쌓이는 프로그램을 보려는 것. 성능 카운터는 Raw를 써서 0.34초(Formatted는 9.5초). PowerShell 5.1 파싱 오류 0.
- 6절 고칠 것 1·2 — 체험단 담당 `33b0826`: ① 무신사 선정·받음 카드에 `review_due_at`이나 goods_img `image_url`이 비면 발표 예정이 없어도 incremental(수동·하루 한 번)이 생기고, claim `win_only: true`로 Aside는 탭 숫자 + 당첨 탭만 읽는다(메시지 "당첨 카드 정보 확인: 당첨 N장 읽음 · 후기 마감 채움 a · 사진 주소 채움 b"). ② 사람 확인·Cloudflare에 막히면 지시문이 `blocked_reason: challenge`, 연결기가 `challenge: true`로 실패를 보내고 서버는 **로그인 상태를 바꾸지 않고** 안내 문구(`CHALLENGE_MESSAGE`)를 화면에 보이며 하루 한 번 메일. 예전 연결기의 login=false도 낱말(`CHALLENGE_RE`)로 가려낸다. **발견: 지금까지 Cloudflare에 막히면 무신사 로그인 풀림으로 처리돼 풀림 메일이 갔다**(아침 #36→#37 로그인 확인 흐름이 그것). 남은 것: [다시 로그인했어요] 확인 지시문은 아직 사람 확인을 로그인 안 됨으로 본다(trials-agent.md에 적음).

## 8. 개발 PC(회사) 11-27 저녁: 보안 확인에 막혀도 조르지 않기, 체크 한 번에 몰아 하기
- 7절까지 push(`853ed7e`). 그 뒤 사용자 말: "매번 직접 체크해야 하면 자동으로 할 이유가 없다." 메인이 제안한 1·2번을 하기로 했다(3번 휴대폰 원격 접속은 보류).
- 체험단 담당 `0a47cdd`, 메인 합침 `a9f136f`:
  - **막힘 판정**(`backend/app/trials/blocked.py`, DB 변경 없음): 그 계정 무신사 작업(결과 확인 모든 trigger·고르기) 중 보안 확인 실패(`result.challenge`) 뒤에 성공한 작업이 없으면 막힘이다. 성공은 결과 확인 done, 고르기 done, 로그인 확인 로그인됨이다. `GET /api/trials/checks/login`·`/api/trials/daily`에 `challenge_blocked`·`challenge_since`가 있다.
  - **1번 조르지 않기**: 막힌 동안 자동 결과 확인과 자동 고르기를 만들지 않는다. 보안 확인으로 실패한 고르기는 1시간 재시도도 없다. 메일은 막힘이 시작될 때 한 통(제목 '체험단 · 무신사 보안 확인에 막혀 자동 확인을 쉬어요')이고, 예전 하루 한 번 메일과 고르기 실패 알림은 이것으로 바꿨다. 체험단 화면에 회색 안내 띠가 생긴다. 홈 할 일은 '발표 완료 N개 · 당첨 알림 확인'과 [선정됐어요] 안내로 바뀐다.
  - **2번 몰아 하기**: 띠의 [체크 통과했어요]는 로그인 확인 작업(1분, 읽기만)을 쓴다. 로그인됨이면 막힘이 풀리고, 다음 claim에서 고르기(오늘 성공한 것이 없을 때) → 결과 확인(대상이 있을 때)을 24시간·9시를 기다리지 않고 바로 만든다(메시지 '확인됐어요. 밀린 일을 이어서 돌려요: 고르기 · 결과 확인'). 다시 막히면 뒤 작업은 생기지 않는다.
  - **남은 구멍 메움**: 로그인 확인 지시문이 보안 확인을 구분한다(`logged_in: null, challenge: true` → 로그인 풀림 아님, 메일 없음, '아직 보안 확인 화면이에요…'). 고르기 지시문도 보안 확인이면 아무것도 누르지 않고 `blocked_reason: challenge`로 멈춘다.
  - 후기 줄에는 무신사 Aside 작업이 없어 같은 막힘에 걸릴 곳이 없다(후기 등록은 사람이 함).
- 확인: 백엔드 전체 테스트 1114개 통과(1 skip), `tsc --noEmit` 통과. **실제 Aside로는 아직 안 돌려 봄.**
- **서버 노트북이 할 일**: `git pull` 후 `deploy.ps1`(연결기 지시문 바뀜, DB 변화 없음). 지금 admin이 막힌 상태면 체험단 화면에 회색 띠가 보인다. 사용자가 서버 Aside 브라우저에서 무신사 체험단 내역의 체크를 통과한 뒤 [체크 통과했어요]를 누르고 다음을 본다.
  1. 로그인 확인이 '확인됐어요. 밀린 일을 이어서 돌려요…'로 끝나는지
  2. 이어서 고르기·결과 확인이 연달아 도는지
  3. 카드 514의 후기 마감과 사진 주소가 채워지는지
  - 결과를 이 절에 적고 push한다. 7절의 `memory.log` '프로세스 밖'·'핸들 상위' 확인도 같이 한다.

### 8절 서버 확인(11-27 17시~, 서버 노트북)
- **반영**: 16:58 `git pull`(a9d0976) 후 `deploy.ps1 -Force`. "백엔드=False" 오탐 재발(8000 응답 없음 → backend 재시작 후에도 표시), 직접 확인하니 `/health` 200(127.0.0.1·Tailscale 주소), 연결기 Running.
- **막힘 판정 동작**: 반영 직후 16:59 하루 한 번 결과 확인(#43, daily incremental)이 보안 확인 체크박스에 막혀 실패. 새 안내 문구("서버 노트북의 Aside 브라우저… [체크 통과했어요]")가 나오고 `blocked.view(admin)` = `challenge_blocked: True, since 17:01`. seul은 막힘 아님.
- **[체크 통과했어요] 뒤 흐름(1·2)과 카드 514(3)**: **아직 못 봄.** 17:03~18:05 한 시간 기다렸지만 사용자가 서버 Aside 브라우저에서 체크를 통과하지 못함(회사에서 원격이라). 514는 그대로(`review_due_at`·`image_url` 빈 값, `options` 110). 다음 세션: 사용자가 체크 통과 → [체크 통과했어요]를 누른 뒤 admin `trial_checks`(id>43)·`trial_picks`·514 세 칸을 본다.
- **7절 memory.log**: 17:00:46 줄부터 `프로세스 밖 29.4GB(커널 풀 1.5GB)`·`핸들 상위: Aside 237767, svchost 31865, dllhost 6501`이 찍힘(정상).
  - **새 단서**: 핸들 23만 개 중 **229,003개가 Aside 메인 프로세스 1개**(pid 19732, 11-25 03:15 부팅 때부터 계속 켜짐, 개인 메모리는 207MB). 다른 Aside 프로세스는 400~1,100개. 핸들(공유 메모리 영역 등)이 쌓이는 게 '프로세스 밖' 29GB·커밋 97%의 원인일 가능성이 크다(확인 전). 확인 방법: Aside를 한 번 껐다 켠 뒤(사용자가 직접, 로그인 유지 확인) `memory.log`에서 '프로세스 밖'과 Aside 핸들이 같이 내려가는지 본다. 내려가면 Aside 쪽 누수 → 연결기가 정상 완료 세션도 닫기(6절) 또는 Aside에 알림, 임시로 주기적 Aside 재시작 검토.

## 9. 서버 노트북 11-29 밤: 사용자 지시로 서버에서 바로 고치고 반영
- **휴대폰 가게 이름 입력 중 키패드 사라짐** — `441336f`. 원인: `DecorFields`의 가게 정보·별점 묶음 펼침이 값에 묶여(`open={hasStore…}`) 한글 키보드가 조합 중 칸을 잠깐 비우면 묶음이 접혀 입력 칸이 사라졌다. 이제 값이 생기면 열기만, 닫기는 사용자만. 휴대폰 재확인은 사용자가.
- **블로그 초안 맞춤법·표현 검토** — 계약 `docs/tasks/proofread.md`, **DB 0034 `post_proofreads`**. 글 화면 [검토 받기] → 워커(Codex, 사진 없이)가 '원래 → 제안, 이유, 종류(맞춤법·띄어쓰기·표현·추천)'만 돌려주고, 고른 것만 그 자리에 반영(버전 기록 '검토 반영 전'). 글 상태·수정 시각은 검토로 안 바뀜. 서버에서 고친 부분 테스트만(`test_proofread` 7 + 관련 86 통과, tsc 통과). **개발 PC에서 전체 테스트 한 번, 실제 Codex 제안 품질은 첫 사용 때 확인.**
- **서버 WMI 멈춤**: 22시쯤 `Get-CimInstance`(Win32_Process·OperatingSystem)가 끝나지 않음. 그 때문에 `deploy.ps1`이 10분 넘게 멈추고(작업 확인 전 단계), 감시 작업의 `memory.log`도 11-29 03:20 뒤로 끊김. 그래서 이번 반영은 `docker compose up -d --build …`를 WSL에서 직접 했다(연결기 코드는 안 바뀜). 03:20 줄 기준 커밋 46%·'프로세스 밖' 1.7GB·Aside 핸들 8천으로 11-27의 23만 개에서 내려와 있었다(그사이 Aside 또는 PC 재시작으로 보임). **다음: 재부팅으로 WMI가 풀리는지, 감시 작업이 WMI에 막히지 않게 시간 제한을 둘지(개발 PC).**

## 10. 개발 PC(회사) 12-02: 리팩토링 점검과 1단계(먼저 고칠 것)
- 사용자 요청: "써봄 처음부터 끝까지 리팩토링 필요한 부분 찾아서 알려줘" → 다섯 영역 점검, 결과는 `docs/audit/refactor-2026-12-02.md`(먼저 고칠 것 12개, 구조 정리 9갈래, 손대지 말 것, 권하는 순서). 이어서 "자리 비우는 동안 작업 진행해줘" → 1단계를 했다.
- 9절의 '개발 PC에서 전체 테스트 한 번': 12-02 아침 1121 통과(검토 기능 포함).
- **1단계에서 고친 것**(번호는 점검 문서 1절)
  | # | 무엇 | 커밋 |
  |---|---|---|
  | 1 | 서버 감시가 WMI에서 멈추면 전체가 멈춤 → 메모리 기록은 따로 띄워 30초 제한, wsl·docker 호출 시간 제한, 연결기 작업은 COM으로 확인 | `1d3bc62` |
  | 2·3·7 | 배포: 단계별 시간 제한, 응답 확인은 연결기 주소 먼저('백엔드=False' 오탐), 진행 중 작업은 `python -m app.ops busy`, DB 변경 전 덤프 | `65adbdd` |
  | 4 | 워커: 준비·저장 단계 예외로 글·검토·모음이 '작성 중'에 갇힘 → 실패로 닫기, 빈 차례에 갇힌 것 되돌리기 | `e976567` |
  | 5 | 후기 첨삭: 취소 뒤 입력을 바꿔 다시 요청하면 옛 결과가 저장됨 → 입력 전체를 비교해 버리고 다시 첨삭 | `1f3d864` |
  | 6 | 체험단: 아무것도 못 읽은 결과는 실패로 닫기(막힘이 안 풀림), 연결기 보안 확인 판정 한 함수, 고르기 지시문 모순 고침 | `bcd26af` |
  | 9 | 대표 이미지·카드 그림 만들기는 한 번에 하나만 | `e16b3b8` |
  | 10 | 틀린 문서 안내(CLAUDE.md, docker-compose.yml 머리말, agent-rules) | `e36e3e1` |
  | 11 | 검토 반영 뒤 [되돌리기]가 검토 반영 전 글로 가게 | `6c17398` |
  | 12 | 로그인 상태 알림은 commit 뒤에 보내기, 로그에 service·state 남기기 | `f1cdb49` |
- **안 한 것 — 8번(버전 고정)**: 지금 서버가 쓰는 버전 그대로 잠가야 해서 서버 정보가 먼저 필요하다. Dockerfile을 먼저 바꾸면 서버가 그 순간의 최신 패키지를 다시 받는다. 아래 '서버 노트북이 할 일' 5번을 받은 뒤 개발 PC에서 Dockerfile을 바꾼다.
- 확인: 백엔드 전체 테스트 1144개 통과(1 skip), `tsc --noEmit` 통과. PowerShell 5.1 파싱 오류 0. 감시의 시간 제한 실행(`Invoke-Limited`)·`-MemoryOnly`·작업 스케줄러 COM, 배포의 `Invoke-Timed`·`Invoke-Wsl`·컨테이너 상태·프로세스 조회는 회사 PC에서 읽기 전용 명령으로 시험했다. **감시와 배포 스크립트를 처음부터 끝까지 돌려 본 것은 아니다(서버 전용).**
- 알아 둘 것
  - 열려 있는 체험단이 정말 0개인 날의 자동 고르기도 '아무것도 못 읽음' 실패로 닫힌다(1시간 뒤 한 번 재시도).
  - 후기 첨삭 중에 다른 구매자 리뷰나 문체 샘플이 바뀌면 그 결과를 버리고 한 번 더 첨삭한다.
  - 직접 고치기(PATCH)는 버전 기록만 남기고 [되돌리기]용 `prev_*`는 남기지 않는다(예전부터, 이번에 안 바꿈).
  - `test_decor` 3개가 `test_proofread` 뒤에 오도록 순서를 바꿔 돌리면 실패한다(예전부터 있던 순서 의존, 기본 순서는 통과). 점검 문서 2절 8번(테스트 틀)에서 다룬다.
- **서버 노트북이 할 일**
  1. 먼저 감시가 살아 있는지 본다(읽기만): `schtasks /query /tn "WSL 시작" /v /fo list`의 상태와 마지막 실행 시각, `%LOCALAPPDATA%\blog-auto\memory.log` 마지막 줄 시각. 11-29부터 멈춘 회차가 '실행 중'으로 남아 있으면 `schtasks /end /tn "WSL 시작"`으로 끝낸다(다음 회차부터 새 스크립트가 돈다).
  2. `git pull` 후 `deploy.ps1`. 이번 회차는 예전 `deploy.ps1`이 돈다(스크립트는 시작할 때 통째로 읽힌다). 연결기 지시문·판정이 바뀌어 연결기가 다시 켜진다. DB 변화 없음.
  3. 감시 작업의 실행 시간 제한을 5분으로: `$t = Get-ScheduledTask -TaskName 'WSL 시작'; $t.Settings.ExecutionTimeLimit = 'PT5M'; Set-ScheduledTask -InputObject $t`(WMI가 응답할 때. 응답이 없으면 재부팅 뒤에).
  4. 5~10분 뒤 확인: `memory.log`에 새 줄이 5분마다 생기는지, `watchdog.log`에 'N초 넘겨 끝냄'·'메모리 기록이 30초 안에 끝나지 않아 건너뜀'이 있는지(있으면 그대로 적는다).
  5. 버전 고정 준비(읽기만, 저장소에 파일 하나 추가): `docker compose exec -T backend pip freeze > backend/requirements.lock`과 `docker compose exec -T worker codex --version` 결과를 남긴다. `requirements.lock`은 커밋하고 Codex 버전은 이 절에 적는다. 이 파일은 아직 아무 데서도 읽지 않는다.
  6. 다음 반영부터는 새 `deploy.ps1`이 돈다. 그때 요약이 '백엔드 응답 OK(100.x…)'처럼 주소와 함께 나오는지, 멈추는 단계가 없는지 본다. 시험 삼아 `-Force`로 한 번 돌려 봐도 된다(진행 중 작업이 없을 때).
  7. 8절의 [체크 통과했어요] 흐름과 카드 514 확인은 그대로 남아 있다(사용자가 서버 Aside에서 체크를 통과해야 함).
- **다음(개발 PC)**: 점검 문서 4절 순서대로 2단계(연결기 공통 코드 옮기기, 테스트 틀) → 3단계(큰 파일 나누기, 기능 브랜치를 모두 합친 직후).

## 11. 개발 PC(회사) 12-02 이어서: 리팩토링 2·3단계(공통 모듈, 큰 파일 나누기)
- 10절(1단계) 뒤에 같은 날 이어서 했다. **모두 옮기기만 했고 동작은 그대로다.** 경로 주소·응답(OpenAPI 경로 106개·메서드 130개 동일), Aside 지시문, 카드 그림(80묶음 해시 동일)은 바뀌지 않았다. DB 변화 없음.
- 한 것
  | 무엇 | 새 위치 | 커밋 |
  |---|---|---|
  | 연결기 공통(인증·연결 상태·주인 프로필·경로 목록) | `app/agent_common.py`(꺼 둔 웹 신청 모듈 `executions.py`에서 옮김) | `67d0931` |
  | 시간 도우미(now·as_utc·kst_date·KST) | `app/timeutil.py`(모듈마다 따로 있던 같은 함수) | `67d0931` |
  | 연결기 경로 인증 | 연결기 라우터 4개에 라우터 단위 인증, `tests/test_agent_auth.py`가 모든 연결기 경로(24개)가 인증 없이 401인지 확인 | `67d0931` |
  | 프런트 `lib/api.ts`(1407줄) | `lib/api/{core,posts,collections,trials,account,reviews}.ts`. 화면은 그대로 `@/lib/api` | `b0714fc`, `95404b0` |
  | `cards.py`(2162줄) | `app/cards/` 패키지(`common`·스타일별 5개·`render`). 느린 조합 테스트 11개에 `slow` 표시(`backend/pytest.ini`) | `9ec00ad` |
  | `reviews.py`·`review_agent.py` | `app/reviews/` 패키지(`api`·`agent_api`·`syncs`·`syncs_api`·`daily`·`coupang`·`polishing`·`clock`). `app/review_agent.py`는 다시 내보내기만 | `7696e00` |
  | `trials/checks.py`(1351줄) | `checks.py`(라우터·로그인 확인·관리 명령) + `history_match.py`·`check_report.py`·`check_schedule.py`·`check_common.py` | `eaa625b` |
  | `routes.py`(1582줄) | `routes_common.py`·`posts_api.py`·`style_api.py`·`collections_api.py`. `routes.py`는 묶기만 | `d329c1b` |
  | 테스트 기본값 | `TRIAL_WEB_APPLY` 기본을 운영과 같게 꺼짐으로. 웹 신청 테스트만 `web_apply_on` fixture로 켬 | `eaa625b` |
- 확인: 합친 main에서 백엔드 전체 테스트 1170개 통과(1 skip, 약 11분), `tsc --noEmit` 통과, `next build` 통과(api 나눌 때). 평소에는 `-m "not slow"`로 카드 조합 테스트를 빼고 돌릴 수 있다(카드 테스트 시간 약 83% 줄어듦). main에 합치기 전에는 전체를 돌린다.
- 예전 import 경로는 그대로 동작한다(`from app.routes import …`, `from app import reviews`, `app.review_agent`, `from app.cards import …`, `checks.*`). 테스트가 바꿔 끼우는 대상만 실제로 부르는 모듈로 옮겼다. 가짜 시각을 넣는 곳은 `timeutil.py` 맨 위에 적었다.
- 문서: `CLAUDE.md` 구조 절, `.claude/agent-rules.md` 담당 표를 새 파일 이름으로 고쳤다.
- **서버 노트북**: 10절의 할 일에 더해, 이번 반영은 백엔드·워커가 다시 빌드된다(파일 이동이 많음). 반영 뒤 화면 몇 곳(글 목록, 카드뉴스 모음, 체험단, 후기)이 열리는지와 워커 상태가 '대기 중'인지 본다.
- **남은 것**(`docs/audit/refactor-2026-12-02.md` 2절, 번호는 그 문서)
  - 1번 나머지: 작업 맡기(claim)·주인 확인·멈춘 작업 정리 뼈대 공용화, 가짜 시각을 한 곳에서 넣기.
  - 2번 나머지: `worker.py`(작업 틀 4벌) 나누기.
  - 3번: 후기 규칙 표를 서버가 내려주기, 연결기·서버 상한 짝 테스트, 응모 내역 매칭 기준 통일, 자동 작업 조건 한 곳으로.
  - 4번: 연결기 스크립트 공용 뼈대(`scripts/aside_common.py`), 지시문 파일 분리와 버전 보고, 연결기 재시작 때 고르기·결과 확인 정리.
  - 5번: 카드·대표 이미지 공통 그리기 모듈(먼저 기준 그림 테스트).
  - 7번: 화면 다시 읽기 훅 통일, 큰 화면 세 개, `globals.css` 두 겹, 메모 입력 칸.
  - 8번 나머지: `client`·`jpeg` 공용 fixture(31개 파일에 복사), `test_decor` 순서 의존.
  - 9번: 문서 구조(`docs/STATUS.md` 한 쪽, 옛 인계 기록 보관). **사용자가 정할 일이라 손대지 않았다.**
  - 1절 8번: 버전 고정(10절 '서버 노트북이 할 일' 5번을 받은 뒤).
  - 워커가 옮기다 본 작은 것: `routes_common._as_utc`와 `timeutil.as_utc` 겹침, `_render_cover` 안의 원자적 쓰기 한 벌 더, `_photo_file`과 `_card_photo`가 거의 같음, 코드 주석의 옛 파일 이름(`routes.xxx`), `cards/common.py`로 간 `_mg_` 이름들.

## 12. 12-02 오후: CI/CD 구성 중(infra 세션), 감시는 infra로 옮겨짐, push는 기다림
- 사용자: "지금 써봄 cicd 구성 중이야. 구성 다 되고 알려 줄게." → **10·11절의 로컬 커밋(origin보다 29개 앞섬)은 push하지 않고 기다린다.** 알려 주면 origin을 먼저 받아 합친 뒤 올린다. CD가 main push에 배포를 걸면 한 번에 반영되므로 순서는 사용자·infra 세션과 정한다.
- 회사 PC의 다른 Claude 세션 '인프라 서버(회사)'(infra 저장소)가 써봄 자동 배포 틀(`ci-cd/templates/blog-auto/`의 ci.yml·deploy.yml·README)을 만들고 있다. 써봄 저장소는 그쪽에서 고치지 않고, 끝나면 넣을 파일과 써봄 쪽에 필요한 수정을 이 세션으로 알려 주기로 했다.
- 이 세션이 infra 세션에 알려 준 것: 테스트 명령(전체 약 11분, `-m "not slow"`), 바뀐 파일 위치, 새 `deploy.ps1` 동작, `python -m app.ops busy`의 출력 형식(숫자 한 줄)과 컨테이너가 꺼져 있을 때 동작, 연결기 재시작은 작업을 멈추면 Job Object로 python도 같이 꺼지므로 프로세스 목록이 필요 없다는 것.
- **감시가 infra로 옮겨졌다**(infra 세션이 알려 줌, 이 세션은 노트북을 직접 보지 못함): 12-02 오후 사용자가 노트북에서 실행. "WSL 시작" 작업(써봄 `watchdog.ps1`)은 꺼 두었고 infra `laptop/watchdog`의 작업 두 개가 돈다(`docs/SERVER_SETUP.md` 10절). 그래서
  - 10절 '서버 노트북이 할 일' 1번(감시가 살아 있는지), 3번(실행 시간 제한 5분), 4번(memory.log 확인)은 **써봄 작업 기준으로는 필요 없어졌다**. 감시 기록은 `%LOCALAPPDATA%\infra-watchdog\`에서 본다.
  - 10절에서 고친 써봄 `watchdog.ps1`은 지금 노트북에서 돌지 않는다. 되돌릴 때 쓰려고 남겨 둔다.
- **infra 세션에 알린 위험**: infra watchdog이 써봄 8000을 127.0.0.1로 확인한다고 한다. 이 노트북은 Aside가 일하는 동안 루프백이 거부·끊긴 기록이 있다(인계 기록 15의 4절: 루프백 0/25, Tailscale 25/25). 루프백 실패만 보고 컨테이너나 WSL을 다시 켜면 멀쩡한 앱을 끊을 수 있어, Tailscale 주소(`.env`의 `TRIAL_AGENT_API_BASE`)를 먼저 보고 컨테이너 healthcheck도 같이 보라고 권했다. 반영됐는지는 infra 세션의 답을 받아 적는다.
  - **infra 세션의 답(12-02 저녁)**: infra `laptop/watchdog`을 고쳤다(infra main `e5b85cd`). 써봄 health는 Tailscale 주소 먼저, 그다음 127.0.0.1을 보고 **하나라도 200이면 정상**이다. 둘 다 3분 연속 실패하고 WSL 안에서는 200일 때만 WSL을 다시 켠다(진행 중 작업을 최대 30분 기다린 뒤). 진행 중 작업 수는 `python -m app.ops busy` 먼저, 숫자가 없으면 SQL(`starting`·`running`).
  - **아직 노트북에는 적용되지 않았다**: infra가 push한 뒤 사용자가 노트북에서 infra 저장소를 `git pull`해야 한다. 그때까지는 고치기 전 버전(127.0.0.1만 봄)이 돈다.
  - Tailscale 주소는 infra `laptop/config.cmd`에 따로 적혀 있다. 써봄 `.env`의 `TRIAL_AGENT_API_BASE` 주소가 바뀌면 infra에도 알린다.
- 운영 상태 확인(12-02 15시경, 운영 앱의 상태 API를 읽기만 함): 백엔드·DB 정상, 워커 대기 중, Codex 로그인 정상(마지막 성공 11-29 21:54), 무신사 정상, 쿠팡은 확인한 적 없음. 풀린 서비스 없음.

## 13. 12-02 저녁: 자동 시험·배포(GitHub Actions) 준비, 커밋 규칙
- 10~12절의 커밋 31개는 사용자 지시("push 해")로 올렸다(origin/main `10b2eb8`). 올릴 때 워크플로가 없어 자동으로 돈 것은 없고, 서버 노트북에는 아직 반영되지 않았다.
- **커밋 규칙**(사용자 요청, infra 저장소와 같은 규칙): 제목 `종류(영역): 한 일`. 규칙은 `.claude/agent-rules.md`의 "커밋·브랜치 규칙", 훅은 `.githooks/commit-msg`(PC마다 한 번 `git config core.hooksPath .githooks`). 지난 커밋은 고치지 않는다.
- **자동 시험·배포 준비**(infra 세션이 만든 틀을 받아 넣음. 약속 전체는 infra `ci-cd/templates/blog-auto/README.md`)
  | 무엇 | 커밋 |
  |---|---|
  | `.github/workflows/ci.yml`·`deploy.yml`(틀 그대로) | `5b7bda7` |
  | 연결기가 시작할 때 `C:\ProgramData\infra-deploy\sseobom-agent.pid`에 PID 쓰기(폴더가 있을 때만). 배포가 연결기를 껐다 켠 뒤 새 연결기가 떴는지 이 파일로 확인 | `846becf` |
  | `docs/SERVER_SETUP.md` 10절: push하면 자동 시험 뒤 자동 반영, `deploy.ps1`은 비상용 | `4b8522b` |
- **이 커밋들은 아직 push하지 않았다.** 사용자가 노트북에 써봄 러너(`sseobom-laptop`)를 등록하고 GitHub 설정·비밀값 `INFRA_READ_TOKEN`을 넣었다고 알려 준 뒤에 올린다(러너 없이 올리면 배포 작업이 러너를 기다리며 걸려 있다).
  - 올리면 CI가 돌고, 통과하면 Deploy가 서버에 **31개 + 이번 커밋을 한 번에** 반영한다(infra 세션이 전한 사용자 결정: 조심스러운 순서 말고 바로 반영).
  - 첫 반영에서 정상인 것: 서버에 아직 `app.ops`가 없어 진행 중 작업을 infra `busy-count.sh`로 센다. 떠 있던 옛 연결기는 PID 파일이 없고, 새로 뜬 연결기가 PID를 쓰면 통과한다. 이번 반영에는 DB 변경이 없어 덤프는 생기지 않는다.
  - 반영 뒤 볼 것: Actions의 Deploy 요약, 화면 몇 곳(글 목록·카드뉴스·체험단·후기), 워커 상태, 연결기 기록(`%LOCALAPPDATA%\blog-auto\trial-agent\connector.log`).
- 확인 못 한 것: 워크플로와 배포 스크립트는 실제 노트북 러너에서 한 번도 돌지 않았다(infra 쪽은 가짜 저장소·가짜 명령으로만 시험). PID 파일 쓰기도 서버 실물에서는 아직이다.
- 남은 문서 일: `CLAUDE.md` 맨 위의 "서버에서는 deploy.ps1로 반영만 한다"는 자동 배포가 실제로 돈 것을 확인하고 사용자에게 물은 뒤 고친다.

## 14. 12-02 16시: 첫 자동 배포가 실패하고 운영이 약 25분 내려감(C 드라이브 가득), 복구
- 16:03 사용자 확인("push해")으로 13절의 커밋을 올림(origin/main `359eef2`). CI 1번은 성공(백엔드 테스트 4분 44초, 프런트 타입 검사 15초).
- 16:08 Deploy 1번 시작 → 진행 중 작업 없음 확인 → 받기 끝(운영 폴더는 `359eef2`) → **`docker compose up -d --build` 도중** 16:21 "러너와 연결이 끊김"으로 실패. 같은 때부터 운영 주소가 Cloudflare 터널 오류(1033), 루다도 같이 내려감.
- **원인**(infra 세션이 노트북에서 확인): **C 드라이브가 0바이트**가 됐다(117GB). WSL 디스크(`ext4.vhdx`, 약 31GB)가 C에 있었고 빌드 중 가득 찼다. 그래서 WSL이 내려가고 다시 켜지지도 않았다(`Wsl/Service/CreateInstance/E_FAIL`, 오류 코드 6, 단계 2). C의 나머지 86GB를 무엇이 차지하는지는 아직 모른다.
- **복구**(사용자가 노트북에서, infra 세션 안내): vhdx를 `D:\wsl-backup\ext4.vhdx`에 복사 → `wsl --manage Ubuntu --move D:\wsl\Ubuntu`로 WSL 디스크를 D로 옮김 → 16:44 WSL 정상, 컨테이너는 저절로 올라옴. 16:46 운영 주소 정상(백엔드·DB·워커, 로그인 상태 기록 그대로).
- **지금 운영 상태**: 컨테이너는 **이틀 전에 만든 옛 이미지**로 떠 있다(새 빌드는 끝나지 못함). 운영 폴더는 새 커밋이라 연결기 스크립트 파일은 새것이지만, 연결기 프로세스는 다시 켜지지 않아 옛 코드로 돈다. 16:50에 연결기는 백엔드에 붙지 않은 상태(`connected: false`)였고 infra 세션에 확인을 부탁했다.
- **다음 빌드는 아직 하지 않는다.** 문서만 바뀐 push는 빌드를 일으키지 않으므로(바뀐 경로 규칙), 36커밋의 빌드는 Actions의 Deploy를 `force`로 손으로 돌려야 한다. infra 세션이 C 드라이브를 무엇이 채웠는지 확인하고, 한 서비스씩 빌드하고 빌드 전에 디스크 여유를 확인하도록 틀을 고친 뒤 사용자 승인을 받아 알려 주기로 했다. 그때까지 써봄은 push하지 않는다.
- 배운 것
  - 이번 36커밋은 `requirements.txt`·Dockerfile·`package.json`을 바꾸지 않았는데도 빌드가 13분 넘게 끝나지 않았다. 디스크가 차서 멈춘 것으로 보인다.
  - 로그인하지 않은 요청으로는 운영이 살아 있는지 알 수 없다. 터널이 죽어도 Cloudflare Access가 302를 준다. 로그인된 브라우저로 봐야 한다.
  - 서버 문서에 적을 것: WSL 디스크 위치는 이제 `D:\wsl\Ubuntu`, 복사본은 `D:\wsl-backup\ext4.vhdx`(12-02 16:33 시점). 이 폴더들은 지우지 않는다.
- admin 계정은 12-02 08:30부터 무신사 보안 확인 막힘 상태다(자동 고르기·결과 확인 쉼). 8절의 [체크 통과했어요] 확인은 그대로 남아 있다.

## 15. 12-02 17시: 고친 배포 틀을 올리고 다시 배포(진행 중에 이 세션이 끝날 수 있음)
- infra 세션이 배포 틀을 고쳤다(infra `4944633`): 받기 전 디스크 여유 확인(우분투 10GB, C 10GB, D 20GB. 모자라면 아무것도 바꾸지 않음), 빌드는 backend → worker → frontend 한 서비스씩 하고 전부 된 뒤에만 `docker compose up -d --no-build`, 성공 기록(`refs/infra-deploy/last-ok`)이 없으면 한 번은 바뀐 파일과 상관없이 빌드·연결기 재시작.
- 써봄: 새 `deploy.yml`을 틀 그대로 넣어 `[skip ci]`로 올림(사용자가 이 세션에서 직접 확인. origin/main `928fe58`). 올린 것만으로는 아무것도 돌지 않았다.
- 17:20 infra 세션이 Deploy 2번을 `dry_run`으로 돌림 → **성공**(30초, 실제로는 아무것도 안 바꿈). 이어서 Deploy 3번(실제 반영)을 infra 세션이 손으로 돌릴 예정이다. 사용자는 퇴근했고, 배포가 끝나면 infra 세션이 회사 PC를 끈다고 했다(이 세션도 같이 끝난다).
- 16:50쯤 연결기가 백엔드에 붙지 않아 사용자가 노트북에서 작업을 껐다 켰다(16:48:58 "연결기 시작"). 그 뒤 `connected: true` 확인. 지금 연결기는 새 코드(`359eef2`), 백엔드·워커·프런트는 옛 이미지인데 주고받는 주소·칸이 같아 문제없다.
- **다음 세션이 먼저 볼 것**
  1. GitHub Actions에서 Deploy 3번(또는 그 뒤)이 성공했는지. 성공했으면 운영이 36커밋이 든 새 이미지로 돈다.
  2. 운영 앱의 `/api/status`(백엔드·DB·워커), `/api/trials/checks/login`의 `connected`. **로그인된 브라우저로 본다**(로그인 없는 요청은 터널이 죽어도 302).
  3. 실패했으면 infra 저장소 `ci-cd/templates/blog-auto/README.md`의 "실패했을 때"와 infra 인계 기록을 본다. 빌드가 실패해도 떠 있던 컨테이너는 그대로 두게 돼 있다.
  4. 성공을 확인한 뒤 사용자에게 물어 `CLAUDE.md` 맨 위의 "서버에서는 deploy.ps1로 반영만 한다"를 자동 배포 기준으로 고친다.
- 그 밖에 남은 것: 1절 8번 버전 고정(서버의 `pip freeze`·Codex 버전이 필요), 11절의 남은 리팩토링, 8절의 [체크 통과했어요] 확인(admin은 12-02 08:30부터 보안 확인 막힘), C 드라이브를 무엇이 채웠는지(infra 세션이 확인 중).
- 이 절은 로컬 커밋만 했다. push는 사용자에게 물은 뒤에 한다(올릴 때 문서만이면 `[skip ci]`).
- **17:22~17:25 Deploy 3번(실제 반영) 성공**(2분 36초, run 46840659710). 이 세션이 배포 중과 직후에 로그인된 브라우저로 본 것: 17:22·17:25 `/api/status` 정상(백엔드·DB·워커 대기 중), 17:26 `/api/trials/checks/login`의 `connected: true`, `/api/home/cards` 정상 응답. 이번에는 운영 주소가 끊기지 않았다. 빌드 기록의 자세한 내용(서비스별 빌드, 연결기 새 PID)은 infra 세션이 본다.
  - 이로써 10~13절의 변경(리팩토링 1~3단계, 연결기 PID 파일, 자동 배포)이 운영에 반영됐다. 위 '다음 세션이 먼저 볼 것' 1·2번은 확인됐고 4번(`CLAUDE.md` 맨 위 문장)이 남았다.
  - infra 세션이 본 Deploy 3번 기록(infra `d708026`에 적음): 받기 `359eef2 → 928fe58` → backend·worker·frontend 차례로 빌드(전체 2분쯤) → 17:24:40 WSL 안과 Windows 쪽 응답 확인 통과 → 옛 연결기 PID 19644를 작업 끝내기로 끄고 17:24:49 "새 연결기 PID 11416", "연결기: 다시 켬" → "성공 기록: 928fe58 (refs/infra-deploy/last-ok)". 경고 0개. PID 파일 방식이 실제 노트북에서 처음 확인됐다.
  - 다음부터는 `[skip ci]` 없이 push하면 CI 뒤 자동으로 반영되고, 성공 기록 커밋부터 바뀐 파일을 센다.

## 16. 개발 PC(회사) 12-03: 문서 반영, 리팩토링 4단계
- 아침 운영 확인(로그인된 브라우저, 08:18): 백엔드·DB·워커 정상. Actions는 12-02의 Deploy 3번 뒤로 새 실행 없음.
- 사용자: "진행해줘", "무신사 보안확인은 보류" → 8절의 [체크 통과했어요] 확인은 보류. admin은 12-02 08:30부터 보안 확인 막힘 그대로다(자동 고르기·결과 확인 쉼).
- `CLAUDE.md` 맨 위를 자동 배포 기준으로 고치고(push가 곧 운영 반영, 사용자에게 직접 묻고 올림, 문서만이면 `[skip ci]`), `docs/SERVER_SETUP.md`에 WSL 디스크 위치(`D:\wsl\Ubuntu`, 복사본 `D:\wsl-backup\ext4.vhdx`)를 적어 15절과 함께 올림(origin/main `6cc863d`, `[skip ci]`).
- **4단계**(점검 문서 2절의 남은 것 중 일부, 기능 워커 넷)
  | 영역 | 무엇 | 커밋 |
  |---|---|---|
  | 체험단 | 기록 쓰기 실패(디스크 가득)로 연결기의 줄 스레드가 죽어 프로세스만 남던 문제: 기록 실패는 무시, 줄 스레드가 죽으면 코드 1로 끝나 실행기가 다시 켬, 기록 줄마다 시각 | `686ad78` |
  | 체험단 | 실행기(`run_trial_agent.ps1`)가 기록 쓰기·연결기 띄우기 실패로 끝나지 않게 | `ccb61e5` |
  | 체험단 | 서버·연결기 상한·문구 짝 테스트(어긋난 값 없음), 자동 고르기·확인의 계정 조건 한 함수로(동작 같음) | `11e7193`, `f8cb67d` |
  | 후기 | 쇼핑몰·종류별 규칙 표(`reviews/rules.py`)를 서버가 내려주고 프런트의 숫자·분기를 없앰. 첨삭 지시문은 고정 파일 16개와 3600가지 입력 대조로 그대로임을 확인 | `fc01b07`, `6e8c296`, `a905d85` |
  | 후기 | 자동 가져오기 조건·만들기 한 곳으로, 후기 응답에 `can_edit`·`can_polish`·`can_approve`·`can_refresh_peers` | `561f003`, `61acf20` |
  | 블로그 | 검토·Codex 로그인 패널의 다시 읽기를 공용 `usePolling`으로, 메모 입력 칸을 `MemoFields` 하나로 | `1e8ef68`, `68c5a91` |
  | 카드뉴스 | 카드 서명과 카드 입력이 같은 고르기 함수를 씀(서명 값 그대로), 편집 화면 동네 표시를 서버가 내려 줌, 한도 상수는 `schemas`의 것 | `5b5f0ed`, `e789526`, `1bb426d` |
- 12-02에 연결기가 다시 붙지 못한 원인(체험단 워커가 테스트로 재현, 서버 기록 원문으로는 확인 못 함): 백엔드가 오래 끊기는 것 자체는 원래도 회복된다(35분 끊김 테스트가 고치기 전에도 통과). 같은 시각 C 드라이브가 0바이트라 연결기가 기록 줄을 쓰다 `OSError`가 나서 줄 스레드 둘이 모두 죽었고, 본 스레드는 끝나길 기다리기만 해 프로세스가 남았다(작업은 '실행 중', heartbeat 없음). 서버의 `connector.err.log`에 `Exception in thread lane-`이나 `Errno 28`이 있으면 맞다.
- **운영에서 달라지는 것**(올리면 자동 반영)
  - 연결기: 기록 줄마다 `time` 칸. 줄 스레드가 죽으면 프로세스가 끝나고 실행기가 다시 켠다. 실행기 파일도 바뀌어 작업 스케줄러 작업을 껐다 켜야 하는데, 자동 배포의 연결기 재시작(작업 끝내기 → 켜기)이 그 일을 한다.
  - 후기: 응답에 `rules`·`can_*` 칸과 `GET /api/reviews/rules`가 생긴다(백엔드·프런트가 같이 반영돼야 함. 자동 배포는 둘을 함께 빌드한다). 새 후기 화면은 규칙 표를 받은 뒤 입력 칸을 그린다. '확인 필요' 상태에서 [이대로 등록]·[직접 등록했어요]가 눌리지 않는다(예전에는 눌리고 서버가 409).
  - 카드뉴스: 편집 화면 가게 줄의 동네 표시가 카드와 같아진다(예: '수원시 영통구' → '영통구 매탄동').
  - 블로그: 검토 패널은 검토 중일 때 바로 한 번 읽고, 실패하면 간격이 3초에서 30초까지 늘고, 화면이 다시 보이면 바로 읽는다. Codex 로그인 패널도 같은 방식. 메모 입력 칸의 모양·동작은 같다.
- 확인: 아래 '확인 결과'에 적는다.
  - **확인 결과(12-03 오전, 회사 PC)**: 합친 main에서 백엔드 전체 테스트 1252개 통과(1 skip), `tsc --noEmit` 통과. 임시 앱(SQLite·가짜 AI, 포트 3100/8100)에서 브라우저로 직접 확인: 카드뉴스 편집 화면의 동네가 '영통구 매탄동'으로 나옴, 새 글 화면의 메모 칸 입력 → 새로 고침 → [이어서 쓰기]로 복원됨, 글 화면 [메모 고쳐서 다시 쓰기]에 기존 메모가 채워짐, [검토 받기]가 '검토 중'에서 결과로 저절로 바뀜, 새 후기 화면이 쿠팡·무신사 규칙대로 칸을 바꿈, 후기 올리기 → '첨삭 중' → '확인 대기'로 저절로 바뀌고 글자 수(700자·30자·사진 10장)가 맞게 나옴. 콘솔 오류 없음. 이어서 무신사 체험단 후기 화면(선정 카드에서 만든 후기: 200~500자 안내, 만족도 질문 2개, 나만의 팁, 상품 링크, 한줄 요약 없음)과 블로그 설정의 Codex 로그인 패널이 그려지는 것도 확인. 확인 못 한 것: 휴대폰 화면, 실제 Codex·Aside, Codex 로그인 패널의 코드 대기 중 다시 읽기([Codex 다시 로그인]을 누르면 이 PC의 실제 Codex 로그인 절차가 시작돼 누르지 않음).
  - **이 절의 4단계 커밋은 아직 push하지 않았다**(origin보다 21개 앞섬). push하면 CI 뒤 자동으로 운영에 반영되므로 사용자에게 직접 묻고 올린다.
  - **12-03 09:18 사용자 확인("push 해줘")으로 올림**(origin/main `9235605`). 자동으로 CI 2번 성공(약 6분) → Deploy 4번 성공(09:23:42~09:26:37). push → 시험 → 반영이 사람 손 없이 끝까지 돈 첫 배포다. 배포 뒤 운영 확인(로그인된 브라우저, 09:27): 백엔드·DB 정상, 워커 대기 중, 연결기 `connected: true`, 새 버전에만 있는 `/api/reviews/rules`가 200(규칙 4개), 로그인 풀린 서비스 없음.
  - infra 세션의 부탁(만들지는 사용자 답을 기다리는 중): 연결기가 서버에 붙어 있는지를 로그인 없이 숫자로 알려 주는 주소. 합의한 형식은 `GET /health/agent.txt`(바깥에서는 안 닿고 노트북 안 8000번에서만 보임), 첫 줄에 숫자 다섯 개 `붙음(1/0) 연결기수 마지막응답뒤초 진행중작업수 로그인풀린서비스수`(기록 없으면 셋째는 `-1`), 둘째 줄부터 설명.
  - 12-03 01:22에 노트북 감시가 루다 쪽 중계 꼬임으로 WSL을 한 번 다시 켰다(써봄도 2~3분 끊김, 두 연결기는 스스로 다시 붙음. infra 세션이 알려 줌).
