# 클립(세로 짧은 영상) 계약

2026-12-03 사용자 결정. 내가 쓴 블로그 글로 네이버 클립, 유튜브 쇼츠, 인스타 릴스에 올릴 세로 영상(MP4)을 만든다. 올리기는 사용자가 각 앱에서 직접 한다.

## 결정
- **새 메뉴 '클립'**(`/clips`, 메뉴 순서는 카드뉴스 다음). 담당은 새 기능 에이전트 `clips`(`.claude/agents/clips.md`).
- **대본은 Claude**: Claude Code CLI를 비대화형으로 실행한다(`backend/app/ai/claude_code.py`, Codex의 `codex.py`와 같은 방식). 회사 Claude Team 계정으로 로그인하므로 추가 비용은 없고, 사용자의 Claude Code 사용과 한도를 같이 쓴다. 블로그 초안은 지금처럼 Codex.
- **AI 영상 생성 모델은 쓰지 않는다**(힉스필드 유료, 캔바 자동 제작은 엔터프라이즈·유료 한도 문제, 2026-12-03 검토). 글에 든 실제 사진으로 만든다: 후기 영상에 지어낸 장면이 들어가지 않게.
- **1단계는 자막과 음악만**. 목소리 해설(음성 합성)은 하지 않는다.
- 업로드 자동화는 하지 않는다. 네이버 클립은 공개 업로드 API가 없고, 유튜브 API 업로드는 심사 전에는 비공개로만 올라간다.
- 계정 규칙은 카드뉴스와 같다: 클립에는 **자기 글만** 넣는다. 목록은 '내 것 / 다른 사람 것', 다른 사람 것은 보기·내려받기만.

## 흐름
1. 글 고르기: 내 블로그 글 중 사진이 있는 것(초안·승인·발행 모두).
2. **[대본 만들기]**(워커, Claude): 글 본문·가게 정보·사진 목록을 읽고 장면 표를 만든다.
   - 첫 장면: 멈추게 하는 한 문장(제목처럼 크게).
   - 장면 4~8개, 장면마다 쓸 사진 번호, 자막(한 줄 16자 안팎, 최대 2줄), 길이(초).
   - 마지막 장면: 가게 이름·지역과 '자세한 후기는 블로그에서'.
   - 올릴 때 쓸 설명글과 해시태그(복사용).
   - 글에 없는 정보는 지어내지 않는다(가격·위치·영업시간은 가게 정보 블록에 적힌 값만).
3. 장면 표 고치기(사람): 자막, 사진, 순서, 길이, 장면 빼기·더하기. 저장할 때 덮어쓰기 방지(글과 같은 방식).
4. **[영상 만들기]**(워커, ffmpeg): 1080×1920, 30fps, H.264 + AAC. 20~40초(60초를 넘지 않게).
   - 사진마다 천천히 확대·이동, 장면 사이 짧은 전환.
   - 자막은 앱 버튼·설명글에 가리지 않는 안전 영역 안에(위 약 250px, 아래 약 400px, 오른쪽 약 150px을 피함).
   - 글꼴은 Docker 이미지에 이미 있는 한글 글꼴(나눔, 대표 이미지용 OFL 글꼴)만 쓴다.
   - 사진은 얼굴 가리기를 켠 것이면 가린 사진(`images.display_path`)을 쓴다.
5. 미리보기, **[내려받기]**(MP4), 설명글·해시태그 복사. 각 앱에서 직접 올린다.

## 음악
- 앱에 음악을 넣어 두지 않는다(저작권). 사용자가 올린 음악 파일만 쓴다(계정별 목록, mp3·m4a·wav).
- 클립마다 '음악 없음' 또는 목록에서 하나. 기본은 '음악 없음'이고, 각 앱(인스타·유튜브·네이버) 안의 음악을 올릴 때 넣는 방법도 화면에 안내한다.
- 넣을 때는 소리 크기를 맞추고 끝에서 서서히 줄인다. 영상보다 길면 자르고, 짧으면 그대로 끝낸다.

## 서버
- 영상 만들기는 워커가 한 번에 하나씩 한다(글·카드뉴스와 같은 대기열 방식, 상태 칸). 30초 영상이 서버 노트북 CPU에서 3분 안쪽, 워커 메모리 한도(1GB) 안에서 끝나게 한다.
- 영상 파일은 업로드 볼륨에 둔다. 클립마다 마지막 것만 남기고, 클립을 지우면 파일도 지운다.
- Docker 이미지에 `ffmpeg`와 Claude Code CLI(버전 고정)를 넣는다.
- Claude 로그인: 사용자가 Claude Team 계정으로 로그인된 PC에서 `claude setup-token`을 실행해 만든 토큰을 서버 `.env`의 `CLAUDE_CODE_OAUTH_TOKEN`에 직접 넣는다(대화창에 붙이지 않는다). 토큰이 없거나 풀리면 대본 만들기가 '서버의 Claude 로그인이 필요해요'로 실패한다. Team 계정에서 `setup-token`이 되는지는 처음 연결할 때 확인한다.
- 실제 Claude 호출은 사용자가 화면에서 누를 때만 한다. 테스트는 가짜 제공자로.

