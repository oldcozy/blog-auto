"""숏폼 그림 느낌(이슈 #140): 편마다 사진 느낌(photo)·3D 그림 느낌(render3d) 하나.

shortforms.options["picture_look"] = {suggested, why, chosen, drawing, files}(표에 칸을 늘리지 않는다).
- suggested·why: 대본을 쓸 때 Claude가 추천한 것과 까닭. chosen: 사용자가 바꾼 것(없으면 추천대로). 둘 다 없는 예전 편은 photo.
- files: AI 그림 파일마다 그린 느낌(직접 적은 화풍이면 "custom"). 한 편 안에서 섞이지 않게, 다 된 AI 그림이 남아 있는 동안은
  장면 하나를 다시 그리거나 빈 장면을 채울 때도 이 느낌으로 그린다. [AI 그림 전체 다시 그리기]는 모두 버리므로 새 느낌이 된다.
- 사용자가 화풍(options["visual_style"])을 직접 적었으면 그것이 먼저다.
"""

from app import models
from app.ai import shortform_picture as picture

KEY = "picture_look"
STYLE_KEY = "visual_style"  # app/shortform/assets.STYLE_KEY
CUSTOM = "custom"
MIXED = "mixed"
FILES_MAX = 80  # 느낌을 적어 둘 그림 파일 수(한 편 장면의 몇 배)


def custom_style(sf: models.Shortform) -> str:
    return str((sf.options or {}).get(STYLE_KEY) or "").strip()


def _state(sf: models.Shortform) -> dict:
    found = (sf.options or {}).get(KEY)
    return dict(found) if isinstance(found, dict) else {}


def _save(sf: models.Shortform, **values) -> None:
    state = {k: v for k, v in {**_state(sf), **values}.items() if v}
    sf.options = {**(sf.options or {}), KEY: state}


def wanted(sf: models.Shortform) -> str:
    """이 편에 쓰기로 한 느낌: 사용자가 고른 것 → 추천 → photo."""
    state = _state(sf)
    return picture.clean_look(state.get("chosen")) or picture.clean_look(state.get("suggested")) or picture.PHOTO


def _picture_file(sf: models.Shortform, asset: models.ShortformAsset) -> str:
    """다 된 AI 그림의 파일(업로드 폴더 기준). 글자 카드는 배경 그림. AI 그림이 아니면 빈 값."""
    if asset.status != models.SF_ASSET_DONE or not asset.ai_generated:
        return ""
    if asset.kind == models.SF_ASSET_GEN_IMAGE:
        return asset.path
    if asset.kind == models.SF_ASSET_CARD:
        meta = ((sf.options or {}).get("asset_meta") or {}).get(str(asset.id)) or {}  # jobs.card_background
        return str(meta.get("background") or "")
    return ""


def _drawn(sf: models.Shortform) -> str:
    """붙어 있는 AI 그림들의 느낌: photo | render3d | custom, 섞였으면 mixed. 그림이 없으면 빈 값, 적어 둔 것이 없는 예전 그림은 photo."""
    files = dict(_state(sf).get("files") or {})
    looks = {files.get(name, picture.PHOTO) for name in (_picture_file(sf, a) for a in sf.assets) if name}
    return MIXED if len(looks) > 1 else next(iter(looks), "")


def for_drawing(sf: models.Shortform) -> str:
    """지금 AI 그림을 그린다면 쓸 느낌. 직접 적은 화풍이 있으면 예전 그대로 photo 규칙에 그 화풍을 쓴다."""
    if custom_style(sf):
        return picture.PHOTO
    return picture.clean_look(_drawn(sf)) or wanted(sf)


def start_drawing(sf: models.Shortform, used: str) -> None:
    """첫 그림을 그리는 동안 화면이 느낌을 알게 적어 둔다."""
    if _state(sf).get("drawing") != used:
        _save(sf, drawing=used)


def drew(sf: models.Shortform, relative: str, used: str, custom: bool) -> None:
    """그린 그림 파일의 느낌을 적는다. 파일로 적어 두면 글자 카드 배경으로 이어 쓰거나 지켜 둔 예전 배경이 돌아와도 따라간다."""
    files = {**dict(_state(sf).get("files") or {}), relative: CUSTOM if custom else used}
    _save(sf, files=dict(list(files.items())[-FILES_MAX:]))


def suggest(sf: models.Shortform, look: dict | None) -> None:
    """새 대본의 추천을 적는다. 사용자가 고른 것은 그대로 둔다."""
    look = look or {}
    _save(sf, suggested=picture.clean_look(look.get("suggested")), why=str(look.get("why") or "")[:picture.LOOK_WHY_MAX])


def choose(sf: models.Shortform, look: str) -> None:
    """사용자가 바꾼 것. 이미 그린 그림은 그대로 두고 화면이 다시 그려야 바뀐다고 알린다. 모르는 값은 ValueError."""
    look = picture.clean_look(look)
    if not look:
        raise ValueError("모르는 그림 느낌이에요. 사진 느낌과 3D 그림 느낌 중에서 골라 주세요")
    _save(sf, chosen=look)


def forget_choice(sf: models.Shortform) -> None:
    """주제가 바뀌었다: 예전 주제에 고른 느낌은 새 추천을 가리지 않는다."""
    if _state(sf).get("chosen"):
        _save(sf, chosen="")


def view(sf: models.Shortform) -> dict:
    """화면용: look(쓰기로 한 느낌), suggested·why(추천), drawn(지금 그림의 느낌, 섞였으면 mixed), stale(다시 그려야 바뀜), custom(직접 적은 화풍이 먼저)."""
    state = _state(sf)
    look, drawn, custom = wanted(sf), _drawn(sf), bool(custom_style(sf))
    if not drawn and any(a.status == models.SF_ASSET_WORKING for a in sf.assets):
        drawn = str(state.get("drawing") or "")  # 첫 그림을 그리는 중에 바꾼 경우
    return {"look": look, "suggested": picture.clean_look(state.get("suggested")), "why": str(state.get("why") or ""),
            "drawn": drawn, "stale": bool(drawn) and not custom and drawn != look, "custom": custom}
