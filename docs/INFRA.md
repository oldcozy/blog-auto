# 인프라 설계 (2026-11-13 초안)

blog-auto와 앞으로 만들 프로젝트들이 함께 쓰는 서버 인프라 설계다. 지금은 서버 노트북 한 대에 올리고, 나중에 작은 서버로 옮길 때도 이 구조를 그대로 가져간다. 인프라는 이 레포가 아니라 **별도 레포(`infra`)** 로 만든다. 이 문서는 그 레포를 만들 때의 설계도이고, 만든 뒤에는 그 레포로 옮긴다.

아래 compose와 설정은 **초안**이다. 이미지 버전(`X.Y.Z`)은 만들 때 그 시점의 안정 버전으로 확인해 고정한다(`latest` 금지).

## 0. 2026-11-18 갱신: 서버 노트북 계획 (먼저 읽기)

사용자가 정한 것: 서버 노트북 **램 8GB, SSD 256GB, 내장 그래픽**, 도메인은 **가비아**에서 산다. 이 문서의 1~13절은 Aside가 들어오기 전(11-13) 설계라서 아래가 우선한다.

### 0-1. 서버 OS는 Windows (11절의 추천을 바꿈)
- 체험단·후기는 **Aside**(Windows·macOS 앱, Linux판 없음)와 연결기(`scripts/trial_agent.py serve`)가 있어야 돈다. 서버 노트북 한 대로 모두 상시 돌리려면 **Windows 11 + WSL2 Ubuntu + Docker Engine**(회사 PC와 같은 방식, 11절의 B)이다.
- Ubuntu로 밀면 블로그·카드뉴스는 상시지만, 체험단·후기는 집 데스크톱(Aside)이 켜져 있을 때만 돈다. 이렇게 나눠 쓰는 것도 가능하다(대안).
- Windows로 쓸 때 꼭 할 것:
  - **Windows 자동 로그인**: 재부팅 뒤에도 Aside와 연결기가 켜지려면 사용자 세션이 있어야 한다(Aside는 화면 앱). Sysinternals Autologon 같은 방법을 쓴다. 노트북 분실에 대비해 BitLocker를 켜고 화면 잠금은 유지한다.
  - **Windows 업데이트**: 사용 시간대를 설정하고 재부팅은 새벽에 하게 한다. 재부팅 뒤 자동 로그인 → Aside·연결기 자동 실행(작업 스케줄러) → WSL·Docker 자동 시작을 한 번 시험한다.
  - **WSL**: `.wslconfig`에 `memory=3GB`, `swap=2GB`, `instanceIdleTimeout=-1`, `vmIdleTimeout=-1`을 넣고, 필요하면 `networkingMode=mirrored`를 쓴다.
  - **상시 가동**: 절전·최대 절전을 끄고, 덮개를 닫아도 계속 돌게 하고, 충전 한도는 60~80%, 전원은 늘 연결한다.

### 0-2. 램 8GB 예산 (추정, 실제로 재서 고친다)
| 무엇 | 메모리 |
|---|---|
| Windows 11 기본 | 2.5~3.5GB |
| WSL2(Docker): Postgres 0.1~0.2, 백엔드 0.15~0.25, 워커 0.15 + 글 생성 중 Codex 0.3~0.5, 프런트(운영 빌드) 0.15~0.25, Caddy 0.03, Uptime Kuma 0.1~0.15, Dozzle 0.03 | 1.2~1.8GB (상한 3GB) |
| Aside(브라우저 + 에이전트, 체험단 줄·후기 줄 동시) | 1~2.5GB |
| **합계** | **약 5~8GB** (빠듯함) |

- 그래서 Grafana·Loki·Prometheus(8절)는 **쓰지 않고** 1단계(Caddy + Uptime Kuma + Dozzle)만 둔다.
- **램 증설 가능 여부를 먼저 확인한다**(슬롯이 있으면 16GB로 늘리는 게 가장 싸고 확실하다). 증설이 안 되면 두 가지로 줄인다. 연결기는 줄 하나씩 돌리고(`--lane`), 대표 이미지·카드 렌더링이 글 생성과 겹치지 않게 한다(워커는 1개라 이미 순서대로 돈다).
- 디스크 256GB: Windows·앱 약 60GB, Docker 이미지 약 5~10GB, 사진은 글 하나에 수십 MB 이내다(담당 분석 뒤 숫자를 고친다). 백업은 노트북 밖에 둔다(9절).