## 세부(1단계 구현, 2026-12-03 클립 담당)

### 표(Alembic 0035)
- `clips`: `owner_id`, `post_id`(글을 지우면 비움, 클립·영상은 남음), `status`, `scenes`(JSON), `caption`, `hashtags`(JSON, '#' 없이), `music_id`(음악을 지우면 비움), `video_path`(업로드 폴더 기준 `clips/<id>/clip-<시각>.mp4`, 마지막 것만), `video_seconds`, `video_bytes`, `rendered_at`, `error`, `created_at`, `updated_at`(덮어쓰기 방지).
- `clip_music`: `owner_id`, `title`, `filename`(`clip_music/<계정 id>/<임의 이름>.<확장자>`), `original_name`, `size_bytes`, `created_at`.
- 상태: `new`(대본 없음) → `script_queued` → `scripting` → `ready`(장면 표 있음) → `render_queued` → `rendering` → `done`. 첫 대본 실패는 `failed`, 다시 만들기 실패는 `ready`로 돌아가 지금 장면 표를 남긴다. 영상 실패도 `ready` + 오류 문구. `done`에서 장면·음악을 고치면 `ready`(화면에 '예전 영상').
- 장면 하나: `{"photo": 글의 사진 번호(1부터), "text": 자막, "seconds": 길이}`. 첫 장면은 크게(위쪽), 마지막 장면은 가게 이름·지역(영상이 '자세한 후기는 블로그에서'를 붙임), 나머지는 아래쪽 자막 상자.

### 상한(`backend/app/clips/scenes.py`)
| 항목 | AI 대본(서버가 맞춤) | 화면에서 고칠 때(넘으면 422) |
|---|---|---|
| 장면 수 | 4~8(넘으면 앞쪽+마지막) | 1~10 |
| 장면 길이 | 1.5~8초로 자르고 전체를 20~40초로 늘이거나 줄임 | 1.5~8초 |
| 전체 길이 | 20~40초 | 60초 이하 |
| 자막 | 34자(첫 장면 28자), 2줄 | 34자, 2줄 |
| 설명글 / 해시태그 | 1000자 / 10개(30자씩) | 같음 |
- 사진 번호가 글에 없으면 AI 대본은 아직 안 쓴 사진으로 바꾸고, 화면 수정은 거절한다. 마지막 장면에 가게 이름이 없으면 '가게 · 지역'으로 바꾼다.
- 음악: 계정마다 `CLIP_MUSIC_MAX_FILES`(기본 20)개, 파일 하나 `CLIP_MUSIC_MAX_MB`(기본 15)MB, mp3·m4a·wav(확장자와 파일 앞부분을 같이 확인). 넘으면 409·413·415.

### API(`backend/app/clips/api.py`)
- `GET /api/clips?scope=all|mine|others`, `GET /api/clips/candidates`(사진 있는 내 초안·승인·발행 글), `POST /api/clips {post_id, make_script}`(남의 글 403), `GET|PATCH|DELETE /api/clips/{id}`(PATCH: `scenes`·`caption`·`hashtags`·`music_id`, `base_updated_at`이 다르면 409, 만드는 중이면 409)
- `POST /api/clips/{id}/script`, `/render`, `/cancel`(만드는 중이던 워커 결과는 버림), `GET /api/clips/{id}/video[?download=1]`(남의 것도 보기·내려받기)
- `GET|POST /api/clips/music`, `DELETE /api/clips/music/{id}`(고른 클립은 '음악 없음'), `GET /api/clips/music/{id}/file`(내 것만)

