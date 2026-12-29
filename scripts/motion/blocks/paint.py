"""조각들 + 보는 눈 + 빛 → 그림 한 장(moderngl). 프레임마다 따로 그려 앞 프레임에 기대지 않는다."""

from dataclasses import dataclass
import time

import numpy as np

from . import glsl, solid, tree

# rough: 빛을 재는 크기를 몇으로 나눌지, light: 한 점이 쏘는 횟수(이웃 16점이 나눠 가져 실제로는 16배), edge: 윤곽·무늬를 위해 한 점에 겹치는 횟수
QUALITY = {"draft": {"rough": 2, "light": 4, "edge": 4}, "normal": {"rough": 2, "light": 28, "edge": 16}, "fine": {"rough": 1, "light": 20, "edge": 24}}
DRAW_GOAL = .08  # 한 번에 그래픽에 맡기려는 일의 길이(초). Windows는 2초 넘게 대답이 없으면 그래픽을 되돌린다
DRAW_MOST = .5  # 여태 본 가장 무거운 줄이 이어지더라도 이만큼은 넘지 않게
PLACES = 64  # 화면을 위아래로 이만큼 나눠 자리마다 한 줄에 걸린 시간을 기억한다(하늘은 싸고 바닥은 비싸다)
BLUR = .011  # 화면 앞에 걸치는 것(solid.NEAR)이 번지는 반지름(화면 높이의 비율)
PUFFS_MOST = 64  # 한 장에 얹는 김 덩이의 한도(glsl.FINISH의 배열 크기)
CHUNK = {"light": 4, "finish": 4}
SOFT_FAR, SOFT_MOST = .017, .0075  # 뒤 배경이 흐려지는 세기와 한도(화면 높이의 비율)


@dataclass
class View:
    """보는 눈. focal은 화면 높이의 절반을 1로 본 초점 거리, lens는 화면을 옮기는 양(대상을 자막 위로 올릴 때 y를 더한다)."""
    eye: np.ndarray
    right: np.ndarray
    up: np.ndarray
    ahead: np.ndarray
    focal: float
    lens: tuple = (0.0, 0.0)
    focus: float = 1e4  # 이보다 먼 곳은 조금씩 흐려진다(앞거리, m)

    @classmethod
    def toward(cls, eye, target, focal, lens=(0.0, 0.0)):
        eye, ahead = np.asarray(eye, float), np.asarray(target, float) - np.asarray(eye, float)
        ahead = ahead / np.linalg.norm(ahead)
        right = np.cross(ahead, [0.0, 1, 0])
        right /= np.linalg.norm(right)
        return cls(eye, right, np.cross(right, ahead), ahead, focal, tuple(lens))

    def spot(self, points, shape=(9, 16)):
        """세계의 점들 → 화면 자리(0~1, 왼쪽 위가 0,0)와 앞거리."""
        d = np.atleast_2d(points) - self.eye
        z = d @ self.ahead
        safe = np.where(np.abs(z) < 1e-6, 1e-6, z)
        x, y = d @ self.right / safe * self.focal + self.lens[0], d @ self.up / safe * self.focal + self.lens[1]
        return np.stack([.5 + x * shape[1] / shape[0] / 2, .5 - y / 2], 1), z

    def ray(self, x, y, shape=(9, 16)):
        """화면 자리(0~1) → 광선 방향."""
        u, v = (2 * x - 1) * shape[0] / shape[1] - self.lens[0], 1 - 2 * y - self.lens[1]
        d = u * self.right + v * self.up + self.focal * self.ahead
        return d / np.linalg.norm(d)


HAZE_CLEAR = 2.3  # 찍는 것까지의 거리의 이만큼은 되어야 안개가 짙어진다(멀리서 찍는다고 인물까지 뿌예지지 않게)


def clear(haze_far, focus):
    """안개가 짙어지는 거리. focus: 찍는 것의 뒤끝까지의 거리(모르면 아주 큰 수)."""
    return max(haze_far, HAZE_CLEAR * focus) if focus < 1e3 else haze_far


