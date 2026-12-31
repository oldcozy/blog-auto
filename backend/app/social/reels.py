"""인스타 릴스 호출: 컨테이너 만들기 → 파일 보내기 → 상태 읽기 → 게시 → 올린 것 읽기. 로그인 방식과 상관없다(토큰은 받아서 쓴다).

**공개되는 호출은 publish 하나다.** 부르는 곳도 ig_runner.py의 한 군데뿐이다. 나머지는 몇 번을 불러도 인스타에 보이는 것이 없다.

근거(2026-12-31 확인, developers.facebook.com/documentation/instagram-platform): content-publishing(10-20), content-publishing/resumable-uploads
(03-15), instagram-graph-api/reference의 ig-user/media(09-28)·media_publish(09-28)·ig-container(2024-07-23)·error-codes(06-02),
reference/instagram-media(12-11).
"""

import re
from collections.abc import Iterable

from app.social import meta

IN_PROGRESS, FINISHED, PUBLISHED, ERROR, EXPIRED = "IN_PROGRESS", "FINISHED", "PUBLISHED", "ERROR", "EXPIRED"
STATES = {IN_PROGRESS, FINISHED, PUBLISHED, ERROR, EXPIRED}
MEDIA = "id,permalink,caption,is_ai_generated,timestamp,media_product_type"
LIST_MAX = 25


def _id(body) -> str:
    text = str(body.get("id") or "") if isinstance(body, dict) else ""
    if not re.fullmatch(r"[0-9]{1,40}", text):
        raise meta.Unreachable("bad_body")
    return text


def create(token: str, account_id: str, caption: str, ai: bool) -> str:
    """영상을 담을 자리(컨테이너)를 만들고 번호를 돌려준다. 게시하지 않으면 24시간 뒤 사라진다.

    share_to_feed는 보내지 않는다: 바로 보내기 문서는 "그 밖의 값은 지원하지 않는다"고 하고 다른 문서에는 있어 서로 어긋난다.
    """
    data = {"media_type": "REELS", "upload_type": "resumable"}
    if caption:
        data["caption"] = caption
    if ai:
        data["is_ai_generated"] = True
    return _id(meta.call("POST", f"{account_id}/media", token=token, data=data))


def send(token: str, container: str, pieces: Iterable[bytes], size: int) -> None:
    meta.send_file(container, token, pieces, size)


def state(token: str, container: str) -> tuple[str, int]:
    """컨테이너의 상태와, ERROR일 때의 세부 번호(없으면 0). 모르는 답이면 Unreachable."""
    body = meta.read(container, token=token, params={"fields": "status_code,status"})
    code = body.get("status_code")
    if code not in STATES:
        raise meta.Unreachable("bad_status")
    why = re.search(r"\b2207\d{3}\b", str(body.get("status") or "")) if code == ERROR else None
    return code, int(why.group()) if why else 0


def publish(token: str, account_id: str, container: str) -> tuple[str, bool]:
    """**공개로 올린다.** (미디어 번호, 설명이 빠졌는지). 답을 못 받았거나 모르는 답이면 Unreachable: 올라갔는지는 state로 묻는다."""
    body = meta.call("POST", f"{account_id}/media_publish", token=token, data={"creation_id": container})
    return _id(body), body.get("config_issue") == "CAPTION_NOT_ATTACHED"


def media(token: str, media_id: str) -> dict:
    return meta.read(media_id, token=token, params={"fields": MEDIA})


def recent(token: str, account_id: str) -> list[dict]:
    """내 게시물 가운데 최근 것."""
    found = meta.read(f"{account_id}/media", token=token, params={"fields": MEDIA, "limit": LIST_MAX}).get("data")
    if not isinstance(found, list):
        raise meta.Unreachable("bad_body")
    return [one for one in found if isinstance(one, dict)]


def link(body: dict) -> str:
    """게시물 주소. 인스타 주소가 아니면 쓰지 않는다(화면에서 누르는 링크가 된다)."""
    url = str(body.get("permalink") or "")
    return url if re.fullmatch(r"https://(www\.)?instagram\.com/[A-Za-z0-9_./-]{1,200}", url) else ""
