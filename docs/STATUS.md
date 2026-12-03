# 써봄 지금 상태 (2026-12-04 아침 기준)

새 세션은 `CLAUDE.md` 다음에 이 문서를 읽는다. 이 문서는 **덮어쓰며 관리한다**: 일이 끝나거나 새로 생기면 해당 줄을 고치고, 맨 위 날짜를 바꾼다. 왜 그렇게 됐는지(경위)는 여기에 쌓지 않고 `docs/HANDOFF.md`에 남긴다.

## 운영

| 항목 | 지금 |
|---|---|
| 주소 | `sseobom.oldcozy.com`(Cloudflare Tunnel + Access로 허용 이메일 2개만, 그다음 써봄 로그인) |
| 서버 | 서버 노트북 `D:\prod\app`, WSL Ubuntu + Docker(postgres·backend·worker·frontend·cloudflared). WSL 디스크는 `D:\wsl\Ubuntu` |
| 반영 방법 | `main`에 push → GitHub Actions가 시험(CI) → 통과하면 노트북 러너가 자동 반영(Deploy). 문서만이면 `[skip ci]`. 비상용 손 배포는 `scripts/server/deploy.ps1` |
| 마지막 반영 | `ec93920`(12-03 17:18, Deploy 10번 성공, 후기 claim 보강). 그 전: `925bb2c`(16:59, Deploy 9번, 연결기 주소 여러 개), `0a009d1`(16:46, Deploy 8번, 클립 1단계, 처음으로 DB 덤프) |
| 감시 | infra 저장소의 `laptop/watchdog`(써봄 `watchdog.ps1`은 꺼 둠) |
| 연결기 | 서버 노트북의 작업 스케줄러 "blog-auto 체험단 연결기"(`--lane all`). 회사 PC·집 PC 연결기는 꺼 둠 |
| AI | Codex(회사 ChatGPT 계정) 로그인 정상(12-03 확인) |
| 계정 | 2개(admin, seul). 계정마다 Aside 프로필이 따로 |

운영 상태를 볼 때는 **로그인된 브라우저**로 `/api/status`와 `/api/trials/checks/login`(`connected`)을 연다. 로그인 없는 요청은 터널이 죽어도 Cloudflare Access가 302를 줘서 판단에 쓸 수 없다.

## 기능별 상태

| 기능 | 상태 |
|---|---|
| 블로그 글 | 업로드 → AI 초안 → 수정·검토 → 승인 → 복사해 네이버에 직접 올림. 맞춤법·표현 검토(11-29) 포함 |
| 카드뉴스 | 글 묶음 → 카드 그림·캡션 → 인스타에 직접 올림 |
| 체험단(무신사) | **잠시 멈춤**(12-03 사용자 결정, `TRIALS_PAUSED` 기본 켬): 무신사 보안 확인이 강해져 고르기·결과 확인·로그인 확인·신청을 모두 쉰다. 기록 보기·[선정됐어요]·후기 마감은 그대로. 다시 켜는 법은 인계 기록 18의 19절. 원래 흐름: AI 고르기 → 휴대폰 무신사 앱에서 신청(웹 신청은 꺼 둠, `TRIAL_WEB_APPLY`) → 결과 확인 → 후기 |
| 상품 후기 | 쿠팡: 가져오기·첨삭·Aside가 등록. 무신사: 첨삭까지 하고 등록은 사람이 직접 |

## 지금 열린 일

### 사용자에게 받아야 할 것
- **push 승인**: 코드가 든 push는 곧 운영 반영이라 매번 직접 묻는다. 문서만이면 일을 마칠 때 묻지 않고 `[skip ci]`로 올린다(12-03 사용자 결정).
- **서버 `.env` 두 줄**(사용자가 서버 노트북에서): Claude 토큰 `CLAUDE_CODE_OAUTH_TOKEN`(`claude setup-token`, 비밀값이라 사용자만) → `docker compose up -d`. 연결기 주소 `TRIAL_AGENT_API_BASE=http://100.118.184.104:8000,http://127.0.0.1:8000` → 연결기 작업 다시 켜기(infra 세션이 할 수도 있음, infra에 알림).
- **버전 고정용 서버 출력**: 노트북에서 `pip freeze`와 `codex --version` 결과(리팩토링 점검 1절 8번). 받으면 `requirements`를 잠그고 Dockerfile의 Codex 버전을 고정한다.
- **체험단 다시 켤 때**: 사용자가 12-03에 체험단을 잠시 멈추기로 정함(admin 계정이 12-02 08:30부터 보안 확인에 막혀 있었음). 다시 켜라고 하면 `TRIALS_PAUSED=false`로 켜고, 막힘이 남아 있으면 서버 Aside 브라우저에서 체크를 통과한 뒤 체험단 화면의 [체크 통과했어요].

