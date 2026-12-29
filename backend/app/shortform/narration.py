"""숏폼 목소리 먼저(이슈 #122, 12-23 사용자 결정): 대본 승인 → 뮤즈가 자연스러운 속도로 목소리 먼저 → 영상 장면 길이가 목소리에 맞춰진다.

지금 있는 것을 그대로 쓴다: 소리 뽑기·인식(voice.process, 인식은 따로 띄운 프로세스)·장면 길이 맞추기(voice.timing)·경고 기준
(voice.WARN_BELOW). 새로 만든 것은 "뮤즈에게 소리만 부탁하고 받아서 올린 목소리 자리에 꽂는 길"뿐이다.

1. 맡기기(entrust): 승인 ② 뒤 그림·목소리 단계(그림 대기·그림 만드는 중·그림·목소리 고르기)에서. muse_requests에 spec kind=narration
   요청을 하나 만든다(뮤즈 피드에 나간다). 대본 해시(jobs.script_key)를 spec에 굳힌다(승인 ② 시각은 기록만).
2. 뮤즈가 POST /api/muse/results의 narration 칸으로 소리 파일을 올리면 요청은 received(app/muse_results.py).
3. 워커(app/worker.py process_narration)가 숏폼 상태와 상관없이 하나씩 검사한다(received → checking → done/cancelled).
   검사 결과는 요청 spec["check"]에 둔다(DB 칸을 늘리지 않는다). 나쁘면 까닭(previous_issues)을 적어 같은 묶음(chain)으로 자동
   다시 부탁한다(최대 2번, 모두 3번). 그래도 나쁘면 가장 나은 것을 남기고 사람 확인(needs_human).
4. 통과하면 올린 목소리와 같은 자리(voice_path·voice_words)에 꽂고 장면 길이를 목소리에 맞춘다(place). 사람은 그림을 보고
   [영상 만들기]를 그대로 한 번 누른다(VoiceStep이 이미 처리한 목소리로 다시 맞추기만 하고 영상에 넣는다).

겹침·낡음 규칙:
- 맡긴 뒤 읽는 말이 바뀌거나(jobs.script_key, 강조·끊는 표시는 세지 않는다) 주제·조사로 돌아가 대본을 새로 쓰면 그 요청은 낡았다:
  피드는 그 요청을 취소로 바꿔 빼고, 결과 받기는 404(취소된 요청과 같다), 검사 중이었으면 결과를 버린다.
- [대본만 다시 쓰기](#142) 중에도 대본 단계와 같이 붙들고, 받은 결과는 검사까지만 한다. 새 대본으로 바뀌면 낡고, 실패·그만두기면 이어 쓴다(rewrite.py).
- 대본 단계로 돌아가기만 한 것은 낡은 것이 아니다(#136, 승인 ② 시각은 보지 않는다). 그동안 피드는 아직 안 가져간 요청을 내보내지 않고
  붙들고, 이미 가져간 요청의 결과는 받아 검사까지 해 둔다. 다시 승인하면 받은 목소리를 저절로 꽂는다(reuse).
- 옛 방식(kind=voice)으로 받은 '목소리 판'도 읽은 말이 같으면 돌아갈 때 그 소리를 올린 목소리 자리에 옮겨 둔다(reuse). 새 영상을
  만들면 목소리 판이 지워지기 때문이다(muse.expire_shortform_voice).
- 꽂는 것은 PLACE_STATES(그림 대기·그림 만드는 중·그림·목소리 고르기)에서만. 영상 만드는 중·영상 확인·완성·그만둔 편의 목소리·
  영상·승인은 늦게 온 결과가 건드리지 않는다(받아 둔 목소리는 [되돌리기] 뒤 [이 목소리 쓰기]로 쓸 수 있다).
- 사용자가 직접 올린 목소리(또는 AI 음성)가 있으면 덮어쓰지 않는다. 사용자가 [이 목소리 쓰기]로 고른다(adopt).
- 한 편에 열린 뮤즈 요청은 하나(예전 voice 포함, ACTIVE). 낡은 채 열려 있던 것은 새로 맡길 때 닫는다(close_stale). 다시 부탁은 앞 요청을 done으로 닫고 새로 낸다.
- 같은 결과가 다시 오면 파일을 바꾸고 다시 검사한다(검사 중이었으면 그 검사 결과는 버린다). 버린 파일은 커밋한 뒤 지운다.
- 워커가 검사 중에 죽으면 복구 때 checking → received로 되돌려 다시 검사한다(recover).
"""

import logging
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from datetime import timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import models, muse, muse_results, muse_spec
from app.clips import scenes as clip_scenes
from app.clips import voice as clip_voice
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import jobs, kept, limits, pace, rewrite, states, voice

logger = logging.getLogger("worker")

# ---------- 자동 검사 기준값(한 곳에 모은다) ----------
# 대본과 맞는 정도: 올린 목소리 경고(voice.mismatch)와 같은 기준. 이보다 적게 맞으면 대본과 다르게 읽은 것이다
MATCH_MIN = voice.WARN_BELOW
# 전체 길이는 검사하지 않는다(12-23 [메인]): 대본이 길면 자연스럽게 읽어도 60초를 넘어, 다시 부탁해도 크레딧만 쓴다.
# 60초를 넘으면 알림만(length_note). 120초 상한은 결과 받기(muse_results)가 본다
# 장면별 말 빠르기(초당 음절, 첫 낱말 시작~마지막 낱말 끝). 클립 해설형 기준이 7.5(clips/scenes.SYLLABLES_PER_SECOND)이고
# 숏폼은 그보다 1.2배 느리게 잡는다(jobs.SLOW). 8.5를 넘으면 영상에 맞추려 서두른 것, 3.0보다 느리면 늘어진 것으로 본다
FAST = 8.5
SLOW = 3.0
RATE_MIN_SYLLABLES = 14  # 이보다 짧은 장면은 빠르기를 재지 않는다(인식 시각이 0.1~0.2초만 어긋나도 8.5를 넘는다)
LONG_PAUSE = 1.2  # 문장 끝(마침표·물음표·쉼표·'다'·'요' 등)이 아닌 곳에서 이보다 길게 쉬면 '문장 중간의 긴 침묵'
SCENE_PAUSE_MAX = 2.5  # 장면 사이 쉼(짧게 쉬라고 부탁한다: 0.3~0.6초)이 이보다 길면 알린다
BOUNDARY_SLACK = 0.4  # 인식 낱말 시각이 실제와 어긋나는 정도(초)
SILENCE_DB = -40.0  # 이보다 작은 소리는 침묵으로 본다(숨소리·녹음 잡음은 대개 이보다 작다)
EDGE_SILENCE_MAX = 2.0  # 첫 말 앞·마지막 말 뒤 조용한 시간이 이보다 길면 알린다
# 거의 무음: ffmpeg volumedetect의 가장 큰 소리(max_volume)가 -40dB보다 작거나 평균(mean_volume)이 -55dB보다 작으면
# (보통 목소리 녹음은 max -1~-10dB, mean -15~-30dB)
SILENT_MAX_DB = -40.0
SILENT_MEAN_DB = -55.0
SENTENCE_ENDS = (".", "?", "!", "…", ",", "다", "요", "죠", "까", "네")
ISSUE_WEIGHT = 0.2  # 가장 나은 것 고르기: 점수 = 맞은 비율 − 까닭 수 × 이 값
MAX_ATTEMPTS = muse_spec.NARRATION_MAX_ATTEMPTS

# 맡기기·꽂기를 할 수 있는 상태(승인 ② 뒤 그림·목소리 단계). 영상 만드는 중·영상 확인·완성·그만둔 편은 건드리지 않는다
PLACE_STATES = (models.SF_ASSETS_QUEUED, models.SF_ASSETS_WORKING, models.SF_VOICE_WAIT)
ENTRUST_STATES = PLACE_STATES
# 열린(끝나지 않은) 요청: 한 편에 하나만
ACTIVE = (models.MUSE_WAITING, models.MUSE_TAKEN, models.MUSE_RECEIVED, models.MUSE_CHECKING)
# 결과를 받을 수 있는 상태(가장 최근 목소리 먼저 요청이고 낡지 않았을 때만). done이면 같은 결과를 다시 받아 다시 검사한다
RECEIVABLE = (models.MUSE_TAKEN, models.MUSE_RECEIVED, models.MUSE_CHECKING, models.MUSE_DONE)
HEARD_PREFIX = "heard-"  # muse/<요청 id>/heard-<무작위>.m4a: 검사하며 뽑은 소리(꽂을 때 숏폼 폴더로 복사한다)
NOTE_KEY = "narration_note"  # shortforms.options: 맡기기 실패 까닭(승인과 같이 맡기다 실패했을 때 화면에 보인다)
AUTO_KEY = "narration_auto"  # shortforms.options: 승인할 때 "목소리도 바로 맡기기"를 골랐는지(다음 편의 기본값)

