"""그림 + 레시피 → 장면 영상(final) 또는 시험 그림(preview). 프레임을 모으지 않고 하나씩 ffmpeg로 흘려보낸다.

    render(image, recipe, seconds, w, h, fps, kind, out=..., depth=..., after=..., closeup=...) -> Info(파일, 렌더러, 초당 프레임, 알림)

한 프로세스에서 한 번만 부르는 것을 전제로 한다(motion.child가 장면마다 새 프로세스로 띄운다).
"""

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import cv2
import numpy as np

from . import camera, geom, shader, system
from . import recipe as recipes

SUB = {"final": 3, "preview": 2}  # 프레임 하나에 겹치는 표본 수(움직임 흐림·자글거림 줄이기)
PREVIEW_AT = (0, .25, .5, .75, 1)
PREVIEW_NEAR = .6  # 이웃한 3프레임을 보는 자리
CLOSE = 8  # 확대한 칸 수(4개씩 두 줄). 가장 크게 바뀌는 때를 이만큼으로 나눠 본다
ENDING = (.86, 1.0)  # 달리는 물체(move)가 있으면 확대한 칸의 마지막 둘은 장면 끝 무렵 물체들이 있는 자리(도로를 벗어났는지 보는 칸)
CLOSE_STEP = (.1, .2)  # 확대한 칸 사이의 초: 짧은 사건은 촘촘히, 긴 사건은 조금 띄워 앞뒤까지
SCAN = 96  # 언제 어디가 크게 바뀌는지 재는 작은 화면의 폭
STRIPS = 4  # 한 번에 그리는 넓이를 나눈다: 무거운 셰이더가 Windows의 그래픽 응답 제한(2초)을 넘지 않게
PROBE_LIMIT = 1.2  # 한 띠를 그리는 데 이보다 오래 걸릴 것 같으면 시작하지 않는다(초)
FFMPEG_THREADS = 3

POST = """#version 330
uniform sampler2D acc; uniform float seed,gain; in vec2 uv; out vec4 o;
float h(vec2 p){vec3 a=fract(vec3(p.xyx)*.1031);a+=dot(a,a.yzx+33.33);return fract((a.x+a.y)*a.z);}
void main(){ vec3 c=texelFetch(acc,ivec2(gl_FragCoord.xy),0).rgb*gain; if(!(c.r+c.g+c.b<1e4)) c=vec3(0.); vec2 v=uv*2.-1.;
  c*=1.-.16*clamp(v.x*v.x*.6+v.y*v.y*.7-.35,0.,1.); vec2 p=gl_FragCoord.xy+seed*vec2(37.,17.); float n=(h(p)+h(p+91.7)+h(p+183.1)-1.5)*.018; o=vec4(clamp(c+n,0.,1.),1.); }"""


class RenderError(RuntimeError):
    """code: recipe · glsl · slow · blank · source · engine (README의 fail.code)."""

    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


@dataclass
class Info:
    path: str
    renderer: str
    frames: int
    seconds: float
    fps: float
    recipe_hash: str
    warnings: list = field(default_factory=list)
    prepare: float = 0.0  # 그리기 앞의 준비(초). 재지 않았으면 0
    draw: float = 0.0  # 그리기만 걸린 시간(초)


def ffmpeg_exe():
    found = os.environ.get("MOTION_FFMPEG")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return "ffmpeg"


def read_image(path):
    """한글 경로도 읽게 numpy로 읽는다(Windows의 cv2.imread는 ANSI 경로만)."""
    try:
        image = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        image = None
    if image is None or min(image.shape[:2]) < 16:
        raise RenderError("source", "그림을 읽지 못했어요")
    return image


def open_context():
    import moderngl
    if system.WINDOWS:
        return moderngl.create_standalone_context(require=330)
    try:
        return moderngl.create_standalone_context(require=330, backend="egl")
    except Exception:
        return moderngl.create_standalone_context(require=330)


def renderer_name(ctx):
    return str(ctx.info.get("GL_RENDERER", "?"))


def is_nvidia(name):
    return any(word in name.lower() for word in ("nvidia", "geforce", "quadro", "rtx"))


def _compile_error(text):
    """드라이버 오류에서 custom 조각의 줄만 짧게. 표시 모양이 제각각이라(0:12(5), 0(12), 0:12:) 앞부분만 남긴다."""
    lines = [line.strip() for line in str(text).splitlines() if re.search(r"error|\b\d+[:(]\d+", line, re.I)]
    return " | ".join(lines[:4])[:600] or str(text)[:300]


