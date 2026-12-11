"""2차 후보(12-11 사용자 평): 남자는 M4(가장 자연스러움)·M2(다듬기), 여자는 F2(제일 괜찮음) 중심.
M3·F1·F3처럼 '힘없이 공포 영상 같은' 느낌은 피하고, 쇼츠처럼 빠르게. 씨앗(seed)을 고정해 다시 만들 수 있게 한다.
결과: samples/round2/<id>.wav, report.json, 듣기.html
"""
import html
import json
import time
from pathlib import Path

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

HERE = Path(__file__).parent
OUT = HERE / "samples" / "round2"
OUT.mkdir(parents=True, exist_ok=True)
TEXT = json.loads((HERE / "samples" / "design" / "report.json").read_text(encoding="utf-8"))["text"]

AVOID = " Not slow, not dark, not breathy, not whispery, not eerie; full energetic voice with a smile."
FAST = " Speaks fast like a viral Korean short-form video, about seven syllables per second, no long pauses."

M4 = ("Korean male in his early 30s, soft friendly mid-range voice with playful teasing energy, like a fun older brother "
      "recommending his favorite spot, light laughter in the voice, endings of sentences lift slightly, casual and warm.")
F2 = ("Korean female in her early 20s, bright bubbly voice with bouncy rhythm and genuine excitement, expressive exclamations, "
      "quick pace with crisp consonants, like a charming food reporter who makes everything sound delicious.")

VOICES = [
    # id, 성별, 설명(한국어), instruct, seed
    ("M4a", "남", "M4 그대로(다른 씨앗) + 빠르게", M4 + FAST + AVOID, 11),
    ("M4b", "남", "M4 + 자신감·힘 더, 첫마디로 확 끌기", M4 + " More confident and punchy, grabs attention with the first question, lively and bright." + FAST + AVOID, 12),
    ("M4c", "남", "M4 + 조금 더 낮고 따뜻하게, 웃으며", "Korean male in his early 30s, warm natural mid-low voice, smiling while talking, friendly older-brother vibe, relaxed but lively, sounds like a real person not an announcer." + FAST + AVOID, 13),
    ("M2a", "남", "M2 다듬기: 확실한 남자 음역 + 밝고 리듬감", "Korean male in his late 20s, clearly masculine mid-low pitch (not high, not feminine), bright upbeat delivery with punchy rhythm, a smile in the voice, crisp articulation, energetic short-form video host." + FAST + AVOID, 21),
    ("M2b", "남", "M2 + M4 섞기: 자연스러운데 힘 있는 진행자", "Korean male in his late 20s, natural conversational masculine voice, energetic and fun like a popular food YouTuber talking to friends, playful emphasis on key words, sentence endings lift slightly." + FAST + AVOID, 22),
    ("F2a", "여", "F2 그대로(다른 씨앗) + 빠르게", F2 + FAST + AVOID, 31),
    ("F2b", "여", "F2 + 조금 더 어른스럽게(20대 중반), 밝음은 그대로", "Korean female in her mid 20s, bright lively voice but slightly more mature and less childish, confident and friendly, genuine excitement about food, crisp consonants." + FAST + AVOID, 32),
    ("F2c", "여", "F2 + 더 통통 튀고 장난스럽게, 첫마디 훅", F2 + " Extra playful and teasing, hooks the viewer with the first question, bursts of excitement." + FAST + AVOID, 33),
    ("F2d", "여", "F2 + 자연스러운 대화체(아나운서 말고 진짜 사람)", "Korean female in her early 20s, bright cheerful voice, natural everyday conversational tone like telling a friend about a great find, sounds like a real person not an announcer, warm and lively." + FAST + AVOID, 34),
]


def main() -> None:
    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(
        "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", device_map="cuda:0", dtype=torch.float16, attn_implementation="sdpa",
    )
    model.model.speech_tokenizer.model.float()  # fp16 디코드는 넘쳐서 -1만 나온다
    print(f"loaded in {time.time() - t0:.1f}s", flush=True)
    report = {"text": TEXT, "voices": []}
    for vid, gender, label, instruct, seed in VOICES:
        torch.manual_seed(seed)
        t = time.time()
        wavs, sr = model.generate_voice_design(text=TEXT, language="Korean", instruct=instruct)
        path = OUT / f"{vid}.wav"
        sf.write(path, wavs[0], sr)
        dur = len(wavs[0]) / sr
        print(f"{vid}: {dur:.1f}s audio in {time.time() - t:.1f}s", flush=True)
        report["voices"].append({"id": vid, "gender": gender, "label": label, "instruct": instruct, "seed": seed,
                                 "file": path.name, "seconds": round(dur, 1)})
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = []
    for g, title in (("남", "남자"), ("여", "여자")):
        rows.append(f"<h2>{title}</h2>")
        for v in report["voices"]:
            if v["gender"] == g:
                rows.append(f'<section><h3>{v["id"]}</h3><p>{html.escape(v["label"])} · {v["seconds"]}초</p>'
                            f'<audio controls preload="metadata" src="{v["file"]}"></audio></section>')
    page = f"""<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>써봄 목소리 2차 후보</title>
<style>body{{font-family:"Malgun Gothic",sans-serif;max-width:640px;margin:24px auto;padding:0 16px;line-height:1.5;color:#222}}
h1{{font-size:22px}}h2{{margin-top:28px;font-size:18px}}section{{border:1px solid #ddd;border-radius:10px;padding:12px 14px;margin:10px 0}}
h3{{margin:0 0 4px;font-size:16px}}p{{margin:0 0 8px;color:#555;font-size:14px}}audio{{width:100%}}blockquote{{color:#555;border-left:3px solid #ccc;margin:8px 0;padding-left:10px}}</style>
<h1>써봄 클립 목소리 2차 후보</h1>
<p>1차 평: 남자는 M4가 가장 자연스럽고 M2는 다듬기, 여자는 F2가 제일 괜찮음. 힘없는 느낌은 빼고 더 빠르게.</p>
<blockquote>{html.escape(TEXT)}</blockquote>
<p><a href="../design/듣기.html">1차 후보 다시 듣기</a></p>
{"".join(rows)}</html>"""
    (OUT / "듣기.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
