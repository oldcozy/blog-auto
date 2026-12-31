# 서버 노트북 설치 순서 (2026-11-18, 집 PC에서 작성)

> ## ⚠ 가장 중요한 규칙: 개인 파일 절대 보호
> 이 노트북에는 **결혼식 사진 등 다시 구할 수 없는 사진·영상·문서**가 있다(사용자 당부, 2026-11-18). 모든 단계보다 이 규칙이 우선한다.
> - **파일·폴더를 지우거나 옮기거나 덮어쓰는 명령을 쓰지 않는다**: `Remove-Item`, `del`, `rd`, `rmdir`, `rm`, `Move-Item`, `move`, `robocopy /MIR`·`/PURGE`, `format`, `diskpart`, `cleanmgr`, `Clear-RecycleBin`, `cipher /w`. 프로그램 제거는 `winget uninstall`·설정 > 앱·런처의 [제거]만 쓴다. **예외는 0절 4번 'C 드라이브 용량 정리' 절차 하나뿐**(사용자 허락, 확인받은 목록만).
> - **디스크·파티션·드라이브 문자를 바꾸지 않는다**(디스크 관리, 포맷, 파티션 크기 조절, 초기화 금지). WSL 가상 디스크를 옮기는 작업도 하지 않는다.
> - 사진·영상·문서가 있을 만한 곳(사용자 폴더 전체, OneDrive, D 드라이브의 `D:\prod` 밖 모든 폴더, 다른 드라이브·외장 디스크)은 **읽지도 쓰지도 않는다**. 이 작업에서 파일을 만드는 곳은 `D:\prod`와 WSL 안, 프로그램 설치 경로뿐이다.
> - 저장 공간 센스(자동 삭제)는 켜지 않는다. 다운로드 폴더와 휴지통은 비우지 않는다(사진이 들어 있을 수 있음).
> - 지우거나 바꿔야 할지 조금이라도 애매하면 **멈추고 사용자에게 묻는다**.
> - 시작하기 전에 사용자에게 **"중요한 사진·영상을 외장 디스크나 클라우드에 따로 백업해 두셨나요?"**라고 한 번 묻는다. 안 했다면 그것부터 권한다(이 작업과 상관없이 노트북이 고장 나면 잃는다).

**서버 노트북의 Claude Code는 이 문서를 A → 0 → B → 1절 순서로 따라 한다.** 설계와 이유는 `docs/INFRA.md` 0절에 있다.
- 각 절을 시작할 때 무엇을 할지 한 줄로 알리고, 끝나면 결과를 짧게 보고한다.
- 사용자가 직접 해야 하는 단계(비밀번호·로그인·문자 인증·PIN)는 **멈추고 안내**한다. 비밀번호나 앱 비밀번호를 대화창에 받지 않는다.
- 모든 절이 끝나면 결과를 `docs/HANDOFF.md`에 새 인계 기록으로 남기고 커밋한다. 커밋 작성자는 `oldcozy <young1007450@gmail.com>`이고, 푸시는 사용자에게 묻는다.

## 지금 상태 (시작 전 확인)
- 노트북: Windows 11 **Home**, 램 **12GB**, i7-8750H, GTX 1050(쓰지 않음), **와이파이**. 포맷이나 초기화는 **하지 않는다**(사용자 결정).
- 사용자가 끝낸 것: Git 설치, Claude Code 설치·로그인, 이 저장소 클론.
- **저장소 위치**: `D:\prod\app` 아래(운영용 폴더, 사용자 결정). 정확한 경로는 처음에 `git rev-parse --show-toplevel`로 확인한다. 이 문서에서는 `<저장소>`(Windows 경로)와 `<WSL 저장소>`(WSL 경로, 예: `D:\prod\app\blog-auto` → `/mnt/d/prod/app/blog-auto`)로 쓴다.
- D 드라이브가 SSD를 나눈 것인지 별도 HDD인지 확인해 보고한다(`Get-PhysicalDisk`). HDD여도 진행은 가능하다(이미지 빌드만 느림).
- 데이터는 **집 PC 데이터만** 옮긴다(회사 PC DB는 버림). 계정은 admin(id 1, 사용자 본인)과 seul(id 2, 배우자).
- 도메인은 아직 없다. 오늘은 **Tailscale 주소**(`https://<노트북 이름>.<tailnet>.ts.net`)로 연다. 도메인과 Caddy는 나중에 한다(8절).

## 진행 순서 (사용자 지시)
**PC 사양 확인(A) → 정리(0) → 최적화(B) → 설치 작업(1절부터)** 순서로 한다. A와 B의 결과를 사용자에게 보고하고 확인받은 뒤 1절로 넘어간다.