V_PASSED, V_RETRY, V_HUMAN, V_STALE, V_ERROR = "passed", "retry", "needs_human", "stale", "error"
NOT_CONNECTED = muse.NOT_CONNECTED


# ---------- 낡음·찾기 ----------

def approved_stamp(sf: models.Shortform) -> str:
    """승인 ② 시각 표식(UTC, 시간대 없이). 기록만 하고 낡음은 가르지 않는다(#136). SQLite는 시간대 없이, Postgres는 UTC로 돌려주므로 둘을 같은 글자로 맞춘다."""
    at = sf.script_approved_at
    if at is None:
        return ""
    if at.tzinfo is not None:
        at = at.astimezone(timezone.utc).replace(tzinfo=None)
    return at.isoformat()


def same_script(sf: models.Shortform, spec: dict | None) -> bool:
    """이 요청(목소리 먼저·예전 목소리 입히기)이 읽은 말이 지금 대본과 같은가. 요청에 굳힌 장면 글로 보므로 예전에 적은 해시도 상관없다."""
    spec = spec if isinstance(spec, dict) else {}
    scenes = [scene for scene in spec.get("scenes") or [] if isinstance(scene, dict)]
    if scenes:
        return jobs.script_key(scenes) == jobs.script_key(sf.scenes)
    return jobs.same_script(spec.get("script_key"), sf.scenes)


def stale_reason(sf: models.Shortform | None, spec: dict | None) -> str:
    """이 목소리 먼저 요청이 낡았으면 까닭(비면 아직 쓸 수 있다). 대본 단계로 돌아갔어도 글이 그대로면 낡지 않았다(#136)."""
    spec = spec if isinstance(spec, dict) else {}
    if sf is None:
        return "숏폼이 없어요"
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        return "완성했거나 그만둔 편이에요"
    # [대본만 다시 쓰기] 중에는 아직 예전 대본이다(#142): 실패하거나 그만두면 그대로 쓰므로 새 대본으로 바뀔 때까지 낡지 않았다
    if sf.status != models.SF_SCRIPT_REVIEW and sf.status not in states.AFTER_SCRIPT and not rewrite.marker(sf):
        return "대본을 새로 쓰고 있어 이 요청은 낡았어요"
    if not same_script(sf, spec):
        return "대본을 고쳐 이 요청은 낡았어요"
    return ""


def requests_of(session: Session, shortform_id: int) -> list[models.MuseRequest]:
    """이 편의 목소리 먼저 요청들(최근 것부터)."""
    rows = session.scalars(select(models.MuseRequest).where(models.MuseRequest.shortform_id == shortform_id)
                           .order_by(models.MuseRequest.id.desc()).limit(100))
    return [row for row in rows if muse_spec.is_narration(row.spec)]


def latest(session: Session, shortform_id: int) -> models.MuseRequest | None:
    found = requests_of(session, shortform_id)
    return found[0] if found else None


def active_requests(session: Session, shortform_id: int, *, lock: bool = False) -> list[models.MuseRequest]:
    """이 편의 열린 뮤즈 요청(종류 상관없이: 예전 voice는 waiting·taken, 목소리 먼저는 ACTIVE)."""
    query = select(models.MuseRequest).where(models.MuseRequest.shortform_id == shortform_id,
                                             models.MuseRequest.status.in_(ACTIVE))
    if lock:
        query = query.with_for_update()
    return list(session.scalars(query))


def receivable(session: Session, item: models.MuseRequest, owner_id: int) -> bool:
    """결과 받기(app/muse_results._receivable): 열쇠 주인의 편이고, 이 편의 가장 최근 목소리 먼저 요청이며, 낡지 않았을 때만."""
    if item.status not in RECEIVABLE:
        return False
    sf = session.get(models.Shortform, item.shortform_id)
    if sf is None or sf.owner_id != owner_id or stale_reason(sf, item.spec):
        return False
    newest = latest(session, sf.id)
    return newest is not None and newest.id == item.id


def feed_entry(session: Session, item: models.MuseRequest, owner_id: int) -> dict | None:
    """피드 항목(기본 9칸 + 목소리 먼저 칸). 낡았으면 요청을 취소로 바꾸고 None(피드에서 빠진다, 커밋은 피드가).
    대본 단계로 돌아가 있으면 고칠 수도 있으므로 내보내지 않고 대기로 둔다(다시 승인하면 나간다, on_approved)."""
    sf = session.get(models.Shortform, item.shortform_id)
    if sf is None or sf.owner_id != owner_id:
        return None
    reason = stale_reason(sf, item.spec)
    if reason:
        item.status = models.MUSE_CANCELLED
        _set_check(item, {"verdict": V_STALE, "note": reason})
        logger.info("muse narration stale, dropped from feed", extra=_log(sf.id))
        return None
    if sf.status == models.SF_SCRIPT_REVIEW or rewrite.marker(sf):
        return None
    spec = item.spec or {}
    entry = {
        "id": item.id,
        "title": sf.title or sf.topic or "",
        "body_text": str(spec.get("script") or ""),
        "place": "",
        "store_name": "",
        "store_address": "",
        "media": [],
        "request_note": item.note or "",
        "created_at": muse._iso(item.created_at),
    }
    entry.update(muse_spec.narration_feed_fields(spec))
    return entry


def _log(shortform_id: int | None, stage: str = "muse_narration") -> dict:
    return {"job_id": f"shortform-{shortform_id}", "stage": stage}


def _check(item: models.MuseRequest) -> dict:
    return dict((item.spec or {}).get("check") or {})


def _set_check(item: models.MuseRequest, check: dict) -> None:
    item.spec = {**(item.spec or {}), "check": check}  # 새 dict로(JSON 칸이 바뀐 줄 알게)


def _chain_of(item: models.MuseRequest) -> int:
    return int((item.spec or {}).get("chain") or item.id)


def _result(item: models.MuseRequest) -> models.MuseResult | None:
    return next((row for row in item.results if row.variant in muse_spec.NARRATION_OUTPUTS), None)


# ---------- 파일 ----------

def _root() -> Path:
    return Path(get_settings().upload_dir)


def unlink(relatives) -> None:
    """업로드 폴더 기준 파일을 지운다. 뮤즈 결과 폴더(muse/)와 숏폼 폴더(shortforms/) 안의 것만."""
    root = _root().resolve()
    bases = ((root / muse_results.MUSE_DIR).resolve(), (root / jobs.SHORTFORMS_DIR).resolve())
    for relative in relatives:
        if not relative:
            continue
        path = (root / relative).resolve()
        if not any(base in path.parents for base in bases):
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("narration file not removed: %s", relative)


def _drop_files(session: Session, item: models.MuseRequest) -> list[str]:
    """요청의 받은 소리(결과 행)와 검사 소리를 버린다. 지울 파일들(커밋한 뒤에 지운다)."""
    files = []
    for row in list(item.results):
        files.append(row.filename)
        item.results.remove(row)
        session.delete(row)
    folder = _root() / muse_results.request_dir(item.id)
    if folder.is_dir():  # 죽은 워커가 남긴 검사 소리까지
        files += [path.relative_to(_root()).as_posix() for path in folder.glob(f"{HEARD_PREFIX}*")]
    check = _check(item)
    if check.get("audio"):
        files.append(check["audio"])
        check["audio"] = ""
        check.pop("words", None)
        _set_check(item, check)
    return files


def close_stale(session: Session, sf: models.Shortform) -> list[str]:
    """낡은 채 열려 있는 목소리 먼저 요청을 닫는다(커밋한 뒤 지울 파일). sf는 잠근 행, 커밋은 부르는 쪽이.
    뮤즈가 이미 가져간 요청은 피드가 닫아 주지 않아(피드는 대기만 본다) 새로 맡기는 길(entrust, muse.entrust_shortform_voice)이
    먼저 부른다: 닫지 않으면 결과도 못 받고 새 요청도 막힌 채 남는다."""
    files = []
    for item in active_requests(session, sf.id, lock=True):
        reason = stale_reason(sf, item.spec) if muse_spec.is_narration(item.spec) else ""
        if not reason:
            continue
        item.status = models.MUSE_CANCELLED
        for other in _chain(session, item):
            files += _drop_files(session, other)
        _set_check(item, {"verdict": V_STALE, "note": reason})
    session.flush()
    return files


