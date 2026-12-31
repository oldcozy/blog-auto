"""[대본만 다시 쓰기]·[다시 조사]·주제 바꾸기와 [이전 대본으로 되돌리기](이슈 #142·#145). 새 대본이 다 될 때까지 예전 것을 남긴다.

- 시작(start·start_research): 사람 차례에서만. 아무것도 지우지 않고 options["rewrite"]에 고른 첫마디와 돌아갈 단계만 적고 대본 쓰기(또는 조사)로
  간다. 승인 시각도 그대로 둔다(실패하면 그 단계로 그대로 돌아가려고).
- 쓰는 동안: 새 조사 결과와 새 대본은 options["rewrite"]에만 있고 sf.scenes·research는 예전 것이다. 그래서 어느 걸음이 실패하거나
  사용자가 [다시 쓰기 그만두기]를 누르면(stop) 예전 대본·그림·목소리·영상·승인이 시작하기 전 그대로 있다.
- 끝(finish): 사실 확인까지 끝나야 한 번에 바꾼다(_swap). 문장을 고쳤을 때처럼 승인 ②·③이 풀린다. 만든 영상은 새 영상이 나올 때까지 둔다.
  어느 그림을 이어 쓰는지는 depends.keeps_picture가 정한다. 나머지 그림과 목소리는 예전 대본과 함께 치워 둔다. 읽는 말이 한 편 모두
  같으면 목소리도 그대로다(#136).
- 치워 둔 대본(kept.py): 바로 앞 것 하나(previous_script)와, 그보다 앞의 것(older_scripts, 상한 kept.OLDER_MAX) 가운데 사람이 올린 파일이나
  목소리가 든 것, 사람이 글을 고쳤거나 붙여 넣은 것(kept.HAND_KEY, #286). 나머지는 밀려날 때 저절로 지운다(AI 그림 파일은 둔다). 올린 파일·
  목소리가 든 것만으로 상한이 차면 새로 쓰기 전에 하나를 지워 달라고 한다. 글만 고친 것은 자리가 모자라면 오래된 것부터 저절로 버린다.
  되돌리기(revert)는 지금 대본과 맞바꾸는 것이라 다시 누르면 새 대본으로 온다.
- 뮤즈 목소리 요청: 쓰는 동안은 대본 확인 단계로 돌아간 것과 같다(narration.stale_reason·feed_entry). 아직 안 가져간 요청은 내보내지 않고
  붙들고, 가져간 요청의 결과는 받아 검사까지 하되 꽂지 않는다. 새 대본으로 바뀌면 읽은 말이 달라 낡은 요청이 되어 붙지 않고, 실패·그만두기면
  이어 쓴다.
"""

import uuid
from pathlib import Path

from app import models
from app.ai import absurd
from app.ai import shortform as writer
from app.ai import story as stories
from app.clips.scenes import plain_text
from app.config import get_settings
from app.shortform import depends, jobs, kept, look, mood, states, undo
from app.timeutil import now as _now

REWRITE_KEY = "rewrite"  # options: {"hook", "from"(돌아갈 상태), "error", "change"(depends.CHANGES), "research"(새로 조사한 것), "draft": {"scenes", "story", "look"}}
PREVIOUS_KEY = kept.PREVIOUS_KEY
ID_KEY = "script_id"  # 지금 대본의 이름표(다시 쓴 것인지, 고치기만 한 것인지 가른다). 없으면 처음 쓴 대본
TOPIC_KEY = "script_topic"  # 지금 대본의 주제가 sf의 주제와 다를 때(새 주제로 조사하는 동안, 실패한 뒤) 그 대본의 주제
TOPIC_FIELDS = ("topic", "title", "angle")
PRIVATE_KEYS = (REWRITE_KEY, *kept.KEYS, ID_KEY, TOPIC_KEY)  # API의 options에는 싣지 않는다(크다). 화면은 rewriting·previous_script 등을 본다
STAGES = (models.SF_SCRIPT_REVIEW, models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW)
RESEARCH_STAGES = (*STAGES, models.SF_APPROVED)  # [다시 조사하고 대본 쓰기]는 완성한 편에서도(#159)
FINISHED = (models.SF_FINAL_REVIEW, models.SF_APPROVED)  # 완성 영상이 지금 것인 단계
TITLE_MAX = 100
RUNNING = (models.SF_RESEARCH_QUEUED, models.SF_RESEARCHING, models.SF_SCRIPT_QUEUED, models.SF_SCRIPTING, models.SF_CHECK_QUEUED,
           models.SF_CHECKING)