class Scene:
    """GL에 올린 장면 하나. frame(t들) → RGB 배열."""

    def __init__(self, ctx, plan, width, height):
        import moderngl
        self.ctx, self.plan, self.w, self.h = ctx, plan, width, height
        self.gl = moderngl
        cw, ch = plan.canvas.w, plan.canvas.h
        quad = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], "f4"))
        try:
            self.program = ctx.program(vertex_shader=shader.VERTEX, fragment_shader=plan.fragment)
        except Exception as exc:
            code = "glsl" if plan.recipe.get("custom") else "engine"
            raise RenderError(code, "셰이더를 읽지 못했어요: " + _compile_error(exc)) from None
        self.post = ctx.program(vertex_shader=shader.VERTEX, fragment_shader=POST)
        self.vao = ctx.simple_vertex_array(self.program, quad, "v")
        self.post_vao = ctx.simple_vertex_array(self.post, quad, "v")

        def picture(image):
            tex = ctx.texture((cw, ch), 3, cv2.cvtColor(image, cv2.COLOR_BGR2RGB).tobytes(), alignment=1)
            tex.build_mipmaps()
            tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            tex.repeat_x = tex.repeat_y = False
            return tex

        def stack(layers, parts, kind, bilinear=True):
            rows = layers or [np.zeros((4, 4, parts) if parts > 1 else (4, 4), "f4" if kind == "f4" else "u1")]
            hh, ww = rows[0].shape[:2]
            tex = ctx.texture_array((ww, hh, len(rows)), parts, None, dtype=kind, alignment=1)
            for i, row in enumerate(rows):
                tex.write(np.ascontiguousarray(row).tobytes(), viewport=(0, 0, i, ww, hh, 1))
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = tex.repeat_y = False
            return tex
        img = picture(plan.canvas.image)
        plate = img if plan.plate is None else picture(plan.plate)
        d = plan.depth
        dep = ctx.texture((d.shape[1], d.shape[0]), 2, d.astype("f2").tobytes(), dtype="f2", alignment=1)
        dep.filter = (moderngl.LINEAR, moderngl.LINEAR)
        dep.repeat_x = dep.repeat_y = False
        self.textures = {"img": img, "plt": plate, "dep": dep, "msk": stack(plan.masks, 1, "f1"), "fld": stack(plan.fields, 4, "f4")}
        if plan.after is not None:
            self.textures["aft"] = picture(plan.after)
        # 올린 재료는 더 필요 없다(프레임을 그리는 동안의 메모리를 줄인다)
        plan.masks, plan.fields, plan.cutouts, plan.plate, plan.after, plan.revealed = [], [], {}, None, None, None
        self.out = None
        self.target(width, height)
        for unit, (name, tex) in enumerate(self.textures.items()):
            if name in self.program:
                self.program[name].value = unit
            tex.use(unit)
        self.post["acc"].value = 7
        self.put({"S": (cw, ch), "D": plan.seconds})

    def target(self, width, height):
        """그릴 화면의 크기를 정한다(다시 불러 바꿀 수 있다)."""
        if self.out is not None:
            for old in (self.out, self.buffer, self.acc, self.acc_tex):
                old.release()
        self.w, self.h = width, height
        self.acc_tex = self.ctx.texture((width, height), 4, dtype="f2")
        self.acc = self.ctx.framebuffer([self.acc_tex])
        self.buffer = self.ctx.renderbuffer((width, height), 3)
        self.out = self.ctx.framebuffer([self.buffer])
        self.put({"lod0": max(0.0, math.log2(self.plan.canvas.w / width))})

    def put(self, values):
        for name, value in values.items():
            if name not in self.program:
                continue  # 쓰지 않아 컴파일러가 뺀 값
            if isinstance(value, np.ndarray):
                self.program[name].write(value.tobytes())
            else:
                self.program[name].value = value

    def probe(self):
        """아주 작은 화면에 먼저 그려 한 프레임 시간을 어림한다. 너무 무거우면 큰 화면에서 그래픽이 멈추기 전에 그만둔다."""
        pw, ph = max(self.w // 6, 16), max(self.h // 6, 16)
        small = self.ctx.simple_framebuffer((pw, ph), 4, dtype="f2")
        small.use()
        best = 1e9
        for k in range(3):
            started = time.perf_counter()
            self.put(self.plan.frame_values(.3 + .2 * k))
            self.vao.render(self.gl.TRIANGLE_STRIP)
            small.read(components=1, dtype="f2", viewport=(0, 0, 1, 1))
            if k:
                best = min(best, time.perf_counter() - started)
        small.release()
        return best * (self.w * self.h) / (pw * ph)

    def frame(self, times, seed, box=None, hold=None):
        """겹칠 시각들 → RGB 배열. box(왼쪽, 위, 오른쪽, 아래 px)를 주면 그 네모만 그려 돌려준다. hold는 Plan.frame_values의 것."""
        ctx, gl = self.ctx, self.gl
        x0, top, x1, end = box or (0, 0, self.w, self.h)
        for unit, tex in enumerate(self.textures.values()):
            tex.use(unit)
        self.acc.use()
        ctx.clear(0, 0, 0, 0)
        ctx.enable(gl.BLEND)
        ctx.blend_func = gl.ONE, gl.ONE
        for t in times:
            self.put(self.plan.frame_values(t, hold))
            for i in range(STRIPS):
                y0, y1 = top + (end - top) * i // STRIPS, top + (end - top) * (i + 1) // STRIPS
                self.acc.scissor = (x0, y0, x1 - x0, y1 - y0)
                self.vao.render(gl.TRIANGLE_STRIP)
                ctx.finish()  # 띠마다 끝낸다. 모아서 보내면 나눈 뜻이 없이 Windows의 2초 한도에 걸릴 수 있다
        self.acc.scissor = None
        ctx.disable(gl.BLEND)
        self.out.use()
        self.acc_tex.use(7)
        self.post["seed"].value = float(seed % 16)
        self.post["gain"].value = 1 / len(times)
        self.post_vao.render(gl.TRIANGLE_STRIP)
        data = self.out.read(viewport=(x0, top, x1 - x0, end - top), components=3, alignment=1)
        return np.frombuffer(data, np.uint8).reshape(end - top, x1 - x0, 3)


def samples(index, frames, count):
    """프레임 하나에서 겹칠 시각들(장면 안 위치). 셔터를 반만 연 만큼 번진다."""
    return [min((index + k / count * .5) / max(frames, 1), 1.0) for k in range(count)]


def look(picture):
    """화면 가운데의 (평균, 가장 많이 변하는 색의 표준편차, 아주 검거나 아주 흰 점의 비율).

    가운데만 본다: 가장자리 어두워짐 때문에 온통 흰 화면도 전체로는 밝기가 여러 가지로 보인다."""
    h, w = picture.shape[:2]
    part = picture[h // 4:h - h // 4:4, w // 4:w - w // 4:4].astype("f4")
    return float(part.mean()), float(part.std((0, 1)).max()), float(((part < 5) | (part > 250)).all(2).mean())


def looks_blank(frame, source):
    """검거나 흰 화면, 한 가지 색, 깨진 계산(0으로 나누기)으로 하얗고 검게 날아간 화면. source는 원본의 look().
    원본이 원래 그런 그림이면 문제로 보지 않는다. 표준편차 3은 그린 뒤에 얹는 필름 결(1.4)과 가장자리 어두워짐(2.4)보다 조금 크다."""
    mean, spread, burnt = look(frame)
    return ((mean < 5 and source[0] > 14) or (mean > 250 and source[0] < 238) or (spread < 3 and source[1] > 12)
            or burnt > source[2] + .6)


def busiest(scene, seconds):
    """효과가 그림을 가장 크게 바꾸는 (시작 초, 칸 사이 초, 가운데 x·y, 폭). 자리는 화면 폭·높이의 비율.

    카메라를 한가운데에 세워 두고 작은 화면으로 0.1초마다 그려 견준다(카메라가 움직인 것은 바뀐 것으로 세지 않는다)."""
    w, h = scene.w, scene.h
    count = min(max(int(seconds / CLOSE_STEP[0]), 2), 120)
    scene.target(SCAN, max(round(SCAN * h / w), 16))
    try:
        shots = [scene.frame([k / count], 1, hold=.5).astype("f4").mean(2) for k in range(count + 1)]
    finally:
        scene.target(w, h)
    moved = np.abs(np.diff(np.stack(shots), axis=0))
    local = [float(cv2.blur(m, (SCAN // 3, SCAN // 3)).max()) for m in moved]
    peak, calm = int(np.argmax(local)), float(np.median(local))
    first = last = peak
    line = calm + .35 * (local[peak] - calm)
    while first > 0 and local[first - 1] > line:
        first -= 1
    while last < count - 1 and local[last + 1] > line:
        last += 1
    each, gaps = seconds / count, CLOSE - 1
    step = min(min(max(((last - first + 1) * each + .2) / gaps, CLOSE_STEP[0]), CLOSE_STEP[1]), seconds / gaps)
    begin = min(max((first + last + 1) / 2 * each - step * gaps / 2, 0), seconds - step * gaps)
    total = moved[first:last + 1].sum(0)
    total[total < .2 * total.max()] = 0
    if total.max() < 1:
        return begin, step, .5, .5, 1.0
    ends = []
    for axis in (0, 1):
        part = np.cumsum(total.sum(axis)) / total.sum()
        ends.append((np.searchsorted(part, .04) / len(part), (np.searchsorted(part, .96) + 1) / len(part)))
    (x0, x1), (y0, y1) = ends
    wide = min(max(1.25 * max(x1 - x0, (y1 - y0) * h / w), .5), 1.0)
    held, now = (camera.view(scene.plan.camera, t, scene.plan.zoom) for t in (.5, (begin + step * gaps / 2) / seconds))
    x, y = camera.place(now, camera.spot(held, ((x0 + x1) / 2, (y0 + y1) / 2)))
    return begin, step, x, y, wide


def riders(plan, t):
    """그때 화면에 있는 달리는 물체들을 감싸는 정사각형: (가운데 x·y, 폭). 화면의 비율. 없으면 None."""
    canvas, v, seen = plan.canvas, camera.view(plan.camera, t, plan.zoom), []
    for sprite in plan.sprites:
        if not sprite.get("rides"):
            continue
        for it, (x, y, size, *_) in zip(sprite["items"], sprite["place"](t)):
            (x0, y0, x1, y1), (cx, cy) = it["bounds"], it["center"]
            corners = [camera.place(v, ((x + (px - cx) * size) / canvas.w, (y + (py - cy) * size) / canvas.h)) for px, py in ((x0, y0), (x1, y1))]
            mid = [(corners[0][k] + corners[1][k]) / 2 for k in (0, 1)]
            if all(0 < m < 1 for m in mid):
                seen.append((size * (x1 - x0), corners))
    if not seen:
        return None
    tall, seen = canvas.h / canvas.w, sorted(seen, key=lambda s: s[0])
    while True:  # 다 담기지 않으면 크고 가까운 것부터 뺀다: 멀리 있는 것이 도로를 벗어나기 쉽고 알아보기 어렵다
        (x0, y0), (x1, y1) = (tuple(pick(c[n][k] for _, c in seen) for k in (0, 1)) for n, pick in ((0, min), (1, max)))
        wide = 1.5 * max(x1 - x0, (y1 - y0) * tall)
        if wide <= .7 or len(seen) == 1:
            return (x0 + x1) / 2, (y0 + y1) / 2, min(max(wide, .35), 1.0)
        seen.pop()


def closeups(scene, seconds, fps, tick=None):
    """가장 크게 바뀌는 때와 자리를 확대한 정사각형 칸 여덟 개(한 변 = 화면 폭). 그 네모만 그려 값이 싸다.
    달리는 물체가 있으면 마지막 두 칸은 장면 끝 무렵 물체들이 있는 자리다."""
    w, h = scene.w, scene.h
    begin, step, *place = busiest(scene, seconds)
    plan, canvas, frames = scene.plan, scene.plan.canvas, recipes.frame_count(seconds, fps)
    middle = (begin + step * (CLOSE - 1) / 2) / seconds
    shots = [(min(int(round((begin + k * step) * fps)), frames - 1), middle, place, "") for k in range(CLOSE)]
    last = [(int(round(t * (frames - 1))), t, riders(plan, t), " END") for t in ENDING]
    if all(shot[2] for shot in last):
        shots[-len(last):] = last
    tiles, shown = [], None
    try:
        for index, at, (x, y, wide), mark in shots:
            big = int(round(w / wide / 2)) * 2, int(round(h / wide / 2)) * 2
            left, top = (int(min(max(round(p * size - w / 2), 0), size - w)) for p, size in ((x, big[0]), (y, big[1])))
            if (scene.w, scene.h) != big:
                scene.target(*big)
            tile = cv2.cvtColor(scene.frame(samples(index, frames, SUB["preview"]), index, (left, top, left + w, top + w)), cv2.COLOR_RGB2BGR)
            _label(tile, f"{index / fps:.2f}s{mark}")
            if (big, left, top) != shown:  # 그림의 어디인지: 레시피와 같은 좌표
                shown = big, left, top
                v = camera.view(plan.camera, at, plan.zoom)
                (x0, y0), (x1, y1) = (camera.spot(v, (px / big[0], py / big[1])) for px, py in ((left, top), (left + w, top + w)))
                across, down = ([(a * size + off) / full for a in pair] for pair, size, off, full in
                                (((x0, x1), canvas.w, canvas.x0, canvas.scale_x), ((y0, y1), canvas.h, canvas.y0, canvas.scale_y)))
                _label(tile, "x{:.2f}-{:.2f} y{:.2f}-{:.2f}".format(*across, *down), 78, .8)
            tiles.append(tile)
            if tick:
                tick()
    finally:
        scene.target(w, h)
    return tiles


def _depth_map(depth, canvas, image):
    """원본 그림의 깊이 → canvas 자리. 가장자리가 찢어지지 않게 가까운 쪽을 조금 넓히고 흐린다."""
    if depth is None:
        return None
    h, w = image.shape[:2]
    full = cv2.resize(depth.astype("f4"), (max(w // 2, 8), max(h // 2, 8)), interpolation=cv2.INTER_CUBIC)
    k = canvas.scale_x / full.shape[1]
    matrix = np.float32([[k / 4, 0, -canvas.x0 / 4], [0, k / 4, -canvas.y0 / 4]])
    out = cv2.warpAffine(full, matrix, (canvas.w // 4, canvas.h // 4), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return np.clip(cv2.GaussianBlur(cv2.dilate(out, np.ones((3, 3))), (0, 0), 1.4), 0, 1)


def _encoder(path, width, height, fps):
    return subprocess.Popen(
        [ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps),
         "-i", "-", "-an", "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-threads", str(FFMPEG_THREADS),
         "-x264-params", "rc-lookahead=12:sync-lookahead=0", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", str(path)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **system.popen_flags())


def _label(tile, text, y=40, size=1.0):
    for color, thick in (((0, 0, 0), 5), ((255, 255, 255), 2)):
        cv2.putText(tile, text, (14, y), cv2.FONT_HERSHEY_SIMPLEX, size, color, thick, cv2.LINE_AA)


def _after_picture(after, image, width, height):
    """뒤 그림을 앞 그림과 같은 판으로. 크기가 조금 다르면 맞추고, 비율이 다르면 자리가 맞을 수 없어 그만둔다."""
    if not isinstance(after, np.ndarray):
        after = read_image(after)
    h, w = image.shape[:2]
    if after.shape[:2] != (h, w):
        if abs(after.shape[1] / after.shape[0] / (w / h) - 1) > .01:
            raise RenderError("source", "앞 그림과 뒤 그림의 비율이 달라요")
        after = cv2.resize(after, (w, h), interpolation=cv2.INTER_AREA if after.shape[0] > h else cv2.INTER_CUBIC)
    return geom.Canvas(after, width, height).image


def render(image, recipe, seconds, w, h, fps, kind, out=None, depth=None, limit=None, progress=None, ctx=None, sub=None, started=None,
           after=None, closeup=False):
    """image: 경로 또는 BGR 배열. depth: 0~1 배열(없으면 평평하게). limit: 이 초를 넘길 것 같으면 slow로 그만둔다.
    after: 뒤 그림(경로 또는 배열, reveal이 있을 때만 읽는다). closeup: 시험 그림 아래에 가장 크게 바뀌는 때를 확대한 두 줄을 붙인다."""
    begin = time.monotonic()
    if kind not in ("final", "preview"):
        raise RenderError("engine", f"모르는 일 종류: {kind}")
    if not (64 <= w <= 2160 and 64 <= h <= 3840 and w % 2 == 0 and h % 2 == 0 and 1 <= fps <= 60):
        raise RenderError("engine", f"그릴 수 없는 크기·빠르기예요({w}x{h}, {fps})")
    try:
        clean = recipes.normalize(recipe)
        frames = recipes.frame_count(seconds, fps)
    except recipes.RecipeError as exc:
        raise RenderError("recipe", str(exc)) from None
    opens = any(e["type"] == "reveal" for e in clean["effects"])
    if opens and after is None:
        raise RenderError("recipe", "reveal은 뒤 그림이 있는 장면에서만 쓸 수 있어요")
    if not isinstance(image, np.ndarray):
        image = read_image(image)
    out = Path(out or f"scene.{'mp4' if kind == 'final' else 'jpg'}")
    canvas = geom.Canvas(image, w, h)
    source = look(canvas.image)
    plan = shader.Plan(canvas, clean, seconds, _depth_map(depth, canvas, image), after=_after_picture(after, image, w, h) if opens else None)
    del image, after
    ctx = ctx or open_context()
    scene = Scene(ctx, plan, w, h)
    warnings = list(plan.warnings)
    if depth is None and clean["parallax"] > 0:
        warnings.append("깊이를 재지 못해 입체감 없이 그림")
    if kind == "final":
        jobs = list(range(frames))
    else:
        near = int(round(PREVIEW_NEAR * max(frames - 3, 0)))
        jobs = [int(round(p * (frames - 1))) for p in PREVIEW_AT] + [min(near + k, frames - 1) for k in range(3)]
    count = sub or SUB[kind]
    left = (lambda: limit - (time.monotonic() - begin)) if limit else (lambda: math.inf)
    one = scene.probe()
    if limit and (one / STRIPS > PROBE_LIMIT or one * count * len(jobs) > left() * 1.6):
        raise RenderError("slow", f"너무 무거워요: 한 프레임에 약 {one * count:.1f}초, {len(jobs)}프레임")
    temp = out.with_name(out.name + ".part")
    encoder = _encoder(temp, w, h, fps) if kind == "final" else None
    if started:
        started({"renderer": renderer_name(ctx), **({"watch": (encoder.pid, system.born(encoder.pid))} if encoder else {})})
    total = len(jobs) + (CLOSE if closeup and not encoder else 0)
    tiles, blank = [], 0
    drawing = time.monotonic()
    try:
        for n, index in enumerate(jobs):
            picture = scene.frame(samples(index, frames, count), index)
            if n % 8 == 0 or kind == "preview" or n == len(jobs) - 1:
                blank += looks_blank(picture, source)
                if blank >= 2:
                    raise RenderError("blank", "화면이 검거나 희거나 한 색으로 나왔어요")
            if encoder:
                encoder.stdin.write(picture)
            else:
                tile = cv2.cvtColor(picture, cv2.COLOR_RGB2BGR)
                _label(tile, f"{int(PREVIEW_AT[n] * 100)}%" if n < 5 else f"{int(PREVIEW_NEAR * 100)}% +{n - 5}f")
                tiles.append(tile)
            if progress:
                progress(n + 1, total)
            if n >= 3 and limit:
                pace = (time.monotonic() - drawing) / (n + 1)
                if left() < 0 or pace * (len(jobs) - n - 1) > left() * 1.3:
                    raise RenderError("slow", f"너무 느려요: 한 프레임에 {pace:.2f}초, {len(jobs)}프레임")
        if encoder:
            encoder.stdin.close()
            message = encoder.stderr.read().decode("utf-8", "replace")
            if encoder.wait(timeout=120) != 0:
                raise RenderError("engine", "영상 저장 실패: " + message[-300:])
        else:
            if closeup:
                if left() > one * 12 + 2:
                    done = iter(range(len(jobs) + 1, total + 1))
                    tiles += closeups(scene, seconds, fps, (lambda: progress(next(done), total)) if progress else None)
                else:
                    warnings.append("시간이 모자라 확대한 칸을 뺐음")
            sheet = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)])
            ok, data = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 88])
            if not ok:
                raise RenderError("engine", "시험 그림 저장 실패")
            data.tofile(str(temp))
        temp.replace(out)
    except (BrokenPipeError, OSError) as exc:
        message = encoder.stderr.read().decode("utf-8", "replace")[-300:] if encoder and encoder.poll() is not None else ""
        raise RenderError("engine", f"영상 저장 실패: {exc} {message}") from None
    finally:
        if encoder and encoder.poll() is None:
            encoder.kill()
            encoder.wait()
        if temp.exists():
            temp.unlink()
    spent = time.monotonic() - drawing
    return Info(str(out), renderer_name(ctx), frames if kind == "final" else len(jobs), round(time.monotonic() - begin, 2),
                round(len(jobs) / max(spent, 1e-6), 2), recipes.recipe_hash(clean), warnings, prepare=round(drawing - begin, 2), draw=round(spent, 2))
