"""찍은 화면에서 볼 자리만 잘라 옆으로 이어 붙인다: python sheet.py <찍은 폴더들의 부모> <낼 폴더>. 표(README.md)의 그림을 만든다."""

import sys
from pathlib import Path

from PIL import Image

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
R1, R2, R3 = "run1/shots/", "run2/shots/", "run3/shots/"
# 이름: [(파일, 위에서 몇 px(음수면 아래에서), 높이)]
SHEETS = {
    "01-new-paste": [(R1 + "p02-new-390.png", 0, 760), (R3 + "t01-paste-script-390.png", 0, 760), (R1 + "s03-new-candidates-ready-390.png", 560, 760), (R1 + "s04-topic-wait-390.png", 0, 1100)],
    "02-script-top-bottom": [(R1 + "p05-script-review-390.png", 0, 1300), (R1 + "p05-script-review-390.png", -760, 760), (R2 + "m18-edited-390.png", -760, 760), (R1 + "s10-blocked-390.png", -1000, 1000)],
    "03-script-rows": [(R1 + "p05-script-review-390.png", 1100, 1100), (R1 + "s12-cut-confirm-390.png", 1650, 900), (R3 + "absurd-doll-1-script-390.png", 0, 1100)],
    "04-visual-scene-buttons": [(R1 + "p08-voice-wait-390.png", 0, 1500), (R1 + "k01-gen-failed-390.png", 480, 1000), (R2 + "m02-images-failed-390.png", 1100, 1000)],
    "05-card-form-overflow": [(R2 + "m13-card-open-390.png", 1300, 700), (R1 + "s01-new-candidates-open-390.png", 640, 540)],
    "06-voice-states": [(R2 + "m03-waiting-390.png", 200, 900), (R2 + "m07-retrying-390.png", 200, 900), (R2 + "m08-needs-human-390.png", 200, 900), (R2 + "m09-accepted-390.png", 200, 900), (R2 + "m19-voice-outdated-390.png", 200, 900)],
    "07-voice-none-blocked": [(R2 + "m20-none-with-voice-390.png", 200, 700), (R2 + "m20-none-with-voice-390.png", -700, 700), (R2 + "v01-outdated-pressed-390.png", -700, 700)],
    "08-doll-visual": [(R2 + "plain-doll-5-visual-390.png", 0, 1300), (R3 + "d07-scene-failed-390.png", 0, 1300), (R3 + "d06-look-stale-390.png", -760, 760)],
    "09-doll-waiting": [(R3 + "d02-assets-program-off-390.png", 0, 900), (R3 + "d09-other-working-390.png", 0, 900), (R3 + "d08-list-doll-390.png", 0, 900), (R1 + "s06-queue-ahead-390.png", 0, 800), (R1 + "s08-worker-off-390.png", 0, 800)],
    "10-video-order": [(R3 + "t02-final-check-390.png", 0, 1500), (R3 + "t02-final-check-390.png", 1500, 1500), (R3 + "t02-final-check-390.png", -1100, 1100)],
    "11-video-many-primary": [(R2 + "v08-motion-picked-390.png", 940, 760), (R2 + "v08-motion-picked-390.png", 2350, 760), (R2 + "v08-motion-picked-390.png", -760, 760), (R2 + "v05-voice-over-making-390.png", 2550, 760)],
    "12-high-failed": [(R3 + "d21-high-failed-390.png", 0, 1100), (R3 + "d21-high-failed-390.png", 1950, 1100), (R3 + "absurd-doll-8-high-making-390.png", -900, 900)],
    "13-step-back": [(R3 + "d13-back-visual-before-390.png", 0, 1000), (R3 + "d14-back-visual-after-390.png", 0, 1000), (R3 + "d14-back-visual-after-390.png", -700, 700), (R3 + "d17-undo-confirm-390.png", 0, 1000), (R2 + "x01-visual-from-video-390.png", 700, 900)],
    "14-share": [(R1 + "p13-share-390.png", 0, 1100), (R2 + "plain-doll-10-share-390.png", 0, 1100)],
    "15-list": [(R1 + "p01-list-390.png", 0, 600), (R1 + "s07-list-many-390.png", 0, 1200), (R2 + "x02-list-menu-390.png", 0, 700)],
    "16-pc": [(R1 + "p05-script-review-pc.png", 0, 1500), (R1 + "p08-voice-wait-pc.png", 0, 1500)],
    "17-finished-rewrite": [(R1 + "s25-finished-rewrite-confirm-390.png", 100, 1300), (R1 + "s26-finished-rewriting-390.png", 0, 700), (R1 + "s27-finished-rewritten-390.png", 0, 700), (R1 + "s20-research-failed-390.png", 0, 1000)],
}
for combo, run in (("plain-photo", None), ("plain-cute3d", R1), ("plain-doll", R2), ("absurd-photo", R1), ("absurd-cute3d", R3), ("absurd-doll", R3)):
    names = [R1 + n for n in ("p05-script-review", "p08-voice-wait", "p12-final-review", "p13-share")] if run is None else [f"{run}{combo}-{n}" for n in ("1-script", "5-visual", "7-video", "10-share")]
    SHEETS[f"combo-{combo}"] = [(n + "-390.png", 0, 1500) for n in names]

OUT.mkdir(parents=True, exist_ok=True)
for name, parts in SHEETS.items():
    crops = []
    for file, top, height in parts:
        image = Image.open(SRC / file).convert("RGB")
        top = max(0, image.height + top) if top < 0 else top
        crops.append(image.crop((0, top, image.width, min(image.height, top + height))))
    sheet = Image.new("RGB", (sum(c.width + 16 for c in crops) - 16, max(c.height for c in crops)), (120, 120, 160))
    x = 0
    for crop in crops:
        sheet.paste(crop, (x, 0))
        x += crop.width + 16
    sheet.quantize(96).save(OUT / f"{name}.png", optimize=True)