_set = kept.put


def marker(sf: models.Shortform) -> dict:
    """다시 쓰는 중이면 그 표시, 아니면 빈 값(처음 쓰는 대본·다른 단계)."""
    found = (sf.options or {}).get(REWRITE_KEY)
    return found if isinstance(found, dict) and sf.status in RUNNING else {}


previous = kept.previous


def script_id(sf: models.Shortform) -> str:
    return str((sf.options or {}).get(ID_KEY) or "")


def _view(found: dict) -> dict:
    return {"first": plain_text(found["scenes"][0].get("text")), "scenes": len(found["scenes"]), "at": str(found.get("at") or "")}


def previous_view(sf: models.Shortform) -> dict | None:
    """화면에 보일 이전 대본: 첫 장면 글, 장면 수, 바뀐 때."""
    if not previous(sf):
        return None
    cut = previous(sf).get("cut")  # [이 장면 빼기](#167)로 남긴 것이면 뺀 장면 번호
    return {**_view(previous(sf)), **({"cut": cut} if cut else {})}


def older_view(sf: models.Shortform) -> list[dict]:
    """화면에 보일 더 예전 대본들: 이전 대본 칸에 key(되돌리기·지우기에 쓴다)·주제·올린 파일 수·목소리가 있는지."""
    return [{**_view(one), "key": str(one.get("key") or ""), "topic": str((one.get("topic") or {}).get("title") or ""),
             "uploads": len(uploads(sf, one)), "voice": bool(kept.voice_files(one.get("voice")))} for one in kept.older(sf)]


def uploads(sf: models.Shortform, found: dict) -> list[models.ShortformAsset]:
    return [a for a in sf.assets if str(a.id) in (found.get("assets") or {}) and a.kind in models.SF_ASSET_USER_KINDS and a.path]


def _has_files(sf: models.Shortform, found: dict) -> bool:
    """사람이 올린 조각·그림이나 목소리가 든 대본인가: 저절로 지우지 않는다."""
    return bool(uploads(sf, found) or kept.voice_files(found.get("voice")))


def _text_only(sf: models.Shortform, found: dict) -> bool:
    """글만 고친(붙여 넣은) 대본: 남기되 자리가 모자라면 버려도 된다."""
    return bool((found.get("research") or {}).get(kept.HAND_KEY)) and not _has_files(sf, found)


def _held(sf: models.Shortform) -> int:
    """[더 예전 대본]에서 저절로 비울 수 없는 자리 수."""
    return sum(1 for one in kept.older(sf) if not _text_only(sf, one))


def precious(sf: models.Shortform, found: dict) -> bool:
    """이전 대본 자리에서 밀려날 때 남기는 대본인가."""
    return _has_files(sf, found) or (_text_only(sf, found) and _held(sf) < kept.OLDER_MAX)


def full(sf: models.Shortform) -> str:
    """대본을 새로 쓰면 올린 파일이 든 대본을 남길 자리가 없는가. 그 까닭(비면 자리가 있다)."""
    if _held(sf) < kept.OLDER_MAX or not previous(sf) or not _has_files(sf, previous(sf)):
        return ""
    extra = _held(sf) - kept.OLDER_MAX + 1  # [돌아가기 취소]는 막지 않으므로 넘쳐 있을 수 있다(undo.cancel)
    return (f"올린 그림·목소리가 든 예전 대본을 {kept.OLDER_MAX}개까지 남겨요. 대본 단계의 [더 예전 대본]에서 안 쓰는 것을 "
            f"{'하나' if extra == 1 else f'{extra}개'} 지운 뒤 다시 눌러 주세요")


def refusal(sf: models.Shortform) -> str:
    """대본을 다시 쓰거나 되돌릴 수 없는 까닭. 비면 할 수 있다."""
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        return "완성했거나 그만둔 편은 대본을 바꿀 수 없어요"
    if marker(sf):
        return "이미 대본을 다시 쓰고 있어요"
    if sf.status not in STAGES:
        return f"지금 상태({states.label(sf.status)})에서는 대본을 다시 쓸 수 없어요. 끝난 뒤 눌러 주세요"
    return "" if sf.scenes else "대본이 없어요"


