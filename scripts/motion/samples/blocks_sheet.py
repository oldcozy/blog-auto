"""블록 장면 견본마다 앞·가운데·끝을 붙인 한 장: cd scripts && python -m motion.samples.blocks_sheet [이름 …]  → samples/out/block_<이름>.jpg"""

import json
from pathlib import Path
import sys

import cv2
import numpy as np

from motion import engine
from motion.blocks import draw, paint

HERE = Path(__file__).parent
AT = {"1_carry": (.19, .42, .95), "2_wary": (.1, .6, .95), "3_together": (.3, .68, .93), "4_clink": (.2, .5, .95), "5_rest": (.12, .6, .9)}  # 이야기가 보이는 때

if __name__ == "__main__":
    ctx = engine.open_context()
    for name in sys.argv[1:] or AT:
        sample = json.loads((HERE / "blocks" / f"{name}.json").read_text(encoding="utf-8"))
        seconds = sample["seconds"]
        _, show, camera = draw.prepare(sample["scene"], seconds)
        painter = paint.Painter(ctx, 540, 960, "normal")
        tiles = [cv2.resize(painter.picture(show.kit(u * seconds).array(), camera.view(u * seconds), show.stage.light), (360, 640), interpolation=cv2.INTER_AREA)
                 for u in AT.get(name, (.05, .5, .95))]
        cv2.imencode(".jpg", np.hstack(tiles)[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 84])[1].tofile(str(HERE / "out" / f"block_{name}.jpg"))
        print(name, *show.warnings, *camera.warnings)
