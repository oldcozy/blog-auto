# 숏폼 움직임 엔진 (이슈 #127)

그림 한 장 + 레시피(JSON) → 움직이는 장면 영상. 서버 노트북의 Windows 쪽에서 `scripts/motion_agent.py`가 앱의 일을 받아 그린다.

## 앱과 주고받는 말 (`/api/motion/agent/...`)
토큰은 체험단 연결기와 같은 `Authorization: Bearer <TRIAL_AGENT_TOKEN>`. 맡은 뒤의 요청에는 `X-Claim-Token` 머리말이 붙는다. JSON 요청에는 본문에도 `claim_token`이 있다.

| 요청 | 보내는 것 | 돌려받는 것 |
|---|---|---|
| `POST heartbeat` | `{protocol_version:1, state:"idle"\|"working"\|"waiting_memory", engine, blocks, renderer, free_mb, job}`. `blocks`는 블록 엔진 번호(없으면 블록 장면을 못 그리는 옛 프로그램) | 아무 JSON |
| `POST claim` | `{request_id, protocol_version:1}` 대답을 잃으면 같은 `request_id`로 다시 온다(같은 일을 다시 줄 것) | `{job: null}` 또는 `{job: {id, kind, scene, width, height, fps, seconds, recipe, after, closeup}, claim_token}`. `after`(뒤 그림도 받아 갈 것)·`closeup`(확대한 칸도 그릴 것)은 엔진 4부터 있고, 없으면 거짓으로 본다 |
| `GET source/{id}` | | 그림 바이트(png·jpg·webp, 40MB까지) |
| `GET after/{id}` | `after`가 참인 일에서만(속이 드러나는 장면) | 뒤 그림 바이트. 앞 그림과 같은 크기·구도 |
| `POST progress/{id}` | `{claim_token, done, total}` 5초마다. 맡음을 이어 가는 신호이기도 하다 | `{cancel: true}`면 그리기를 멈추고 버린다 |
| `POST result/{id}` | 본문 = 파일 그대로. `Content-Type: video/mp4`(final) 또는 `image/jpeg`(preview), `X-Content-Sha256`, `X-Recipe-Hash`, `X-Frames`, `X-Skipped-Effects`(건너뛴 효과, 쉼표), `X-Move-Notes`(물체를 덜 보낸 까닭, 퍼센트로 적은 여러 줄), `X-Prepare-Seconds`·`X-Draw-Seconds`·`X-Frame-Seconds`(준비·그리기·한 장 평균 초), 블록 장면이면 `X-Scene-Notes`(적은 대로 되지 않은 것의 JSON 목록, 퍼센트로) | 아무 JSON. 같은 결과가 두 번 와도 한 번만 저장 |
| `POST fail/{id}` | `{claim_token, code, detail}` | 아무 JSON |

- 409·404·410은 "이 일은 이제 네 것이 아니다"로 보고 조용히 버린다. 401·403이면 프로그램이 멈춘다.
- `fail.code`: `recipe`(레시피가 틀림, detail에 고칠 점), `glsl`(custom 컴파일 실패), `slow`(시간 넘음), `blank`(검거나 흰 화면), `source`(그림을 못 읽음), `memory`, `engine`(그 밖). `recipe`·`glsl`·`slow`·`blank`는 같은 레시피로 다시 시켜도 같다.
- `width`·`height`는 한 프레임의 크기다. preview는 540×960 프레임 8장을 가로 4 × 세로 2로 붙인 2160×1920 jpg: 0·25·50·75·100%와, 60% 자리에서 이웃한 3장. `closeup`이면 그 아래에 540×540 확대 칸 8장(4×2)을 더 붙여 2160×3000: 효과가 화면을 가장 크게 바꾸는 때를 0.1~0.2초 간격으로, 바뀐 자리만 크게. 첫 칸에 그림의 어디인지(x·y)를 적는다. `move`가 있으면 마지막 두 칸은 장면의 86%·100%에 물체들이 있는 자리다(`END`, 도로를 벗어났는지 보는 칸. 다 안 담기면 멀리 있는 작은 것부터). 시간이 모자라면 빼고 `warnings`에 적으니 앱은 두 크기를 다 받는다.
- **번호 셋**: `heartbeat`의 `engine`은 `recipe.ENGINE`이다. 앱은 이 번호가 `recipe.SINCE`보다 낮으면 그 효과(`reveal`·`stream`, 엔진 6부터 `move`)와 뒤 그림을 맡기지 않는다(앱과 프로그램이 따로 다시 켜져도 서로 막히지 않게). 해시에는 `LOOK`과 그 레시피의 새 효과 번호만 들어가, `ENGINE`만 올리면 예전 장면을 다시 만들지 않는다. 한 효과의 그림만 달라졌으면 `SINCE`에 그 효과를 적고(그 효과가 든 장면만 다시 만든다), 모두 달라졌으면 `LOOK`도 올린다.
- 422(앱이 파일을 받지 않음)면 그 일을 버린다. 앱이 다시 맡긴다.