# ---------- 제목 고치기(#167) ----------

TITLE_STAGES = STAGES  # 대본 확인·그림과 목소리 고르기·영상 확인


def set_title(sf: models.Shortform, title: str) -> bool:
    """제목만 바꾼다(주제는 그대로). 아무것도 다시 만들지 않는다. 치워 둔 같은 주제의 대본도 새 제목으로: 되살리거나 돌아가기를 취소해도
    예전 제목으로 돌아가지 않게. 바뀌었으면 True. 할 수 없는 단계면 StateError, 비었거나 길면 ValueError."""
    if sf.status == models.SF_APPROVED:
        raise states.StateError("완성한 편은 제목을 고칠 수 없어요")
    if marker(sf) or sf.status not in TITLE_STAGES:
        raise states.StateError(f"지금 상태({states.label(sf.status)})에서는 제목을 고칠 수 없어요")
    if (sf.options or {}).get(TOPIC_KEY):
        raise states.StateError("새 주제로 바꾸는 중이라 제목을 고칠 수 없어요")
    title = " ".join(str(title or "").split())
    if not title:
        raise ValueError("제목을 적어 주세요")
    if len(title) > TITLE_MAX:
        raise ValueError(f"제목은 {TITLE_MAX}자까지예요(지금 {len(title)}자)")
    old = sf.title
    if title == old:
        return False
    if sf.scenes and mood.written(sf) == mood.ABSURD and (reason := absurd.title_blocker(title, sf.topic)):  # 승인한 뒤에 넣는 것도 막는다(#183)
        raise ValueError(reason)

    def renamed(one: dict) -> dict:
        topic = one.get("topic") or {}
        same = topic.get("topic") == sf.topic and topic.get("title") == old
        return {**one, "topic": {**topic, "title": title}} if same else one

    for key in (PREVIOUS_KEY, kept.UNDO_KEY):
        if found := (sf.options or {}).get(key):
            _set(sf, key, renamed(found))
    _set(sf, kept.OLDER_KEY, [renamed(one) for one in kept.older(sf)])
    sf.title = title
    story = stories.of(sf.research)
    if story.get("new_title"):  # 예전 제목을 좁히자던 제안은 뜻이 없어진다
        sf.research = {**sf.research, "story": {**story, "new_title": ""}}
    return True


# ---------- 시작·그만두기 ----------

def start(sf: models.Shortform, hook: str = "") -> None:
    """[대본만 다시 쓰기]. hook을 주면(후보 가운데 하나나 직접 적은 말) 그 첫마디로, 비우면 첫마디 후보부터 다시.
    할 수 없는 상태·사실 없음·고정 첫마디(options.opening)와 부딪힘은 StateError, 첫마디가 길면 ValueError."""
    reason = refusal(sf) or full(sf)
    if not reason and not (sf.research or {}).get("claims"):
        reason = "찾아 둔 사실이 없어요. [다시 조사하고 대본 쓰기]를 눌러 주세요"
    hook = stories.clean_hook(hook)
    if not reason and hook and writer.fixed_phrases(sf.options)[0]:
        reason = "고정 첫마디를 정해 둔 편이라 다른 첫마디로 바꿀 수 없어요"
    if reason:
        raise states.StateError(reason)
    if len(hook) > stories.HOOK_MAX:
        raise ValueError(f"첫마디는 {stories.HOOK_MAX}자까지예요(지금 {len(hook)}자)")
    undo.keep(sf)  # 쓰는 중에 주제로 돌아가도 마지막 영상으로 돌아올 수 있게 지금 남긴다(그만두면 stop이 놓는다)
    found = {"hook": hook, "from": sf.status, "error": sf.error or "", "change": "script"}
    states.move(sf, models.SF_SCRIPT_QUEUED)
    mood.put(sf, mood.PLAIN)  # 찾아 둔 사실로 쓰는 길은 언제나 담백하게다(#183)
    _set(sf, REWRITE_KEY, found)
    sf.error = ""


