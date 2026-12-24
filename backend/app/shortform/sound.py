"""숏폼 소리(이슈 #147): 효과음과 잔잔한 배경음을 numpy로 만들고, 목소리와 섞어 영상에 넣는다. 바깥 음원 파일은 쓰지 않는다.

- 만들기: EFFECTS(효과음)·BEDS(배경음) 표에 있는 이름만 있다. 모두 float32 모노 48kHz이고 앞뒤가 0에서 시작·끝난다(툭 끊기지 않게).
- 자리: 어느 장면 몇 초에 무엇을 넣을지는 Claude가 표의 이름으로만 고른다(app/ai/sound.py). 실패하면 배경음 + 장면 넘어감 소리만
  (fallback_plan). 고른 시각은 화면의 순간(레시피의 드러남·흐름·물결)과 말의 낱말 시각에 맞춘다(place).
- 섞기(mix): 목소리가 나오는 동안 배경음과 효과음을 낮춘다(duck_curve). 전체 크기는 ffmpeg로 재서 약 -14 LUFS, 봉우리는 -2dB 밑.
- 영상에 넣기(into_video): 화면은 그대로 복사하고 소리만 갈아 끼운다. 그래서 소리를 바꿀 때 장면을 다시 그리지 않는다.
- 소리는 덤이다: 무엇이 잘못돼도 영상은 목소리만으로 완성된다(부르는 쪽 render.add_sound가 지킨다).
메모리: 60초 한 줄이 12MB(float32). 효과음은 하나씩 만들어 더하고 버린다.
"""

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.clips import render as clip_render
from app.config import get_settings

logger = logging.getLogger("worker")

RATE = 48000
LOUDNESS = -14.0  # 전체 크기(LUFS): 쇼츠·릴스가 맞추는 값
PEAK_DB = -2.0  # 봉우리 상한(AAC로 바뀌며 조금 튀어도 0dB를 넘지 않게)
BOOST_MAX_DB = 12.0  # 목소리도 배경음도 없이 효과음 몇 개뿐이면 끝없이 키우지 않는다
FADE_OUT = 1.2
FADE_EDGE = 0.004  # 모든 효과음 앞뒤의 가장 짧은 서서히(초)

OPTION_KEY = "sound"  # shortforms.options 안의 자리
BED_AUTO, BED_NONE = "auto", "none"
VOLUMES = {"small": 0.6, "normal": 1.0, "big": 1.5}
VOLUME_NAMES = {"small": "작게", "normal": "보통", "big": "크게"}
LEVELS = {"soft": 0.55, "normal": 0.8, "strong": 1.0}

BED_RMS = 0.045  # 말이 없을 때 배경음 크기(목소리 평균은 0.15쯤)
BED_DUCK, EFFECT_DUCK = 0.38, 0.6  # 말하는 동안 곱하는 값(약 -8dB, -4dB)
DUCK_HOP = 0.02
DUCK_BEFORE, DUCK_AFTER = 0.10, 0.28  # 말 앞뒤로 미리 낮추고 늦게 올린다(초)


# ---------- 재료 ----------

def _rng(name: str, seed: int = 0) -> np.random.Generator:
    return np.random.default_rng([sum(name.encode()), seed])  # 같은 편을 다시 만들면 같은 소리가 난다


def _band(x: np.ndarray, low: float, high: float) -> np.ndarray:
    spectrum = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / RATE) + 1e-6
    return np.fft.irfft(spectrum / np.sqrt((1 + (low / f) ** 4) * (1 + (f / high) ** 4)), len(x))


def _noise(rng, count: int, low: float, high: float) -> np.ndarray:
    made = _band(rng.normal(size=count), low, high)
    return made / (np.sqrt(np.mean(made ** 2)) + 1e-9)


def _env(count: int, attack: float, release: float) -> np.ndarray:
    made = np.ones(count)
    a, r = min(count, int(attack * RATE)), min(count, int(release * RATE))
    if a:
        made[:a] *= np.linspace(0, 1, a)
    if r:
        made[-r:] *= np.linspace(1, 0, r) ** 1.5
    return made


