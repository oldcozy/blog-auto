"""무엇이 무엇에 기대는지(이슈 #145): 뒤로 돌아가 고쳤을 때 다시 만들 것과 그대로 둘 것을 이 표 한곳에서 정한다.

원칙은 "바뀐 것만 다시 만들고, 새것이 다 될 때까지 옛것을 남긴다". 돌아가기·문장 고치기·다시 쓰기·그림·목소리 바꾸기가 모두 CHANGES를 보고,
화면이 누르기 전에 보여 주는 글(preview)도 같은 표에서 나온다.

| 바꾼 것 | 돌아가는 단계 | 목소리 | 그림 | 움직임 |
|---|---|---|---|---|
| none 아무것도 | 그 단계 | 그대로 | 그대로 | 그대로(영상까지, undo.unchanged) |
| text 문장 하나 | 대본 | 전체 | 뜻이 달라진 장면(승인 뒤 화면 설명을 맞춘다, refit.py) | 새 그림·길이가 달라진 장면 |
| script 대본만 다시 | 대본 | 전체 | 화면 설명이 달라진 장면 | 그 장면들 |
| research·topic 다시 조사·다른 주제 | 대본 | 전체 | 글이나 화면 설명이 달라진 장면 | 그 장면들 |
| picture 그림 한 장 | 그림·목소리 | 그대로 | 그 장면(속 그림까지) | 그 장면 |
| look 그림 느낌 | 그림·목소리 | 그대로 | AI 그림 전부 | 그 장면들 |
| voice 목소리만 | 그림·목소리 | 전체 | 그대로 | 길이가 달라진 장면 |

움직임은 저절로 맞는다: motion.begin이 같은 그림·같은 길이의 장면은 만든 것을, 길이만 다르면 통과한 레시피를 이어 쓴다."""

from dataclasses import dataclass

from app import models
from app.clips.scenes import plain_text
from app.shortform import mood, states

ALL, SOME, SCENE, AI, NOTHING = "all", "some", "scene", "ai", ""
STAGE_SCRIPT, STAGE_VISUAL = models.SF_SCRIPT_REVIEW, models.SF_VOICE_WAIT


@dataclass(frozen=True)
class Change:
    label: str
    stage: str  # 고치려면 서 있어야 하는 사람 단계
    research: str = NOTHING
    script: str = NOTHING
    voice: str = NOTHING
    pictures: str = NOTHING
    motion: str = NOTHING
    video: str = ALL
    same_words: bool = False  # 그림을 이어 쓰려면 화면 설명뿐 아니라 읽는 글도 같아야 한다


CHANGES = {
    "none": Change("보기만 하고 돌아오기", STAGE_VISUAL, video=NOTHING),
    "text": Change("문장 고치기", STAGE_SCRIPT, script=SCENE, voice=ALL, pictures=SOME, motion=SOME),
    "script": Change("대본만 다시 쓰기", STAGE_SCRIPT, script=ALL, voice=ALL, pictures=SOME, motion=SOME),
    "research": Change("다시 조사하고 대본 쓰기", STAGE_SCRIPT, research=ALL, script=ALL, voice=ALL, pictures=SOME, motion=SOME, same_words=True),
    "topic": Change("다른 주제로", STAGE_SCRIPT, research=ALL, script=ALL, voice=ALL, pictures=SOME, motion=SOME, same_words=True),
    "picture": Change("그림 바꾸기", STAGE_VISUAL, pictures=SCENE, motion=SCENE),
    "look": Change("그림 느낌 바꾸기", STAGE_VISUAL, pictures=AI, motion=AI),
    "voice": Change("목소리 바꾸기", STAGE_VISUAL, voice=ALL, motion=SOME),
    "accent": Change("강조 색 바꾸기", STAGE_VISUAL),
}


def leave(sf: models.Shortform, change: str) -> None:
    """change를 하려고 그 단계로 간다(앞의 단계에 있으면 그대로). 영상 확인에서 떠나는 것이면 지금 모습을 남긴다([돌아가기 취소]).
    만든 영상은 지우지 않는다: 새 영상이 저장될 때 바뀐다(jobs.RenderStep). 갈 수 없으면 StateError."""
    from app.shortform import undo

    undo.keep(sf)
    stage = CHANGES[change].stage
    if sf.status != stage:
        states.move(sf, stage)


