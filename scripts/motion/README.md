# 숏폼 움직임 엔진 (이슈 #127)

그림 한 장 + 레시피(JSON) → 움직이는 장면 영상. 서버 노트북의 Windows 쪽에서 `scripts/motion_agent.py`가 앱의 일을 받아 그린다.

## 앱과 주고받는 말 (`/api/motion/agent/...`)
토큰은 체험단 연결기와 같은 `Authorization: Bearer <TRIAL_AGENT_TOKEN>`. 맡은 뒤의 요청에는 `X-Claim-Token` 머리말이 붙는다. JSON 요청에는 본문에도 `claim_token`이 있다.

| 요청 | 보내는 것 | 돌려받는 것 |
|---|---|---|
| `POST heartbeat` | `{protocol_version:1, state:"idle"\|"working"\|"waiting_memory", engine, renderer, free_mb, job}` | 아무 JSON |
| `POST claim` | `{request_id, protocol_version:1}` 대답을 잃으면 같은 `request_id`로 다시 온다(같은 일을 다시 줄 것) | `{job: null}` 또는 `{job: {id, kind, scene, width, height, fps, seconds, recipe}, claim_token}` |
| `GET source/{id}` | | 그림 바이트(png·jpg·webp, 40MB까지) |
| `POST progress/{id}` | `{claim_token, done, total}` 5초마다. 맡음을 이어 가는 신호이기도 하다 | `{cancel: true}`면 그리기를 멈추고 버린다 |
| `POST result/{id}` | 본문 = 파일 그대로. `Content-Type: video/mp4`(final) 또는 `image/jpeg`(preview), `X-Content-Sha256`, `X-Recipe-Hash`, `X-Frames` | 아무 JSON. 같은 결과가 두 번 와도 한 번만 저장 |
| `POST fail/{id}` | `{claim_token, code, detail}` | 아무 JSON |

- 409·404·410은 "이 일은 이제 네 것이 아니다"로 보고 조용히 버린다. 401·403이면 프로그램이 멈춘다.
- `fail.code`: `recipe`(레시피가 틀림, detail에 고칠 점), `glsl`(custom 컴파일 실패), `slow`(시간 넘음), `blank`(검거나 흰 화면), `source`(그림을 못 읽음), `memory`, `engine`(그 밖). `recipe`·`glsl`·`slow`·`blank`는 같은 레시피로 다시 시켜도 같다.
- `width`·`height`는 한 프레임의 크기다. preview는 540×960 프레임 8장을 가로 4 × 세로 2로 붙인 2160×1920 jpg: 0·25·50·75·100%와, 60% 자리에서 이웃한 3장.
