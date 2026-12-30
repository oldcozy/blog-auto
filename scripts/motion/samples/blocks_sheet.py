"""블록 장면 견본마다 앞·가운데·끝을 붙인 한 장: cd scripts && python -m motion.samples.blocks_sheet [이름 …]  → samples/out/block_<이름>.jpg
장면 하나를 0.3초마다: python -m motion.samples.blocks_sheet moon/<장면 이름> …  → samples/out/moon_<장면 이름>.jpg

이름 sets(밤·저녁·들판·길)·places(새로 더한 곳)·foods(음식과 물)·faces(표정과 차림)·deeds(행동 하나로 적는 일과 2판의 구도, #191)·strike(든 것으로 천장·벽·바닥 치기, #204)·moon(달 토끼 편: 달·떡방아·사다리·초인종, #210)은 blocks/sets/<이름>.json의 장면을 한 장씩, 넷마다 줄을 바꿔 붙인다."""

import json
from pathlib import Path
import sys

import cv2
import numpy as np

from motion import engine
from motion.blocks import draw, paint

HERE = Path(__file__).parent
AT = {"1_carry": (.19, .46, .95), "2_wary": (.1, .6, .95), "3_together": (.3, .68, .93), "4_clink": (.2, .5, .95), "5_rest": (.12, .6, .9), "6_flood": (.08, .5, .95), "7_hose": (.12, .47, .9), "8_noodles": (.08, .42, .9)}  # 이야기가 보이는 때
LISTS = ("sets", "places", "foods", "faces", "deeds", "strike", "moon")


def tile(ctx, scene, seconds, at):
    _, show, camera = draw.prepare(scene, seconds)
    painter = paint.Painter(ctx, 540, 960, "normal")
    print(*show.warnings, *camera.warnings)
    return [cv2.resize(painter.picture(*draw.moment(show, camera, u * seconds), show.stage.light), (360, 640), interpolation=cv2.INTER_AREA) for u in at]


def save(tiles, name):
    tiles = [*tiles, *[np.full_like(tiles[0], 255)] * (-len(tiles) % 4 if len(tiles) > 4 else 0)]  # 마지막 줄의 빈칸
    sheet = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)])
    cv2.imencode(".jpg", sheet[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tofile(str(HERE / "out" / f"block_{name}.jpg"))
    print(name)


def every(ctx, group, name, gap=.3, wide=8):
    """장면 하나를 gap초마다 그려 붙인다."""
    row = next(r for r in json.loads((HERE / "blocks" / "sets" / f"{group}.json").read_text(encoding="utf-8")) if r["name"] == name)
    _, show, camera = draw.prepare(row["scene"], row["seconds"])
    painter, tiles = paint.Painter(ctx, 360, 640, "normal"), []
    for t in np.arange(0, row["seconds"], gap):
        picture = cv2.resize(painter.picture(*draw.moment(show, camera, float(t)), show.stage.light), (270, 480), interpolation=cv2.INTER_AREA)
        cv2.putText(picture, f"{t:.1f}", (8, 22), 0, .55, (255, 230, 90), 1, cv2.LINE_AA)
        tiles.append(picture)
    tiles += [np.full_like(tiles[0], 255)] * (-len(tiles) % wide)
    sheet = np.vstack([np.hstack(tiles[i:i + wide]) for i in range(0, len(tiles), wide)])
    cv2.imencode(".jpg", sheet[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 84])[1].tofile(str(HERE / "out" / f"{group}_{name}.jpg"))
    print(group, name, *show.warnings, *camera.warnings)


if __name__ == "__main__":
    ctx = engine.open_context()
    for name in sys.argv[1:] or [*AT, *LISTS]:
        if "/" in name:
            every(ctx, *name.split("/"))
            continue
        if name in LISTS:
            save([tile(ctx, s["scene"], s["seconds"], [s["at"]])[0] for s in json.loads((HERE / "blocks" / "sets" / f"{name}.json").read_text(encoding="utf-8"))], name)
            continue
        sample = json.loads((HERE / "blocks" / f"{name}.json").read_text(encoding="utf-8"))
        save(tile(ctx, sample["scene"], sample["seconds"], AT.get(name, (.05, .5, .95))), name)
