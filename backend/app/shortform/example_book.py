"""[본보기로 기록](이슈 #147): 완성(승인)한 편 하나를 본보기 꾸러미의 모양으로 옮겨 적는다. 읽고 고르고 끼우는 일은 app/ai/examples."""

import re
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import models
from app.ai import examples
from app.clips import scenes as limits
from app.shortform import mood, motion, sound

_SPOT = re.compile(r"\s*\((?:[^()]*\b[xy]\s*[=:]?\s*\d[^()]*)\)")  # "(x0.27~0.8, y0.34)" 같은 자리는 그 그림에서만 맞는다


def refusal(sf: models.Shortform) -> str:
    if sf.status != models.SF_APPROVED:
        return "영상까지 승인한 숏폼만 본보기로 기록할 수 있어요"
    if mood.written(sf) == mood.ABSURD:  # 본보기는 사실로 쓰는 담백하게 대본의 지시문에 들어간다
        return "지어낸 이야기(병맛)는 본보기로 기록하지 않아요"
    if (sf.research or {}).get("pasted"):  # 확인한 사실이 딸려 있지 않다(#211)
        return "직접 써서 붙여 넣은 대본은 본보기로 기록하지 않아요"
    return "" if sf.scenes else "장면이 없어 기록할 수 없어요"


def of(session: Session, sf: models.Shortform) -> dict:
    """대본 흐름·주인공 물건·장면 그림 지시문·움직임(통과한 것과 고친 것)·소리 자리."""
    scenes, hero = [], ""
    for index, scene in enumerate(sf.scenes or [], start=1):
        visual = scene.get("visual") or {}
        named = visual.get("hero")
        hero = hero or (named.strip() if isinstance(named, str) else "")
        scenes.append({"n": int(scene.get("n") or index), "seconds": float(scene.get("seconds") or 0),
                       "text": limits.plain_text(str(scene.get("text") or "")),
                       "picture": str(visual.get("prompt") or visual.get("text") or ""),
                       **({"after": str(visual["reveal"])} if visual.get("reveal") else {})})
    parts = [str(scene.get("part") or "") for scene in sf.scenes or []]
    motions, lessons = [], []
    run = motion.latest_run(session, sf.id)
    for row in motion.rows_of(session, run.id) if run else []:
        if row.status != models.MOTION_DONE or not isinstance(row.recipe, dict):
            continue
        recipe = {k: v for k, v in row.recipe.items() if k != "note"}
        note = str(row.recipe.get("note") or row.picture or row.text)
        motions.append({"n": row.scene_no, "note": note, "recipe": recipe})
        for wrong in (row.history or [])[-2:]:
            problems = wrong.get("problems")
            text = " ".join(map(str, problems)) if isinstance(problems, list) else str(problems or "")
            text = " ".join(_SPOT.sub("", text).split())
            if text:
                lessons.append({"wrong": text[:300], "fix": note[:200]})
    plan = ((sf.options or {}).get(sound.OPTION_KEY) or {}).get("plan") or {}
    return {
        "title": sf.title or sf.topic, "topic": sf.topic, "kind": sf.angle or "", "words": [], "own": examples.own_words(sf.topic, sf.title),
        "look": str((sf.options or {}).get("picture_look") or ""), "hero": hero, "flow": parts if all(parts) else [], "craft": [],
        "scenes": scenes, "motions": motions, "lessons": lessons[:12],
        "sounds": {"bed": plan.get("bed", "calm"), "sounds": list(plan.get("sounds") or [])},
        "shortform_id": sf.id, "owner_id": sf.owner_id, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def listing(user_id: int) -> list[dict]:
    """화면의 본보기 목록: 내가 기록한 것과 처음부터 든 것(다른 사람 것은 제목도 보이지 않는다, #145). 지울 수 있는 것은 내가 기록한 것뿐."""
    return [{"key": one.key, "title": one.title, "scenes": len(one.data.get("scenes") or []), "built_in": one.built_in,
             "recorded_at": one.data.get("recorded_at") or "", "can_remove": not one.built_in}
            for one in [*examples.recorded(user_id), *examples.built_in()]]
