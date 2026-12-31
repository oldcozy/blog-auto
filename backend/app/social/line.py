"""올리기 줄(shortform_uploads) 하나를 다룰 때 유튜브(runner.py)와 인스타(ig_runner.py)가 같이 쓰는 것."""

from datetime import timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import models
from app.db import SessionLocal
from app.social import uploads, vault
from app.timeutil import as_utc, now

QUEUE_LIMIT = timedelta(minutes=30)  # 누른 뒤 이보다 늦으면 올리지 않는다(워커가 꺼져 있다가 뜻밖의 때 공개되지 않게)
RESUME_LIMIT = timedelta(hours=2)  # 누른 뒤 이 안에만 이어서 한다
CHECK_LIMIT = timedelta(hours=2)  # 이만큼 확인해도 모르면 unknown
CHECK_WAITS = (5, 10, 20, 40, 60, 120, 300)  # 확인 사이(초). 끝까지 가면 마지막 값을 되풀이


def change(row_id: int, expected: tuple[str, ...], *where, **values) -> bool:
    """상태가 expected일 때만(where도 맞을 때만) 바꾼다. 바뀌었으면 True."""
    with SessionLocal() as session:
        done = session.execute(update(models.ShortformUpload).where(
            models.ShortformUpload.id == row_id, models.ShortformUpload.status.in_(expected), *where)
            .values(updated_at=now(), **values).execution_options(synchronize_session=False))
        session.commit()
        return done.rowcount == 1


def first(platform: str, *where, order=models.ShortformUpload.id) -> int | None:
    with SessionLocal() as session:
        return session.scalar(select(models.ShortformUpload.id).where(
            models.ShortformUpload.platform == platform, *where).order_by(order).limit(1))


class Upload:
    """줄 하나를 다루는 동안의 값(세션을 닫고 쓴다)."""

    def __init__(self, session: Session, row: models.ShortformUpload):
        self.id, self.shortform_id = row.id, row.shortform_id
        sf = session.get(models.Shortform, row.shortform_id)
        self.owner_id = sf.owner_id if sf else None
        owner = session.get(models.User, self.owner_id) if self.owner_id else None
        self.problem = "" if sf and owner and not owner.disabled else "숏폼이나 계정을 찾지 못했어요."
        self.not_ready = uploads.not_ready(sf) if sf else ""
        # 누른 뒤에 새로 승인했으면 그사이 다시 만든 편이다(파일 이름은 같다)
        self.same_video = bool(sf and row.queued_at and sf.final_approved_at and sf.video_path == row.video_path
                               and as_utc(sf.final_approved_at) <= as_utc(row.queued_at))
        self.path: Path | None = uploads.video_file(sf, row.video_path) if sf else None
        self.size = row.video_size
        self.title, self.synthetic = row.title.strip(), row.synthetic
        self.text = uploads.full_text(row.description, row.hashtags)
        self.channel_id, self.channel_title = row.channel_id, row.channel_title
        self.final_sent, self.checks = row.final_sent, row.checks
        self.queued_at, self.beat_at, self.checking_since = as_utc(row.queued_at), as_utc(row.beat_at), as_utc(row.checking_since)
        self.remote_id, self.visibility = row.remote_id, row.visibility
        self.look_only = row.action == uploads.LOOK_ONLY
        self.session = ""  # 유튜브 이어 올리기 주소, 인스타 컨테이너 번호
        if row.session_enc:
            try:
                self.session = vault.unseal(row.session_enc, self.purpose)
            except vault.Locked:
                self.session = ""
        self.had_session = bool(row.session_enc)

    @classmethod
    def load(cls, row_id: int):
        with SessionLocal() as session:
            return cls(session, session.get(models.ShortformUpload, row_id))

    @property
    def purpose(self) -> str:
        return f"upload:{self.id}"

    def stop(self) -> tuple[str, str] | None:
        """더 보내면 안 되는 까닭(말, 기록용 이름). 처음 보낼 때, 조각마다, 이어 보낼 때, 게시 직전에 모두 이것을 본다."""
        if self.problem or self.not_ready:
            return self.problem or f"{self.not_ready}.", "not_ready"
        if not self.same_video or self.path is None or not self.path.is_file() or self.path.stat().st_size != self.size:
            return "누른 뒤 영상이 바뀌었어요. 바뀐 영상을 보고 다시 올려 주세요.", "video_changed"
        return None

    def late(self, limit: timedelta) -> bool:
        return self.queued_at is None or now() - self.queued_at > limit
