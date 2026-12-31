"""숏폼 설명란(이슈 #7, 설계 5절·6-4절): 대본·사실 목록에서 코드로 만든다(AI를 부르지 않는다).

유튜브·인스타·네이버 클립 세 가지 글을 한 번에 만든다. 담는 것(위에서부터, 길이 상한에 걸리면 아래부터 덜어 낸다):
제목 한 줄 → 장면 핵심 2~3줄 → AI 표시 → 출처(대본이 쓴 사실의 것만, 빨강 사실은 뺀다) → 해시태그 3~5개.
AI 표시는 올린 장면 중 AI로 만든 것이 하나라도 있거나 모를 때(올린 것이 없을 때) 넣는다.
"""

import re
from urllib.parse import urlsplit

from app import models
from app.ai import absurd
from app.clips.scenes import plain_text
from app.shortform import factcheck, mood, tags

AI_NOTICE = "이 영상의 일부 장면은 AI로 만들었습니다"
STORY_NOTICE = "웃자고 지어낸 이야기입니다. 실제 인물·사건과 관계없습니다"  # 병맛(#180)
LIMITS = {"youtube": 5000, "instagram": 2200, "naver": 300}  # 네이버 클립은 짧게(설계값)
SCENE_LINES = 3
LINE_MAX = 60
SOURCES_MAX = 8
TAGS_MIN, TAGS_MAX = 3, 5
FILLER_TAGS = ("생활상식", "궁금증", "상식", "잡학")
STORY_TAGS = ("지어낸이야기", "병맛", "숏츠", "웃긴영상")
# 설명 줄 고르기(#294). 떼어도 말이 되는 이음말
_JOINERS = "그래서|그런데|근데|하지만|그러나|그러니까|그러니|게다가|그리고|그래도"
_CONJUNCTION = re.compile(rf"^(?:{_JOINERS})(?![가-힣])[,\s]*")
# 앞 줄에 기대는 말로 시작하는 줄
_LEANS = re.compile(rf"^(?:(?:{_JOINERS}|그러다|그러자|그러면|그럼|그전|그때|그중|그렇게|이렇게|이때|반면|오히려|왜냐"
                    r"|이건|그건|이게|그게|이것|그것|여기|거기|이곳|그곳)|왜\s[^.?!]*?냐(?:면|하면))")
_POINTS_BACK = re.compile(r"(?<![0-9A-Za-z가-힣])(?:이|그)\s(?=[가-힣])")
_LEAD_NUMBER = re.compile(r"^(\d+)[가-힣]{0,2}(?:은|는|도)(?![가-힣])")


