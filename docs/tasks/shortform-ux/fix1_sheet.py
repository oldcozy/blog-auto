"""고치기 전(왼쪽)·뒤(오른쪽)를 나란히: python fix1_sheet.py <전 폴더> <뒤 폴더> <낼 폴더>. 폴더 아래 어디에 있든 파일 이름으로 찾는다."""

import os
import sys
from pathlib import Path

from PIL import Image

BEFORE, AFTER, OUT = (Path(p) for p in sys.argv[1:4])
# 이름: (파일, 전의 자리, 뒤의 자리, 높이). 자리는 위에서 몇 px, 음수면 아래에서
SHEETS = {
    "fix1-01-approve": ("m18-edited-390", -560, -640, 500),
    "fix1-02-topic-cut": ("f01-topic-cut-390", 60, 60, 720),
    "fix1-05-draw-failed": ("k01-gen-failed-390", 880, 880, 760),
    "fix1-07-remake-way": ("d12-final-remake-open-390", 1260, 1260, 560),
    "fix1-08-remove-voice": ("m20-none-with-voice-390", -800, -860, 560),
    "fix1-09-card-form": ("f06-card-form-390", 900, 960, 460),
    "fix1-10-program-off": ("f02-approve-program-off-390", -480, -600, 460),
    "fix1-10-list": ("f03-list-program-off-390", 0, 0, 420),
    "fix1-17-share-tab": ("f07-share-tab-390", 0, 0, 420),
    "fix1-19-doll-draft": ("plain-doll-7-video-390", -1500, -1240, 900),
    "fix1-20-share": ("absurd-cute3d-10-share-390", 0, 0, 640),
    "fix1-21-voice-again": ("m19-voice-outdated-390", 180, 180, 900),
    "fix1-pc-visual": ("k01-gen-failed-pc", 200, 200, 1000),
    "fix1-pc-approve": ("plain-doll-1-script-pc", -520, -540, 400),
}


def crop(folder: Path, name: str, top: int, height: int) -> Image.Image:
    image = Image.open(next(Path(root) / f"{name}.png" for root, _, files in os.walk(folder, followlinks=True) if f"{name}.png" in files)).convert("RGB")
    top = max(0, image.height + top) if top < 0 else top
    return image.crop((0, top, image.width, min(image.height, top + height)))


OUT.mkdir(parents=True, exist_ok=True)
for name, (file, was, now, height) in SHEETS.items():
    try:
        pair = [crop(BEFORE, file, was, height), crop(AFTER, file, now, height)]
    except StopIteration:
        print("없음", file)
        continue
    sheet = Image.new("RGB", (sum(c.width for c in pair) + 16, max(c.height for c in pair)), (120, 120, 160))
    sheet.paste(pair[0], (0, 0))
    sheet.paste(pair[1], (pair[0].width + 16, 0))
    sheet.quantize(96).save(OUT / f"{name}.png", optimize=True)
