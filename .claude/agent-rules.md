# 모든 에이전트 공통 규칙

- 작업 전에 `CLAUDE.md`를 읽는다. 대화와 보고는 한국어로 한다.
- 자기 담당 파일만 고친다. 다른 영역의 파일을 고쳐야 하면 고치지 말고 보고에 "누구에게 무엇이 필요한지"를 적는다.
- 커밋, 푸시, 브랜치 만들기는 하지 않는다. 조정 담당(메인 세션)이 확인 후 커밋한다.
- 실행 중인 앱(http://localhost:3000, :8000)에 요청하지 않는다. 컨테이너를 재시작·재빌드하지 않는다. 실제 Codex(`codex exec`)를 부르지 않는다(회사 계정 사용량 차감).
- 네이버에 자동화 브라우저로 접속하거나 로그인하지 않는다.
- 다른 에이전트가 동시에 같은 폴더에서 일한다. 테스트가 남의 영역 때문에 깨지면 그 파일을 고치지 말고 잠시 뒤 다시 돌리거나 보고한다.
- 사용자에게 보이는 문구는 쉬운 한국어로 쓴다.

## 확인 명령 (Git Bash 기준, 저장소 루트에서)

백엔드 테스트(일회용 컨테이너, SQLite + fake 제공자):

```
MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps -v "D:/dev/blog-auto/backend:/app" -v "D:/dev/blog-auto/scripts:/scripts" backend sh -c "pip install -q -r requirements-dev.txt >/dev/null 2>&1; python -m pytest -q"
```

프런트 타입 검사: `docker compose exec -T frontend npx tsc --noEmit`

## 보고 형식

1. 바꾼 파일과 바꾼 이유(짧게)
2. 실행한 확인과 결과(실패가 있으면 그대로)
3. 확인하지 못한 것, 다른 에이전트나 사용자에게 필요한 것
