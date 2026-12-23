"""숏폼 강조 글자(==낱말==) 색(이슈 #120). 장면마다 색 이름 하나(scene["accent"], 장면 JSON 안, DB 칸 없음).

- 고정 팔레트: 검은 테두리 위에서 잘 읽히는 밝은 색 여섯 가지. 이름은 PALETTE(한 곳)에만 적는다.
- 대본 AI가 장면마다 고른다(app/ai/shortform.py). 모르는 값·빈 값은 resolve()가 메운다.
- 예전 편(accent 없음)은 AI를 다시 부르지 않고 guess()의 간단한 낱말 규칙으로, 못 고르면 key.
- 같은 장면 안에서는 한 색. 글자 카드의 막대(cards.py)도 그 장면 색을 따른다.
- 사용자가 장면마다 바꿀 수 있다(set_scene_accent). 영상 확인에서 바꾸면 영상은 다시 만들어야 하고(assets.reopen) 그림·목소리는 버리지 않는다.
- `==` 표시 글 자체는 바꾸지 않는다(뮤즈 대본·자막·글자 수 규칙 그대로). 클립(clips) 자막 색도 그대로.
"""

import re

from app import models
from app.clips import scenes as limits

DEFAULT = "key"
# 이름 → (RGB, 화면에 보일 이름, 쓰임). 순서는 화면 동그라미 순서
PALETTE: dict[str, tuple[tuple[int, int, int], str, str]] = {
    "key": ((255, 214, 10), "노랑", "핵심·숫자"),
    "water": ((110, 205, 255), "하늘", "물·얼음·차가움"),
    "heat": ((255, 150, 60), "주황", "열·불·힘"),
    "nature": ((170, 230, 110), "연두", "흙·식물·재료"),
    "warn": ((255, 120, 105), "산호", "위험·문제"),
    "tech": ((120, 235, 200), "민트", "기계·전기·기술"),
}
NAMES = tuple(PALETTE)

# 낱말 규칙(예전 편·빈 값). 한 글자 낱말은 그 낱말 + 조사일 때만(동물·건물의 '물'을 물로 보지 않게)
KEYWORDS: dict[str, tuple[str, ...]] = {
    "water": ("물", "비", "얼음", "바다", "강물", "빗물", "파도", "수영", "냉각", "차가", "차갑", "냉동", "홍수", "호수", "수증기", "수도",
              "해수", "눈물", "습기", "습도", "결빙", "빙하", "우물", "수압", "수위"),
    "heat": ("열", "불", "뜨거", "뜨겁", "온도", "태양", "불꽃", "폭발", "용광로", "끓", "가열", "화력", "연소", "난방", "힘", "에너지",
             "마찰", "화재", "용암"),
    "nature": ("흙", "식물", "나무", "풀", "재료", "씨앗", "숲", "곡물", "땅", "농사", "잎", "뿌리", "토양", "원료", "콩", "쌀", "밀가루",
               "열매", "꽃", "광물", "모래", "돌"),
    "warn": ("위험", "문제", "사고", "붕괴", "실패", "금지", "독성", "오류", "경고", "불량", "균열", "위협", "부작용", "재난", "치명",
             "결함", "오해", "착각", "거짓"),
    "tech": ("기계", "전기", "기술", "모터", "전자", "컴퓨터", "센서", "엔진", "회로", "배터리", "로봇", "전력", "장치", "반도체",
             "공장", "자동", "제어", "신호", "전압", "발전", "레이더", "레이저"),
}
_JOSA = frozenset("은는이가을를에도의과와로만") | {"에서", "으로", "처럼", "까지", "부터", "이나", "이란", "보다", "마다", "에는", "에도", "이다"}


def rgb(name: str | None) -> tuple[int, int, int]:
    return PALETTE[name if name in PALETTE else DEFAULT][0]


def rgba(name: str | None) -> tuple[int, int, int, int]:
    return (*rgb(name), 255)


