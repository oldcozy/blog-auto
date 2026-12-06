FROM pytorch/pytorch:2.7.1-cuda12.8-cudnn9-runtime
RUN apt-get update -qq && apt-get install -y -qq sox ffmpeg build-essential >/dev/null 2>&1 && rm -rf /var/lib/apt/lists/*
RUN pip install -q "numpy==1.26.4" pyworld==0.3.4 conformer==0.3.2 diffusers==0.29.0 gdown hydra-core==1.3.2 HyperPyYAML==1.2.3 inflect==7.3.1 librosa==0.10.2 lightning==2.2.4 matplotlib modelscope==1.20.0 omegaconf==2.3.0 onnx onnxruntime-gpu openai-whisper==20250625 protobuf==4.25 pyarrow==18.1.0 pydantic==2.7.0 rich soundfile transformers==4.51.3 x-transformers==2.11.24 wetext==0.0.4 wget huggingface_hub