def start_absurd(sf: models.Shortform, change: str = "script") -> None:
    """병맛 대본으로 다시 쓰기(#180): 조사 없이 바로 대본 대기로. 지금 대본이 담백하게든 병맛이든, 완성한 편에서도 된다. change="topic"은
    승인 ①을 막 받아 이미 대본 대기인 편(start_research와 같다). 할 수 없으면 StateError."""
    topic = change == "topic"
    reason = ""
    if not topic and marker(sf):
        reason = "이미 대본을 다시 쓰고 있어요"
    elif not topic and sf.status not in RESEARCH_STAGES:
        reason = f"지금 상태({states.label(sf.status)})에서는 대본을 다시 쓸 수 없어요. 끝난 뒤 눌러 주세요"
    elif not sf.scenes:
        reason = "대본이 없어요"
    reason = reason or full(sf)
    if reason:
        raise states.StateError(reason)
    found = {"hook": "", "from": models.SF_TOPIC_WAIT if topic else sf.status, "error": "" if topic else sf.error or "", "change": change}
    if not topic:
        undo.keep(sf)
        states.move(sf, models.SF_SCRIPT_QUEUED)
    mood.put(sf, mood.ABSURD)
    _set(sf, REWRITE_KEY, found)
    sf.error = ""


def set_wish(sf: models.Shortform, wish: str | None) -> None:
    """"꼭 넣을 이야기"(#159)를 남긴다. None이면 적어 둔 그대로, 빈 글이면 지운다. 다시 쓰기가 실패해도 남아 또 적지 않아도 된다."""
    if wish is not None:
        _set(sf, stories.WISH_KEY, stories.wish_of({stories.WISH_KEY: wish}))


def research_refusal(sf: models.Shortform) -> str:
    """[다시 조사하고 대본 쓰기]를 할 수 없는 까닭. 비면 할 수 있다."""
    if marker(sf):
        return "이미 대본을 다시 쓰고 있어요"
    if sf.status not in RESEARCH_STAGES:
        return f"지금 상태({states.label(sf.status)})에서는 다시 조사할 수 없어요"
    return "" if sf.scenes else "대본이 없어요"


def start_research(sf: models.Shortform, change: str = "research") -> None:
    """[다시 조사하고 대본 쓰기](대본 확인·그림·목소리 고르기·영상 확인·완성에서)와 다른 주제로 시작(change="topic", 승인 ①을 막 받아 조사 대기인 편). 대본이 이미 있을 때만 부른다:
    새 대본이 사실 확인까지 끝날 때까지 지금 대본·그림·목소리를 그대로 둔다. 할 수 없으면 StateError."""
    topic = change == "topic"
    reason = ("" if topic else research_refusal(sf)) or full(sf)
    if reason:
        raise states.StateError(reason)
    found = {"hook": "", "from": models.SF_TOPIC_WAIT if topic else sf.status, "error": "" if topic else sf.error or "", "change": change}
    if not topic:
        undo.keep(sf)  # start와 같은 까닭(영상 확인·완성에서 떠날 때만 남는다)
        states.move(sf, models.SF_RESEARCH_QUEUED)
        mood.put(sf, mood.PLAIN)  # 조사하는 길은 언제나 담백하게다(병맛에서 바꿔 올 때도, #180)
    _set(sf, REWRITE_KEY, found)
    sf.error = ""


def stop(session, sf: models.Shortform, error: str | None = None) -> None:
    """다시 쓰기를 그만둔다(실패했거나 사용자가 그만둠): 시작한 단계로 그대로. error를 안 주면 시작하기 전 알림을 되살린다.
    그동안 받아 둔 뮤즈 목소리가 있으면 꽂고, 붙들어 둔 요청은 다시 내보낸다. 커밋은 부르는 쪽이."""
    from app.shortform import narration

    found = marker(sf)
    if not found:
        raise states.StateError("대본을 다시 쓰고 있지 않아요")
    if found.get("from") == models.SF_TOPIC_WAIT:  # 다른 주제로 조사하다가: 주제는 적은 그대로, 대본은 예전 주제의 것 그대로(TOPIC_KEY)
        states.move(sf, models.SF_TOPIC_WAIT)
    else:
        states.restore(sf, str(found.get("from") or ""))
        mood.put(sf, mood.written(sf))  # 분위기를 바꿔 쓰다 그만뒀으면 남은 대본의 분위기로
    _set(sf, REWRITE_KEY, None)
    sf.error = str(found.get("error") or "") if error is None else error
    stale, fresh = narration.on_resumed(session, sf)
    if sf.status in FINISHED:  # 떠나지 않은 셈이다
        stale = [*stale, *undo.release(sf)]
    jobs.files_after_commit(session, stale=stale, fresh=fresh)


