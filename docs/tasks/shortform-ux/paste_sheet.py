"""#211 그림을 나란히: AUDIT_DIR=<폴더> python paste_sheet.py [낼 폴더]. paste.mjs 뒤에."""

import os
import sys
from pathlib import Path

from PIL import Image

SHOTS = Path(os.environ["AUDIT_DIR"]) / "shots"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "shots"
SHEETS = {  # 낼 이름: (찍은 그림들, 한 장의 너비, 위에서부터 남길 높이)
    "paste-new": (("new-before-390", "new-topic-390", "new-ready-390"), 390, 1300),
    "paste-stop": (("new-long-390", "filling-390", "stopped-390"), 390, 1300),
    "paste-review": (("review-390", "plain-review-390"), 390, 1500),
    "paste-more": (("more-before-390", "more-after-390"), 390, 1500),
    "paste-pc-new": (("new-before-pc", "new-ready-pc"), 760, 900),
    "paste-pc-review": (("review-pc", "plain-review-pc"), 760, 1000),
}

for out, (names, width, keep) in SHEETS.items():
    parts = [Image.open(SHOTS / f"p-{name}.png").convert("RGB") for name in names]
    parts = [part.resize((width, part.height * width // part.width), Image.LANCZOS) for part in parts]
    parts = [part.crop((0, 0, width, min(part.height, keep))) for part in parts]
    sheet = Image.new("RGB", ((width + 16) * len(parts) - 16, max(part.height for part in parts)), (120, 120, 160))
    for i, part in enumerate(parts):
        sheet.paste(part, (i * (width + 16), 0))
    sheet.quantize(128).save(OUT / f"{out}.png", optimize=True)
