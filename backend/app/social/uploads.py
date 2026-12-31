"""올릴 글(제목·설명·해시태그)과 마지막 확인, 줄에 세우기. 실제로 보내는 일은 runner.py가 한다.

- 줄에 서는 길은 start() 하나이고 사용자가 마지막 확인에서 누를 때만 부른다.
- 마지막 확인 때 본 것의 표시(seen)를 start에 돌려주고, 그사이 글·영상·채널·승인이 바뀌었으면 올리지 않는다.
- 글자 수는 UTF-16 단위로 센다(화면의 JS와 같고, 글자마다 1 이상이라 유튜브 한도를 넘지 않는다).
"""

import hashlib
import json
import logging
import re
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings
from app.shortform import description, jobs
from app.social import accounts
from app.timeutil import as_utc, now

PLATFORM = models.SOCIAL_YOUTUBE
TITLE_MAX, TEXT_MAX, TAGS_MAX = 100, 5000, 60  # 유튜브 한도(해시태그가 60개를 넘으면 모두 무시된다)
LOOK_ONLY = "look"  # 확인 중(checking)의 action 칸에 적는 표시: 모름(unknown)이었던 편이라 읽기만 하고 아무것도 보내지 않는다
KEEP_MAX = 20000  # 한도를 넘긴 글도 저장은 한다(잃지 않게). 이보다 길면 받지 않는다
CHANGED = "그사이 글이나 영상, 채널이 바뀌었어요. 바뀐 것을 보고 다시 확인해 주세요"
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


def find(session: Session, shortform_id: int) -> models.ShortformUpload | None:
    return session.scalar(select(models.ShortformUpload).where(
        models.ShortformUpload.shortform_id == shortform_id, models.ShortformUpload.platform == PLATFORM))


def _texts(sf: models.Shortform, row: models.ShortformUpload | None) -> dict:
    if row is not None:
        return {"title": row.title, "description": row.description, "hashtags": row.hashtags, "synthetic": row.synthetic}
    return {**description.youtube_parts(sf), "synthetic": True}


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

def view(session: Session, sf: models.Shortform, user: models.User) -> dict:
    row = find(session, sf.id)
    account = accounts.account(session, user.id)
    status = row.status if row else models.UPLOAD_DRAFT
    texts = _texts(sf, row)
    size = row.video_size if row else 0
    return {
        "platform": PLATFORM, "status": status, "version": row.version if row else 0, **texts,
        "limits": {"title": TITLE_MAX, "description": TEXT_MAX, "hashtags": TAGS_MAX},
        "problems": problems(texts["title"], texts["description"], texts["hashtags"]),
        "editable": status in models.UPLOAD_EDITABLE, "blocked": not_ready(sf),
        "connection": {"state": accounts.state_of(session, account), "problem": accounts.view(session, user)["problem"],
                       "channel_title": account.channel_title if account else ""},
        "progress": round(min(row.sent_bytes / size, 1.0), 2) if row and size else 0.0,
        "channel_title": row.channel_title if row else "",
        "error": row.error if row else "", "action": row.action if row and row.action != LOOK_ONLY else "",
        "url": row.url if row else "", "uploaded_at": as_utc(row.uploaded_at) if row else None,
        "visibility": row.visibility if row else "", "verifying": bool(row and status == models.UPLOAD_DONE and row.next_check_at),
    }


# ---------- 고치기·확인·올리기 ----------

def save(session: Session, sf: models.Shortform, version: int, *, title: str, text: str, hashtags: str, synthetic: bool) -> None:
    values = {"title": title.replace("\x00", ""), "description": text.replace("\x00", "").replace("\r\n", "\n"),
              "hashtags": hashtags.replace("\x00", ""), "synthetic": synthetic}
    row = find(session, sf.id)
    if row is None:
        if version:
            raise UploadError(STALE)
        session.add(models.ShortformUpload(shortform_id=sf.id, platform=PLATFORM, version=1, **values))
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


def _refusal(session: Session, sf: models.Shortform, user: models.User, row: models.ShortformUpload | None) -> str:
    status = row.status if row else models.UPLOAD_DRAFT
    if status == models.UPLOAD_DONE:
        return "이미 유튜브에 올린 편이에요"
    if status not in models.UPLOAD_EDITABLE:
        return "이미 올리는 중이거나 올라갔는지 확인하는 중이에요"
    if reason := not_ready(sf):
        return reason
    connection = accounts.view(session, user)
    if connection["state"] == models.SOCIAL_NONE:
        return "먼저 유튜브를 연결해 주세요"
    if connection["state"] != models.SOCIAL_CONNECTED:
        return accounts.RECONNECT
    if connection["problem"]:
        return connection["problem"]
    texts = _texts(sf, row)
    return next((p["message"] for p in problems(texts["title"], texts["description"], texts["hashtags"])), "")


