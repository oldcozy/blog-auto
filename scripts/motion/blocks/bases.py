"""세트들이 함께 쓰는 것: 네모난 방, 장식 한 줄, 바탕 빛깔."""

import math

from .scene import THINGS
from .solid import GHOST, MATTE, move, rgb


def tint(own, usual):
    """적어 둔 빛깔(배열), 없으면 늘 쓰던 것."""
    return rgb(usual) if own is None else own


def _decor(kind, at, yaw, **more):
    _, color, accent, _ = THINGS[kind]
    return {"id": "", "kind": kind, "size": 1.0, "color": color, "accent": accent, "fill": "none", "open": 0.0, **more}, at, yaw


FRONT = -math.pi / 2  # 화면 앞(카메라)을 보는 각도


def outside(kit, begin, axis, side, at):
    """begin부터의 조각들은 카메라가 그 바깥(axis 쪽으로 at 너머)에 있으면 그리지 않는다(sets.Stage.seen)."""
    kit.cut.append((begin, len(kit.rows), axis, side, at + .08))


def _box_room(kit, wall, floor, mat, base, half=3.4, back=-2.5, front=7.2, tall=4.6, wall_mat=MATTE):
    middle, deep = (back + front) / 2, (front - back) / 2
    kit.box(move(0, -.1, middle), (half + .3, .1, deep + .3), floor, .001, mat)
    kit.box(move(0, tall / 2, back - .1), (half + .3, tall / 2 + .1, .1), wall, .001, wall_mat)
    for side in (-1, 1):  # 옆벽·앞벽·천장은 카메라에만 보인다(빛이 옆에서 들어와 장난감 상자처럼 환하다). 카메라가 그 바깥에 있으면 그리지 않는다
        begin = len(kit.rows)
        kit.box(move(side * (half + .1), tall / 2, middle), (.1, tall / 2 + .1, deep + .3), wall, .001, wall_mat, GHOST)
        kit.box(move(side * (half - .02), .07, middle), (.02, .07, deep), base, .006, flags=GHOST)
        outside(kit, begin, 0, side, half)
    begin = len(kit.rows)
    kit.box(move(0, tall / 2, front + .1), (half + .3, tall / 2 + .1, .1), wall, .001, flags=GHOST)
    outside(kit, begin, 2, 1, front)
    begin = len(kit.rows)
    kit.box(move(0, tall + .1, middle), (half + .3, .1, deep + .3), rgb("white"), .001, flags=GHOST)
    outside(kit, begin, 1, 1, tall)
    kit.box(move(0, .07, back + .02), (half, .07, .02), base, .008)
    return (-half + .5, back + .45, half - .5, 2.6), back, (-half + .25, half - .25, front - .3, tall - .3)


def kit_time(kit):
    return kit.time