## A. PC 사양·상태 확인 (읽기만, 아무것도 바꾸지 않음)
다음을 표로 보고한다.
- CPU·램(총량, 슬롯 수와 빈 슬롯: `Get-CimInstance Win32_PhysicalMemory`, `Win32_PhysicalMemoryArray`), 그래픽.
- 디스크: 드라이브별 용량·빈 공간, SSD/HDD 여부와 건강 상태(`Get-PhysicalDisk | Select FriendlyName,MediaType,HealthStatus,Size`). 저장소가 있는 D 드라이브가 어느 디스크인지.
- Windows 버전·빌드(`winver` 또는 `Get-ComputerInfo`), 밀린 업데이트 여부.
- 가상화 켜짐 여부(작업 관리자 > 성능 > CPU의 "가상화", 또는 `Get-ComputerInfo -Property HyperV*`). **꺼져 있으면 WSL2를 쓸 수 없으니** BIOS에서 켜도록 사용자에게 안내한다.
- 배터리 상태: `powercfg /batteryreport /output "$env:TEMP\battery.html"` 후 설계 용량 대비 현재 용량(%). 많이 닳았으면(50% 아래) 알린다(상시 전원 연결이라 치명적이지는 않음).
- 지금 메모리 사용량, 켜 두기만 했을 때 CPU 사용률, 시작 앱 수, 와이파이 신호 세기(`netsh wlan show interfaces`).
- 램 12GB 기준 예산(INFRA 0-2: Windows 약 3.5GB + WSL 4GB + Aside 2.5GB)에 맞는지 의견.

## 0. 노트북 정리 (반드시 지킬 것)
사용자 지시: **깔려 있는 게임은 모두 지워도 된다. 문서·영상·사진 같은 개인 파일은 절대 지우면 안 된다.**
1. 게임과 게임 런처(Steam, Epic, Battle.net, 라이엇, 넥슨 등)로 **지울 목록**을 만들어 사용자에게 보여 주고, **확인받은 것만** 지운다. 목록은 `winget list`, 설정 > 앱 > 설치된 앱, 각 런처의 설치 목록에서 만든다.
2. 지우는 방법은 **제거 기능만** 쓴다: `winget uninstall --id <id>`, 설정 > 앱의 [제거], 런처 안의 [제거](게임을 지운 뒤 런처 자체도 제거). **폴더나 파일을 직접 지우는 명령(`Remove-Item`, `del`, `rm`)은 쓰지 않는다**(예외: 4번 절차로 확인받은 경로).
3. **건드리지 않는 곳**:
   - `%USERPROFILE%`의 문서·사진·동영상·음악·바탕 화면·다운로드, OneDrive, 다른 드라이브의 개인 폴더. 게임 저장 파일이 문서 폴더에 있어도 그대로 둔다.
   - 노트북 제조사의 충전·팬 관리 프로그램, 드라이버, Windows 보안.
4. **C 드라이브 용량 정리**(사용자 허락: "불필요하게 용량 많이 차지하는 것은 지워도 된다"). 사진·영상 보호가 우선이라 아래 절차만 쓴다.
   - **먼저 보기만**: 폴더별 크기를 재서 큰 것 순서로 표를 만든다(파일 내용은 열지 않는다). 사용자 폴더(문서·사진·동영상·음악·바탕 화면·다운로드·OneDrive)는 크기만 보고하고 **후보에 넣지 않는다**.
   - **지워도 되는 후보**(각 항목의 경로·크기를 보여 주고 **확인받은 것만**):
     - Windows가 만든 정리 대상: 디스크 정리의 **시스템 파일 정리**에서 'Windows 업데이트 정리', '이전 Windows 설치(Windows.old)', '전달 최적화 파일', '임시 Windows 설치 파일'만 고른다(`cleanmgr`로 사용자 확인 후 실행). '다운로드'·'휴지통' 항목은 **고르지 않는다**.
     - 임시 폴더 `%TEMP%`, `C:\Windows\Temp`의 내용.
     - 최대 절전 파일(`hiberfil.sys`): 서버는 최대 절전을 쓰지 않으므로 `powercfg /h off`로 끈다(파일을 직접 지우지 않음).
     - 제거한 게임·런처가 남긴 폴더(`C:\Program Files*`, `C:\ProgramData`, `%LOCALAPPDATA%`·`%APPDATA%` 안의 그 게임 이름 폴더). 지우기 전에 그 폴더 안에 사진·영상 파일(jpg, jpeg, png, heic, raw, cr2, nef, arw, mp4, mov, avi, mkv, m2ts)이 **하나라도 있으면 지우지 않고** 사용자에게 알린다.
   - 지우는 명령은 확인받은 **정확한 경로 하나씩** 실행하고(와일드카드·사용자 폴더 상위 경로 금지), 지운 경로와 늘어난 빈 공간을 보고한다.
5. 정리가 끝나면 C 드라이브 빈 공간, 켜 두기만 했을 때의 메모리 사용량, 시작 앱 목록을 보고한다.
   - 목표: 빈 공간 60GB 이상, 메모리 4GB 아래.
   - 시작 앱은 끄기 전에 목록을 보여 주고 확인받는다.

