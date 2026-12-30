"""승인 ② 전에 보는 것(설계 5·6절): 사실 색(초록·노랑·빨강)과 그림 준비, 예상 값. 대본 문장 고치기·[직접 확인함].

사실 색은 검증 걸음(jobs.CheckStep → factcheck.apply)이 research.claims[].color에, 대본 문제(사실 목록에 없는 숫자·이름,
근거 없는 센 표현, 다른 모델이 짚은 장면)는 research.script_issues[]에 채운다. 여기서는 그 값으로 잠금을 정한다:
빨강이 하나라도 있으면 잠금, 노랑은 사람이 하나씩 [직접 확인함](confirmed)을 눌러야, 색이 없는(검증 안 된) 사실도 잠금.

API 연결은 화면 이슈(#6)가 한다(12-21 [메인]): edit_scene_text(대본 문장 고치기 → 코드 대조만 다시, 승인 ②·③ 풀기),
confirm(노랑 [직접 확인함]), remove_claim(빨강 사실 빼기). 모두 states.StateError(409)·ValueError(422)를 낸다. 커밋은 부르는 쪽이 한다.
"""

from urllib.parse import urlsplit

from app import models
from app.ai import absurd
from app.ai import shortform as writer
from app.ai import story as stories
from app.clips.scenes import text_len, tidy_breaks
from app.shortform import budget, depends, factcheck, jobs, mood, paste, providers, refit, states

GREEN, YELLOW, RED = "green", "yellow", "red"


def claims(sf: models.Shortform) -> list[dict]:
    return [c for c in ((sf.research or {}).get("claims") or []) if isinstance(c, dict)]


def script_issues(sf: models.Shortform) -> list[dict]:
    return [i for i in ((sf.research or {}).get("script_issues") or []) if isinstance(i, dict)]


def script_blockers(sf: models.Shortform) -> list[str]:
    """승인 ②를 막는 까닭(사람이 읽는 말). 비면 승인할 수 있다."""
    reasons = []
    if not sf.scenes:
        reasons.append("대본이 없어요")
    if unfilled := paste.blocker(sf):
        reasons.append(unfilled)
    every = claims(sf)
    items = [c for c in every if c.get("used") is not False]  # 대본이 쓰지 않는 사실은 막지 않는다
    # 다른 모델이 '불일치'로 본 빨강은 쓰든 안 쓰든 막는다(12-21 [메인] 검토 3)
    red = sum(1 for c in every if c.get("color") == RED
              and (c.get("used") is not False or (c.get("model") or {}).get("verdict") == factcheck.MISMATCH))
    yellow = sum(1 for c in items if c.get("color") == YELLOW and not c.get("confirmed"))
    unchecked = sum(1 for c in items if c.get("color") not in (GREEN, YELLOW, RED))
    if red:
        reasons.append(f"빨강 사실이 {red}개 있어요. [이 사실 빼기]를 누르거나 다시 조사해 주세요")
    if yellow:
        reasons.append(f"노랑 사실 {yellow}개를 직접 확인해 주세요")
    if unchecked:
        reasons.append(f"검증하지 않은 사실이 {unchecked}개 있어요")
    issues = script_issues(sf)
    issue_red = sum(1 for i in issues if i.get("color") == RED)
    issue_yellow = sum(1 for i in issues if i.get("color") == YELLOW and not i.get("confirmed"))
    if issue_red:
        reasons.append(f"대본에 근거 없는 곳(사실 목록에 없는 숫자·이름, 뺀 사실에 기댄 문장)이 {issue_red}곳 있어요. 문장을 고쳐 주세요")
    if issue_yellow:
        reasons.append(f"대본에서 확인할 곳 {issue_yellow}개를 직접 확인해 주세요")
    if mood.written(sf) == mood.ABSURD:  # 사실 대신: 실제 이름과 본보기를 그대로 쓴 곳(#180)
        reasons += absurd.blockers(sf.scenes or [], sf.topic, sf.title, mood.previous_episode(sf), _wished(sf))
    if jobs.wanted_gen_images(sf):
        off = providers.image_off_reason()
        if off:
            reasons.append(off)
    return reasons


def estimate_usd(sf: models.Shortform) -> float:
    """승인 ② 뒤에 들 값(달러): 만들 AI 그림 + AI 음성(고른 경우). 올린 그림·글자 카드·목소리 파일은 0원."""
    drawing = jobs.wanted_gen_images(sf)
    usd = (len(drawing) + len(jobs.wanted_afters(sf, drawing))) * providers.image_estimate_usd()  # 속이 드러난 뒤 그림도 센다(이슈 #140)
    if jobs.voice_mode(sf) == jobs.VOICE_AI:
        usd += providers.tts_estimate_usd(jobs.narration(sf))
    return round(usd, 6)