### Claude 실행(`backend/app/ai/claude_code.py`)
- `claude -p --output-format json --tools "" --strict-mcp-config --disable-slash-commands --no-session-persistence --system-prompt <짧은 문장> --model <CLIP_CLAUDE_MODEL>`, 지시문은 표준 입력. 빈 임시 폴더를 작업 폴더이자 HOME으로 써서 설정·CLAUDE.md·기억을 읽지 않는다. `DISABLE_AUTOUPDATER`·`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`·`DISABLE_TELEMETRY`·`DISABLE_ERROR_REPORTING`을 켠다. 자식 프로세스에는 토큰과 PATH 등 몇 개만 넘긴다(서버 `.env`의 다른 비밀값은 안 넘김).
- `--bare`는 OAuth 토큰을 읽지 않아 쓰지 않는다. CLI는 Dockerfile에서 `@anthropic-ai/claude-code@2.1.332`(stable)로 고정했고, 위 옵션은 그 버전의 `--help`로 확인했다. 올릴 때 다시 확인한다.
- 모델 기본은 **sonnet**(2026-12-03 메인이 바꿈): 사용자가 문구 품질 때문에 Codex 대신 Claude를 골랐으므로 가장 가벼운 haiku보다 sonnet이 맞다. 대본은 글 2500자와 사진 메모로 짧은 JSON을 쓰는 일이라 한 번에 쓰는 양은 적다. 사용자의 Claude Code 사용과 같은 Team 한도를 나눠 쓰므로, 한도가 빠듯하면 `.env`에 `CLIP_CLAUDE_MODEL=haiku`(워커가 처음 고른 값). 자막 길이·장면 수·전체 길이는 어느 모델이든 서버가 다시 맞춘다.
- 오류: 토큰 없음·로그인 오류는 '서버의 Claude 로그인이 필요해요', 한도는 'Claude 사용 한도에 걸렸어요'. Codex 오류와 달리 워커 대기열 전체를 쉬지 않고 그 클립만 실패로 닫는다(블로그 초안은 계속). 토큰은 로그·화면 문구에서 가린다.
- 답 모양이 틀리면 한 번 다시 묻고(무엇이 틀렸는지 알려 줌), 그래도 틀리면 실패. `AI_PROVIDER=fake`면 Claude를 부르지 않고 정해진 대본을 만든다(테스트·임시 앱).

### 영상(`backend/app/clips/render.py`)
- 1080×1920, 30fps, H.264(veryfast, CRF 21, high) + AAC 160k 48kHz, `+faststart`. 음악이 없어도 무음 소리 트랙을 넣는다.
- 사진: 1.5배(1620×2880)로 맞춘 뒤 zoompan으로 확대·축소·좌우·상하 이동을 장면마다 바꿔 가며. 세로가 아닌 사진(가로/세로 0.75 초과)은 흐린 배경 위에 통째로 얹는다. 얼굴 가리기를 켠 사진은 `images.display_path`.
- 자막: PIL로 그린 투명 PNG를 겹친다. 글꼴은 나눔고딕 Bold(자막·끝 문구), 첫·마지막 장면은 검은고딕(대표 이미지용 OFL, 없으면 나눔). 검은고딕에 없는 가운뎃점은 줄바꿈·띄어쓰기로 바꾼다.
- 안전 영역: 위 250px, 아래 400px, 오른쪽 150px을 피하고 가운데 정렬이라 왼쪽도 150px 비운다(글자 폭 780px). 자막 상자의 아래 끝은 1480px.
- 장면마다 영상 조각을 따로 만든 뒤 다시 인코딩 없이 이어 붙이고(concat, `-c:v copy`) 소리를 넣는다. 한 번에 모든 장면을 거르면 ffmpeg 메모리가 700MB를 넘었다(xfade·`-loop 1` 입력은 2.2GB). 그래서 장면 사이 전환은 겹쳐 바뀌기 대신 0.2초씩 어두워졌다 밝아지기, 끝은 0.6초 어두워지기.
- 음악: 영상 길이로 자르고 `loudnorm`(I=-18)으로 크기를 맞추고, 0.5초 들어오기·끝 2초 줄이기. 영상보다 짧으면 그대로 끝나고 뒤는 무음.
- 시험(회사 PC WSL Docker, 사진 6장·30초·음악 있음): 10초, ffmpeg 최대 메모리 약 315MB, 4.3MB. 서버 노트북은 이보다 몇 배 느릴 수 있지만 3분 안쪽으로 본다(시간 제한 `CLIP_RENDER_TIMEOUT_SECONDS`, 기본 600초).

### 화면(`frontend/app/clips/`)
- `/clips` 목록(전체/내 클립, 머리에 [음악] [새 클립]), `/clips/new` 글 고르기([대본 만들기] 또는 [대본 없이 만들기]), `/clips/[id]` 영상 미리보기·내려받기, 장면 표 고치기(사진·자막·길이·순서·빼기·더하기), 음악 고르기, 설명글·해시태그(복사), 대본 다시 만들기, 영상 (다시) 만들기(고친 내용이 있으면 저장하고 만듦), 멈추기, 지우기. `/clips/music` 내 음악 올리기·듣기·지우기.

## 1단계 밖(나중)
- 목소리 해설, 표지(썸네일) 따로 고르기, 카드뉴스 카드로 만드는 클립, 블로그 초안도 Claude로 쓰기, Claude 로그인 풀림을 Codex처럼 알림·화면 배너로 알리기.
