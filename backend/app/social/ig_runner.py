"""인스타 릴스 올리기의 걸음(runner.py의 줄에서 유튜브와 번갈아 돈다). 설계는 이슈 #251, 규칙은 docs/tasks/instagram-upload.md.

queued → uploading(컨테이너 만들기, 파일 보내기) → processing(인스타가 영상을 처리) → 게시 → done

두 번 올리지 않는 근거:
1. 공개되는 호출은 reels.publish 하나이고 부르는 곳은 _publish 한 군데다. processing이고 final_sent가 거짓인 줄을 조건으로 한 번에 바꾼
   쪽만 부르므로, 컨테이너 하나에 한 번뿐이다. 거절되거나 답이 없어도 다시 부르지 않는다.
2. final_sent를 적은 뒤에 게시를 부른다. 적히기 전의 실패는 모두 올라간 것이 없는 failed다.
3. 게시의 답을 잃으면 checking에서 컨테이너에 묻는다: PUBLISHED면 올라간 것이다. 물을 수 없으면 unknown으로 끝낸다.
4. 게시를 부른 적이 있는 편을 다시 누르면 새로 만들기 전에 지난 컨테이너에 묻는다(_last_is_gone). PUBLISHED면 그것으로 끝내고,
   EXPIRED·ERROR일 때만 새로 시작한다. 답이 없거나 다른 답이면 새로 만들지 않는다.
5. unknown이 된 편은 [다시 확인하기]로 읽기만 하고 done이나 unknown으로만 끝난다(그사이 사용자가 직접 올렸을 수 있다).
기다릴 일은 서 있지 않고 next_check_at을 적고 나간다(유튜브를 막지 않게).
"""

import logging
from collections.abc import Iterator
from datetime import datetime, timedelta

from sqlalchemy import or_

from app import models
from app.db import SessionLocal
from app.social import instagram, meta, reels, uploads, vault
from app.social.line import CHECK_LIMIT, CHECK_WAITS, QUEUE_LIMIT, RESUME_LIMIT, Upload, change, first
from app.timeutil import as_utc, now

PLATFORM = models.SOCIAL_INSTAGRAM
CHUNK = 1024 * 1024
TRIES = 3  # 컨테이너 만들기부터 파일 보내기까지 해 보는 횟수
RETRY_WAIT = 15  # 다시 하기 전 쉬는 사이(초)
PROCESS_WAITS = (10, 20, 30, 60)  # 처리가 끝났는지 묻는 사이(초). 문서는 1분에 한 번쯤을 권한다
PROCESS_LIMIT = timedelta(minutes=30)
SETTLED = timedelta(minutes=10)  # 게시를 부른 뒤 이만큼 지나도 그대로면 올라가지 않은 것으로 본다
VERIFY_WAITS = (5, 30, 120, 600)  # 올린 뒤 주소와 AI 표시를 읽는 사이(초)
GUARD = timedelta(minutes=5)  # 걸음이 예외로 끝났을 때 같은 줄을 다시 보기까지

NOTHING = "인스타에 올라간 것은 없어요."
BY_HAND = ("두 번 올라가지 않게 앱에서는 다시 올리지 않아요. 인스타 앱에서 내 릴스를 봐 주세요. "
           "정말 없으면 영상을 내려받아 인스타 앱에서 직접 올려 주세요.")