# ---------- 다시 쓴 대본에 지금 그림을 이어 쓸까 ----------

def _shown(scene: dict) -> str:
    """장면의 화면 설명. action(무엇이 보이는가)이 있으면 그것과 샷·장소로 보고(지시문은 한 편 공통 문구까지 들어 있어 늘 달라진다),
    없는 예전 대본은 지시문으로. 아무것도 적혀 있지 않으면 빈 값."""
    visual = scene.get("visual") or {}
    what = str(visual.get("action") or visual.get("prompt") or visual.get("label") or "")
    if not what.strip():
        return ""
    return "\n".join(" ".join(str(part or "").split()) for part in (
        visual.get("kind"), visual.get("shot"), visual.get("setting"), visual.get("label"), what))


def _spoken(scene: dict) -> str:
    return " ".join(plain_text(scene.get("text")).split())


def keeps_picture(change: str, asset: models.ShortformAsset, before: dict | None, after: dict | None) -> bool:
    """before 장면에 붙은 그림을 같은 번호의 새 장면 after에 이어 쓰는가."""
    if not before or not after:
        return False
    words = _spoken(before) == _spoken(after)
    if asset.kind == models.SF_ASSET_DOLL:
        return words and (before.get("gag") or "") == (after.get("gag") or "")  # 인형 장면은 그림 지시가 아니라 말에 맞춰 짰다(이슈 #179)
    shown = _shown(before) == _shown(after) if _shown(before) or _shown(after) else words
    if words and asset.kind in models.SF_ASSET_USER_KINDS:
        return True  # 직접 올린 것은 읽는 글이 그대로면 지시문이 달라져도 떼지 않는다
    needs_words = CHANGES[change].same_words or asset.kind == models.SF_ASSET_CARD  # 글자 카드에는 장면의 말이 적혀 있다
    return shown and (words or not needs_words)


# ---------- 화면에 보일 글 ----------

def _lines(change: Change, sf: models.Shortform) -> tuple[list[str], list[str]]:
    uploads = any(a.kind in models.SF_ASSET_USER_KINDS and a.status != models.SF_ASSET_REJECTED for a in sf.assets)
    voiced = bool(sf.voice_path or ((sf.options or {}).get("voice") or {}).get("source"))
    remake, keep = [], []

    def tell(value: str, made: dict, left: str) -> None:
        if value in made:
            remake.append(made[value])
        if left:
            keep.append(left)

    if mood.wanted(sf) != mood.ABSURD:  # 병맛에는 조사가 없다(#180)
        tell(change.research, {ALL: "조사"}, "" if change.research else "찾아 둔 사실")
    tell(change.script, {ALL: "대본", SCENE: "고친 문장"}, {NOTHING: "대본", SCENE: "다른 문장"}.get(change.script, ""))
    tell(change.voice, {ALL: "목소리"} if voiced or change.label == CHANGES["voice"].label else {}, "" if change.voice or not voiced else "목소리")
    words = change.script == SCENE  # 문장 고치기: 뜻이 달라진 장면만 새로 그린다(refit.py)
    tell(change.pictures, {SOME: "뜻이 달라진 장면의 그림" if words else "화면이 달라진 장면의 그림", SCENE: "바꾼 장면의 그림", AI: "AI 그림 전부"},
         {NOTHING: "그림", SOME: "뜻이 같은 장면의 그림" if words else "글과 화면이 같은 장면의 그림" if change.same_words else "화면이 같은 장면의 그림",
          SCENE: "다른 장면의 그림", AI: "직접 올린 그림" if uploads else ""}[change.pictures])
    if (sf.options or {}).get("motion") is True:
        tell(change.motion, {SOME: "길이나 그림이 달라진 장면의 움직임", SCENE: "바꾼 장면의 움직임", AI: "그 그림들의 움직임"},
             "" if change.motion else "움직임")
    if change.video:
        remake.append("영상 합치기")
    elif sf.video_path:
        keep.append("영상")
    return remake, keep


def preview(sf: models.Shortform) -> dict[str, dict]:
    """바꿀 것마다 {remake: 다시 만들 것, keep: 그대로 둘 것}. 화면이 누르기 전에 그대로 보여 준다."""
    return {key: dict(zip(("remake", "keep"), _lines(change, sf))) for key, change in CHANGES.items()}
