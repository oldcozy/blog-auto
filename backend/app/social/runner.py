"""워커 안에서 따로 도는 올리기 줄(글·영상 만드는 줄과 상관없다). 한 번에 한 편.

두 번 올리지 않는 근거:
1. queued → uploading은 상태를 조건으로 한 번에 바꾼 쪽만 시작한다.
2. 이어 올리기 주소를 저장한 뒤에야 파일을 보낸다. 주소 하나는 영상 하나만 만들므로, 끊기면 같은 주소에 묻고 이어 보낸다.
3. 마지막 조각을 보내기 직전에 final_sent를 적고, 한 번 적으면 이번 올리기가 끝날 때까지 지우지 않는다. 적히기 전에는 영상이 생겼을 수 없다.
4. final_sent 뒤에는 유튜브가 "이 영상은 안 된다"거나 "다 받지 못했다"고 답한 때만 실패(다시 올리기 가능)로 끝낸다. 주소가 만료되면 내 업로드
   목록에서 찾되, 목록에 없다는 것은 증거로 보지 않는다(늦게 뜸, 제목이 바뀜, 시계 차이): unknown으로 끝내고 다시 올리지 않는다.
5. unknown이 된 편에는 다시는 보내지 않는다(그사이 사용자가 직접 올렸을 수 있다). [다시 확인하기]는 읽기만 하고 done이나 unknown으로만 끝난다.
새 올리기를 스스로 시작하는 길은 없다: 여기서는 사용자가 줄에 세운 것(queued)만 집고, 오래 기다린 것은 올리지 않고 되돌린다.
"""

import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app import models
from app.db import SessionLocal
from app.social import accounts, google, instagram, uploads, vault
from app.timeutil import as_utc, now

CHUNK = 4 * 1024 * 1024  # 256KB의 배수여야 한다
QUEUE_LIMIT = timedelta(minutes=30)  # 누른 뒤 이보다 늦으면 올리지 않는다(워커가 꺼져 있다가 뜻밖의 때 공개되지 않게)
RESUME_LIMIT = timedelta(hours=2)  # 누른 뒤 이 안에만 이어 보낸다
CHECK_LIMIT = timedelta(hours=2)  # 이만큼 확인해도 모르면 unknown
LIST_WAIT = timedelta(minutes=30)  # 마지막으로 보낸 뒤 이만큼은 내 업로드 목록에 뜨기를 기다린다. 그래도 없으면 unknown
SEND_SETTLED = timedelta(minutes=10)  # 끊긴 마지막 조각이 뒤늦게 닿을 수 있는 동안(보내기 한 번은 길어야 몇 분)
LIST_PAGES = 4
CHECK_WAITS = (5, 10, 20, 40, 60, 120, 300)  # 확인 사이(초). 끝까지 가면 마지막 값을 되풀이
VERIFY_WAITS = (5, 60, 300, 900, 3600)  # 올린 뒤 공개 상태를 읽는 사이(초)
START_TRIES = 3
ACCOUNT_EVERY = timedelta(days=1)
ACCOUNT_LOOK_SECONDS = 3600

NOTHING = "유튜브에 올라간 것은 없어요."
BY_HAND = ("두 번 올라가지 않게 앱에서는 다시 올리지 않아요. 유튜브에서 내 영상 목록을 봐 주세요. "
           "정말 없으면 영상을 내려받아 유튜브 앱에서 직접 올려 주세요.")
UNKNOWN = f"올라갔는지 끝내 확인하지 못했어요. {BY_HAND}"
CUT_OFF = f"유튜브가 이 영상을 끝까지 받지 못했다고 답했어요. {BY_HAND}"  # 직접 올렸을 수 있어 "올라간 것은 없어요"라고는 하지 않는다
REASONS = {
    "quotaExceeded": "앱에서 하루에 올릴 수 있는 수를 다 썼어요. 내일 다시 올려 주세요.",
    "uploadLimitExceeded": "이 채널이 지금 올릴 수 있는 영상 수를 다 썼어요. 하루쯤 지난 뒤 다시 올려 주세요.",
    "youtubeSignupRequired": "연결한 구글 계정에 유튜브 채널이 없어요. 유튜브에서 채널을 만든 뒤 다시 연결해 주세요.",
    "invalidTitle": "유튜브가 제목을 받아 주지 않았어요. 제목을 고쳐 주세요.",
    "invalidDescription": "유튜브가 설명을 받아 주지 않았어요. 설명을 고쳐 주세요.",
    "accessNotConfigured": "구글 앱에서 YouTube Data API v3이 꺼져 있어요. 관리자가 구글 화면에서 켠 뒤 다시 올려 주세요.",
    "SERVICE_DISABLED": "구글 앱에서 YouTube Data API v3이 꺼져 있어요. 관리자가 구글 화면에서 켠 뒤 다시 올려 주세요.",
}
ABOUT_VIDEO = {"uploadLimitExceeded", "invalidTitle", "invalidDescription"}  # 이 영상을 받지 않겠다는 분명한 답(마지막 조각에 와도 믿는다)
logger = logging.getLogger("worker")


