import html
import json
from pathlib import Path

OUT = Path(__file__).parent / "samples" / "clone"
rep = json.loads((OUT / "report.json").read_text(encoding="utf-8"))
rows = []
for g, title in (("남", "남자"), ("여", "여자")):
    rows.append(f"<h2>{title}</h2>")
    for v in rep["voices"]:
        if v["gender"] != g:
            continue
        stem = v["file"][:-4]
        who = "고르신 것" if v["chosen_by"] == "사용자" else "메인이 추린 것"
        rows.append(f'<section><h3>{v["id"]} <small>{who}</small></h3><p>{html.escape(v["label"])}</p>'
                    f'<p class="k">쇼츠 속도(1.3배)</p><audio controls preload="metadata" src="{stem}.fast.wav"></audio>'
                    f'<p class="k">원래 속도 · {v["seconds"]}초</p><audio controls preload="metadata" src="{v["file"]}"></audio></section>')
script = "<br>".join(html.escape(s) for s in rep["script"])
page = f"""<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>써봄 목소리: 실제 클립 대본 읽기</title>
<style>body{{font-family:"Malgun Gothic",sans-serif;max-width:640px;margin:24px auto;padding:0 16px;line-height:1.5;color:#222}}
h1{{font-size:22px}}h2{{margin-top:28px;font-size:18px}}section{{border:1px solid #ddd;border-radius:10px;padding:12px 14px;margin:10px 0}}
h3{{margin:0 0 4px;font-size:16px}}small{{font-weight:normal;color:#888;font-size:12px}}p{{margin:0 0 6px;color:#555;font-size:14px}}
p.k{{margin:8px 0 2px;font-size:13px;color:#777}}audio{{width:100%}}blockquote{{color:#555;border-left:3px solid #ccc;margin:8px 0;padding-left:10px}}</style>
<h1>써봄 목소리 9개: 실제 클립 대본 읽기</h1>
<p>서버에서 쓸 방식(작은 모델이 목소리 견본을 따라 읽기)으로 만든 소리예요. 문장마다 따로 읽고, 문장 사이 쉼과 소리 크기를 맞췄어요.
한국어 문장 처리가 자연스러운지(끝맺음, 쉼, 강조, 빠르기) 들어 봐 주세요.</p>
<blockquote>{script}</blockquote>
<p><a href="../round3/듣기.html">3차 후보</a></p>
{"".join(rows)}</html>"""
(OUT / "듣기.html").write_text(page, encoding="utf-8")
print("page ok")