def forget(sf: models.Shortform) -> None:
    """다시 쓰다가 주제로 돌아감: 표시만 지운다."""
    _set(sf, REWRITE_KEY, None)


# ---------- 걸음(jobs.ScriptStep·CheckStep) ----------

def writer_options(sf: models.Shortform) -> dict:
    """대본 모델에 줄 options: 고른 첫마디가 있으면 writer가 아는 이름(stories.HOOK_KEY)으로."""
    options = {k: v for k, v in (sf.options or {}).items() if k not in PRIVATE_KEYS}
    hook = marker(sf).get("hook")
    return {**options, stories.HOOK_KEY: hook} if hook else options


def keep_draft(sf: models.Shortform, scenes: list[dict], story: dict, look: dict | None) -> None:
    found = marker(sf)
    if found.get("hook"):  # 고른 첫마디로 쓰면 새 후보가 없다: 다른 후보로 또 바꿔 볼 수 있게 예전 후보를 이어 준다
        story = stories.keep_hooks(story, stories.of(sf.research))
    _set(sf, REWRITE_KEY, {**found, "draft": {"scenes": scenes, "story": story, "look": look}})


def keep_research(sf: models.Shortform, research: dict) -> None:
    _set(sf, REWRITE_KEY, {**marker(sf), "research": research})


def research_of(sf: models.Shortform) -> dict:
    """대본을 쓸 때 볼 사실: 다시 조사하는 중이면 새로 찾은 것, 아니면 지금 것."""
    return marker(sf).get("research") or sf.research or {}


def draft(sf: models.Shortform) -> tuple[list[dict], dict]:
    """사실 확인할 (장면, research). 다시 쓰는 중이 아니면 지금 것."""
    found = marker(sf)
    if not found:
        return sf.scenes or [], sf.research or {}
    new = found.get("draft") or {}
    return new.get("scenes") or [], {**research_of(sf), "story": new.get("story") or {}}


def finish(session, sf: models.Shortform, scenes: list[dict], research: dict) -> None:
    """사실 확인까지 끝난 새 대본으로 바꾼다. 지금 대본은 이전 대본 자리로, 거기 있던 것은 push_out이(파일은 커밋 뒤)."""
    from app.shortform import narration

    found = marker(sf)
    change = str(found.get("change") or "script")
    undo.keep(sf, str(found.get("from") or ""))
    stale, fresh = narration.gather(session, sf, scenes)
    pushed = previous(sf)
    _set(sf, REWRITE_KEY, None)
    research = {k: v for k, v in research.items() if k != kept.HAND_KEY}  # 새로 쓴 대본은 손댄 것이 아니다
    _swap(sf, scenes, research, {"look": (found.get("draft") or {}).get("look"), "id": uuid.uuid4().hex[:12]}, change)
    if change == "topic":
        look.forget_choice(sf)  # 예전 주제에 고른 그림 느낌은 새 추천을 가리지 않는다
    stale += push_out(sf, pushed)
    states.move(sf, models.SF_SCRIPT_REVIEW)  # 승인 ②·③을 지운다
    sf.error = ""
    jobs.files_after_commit(session, stale=kept.unused(sf, stale), fresh=fresh)


# ---------- 이전 대본 ----------