# ---------- 맡기기·취소·고르기(API) ----------

def entrust_refusal(sf: models.Shortform) -> str:
    """목소리 먼저 맡기기를 할 수 없는 까닭(상태로만 본다). 비면 맡길 수 있다."""
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        return "완성했거나 그만둔 편에는 맡길 수 없어요"
    if sf.script_approved_at is None or sf.status not in states.AFTER_SCRIPT:
        return "대본·사실을 승인한 뒤에 맡길 수 있어요"
    if sf.status == models.SF_FINAL_REVIEW:
        return "영상을 만든 뒤예요. 그림·목소리 탭의 [여기로 돌아가서 고치기]를 누른 뒤 맡겨 주세요"
    if sf.status not in ENTRUST_STATES:
        return "영상을 만드는 중이에요. 끝난 뒤 맡겨 주세요"
    if not sf.scenes:
        return "장면이 없어요"
    return ""


def last_auto(session: Session, user_id: int) -> bool:
    """"승인하면 목소리도 바로 맡기기"의 기본값: 그 사용자가 가장 최근에 고른 것(없으면 꺼짐). DB 칸 없이 편의 options에서."""
    for options in session.scalars(select(models.Shortform.options).where(models.Shortform.owner_id == user_id)
                                   .order_by(models.Shortform.id.desc()).limit(50)):
        if isinstance(options, dict) and isinstance(options.get(AUTO_KEY), bool):
            return options[AUTO_KEY]
    return False


def entrust(session: Session, sf: models.Shortform, user: models.User, voice_name: str, note: str = "") -> models.MuseRequest:
    """[뮤즈에게 목소리 먼저 맡기기]: 지금 대본을 굳혀 kind=narration 요청을 만든다(커밋까지). sf는 잠근 행.
    아직 안 가져간 목소리 먼저 요청이 있으면 그것을 취소하고 새로 낸다. 뮤즈가 가져갔거나 검사 중이거나 예전 목소리 입히기 요청이
    열려 있으면 409. 앞 부탁에서 받아 둔 소리 파일은 버린다(새 부탁이 대신한다). 숏폼 상태·승인은 바꾸지 않는다."""
    if sf.owner_id != user.id:
        raise HTTPException(403, "다른 사람 숏폼은 볼 수만 있어요")
    reason = entrust_refusal(sf)
    if reason:
        raise HTTPException(409, reason)
    if not muse.connected(session, user.id):
        raise HTTPException(409, NOT_CONNECTED)
    old_files = close_stale(session, sf)
    for current in active_requests(session, sf.id, lock=True):
        if not muse_spec.is_narration(current.spec):
            raise HTTPException(409, "목소리 입히기 요청이 열려 있어요. 영상 탭에서 취소한 뒤 맡겨 주세요")
        if current.status != models.MUSE_WAITING:
            raise HTTPException(409, "뮤즈가 이 숏폼 목소리를 만들거나 검사하는 중이에요. [뮤즈 요청 취소]를 누른 뒤 다시 맡겨 주세요")
        current.status = models.MUSE_CANCELLED
    try:
        spec = muse_spec.build_shortform_narration(sf, voice_name, script_key=jobs.script_key(sf.scenes),
                                                   approved=approved_stamp(sf))
    except muse_spec.SpecError as error:
        raise HTTPException(400 if str(error).startswith("모르는") else 409, str(error)) from None
    for previous in requests_of(session, sf.id):
        old_files += _drop_files(session, previous)
    item = models.MuseRequest(post_id=None, shortform_id=sf.id, owner_id=user.id, status=models.MUSE_WAITING,
                              note=(note or "").strip()[:muse.NOTE_MAX], spec=spec)
    session.add(item)
    session.flush()
    item.spec = {**spec, "chain": item.id}
    if (sf.options or {}).get(NOTE_KEY):
        sf.options = {key: value for key, value in sf.options.items() if key != NOTE_KEY}
    muse.bump_version(session, user.id)
    session.commit()
    unlink(old_files)
    logger.info("muse narration entrusted", extra=_log(sf.id))
    return item


def cancel(session: Session, sf: models.Shortform, user: models.User) -> None:
    """[취소]: 열린 목소리 먼저 요청을 취소하고 그 요청이 받은 소리를 버린다(커밋까지). 열린 것이 없으면 409.
    검사 중이었으면 워커가 저장할 때 취소를 보고 검사 결과를 버린다. 이미 꽂은 목소리는 그대로 둔다(빼기는 [목소리 빼기])."""
    if sf.owner_id != user.id:
        raise HTTPException(403, "다른 사람 숏폼은 볼 수만 있어요")
    found = [item for item in active_requests(session, sf.id, lock=True) if muse_spec.is_narration(item.spec)]
    if not found:
        raise HTTPException(409, "취소할 뮤즈 목소리 요청이 없어요")
    files = []
    for item in found:
        item.status = models.MUSE_CANCELLED
    for item in requests_of(session, sf.id):  # 앞 시도에서 비교하려고 남겨 둔 소리까지
        files += _drop_files(session, item)
    session.commit()
    unlink(files)
    logger.info("muse narration cancelled", extra=_log(sf.id))


def candidate(session: Session, sf: models.Shortform) -> models.MuseRequest | None:
    """꽂을 수 있는 받은 목소리: 가장 최근 요청이 통과했으면 그것, 사람 확인이면 그 묶음에서 가장 나은 것. 없으면 None."""
    item = latest(session, sf.id)
    if item is None or item.status != models.MUSE_DONE:
        return None
    check = _check(item)
    if check.get("verdict") == V_PASSED:
        best = item
    elif check.get("verdict") == V_HUMAN and check.get("best"):
        best = session.get(models.MuseRequest, int(check["best"]))
        if best is None or best.shortform_id != sf.id or not muse_spec.is_narration(best.spec):
            return None
    else:
        return None
    audio = _check(best).get("audio")
    return best if audio and same_script(sf, best.spec) and (_root() / audio).is_file() else None


def _video_result(item: models.MuseRequest) -> models.MuseResult | None:
    return next((row for row in item.results if row.variant in muse_spec.VOICE_OUTPUTS), None)


def video_candidate(session: Session, sf: models.Shortform) -> models.MuseRequest | None:
    """예전 방식(kind=voice)으로 받은 '목소리 판' 가운데 지금 대본을 읽은 가장 최근 것(#136). 그 영상의 소리를 쓴다."""
    for item in session.scalars(select(models.MuseRequest).where(models.MuseRequest.shortform_id == sf.id,
                                                                 models.MuseRequest.status == models.MUSE_DONE)
                                .order_by(models.MuseRequest.id.desc()).limit(50)):
        if muse_spec.kind_of(item.spec) != muse_spec.KIND_VOICE:
            continue
        result = _video_result(item)
        if result is not None and same_script(sf, item.spec) and (_root() / result.filename).is_file():
            return item
    return None


def _holds_voice(sf: models.Shortform) -> bool:
    return bool(sf.voice_path or jobs.pending_voice(sf))


def _muse_id(sf: models.Shortform) -> int:
    """꽂혀 있는(처리 대기 포함) 뮤즈 목소리의 요청 id. 없으면 0."""
    return int(jobs.voice_options(sf).get("muse_request_id") or 0) if _holds_voice(sf) else 0


def user_voice(sf: models.Shortform) -> bool:
    """사용자가 직접 올린 목소리(처리했거나 처리 대기)나 AI 음성이 있는가(뮤즈에게 받아 꽂은 것이면 False)."""
    return _holds_voice(sf) and not _muse_id(sf)


def muse_voice_outdated(session: Session, sf: models.Shortform) -> bool:
    """꽂혀 있는 뮤즈 목소리가 고치기 전 대본을 읽은 것인가."""
    used = _muse_id(sf)
    if not used:
        return False
    stored = jobs.voice_options(sf).get("script_key")
    if stored:
        return not jobs.same_script(stored, sf.scenes)
    source = session.get(models.MuseRequest, used)  # #136 전에 꽂은 것은 요청에 굳힌 대본으로
    return source is not None and not same_script(sf, source.spec)


# 이미 있어 다시 맡기지 않아도 되는 목소리(화면 narration.reuse). 비면 새로 맡겨야 한다
R_UPLOADED, R_IN_USE, R_COMING, R_RECEIVED = "uploaded", "in_use", "coming", "received"


