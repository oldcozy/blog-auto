"""치워 둔 것(이슈 #142·#145)이 어디에 있고 무엇을 쥐고 있는지. 모두 shortforms.options 안이다(DB 칸을 늘리지 않는다).

- previous_script: 바로 앞 대본 하나([이전 대본으로 되돌리기], rewrite.py)
- older_scripts: 그보다 앞의 대본 가운데 사람이 올린 조각·그림이나 목소리가 든 것(새것부터, OLDER_MAX개까지. 지우는 것은 사람만)
- before_back: 영상 확인에서 뒤로 가기 직전의 모습 하나([돌아가기 취소], undo.py)

모양은 같다(rewrite.aside): 장면·research·그림 id와 상태·그 파일·목소리. 여기서 쥐고 있는 그림 줄은 버려도 path와 asset_meta를 두고
(assets.reject_live·jobs.drop_after), 쥐고 있는 파일은 지우지 않는다(unused). 다른 숏폼 모듈을 부르지 않는 맨 아래 파일이다."""

from app import models

PREVIOUS_KEY = "previous_script"
OLDER_KEY = "older_scripts"
UNDO_KEY = "before_back"
KEYS = (PREVIOUS_KEY, OLDER_KEY, UNDO_KEY)
OLDER_MAX = 3
# research에 두는 표시: 사람이 장면 글을 고쳤거나 붙여 넣은 대본(#286). research는 대본과 함께 치워지고 되살아나서 저절로 따라간다
HAND_KEY = "by_hand"


def put(sf: models.Shortform, key: str, value) -> None:
    """options의 한 자리를 바꾼다(None·빈 값이면 지운다). JSON 칸이 바뀐 줄 알게 언제나 새 dict로."""
    options = {k: v for k, v in (sf.options or {}).items() if k != key}
    if value:
        options[key] = value
    sf.options = options


def _one(sf: models.Shortform, key: str) -> dict:
    found = (sf.options or {}).get(key)
    return found if isinstance(found, dict) and found.get("scenes") else {}


def previous(sf: models.Shortform) -> dict:
    return _one(sf, PREVIOUS_KEY)


def undo(sf: models.Shortform) -> dict:
    return _one(sf, UNDO_KEY)


def older(sf: models.Shortform) -> list[dict]:
    found = (sf.options or {}).get(OLDER_KEY)
    return [one for one in found if isinstance(one, dict) and one.get("scenes")] if isinstance(found, list) else []


def everything(sf: models.Shortform) -> list[dict]:
    return [one for one in (previous(sf), undo(sf), *older(sf)) if one]


def holds(sf: models.Shortform, asset_id: int) -> bool:
    """치워 둔 것 가운데 이 그림 줄을 쓰는 것이 있는가."""
    return any(str(asset_id) in (one.get("assets") or {}) for one in everything(sf))


def voice_files(voice: dict | None) -> list[str]:
    """목소리 하나({path, options})의 파일들: 지금 소리, 처리 대기 원본, 빠르기를 맞추기 전 받은 그대로의 소리."""
    if not voice:
        return []
    options = voice.get("options") or {}
    raw = str((options.get("raw") or {}).get("path") or "")
    return [name for name in (str(voice.get("path") or ""), str(options.get("source") or ""), raw) if name]


def files(sf: models.Shortform) -> set[str]:
    """치워 둔 것들이 쓰는 파일(업로드 폴더 기준)."""
    rows = {str(asset.id): asset.path for asset in sf.assets}
    found: set[str] = set()
    for one in everything(sf):
        found |= {*voice_files(one.get("voice")), str((one.get("video") or {}).get("path") or "")}
        paths = one.get("paths") or {}
        found |= {str(paths.get(key) or rows.get(key) or "") for key in one.get("assets") or {}}
        found |= {str((meta or {}).get("background") or "") for meta in (one.get("meta") or {}).values()}  # 글자 카드의 배경 그림(jobs.CARD_BACKGROUND)
    return found - {""}


def in_use(sf: models.Shortform) -> set[str]:
    """지금 것과 치워 둔 것이 쓰는 파일 모두."""
    now = {"path": sf.voice_path, "options": (sf.options or {}).get("voice") or {}}
    live = {asset.path for asset in sf.assets if asset.status != models.SF_ASSET_REJECTED}
    metas = (sf.options or {}).get("asset_meta") or {}  # 지금 붙은 글자 카드의 배경 그림(jobs.card_background)
    live |= {str((metas.get(str(asset.id)) or {}).get("background") or "") for asset in sf.assets
             if asset.status != models.SF_ASSET_REJECTED and asset.kind == models.SF_ASSET_CARD}
    return (files(sf) | {*voice_files(now), sf.video_path or ""} | live) - {""}


def unused(sf: models.Shortform, names) -> list[str]:
    """지울 파일 가운데 아직 쓰는 것을 뺀다. 숏폼 파일을 지우는 길은 모두 이것을 거친다."""
    used = in_use(sf)
    return [name for name in dict.fromkeys(names) if name and name not in used]