## 파일
| 파일 | 하는 일 |
|---|---|
| `recipe.py` | 레시피 검사·해시·프레임 수·Claude에게 줄 설명. **표준 라이브러리만.** 백엔드 이미지에는 `backend/`만 들어가 `backend/app/clips/motion_recipe.py`로 똑같이 복사해 쓴다. 고치면 복사본도 같이(`test_motion_recipe.py`가 바이트까지 견준다) |
| `geom.py` | 레시피 좌표(원본 0~1) → 화면, 길 좌표(U·V), 색 마스크, 물체 오리기, 빈자리 메우기 |
| `roadway.py` | 달리는 물체의 도로: 그림에서 두 가장자리를 재고, 길을 거기에 맞추고, 도로 안인 데까지만 보낸다(GL 없이 시험할 수 있다) |
| `camera.py` · `shader.py` | 카메라 식, 레시피 → 셰이더 한 벌(GL 없이 시험할 수 있다) |
| `engine.py` | `render(image, recipe, seconds, w, h, fps, kind, after=…)`: 그리기 → ffmpeg. `busiest`·`closeups`: 가장 크게 바뀌는 때를 재서 확대 |
| `depth.py` · `model.json` | 깊이 계산(따로 띄운 프로세스), 모델의 출처·크기·sha256 |
| `child.py` · `runner.py` | 장면마다 새 프로세스, 시간·메모리 한도, 멈추면 ffmpeg까지 끔 |
| `probe.py` | `--selftest`의 그래픽·ffmpeg 확인 |
| `blocks/` | **블록 장면**(#177): 그림 없이 설명만으로 그리는 3D 엔진. 아래 "블록 장면" |
| `samples/` | 장면 견본(`road_rain` 장면 4 · `asphalt` 5 · `seep` 9 · `drain` 11 · `cars` · 속이 드러나는 `pump`), 효과별 견본 `effects.json`, 결과 그림 `out/` |

## 정한 것과 까닭
- **물은 길을 따라 앞으로만**: 무늬를 길 좌표 `U - 시간×빠르기`로만 민다. 시간은 장면 길이가 아니라 초로 흐른다.
- **속이 드러남(`reveal`)**(#141): 뒤 그림을 두 번째 텍스처로 올리고 셰이더의 `pic()`·`soft()`를 "지금 그 자리에 보이는 그림"으로 바꿔 넣는다. 카메라·깊이(앞 그림 것 하나)를 지난 뒤의 같은 좌표에서 읽으므로 두 그림이 어긋나지 않고, custom이 그림을 다시 읽어도 앞뒤가 섞이지 않는다. 레시피의 자리는 눈대중이라 가위로 쓰지 않는다: 48픽셀 넓힌 자리 안에서 **두 그림이 실제로 다른 곳만** 골라(`geom.changed`) 뒤 그림을 보인다. 그 밖은 끝까지 앞 그림이라 바탕의 색이 튀지 않는다. 뒤 그림 전체가 조금 밝거나 어두우면 안 바뀐 곳의 차이만큼 맞춘다(`match_tone`). 빛줄기는 한 프레임에 가는 거리만큼 굵게 그려 여러 줄로 갈라져 보이지 않는다. `split`·`move`·`lift`와는 함께 쓰지 않는다.
- **관 속 흐름(`stream`)**(#141): 길을 따라 잰 거리(px)와 접선으로 그림의 결을 ±40px 밀고, 반 주기(0.55초의 절반) 어긋난 두 장을 삼각파로 섞는다. 그 위에 앞으로만 가는 결과 반짝임을 얹는다. `fill_at` 동안 앞머리가 길을 따라가고 그 앞은 어둡게 비어 있다. 드러난 속 위의 길이면 색을 뒤 그림에서 고르고 드러난 만큼만 보인다.
- **`move`가 자국을 남기지 않게**: 차가 지나는 길을 따라가며 가장 흔한 색을 재서 도로를 알아낸다(`geom.Road`). 그림자·빛에 가린 곳은 같은 옆자리의 앞뒤가 도로였는지로 짐작한다. 그림자는 "차에 붙어 있고 색조가 바닥과 같은 어두운 곳", 전조등은 "차의 앞뒤에서 부드럽게 번진 밝은 곳"만으로 보고 "바닥의 몇 배인가"로 떼어 낸다(`geom.halo`). 떠난 자리에서는 그만큼 되돌리고, 옮긴 자리에서는 **도로로 확인된 곳에만** 곱한다. 보도 블록·연석·가로수에는 손대지 않는다. 빛인데 색이 이상하면 지우기만 하고 옮기지 않는다. 차에 가렸던 선은 양쪽에 같은 방향의 선이 있을 때만 잇는다.
- **달리는 차(#160, 엔진 5)**: 레시피의 너비는 눈대중이라 그대로 쓰면 크기와 빠르기가 어긋나고, 도로와 풀밭을 가르는 옆자리도 틀어진다. 곧고 좁아지는 길이면 그림의 차선·연석이 모이는 점을 찾아 너비를 다시 맞춘다(`geom.travel_path`. 못 찾으면 적은 너비를 곧게 편다). 위에서 본 길(너비가 고름)과 굽은 길은 여기서는 그대로 두고 다음 항목이 맞춘다. 한 줄에 차가 잇달아 있으면 "앞뒤가 도로였는지"를 알 곳이 없어 자리를 풀밭색으로 메웠다: 차가 서 있는 줄은 도로로 친다. 떠난 차의 깊이는 둘레 바닥으로 고른다(`geom.level`. 두면 지나가는 차가 휜다). 화면 끝에 잘린 차는 잘린 단면이 보이지 않게, 들어오는 차는 제자리에서 끝나고 나가는 차는 거기서 떠난다.
- **도로를 벗어나지 않기(#166, 엔진 6, `roadway.py`)**: 비스듬히 본 S자 도로에서 맨 앞차가 밭으로 나갔다. 적힌 길만 믿었고 아무도 도로 안인지 재지 않았다.
  - **재기**(`trace`): 차가 선 자리에서 시작해 길을 가로지르는 줄마다 바닥색이 끝나는 두 가장자리를 찾으며 앞뒤로 걸어간다. 차선·그늘은 도로로 보고, 차에 가려 한쪽만 보이면 그 한쪽으로 잇는다.
  - **땅으로 되돌리기**(`Ground`): 두 가장자리의 간격이 땅에서 어디나 같아지는 지평선을 찾는다. 차선·크기·빠르기를 화면이 아니라 땅에서 세니 굽이에서도 차선이 지켜지고 멀수록 작고 느리다. 화면에서 잰 가운데를 쓰면 굽이에서 한쪽으로 쏠린다. 레시피의 거리는 화면에서 본 너비의 배수라 눌려 보이는 만큼(1~2.5배) 늘린다.
  - **검산**(`Strip.prove`): 찾은 길을 그림에 도로 대어 안쪽은 바닥색이고 바깥은 아닌 구간만 믿는다. 그 밖으로는 보내지 않고, 물체들이 그 구간에 없으면 못 알아본 것으로 친다.
  - **맞추기**(`steer`): 곧은 길·위에서 본 길은 적힌 길이 차선과 크기를 지키면 그대로 쓰고, 아니면(굽은 길은 늘) 찾은 길로 바꾼다.
  - **묶어 두기**(`leash`): 장면 내내 바퀴 자리가 가장자리 안이고 바퀴 밑이 바닥색인지 보고, 막히면 뒤에서 오게 구간을 옮긴다 → 거리를 줄인다 → 세워 둔다. 같은 줄은 똑같이 줄이고, 세워 둔 차 앞에서는 멈춰 들이받지 않는다. 물체 그림은 한 방향뿐이라 가는 방향이 40도 넘게 달라지기 전까지만 간다. 가장자리를 잰 데에서 멀리 떨어져 선 차는 차선을 몰라 세워 둔다.
  - 비스듬히 본 길에서 멀어지거나 다가오는데(적힌 너비가 1.4배 넘게 달라짐) 도로를 못 알아보면 적힌 길로 반만 가고, 바퀴 밑이 바닥색이 아니면 거기서 멈춘다. 선 자리의 바로 양옆부터 바닥색이 아니면 바닥색을 잘못 뽑은 것(얇은 도로 띠 앞의 보도)이라 색은 보지 않는다. 한 일은 모두 `warnings`에 적는다.
  - **벗어날 길이 없는 움직임은 줄이지 않기(#171)**: 화면과 나란히 곧게 가는 것(옆모습. 너비가 고르고 `turn`이 false이며 `road`를 적지 않은 것)과 레시피의 `road`가 false인 것(배·비행기·컨베이어·주유소 마당)은 도로를 찾지 않고 적은 거리를 다 간다. `road`가 true면 옆모습처럼 곧게 적었어도 도로를 찾는다(화면을 가로지르는 굽은 길). 너비를 고르게 적었는데 못 찾으면 적은 거리를 다 가되, 차 양옆의 색으로 바닥색을 확인하고 `warnings`에 남긴다. 양옆의 색이 갈려 어느 쪽이 도로인지 모르면 짧게 간다. 위에서 본 것도 도로를 찾아보고, `road`가 없는데 못 찾으면 적은 거리를 다 간다. `road`가 없는 예전 레시피도 그대로 받고 해시도 같다(엔진 번호는 6 그대로).
  - **바깥 차로의 차(#174)**: 바깥 차로에 선 차의 둘레에는 도로보다 밭이 넓어 밭 색이 바닥색으로 뽑혔고, 도로를 못 찾은 채 반만 가면서도 밭으로 나갔다. 가장 흔한 둘레색으로 길이 안 나오면 그다음으로 흔한 색으로 한 번 더 찾는다(검산은 똑같이 한다). 그래도 못 찾고 양옆의 색이 갈리면 두 색 가운데 **어느 쪽이 도로여도 벗어나지 않는 데까지만** 보낸다. 대개는 세워 두게 되고 `warnings`에 남는다. 적힌 너비가 달라지는 길이라도 가로로 가면 똑같이 본다. 위아래로 멀어지거나 다가오는 길은 양옆이 차선 밖이라 바깥 차로에서 색이 갈리는 것이 당연하므로 이것으로 세우지 않는다. 화면을 비스듬히 가로지르는 차는 상자 모서리 하나가 차 밖의 밭에 놓이니, 찾은 길에서 처음부터 도로 밖인 모서리로는 바닥색을 보지 않는다.
  - **기계가 달라도 같은 길(#238)**: NumPy의 행렬 계산(OpenBLAS)은 CPU마다 마지막 자리(1e-15쯤)가 다르다. 가로줄의 한 칸이 반너비의 .0275라 세 칸짜리 차선의 틈이 문턱 `.11`과 **똑같았고**, 그 마지막 자리가 차선을 도로 끝으로 볼지 정해 같은 그림에서 다른 길이 나왔다(AVX-512가 있는 CPU와 없는 CPU 사이에서 시험 장면 97개 중 62개). 칸으로 잰 거리를 문턱과 견줄 때는 두 칸의 한가운데로 옮겨 견주고(`_beyond`), 값이 같은 후보는 순서로 고른다. 여기를 고칠 때 새 문턱이 칸의 배수와 겹치지 않는지 본다. 다른 CPU의 결과는 `OPENBLAS_CORETYPE=Haswell`(AVX-512가 없는 인텔·AMD), `SkylakeX`(있는 것)로 어디서나 볼 수 있다.
  - 도로를 재다 예외가 나면 장면을 버리지 않고 적힌 길로 반만 보내고 `warnings`에 오류를 적는다.
  - `move`의 `warnings`는 결과 헤더 `X-Move-Notes`(줄마다 하나, UTF-8을 퍼센트로)로 앱에 가고, 시험 그림을 보는 Claude가 읽는다.
  - 남은 한계: 차와 그늘이 도로를 많이 가린 그림에서는 차선에서 조금 밀리거나 세워 두는 차가 생긴다. 도로와 색이 같은 갓길·보도는 도로로 본다. 물결 띠처럼 도로를 닮은 것을 도로로 잘못 찾을 수 있어, 도로가 아닌 곳은 `road:false`가 있어야 안전하다.
- **떠난 자리의 자국**(#132): 자국은 대개 메우기가 아니라 **오리기**에서 생긴다. 레시피의 상자가 차보다 작으면 테두리가 네모난 윤곽으로 남으므로, 오린 모양이 상자 변에 길게 닿으면 물체에 있는 색으로만 넓혀 더 오린다(`_outgrow`). 물체에 붙어 온 차선 조각은 떼어 낸다(`Road._unpaint`). 제 그림자는 폭을 정해 자르지 않고 통째로 옮긴다. 마지막으로 고친 자리의 밝기를 바로 바깥 도로에 맞춘다(`settle`). 차선은 양쪽 끝의 굵기와 색을 재서 그 사이를 채우고, 길 방향과 25도 넘게 어긋나면 잇지 않고 도로색으로 둔다(`join_lines`).
- **굽은 길의 떠난 자리(#174)**: 그림에서 찾은 길(`Road.traced`)에서만 한다. 적힌 길을 그대로 쓰는 곧은 길은 예전 그대로다.
  - 선 잇기(`join_along`): 길을 곧게 편 그림에서 차 앞뒤에 남은 선의 자리와 기울기를 재어 휘어진 대로 잇는다. 사이가 대부분 멀쩡한 바닥이면 끊긴 선이 아니니 긋지 않는다(두 겹이 된다). 도로와 풀밭의 경계도 같은 식으로 잇는다(`Road.mend`).
  - 도로 밖으로 넘어간 그림자(`_spill`): 도로 밖 바닥이 고르고, 도로 위 그림자와 맞닿아 있고, 어두운 정도가 같은 곳만 그림자로 보고 함께 걷는다. 바닥이 고르지 않으면(나무·건물·보도 블록) 손대지 않는다.
  - 크기가 다른 차가 한 무리면 그림자의 크기를 차마다 잰다. 평균으로 재면 가까운 큰 차의 그림자를 남의 것으로 보고 남겼다.
  - 여기서 예외가 나면 그 일만 빼고 예전 방식으로 메우고 `warnings`에 적는다.
- **아직 남는 것**: 적힌 길을 그대로 쓰는 곧은 길에서 가장자리 차선 바깥(연석 옆)에 진 햇빛 그림자, 차 너머에서 길을 못 잰 먼 급굽이의 끊긴 가장자리 선, 가로수 그늘과 이어진 차 그림자의 끝. 도로인지 확실하지 않은 곳은 건드리지 않는다. 끊어진 중앙선이 차에 가려 있었으면 한 줄로 이어질 수 있다.
- **`move`·`lift`는 합쳐서 3개**(그림 조각을 담는 칸 수): 넘으면 오류 대신 큰 물체부터 남기고 `warnings`에 적는다. `move` 하나에 물체를 16개까지 담는다.
- **깊이는 CPU로**(ONNX Runtime, 짧은 변 518): 그림마다 한 번이면 되고, DirectML은 그래픽 두 개 중 어느 쪽을 쓸지까지 챙겨야 하고 4GB를 나눠 쓴다. 잰 깊이는 60장까지 남겨 시험 그림과 진짜 영상이 같이 쓴다.
- **메모리**: 프로그램 자체는 표준 라이브러리만 쓴다. 여유 1100MB가 안 되면 일을 받지 않고 기다린다. 그리는 쪽과 ffmpeg를 합쳐 1000MB가 목표(넘으면 로그), 1400MB면 멈춘다. 그리는 중 노트북 전체 여유가 400MB 아래로 1초쯤 이어져도 그 일을 `memory`로 멈춘다. 일마다 최고 사용량을 로그에 남긴다. venv의 실행기가 아니라 진짜 파이썬을 재도록, 그리는 쪽이 자기 번호를 스스로 알린다(`watch`).
- **시간**: 작은 화면으로 먼저 재서 너무 무거운 셰이더는 시작하지 않는다. 화면을 네 띠로 나눠 그려 Windows가 그래픽을 되돌리는 2초 한도를 피한다. preview 90초, final 60초+프레임당 1.2초(최대 420초).
- **멈추지 않는 실행기**: `run_motion_agent.ps1`은 토큰이 없거나(코드 2) 되돌리는 배포로 `motion_agent.py`가 없어져도 끝나지 않고 5분마다 다시 본다. `.env`를 고치거나 다시 배포되면 저절로 이어진다.
- **NVIDIA 고정**: Windows venv의 `python.exe`는 원본 파이썬을 다시 띄우는 실행기라 거기에 그래픽 설정을 해도 듣지 않는다. 원본 실행 파일을 `sseobom-motion.exe`로 복사하고 그것만 `HKCU\Software\Microsoft\DirectX\UserGpuPreferences`에 적는다.
- **배포**: 배포는 체험단 연결기만 다시 켠다. 이 프로그램은 쉬는 동안 자기 코드가 바뀐 것을 보고 스스로 다시 켠다. `requirements.txt`가 바뀌면 로그로 알리니 설치 파일을 다시 실행한다.

## 쓰는 법
```
powershell -ExecutionPolicy Bypass -File scripts\install_motion_agent.ps1 -Root D:\prod\motion-agent    # 설치(다시 실행해도 됨)
powershell -ExecutionPolicy Bypass -File scripts\install_motion_agent.ps1 -Uninstall                     # 예약 작업·그래픽 설정만 되돌림
D:\prod\motion-agent\venv\Scripts\sseobom-motion.exe scripts\motion_agent.py --selftest --state-dir D:\prod\motion-agent
D:\prod\motion-agent\venv\Scripts\sseobom-motion.exe scripts\motion_agent.py --local 그림.png 레시피.json 4 --state-dir D:\prod\motion-agent
```
속이 드러나는 장면은 `--local 앞.png 레시피.json 4 --after 뒤.png`. 레시피를 진짜 Claude에게 받으려면(앱 컨테이너 안, 구독 사용량을 쓴다) `python -m app.ai.motion 앞.png 4 "자막" --after 뒤.png --recipe 레시피.json`, 그려 본 시험 그림의 채점은 같은 명령에 `--sheet 앞.motion.jpg`를 더한다.

견본 그림은 저장소에 두지 않고 코드로 만든다: `cd scripts && python -m motion.samples.make_pictures <폴더>`, 효과를 한 장으로: `python -m motion.samples.sheet <폴더> <결과.jpg>`, 장면 하나를 0.1초마다: `... <결과.jpg> --steps pump 0.9 3.2`.

GL 시험은 CI에서 건너뛴다(moderngl은 이 프로그램만 쓰는 패키지라 백엔드에 없다). 리눅스에서 직접: `apt install libegl1 libegl-mesa0` → `pip install -r scripts/motion/requirements.txt pytest` → `cd backend && pytest --noconftest tests/test_motion_*.py`.

## 블록 장면 (`blocks/`, 이슈 #177)
장면 설명(JSON) → 둥근 블록 장난감들의 3D 그림 한 장이나 영상. 그림 장면과 달리 동물과 사람의 몸이 움직인다. 앱이 맡기는 차례(대본 → 장면 설명 → 저화질 초안 → 고화질)는 `docs/tasks/shortform-doll.md`.

```
... scripts\motion_agent.py --local-block scripts\motion\samples\blocks\1_carry.json 6 --state-dir D:\prod\motion-agent    # 장면 옆에 1_carry.block.jpg(그림 한 장)와 1_carry.block.mp4
... --kind still|final|preview    # 하나만. preview는 여덟 때를 4×2로 붙인 시험 그림
... --quality draft|normal|fine   # 기본: 영상 normal, 그림 한 장 fine
... --small                       # 270×480으로(그래픽카드 없는 곳)
```
`--selftest`의 `[블록]` 줄이 1080×1920 5초 장면 하나에 몇 분이 걸리는지 어림한다(30프레임만 그려 재서 곱한다).

| 파일 | 하는 일 |
|---|---|
| `scene.py` | 형식·검사·해시·`describe()`(Claude에게 줄 설명). **표준 라이브러리만**: 백엔드가 똑같은 사본(`backend/app/clips/block_scene.py`)을 쓴다. 고치면 다시 복사한다(시험이 견준다) |
| `play.py` | 설명 + 초 → 시각마다의 자세와 물건 자리. 자리 정하기, 이동 → 자세 → 겹치는 몸짓 |
| `walk.py` | 길 찾기(가구 비켜 가기)와 발 디딤. 디딘 발은 땅에 박혀 있고 몸이 지나가므로 미끄러지지 않는다 |
| `deeds.py` · `pools.py` | 행동 하나로 적는 붓기(`pour`)·넣기(`add`)·쌓기(`stack`)·문 두드리기(`knock`)와, 그릇에 담긴 것(차오름·섞임·면 둥지)(#191) |
| `strikes.py` | 든 것의 끝으로 천장·벽·바닥 치기(`strike`): 닿는 자리에서 거꾸로 푼 손과 도구, 낮춘 천장, 디딤대, 먼지와 흔들리는 등(#204) |
| `chores.py` | 떡방아(`pound`)·사다리(`climb`·`steady`)·초인종 누르기: 닿는 자리에서 거꾸로 푼 손발과 도구(#210) |
| `moon.py` | 달 위의 세트, 밤하늘의 큰 달, 빌라 옥상에 얹힌 달, 문이 달리는 작은 집(#210) |
| `change.py` | 시간에 따라 바뀌는 물건: `moves`(옮김·커짐·돌기)·`sway`·`show`를 그 시각의 자리·크기로. 처음에 한 번 셈해 두고 시각만 넣어 꺼내므로 장면을 다시 준비하지 않는다 |
| `flow.py` | 흐르는 것(`stream`·`smoke`·`fire`)의 조각을 시각마다 만든다 |
| `shots.py` | 카메라: 크기·움직임으로 거리를 셈하고, 가려지거나 등을 보이는 쪽을 피하고, 자막 띠(높이 50~65%) 위에 주인공을 둔다 |
| `actors.py` | 뼈대와 생김새: `Beast`(네 발), `Person`(두 발), 그것을 물려받은 `Rabbit`. 새 동물은 `SHAPES`에 치수를 더하고 `scene.CAST`에 이름을 올린다 |
| `props.py` · `sets.py` | 물건과 세트. 새 물건은 `scene.THINGS`와 만드는 함수 하나(시험이 둘이 맞는지 본다) |
| `wares.py` · `foods.py` | 옥상·욕실·부엌·사무실의 물건과, 담긴 음식(`fill`·`topping`)·라면 봉지·김치통·젓가락(#187) |
| `places.py` · `bases.py` | 옥상·복도·욕실·부엌·사무실·회의실·엘리베이터·골목(#187)과 세트가 함께 쓰는 벽·바닥 |
| `solid.py` · `tree.py` | 조각(둥근 상자·타원·기둥·그릇)과 빠르게 찾는 나무(BVH) |
| `glsl.py` · `paint.py` · `draw.py` | 셰이더, 한 장 그리기(품질 세 단계), 그림·영상 저장 |

- **바뀌는 것**: `moves`·`sway`·`show`가 있거나 흐르는 물건은 멈춘 조각(`Show.static`)에 넣지 않고 매 프레임 만든다. 카메라도 그때그때의 자리와 크기를 본다. 튐이 없는지는 시험이 프레임마다 견준다.
- **탈것**: 움직이는 물건 위에 자리 잡거나(`{"on": …}`) 그 위로 걸어가 탄 인물과, 그 위에 놓은 물건은 갑판의 틀(`Show.deck`)에 붙어 함께 간다. 걸어서 내리면 떼어 낸다.
- **차오르는 물**(`set.flood`): 세트 바닥을 덮는 물판 하나(`sets.water`)와 물결 셰이더(`glsl.py`의 `ripple`). `sway` float인 물건은 물을 타고 오르고, 카메라는 물 위에 머문다. 물에는 앞을 채우는 화분을 놓지 않는다.
- **형식 판**(`version`, #191): 지금은 2. 1로 적힌 옛 설명은 **그린 때와 같은 구도와 모양**으로 그리고 해시도 그대로다(`scene.engine`). 2에서만 달라지는 것: 카메라의 size·height를 비우면 엔진이 고름(`Camera._chosen`), 여럿을 가운데로 모아 세움(`Show._gather`), 물건 쪽으로 돌아서도 얼굴이 보임(`_shown`·`_backing`·`Camera._faces`), 고개를 덜 숙임, 말할 때 입을 크게, 면·김의 새 모양(`pools`·`flow.steam`). 새 행동은 두 판 모두에서 쓸 수 있다.
- **행동 하나로 적는 일**(`deeds.py`): 시간표를 짤 때 몸짓과 함께 담긴 것이 바뀌는 때(`_events`)와 흐르는 것(`_streams`)을 적어 두고, 그릴 때 `pool(이름, t)`가 그 시각에 담긴 모습을 준다. 물줄기는 언제나 든 것의 입(`SPOUTS`)에서 나와 받는 것 안에 떨어진다. 처음 하는 일인데 너무 멀면 그 사람을 가까운 데서 시작하게 하고 알린다(`_start_near`).
- **김**(`solid.VAPOR`): 2판의 연기·김은 빛이 부딪히는 조각이 아니다. `paint._vapor`가 따로 떼어 마무리 셰이더에 주고, 지나는 두께만큼 옅게 얹는다. 한 장에 64개까지.
- **씨앗값**(`seed`, 일에 적는 정수): 숨·깜박임·흔들림이 시작하는 때만 옮긴다. 같은 설명·초·씨앗값이면 초안(540×960 `draft`)과 고화질(1080×1920)의 구도와 동작이 같다. 없거나 0이면 씨앗값이 생기기 전과 같은 그림이다.
- **걸린 시간**: 결과에 준비(검사·시간표·카메라·셰이더)와 그리기를 나눠 보낸다(위 `X-Prepare-Seconds`·`X-Draw-Seconds`·`X-Frame-Seconds`). 식히느라 쉰 시간은 그리기에 넣지 않는다.
- **좌표**: m, x 오른쪽·y 위·z 화면 앞. 인물과 물건의 앞은 제 +x.
- **재질**: 조각마다 겉감 번호가 있다(`solid.py`의 `FUR`·`CLOTH`·`KNIT`·`GRAIN`·`METAL`…). 털·뜨개·천·나뭇결·깔개·잔디는 그림 파일 없이 셰이더의 식으로 만들고(`glsl.py`의 `skin`), 무늬 한 칸이 화면의 점보다 잘아지면 옅어져(`seen`) 먼 곳이 지글거리지 않는다. 금속·유약·나무 바닥에는 둘레가 비친다(`mirror`). 같은 겉감의 이웃 조각은 이음새의 면과 빛깔을 섞는다(`melt`). 새 겉감은 `solid.py`의 번호와 `skin`의 갈래를 함께 더한다(시험이 견준다).
- **빛**: 해(부드러운 그림자) + 하늘빛 + 한 번 되튄 빛을 반 크기로 셈해 테두리를 지키며 고른다. 표본의 자리가 화면 칸마다 정해져 있어(무작위 수 없음) 같은 때는 늘 같은 그림이고, 멈춘 곳이 지글거리지 않는다. 바싹 붙은 곳은 더 어둡게(발·그릇 밑), 털 가장자리에는 도는 빛, 해가 있는 방과 가게에는 창틀 모양의 햇빛 자국(`sets.BEAM`)이 든다.
- **깊이**: 찍는 것의 가장 뒤까지 또렷하고 그 뒤부터 흐려진다(`Shot.focus`, 얼굴만 찍을 때는 얼굴까지). 화면 앞에 걸치는 화분·공은 따로 흐려서 얹으므로 또렷한 것의 빛깔이 번지지 않는다.
- **저절로 하는 몸짓**(`play._alive`): 숨, 눈 깜박임, 작은 흔들림. 앉거나 멈추면 한 번 눌렸다 돌아오고, 디딘 발은 살짝 퍼지며, 귀·꼬리·머리카락은 몸의 빠르기 변화를 용수철처럼 늦게 따라온다. 모두 시각만의 함수라 어느 프레임부터 그려도 같다.
- **쓰다듬기**: 허리를 조금만 숙이고(`most`), 닿지 않으면 먼저 옮겨 앉거나 한두 걸음 다가간다(`_closer`).
- **걸리는 시간**: GTX 1660 SUPER에서 겉감·흐림을 넣기 전 `normal` 1080×1920 한 장이 0.06~0.08초였다. 지금은 같은 그래픽 없는 기계에서 3배 가까이 걸려 0.2초 안팎으로 어림한다(실제로 재지 않음. `--selftest`의 `[블록]` 줄로 잰다).
- **잘게 나누기**: 한 번에 0.08초쯤만 그리도록 띠의 높이를 재며 맞춘다(Windows의 2초 한도).
- **열과 시간**: 20초마다 그래픽 온도를 보고 82도를 넘으면 76도가 될 때까지(한 번에 40초까지) 쉰다. 쉰 시간은 제한에서 뺀다. 제한은 영상 120초 + 프레임당 8초(최대 30분), 그림 120초. 메모리 한도·멈춤 처리는 그림 장면과 같다(`runner.run`).
- **일의 모양**: `runner.draw`에 `blocks`(장면 설명)가 든 일을 주면 그림(`source`)과 레시피 없이 그린다. `kind`에 `still`(그림 한 장, 장면의 가운데 때)이 더 있다. 앱은 `heartbeat`의 `blocks`가 있는 프로그램에만 이런 일을 맡겨야 한다. 그림 장면의 `ENGINE`·`LOOK`·해시는 그대로다.
- **틀린 설명**: 형식이 틀리거나(`check`) 할 수 없는 일(닿지 않는 것을 물기 등, `play.py`)이면 `fail.code`는 `recipe`이고 detail이 고칠 점 목록이다. detail은 8000자까지 자르지 않고 보낸다. 그리기는 했지만 적은 대로 되지 않은 것(시간이 모자라 덜 걸음, 한 번도 화면에 나오지 않음, 내내 물에 잠김, 방보다 큰 물건)은 `warnings`이고 결과 헤더 `X-Scene-Notes`(JSON 목록을 퍼센트로, 4000자 안)로 간다.
- **생김새**: 모서리가 둥근 나무·플라스틱 장난감. 다른 블록 게임의 캐릭터·얼굴·비율·이름을 따라 하지 않는다.
- **표정**(`feel`, #187): 말하기·바라보기 위에 겹치는 얼굴 값(`actors.MOODS`). 적지 않으면 담담한 곧은 입이다(엔진 2까지는 늘 살짝 웃었다). 말하는 동안에는 입꼬리와 눈썹이 남는다.
- **나중에 생긴 겉모습**(`old`·`beard`·`brows`·`outfit`·`tie`·`helmet`·`badge`, `scene.LATER`)과 `topping`은 적었을 때만 정리한 설명에 넣는다. 그래서 옛 설명의 해시가 그대로다.
- **떠 있는 물건**(`play._land`): 잡거나 먹거나 손을 뻗을 작은 물건이 `lift`로 받칠 곳 없이 떠 있으면 바로 아래나 0.75m 안의 탁자, 없으면 바닥에 내려놓고 알린다. 공중에서 `turn`으로 기울여 붓던 병은 `reach`하는 동안만 적은 자리로 들었다 내려놓는다(`_pour`). 받침에는 `build`로 지은 탁자·가스레인지도 든다. 0초(0.35초까지)에 `grab`하는 것이 그 사람 손 닿는 곳에 떠 있으면 "이미 들고 있음"으로 보고 처음부터 쥐게 한다(`_in_hand`. 그 앞에 그 물건 곁으로 가는 `walk`가 있어도 같고, 그 걸음은 하지 않는다). 내려놓을 자리에 이미 다른 물건이 있으면 옆으로 비켜 놓는다(`_aside`). `moves`의 to·shift로 날아오는 것, `sway`·`show`가 있는 것, 벽 가까이 있는 것(`_on_wall`), 손만 뻗는 `build`·`clock`(초인종·단추·벽시계)은 뜻한 것으로 보고 그대로 둔다.
- **사람이 나오는 문**(`knock`의 `answer`, `deeds._doorway`): 문틀만큼 벽을 뚫고 뒤에 어두운 칸을 둔다(마당처럼 벽이 없으면 문틀만). 나올 사람은 안으로 열리는 문짝이 스치지 않는 뒤에 서 있다가 걸어 나온다. 두드린 사람은 한 걸음 비켜서고, 둘은 나란한 깊이에 서서 말하는 얼굴이 옆모습보다 뒤로 돌아가지 않는다.
- **든 것으로 치기**(`strike`, `strikes.py`, #204): 닿는 자리에서 거꾸로 푼다. 도구를 칠 각도로 돌려 놓고, 쥔 손에서 면 쪽 끝까지의 길이를 조각에서 재어(`solid.support`) 손을 그만큼 떨어뜨린다. 그래서 치는 순간 끝이 면에 꼭 닿고(시험이 4mm 안인지 거리로 잰다), 사이에는 15cm쯤 물러난다. `times`를 비우면 시간에 맞는 만큼 친다.
  - **팔과 도구를 더해도 천장에 닿지 않을 때**: 먼저 **천장을 낮춘다**. 천장을 치는 장면에서만 2.12m로 낮추고(`CEILING`, `Stage.lower`) 벽·창·천장 등도 함께 줄여 벽과 이어지게 한다. 낮춘 천장만 벽보다 밝은 흰색으로 칠한다(`sets.CEIL`, 벽과 같은 색이면 벽 위쪽을 치는 것으로 보인다). 빗자루와 긴 막대는 이것으로 닿는다. 그래도 모자라면(효자손·국자·뒤집개, 아이) 모자란 만큼만 높은 **디딤대**를 발밑에 놓는다. 하던 일이 있던 사람은 디딤대 곁까지 걸어가 올라선다. 까치발은 짧은 다리에서 표가 나지 않아 쓰지 않는다. 컵처럼 짧아서 머리가 먼저 천장에 닿는 것은 그리지 않고 다른 도구를 권한다(`recipe` 실패).
  - 벽은 닿는 거리까지 다가서고, 바닥을 짧은 것으로 칠 때는 허리를 숙이거나 앉는다. 두 손으로 드는 큰 것도 된다.
  - **구도**: camera를 비우면 천장(치는 자리)과 얼굴과 끝을 함께 담는 크기(`roof`)로 조금 올려다본다. 얼굴이 도구나 팔에 가리는 쪽은 피한다. 내려다보는 높이가 적혀 있으면 천장이 보이게 바꾸고 알린다.
  - **반응**: 칠 때마다 먼지가 조금 떨어진다. 천장의 먼지는 밝은 천장에서 보이게 짙은 색이다. 천장을 치면 가까운 등이 잠깐 흔들린다(등이 없는 거실·가게·부엌·욕실에는 매단 등 하나를 더한다. `decor`가 false면 두지 않는다). 벽·바닥을 칠 때는 등이 흔들리지 않는다.
  - **문을 열었더니 안에서 치고 있는 장면**: `knock`의 `answer`는 문 뒤의 사람이 걸어 나오는 일이라 잇지 못한다(문 뒤는 어두운 칸이라 천장도 없다). 열린 문가(`{"by":"door"}`)에 선 사람이 안에서 치는 사람을 보는 집 안 장면으로 적는다. `describe()`의 보기에 있다.
  - 천장을 `build` 판으로 흉내 내면(`_Check.slabs`) `strike`를 쓰라고 알린다. `knock`에 천장·벽을 적으면 `strike`로 읽는다.
- **토끼**(`rabbit`, `actors.Rabbit`, #210): 사람(`Person`)의 뼈대를 물려받아 사람이 하는 일을 모두 한다. 다른 것은 키(어른의 .86), 긴 귀·앞니·수염·짧은 꼬리, 털 빛깔과 앞치마·머리띠·조끼·안경뿐이다. 카메라는 귀 끝까지 담는다.
- **달**(`moon.py`, #210): 셋이다. `kind: "moon"`은 달 위(잿빛 땅·구덩이·둥근 지평선·검은 하늘·작은 지구)이고, 문을 두면 그 문이 달린 작은 집이 함께 선다(옥상에서는 계단참). `set.moon: "big"`은 옥상·길의 밤하늘에 뜬 보름달이고, `"roof"`는 골목·길에서 본 다섯 층 빌라 옥상에 여섯째 층처럼 얹힌 달이다(밑이 옥상에 눌려 앉고 사다리가 이어진다). 큰 달이 있으면 카메라를 바닥 가까이 두고 렌즈를 밀어 사람과 달을 함께 담는다(`Camera._heaven`).
- **떡방아**(`pound`, `chores.py`, #210): `strike`에 넣지 않고 새 행동으로 두었다. `strike`는 한 손으로 든 도구의 끝을 넓은 **면**(천장·벽·바닥)에 대는 일이라 닿을 곳을 엔진이 고르고 면은 그대로다. 찧기는 **그릇 안의 한 점**을 두 손으로 세로로 치고, 벽을 비켜야 하고, 맞은 반죽이 눌린다. 공이의 가장 낮은 점을 반죽 겉에 놓고 두 손을 자루에 맞춘다. 공이는 얼굴을 비켜 카메라에서 먼 쪽으로 기울고, 둘이 찧으면 번갈아 저마다 제 쪽을 친다. 절구가 없는데 `pound`를 적으면 `strike`로 읽는다.
- **사다리**(`climb`·`steady`, #210): 손과 발은 가로대의 자리에 붙어 있다가 두 칸씩 옮겨 짚고, 몸은 그 사이를 고르게 올라간다. 넷 가운데 둘은 늘 짚고 있다. 장면 처음부터 오르는 여럿은 적은 차례대로 위에서부터 줄지어 오른다. 붙잡는 사람은 둘까지다.
- **초인종**(`doorbell`, #210): 새 행동 없이 `knock`의 `to`에 적는다. 편 손가락의 끝이 단추에 닿고 단추가 들어가며 불이 켜진다. `answer`도 같다. 아이가 누르면 손이 닿게 낮게 단다. 나온 사람이 맨 먼저 `grab`하는 것은 든 채로 나온다.
- **엔진 번호**(`scene.BLOCKS`, 지금 6): 장면의 해시에 드는 번호는 그 장면에 필요한 가장 낮은 번호다(`scene.engine`). 1판은 3, 2판은 4, `scene.SINCE`에 적은 것을 쓴 장면만 그보다 높다(`strike`는 5, 토끼·달·떡방아·사다리·초인종은 6). 그래서 이미 만든 편의 해시와 그림은 그대로다(시험이 `backend/tests/baselines/blocks_kept.json`과 견준다).
- **고개**(`_turned`, 2판): 뒤 벽 앞의 싱크대에서 일할 때처럼 비껴 선 몸보다 고개가 더 뒤로 돌아가지 않는다. 뒤통수만 보이던 까닭이었다.
- **국물에 넣은 것**은 겉에 뜬다(`_buoy`). **큰 물건**(물탱크)에는 가운데로 들어가지 않고 가장자리에 선다(`_huge`).
- **물줄기와 사람**: 인물에게 쏜 `stream`은 머리 위에서면 곧게 떨어지고 옆에서면 쏘기 시작한 때의 머리로 날아간다. 부딪히면 머리·몸 둘레로 갈라져 흘러내린다(`flow._split`). 비켜서면 그냥 떨어진다.
- **먼 카메라의 안개**(`paint.clear`): 안개가 11m에 고정돼 있어 큰 물건을 담으려 물러난 카메라에서는 인물까지 뿌옇게 떴다(#187). 이제 찍는 것 뒤끝의 2.3배보다 가까이서 짙어지지 않는다. 밤의 `studio`는 안개와 바닥 빛깔도 어둡다.
- **방 밖의 카메라**: 카메라가 옆벽·앞벽·천장 바깥으로 물러서면 그 벽과 거기 붙은 등은 그리지 않는다(`bases.outside`, `Stage.seen`). 천장이 낮은 욕실·복도·사무실을 위에서 찍어도 화면이 비지 않는다. 새 방에 GHOST 벽을 더하면 `outside`도 함께 부른다.
- **남은 한계**: 카메라는 컷 안에서 한 방향만 본다(돌기 `orbit`은 조금만). 인물끼리 몸이 스치는 것은 막지 않는다. 글자는 없다. 물은 한 면으로 차오를 뿐 물건에 부딪혀 튀지 않고, 물줄기는 겨눈 인물에게만 부딪히며 연기·불은 다른 물건에 막히지 않는다. 음식은 먹어도 줄지 않는다.

- **주인공이 작으면 알린다**(#186): 말하는 이(없으면 무언가 하는 이)의 키가 화면 높이의 30%보다 작고 너비도 절반이 안 되는 때가 장면의 반을 넘으면 "너무 작아요"라고 알린다. 그림은 바뀌지 않는다. 앱은 알림을 장면을 고칠 까닭으로 쓴다(`docs/tasks/shortform-doll.md` "보고 고치기"). 앱이 블록 장면의 `preview`(여덟 때를 4×2로)를 먼저 맡기는 것도 이때부터다.

견본 여덟 개는 `samples/blocks/`, 앞·가운데·끝을 붙인 그림은 `samples/out/block_*.jpg`(`cd scripts && python -m motion.samples.blocks_sheet`로 다시 만든다). 밤의 방·저녁 마당·들판·길 한 장씩은 `samples/blocks/sets/sets.json` → `block_sets.jpg`. 새로 더한 곳·음식·표정은 같은 폴더의 `places.json`·`foods.json`·`faces.json`·`strike.json`·`moon.json` → `block_places.jpg`·`block_foods.jpg`·`block_faces.jpg`·`block_strike.jpg`(#204)·`block_moon.jpg`(#210). 행동 하나로 적는 일과 2판의 구도(#191)는 `deeds.json` → `block_deeds.jpg`이고, 같은 이야기를 예전 방식으로 적어 예전 엔진으로 그린 것과 나란히 둔 그림이 `block_191_before_after.jpg`(왼쪽이 전)다.

![국물에 잠긴 방의 배](samples/out/block_6_flood.jpg)

![불을 끄는 물줄기](samples/out/block_7_hose.jpg)

![부풀어 오르는 면](samples/out/block_8_noodles.jpg)

![밤의 방, 저녁 마당, 들판, 길](samples/out/block_sets.jpg)

![옥상, 복도, 욕실, 부엌, 사무실, 회의실, 엘리베이터, 골목](samples/out/block_places.jpg)

![라면, 김치, 봉지, 물 붓기, 젓가락, 물탱크, 물줄기](samples/out/block_foods.jpg)

![표정 일곱과 차림](samples/out/block_faces.jpg)

![천장·벽·바닥 치기](samples/out/block_strike.jpg)

![달 토끼 편: 옥상의 달, 사다리, 초인종, 토끼, 떡방아, 빌라에 얹힌 달, 빗자루, 매트, 문 앞의 토끼](samples/out/block_moon.jpg)

달 토끼 편(#210)의 장면을 0.3초마다 붙인 것(`python -m motion.samples.blocks_sheet moon/<장면 이름>`):

![5번: 옥상 문을 여니 하늘에서 쿵쿵](samples/out/moon_5_rooftop.jpg)

![6번: 이어 붙인 사다리](samples/out/moon_6_ladder.jpg)

![7번: 달의 초인종](samples/out/moon_7_doorbell.jpg)

![8번: 문을 연 토끼](samples/out/moon_8_rabbit.jpg)

![9번: 떡방아](samples/out/moon_9_pounding.jpg)

![10번: 빌라 6층이 된 달](samples/out/moon_10_sixth_floor.jpg)

![10번: 사람들과 함께](samples/out/moon_10_seen_from_below.jpg)

![11번: 빗자루를 건넴](samples/out/moon_11_broom.jpg)

![12번: 층간소음 매트](samples/out/moon_12_mats.jpg)

![15번: 문 앞의 토끼와 잠옷 차림 주인공](samples/out/moon_15_snoring.jpg)

시험은 `backend/tests/test_motion_blocks.py`·`test_motion_deeds.py`·`test_motion_moon.py`.

### Claude에게 주는 설명
`scene.describe()`가 만드는 글 그대로다(형식 전체와 보기). 코드의 표를 고치면 이 글과 `docs/tasks/shortform-motion.md`의 것도 다시 붙인다(시험이 견준다).
```text
장면을 블록 장난감 인형극처럼 적는 JSON이다. 숫자 좌표가 아니라 이름으로 '누가 언제 어디로 가서 무엇을 한다'를 적으면 엔진이 거리·걸음·관절·카메라를 셈해 3D로 그린다.
{"version":2, "set":{...}, "things":[...], "cast":[...], "acts":[...], "camera":[...], "note":"무엇을 보이려는 장면인지 한 줄"}
set: kind=room(거실(나무 바닥, 벽, 창)), yard(마당(잔디, 울타리, 나무)), street(길거리(찻길, 보도, 건물)), field(들판(풀밭, 언덕, 나무)), shop(가게(타일 바닥, 진열장)), rooftop(옥상(난간, 물탱크, 실외기, 빨랫줄, 뒤로 도시)), hallway(아파트 복도(문 여럿, 계량기, 우산, 창밖)), bathroom(욕실(타일, 세면대, 욕조, 샤워기)), kitchen(부엌(싱크대, 가스레인지, 찬장, 냉장고)), office(사무실(책상, 모니터, 의자)), meeting(회의실(긴 탁자, 의자 줄, 칠판)), elevator(엘리베이터 안(좁다. 둘셋까지)), alley(골목(벽돌 빌라, 전봇대)), moon(달 위(잿빛 땅과 구덩이, 둥근 지평선, 검은 하늘의 별과 작은 지구. door를 두면 달 위의 작은 집이 함께 선다)), studio(배경 없는 한 색 바탕(물건·원리를 보일 때)); time=day(낮), evening(저녁(노을)), night(밤); tone=warm(따뜻하게), clear(맑게), cool(서늘하게), pink(분홍빛); wall·floor=빛깔(없어도 됨); decor=false면 딸린 장식을 뺀다; flood={"height":물 높이 m(발목 0.1, 어른 무릎 0.35, 허리 0.65, 가슴 0.9), "from":처음 높이(기본 0), "start"·"end":0~1, "color", "waves":0~1}(방·마당이 물이나 국물에 잠김. 앞 장면에서 이미 찼으면 from을 height와 같게. 방을 채우는 물은 build가 아니라 이것으로); moon=big(하늘에 크게 뜬 보름달(yard·street·field·rooftop·alley의 밤이나 저녁)), roof(5층 빌라 옥상에 6층처럼 얹힌 큰 달과 옥상에서 달까지 이은 사다리(alley·street의 밤)). 창·화분 같은 장식은 세트에 이미 있으니 things에는 이야기에 필요한 것만 적는다.
빛깔: 이름(white, cream, beige, sand, brown, dark brown, black, gray, light gray, dark gray, silver, gold, red, orange, yellow, green, dark green, mint, teal, sky, blue, navy, purple, lavender, pink, coral) 또는 "#rrggbb".
자리(at·to): "center" · "left" · "right" · "front" · "back" · "front left" · "front right" · "back left" · "back right"(화면에서 본 칸. back은 멀리) · {"by":이름,"side":"left"}(그 곁. side는 화면 쪽이고 없으면 그것의 앞) · {"on":이름} · {"in":이름} · [x,z](m, x는 오른쪽·z는 화면 앞. 꼭 필요할 때만. 방은 가로·세로 약 -2~2). 이름만 적으면 그 곁이다.
things: {"id":영어 이름, "kind", "at", "face"(보는 쪽: front|back|left|right 또는 이름), "size"(0.3~3배), "color", "accent"(둘째 빛깔)}. 최대 24개
  - 위에 놓을 수 있는 것: sofa(소파), chair(의자), bench(긴 의자), bed(침대), table(탁자), low_table(낮은 탁자), counter(계산대·조리대), shelf(선반장), plate(접시), box(상자), rock(돌), boat(배. 위에 서거나 앉아 함께 움직인다), sink(싱크대), stove(가스레인지), washbasin(세면대와 거울), bathtub(욕조), office_desk(모니터 놓인 사무 책상), office_chair(사무 의자), long_table(긴 회의 탁자), water_tank(옥상 물탱크), outdoor_unit(에어컨 실외기), kimchi_box(김치통), build(목록에 없는 것을 parts로 직접 지음)
  - 앉을 수 있는 것: sofa(소파), chair(의자), bench(긴 의자), bed(침대), office_chair(사무 의자)
  - 그 밖: fridge(냉장고), lamp(키 큰 전등), tv(텔레비전), plant(화분), tree(나무), pine(뾰족한 나무), bush(덤불), flower(꽃), fence(울타리), house(집), dog_house(개집), car(차), street_lamp(가로등), sign(세운 간판(글자 없음)), mailbox(우체통), copier(복사기), clothesline(빨래 널린 빨랫줄), utility_pole(전봇대), bin(쓰레기통), ladder(이어 붙인 아주 긴 사다리. 바닥에 서서 화면 위로 끝없이 올라간다(밖에서만))
  - 바닥에 까는 것: rug(깔개), cushion(방석·쿠션), pet_bed(반려동물 침대), mat(발판·매트)
  - 벽에 붙는 것: door(문), window(창), picture(액자), cupboard(찬장), shower(벽 샤워기), towel(걸린 수건), board(흰 칠판), meter(계량기), doorbell(초인종. at을 {"by":문}으로 하면 문 옆에 붙는다)
  - 안에 담는 것(fill: none|kibble|water|milk|rice|soup|coffee|ramen|broth|noodles|kimchi): bowl(밥그릇·그릇), cup(컵), pot(냄비), box(상자), basket(바구니), bathtub(욕조), water_tank(옥상 물탱크), bucket(양동이), mortar(절구. 하얀 떡 반죽이 담겨 있다)
  - 물거나 들 수 있는 것: bowl(밥그릇·그릇), plate(접시), cup(컵), pot(냄비), bottle(병), can(깡통), box(상자), bag(봉지·자루), basket(바구니), gift(선물 상자), kibble(사료 한 입), bone(뼈다귀), bread(빵), apple(사과), fish(생선), cake(케이크), ball(공), book(책), phone(휴대폰), letter(편지·종이), coin(동전), clock(시계), umbrella(접은 우산), bucket(양동이), noodle_block(마른 라면 면 덩어리), ramen_bag(라면 봉지), soup_packet(스프 봉지), noodle_pile(수북이 쌓인 익은 면 더미. moves의 grow로 부푼다), kimchi_box(김치통), chopsticks(젓가락), broom(빗자루), stick(긴 막대), back_scratcher(효자손), ladle(국자), spatula(뒤집개), pestle(절굿공이), rice_cake(하얀 떡), build(목록에 없는 것을 parts로 직접 지음)
  - 흐르는 것: stream(물줄기. at에서 to까지 자라며 흐름), smoke(연기·김. 피어오름), fire(불. 일렁임)
  - 물건에는 더 적을 수 있다: "lift"(바닥이나 놓인 곳에서 띄울 높이 m), "moves"·"sway"·"show"(시간에 따라 바뀜. build의 조각에도 하나하나 쓴다. 인물에는 못 쓴다).
  - 음식: 그릇·냄비·양동이·욕조·물탱크의 fill에 ramen(국물 라면. 달걀·파가 얹힘)·noodles(건진 면)·broth(라면 국물)·kimchi를 쓴다. topping은 얹는 것 목록: egg(달걀), scallion(파), kimchi(김치), noodle_block(마른 면 덩어리). 예: {"id":"pot","kind":"pot","fill":"water","topping":["noodle_block"]}. 젓가락에 걸린 면은 {"kind":"chopsticks","fill":"noodles"}. 면을 build로 짓지 않는다.
  - 손에 잡을 물건은 탁자나 바닥에 놓는다. lift로 공중에 띄워 두고 grab·reach·eat를 하면 엔진이 가까운 탁자나 바닥에 내려놓는다(물에 떠 있는 것은 sway float). 처음부터 손에 들고 있으면 "at":{"by":그 사람}, "lift":0.65에 두고 start 0에 grab한다.
    - moves: [{"start":0~1, "end":0~1, "to":가서 놓일 자리 | "shift":[오른쪽,위,앞] m(처음 자리에서), "grow":몇 배(숫자 하나나 [너비,높이,깊이], 처음 크기 기준), "hold":커질 때 붙박인 쪽(bottom|top|left|right|front|back|center. 기본 bottom), "turn":[x,y,z] 도, "pace":soft(천천히 떠나 천천히 멈춤), even(같은 빠르기), fall(점점 빨라져 떨어지고 살짝 튐)}]. 적은 것만 바뀌고 다음 줄까지 그대로 있는다. 조각에는 to 대신 shift. 최대 8줄. 스스로 움직이는 것에만 쓴다(인물이 옮기는 것은 grab·drop).
    - sway: float(물에 뜬 듯 오르내리며 기우뚱. set.flood가 있으면 차오르는 물을 타고 함께 오른다), wobble(젤리·면처럼 출렁출렁), shake(덜덜 떨림). 세기는 {"how":"float","size":0~1}.
    - show: [언제부터,언제까지]. 그 밖의 때는 없다. 나타날 때 톡 커지고 사라질 때 톡 줄어든다.
    - 움직이는 물건 위의 인물과 물건은 함께 움직인다(탈것). 배에 태우기: {"id":"boat","kind":"boat","at":"left","sway":"float","moves":[{"start":0,"end":0.9,"to":"right"}]}, 인물은 "at":{"on":"boat"}. 타고 있는 동안에는 walk를 쓰지 않는다(쓰면 내린다).
  - 흐르는 것 stream·smoke·fire는 흐름·일렁임이 저절로 나온다. at에 {"on":이름}을 쓰면 물건이나 사람 머리(stream은 입) 위에서 난다. size로 굵기·크기, show로 언제 나올지.
    - 물줄기: {"id":"water","kind":"stream","at":"left","lift":1.2,"to":{"in":"pot"},"arc":0.2,"show":[0.2,0.8]}. at에서 나와 to까지 자라며 떨어진다. to가 없으면 바로 아래 바닥. arc는 위로 솟는 높이 m. 사람 머리·몸에 닿으면 갈라져 흘러내린다. at에 {"on":"shower"}(sink·washbasin도)를 쓰면 그 물 나오는 데서 떨어진다.
    - 냄비의 김: {"id":"steam","kind":"smoke","at":{"in":"pot"},"color":"white","size":0.6} · 불: {"id":"flame","kind":"fire","at":"right","moves":[{"start":0.2,"end":0.7,"grow":2.5}]}
    - 떨어지는 것: {"id":"apple","kind":"apple","at":"center","lift":2,"moves":[{"start":0.2,"end":0.35,"to":"center","pace":"fall"}]} · 부풀어 넘치는 면: {"id":"heap","kind":"noodle_pile","at":{"in":"pot"},"sway":"wobble","moves":[{"start":0,"end":0.8,"grow":[1.4,2.2,1.4]}]}
  - build의 parts: [{"shape":box|ball|rod|tub, "size":[너비,높이,깊이] m, "at":[오른쪽,가운데 높이,앞] m, "color", "round":0~1(모서리 둥글기), "turn":[x,y,z] 도, "top":위쪽 굵기 비율(rod·tub), "finish":matte|wood|metal|fur|glow}]. 바닥은 높이 0. 어른 키가 1.4m, 강아지 키가 0.7m다. 최대 60조각
cast: {"id", "kind":dog(강아지), cat(고양이), adult(어른), child(아이), rabbit(토끼(두 발로 서서 손을 쓰고, 사람이 하는 행동을 모두 한다)), "at", "face", "pose":stand(서기), sit(앉기), lie(엎드리기·눕기), sleep(잠자기), "size"(0.5~1.6배)}. 최대 5명
  - 동물의 생김새: color(털), belly(배·주둥이), socks(발), ears(귀 처짐·쫑긋: floppy|pointed), pattern(얼룩·줄무늬: none|patch|stripes), collar(목걸이(인식표가 달림))
  - 사람의 생김새: top(윗옷), bottom(바지), shoes(신), skin(살갗), hair(머리 모양. perm은 뽀글 파마, chignon은 쪽진 머리: short|long|bun|tails|cap|none|perm|chignon), hair_color(머리색), cap(모자(hair가 cap일 때)), apron(앞치마), sleeves(소매: long|short), glasses(안경: true|false), old(노인: 주름·흰 눈썹·굽은 등. 머리도 light gray나 white로: true|false), beard(콧수염·턱수염·덥수룩: none|mustache|goatee|full), beard_color(수염색. 없으면 머리색), brows(눈썹색. 없으면 머리색), outfit(정장(깃·넥타이. 빛깔은 top·bottom)·잠옷: plain|suit|pajamas), tie(넥타이), helmet(안전모), badge(목에 건 사원증: true|false)
  - 토끼의 생김새: color(털), ears(귀 쫑긋·한쪽이 접힘: up|bent), top(조끼), apron(앞치마), headband(머리띠), glasses(안경: true|false)
acts: {"who":이름, "do":행동, "start":0~1, "end":0~1, ...}. 시각은 장면 길이의 비율이다. 최대 40개. 행동:
  - walk: 걸어감. 너무 멀면 저절로 뛴다 [to 꼭 · via 써도 됨 · face 써도 됨] *
  - run: 뛰어감 [to 꼭 · via 써도 됨 · face 써도 됨] *
  - turn: 제자리에서 to 쪽으로 몸을 돌림 [to 꼭] *
  - stand: 일어섬·멈춰 섬 *
  - sit: 앉음. on이 있으면 그 위에(바로 앞까지 먼저 walk) [on 써도 됨] *
  - lie: 엎드림(사람은 누움). on도 됨 [on 써도 됨] *
  - sleep: 엎드려 눈을 감고 잠 [on 써도 됨] *
  - eat: 그릇의 것이나 손·입에 든 것을 먹음 [what 꼭] *
  - grab: 동물은 입으로 물고 사람은 손으로 듦. 그 뒤로 계속 들고 다님 [what 꼭] *
  - drop: 든 것을 내려놓음. to가 없으면 바로 앞 바닥 [what 써도 됨 · to 써도 됨] *
  - pour: 든 것(what)을 to 위로 들어 기울여 부음. 물줄기가 든 것의 입에서 나와 to 안으로 떨어지고 to가 차오른다. fill은 붓는 것(안 적으면 든 것에 맞게), makes는 다 부은 뒤 to에 담긴 것(안 적으면 저절로) [to 꼭 · what 써도 됨 · fill 써도 됨 · makes 써도 됨] (사람·토끼만) *
  - add: 든 것(what)을 to 안에 넣음. 라면 봉지·면·스프·김치처럼 섞이는 것은 안으로 들어가 사라지고 to에 담긴 것이 바뀐다. makes는 넣은 뒤 to에 담긴 것(안 적으면 저절로) [to 꼭 · what 써도 됨 · makes 써도 됨] *
  - stack: 든 것(what)을 to 위의 더미에 얹음. to는 물건이나 바닥의 자리. 여럿이 같은 to에 저마다 얹으면 빈 다음 자리에 차곡차곡 쌓인다 [to 꼭 · what 써도 됨] (사람·토끼만) *
  - knock: to(문)를 두드림. to가 초인종(doorbell)이면 손끝으로 누름. answer에 사람을 적으면 그 사람은 문 뒤에 있다가(자리는 엔진이 정함) 문이 열리고 걸어 나온다 [to 꼭 · answer 써도 됨] (사람·토끼만) *
  - pound: 절굿공이(what)를 두 손으로 들어 to(절구) 안의 떡 반죽을 쿵쿵 찧음. 끝이 반죽에 닿고 반죽이 눌리는 것은 엔진이 맞춘다. times는 찧는 횟수(안 적으면 시간에 맞게) [to 꼭 · what 써도 됨 · times 써도 됨] (사람·토끼만) *
  - climb: to(사다리)를 두 손과 두 발로 한 칸씩 올라감. 여럿이 같은 사다리를 오르면 줄지어 오른다(먼저 적은 사람이 위). start가 0이면 이미 오르는 중이다. 그 뒤로는 사다리에 남는다 [to 꼭] (사람·토끼만) *
  - steady: to(사다리) 곁에 서서 두 손으로 붙잡아 줌 [to 꼭] (사람·토끼만) *
  - strike: 든 것(what)의 끝으로 to를 쿵쿵 침. to는 ceiling(천장)·wall(벽)·floor(바닥). 닿는 자리·천장 높이·디딤대·먼지는 엔진이 맞춘다. times는 치는 횟수(안 적으면 시간에 맞게) [to 꼭 · what 써도 됨 · times 써도 됨] (사람·토끼만) *
  - give: 든 것을 to에게 건넴 [to 꼭 · what 써도 됨] *
  - reach: to 쪽으로 손(앞발)을 뻗음 [to 꼭]
  - pet: to를 쓰다듬음 [to 꼭] (사람·토끼만)
  - wave: 손을 흔듦 (사람·토끼만)
  - look: to를 바라봄. 다음 look까지 이어짐 [to 꼭]
  - tilt: 고개를 갸웃
  - nod: 고개를 끄덕임
  - shake: 고개를 저음
  - talk: 입을 움직여 말함(짖음)
  - wag: 꼬리를 흔듦 (동물만)
  - feel: mood의 표정을 지음: calm(담담함) · serious(진지함) · worry(걱정) · surprise(놀람) · sleepy(졸림) · smile(웃음) · angry(화남). 안 적으면 담담한 얼굴이고, end가 없으면 다음 feel까지 말하거나 걷는 동안에도 남는다 [mood 꼭]
  - surprise: 깜짝 놀람: 눈이 커지고 움찔 [to 써도 됨]
  - joy: 기뻐함: 웃는 눈, 들썩임
  - wary: 눈치를 봄: 몸을 낮추고 귀를 눕힘
  - *표는 몸을 다 쓰는 행동이라 한 사람 것끼리는 차례로 이어진다. 나머지(look·wag·joy·tilt…)는 걷거나 앉은 채로 겹쳐 쓴다.
  - **붓기·넣기·쌓기·문 두드리기·치기·찧기·사다리 오르기는 행동 하나로 적는다**(물줄기·차오름·열리는 문·쌓이는 자리·닿는 천장과 반죽·짚는 사다리 칸은 엔진이 그린다. stream·show·moves로 흉내 내지 않는다). 곁까지 걸어가는 것도 2m 안이면 저절로 한다. pour·add·stack·strike·pound는 what에 적은 것을 처음부터 들고 있는 것으로 보므로 grab이 없어도 된다(놓여 있던 것을 집어서 하려면 grab을 먼저).
    - 붓기: {"who":"mom","do":"pour","what":"bottle","to":"pot","fill":"water","start":0.1,"end":0.7}. 받는 것의 fill에는 **붓기 전에** 담겨 있던 것만 적는다(비었으면 적지 않는다).
    - 넣기: {"who":"mom","do":"add","what":"bag","to":"pot","makes":"ramen","start":0.2,"end":0.6}. 봉지를 기울여 면만 쏟으려면 라면 봉지를 pour한다.
    - 문 두드리기: things에 {"id":"door","kind":"door","at":"center"}, {"who":"dad","do":"knock","to":"door","answer":"neighbor","start":0,"end":0.6}. 나온 사람의 talk·feel은 end 뒤에 적는다.
    - 초인종 누르기: things에 {"id":"door","kind":"door","at":"center"}, {"id":"bell","kind":"doorbell","at":{"by":"door"}}, {"who":"dad","do":"knock","to":"bell","answer":"bunny","start":0,"end":0.6}. 달 위(set moon)에서도 똑같이 적는다.
    - 떡 찧기: things에 {"id":"mortar","kind":"mortar","at":"center"}, {"id":"pestle","kind":"pestle"}, {"who":"bunny","do":"pound","what":"pestle","to":"mortar","start":0}. 찧으면서 talk도 된다.
    - 사다리 오르기: set에 "moon":"big", things에 {"id":"ladder","kind":"ladder","at":"center"}, 오를 사람마다 {"who":"dad","do":"climb","to":"ladder","start":0}, 붙잡아 줄 사람은 {"who":"mom","do":"steady","to":"ladder","start":0}. 화면에서 크게 보이게 오르는 사람은 둘까지가 알맞다.
    - 매트 깔기: mat은 손에 들 수 없으니 얇은 판을 build로 지어 들고 있다가 내려놓는다. things에 {"id":"pad","kind":"build","at":{"by":"mom"},"lift":0.65,"parts":[{"shape":"box","size":[0.62,0.04,0.56],"at":[0,0.02,0],"color":"mint"}]}, {"who":"mom","do":"grab","what":"pad","start":0,"end":0.02}, {"who":"mom","do":"drop","what":"pad","to":[0.4,0.2],"start":0.1,"end":0.4}.
    - 큰 달: set에 "moon"을 적으면 look의 to와 camera의 look에 "moon"을 쓸 수 있고(달을 올려다봄), camera를 비워 두면 사람과 달을 함께 담는다. 빌라에 얹힌 달만 보이려면 {"set":{"kind":"alley","moon":"roof"},"camera":[{"look":"moon"}]}.
    - 쌓기: 저마다 제 봉지를 들고 {"who":"dad","do":"stack","what":"bag1","to":"table"}, {"who":"mom","do":"stack","what":"bag2","to":"table"}처럼 to를 같게 적는다.
    - 치기: {"who":"dad","do":"strike","what":"broom","to":"ceiling","times":3,"start":0.1,"end":0.7}. what은 손에 드는 것이면 무엇이든(broom·stick·back_scratcher·ladle·spatula가 알맞다). 천장·벽은 안(room·shop·hallway·bathroom·kitchen·office·meeting·elevator)에만 있다. **천장을 build의 판이나 상자로 흉내 내지 않는다**: 이 행동을 쓰면 벽과 이어진 천장이 화면에 보이고, 손이 닿지 않으면 엔진이 천장을 낮추거나 디딤대를 놓는다.
    - 문을 열었더니 안에서 치고 있는 장면: 문 밖이 아니라 **집 안**에서 보여 준다. things에 {"id":"door","kind":"door","at":"left","open":1}, 문을 연 사람은 {"at":{"by":"door"}}에서 치는 사람을 look하고, 치는 사람은 "right"에서 start 0부터 strike한다.
  - 멀리 있는 것을 물거나 앉으려면 먼저 walk로 그 곁에 간다. 문 것은 drop·give를 할 때까지 저절로 따라다닌다. 거리에 비해 시간이 짧으면 뛰고, 그래도 모자라면 덜 간다(보통 걸음은 1초에 강아지 0.7m·어른 0.9m).
  - 5초 장면이면 큰 행동은 2~4개가 알맞다. 첫 1초 안에 눈에 띄는 움직임을 두고, 끝에는 0.5초쯤 표정을 보여 준다. 가만있는 인물에게도 look 하나는 준다.
  - 숨쉬기·눈 깜박임·작은 흔들림, 걸을 때 늦게 따라오는 귀와 머리카락은 엔진이 저절로 넣으니 적지 않는다. pet은 손이 닿지 않으면 조금 다가가서 쓰다듬는다(멀면 walk를 먼저).
camera: [{"start":0, "look":이름 또는 [이름들], "size":all(모두 보이게), full(온몸), knee(무릎 위), face(얼굴), detail(물건·손·입 아주 가까이), "from":auto|front|front left|front right|left|right, "height":low(바닥 가까이), eye(눈높이), high(조금 위), top(거의 위에서), "move":still(멈춤), follow(따라감), in(다가감), out(물러남), orbit(옆으로 돎)}]. **size·from·height는 적지 않는 것이 기본이다**: 엔진이 찍을 사람들이 화면에 꽉 차고 행동하는 사람의 얼굴이 보이는 크기와 쪽을 고른다. 얼굴만·물건만 크게처럼 꼭 정할 까닭이 있을 때만 적는다(적으면 그대로 따른다). 보통 하나, 최대 4개(start마다 컷이 바뀐다). 자막은 화면 높이 50~65%에 얹히므로 엔진이 주인공을 그 위에 둔다.
하지 말 것: 글자·간판 문구·로고(그릴 수 없다), 여섯 명 넘는 무리, 화면 밖에서 벌어지는 일.
보기: {"version":2,"set":{"kind":"room","time":"day","tone":"warm"},"things":[{"id":"bowl","kind":"bowl","at":"back left","color":"silver","fill":"kibble"},{"id":"bite","kind":"kibble","at":{"in":"bowl"}},{"id":"sofa","kind":"sofa","at":"right","face":"left"}],"cast":[{"id":"dog","kind":"dog","at":{"by":"bowl"},"face":"bowl","color":"orange","collar":"red"},{"id":"mom","kind":"adult","at":{"on":"sofa"},"pose":"sit","hair":"long"}],"acts":[{"who":"dog","do":"eat","what":"bowl","start":0,"end":0.16},{"who":"dog","do":"grab","what":"bite","start":0.16,"end":0.28},{"who":"dog","do":"walk","to":{"by":"mom"},"start":0.3,"end":0.68},{"who":"dog","do":"drop","start":0.7,"end":0.82},{"who":"dog","do":"look","to":"mom","start":0.82},{"who":"dog","do":"wag","start":0.66},{"who":"mom","do":"look","to":"dog","start":0.3}],"camera":[{"look":"dog","move":"follow"}]}
```
