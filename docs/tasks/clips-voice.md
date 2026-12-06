# 클립 목소리: 직접 만드는 음성(실험 중, 2026-12-06 집 PC)

사용자 요청(12-06): 일레븐랩스·타입캐스트 같은 서비스를 벤치마킹해서 **써봄 안에서 음성 파일을 만드는 기능**. edge-tts·Supertonic·MeloTTS는 "기계음, 다 별로"로 거절됨. 일레븐랩스 등 서비스 견본은 가입이 필요해 사용자가 직접 들어 보는 중(결정 전).

## 지금까지 결과

- 모델: **CosyVoice2-0.5B, Fun-CosyVoice3-0.5B-2512**(Apache-2.0, 상업 이용 가능, 한국어 지원). 옛 CosyVoice-300M-SFT의 한국어 여자 목소리는 발음이 뭉개지고 끊겨 탈락.
- 레퍼런스 쇼츠(youtube.com/shorts/Ny1Vv2NvBfw) 분석: 여자 목소리(F0 중앙값 약 213Hz), 초당 약 8.5음절, 쉼 6%, 질문형 첫마디 + 해요체. 말투·속도만 참고하고 **그 목소리 복제는 하지 않음**(권리 문제).
- 1차 견본(B~F, 대본 통째 생성): Whisper로 받아 적으면 대본과 거의 같음. 사용자 평: "자연스럽게 이어지는 곳도 있지만 완전 어색하게 빗나가는 곳이 있다", "일반 여자 목소리, 아이덴티티 없음", "전체적으로 너무 빠름"(쉼 자르기 + 1.1~1.3배 빠르게 한 탓).
- 2차(G·H): 문장마다 따로 만들고 후보 3개 중 Whisper 글자 오차(CER)가 가장 작은 것을 고름, 속도 원래대로(1.0), 문장 사이 0.22~0.32초 쉼, 소리 크기 맞춤. 결과는 아래 "2차 결과".
- **2차 결과**: G(CosyVoice2) 25.1초·초당 4.8음절, H(CosyVoice3) 27.5초·초당 4.4음절(레퍼런스 8.5, 1차 B~F 5.6~8.4). 문장별 Whisper 오차는 대부분 0, 첫 문장 0.05~0.11, "만 이천 원"은 Whisper가 숫자로 적어서 높게 나옴(소리 문제 아님). 집 RTX 5060에서 문장 8개 × 후보 3개 + 고르기 약 70초. 사용자 판단 전(다음에 들려줄 것: `v3_G_cv2.mp3`, `v3_H_cv3.mp3`, 집 PC 임시 폴더). 1차보다 느려서 5~6음절 사이로 맞추는 조정이 필요할 수 있음.
- 약점: CosyVoice2/3는 짧은 목소리 견본을 따라 하는 모델인데, 지금 견본은 모델이 만든 소리(사람 녹음 아님) → 목소리 개성이 없음. **사용자(또는 허락받은 사람)의 15~30초 녹음 + 읽은 문장**을 주면 가장 크게 좋아질 것.
- 집 PC RTX 5060에서 18초 음성 생성 약 17초(첫 회는 예열로 56초).

## 서버에서 돌릴 수 있나(infra 확인 12-06, 읽기만)

- 서버 노트북에 **GTX 1050 4GB**가 있음(CLAUDE.md의 "GPU 없음"은 틀린 기록이었음). 드라이버 526.98(CUDA 12.0까지) → PyTorch는 cu118/cu121 빌드, Pascal(sm_61) 지원 확인 필요.
- WSL 안 `nvidia-smi`는 됨. **Docker `--gpus all`은 안 됨**(WSL 안 Docker Engine에 NVIDIA Container Toolkit 없음). 쓰려면 toolkit 설치 + Docker 설정 변경 + WSL 메모리 4→6GB 정도(사용자 승인 + infra 작업).
- 메모리: WSL 3915MB 중 available 2441MB. 모델 프로세스는 RAM 1~2GB → 워커(1GB 한도) 안이 아니라 따로 컨테이너, 누를 때만 올리고 끝나면 내림.
- 다른 길: 집 PC가 만들기(켜져 있을 때만), 또는 지금처럼 사용자가 파일을 올리고 써봄이 맞춤(이미 있음).

## 다시 돌리는 법(그래픽카드 있는 PC)

파일은 `docs/tasks/clips-voice/`(Dockerfile, run4.sh, run_v3.py). 작업 폴더에 `CosyVoice` 저장소(`git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git`)를 두고:

1. `cosyvoice/cli/frontend.py`의 wetext 블록 맨 앞에 `raise ImportError` 한 줄(한국어엔 필요 없고, 자료를 modelscope에서 받다 403으로 오래 멈춤).
2. 모델은 Hugging Face에서 받음(modelscope는 초당 0.6MB로 너무 느림): `FunAudioLLM/CosyVoice2-0.5B` → `models/CosyVoice2-0.5B-hf`, CosyVoice3는 run4.sh가 받음.
3. `docker build -t tts-cosy .` 후 `docker run --rm --gpus all -v <작업폴더>:/work -v <출력>:/out tts-cosy bash /work/run4.sh`.
4. 목소리 견본 `/out/_prompt.wav`가 필요(지금은 모델 기본 목소리로 만든 것). 사람 녹음으로 바꾸면 run_v3.py의 `PROMPT_TEXT`를 녹음에서 읽은 문장으로 바꾼다.

함정: pyworld는 빌드 도구 필요(이미지에 build-essential), openai-whisper==20231117은 요즘 설치 도구로 빌드 실패(20250625 사용), pyarrow 최신은 numpy 2 필요(18.1.0 고정), 새 CosyVoice2는 견본을 텐서가 아니라 파일 경로로 받음.

## 다음

1. 사용자가 2차 견본(G·H)을 듣고 판단. 사람 목소리 견본 녹음 여부.
2. 품질이 되면: 어디서 만들지 정하기(서버 1050 준비 vs 집 PC) → 클립 담당에 '목소리 만들기' 버튼(대본 → 문장별 생성·고르기 → 기존 목소리 맞추기로 자막·장면 정렬).
3. 안 되면: GPT-SoVITS 등 다른 모델, 또는 서비스(일레븐랩스·타입캐스트·클로바더빙) 중 고르기.