UNKNOWN = f"올라갔는지 끝내 확인하지 못했어요. {BY_HAND}"
NOT_UP = f"인스타가 아직 올리지 않았다고 답했어요. {BY_HAND}"  # 모름이었던 편: 직접 올렸을 수 있어 "올라간 것은 없어요"라고는 하지 않는다
NEXT_DAY = "두 번 올라가지 않게 하루가 지난 뒤부터 다시 올릴 수 있어요."
REASONS = {  # 세부 번호(error-codes 문서). 이 번호가 오면 분명한 거절이다
    2207010: "인스타가 설명을 받아 주지 않았어요. 설명이나 해시태그를 줄여 주세요.",
    2207026: "인스타가 이 영상 형식을 받아 주지 않았어요.",
    2207040: "인스타가 설명을 받아 주지 않았어요. @로 부르는 이름을 줄여 주세요.",
    2207042: "인스타가 하루에 받는 수를 다 썼어요. 내일 다시 올려 주세요.",
    2207050: "인스타 계정에 확인할 것이 있어요. 인스타 앱에 들어가 안내를 따라 주세요.",
    2207051: "인스타가 지금은 올리기를 막았어요. 시간을 두고 다시 해 주세요.",
}
REFUSED = "인스타가 이 영상을 받아 주지 않았어요."
NO_RIGHT = "인스타가 이 계정에 올릴 권한이 없다고 답했어요. 다시 연결하면서 모두 허락해 주세요."
OTHER = "other_account"
logger = logging.getLogger("worker")


class _Halt(Exception):
    """보내는 사이 승인이 풀렸거나 영상이 바뀌었다."""


def _after(waits: tuple[int, ...], count: int) -> datetime:
    return now() + timedelta(seconds=waits[min(count, len(waits) - 1)])


class _Reel(Upload):
    key: instagram.Key

    def sign_in(self) -> None:
        """누를 때와 같은 계정의 열쇠를 받는다. 다른 계정이면 그 계정에는 보내지도 묻지도 않는다."""
        with SessionLocal() as session:
            self.key = instagram.key(session, self.owner_id)
        if self.key.account_id != self.channel_id:
            raise meta.ConnectionLost(OTHER)

    def lost(self, exc: meta.MetaError) -> None:
        """메타가 연결이 끝났다고 답했으면 연결을 "풀림"으로 바꾼다. 앱이 스스로 안 쓴 것(다른 계정 등)은 번호가 없어 그대로 둔다."""
        if exc.code:
            with SessionLocal() as session:
                instagram.key_lost(session, self.owner_id, self.key, exc.reason)

    def state(self) -> tuple[str, int]:
        """컨테이너에 묻는다(읽기만). 연결이 풀렸으면 표시하고 ConnectionLost를 다시 던진다."""
        try:
            self.sign_in()
            return reels.state(self.key.token, self.session)
        except meta.ConnectionLost as exc:
            self.lost(exc)
            raise

    def log(self, stage: str, reason: str = "") -> dict:
        return {**uploads.log(self.shortform_id, stage, PLATFORM), "error": reason or None}

    # ---------- 끝맺기 ----------

    def failed(self, message: str, *, action: str = "retry", reason: str = "", tail: str = NOTHING) -> None:
        """다시 올리기는 사용자가 마지막 확인부터. 컨테이너 번호와 final_sent는 남긴다: 다시 누르면 그것부터 묻는다."""
        change(self.id, models.UPLOAD_ACTIVE, status=models.UPLOAD_FAILED, error=f"{message} {tail}".strip(), action=action,
               next_check_at=None, checking_since=None)
        logger.warning("upload failed", extra=self.log("failed", reason))

    def disconnected(self, exc: meta.MetaError, tail: str = NOTHING) -> None:
        text = f"누른 뒤 다른 인스타 계정으로 바뀌어 {self.channel_title}에는 올리지 않았어요." if exc.reason == OTHER else instagram.RECONNECT + "."
        self.failed(text, action="reconnect", reason=exc.reason, tail=tail)

    def unknown(self, message: str = UNKNOWN, *, action: str = "", reason: str = "") -> None:
        change(self.id, models.UPLOAD_ACTIVE, status=models.UPLOAD_UNKNOWN, error=message, action=action, next_check_at=None)
        logger.warning("upload result unknown", extra=self.log("unknown", reason))

    def done(self, media_id: str = "", visibility: str = "") -> None:
        """media_id가 비면 번호는 모르지만 올라간 것은 안다(컨테이너가 PUBLISHED). verify가 찾아본다."""
        change(self.id, models.UPLOAD_ACTIVE, status=models.UPLOAD_DONE, remote_id=media_id, url="", uploaded_at=now(),
               sent_bytes=self.size, session_enc="", error="", action="", checks=0, checking_since=None, visibility=visibility,
               next_check_at=now())
        logger.info("upload done", extra=self.log("done"))

    def to_checking(self, reason: str) -> None:
        """게시를 불렀는데 결과를 모른다: 다시 부르지 않고 컨테이너에 묻는다."""
        change(self.id, (models.UPLOAD_UPLOADING,), status=models.UPLOAD_CHECKING, checks=0, checking_since=now(),
               next_check_at=_after(CHECK_WAITS, 0))
        logger.warning("upload interrupted, checking first", extra=self.log("checking", reason))

    def later(self) -> None:
        """아직 모른다: 조금 뒤 다시 묻는다. 너무 오래면 모름으로 끝낸다."""
        if self.checking_since is None or now() - self.checking_since > CHECK_LIMIT:
            return self.unknown(reason="too_long")
        change(self.id, (models.UPLOAD_CHECKING,), checks=self.checks + 1, next_check_at=_after(CHECK_WAITS, self.checks))

    def again(self, reason: str) -> None:
        """게시를 부르기 전에 끊겼다: 조금 뒤 새 컨테이너로 처음부터. 몇 번 해도 안 되면 끝낸다."""
        if self.checks + 1 >= TRIES or self.late(RESUME_LIMIT):
            return self.failed("인스타에 영상을 다 보내지 못했어요. 잠시 뒤 다시 올려 주세요.", reason=reason)
        change(self.id, (models.UPLOAD_UPLOADING,), checks=self.checks + 1, sent_bytes=0,
               next_check_at=now() + timedelta(seconds=RETRY_WAIT))
        logger.warning("upload interrupted, starting over", extra=self.log("retry", reason))