def _clip(text: str, size: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[: max(size - 1, 0)].rstrip() + "…"


def _plain(text: str) -> str:
    return " ".join(plain_text(str(text or "")).replace(" / ", " ").split())


def used_claims(sf: models.Shortform) -> list[dict]:
    """대본이 쓴 사실 중 빨강이 아닌 것. 초록·직접 확인함(노랑)이 먼저, 그다음 나머지(원래 순서 유지)."""
    research = sf.research if isinstance(sf.research, dict) else {}
    claims = [c for c in (research.get("claims") or []) if isinstance(c, dict)]
    scene_ids = {str(cid) for s in (sf.scenes or []) if isinstance(s, dict) for cid in (s.get("claim_ids") or [])}
    chosen = []
    for claim in claims:
        if str(claim.get("id")) not in scene_ids and not (not scene_ids and claim.get("used") is True):
            continue
        if claim.get("color") == factcheck.RED or (claim.get("model") or {}).get("verdict") == factcheck.MISMATCH:
            continue
        chosen.append(claim)

    def sure(claim: dict) -> bool:
        return claim.get("color") == factcheck.GREEN or bool(claim.get("confirmed"))

    return sorted(chosen, key=lambda c: 0 if sure(c) else 1)


def source_lines(sf: models.Shortform) -> list[str]:
    """출처 줄("제목 - 주소"). 사실 순서대로, 같은 출처는 한 번만. 열어 봤더니 안 열린 출처는 뺀다."""
    research = sf.research if isinstance(sf.research, dict) else {}
    by_id = {str(s.get("id")): s for s in (research.get("sources") or []) if isinstance(s, dict)}
    lines, seen = [], set()
    for claim in used_claims(sf):
        ids = [str(i) for i in (claim.get("source_ids") or [])] or [
            str(e.get("source_id")) for e in (claim.get("evidence") or []) if isinstance(e, dict)]
        for sid in ids:
            source = by_id.get(sid)
            if not source or sid in seen or source.get("fail"):
                continue
            url = factcheck.where(source)
            if not re.match(r"^https?://[^\s/]+", url, re.IGNORECASE):
                continue
            seen.add(sid)
            name = _clip(source.get("title") or source.get("org") or urlsplit(url).netloc, 80)
            lines.append(f"{name} - {url}")
    return lines[:SOURCES_MAX]


def ai_notice_needed(sf: models.Shortform) -> bool:
    """올린 장면 중 AI 생성이 하나라도 있으면 True. 올린 것이 하나도 없으면(모르면) True."""
    live = [a for a in (sf.assets or []) if a.status not in (models.SF_ASSET_REJECTED, models.SF_ASSET_FAILED)]
    return not live or any(a.ai_generated or a.kind == "gen_image" for a in live)


def _refers_back(text: str, before: str) -> bool:
    """앞 줄을 가리키는 말("이 종", "그게", 앞 줄에 나온 수 "28번은")이 있는지."""
    number = _LEAD_NUMBER.match(text)
    return bool(_POINTS_BACK.search(text) or (number and re.search(rf"(?<!\d){number[1]}(?!\d)", before)))


def _leans(texts: list[str], i: int) -> bool:
    """이 줄만 따로 읽으면 말이 안 되는지. 첫 장면은 앞 줄이 없어 그대로 둔다."""
    return i > 0 and bool(_LEANS.match(texts[i]) or _refers_back(texts[i], " ".join(texts[:i])))


def key_lines(sf: models.Shortform) -> list[str]:
    """처음·가운데·끝 장면. 앞 줄에 기대는 줄 대신 가까운 홀로 읽히는 줄을 고르고, 그런 줄이 없으면 이음말만 떼거나 줄인다."""
    texts = [_plain(s.get("text")) for s in (sf.scenes or []) if isinstance(s, dict)]
    texts = [t for t in texts if t]
    if len(texts) <= SCENE_LINES:  # 모두 차례로 담으니 앞 줄이 함께 있다
        return [_clip(t, LINE_MAX) for t in texts]
    targets = [0, len(texts) // 2, len(texts) - 1]
    picks = {i: texts[i] for i in targets if not _leans(texts, i)}
    for target in (t for t in targets if t not in picks):
        near = sorted((i for i in range(len(texts)) if i not in picks), key=lambda i: (abs(i - target), i))
        found = next((i for i in near if not _leans(texts, i)), None)
        if found is not None:
            picks[found] = texts[found]
            continue
        for i in near:
            rest = _CONJUNCTION.sub("", texts[i])
            if rest != texts[i] and not _LEANS.match(rest) and not _refers_back(rest, " ".join(texts[:i])):
                picks[i] = rest
                break
    return [_clip(picks[i], LINE_MAX) for i in sorted(picks)]


def hashtags(sf: models.Shortform) -> list[str]:
    """검색할 만한 말(#259). 대본 답에 함께 받은 것이 있으면 그것을, 모자라면 저장된 글에서 규칙(tags.py)으로 뽑고 넓은 말로 채운다."""
    absurd_story = mood.written(sf) == mood.ABSURD
    story = (sf.research if isinstance(sf.research, dict) else {}).get("story")
    head = [_plain(x) for x in (sf.title, sf.topic, sf.seed) if x]
    scenes = [str(s.get("text") or "").replace(" / ", " ") for s in (sf.scenes or []) if isinstance(s, dict)]
    claims = [str(c.get("text") or "") for c in used_claims(sf)]
    around = " ".join([*head, *scenes])

    def allowed(words: list[str]) -> list[str]:
        # 지어낸 이야기에 실제 이름을 달지 않는다(#183)
        return [w for w in words if not (absurd_story and absurd.real_names(w, around))]

    words = allowed(tags.clean(story.get("tags") if isinstance(story, dict) else None))[:TAGS_MAX]
    if len(words) <= TAGS_MIN:
        first = allowed(tags.of_phrase(head, [*scenes, *claims]))
        words = list({w.casefold(): w for w in [*first, *words]}.values())[:TAGS_MAX]
        found = allowed(tags.nouns(head, [*scenes, *claims]))
        for word in [*found, *tags.broader(found)[:1], *(STORY_TAGS if absurd_story else FILLER_TAGS)]:
            if len(words) > TAGS_MIN:
                break
            if word.casefold() not in {w.casefold() for w in words}:
                words.append(word[:20])
    return [f"#{t}" for t in words]


def _fit(blocks: list[tuple[str, list[str]]], limit: int) -> str:
    """blocks = [(이름, 줄들)] 중요한 것부터. 한도를 넘으면 마지막 블록부터 줄을 덜어 내고, 그래도 넘으면 글자를 자른다."""
    parts = [[name, list(lines)] for name, lines in blocks]

    def render() -> str:
        return "\n\n".join("\n".join(lines) for _, lines in parts if lines)

    for name in ("sources", "scenes"):
        while len(render()) > limit:
            part = next((p for p in parts if p[0] == name), None)
            if not part or not part[1]:
                break
            part[1].pop()
    text = render()
    if len(text) > limit:
        # 제목·AI 표시·해시태그만 남겨도 넘는 경우: 제목을 줄인다
        for part in parts:
            if part[0] == "title" and part[1]:
                part[1][0] = _clip(part[1][0], max(10, len(part[1][0]) - (len(text) - limit)))
        text = render()
    return text[:limit]


def _title(sf: models.Shortform) -> str:
    return _clip(_plain(sf.title or sf.topic or sf.seed), 100)


def _notices(sf: models.Shortform) -> list[str]:
    return ([STORY_NOTICE] if mood.written(sf) == mood.ABSURD else []) + ([AI_NOTICE] if ai_notice_needed(sf) else [])


def youtube_parts(sf: models.Shortform) -> dict:
    """앱에서 유튜브에 올릴 때(#226) 칸마다 먼저 채울 값. 설명은 build의 유튜브 글에서 해시태그만 따로 뺀 것이다.
    유튜브 제목·설명에는 < >를 쓸 수 없어 뺀다."""
    title, sources, tags = _title(sf), source_lines(sf), " ".join(hashtags(sf))
    text = _fit([("title", [title] if title else []), ("scenes", key_lines(sf)), ("ai", _notices(sf)),
                 ("sources", ["출처", *sources] if sources else [])], LIMITS["youtube"] - len(tags) - 2)
    return {key: value.translate({ord("<"): None, ord(">"): None})
            for key, value in (("title", title), ("description", text), ("hashtags", tags))}


def instagram_parts(sf: models.Shortform) -> dict:
    """앱에서 인스타에 올릴 때(#266) 먼저 채울 설명과 해시태그. build의 인스타 글에서 해시태그만 따로 뺀 것이다."""
    title, sources, tags = _title(sf), source_lines(sf), " ".join(hashtags(sf))
    limit = LIMITS["instagram"] - len(tags) - 2

    def text(size: int) -> str:
        return _fit([("title", [title] if title else []), ("scenes", key_lines(sf)), ("ai", _notices(sf)),
                     ("sources", ["출처", *sources] if sources else [])], size)

    # 올릴 때의 글자 수(uploads.length)는 그림 글자를 둘로 센다: 그만큼 더 줄인다
    wide = sum(ord(c) > 0xFFFF for c in text(limit) + tags)
    return {"description": text(limit - wide), "hashtags": tags}


def build(sf: models.Shortform) -> dict:
    title = _title(sf)
    scenes = key_lines(sf)
    sources = source_lines(sf)
    notice = _notices(sf)
    tags = [" ".join(hashtags(sf))]

    def blocks(include_scenes: int, source_title: str, src: list[str]):
        return [("title", [title] if title else []), ("scenes", scenes[:include_scenes]), ("ai", notice),
                ("sources", ([source_title] + src) if src else []), ("tags", tags)]

    out = {
        "youtube": _fit(blocks(SCENE_LINES, "출처", sources), LIMITS["youtube"]),
        "instagram": _fit(blocks(SCENE_LINES, "출처", sources), LIMITS["instagram"]),
        # 네이버 클립은 짧게: 제목 + 핵심 한 줄 + AI 표시 + 출처는 한 곳만(나머지는 유튜브 설명란)
        "naver": _fit(blocks(1, "출처", sources[:1]), LIMITS["naver"]),
    }
    return out
