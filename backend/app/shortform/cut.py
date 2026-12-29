"""대본 확인에서 [이 장면 빼기](이슈 #167). AI를 부르지 않는다(0원): 장면 하나를 빼고 번호를 당긴 뒤 숫자·이름 대조만 다시 한다.

장면 번호에 묶인 것과 여기서 하는 일:
- 장면 글·claim_ids·강조 색·화면 설명·주석: 장면 dict에 있어 함께 당겨진다.
- 그림 줄(scene_no, 속 그림 포함): 줄을 고치지 않는다. 치워 둔 대본(이전 대본·[돌아가기 취소])이 예전 번호로 쥐고 있으므로, 뒤 장면의 줄은
  새 번호의 사본을 만들고 예전 줄은 버림 표시만 한다(파일은 같이 쓴다).
- 사실의 까닭·다른 모델이 본 장면, 대본 확인할 곳(번호·key·직접 확인), 읽어 보고 고칠 곳(warnings·review.items): 번호를 당기고 뺀 장면 것은 지운다.
- 글자 카드의 지켜 둔 배경(options[card_background_keep]): 번호를 당긴다.
- 목소리(받은 때의 글 VOICE_READ 포함): 뺀 문장까지 읽은 소리라 빼기 전 대본과 함께 치워 둔다(되살리면 돌아온다).
- 조각 맞춤 기록(clip_fit)은 assets.plan_of가 파일 경로로, 움직임은 motion.begin이 그림 경로로 찾으므로 그대로 둔다. 영상 확인 때의 것
  (완성본 검수·스스로 고치기·다시 그린 수)은 새 영상·새 승인에서 새로 센다.
빼기 전 대본은 이전 대본 자리에 cut 표시와 함께 남긴다([뺀 장면 되살리기] = rewrite.revert)."""

import re

from sqlalchemy.orm import Session

from app import models
from app.ai import story as stories
from app.shortform import jobs, kept, limits, mood, review, rewrite, states

# "장면 3, 5"·"장면 2~7"과 "3장면"·"3, 5번 장면". "넓은 장면 3개"는 번호가 아니다
_NUMBERS = r"\d+(?:\s*[,~·]\s*\d+)*"
_REF = re.compile(rf"장면 ?(?P<after>{_NUMBERS})(?!\d|\s*(?:개|곳|초|%))|(?<![\d.])(?P<before>{_NUMBERS})(?P<gap>\s*(?:번째?\s*)?)장면")


def _numbered(scenes: list[dict] | None) -> list[tuple[int, dict]]:
    return [(int(scene.get("n") or index), scene) for index, scene in enumerate(scenes or [], start=1)]


def _shift(n: int, cut: int) -> int:
    return n - 1 if n > cut else n


def _moved(numbers: str, cut: int) -> str:
    """"3, 5" 또는 "2~7"을 당긴 글. 남는 번호가 없으면 빈 글."""
    tokens = re.split(r"(\s*[,~·]\s*)", numbers)
    if len(tokens) == 3 and "~" in tokens[1]:  # 범위: 뺀 것이 끝이면 앞 번호까지, 처음이면 그 자리로 온 다음 장면부터
        low, high = int(tokens[0]), int(tokens[2])
        low, high = _shift(low, cut), high - 1 if high >= cut else high
        return "" if high < low else str(low) if high == low else f"{low}{tokens[1]}{high}"
    out = ""
    for index in range(0, len(tokens), 2):
        if int(tokens[index]) != cut:
            out += (tokens[index - 1] if out else "") + str(_shift(int(tokens[index]), cut))
    return out


def _rewrite_refs(text: str, cut: int) -> tuple[str, bool]:
    """글 속 장면 번호를 당긴 글과, 뺀 장면만 가리키던 곳이 있었는지(그 자리는 "뺀 장면"으로)."""
    gone = False

    def swap(found: re.Match) -> str:
        nonlocal gone
        numbers = _moved(found["after"] or found["before"], cut)
        if not numbers:
            gone = True
            return "뺀 장면"
        if found["after"]:
            return found.group(0)[:found.start("after") - found.start()] + numbers
        return numbers + found["gap"] + "장면"

    return _REF.sub(swap, str(text)), gone


def shifted(text: str, cut: int) -> str:
    """지우지 않는 글(지적·까닭·검수 경고): 번호를 당기고 뺀 장면은 "뺀 장면"으로."""
    return _rewrite_refs(text, cut)[0]


def renumber(text: str, cut: int) -> str | None:
    """읽어 보고 고칠 곳: 뺀 장면을 가리키던 글이면 None(지운다)."""
    out, gone = _rewrite_refs(text, cut)
    return None if gone else out


def drop_note(sf: models.Shortform) -> str:
    """빼면 사라지는 이전 대본이 있을 때 확인 문구에 붙일 한 줄(올린 그림·목소리가 든 것은 더 예전 대본에 남는다)."""
    previous = kept.previous(sf)
    if not previous or rewrite.precious(sf, previous):
        return ""
    return "되살리기는 마지막에 뺀 장면만 되고, 지금 있는 이전 대본은 사라져요."