def _received(session: Session, sf: models.Shortform) -> models.MuseRequest | None:
    """저절로 꽂아도 되는 받아 둔 목소리: 검사를 통과한 목소리 먼저와 예전 방식 목소리 판 가운데 나중에 맡긴 것. 검사에서 걸린 것은
    사람이 듣고 고른다. 사용자가 뺀 것과 그보다 먼저 맡긴 것은 넣지 않는다."""
    removed = _removed(sf)
    found = [item for item in _choices(session, sf) if item.id > removed
             and (not muse_spec.is_narration(item.spec) or _check(item).get("verdict") == V_PASSED)]
    return max(found, key=lambda item: item.id, default=None)


def _removed(sf: models.Shortform) -> int:
    return int(jobs.voice_options(sf).get(jobs.VOICE_REMOVED_KEY) or 0)


def _choices(session: Session, sf: models.Shortform) -> list[models.MuseRequest]:
    """지금 대본을 읽은 받아 둔 목소리들: 목소리 먼저(candidate)와 예전 방식 목소리 판(video_candidate)."""
    return [item for item in (candidate(session, sf), video_candidate(session, sf)) if item is not None]


def received_ids(session: Session, sf: models.Shortform) -> list[int]:
    """지금 받아 둔 목소리들의 요청 id([돌아가기 취소]가 그 뒤에 받은 것과 가른다, undo.keep)."""
    return [item.id for item in _choices(session, sf)]


def still_received(session: Session, request_id: int) -> bool:
    """받은 것이 파일까지 그대로 남아 있는가(목소리 먼저의 소리나 목소리 판). 있으면 [이 목소리 쓰기]로 언제든 다시 꽂는다."""
    item = session.get(models.MuseRequest, request_id)
    if item is None:
        return False
    if muse_spec.is_narration(item.spec):
        name = str(_check(item).get("audio") or "")
    else:
        result = _video_result(item)
        name = result.filename if result is not None else ""
    return bool(name) and (_root() / name).is_file()


def _offered(session: Session, sf: models.Shortform) -> models.MuseRequest | None:
    """화면에 보이고 [이 목소리 쓰기]로 꽂을 것 하나: 나중에 맡긴 것. 뺀 것은 다른 것이 없을 때만."""
    removed = _removed(sf)
    return max(_choices(session, sf), key=lambda item: (item.id != removed, item.id), default=None)


def reuse_state(session: Session, sf: models.Shortform) -> str:
    """지금 대본에 쓸 목소리가 이미 있는가(R_*): 직접 올린 것, 꽂혀 있는 뮤즈 목소리, 뮤즈가 만드는 중, 받아 둔 것."""
    if user_voice(sf):
        return R_UPLOADED
    used, received = _muse_id(sf), _received(session, sf)
    if used and not muse_voice_outdated(session, sf):
        # 그 뒤에 새로 맡겨 받은 것을 아직 꽂은 적이 없으면(대본 단계·영상 확인에 있을 때 옴) 새것으로 바꾼다
        if received is not None and received.id > used and muse_spec.is_narration(received.spec) and not _check(received).get("placed"):
            return R_RECEIVED
        return R_IN_USE if _script_known(session, sf) else ""
    if live_request(session, sf) is not None:
        return R_COMING
    return R_RECEIVED if received is not None else ""


def _script_known(session: Session, sf: models.Shortform) -> bool:
    """꽂혀 있는 뮤즈 목소리가 읽은 대본을 아는가. #136 전에 꽂았고 요청 기록을 지웠으면 모른다(그대로 쓰되 '맞는 목소리'라 하지 않는다)."""
    return bool(jobs.voice_options(sf).get("script_key")) or session.get(models.MuseRequest, _muse_id(sf)) is not None


def only_in_video(session: Session, sf: models.Shortform) -> bool:
    """쓸 목소리가 예전 방식 '목소리 판' 안에만 있는가: 그냥 새 영상을 만들면 그 판과 함께 사라진다(muse.expire_shortform_voice)."""
    return reuse_state(session, sf) == R_RECEIVED and not muse_spec.is_narration(_received(session, sf).spec)


def live_request(session: Session, sf: models.Shortform) -> models.MuseRequest | None:
    """아직 끝나지 않았고 낡지 않은 목소리 먼저 요청."""
    return next((item for item in active_requests(session, sf.id)
                 if muse_spec.is_narration(item.spec) and not stale_reason(sf, item.spec)), None)


def voice_ready(session: Session, sf: models.Shortform) -> bool:
    """새로 맡길 까닭이 없는 목소리가 이미 있거나 오는 중인가(뺀 것·사람 확인이 필요한 것도 고를 수 있으니 센다).
    다시 승인할 때 "목소리도 바로 맡기기"를 저절로 켜 두지 않는다(크레딧을 또 쓰지 않게)."""
    return bool(reuse_state(session, sf) or _choices(session, sf) or (_holds_voice(sf) and not muse_voice_outdated(session, sf)))


def place_refusal(sf: models.Shortform) -> str:
    if sf.status == models.SF_SCRIPT_REVIEW:
        return "대본을 승인하면 그대로 써요"
    if rewrite.marker(sf):
        return "대본을 다시 쓰는 중이라 꽂지 않았어요"
    if sf.status == models.SF_FINAL_REVIEW:
        return "영상을 만든 뒤라 꽂지 않았어요. 그림·목소리 탭의 [여기로 돌아가서 고치기]를 누르면 쓸 수 있어요"
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        return "완성했거나 그만둔 편이라 꽂지 않았어요"
    if sf.status not in PLACE_STATES:
        return "영상을 만드는 중이라 꽂지 않았어요. 끝난 뒤 그림·목소리 탭의 [여기로 돌아가서 고치기]를 누르면 쓸 수 있어요"
    return ""


def place(sf: models.Shortform, item: models.MuseRequest, *, force: bool = False, parking: bool = False) -> tuple[list[str], list[str], str]:
    """받은 목소리를 올린 목소리 자리에 꽂고 장면 길이를 목소리에 맞춘다. (커밋한 뒤 지울 파일, 새로 만든 파일, 꽂지 않은 까닭).
    force면 사용자가 고른 것이라 직접 올린 목소리도 바꾼다(올린 목소리 파일은 지운다). parking이면 곧 치워 둘 대본에 붙이는 것이라
    상태를 보지 않는다(gather)."""
    reason = ("" if parking else place_refusal(sf)) or stale_reason(sf, item.spec)
    if reason:
        return [], [], reason
    if user_voice(sf) and not force:
        return [], [], "직접 올린 목소리가 있어 꽂지 않았어요. 뮤즈 목소리로 바꾸려면 [이 목소리 쓰기]를 눌러 주세요"
    check = _check(item)
    source = _root() / str(check.get("audio") or "")
    if not check.get("audio") or not source.is_file():
        return [], [], "받은 소리 파일이 없어요. 다시 맡겨 주세요"
    stale = _voice_files(sf)
    clear_error = sf.status == models.SF_VOICE_WAIT and jobs.voice_error(sf)
    words = check.get("words")
    seconds = float(check.get("heard_seconds") or check.get("seconds") or 0)
    folder = jobs.shortform_dir(sf.id) / voice.FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"muse-{item.id}-{jobs.new_stamp()}.m4a"
    try:
        shutil.copyfile(source, target)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    fresh = [target.relative_to(_root()).as_posix()]
    raw = {"path": fresh[0], "seconds": seconds, "words": words}
    paced: dict = {}
    try:  # 빠르기 맞추기(이슈 #147). 못 하면 받은 그대로
        path, made = pace.make(pace.Source(fresh[0], seconds, words, voice.texts(sf.scenes), pace.SPEED), _log(sf.id))
        fresh.append(path)
        seconds, words, paced = made.seconds, made.words, {pace.RAW: raw, pace.INFO: made.info}
    except Exception as exc:
        logger.warning(f"muse voice pace skipped: {exc}", exc_info=not isinstance(exc, pace.PaceError), extra=_log(sf.id))
    fit = voice.timing(sf.scenes, words, seconds)
    sf.voice_path, sf.voice_seconds, sf.voice_words = fresh[-1], seconds, words
    sf.scenes = voice.with_seconds(sf.scenes, fit.seconds)
    notes = (str(check.get("note") or ""), voice.length_note(seconds))
    sf.options = {**(sf.options or {}), "voice": {
        "mode": jobs.VOICE_UPLOAD, "name": f"뮤즈 목소리 · {check.get('voice_label') or ''}".rstrip(" ·"),
        "muse_request_id": item.id, "script_key": jobs.script_key(sf.scenes), jobs.VOICE_READ: jobs.read_texts(sf.scenes),
        "heard_note": str(check.get("note") or ""), "matched": fit.matched, "approx": fit.approx,
        "note": " ".join(n for n in notes if n), "warning": "", **paced}}
    if clear_error:
        sf.error = ""
    return stale, fresh, ""