## B. 최적화 (정리 다음, 바꾸기 전에 목록을 보여 주고 확인받는다)
서버로 상시 켜 둘 때 메모리와 CPU를 아끼는 설정이다. 개인 파일은 건드리지 않고, 하나씩 되돌릴 수 있는 설정만 바꾼다.
- **시작 앱**: 작업 관리자 > 시작 앱에서 필요 없는 것을 끈다. 남길 것은 Tailscale, 제조사 충전·팬 프로그램, 보안, 나중에 설치할 Aside와 Chrome 원격 데스크톱.
- **백그라운드 앱·게임 기능**: Xbox Game Bar 끄기, 게임 모드와 백그라운드 녹화 끄기, 쓰지 않는 Microsoft Store 앱의 백그라운드 실행 끄기.
- **GPU 관련**: GTX 1050은 쓰지 않는다. NVIDIA GeForce Experience 같은 부가 프로그램이 있으면 제거 후보로 보여 준다. 그래픽 드라이버 자체는 남긴다.
- **시각 효과**: 시스템 > 정보 > 고급 시스템 설정 > 성능 > "최적 성능으로 조정"(화면이 조금 투박해질 뿐 되돌릴 수 있음). 사용자가 원하지 않으면 건너뛴다.
- **OneDrive**: 동기화를 끄거나 지우지 않는다(개인 파일). 켜져 있으면 사용자에게 어떻게 할지 묻는다.
- **저장 공간 센스**: 켜지 않는다(자동 삭제). 디스크 정리는 0절 4번에서 정한 항목만 한 번 실행한다.
- **드라이버·업데이트**: Windows 업데이트(선택적 업데이트의 드라이버 포함)를 끝까지 하고 재부팅한다.
- 끝나면 A의 메모리·CPU·시작 앱 수를 다시 재서 전후를 비교해 보고한다.

## 1. 상시 가동 설정 (Windows)
- **전원**(전원 연결 시): 절전과 최대 절전은 "안 함", 덮개를 닫을 때는 "아무것도 안 함", 전원 단추는 "종료". 화면 끄기는 켜 둬도 된다. 가능하면 `powercfg`로 설정하고 결과를 보여 준다.
- **와이파이**: 장치 관리자 > 네트워크 어댑터 > 무선 > 전원 관리에서 "전원을 절약하기 위해 끌 수 있음"을 해제한다. 공유기 가까이 둔다.
- **배터리**(사용자에게 안내): 제조사 프로그램에서 충전 한도 60~80%, 조용한 팬 모드. 전원은 늘 연결하고 바닥에 바람 길을 둔다.
- **Windows 업데이트**: 사용 시간을 08~24시로 둬서 재부팅이 새벽에 일어나게 한다. 밀린 업데이트를 끝까지 한다.
- **장치 암호화**: 설정 > 개인 정보 및 보안 > 장치 암호화가 있으면 켠다(Home에는 BitLocker가 없음). 복구 키가 Microsoft 계정에 저장됐는지 확인한다.
- **자동 로그인**: 재부팅 뒤 Aside와 연결기가 다시 켜지려면 로그인 세션이 있어야 한다.
  - `winget install Microsoft.Sysinternals.Autologon`으로 설치한다.
  - 실행해서 비밀번호를 넣는 것은 **사용자가 직접** 한다.
  - 화면 잠금은 그대로 둔다.

## 2. 설치
1. 기본 도구: `winget install GitHub.cli Python.Python.3.12 Tailscale.Tailscale Google.ChromeRemoteDesktopHost`. 이어서 `gh auth login`(사용자) → `gh auth setup-git`. 저장소에서 `git config user.name oldcozy`, `git config user.email young1007450@gmail.com`.
2. **WSL2 + Docker Engine**(Docker Desktop이 아님, 회사 PC와 같은 방식):
   - `wsl --install -d Ubuntu`를 실행하고, 재부팅은 **"업데이트 및 다시 시작"**으로 한다. 일반 다시 시작으로는 가상화 기능이 켜지지 않은 적이 있다.
   - Ubuntu 사용자 이름과 비밀번호는 사용자가 정한다.
   - Ubuntu 안에서 Docker 공식 apt 저장소를 추가해 `docker-ce docker-ce-cli containerd.io docker-compose-plugin`을 설치하고, `sudo usermod -aG docker $USER`를 실행한다.
   - systemd가 켜져 있는지 확인한다(`/etc/wsl.conf`에 `[boot]` `systemd=true`). 확인 명령은 `docker run --rm hello-world`.
   - `%USERPROFILE%\.wslconfig`:
     ```
     [wsl2]
     memory=4GB
     swap=2GB
     vmIdleTimeout=-1
     networkingMode=virtioproxy
     [general]
     instanceIdleTimeout=-1
     ```
     파일을 만든 뒤 `wsl --shutdown`으로 반영한다.
   - **`networkingMode=virtioproxy`가 꼭 필요하다**(2026-11-19 확인). 이 노트북(Intel AC 9560 와이파이)에서는 기본(NAT)·mirrored 모드에서 WSL이 인터넷으로 보내는 큰 패킷이 깨진다. 그래서 HTTPS가 거의 다 실패한다(`curl https://github.com`이 000, 서버가 decode error를 보냄). Windows 자체, 그리고 WSL → Windows 중계를 거친 연결은 정상이다. virtioproxy는 Windows가 연결을 대신 맺어 주므로 GitHub·Docker 저장소·chatgpt.com·큰 POST가 모두 된다. 시험은 WSL 2.6.3/커널 6.6에서 했다(3.0.x에서도 원인은 같았다). 배제한 것: nProtect 방화벽 드라이버, MTU, 오프로드, TCP 옵션, Tailscale, 와이파이 드라이버 업데이트, WSL 버전. 25H2 업데이트는 0x80070057로 실패해 23H2 그대로다.
   - virtioproxy에서는 WSL 안에서 **`127.0.0.1`로 연 포트가 Windows로 넘어오지 않는다**(`0.0.0.0`만 넘어옴). 그래서 이 노트북 `.env`에는 `PUBLISH_HOST=0.0.0.0`을 넣는다(3절). 바깥 접속은 Windows 방화벽이 막아야 하므로 **방화벽(개인·공용)을 켠다**. 11-19에 꺼져 있는 것을 확인했고, 켜는 일은 관리자 창에서 사용자가 한다: `Set-NetFirewallProfile -Profile Domain,Private,Public -Enabled True`. 방화벽 허용 여부를 묻는 창이 뜨면 **취소**를 누른다. 휴대폰은 `tailscale serve`(localhost 경유)로 들어오므로 막혀도 된다.
   - 작업 스케줄러에 "WSL 시작"을 만든다(트리거: 로그온, 동작: `wsl.exe -d Ubuntu --exec /bin/true`). 로그인하면 Docker(systemd)와 `restart: unless-stopped` 컨테이너가 같이 뜬다. **2026-12-02부터는 이 작업(나중에 `watchdog.ps1`을 로그온·5분마다 실행하도록 바뀜)을 꺼 두었고, WSL을 띄우고 지키는 일은 infra 저장소 `laptop/watchdog`이 맡는다(10절 '감시').** 새로 설치할 때도 infra `laptop/watchdog/README.md`를 따른다.