def refusals(sf: models.Shortform) -> dict[int, str]:
    """대본 확인에서 뺄 수 없는 장면 → 까닭."""
    if sf.status != models.SF_SCRIPT_REVIEW:
        return {}
    scenes = _numbered(sf.scenes)
    parts = [str(scene.get("part") or "") for _, scene in scenes]
    full = rewrite.full(sf)  # 올린 그림·목소리가 든 이전 대본은 밀려나도 남긴다
    out = {}
    for index, (n, _) in enumerate(scenes):
        part = parts[index]
        if index == 0:
            reason = "첫 장면(첫마디)은 뺄 수 없어요"
        elif index == len(scenes) - 1:
            reason = "마지막 장면(맺음)은 뺄 수 없어요"
        elif len(scenes) <= limits.SCENES_MIN:
            reason = f"장면은 {limits.SCENES_MIN}개보다 적게 줄일 수 없어요"
        elif part and parts.count(part) == 1:
            reason = f"'{part}' 자리의 하나뿐인 장면이라 뺄 수 없어요"
        else:
            reason = full
        if reason:
            out[n] = reason
    return out


def cut(session: Session, sf: models.Shortform, n: int) -> None:
    """장면 n을 뺀다. sf는 잠근 행, 커밋은 부르는 쪽. 뺄 수 없으면 StateError, 없는 번호면 ValueError."""
    from app.shortform import narration

    if sf.status != models.SF_SCRIPT_REVIEW:
        raise states.StateError("대본 확인 단계에서만 장면을 뺄 수 있어요")
    if n not in dict(_numbered(sf.scenes)):
        raise ValueError(f"장면 {n}이(가) 없어요")
    if reason := refusals(sf).get(n):
        raise states.StateError(reason)

    # 받아 두기만 한 목소리는 지금 대본에 붙여 함께 치워 둔다(rewrite.finish와 같다)
    stale, fresh = narration.gather(session, sf, [scene for m, scene in _numbered(sf.scenes) if m != n])
    previous = kept.previous(sf)
    kept.put(sf, kept.PREVIOUS_KEY, {**rewrite.aside(sf), "cut": n})
    stale += rewrite.push_out(sf, previous)

    old = _numbered(sf.scenes)
    removed = dict(old)[n]
    scenes = [{**scene, "n": _shift(m, n)} for m, scene in old if m != n]
    _move_assets(session, sf, n)
    _move_card_keep(sf, n)
    _renumber_meta(sf, n)
    rewrite.clear_voice(sf)
    research, before_claims = _renumber_research(sf.research or {}, removed, scenes, n)
    story = stories.of(research)
    sf.research, sf.scenes = research, scenes
    review.recheck(sf)
    _keep_confirmed(sf, before_claims)
    if story and mood.written(sf) == mood.ABSURD:
        review.refresh_story(sf, [scene for _, scene in old])
    elif story:
        facts = {str(c.get("id")): str(c.get("text") or "") for c in sf.research.get("claims") or []}
        refreshed = stories.refresh_warnings({**story, "review": None}, [scene for _, scene in old], scenes, facts)
        sf.research = {**sf.research, "story": {**refreshed, **({"review": story["review"]} if "review" in story else {})}}
    jobs.files_after_commit(session, stale=kept.unused(sf, stale), fresh=fresh)


def _move_assets(session: Session, sf: models.Shortform, n: int) -> None:
    moved: dict[int, tuple[models.ShortformAsset, models.ShortformAsset]] = {}
    for asset in list(sf.assets):
        if asset.status == models.SF_ASSET_REJECTED or asset.scene_no < n:
            continue
        if asset.scene_no > n:
            copy = models.ShortformAsset(
                scene_no=asset.scene_no - 1, kind=asset.kind, status=asset.status, prompt=asset.prompt, path=asset.path,
                seconds=asset.seconds, provider=asset.provider, model=asset.model, error=asset.error,
                ai_generated=asset.ai_generated, created_at=asset.created_at)  # cost_usd는 예전 줄에만(두 번 세지 않게)
            sf.assets.append(copy)
            moved[asset.id] = (asset, copy)
        asset.status = models.SF_ASSET_REJECTED
    session.flush()
    for old_id, (_, copy) in moved.items():
        meta = jobs.asset_meta(sf, old_id)
        for key in (jobs.AFTER_FRONT, jobs.AFTER_INSTEAD):  # 속 그림이 가리키는 앞 그림도 사본으로
            if meta.get(key) in moved:
                meta[key] = moved[meta[key]][1].id
        if meta:
            jobs.set_asset_meta(sf, copy.id, meta)