### 0-3. 도메인(가비아) → DNS는 Cloudflare
- 가비아에서 도메인을 사고, **네임서버를 Cloudflare 무료 요금제로 바꾼다**. Cloudflare에 사이트를 추가하면 받는 `xxx.ns.cloudflare.com` 두 개를 가비아 네임서버 설정에 넣는다. 그래야 3~4절(사설 IP 와일드카드 레코드, Caddy DNS-01 인증서)이 그대로 된다.
- `.com` 같은 일반 도메인이 가장 무난하다. `.kr`은 Cloudflare에서 직접 사고팔 수는 없지만, 가비아에서 산 뒤 네임서버만 Cloudflare로 맡기는 건 다른 문제다. **사기 전에 가비아 고객센터와 Cloudflare 문서로 확인한다.**
- 도메인 없이도 지금처럼 Tailscale 주소(`*.ts.net`, `tailscale serve`)로 HTTPS를 쓸 수 있다. 도메인은 주소를 예쁘게 하고 프로젝트를 늘리기 위한 것이다.
- **2026-11-19 사용자 결정: 도메인은 `oldcozy.com`**(11-19 RDAP로 미등록 확인, 아직 구매 전). 써봄 주소는 **`sseobom.oldcozy.com`**. 한글 `써봄.`은 퓨니코드(`xn--…`)라 쓰지 않는다. `home.` 단계 없이 프로젝트 이름을 바로 서브도메인으로 쓴다.
- **2026-11-19 사용자 결정(바깥 접속 방식 B)**: 써봄은 Tailscale 없이 바깥(회사 PC, seul 휴대폰)에서 연다. **Cloudflare Tunnel + Cloudflare Access**(무료, 허용 이메일 2개: 사용자와 seul, 메일 코드 인증, 기기당 세션 약 30일) → 써봄 로그인. 공유기 포트는 열지 않는다.
  - 터널로 내보내는 건 프런트(웹 화면)뿐이다. `/docs`·`/openapi.json`과 체험단 연결기 API(Bearer)는 터널에서 막는다(연결기는 노트북 안 `127.0.0.1:8000`).
  - Cloudflare 무료 요금제는 요청 하나 100MB 한도. 화면이 사진을 긴 변 2000px로 줄여 올리므로 보통은 괜찮다(M15와 같이 확인).
  - Access가 앞을 막으므로 공통 점검 M12(접속자별 로그인 제한, Cloudflare `CF-Connecting-IP` 기준)·M13(Origin 확인)·쿠키 Secure·보안 헤더는 급하지 않지만 이어서 고친다.
  - Tailscale 주소(`desktop-fmb81i0.tail3c793c.ts.net`)는 관리용·비상용으로 남긴다.
  - HTTPS는 Cloudflare가 붙이므로 **써봄에는 Caddy가 필요 없다**(cloudflared → 노트북 `localhost:3000`). 아래 3~5절의 Caddy·`*.home` 설계는 Tailscale 전용 비공개 서비스를 늘릴 때만 다시 본다.

### 0-4. 알림 채널(공통, 메인 담당) — Gmail (2026-11-18 사용자 결정)
- 서비스 다운(Uptime Kuma)과 앱 알림을 **Gmail**로 받는다. 앱 알림은 Codex 로그인 만료, 무신사·쿠팡 로그인 풀림, 자동 고르기·가져오기 결과, 신청 완료다. 텔레그램 → 슬랙을 거쳐 바꿨다. 슬랙은 회사 계정이라 봇 만들기가 부담돼서 접었다.
- 구성:
  - 보내는 계정은 사용자의 **기존 Gmail**이다(사용자 결정). 2단계 인증 → **앱 비밀번호**(이름 `써봄 서버`)를 서버 `.env`의 `NOTIFY_EMAIL_USER`·`NOTIFY_EMAIL_APP_PASSWORD`에 둔다(커밋·공유 금지).
  - 앱 비밀번호는 메일함 전체 열쇠라 새면 주 메일함이 위험하다. 이상하면 Google 계정에서 그 앱 비밀번호만 취소한다. 불안해지면 알림 전용 Gmail로 바꾼다(`.env` 두 줄).
  - 공용 알림(서버·Codex)은 `NOTIFY_EMAIL_TO`(쉼표로 여러 개, 비면 보내는 주소)로 보낸다. 계정별 알림(그 사람의 로그인 풀림·고르기 결과)은 계정 화면에 적은 각자 메일 주소로 보낸다(칸은 '로그인 상태 묶음'에서 추가).
  - 휴대폰 Gmail에서 보낸 사람이 '써봄 알림'인 메일에 필터·라벨을 걸고 그 라벨만 알림을 켜면 놓치지 않는다. 제목은 `[써봄] …`이다.
  - Uptime Kuma는 SMTP 알림으로 같은 계정을 쓴다.