def _wander(rng, count: int, step: float, low: float, high: float) -> np.ndarray:
    """천천히 오르내리는 세기(step초마다 새 값)."""
    marks = np.arange(0, count + int(step * RATE) + 1, max(1, int(step * RATE)))
    return np.interp(np.arange(count), marks, rng.uniform(low, high, len(marks)))


def _t(seconds: float) -> np.ndarray:
    return np.arange(max(1, int(seconds * RATE))) / RATE


def _add(base: np.ndarray, at: float, sound: np.ndarray, gain: float = 1.0) -> None:
    """base의 at초부터 더한다. 앞(음수 시각)과 뒤로 넘치는 부분은 자른다."""
    start = int(round(at * RATE))
    skip = max(0, -start)
    start = max(0, start)
    count = min(len(sound) - skip, len(base) - start)
    if count > 0:
        base[start:start + count] += (sound[skip:skip + count] * gain).astype(base.dtype)


# ---------- 효과음 ----------

def _liquid(seconds, rng, tone=1.0, bubbles=16, low=180, high=1100):
    count = len(_t(seconds))
    made = _noise(rng, count, low * tone, high * tone) * _wander(rng, count, 0.07, 0.6, 1.0) * 0.5
    for _ in range(int(seconds * bubbles)):
        q = _t(rng.uniform(0.03, 0.09))
        f0 = rng.uniform(260, 800) * tone
        _add(made, rng.uniform(0, max(0.01, seconds - 0.1)),
             np.sin(2 * np.pi * (f0 * q + f0 * 5 * q * q)) * np.exp(-q * 45) * _env(len(q), 0.002, 0.01), rng.uniform(0.3, 1.0))
    return made


def _flow(seconds, rng):
    return _liquid(seconds, rng) * _env(len(_t(seconds)), 0.15, 0.3)


def _bubble(seconds, rng):
    made = np.zeros(len(_t(seconds)))
    at = 0.0
    while at < seconds - 0.08:
        q = _t(rng.uniform(0.05, 0.12))
        f0 = rng.uniform(140, 420)
        _add(made, at, np.sin(2 * np.pi * (f0 * q + f0 * 4 * q * q)) * np.exp(-q * 26) * _env(len(q), 0.004, 0.02),
             rng.uniform(0.4, 1.0))
        at += rng.uniform(0.03, 0.13)
    return made * _env(len(made), 0.08, 0.25)


def _suck(seconds, rng):
    q = _t(seconds)
    rise = np.linspace(0.45, 1.0, len(q))
    return _noise(rng, len(q), 1500, 5200) * rise * (1 + 0.25 * np.sin(q * 9)) * _env(len(q), 0.3, 0.2)


def _click(seconds, rng):
    q = _t(seconds)
    made = (np.sin(2 * np.pi * 170 * q) * np.exp(-q * 38) * 0.9 + _noise(rng, len(q), 1500, 7000) * np.exp(-q * 160) * 0.5
            + np.sin(2 * np.pi * 2300 * q) * np.exp(-q * 90) * 0.25)
    return made * _env(len(q), 0.001, 0.03)


def _switch(seconds, rng):
    made = np.zeros(len(_t(seconds)))
    for at, tone, gain in ((0.0, 1900, 0.7), (0.055, 1250, 1.0)):
        q = _t(0.07)
        _add(made, at, (np.sin(2 * np.pi * tone * q) * 0.5 + _noise(rng, len(q), 2200, 9000) * 0.4) * np.exp(-q * 120)
             * _env(len(q), 0.001, 0.02), gain)
    return made


def _whoosh(seconds, rng):
    count = len(_t(seconds))
    low, high = _noise(rng, count, 300, 1200), _noise(rng, count, 1200, 3800)
    up = np.linspace(0, 1, count)
    return (low * (1 - up * 0.5) + high * up * 0.6) * np.sin(np.pi * up) ** 2


def _drop(seconds, rng):
    q = _t(seconds)
    f0, f1 = 130.0, 44.0
    phase = f0 * q + (f1 - f0) * q * q / (2 * seconds)
    tone = np.sin(2 * np.pi * phase) + 0.25 * np.sin(4 * np.pi * phase)
    return np.tanh(2.2 * tone) * _env(len(q), 0.06, seconds * 0.5)  # 배음을 더해 작은 휴대폰 스피커에서도 들린다


