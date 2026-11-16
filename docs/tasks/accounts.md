# 작업: 계정(2명)과 계정별 데이터 분리 (2026-11-16)

작업 폴더: **`D:\dev\blog-auto-accounts`(git worktree, 브랜치 `accounts`)**. 실행 중인 개발 앱(`D:\dev\blog-auto`, Docker가 연결)은 사용자가 체험단 재테스트 중이므로 **절대 건드리지 않는다**(그 폴더의 파일 수정, Docker 재시작, 연결기 재시작 모두 금지). 테스트는 이 worktree에서 돌린다.

## 사용자 결정
- 사용자 포함 2명이 집 개발 PC(나중에 서버 노트북)에 띄운 앱을 같이 쓴다. 인터넷 공개 없음(Tailscale).
- **계정별 로그인**(아이디·비밀번호). 첫 계정은 관리자이고, 관리자가 두 번째 계정을 만든다.
- **블로그 글**: 계정별. 목록은 "내 글 / 다른 사람 글"로 구분해서 볼 수 있다. 다른 사람 글은 **보기만**(수정·승인·삭제·다시 쓰기·복사 외 변경 불가).
- **카드뉴스**: 계정별. 카드뉴스에는 자기 글만 넣는다. 목록은 "내 카드뉴스 / 다른 사람 카드뉴스"(보기만).
- **체험단**: 계정별로 완전히 분리(후보, 신청 기록, 취향 문구, 신청 설정, 중복 방지 목록, 고르기·신청 작업). 다른 사람 것은 보이지 않는다.
- 문체 샘플, 참고 블로그, 인스타 브랜드 설정도 계정별.
- 블로그 초안은 두 계정 모두 같은 Codex(회사 계정)로 쓴다(사용자 승인). 계정별 블로그 사용 막기 옵션은 필요 없다.
- **체험단 신청은 같은 PC의 Aside에서 계정마다 다른 브라우저 프로필**로 한다. 상대방은 자기 Aside 프로필에서 직접 무신사에 로그인한다. 앱 계정마다 `aside_profile`(Aside 브라우저 프로필 id, `aside host profiles`의 PROFILE 값)을 연결하고, 연결기는 작업 주인의 프로필로만 `aside exec --profile <id>`를 실행한다. **프로필이 없는 계정의 작업은 실행하지 않는다**(다른 사람 무신사 계정으로 신청되는 사고 방지). AI 구독은 같은 Aside 계정(사용자의 Claude)을 공유해도 된다(사용자 승인).
- 앞서 합의한 정리도 이 브랜치에서 함께: **"에이전트가 신청" 카드의 상품별 진행·결과 목록을 없애고**, 체험단마다 마지막 신청 결과(결과 종류, 시각, 고른 옵션, 동의, 패널티 요약, 이유, Aside 세션)를 저장해 **신청함·AI 후보 카드에 보여 준다**.

## 계약