def _update(row_id: int, expected: tuple[str, ...], **values) -> bool:
    """상태가 expected일 때만 바꾼다. 바뀌었으면 True."""
    with SessionLocal() as session:
        done = session.execute(update(models.ShortformUpload).where(
            models.ShortformUpload.id == row_id, models.ShortformUpload.status.in_(expected))
            .values(updated_at=now(), **values).execution_options(synchronize_session=False))
        session.commit()
        return done.rowcount == 1


class _Upload:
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
        self.channel_id, self.final_sent, self.checks = row.channel_id, row.final_sent, row.checks
        self.queued_at, self.beat_at, self.checking_since = as_utc(row.queued_at), as_utc(row.beat_at), as_utc(row.checking_since)
        self.remote_id = row.remote_id
        self.look_only = row.action == uploads.LOOK_ONLY
        self.token = ""
        self.url = ""
        if row.session_enc:
            try:
                self.url = vault.unseal(row.session_enc, self.purpose)
            except vault.Locked:
                self.url = ""
        self.had_url = bool(row.session_enc)

    @property
    def purpose(self) -> str:
        return f"upload:{self.id}"

    def stop(self) -> tuple[str, str] | None:
        """더 보내면 안 되는 까닭(말, 기록용 이름). 처음 보낼 때, 조각마다, 이어 보낼 때 모두 이것을 본다."""
        if self.problem or self.not_ready:
            return self.problem or f"{self.not_ready}.", "not_ready"
        if not self.same_video or self.path is None or not self.path.is_file() or self.path.stat().st_size != self.size:
            return "누른 뒤 영상이 바뀌었어요. 바뀐 영상을 보고 다시 올려 주세요.", "video_changed"
        return None

    def sign_in(self) -> None:
        """누를 때와 같은 채널의 열쇠를 받는다. google.GoogleError를 던질 수 있다."""
        with SessionLocal() as session:
            account = accounts.account(session, self.owner_id)
            if account is not None and account.channel_id and account.channel_id != self.channel_id:
                raise google.ConnectionLost("other_channel")
            self.token = accounts.access(session, self.owner_id)

    def lost(self) -> None:
        with SessionLocal() as session:
            accounts.mark_lost(session, self.owner_id)

    # ---------- 끝맺기 ----------

    def failed(self, message: str, action: str = "retry", reason: str = "") -> None:
        """올라간 것이 없다고 확인된 때만 부른다. 다시 올리기는 사용자가 마지막 확인부터."""
        _update(self.id, models.UPLOAD_ACTIVE, status=models.UPLOAD_FAILED, error=f"{message} {NOTHING}", action=action,
                session_enc="", next_check_at=None, checking_since=None)
        logger.warning("upload failed", extra={**uploads.log(self.shortform_id, "failed"), "error": reason or None})

    def refused(self, reason: str) -> None:
        self.failed(REASONS.get(reason, "유튜브가 이 영상을 받아 주지 않았어요."), reason=reason)

    def disconnected(self) -> None:
        self.failed(accounts.RECONNECT + ".", action="reconnect", reason="connection")

    def unknown(self, message: str = UNKNOWN, action: str = "") -> None:
        _update(self.id, models.UPLOAD_ACTIVE, status=models.UPLOAD_UNKNOWN, error=message, action=action, next_check_at=None)
        logger.warning("upload result unknown", extra=uploads.log(self.shortform_id, "unknown"))

    def done(self, video_id: str) -> None:
        _update(self.id, models.UPLOAD_ACTIVE, status=models.UPLOAD_DONE, remote_id=video_id,
                url=f"https://www.youtube.com/shorts/{video_id}", uploaded_at=now(), sent_bytes=self.size, session_enc="",
                error="", action="", checks=0, checking_since=None, visibility="", next_check_at=now())
        logger.info("upload done", extra=uploads.log(self.shortform_id, "done"))

    def to_checking(self, reason: str = "") -> None:
        """응답을 못 받았다: 다시 올리지 않고 올라갔는지부터 확인한다."""
        _update(self.id, (models.UPLOAD_UPLOADING, models.UPLOAD_CHECKING), status=models.UPLOAD_CHECKING, checks=0,
                checking_since=self.checking_since or now(), next_check_at=now() + timedelta(seconds=CHECK_WAITS[0]))
        logger.warning("upload interrupted, checking first", extra={**uploads.log(self.shortform_id, "checking"), "error": reason or None})

    def later(self) -> None:
        """아직 모른다: 조금 뒤 다시 확인한다. 너무 오래면 끝낸다."""
        if self.checking_since and now() - self.checking_since > CHECK_LIMIT:
            if self.final_sent:
                return self.unknown()
            return self.failed("유튜브에 닿지 못해 다 보내지 못했어요.", reason="unreachable")
        wait = CHECK_WAITS[min(self.checks, len(CHECK_WAITS) - 1)]
        _update(self.id, (models.UPLOAD_CHECKING,), checks=self.checks + 1, next_check_at=now() + timedelta(seconds=wait))