def _boom(seconds, rng):
    q = _t(seconds)
    return (np.tanh(2.6 * np.sin(2 * np.pi * (52 * q + 9 * (1 - np.exp(-q * 14))))) * np.exp(-q * 3.6)
            + _noise(rng, len(q), 60, 420) * np.exp(-q * 16) * 0.3) * _env(len(q), 0.004, 0.2)


def _wind(seconds, rng):
    count = len(_t(seconds))
    gust = _wander(rng, count, 0.6, 0.35, 1.0)
    return (_noise(rng, count, 180, 700) + 0.35 * _noise(rng, count, 700, 2200) * gust) * gust * _env(count, 0.35, 0.5)


def _fire(seconds, rng):
    count = len(_t(seconds))
    made = _noise(rng, count, 90, 520) * _wander(rng, count, 0.12, 0.45, 1.0) * 0.5
    for _ in range(int(seconds * 11)):
        q = _t(rng.uniform(0.004, 0.016))
        _add(made, rng.uniform(0, max(0.01, seconds - 0.03)), _noise(rng, len(q), 1800, 8000) * _env(len(q), 0.001, 0.003),
             rng.uniform(0.2, 0.9))
    return made * _env(count, 0.2, 0.35)


def _paper(seconds, rng):
    count = len(_t(seconds))
    rub = np.clip(_wander(rng, count, 0.035, -0.5, 1.0), 0, None)
    return _noise(rng, count, 1700, 7600) * rub * np.sin(np.pi * np.linspace(0, 1, count)) ** 0.7


def _drip(seconds, rng):
    q = _t(seconds)
    return (np.sin(2 * np.pi * (620 * q + 2600 * q * q)) * np.exp(-q * 24)
            + 0.35 * np.sin(2 * np.pi * 1450 * q) * np.exp(-q * 40)) * _env(len(q), 0.003, 0.05)


def _spark(seconds, rng):
    q = _t(seconds)
    made = np.zeros(len(q))
    for index, tone in enumerate((1319, 1760, 2637)):
        r = q[: max(1, len(q) - int(index * 0.055 * RATE))]
        _add(made, index * 0.055, (np.sin(2 * np.pi * tone * r) + 0.25 * np.sin(4.02 * np.pi * tone * r)) * np.exp(-r * 6.5)
             * _env(len(r), 0.004, 0.08), 0.8)
    return made


def _hum(seconds, rng):
    q = _t(seconds)
    beat = 1 + 0.12 * np.sin(2 * np.pi * 7.5 * q)
    return (np.sin(2 * np.pi * 58 * q) + 0.5 * np.sin(2 * np.pi * 116.4 * q) + 0.4 * np.sin(2 * np.pi * 232 * q)
            + 0.2 * np.sin(2 * np.pi * 349 * q)
            + _noise(rng, len(q), 120, 520) * 0.12) * beat * _env(len(q), 0.25, 0.35)


@dataclass(frozen=True)
class Effect:
    text: str  # 화면·지시문에 쓰는 우리말
    make: object
    seconds: float  # 보통 길이
    longest: float  # 이보다 길게 늘이지 않는다(짧은 소리는 seconds와 같다 = 늘이지 않음)
    level: float  # 다른 소리와 견준 크기(봉우리 1로 맞춘 뒤 곱한다)
    hit: float = 0.0  # 소리의 '맞는 순간'이 시작에서 몇 초 뒤인가(휙은 한가운데가 화면 바뀌는 때에 온다)