### 진행 중
- **클립 1단계는 12-03 16:46에 운영에 반영됐다**(인계 기록 18의 20절). 사용자가 서버 `.env`에 Claude 토큰(`CLAUDE_CODE_OAUTH_TOKEN`)을 넣고 `docker compose up -d`를 해야 [대본 만들기]가 된다. 첫 사용 때 `docker stats`로 메모리를 본다(infra 부탁: WSL 전체 4GB).
- **연결기 서버 주소 여러 개(루다 방식)와 claim 대답 유실 보강**(infra가 전한 사용자 요청, 인계 기록 18의 21절): 체험단 쪽은 16:59에 반영(Deploy 9번), 후기 쪽(후기 등록·가져오기 claim)은 12-03 17:18에 반영(Deploy 10번). **12-04 아침 사용자가 서버에서 적용 끝**: `.env` 30번째 줄 `TRIAL_AGENT_API_BASE=http://100.118.184.104:8000,http://127.0.0.1:8000`, 연결기 작업 끝내기·켜기 성공, `/health/agent.txt` `1 1 0 0 0`(붙음). 주소 둘을 읽은 것은 새 코드가 쉼표 목록을 받아 붙었다는 것으로 간접 확인(예전 코드였으면 시작 때 주소 오류로 못 붙음). 실제로 둘째 주소로 넘어갔는지는 넘어갈 때만 연결기 기록에 'API 주소 1번째 연결 오류 · 이 요청은 2번째 주소로 보냄'이 남는다.
- 체험단 잠시 멈춤은 12-03 15:41에 운영에 반영됐다(인계 기록 18의 19절).
- 리팩토링 6단계는 12-03 11:52에 운영에 반영됐고 연결기도 새 구조로 다시 붙었다(인계 기록 18의 18절). infra 세션이 감시에 `/health/agent.txt`를 연결하는 중이다.

### 다음 후보
- 연결기 시작 기록에 서버 주소 개수(주소 문자열은 빼고)를 남기기(infra 부탁: 새 값을 읽었는지 바로 보이게, 체험단 담당, 작은 일).
- 리팩토링 점검에서 남은 것: `docs/audit/refactor-2026-12-02.md`의 '진행'과 2절(연결기 스크립트 공용 뼈대와 지시문 분리, 작업 맡기 뼈대 공용화, 테스트 공용 준비 코드, 큰 화면 나누기, 전역 CSS 두 겹).
- 운영 DB를 본 뒤 할 것: 예전 방식의 '목록에서 사라짐' 후기 처리 코드 지우기(`status='failed'`이고 오류가 '쿠팡 리뷰 작성 목록에서 사라졌어요'로 시작하는 줄이 0개인지).
- 노트북 밖에 두는 백업 자동화(지금은 DB 변경이 들어오는 배포 때만 `D:\prod\backups`에 덤프).
- C 드라이브의 나머지 86GB를 무엇이 차지하는지(infra 세션이 확인 중).
- compose에서 worker가 backend와 같은 이미지를 쓰게 하기(infra 제안, 급하지 않음).
- 휴대폰에서 복사 → 네이버 블로그 앱 붙여넣기 확인, 본인 글 샘플을 받아 지시문에 반영.
- 그 밖의 묵은 것은 `docs/BACKLOG.md`.

## 확인 못 한 것
- 실제 Codex로 쓴 무신사 체험단 후기의 길이·말투(300~450자인지). 첫 사용 때 본다.
- 12-03에 바뀐 화면의 휴대폰 확인, Codex 로그인 패널의 코드 대기 중 다시 읽기.
- 12-03 5단계에서 바뀐 것 중 실제 Aside·서버 연결기로 안 돌려 본 것(연결기가 다시 켜질 때 고르기·확인 정리), 기준 그림 테스트가 GitHub 서버에서 비교되는지(건너뛰면 환경 키가 안 맞는 것).
- 고친 `deploy.ps1`·`watchdog.ps1`의 서버 실물 실행(배포의 DB 덤프 단계는 12-03 16:26에 처음 돌아 성공).
- 클립: 실제 Claude 대본(토큰을 넣은 뒤 첫 [대본 만들기]), 서버 노트북의 영상 만들기 시간·메모리(`docker stats`, WSL 전체 4GB), 화면에서 음악 올리기, 휴대폰 화면(메뉴 6개).
- 12-02에 연결기가 다시 붙지 못한 원인(기록 쓰기 실패로 줄 스레드가 죽음)은 테스트로 재현했고 서버 기록 원문으로는 확인하지 못했다.

