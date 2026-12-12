# 클라우드 작업자 (써봄)

2026-12-10 사용자 결정: 코드를 고치는 일은 **클라우드 작업자**(Anthropic 서버에서 도는 Claude Code 세션)가 하고, 메인 세션은 일 나누기·검토·합치기·운영을 한다. infra 표준(`oldcozy/infra`의 `docs/cloud-workers.md`, infra `faef01a`, 12-11 이슈 배정 `fd006fc`)을 따르고, 여기에는 써봄에 맞춘 것과 작업자가 꼭 볼 규칙을 옮겨 적었다(작업자는 infra 저장소를 읽지 못할 수 있다). 빼거나 바꾸려면 infra와 먼저 맞춘다.

## 흐름
이슈와 PR이 로컬(회사 PC·집 PC)과 클라우드를 잇는 **작업 공책**이다(12-11 사용자 결정, infra 표준). 배정서·질문·답·결과가 GitHub에 남아 어느 PC에서든 같은 기록을 본다.

0. 메인이 배정서(아래 틀)를 `oldcozy/blog-auto` 이슈로 쓴다(제목 `[배정] <한 일>`). 집 PC는 `gh issue create`, 회사 PC는 `gh` 로그인이 없어 Chrome으로 만든다.
1. 클라우드 작업에는 짧게만 보낸다: `배정 키: <키>` / `oldcozy/blog-auto 이슈 #N의 본문과 댓글을 모두 읽고 그대로 해. 이 지시와 이슈가 어긋나면 이 지시를 따른다.` 만드는 설정: `RemoteTrigger create`, `run_once_at`(UTC, 1~2분 뒤), environment `Default`(id `env_011Eh1YpcwTQr5RvVfDjE5ne`, 네 저장소가 같이 씀), 저장소 `oldcozy/blog-auto`, allowed_tools `Bash·Read·Write·Edit·Glob·Grep`, 모델은 등급표대로, **`clear_mcp_connections: true`**(안 넣으면 계정의 Gmail 등 커넥터가 붙는다).
   - 예약은 Claude 계정 단위라 집 PC·회사 PC 어디서 만들어도 같은 목록에 보인다(`RemoteTrigger list`). 몸통 꼴은 첫 작업 `trig_012h7m7RyG4kQ9Yzw9cVzRfU`를 `RemoteTrigger get`으로 보고 본뜬다(`job_config.ccr`의 `environment_id`·`session_context`(model·sources·allowed_tools)·`events[0].data.message.content`에 배정서, `uuid`는 새로).
   - PR·CI 확인: 집 PC는 `gh`, 회사 PC는 `gh` 로그인이 없어 공개 API(`https://api.github.com/repos/oldcozy/blog-auto/pulls?head=oldcozy:claude/<배정 키>`, `.../actions/runs?head_sha=<커밋>`)로 본다.
2. 작업자는 `gh api repos/oldcozy/blog-auto/issues/N`(본문)·`.../comments`(댓글)로 읽고, `claude/<배정 키>` 브랜치에서 고쳐 main 대상 PR(`Closes #N`)을 연다. 합치지 않는다. 막히면 이슈에 `[작업자 질문]`을 남기고 멈춘다. PR CI는 GitHub 서버 러너에서 돈다(`ci.yml`, 자체 러너 없음).
3. 메인이 검토한다: 고쳐도 되는 파일 밖이 바뀌었는지, 비밀값, PR CI 결과, "관련 과거 수정 확인함"과 고친 버그의 회귀 시험. 클라우드에서 못 한 확인(Docker 이미지의 영상 그리기 시험, 개발 Docker에서 390px 화면 점검)은 메인이 한다.
4. 사용자 승인 → 메인이 main에 합치고 push(= 시험 뒤 운영 반영, 이슈는 저절로 닫힘) → `docs/STATUS.md`·`docs/HANDOFF.md`. PR의 "배운 것" 중 다음에도 쓸 것은 이 문서나 CLAUDE.md에 한 번 옮긴다.
5. 끝난 작업은 `RemoteTrigger get`으로 `enabled: false`·`ended_reason: run_once_fired`인지 본다(지우기는 사용자가 `claude.ai/code/routines`에서).
- 이슈 댓글 표식: 작업자 `[작업자 질문]`·`[작업자 보고]`, 메인 `[메인]`. 작업자 댓글은 사용자 계정(oldcozy) 이름이라 GitHub 알림이 안 올 수 있다 → 메인이 작업을 보낸 뒤 실행 기록(`list_runs`·`get_run_log`)과 이슈를 직접 본다.
- 이어 맡기기: `[작업자 질문]`이 오면 메인이 이슈에 `[메인]` 답을 달고, 같은 배정 키·같은 브랜치로 새 클라우드 작업을 보낸다("이슈 #N 최신 댓글까지 읽고 브랜치 claude/<키>에서 이어서 해").
- GitHub Free라 Actions 시간이 한정이다. PR 하나에 CI가 두 번(PR, 합친 뒤 main) 도니 작은 일은 한 배정으로 묶는다.
- 예전 방식(Orca 고정 작업 폴더의 기능 에이전트, 2026-11-17~12-10)은 쓰지 않는다. 기능 영역(`blog`·`cards`·`trials`·`reviews`·`clips`, `.claude/agent-rules.md` "담당 나누기")은 배정서의 "고쳐도 되는 파일"과 커밋 영역을 정할 때 쓴다.

