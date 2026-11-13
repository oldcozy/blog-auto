# 인프라 설계 (2026-11-13 초안)

blog-auto와 앞으로 만들 프로젝트들이 함께 쓰는 서버 인프라 설계다. 지금은 서버 노트북 한 대에 올리고, 나중에 작은 서버로 옮길 때도 이 구조를 그대로 가져간다. 인프라는 이 레포가 아니라 **별도 레포(`infra`)** 로 만든다. 이 문서는 그 레포를 만들 때의 설계도이고, 만든 뒤에는 그 레포로 옮긴다.

아래 compose와 설정은 **초안**이다. 이미지 버전(`X.Y.Z`)은 만들 때 그 시점의 안정 버전으로 확인해 고정한다(`latest` 금지).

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
│   uptime-kuma        /health 감시 → 텔레그램/디스코드 알림           │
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
- **blog-auto는 공개하지 않는다**(비밀번호 하나로만 잠겨 있고 회사 Codex 계정이 걸려 있다).

## 7. 모니터링: 프로젝트별로 나눠 보기

| 무엇 | 도구 | 프로젝트 구분 방법 |
|---|---|---|
| 로그 | Alloy → Loki → Grafana | Docker 라벨 `com.docker.compose.project`, `com.docker.compose.service`를 Loki 라벨 `project`, `service`로 |
| 컨테이너 CPU/메모리/네트워크 | cAdvisor → Prometheus → Grafana | 같은 compose 라벨 |
| 서버 전체(디스크, 온도, 메모리) | node-exporter → Prometheus | — |
| 살아 있나 | Uptime Kuma | 프로젝트마다 `/health` 등록, 알림은 텔레그램/디스코드 |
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
| 로그인 실패 제한 | 전체 기준(남이 틀리면 나도 막힘) | 접속한 사람(IP 또는 Tailscale 사용자) 기준으로. Caddy 뒤라서 `X-Forwarded-For`를 믿을 프록시 설정 필요 |
| 프런트 | 개발 서버(`next dev`, `allowedDevOrigins`) | 운영 빌드(`target: prod`, 이미 있음) |
| 실행 | `docker compose up` | `docker compose -f docker-compose.yml -f docker-compose.server.yml up -d --build` (서버용 덮어쓰기 파일: 포트 제거, edge 연결) |
| 감시 | 없음 | Uptime Kuma에 `/health`(백엔드)와 프런트 주소 등록. 워커는 `/api/status`의 `worker.alive`를 키워드 감시 |

이 항목들은 blog-auto 레포 쪽 작업이다(백엔드 담당). 서버 배포 직전에 묶어서 한다.

## 11. 서버 운영체제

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

- 서버 노트북 사양: RAM, 저장 공간(8절의 1단계/2단계 범위가 갈린다).
- 서버 OS: A(Ubuntu Server) 또는 B(Windows + WSL).
- 도메인 이름과 등록 업체.
- 알림 받을 곳: 텔레그램 또는 디스코드.
- 백업 장소: 외장 디스크, 클라우드(Backblaze B2, Cloudflare R2 등) 중 무엇.
- 같이 관리하는 사람에게 Grafana 같은 관리 화면도 열지.