def _voice_files(sf: models.Shortform) -> list[str]:
    """지금 목소리 자리의 파일들(처리한 소리, 처리 대기 원본, 뽑다 만 소리) 가운데 이전 대본들이나 [돌아가기 취소]가 쓰지 않는 것(#145)."""
    pending = jobs.pending_voice(sf)
    names = (sf.voice_path, pending, voice.output_for(pending) if pending else "", pace.raw_path(jobs.voice_options(sf)))
    held = kept.files(sf)
    return [name for name in names if name and name not in held]


def _place_video_voice(sf: models.Shortform, item: models.MuseRequest) -> tuple[list[str], list[str]]:
    """예전 방식 목소리 판의 소리를 올린 목소리처럼 처리 대기로 둔다: [영상 만들기] 때 워커(jobs.VoiceStep)가 소리를 뽑아 지금 대본에
    맞춘다. 파일은 복사한다(목소리 판은 새 영상이 나오면 지워진다). (커밋한 뒤 지울 파일, 새 파일)."""
    result = _video_result(item)
    source = _root() / result.filename
    stale = _voice_files(sf)
    clear_error = sf.status == models.SF_VOICE_WAIT and jobs.voice_error(sf)
    folder = jobs.shortform_dir(sf.id) / voice.FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"src-{uuid.uuid4().hex}{source.suffix}"
    try:
        shutil.copyfile(source, target)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    fresh = target.relative_to(_root()).as_posix()
    voice_name = str((item.spec or {}).get("voice") or "")
    made = ((sf.options or {}).get(jobs.SOUND_KEY) or {}).get("made") or {}
    sounded = bool(made.get("on"))  # 배경음·효과음이 든 영상에 목소리를 입힌 판: 소리를 뽑으면 배경음도 따라온다(#147)
    sf.voice_path, sf.voice_seconds, sf.voice_words = "", 0.0, None
    sf.options = {**(sf.options or {}), "voice": {
        "mode": jobs.VOICE_UPLOAD, "source": fresh, "muse_request_id": item.id, "script_key": jobs.script_key(sf.scenes),
        jobs.VOICE_READ: jobs.read_texts(sf.scenes),
        "name": f"뮤즈 목소리 · {muse_spec.SHORTFORM_VOICES.get(voice_name, voice_name)}".rstrip(" ·"), **({"with_sound": True} if sounded else {})}}
    if clear_error:
        sf.error = ""
    return stale, [fresh]


def refit(sf: models.Shortform) -> None:
    """꽂혀 있는 목소리에 지금 대본의 장면 길이를 다시 맞춘다(끊는 자리·강조만 바꿔도 대본 고치기가 장면 길이를 어림값으로 되돌린다).
    자막 시각은 영상을 만들 때 지금 대본으로 다시 나눈다(shortform/render.timing)."""
    if not sf.voice_path:
        return
    fit = voice.timing(sf.scenes, sf.voice_words, sf.voice_seconds)
    sf.scenes = voice.with_seconds(sf.scenes, fit.seconds)
    sf.options = {**(sf.options or {}), "voice": {**jobs.voice_options(sf), "matched": fit.matched, "approx": fit.approx}}


def reuse(session: Session, sf: models.Shortform) -> tuple[list[str], list[str]]:
    """이미 받은 목소리를 그대로 쓴다(#136): 그림·목소리 단계로 돌아올 때마다(다시 승인, 되돌리기, 그림 바꾸기) 부른다. 직접 올린 목소리와
    지금 대본을 읽은 뮤즈 목소리는 그대로 두고, 받아 두기만 한 것이 있으면 꽂는다. 사용자가 [목소리 빼기]로 뺀 것은 다시 꽂지 않는다.
    (커밋한 뒤 지울 파일, 새 파일). sf는 잠근 행, 커밋은 부르는 쪽이."""
    if place_refusal(sf):
        return [], []
    return _place_received(session, sf)


def gather(session: Session, sf: models.Shortform, scenes: list[dict]) -> tuple[list[str], list[str]]:
    """대본을 scenes로 바꾸기 직전(#142 rewrite, 커밋 전): 지금 대본으로 받아 두기만 한 목소리(예전 방식 목소리 판 포함)를 목소리 자리에 붙인다.
    그래야 이전 대본과 함께 치워 두었다가 되돌릴 때 다시 쓴다. 두면 새로 맡기거나(entrust) 새 영상을 만들 때 지워진다."""
    if jobs.script_key(scenes) == jobs.script_key(sf.scenes):
        return [], []
    return _place_received(session, sf, parking=True)


def _place_received(session: Session, sf: models.Shortform, parking: bool = False) -> tuple[list[str], list[str]]:
    if reuse_state(session, sf) != R_RECEIVED:
        return [], []
    item = _received(session, sf)
    try:
        if muse_spec.is_narration(item.spec):
            stale, fresh, blocked = place(sf, item, parking=parking)
            if blocked:
                return [], []
            _mark_placed(item)
        else:
            stale, fresh = _place_video_voice(sf, item)
    except OSError:  # 파일을 옮기지 못해도 승인·되돌리기는 막지 않는다([이 목소리 쓰기]로 다시 할 수 있다)
        logger.exception("muse voice not reused", extra=_log(sf.id))
        return [], []
    logger.info("muse voice reused", extra=_log(sf.id))
    return stale, fresh


def on_approved(session: Session, sf: models.Shortform) -> tuple[list[str], list[str]]:
    """승인 ② 직후(커밋 전): 받은 목소리를 이어 쓰고(reuse), 대본 단계 동안 붙들어 둔 대기 요청이 있으면 뮤즈가 다시 보게 알린다."""
    found = reuse(session, sf)
    if not found[1] and reuse_state(session, sf) == R_IN_USE:
        refit(sf)
    _wake(session, sf)
    return found


def on_resumed(session: Session, sf: models.Shortform) -> tuple[list[str], list[str]]:
    """[대본만 다시 쓰기]가 실패하거나 그만둬 예전 대본으로 돌아옴(#142, 커밋 전): 그동안 받아 둔 목소리를 꽂고 붙들어 둔 요청을 다시 알린다."""
    found = reuse(session, sf)
    _wake(session, sf)
    return found


def _wake(session: Session, sf: models.Shortform) -> None:
    """붙들어 둔 대기 요청이 있으면 뮤즈가 피드를 다시 읽게 한다."""
    live = live_request(session, sf)
    if live is not None and live.status == models.MUSE_WAITING:
        muse.bump_version(session, live.owner_id)


def _mark_placed(item: models.MuseRequest) -> None:
    check = _check(item)
    check.update(placed=True, blocked="")
    _set_check(item, check)


def adopt(session: Session, sf: models.Shortform, user: models.User) -> tuple[list[str], list[str]]:
    """[이 목소리 쓰기]: 받아 둔 뮤즈 목소리(통과한 것, 사람 확인이면 가장 나은 것)를 꽂는다. 직접 올린 목소리가 있으면 바꾼다.
    (커밋한 뒤 지울 파일, 새 파일). 꽂을 수 없는 상태나 받은 목소리가 없으면 409. 커밋은 부르는 쪽이."""
    if sf.owner_id != user.id:
        raise HTTPException(403, "다른 사람 숏폼은 볼 수만 있어요")
    reason = place_refusal(sf)
    if reason:
        raise HTTPException(409, reason.replace("꽂지 않았어요", "지금은 쓸 수 없어요"))
    item = _offered(session, sf)
    if item is None:
        raise HTTPException(409, "쓸 수 있는 뮤즈 목소리가 없어요")
    if not muse_spec.is_narration(item.spec):
        return _place_video_voice(sf, item)
    stale, fresh, blocked = place(sf, item, force=True)
    if blocked:
        raise HTTPException(409, blocked)
    _mark_placed(item)
    return stale, fresh


# ---------- 화면 ----------

STATE_LABELS = {
    "none": "",
    "waiting": "맡김",
    "making": "뮤즈가 만드는 중",
    "checking": "검사 중",
    "accepted": "받음",
    "retrying": "다시 부탁함",
    "needs_human": "사람 확인 필요",
    "stale": "지난 요청",
    "cancelled": "취소함",
}


def _voice_asked(session: Session, sf: models.Shortform) -> bool:
    """기본 목소리가 이 편에 이미 맡긴 요청의 것인가(muse.shortform_default_voice가 보는 바로 그 요청). 아니면 처음 고르는 목소리다."""
    spec = session.scalar(select(models.MuseRequest.spec).where(models.MuseRequest.shortform_id == sf.id).order_by(models.MuseRequest.id.desc()).limit(1))
    return isinstance(spec, dict) and (spec.get("voice") or muse_spec.SHORTFORM_LEGACY_VOICE) in muse_spec.SHORTFORM_VOICES


