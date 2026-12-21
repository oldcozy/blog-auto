"""숏폼 화면 글자 검사(이슈 #94 2): 자막·글자 카드·빨간 라벨을 그리기 전에 글꼴에 없는 글자를 찾아 바꾼다.

첫 편에서 `℃`가 굵은 제목 글꼴(검은고딕)에 없어 가는 대체 글꼴로 섞여 그려지고, `~`는 굵은 테두리 때문에 숫자와 붙어
뭉개져 보였다. 그래서 그리기 전에:
1. 비슷한 글자로 바꾼다(SUBSTITUTES): `℃`·`°` → `도`, 넓은 물결·긴 줄표 → 기본 `~`·`-`, `…` → `...`, ㎏ 같은 단위 한 글자 →
   영문 단위. 사람이 읽는 말은 같고 굵은 글꼴에 다 있는 글자다.
2. 굵은 테두리를 두른 자막(wide_tilde)에서는 글자 사이 `~`를 넓은 물결 `～`(U+FF5E, 대체 글꼴에 있다)로 그려 테두리가
   숫자와 붙지 않게 한다. 띄어쓰기를 넣으면 줄 나눔이 `140 ~` / `160`으로 가를 수 있어 쓰지 않는다. 테두리 없는 라벨·카드는 `~` 그대로.
3. 그래도 글꼴(주 글꼴과 대체 글꼴) 어디에도 없는 글자는 뺀다(빈 네모로 그리지 않는다). 무엇을 뺐는지 missing으로 알려 준다.
클립(app/clips)은 그대로 둔다. 숏폼 그리기(style_explain·shortform.render·shortform.cards)만 이것을 부른다.
"""

import re
from functools import lru_cache

from app.clips import richtext

WIDE_TILDE = "\uff5e"  # 넓은 물결(～): 글자 폭 안에 양옆 여백이 있다
SUBSTITUTES = {
    "°C": "도", "℃": "도", "°": "도", "℉": "도",
    "～": "~", "〜": "~", "∼": "~",
    "−": "-", "–": "-", "—": "-", "―": "-",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "…": "...",
    "㎎": "mg", "㎏": "kg", "㎖": "mL", "ℓ": "L", "㎜": "mm", "㎝": "cm", "㎞": "km",
    "㎡": "제곱미터", "㎢": "제곱킬로미터", "×": "x",
}
_SUBST = re.compile("|".join(re.escape(key) for key in sorted(SUBSTITUTES, key=len, reverse=True)))
_TILDE = re.compile(r"(?<=\S)~(?=\S)")
_KEEP = set(" \n=/")  # 띄어쓰기·줄바꿈·강조(==)·끊는 표시(/)는 글자가 아니다


@lru_cache(maxsize=4096)
def _has(path: str, char: str) -> bool:
    return richtext.has_glyph(path, char)


def substitute(text: str) -> str:
    """비슷한 글자로 바꾼다(글꼴을 보지 않는다)."""
    return _SUBST.sub(lambda match: SUBSTITUTES[match.group(0)], str(text or ""))


def missing(text: str, fonts: tuple[str, ...]) -> list[str]:
    """fonts 어디에도 없는 글자들(나온 차례, 겹침 없이)."""
    out: list[str] = []
    for char in str(text or ""):
        if char in _KEEP or char in out:
            continue
        if not any(_has(path, char) for path in fonts if path):
            out.append(char)
    return out


def safe(text: str, fonts: tuple[str, ...], wide_tilde: bool = False) -> str:
    """그릴 수 있는 글자로: substitute → (wide_tilde면 글자 사이 ~를 ～로, 글꼴에 있을 때만) → 그래도 없는 글자는 뺀다."""
    text = substitute(text)
    if wide_tilde and "~" in text and any(_has(path, WIDE_TILDE) for path in fonts if path):
        text = _TILDE.sub(WIDE_TILDE, text)
    gone = set(missing(text, fonts))
    if gone:
        text = "".join(char for char in text if char not in gone)
    return text


def ink_fonts(ink: richtext.Ink) -> tuple[str, ...]:
    """richtext로 그리는 글자의 (주 글꼴, 대체 글꼴). richtext.fit_ink가 쓰는 것과 같다."""
    return richtext.font_path(ink.font), richtext.strong_font()


def safe_ink(text: str, ink: richtext.Ink, wide_tilde: bool | None = None) -> str:
    """richtext Ink로 그릴 글자. wide_tilde를 주지 않으면 테두리가 있는 글자(ink.stroke)일 때만 ～."""
    return safe(text, ink_fonts(ink), bool(ink.stroke) if wide_tilde is None else wide_tilde)