def _renumber_meta(sf: models.Shortform, n: int) -> None:
    """남은 그림의 검수 경고·까닭 속 장면 번호."""
    for asset in sf.assets:
        if asset.status == models.SF_ASSET_REJECTED:
            continue
        meta = jobs.asset_meta(sf, asset.id)
        found = dict(meta)
        if meta.get("warnings"):
            found["warnings"] = [shifted(text, n) for text in meta["warnings"]]
        if isinstance(check := meta.get("check"), dict):
            found["check"] = {**check, **({"why": shifted(check["why"], n)} if check.get("why") else {}),
                              **({"problems": [shifted(text, n) for text in check["problems"]]} if check.get("problems") else {})}
        if found != meta:
            jobs.set_asset_meta(sf, asset.id, found)


def _move_card_keep(sf: models.Shortform, n: int) -> None:
    found = (sf.options or {}).get(jobs.CARD_KEEP) or {}
    kept.put(sf, jobs.CARD_KEEP, {str(_shift(int(m), n)): value for m, value in found.items() if int(m) != n})


def _renumber_research(research: dict, removed: dict, scenes: list[dict], n: int) -> tuple[dict, dict]:
    """번호를 당긴 research와, 직접 확인 표시를 이어 줄 예전 사실 {id: claim}. 뺀 장면에만 쓰인 사실은 detached(장면에 안 붙은 사실)."""
    research = dict(research)
    linked = {str(cid) for scene in scenes for cid in scene.get("claim_ids") or []}
    used_there = {str(cid) for cid in removed.get("claim_ids") or []}
    claims, before = [], {}
    for claim in research.get("claims") or []:
        claim = dict(claim)
        cid = str(claim.get("id"))
        model = dict(claim.get("model") or {})
        seen = [item for item in model.get("scenes") or [] if isinstance(item, dict)]
        if any(int(item.get("n") or 0) == n for item in seen):
            used_there.add(cid)
        others = [{**item, "n": _shift(int(item.get("n") or 0), n)} for item in seen if int(item.get("n") or 0) != n]
        if "scenes" in model:
            model["scenes"] = others
        if model.get("note"):  # 까닭 글에 다시 들어간다: 같이 당겨야 [직접 확인함]이 남는다
            model["note"] = shifted(model["note"], n)
        if model:
            claim["model"] = model
        claim["reasons"] = [shifted(reason, n) for reason in claim.get("reasons") or []]
        if cid in used_there and cid not in linked and not others:
            claim["detached"] = True
        claims.append(claim)
        before[cid] = claim
    issues = []
    for issue in research.get("script_issues") or []:
        where = int(issue.get("scene") or 0)
        if where == n:
            continue
        issue = {**issue, "scene": _shift(where, n), "text": shifted(issue.get("text") or "", n),
                 "message": shifted(issue.get("message") or "", n)}
        issue["key"] = f"{issue['scene']}|{issue.get('kind')}|{issue.get('text')}"
        issues.append(issue)
    research["claims"], research["script_issues"] = claims, issues
    if stories.of(research):
        research["story"] = _renumber_story(stories.of(research), n)
    return research, before


def _renumber_story(story: dict, n: int) -> dict:
    """검토 지적: 뺀 장면을 가리키면 지운다. 다만 "넘기고 싶은 장면"이 여러 장면이면 남은 장면 것은 둔다."""
    texts: dict[str, str | None] = {}  # 예전 지적 글 → 새 글(None이면 지움)
    checked = dict(story.get("review") or {})
    items = []
    for item in checked.get("items") or []:
        where = [int(m) for m in item.get("scenes") or []]
        text = str(item.get("text") or "")
        new = None if n in where and (item.get("kind") != "skip" or len(where) == 1) else renumber(text, n)
        texts[text] = new
        if new is not None:
            items.append({**item, "scenes": [_shift(m, n) for m in where if m != n], "text": new})
    warnings = [new for warning in story.get("warnings") or []
                if (new := texts[warning] if warning in texts else renumber(warning, n)) is not None]
    verdict = [{**item, "scenes": [_shift(m, n) for m in item.get("scenes") or [] if m != n], "text": shifted(item.get("text") or "", n)}
               for item in story.get("verdict") or []]  # 병맛의 이어짐·커짐·끝(#180)
    return {**story, "warnings": warnings, **({"verdict": verdict} if "verdict" in story else {}), **({"review": {**checked, "items": items}} if "review" in story else {})}


def _keep_confirmed(sf: models.Shortform, before: dict) -> None:
    """뺀 장면 때문에 까닭이 줄었을 뿐인 노랑 사실은 [직접 확인함]을 남긴다."""
    claims = []
    for claim in sf.research.get("claims") or []:
        old = before.get(str(claim.get("id"))) or {}
        if old.get("confirmed") and claim.get("color") == review.YELLOW and set(claim.get("reasons") or []) <= set(old.get("reasons") or []):
            claim = {**claim, "confirmed": True}
        claims.append(claim)
    sf.research = {**sf.research, "claims": claims}
