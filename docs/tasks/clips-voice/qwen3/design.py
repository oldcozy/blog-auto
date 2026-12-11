"""써봄 클립 목소리 후보 만들기(Qwen3-TTS VoiceDesign 1.7B, 회사 PC GTX 1660 SUPER).

모든 후보가 같은 문장을 읽어 비교하기 쉽게 한다. 결과: samples/design/<id>.wav, samples/design/report.json
"""
import json
import sys
import time
from pathlib import Path

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

OUT = Path(__file__).parent / "samples" / "design"
OUT.mkdir(parents=True, exist_ok=True)

# 클립 해설형 말투: 2초 안 훅, 해요체. 가게 이름·숫자는 지어낸 것(실제 가게 아님), 숫자는 한글로.
TEXT = (
    "여기 아직도 모르는 사람 있어요? 골목 끝에 숨어 있는 작은 빵집인데요, "
    "아침 열 시에 문 열자마자 소금빵이 다 팔려요. "
    "한 입 베어 물면 버터가 쭉 흘러나와요. 자세한 후기는 블로그에 적어 뒀어요."
)

# 애덤 같은 특정 상품 목소리를 흉내 내지 않고, 써봄만의 성격을 글로 설계한다.
VOICES = [
    ("M1_golmok", "남", "골목 탐험가: 낮고 따뜻한 바리톤, 비밀 알려 주듯 가깝게",
     "Korean male in his early 30s, warm low baritone with a slight husky texture. Speaks close to the mic like sharing an insider secret with a friend, relaxed pace, then leans in with extra emphasis on the key words. Confident, curious, trustworthy, natural conversational Korean."),
    ("M2_energy", "남", "에너지 해설: 밝은 테너, 리듬감 있게 빠르게",
     "Korean male in his late 20s, bright clear tenor, upbeat and punchy delivery with a lively rhythm, a hint of a smile in the voice, quick but crisp articulation, excited about food, like a popular short-form video host hooking viewers in the first second."),
    ("M3_cinema", "남", "영화 예고편: 깊은 저음, 느긋하고 극적인 쉼",
     "Korean male in his 40s, deep resonant bass voice with calm gravitas, cinematic storytelling like a documentary narrator, deliberate dramatic pauses before reveals, smooth and polished, slightly playful understatement."),
    ("M4_hyung", "남", "친한 형: 부드럽고 장난기, 말끝을 살짝 올림",
     "Korean male in his early 30s, soft friendly mid-range voice with playful teasing energy, like a fun older brother recommending his favorite spot, light laughter in the voice, endings of sentences lift slightly, casual and warm."),
    ("F1_alto", "여", "단골 언니: 중저음 알토, 차분하지만 확신 있게",
     "Korean female in her late 20s, low warm alto with a subtle husky edge, calm and self-assured, speaks like a stylish regular who knows every hidden spot, unhurried but engaging, clear diction, distinctive rather than high-pitched."),
    ("F2_bright", "여", "발랄 리포터: 밝고 통통 튀는, 감탄이 많은",
     "Korean female in her early 20s, bright bubbly voice with bouncy rhythm and genuine excitement, expressive exclamations, quick pace with crisp consonants, like a charming food reporter who makes everything sound delicious."),
    ("F3_whisper", "여", "비밀 속삭임: 숨이 살짝 섞인 친밀한 목소리, 느긋하게",
     "Korean female in her early 30s, soft breathy intimate voice, slightly lower volume like telling a close friend a secret, slow gentle pace with tiny pauses, cozy ASMR-like warmth but still clearly articulated."),
    ("F4_curator", "여", "똑부러진 큐레이터: 또렷하고 세련된, 약간 빠르게",
     "Korean female in her early 30s, crisp polished mid-pitch voice, confident and witty, slightly fast tempo with precise articulation, sounds like a trendy lifestyle curator giving a sharp recommendation, a little dry humor."),
]


def main() -> None:
    only = set(sys.argv[1:])
    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(
        "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        device_map="cuda:0",
        dtype=torch.float16,  # GTX 1660 SUPER(튜링)는 bf16이 없다
        attn_implementation="sdpa",
    )
    # 소리로 바꾸는 단계(speech tokenizer)는 fp16에서 넘쳐 전부 -1이 된다(12-11 확인) → 그 단계만 float32
    model.model.speech_tokenizer.model.float()
    load_s = time.time() - t0
    print(f"loaded in {load_s:.1f}s, vram {torch.cuda.memory_allocated() / 2**20:.0f}MB", flush=True)
    report = {"load_seconds": round(load_s, 1), "text": TEXT, "voices": []}
    for vid, gender, label, instruct in VOICES:
        if only and vid not in only:
            continue
        torch.cuda.reset_peak_memory_stats()
        t = time.time()
        wavs, sr = model.generate_voice_design(text=TEXT, language="Korean", instruct=instruct)
        gen_s = time.time() - t
        path = OUT / f"{vid}.wav"
        sf.write(path, wavs[0], sr)
        dur = len(wavs[0]) / sr
        peak = torch.cuda.max_memory_allocated() / 2**20
        print(f"{vid}: {dur:.1f}s audio in {gen_s:.1f}s, vram peak {peak:.0f}MB", flush=True)
        report["voices"].append({"id": vid, "gender": gender, "label": label, "instruct": instruct,
                                 "file": path.name, "seconds": round(dur, 1),
                                 "gen_seconds": round(gen_s, 1), "vram_peak_mb": round(peak)})
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
