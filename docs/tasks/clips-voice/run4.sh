set -e
export XDG_CACHE_HOME=/work/xdg
[ -f /work/models/CosyVoice3-hf/cosyvoice3.yaml ] || python -c "from huggingface_hub import snapshot_download as s; s('FunAudioLLM/Fun-CosyVoice3-0.5B-2512', local_dir='/work/models/CosyVoice3-hf')"
python /work/run_v3.py
