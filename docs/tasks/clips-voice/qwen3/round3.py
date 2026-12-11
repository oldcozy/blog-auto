"""3차(12-11 사용자: F2b·M2a를 더 다듬어 쓰기). 같은 설명의 다른 판 3개씩 + 조금 바꾼 변형 2개씩.
쇼츠 속도(1.3배, 음 높이 그대로)는 make_fast.sh가 서버와 같은 ffmpeg(atempo)로 만든다.
결과: samples/round3/<id>.wav, report.json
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
OUT.mkdir(parents=True, exist_ok=True)
r2 = json.loads((HERE / "samples" / "round2" / "report.json").read_text(encoding="utf-8"))
TEXT = r2["text"]
BASE = {v["id"]: v["instruct"] for v in r2["voices"]}
M2A, F2B = BASE["M2a"], BASE["F2b"]

VOICES = [
    ("M2a-1", "남", "M2a 같은 설명, 다른 판 1", M2A, 101),
    ("M2a-2", "남", "M2a 같은 설명, 다른 판 2", M2A, 102),
    ("M2a-3", "남", "M2a 같은 설명, 다른 판 3", M2A, 103),
    ("M2a-L", "남", "M2a + 조금 더 낮고 꽉 찬 목소리(밝음은 그대로)",
     M2A + " Slightly lower and fuller chest voice than a typical bright host, still young, bright and upbeat.", 104),
    ("M2a-N", "남", "M2a + 더 자연스러운 대화체(진행자 티 덜)",
     M2A + " Sounds like a real person chatting with friends rather than an announcer, natural and relaxed but still energetic.", 105),
    ("F2b-1", "여", "F2b 같은 설명, 다른 판 1", F2B, 201),
    ("F2b-2", "여", "F2b 같은 설명, 다른 판 2", F2B, 202),
    ("F2b-3", "여", "F2b 같은 설명, 다른 판 3", F2B, 203),
    ("F2b-S", "여", "F2b + 웃음기·생기 더",
     F2B + " A bit more smile and sparkle in the voice, playful little laughs, still mature and confident.", 204),
    ("F2b-C", "여", "F2b + 발음 더 또렷하게, 세련되지만 따뜻하게",
     F2B + " Very clear articulation, polished yet warm and friendly, every word easy to catch.", 205),
]


def main() -> None:
    # 고른 2차 원본도 같이 둔다(비교용)
    for src in ("M2a", "F2b"):
        shutil.copy(HERE / "samples" / "round2" / f"{src}.wav", OUT / f"{src}-pick.wav")
    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(
        "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", device_map="cuda:0", dtype=torch.float16, attn_implementation="sdpa",
    )
    model.model.speech_tokenizer.model.float()  # fp16 디코드는 넘쳐서 -1만 나온다
    print(f"loaded in {time.time() - t0:.1f}s", flush=True)
    report = {"text": TEXT, "voices": [
        {"id": "M2a-pick", "gender": "남", "label": "2차에서 고른 M2a(원본)", "file": "M2a-pick.wav", "instruct": M2A, "seed": 21},
        {"id": "F2b-pick", "gender": "여", "label": "2차에서 고른 F2b(원본)", "file": "F2b-pick.wav", "instruct": F2B, "seed": 32},
    ]}
    for vid, gender, label, instruct, seed in VOICES:
        torch.manual_seed(seed)
        t = time.time()
        wavs, sr = model.generate_voice_design(text=TEXT, language="Korean", instruct=instruct)
        path = OUT / f"{vid}.wav"
        sf.write(path, wavs[0], sr)
        print(f"{vid}: {len(wavs[0]) / sr:.1f}s audio in {time.time() - t:.1f}s", flush=True)
        report["voices"].append({"id": vid, "gender": gender, "label": label, "instruct": instruct, "seed": seed,
                                 "file": path.name})
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
