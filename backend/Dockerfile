# Codex CLI·Claude Code CLI(npm 패키지)를 쓰기 위해 Node 실행 파일을 가져온다
FROM node:24-slim AS node

FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-nanum ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# 대표 이미지 꾸밈용 한글 글꼴(SIL OFL 1.1, Google Fonts 저장소).
# 커밋을 고정하고 SHA-256을 확인한다. 받기나 확인이 실패하면 빌드가 실패한다.
RUN python - <<'EOF'
import hashlib, pathlib, urllib.request
base = "https://raw.githubusercontent.com/google/fonts/3cb0866aebe5de40156f418a1750cb329e81ebdb/ofl/"
fonts = {
    "blackhansans/BlackHanSans-Regular.ttf": "31960809284026681774a8e52dc19ebcad26cf69b0ad9d560f288296fbb52739",
    "jua/Jua-Regular.ttf": "769677aef240bfc3b9965f2b50748075bff885e6c6992fc591a3fb268279f898",
    "dohyeon/DoHyeon-Regular.ttf": "35644be7f28e0a68a447b1f7af351dcde5674b870f24f7b5f43e26d00b4ab653",
    "gaegu/Gaegu-Bold.ttf": "cc38a4af9506a45254d1ce07c589ec473d9e5f0be319e5a77b17c214903f8c1c",
    "nanumpenscript/NanumPenScript-Regular.ttf": "6f0d1ab29c7894010dc88831fb7a0a51edb79136e450344183de5b1a8b52bd43",
}
target = pathlib.Path("/usr/share/fonts/truetype/cover")
target.mkdir(parents=True, exist_ok=True)
for path, digest in fonts.items():
    data = urllib.request.urlopen(base + path, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise SystemExit(f"글꼴 해시가 다릅니다: {path}")
    (target / path.split("/")[1]).write_bytes(data)
EOF

# 얼굴 모자이크용 얼굴 찾기 모델(YuNet 2023mar, MIT, opencv_zoo 저장소). 커밋을 고정하고 SHA-256을 확인한다.
# Git LFS 파일이라 raw 주소가 아닌 media 주소에서 받는다. 받기나 확인이 실패하면 빌드가 실패한다.
RUN python - <<'EOF'
import hashlib, pathlib, urllib.request
url = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/f12e12798e8314f7c074a6656816c048dcc95b7a/"
    "models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
digest = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
data = urllib.request.urlopen(url, timeout=60).read()
if hashlib.sha256(data).hexdigest() != digest:
    raise SystemExit("얼굴 찾기 모델 해시가 다릅니다")
target = pathlib.Path("/opt/models")
target.mkdir(parents=True, exist_ok=True)
(target / "face_detection_yunet_2023mar.onnx").write_bytes(data)
EOF

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# 웹 검색 확인 버전(2026-12-14). 올릴 때는 `codex exec --help`와 web_search·features 설정이 받아들여지는지 확인한다
ARG CODEX_VERSION=0.177.4
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
# 클립 대본용 Claude Code CLI는 버전을 고정한다(docs/tasks/clips.md). 올릴 때는 app/ai/claude_code.py의 옵션을 새 버전 --help로 확인한다
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && npm install -g @openai/codex@${CODEX_VERSION} \
    && npm install -g @anthropic-ai/claude-code@2.1.332 \
    && npm cache clean --force

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
