"""[대본만 다시 쓰기]·[이전 대본으로 되돌리기](이슈 #142): 찾아 둔 사실(research)은 그대로 두고 대본 쓰기 → 사실 확인만 다시 한다.

- 시작(start): 사람 차례(대본 확인·그림·목소리 고르기·영상 확인)에서만. 아무것도 지우지 않고 options["rewrite"]에 고른 첫마디와 돌아갈
  단계만 적고 script_queued로 간다. 승인 시각도 그대로 둔다(실패하면 그 단계로 그대로 돌아가려고).
- 쓰는 동안: 새 대본은 options["rewrite"]["draft"]에만 있고 sf.scenes·research는 예전 것이다. 그래서 대본 쓰기나 사실 확인이 실패하거나
  사용자가 [다시 쓰기 그만두기]를 누르면(stop) 예전 대본·그림·목소리·영상·승인이 시작하기 전 그대로 있다.
- 끝(finish): 사실 확인까지 끝나야 한 번에 바꾼다(_swap). 문장을 고쳤을 때처럼 승인 ②·③이 풀리고 만든 영상은 비운다.
  글이 그대로인 장면(번호와 읽는 말이 같음)의 그림은 이어 쓰고, 나머지 그림과 목소리는 예전 대본과 함께 치워 둔다. 읽는 말이 한 편 모두
  같으면 목소리도 그대로다(#136).
- 예전 대본은 하나(options["previous_script"]): 장면·research(확인 표시·이야기까지)·치워 둔 그림과 목소리. 되돌리기(revert)는 지금 대본과
  맞바꾸는 것이라 다시 누르면 새 대본으로 온다. 또 다시 쓰면 그 전 것은 파일까지 지운다(AI 그림 파일은 둔다, assets.reject_live와 같다).
- 뮤즈 목소리 요청: 쓰는 동안은 대본 확인 단계로 돌아간 것과 같다(narration.stale_reason·feed_entry). 아직 안 가져간 요청은 내보내지 않고
  붙들고, 가져간 요청의 결과는 받아 검사까지 하되 꽂지 않는다. 새 대본으로 바뀌면 읽은 말이 달라 낡은 요청이 되어 붙지 않고, 실패·그만두기면
  이어 쓴다.
"""

from pathlib import Path

from app import models
from app.ai import shortform as writer
from app.ai import story as stories
from app.clips.scenes import plain_text
from app.config import get_settings
from app.shortform import jobs, look, states
from app.timeutil import now as _now

REWRITE_KEY = "rewrite"  # options: {"hook", "from"(돌아갈 상태), "error", "draft": {"scenes", "story", "look"}}
PREVIOUS_KEY = "previous_script"  # options: {"scenes", "research", "assets": {그 대본이 쓰던 그림 id: 상태}, "meta", "look", "voice", "at"}
PRIVATE_KEYS = (REWRITE_KEY, PREVIOUS_KEY)  # API의 options에는 싣지 않는다(크다). 화면은 rewriting·previous_script를 본다
STAGES = (models.SF_SCRIPT_REVIEW, models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW)
RUNNING = (models.SF_SCRIPT_QUEUED, models.SF_SCRIPTING, models.SF_CHECK_QUEUED, models.SF_CHECKING)


def _set(sf: models.Shortform, key: str, value) -> None:
    options = {k: v for k, v in (sf.options or {}).items() if k != key}
    if value is not None:
        options[key] = value
    sf.options = options


def marker(sf: models.Shortform) -> dict:
    """다시 쓰는 중이면 그 표시, 아니면 빈 값(처음 쓰는 대본·다른 단계)."""
    found = (sf.options or {}).get(REWRITE_KEY)
    return found if isinstance(found, dict) and sf.status in RUNNING else {}


def previous(sf: models.Shortform) -> dict:
    found = (sf.options or {}).get(PREVIOUS_KEY)
    return found if isinstance(found, dict) and found.get("scenes") else {}


