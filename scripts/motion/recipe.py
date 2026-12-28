"""움직임 레시피 v1 검사기. 표준 라이브러리만 쓴다(그리는 PC와 백엔드가 똑같은 파일을 쓴다).

MOTION-RECIPE-ORIGINAL: scripts/motion/recipe.py
백엔드 Docker 이미지는 backend/ 만 담아 이 파일을 직접 못 읽는다. 백엔드에 둘 때는 한 글자도 바꾸지 말고 통째로 복사한다.
위 표식이 있는 backend/app 아래 파일이 이 파일과 바이트까지 같은지 backend/tests/test_motion_recipe.py가 지킨다.

쓰는 법:
    clean = normalize(recipe)          # 틀리면 RecipeError(.problems: 고칠 점 목록, Claude에게 그대로 돌려줄 수 있다)
    clean, problems, warnings = check(recipe)
    recipe_hash(clean)                 # 같은 그림·초·해시면 다시 그리지 않아도 된다
    frame_count(seconds, fps)          # 최종 영상의 프레임 수(두 쪽이 같은 식을 쓴다)
    fallback()                         # 효과 없이 입체감·카메라만
    describe()                         # Claude 지시문에 넣을 효과 설명(이 표에서 만들어 어긋나지 않는다)

좌표는 모두 원본 그림 기준 0~1(왼쪽 위가 0,0), 너비도 그림 폭 기준 0~1이다.
"""

import hashlib
import json
import math
import re

VERSION = 1
ENGINE = "6"  # 엔진 번호. 프로그램이 앱에 알리고, 앱은 이 번호로 새 효과(SINCE)를 맡겨도 되는지 본다
LOOK = "3"  # 해시에 넣는 번호: 같은 레시피의 그림이 눈에 띄게 달라지는 변경 때만 ENGINE과 같게 올린다(그러면 예전 장면을 모두 다시 그린다)
SINCE = {"reveal": 4, "stream": 4, "move": 6}  # 나중에 생겼거나 그림이 달라진 효과 → 제대로 그릴 수 있는 엔진 번호
MAX_EFFECTS = 8
MAX_PATH = 40
MAX_ITEMS = 16
MAX_CUTS = 4
MAX_POINTS = 8
GLSL_MAX = 6000
GLSL_LOOP_MAX = 256  # 반복 횟수의 합(겹친 반복은 곱해서 센다)
SECONDS = (0.3, 20.0)
EASES = ("soft", "linear", "inout", "in", "out")


class RecipeError(ValueError):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__(" / ".join(self.problems))


def num(lo, hi, default, text):
    return {"kind": "num", "lo": lo, "hi": hi, "default": default, "text": text}


def rgb(default, text):
    return {"kind": "rgb", "default": default, "text": text}


def other(kind, text, default=None):
    return {"kind": kind, "default": default, "text": text}


# 모든 효과가 받는 값
COMMON = {
    "strength": num(0, 1, 0.6, "세기"),
    "speed": num(0.2, 3, 1.0, "빠르기(1=보통)"),
    "start": num(0, 1, 0.0, "시작 시점(장면 길이의 비율)"),
    "end": num(0, 1, 1.0, "끝 시점(장면 길이의 비율)"),
}
AREA = ("path", "polygon", "box", "color")
FLAT = ("polygon", "box", "color")

