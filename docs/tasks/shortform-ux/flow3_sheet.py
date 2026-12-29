"""#208 전(왼쪽)·뒤(오른쪽)를 나란히: AUDIT_DIR=<폴더> python flow3_sheet.py [낼 폴더]. flow3_shots.mjs 뒤에."""

import os
import sys
from pathlib import Path

from PIL import Image

SHOTS = Path(os.environ["AUDIT_DIR"]) / "shots"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "shots"
SPOTS = ("top", "mid", "end")  # 맨 위·가운데·맨 아래
SHEETS = {f"flow3-{name}": (f"f3-{name}-390", SPOTS, 700) for name in ("doll-script", "doll-visual", "doll-video", "doll-high")}
SHEETS |= {f"flow3-{name}": (f"f3-{name}-390", ("top",), 700) for name in ("photo-script", "photo-visual", "photo-video", "plain-script", "plain-visual", "plain-video")}
SHEETS |= {f"flow3-dark-{name}": (f"f3-{name}-dark", ("top",), 700) for name in ("doll-script", "doll-visual", "doll-video", "plain-script")}
SHEETS |= {f"flow3-pc-{name}": (f"f3-{name}-pc", ("top",), 560) for name in ("doll-script", "doll-visual", "doll-video", "plain-script")}


def row(parts: list[Image.Image], gap: int) -> Image.Image:
    sheet = Image.new("RGB", (sum(p.width + gap for p in parts) - gap, parts[0].height), (120, 120, 160))
    x = 0
    for part in parts:
        sheet.paste(part, (x, 0))
        x += part.width + gap
    return sheet


for out, (name, spots, height) in SHEETS.items():
    sides = []
    for side in ("before", "after"):
        shots = [Image.open(SHOTS / f"{name}-{side}-{spot}.png").convert("RGB") for spot in spots]
        sides.append(row([s.resize((s.width * height // s.height, height), Image.LANCZOS) for s in shots], 6))
    row(sides, 24).quantize(128).save(OUT / f"{out}.png", optimize=True)