def previous_view(sf: models.Shortform) -> dict | None:
    """화면에 보일 이전 대본: 첫 장면 글, 장면 수, 바뀐 때."""
    found = previous(sf)
    if not found:
        return None
    return {"first": plain_text(found["scenes"][0].get("text")), "scenes": len(found["scenes"]), "at": str(found.get("at") or "")}


def refusal(sf: models.Shortform) -> str:
    """대본을 다시 쓰거나 되돌릴 수 없는 까닭. 비면 할 수 있다."""
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        return "완성했거나 그만둔 편은 대본을 바꿀 수 없어요"
    if marker(sf):
        return "이미 대본을 다시 쓰고 있어요"
    if sf.status not in STAGES:
        return f"지금 상태({states.label(sf.status)})에서는 대본을 다시 쓸 수 없어요. 끝난 뒤 눌러 주세요"
    return "" if sf.scenes else "대본이 없어요"


# ---------- 시작·그만두기 ----------

def start(sf: models.Shortform, hook: str = "") -> None:
    """[대본만 다시 쓰기]. hook을 주면(후보 가운데 하나나 직접 적은 말) 그 첫마디로, 비우면 첫마디 후보부터 다시.
    할 수 없는 상태·사실 없음·고정 첫마디(options.opening)와 부딪힘은 StateError, 첫마디가 길면 ValueError."""
    reason = refusal(sf)
    if not reason and not (sf.research or {}).get("claims"):
        reason = "찾아 둔 사실이 없어요. [다시 조사]를 눌러 주세요"
    hook = stories.clean_hook(hook)
    if not reason and hook and writer.fixed_phrases(sf.options)[0]:
        reason = "고정 첫마디를 정해 둔 편이라 다른 첫마디로 바꿀 수 없어요"
    if reason:
        raise states.StateError(reason)
    if len(hook) > stories.HOOK_MAX:
        raise ValueError(f"첫마디는 {stories.HOOK_MAX}자까지예요(지금 {len(hook)}자)")
    found = {"hook": hook, "from": sf.status, "error": sf.error or ""}
    states.move(sf, models.SF_SCRIPT_QUEUED)
    _set(sf, REWRITE_KEY, found)
    sf.error = ""


def stop(session, sf: models.Shortform, error: str | None = None) -> None:
    """다시 쓰기를 그만둔다(실패했거나 사용자가 그만둠): 시작한 단계로 그대로. error를 안 주면 시작하기 전 알림을 되살린다.
    그동안 받아 둔 뮤즈 목소리가 있으면 꽂고, 붙들어 둔 요청은 다시 내보낸다. 커밋은 부르는 쪽이."""
    from app.shortform import narration

    found = marker(sf)
    if not found:
        raise states.StateError("대본을 다시 쓰고 있지 않아요")
    states.restore(sf, str(found.get("from") or ""))
    _set(sf, REWRITE_KEY, None)
    sf.error = str(found.get("error") or "") if error is None else error
    stale, fresh = narration.on_resumed(session, sf)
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


def draft(sf: models.Shortform) -> tuple[list[dict], dict]:
    """사실 확인할 (장면, research). 다시 쓰는 중이 아니면 지금 것."""
    found = marker(sf)
    if not found:
        return sf.scenes or [], sf.research or {}
    new = found.get("draft") or {}
    return new.get("scenes") or [], {**(sf.research or {}), "story": new.get("story") or {}}


def finish(session, sf: models.Shortform, scenes: list[dict], research: dict) -> None:
    """사실 확인까지 끝난 새 대본으로 바꾼다. 예전 대본은 하나만 남기므로 그 전에 남겨 둔 것은 지운다(파일은 커밋 뒤)."""
    from app.shortform import narration

    back = {"look": (marker(sf).get("draft") or {}).get("look")}
    stale, fresh = narration.gather(session, sf, scenes)
    stale += drop_previous(sf)
    _set(sf, REWRITE_KEY, None)
    stale += _swap(sf, scenes, research, back)
    states.move(sf, models.SF_SCRIPT_REVIEW)  # 승인 ②·③을 지운다
    sf.error = ""
    jobs.files_after_commit(session, stale=unused(sf, stale), fresh=fresh)


# ---------- 이전 대본 ----------

