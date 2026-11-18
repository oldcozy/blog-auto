# 서버 노트북 설치 순서 (2026-11-18 작성, 집 PC)

이 문서는 **서버 노트북의 Claude Code가 처음부터 끝까지 따라 하는 순서**다. 설계·이유는 `docs/INFRA.md` 0절. 끝나면 결과를 `docs/HANDOFF.md`에 새 인계 기록으로 남긴다.

## 확정된 것 (사용자 결정, 2026-11-18)
- 노트북: Windows 11 **Home**, 램 **12GB**, i7-8750H, GTX 1050(안 씀), **와이파이**. 포맷·초기화는 **하지 않는다**.
- 데이터: **집 PC 데이터만** 옮긴다(회사 PC DB는 버림). 계정 admin(id 1, 사용자 본인)·seul(id 2, 배우자).
- 도메인은 아직 없다. 오늘은 **Tailscale 주소**(`https://<노트북 이름>.<tailnet>.ts.net`)로 연다. 도메인·Caddy는 나중(INFRA 0-3, 0-6의 3~4).
- 저장소는 Windows 쪽 `C:\dev\blog-auto`(WSL에서는 `/mnt/c/dev/blog-auto`). 서버 구성은 코드 폴더를 연결하지 않고 이미지로 빌드하므로 속도 문제 없음.

## 0. 노트북 정리 (가장 먼저, 반드시 지킬 것)
사용자 지시: **깔려 있는 게임은 모두 지워도 된다. 문서·영상·사진 등 개인 파일은 절대 지우면 안 된다.**
- 게임 목록을 먼저 만들어 사용자에게 보여 주고 **확인받은 뒤** 지운다: `winget list`, 설정 > 앱 > 설치된 앱, Steam·Epic·Battle.net·라이엇 등 런처 목록.
- 지우는 방법은 **프로그램 제거 기능만**: `winget uninstall --id <id>`, 설정 > 앱의 [제거], 런처 안의 [제거](그 뒤 런처 자체도 제거). 폴더를 직접 지우지 않는다(`Remove-Item`, `rm -rf`, `del` 금지).
- **건드리지 않는 곳**: `%USERPROFILE%`의 문서·사진·동영상·음악·바탕 화면·다운로드, OneDrive, 다른 드라이브의 개인 폴더. 게임의 저장 파일이 문서 폴더에 있어도 그대로 둔다.
- 정리 뒤 확인: C 드라이브 빈 공간 60GB 이상, 켜 두기만 했을 때 메모리 사용 4GB 아래. 작업 관리자 > 시작 앱에서 필요 없는 것 끄기(제조사 충전·팬 관리 프로그램은 남김).

## 1. 상시 가동 설정 (Windows)
- 전원: 화면 끄기는 괜찮지만 **절전·최대 절전 안 함**(전원 연결 시), 덮개를 닫을 때 **아무것도 안 함**, 전원 단추는 종료.
- 와이파이: 장치 관리자 > 네트워크 어댑터 > 무선 > 전원 관리에서 "전원을 절약하기 위해 끌 수 있음" 해제. 공유기와 가까운 곳에 둔다.
- 배터리: 제조사 프로그램에서 충전 한도 60~80%, 조용한 팬 모드. 전원 늘 연결, 바닥에 바람 길.
- Windows 업데이트: 사용 시간 08~24시, 재부팅은 새벽.
- 장치 암호화: 설정 > 개인 정보 및 보안 > 장치 암호화가 있으면 켠다(Home에는 BitLocker가 없음). 복구 키는 Microsoft 계정에 저장됐는지 확인.
- **자동 로그인**(재부팅 뒤 Aside·연결기가 다시 켜지려면 로그인 세션이 필요): Sysinternals Autologon(`winget install Microsoft.Sysinternals.Autologon`)을 사용자가 직접 실행해 비밀번호를 넣는다(비밀번호를 Claude에게 말하지 않는다). 화면 잠금은 유지.

