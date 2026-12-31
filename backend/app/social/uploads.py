"""올릴 글(제목·설명·해시태그)과 마지막 확인, 줄에 세우기. 실제로 보내는 일은 runner.py가 한다.

- 줄에 서는 길은 start() 하나이고 사용자가 마지막 확인에서 누를 때만 부른다.
- 마지막 확인 때 본 것의 표시(seen)를 start에 돌려주고, 그사이 글·영상·채널·승인이 바뀌었으면 올리지 않는다.
- 글자 수는 UTF-16 단위로 센다(화면의 JS와 같고, 글자마다 1 이상이라 유튜브 한도를 넘지 않는다).
- 올릴 곳마다 다른 것(이름·한도·먼저 채울 글)은 맨 아래 PLACES에 모았다. platform을 적지 않으면 유튜브다.
"""

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.shortform import description, jobs
from app.social import accounts, instagram
from app.timeutil import as_utc, now

PLATFORM = models.SOCIAL_YOUTUBE
TITLE_MAX, TEXT_MAX, TAGS_MAX = 100, 5000, 60  # 유튜브 한도(해시태그가 60개를 넘으면 모두 무시된다)
IG_TEXT_MAX, IG_TAGS_MAX, IG_MENTIONS_MAX = 2200, 30, 20  # 인스타 한도(ig-user/media 문서, 2026-09-28)
LOOK_ONLY = "look"  # 확인 중(checking)의 action 칸에 적는 표시: 모름(unknown)이었던 편이라 읽기만 하고 아무것도 보내지 않는다
KEEP_MAX = 20000  # 한도를 넘긴 글도 저장은 한다(잃지 않게). 이보다 길면 받지 않는다
CHANGED = "그사이 글이나 영상, 채널이 바뀌었어요. 바뀐 것을 보고 다시 확인해 주세요"
IG_CHANGED = "그사이 글이나 영상, 계정이 바뀌었어요. 바뀐 것을 보고 다시 확인해 주세요"
STALE = "다른 곳에서 먼저 고쳤어요. 새로 불러온 글을 보고 다시 고쳐 주세요"
logger = logging.getLogger("app")


class UploadError(Exception):
    """할 수 없는 까닭(사람이 읽는 말). API는 409로 돌려준다."""


# ---------- 올릴 글 ----------