# 효과 표: need = 이 가운데 하나는 꼭 있어야 하는 자리, area = 쓸 수 있는 자리, params = 그 밖의 값
EFFECTS = {
    "flow": {"text": "길을 따라 앞으로만 흐르는 물. path의 첫 점이 상류, 마지막 점이 하류. 물을 가리는 돌·난간은 behind로",
             "need": ("path",), "area": AREA, "params": {
                 "foam": num(0, 1, 0.5, "흰 거품"),
                 "clear": num(0, 1, 0.5, "바닥이 비치는 정도"),
                 "tint": rgb([0.93, 0.98, 1.0], "물빛(곱하는 색)"),
                 "wet": num(0, 1, 0.4, "물가가 젖어 어두워지는 정도"),
                 "arrive": num(0, 1, 0.0, "물 앞머리가 끝까지 가는 데 걸리는 시간(장면 비율, 0=처음부터 흐름)"),
                 "style": {"kind": "enum", "options": ("auto", "stream", "trickle"), "default": "auto",
                           "text": "stream=넓은 물, trickle=가는 물줄기, auto=너비로 고름"}}},
    "fall": {"text": "떨어지는 물. path(위→아래)면 폭포·물줄기, box면 그 안에서 떨어지는 물발(color로 어두운 틈만 고를 수 있음)",
             "need": ("path", "box"), "area": AREA, "params": {
                 "foam": num(0, 1, 0.8, "흰 거품"),
                 "tint": rgb([0.92, 0.99, 1.05], "물빛"),
                 "splash": num(0, 1, 0.5, "끝에서 튀는 물")}},
    "rain": {"text": "화면에 내리는 비. 자리를 주면 그 바닥에 빗방울 물결이 생긴다",
             "need": (), "area": FLAT, "params": {"angle": num(-40, 40, 4, "기울기(도)")}},
    "ripple": {"text": "고인 물의 물결. from이 있으면 그 점에서 퍼지고, 없으면 잔물결",
               "need": FLAT, "area": FLAT, "params": {
                   "from": other("point", "물결이 퍼지는 점(없어도 됨)"),
                   "flat": num(1, 5, 2.2, "눌린 정도(바닥을 비스듬히 볼수록 크게)")}},
    "drip": {"text": "points에서 맺혔다 떨어지는 물방울",
             "need": (), "area": (), "params": {
                 "points": other("points", "방울이 맺히는 점 1~8개(꼭)"),
                 "fall": num(0.01, 0.9, 0.1, "떨어지는 거리(그림 높이 비율)"),
                 "every": num(0.3, 6, 1.2, "방울 사이 초"),
                 "size": num(0.002, 0.03, 0.005, "방울 크기(그림 폭 비율)")}},
    "steam": {"text": "피어오르는 김·연기", "need": FLAT, "area": FLAT, "params": {
        "tint": rgb([0.86, 0.87, 0.9], "색")}},
    "dust": {"text": "떠다니는 먼지·빛 알갱이", "need": (), "area": FLAT, "params": {
        "tint": rgb([1.0, 0.92, 0.8], "색"), "count": num(4, 40, 26, "개수")}},
    "glow": {"text": "빛나는 곳이 맥박치듯 밝아지고 번짐", "need": AREA, "area": AREA, "params": {
        "tint": rgb([1.0, 0.72, 0.35], "빛 색"), "pulse": num(0, 1, 0.5, "깜박이는 정도(0=일정)")}},
    "sweep": {"text": "빛이 표면을 훑고 지나감", "need": (), "area": AREA, "params": {
        "tint": rgb([1.0, 0.94, 0.84], "빛 색"), "angle": num(-180, 180, 0, "지나가는 방향(도, 0=왼→오, 90=위→아래)"),
        "times": num(1, 4, 1, "지나가는 횟수"), "wide": num(0.02, 0.6, 0.14, "빛 띠의 폭")}},
    "heat": {"text": "뜨거운 곳의 아지랑이(그림이 일렁임)", "need": FLAT, "area": FLAT, "params": {}},
    "frost": {"text": "서리·얼음이 번짐", "need": FLAT, "area": FLAT, "params": {
        "tint": rgb([0.86, 0.95, 1.0], "서리 색"), "from": other("point", "번지기 시작하는 점(없으면 가장자리부터)")}},
    "leaves": {"text": "나뭇잎·풀이 바람에 흔들림. 자리가 없으면 초록색만 골라 흔든다", "need": (), "area": FLAT, "params": {}},
    "split": {"text": "단면의 층이 위아래로 벌어짐", "need": (), "area": (), "params": {
        "cuts": other("cuts", "층 경계 1~4개(꼭). 각각 y 하나 또는 [[x,y],[x,y]] 비스듬한 선. 위에서 아래 순서"),
        "gap": num(0.005, 0.12, 0.04, "벌어지는 틈(그림 높이 비율)"),
        "stagger": num(0, 1, 0.5, "위층부터 차례로 벌어지는 정도"),
        "close": other("bool", "true면 벌어진 채 시작해 닫힘", False),
        "tint": rgb([1.0, 0.82, 0.5], "경계에 도는 빛 색")}},
    "lift": {"text": "한 부분(polygon·box)이 들려 떠오름. 빈자리는 주변으로 채움", "need": ("polygon", "box"),
             "area": ("polygon", "box"), "params": {
                 "by": other("offset", "옮기는 양 [x,y] -0.3~0.3", [0.0, -0.03]),
                 "scale": num(0.8, 1.3, 1.04, "커지는 배율"),
                 "shadow": num(0, 1, 0.5, "그림자")}},
    "grains": {"text": "그림 속 알갱이(자갈·아스팔트·곡물)가 path를 따라 굴러감", "need": ("path",), "area": ("path",), "params": {
        "pick": other("box", "알갱이 무늬를 오려 올 곳 [x0,y0,x1,y1](없으면 path 둘레)"),
        "count": num(4, 60, 36, "개수"),
        "size": num(0.003, 0.05, 0.012, "알갱이 반지름(그림 폭 비율)"),
        "hop": num(0, 1, 0.4, "통통 튀는 정도")}},
    "move": {"text": "차·배 같은 물체를 오려 path를 따라 옮김. path의 너비가 원근(가까우면 넓게)이 되어 크기·빠르기가 따라간다. "
                     "한 길의 물체는 모두 move 하나의 items에 담는다(차마다·차선마다 move를 만들지 말 것. 반대로 가는 차는 dir:-1). "
                     "바닥의 그림자와 전조등 빛은 알아서 따라가고 지워지니 box는 물체에 맞춘다. "
                     "path는 차선 하나가 아니라 길 한가운데를 따라 긋고, 너비는 길 양 끝까지로 한다. "
                     "위에서 본 길: 너비를 어디서나 같게, 굽은 길은 가운데를 따라 5~7점을 찍고 turn:true. "
                     "낮은 시점의 곧은 길: 먼 끝에서 가까운 끝까지 점 2~3개, 너비는 멀수록 좁게(차선이 모이는 점은 엔진이 찾아 맞춘다), turn은 false. "
                     "비스듬히 내려다본 굽은 길(S자·언덕길): 굽이를 따라 5~9점, 너비는 멀수록 좁게, turn은 false. "
                     "점 찍는 법: 높이(y)마다 도로의 왼쪽 끝 x와 오른쪽 끝 x를 눈금에서 읽어 [(왼쪽+오른쪽)/2, y, 오른쪽-왼쪽]으로 적는다. 물체의 자리를 이어 긋지 않는다. "
                     "그림의 1/4보다 큰 물체는 items에 넣지 않는다",
             "need": ("path",), "area": ("path",), "params": {
                 "items": other("items", "물체 1~16개(꼭). {\"box\":[x0,y0,x1,y1], \"dir\":1 또는 -1(path 거꾸로)}"),
                 "distance": num(0.05, 6, 1.0, "장면 동안 가는 거리(그 자리 path 너비의 배수). 차 길이의 2~3배는 가야 달리는 것으로 보인다: 길 전체 너비면 1~1.5"),
                 "turn": other("bool", "길이 굽으면 물체도 돌림(위에서 본 그림만 true)", False),
                 "road": other("bool", "가장자리를 벗어나면 안 되는 길 위를 달리는가. 도로의 차는 true(엔진이 도로를 찾아 그 안에서만 보낸다). "
                                       "배·비행기·컨베이어의 상자·주유소나 주차장 마당의 차처럼 벗어날 길이 없으면 false(적은 path와 distance 그대로 간다)")}},
    "reveal": {"text": "**뒤 그림이 있는 장면에서만.** 빛줄기가 지나가며 겉(앞 그림)이 걷히고 속(뒤 그림)이 드러난 채 남는다. 한 장면에 하나. "
                       "자리는 두 그림이 다른 곳을 넉넉히 감싸는 polygon(둘레는 엔진이 실제로 달라진 곳에 맞춰 다듬는다. 자리를 안 주면 달라진 곳 전부). "
                       "손·얼굴처럼 바뀌면 안 되는 것은 behind로 뺀다. strength는 빛줄기의 세기",
               "need": (), "area": ("polygon", "box"), "params": {
                   "at": other("span", "드러나는 [시작, 끝] 시각(장면 비율, 기본 [0.25,0.45])", [0.25, 0.45]),
                   "shape": {"kind": "enum", "options": ("wipe", "spread"), "default": "wipe",
                             "text": "wipe=비스듬한 선으로 훑기, spread=한 점(from)에서 퍼지기"},
                   "angle": num(-180, 180, 25, "선이 지나가는 방향(도, 0=왼→오, 90=위→아래)"),
                   "from": other("point", "spread가 퍼지기 시작하는 점(없으면 자리 한가운데)"),
                   "tint": rgb([1.0, 0.93, 0.8], "빛줄기 색")}},
    "stream": {"text": "관·호스·전선·틈 속을 정해진 길로 흐르는 것(물·기름·바람·전기). path는 상류→하류, 너비는 관 안쪽 폭. "
                       "color로 흐르는 것의 색만 고르면 관 벽은 가만히 있다. reveal로 드러난 속이면 뒤 그림에서 자리와 색을 읽는다(드러나기 전에는 안 보임). "
                       "열린 땅 위의 물은 flow",
               "need": ("path",), "area": AREA, "params": {
                   "fill_at": other("span", "비어 있던 길이 차오르는 [시작, 끝] 시각(장면 비율. 없으면 처음부터 차서 흐름)"),
                   "style": {"kind": "enum", "options": ("liquid", "air", "spark"), "default": "liquid",
                             "text": "liquid=물·기름, air=바람·가스, spark=전기·신호(빛 알갱이)"},
                   "tint": rgb([1.0, 0.95, 0.85], "빛나는 결·알갱이의 색(액체의 제 색은 그대로)"),
                   "light": num(0, 1, 0.4, "빛의 세기(결의 반짝임, 차오르는 앞머리, 알갱이)")}},
    "focus": {"text": "초점이 한 곳에서 다른 곳으로 옮겨 감", "need": (), "area": (), "params": {
        "from": other("point", "처음 또렷한 점(꼭)"), "to": other("point", "나중에 또렷한 점(꼭)")}},
}
REQUIRED = {"drip": ("points",), "split": ("cuts",), "move": ("items",), "focus": ("from", "to")}
ONCE = ("split", "focus", "reveal")  # 한 장면에 한 번만
NOT_WITH_REVEAL = ("split", "move", "lift")  # 앞 그림을 오리거나 벌리는 효과: 드러난 속과 어긋나고 사건이 겹친다
SPRITE_MAX = 3  # move + lift 효과 수

