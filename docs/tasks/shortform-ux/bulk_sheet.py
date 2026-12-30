"""#216 그림을 나란히: AUDIT_DIR=<폴더> python bulk_sheet.py [낼 폴더]. bulk.mjs 뒤에."""

import os
import sys
from pathlib import Path

from PIL import Image

SHOTS = Path(os.environ["AUDIT_DIR"]) / "shots"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "shots"
SHEETS = {  # 낼 이름: (찍은 그림들, 한 장의 너비, 위에서부터 남길 높이)
    "bulk-approve": (("approve-before-390", "approve-390", "empty-390"), 390, 1000),
    "bulk-order": (("order-390", "too-many-390", "sending-390", "failed-390"), 390, 1450),
    "bulk-after": (("half-390", "swap-390", "ready-390"), 390, 1450),
    "bulk-doll": (("doll-approve-before-390", "doll-approve-390", "doll-order-390", "doll-ready-390"), 390, 1000),
    "bulk-topic": (("topic-new-before-390", "topic-new-after-390", "topic-step-before-390", "topic-step-after-390"), 390, 1150),
    "bulk-pc": (("approve-before-pc", "approve-pc", "order-pc"), 620, 900),
    "bulk-pc-topic": (("topic-step-before-pc", "topic-step-after-pc"), 560, 900),
}

for out, (names, width, keep) in SHEETS.items():
    parts = [Image.open(SHOTS / f"b-{name}.png").convert("RGB") for name in names]
    parts = [part.resize((width, part.height * width // part.width), Image.LANCZOS) for part in parts]
    parts = [part.crop((0, 0, width, min(part.height, keep))) for part in parts]
    sheet = Image.new("RGB", ((width + 16) * len(parts) - 16, max(part.height for part in parts)), (120, 120, 160))
    for i, part in enumerate(parts):
        sheet.paste(part, (i * (width + 16), 0))
    sheet.quantize(128).save(OUT / f"{out}.png", optimize=True)