def estimate_krw(sf: models.Shortform) -> int:
    return budget.usd_to_krw(estimate_usd(sf))


# ---------- 대본 문장 고치기·직접 확인(API는 화면 이슈 #6) ----------

def _wished(sf: models.Shortform) -> str:
    """병맛 대본에 사용자가 넣어 달라고 한 이야기: 이 대본을 쓸 때 것과 지금 적어 둔 것(#183). 직접 써서 붙여 넣은 대본이면 그 글 전부
    (#211): 사람이 쓴 말은 본보기를 베낀 것으로 보지 않는다. 실제 이름은 이것과 상관없이 막는다."""
    own = [str(scene.get("text") or "") for scene in sf.scenes or []] if paste.of(sf) else []
    return "\n".join(dict.fromkeys(filter(None, (str(stories.of(sf.research).get("wish") or ""), stories.wish_of(sf.options), *own))))


def recheck(sf: models.Shortform) -> None:
    """사람이 문장을 고친 뒤: AI 호출 없이 코드 대조·색만 다시(다른 모델 판정·출처 열기 결과는 지난 검증 것 그대로).
    지어낸 이야기(병맛, #180)에는 대조할 사실이 없다. 바뀐 글과 제목으로 고칠 곳만 다시 셈한다."""
    if mood.written(sf) == mood.ABSURD:
        if story := stories.of(sf.research):
            sf.research = {**sf.research, "story": absurd.recount(story, sf.scenes or [], sf.topic, sf.title, mood.previous_episode(sf), _wished(sf))}
        return
    sf.research, sf.scenes = factcheck.apply(sf.research or {}, sf.scenes or [], None, sf.topic, sf.title,
                                             fixed=writer.fixed_phrases(sf.options))


def edit_scene_text(sf: models.Shortform, n: int, text: str) -> None:
    """장면 n의 글을 고친다. 승인 ② 뒤에 고치면 대본 확인으로 돌아가 승인 ②·③이 풀린다(12-21 [메인], states.move가 지운다).

    대본 확인(script_review)과 그 뒤 사람·대기 단계에서만 고칠 수 있다. 하는 중(그림·목소리·영상)이면 StateError.
    글이 비었거나 길면 ValueError. 고친 뒤 코드 대조를 다시 해서 숫자를 새로 넣으면 빨강이 된다."""
    if sf.status in states.WORKING:
        raise states.StateError(f"지금은 {states.label(sf.status)}이라 대본을 고칠 수 없어요. 끝난 뒤 고쳐 주세요")
    if sf.status != models.SF_SCRIPT_REVIEW and sf.status not in states.AFTER_SCRIPT:
        raise states.StateError(f"지금 상태({states.label(sf.status)})에서는 대본을 고칠 수 없어요")
    text = tidy_breaks(" ".join(str(text or "").replace("\r", "").split()))
    if not text:
        raise ValueError("장면 글이 비었어요")
    if text_len(text) > writer.SCENE_TEXT_MAX:
        raise ValueError(f"장면 글은 {writer.SCENE_TEXT_MAX}자까지예요(지금 {text_len(text)}자). 나눠 쓰거나 줄여 주세요")
    scenes = [dict(scene) for scene in sf.scenes or []]
    index = next((i for i, scene in enumerate(scenes, start=1) if int(scene.get("n") or i) == n), None)
    if index is None:
        raise ValueError(f"장면 {n}이(가) 없어요")
    scene = scenes[index - 1]
    if scene.get("text") == text:
        return
    # 고친 글에 아직 남은 고유명사는 그대로 둔다(빼 버리면 한글 이름 대조가 사라져 빨강이 없어진다)
    names = [name for name in scene.get("names") or [] if factcheck.norm(str(name)) and factcheck.norm(str(name)) in factcheck.norm(text)]
    scenes[index - 1] = refit.remember(scene, {**scene, "text": text, "seconds": writer.scene_seconds(text), "names": names})
    if sf.status != models.SF_SCRIPT_REVIEW:
        depends.leave(sf, "text")  # 되돌리기: 승인 ②·③을 지운다. 만든 영상은 새 영상이 나올 때까지 둔다(#145)
    sf.script_approved_at = None
    sf.final_approved_at = None
    before, sf.scenes = sf.scenes or [], scenes
    recheck(sf)
    refresh_story(sf, before)