def _load(row_id: int) -> _Upload:
    with SessionLocal() as session:
        return _Upload(session, session.get(models.ShortformUpload, row_id))


# ---------- 새로 올리기 ----------

def start(row_id: int) -> None:
    if not _update(row_id, (models.UPLOAD_QUEUED,), status=models.UPLOAD_UPLOADING, beat_at=now()):
        return
    up = _load(row_id)
    if up.queued_at is None or now() - up.queued_at > QUEUE_LIMIT:
        return up.failed("차례를 너무 오래 기다려 올리지 않았어요.", reason="too_late")
    if stop := up.stop():
        return up.failed(stop[0], reason=stop[1])
    try:
        url = _open(up)
    except google.ConnectionLost:
        return up.disconnected()
    except google.AppRejected:
        return up.failed(accounts.APP_WRONG + ".", reason="app")
    except google.Unreachable as exc:
        return up.failed("유튜브에 연결하지 못했어요. 잠시 뒤 다시 올려 주세요.", reason=exc.reason)
    except google.GoogleError as exc:
        return up.refused(exc.reason)
    # 주소를 저장하지 못하면 여기서 멈춘다(예외): 보낸 것이 없으므로 다음 차례에 실패로 닫힌다
    if not _update(row_id, (models.UPLOAD_UPLOADING,), session_enc=vault.seal(url, up.purpose)):
        return
    up.url = url
    logger.info("upload started", extra=uploads.log(up.shortform_id, "uploading"))
    _send(up, 0)


def _open(up: _Upload) -> str:
    """이어 올리기 주소 받기. 이 단계에서는 끊겨도 영상이 생기지 않아 몇 번 다시 해도 된다."""
    for attempt in range(START_TRIES):
        try:
            up.sign_in()
            return google.open_session(up.token, up.title, up.text, up.synthetic, up.size)
        except google.Unreachable:
            if attempt == START_TRIES - 1:
                raise
            time.sleep(2 ** attempt)
    raise google.Unreachable("no_try")


def _send(up: _Upload, offset: int) -> None:
    """offset부터 끝까지 조각으로 보낸다. 조금이라도 모르겠으면 checking으로 넘긴다."""
    stuck = 0
    try:
        source = up.path.open("rb")
    except OSError:
        return _stopped(up, "올리던 영상 파일이 없어졌어요.", "no_file")
    with source:
        while True:
            source.seek(offset)
            data = source.read(min(CHUNK, up.size - offset))
            if stop := _load(up.id).stop() or (None if data else ("올리는 도중에 영상 파일이 바뀌었어요.", "video_changed")):
                return _stopped(up, *stop)  # 보내는 사이 승인이 풀렸거나 영상이 바뀌었다
            last = offset + len(data) >= up.size
            up.final_sent = up.final_sent or last
            # 보내기 전에 적는다: 여기서 꺼져도 "마지막 조각을 보냈을 수 있다"가 남는다
            if not _update(up.id, (models.UPLOAD_UPLOADING,), beat_at=now(), sent_bytes=offset, final_sent=up.final_sent):
                return
            got = google.send(up.token, up.url, data, offset, up.size)
            if got.kind == "done":
                return up.done(got.video["id"])
            if got.kind == "refused" and (not up.final_sent or got.reason in ABOUT_VIDEO):
                return up.refused(got.reason)
            if got.kind != "more" or got.offset >= up.size:
                return up.to_checking(got.reason)
            stuck = stuck + 1 if got.offset <= offset else 0
            if stuck >= 3:
                return up.to_checking("no_progress")
            offset = got.offset


