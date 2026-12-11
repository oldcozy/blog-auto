import html, json, soundfile as sf
from pathlib import Path
OUT = Path(__file__).parent / "samples" / "round3"
rep = json.loads((OUT / "report.json").read_text(encoding="utf-8"))
rows = []
FAMILIES = (("M2a", "남자 ① M2a 다듬기"), ("M4c", "남자 ② M4c 다듬기"), ("F2b", "여자 ① F2b 다듬기"), ("F2c", "여자 ② F2c 다듬기"))
for fam, title in FAMILIES:
    group = [v for v in rep["voices"] if v["id"].split("-")[0] == fam]
    if not group:
        continue
    group.sort(key=lambda v: (not v["id"].endswith("-pick"), v["id"]))
    rows.append(f"<h2>{title}</h2>")
    for v in group:
        stem = v["file"][:-4]
        sec = sf.info(OUT / v["file"]).duration
        fast = f'<p class="k">쇼츠 속도(1.3배)</p><audio controls preload="metadata" src="{stem}.fast.wav"></audio>' if (OUT / f"{stem}.fast.wav").exists() else ""
        rows.append(f'<section><h3>{v["id"]}</h3><p>{html.escape(v["label"])} · {sec:.1f}초</p>'
                    f'<p class="k">원래 속도</p><audio controls preload="metadata" src="{v["file"]}"></audio>{fast}</section>')
page = f"""<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>써봄 목소리 3차</title>
<style>body{{font-family:"Malgun Gothic",sans-serif;max-width:640px;margin:24px auto;padding:0 16px;line-height:1.5;color:#222}}
h1{{font-size:22px}}h2{{margin-top:28px;font-size:18px}}section{{border:1px solid #ddd;border-radius:10px;padding:12px 14px;margin:10px 0}}
h3{{margin:0 0 4px;font-size:16px}}p{{margin:0 0 6px;color:#555;font-size:14px}}p.k{{margin:8px 0 2px;font-size:13px;color:#777}}audio{{width:100%}}
blockquote{{color:#555;border-left:3px solid #ccc;margin:8px 0;padding-left:10px}}</style>
<h1>써봄 클립 목소리 3차: 최종 4개 고르기</h1>
<p>목소리마다 하나씩, 모두 4개를 골라 주세요. 각 묶음 맨 위 "pick"이 2차에서 고른 원본이에요. 같은 설명의 다른 판 3개와 조금 바꾼 변형 2개를 비교해 주세요. 쇼츠 속도는 음 높이를 그대로 두고 1.3배 빠르게 한 것이에요.</p>
<blockquote>{html.escape(rep["text"])}</blockquote>
<p><a href="../round2/듣기.html">2차</a> · <a href="../design/듣기.html">1차</a></p>
{"".join(rows)}</html>"""
(OUT / "듣기.html").write_text(page, encoding="utf-8")
print("page ok")