def refresh_story(sf: models.Shortform, before: list[dict]) -> None:
    """장면 글이 before에서 바뀐 뒤: 읽어 보고 고칠 곳을 다시 셈한다(AI 없음)."""
    story, scenes = stories.of(sf.research), sf.scenes or []
    if not story:
        return
    if mood.written(sf) == mood.ABSURD:
        story = absurd.refresh(story, before, scenes, sf.topic, sf.title, mood.previous_episode(sf), _wished(sf))
    else:
        facts = {str(c.get("id")): str(c.get("text") or "") for c in sf.research.get("claims") or []}
        story = stories.refresh_warnings(story, before, scenes, facts)
    sf.research = {**sf.research, "story": story}


def choose_title(sf: models.Shortform, accept: bool) -> None:
    """나열형 제목을 좁힌 제안(story.new_title, #159)을 받아들이거나 지금 제목으로 둔다. 어느 쪽이든 제안은 사라진다. 대본 확인 단계에서만."""
    story = stories.of(sf.research)
    if sf.status != models.SF_SCRIPT_REVIEW:
        raise states.StateError("대본 확인 단계에서만 제목을 바꿀 수 있어요")
    if not story.get("new_title"):
        raise states.StateError("고를 새 제목이 없어요")
    if accept:
        sf.title = str(story["new_title"])[:100]
    warnings = story.get("warnings") or []
    if not accept:  # 버린 제안의 글말 경고는 함께 지운다
        warnings = [w for w in warnings if not w.startswith("좁힌 제목에 ")]
    sf.research = {**sf.research, "story": {**story, "new_title": "", "warnings": warnings}}
    if accept:
        recheck(sf)  # 예전 제목에만 있던 숫자는 이제 사실 목록으로 대조한다(#152)


def remove_claim(sf: models.Shortform, claim_id: str) -> None:
    """빨강 사실을 사실 목록에서 뺀다(대본 확인 단계에서만, AI 호출 없음). 장면에서 그 번호를 떼고, 그 사실에 기댔던 장면은
    문장을 고칠 때까지 빨강으로 남긴다(factcheck.apply의 removed). 없는 번호는 ValueError, 빨강이 아니면 StateError."""
    if sf.status != models.SF_SCRIPT_REVIEW:
        raise states.StateError("대본 확인 단계에서만 사실을 뺄 수 있어요")
    claim = next((c for c in claims(sf) if str(c.get("id")) == str(claim_id)), None)
    if claim is None:
        raise ValueError(f"'{claim_id}'을(를) 찾을 수 없어요")
    if claim.get("color") != RED:
        raise states.StateError("빨강 사실만 뺄 수 있어요")
    seen = {str(item.get("text") or "") for item in (claim.get("model") or {}).get("scenes") or []}
    removed, scenes = [], []
    for scene in sf.scenes or []:
        ids = [str(c) for c in scene.get("claim_ids") or []]
        if str(claim_id) in ids or str(scene.get("text") or "") in seen:
            removed.append({"id": str(claim_id), "text": str(claim.get("text") or ""), "scene_text": str(scene.get("text") or "")})
        scenes.append({**scene, "claim_ids": [c for c in ids if c != str(claim_id)]})
    research = dict(sf.research or {})
    research["claims"] = [c for c in research.get("claims") or [] if c.get("id") != claim.get("id")]
    research["removed"] = [*(research.get("removed") or []), *removed]
    sf.research, sf.scenes = research, scenes
    recheck(sf)


def confirm(sf: models.Shortform, item_id: str, checked: bool = True, url: str = "") -> None:
    """노랑 사실(c…)이나 대본 확인할 곳(p…)에 [직접 확인함]을 켜고 끈다. url은 사람이 확인한 출처(설명란 출처 목록에 들어간다).
    대본 확인 단계에서만. 빨강은 확인으로 넘길 수 없다(StateError). 없는 번호·잘못된 주소는 ValueError."""
    if sf.status != models.SF_SCRIPT_REVIEW:
        raise states.StateError("대본 확인 단계에서만 확인할 수 있어요")
    url = str(url or "").strip()
    if url and (urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname):
        raise ValueError("출처 주소는 http·https 주소로 적어 주세요")
    research = dict(sf.research or {})
    for key in ("claims", "script_issues"):
        items = [dict(item) for item in research.get(key) or [] if isinstance(item, dict)]
        for item in items:
            if str(item.get("id")) != str(item_id):
                continue
            if item.get("color") == RED:
                raise states.StateError("빨강은 확인으로 넘길 수 없어요. 문장을 고치거나 다시 조사해 주세요")
            if item.get("color") != YELLOW:
                raise states.StateError("노랑만 직접 확인해요")
            item["confirmed"] = bool(checked)
            item["confirmed_url"] = url[:1000] if checked else ""
            research[key] = items
            sf.research = research
            return
    raise ValueError(f"'{item_id}'을(를) 찾을 수 없어요")