def view(session: Session, sf: models.Shortform) -> dict:
    """숏폼 화면의 목소리 먼저 칸(주인에게만). state는 STATE_LABELS의 열쇠. busy면 화면이 다시 읽는다."""
    item = latest(session, sf.id)
    spec = (item.spec or {}) if item is not None else {}
    check = _check(item) if item is not None else {}
    state, issues, note = "none", [], ""
    attempt = int(spec.get("attempt") or 1)
    if item is not None:
        stale = stale_reason(sf, spec)
        closed = sf.status in (models.SF_APPROVED, models.SF_CANCELLED)
        if stale and (item.status in ACTIVE or (item.status == models.MUSE_DONE and not closed)):
            state, note = "stale", stale
        elif item.status == models.MUSE_WAITING:
            state = "retrying" if attempt > 1 else "waiting"
        elif item.status == models.MUSE_TAKEN:
            state = "retrying" if attempt > 1 else "making"
        elif item.status in (models.MUSE_RECEIVED, models.MUSE_CHECKING):
            state = "checking"
        elif item.status == models.MUSE_DONE:
            state = "accepted" if check.get("verdict") == V_PASSED else "needs_human"
            note = str(check.get("note") or "")
        elif check.get("verdict") == V_STALE:
            state, note = "stale", str(check.get("note") or "")
        else:
            state = "cancelled"
        if state == "retrying":
            issues = list(spec.get("previous_issues") or [])
        elif state in ("accepted", "needs_human"):
            issues = list(check.get("issues") or [])
    best = _offered(session, sf)
    shown = None
    if best is not None and muse_spec.is_narration(best.spec):
        best_check = _check(best)
        result = _result(best)
        in_use = _muse_id(sf) == best.id
        shown = {"request_id": best.id, "result_id": result.id if result is not None else None,
                 "attempt": int((best.spec or {}).get("attempt") or 1), "seconds": float(best_check.get("seconds") or 0),
                 "scene_seconds": list(best_check.get("scene_seconds") or []), "in_use": in_use,
                 "can_use": not place_refusal(sf), "replaces_upload": user_voice(sf),
                 "blocked": "" if in_use else place_refusal(sf) or ("직접 올린 목소리가 있어 꽂지 않았어요" if user_voice(sf) else ""),
                 "length_note": length_note(float(best_check.get("seconds") or 0)),
                 "issues": list(best_check.get("issues") or [])}
    elif best is not None:  # 예전 방식으로 받은 목소리 판의 소리(#136)
        result, in_use = _video_result(best), _muse_id(sf) == best.id
        shown = {"request_id": best.id, "result_id": result.id, "attempt": 1, "seconds": float(result.seconds or 0),
                 "scene_seconds": [], "in_use": in_use, "can_use": not place_refusal(sf), "replaces_upload": user_voice(sf),
                 "blocked": "" if in_use else place_refusal(sf), "length_note": length_note(float(result.seconds or 0)), "issues": []}
    outdated = muse_voice_outdated(session, sf)
    refusal = entrust_refusal(sf)
    connected = muse.connected(session, sf.owner_id)
    return {
        "state": state, "label": STATE_LABELS.get(state, ""), "busy": state in ("waiting", "making", "checking", "retrying"),
        "request_id": item.id if item is not None else None, "status": item.status if item is not None else "",
        "attempt": attempt, "max_attempts": MAX_ATTEMPTS, "issues": issues, "note": note,
        "voice": muse.shortform_default_voice(session, sf),  # 지금 맡기면 갈 목소리(화면의 선택과 크레딧 안내가 이것을 따른다)
        "voice_asked": _voice_asked(session, sf),
        "created_at": muse._iso(item.created_at) if item is not None else None,
        "muse_notes": item.notes if item is not None else "",
        "voice_outdated": outdated,  # 꽂혀 있는 뮤즈 목소리가 고치기 전 대본을 읽은 것
        "reuse": reuse_state(session, sf),  # 다시 맡기지 않아도 되는 목소리(R_*), 비면 없음
        "candidate": shown, "connected": connected, "can_entrust": refusal or ("" if connected else NOT_CONNECTED),
        "auto_default": last_auto(session, sf.owner_id) and not voice_ready(session, sf),
        # 맡기기 전에 보이는 어림 길이(대본 글자 기준)와 60초를 넘는지
        "estimate_seconds": muse_spec.narration_estimate(voice.texts(sf.scenes)), "target_seconds": limits.TOTAL_MAX,
        "entrust_note": str((sf.options or {}).get(NOTE_KEY) or ""),
    }


# ---------- 워커: 검사 ----------

@dataclass
class CheckJob:
    request_id: int
    shortform_id: int
    source: str  # 받은 소리(업로드 폴더 기준)
    result_file: str  # 그 결과 행의 파일(저장할 때 바뀌었으면 그사이 새 결과가 온 것)
    texts: list[str]
    numbers: list[int]
    output: str  # 검사하며 뽑을 소리(muse/<id>/heard-*.m4a)


@dataclass
class Finding:
    issues: list[dict] = field(default_factory=list)  # [{scene: 장면 번호 또는 None, issue: 사람이 읽는 짧은 말}]
    fixed: list[dict] = field(default_factory=list)  # 꽂을 때 우리가 맞추는 것(빠르기·긴 쉼, pace.py): 다시 부탁하지 않는다
    seconds: float = 0.0  # 뽑은 소리 길이
    words: list | None = None
    recognized: bool = False  # 인식기가 낱말을 돌려줬는가(없거나 실패하면 False: 다시 부탁하지 않는다)
    matched: float = 0.0
    scene_seconds: list[float] = field(default_factory=list)
    note: str = ""
    audio: bool = True  # 뽑은 소리 파일이 있는가(파일 탓으로 못 뽑았으면 False: 가장 나은 것에서 뺀다)
    error: str = ""  # 서버 탓으로 검사하지 못함(ffmpeg 없음·시간 초과 등)

    @property
    def score(self) -> float:
        return round(self.matched - ISSUE_WEIGHT * len(self.issues), 4)


def claim_next() -> int | None:
    """가장 오래된 검사 대기(received) 요청을 checking으로 바꾸고 id. 없으면 None."""
    with SessionLocal() as session:
        item = session.scalars(select(models.MuseRequest).where(models.MuseRequest.status == models.MUSE_RECEIVED)
                               .order_by(models.MuseRequest.id).limit(1).with_for_update(skip_locked=True)).first()
        if item is None:
            return None
        item.status = models.MUSE_CHECKING
        session.commit()
        return item.id


def recover(session: Session) -> None:
    """워커가 검사하다 죽었으면 다시 검사 대기로(app/worker.py recover_interrupted). 남은 검사 소리는 다음 검사가 지운다."""
    result = session.execute(update(models.MuseRequest).where(models.MuseRequest.status == models.MUSE_CHECKING)
                             .values(status=models.MUSE_RECEIVED))
    if result.rowcount:
        logger.info("requeued %d interrupted narration check(s)", result.rowcount)


def _leftovers(request_id: int, keep: str) -> None:
    """이 요청 폴더의 예전 검사 소리 가운데 지금 쓰는 것(keep)이 아닌 것을 지운다(죽은 워커가 남긴 것)."""
    folder = _root() / muse_results.request_dir(request_id)
    if not folder.is_dir():
        return
    for path in folder.glob(f"{HEARD_PREFIX}*"):
        relative = path.relative_to(_root()).as_posix()
        if relative != keep:
            unlink([relative])


def _prepare(session: Session, request_id: int) -> CheckJob | None:
    # 잠그고 새로 읽는다: 그사이 취소하거나 새 결과가 온 것을 아래에서 덮어쓰지 않게
    item = session.get(models.MuseRequest, request_id, with_for_update=True, populate_existing=True)
    if item is None or item.status != models.MUSE_CHECKING:
        return None
    row = _result(item)
    if row is None or not (_root() / row.filename).is_file():
        item.status = models.MUSE_DONE
        _set_check(item, {"verdict": V_ERROR, "note": "받은 소리 파일이 없어요. 다시 맡겨 주세요"})
        return None
    _leftovers(item.id, str(_check(item).get("audio") or ""))
    scenes = [scene for scene in (item.spec or {}).get("scenes") or [] if isinstance(scene, dict)]
    return CheckJob(
        request_id=item.id, shortform_id=item.shortform_id, source=row.filename, result_file=row.filename,
        texts=[str(scene.get("text") or "") for scene in scenes],
        numbers=[int(scene.get("n") or index) for index, scene in enumerate(scenes, start=1)],
        output=f"{muse_results.request_dir(item.id)}/{HEARD_PREFIX}{uuid.uuid4().hex}.m4a")