EFFECTS: dict[str, Effect] = {
    "flow": Effect("액체가 흐름(물·기름)", _flow, 2.0, 6.0, 0.30),
    "bubble": Effect("부글부글 끓거나 거품이 올라옴", _bubble, 1.6, 5.0, 0.34),
    "suck": Effect("공기가 빨려 들어감", _suck, 1.4, 4.0, 0.16),
    "click": Effect("탁(걸쇠·부품이 걸리거나 닫힘)", _click, 0.22, 0.22, 0.62),
    "switch": Effect("딸깍(스위치·버튼)", _switch, 0.14, 0.14, 0.42),
    "whoosh": Effect("휙(장면이 넘어감·속이 드러남·빠르게 지나감)", _whoosh, 0.5, 1.2, 0.20, hit=0.27),
    "drop": Effect("낮게 떨어지는 소리(힘이 빠짐·실패·멈춤)", _drop, 1.4, 2.2, 0.34),
    "boom": Effect("묵직하게 쿵(크기·무게를 보여 줄 때)", _boom, 1.1, 1.1, 0.50),
    "wind": Effect("바람이 붊", _wind, 2.4, 6.0, 0.22),
    "fire": Effect("불이 타거나 불꽃이 튐", _fire, 2.0, 6.0, 0.32),
    "paper": Effect("종이·포장이 바스락거림", _paper, 0.7, 1.6, 0.30),
    "drip": Effect("물방울이 똑", _drip, 0.3, 0.3, 0.42),
    "spark": Effect("반짝(핵심이 밝아짐·정답)", _spark, 0.9, 0.9, 0.22),
    "hum": Effect("기계·전기가 웅 하고 돎", _hum, 2.0, 6.0, 0.24),
}
TRANSITION = "whoosh"


def effect(name: str, seconds: float | None = None, seed: int = 0) -> np.ndarray:
    """효과음 하나(봉우리 1). seconds는 늘일 수 있는 소리에만 듣고, 표의 가장 긴 길이까지만."""
    rule = EFFECTS[name]
    length = rule.seconds if not seconds or rule.longest <= rule.seconds else min(max(float(seconds), 0.3), rule.longest)
    made = np.asarray(rule.make(length, _rng(name, seed)), dtype=np.float64)
    made *= _env(len(made), FADE_EDGE if rule.hit else 0.001, FADE_EDGE)
    return (made / (np.abs(made).max() + 1e-9)).astype(np.float32)


# ---------- 배경음 ----------

def _hz(note: float) -> float:
    return 440 * 2 ** ((note - 69) / 12)


def _pad(notes, seconds, attack, release):
    q = _t(seconds)
    made = np.zeros(len(q))
    for note in notes:
        made += np.sin(2 * np.pi * _hz(note) * q) + 0.4 * np.sin(2 * np.pi * _hz(note) * 1.004 * q)
    return made * _env(len(q), attack, release) / len(notes)


def _pluck(note, seconds=0.5, decay=9.0):
    q = _t(seconds)
    return (np.sin(2 * np.pi * _hz(note) * q) + 0.3 * np.sin(4 * np.pi * _hz(note) * q)) * np.exp(-q * decay) \
        * _env(len(q), 0.004, 0.05)


def _calm_bar(chord, bar):
    made = np.zeros(len(_t(bar + 0.5)))
    _add(made, 0, _pad(chord, bar + 0.5, 0.5, 0.7), 0.9)
    for i, pick in enumerate((0, 2, 1, 2, 0, 2, 1, 2)):
        _add(made, i * bar / 8, _pluck(chord[pick] + 12), 0.42)
    return made


def _bright_bar(chord, bar):
    made = np.zeros(len(_t(bar + 0.5)))
    _add(made, 0, _pad(chord, bar + 0.4, 0.25, 0.5), 0.5)
    _add(made, 0, _pluck(chord[0] - 12, 0.7, 5), 0.55)
    _add(made, bar / 2, _pluck(chord[0] - 12, 0.7, 5), 0.4)
    for i, pick in enumerate((0, 1, 2, 1, 2, 0, 2, 1)):
        if i not in (3,):
            _add(made, i * bar / 8, _pluck(chord[pick] + 12, 0.4, 13), 0.55 if i % 2 == 0 else 0.4)
    return made


def _tense_bar(chord, bar):
    made = np.zeros(len(_t(bar + 0.8)))
    _add(made, 0, _pad((chord[0] - 12, chord[0], chord[1]), bar + 0.8, 0.8, 0.9), 1.0)
    for i in range(4):
        _add(made, i * bar / 4, _pluck(chord[0] - 12, 0.45, 8), 0.7 if i == 0 else 0.4)
    _add(made, bar * 0.625, _pluck(chord[2] + 12, 0.8, 5), 0.22)
    return made


