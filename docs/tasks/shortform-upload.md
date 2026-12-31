# 숏폼을 앱에서 유튜브에 공개로 올리기 (#226, #221의 1단계)

최종 승인한 숏폼을 사용자가 마지막 확인에서 누르면 유튜브 쇼츠에 **공개로** 올린다. 인스타는 다음 단계(표의 `platform` 칸만 미리 두었다).
코드: `backend/app/social/`, 화면 `frontend/app/shortform/[id]/YoutubeUpload.tsx`·`frontend/app/account/YoutubeConnect.tsx`, 시험 `backend/tests/test_social_youtube.py`(가짜 구글 `tests/fake_google.py`).

## 처음 한 번
1. 서버 `.env`에 `SESSION_SECRET`(32바이트 이상)과 `PUBLIC_BASE_URL`(https 주소)이 있어야 한다. 없으면 화면이 까닭을 말하고 막는다. 새 환경변수는 없다.
2. 관리자가 구글 클라우드에서 프로젝트를 만들고 YouTube Data API v3을 켠 뒤, "웹 애플리케이션" 클라이언트를 만든다. 승인된 리디렉션 URI에는 계정 관리 화면의 **돌아올 주소**를 붙여 넣는다.
3. 받은 Client ID·Client secret을 계정 관리 → 유튜브 연결 → 구글 앱 값에 넣는다.
4. 각자 [유튜브 연결]을 누르고 구글 화면에서 두 가지 권한(영상 올리기, 유튜브 보기)을 모두 허락한다. `PUBLIC_BASE_URL`과 같은 주소로 열어야 한다(다른 주소면 화면이 그 주소를 알려 준다).

## 표 (리비전 0052, 새 표만)
| 표 | 하나의 줄 | 비밀값 칸 |
|---|---|---|
| `social_apps` | 올릴 곳마다 구글 앱 값 | `client_secret_enc` |
| `social_accounts` | 사용자·올릴 곳마다 연결 | `token_enc`, `verifier_enc`(연결하는 10분만) |
| `shortform_uploads` | 편·올릴 곳마다 올린 기록 | `session_enc`(올리는 동안만) |

되돌리기: 코드를 되돌리기 **전에** `alembic downgrade 0051`.

## 비밀값이 지나가는 길
- 받음: Client secret은 관리자 화면에서, 연결 열쇠(refresh token)는 구글에서 서버로 바로 온다. 짧은 열쇠(access token)는 쓸 때마다 받고 저장하지 않는다.
- 저장: `vault.py`가 `SESSION_SECRET`에서 이 용도로만 만든 열쇠(HKDF-SHA256)로 암호화(AES-256-GCM)해 DB에만 둔다. 줄마다 자리 이름을 묶어 다른 줄로 옮겨 붙인 값은 풀리지 않는다.
- 씀: 구글 호출 직전에만 푼다. 응답에는 넣지 않고, 구글 오류는 짧은 영문 까닭만 남기며, httpx의 주소 로그는 끄고, 접속 기록의 돌아온 주소는 `logs.py`가 가린다.
- 지움: [연결 끊기]는 구글에 철회를 부르고 줄을 지운다. 구글이 연결이 끝났다고 하면 그 열쇠도 바로 지운다.
- `SESSION_SECRET`을 바꾸면 예전 값은 풀 수 없다: 관리자는 Client secret을 다시 넣고, 각자 다시 연결한다.

## 상태
`draft`(글 고치는 중) → `queued` → `uploading` → `done`. 옆길은 `checking`(올라갔는지 확인 중), `failed`(올라간 것이 없다고 **확인됨**, 다시 올릴 수 있음), `unknown`(끝내 모름, 다시 올리지 않음).

- 줄에 세우는 길은 `POST …/uploads/youtube/start` 하나다. 마지막 확인에서 받은 `seen`(글·AI 표시·영상 파일·채널·승인 시각을 묶은 값)이 지금 것과 다르면 409로 다시 확인하게 한다.
- 최종 승인된 편만. 완성한 편을 다시 만드는 중이면(승인 시각이 남아 있어도) 막는다.
- 누른 뒤 30분 안에 시작하지 못하면 올리지 않고 `failed`(워커가 꺼져 있다가 뜻밖의 때 공개되지 않게). 이어 보내기는 누른 뒤 2시간 안에만.

## 두 번 올리지 않는 방법 (`runner.py`)
1. 상태를 조건으로 한 번에 바꾼 쪽만 시작한다(두 번 누르기, 탭 둘).
2. 이어 올리기 주소를 저장한 뒤에야 파일을 4MB씩 보낸다. 주소 하나는 영상 하나만 만든다. 끊기거나 워커가 꺼지면 같은 주소에 어디까지 받았는지 묻고 이어 보낸다.
3. 마지막 조각을 보내기 직전에 `final_sent`를 적는다. 그 전에 끊겼으면 영상이 생겼을 수 없다.
4. 주소가 만료됐고 마지막 조각을 보냈었다면 내 업로드 목록에서 제목·설명·시각으로 찾는다. 같은 것이 하나면 `done`, 마지막으로 보낸 뒤 30분이 지나도 없으면 `failed`, 비슷한 것만 있거나 2시간 동안 알 수 없으면 `unknown`.
5. `unknown`의 [다시 확인하기]는 읽기만 한다.

워커의 글·영상 줄과 따로 도는 스레드 하나라 서로 막지 않는다. 배포는 `uploading`일 때만 기다린다(신호가 5분 끊기면 세지 않음). `checking`은 껐다 켜도 이어지므로 기다리지 않는다.

## 유튜브에 보내는 것
`privacyStatus=public`, `selfDeclaredMadeForKids=false`, `containsSyntheticMedia`(화면의 체크, 기본 켬), `hasPaidProductPlacement=false`. 해시태그는 설명 끝에 붙인다.
한도: 제목 100자, 설명 5,000자(해시태그까지), 해시태그 60개(설명에 적은 것까지. 넘으면 유튜브가 모두 무시), `< >` 못 씀. 글자 수는 JS와 같은 UTF-16 단위.
올린 뒤 실제 공개 상태를 한 시간까지 몇 번 읽어, 비공개·일부 공개·거절이면 그렇게 알린다.

## 알아 둘 것
- 한 편은 한 번만 올린다. 올린 뒤 대본을 다시 써 새 영상을 만들어도 앱에서는 다시 올릴 수 없다(유튜브에서 직접).
- 숏폼을 지워도 유튜브의 영상은 그대로다. 올리는 중·확인 중에는 지울 수 없다.
- 하루 한도는 구글 앱 하나를 두 사람이 같이 쓴다(2026-12-31 문서 기준 올리기 하루 100회).
- 구글에서 돌아왔을 때 써봄 로그인이 풀려 있으면 연결되지 않는다. 로그인하고 다시 누른다.

## 근거 (2026-12-31 확인)
developers.google.com: `identity/protocols/oauth2/web-server`, `youtube/v3/guides/using_resumable_upload_protocol`, `youtube/v3/docs/videos`, `youtube/v3/docs/videos/insert`, `youtube/v3/docs/playlistItems`.