def _stopped(up: _Upload, message: str, reason: str) -> None:
    """보내다 말았다. 마지막 조각을 보낸 적이 있으면 실패로 정하지 않고 유튜브에 먼저 묻는다."""
    return up.to_checking(reason) if up.final_sent else up.failed(message, reason=reason)


# ---------- 올라갔는지 확인 ----------

def check(row_id: int) -> None:
    # 이 걸음이 예외로 끝나도 다른 일을 막고 되풀이하지 않게 다음 차례를 먼저 미룬다
    if not _update(row_id, (models.UPLOAD_CHECKING,), next_check_at=now() + timedelta(seconds=CHECK_WAITS[-1])):
        return
    up = _load(row_id)
    if up.problem:
        return up.unknown() if up.final_sent else up.failed(up.problem, reason="no_owner")
    if not up.had_url and not up.final_sent:
        return up.failed("올리기 전에 멈췄어요.", reason="no_session")
    try:
        up.sign_in()
        if up.url:
            got = google.ask_session(up.token, up.url, up.size)
        else:  # 주소를 풀 수 없다: 목록으로만 확인한다
            got = google.Outcome("gone")
        if got.kind == "done":
            return up.done(got.video["id"])
        if got.kind == "refused" and not up.final_sent:
            return up.refused(got.reason)
        if got.kind == "more" and got.offset < up.size:
            if up.look_only:  # 모름이었던 편은 이어 보내지 않는다. 사용자가 직접 올린 것이 있는지만 본다
                return _compare(up, CUT_OFF, SEND_SETTLED)
            return _resume(up, got.offset)
        if got.kind in ("gone", "refused"):  # 묻는 말에 온 거절은 영상이 없다는 뜻이 아니다: 목록을 본다
            return _compare(up)
        return up.later()
    except google.ConnectionLost:
        if up.final_sent:
            return up.unknown("유튜브 연결이 풀려 올라갔는지 확인하지 못했어요. 다시 연결한 뒤 [다시 확인하기]를 눌러 주세요.", action="reconnect")
        return up.disconnected()
    except google.GoogleError:
        return up.later()


def _resume(up: _Upload, offset: int) -> None:
    """유튜브가 아직 다 받지 못했다고 했다(영상 없음): 같은 주소에 이어 보낸다. 보내면 안 되게 됐으면 주소를 버리고 끝낸다."""
    late = up.queued_at is None or now() - up.queued_at > RESUME_LIMIT
    if stop := up.stop() or (("올리다가 멈춘 지 오래됐어요.", "too_late") if late else None):
        if up.final_sent and (up.beat_at is None or now() - up.beat_at < SEND_SETTLED):
            return up.later()  # 끊긴 마지막 조각이 아직 가는 중일 수 있다: 조금 뒤에도 "덜 받음"인지 다시 묻는다
        return up.failed(stop[0], reason=stop[1])
    if _update(up.id, (models.UPLOAD_CHECKING,), status=models.UPLOAD_UPLOADING, beat_at=now(), next_check_at=None):
        _send(up, offset)


def _plain(text: str) -> str:
    return " ".join(text.split())


def _when(text: str) -> datetime | None:
    try:
        return as_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


