"""편집 효과(6단계 '추가', docs/tasks/clips.md '편집 효과').

요즘 숏폼 편집 앱에서 자주 쓰는 것 가운데 ffmpeg로 되는 것만: 박자 맞춤 컷, 영상 속도 변화, 전환 효과, 움직임(천천히 확대·펀치인),
낱말 강조 자막(가라오케식), 색감. 강도 묶음(담백·보통·강하게)으로 한 번에 고르고 효과마다 켜고 끈다.
4단계에서 '과장스럽다'고 한 흰 번쩍임·튀어나오는 큰 자막·글리치는 '강하게'에만 넣는다.

clips.effects(JSON)에는 사용자가 고른 값만 둔다: {"preset": "normal", "beat": false, "color": "warm"}처럼 묶음과 묶음에서 바꾼 것.
값이 없으면(예전 클립) 해설형은 '보통', 다른 스타일은 '끔'(예전 영상과 똑같이)이었다.
12-08(7단계 '추가 4', 사용자 "편집 효과가 뭔지 모르겠고 선택지가 다 별로"): 화면에서 효과 칸을 뺐다. 묶음(preset)이 저장되지 않은
클립은 모든 스타일이 '기본'(base): 박자 맞춤 컷(음악이 있고 목소리가 없을 때만) · 장면 넘김은 바로 컷 · 사진 아주 천천히 확대(3%) ·
속도 변화·가라오케·색감 없음. 묶음을 저장한 예전 클립은 저장값 그대로 그린다(API의 effects도 그대로 받는다).
자막 스타일(7단계, app/clips/captions.py)도 같은 JSON의 "caption"에 둔다(효과 묶음과 따로 바꾼다. 없으면 스타일 기본).
8단계(12-08, 블로그 조회수): 해설형 마지막 장면 끝 2초의 작은 '자세한 후기는 블로그에'를 "blog_tag"(true/false, 없으면 켬)로
켜고 끈다. 묶음·자막 스타일과 따로 바꾸고, 묶음을 바꿔도 남는다.
"""

from dataclasses import dataclass, replace

from app.clips import captions

PRESETS = ("light", "normal", "strong")
PRESET_LABELS = {"base": "기본", "off": "효과 없음", "light": "담백", "normal": "보통", "strong": "강하게"}
BASE = "base"  # 묶음을 저장하지 않은 클립(7단계부터 화면에서 고르지 않는다)
TOGGLES = ("beat", "speed", "transitions", "motion", "karaoke")
COLORS = ("none", "warm", "clean", "film")
COLOR_LABELS = {"none": "없음", "warm": "따뜻하게", "clean": "깨끗하게", "film": "필름 느낌"}

# 묶음마다 켜지는 효과(사용자가 '자세히'에서 하나씩 바꿀 수 있다)
_DEFAULTS = {
    "base": dict(beat=True, speed=False, transitions=False, motion=True, karaoke=False),
    "off": dict(beat=False, speed=False, transitions=False, motion=True, karaoke=False),
    "light": dict(beat=True, speed=False, transitions=True, motion=True, karaoke=False),
    "normal": dict(beat=True, speed=True, transitions=True, motion=True, karaoke=True),
    "strong": dict(beat=True, speed=True, transitions=True, motion=True, karaoke=True),
}

# 사진 천천히 확대(해설형 Ken Burns) 정도. 움직임을 끄면 1.0(멈춤)
ZOOM = {"base": 1.03, "off": 1.05, "light": 1.03, "normal": 1.06, "strong": 1.10}
TRANSITION_SECONDS = {"light": 0.2, "normal": 0.25, "strong": 0.2}
# 장면 들어올 때 쓰는 전환을 차례로 돌려 쓴다. cut은 전환 없음
_TRANSITIONS = {
    "light": ("cut", "cut", "slideleft"),
    "normal": ("slideleft", "zoomin", "slideup", "zoomin"),
    "strong": ("whip", "glitch", "zoomin", "flash", "slideleft", "glitch"),
}