3. **Tailscale**: 로그인은 사용자가 집 PC와 같은 계정으로 한다. 노트북 이름을 확인한다(`tailscale status`).
4. **Chrome 원격 데스크톱**: 호스트 설정과 PIN은 사용자가 직접 한다(https://remotedesktop.google.com/access). 휴대폰 앱에서 접속되는지 확인한다.
5. **Aside**: 설치 → Settings > Models에서 Claude 구독 연결(사용자) → Aside CLI 설치(`%LOCALAPPDATA%\Aside\CLI\current\aside.exe`). 'sandboxed agent commands access localhost' 관리자 권한을 물으면 **거절**한다.

## 3. `.env`
- 집 PC의 `.env`를 사용자가 **USB로** 가져와 `<저장소>\.env`에 둔다. 클라우드·메신저·깃으로 옮기지 않는다. 비밀값이라 내용을 화면에 출력하지 않는다.
- 노트북에서 바꾸거나 더할 줄(값은 사용자가 직접 넣는다):
  ```
  COMPOSE_FILE=docker-compose.yml:docker-compose.server.yml
  PUBLISH_HOST=0.0.0.0             # WSL virtioproxy용(2절), 방화벽이 켜져 있어야 한다
  PUBLIC_BASE_URL=https://<노트북 이름>.<tailnet>.ts.net
  NOTIFY_EMAIL_USER=...            # Gmail 주소
  NOTIFY_EMAIL_APP_PASSWORD=...    # 앱 비밀번호, 이름은 '써봄 서버'
  NOTIFY_EMAIL_TO=...
  ```
  - `COMPOSE_FILE`이 있으면 `docker compose ...`만 쳐도 서버 구성(운영 빌드, 메모리 한도, 로그 회전)이 쓰이고 개발용 override는 빠진다.
  - `TRIAL_AGENT_PICK_TIMEOUT` 줄이 있으면 지운다(기본값 60분을 쓴다).
  - `SESSION_COOKIE_SECURE`는 우선 false 그대로 둔다.

## 4. 데이터 옮기기 (집 PC → 노트북)
같은 계정 작업을 두 PC가 동시에 집지 않도록 **집 PC를 먼저 멈춘다.** 1~3은 집 PC의 Claude가 한다(사용자가 집 PC에서 요청).
1. 집 PC: 작업 스케줄러 "blog-auto 체험단 연결기"를 사용 안 함으로 바꾼다. 진행 중인 Aside 작업이 있으면 끝난 뒤 멈춘다. 집 PC의 `tailscale serve`도 끈다.
2. 집 PC 저장소 루트(Git Bash)에서 `sh scripts/server/export-data.sh`를 실행한다. `D:\dev\blog-auto-backup\server-move-<시각>\`에 `db.dump`·`uploads.tgz`·`SHA256SUMS`가 생긴다(11-18 시험 기준 DB 0.2MB, 사진 16MB).
   - 내보낼 폴더는 **없거나 비어 있어야** 한다. 뜨는 동안 backend·worker를 멈췄다가 켜져 있던 것만 다시 켠다. 진행 중인 일이 있으면 아무것도 멈추지 않고 그만둔다.
   - `SHA256SUMS`가 없는 폴더는 반쪽이니 쓰지 않는다.
   - 서버 노트북에서 돌릴 때는 감시가 WSL을 다시 켜지 않게 10절 '비상용 손 배포'처럼 `deploying` 파일을 만들고, 끝나면 지운다. 배포가 도는 중에는 돌리지 않는다.
3. 사용자가 그 폴더를 USB로 노트북에 복사한다(예: `D:\prod\server-move`).
4. 노트북 WSL에서 `cd <WSL 저장소> && sh scripts/server/import-data.sh /mnt/d/prod/server-move`를 실행한다. 순서는 해시 확인 → 비어 있는지 확인 → DB 넣기 → 사진 넣기 → 계정·체험단 수 출력이다. 대상 DB에 표가 있거나 업로드 볼륨에 파일이 있으면 **아무것도 바꾸지 않고 멈춘다**(덮어쓰기 옵션 없음). DB는 한 번에 다 들어가거나 하나도 안 들어간다.
5. `docker compose up -d --build`. `docker compose ps`가 모두 healthy이고 `curl localhost:8000/health`가 ok인지 확인한다.
6. Codex 로그인: `docker compose exec worker codex login --device-auth`. 코드 입력은 사용자가 한다.
- **import가 "이미 있어요"로 멈추면** 볼륨을 지우지 않는다. 아래처럼 새 이름의 곳에 넣는다.
- 시험 기록(11-18 집 PC): 두 스크립트로 별도 프로젝트(`PROJECT=blog-auto-srvtest`, 포트 18000/13000)에 넣고 운영 빌드로 띄워, /health·로그인 화면·사진 16MB를 확인했다. 대기 상태 메모리는 약 190MB.

### 옛 덤프를 되살릴 때 (지금 자료는 그대로 두고 새 곳에)
쓰고 있는 DB에는 `pg_restore`를 하지 않는다. 그 뒤에 쌓인 자료가 사라지고, 표가 늘기 전 덤프면 앱이 뜨지 않는다. 저장소 루트(WSL)에서 새 이름 `blog-auto-restore`에 넣는다(운영 컨테이너·볼륨은 그대로다).
- **내보낸 폴더**(`db.dump`·`uploads.tgz`): `PROJECT=blog-auto-restore sh scripts/server/import-data.sh <폴더>`
- **배포 때 덤프**(`D:\prod\backups\before-*.dump`, DB만):
  ```
  docker compose -p blog-auto-restore up -d postgres
  docker compose -p blog-auto-restore exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" -1 --no-owner --no-privileges' < ../backups/before-<이름>.dump
  ```
  DB가 뜨기 전이라 실패하면 잠시 뒤 다시 친다. "already exists" 오류면 그 이름을 전에 쓴 것이니(아무것도 안 바뀜) 다른 이름으로 한다.
- 보기: `docker compose -p blog-auto-restore up -d postgres` 뒤 `docker compose -p blog-auto-restore exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`. 다 보면 `docker compose -p blog-auto-restore stop`(지우지 않는다).
- **새 곳의 앱(backend·worker)은 띄우지 않는다.** 옛 대기 작업(글 쓰기·체험단 신청)이 실제로 돌 수 있다. 앱까지 띄우거나 지금 것과 바꿔야 하면 연결기를 멈춘 상태에서 메인과 순서를 정한다.

## 5. 휴대폰·외부 접속
- `tailscale serve --bg 3000` → `https://<노트북 이름>.<tailnet>.ts.net`. 휴대폰에서 로그인, 글 목록, 사진이 보이는지 확인한다.
- 그 주소를 `.env`의 `PUBLIC_BASE_URL`에 넣고 `docker compose up -d`.
- 집 PC 주소(`ahn.tail3c793c.ts.net`)는 더 쓰지 않는다.

## 6. 체험단·후기 연결기
1. Aside에서 **계정마다 브라우저 프로필**을 만든다: 사용자 본인(admin)과 seul.
   - 각 프로필에서 무신사와 쿠팡에 로그인한다. '로그인 상태 유지'를 체크하고 비밀번호는 브라우저에 저장한다.
   - 문자 인증은 본인이 직접 한다. seul 로그인은 seul이 하거나 원격 데스크톱으로 한다.
2. 프로필 id는 `aside host profiles`의 PROFILE 값이다. **DB에 남은 집 PC 프로필 id(`af491107-…`)는 노트북에서 쓸 수 없으니** 반드시 바꾼다.
3. 계정에 연결: `docker compose exec backend python -m app.users set-aside-profile --username seul --profile <id>`. admin도 같은 방법으로 하거나 화면 [사용자 관리]에서 넣는다.
4. 연결기 등록(Windows PowerShell, `<저장소>`에서):
   - 등록: `powershell -ExecutionPolicy Bypass -File scripts\install_trial_agent_task.ps1`
   - 시작: `Start-ScheduledTask -TaskName "blog-auto 체험단 연결기"`
   - `.env`의 `TRIAL_AGENT_API_BASE`는 `http://100.118.184.104:8000,http://127.0.0.1:8000`(이 PC의 Tailscale 주소 먼저, 그다음 WSL 포트가 넘어오는 Windows localhost). 앞 주소가 연결 오류·시간 초과면 그 요청만 뒤 주소로 넘어간다(2026-12-03, `docs/tasks/trials-agent.md` '주소 여러 개'). 바꾼 값은 연결기가 다시 떠야 적용된다.
   - 로그는 `%LOCALAPPDATA%\blog-auto\trial-agent\connector.log`. 앱 체험단 화면에 "PC 실행기 연결됨"이 보이면 된다.
5. 첫 확인은 **읽기만 하는 작업**으로 한다: 체험단 [결과 확인], 후기 [쿠팡에서 가져오기]. 실제 신청은 그 뒤 1건을 지켜보며 한다.
   - **admin은 회사 PC 데이터를 옮기지 않고 새로 시작한다**(2026-11-19 사용자 결정). 체험단 기록이 0건이면 결과 확인 자리에 **[무신사 신청 내역 가져오기]**가 보인다. 한 번 눌러 무신사 응모 내역(세 탭)을 앱으로 가져온다(11-19 기준 약 210장, 시간 제한 40분). 그래야 발표 대기 중인 신청의 자동 결과 확인과 당첨 뒤 후기 마감 관리가 이어진다. 끝나면 개수 줄이 '일치'인지 본다.
   - admin 체험단 설정(취향 문구·필수 동의 대행·배송 요청)과 계정 화면의 알림 메일은 사용자가 다시 넣는다. 첫 자동 고르기는 "처음 기록이라 새로 올라온 수는 내일부터"로 나오는 것이 정상이다.
6. 알림 시험: `docker compose exec backend python -m app.notify test`.
7. **Aside 관리자 권한 질문**('Aside needs one-time administrator permission to let sandboxed agent commands access localhost')이 뜨면 늘 **거절**한다(2026-11-19 회사 PC에서 원인 확인). 에이전트가 bash 도구로 자기 결과 파일을 거르려 할 때 뜬다. 답할 때까지 작업이 멈춘다(그날 고르기가 12분 멈춤). 지시문을 'bash 도구 금지, 결과 파일은 read_file로'로 고쳤으니(main), 노트북에서는 `git pull` 뒤 아래 8번으로 연결기를 다시 켜야 반영된다. 그래도 자주 뜨면 메인에 알린다.
8. **연결기 코드를 받은 뒤 다시 켜기**: `git pull` → `Stop-ScheduledTask -TaskName "blog-auto 체험단 연결기"` → `Start-ScheduledTask -TaskName "blog-auto 체험단 연결기"`. 실행기(`scripts/run_trial_agent.ps1`)는 2026-11-19부터 연결기만 기다린다. 그 전 실행기는 연결기가 띄운 Aside 앱이 꺼질 때까지 멈췄다. 2026-11-19 밤부터 실행기가 연결기 python을 Job Object로 묶어 `Stop-ScheduledTask`에 python도 같이 꺼지고, 시작할 때 부모 없는 연결기 python을 정리한다. 연결기가 다시 켜지면 진행 중이던 신청 작업은 needs_review가 된다(앱에서 '이어서 신청'으로 정리). 진행 중인 Aside 작업이 있으면 끝난 뒤에 한다.

## 7. 재부팅 시험 (필수)
재부팅 후 다음이 사람 손 없이 다 뜨는지 본다: 자동 로그인 → WSL·Docker·컨테이너 → Aside → 연결기. 휴대폰에서 주소가 열리고 체험단 화면에 "연결됨"이 보이면 통과다.

## 8. 오늘 하지 않는 것 (다음)
- 도메인 연결(9절, 도메인 구매 뒤). Uptime Kuma·Dozzle(INFRA 0-6). 써봄에는 Caddy가 필요 없다(Cloudflare가 HTTPS).
- 백업 자동화(restic, 노트북 밖에 저장하고 복원 시험). 그 전까지는 `export-data.sh`를 손으로 돌려 USB나 다른 PC에 둔다. 같은 노트북의 다른 드라이브는 백업이 아니다.
- BACKLOG '서버 이전 준비 묶음'의 나머지: 로그인 없는 `/health/ready`, 버전 고정, 로그인 제한·쿠키·요청 위조(M12~M16) 등.
- 1~2주 메모리와 디스크를 재서 `docker-compose.server.yml`의 한도와 INFRA 0-2 숫자를 고친다.

## 9. 바깥 접속: `sseobom.oldcozy.com` (Cloudflare Tunnel + Access, 2026-11-19 사용자 결정, INFRA 0-3)
Tailscale 없이 회사 PC·seul 휴대폰에서 연다. 공유기 포트는 열지 않는다. 들어가는 순서는 Cloudflare 메일 코드(허용 이메일 2개, 기기당 약 30일) → 써봄 로그인.
- **이미 준비함(11-19)**: `docker-compose.server.yml`의 `cloudflared` 서비스(프로필 `tunnel`, 토큰 없으면 안 뜸, 이미지 받아 둠). 백엔드는 `.env`의 `TRUST_CF_CONNECTING_IP=true`(노트북에 넣음)일 때 Cloudflare를 거친 요청을 알아본다: 로그인 제한을 접속자별로(M12), 연결기 경로(`/api/trials/agent/`, `/api/reviews/agent/`)는 404, 변경 요청은 `Origin`이 `PUBLIC_BASE_URL`과 같을 때만(M13). `API_DOCS=false`로 `/docs`를 닫음.
**11-19 밤 완료.** 실제로 한 순서(Cloudflare 대시보드는 한국어 표시, 2026-11 메뉴 기준):
1. (사용자) **Cloudflare Registrar**에서 `oldcozy.com` 구매(원가 연 US$11.17, 갱신 같은 값, WHOIS 프라이버시·DNSSEC 무료, 자동 연장). 가비아보다 싸고 네임서버를 바꿀 필요가 없다(네임서버 `asa`·`kip.ns.cloudflare.com`).
2. (사용자) Zero Trust 첫 설정: 요금제 **Zero Trust Free**($0, 50명까지). 팀 도메인은 `holy-bird-4f52.cloudflareaccess.com`(자동 생성).
3. 터널: **네트워킹 → 터널**(Zero Trust 메뉴 밖) → Cloudflared, 이름 `sseobom-laptop` → Docker 안내의 `--token` 값만 사용자가 메모장으로 `.env`의 `CLOUDFLARE_TUNNEL_TOKEN=` 뒤에 붙임(채팅·출력 금지), `COMPOSE_PROFILES=tunnel` → `docker compose up -d cloudflared`(icn 4곳 연결). 주소는 Access를 먼저 건 뒤에 연결했다.
4. Access: **Zero Trust → 액세스 제어 → 애플리케이션 → 자체 호스팅**. 대상은 **공개 호스트 이름** `sseobom.oldcozy.com`(프라이빗 IP로 시작했다가 바꾸면 `use_clientless_isolation_app_launcher_url ... private destinations` 오류로 저장 안 됨 → 새로 만듦), 정책 `허용 2명`(허용, 포함: 이메일 2개), 세션 1개월, 로그인은 일회용 PIN. **주의**: 처음엔 ID 공급자가 'Cloudflare'(대시보드 계정 로그인)뿐이라 접속 시 dash.cloudflare.com 이메일·비밀번호 창이 떴다 → **Zero Trust → 통합 → ID 공급자 → ID 공급자 추가 → One-time PIN**을 추가하고, 앱 편집 → 인증 → ID에서 'One-time PIN'만 선택(즉시 인증 켬). 사람 추가·삭제는 이 정책의 이메일만 고친다(휴대폰 앱 불필요).
   - 터널 → 경로 추가 → **게시된 애플리케이션**: `sseobom` / `oldcozy.com` → 서비스 URL `http://frontend:3000`(프로토콜까지 써야 함).
5. 노트북 `.env`: `PUBLIC_BASE_URL=https://sseobom.oldcozy.com`, `SESSION_COOKIE_SECURE=true` → `docker compose up -d`. 확인: 로그인 전 `/`와 `/api/trials/agent/heartbeat` 모두 Access 로그인으로 302. Tailscale 주소도 그대로 열림.
6. 확인: 휴대폰 LTE에서 주소 → 메일 코드 → 로그인 → 사진 여러 장 업로드(Cloudflare 무료 한도 요청당 100MB). 허용 안 한 이메일은 막히는지. `https://sseobom.oldcozy.com/api/trials/agent/heartbeat`가 404인지. 연결기는 그대로 `127.0.0.1:8000`.

## 10. 운영: 반영(배포) 방법 (2026-11-19 사용자 결정: 서버 노트북은 운영만, 개발은 개발 PC)
- **서버에서는 코드를 고치지 않는다.** 개발 PC에서 고쳐 `main`에 push하면 자동으로 시험하고 반영한다(2026-12-02, GitHub Actions).
  - `.github/workflows/ci.yml`(이름 CI): push(main)와 PR에서 GitHub 서버가 백엔드 테스트 전체와 프런트 타입 검사를 돌린다.
  - `.github/workflows/deploy.yml`(이름 Deploy): CI가 main push에서 통과하면 서버 노트북의 러너(`sseobom-laptop`, WSL)가 infra 저장소의 공통 배포 스크립트(`ci-cd/deploy.sh`)를 돌린다. 하는 일은 아래 `deploy.ps1`과 같다(진행 중 작업 기다림 → DB 변경이 있으면 `D:\prod\backups`에 덤프 → 받기 → 바뀐 곳만 빌드 → 응답 확인 → 연결기 코드가 바뀌었으면 연결기 끝내기·켜기). 연결기가 다시 떴는지는 연결기가 시작할 때 쓰는 `C:\ProgramData\infra-deploy\sseobom-agent.pid`로 확인한다.
  - 두 파일은 infra 저장소의 틀(`ci-cd/templates/blog-auto/`)을 그대로 넣은 것이다. 고칠 일이 생기면 infra에서 고쳐 다시 받는다. 약속 전체와 실패했을 때 볼 곳은 그 폴더의 `README.md`.
  - 손으로 돌리기: GitHub → Actions → Deploy → Run workflow. 선택 칸은 `force`(새 커밋 없어도 다시 빌드·연결기 재시작), `no_wait`(진행 중 작업 안 기다림), `no_backup`(DB 덤프 건너뜀), `dry_run`(바꾸지 않고 할 일만 보기).
  - 자동으로 돌리지 않고 올리려면 push하는 마지막 커밋 메시지에 `[skip ci]`를 넣는다.
  - **push가 곧 운영 반영이다.** 그래서 push는 지금처럼 사용자에게 묻고 한다.
- **비상용 손 배포**(Actions가 안 될 때): 노트북에서 `powershell -ExecutionPolicy Bypass -File scripts\server\deploy.ps1`. 먼저 Actions에 도는 Deploy가 없는지 보고, 감시가 그동안 WSL을 다시 켜지 않게 cmd에서 `type nul > C:\ProgramData\infra-deploy\deploying`, 끝나면 `del C:\ProgramData\infra-deploy\deploying`.
- `deploy.ps1`: 새 커밋 확인 → 진행 중 작업(Aside 작업, 워커의 글·카드뉴스·검토·첨삭. 백엔드 명령 `python -m app.ops busy`가 센다)이 끝날 때까지 기다림(30초마다, 최대 60분) → DB 변경(`backend/alembic/versions/`)이 들어오면 받기 전에 저장소 옆 `backups` 폴더(서버는 `D:\prod\backups`)에 `pg_dump`(새 파일만 만들고 지우지 않음, 실패하면 아무것도 받지 않고 멈춤) → 받기(ff만) → `backend/`·`frontend/`·compose가 바뀌었으면 `docker compose up -d --build` → 응답 확인(연결기가 쓰는 주소인 `.env`의 `TRIAL_AGENT_API_BASE` 먼저, 그다음 127.0.0.1. 어느 주소로든 응답하면 통과. 컨테이너는 정상인데 밖에서 안 닿을 때만 그 컨테이너 재시작) → `scripts/*.py|ps1`이 바뀌었으면 연결기 다시 켜기 → 요약. 단계마다 시간 제한이 있어 멈추면 어느 단계인지 알린다(2026-12-02). 옵션 `-NoWait`(기다리지 않음), `-Force`(새 커밋 없어도 다시 띄움), `-NoBackup`(DB 덤프 건너뜀).
- WSL을 껐다 켜도 되는지는 `busy`가 아니라 `docker compose exec -T backend python -m app.ops restart-block`(`--detail`은 종류별 수)으로 본다: **0이면 껐다 켜도 된다.** `busy`가 세지 않는 장면 그리기·숏폼 걸음 사이·뮤즈 목소리까지 센다. 숫자 없이 0이 아닌 종료 코드면 DB를 못 읽은 것이니 켜고 끄지 않는다.
- 감시: **2026-12-02 오후부터 infra 저장소의 `laptop/watchdog`이 맡는다**(infra 세션이 알려 줌. 사용자가 노트북에서 실행). 작업 스케줄러 "infra watchdog"(1분마다, 루다와 써봄의 응답 확인, WSL을 다시 켜기 전 진행 중 작업 대기, 배포 중이면 쉼)과 "infra 메모리·연결기"(5분마다, memory.log와 연결기가 꺼지면 켜기)가 돈다. 기록은 `%LOCALAPPDATA%\infra-watchdog\`. 써봄의 "WSL 시작" 작업(`scripts/server/watchdog.ps1`)은 **꺼 두었다**(지우지 않음). 되돌리는 법은 infra `laptop/watchdog/README.md`.
  - 써봄 `watchdog.ps1`은 저장소에 남겨 둔다(되돌릴 때 쓴다). 12-02에 WMI 멈춤 대비로 고친 버전이고, 다시 쓸 때는 작업의 실행 시간 제한을 5분으로 둔다: `$t = Get-ScheduledTask -TaskName 'WSL 시작'; $t.Settings.ExecutionTimeLimit = 'PT5M'; Set-ScheduledTask -InputObject $t`.
- 연결기 연결 상태(2026-12-03): `GET /health/agent.txt`가 첫 줄에 숫자 다섯 개를 준다 — `붙음(1/0) 연결기수 마지막응답뒤초 진행중작업수 로그인풀린서비스수`(예: `1 1 12 0 0`, 연결 기록이 없으면 셋째는 `-1`, DB를 못 읽으면 503과 `-1 -1 -1 -1 -1`). 로그인 없이 보이지만 `/api` 아래가 아니라 바깥(Cloudflare)에서는 닿지 않고 노트북 안의 8000번에서만 보인다. infra 감시가 `laptop/config.cmd`의 `SSEOBOM_AGENT_STATUS`로 읽어 '작업은 실행 중인데 서버에 안 붙은' 경우를 알아챈다(코드는 `backend/app/ops.py`의 `agent_status`).
- WSL 디스크 위치(2026-12-02부터): `D:\wsl\Ubuntu`. 그 전에는 C 드라이브에 있었고, 12-02 첫 자동 배포의 빌드 중 C가 0바이트가 되어 WSL이 내려갔다(인계 기록 18-14). 옮기기 전에 떠 둔 복사본이 `D:\wsl-backup\ext4.vhdx`에 있다(12-02 16:33 시점). 운영 DB와 올린 사진이 이 디스크 안에 있으니 두 폴더는 지우지 않는다. `wsl --unregister`와 우분투 재설치는 절대 하지 않는다(디스크가 지워진다).
- DB 스키마(Alembic)는 백엔드가 뜰 때 자동 적용. 서버 저장소에 커밋 안 된 변경이 있으면 멈춘다.
- 원격 지시: 서버 노트북 Claude Code를 Remote Control로 켜 두면 휴대폰·개발 PC에서 "반영해 줘"로 이 스크립트를 돌릴 수 있다(설정은 재부팅 시험 때).