# ---------- 새로 올리기 ----------

def start(row_id: int) -> None:
    # 지난 컨테이너에 묻는 동안은 queued로 둔다. uploading이고 final_sent면 언제나 "이번 컨테이너에 게시를 불렀다"는 뜻이다
    if not change(row_id, (models.UPLOAD_QUEUED,), next_check_at=now() + GUARD):
        return
    up = _Reel.load(row_id)
    tail = "" if up.final_sent else NOTHING  # 지난번 것을 아직 확인하지 못했으면 "없다"고 하지 않는다
    if up.late(QUEUE_LIMIT):
        return up.failed("차례를 너무 오래 기다려 올리지 않았어요.", reason="too_late", tail=tail)
    if stop := up.stop():
        return up.failed(stop[0], reason=stop[1], tail=tail)
    if up.final_sent and not _last_is_gone(up):
        return
    if change(row_id, (models.UPLOAD_QUEUED,), status=models.UPLOAD_UPLOADING, session_enc="", final_sent=False, checks=0,
              sent_bytes=0, beat_at=now(), next_check_at=None):
        _send(_Reel.load(row_id))


def _last_is_gone(up: _Reel) -> bool:
    """지난번에 게시를 부른 컨테이너가 올라가지 않은 것이 분명한가. 아니면 여기서 이 줄을 매듭짓거나 다시 묻기로 하고 False."""
    if not up.session:
        up.unknown(reason="no_container")
        return False
    try:
        state, _ = up.state()
    except meta.ConnectionLost as exc:
        up.disconnected(exc, tail="")
        return False
    except meta.MetaError as exc:
        if up.checks + 1 >= TRIES:
            up.failed("지난번에 올리던 것이 어떻게 됐는지 확인하지 못해 새로 올리지 않았어요. 잠시 뒤 다시 해 주세요.",
                      reason=exc.reason, tail="계속 이러면 인스타 앱에서 내 릴스를 봐 주세요.")
        else:
            change(up.id, (models.UPLOAD_QUEUED,), checks=up.checks + 1, next_check_at=now() + timedelta(seconds=RETRY_WAIT))
        return False
    if state == reels.PUBLISHED:  # 늦게 올라갔다. 그 뒤에 고친 글이나 영상은 들어가지 않았다
        up.done(visibility="earlier")
        return False
    if state in (reels.ERROR, reels.EXPIRED):
        return True
    up.failed("지난번에 올리던 것이 인스타에 아직 남아 있어 새로 올리지 않았어요.", reason=state, tail=NEXT_DAY)
    return False