def revert(session, sf: models.Shortform) -> None:
    """[이전 대본으로 되돌리기]: 지금 대본과 이전 대본을 맞바꾸고 대본 확인으로. 커밋은 부르는 쪽이(파일은 그 뒤에 지운다)."""
    from app.shortform import narration

    reason = refusal(sf)
    found = previous(sf)
    if not reason and not found:
        reason = "되돌릴 이전 대본이 없어요"
    if reason:
        raise states.StateError(reason)
    stale, fresh = narration.gather(session, sf, found["scenes"])
    stale += _swap(sf, found["scenes"], found.get("research") or {}, found)
    if sf.status != models.SF_SCRIPT_REVIEW:
        states.move(sf, models.SF_SCRIPT_REVIEW)
    sf.error = ""
    jobs.files_after_commit(session, stale=unused(sf, stale), fresh=fresh)


def drop_previous(sf: models.Shortform) -> list[str]:
    """남겨 둔 이전 대본을 버린다(또 다시 쓸 때, 주제를 바꿀 때). 커밋한 뒤 지울 파일(치워 둔 그림·목소리)을 돌려준다."""
    found = previous(sf)
    _set(sf, PREVIOUS_KEY, None)
    theirs = {str(key) for key in found.get("assets") or {}}
    return unused(sf, _drop_assets(sf, [a for a in sf.assets if str(a.id) in theirs]) + _voice_files(found.get("voice")))


def _drop_assets(sf: models.Shortform, items: list[models.ShortformAsset]) -> list[str]:
    """그림을 아주 버린다(지금 대본이 이어 쓰는 것은 빼고). 올린 것·카드는 파일도, AI 그림은 돈 든 결과일 수 있어 파일을 둔다(assets.reject_live와 같다)."""
    from app.shortform import assets

    files = []
    for asset in items:
        if asset.status != models.SF_ASSET_REJECTED:
            continue
        assets._set_meta(sf, asset.id, None)
        if asset.path and asset.kind != models.SF_ASSET_GEN_IMAGE:
            files.append(asset.path)
            asset.path = ""
    return files


def _spoken(scenes: list[dict] | None) -> dict[int, str]:
    """장면 번호 → 읽는 말(강조·끊는 표시·띄어쓰기 수는 세지 않는다, jobs.script_key와 같은 기준)."""
    return {int(scene.get("n") or i): " ".join(plain_text(scene.get("text")).split()) for i, scene in enumerate(scenes or [], start=1)}


def _inside(asset: models.ShortformAsset) -> bool:
    return asset.kind == models.SF_ASSET_GEN_AFTER


def _slot(asset: models.ShortformAsset) -> tuple[int, bool]:
    """장면마다 그림 자리는 둘: 장면 그림과 거기 딸린 속 그림(gen_after, 이슈 #140)."""
    return asset.scene_no, _inside(asset)