_VOLUME = re.compile(r"(mean|max)_volume:\s*(-?inf|-?[\d.]+) dB")
_SILENCE = re.compile(r"silence_(start|end):\s*(-?[\d.]+)")


@dataclass
class Sound:
    """소리 자체를 잰 값(인식과 상관없이 ffmpeg로)."""
    mean: float  # dB
    peak: float  # dB
    silences: list[tuple[float, float]] = field(default_factory=list)  # LONG_PAUSE보다 긴 조용한 곳(시작, 끝)


def measure(path: Path, seconds: float) -> Sound | None:
    """소리 크기와 긴 침묵(ffmpeg volumedetect·silencedetect 한 번에). 잴 수 없으면 None(무음·침묵 검사를 건너뛴다)."""
    ffmpeg = shutil.which(get_settings().ffmpeg_bin)
    if ffmpeg is None:
        return None
    filters = f"silencedetect=noise={SILENCE_DB:g}dB:d={LONG_PAUSE:g},volumedetect"
    try:
        proc = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-i", str(path), "-vn", "-af", filters, "-f", "null", "-"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    volume = {name: float(value) for name, value in _VOLUME.findall(proc.stderr or "")}
    if "mean" not in volume or "max" not in volume:
        return None
    silences, start = [], None
    for name, value in _SILENCE.findall(proc.stderr or ""):
        if name == "start":
            start = max(float(value), 0.0)
        elif start is not None:
            silences.append((start, float(value)))
            start = None
    if start is not None:  # 끝까지 조용함
        silences.append((start, seconds))
    return Sound(volume["mean"], volume["max"], silences)


def _ends_sentence(token: str) -> bool:
    return clip_scenes.strip_marks(token).rstrip("\"'”’」』)").endswith(SENTENCE_ENDS)


def length_note(seconds: float) -> str:
    """60초를 넘은 목소리 알림(막지 않는다). 올린 목소리 알림과 같은 여유(voice.length_note)."""
    if seconds <= limits.TOTAL_MAX + voice.LENGTH_SLACK:
        return ""
    return f"목소리가 {seconds:.0f}초예요. {limits.TOTAL_MAX:.0f}초 안으로 하려면 대본을 줄여 주세요."


def evaluate(texts: list[str], numbers: list[int], words: list | None, seconds: float, sound: Sound | None,
             note: str = "") -> Finding:
    """받은 목소리 검사: 거의 무음, (인식이 되면) 대본과 맞는 정도. 이 둘만 다시 부탁한다(issues).
    장면별 말 빠르기와 긴 쉼은 꽂을 때 우리가 맞추므로(pace.py, 이슈 #147) 다시 부탁하지 않고 fixed에 적는다. 크게 벗어난 빠르기는
    맞춰도 어색할 수 있어 들어 보라고 알린다(note)."""
    found = Finding(seconds=round(seconds, 2), words=words, note=note)

    def add(scene: int | None, issue: str) -> None:
        found.issues.append({"scene": scene, "issue": issue})

    def fixed(scene: int, issue: str) -> None:
        found.fixed.append({"scene": scene, "issue": issue})

    if sound is not None and (sound.peak < SILENT_MAX_DB or sound.mean < SILENT_MEAN_DB):
        add(None, "거의 무음이에요. 목소리가 또렷이 들리게 다시 읽어 주세요")
    fit = voice.timing([{"text": text} for text in texts], words, seconds)
    found.scene_seconds = [round(s, 2) for s in fit.seconds]
    if words is None:  # 인식기가 없거나 실패: 뮤즈 탓이 아니므로 무음만 보고 알림을 남긴다
        found.note = note or "음성 인식을 하지 못해 대본대로 읽었는지 확인하지 못했어요. 들어 봐 주세요."
        return found
    found.recognized, found.matched = True, fit.matched
    if not words:
        add(None, "말소리를 알아듣지 못했어요. 대본을 또렷하게 읽어 주세요")
        return found
    if fit.matched < MATCH_MIN:
        add(None, f"대본과 {fit.matched * 100:.0f}%만 맞아요. 대본 낱말 그대로 읽어 주세요")
        return found  # 맞은 낱말이 적으면 장면별 시간도 짐작이라 더 보지 않는다
    tokens, owner = [], []
    for index, text in enumerate(texts):
        for word in (word for chunk in clip_scenes.chunk_words(text) for word in chunk):
            tokens.append(word)
            owner.append(index)
    # 클립 맞추기(clips/voice.align)가 쓰는 낱말 시간 그대로(못 맞춘 낱말은 앞뒤 사이를 음절로 나눈 값)
    times, _ = clip_voice._token_times(tokens, words, seconds)
    inner = []  # 말 사이의 침묵(앞뒤 끝 제외)
    for start, end in sound.silences if sound is not None else []:
        length = end - start
        if start < 0.1 or end > seconds - 0.1:
            if length > EDGE_SILENCE_MAX:
                fixed(numbers[0 if start < 0.1 else -1], f"{'시작' if start < 0.1 else '끝'} 부분이 {length:.1f}초 동안 조용해요")
            continue
        inner.append((start, end))
        k = max((i for i, (begin, _) in enumerate(times) if begin < start + 0.1), default=0)
        # 인식 시각은 낱말 하나쯤 어긋날 수 있어, 바로 앞 경계도 침묵 시작과 가까우면 그 경계의 쉼으로 본다
        near = [i for i in (k - 1, k) if 0 <= i < len(tokens) - 1 and (i == k or times[i][1] > start - BOUNDARY_SLACK)]
        allowed = any(owner[i] != owner[i + 1] or _ends_sentence(tokens[i]) for i in near)
        if not allowed:
            fixed(numbers[owner[k]], f"문장 중간에 {length:.1f}초 쉬어요")
        elif length > SCENE_PAUSE_MAX:
            fixed(numbers[owner[k]], f"뒤에서 {length:.1f}초나 쉬어요")
    odd: list[int] = []
    for index, text in enumerate(texts):
        mine = [times[i] for i, scene in enumerate(owner) if scene == index]
        syllables = muse_spec.reading_syllables(text)
        if not mine or syllables < RATE_MIN_SYLLABLES:
            continue
        begin, end = mine[0][0], mine[-1][1]
        quiet = sum(max(min(end, stop) - max(begin, start), 0.0) for start, stop in inner)
        rate = syllables / max(end - begin - quiet, 0.1)  # 긴 침묵은 위에서 따로 알렸다
        if rate > FAST:
            fixed(numbers[index], f"너무 빨라요(초당 {rate:.1f}음절)")
            odd.append(numbers[index])
        elif rate < SLOW:
            fixed(numbers[index], f"너무 느려요(초당 {rate:.1f}음절)")
            odd.append(numbers[index])
    if odd:
        found.note = " ".join(n for n in (found.note, f"장면 {', '.join(map(str, odd))}은 읽는 빠르기가 많이 달라 맞췄어요. 들어 봐 주세요.") if n)
    return found


def process_audio(source: Path, output: Path) -> clip_voice.VoiceResult:
    """소리 뽑기 + 인식(따로 띄운 프로세스). 올린 목소리와 같은 함수(voice.process). 시험이 바꿔 끼운다."""
    return voice.process(source, output)


def analyze(job: CheckJob) -> Finding:
    """세션 없이: 소리를 뽑아 인식하고 검사한다. 파일 탓이면 까닭(다시 부탁), 서버 탓이면 error(다시 부탁하지 않는다)."""
    root = _root()
    try:
        result = process_audio(root / job.source, root / job.output)
    except voice.VoiceError as exc:
        unlink([job.output])
        if voice.user_file_fault(exc):
            return Finding(issues=[{"scene": None, "issue": "소리를 뽑지 못했어요. 소리가 든 파일인지 확인해 주세요"}],
                           recognized=True, audio=False)
        return Finding(error=str(exc))
    return evaluate(job.texts, job.numbers, result.words, result.seconds, measure(root / job.output, result.seconds), result.note)