CAMERA = {
    "push": num(-0.3, 0.3, 0.08, "앞으로 다가가는 정도(가까운 것이 더 크게 다가옴, 음수면 물러남)"),
    "start": COMMON["start"], "end": COMMON["end"],
}


def _is_num(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:  # 실수로 바꿀 수 없을 만큼 큰 정수
        return False


def _clamp(value, lo, hi):
    return round(min(max(float(value), lo), hi), 4)


class _Check:
    def __init__(self):
        self.problems, self.warnings = [], []

    def bad(self, where, text):
        self.problems.append(f"{where}: {text}")

    def number(self, where, value, lo, hi, default):
        if value is None:
            return default
        if not _is_num(value):
            self.bad(where, "숫자여야 해요")
            return default
        if value < lo or value > hi:
            self.warnings.append(f"{where}: {value}는 {lo}~{hi} 밖이라 맞췄어요")
        return _clamp(value, lo, hi)

    def point(self, where, value, lo=0.0, hi=1.0):
        if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(_is_num(v) for v in value):
            self.bad(where, "[x, y] 두 숫자여야 해요")
            return None
        return [self.number(where, v, lo, hi, 0.0) for v in value]

    def points(self, where, value, least, most):
        if not isinstance(value, (list, tuple)) or not least <= len(value) <= most:
            self.bad(where, f"점 {least}~{most}개의 목록이어야 해요")
            return None
        out = [self.point(f"{where}[{i}]", v) for i, v in enumerate(value)]
        return None if None in out else out

    def path(self, where, value, width):
        """[x,y] 또는 [x,y,너비] 목록. 물이 화면 밖에서 들어오도록 -0.2~1.2까지 받는다."""
        if not isinstance(value, (list, tuple)) or not 2 <= len(value) <= MAX_PATH:
            self.bad(where, f"점 2~{MAX_PATH}개의 목록이어야 해요")
            return None
        width = self.number(f"{where} 너비(width)", width, 0.002, 0.8, 0.05)
        out = []
        for i, p in enumerate(value):
            if not isinstance(p, (list, tuple)) or len(p) not in (2, 3) or not all(_is_num(v) for v in p):
                self.bad(f"{where}[{i}]", "[x, y] 또는 [x, y, 너비]여야 해요")
                return None
            w = self.number(f"{where}[{i}] 너비", p[2], 0.002, 0.8, width) if len(p) == 3 else width
            spot = [_clamp(p[0], -0.2, 1.2), _clamp(p[1], -0.2, 1.2), w]
            if out and math.hypot(spot[0] - out[-1][0], spot[1] - out[-1][1]) < 0.002:
                continue  # 같은 점이 이어지면 방향을 알 수 없다
            out.append(spot)
        if len(out) < 2:
            self.bad(where, "서로 다른 점이 2개 이상이어야 해요")
            return None
        return out

    def box(self, where, value):
        if not isinstance(value, (list, tuple)) or len(value) != 4 or not all(_is_num(v) for v in value):
            self.bad(where, "[왼쪽, 위, 오른쪽, 아래] 네 숫자여야 해요")
            return None
        x0, y0, x1, y1 = (_clamp(v, 0, 1) for v in value)
        if x1 - x0 < 0.004 or y1 - y0 < 0.004:
            self.bad(where, "오른쪽·아래가 왼쪽·위보다 커야 해요(너비·높이로 적지 않았는지 확인)")
            return None
        return [x0, y0, x1, y1]

    def color(self, where, value):
        if not isinstance(value, dict) or not any(k in value for k in ("light", "hue", "sat")):
            self.bad(where, "light·hue·sat 가운데 하나 이상의 [낮음, 높음]이 있어야 해요")
            return None
        out = {}
        for key, top in (("light", 1), ("sat", 1), ("hue", 360)):
            pair = value.get(key)
            if pair is None:
                continue
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(_is_num(v) for v in pair):
                self.bad(f"{where}.{key}", f"[낮음, 높음] 두 숫자(0~{top})여야 해요")
                return None
            low, high = (_clamp(v, 0, top) for v in pair)
            if key != "hue" and low >= high:
                self.bad(f"{where}.{key}", "낮음이 높음보다 작아야 해요")
                return None
            out[key] = [low, high]  # hue는 350~20처럼 0을 넘어가도 된다
        out["soft"] = self.number(f"{where}.soft", value.get("soft"), 0.005, 0.5, 0.06)
        return out

    def rgb(self, where, value, default):
        if value is None:
            return list(default)
        if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(_is_num(v) for v in value):
            self.bad(where, "[빨강, 초록, 파랑] 0~1 세 숫자여야 해요")
            return list(default)
        return [self.number(where, v, 0, 1.2, 1.0) for v in value]

    def area(self, where, src, allowed):
        out = {}
        for key in allowed:
            value = src.get(key)
            if value is None:
                continue
            spot = f"{where}.{key}"
            if key == "path":
                found = self.path(spot, value, src.get("width"))
            elif key == "polygon":
                found = self.points(spot, value, 3, MAX_PATH)
            elif key == "box":
                found = self.box(spot, value)
            else:
                found = self.color(spot, value)
            if found is not None:
                out[key] = found
        return out

    def cuts(self, where, value):
        if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_CUTS:
            self.bad(where, f"경계 1~{MAX_CUTS}개의 목록이어야 해요")
            return None
        out = []
        for i, cut in enumerate(value):
            if _is_num(cut):
                y = _clamp(cut, 0, 1)
                out.append([[0.0, y], [1.0, y]])
                continue
            line = self.points(f"{where}[{i}]", cut, 2, 2)
            if line is None:
                return None
            if line[0][0] > line[1][0]:
                line.reverse()
            if line[1][0] - line[0][0] < 0.1:
                self.bad(f"{where}[{i}]", "왼쪽 점과 오른쪽 점이 더 떨어져야 해요")
                return None
            out.append(line)

        def at(line, x):
            (x0, y0), (x1, y1) = line
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        out.sort(key=lambda line: at(line, 0.5))
        if any(at(b, x) - at(a, x) < 0.01 for a, b in zip(out, out[1:]) for x in (0.0, 1.0)):
            self.bad(where, "경계끼리 겹치거나 너무 가까워요")
            return None
        return out

    def items(self, where, value):
        if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_ITEMS:
            self.bad(where, f"물체 1~{MAX_ITEMS}개의 목록이어야 해요")
            return None
        out = []
        for i, item in enumerate(value):
            if isinstance(item, (list, tuple)):
                item = {"box": item}
            if not isinstance(item, dict):
                self.bad(f"{where}[{i}]", "{\"box\": [왼쪽, 위, 오른쪽, 아래]}여야 해요")
                return None
            box = self.box(f"{where}[{i}].box", item.get("box"))
            if box is None:
                return None
            if (box[2] - box[0]) * (box[3] - box[1]) > 0.25:
                self.bad(f"{where}[{i}].box", "물체가 그림의 1/4보다 커요. 옮기지 말고 카메라를 움직이세요")
                return None
            out.append({"box": box, "dir": -1 if item.get("dir") in (-1, -1.0) else 1})
        return out

    def span(self, where, value):
        """[시작, 끝] 시각(장면 비율)."""
        out = self.point(where, value)
        if out is not None and out[1] - out[0] < 0.0499:  # 0.30-0.25는 0.05보다 조금 작게 나온다
            self.bad(where, "[시작, 끝]이고 끝이 0.05 이상 커야 해요")
            return None
        return out

    def param(self, where, spec, value):
        kind = spec["kind"]
        if kind == "num":
            return self.number(where, value, spec["lo"], spec["hi"], spec["default"])
        if kind == "rgb":
            return self.rgb(where, value, spec["default"])
        if value is None:
            default = spec["default"]
            return list(default) if isinstance(default, list) else default
        if kind == "enum":
            if value not in spec["options"]:
                self.bad(where, " · ".join(spec["options"]) + " 가운데 하나여야 해요")
                return spec["default"]
            return value
        if kind == "bool":
            if not isinstance(value, bool):
                self.bad(where, "true 또는 false여야 해요")
            return bool(value)
        if kind == "point":
            return self.point(where, value)
        if kind == "offset":
            return self.point(where, value, -0.3, 0.3)
        if kind == "points":
            return self.points(where, value, 1, MAX_POINTS)
        return getattr(self, kind)(where, value)  # box · cuts · items · span

    def effect(self, index, src):
        where = f"effects[{index}]"
        if not isinstance(src, dict):
            self.bad(where, "{\"type\": ...} 모양이어야 해요")
            return None
        kind = src.get("type")
        spec = EFFECTS.get(kind) if isinstance(kind, str) else None
        if spec is None:
            self.bad(where, f"모르는 효과 {str(kind)[:30]!r}. 쓸 수 있는 것: {', '.join(EFFECTS)}")
            return None
        where += f"({kind})"
        before = len(self.problems)
        if kind == "reveal":  # 드러난 뒤에는 끝까지 남는다. start·end로 적었으면 드러나는 때로 읽는다
            if src.get("at") is None and _is_num(src.get("start")) and _is_num(src.get("end")) and (src["start"], src["end"]) != (0, 1):
                src = {**src, "at": [src["start"], src["end"]]}
            src = {k: v for k, v in src.items() if k not in ("start", "end")}
        out = {"type": kind}
        for key, rule in {**COMMON, **spec["params"]}.items():
            value = self.param(f"{where}.{key}", rule, src.get(key))
            if value is not None:
                out[key] = value
        if out["end"] - out["start"] < 0.05:
            self.bad(where, "end가 start보다 0.05 이상 커야 해요")
        out.update(self.area(where, src, spec["area"]))
        if spec["need"] and not any(key in out for key in spec["need"]) and len(self.problems) == before:
            self.bad(where, f"자리가 없어요. {' · '.join(spec['need'])} 가운데 하나를 넣어 주세요")
        for key in REQUIRED.get(kind, ()):
            if key not in out and len(self.problems) == before:
                self.bad(where, f"{key}가 꼭 있어야 해요")
        known = {"type", "width", "note", "behind", *COMMON, *spec["params"], *spec["area"]}
        behind = src.get("behind")
        if behind is not None and spec["area"]:
            behind = behind if isinstance(behind, (list, tuple)) else [behind]
            if len(behind) > 4 or not all(isinstance(b, dict) for b in behind):
                self.bad(f"{where}.behind", "가리는 물체 자리 {color|polygon|box}를 4개까지 적어 주세요")
            else:
                parts = [self.area(f"{where}.behind[{i}]", b, FLAT) for i, b in enumerate(behind)]
                if not all(parts) and len(self.problems) == before:
                    self.bad(f"{where}.behind", "color · polygon · box 가운데 하나가 있어야 해요")
                out["behind"] = [p for p in parts if p]
        extra = sorted(str(k)[:30] for k in src if k not in known)
        if extra:
            self.warnings.append(f"{where}: 모르는 값은 쓰지 않아요({', '.join(extra)})")
        return out

    def camera(self, src):
        if src is None:
            src = {}
        if not isinstance(src, dict):
            self.bad("camera", "{push, pan, ...} 모양이어야 해요")
            src = {}
        out = {key: self.number(f"camera.{key}", src.get(key), r["lo"], r["hi"], r["default"]) for key, r in CAMERA.items()}
        out["pan"] = self.point("camera.pan", src.get("pan", [0, 0]), -0.15, 0.15) or [0.0, 0.0]
        out["focus"] = self.point("camera.focus", src.get("focus", [0.5, 0.5])) or [0.5, 0.5]
        zoom = src.get("zoom", [1, 1])
        out["zoom"] = self.point("camera.zoom", zoom, 1.0, 1.8) or [1.0, 1.0]
        out["ease"] = src.get("ease", "soft")
        if out["ease"] not in EASES:
            self.bad("camera.ease", " · ".join(EASES) + " 가운데 하나여야 해요")
            out["ease"] = "soft"
        if out["end"] - out["start"] < 0.05:
            self.bad("camera", "end가 start보다 0.05 이상 커야 해요(장면 길이의 비율)")
        return out


_TOKEN_BAN = {"while", "do", "goto", "discard", "uniform", "layout", "buffer", "shared", "struct", "subroutine", "main",
              "attribute", "varying", "precision", "switch", "asm", "sampler2D", "image2D"}
_FOR = re.compile(r"for\s*\(\s*int\s+([A-Za-z]\w*)\s*=\s*(\d{1,4})\s*;\s*([A-Za-z]\w*)\s*(<=|<)\s*(\d{1,4})\s*;\s*"
                  r"(?:([A-Za-z]\w*)\s*\+\+|\+\+\s*([A-Za-z]\w*)|([A-Za-z]\w*)\s*\+=\s*(\d{1,4}))\s*\)\s*")


def glsl_problems(code):
    """custom.glsl(함수 몸통) 검사. 문제 목록(없으면 빈 목록). 컴파일은 그리는 PC에서만 해 본다."""
    if not isinstance(code, str) or not code.strip():
        return ["custom.glsl: 코드가 비었어요"]
    if len(code) > GLSL_MAX:
        return [f"custom.glsl: {len(code)}자예요. {GLSL_MAX}자까지예요"]
    out = []
    bare = strip_comments(code)
    if "/*" in bare or "\\\n" in code:  # 닫히지 않은 주석, 줄 잇기(\)는 드라이버마다 다르게 읽는다
        out.append("custom.glsl: 닫히지 않은 /* 와 줄 끝의 \\는 쓸 수 없어요")
    strange = sorted({c for c in bare if not (c in "\n\t " or "!" <= c <= "~") or c in "#\\\"'`@$"})
    if strange:
        out.append("custom.glsl: 쓸 수 없는 글자 " + " ".join(repr(c) for c in strange[:5]))
    words = set(re.findall(r"[A-Za-z_]\w*", bare))
    banned = sorted(w for w in words if w in _TOKEN_BAN or w.startswith("gl_") or "__" in w or w.startswith("image"))
    if banned:
        out.append("custom.glsl: 쓸 수 없는 낱말 " + ", ".join(banned[:5]))
    stack = []
    pairs = {")": "(", "}": "{", "]": "["}
    closes = {}
    for i, c in enumerate(bare):
        if c in "({[":
            stack.append((c, i))
        elif c in pairs:
            if not stack or stack[-1][0] != pairs[c]:
                return out + ["custom.glsl: 괄호 짝이 맞지 않아요(함수 몸통만 써야 해요)"]
            closes[stack.pop()[1]] = i
    if stack:
        return out + ["custom.glsl: 괄호 짝이 맞지 않아요(함수 몸통만 써야 해요)"]
    loops = []  # (몸통 시작, 끝, 횟수)
    headers = []
    for found in re.finditer(r"\bfor\b", bare):
        match = _FOR.match(bare, found.start())
        name = match.group(1) if match else ""
        step = (match.group(6) or match.group(7) or match.group(8)) if match else ""
        if not match or match.group(3) != name or step != name or bare[match.end():match.end() + 1] != "{":
            out.append("custom.glsl: 반복은 for(int i=0;i<숫자;i++){...} 모양만 돼요(숫자는 상수)")
            continue
        size = int(match.group(9) or 1)
        span = int(match.group(5)) - int(match.group(2)) + (match.group(4) == "<=")
        if size < 1:
            out.append("custom.glsl: 반복이 끝나지 않아요")
            continue
        loops.append((match.end(), closes[match.end()], max(0, -(-span // size))))
        headers.append((found.start(), match.end(), name))
    rest = list(bare)
    for start, end, _ in headers:
        rest[start:end] = " " * (end - start)
    rest = "".join(rest)
    for (_, _, name), (start, end, _) in zip(headers, loops):
        body = rest[start:end]
        if re.search(rf"\b{name}\s*(=(?!=)|\+=|-=|\*=|/=|%=|<<=|>>=|&=|\|=|\^=|\+\+|--)|(\+\+|--)\s*{name}\b", body):
            out.append(f"custom.glsl: 반복 변수 {name}를 반복 안에서 바꿀 수 없어요")
    total = 0
    for start, _, count in loops:
        for outer, end, times in loops:
            if outer < start < end:
                count *= times
        total += count
    if total > GLSL_LOOP_MAX:
        out.append(f"custom.glsl: 반복이 모두 {total}번이에요. {GLSL_LOOP_MAX}번까지예요")
    return out


def _spread(effect):
    """move·lift가 옮기는 가장 큰 물체의 넓이(그림 비율)."""
    if effect["type"] == "move":
        boxes = [item["box"] for item in effect["items"]]
    elif effect.get("box"):
        boxes = [effect["box"]]
    else:
        xs, ys = zip(*effect["polygon"])
        boxes = [[min(xs), min(ys), max(xs), max(ys)]]
    return max((b[2] - b[0]) * (b[3] - b[1]) for b in boxes)


def strip_comments(code):
    """주석을 앞에서부터 한 번에 지운다(줄 번호는 그대로). GLSL이 읽는 순서와 같아야, 주석처럼 보이게 숨긴 코드가 드러난다."""
    return re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: " " + "\n" * m.group().count("\n"), code, flags=re.S)


def check(recipe):
    """(고친 레시피 또는 None, 고칠 점, 알림). 범위를 조금 벗어난 숫자는 맞추고 알림에 적는다."""
    c = _Check()
    if not isinstance(recipe, dict):
        return None, ["레시피가 JSON 객체가 아니에요"], []
    if recipe.get("version") != VERSION:
        c.bad("version", f"{VERSION}이어야 해요")
    out = {"version": VERSION, "camera": c.camera(recipe.get("camera")),
           "parallax": c.number("parallax", recipe.get("parallax"), 0, 1, 0.5)}
    effects = recipe.get("effects")
    if effects is None:
        effects = []
    if not isinstance(effects, (list, tuple)):
        c.bad("effects", "목록이어야 해요")
        effects = []
    if len(effects) > MAX_EFFECTS:
        c.bad("effects", f"{len(effects)}개예요. {MAX_EFFECTS}개까지예요")
        effects = effects[:MAX_EFFECTS]
    out["effects"] = [e for e in (c.effect(i, e) for i, e in enumerate(effects)) if e]
    kinds = [e["type"] for e in out["effects"]]
    for kind in ONCE:
        if kinds.count(kind) > 1:
            c.bad("effects", f"{kind}는 한 장면에 하나만 돼요")
    if "reveal" in kinds and any(kind in NOT_WITH_REVEAL for kind in kinds):
        c.warnings.append(f"reveal과 함께 쓸 수 없는 효과를 뺐어요({', '.join(k for k in NOT_WITH_REVEAL if k in kinds)})")
        out["effects"] = [e for e in out["effects"] if e["type"] not in NOT_WITH_REVEAL]
    lifted = [e for e in out["effects"] if e["type"] in ("move", "lift")]
    if len(lifted) > SPRITE_MAX:
        # 버리지 않고 큰 물체부터 남긴다. 한 효과 때문에 레시피를 통째로 다시 쓰게 하지 않는다
        small = sorted(lifted, key=_spread)[:-SPRITE_MAX]
        out["effects"] = [e for e in out["effects"] if not any(e is s for s in small)]
        c.warnings.append(f"move와 lift는 합쳐서 {SPRITE_MAX}개까지라 작은 것 {len(small)}개를 뺐어요. "
                          "같은 길의 물체는 move 하나의 items에 모두 담을 수 있어요")
    custom = recipe.get("custom")
    if custom is not None:
        code = custom.get("glsl") if isinstance(custom, dict) else None
        problems = glsl_problems(code)
        c.problems += problems
        if not problems:
            out["custom"] = {"glsl": code}
    note = recipe.get("note")
    out["note"] = note[:500] if isinstance(note, str) else ""
    extra = sorted(str(k)[:30] for k in recipe if k not in ("version", "camera", "parallax", "effects", "custom", "note"))
    if extra:
        c.warnings.append(f"모르는 값은 쓰지 않아요({', '.join(extra)})")
    return (None if c.problems else out), c.problems, c.warnings


def normalize(recipe):
    clean, problems, _ = check(recipe)
    if problems:
        raise RecipeError(problems)
    return clean


def needs_engine(recipe):
    """이 레시피를 그릴 수 있는 가장 낮은 엔진 번호. 처음부터 있던 효과뿐이면 0."""
    effects = (recipe or {}).get("effects") or []
    return max((SINCE.get(e.get("type"), 0) for e in effects if isinstance(e, dict)), default=0)


def recipe_hash(recipe):
    """정리한 레시피의 해시(16자). note는 그림에 영향이 없어 뺀다. 새 효과가 없는 레시피는 엔진이 올라가도 해시가 그대로다."""
    clean = {k: v for k, v in normalize(recipe).items() if k != "note"}
    text = json.dumps([str(max(int(LOOK), needs_engine(clean))), clean], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def frame_count(seconds, fps):
    if not _is_num(seconds) or not SECONDS[0] <= seconds <= SECONDS[1]:
        raise RecipeError([f"장면 초는 {SECONDS[0]}~{SECONDS[1]}이어야 해요"])
    return max(1, round(seconds * fps))


def fallback(push=0.08, parallax=0.5):
    """효과가 모두 안 될 때: 입체감과 카메라만."""
    return normalize({"version": VERSION, "camera": {"push": push}, "parallax": parallax, "effects": []})


CUSTOM_TEXT = """custom.glsl: 이 그림만의 움직임을 직접 짜는 GLSL 3.30 조각. 아래 함수의 { } 안 몸통만 쓴다(6000자까지).
  vec3 custom(vec3 c, vec2 s, vec2 q, float T, float t)
  c=지금까지의 색(0~1), s=그림 좌표 0~1, q=s를 1080폭 픽셀로 바꾼 좌표, T=초, t=장면 안 위치 0~1. 고친 c를 return 한다.
  쓸 수 있는 도우미: ns(vec2) 잡음, fbm(vec2) 겹친 잡음, rid(vec2) 능선 잡음, h1(vec2) 난수, ease(float), lum(s,흐림단계) 밝기, pic(s) 그림 색
  #·while·do 금지, 반복은 for(int i=0;i<상수;i++){...}만, 반복 횟수 합 256까지. 흐름은 되돌아오지 않게 한 방향(-T*속도)으로."""


def _hint(rule):
    if rule["kind"] == "num":
        return f"{rule['lo']}~{rule['hi']}, 기본 {rule['default']}"
    if rule["kind"] == "rgb":
        return "[r,g,b] 0~1"
    if rule["kind"] == "enum":
        return "|".join(rule["options"])
    return ""


def describe(skip=()):
    """Claude 지시문에 넣을 레시피 설명. 위 표에서 만든다. skip은 이번에 쓸 수 없어 알려 주지 않을 효과."""
    def line(name, rule):
        hint = _hint(rule)
        return f"{name}({rule['text']}{'; ' + hint if hint else ''})"
    rows = ["레시피 JSON: {\"version\":1, \"camera\":{...}, \"parallax\":0~1, \"effects\":[{\"type\":...}], \"custom\"?:{\"glsl\":...}, \"note\":\"...\"}",
            "좌표는 그림 기준 0~1(왼쪽 위 0,0). 너비는 그림 폭 기준 0~1.",
            "camera: " + ", ".join(line(k, r) for k, r in CAMERA.items())
            + ", pan([x,y] 장면 동안 옆으로 흐르는 양 -0.15~0.15), zoom([처음,끝] 확대 1~1.8), focus([x,y] 다가가는 점), ease("
            + "|".join(EASES) + ")",
            "parallax: 앞뒤가 따로 움직이는 입체감(0=평면, 1=강함).",
            "자리: path=[[x,y,너비],...] 길, polygon=[[x,y],...], box=[왼쪽,위,오른쪽,아래], "
            "color={\"light\":[낮음,높음],\"sat\":[..],\"hue\":[도,도],\"soft\":0.06}. 여러 개를 같이 쓰면 겹치는 곳만.",
            "behind: 효과를 가리는 앞쪽 물체의 자리 하나 또는 목록(예: 물 위로 나온 밝은 돌 {\"color\":{\"light\":[0.35,1]}}).",
            "모든 효과 공통: " + ", ".join(line(k, r) for k, r in COMMON.items()),
            f"effects(최대 {MAX_EFFECTS}개. move와 lift는 합쳐서 {SPRITE_MAX}개까지이고 넘으면 작은 것부터 빠진다):"]
    for name, spec in EFFECTS.items():
        if name in skip:
            continue
        area = "/".join(spec["area"])
        rows.append(f"- {name}: {spec['text']}." + (f" 자리: {area}{'' if spec['need'] else '(없어도 됨)'}." if area else "")
                    + (" 값: " + ", ".join(line(k, r) for k, r in spec["params"].items()) if spec["params"] else ""))
    return "\n".join([*rows, CUSTOM_TEXT])