def _compare(up: _Upload, message: str = UNKNOWN, wait: timedelta = LIST_WAIT) -> None:
    """이어 올리기 주소로는 알 수 없다: 마지막 조각을 보냈다면 내 업로드 목록에서 제목·설명·시각으로 찾는다. 못 찾아도 실패로 정하지 않는다.
    마지막으로 보낸 지 wait가 지나도 없으면 message를 적고 unknown으로 끝낸다."""
    if not up.final_sent:
        return up.failed("다 보내기 전에 올리기가 끊겼어요.", reason="session_gone")
    channel = google.my_channel(up.token)
    if channel is None or channel["id"] != up.channel_id or not channel["uploads"]:
        return up.later()
    since = (up.queued_at or now()) - timedelta(minutes=5)
    same, alike, page = [], [], ""
    for _ in range(LIST_PAGES):
        items, page = google.recent_uploads(up.token, channel["uploads"], page)
        for item in items:
            at = _when(item["at"])
            if (at is None or at >= since) and _plain(item["title"]) == _plain(up.title) and google.VIDEO_ID.match(item["id"]):
                (same if _plain(item["description"]) == _plain(up.text) else alike).append(item["id"])
        times = [t for t in (_when(item["at"]) for item in items) if t]
        if not page or (times and max(times) < since):
            break
    if len(same) == 1:
        return up.done(same[0])
    if same or alike or up.beat_at is None or now() - up.beat_at > wait:  # 비슷한 것뿐이거나, 기다려도 없다
        return up.unknown(message)
    up.later()


# ---------- 올린 뒤 공개 상태 ----------

def verify(row_id: int) -> None:
    """실제 공개 상태를 유튜브에서 읽는다: public | private | unlisted | rejected | missing. 못 읽으면 비워 둔다."""
    up = _load(row_id)
    values: dict = {}
    settled = False
    try:
        up.sign_in()
        status = google.video_status(up.token, up.remote_id)
        if status is None:
            values["visibility"] = "missing"
        elif status.get("uploadStatus") in ("rejected", "failed", "deleted"):
            values["visibility"], settled = "rejected", True
        elif status.get("privacyStatus") in ("public", "private", "unlisted"):
            values["visibility"], settled = status["privacyStatus"], status.get("uploadStatus") == "processed"
    except google.ConnectionLost:
        settled = True
    except google.GoogleError:
        pass
    over = settled or up.checks >= len(VERIFY_WAITS) - 1
    _update(row_id, (models.UPLOAD_DONE,), checks=up.checks + 1,
            next_check_at=None if over else now() + timedelta(seconds=VERIFY_WAITS[up.checks + 1]), **values)
    logger.info("upload visibility read", extra={**uploads.log(up.shortform_id, "verify"), "state": values.get("visibility") or "unread"})


# ---------- 차례 ----------

def _first(*where, order=models.ShortformUpload.id) -> int | None:
    with SessionLocal() as session:
        return session.scalar(select(models.ShortformUpload.id).where(
            models.ShortformUpload.platform == models.SOCIAL_YOUTUBE, *where).order_by(order).limit(1))


def tick() -> bool:
    """할 일 하나를 한다. 없으면 False. 부르는 곳은 하나뿐이라, 여기서 보이는 uploading은 도중에 꺼진 것이다."""
    row = models.ShortformUpload
    due = row.next_check_at <= now()
    if row_id := _first(row.status == models.UPLOAD_UPLOADING):
        _load(row_id).to_checking("interrupted")
        return True
    if row_id := _first(row.status == models.UPLOAD_CHECKING, or_(row.next_check_at.is_(None), due)):
        check(row_id)
        return True
    if row_id := _first(row.status == models.UPLOAD_QUEUED, order=row.queued_at):
        start(row_id)
        return True
    if row_id := _first(row.status == models.UPLOAD_DONE, due):
        verify(row_id)
        return True
    return False


def check_accounts() -> None:
    """하루에 한 번 연결이 살아 있는지 본다(읽기만)."""
    with SessionLocal() as session:
        for place in (accounts, instagram):
            old = select(models.SocialAccount.user_id).where(
                models.SocialAccount.platform == place.PLATFORM, models.SocialAccount.status == models.SOCIAL_CONNECTED,
                or_(models.SocialAccount.checked_at.is_(None), models.SocialAccount.checked_at < now() - ACCOUNT_EVERY))
            for user_id in list(session.scalars(old)):
                place.check(session, user_id)


class UploadRunner:
    def __init__(self, poll_seconds: float = 3.0):
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="social-upload", daemon=True)

    def start(self) -> "UploadRunner":
        self._thread.start()
        return self

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._thread.join(timeout)

    def _run(self) -> None:
        looked = float("-inf")
        while not self._stop.is_set():
            try:
                if tick():
                    continue
                if time.monotonic() - looked >= ACCOUNT_LOOK_SECONDS:
                    looked = time.monotonic()
                    check_accounts()
            except Exception:
                logger.exception("upload runner error", extra={"stage": "upload"})
                self._stop.wait(self.poll_seconds * 5)
            self._stop.wait(self.poll_seconds)
