# 숏폼 움직임 엔진 (이슈 #127)

그림 한 장 + 레시피(JSON) → 움직이는 장면 영상. 서버 노트북의 Windows 쪽에서 `scripts/motion_agent.py`가 앱의 일을 받아 그린다.

## 앱과 주고받는 말 (`/api/motion/agent/...`)
토큰은 체험단 연결기와 같은 `Authorization: Bearer <TRIAL_AGENT_TOKEN>`. 맡은 뒤의 요청에는 `X-Claim-Token` 머리말이 붙는다. JSON 요청에는 본문에도 `claim_token`이 있다.

| 요청 | 보내는 것 | 돌려받는 것 |
|---|---|---|
| `POST heartbeat` | `{protocol_version:1, state:"idle"\|"working"\|"waiting_memory", engine, renderer, free_mb, job}` | 아무 JSON |
| `POST claim` | `{request_id, protocol_version:1}` 대답을 잃으면 같은 `request_id`로 다시 온다(같은 일을 다시 줄 것) | `{job: null}` 또는 `{job: {id, kind, scene, width, height, fps, seconds, recipe, after, closeup}, claim_token}`. `after`(뒤 그림도 받아 갈 것)·`closeup`(확대한 칸도 그릴 것)은 엔진 4부터 있고, 없으면 거짓으로 본다 |
| `GET source/{id}` | | 그림 바이트(png·jpg·webp, 40MB까지) |
| `GET after/{id}` | `after`가 참인 일에서만(속이 드러나는 장면) | 뒤 그림 바이트. 앞 그림과 같은 크기·구도 |
| `POST progress/{id}` | `{claim_token, done, total}` 5초마다. 맡음을 이어 가는 신호이기도 하다 | `{cancel: true}`면 그리기를 멈추고 버린다 |
| `POST result/{id}` | 본문 = 파일 그대로. `Content-Type: video/mp4`(final) 또는 `image/jpeg`(preview), `X-Content-Sha256`, `X-Recipe-Hash`, `X-Frames` | 아무 JSON. 같은 결과가 두 번 와도 한 번만 저장 |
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
  - 도로를 못 알아보면 적힌 길로 반만 가고, 바퀴 밑이 바닥색이 아니면 거기서 멈춘다. 한 일은 모두 `warnings`에 적는다.
  - 남은 한계: 차와 그늘이 도로를 많이 가린 그림에서는 차선에서 조금 밀리거나 세워 두는 차가 생긴다. 도로와 색이 같은 갓길·보도는 도로로 본다.
- **떠난 자리의 자국**(#132): 자국은 대개 메우기가 아니라 **오리기**에서 생긴다. 레시피의 상자가 차보다 작으면 테두리가 네모난 윤곽으로 남으므로, 오린 모양이 상자 변에 길게 닿으면 물체에 있는 색으로만 넓혀 더 오린다(`_outgrow`). 물체에 붙어 온 차선 조각은 떼어 낸다(`Road._unpaint`). 제 그림자는 폭을 정해 자르지 않고 통째로 옮긴다. 마지막으로 고친 자리의 밝기를 바로 바깥 도로에 맞춘다(`settle`). 차선은 양쪽 끝의 굵기와 색을 재서 그 사이를 채우고, 길 방향과 25도 넘게 어긋나면 잇지 않고 도로색으로 둔다(`join_lines`).
- **아직 남는 것**: 가장자리 차선 바깥(연석 옆)에 진 햇빛 그림자, 가로수 그늘과 이어진 차 그림자의 끝. 도로인지 확실하지 않은 곳은 건드리지 않는다. 끊어진 중앙선이 차에 가려 있었으면 한 줄로 이어질 수 있다.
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