def resume(row_id: int) -> None:
    """보내다 끊긴 것을 처음부터 다시. 게시를 부른 적이 없는 줄만 온다."""
    up = _Reel.load(row_id)
    if stop := up.stop() or (("올리다가 멈춘 지 오래됐어요.", "too_late") if up.late(RESUME_LIMIT) else None):
        return up.failed(stop[0], reason=stop[1])
    if change(row_id, (models.UPLOAD_UPLOADING,), session_enc="", beat_at=now(), next_check_at=None):
        _send(up)


def _pieces(up: _Reel) -> Iterator[bytes]:
    sent = 0
    with up.path.open("rb") as source:
        while data := source.read(CHUNK):
            if _Reel.load(up.id).stop() or not change(up.id, (models.UPLOAD_UPLOADING,), beat_at=now(), sent_bytes=sent):
                raise _Halt
            yield data
            sent += len(data)


def _send(up: _Reel) -> None:
    """컨테이너를 만들고 파일을 보낸다. 여기까지는 인스타에 보이는 것이 없어, 끊기면 새 컨테이너로 다시 해도 된다."""
    try:
        up.sign_in()
        container = reels.create(up.key.token, up.key.account_id, up.text, up.synthetic)
        if not change(up.id, (models.UPLOAD_UPLOADING,), session_enc=vault.seal(container, up.purpose)):
            return
        logger.info("upload started", extra=up.log("uploading"))
        reels.send(up.key.token, container, _pieces(up), up.size)
    except _Halt:
        stop = _Reel.load(up.id).stop()
        return up.failed(stop[0], reason=stop[1]) if stop else None
    except OSError:
        return up.failed("올리던 영상 파일이 없어졌어요.", reason="no_file")
    except meta.ConnectionLost as exc:
        up.lost(exc)
        return up.disconnected(exc)
    except meta.MetaError as exc:
        if isinstance(exc, meta.Refused) or exc.sub in REASONS:
            return up.failed(REASONS.get(exc.sub, REFUSED), reason=exc.reason)
        return up.again(exc.reason)
    change(up.id, (models.UPLOAD_UPLOADING,), status=models.UPLOAD_PROCESSING, sent_bytes=up.size, checks=0, checking_since=now(),
           next_check_at=_after(PROCESS_WAITS, 0))


# ---------- 처리 기다리기와 게시 ----------

def process(row_id: int) -> None:
    """인스타가 영상을 다 처리했는지 묻고, 됐으면 게시한다. 게시를 부르기 전이라 여기서 끝나는 실패는 모두 올라간 것이 없다."""
    if not change(row_id, (models.UPLOAD_PROCESSING,), next_check_at=now() + GUARD):
        return
    up = _Reel.load(row_id)
    if not up.session:
        return up.failed("올리던 것을 이어 갈 수 없어요. 다시 올려 주세요.", reason="no_container")
    try:
        state, why = up.state()
    except meta.ConnectionLost as exc:
        return up.disconnected(exc)
    except meta.MetaError as exc:
        return _wait(up, exc.reason)
    if state == reels.PUBLISHED:
        return up.done()
    if state in (reels.ERROR, reels.EXPIRED):
        return up.failed(REASONS.get(why, "인스타가 영상을 처리하지 못했어요."), reason=f"{state}_{why}" if why else state)
    if state == reels.IN_PROGRESS:
        return _wait(up, state)
    _publish(up)


def _wait(up: _Reel, reason: str) -> None:
    if up.checking_since is None or now() - up.checking_since > PROCESS_LIMIT:
        return up.failed("인스타가 영상을 처리하는 데 너무 오래 걸려 그만뒀어요. 잠시 뒤 다시 올려 주세요.", reason=reason)
    change(up.id, (models.UPLOAD_PROCESSING,), checks=up.checks + 1, next_check_at=_after(PROCESS_WAITS, up.checks + 1))