def _record(finding: Finding, job: CheckJob, verdict: str, spec: dict) -> dict:
    voice_name = str(spec.get("voice") or "")
    return {"verdict": verdict, "issues": finding.issues, "fixed": finding.fixed, "note": finding.note or finding.error, "seconds": finding.seconds,
            "heard_seconds": finding.seconds, "matched": finding.matched, "recognized": finding.recognized,
            "score": finding.score, "audio": job.output if finding.audio and not finding.error else "", "words": finding.words,
            "scene_seconds": finding.scene_seconds, "placed": False, "blocked": "",
            "voice_label": muse_spec.SHORTFORM_VOICES.get(voice_name, voice_name)}


def _chain(session: Session, item: models.MuseRequest) -> list[models.MuseRequest]:
    chain = _chain_of(item)
    return [row for row in requests_of(session, item.shortform_id) if _chain_of(row) == chain]


def _ask_again(session: Session, sf: models.Shortform, item: models.MuseRequest, issues: list[dict]) -> models.MuseRequest:
    """자동 다시 부탁: 같은 목소리·메모로 attempt+1 요청을 새로 낸다(앞 요청은 done으로 이미 닫혔다)."""
    spec = item.spec or {}
    built = muse_spec.build_shortform_narration(
        sf, str(spec.get("voice") or muse_spec.SHORTFORM_LEGACY_VOICE), script_key=jobs.script_key(sf.scenes),
        approved=approved_stamp(sf), attempt=int(spec.get("attempt") or 1) + 1, previous_issues=issues,
        chain=_chain_of(item))
    again = models.MuseRequest(post_id=None, shortform_id=sf.id, owner_id=item.owner_id, status=models.MUSE_WAITING,
                               note=item.note or "", spec=built)
    session.add(again)
    muse.bump_version(session, item.owner_id)
    return again


def save_check(session: Session, job: CheckJob, finding: Finding) -> tuple[list[str], list[str]]:
    """검사 결과를 잠근 요청·숏폼에 쓴다. (커밋한 뒤 지울 파일, 커밋되지 않으면 지울 새 파일). 커밋은 부르는 쪽이.
    그사이 요청이 취소·삭제됐거나, 새 결과가 와서 다시 검사 대기가 됐거나(파일이 바뀜), 숏폼이 없어졌으면 이 검사는 버린다."""
    discard = ([job.output], [])
    # 잠그는 차례는 API(맡기기·취소·지우기)와 같게 숏폼 → 요청(거꾸로 잠그면 서로 기다리다 멈춘다)
    sf = session.get(models.Shortform, job.shortform_id, with_for_update=True, populate_existing=True)
    item = session.get(models.MuseRequest, job.request_id, with_for_update=True, populate_existing=True)
    if sf is None or item is None or item.status != models.MUSE_CHECKING:
        return discard
    row = _result(item)
    if row is None or row.filename != job.result_file:
        return discard
    stale_files = []
    old_audio = str(_check(item).get("audio") or "")
    if old_audio and old_audio != job.output:
        stale_files.append(old_audio)
    reason = stale_reason(sf, item.spec)
    if not reason and latest(session, sf.id).id != item.id:
        reason = "새로 맡긴 요청이 있어 이 결과는 쓰지 않아요"
    if reason:  # 늦게 온 결과는 꽂지 않고 버린다
        item.status = models.MUSE_CANCELLED
        stale_files.append(job.output)
        for other in _chain(session, item):
            stale_files += _drop_files(session, other)
        _set_check(item, {"verdict": V_STALE, "note": reason})
        logger.info("muse narration stale on check, dropped", extra=_log(sf.id))
        return stale_files, []
    spec = item.spec or {}
    attempt = int(spec.get("attempt") or 1)
    item.status = models.MUSE_DONE
    fresh = [] if finding.error else [job.output]
    if finding.error:
        stale_files.append(job.output)
        check = _record(finding, job, V_ERROR, spec)
        check["note"] = f"검사하지 못했어요. {finding.error}"
        _set_check(item, check)
        logger.warning("muse narration check failed: %s", finding.error, extra=_log(sf.id))
        return stale_files, fresh
    if not finding.issues:
        check = _record(finding, job, V_PASSED, spec)
        for other in _chain(session, item):  # 앞 시도에서 받은 나쁜 소리는 버린다
            if other.id != item.id:
                stale_files += _drop_files(session, other)
        _set_check(item, check)  # place가 검사 소리·낱말을 여기서 읽는다
        moved_out, placed, blocked = place(sf, item)
        stale_files += moved_out
        fresh += placed
        check.update(placed=bool(placed), blocked=blocked)
        _set_check(item, check)
        logger.info("muse narration accepted (attempt %d, placed=%s)", attempt, bool(placed), extra=_log(sf.id))
        return stale_files, fresh
    # 영상을 만들러 갔으면 다시 부탁하지 않는다(크레딧만 쓰고 꽂을 곳이 없다). 대본 단계면 새 부탁은 다시 승인할 때 나간다(feed_entry)
    waiting_for_voice = sf.status in PLACE_STATES or sf.status == models.SF_SCRIPT_REVIEW or bool(rewrite.marker(sf))
    mine = user_voice(sf)  # 직접 올린 목소리가 있으면 다시 받아도 꽂지 않으니 크레딧을 쓰지 않는다
    if (finding.recognized and attempt < MAX_ATTEMPTS and waiting_for_voice and not mine
            and muse.connected(session, item.owner_id)):
        _set_check(item, _record(finding, job, V_RETRY, spec))
        _ask_again(session, sf, item, finding.issues)
        logger.info("muse narration asked again (attempt %d → %d)", attempt, attempt + 1, extra=_log(sf.id))
        return stale_files, fresh
    # 사람 확인: 인식이 안 돼 다시 부탁하지 않거나, 세 번 다 나쁘거나, 영상을 만들러 갔거나, 직접 올린
    # 목소리가 있거나, 뮤즈 연결이 꺼졌다. 묶음에서 가장 나은 것만 남긴다
    check = _record(finding, job, V_HUMAN, spec)
    _set_check(item, check)
    tried = [row for row in _chain(session, item) if _check(row).get("audio")]
    best = max(tried, key=lambda row: (float(_check(row).get("score", -9)), row.id), default=item)
    for other in tried:
        if other.id != best.id:
            stale_files += _drop_files(session, other)
    check = _check(item)
    check["best"] = best.id
    if not finding.recognized:
        check["note"] = finding.note
    elif attempt >= MAX_ATTEMPTS:
        kept = "가장 나은 것을 남겼어요. 들어 보고 쓰거나 다시 맡겨 주세요" if tried else "쓸 수 있는 소리가 없어요. 다시 맡겨 주세요"
        check["note"] = f"{MAX_ATTEMPTS}번 받아 봤지만 검사를 통과하지 못했어요. {kept}"
    elif not waiting_for_voice:
        check["note"] = "검사에서 걸렸지만 영상을 만드는 중이거나 만든 뒤라 다시 부탁하지 않았어요"
    elif mine:
        check["note"] = "검사에서 걸렸지만 직접 올린 목소리가 있어 다시 부탁하지 않았어요"
    else:
        check["note"] = "뮤즈 연결이 꺼져 다시 부탁하지 못했어요"
    _set_check(item, check)
    if best.id != item.id:
        fresh = []  # 이번 검사 소리는 방금 버렸다(stale_files에 들어 있다)
    logger.info("muse narration needs human check (attempt %d)", attempt, extra=_log(sf.id))
    return stale_files, fresh


def check_request(request_id: int) -> None:
    """검사 하나를 끝까지(워커가 부른다). 예상 못 한 오류면 요청을 사람 확인으로 닫는다(다시 돌지 않게)."""
    fresh: list[str] = []
    try:
        with SessionLocal() as session:
            job = _prepare(session, request_id)
            session.commit()
        if job is None:
            return
        fresh = [job.output]
        finding = analyze(job)
        with SessionLocal() as session:
            stale, fresh = save_check(session, job, finding)
            fresh = list(dict.fromkeys([*fresh, job.output]))  # 커밋이 실패하면 이번 검사 소리도 지운다
            session.commit()
        fresh = []  # 커밋됐다: 아래에서 오류가 나도 새 파일은 남긴다
        unlink(stale)
    except Exception:
        logger.exception("muse narration check crashed", extra={"job_id": request_id, "stage": "muse_narration"})
        unlink(fresh)
        try:
            with SessionLocal() as session:
                item = session.get(models.MuseRequest, request_id, with_for_update=True)
                if item is not None and item.status == models.MUSE_CHECKING:
                    item.status = models.MUSE_DONE
                    _set_check(item, {"verdict": V_ERROR, "note": "검사하다 오류가 났어요. 다시 맡겨 주세요"})
                    session.commit()
        except Exception:
            logger.exception("could not close crashed narration check", extra={"job_id": request_id, "stage": "muse_narration"})
