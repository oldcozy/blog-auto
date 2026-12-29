"""숏폼 이야기 분위기(이슈 #180): 담백하게(plain, 찾아 확인한 사실로 하는 해설) / 병맛(absurd, 지어낸 이야기).

- 지금 있는 대본의 분위기는 research["mood"]에 있다. 대본과 함께 치워 두고 되돌리므로(rewrite.aside·undo) 분위기도 저절로 따라간다.
- 다음에 쓸 대본의 분위기는 options["mood"]다. 둘 다 없으면 담백하게(예전 편 모두).
- 병맛은 조사와 사실 확인을 하지 않는다: 승인 ① → 대본 대기, 대본 쓰는 중 → 대본 확인(states.py·jobs.ScriptStep).
- 이어서 만드는 편(options["continue_from"])은 앞 편의 등장인물과 마지막 상황을 적어 둔다.
- 병맛에 권할 그림 느낌은 recommend_look 한곳에서 정한다.
"""

from app import models
from app.ai import shortform_picture as picture
from app.clips.scenes import plain_text

PLAIN, ABSURD = "plain", "absurd"
LABELS = {PLAIN: "담백하게", ABSURD: "병맛"}
KEY = "mood"  # options와 research에서 같은 이름
CONTINUE_KEY = "continue_from"

SCENES = (14, 18)  # 병맛 대본의 장면 수(담백하게는 limits.SCENES_TARGET·SCENES_MAX)
SECONDS = (45, 60)  # 병맛 대본의 길이(초)


def clean(value) -> str:
    return ABSURD if value == ABSURD else PLAIN


def of_script(research: dict | None) -> str:
    """이 research가 딸린 대본의 분위기."""
    return clean((research or {}).get(KEY))


def written(sf: models.Shortform) -> str:
    """지금 있는 대본의 분위기."""
    return of_script(sf.research)


def wanted(sf: models.Shortform) -> str:
    """다음에 쓸 대본의 분위기(대본을 되돌리거나 다시 쓰기를 그만두면 그 대본의 것으로 맞춰진다)."""
    return clean((sf.options or {}).get(KEY))


def put(sf: models.Shortform, value: str) -> None:
    """다음에 쓸 분위기를 적는다. 담백하게면 아무것도 적지 않는다(예전 편과 같은 모양)."""
    options = {k: v for k, v in (sf.options or {}).items() if k != KEY}
    if clean(value) == ABSURD:
        options[KEY] = ABSURD
    if options != (sf.options or {}):
        sf.options = options


def recommend_look() -> dict:
    """병맛에 권할 그림 느낌 {suggested, why}. "움직이는 인형"(#179)이 그림 느낌 목록에 생기면 그것을, 아직 없으면 3D 그림 느낌을 권한다."""
    doll = next((look for look in picture.LOOKS if "인형" in str(picture.LOOK_LABELS.get(look) or "")), "")
    if doll:
        return {"suggested": doll, "why": "지어낸 이야기는 인형들이 연기하는 게 잘 어울려서"}
    return {"suggested": picture.RENDER3D, "why": "지어낸 이야기에는 사진보다 그림이 잘 어울려서"}


# ---------- 이어서 만들기 ----------

def previous_episode(sf: models.Shortform) -> dict | None:
    """이어서 만든 편이면 앞 편(continue_from이 적은 것), 아니면 None."""
    found = (sf.options or {}).get(CONTINUE_KEY)
    return found if isinstance(found, dict) else None


def continue_refusal(sf: models.Shortform) -> str:
    """[이어서 만들기]를 할 수 없는 까닭. 비면 할 수 있다: 대본을 승인했거나 완성한 병맛 편."""
    if not sf.scenes or written(sf) != ABSURD:
        return "병맛으로 쓴 편만 이어서 만들 수 있어요"
    if sf.status == models.SF_CANCELLED or sf.script_approved_at is None:
        return "대본을 승인한 뒤에 이어서 만들 수 있어요"
    return ""


def continue_from(sf: models.Shortform) -> dict:
    """다음 편의 options["continue_from"]: 앞 편의 제목·등장인물·마지막 상황·대본 글."""
    story = (sf.research or {}).get("story") or {}
    return {"id": sf.id, "title": sf.title or sf.topic, "characters": list(story.get("characters") or []),
            "ending": str(story.get("ending") or ""), "lines": [plain_text(str(scene.get("text") or "")) for scene in sf.scenes or []]}