@dataclass(frozen=True)
class Bed:
    text: str
    make: object
    bar: float
    chords: tuple


BEDS: dict[str, Bed] = {
    "bright": Bed("밝음", _bright_bar, 1.92, ((60, 64, 67), (55, 59, 62), (57, 60, 64), (53, 57, 60))),
    "calm": Bed("차분", _calm_bar, 2.4, ((57, 60, 64), (53, 57, 60), (48, 55, 64), (55, 59, 62))),
    "tense": Bed("긴장", _tense_bar, 2.8, ((50, 53, 57), (50, 53, 58), (48, 51, 55), (50, 53, 57))),
}


def bed(name: str, seconds: float) -> np.ndarray:
    """배경음 한 편(평균 크기 BED_RMS). 네 마디를 겹쳐 이어 도돌이하고 끝 FADE_OUT초는 서서히 줄인다."""
    rule = BEDS[name]
    made = np.zeros(max(1, int(round(seconds * RATE))), dtype=np.float32)
    bars = [rule.make(chord, rule.bar) for chord in rule.chords]
    for index in range(int(seconds / rule.bar) + 1):
        _add(made, index * rule.bar, bars[index % len(bars)])
    made *= BED_RMS / (float(np.sqrt(np.mean(made ** 2))) + 1e-9)
    tail = min(len(made), int(FADE_OUT * RATE))
    made[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
    return made


# ---------- 자리 잡기 ----------

@dataclass(frozen=True)
class Moment:
    """화면에서 무슨 일이 일어나는 때(영상 처음부터의 초)."""

    at: float
    text: str
    end: float = 0.0


@dataclass
class SceneTime:
    n: int
    start: float
    seconds: float
    text: str = ""
    visual: str = ""
    moments: list = field(default_factory=list)  # Moment
    words: list = field(default_factory=list)  # (글자, 초): 목소리의 낱말 시각(없으면 자막 시각)


@dataclass(frozen=True)
class Placed:
    name: str
    at: float  # 맞는 순간(영상 처음부터의 초)
    gain: float
    seconds: float = 0.0
    scene: int = 0


# 레시피 효과 → 화면에서 일어나는 일(우리말)과 시작·끝을 읽는 자리
_MOMENT_TEXT = {
    "reveal": ("겉이 걷히고 속이 드러남", "at"), "stream": ("관 속을 액체·공기가 차올라 흐름", "fill_at"),
    "flow": ("물이 흐름", ""), "fall": ("물이 떨어짐", ""), "rain": ("비가 내림", ""), "ripple": ("물결이 퍼짐", ""),
    "drip": ("물방울이 떨어짐", ""), "steam": ("김·연기가 오름", ""), "split": ("층이 벌어짐", ""), "lift": ("부품이 들려 떠오름", ""),
    "grains": ("알갱이가 굴러감", ""), "move": ("물체가 움직여 감", ""), "glow": ("밝게 빛남", ""), "heat": ("뜨거운 아지랑이", ""),
    "frost": ("얼음이 번짐", ""), "sweep": ("빛이 훑고 지나감", ""),
}


def recipe_moments(recipe: dict | None, start: float, seconds: float) -> list[Moment]:
    """움직임 레시피에서 화면의 순간들(영상 처음부터의 초, 시간 순). 읽을 수 없는 값은 건너뛴다."""
    found = []
    for item in (recipe or {}).get("effects") or []:
        if not isinstance(item, dict):
            continue
        text, key = _MOMENT_TEXT.get(str(item.get("type") or ""), ("", ""))
        if not text:
            continue
        span = item.get(key) if key else None
        try:
            begin, end = (float(span[0]), float(span[1])) if span else (float(item.get("start") or 0), float(item.get("end") or 1))
        except (TypeError, ValueError, IndexError):
            continue
        if 0 <= begin < 1:
            found.append(Moment(round(start + begin * seconds, 2), text, round(start + min(1.0, max(begin, end)) * seconds, 2)))
    return sorted(found, key=lambda one: one.at)


SNAP_MOMENT, SNAP_WORD = 0.4, 0.15  # 화면의 순간·낱말 시작이 이만큼 가까우면 거기에 맞춘다(초)
TRANSITION_LEVEL = 0.6


def _snap(scene: SceneTime, at: float) -> float:
    """화면의 순간이 먼저, 없으면 낱말 시작."""
    for times, reach in (([m.at for m in scene.moments] + [scene.start], SNAP_MOMENT), ([w[1] for w in scene.words], SNAP_WORD)):
        near = min(times, key=lambda one: abs(one - at), default=None)
        if near is not None and abs(near - at) <= reach:
            return near
    return at


def place(plan: dict, scenes: list[SceneTime]) -> list[Placed]:
    """계획(장면 번호·장면 안 초·이름·세기) → 영상 처음부터의 자리. 모르는 이름·장면은 버린다."""
    by_no = {scene.n: scene for scene in scenes}
    total = scenes[-1].start + scenes[-1].seconds if scenes else 0.0
    found = []
    for item in plan.get("sounds") or []:
        scene, rule = by_no.get(item.get("scene")), EFFECTS.get(item.get("name"))
        if scene is None or rule is None:
            continue
        at = _snap(scene, scene.start + min(max(0.0, float(item.get("at") or 0)), max(0.0, scene.seconds - 0.1)))
        length = min(float(item.get("seconds") or rule.seconds), rule.longest, max(0.3, total - at))
        found.append(Placed(item["name"], round(at, 3), rule.level * LEVELS.get(item.get("level"), LEVELS["normal"]),
                            round(length, 2) if rule.longest > rule.seconds else 0.0, scene.n))
    return sorted(found, key=lambda one: one.at)


def fallback_plan(scenes: list[SceneTime]) -> dict:
    """소리 자리를 정하지 못했을 때: 차분한 배경음 + 장면 넘어감 소리만."""
    return {"bed": "calm", "sounds": [{"scene": scene.n, "at": 0.0, "name": TRANSITION, "level": "soft"} for scene in scenes[1:]]}


# ---------- 섞기 ----------

def duck_curve(voice: np.ndarray) -> np.ndarray:
    """말하는 정도 0~1(DUCK_HOP초마다). 말 앞 DUCK_BEFORE초부터 오르고 말 뒤 DUCK_AFTER초에 걸쳐 내려간다."""
    hop = int(DUCK_HOP * RATE)
    count = max(1, -(-len(voice) // hop))
    level = np.array([float(np.sqrt(np.mean(np.square(voice[i * hop:(i + 1) * hop], dtype=np.float64)))) for i in range(count)])
    loud = float(np.percentile(level, 95)) if count else 0.0
    if loud < 1e-3:
        return np.zeros(count, dtype=np.float32)
    talking = (level > loud * 0.12).astype(np.float32)
    before, after = round(DUCK_BEFORE / DUCK_HOP), round(DUCK_AFTER / DUCK_HOP)
    wide = np.zeros(count, dtype=np.float32)
    for index in np.flatnonzero(talking):
        wide[max(0, index - before):index + after // 2 + 1] = 1.0
    size = max(3, before)
    smooth = np.convolve(np.pad(wide, size, mode="edge"), np.ones(size, dtype=np.float32) / size, mode="same")[size:-size]
    return np.maximum(smooth[:count], talking)


def _duck(track: np.ndarray, curve: np.ndarray, low: float) -> None:
    hop = int(DUCK_HOP * RATE)
    for index in range(0, len(track), RATE):  # 1초씩: 긴 배열을 하나 더 만들지 않는다
        part = track[index:index + RATE]
        talk = np.interp(np.arange(index, index + len(part)) / hop, np.arange(len(curve)) + 0.5, curve, right=0.0)
        part *= (1 - (1 - low) * talk).astype(np.float32)


def mix(total: float, placed: list[Placed], bed_name: str, volume: float = 1.0, voice: np.ndarray | None = None) -> np.ndarray:
    """목소리 + 배경음 + 효과음(모노 float32, 길이 total초). volume은 배경음·효과음에만 듣는다."""
    count = max(1, int(round(total * RATE)))
    made = np.zeros(count, dtype=np.float32)
    for index, item in enumerate(placed):
        rule = EFFECTS[item.name]
        sound = effect(item.name, item.seconds or None, seed=index)
        lead = rule.hit * len(sound) / (rule.seconds * RATE)
        _add(made, item.at - lead, sound, item.gain * volume)
    tail = min(count, int(0.25 * RATE))  # 효과음이 영상 끝에서 뚝 잘리지 않게
    made[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
    curve = duck_curve(voice) if voice is not None and len(voice) else None
    if curve is not None:
        _duck(made, curve, EFFECT_DUCK)
    if bed_name in BEDS:
        music = bed(bed_name, total) * np.float32(volume)
        if curve is not None:
            _duck(music, curve, BED_DUCK)
        made += music
        del music
    if voice is not None and len(voice):
        length = min(count, len(voice))
        made[:length] += voice[:length]
    return made


# ---------- 영상에 넣기 ----------

class SoundError(RuntimeError):
    pass


def _ffmpeg() -> str:
    found = shutil.which(get_settings().ffmpeg_bin)
    if found is None:
        raise SoundError("no ffmpeg")
    return found


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        proc = clip_render.run_measured(cmd, timeout)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise SoundError(str(exc)[-300:]) from exc
    if proc.returncode != 0:
        raise SoundError((proc.stderr or "").strip()[-300:] or f"ffmpeg exit {proc.returncode}")
    return proc


def read_voice(path: Path, workdir: Path, timeout: float = 120) -> np.ndarray:
    """목소리를 영상에 넣을 때와 같은 크기로 맞춰 읽는다(모노 float32)."""
    raw = workdir / "voice.f32"
    _run([*clip_render.ffmpeg_head(_ffmpeg()), "-i", str(path), "-vn", "-af", "loudnorm=I=-15:TP=-1.5:LRA=11",
          "-ar", str(RATE), "-ac", "1", "-f", "f32le", str(raw)], timeout)
    try:
        return np.fromfile(raw, dtype="<f4").astype(np.float32, copy=False)
    finally:
        raw.unlink(missing_ok=True)


def measure(source: list[str], timeout: float = 120) -> tuple[float, float]:
    """(전체 크기 LUFS, 봉우리 dB). source는 ffmpeg 입력 인자."""
    proc = _run([_ffmpeg(), "-nostdin", "-hide_banner", *source, "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-"], timeout)
    found = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "")
    if found is None:
        raise SoundError("no loudness")
    values = json.loads(found.group(0))
    return float(values["input_i"]), float(values["input_tp"])


def into_video(video: Path, track: np.ndarray, out: Path, workdir: Path, timeout: float = 180) -> tuple[float, float]:
    """영상의 화면은 그대로 두고(다시 그리지 않음) 소리만 track으로 바꿔 out에 쓴다. (맞추기 전 크기, 더한 dB)."""
    raw = workdir / "mix.f32"
    track.astype("<f4", copy=False).tofile(raw)
    source = ["-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", str(raw)]
    try:
        loud, _ = measure(source, timeout)
        boost = min(BOOST_MAX_DB, LOUDNESS - loud) if np.isfinite(loud) else 0.0
        _run([*clip_render.ffmpeg_head(_ffmpeg()), "-i", str(video), *source, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
              "-af", f"volume={boost:.2f}dB,alimiter=limit={10 ** (PEAK_DB / 20):.4f}:attack=5:release=60:level=disabled",
              "-c:a", "aac", "-b:a", "160k", "-ar", str(RATE), "-ac", "2", "-movflags", "+faststart", "-f", "mp4", str(out)], timeout)
        return loud, boost
    finally:
        raw.unlink(missing_ok=True)


# ---------- 설정(shortforms.options["sound"]) ----------

def settings_of(options: dict | None) -> dict:
    """화면에서 고른 값. 고른 적이 없으면 켜기·알아서·보통."""
    saved = (options or {}).get(OPTION_KEY) or {}
    choice = saved.get("bed")
    volume = saved.get("volume")
    return {"on": saved.get("on") is not False, "bed": choice if choice in (*BEDS, BED_NONE) else BED_AUTO,
            "volume": volume if volume in VOLUMES else "normal"}
