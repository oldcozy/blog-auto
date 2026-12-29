"""#205 고치기 전(왼쪽)·뒤(오른쪽)를 나란히: python look2_sheet.py <전 폴더> <뒤 폴더> <낼 폴더>. 자리는 위에서 몇 px, 음수면 아래에서."""

import sys
from pathlib import Path

from PIL import Image

BEFORE, AFTER, OUT = (Path(p) for p in sys.argv[1:4])
# 이름: (파일, 전의 자리, 뒤의 자리, 높이)
SHEETS = {
    "look2-12-scenes": ("l01-scenes-8-390", 860, 880, 900),
    "look2-14-voice": ("l01-scenes-8-390", 300, 306, 560),
    "look2-16-34-video": ("plain-cute3d-7-video-390", -600, -600, 600),
    "look2-18-35-list": ("s07-list-many-390", 0, 0, 1000),
    "look2-25-doll-failed": ("d07-scene-failed-390", 860, 880, 660),
    "look2-26-28-empty": ("k01-gen-failed-390", 860, 880, 500),
    "look2-26-render": ("k01-gen-failed-390", -700, -740, 660),
    "look2-31-doll-video": ("absurd-doll-7-video-390", 1400, 1400, 700),
    "look2-33-13-script": ("s12-cut-confirm-390", 1420, 1440, 700),
    "look2-33-green": ("plain-cute3d-1-script-390", 1290, 1310, 700),
    "look2-32-approve": ("plain-cute3d-1-script-390", -540, -550, 540),
    "look2-36-example": ("plain-photo-10-share-390", -520, -460, 520),
    "look2-pc-scenes": ("l01-scenes-8-pc", 860, 880, 800),
    "look2-pc-video": ("plain-cute3d-7-video-pc", -520, -520, 520),
}


def crop(folder: Path, name: str, top: int, height: int) -> Image.Image:
    image = Image.open(folder / f"{name}.png").convert("RGB")
    top = max(0, image.height + top) if top < 0 else top
    return image.crop((0, top, image.width, min(image.height, top + height)))


def save(name: str, pair: list[Image.Image], scale: float = 1) -> None:
    sheet = Image.new("RGB", (sum(c.width + 16 for c in pair) - 16, max(c.height for c in pair)), (120, 120, 160))
    x = 0
    for part in pair:
        sheet.paste(part, (x, 0))
        x += part.width + 16
    if scale != 1:
        sheet = sheet.resize((round(sheet.width * scale), round(sheet.height * scale)))
    sheet.quantize(96).save(OUT / f"{name}.png", optimize=True)


OUT.mkdir(parents=True, exist_ok=True)
for name, (file, was, now, height) in SHEETS.items():
    save(name, [crop(BEFORE, file, was, height), crop(AFTER, file, now, height)], .7 if file.endswith("-pc") else 1)
save("look2-12-more-open", [crop(AFTER, "l03-more-open-390", 1040, 700)])
for name in ("post", "cards", "clip", "trials", "review"):  # 공용 색이 바뀐 다른 화면
    save(f"look2-29-{name}", [crop(BEFORE, f"o-{name}-390", 60, 900), crop(AFTER, f"o-{name}-390", 60, 900)], .8)