- 앱 쪽: 공통 `backend/app/notify.py`의 `send(text, subject=, to=)`. 실패해도 앱 동작은 계속되고, 비밀값은 로그에 남기지 않는다. 슬랙 봇 토큰을 넣으면 슬랙으로도 보낼 수 있다(메일 설정이 없을 때만). 같은 알림은 종류별로 한 번만 보낸다(로그인 풀림은 처음 한 번, 하루 지나도 그대로면 한 번 더). 시험: `docker compose exec backend python -m app.notify test`.
- 워커 멈춤(2026-12-31, #273): 백엔드가 1분마다 워커 신호를 보고(`app/worker_watch.py`) 10분 넘게 끊기면 공용 알림 주소로 한 통, 다시 움직이면 한 통 보낸다. 앱이 막 떴을 때·DB를 못 읽었을 때·절전 뒤에는 10분을 새로 세고, 신호가 한 번도 없었으면 보내지 않는다. 노트북이 통째로 꺼지면 못 알리므로 그것은 infra 감시 몫이다.

### 0-5. 로그인이 풀렸을 때 사용자가 다시 로그인하는 길
- Aside가 서버 노트북에 있으니 다시 로그인도 서버 노트북 화면에서 한다. **Tailscale 위 원격 데스크톱**으로 휴대폰이나 PC에서 연다. Windows Pro면 원격 데스크톱(RDP), Home이면 Chrome 원격 데스크톱이나 RustDesk를 쓴다.
- seul 계정의 무신사·쿠팡 로그인도 같은 방법으로 seul이 직접 한다. 노트북 원격 접속을 seul에게도 열지, 사용자가 대신 열어 줄지 정한다.
- 방법(2026-11-18 정함): **Chrome 원격 데스크톱**(무료, Windows Home 가능, 휴대폰 앱). 노트북에 호스트를 설치하고 PIN을 정한다. 알림 메일을 받으면 휴대폰 앱으로 접속해 Aside의 그 계정 프로필에서 로그인한다(브라우저에 저장된 비밀번호 + [로그인], 문자 인증은 직접). 그다음 앱에서 [다시 로그인했어요]를 누른다.
- **회사 PC에는 원격 데스크톱을 깔지 않는다**(회사 보안 정책, Tailscale을 안 까는 것과 같은 이유). Aside가 회사 PC에 있는 동안은 외부에서 풀리면 PC로 돌아와 로그인한다.
- 무신사·쿠팡별 세션 유지·감지·알림 방법은 담당 분석을 종합해 **14절**에 적는다.

### 0-6. 진행 순서 (12절을 대신함)
1. 노트북 램 증설 가능 여부 확인 → Windows 11 정리(필요 없는 시작 프로그램 끄기) → 0-1의 상시 가동·자동 로그인·업데이트 설정.
2. WSL2 + Docker Engine(회사 PC 방식), Tailscale(Windows), **Chrome 원격 데스크톱 호스트(PIN)**, Aside 설치, 계정별 Aside 프로필 로그인(무신사·쿠팡, '로그인 상태 유지' 체크·비밀번호 브라우저 저장), Codex 로그인(워커 컨테이너).
3. 가비아 도메인 구매 → 네임서버를 Cloudflare로 → `*.home.도메인` → 노트북 Tailscale IP. Cloudflare API 토큰(그 zone의 DNS 편집만)을 만든다.
4. infra 1단계: Caddy(와일드카드 인증서) + Uptime Kuma + Dozzle을 띄우고 `status.home.도메인`을 확인한다.
5. blog-auto 서버 배포: 10절 항목과 공통 점검(`docs/audit/common.md`)의 '서버 이전 준비'를 고친 뒤 `blog.home.도메인`으로 연다. 개발 PC 데이터를 옮길지(DB 덤프·사진 볼륨 복원) 새로 시작할지 정한다.
6. 연결기를 서버 노트북 작업 스케줄러에 등록하고 `--api-base`를 서버 주소로 바꾼다. 회사 PC·집 PC 연결기는 끈다. 같은 계정 작업을 두 PC가 집지 않게 한다.
7. 알림(Gmail)과 백업(restic, 복원 시험).
8. 1~2주 실제로 돌려 보며 메모리·디스크를 재고 0-2 숫자를 고친다.

## 1. 목표와 원칙

- 프로젝트마다 서브도메인 하나(`blog.도메인`, `grafana.도메인` …).
- 관리 화면과 개인 서비스(blog-auto 포함)는 **비공개**: Tailscale에 연결된 내 기기와 공유받은 사람만 접속한다. 공개가 필요한 프로젝트만 따로 연다.
- 공유기 포트를 열지 않는다. 집 IP를 드러내지 않는다.
- 프로젝트별로 로그와 자원 사용량을 Grafana에서 나눠 본다.
- 전부 Docker Compose + 볼륨. 서버를 바꿔도 "레포 클론 → `.env` 복사 → 볼륨 복원 → `up -d`"로 끝나야 한다.
- 인프라 묶음과 앱은 서로 다른 compose 프로젝트다. 인프라를 다시 띄워도 앱은 멈추지 않고, 앱을 다시 띄워도 인프라는 그대로다.

## 2. 전체 구조

```
인터넷
 │  (공개 프로젝트만)
 ▼
Cloudflare ── Tunnel ──────────────┐
                                   │
내 기기 / 공유받은 사람              │
 │  Tailscale (100.x 사설망)         │
 ▼                                  ▼
┌──────────────── 서버 (노트북 → 나중에 작은 서버) ────────────────┐
│  infra (compose 프로젝트 "infra")                                  │
│   caddy        :443  서브도메인 → 컨테이너, *.도메인 와일드카드 HTTPS │
│   cloudflared        공개 서브도메인만 caddy로 넘김                  │
│   grafana  loki  alloy(로그 수집)  prometheus  cadvisor  node-exporter│
│   uptime-kuma        /health 감시 → 메일 알림                        │
│   backup (restic)    매일 DB 덤프 + 업로드 볼륨 → 외장 디스크/클라우드 │
│                                                                    │
│  공용 Docker 네트워크 "edge" (caddy ↔ 각 프로젝트의 웹 컨테이너)      │
│                                                                    │
│  blog-auto (compose 프로젝트 "blog-auto")  frontend는 edge에 연결   │
│  프로젝트2, 프로젝트3 …                                              │
└────────────────────────────────────────────────────────────────────┘
```

## 3. 도메인과 DNS

- 도메인은 Cloudflare(또는 Porkbun 등)에서 산다. **DNS는 Cloudflare**에 둔다(Tunnel과 DNS 인증을 같은 곳에서 하려고).
- 비공개 서비스용 레코드: `*.home.도메인` → 서버의 **Tailscale IP(100.x.y.z)**, A 레코드, 프록시 끔(회색 구름).
  - 공개 DNS에 사설 IP가 보이지만 Tailscale 밖에서는 접속할 수 없다. 서브도메인을 추가할 때 DNS를 다시 만질 필요가 없다.
  - 예: `blog.home.도메인`, `grafana.home.도메인`, `status.home.도메인`.
  - `home` 없이 `*.도메인`을 통째로 사설 IP로 보내도 되지만, 공개 서비스와 섞이지 않게 비공개는 한 단계 아래에 둔다.
- 공개 서비스용 레코드: Cloudflare Tunnel이 만든다(`app.도메인` → Tunnel). 필요해질 때만.

## 4. HTTPS: Caddy + DNS 인증

- Caddy가 Let's Encrypt 인증서를 **DNS-01**(Cloudflare API)로 받는다. 비공개 서브도메인도 포트를 열지 않고 HTTPS가 된다. `*.home.도메인` 와일드카드 인증서 하나로 모든 비공개 서브도메인을 처리한다.
- 공식 Caddy 이미지에는 Cloudflare DNS 모듈이 없어서 직접 빌드한다.

```dockerfile
# infra/caddy/Dockerfile
FROM caddy:X.Y.Z-builder AS builder
RUN xcaddy build --with github.com/caddy-dns/cloudflare
FROM caddy:X.Y.Z
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
```

- Cloudflare API 토큰은 **그 도메인(zone) 하나에 DNS 편집 권한만** 주고 `infra/.env`에 둔다.

```caddyfile
# infra/caddy/Caddyfile
{
	email {$ACME_EMAIL}
}

*.home.{$DOMAIN} {
	tls {
		dns cloudflare {$CLOUDFLARE_API_TOKEN}
	}

	@blog host blog.home.{$DOMAIN}
	handle @blog {
		reverse_proxy blog-auto-frontend-1:3000
	}

	@grafana host grafana.home.{$DOMAIN}
	handle @grafana {
		reverse_proxy grafana:3000
	}

	@status host status.home.{$DOMAIN}
	handle @status {
		reverse_proxy uptime-kuma:3001
	}

	handle {
		respond "없는 주소입니다" 404
	}
}
```

- 프로젝트가 늘면 `handle` 블록을 프로젝트별 파일로 나눠 `import sites/*.caddy`로 불러온다.
- 컨테이너 이름(`blog-auto-frontend-1`) 대신 각 프로젝트 compose에서 edge 네트워크 별칭(`aliases: [blog-auto-web]`)을 주면 이름이 바뀌어도 안전하다.

## 5. 접속: Tailscale

- 서버를 Tailscale 기기로 등록한다. Caddy가 받은 443 요청이 서버의 Tailscale IP로 들어오면 된다.
- **같이 관리하는 사람(1명)**: Tailscale 관리 화면 → Machines → 서버 → **Share**로 서버 한 대만 공유한다. 상대는 자기 계정으로 Tailscale을 설치해 수락한다. 내 다른 기기는 보이지 않는다.
- 접근 규칙(ACL)으로 공유받은 사람은 서버의 443만 허용한다(Grafana 등 관리 화면을 같이 보게 할지는 그때 정한다. 서브도메인 단위로 막으려면 Caddy에서 Tailscale 사용자별 허용을 추가해야 하므로, 처음에는 Grafana 자체 로그인으로 막는다).
- 지금 집 개발 PC에서 쓰는 `tailscale serve`(`ahn.….ts.net`)는 시험용이다. 서버가 생기면 끈다(`tailscale serve --https=443 off`).

## 6. 공개가 필요한 프로젝트: Cloudflare Tunnel

- `cloudflared` 컨테이너가 Cloudflare로 바깥 방향 연결을 맺고, `app.도메인` 요청을 Caddy(또는 그 서비스)로 넘긴다. 포트포워딩, 고정 IP, DDNS가 필요 없고 집 IP가 숨겨진다.
- 공개 서비스는 Cloudflare 쪽에서 요청 제한, 봇 차단을 켤 수 있다.
- **blog-auto는 공개하지 않는다**(계정 로그인으로만 잠겨 있고 회사 Codex 계정·쇼핑몰 로그인이 걸려 있다).

## 7. 모니터링: 프로젝트별로 나눠 보기

| 무엇 | 도구 | 프로젝트 구분 방법 |
|---|---|---|
| 로그 | Alloy → Loki → Grafana | Docker 라벨 `com.docker.compose.project`, `com.docker.compose.service`를 Loki 라벨 `project`, `service`로 |
| 컨테이너 CPU/메모리/네트워크 | cAdvisor → Prometheus → Grafana | 같은 compose 라벨 |
| 서버 전체(디스크, 온도, 메모리) | node-exporter → Prometheus | — |
| 살아 있나 | Uptime Kuma | 프로젝트마다 `/health` 등록, 알림은 메일(Gmail SMTP). 바깥 감시용은 로그인 없이 200 `ok`를 주는 `https://sseobom.oldcozy.com/api/healthz`(Access에서 이 경로만 Bypass, DB 안 읽음) |
| 실시간 로그 훑어보기(선택) | Dozzle | compose 프로젝트별 묶음 |

- 로그 수집은 **Grafana Alloy**를 쓴다(Promtail은 지원 종료 예정이라 새로 쓰지 않는다).
- blog-auto는 이미 표준 출력에 JSON 로그를 남기고 `job_id`, `stage`, `reference_id`를 넣는다. Loki에서 `{project="blog-auto"} | json | job_id="7"`처럼 글 하나의 흐름을 찾을 수 있다.
- 새 프로젝트를 만들 때 지킬 것: 표준 출력 JSON 로그, `/health`, 설정은 환경변수, 데이터는 볼륨. 이것만 지키면 인프라를 고치지 않고 모니터링에 자동으로 잡힌다.
- 보관 기간: Loki 로그 14~30일, Prometheus 지표 15~30일(디스크 크기 보고 정함).
- 알림: 처음에는 Uptime Kuma(서비스 다운)만. 익숙해지면 Grafana 경보(디스크 90%, 메모리, 오류 로그 급증)를 추가한다.

```alloy
// infra/alloy/config.alloy (초안)
discovery.docker "containers" {
  host = "unix:///var/run/docker.sock"
}

discovery.relabel "containers" {
  targets = discovery.docker.containers.targets
  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_project"]
    target_label  = "project"
  }
  rule {
    source_labels = ["__meta_docker_container_label_com_docker_compose_service"]
    target_label  = "service"
  }
}

loki.source.docker "containers" {
  host       = "unix:///var/run/docker.sock"
  targets    = discovery.relabel.containers.output
  forward_to = [loki.write.local.receiver]
}

loki.write "local" {
  endpoint {
    url = "http://loki:3100/loki/api/v1/push"
  }
}
```

## 8. infra compose 초안

```yaml
# infra/docker-compose.yml (초안, 버전은 만들 때 고정)
name: infra

networks:
  edge:
    name: edge          # 각 프로젝트가 external로 붙는 공용 네트워크
  internal: {}

services:
  caddy:
    build: ./caddy
    restart: unless-stopped
    ports: ["443:443", "80:80"]   # 서버의 Tailscale IP에만 묶을 수 있으면 "100.x.y.z:443:443"
    env_file: .env
    volumes:
      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    networks: [edge, internal]

  grafana:
    image: grafana/grafana:X.Y.Z
    restart: unless-stopped
    environment:
      GF_SECURITY_ADMIN_PASSWORD: ${GRAFANA_ADMIN_PASSWORD}
      GF_SERVER_ROOT_URL: https://grafana.home.${DOMAIN}
    volumes: [grafana:/var/lib/grafana, ./grafana/provisioning:/etc/grafana/provisioning:ro]
    networks: [internal]

  loki:
    image: grafana/loki:X.Y.Z
    restart: unless-stopped
    command: ["-config.file=/etc/loki/config.yaml"]
    volumes: [./loki/config.yaml:/etc/loki/config.yaml:ro, loki:/loki]
    networks: [internal]

  alloy:
    image: grafana/alloy:X.Y.Z
    restart: unless-stopped
    command: ["run", "/etc/alloy/config.alloy"]
    volumes:
      - ./alloy/config.alloy:/etc/alloy/config.alloy:ro
      - /var/run/docker.sock:/var/run/docker.sock:ro
    networks: [internal]

  prometheus:
    image: prom/prometheus:vX.Y.Z
    restart: unless-stopped
    command: ["--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.retention.time=30d"]
    volumes: [./prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro, prometheus:/prometheus]
    networks: [internal]

  cadvisor:
    image: gcr.io/cadvisor/cadvisor:vX.Y.Z
    restart: unless-stopped
    privileged: true
    volumes:
      - /:/rootfs:ro
      - /var/run:/var/run:ro
      - /sys:/sys:ro
      - /var/lib/docker/:/var/lib/docker:ro
    networks: [internal]

  node-exporter:
    image: prom/node-exporter:vX.Y.Z
    restart: unless-stopped
    pid: host
    volumes: ["/:/host:ro,rslave"]
    command: ["--path.rootfs=/host"]
    networks: [internal]

  uptime-kuma:
    image: louislam/uptime-kuma:X
    restart: unless-stopped
    volumes: [uptime_kuma:/app/data]
    networks: [edge, internal]   # 각 프로젝트의 /health를 edge로 직접 확인

  cloudflared:                  # 공개 프로젝트가 생길 때만 켠다
    image: cloudflare/cloudflared:X.Y.Z
    restart: unless-stopped
    command: ["tunnel", "run"]
    environment:
      TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN}
    networks: [edge]
    profiles: [public]

volumes:
  caddy_data: {}
  caddy_config: {}
  grafana: {}
  loki: {}
  prometheus: {}
  uptime_kuma: {}
```

`infra/.env` (커밋하지 않음): `DOMAIN`, `ACME_EMAIL`, `CLOUDFLARE_API_TOKEN`, `GRAFANA_ADMIN_PASSWORD`, `CLOUDFLARE_TUNNEL_TOKEN`, 백업 대상 접속 정보.

예상 메모리(대략): Caddy 30MB, Grafana 150~250MB, Loki 150~300MB, Alloy 100~200MB, Prometheus 200~400MB, cAdvisor 100~200MB, node-exporter 20MB, Uptime Kuma 100~150MB → **합계 약 1~1.5GB**. blog-auto는 Postgres 100MB, 백엔드·워커 각 150MB(+ 글 생성 중 Codex 300MB 안팎), 프런트 150~250MB → 약 0.7~1GB.

- RAM 8GB 이하이면 Grafana·Loki·Prometheus·cAdvisor 대신 **Dozzle + Uptime Kuma**로 시작하고, 서버를 바꿀 때 위 구성으로 넘어간다.
- RAM 16GB 이상이면 처음부터 위 구성으로 간다.

## 9. 백업

- 노트북 디스크 하나는 백업이 아니다. **다른 장소**에 둔다(외장 디스크 + 클라우드 중 최소 하나, 가능하면 둘).
- 대상: 각 프로젝트의 DB(덤프), 업로드 볼륨(blog-auto 사진), 인프라 설정 볼륨(Grafana, Uptime Kuma). Codex 로그인 정보는 백업하지 않는다(다시 로그인하면 됨).
- 방법: restic 컨테이너가 매일 밤 `pg_dump` 결과와 볼륨을 암호화해 올린다. 보관은 일 7개, 주 4개, 월 6개.
- **복원 시험**을 한 번은 해 본다(새 서버로 옮기는 연습을 겸함).

## 10. blog-auto를 서버에 올릴 때 바꿀 것

| 무엇 | 지금 | 서버 |
|---|---|---|
| 포트 | 백엔드 8000, 프런트 3000을 호스트에 엶 | 둘 다 닫는다. 프런트만 `edge` 네트워크에 붙이고 Caddy가 연결. 백엔드 `/docs` 노출도 사라짐 |
| 쿠키 | `SESSION_COOKIE_SECURE=false` | `true` (HTTPS로만 접속) |
| 로그인 실패 제한 | 아이디별 5회/분 + 전체 20회/분(접속자 구분 없음) | 접속한 사람(IP 또는 Tailscale 사용자) 기준으로. Caddy 뒤라서 `X-Forwarded-For`를 믿을 프록시 설정 필요 |
| 프런트 | 개발 서버(`next dev`, `allowedDevOrigins`) | 운영 빌드(`target: prod`, 이미 있음) |
| 실행 | `docker compose up` | `docker compose -f docker-compose.yml -f docker-compose.server.yml up -d --build` (서버용 덮어쓰기 파일: 포트 제거, edge 연결) |
| 감시 | 없음 | Uptime Kuma에 `/health`(백엔드)와 프런트 주소 등록. 워커는 `/api/status`의 `worker.alive`를 키워드 감시 |

이 항목들은 blog-auto 레포 쪽 작업이다(메인 담당). 서버 배포 직전에 묶어서 한다. 자세한 목록은 `docs/audit/common.md` '서버 이전 준비'와 BACKLOG '서버 이전 준비 묶음'.

## 11. 서버 운영체제

> 2026-11-18: Aside(Linux판 없음) 때문에 **B(Windows + WSL2)로 바꿈**. 0-1절 참고. 아래 표는 당시 비교로 남겨 둔다.

| 선택 | 장점 | 단점 |
|---|---|---|
| **A. 노트북을 Ubuntu Server로 새로 설치 (추천, 노트북을 서버 전용으로 쓸 때)** | Docker, Tailscale, 백업이 리눅스에서 가장 단순하고 안정적. WSL 유휴 종료, Windows 업데이트 재부팅, 절전 문제가 없다. 나중에 작은 서버로 옮길 때도 같은 환경 | Windows를 못 쓴다 |
| B. Windows + WSL2 Ubuntu + Docker Engine (회사 PC와 같은 방식) | Windows를 계속 쓸 수 있다 | WSL 유휴 종료 설정(`.wslconfig`), Windows 업데이트 재부팅, 포트 전달(Tailscale은 WSL 안에 설치 권장, 또는 WSL `networkingMode=mirrored`)을 신경 써야 한다 |

상시 가동 설정(공통): 절전 해제, 덮개를 닫아도 계속 동작, 충전 한도 60~80%(배터리 부풂 방지), 정전 후 자동 켜짐(BIOS에 있으면), Docker 서비스 부팅 시 자동 시작.

## 12. 진행 순서

1. **지금**: 집 개발 PC + `tailscale serve`로 휴대폰 테스트를 마친다. 같이 관리할 사람에게는 집 PC를 Tailscale로 공유한다(임시).
2. **서버 기본 세팅**: OS(11절), 상시 가동, Docker, Tailscale. 앱과 무관하므로 먼저 해도 된다.
3. **도메인 구매**, DNS를 Cloudflare로. `*.home.도메인` → 서버 Tailscale IP. Cloudflare API 토큰 발급(DNS 편집, 그 zone만).
4. **infra 레포 1단계**: Caddy(와일드카드 인증서) + Uptime Kuma. `status.home.도메인`이 HTTPS로 열리면 성공.
5. **blog-auto 서버 배포**: 10절의 수정 후 `blog.home.도메인`으로. 같이 관리하는 사람에게 서버를 Tailscale 공유하고 집 PC 공유는 끊는다. Codex 로그인은 서버 워커에서 다시 한다.
6. **백업**: restic + 복원 시험.
7. **infra 2단계**: Grafana + Loki + Alloy + Prometheus + cAdvisor + node-exporter(RAM이 되면). blog-auto 대시보드(오류 로그, 글 생성 시간, 컨테이너 자원).
8. 필요해지면: 공개 프로젝트용 Cloudflare Tunnel, GitHub Actions 자동 배포(서버에서 `git pull && up -d --build`), Grafana 경보.
9. 작은 서버로 옮길 때: 새 서버에 2단계 → 레포들 클론, `.env` 복사 → 백업에서 볼륨 복원 → `up -d` → DNS의 `*.home` 레코드를 새 서버 Tailscale IP로 변경.

## 13. 정해야 할 것

- ~~서버 노트북 사양~~ → 램 8GB·SSD 256GB·내장 그래픽(2026-11-18). 램 증설 가능 여부는 아직 모름.
- ~~서버 OS~~ → Windows + WSL2(0-1절).
- 도메인 이름(등록 업체는 가비아, DNS는 Cloudflare로).
- 노트북 원격 접속(로그인 다시 하기)을 seul에게도 열지.
- 개발 PC 데이터(글·사진·체험단 기록)를 서버로 옮길지, 새로 시작할지.
- ~~알림 받을 곳~~ → Gmail(2026-11-18).
- 백업 장소: 외장 디스크, 클라우드(Backblaze B2, Cloudflare R2 등) 중 무엇.
- 같이 관리하는 사람에게 Grafana 같은 관리 화면도 열지.

## 14. 로그인 유지 (2026-11-18, 담당별 분석 종합)

서버에서 사람 손이 가는 로그인은 세 가지다. 근거는 `docs/audit/trials.md`(무신사), `docs/audit/reviews.md`(쿠팡), `docs/audit/blog.md`(Codex)의 2절이다.

| 무엇 | 어디에 남나 | 얼마나 가나(알려진 것) | 지금 풀리면 |
|---|---|---|---|
| 무신사 | 계정별 Aside 프로필(브라우저 쿠키) | '로그인 상태 유지'를 체크하면 오래 간다(정확한 기간은 모름). 새 기기·비밀번호 변경·보안 점검 때 풀린다 | 결과 확인·신청은 실패하고 배너가 뜬다. 고르기는 풀려도 성공으로 보여 못 알아챈다(T2). 실패한 자동 확인은 24시간 뒤에야 다시 돈다(T3) |
| 쿠팡 | 계정별 Aside 프로필 | 같음. 리뷰 작성 화면에서 다시 인증을 물을 수 있다(추정) | 가져오기 칸에만 문구가 뜬다. 하루 한 번 헛돌고(R5), 등록 대기 후기는 하나씩 실패한다(R6) |
| Codex(회사 ChatGPT Business) | 워커 볼륨 `codex_home` | access_token은 10일 유효이고 CLI가 스스로 갱신한다. 갱신이 끊기면 다시 로그인해야 한다 | 대기 중인 일이 있을 때만 알 수 있다(B2). 다시 로그인은 서버 터미널에서만 된다(B1) |

### 14-1. 정한 원칙 (세 담당이 같은 결론)
- **자동 로그인은 하지 않는다.** Aside나 앱이 저장된 비밀번호로 직접 로그인하는 방식은 네이버 보호조치 전례가 있다. 캡차·본인인증을 넘기는 일은 우회에 가깝고, 비밀번호가 로그·세션 기록에 남을 수 있으며, 우리 규칙(대리 입력·탐지 회피 금지)과도 충돌한다.
- **풀리지 않게**: 처음 로그인할 때 '로그인 상태 유지'를 켠다. 매일 도는 결과 확인·고르기·가져오기가 로그인된 페이지를 열어 세션을 쓰므로, 따로 세션을 연장하는 장치는 두지 않는다.
- **빨리 알기**: 서비스별·계정별 **로그인 상태**(ok/풀림/모름, 마지막 확인 시각)를 서버 한 곳에 둔다. 작업 결과로 갱신하고, 하루 한 번 1분짜리 '로그인 확인' 작업(읽기만)을 돌린다. 화면 배너·홈·휴대폰 알림이 모두 이 값을 본다(T2·T4·T9·T13·R5·B2).
- **풀리면 멈추기**: 그 계정의 그 서비스 작업(자동 고르기·결과 확인·가져오기·등록)을 '로그인 기다림'으로 멈춘다. 하나씩 실패시키지 않는다(R6).
- **다시 로그인은 사람이**:
  - 무신사·쿠팡은 휴대폰이나 PC에서 Tailscale 원격 데스크톱으로 노트북의 Aside를 열어 직접 로그인한다. Aside 비밀번호 저장 자동 채우기는 사람이 로그인할 때만 쓴다.
  - Codex는 앱 화면에서 기기 코드(device-auth)를 보여 주고, 사용자가 휴대폰으로 승인한다(관리자만).
  - 다시 로그인한 뒤 [다시 로그인했어요]를 누르면 바로 확인 작업을 돌린다. 성공하면 멈춘 작업과 미뤄진 자동 작업을 곧바로 이어 간다(T3).
- **알림**: 0-4절의 Gmail이다(계정별은 각자 메일 주소). 풀림을 처음 알았을 때 한 번, 하루 지나도 그대로면 한 번 더 보낸다.

### 14-2. 같이 고칠 것
- Aside 시간 제한이 지나도 세션이 계속 돈다(T1·R1). 같은 프로필에서 작업이 겹치고 신청·등록이 중복될 수 있다. 공용 `run_aside`에서 `aside session stop`을 부른다.
- Aside 실패 이유를 크레딧 부족·시간 초과·로그인·프로필 없음·기타로 나눈다(T4·T7). 지금은 모든 점검 실패가 '로그인 풀림'으로 뜬다.
- 자동 작업 시각을 나눈다: 고르기 09시, 쿠팡 가져오기 10시(T11). 램 8GB에서 Aside 세션 두 개가 동시에 뜨는 것을 피한다.
- 서버로 옮기면 Aside 프로필 id가 바뀐다. 계정 관리에서 `aside_profile`을 다시 연결한다(`python -m app.users set-aside-profile`).

### 14-3. 작업 나누기 (BACKLOG '다음'의 '로그인 상태' 묶음)
| 누가 | 무엇 |
|---|---|
| 메인 | 로그인 상태 표(DB), 공통 알림 모듈(`notify.py`, Gmail)과 계정별 알림 메일 주소 칸, 홈 배너 틀 |
| 체험단 | 무신사 로그인 확인 작업, 고르기 답의 `logged_in`, 실패 분류, 멈춤·이어 가기, 공용 `run_aside` 세션 멈춤 |
| 후기 | 쿠팡 로그인 상태 반영, 자동 가져오기·등록 멈춤, [다시 로그인했어요] |
| 블로그 | Codex 만료 즉시 알림, 앱 화면 기기 코드 로그인, 한도 오류에 풀리는 시각 넣기 |
| 카드뉴스 | Codex 만료 때 'AI 없이 직접 쓰기'(C3) |