def length(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def tag_list(raw: str) -> list[str]:
    """적은 해시태그를 #을 붙인 목록으로. 빈칸·쉼표·#으로 나누고 같은 것은 한 번만."""
    seen, tags = set(), []
    for word in re.split(r"[\s,#]+", raw):
        if word and word.casefold() not in seen:
            seen.add(word.casefold())
            tags.append("#" + word)
    return tags


def full_text(text: str, raw_tags: str) -> str:
    """유튜브에 보낼 설명: 설명 끝에 해시태그."""
    return "\n\n".join(part for part in (text.strip(), " ".join(tag_list(raw_tags))) if part)


def tag_count(text: str) -> int:
    return len(re.findall(r"(?:^|(?<=\s))#[^\s#]+", text))


def problems(title: str, text: str, raw_tags: str) -> list[dict]:
    """올릴 수 없는 까닭을 칸마다. 화면(lib/api/social.ts의 uploadProblems)과 같은 규칙·같은 말이다."""
    found = []

    def add(where: str, message: str) -> None:
        found.append({"field": where, "message": message})

    whole = full_text(text, raw_tags)
    if not title.strip():
        add("title", "제목을 적어 주세요.")
    if (over := length(title.strip()) - TITLE_MAX) > 0:
        add("title", f"제목을 {over}자 줄여 주세요.")
    if re.search("[<>]", title):
        add("title", "제목에는 < >를 쓸 수 없어요.")
    if (over := length(whole) - TEXT_MAX) > 0:
        add("description", f"해시태그까지 더해 {over:,}자 줄여 주세요.")
    if re.search("[<>]", text):
        add("description", "설명에는 < >를 쓸 수 없어요.")
    if (over := tag_count(whole) - TAGS_MAX) > 0:
        add("hashtags", f"해시태그를 {over}개 줄여 주세요. 설명에 적은 것까지 {TAGS_MAX}개를 넘으면 유튜브가 모두 무시해요.")
    if re.search("[<>]", raw_tags):
        add("hashtags", "해시태그에는 < >를 쓸 수 없어요.")
    return found


def instagram_problems(_title: str, text: str, raw_tags: str) -> list[dict]:
    """인스타에 올릴 수 없는 까닭(제목 칸은 없다). 화면(lib/api/social.ts의 instagramProblems)과 같은 규칙·같은 말이다."""
    found, whole = [], full_text(text, raw_tags)
    if (over := length(whole) - IG_TEXT_MAX) > 0:
        found.append({"field": "description", "message": f"해시태그까지 더해 {over:,}자 줄여 주세요."})
    if (over := len(re.findall(r"@[A-Za-z0-9_.]", whole)) - IG_MENTIONS_MAX) > 0:
        found.append({"field": "description", "message": f"@로 부르는 이름을 {over}개 줄여 주세요. {IG_MENTIONS_MAX}개까지 쓸 수 있어요."})
    if (over := len(re.findall(r"#[^\s#]", whole)) - IG_TAGS_MAX) > 0:
        found.append({"field": "hashtags",
                      "message": f"해시태그를 {over}개 줄여 주세요. 설명에 적은 것까지 {IG_TAGS_MAX}개까지 쓸 수 있어요."})
    return found


def find(session: Session, shortform_id: int, platform: str = PLATFORM) -> models.ShortformUpload | None:
    return session.scalar(select(models.ShortformUpload).where(
        models.ShortformUpload.shortform_id == shortform_id, models.ShortformUpload.platform == platform))


def _texts(sf: models.Shortform, row: models.ShortformUpload | None, platform: str) -> dict:
    if row is not None:
        return {"title": row.title, "description": row.description, "hashtags": row.hashtags, "synthetic": row.synthetic}
    return {"title": "", **PLACES[platform].parts(sf), "synthetic": True}


def _problems(texts: dict, platform: str) -> list[dict]:
    return PLACES[platform].problems(texts["title"], texts["description"], texts["hashtags"])


# ---------- 올릴 영상 ----------

def video_file(sf: models.Shortform, relative: str | None = None) -> Path | None:
    """완성 영상 파일(그 숏폼 폴더 안의 것만). 없으면 None."""
    relative = sf.video_path if relative is None else relative
    if not relative:
        return None
    path = (Path(get_settings().upload_dir) / relative).resolve()
    if jobs.shortform_dir(sf.id).resolve() not in path.parents or not path.is_file():
        return None
    return path


def not_ready(sf: models.Shortform) -> str:
    """최종 승인된 편만 올린다. 완성한 편을 다시 만드는 중이면 승인 시각이 남아 있어도 올리지 않는다."""
    if sf.status != models.SF_APPROVED or sf.final_approved_at is None:
        return ("완성한 편을 다시 만드는 중이라 지금은 올릴 수 없어요" if sf.final_approved_at is not None and sf.status != models.SF_CANCELLED
                else "영상을 최종 승인한 뒤 올릴 수 있어요")
    if video_file(sf) is None:
        return "올릴 영상 파일을 찾지 못했어요"
    return ""


# ---------- 보기 ----------

def view(session: Session, sf: models.Shortform, user: models.User, platform: str = PLATFORM) -> dict:
    place, row = PLACES[platform], find(session, sf.id, platform)
    account = accounts.account(session, user.id, platform)
    connection = place.connection(session, user)
    status = row.status if row else models.UPLOAD_DRAFT
    texts = _texts(sf, row, platform)
    size = row.video_size if row else 0
    out = {
        "platform": platform, "status": status, "version": row.version if row else 0, **texts,
        "limits": place.limits,
        "problems": _problems(texts, platform),
        "editable": status in models.UPLOAD_EDITABLE, "blocked": not_ready(sf),
        "connection": {"state": accounts.state_of(session, account), "problem": connection["problem"],
                       "channel_title": account.channel_title if account else ""},
        "progress": round(min(row.sent_bytes / size, 1.0), 2) if row and size else 0.0,
        "channel_title": row.channel_title if row else "",
        "error": row.error if row else "", "action": row.action if row and row.action != LOOK_ONLY else "",
        "url": row.url if row else "", "uploaded_at": as_utc(row.uploaded_at) if row else None,
        "visibility": row.visibility if row else "", "verifying": bool(row and status == models.UPLOAD_DONE and row.next_check_at),
    }
    if platform == models.SOCIAL_INSTAGRAM:
        out["connection"]["expires_at"] = connection["expires_at"]
        out["first"] = status == models.UPLOAD_DONE and _is_first(session, row)
    return out


def _is_first(session: Session, row: models.ShortformUpload) -> bool:
    """이 계정에 앱으로 처음 올린 편인가(남에게도 보이는지 한 번 봐 달라고 알린다)."""
    other = models.ShortformUpload
    return session.scalar(select(other.id).where(
        other.platform == row.platform, other.channel_id == row.channel_id, other.status == models.UPLOAD_DONE,
        other.id != row.id, other.uploaded_at < row.uploaded_at).limit(1)) is None


# ---------- 고치기·확인·올리기 ----------

def save(session: Session, sf: models.Shortform, version: int, *, title: str, text: str, hashtags: str, synthetic: bool,
         platform: str = PLATFORM) -> None:
    title = title if "title" in PLACES[platform].limits else ""  # 인스타에는 제목 칸이 없다
    values = {"title": title.replace("\x00", ""), "description": text.replace("\x00", "").replace("\r\n", "\n"),
              "hashtags": hashtags.replace("\x00", ""), "synthetic": synthetic}
    row = find(session, sf.id, platform)
    if row is None:
        if version:
            raise UploadError(STALE)
        session.add(models.ShortformUpload(shortform_id=sf.id, platform=platform, version=1, **values))
        try:
            session.commit()
        except IntegrityError:  # 다른 탭이 방금 만들었다
            session.rollback()
            raise UploadError(STALE) from None
        return
    if row.status not in models.UPLOAD_EDITABLE:
        raise UploadError("이미 올렸거나 올리는 중이라 여기서 고칠 수 없어요")
    changed = session.execute(update(models.ShortformUpload).where(
        models.ShortformUpload.id == row.id, models.ShortformUpload.version == version,
        models.ShortformUpload.status.in_(models.UPLOAD_EDITABLE)).values(version=version + 1, updated_at=now(), **values)
        .execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()
    if changed.rowcount != 1:
        raise UploadError(STALE)


def _refusal(session: Session, sf: models.Shortform, user: models.User, row: models.ShortformUpload | None, platform: str) -> str:
    place, status = PLACES[platform], row.status if row else models.UPLOAD_DRAFT
    if status == models.UPLOAD_DONE:
        return f"이미 {place.name}에 올린 편이에요"
    if status not in models.UPLOAD_EDITABLE:
        return "이미 올리는 중이거나 올라갔는지 확인하는 중이에요"
    if reason := not_ready(sf):
        return reason
    connection = place.connection(session, user)
    if connection["state"] == models.SOCIAL_NONE:
        return f"먼저 {place.name}를 연결해 주세요"
    if connection["state"] != models.SOCIAL_CONNECTED:
        return place.reconnect
    if connection["problem"]:
        return connection["problem"]
    # 인스타: 지난번에 게시를 불렀던 것은 그 계정의 열쇠로만 물을 수 있다
    if platform == models.SOCIAL_INSTAGRAM and row is not None and row.final_sent \
            and row.channel_id != accounts.account(session, user.id, platform).channel_id:
        return f"지난번에 올리던 계정({row.channel_title})으로 다시 연결한 뒤 올려 주세요. 그때 것이 올라갔는지 먼저 확인해야 해요"
    return next((p["message"] for p in _problems(_texts(sf, row, platform), platform)), "")


def _seen(sf: models.Shortform, account: models.SocialAccount, texts: dict, path: Path) -> str:
    stat = path.stat()
    what = [sf.id, account.platform, texts["title"].strip(), full_text(texts["description"], texts["hashtags"]), texts["synthetic"],
            sf.video_path, stat.st_size, stat.st_mtime_ns, as_utc(sf.final_approved_at).isoformat(), account.channel_id]
    return hashlib.sha256(json.dumps(what, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()


def preview(session: Session, sf: models.Shortform, user: models.User, platform: str = PLATFORM) -> dict:
    """마지막 확인에 보일 것. 보낼 그대로이고, seen을 start에 돌려줘야 올린다."""
    row = find(session, sf.id, platform)
    if reason := _refusal(session, sf, user, row, platform):
        raise UploadError(reason)
    account, texts, path = accounts.account(session, user.id, platform), _texts(sf, row, platform), video_file(sf)
    return {"seen": _seen(sf, account, texts, path), "channel_title": account.channel_title, "title": texts["title"].strip(),
            "description": texts["description"].strip(), "hashtags": tag_list(texts["hashtags"]), "synthetic": texts["synthetic"],
            "video_seconds": sf.video_seconds}


def start(session: Session, sf: models.Shortform, user: models.User, seen: str, platform: str = PLATFORM) -> None:
    """[○○에 공개로 올리기]: 확인한 그대로 줄에 세운다. 동시에 두 번 눌러도 하나만 선다(상태를 조건으로 한 번에 바꾼다)."""
    row = find(session, sf.id, platform)
    if reason := _refusal(session, sf, user, row, platform):
        raise UploadError(reason)
    account, texts, path = accounts.account(session, user.id, platform), _texts(sf, row, platform), video_file(sf)
    if _seen(sf, account, texts, path) != seen:
        raise UploadError(PLACES[platform].changed)
    if row is None:  # 앱이 채운 글 그대로 올린다: 그 글을 줄에 남긴다
        save(session, sf, 0, title=texts["title"], text=texts["description"], hashtags=texts["hashtags"], synthetic=texts["synthetic"],
             platform=platform)
        row = find(session, sf.id, platform)
    # 인스타는 지난 컨테이너와 게시를 불렀다는 표시를 남긴다: 워커가 그것부터 묻고, 올라가지 않은 것이 분명할 때만 새로 시작한다
    last = {} if platform == models.SOCIAL_INSTAGRAM and row.final_sent else {"session_enc": "", "final_sent": False}
    moved = session.execute(update(models.ShortformUpload).where(
        models.ShortformUpload.id == row.id, models.ShortformUpload.version == row.version,
        models.ShortformUpload.status.in_(models.UPLOAD_EDITABLE))
        .values(status=models.UPLOAD_QUEUED, version=row.version + 1, video_path=sf.video_path, video_size=path.stat().st_size,
                channel_id=account.channel_id, channel_title=account.channel_title, sent_bytes=0, **last,
                remote_id="", url="", visibility="", error="", action="", checks=0, checking_since=None, next_check_at=None,
                queued_at=now(), beat_at=None, uploaded_at=None, updated_at=now())
        .execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()
    if moved.rowcount != 1:
        raise UploadError("이미 올리는 중이거나 그사이 글이 바뀌었어요")
    logger.info("upload queued", extra=log(sf.id, "queued", platform))


def look_again(session: Session, sf: models.Shortform, user: models.User, platform: str = PLATFORM) -> None:
    """[다시 확인하기]: 올린 곳에서 읽기만 한다. 끝내 몰랐던 것은 올라갔는지, 올라간 것은 공개인지.

    모름에서 나가는 길은 여기뿐이라, 여기서 LOOK_ONLY를 적으면 그 뒤로 워커가 이어 보내지 않는다."""
    place, row = PLACES[platform], find(session, sf.id, platform)
    if row is None or row.status not in (models.UPLOAD_UNKNOWN, models.UPLOAD_DONE):
        raise UploadError("지금은 확인할 것이 없어요")
    account = accounts.account(session, user.id, platform)
    if accounts.state_of(session, account) != models.SOCIAL_CONNECTED:
        raise UploadError(place.reconnect)
    if account.channel_id != row.channel_id:
        raise UploadError(f"올릴 때 쓴 {place.account_to.format(row.channel_title)} 다시 연결한 뒤 확인해 주세요")
    values = {"next_check_at": now(), "checks": 0, "updated_at": now()}
    if row.status == models.UPLOAD_UNKNOWN:
        values |= {"status": models.UPLOAD_CHECKING, "checking_since": now(), "error": "", "action": LOOK_ONLY}
    session.execute(update(models.ShortformUpload).where(models.ShortformUpload.id == row.id, models.ShortformUpload.status == row.status)
                    .values(**values).execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()


def refuse_delete(session: Session, shortform_id: int) -> str:
    """숏폼을 지우기 전에. 올리는 중에 지우면 올라갔는지 영영 알 수 없다."""
    for platform, place in PLACES.items():
        row = find(session, shortform_id, platform)
        if row and row.status in models.UPLOAD_ACTIVE:
            return f"{place.name}에 올리는 중이거나 확인하는 중이에요. 끝난 뒤 지워 주세요"
    return ""


def forget(session: Session, shortform_id: int) -> None:
    """지우는 숏폼의 올린 기록도(커밋은 부르는 쪽이). 유튜브의 영상과 인스타의 릴스는 그대로 있다."""
    session.execute(delete(models.ShortformUpload).where(models.ShortformUpload.shortform_id == shortform_id))


def log(shortform_id: int, stage: str, platform: str = PLATFORM) -> dict:
    return {"job_id": f"shortform-{shortform_id}", "stage": f"upload_{stage}", "service": platform}


def log_ai_label(shortform_id: int, shown, platform: str = PLATFORM) -> None:
    """올린 뒤 그곳의 답에서 읽은 AI 표시: on | off | none(답에 없음)."""
    state = ("on" if shown else "off") if isinstance(shown, bool) else "none"
    logger.info("upload ai label", extra={**log(shortform_id, "ai_label", platform), "state": state})


# ---------- 올릴 곳 ----------

@dataclass(frozen=True)
class Place:
    name: str
    account_to: str  # "이 채널로"
    reconnect: str
    changed: str
    limits: dict  # 화면에 보이는 칸과 한도
    parts: Callable  # 저장한 적 없을 때 먼저 채울 글
    problems: Callable
    connection: Callable  # (session, user) → 연결 상태


PLACES = {
    models.SOCIAL_YOUTUBE: Place(
        "유튜브", "채널({})로", accounts.RECONNECT, CHANGED, {"title": TITLE_MAX, "description": TEXT_MAX, "hashtags": TAGS_MAX},
        description.youtube_parts, problems, accounts.view),
    models.SOCIAL_INSTAGRAM: Place(
        "인스타", "계정({})으로", instagram.RECONNECT, IG_CHANGED, {"description": IG_TEXT_MAX, "hashtags": IG_TAGS_MAX},
        description.instagram_parts, instagram_problems, instagram.view),
}