def clean(value) -> str:
    """모델·사용자가 준 값 → 팔레트 이름, 모르는 값·빈 값은 빈 글자."""
    name = str(value or "").strip().lower()
    return name if name in PALETTE else ""


def _hits(text: str, words: list[str]) -> dict[str, int]:
    found = {name: 0 for name in KEYWORDS}
    tokens = [re.sub(r"[^0-9A-Za-z가-힣]", "", t) for t in " ".join(words).split()]
    for name, keys in KEYWORDS.items():
        for key in keys:
            if len(key) == 1:
                found[name] += sum(1 for t in tokens if t == key or (t.startswith(key) and t[1:] in _JOSA))
            else:
                found[name] += text.count(key)
    return found


def guess(text: str) -> str:
    """장면 글(==강조== 표시가 든 그대로) → 색 이름. 강조한 낱말에서 먼저 찾고, 없으면 장면 글 전체에서 가장 많이 걸린 것, 못 고르면 key."""
    text = str(text or "").replace("\n", " ")
    marked = [part for part, on in limits.mark_spans(text) if on and part.strip()]
    if marked:
        found = _hits(" ".join(marked), marked)
        best = max(found.values())
        if best:
            return next(name for name, count in found.items() if count == best)
    plain = limits.plain_text(text)
    found = _hits(plain, plain.split())
    best = max(found.values())
    return next(name for name, count in found.items() if count == best) if best else DEFAULT


def resolve(value, text: str) -> str:
    """AI가 준 값이 팔레트에 있으면 그대로, 아니면 낱말 규칙으로."""
    return clean(value) or guess(text)


def of_scene(scene: dict) -> str:
    """장면의 색 이름(저장된 값 → 낱말 규칙 → key)."""
    return resolve(scene.get("accent"), str(scene.get("text") or ""))


def with_accents(scenes: list | None) -> list[dict]:
    """화면에 보여 줄 장면 목록: 예전 편의 빈 accent를 채운 복사본(저장하지 않는다)."""
    return [{**scene, "accent": of_scene(scene)} if isinstance(scene, dict) else scene for scene in scenes or []]


def palette_out() -> list[dict]:
    return [{"name": name, "rgb": list(color), "label": label, "use": use} for name, (color, label, use) in PALETTE.items()]


def set_scene_accent(sf: models.Shortform, n: int, name: str) -> list[str]:
    """장면 n의 색을 바꾼다. 대본 확인과 그림·목소리 고르기·영상 확인에서만. 영상 확인에서 바꾸면 영상을 비우고 그림·목소리 고르기로
    돌아간다(assets.reopen, 승인 ③만 풀림). 글자 카드는 막대 색이 그림에 들어 있어 다시 그린다.
    커밋한 뒤 지울 예전 파일(업로드 폴더 기준)을 돌려준다. 모르는 색은 ValueError(422), 할 수 없는 때는 assets.AssetError(409)."""
    from app.shortform import assets, jobs

    name = clean(name)
    if not name:
        raise ValueError("모르는 색이에요. " + ", ".join(NAMES) + " 중에서 골라 주세요")
    if sf.status != models.SF_SCRIPT_REVIEW:
        refusal = assets.edit_refusal(sf)
        if refusal:
            raise assets.AssetError(refusal, 409)
    scenes = [dict(scene) for scene in sf.scenes or []]
    index = next((i for i, scene in enumerate(scenes, start=1) if int(scene.get("n") or i) == n), None)
    if index is None:
        raise assets.AssetError(f"{n}번 장면이 없어요", 404)
    if of_scene(scenes[index - 1]) == name and scenes[index - 1].get("accent") == name:
        return []
    scenes[index - 1] = {**scenes[index - 1], "accent": name}
    old: list[str] = []
    if sf.status != models.SF_SCRIPT_REVIEW:
        old += assets.reopen(sf)
    sf.scenes = scenes
    live = jobs.live_assets(sf).get(n)
    if live is not None and live.kind == models.SF_ASSET_CARD and live.path:
        before = live.path
        assets.card_file(sf, live)
        if live.path != before:
            old.append(before)
    assets._touch(sf)
    return old