def revert(session, sf: models.Shortform, key: str = "") -> None:
    """[이전 대본으로 되돌리기]: 지금 대본과 이전 대본(key를 주면 더 예전 대본 하나)을 맞바꾸고 대본 확인으로. 커밋은 부르는 쪽이."""
    from app.shortform import narration

    reason = refusal(sf)
    found = next((one for one in kept.older(sf) if one.get("key") == key), {}) if key else previous(sf)
    if not reason and not found:
        reason = "되돌릴 이전 대본이 없어요"
    if reason:
        raise states.StateError(reason)
    undo.keep(sf)
    stale, fresh = narration.gather(session, sf, found["scenes"])
    if key:  # 이전 대본 자리에 있던 것은 뺀 자리로 옮긴다(수가 늘지 않으니 올린 파일이 없어도 남긴다)
        _set(sf, kept.OLDER_KEY, [one for one in ([_keyed(previous(sf))] if previous(sf) else []) + kept.older(sf) if one.get("key") != key])
    _swap(sf, found["scenes"], found.get("research") or {}, found)
    if sf.status != models.SF_SCRIPT_REVIEW:
        states.move(sf, models.SF_SCRIPT_REVIEW)
    sf.error = ""
    jobs.files_after_commit(session, stale=kept.unused(sf, stale), fresh=fresh)


def remove_older(sf: models.Shortform, key: str) -> list[str]:
    """[더 예전 대본]에서 하나 지우기(사람만). 커밋한 뒤 지울 파일. 없는 key면 StateError."""
    found = next((one for one in kept.older(sf) if one.get("key") == key), None)
    if not key or found is None:
        raise states.StateError("이미 지웠거나 없는 대본이에요")
    _set(sf, kept.OLDER_KEY, [one for one in kept.older(sf) if one is not found])
    return kept.unused(sf, drop_parked(sf, found))


def _keyed(found: dict) -> dict:
    return found if found.get("key") else {**found, "key": uuid.uuid4().hex[:12]}


def push_out(sf: models.Shortform, found: dict) -> list[str]:
    """이전 대본 자리에서 밀려난 대본: 남길 것(precious)이면 남기고, 아니면 버린다(커밋한 뒤 지울 파일)."""
    if not found:
        return []
    return _keep_older(sf, found) if precious(sf, found) else drop_parked(sf, found)


def _keep_older(sf: models.Shortform, found: dict) -> list[str]:
    """[더 예전 대본] 맨 앞에 남긴다. 상한을 넘으면 글만 고친 것 가운데 오래된 것부터 버린다(커밋한 뒤 지울 파일)."""
    _set(sf, kept.OLDER_KEY, [_keyed(found), *kept.older(sf)])
    stale = []
    while len(kept.older(sf)) > kept.OLDER_MAX and (spare := [one for one in kept.older(sf) if _text_only(sf, one)]):
        gone = min(spare, key=lambda one: str(one.get("at") or ""))
        _set(sf, kept.OLDER_KEY, [one for one in kept.older(sf) if one is not gone])
        stale += drop_parked(sf, gone)
    return stale


def park(sf: models.Shortform) -> list[str]:
    """지금 대본을 이전 대본 자리에 적어 둔다([돌아가기 취소]가 새로 쓴 대본을 버리지 않게). 커밋한 뒤 지울 파일."""
    if not sf.scenes:
        return []
    pushed = previous(sf)
    _set(sf, PREVIOUS_KEY, aside(sf))
    return push_out(sf, pushed)


def park_files(sf: models.Shortform) -> list[str]:
    """대본은 같고 새로 올린 파일만 다른 것을 남긴다: 이전 대본 자리에 다른 대본이 있으면 밀어내지 않고 그 뒤에. 커밋한 뒤 지울 파일."""
    if not previous(sf):
        return park(sf)
    return _keep_older(sf, aside(sf))


def take_out(sf: models.Shortform, found: dict, extra) -> list[str]:
    """곧 지금 대본이 될 것(found와 이름표도 글도 같은 것)을 이전 대본 자리들에서 뺀다. extra(one)이 참이면(found에 없는 올린 파일·목소리가
    들었으면) 남긴다. 커밋한 뒤 지울 파일."""
    def same(one: dict) -> bool:
        return (str(one.get("id") or ""), jobs.script_key(one["scenes"])) == (
            str(found.get("id") or ""), jobs.script_key(found["scenes"])) and not extra(one)

    gone = [one for one in (previous(sf), *kept.older(sf)) if one and same(one)]
    if previous(sf) in gone:
        _set(sf, PREVIOUS_KEY, None)
    _set(sf, kept.OLDER_KEY, [one for one in kept.older(sf) if one not in gone])
    return [name for one in gone for name in drop_parked(sf, one)]


