# blog-auto

사진과 간단한 방향성 메모를 올리면 AI가 블로그 초안을 작성하고, 사용자가 미리보기에서 수정·승인하면 워드프레스에 발행하는 개인용 서비스. 사용자는 1명이다.

## 결정사항

- **플랫폼**: 네이버 블로그(2026-11-13 워드프레스에서 변경, 사용자 결정). 공식 글쓰기 API가 없어 발행 방식은 5단계 전에 정한다. 후보: (a) 초안까지만 만들고 사용자가 직접 붙여넣기, (b) 브라우저 자동화로 네이버 임시저장까지만 하고 발행 버튼은 사용자가 누름, (c) 브라우저 자동화로 발행까지. 로그인은 사용자가 직접 하고 세션만 재사용한다(비밀번호를 코드나 설정에 넣지 않는다). 뼈대에 남아 있는 테스트용 워드프레스 컨테이너와 `WORDPRESS_*` 설정은 발행 방식이 정해지면 정리한다.
- **스택**: 백엔드 Python 3.12 + FastAPI, 프런트 Next.js(반응형, 휴대폰 우선), DB Postgres, 전부 Docker Compose.
- **발행 흐름**: 초안 생성 → 미리보기/수정 → 승인 → 발행. 승인 없는 완전 자동 발행은 하지 않는다.
- **AI**: 제공자를 설정으로 교체할 수 있게 만든다(anthropic, gemini, ollama). 본문 작성은 API, 사진 분석 같은 보조 단계는 Ollama 선택 가능. 기본값은 전부 API.
- **AI 비용**: 사용 가능한 계정은 회사 ChatGPT Business와 Claude Team뿐이고 개인 구독은 없다. 3단계에서 구독 사용량을 쓰는 제공자를 실험하되, 언제든 API로 되돌릴 수 있어야 한다.
  - 1순위 `codex`: Codex CLI를 ChatGPT 계정으로 로그인해 비대화형 실행(Business에 포함). 2026-11-13 codex-cli 0.168.0에서 동작 확인: `codex exec --skip-git-repo-check --ephemeral -s read-only -i <사진> --output-schema <스키마.json> -o <결과.json> "<지시문>"` 으로 사진 분석 결과를 정해진 JSON 형식으로 받는다(합성 이미지 1장 기준 약 9초, 토큰 약 2만). 실제 사진으로 글 품질과 한도 차감은 아직 미확인.
  - 2순위 "Sign in with ChatGPT" 직접 연동: Business도 구독 사용량 연동 대상이지만(2026-11-13 OpenAI 도움말 기준) 참여 앱과 등록된 오픈소스 클라이언트만 가능하고, 워크스페이스 관리자가 앱별로 허용해야 한다. 자체 제작 비공개 앱이 등록 가능한지는 미확인(개발 문서 https://developers.openai.com/siwc/quickstart 는 오픈소스 앱의 사용량 연동을 Plus/Pro로 안내).
- **작업 큐**: 별도 큐 서버 없이 Postgres 테이블을 워커가 꺼내 처리한다.

## 구조

- `backend/app/` — FastAPI 앱(`main.py`)과 워커(`worker.py`). 같은 이미지를 명령만 바꿔 쓴다.
- `frontend/` — Next.js. 브라우저의 `/api/*` 요청은 프런트가 백엔드로 넘긴다(`next.config.ts`).
- `docker-compose.yml` — 서버에서도 그대로 쓰는 기본 구성.
- `docker-compose.override.yml` — 개발 전용(코드 즉시 반영, 테스트용 워드프레스). 개발 PC에서 자동으로 합쳐진다.

## 실행

```
copy .env.example .env      # 처음 한 번, 값 채우기
docker compose up --build   # 개발 PC
```

- 프런트 http://localhost:3000 · 백엔드 http://localhost:8000 · 테스트용 워드프레스 http://localhost:8080
- 서버: `docker compose -f docker-compose.yml up -d --build` (override 제외)

## 지킬 것 (서버 노트북 이전 대비)

서비스는 나중에 GPU 없는 상시 가동 서버 노트북으로 옮긴다. 코드 수정 없이 옮길 수 있도록:

- 설정은 전부 환경변수로. `.env`는 커밋하지 않고 `.env.example`만 갱신한다.
- 로그는 표준 출력에 JSON으로(`logging_config.py`). 작업 관련 로그에는 `extra={"job_id": ..., "stage": ...}`를 넣는다.
- `/health`는 가동 감시용으로 유지한다.
- 데이터(DB, 업로드 사진)는 Docker 볼륨에만 둔다.
- Ollama에 의존하는 단계는 반드시 API로 대체 가능해야 한다.

## 개발 단계

1. 뼈대: 컨테이너가 전부 뜨고 서로 연결 ← 파일 작성 완료, Docker 실행 확인은 아직
2. 사진 업로드와 전처리(EXIF GPS 제거, HEIC 변환, 리사이즈, 회전 보정)
3. AI 초안 생성(사진 분석 → 본문 작성)
4. 미리보기, 수정, 승인 화면
5. 워드프레스 발행(발행 이력, 실패 시 재시도)
6. 휴대폰에서 같은 와이파이로 전체 흐름 테스트

이후: 서버 노트북 배포(Tailscale, Caddy, Dozzle, Uptime Kuma, 백업은 별도 인프라 묶음으로 관리).

## 작업 환경

- 집 개발 데스크톱이 메인(RTX 5060 8GB, Docker 있음). 회사 PC에는 Docker가 없어 코드 작성과 개별 실행만 가능하다.
- 회사 PC에는 실제 시크릿을 두지 않는다.
- Claude Code 플러그인 context mode, frontend design을 PC마다 설치해서 쓴다.
