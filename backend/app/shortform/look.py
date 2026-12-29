"""숏폼 그림 느낌(이슈 #140): 편마다 사진 느낌(photo)·3D 그림 느낌(render3d)·움직이는 인형(doll, 이슈 #179) 하나.

shortforms.options["picture_look"] = {suggested, why, chosen, drawing, files}(표에 칸을 늘리지 않는다).
- suggested·why: 대본을 쓸 때 Claude가 추천한 것과 까닭. chosen: 사용자가 바꾼 것(없으면 추천대로). 둘 다 없는 예전 편은 photo.
- files: AI 그림 파일마다 그린 느낌(직접 적은 화풍이면 "custom"). 한 편 안에서 섞이지 않게, 다 된 AI 그림이 남아 있는 동안은
  장면 하나를 다시 그리거나 빈 장면을 채울 때도 이 느낌으로 그린다. [AI 그림 전체 다시 그리기]는 모두 버리므로 새 느낌이 된다.
- 사용자가 화풍(options["visual_style"])을 직접 적었으면 그것이 먼저다.
- 인형은 AI 그림을 그리지 않는다(장면 줄 kind가 doll, doll.py). 인형 장면이 하나라도 붙어 있는 동안은 인형 편이고(is_doll), 화풍 문구는 쓰지 않는다.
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


def has_dolls(sf: models.Shortform, without=()) -> bool:
    return any(a.kind == models.SF_ASSET_DOLL and a.status != models.SF_ASSET_REJECTED and a.scene_no not in without for a in sf.assets)


def is_doll(sf: models.Shortform, without=()) -> bool:
    """움직이는 인형 편인가: 인형 장면이 붙어 있거나, 아직 AI 그림이 하나도 없고 인형으로 하기로 했다. 장면마다 사용자의 그림·영상이나 글자
    카드가 이미 있으면 인형으로 만들 장면이 없으니 아니다(움직임은 예전처럼 그 그림으로).
    without(곧 새로 만들 장면 번호)을 주면 그 장면의 것을 버린 뒤에 어떤 편이 되는지 본다."""
    return has_dolls(sf, without) or (wanted(sf) == picture.DOLL and not _drawn(sf, without) and not _filled(sf, without))


def _filled(sf: models.Shortform, without=()) -> bool:
    done = {a.scene_no for a in sf.assets if a.status == models.SF_ASSET_DONE and a.kind != models.SF_ASSET_GEN_AFTER and a.scene_no not in without}
    return bool(sf.scenes) and {int(scene.get("n") or i) for i, scene in enumerate(sf.scenes, start=1)} <= done


def _drawn(sf: models.Shortform, without=()) -> str:
    """붙어 있는 AI 그림들의 느낌: photo | render3d | custom | doll, 섞였으면 mixed. 그림이 없으면 빈 값, 적어 둔 것이 없는 예전 그림은 photo."""
    if has_dolls(sf, without):
        return picture.DOLL
    files = dict(_state(sf).get("files") or {})
    looks = {files.get(name, picture.PHOTO) for name in (_picture_file(sf, a) for a in sf.assets if a.scene_no not in without) if name}
    return MIXED if len(looks) > 1 else next(iter(looks), "")


def for_drawing(sf: models.Shortform) -> str:
    """지금 AI 그림을 그린다면 쓸 느낌. 직접 적은 화풍이 있으면 예전 그대로 photo 규칙에 그 화풍을 쓴다. 인형은 그림이 아니라 여기서는
    돌려주지 않는다(is_doll로 먼저 가른다. 인형 편에서 지시문을 보일 때는 photo)."""
    if custom_style(sf):
        return picture.PHOTO
    found = picture.clean_look(_drawn(sf)) or wanted(sf)
    return picture.PHOTO if found == picture.DOLL else found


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
        raise ValueError("모르는 그림 느낌이에요. 사진 느낌·3D 그림 느낌·움직이는 인형 중에서 골라 주세요")
    _save(sf, chosen=look)


def forget_choice(sf: models.Shortform) -> None:
    """주제가 바뀌었다: 예전 주제에 고른 느낌은 새 추천을 가리지 않는다."""
    if _state(sf).get("chosen"):
        _save(sf, chosen="")


def view(sf: models.Shortform) -> dict:
    """화면용: look(쓰기로 한 느낌), suggested·why(추천), drawn(지금 그림의 느낌, 섞였으면 mixed), stale(다시 그려야 바뀜), custom(직접 적은 화풍이 먼저)."""
    state = _state(sf)
    look, drawn = wanted(sf), _drawn(sf)
    custom = bool(custom_style(sf)) and picture.DOLL not in (look, drawn)  # 인형에는 화풍 문구를 쓰지 않는다
    if not drawn and any(a.status == models.SF_ASSET_WORKING for a in sf.assets):
        drawn = str(state.get("drawing") or "")  # 첫 그림을 그리는 중에 바꾼 경우
    return {"look": look, "suggested": picture.clean_look(state.get("suggested")), "why": str(state.get("why") or ""),
            "drawn": drawn, "stale": bool(drawn) and not custom and drawn != look, "custom": custom}