def drop_parked(sf: models.Shortform, found: dict) -> list[str]:
    """치워 둔 것 하나(이미 options에서 뺐다)를 아주 버린다. 커밋한 뒤 지울 파일(kept.unused로 거르는 것은 부르는 쪽)."""
    theirs, paths = found.get("assets") or {}, found.get("paths") or {}
    items = [asset for asset in sf.assets if str(asset.id) in theirs]
    moved = [paths[str(a.id)] for a in items if paths.get(str(a.id)) and paths[str(a.id)] != a.path]  # 같은 줄에서 다시 그리기 전의 파일
    return moved + drop_rejected(sf, items) + kept.voice_files(found.get("voice"))


def drop_rejected(sf: models.Shortform, items: list[models.ShortformAsset]) -> list[str]:
    """버린 그림 줄의 파일까지 버린다(지금 쓰는 것과 치워 둔 것이 쥔 것은 빼고). 올린 것·카드는 파일도, AI 그림은 돈 든 결과일 수 있어
    파일을 둔다(assets.reject_live와 같다)."""
    files = []
    for asset in items:
        if asset.status != models.SF_ASSET_REJECTED or kept.holds(sf, asset.id):
            continue
        jobs.set_asset_meta(sf, asset.id, None)
        if asset.path and asset.kind != models.SF_ASSET_GEN_IMAGE:
            files.append(asset.path)
            asset.path = ""
    return files


def _by_no(scenes: list[dict] | None) -> dict[int, dict]:
    return {int(scene.get("n") or i): scene for i, scene in enumerate(scenes or [], start=1)}


def topic_of(sf: models.Shortform) -> dict:
    """지금 대본의 주제·제목·갈래."""
    return dict((sf.options or {}).get(TOPIC_KEY) or {key: getattr(sf, key) or "" for key in TOPIC_FIELDS})


def put_topic(sf: models.Shortform, found: dict) -> None:
    """치워 둔 대본의 주제도 함께 돌아온다(적어 두지 않은 예전 것이면 지금 대본의 주제 그대로)."""
    for key, value in (found.get("topic") or topic_of(sf)).items():
        setattr(sf, key, value)
    _set(sf, TOPIC_KEY, None)


def _inside(asset: models.ShortformAsset) -> bool:
    return asset.kind == models.SF_ASSET_GEN_AFTER


def _slot(asset: models.ShortformAsset) -> tuple[int, bool]:
    """장면마다 그림 자리는 둘: 장면 그림과 거기 딸린 속 그림(gen_after, 이슈 #140)."""
    return asset.scene_no, _inside(asset)


def aside(sf: models.Shortform) -> dict:
    """지금 대본과 거기 딸린 것(붙은 그림의 상태·파일·표시, 그림 느낌 추천, 목소리, 주제)의 사본: 치워 둘 때와 [돌아가기 취소]가 같이 쓴다."""
    from app.shortform import doll  # 순환 피하기

    now = [asset for asset in sf.assets if asset.status != models.SF_ASSET_REJECTED]
    seen, sheet = look.view(sf), doll.sheet_of(sf)
    return {"id": script_id(sf), "topic": topic_of(sf), "scenes": sf.scenes, "research": sf.research or {},
            "assets": {str(a.id): a.status for a in now}, "paths": {str(a.id): a.path for a in now if a.path},
            "meta": {str(a.id): meta for a in now if (meta := jobs.asset_meta(sf, a.id))},
            "look": {key: seen[key] for key in ("suggested", "why")}, "voice": voice_now(sf), "at": _now().isoformat(),
            **({"doll": sheet} if sheet else {})}  # 인형 편의 등장인물표(이슈 #179)


