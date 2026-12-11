"""3차 후보 중 사용자가 고른 5개와 느낌이 가까운 것 추리기(12-11 사용자 요청).

기준(사람 귀 대신 숫자): ① 화자 특징(0.6B Base의 speaker embedding) 코사인 유사도가 같은 성별 고른 것과 가까운지
② 억양 변화(F0 표준편차, 반음)와 말 빠르기(초당 음절)가 고른 것들의 범위(여유 포함) 안인지.
"""
import json
import re
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

HERE = Path(__file__).parent
R3 = HERE / "samples" / "round3"
rep = json.loads((R3 / "report.json").read_text(encoding="utf-8"))
TEXT = rep["text"]
SYL = len(re.findall("[가-힣]", TEXT))
PICKS = {"F2c-pick", "M2a-pick", "M2a-3", "M2a-L", "M2a-N"}


def prosody(path: Path) -> tuple[float, float, float]:
    w, sr = sf.read(path)
    fl, hop = int(sr * 0.04), int(sr * 0.01)
    thr = np.abs(w).max() * 0.03
    f0s = []
    for i in range(0, len(w) - fl, hop):
        x = w[i:i + fl]
        if np.sqrt(np.mean(x ** 2)) < thr:
            continue
        x = x - x.mean()
        ac = np.correlate(x, x, "full")[fl - 1:]
        lo, hi = int(sr / 400), int(sr / 70)
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > 0.5 * ac[0]:
            f0s.append(sr / k)
    f0 = np.array(f0s)
    med = float(np.median(f0))
    semis = 12 * np.log2(f0 / med)
    spread = float(np.std(semis[np.abs(semis) < 12]))  # 옥타브 오검출은 뺀다
    fr = int(sr * 0.02)
    e = np.array([np.sqrt(np.mean(w[i * fr:(i + 1) * fr] ** 2)) for i in range(len(w) // fr)])
    idx = np.where(e > e.max() * 0.05)[0]
    rate = SYL / ((idx[-1] - idx[0] + 1) * 0.02)
    return med, spread, rate


def main() -> None:
    model = Qwen3TTSModel.from_pretrained(
        "Qwen/Qwen3-TTS-12Hz-0.6B-Base", device_map="cuda:0", dtype=torch.float16, attn_implementation="sdpa",
    )
    model.model.speech_tokenizer.model.float()
    rows = {}
    for v in rep["voices"]:
        path = R3 / v["file"]
        item = model.create_voice_clone_prompt(ref_audio=str(path), ref_text=TEXT, x_vector_only_mode=True)[0]
        emb = item.ref_spk_embedding.float().cpu().numpy().ravel()
        med, spread, rate = prosody(path)
        rows[v["id"]] = {"gender": v["gender"], "emb": emb / np.linalg.norm(emb), "f0": med, "spread": spread, "rate": rate}
    picks = {k: r for k, r in rows.items() if k in PICKS}
    out = []
    for gender in ("남", "여"):
        gp = {k: r for k, r in picks.items() if r["gender"] == gender}
        pair = [float(a["emb"] @ b["emb"]) for i, a in enumerate(gp.values()) for j, b in enumerate(gp.values()) if i < j]
        sim_floor = min(pair) if pair else None
        sp = [r["spread"] for r in gp.values()]
        rt = [r["rate"] for r in gp.values()]
        print(f"\n[{gender}] 고른 것 {sorted(gp)}: 서로 유사도 최소 {sim_floor}, 억양 {min(sp):.2f}~{max(sp):.2f}반음, 빠르기 {min(rt):.2f}~{max(rt):.2f}")
        for k, r in sorted(rows.items()):
            if r["gender"] != gender:
                continue
            sims = {pk: float(r["emb"] @ p["emb"]) for pk, p in gp.items() if pk != k}
            best = max(sims, key=sims.get) if sims else "-"
            line = {"id": k, "pick": k in PICKS, "f0": round(r["f0"]), "spread": round(r["spread"], 2),
                    "rate": round(r["rate"], 2), "closest": best, "sim": round(sims.get(best, 0), 3)}
            out.append(line)
            print(f"  {'★' if k in PICKS else ' '} {k:9s} 높이 {r['f0']:4.0f}Hz 억양 {r['spread']:.2f} 빠르기 {r['rate']:.2f} 가장 가까운 고른 것 {best} {sims.get(best, 0):.3f}")
    (HERE / "samples" / "round3" / "similarity.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
