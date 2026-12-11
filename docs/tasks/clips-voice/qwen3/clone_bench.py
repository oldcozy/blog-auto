"""고른 목소리 견본으로 0.6B 따라 말하기(Qwen3-TTS-12Hz-0.6B-Base)를 돌려 속도·메모리를 잰다.

python clone_bench.py <후보 id> <cpu|cuda> [float32|bfloat16|float16] [스레드 수]
서버 노트북(i7-8750H 6코어)과 비슷하게 보려고 CPU는 스레드를 6개로 묶어 잰다(이 PC i7-14700이 코어당 더 빨라 실제 노트북은 더 느릴 것).
결과: samples/clone/<id>_<device>_<dtype>.wav 와 한 줄 JSON 출력
"""
import json
import sys
import threading
import time
from pathlib import Path

import psutil
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

HERE = Path(__file__).parent
REF_TEXT = json.loads((HERE / "voices" / "voices.json").read_text(encoding="utf-8"))["ref_text"]

# 클립 하나 분량(약 25초) 해설 대본. 실제 가게가 아닌 지어낸 내용.
SCRIPT = [
    "이 국수 한 그릇 먹으려고 사람들이 아침부터 줄을 서요.",
    "시장 안쪽, 간판도 작은 가게인데요, 육수를 열두 시간 끓인대요.",
    "면은 매일 아침 직접 뽑아서 쫄깃함이 달라요.",
    "고명으로 올라간 수육이 입에서 그냥 녹아요.",
    "가격은 구천 원, 양도 넉넉해요.",
    "웨이팅이 싫다면 오후 세 시쯤 가 보세요.",
    "자세한 후기는 블로그에 적어 뒀어요.",
]


MODE = "batch"


class PeakRss:
    def __init__(self) -> None:
        self.proc = psutil.Process()
        self.peak = 0
        self.stop = threading.Event()
        self.t = threading.Thread(target=self.run, daemon=True)

    def run(self) -> None:
        while not self.stop.wait(0.05):
            self.peak = max(self.peak, self.proc.memory_info().rss)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.t.join()


def main() -> None:
    vid = sys.argv[1]
    device = sys.argv[2]
    dtype_name = sys.argv[3] if len(sys.argv) > 3 else ("float32" if device == "cpu" else "float16")
    threads = int(sys.argv[4]) if len(sys.argv) > 4 else 6
    global MODE
    MODE = sys.argv[5] if len(sys.argv) > 5 else "batch"
    if device == "cpu":
        torch.set_num_threads(threads)
    dtype = getattr(torch, dtype_name)
    ref_wav = HERE / "voices" / f"{vid}.wav"
    out_dir = HERE / "samples" / "bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    base_rss = psutil.Process().memory_info().rss
    with PeakRss() as mem:
        t = time.time()
        model = Qwen3TTSModel.from_pretrained(
            "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
            device_map="cuda:0" if device == "cuda" else "cpu",
            dtype=dtype,
            attn_implementation="sdpa",
        )
        load_s = time.time() - t
        after_load = psutil.Process().memory_info().rss
        t = time.time()
        prompt = model.create_voice_clone_prompt(ref_audio=str(ref_wav), ref_text=REF_TEXT)
        prompt_s = time.time() - t
        t = time.time()
        if MODE == "seq":  # 한 문장씩(메모리를 아끼는 방식)
            wavs = []
            for line in SCRIPT:
                w, sr = model.generate_voice_clone(text=line, language="Korean", voice_clone_prompt=prompt)
                wavs.append(w[0])
        else:
            wavs, sr = model.generate_voice_clone(
                text=SCRIPT, language=["Korean"] * len(SCRIPT), voice_clone_prompt=prompt,
            )
        gen_s = time.time() - t
    import numpy as np
    gap = np.zeros(int(sr * 0.25), dtype=wavs[0].dtype)
    joined = np.concatenate([x for w in wavs for x in (w, gap)])
    path = out_dir / f"{vid}_{device}_{dtype_name}_{MODE}.wav"
    sf.write(path, joined, sr)
    audio_s = len(joined) / sr
    result = {
        "voice": vid, "mode": MODE, "device": device, "dtype": dtype_name, "threads": threads if device == "cpu" else None,
        "load_s": round(load_s, 1), "prompt_s": round(prompt_s, 1), "gen_s": round(gen_s, 1),
        "audio_s": round(audio_s, 1), "x_realtime": round(gen_s / audio_s, 2),
        "rss_after_load_mb": round(after_load / 2**20), "rss_peak_mb": round(mem.peak / 2**20),
        "rss_start_mb": round(base_rss / 2**20), "file": path.name,
    }
    if device == "cuda":
        result["vram_peak_mb"] = round(torch.cuda.max_memory_allocated() / 2**20)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