def _seen(sf: models.Shortform, account: models.SocialAccount, texts: dict, path: Path) -> str:
    stat = path.stat()
    what = [sf.id, PLATFORM, texts["title"].strip(), full_text(texts["description"], texts["hashtags"]), texts["synthetic"],
            sf.video_path, stat.st_size, stat.st_mtime_ns, as_utc(sf.final_approved_at).isoformat(), account.channel_id]
    return hashlib.sha256(json.dumps(what, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()


def preview(session: Session, sf: models.Shortform, user: models.User) -> dict:
    """마지막 확인에 보일 것. 보낼 그대로이고, seen을 start에 돌려줘야 올린다."""
    row = find(session, sf.id)
    if reason := _refusal(session, sf, user, row):
        raise UploadError(reason)
    account, texts, path = accounts.account(session, user.id), _texts(sf, row), video_file(sf)
    return {"seen": _seen(sf, account, texts, path), "channel_title": account.channel_title, "title": texts["title"].strip(),
            "description": texts["description"].strip(), "hashtags": tag_list(texts["hashtags"]), "synthetic": texts["synthetic"],
            "video_seconds": sf.video_seconds}


def start(session: Session, sf: models.Shortform, user: models.User, seen: str) -> None:
    """[유튜브에 공개로 올리기]: 확인한 그대로 줄에 세운다. 동시에 두 번 눌러도 하나만 선다(상태를 조건으로 한 번에 바꾼다)."""
    row = find(session, sf.id)
    if reason := _refusal(session, sf, user, row):
        raise UploadError(reason)
    account, texts, path = accounts.account(session, user.id), _texts(sf, row), video_file(sf)
    if _seen(sf, account, texts, path) != seen:
        raise UploadError(CHANGED)
    if row is None:  # 앱이 채운 글 그대로 올린다: 그 글을 줄에 남긴다
        save(session, sf, 0, title=texts["title"], text=texts["description"], hashtags=texts["hashtags"], synthetic=texts["synthetic"])
        row = find(session, sf.id)
    moved = session.execute(update(models.ShortformUpload).where(
        models.ShortformUpload.id == row.id, models.ShortformUpload.version == row.version,
        models.ShortformUpload.status.in_(models.UPLOAD_EDITABLE))
        .values(status=models.UPLOAD_QUEUED, version=row.version + 1, video_path=sf.video_path, video_size=path.stat().st_size,
                channel_id=account.channel_id, channel_title=account.channel_title, session_enc="", sent_bytes=0, final_sent=False,
                remote_id="", url="", visibility="", error="", action="", checks=0, checking_since=None, next_check_at=None,
                queued_at=now(), beat_at=None, uploaded_at=None, updated_at=now())
        .execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()
    if moved.rowcount != 1:
        raise UploadError("이미 올리는 중이거나 그사이 글이 바뀌었어요")
    logger.info("upload queued", extra=log(sf.id, "queued"))


def look_again(session: Session, sf: models.Shortform, user: models.User) -> None:
    """[다시 확인하기]: 유튜브에서 읽기만 한다. 끝내 몰랐던 것은 올라갔는지, 올라간 것은 공개인지.

    모름에서 나가는 길은 여기뿐이라, 여기서 LOOK_ONLY를 적으면 그 뒤로 워커가 이어 보내지 않는다."""
    row = find(session, sf.id)
    if row is None or row.status not in (models.UPLOAD_UNKNOWN, models.UPLOAD_DONE):
        raise UploadError("지금은 확인할 것이 없어요")
    account = accounts.account(session, user.id)
    if accounts.state_of(session, account) != models.SOCIAL_CONNECTED:
        raise UploadError(accounts.RECONNECT)
    if account.channel_id != row.channel_id:
        raise UploadError(f"올릴 때 쓴 채널({row.channel_title})로 다시 연결한 뒤 확인해 주세요")
    values = {"next_check_at": now(), "checks": 0, "updated_at": now()}
    if row.status == models.UPLOAD_UNKNOWN:
        values |= {"status": models.UPLOAD_CHECKING, "checking_since": now(), "error": "", "action": LOOK_ONLY}
    session.execute(update(models.ShortformUpload).where(models.ShortformUpload.id == row.id, models.ShortformUpload.status == row.status)
                    .values(**values).execution_options(synchronize_session=False))
    session.commit()
    session.expire_all()


def refuse_delete(session: Session, shortform_id: int) -> str:
    """숏폼을 지우기 전에. 올리는 중에 지우면 올라갔는지 영영 알 수 없다."""
    row = find(session, shortform_id)
    return "유튜브에 올리는 중이거나 확인하는 중이에요. 끝난 뒤 지워 주세요" if row and row.status in models.UPLOAD_ACTIVE else ""


def forget(session: Session, shortform_id: int) -> None:
    """지우는 숏폼의 올린 기록도(커밋은 부르는 쪽이). 유튜브의 영상은 그대로 있다."""
    session.execute(delete(models.ShortformUpload).where(models.ShortformUpload.shortform_id == shortform_id))


def log(shortform_id: int, stage: str) -> dict:
    return {"job_id": f"shortform-{shortform_id}", "stage": f"upload_{stage}", "service": PLATFORM}