## 2. 설치
1. 기본 도구: `winget install Git.Git GitHub.cli Python.Python.3.12 Tailscale.Tailscale Google.ChromeRemoteDesktopHost`. `gh auth login` → `gh auth setup-git`.
2. 저장소: `git clone https://github.com/<사용자>/blog-auto C:\dev\blog-auto`(주소는 집 PC `git remote -v`와 같게). `git config user.name oldcozy`, `git config user.email young1007450@gmail.com`.
3. **WSL2 + Docker Engine**(Docker Desktop 아님, 회사 PC와 같은 방식):
   - `wsl --install -d Ubuntu` → 재부팅은 **"업데이트 및 다시 시작"**으로(일반 다시 시작이면 가상화 기능이 안 켜진 적이 있음).
   - Ubuntu 안에서 Docker 공식 apt 저장소로 `docker-ce docker-ce-cli containerd.io docker-compose-plugin` 설치, `sudo usermod -aG docker $USER`, systemd 켜짐 확인(`/etc/wsl.conf`의 `[boot] systemd=true`).
   - `%USERPROFILE%\.wslconfig`:
     ```
     [wsl2]
     memory=4GB
     swap=2GB
     vmIdleTimeout=-1
     [general]
     instanceIdleTimeout=-1
     ```
   - 로그인 때 WSL이 뜨게 작업 스케줄러에 "WSL 시작"(트리거: 로그온, 동작: `wsl.exe -d Ubuntu --exec /bin/true`). 그러면 Docker(systemd)와 `restart: unless-stopped` 컨테이너가 같이 뜬다.
4. Tailscale 로그인(사용자 계정), **Chrome 원격 데스크톱** 호스트 설치·PIN(사용자가 직접). 휴대폰 앱에서 접속되는지 확인.
5. **Aside** 설치 → Settings > Models에서 Claude 구독 연결 → Aside CLI 설치(`%LOCALAPPDATA%\Aside\CLI\current\aside.exe`). 'sandboxed agent commands access localhost' 관리자 권한을 물으면 **거절**.

## 3. `.env`
- 집 PC `D:\dev\blog-auto\.env`를 **USB로** 옮긴다(클라우드·메신저·깃 금지). 노트북 `C:\dev\blog-auto\.env`로 둔다.
- 노트북에서 바꾸거나 더할 줄:
  ```
  COMPOSE_FILE=docker-compose.yml:docker-compose.server.yml
  PUBLIC_BASE_URL=https://<노트북 이름>.<tailnet>.ts.net
  NOTIFY_EMAIL_USER=...            # 사용자가 직접 (앱 비밀번호 이름 '써봄 서버')
  NOTIFY_EMAIL_APP_PASSWORD=...
  NOTIFY_EMAIL_TO=...
  ```
  `COMPOSE_FILE` 덕분에 `docker compose ...`만 쳐도 서버 구성(운영 빌드, 메모리 한도, 로그 회전)이 쓰이고 개발용 override는 빠진다. `TRIAL_AGENT_PICK_TIMEOUT` 줄은 두지 않는다(기본 60분). `SESSION_COOKIE_SECURE`는 우선 false 그대로(모든 접속이 HTTPS로 정리되면 true).