### 백엔드
1. **users 테이블**(Alembic 0021~): id, username(소문자·숫자·밑줄 3~30, 유일), display_name, password_hash(표준 라이브러리 `hashlib.scrypt` + 무작위 salt, 상수 시간 비교), is_admin, aside_profile(String 100, nullable), disabled, created_at, updated_at.
2. **소유자 칸** `owner_id`(FK users, 처음에는 nullable): posts, style_samples, reference_styles, collections, insta_brand(계정당 1행), trials, trial_settings(계정당 1행), trial_picks, trial_executions. photos·post_versions·collection_items는 부모를 따라간다. worker_state, trial_agent_connection은 전역 유지. 유일 제약은 계정 단위로 바꾼다(예: trials의 `(source, source_key)` → `(owner_id, source, source_key)`).
3. **첫 관리자 만들기**: `python -m app.users create --username <id> --display-name <이름> --admin` (비밀번호는 표준 입력 또는 `--password-stdin`, 화면에 찍지 않음). 첫 관리자를 만들 때 owner_id가 비어 있는 기존 데이터를 **전부 그 관리자 소유로** 옮긴다. `python -m app.users list`, `set-password`, `set-aside-profile` 하위 명령. Docker: `docker compose exec backend python -m app.users ...`.
4. **로그인**: `POST /api/login {username, password}` → 서명 쿠키에 user id와 비밀번호 버전(바꾸면 기존 세션 무효). `GET /api/session` → `{authenticated, user: {id, username, display_name, is_admin, has_aside_profile}}`. 로그인 실패 제한은 아이디별+전체. 기존 `APP_PASSWORD` 단일 비밀번호 방식은 **사용자가 한 명도 없을 때만** 관리자 만들기 안내를 위한 임시 수단으로 남기거나 제거(판단해서 보고). **테스트·개발용 잠금 해제 모드**(APP_PASSWORD 비고 users 없음)에서는 자동으로 만든 기본 사용자 하나로 동작해 기존 테스트가 대부분 그대로 통과하게 한다.
5. **권한 규칙**: 모든 API에 현재 사용자 주입(의존성). 자기 소유만 수정·삭제·승인·다시 쓰기·카드뉴스 포함 가능. 블로그 글·카드뉴스는 `?scope=mine|others`(기본 mine)로 목록을 나누고, 다른 사람 것은 GET만 허용하며 응답에 `owner: {id, display_name}`와 `can_edit`를 붙인다. 사진 내려받기도 같은 규칙(다른 사람 글 사진은 보기만 가능). 체험단·문체·참고 블로그·인스타 설정은 자기 것만(다른 사람 것은 404).
6. **관리자 API**: `GET/POST /api/users`, `PATCH /api/users/{id}`(display_name, 비밀번호 재설정, aside_profile, disabled), 자기 자신 관리자 해제 금지. 일반 사용자: `PATCH /api/me`(display_name, 비밀번호 변경 시 현재 비밀번호 확인).
7. **체험단 실행 큐**: 동시 실행 제한은 연결기(Aside 한 대) 기준으로 유지하되, 계정마다 대기 작업 1개씩 가능하게(먼저 만든 것부터 처리). 연결기 claim 응답(신청·고르기 모두)에 작업 주인의 `aside_profile`을 넣고, 주인에게 프로필이 없으면 그 작업을 실패/확인 필요로 닫고("Aside 프로필이 연결되지 않았어요. 관리자에게 요청하세요") 다음 작업으로. 고르기 제외 목록·신청 설정·최근 취향 문구는 주인 기준.
8. **마지막 신청 결과**: trials에 `last_result_status`, `last_result_detail`(옵션·동의·패널티·이유 요약), `last_result_session`, `last_result_at`. report 때 저장(applied/already/failed/skipped/blocked/unknown 모두).
9. 연결기(`scripts/trial_agent.py`): claim 응답의 `aside_profile`로 `--profile`을 붙인다. 프로필이 비어 있으면 실행하지 않고 서버에 실패를 보고. `TRIAL_AGENT_ASIDE_PROFILE` 환경변수는 제거하거나 "작업에 프로필이 없을 때도 쓰지 않음"으로(다른 계정으로 신청되면 안 되므로 기본 프로필 대체 금지).
10. 테스트: 두 사용자로 소유·조회·권한(403/404), 다른 사람 글 보기만, 카드뉴스에 남의 글 넣기 거절, 체험단 분리와 제외 목록 분리, 연결기 프로필 전달·프로필 없는 작업 거절, 첫 관리자 생성 시 기존 데이터 이전, 로그인·세션 무효화, 마이그레이션 올리기·되돌리기와 기존 데이터 유지.

### 화면
1. 로그인 화면: 아이디·비밀번호.
2. 상단 메뉴 오른쪽에 내 이름과 [계정](비밀번호 변경), 관리자에게는 [사용자 관리](`/admin/users`: 목록, 만들기, 비밀번호 재설정, Aside 프로필 id 입력, 사용 중지).
3. 내 글 목록: 탭 **내 글 / 다른 사람 글**. 다른 사람 글은 작성자 이름 표시, 글 화면은 보기 전용(수정·승인·삭제·다시 쓰기·수정 요청·대표 이미지 만들기 버튼 숨김. 복사는 허용해도 됨).
4. 카드뉴스 목록도 **내 카드뉴스 / 다른 사람 카드뉴스**, 남의 것은 보기 전용.
5. 체험단: 자기 것만. Aside 프로필이 연결되지 않았으면 신청·고르기 버튼 대신 "관리자에게 Aside 프로필 연결을 요청하세요" 안내.
6. "에이전트가 신청" 카드의 **상품별 진행·결과 목록 제거**(진행 중 n/N, 상태, 전체 메시지, 중단만 유지). 체험단 카드에 마지막 신청 결과 한두 줄(신청함: 옵션·동의·패널티 요약 / 멈춤: 이유).

## 끝났다는 근거
백엔드 전체 pytest 통과, 프런트 tsc 통과, 이 문서의 테스트 항목 충족. 문서: `CLAUDE.md` 구조·결정 갱신, `docs/HANDOFF.md`에 "계정 기능 적용 순서"(마이그레이션, 첫 관리자 만들기 명령, 두 번째 계정, Aside 프로필 만들기·연결, 연결기 재시작) 추가.