def _swap(sf: models.Shortform, scenes: list[dict], research: dict, back: dict, change: str = "script") -> None:
    """지금 대본을 이전 대본 자리로 치우고 scenes·research로 바꾼다. back은 그 대본이 쓰던 그림·목소리·주제와 그림 느낌 추천(새 대본이면
    추천과 새 이름표만).

    장면마다 그 대본이 쓰던 그림이 먼저다. 없으면 depends.keeps_picture가 허락하는 지금 그림을 이어 쓰고, 나머지는 비운다. 치우는 대본에는
    지금 붙은 것을 모두 적어 둔다(이어 쓰는 것도: 그 뒤 새 대본에서 바꿔도 되돌리면 돌아오게). 여기서 파일은 지우지 않는다. 만든 영상도
    새 영상이 나올 때까지 둔다."""
    from app.shortform import doll  # 순환 피하기

    before, after = _by_no(sf.scenes), _by_no(scenes)
    now = [asset for asset in sf.assets if asset.status != models.SF_ASSET_REJECTED]
    fronts = jobs.live_assets(sf)
    parked = aside(sf)
    wanted = {str(key): status for key, status in (back.get("assets") or {}).items()}
    paths = back.get("paths") or {}
    # 파일이 비었으면 그사이 바꾸거나 빼서 없는 것(만들다 실패한 속 그림은 원래 없다: 돈을 또 쓰지 않게 실패한 채로 둔다)
    own = {_slot(asset): asset for asset in sf.assets if str(asset.id) in wanted and (
        asset.path or paths.get(str(asset.id)) or (_inside(asset) and wanted[str(asset.id)] == models.SF_ASSET_FAILED))}

    def stays(asset: models.ShortformAsset) -> bool:
        front = fronts.get(asset.scene_no) if _inside(asset) else asset  # 속 그림은 앞 그림을 따라간다
        return front is not None and depends.keeps_picture(change, front, before.get(asset.scene_no), after.get(asset.scene_no))

    for asset in now:
        if own.get(_slot(asset), asset) is not asset or (_slot(asset) not in own and not stays(asset)):
            asset.status = models.SF_ASSET_REJECTED
    for asset in own.values():
        asset.status = wanted[str(asset.id)]
        asset.path = paths.get(str(asset.id)) or asset.path
        if meta := (back.get("meta") or {}).get(str(asset.id)):
            jobs.put_asset_meta(sf, asset.id, **meta)
    if "look" in back:
        look.suggest(sf, back["look"])
    voice = back.get("voice")
    if voice and all(_exists(name) for name in kept.voice_files(voice)):
        put_voice(sf, voice)
    elif jobs.script_key(sf.scenes) != jobs.script_key(scenes):  # 읽는 말이 같으면 지금 목소리를 그대로(#136)
        clear_voice(sf)
    sf.scenes, sf.research = scenes, research
    mood.put(sf, mood.written(sf))  # 되돌린 대본의 분위기도 함께 돌아온다(#180)
    if back.get("scenes"):
        put_topic(sf, back)
        doll.put_sheet(sf, back.get("doll") or {})
    else:
        _set(sf, TOPIC_KEY, None)  # 새 대본은 지금 주제의 것
    _set(sf, ID_KEY, str(back.get("id") or ""))
    for asset in jobs.live_afters(sf).values():  # 속 그림은 앞 그림과 장면의 reveal이 그대로일 때만 이어 쓴다. 아니면 함께 치워 둔다
        if not jobs.after_fits(sf, asset):
            asset.status = models.SF_ASSET_REJECTED
    _set(sf, PREVIOUS_KEY, parked)


# ---------- 목소리 치워 두기 ----------

def voice_now(sf: models.Shortform) -> dict | None:
    """지금 목소리 자리의 내용(없으면 None)."""
    if not (sf.voice_path or jobs.pending_voice(sf)):
        return None
    return {"path": sf.voice_path, "seconds": sf.voice_seconds, "words": sf.voice_words, "options": jobs.voice_options(sf)}


def clear_voice(sf: models.Shortform) -> None:
    """목소리 자리를 비운다(파일은 그대로). 방식과 사용자가 뺀 뮤즈 목소리 표시는 남긴다."""
    options = jobs.voice_options(sf)
    sf.voice_path, sf.voice_seconds, sf.voice_words = "", 0.0, None
    _set(sf, "voice", {key: options[key] for key in ("mode", jobs.VOICE_REMOVED_KEY) if options.get(key)} or None)


def put_voice(sf: models.Shortform, found: dict) -> None:
    sf.voice_path, sf.voice_seconds, sf.voice_words = str(found.get("path") or ""), float(found.get("seconds") or 0), found.get("words")
    _set(sf, "voice", dict(found.get("options") or {}))


def _exists(relative: str) -> bool:
    return (Path(get_settings().upload_dir) / relative).is_file()