@dataclass(frozen=True)
class Effects:
    preset: str = "off"  # base | off | light | normal | strong (render.Look 기본은 off = 효과 없는 예전 영상)
    beat: bool = False
    speed: bool = False
    transitions: bool = False
    motion: bool = True
    karaoke: bool = False
    color: str = "none"
    caption: str = ""  # 자막 스타일 키(captions.KEYS, 고르기가 없는 스타일은 빈 값)
    blog_tag: bool = True  # 해설형 마지막 장면 끝의 작은 블로그 안내(8단계)

    @property
    def pop(self) -> bool:
        """튀어나오는 자막은 '강하게'에서 낱말 강조를 켰을 때만."""
        return self.preset == "strong" and self.karaoke

    @property
    def punch(self) -> bool:
        """펀치인(장면 시작에 살짝 당겼다 풀기)은 '강하게'에서 움직임을 켰을 때만."""
        return self.preset == "strong" and self.motion

    @property
    def zoom(self) -> float:
        return ZOOM.get(self.preset, 1.05) if self.motion else 1.0

    def as_dict(self) -> dict:
        return {"preset": self.preset, **{key: getattr(self, key) for key in TOGGLES}, "color": self.color,
                "caption": self.caption, "blog_tag": self.blog_tag}


def default_preset(style: str) -> str:
    """묶음을 저장하지 않은 클립: 스타일과 상관없이 '기본'(7단계)."""
    return BASE


def resolve(raw: dict | None, style: str) -> Effects:
    """저장된 값(없으면 스타일 기본) → Effects. 모르는 값은 버린다."""
    raw = raw if isinstance(raw, dict) else {}
    preset = raw.get("preset") if raw.get("preset") in (*PRESETS, "off") else default_preset(style)
    values = dict(_DEFAULTS[preset])
    for key in TOGGLES:
        if isinstance(raw.get(key), bool):
            values[key] = raw[key]
    color = raw.get("color") if raw.get("color") in COLORS else "none"
    blog_tag = raw["blog_tag"] if isinstance(raw.get("blog_tag"), bool) else True
    return Effects(preset=preset, color=color, caption=captions.resolve_key(raw.get("caption"), style),
                   blog_tag=blog_tag, **values)


def stored(preset: str, overrides: dict, color: str, caption: str | None = None, blog_tag: bool | None = None) -> dict:
    """저장할 값: 묶음, 묶음 기본과 다른 효과, 색감(기본 없음이면 뺌), 자막 스타일(고른 것만), 블로그 안내(바꾼 적 있으면)."""
    values = {"preset": preset}
    base = _DEFAULTS[preset]
    for key in TOGGLES:
        if key in overrides and isinstance(overrides[key], bool) and overrides[key] != base[key]:
            values[key] = overrides[key]
    if color != "none":
        values["color"] = color
    if caption:
        values["caption"] = captions.ALIASES.get(caption, caption)
    if isinstance(blog_tag, bool):
        values["blog_tag"] = blog_tag
    return values


def transition_for(fx: Effects, index: int, count: int) -> tuple[str, float] | None:
    """index번째 장면이 들어올 때의 전환(종류, 초). 첫 장면은 없음."""
    if not fx.transitions or index == 0 or fx.preset not in _TRANSITIONS:
        return None
    kinds = _TRANSITIONS[fx.preset]
    kind = "slideleft" if index == count - 1 and fx.preset == "light" else kinds[(index - 1) % len(kinds)]
    return None if kind == "cut" else (kind, TRANSITION_SECONDS[fx.preset])


def color_filter(color: str) -> str:
    """색감 필터(ffmpeg). 없으면 빈 글자."""
    return {
        "warm": "colorbalance=rs=0.06:gs=0.02:bs=-0.07:rm=0.04:bm=-0.04,eq=saturation=1.08",
        "clean": "eq=contrast=1.05:brightness=0.02:saturation=1.06,unsharp=5:5:0.4",
        "film": "curves=r='0/0.04 1/0.96':g='0/0.03 1/0.95':b='0/0.06 1/0.92',eq=saturation=0.9,"
                "noise=c0s=7:allf=t,vignette=PI/5",
    }.get(color, "")


def with_effects(look, fx: Effects):
    """Look에 효과를 얹는다(render.Look을 직접 부르지 않아 순환 import가 없다)."""
    return replace(look, effects=fx)