## 라벨로 배정하기 (12-12, infra 표준 "라벨로 배정하기")
infra가 이 저장소에 라벨 9개·클라우드 작업 3개(일반 Sonnet·핵심 Opus·조사 Sonnet)·GitHub 연결을 만들었다. 라벨을 붙이면 작업자가 저절로 뜬다(메인이 꺼져 있어도, 휴대폰에서도). 위 `RemoteTrigger` 방식도 그대로 쓸 수 있다.
- 기능: 이슈 본문에 배정서 → `등급-일반` 또는 `등급-핵심` + `작업자-시작`.
- 버그: 사용자가 "버그 신고" 양식(`.github/ISSUE_TEMPLATE/bug.yml`, `버그` 라벨)으로 올림 → 원인을 모르면 메인이 `조사-요청`(조사만, 코드 안 고침, 원인·계획을 댓글로) → 메인이 배정서를 확정하고 `등급-…` + `작업자-시작`.
- 상태: 작업자가 `작업-중` → `검토-대기`(메인이 검토·합치기) 또는 `작업자-질문`(메인이 `[메인]` 답을 달고 `작업자-시작`을 다시 붙이면 같은 브랜치에서 이어 함).
- 메인 차례 찾기: `gh issue list -R oldcozy/blog-auto -l 검토-대기`, `-l 작업자-질문`.

## 등급과 모델
| 등급 | 써봄에서 | 모델 |
|---|---|---|
| 핵심 | 로그인·계정(`auth.py`, `users.py`), DB 스키마(`models.py`, `alembic/`), 워크플로(`.github/`), 연결기(`scripts/trial_agent.py`, `aside_common.py`, `review_jobs.py`)와 Aside 실제 신청·등록 지시문 | `claude-opus-5-5` |
| 일반 | 화면, 글·카드뉴스·클립·후기·체험단의 보통 기능, 시험 보강, 문서 | `claude-sonnet-5-5` |
| 빠름 | 찾기, 반복 수정 | `claude-haiku-5-5` |
- 핵심 등급 PR은 합치기 전에 읽기 전용 검토를 한 번 더 받는다.
- DB 칸이 필요하면 리비전 번호는 메인이 배정서에 적는다.

## 클라우드에 맡기지 않는 것
서버 노트북·운영 DB·`.env`·비밀값(`CLAUDE_CODE_OAUTH_TOKEN` 등), 네이버 로그인·글 넣기, 실제 `claude -p`·Codex·Aside 호출(체험단 실제 신청, 쿠팡 등록), 로그인·결제·승인, `wsl --shutdown` 같은 노트북 일. 이것은 메인과 사용자가 한다.

## 배정서 틀 (이슈 본문에 씀)
```text
[써봄 배정 · oldcozy/blog-auto · <배정 키 예: sseobom-20261210-post-blog-url>]
등급·모델: 일반 · claude-sonnet-5-5
먼저 읽을 것: CLAUDE.md, docs/cloud-workers.md("작업자 규칙"·"추측하지 않기"·"확인 명령"), .claude/agent-rules.md("커밋·브랜치 규칙"), <관련 docs/tasks/*.md>
전용 브랜치: claude/<배정 키>
준비: sudo apt-get install -y fonts-nanum ffmpeg  (백엔드 시험이 있는 일. 프런트만이면 "없음". 아래 "확인 명령")
고쳐도 되는 파일: <경로들>   (이 밖은 고치지 않는다)
할 일: <무엇을>
왜: <이 일을 하는 까닭. 배경 숫자·근거>
정한 것: <사용자·메인이 이미 정한 것. 작업자가 다시 고르지 않는다>
과거 결함: <이 영역에서 전에 고친 버그 — fix 커밋·이슈·PR 링크, 그것을 막는 시험 이름. 없으면 "없음">
완료 기준: <무엇이 되면 끝인지>
검증: <돌릴 시험 명령>  (못 돌린 것은 PR에 "못 함"으로)
하지 말 것: main에 push, 합치기, 비밀값 넣기, 노트북·서버 접속, 실제 claude -p·Codex·Aside 호출
끝 표식: <배정 키>
```
- "왜·정한 것·과거 결함"은 합쳐 10줄 안팎. 긴 내용은 복사하지 말고 문서·커밋·이슈 링크로 건다.
- 작업자는 시작할 때 배정 키와 끝 표식이 다 보이는지 확인한다(긴 지시가 잘려 들어간 일이 다른 저장소에 있었다).

