"""최종 9개 목소리로 실제 클립 대본 읽기(0.6B Base 따라 말하기, 서버에서 쓸 방식).

한국어 처리를 자연스럽게(12-11 사용자: 시중 인기 목소리처럼 문장 처리가 자연스럽게):
- 문장마다 따로 만든다(긴 문단을 한 번에 만들면 중간에 흐트러지거나 뭉개질 수 있음).
- 문장 앞뒤 무음을 자르고 문장 사이 쉼을 일정하게(쉼표로 끝난 곳은 짧게, 마침표·물음표는 조금 길게).
- 소리 크기를 고르게 맞춘다. 쇼츠 속도(1.3배, 음 높이 그대로)는 make_fast.sh(서버와 같은 ffmpeg).
결과: samples/clone/<id>.wav, report.json
"""
import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

HERE = Path(__file__).parent
VOICES = json.loads((HERE / "voices" / "voices.json").read_text(encoding="utf-8"))
OUT = HERE / "samples" / "clone"
OUT.mkdir(parents=True, exist_ok=True)

# 클립 하나 분량(지어낸 가게). 숫자는 한글로 적어 읽기 실수를 줄인다(실제 기능에서는 서버가 바꿔 준다).
SCRIPT = [
    "이 국수 한 그릇 먹으려고, 아침부터 줄을 서요.",
    "시장 안쪽 간판도 작은 가게인데요, 육수를 열두 시간 끓인대요.",
    "면은 매일 아침 직접 뽑아서, 쫄깃함이 달라요.",
    "고명으로 올라간 수육이, 입에서 그냥 녹아요.",
    "가격은 구천 원인데, 양도 넉넉해요.",
    "웨이팅이 싫다면? 오후 세 시쯤 가 보세요.",
    "자세한 후기는 블로그에 적어 뒀어요.",
]


def trim(w: np.ndarray, sr: int) -> np.ndarray:
    fr = int(sr * 0.01)
    e = np.array([np.sqrt(np.mean(w[i * fr:(i + 1) * fr] ** 2)) for i in range(len(w) // fr)])
    idx = np.where(e > max(e.max() * 0.02, 1e-4))[0]
    if not len(idx):
        return w
    a = max(0, (idx[0] - 3) * fr)
    b = min(len(w), (idx[-1] + 6) * fr)
    return w[a:b]


def join(parts: list[np.ndarray], sr: int) -> np.ndarray:
    out = []
    for text, w in zip(SCRIPT, parts):
        out.append(trim(w, sr))
        gap = 0.28 if text.rstrip().endswith(("?", "요.", "다.", "요")) else 0.18
        out.append(np.zeros(int(sr * gap), dtype=np.float32))
    y = np.concatenate(out[:-1]).astype(np.float32)
    rms = np.sqrt(np.mean(y[np.abs(y) > 1e-3] ** 2))
    y = y * (0.1 / max(rms, 1e-6))  # 말소리 평균 크기를 맞춘다
    peak = np.abs(y).max()
    return y * (0.95 / peak) if peak > 0.95 else y


def main() -> None:
    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(
        # 0.6B는 fp16에서 확률 계산이 넘쳐 CUDA assert로 멈춘다(12-11) → float32(서버 CPU도 float32)
        "Qwen/Qwen3-TTS-12Hz-0.6B-Base", device_map="cuda:0", dtype=torch.float32, attn_implementation="sdpa",
    )
    print(f"loaded in {time.time() - t0:.1f}s", flush=True)
    report = {"script": SCRIPT, "voices": []}
    for v in VOICES["voices"]:
        vid = v["id"]
        prompt = model.create_voice_clone_prompt(ref_audio=str(HERE / "voices" / v["file"]), ref_text=VOICES["ref_text"])
        torch.manual_seed(7)
        t = time.time()
        wavs, sr = model.generate_voice_clone(text=SCRIPT, language=["Korean"] * len(SCRIPT), voice_clone_prompt=prompt)
        y = join([np.asarray(w, dtype=np.float32) for w in wavs], sr)
        sf.write(OUT / f"{vid}.wav", y, sr)
        print(f"{vid}: {len(y) / sr:.1f}s audio in {time.time() - t:.1f}s", flush=True)
        report["voices"].append({**{k: v[k] for k in ("id", "gender", "label", "chosen_by")}, "file": f"{vid}.wav",
                                 "seconds": round(len(y) / sr, 1)})
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