## 집 PC에서 이어 하기 (12-03 회사 PC에서 바뀐 것 맞추기)

12-03에 회사 PC에서 **새 담당 '클립'(clips)이 생기고, 서버 이미지(Dockerfile)·DB(리비전 0035)가 바뀌었다.** 집 PC의 Orca와 개발 환경은 그 전 상태라 아래를 한 번에 맞춘다(집 PC 메인 세션이 하면 된다). 이 PC의 Claude 기억(memory)에는 12-03에 정한 것이 없으니 `CLAUDE.md`와 이 문서를 기준으로 한다.

1. **저장소**: 메인 폴더에서 `git pull`(`main`). 처음이면 `git config core.hooksPath .githooks`(커밋 영역에 `clips`가 더해진 훅).
2. **기존 담당 네 개 최신화**: Orca의 블로그·카드뉴스·체험단·후기 작업 폴더마다 `git merge main`. 담당 브랜치(`oldcozy/<이름>`)는 PC마다 따로라 회사 PC의 담당 브랜치 커밋은 집에 없다(모두 `main`에 합쳐져 있으니 상관없음).
3. **새 담당 '클립' 만들기**(Orca, 다른 넷과 같은 위치):
   - `git worktree add <Orca 작업 폴더>/blog-auto/clips -b oldcozy/clips main`(다른 담당 폴더와 같은 부모 폴더. 회사 PC는 `C:/Users/jy.ahn/orca/workspaces/blog-auto/clips`)
   - `orca worktree set --worktree path:<그 폴더> --display-name 클립 --parent-worktree path:<메인 폴더>`(손으로 만든 작업 폴더는 Orca가 이름 `oldcozy/clips`, 부모 없음으로 잡아서 맞춰 줘야 한다)
   - 일을 줄 때 `orca orchestration worker-start --spec-file <지시서> --worktree path:<그 폴더> --agent claude --keep-open --run <집 메인 run>`
   - 담당 정의는 `.claude/agents/clips.md`, 담당 파일은 `.claude/agent-rules.md` 표, 계약은 `docs/tasks/clips.md`.
4. **Docker 개발 환경**: `backend/Dockerfile`에 ffmpeg와 Claude Code CLI가 들어갔다 → `docker compose build backend worker` 다음 `docker compose up -d`(처음 빌드는 오래 걸림). 시작할 때 DB 리비전 0035(클립 표)가 자동 적용된다. 새 화면 폴더(`/clips`)가 생겼으니 `docker compose restart frontend`.
5. **개발에서 클립 시험**: `.env`에 `CLAUDE_CODE_OAUTH_TOKEN`이 없으면 [대본 만들기]만 'Claude 로그인이 필요해요'로 막히고, 장면 직접 쓰기·영상 만들기는 된다. 테스트는 가짜 제공자로 돈다(실제 `claude -p`는 부르지 않는다).
6. **규칙 바뀐 것**: 코드가 든 push는 사용자에게 묻고, 일을 마칠 때 올리지 않은 커밋이 문서뿐이면 묻지 않고 `[skip ci]`로 올린다(`CLAUDE.md` 맨 위). 체험단은 잠시 멈춤(`TRIALS_PAUSED` 기본 켬).

## 문서 지도
| 문서 | 내용 |
|---|---|
| `CLAUDE.md` | 결정사항, 구조, 실행 방법, 지킬 것, 작업 환경, 에이전트 분담 |
| `docs/STATUS.md` | 이 문서. 지금 상태와 열린 일 |
| `docs/HANDOFF.md` | 경위와 결정 이유(인계 기록 17~18, 최근 것이 맨 아래) |
| `docs/HANDOFF-archive.md` | 예전 인계 기록 1~16과 2026-11-16 기준 진행 상황 |
| `docs/audit/refactor-2026-12-02.md` | 리팩토링 점검 결과와 진행 |
| `docs/SERVER_SETUP.md`, `docs/INFRA.md` | 서버 설치·운영, 인프라 설계 |
| `docs/tasks/*.md` | 기능별 계약과 흐름 |
| `.claude/agent-rules.md` | 에이전트 공통 규칙, 담당 표, 커밋·브랜치 규칙 |