def _swap(sf: models.Shortform, scenes: list[dict], research: dict, back: dict) -> list[str]:
    """지금 대본을 이전 대본 자리로 치우고 scenes·research로 바꾼다. back은 그 대본이 쓰던 그림·목소리와 그림 느낌 추천(새 대본이면 추천만).

    장면마다 그 대본이 쓰던 그림이 먼저다. 없으면 글이 같은 장면은 지금 그림을 이어 쓰고, 글이 달라진 장면은 비운다. 치우는 대본에는 지금
    붙은 것을 모두 적어 둔다(이어 쓰는 것도: 그 뒤 새 대본의 글을 고쳐도 되돌리면 돌아오게). 여기서 그림·목소리 파일은 지우지 않는다."""
    before, after = _spoken(sf.scenes), _spoken(scenes)
    now = [asset for asset in sf.assets if asset.status != models.SF_ASSET_REJECTED]
    seen = look.view(sf)
    aside = {"scenes": sf.scenes, "research": sf.research or {}, "assets": {str(a.id): a.status for a in now},
             "meta": {str(a.id): meta for a in now if (meta := jobs.asset_meta(sf, a.id))},
             "look": {key: seen[key] for key in ("suggested", "why")}, "voice": _voice_now(sf), "at": _now().isoformat()}
    wanted = {str(key): status for key, status in (back.get("assets") or {}).items()}
    # path가 비었으면 그사이 바꾸거나 빼서 파일이 없는 것(만들다 실패한 속 그림은 원래 없다: 돈을 또 쓰지 않게 실패한 채로 둔다)
    own = {_slot(asset): asset for asset in sf.assets if str(asset.id) in wanted and (
        asset.path or (_inside(asset) and wanted[str(asset.id)] == models.SF_ASSET_FAILED))}
    for asset in now:
        if own.get(_slot(asset), asset) is not asset or (_slot(asset) not in own and before.get(asset.scene_no) != after.get(asset.scene_no)):
            asset.status = models.SF_ASSET_REJECTED
    for asset in own.values():
        asset.status = wanted[str(asset.id)]
        if meta := (back.get("meta") or {}).get(str(asset.id)):  # 새 대본에서 그림을 바꿨으면 지워져 있다(assets.reject_live)
            jobs.put_asset_meta(sf, asset.id, **meta)
    if "look" in back:
        look.suggest(sf, back["look"])
    voice = back.get("voice")
    if voice and all(_exists(name) for name in _voice_files(voice)):
        _put_voice(sf, voice)
    elif jobs.script_key(sf.scenes) != jobs.script_key(scenes):  # 읽는 말이 같으면 지금 목소리를 그대로(#136)
        _clear_voice(sf)
    stale = [sf.video_path] if sf.video_path else []  # 만든 영상은 치운 대본 것(문장을 고쳤을 때와 같다)
    sf.video_path, sf.video_seconds = "", 0.0
    sf.scenes, sf.research = scenes, research
    for asset in jobs.live_afters(sf).values():  # 속 그림은 앞 그림과 장면의 reveal이 그대로일 때만 이어 쓴다. 아니면 함께 치워 둔다
        if not jobs.after_fits(sf, asset):
            asset.status = models.SF_ASSET_REJECTED
    _set(sf, PREVIOUS_KEY, aside)
    return stale


# ---------- 목소리 치워 두기 ----------

def _voice_now(sf: models.Shortform) -> dict | None:
    """지금 목소리 자리의 내용(없으면 None)."""
    if not (sf.voice_path or jobs.pending_voice(sf)):
        return None
    return {"path": sf.voice_path, "seconds": sf.voice_seconds, "words": sf.voice_words, "options": jobs.voice_options(sf)}


def _clear_voice(sf: models.Shortform) -> None:
    """목소리 자리를 비운다(파일은 그대로). 방식과 사용자가 뺀 뮤즈 목소리 표시는 남긴다."""
    options = jobs.voice_options(sf)
    sf.voice_path, sf.voice_seconds, sf.voice_words = "", 0.0, None
    _set(sf, "voice", {key: options[key] for key in ("mode", jobs.VOICE_REMOVED_KEY) if options.get(key)} or None)


def _put_voice(sf: models.Shortform, found: dict) -> None:
    sf.voice_path, sf.voice_seconds, sf.voice_words = str(found.get("path") or ""), float(found.get("seconds") or 0), found.get("words")
    _set(sf, "voice", dict(found.get("options") or {}))


def _voice_files(found: dict | None) -> list[str]:
    if not found:
        return []
    options = found.get("options") or {}
    source = str(options.get("source") or "")
    raw = str((options.get("raw") or {}).get("path") or "")  # 빠르기를 맞추기 전 받은 그대로의 소리(pace.RAW, 이슈 #147)
    return [name for name in (str(found.get("path") or ""), source, raw) if name]


def _exists(relative: str) -> bool:
    return (Path(get_settings().upload_dir) / relative).is_file()


def unused(sf: models.Shortform, files: list[str]) -> list[str]:
    """지울 파일 가운데 지금 대본이나 이전 대본의 목소리가 쓰는 것은 뺀다(두 대본이 한 목소리를 같이 쓸 수 있다)."""
    used = {*_voice_files(_voice_now(sf)), *_voice_files(previous(sf).get("voice"))}
    return [name for name in files if name not in used]