def _publish(up: _Reel) -> None:
    """게시를 한 번 부른다. **reels.publish를 부르는 곳은 여기뿐이다.**"""
    now_up = _Reel.load(up.id)  # 묻는 사이 바뀐 것까지 본다
    if stop := now_up.stop() or (("누른 지 오래돼 올리지 않았어요.", "too_late") if now_up.late(RESUME_LIMIT) else None):
        return up.failed(stop[0], reason=stop[1])
    # 부르기 전에 적는다: 여기서 꺼져도 "게시를 불렀을 수 있다"가 남는다
    if not change(up.id, (models.UPLOAD_PROCESSING,), models.ShortformUpload.final_sent.is_(False), status=models.UPLOAD_UPLOADING,
                  final_sent=True, beat_at=now(), next_check_at=None):
        return
    try:
        media_id, no_caption = reels.publish(up.key.token, up.key.account_id, up.session)
    except meta.MetaError as exc:
        if isinstance(exc, (meta.Refused, meta.ConnectionLost)) or exc.sub in REASONS:
            return _refused(up, exc)
        return up.to_checking(exc.reason)
    up.done(media_id, "no_caption" if no_caption else "")


def _refused(up: _Reel, exc: meta.MetaError) -> None:
    """게시가 거절로 답했다. 그 말만 믿지 않고 컨테이너에 한 번 묻는다."""
    try:
        state, _ = up.state()
    except meta.MetaError:
        return up.to_checking(exc.reason)
    if state == reels.PUBLISHED:
        return up.done()
    if state == reels.IN_PROGRESS:
        return up.to_checking(exc.reason)
    no_right = isinstance(exc, meta.ConnectionLost)
    up.failed(NO_RIGHT if no_right else REASONS.get(exc.sub, REFUSED), action="reconnect" if no_right else "retry", reason=exc.reason,
              tail=f"{NOTHING} {NEXT_DAY}" if state == reels.FINISHED else NOTHING)


# ---------- 올라갔는지 확인 ----------

def check(row_id: int) -> None:
    """게시를 부른 뒤 결과를 모르는 줄. 읽기만 한다."""
    if not change(row_id, (models.UPLOAD_CHECKING,), next_check_at=now() + GUARD):
        return
    up = _Reel.load(row_id)
    if up.problem or not up.session:
        return up.unknown(reason="no_container")
    try:
        state, _ = up.state()
    except meta.ConnectionLost as exc:
        why = "다른 인스타 계정으로 바뀌어" if exc.reason == OTHER else "인스타 연결이 풀려"
        return up.unknown(f"{why} 올라갔는지 확인하지 못했어요. {up.channel_title} 계정으로 다시 연결한 뒤 [다시 확인하기]를 눌러 주세요.",
                          action="reconnect", reason=exc.reason)
    except meta.MetaError:
        return up.later()
    if state == reels.PUBLISHED:
        return up.done()
    gone = state in (reels.ERROR, reels.EXPIRED)
    if not gone and (up.beat_at is None or now() - up.beat_at < SETTLED):
        return up.later()
    if up.look_only:
        return up.unknown(NOT_UP, reason=state)
    if gone:
        return up.failed("인스타가 영상을 올리지 못했어요.", reason=state)
    if state == reels.FINISHED:
        return up.failed("올리라고 보냈지만 인스타가 올리지 않았어요.", reason=state, tail=f"{NOTHING} {NEXT_DAY}")
    # 아직 하는 중이라고 한다: 없다고 하지 않는다. 다시 누르면 이것부터 묻는다
    up.failed("인스타가 올리기를 끝내지 못하고 있어요.", reason=state, tail="조금 뒤 인스타 앱에서 내 릴스를 봐 주세요. 다시 올리면 이것부터 확인해요.")


# ---------- 올린 뒤 읽기 ----------

def _plain(text) -> str:
    return " ".join(str(text or "").replace("@", "").split())  # 인스타는 읽어 줄 때 @를 뺀다


def _when(one: dict) -> datetime | None:
    try:
        return as_utc(datetime.fromisoformat(str(one.get("timestamp") or "")))
    except ValueError:
        return None


