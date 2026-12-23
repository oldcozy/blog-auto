"""그림 + 레시피 → 장면 영상(final) 또는 시험 그림(preview). 프레임을 모으지 않고 하나씩 ffmpeg로 흘려보낸다.

    render(image, recipe, seconds, w, h, fps, kind, out=..., depth=...) -> Info(파일, 렌더러, 초당 프레임, 알림)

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

from . import geom, shader, system
from . import recipe as recipes

SUB = {"final": 3, "preview": 2}  # 프레임 하나에 겹치는 표본 수(움직임 흐림·자글거림 줄이기)
PREVIEW_AT = (0, .25, .5, .75, 1)
PREVIEW_NEAR = .6  # 이웃한 3프레임을 보는 자리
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
        # 올린 재료는 더 필요 없다(프레임을 그리는 동안의 메모리를 줄인다)
        plan.masks, plan.fields, plan.cutouts, plan.plate = [], [], {}, None
        self.acc_tex = ctx.texture((width, height), 4, dtype="f2")
        self.acc = ctx.framebuffer([self.acc_tex])
        self.out = ctx.framebuffer([ctx.renderbuffer((width, height), 3)])
        for unit, (name, tex) in enumerate(self.textures.items()):
            if name in self.program:
                self.program[name].value = unit
            tex.use(unit)
        self.post["acc"].value = 7
        self.put({"S": (cw, ch), "D": plan.seconds, "lod0": max(0.0, math.log2(cw / width))})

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

    def frame(self, times, seed):
        ctx, gl = self.ctx, self.gl
        for unit, tex in enumerate(self.textures.values()):
            tex.use(unit)
        self.acc.use()
        ctx.clear(0, 0, 0, 0)
        ctx.enable(gl.BLEND)
        ctx.blend_func = gl.ONE, gl.ONE
        for t in times:
            self.put(self.plan.frame_values(t))
            for i in range(STRIPS):
                y0, y1 = self.h * i // STRIPS, self.h * (i + 1) // STRIPS
                self.acc.scissor = (0, y0, self.w, y1 - y0)
                self.vao.render(gl.TRIANGLE_STRIP)
                ctx.finish()  # 띠마다 끝낸다. 모아서 보내면 나눈 뜻이 없이 Windows의 2초 한도에 걸릴 수 있다
        self.acc.scissor = None
        ctx.disable(gl.BLEND)
        self.out.use()
        self.acc_tex.use(7)
        self.post["seed"].value = float(seed % 16)
        self.post["gain"].value = 1 / len(times)
        self.post_vao.render(gl.TRIANGLE_STRIP)
        return np.frombuffer(self.out.read(components=3, alignment=1), np.uint8).reshape(self.h, self.w, 3)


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


def _label(tile, text):
    for color, thick in (((0, 0, 0), 5), ((255, 255, 255), 2)):
        cv2.putText(tile, text, (14, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, thick, cv2.LINE_AA)


def render(image, recipe, seconds, w, h, fps, kind, out=None, depth=None, limit=None, progress=None, ctx=None, sub=None, started=None):
    """image: 경로 또는 BGR 배열. depth: 0~1 배열(없으면 평평하게). limit: 이 초를 넘길 것 같으면 slow로 그만둔다."""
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
    if not isinstance(image, np.ndarray):
        image = read_image(image)
    out = Path(out or f"scene.{'mp4' if kind == 'final' else 'jpg'}")
    canvas = geom.Canvas(image, w, h)
    source = look(canvas.image)
    plan = shader.Plan(canvas, clean, seconds, _depth_map(depth, canvas, image))
    del image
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
                progress(n + 1, len(jobs))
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
            sheet = np.vstack([np.hstack(tiles[:4]), np.hstack(tiles[4:])])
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
                round(len(jobs) / max(spent, 1e-6), 2), recipes.recipe_hash(clean), warnings)