## 작업자 규칙
- 전용 브랜치에서만 일하고 "고쳐도 되는 파일" 밖은 건드리지 않는다. 범위 밖 문제를 찾으면 고치지 말고 PR 본문 "남은 것"에 적는다.
- **회귀 막기**(작업자는 지난 대화를 모른다):
  - 파일을 고치기 전에 그 파일의 과거 수정을 본다: `git log --oneline -i --grep=fix -- <파일>`과 배정서 "과거 결함". 관련된 것이 있으면 그 커밋·시험을 읽고, PR에 "관련 과거 수정 확인함: <커밋들>"(없으면 "없음")을 적는다.
  - 버그를 고치면 그 버그를 다시 잡는 시험을 같이 넣는다.
  - 하위 에이전트를 쓰면 배정서 전문(이슈 링크)을 그대로 넘기고 범위를 넓히지 않는다.
- **막히면 묻고 멈춘다**: 정한 것과 어긋나거나 결정이 필요하면, 할 수 있는 부분을 커밋·push한 뒤 이슈에 `[작업자 질문]` 댓글(무엇이 막혔는지, 고를 수 있는 것, 추천)을 남기고 멈춘다. 추측으로 진행하지 않는다. 끝나면 이슈에 `[작업자 보고]` 한 줄(PR 번호).
- 커밋 제목은 `종류(영역): 한 일`(`.claude/agent-rules.md` "커밋·브랜치 규칙"). 한 커밋에 한 가지 일. 커밋 작성자는 클라우드 기본값 그대로 둔다.
- `.claude/agent-rules.md`의 "자기 작업 폴더에서만"·회사 PC/집 PC 경로 이야기는 Orca 작업자용이라 클라우드에서는 따르지 않는다(확인 명령은 아래 것을 쓴다).
- 끝나면 브랜치를 push하고 main 대상 PR을 연다. **합치기는 하지 않는다.**
- PR 본문(쉬운 한국어):
  1. 바꾼 것(파일)
  2. 돌린 검증과 결과(실패·못 한 것은 그대로)
  3. 실제 운영·개발 Docker에서 확인했는지(클라우드에서는 보통 "실제 확인 안 함")
  4. 사용자·메인이 할 일
  5. 남은 것·막힌 것, 실제로 쓴 모델(모르면 "미확인"), 배정 키
  6. 관련 과거 수정 확인함: <커밋들 또는 "없음">
  7. 배운 것: 다음 작업자가 알면 좋을 한 줄(없으면 "없음")
  8. `Closes #N`(배정 이슈 번호. 합치면 이슈가 저절로 닫힌다)
- 확정된 범위 안에서는 다시 묻지 않고 끝까지 한다. 위 "막히면 묻고 멈춘다"는 결정이 정말 막을 때만.
- push나 PR이 거부되면 거부된 단계·오류를 그대로 남기고 멈춘다(우회하지 않는다).

## 추측하지 않기 (메인·작업자 모두)
- 응답이 끊기거나 시간이 다 되면 "결과 모름"으로 두고, 확인하기 전에는 같은 일을 다시 보내지 않는다.
- 목록이 비었거나 세션이 끝났다는 것만으로 성공·실패를 정하지 않는다. PR·CI·실행 기록 같은 근거로 정한다.
- 확인한 것과 추정한 것을 나눠 쓴다.

## 확인 명령 (클라우드 리눅스, 준비는 `.github/workflows/ci.yml`과 같게)
- 백엔드: `cd backend && python -m pip install -q -r requirements-dev.txt && python -m pytest -q -p no:cacheprovider`(Python 3.12, 전체 약 6분). 하나만: `... -m pytest tests/<파일> -q`. CI는 한글 글꼴 `fonts-nanum`을 깔고 돈다. 클라우드 환경(Default)은 네 저장소가 같이 써서 앱 전용 패키지가 없으므로, 배정서 "준비:" 줄의 설치를 먼저 한다(infra 표준 "클라우드 작업 환경", 12-10). 설치가 안 되면 PR에 "못 함"과 글꼴 탓으로 실패한 시험 수를 적고 PR CI로 대신한다(첫 작업 PR #1은 글꼴이 없어 347개 실패). ffmpeg가 없으면 영상 그리기 시험은 건너뛴다(메인이 Docker로 돌린다).
- 프런트: `cd frontend && npm ci && npx tsc --noEmit`(Node 24). 린트 스크립트는 없다.