def _find(up: _Reel) -> dict | None:
    """번호를 모르는 편: 게시를 부른 뒤에 생긴 릴스 가운데 설명이 같은 것이 하나뿐일 때만 그것으로 본다."""
    if up.beat_at is None or up.visibility == "earlier":
        return None
    since = up.beat_at - timedelta(minutes=5)
    same = [one for one in reels.recent(up.key.token, up.key.account_id)
            if one.get("media_product_type") == "REELS" and (at := _when(one)) and at >= since and _plain(one.get("caption")) == _plain(up.text)]
    return same[0] if len(same) == 1 else None


def _seen(up: _Reel, body: dict) -> str:
    """올린 것에서 알릴 것: public | public_ai(AI 표시가 붙은 것까지 읽음) | no_caption | no_ai_label | no_both | earlier(지난번에 누른 것이 올라가 있었다)."""
    if up.visibility == "earlier":
        return "earlier"
    no_caption = up.visibility in ("no_caption", "no_both") and not body.get("caption")
    label = body.get("is_ai_generated") if up.synthetic else None
    if label is False:
        return "no_both" if no_caption else "no_ai_label"
    return "no_caption" if no_caption else "public_ai" if label is True else "public"


def verify(row_id: int) -> None:
    """올린 것의 주소, AI 표시, 설명이 붙었는지를 읽는다(읽기만). 못 읽으면 아는 것까지만 둔다."""
    if not change(row_id, (models.UPLOAD_DONE,), next_check_at=now() + GUARD):
        return
    up = _Reel.load(row_id)
    values: dict = {}
    settled, label = False, None
    try:
        up.sign_in()
        body = reels.media(up.key.token, up.remote_id) if up.remote_id else _find(up)
        if body:
            label = body.get("is_ai_generated")
            values = {"visibility": _seen(up, body), "url": reels.link(body), "remote_id": str(body.get("id") or up.remote_id)[:100]}
            settled = bool(values["url"]) and values["visibility"] in ("public", "public_ai", "earlier")
    except meta.ConnectionLost as exc:
        up.lost(exc)
        settled = True
    except meta.Refused as exc:
        if exc.code == 100 and up.remote_id:  # 그런 게시물이 없다. 막 올린 것은 늦게 보일 수 있어 몇 번 더 읽는다
            values["visibility"] = "missing"
    except meta.MetaError:
        pass
    over = settled or up.checks >= len(VERIFY_WAITS) - 1
    change(row_id, (models.UPLOAD_DONE,), checks=up.checks + 1,
           next_check_at=None if over else _after(VERIFY_WAITS, up.checks + 1), **values)
    logger.info("upload visibility read", extra={**up.log("verify"), "state": values.get("visibility") or "unread"})
    uploads.log_ai_label(up.shortform_id, label, PLATFORM)


# ---------- 차례 ----------

def tick() -> bool:
    """인스타 일 하나를 한다. 없으면 False. 부르는 곳은 하나뿐이라, 쉬는 시각이 없는 uploading은 도중에 꺼진 것이다."""
    row = models.ShortformUpload
    due = row.next_check_at <= now()
    ready = or_(row.next_check_at.is_(None), due)
    if row_id := first(PLATFORM, row.status == models.UPLOAD_UPLOADING, row.next_check_at.is_(None)):
        up = _Reel.load(row_id)
        up.to_checking("interrupted") if up.final_sent else up.again("interrupted")
        return True
    for status, step in ((models.UPLOAD_CHECKING, check), (models.UPLOAD_PROCESSING, process), (models.UPLOAD_UPLOADING, resume)):
        if row_id := first(PLATFORM, row.status == status, ready, order=row.next_check_at):
            step(row_id)
            return True
    if row_id := first(PLATFORM, row.status == models.UPLOAD_QUEUED, ready, order=row.queued_at):
        start(row_id)
        return True
    if row_id := first(PLATFORM, row.status == models.UPLOAD_DONE, due):
        verify(row_id)
        return True
    return False
