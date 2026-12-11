# 집 PC(호스트에 Python 없음, RTX 5060)에서 돌리는 상자. 회사 PC는 Windows 가상환경(.venv)으로 돌렸다.
# docker build -t sseobom-voice docs/tasks/clips-voice/qwen3
# docker run --rm --gpus all -v %CD%\docs\tasks\clips-voice\qwen3:/w -v sseobom-voice-hf:/hf -e HF_HOME=/hf -w /w sseobom-voice python clone_all.py
FROM python:3.12-slim
RUN pip install --no-cache-dir torch torchaudio --index-url https://download.pytorch.org/whl/cu128 \
 && pip install --no-cache-dir qwen-tts==0.1.1 soundfile psutil
ENV PYTHONIOENCODING=utf-8