class Painter:
    def __init__(self, ctx, width, height, quality="normal"):
        import moderngl
        self.ctx, self.gl, self.w, self.h = ctx, moderngl, width, height
        self.level = QUALITY[quality]
        self.small = max(width // self.level["rough"], 8), max(height // self.level["rough"], 8)
        quad = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], "f4"))
        self.programs = {name: ctx.program(vertex_shader=glsl.VERTEX, fragment_shader=text) for name, text in
                         (("surface", glsl.SURFACE), ("light", glsl.LIGHT), ("smooth", glsl.SMOOTH), ("finish", glsl.FINISH), ("deep", glsl.DEEP), ("show", glsl.SHOW))}
        self.arrays = {name: ctx.simple_vertex_array(program, quad, "v") for name, program in self.programs.items()}
        self.surface, self.light, self.spare = self._screen(self.small, "f4"), self._screen(self.small, "f4"), self._screen(self.small, "f4")
        self.sum, self.deep = self._screen((width, height), "f4", "f2"), self._screen((width, height), "f2")
        self.out = ctx.framebuffer([ctx.renderbuffer((width, height), 3)])
        self.prims = self.nodes = None
        self.pace = {}  # 걸음마다 자리별로 한 줄에 걸린 시간(초). 아직 모르면 nan
        self.slowest = 0.0

    def _screen(self, size, *kinds):
        out = [self.ctx.texture(size, 4, dtype=kind) for kind in kinds]
        for tex in out:
            tex.filter = (self.gl.NEAREST, self.gl.NEAREST)
        return self.ctx.framebuffer(out)

    def _table(self, old, width, data):
        tall = len(data) // width
        if old is None or old.height < tall:
            if old is not None:
                old.release()
            old = self.ctx.texture((width, tall + 64), 4, dtype="f4")
            old.filter = (self.gl.NEAREST, self.gl.NEAREST)
        old.write(data.astype("f4").tobytes(), viewport=(0, 0, width, tall))
        return old

    def _put(self, name, **values):
        program = self.programs[name]
        for key, value in values.items():
            if key in program:
                program[key].value = tuple(float(v) for v in value) if isinstance(value, (np.ndarray, tuple, list)) else value

    def _run(self, name, target, size):
        """화면을 가로 띠로 나눠 그린다. 띠의 높이는 그 자리에서 전에 걸린 시간으로 정한다. 싼 곳에서 키운 띠로 비싼 곳을 그리지 않는다."""
        w, h = size
        pace, y, before = self.pace.setdefault(name, np.full(PLACES, np.nan)), 0, max(h // 480, 1)
        while y < h:
            n = min(self._strip(pace, y, h, before), h - y)
            target.scissor = (0, y, w, n)
            begun = time.perf_counter()
            self.arrays[name].render(self.gl.TRIANGLE_STRIP)
            self.ctx.finish()
            took = time.perf_counter() - begun
            self.slowest = max(self.slowest, took)
            pace[y * PLACES // h:(y + n - 1) * PLACES // h + 1] = took / n
            y, before = y + n, n
        target.scissor = None

    @staticmethod
    def _strip(pace, y, h, before):
        """y줄부터 한 번에 그릴 줄 수. 자리마다의 시간을 더해 DRAW_GOAL까지, 처음 가는 자리는 앞 띠의 두 배까지만."""
        known = pace[~np.isnan(pace)]
        most = max(int(DRAW_MOST / max(known.max(), 1e-9)), 1) if len(known) else before
        n, spent = 0, 0.0
        while y + n < h and n < most:
            place = (y + n) * PLACES // h
            if np.isnan(pace[place]):
                return n or max(min(before * 2, h // PLACES, most), 1)
            step = min(-(-(place + 1) * h // PLACES), h) - y - n  # 이 자리의 남은 줄
            fits = int((DRAW_GOAL - spent) / max(pace[place], 1e-9))
            if fits < step:
                n += max(fits, 0)
                break
            n, spent = n + step, spent + step * pace[place]
        return max(min(n, most), 1)

    def _vapor(self, puffs, view):
        """김 덩이를 마무리 셰이더에 준다: 자리·반지름과 빛깔·짙기. 많으면 짙은 것부터."""
        program, puffs = self.programs["finish"], puffs[np.argsort(-puffs[:, 20], kind="stable")[:PUFFS_MOST]]
        puffs = puffs[np.argsort((puffs[:, 12:15] - view.eye) @ view.ahead, kind="stable")]  # 가까운 것부터 얹는다
        for name, columns in (("puffs", [12, 13, 14, 3]), ("puffs_ink", [16, 17, 18, 20])):
            table = np.zeros((PUFFS_MOST, 4), "f4")
            table[:len(puffs)] = puffs[:, columns]
            program[name].write(table.tobytes())
        program["puffs_count"].value = len(puffs)

    def picture(self, rows, view, light, check=None):
        """rows: Kit.array(). light: sets.LIGHTS의 한 벌. check: 띠 묶음마다 불러 멈춤을 살핀다. → RGB 배열(위가 첫 줄)."""
        gl, ctx, small, full = self.gl, self.ctx, self.small, (self.w, self.h)
        misty = rows[:, 19] == solid.VAPOR
        puffs, rows = rows[misty], rows[~misty]
        nodes, order = tree.build(rows)
        self.prims = self._table(self.prims, 6, rows[order].reshape(-1, 4))
        self.nodes = self._table(self.nodes, 2, nodes.reshape(-1, 4))
        eye = {"eye": view.eye, "right": view.right, "up": view.up, "ahead": view.ahead, "focal": view.focal, "lens": view.lens, "count": len(nodes),
               "prims": 0, "nodes": 1, "surface": 2, "light": 3, **light, "haze_far": clear(light["haze_far"], view.focus)}
        for name, size in (("surface", small), ("light", small), ("smooth", small), ("finish", full), ("deep", full), ("show", full)):
            self._put(name, size=size, **eye)
        self._put("finish", rough_size=small, focus=view.focus, soft_far=SOFT_FAR * self.h, soft_most=SOFT_MOST * self.h)
        self._vapor(puffs, view)
        self.prims.use(0)
        self.nodes.use(1)
        ctx.disable(gl.BLEND)
        self.surface.use()
        self._run("surface", self.surface, small)
        self.surface.color_attachments[0].use(2)
        ctx.blend_func = gl.ONE, gl.ONE

        def gather(name, target, size, total):
            target.use()
            target.clear()
            ctx.enable(gl.BLEND)
            for first in range(0, total, CHUNK[name]):
                self._put(name, first=first, last=min(first + CHUNK[name], total), total=total)
                self._run(name, target, size)
                if check:
                    check()
            ctx.disable(gl.BLEND)
        gather("light", self.light, small, self.level["light"])
        for gap, shadow in ((1, 1.0), (2, 1.0), (4, .0)):
            self.light.color_attachments[0].use(3)
            self._put("smooth", gap=gap * (2 if self.level["rough"] == 1 and gap > 2 else 1), shadow=shadow)
            self.spare.use()
            self._run("smooth", self.spare, small)
            self.light, self.spare = self.spare, self.light
        self.light.color_attachments[0].use(3)
        gather("finish", self.sum, full, self.level["edge"])
        self.sum.color_attachments[0].use(3)
        self.sum.color_attachments[1].use(4)
        for name in ("deep", "show"):
            self._put(name, front=4, blur=BLUR * self.h if (rows[:, 15] > 15).any() else 0.0)
        self.deep.use()
        self._run("deep", self.deep, full)
        self.deep.color_attachments[0].use(3)
        self.out.use()
        self.arrays["show"].render(gl.TRIANGLE_STRIP)
        return np.frombuffer(self.out.read(components=3, alignment=1), np.uint8).reshape(self.h, self.w, 3)
