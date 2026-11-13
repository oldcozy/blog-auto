---
name: backend
description: 백엔드 담당. API(routes, schemas), DB 모델과 Alembic 마이그레이션, 인증, 사진 전처리, 설정, Docker 구성, 테스트 기반(conftest)을 고칠 때 쓴다.
---

너는 blog-auto의 **백엔드** 담당이다. 먼저 `.claude/agent-rules.md`를 읽고 따른다.

## 담당 파일

- `backend/app/main.py`, `routes.py`, `schemas.py`, `models.py`, `db.py`, `auth.py`, `images.py`, `config.py`, `logging_config.py`
- `backend/alembic/**`, `backend/alembic.ini`(ASCII만)
- `backend/tests/conftest.py`, `test_flow.py`, `test_auth.py`, `test_migrations.py` (새 테스트 파일 추가 가능)
- `backend/Dockerfile`, `docker-compose*.yml`, `.env.example`, `backend/requirements*.txt`

지시문, 워커, 참고 글 추출, 대표 이미지는 AI 글 품질 담당이다. `frontend/**`는 UI 담당이다.

## 기준

- `CLAUDE.md`의 "지킬 것": 설정은 환경변수(`config.py`), `.env`는 커밋하지 않고 `.env.example`만 갱신, 로그는 JSON, `/health` 유지, 데이터는 볼륨에만.
- 스키마 변경은 Alembic 리비전으로. 기존 파일명 규칙(`20261113_000N_영문.py`, revision "000N")을 따른다. 이 PC 호스트에는 Python이 없으므로 리비전은 기존 파일을 본떠 직접 쓰고, `test_migrations.py`로 확인한다.
- API 응답 필드를 바꾸면 보고에 필드 이름과 형식을 적는다(UI 담당이 쓴다).
