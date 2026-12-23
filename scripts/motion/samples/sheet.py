"""견본을 한 장으로: python -m motion.samples.sheet <그림 폴더> <결과.jpg> [효과 이름...]   (scripts 폴더에서)

효과마다 원본 · 20% · 그 다음 5프레임 뒤 · 60% · 95%. 드라이버가 바뀌거나 식을 고친 뒤 눈으로 훑어볼 때 쓴다.
"""

import json
from pathlib import Path
import sys

import cv2
import numpy as np

from motion import engine, geom, recipe, shader

HERE = Path(__file__).parent
W, H = 270, 480


def row(ctx, folder, name, sample):
    image = engine.read_image(folder / sample["picture"])
    deep = folder / (Path(sample["picture"]).stem + ".depth.npy")
    canvas = geom.Canvas(image, W, H)
    plan = shader.Plan(canvas, recipe.normalize(sample["recipe"]), sample["seconds"],
                       engine._depth_map(np.load(deep), canvas, image) if deep.exists() else None)
    scene = engine.Scene(ctx, plan, W, H)
    step = 1 / (sample["seconds"] * 30)
    tiles = [cv2.resize(canvas.image, (W, H), interpolation=cv2.INTER_AREA)]
    for t in (.2, .2 + 5 * step, .6, .95):
        tiles.append(cv2.cvtColor(scene.frame([t, t + step / 4], 1), cv2.COLOR_RGB2BGR))
    out = np.hstack(tiles)
    cv2.putText(out, name, (8, 26), cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(out, name, (8, 26), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 2, cv2.LINE_AA)
    return out


def main(folder, out, *names):
    samples = json.loads((HERE / "effects.json").read_text(encoding="utf-8"))
    names = names or samples
    ctx = engine.open_context()
    rows = [row(ctx, Path(folder), name, samples[name]) for name in names]
    if len(rows) > 1:
        rows += [np.zeros_like(rows[0])] * (len(rows) % 2)
        rows = [np.hstack(rows[i:i + 2]) for i in range(0, len(rows), 2)]
    cv2.imwrite(str(out), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 88])


if __name__ == "__main__":
    main(*sys.argv[1:])