## 4. 데이터 옮기기 (집 PC → 노트북)
같은 계정 작업을 두 PC가 집지 않도록 **집 PC를 먼저 멈춘다.**
1. 집 PC: 작업 스케줄러 "blog-auto 체험단 연결기" **사용 안 함**(`Disable-ScheduledTask -TaskName "blog-auto 체험단 연결기"`, 실행 중이면 진행 중 Aside 작업이 끝난 뒤 멈춤). 집 PC `tailscale serve` 끄기(`tailscale serve reset`).
2. 집 PC 저장소 루트(Git Bash): `sh scripts/server/export-data.sh` → `D:\dev\blog-auto-backup\server-move-<시각>\`에 `db.dump`·`uploads.tgz`·`SHA256SUMS`. (2026-11-18 시험: DB 0.2MB, 사진 16MB)
3. 그 폴더를 USB로 노트북에 복사(예: `C:\dev\server-move`).
4. 노트북 WSL에서 저장소 루트로: `cd /mnt/c/dev/blog-auto && sh scripts/server/import-data.sh /mnt/c/dev/server-move` (해시 확인 → DB 넣기 → 사진 넣기 → 계정·체험단 수 출력). **백엔드를 한 번도 띄우지 않은 새 서버에서만** 쓴다(DB를 덮어씀).
5. `docker compose up -d --build` → `docker compose ps`가 모두 healthy, `curl localhost:8000/health`.
6. Codex 로그인: `docker compose exec worker codex login --device-auth`(사용자가 휴대폰·PC로 코드 입력).
- 시험: 2026-11-18 집 PC에서 이 두 스크립트로 별도 프로젝트(`PROJECT=blog-auto-srvtest`, 포트 18000/13000)에 넣고 운영 빌드로 띄워 /health·로그인 화면·사진 16MB 확인, 메모리 약 190MB(대기 상태).

## 5. 휴대폰·외부 접속
- `tailscale serve --bg 3000` → `https://<노트북 이름>.<tailnet>.ts.net`. 휴대폰에서 로그인·글 목록·사진 확인.
- 집 PC 주소(`ahn.tail3c793c.ts.net`)는 더 쓰지 않는다.

## 6. 체험단·후기 연결기
1. Aside에서 **계정마다 브라우저 프로필**을 만든다: 사용자 본인(admin), seul. 각 프로필에서 무신사·쿠팡 로그인('로그인 상태 유지' 체크, 비밀번호 브라우저 저장, 문자 인증은 본인이 직접 — seul 로그인은 seul이 하거나 원격 데스크톱으로).
2. 프로필 id 확인: `aside host profiles`의 PROFILE 값. **집 PC 프로필 id(`af491107-…`)는 노트북에서 쓸 수 없다**(DB에 남아 있으니 반드시 바꾼다).
3. 계정에 연결: `docker compose exec backend python -m app.users set-aside-profile --username seul --profile <id>`, admin도 같게(또는 화면 [사용자 관리]).
4. 연결기 등록: `powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1` → `Start-ScheduledTask -TaskName "blog-auto 체험단 연결기"`. `.env`의 `TRIAL_AGENT_API_BASE=http://127.0.0.1:8000`(WSL 포트가 Windows localhost로 넘어옴). 로그 `%LOCALAPPDATA%\blog-auto\trial-agent\connector.log`. 앱 체험단 화면에 "PC 실행기 연결됨".
5. 첫 확인은 **읽기만 하는 작업**으로: 체험단 [결과 확인], 후기 [쿠팡에서 가져오기]. 실제 신청은 그 뒤 1건을 지켜보며.

## 7. 재부팅 시험 (필수)
재부팅 → 자동 로그인 → WSL·Docker·컨테이너 → Aside → 연결기가 사람 손 없이 다 뜨는지. 휴대폰에서 주소가 열리고 체험단 화면에 연결됨이 보이면 통과.

## 8. 오늘 하지 않는 것 (다음)
- 도메인(가비아 → Cloudflare), Caddy·Uptime Kuma·Dozzle(INFRA 0-6의 3~4).
- 백업 자동화(restic, 노트북 밖 저장 + 복원 시험). 그 전까지는 `export-data.sh`를 손으로 돌려 USB나 다른 PC에 둔다.
- BACKLOG '서버 이전 준비 묶음' 남은 것: 로그인 없는 `/health/ready`, 버전 고정, 로그인 제한·쿠키·요청 위조(M12~M16) 등.
- 1~2주 메모리·디스크를 재서 `docker-compose.server.yml`의 한도와 INFRA 0-2 숫자를 고친다.
