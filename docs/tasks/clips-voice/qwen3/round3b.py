"""3차 추가(12-11 사용자: 최종 4개 = M2a·M4c·F2b·F2c). M4c·F2c도 다른 판 3개 + 변형 2개.
round3.py가 끝난 뒤 돌려 samples/round3/report.json에 덧붙인다.
"""
import json
import shutil
import time
from pathlib import Path

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

HERE = Path(__file__).parent
OUT = HERE / "samples" / "round3"
r2 = json.loads((HERE / "samples" / "round2" / "report.json").read_text(encoding="utf-8"))
TEXT = r2["text"]
BASE = {v["id"]: v for v in r2["voices"]}
M4C, F2C = BASE["M4c"]["instruct"], BASE["F2c"]["instruct"]

VOICES = [
    ("M4c-1", "남", "M4c 같은 설명, 다른 판 1", M4C, 301),
    ("M4c-2", "남", "M4c 같은 설명, 다른 판 2", M4C, 302),
    ("M4c-3", "남", "M4c 같은 설명, 다른 판 3", M4C, 303),
    ("M4c-E", "남", "M4c + 조금 더 힘·생기(따뜻함은 그대로)",
     M4C + " A little more energy and sparkle, livelier emphasis on key words, still warm and natural.", 304),
    ("M4c-C", "남", "M4c + 발음 더 또렷하게",
     M4C + " Very clear articulation, every word easy to catch, still casual and friendly.", 305),
    ("F2c-1", "여", "F2c 같은 설명, 다른 판 1", F2C, 401),
    ("F2c-2", "여", "F2c 같은 설명, 다른 판 2", F2C, 402),
    ("F2c-3", "여", "F2c 같은 설명, 다른 판 3", F2C, 403),
    ("F2c-M", "여", "F2c + 조금 덜 아이 같게(20대 중반), 장난기는 그대로",
     F2C + " Slightly more mature, mid 20s rather than teen-like, keeps the playful teasing energy.", 404),
    ("F2c-C", "여", "F2c + 발음 더 또렷하게",
     F2C + " Very clear articulation, every word easy to catch even when excited.", 405),
]


def main() -> None:
    rep_path = OUT / "report.json"
    report = json.loads(rep_path.read_text(encoding="utf-8"))
    for src in ("M4c", "F2c"):
        shutil.copy(HERE / "samples" / "round2" / f"{src}.wav", OUT / f"{src}-pick.wav")
        report["voices"].append({"id": f"{src}-pick", "gender": BASE[src]["gender"], "label": f"2차에서 고른 {src}(원본)",
                                 "file": f"{src}-pick.wav", "instruct": BASE[src]["instruct"], "seed": BASE[src]["seed"]})
    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(
        "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", device_map="cuda:0", dtype=torch.float16, attn_implementation="sdpa",
    )
    model.model.speech_tokenizer.model.float()  # fp16 디코드는 넘쳐서 -1만 나온다
    print(f"loaded in {time.time() - t0:.1f}s", flush=True)
    for vid, gender, label, instruct, seed in VOICES:
        torch.manual_seed(seed)
        t = time.time()
        wavs, sr = model.generate_voice_design(text=TEXT, language="Korean", instruct=instruct)
        path = OUT / f"{vid}.wav"
        sf.write(path, wavs[0], sr)
        print(f"{vid}: {len(wavs[0]) / sr:.1f}s audio in {time.time() - t:.1f}s", flush=True)
        report["voices"].append({"id": vid, "gender": gender, "label": label, "instruct": instruct, "seed": seed,
                                 "file": path.name})
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
