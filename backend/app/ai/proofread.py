"""블로그 초안 맞춤법·표현 검토(docs/tasks/proofread.md).

AI는 글을 다시 쓰지 않고 고칠 곳만 '원래 문구 → 제안 문구, 이유'로 돌려준다. 사용자가 고른 제안만
원래 문구 자리에 넣는다(routes.apply_proofread). 사용자가 직접 고친 말투를 지키는 게 목적이다.
"""

from dataclasses import dataclass, field

KINDS = ("맞춤법", "띄어쓰기", "표현", "추천")
FIELDS = ("title", "body")
MAX_SUGGESTIONS = 30
MAX_ORIGINAL_CHARS = 300  # 한 제안이 바꾸는 범위(문장 하나 남짓). 길면 글을 다시 쓰는 것과 같아진다


@dataclass
class ProofreadRequest:
    title: str
    body: str
    place: str = ""  # 장소/주제(무엇에 대한 글인지 알려 주는 용도. 사실을 지어내지 않게)
    style_samples: list[str] = field(default_factory=list)


@dataclass
class Suggestion:
    field: str  # title | body
    kind: str  # KINDS
    original: str
    suggestion: str
    reason: str


PROOFREAD_RULES = """너는 한국어 블로그 글을 다듬는 교정자야. 아래 [글]은 AI가 쓴 초안을 블로그 주인이 직접 고친 글이야.
글을 다시 쓰지 말고, 고치면 좋을 곳만 골라 제안해. 블로그 주인이 고친 말투와 내용은 최대한 살려.

[제안 종류] kind는 다음 중 하나.
- 맞춤법: 틀린 철자, 잘못된 어미·조사(예: 됬어요 → 됐어요, 할께요 → 할게요, 몇일 → 며칠).
- 띄어쓰기: 띄어쓰기 오류(예: 할수있어요 → 할 수 있어요).
- 표현: 어색하거나 같은 말이 반복되는 문장, 번역투, 너무 딱딱하거나 광고 같은 문장을 같은 뜻으로 자연스럽게.
- 추천: 글에 자연스럽게 녹일 수 있는 더 생생한 말(감각 표현, 연결 문장 등). 글에 이미 있는 사실 안에서만. 가격, 메뉴, 위치, 맛처럼 글에 없는 사실을 지어내지 마.

[규칙]
- original은 [글]의 title 또는 body에 있는 문구를 글자 하나 다르지 않게 그대로 복사해(공백·줄바꿈·기호 포함). 찾을 수 있도록 고칠 곳을 포함한 짧은 범위(어절~한 문장)로 잡아.
- suggestion은 original 자리에 그대로 들어갈 문구야. 고칠 곳 말고는 original과 같게 둬.
- 서식 표시는 바꾸지 말고 그대로 남겨: `[사진N]`, `[가게정보]`, `[지도]`, `## `, `:::center`·`:::title`·`:::rating`·`:::`, `> `, `---`, `**…**`, `==…==`, `{파랑:…}` 같은 색 강조. 서식 표시만 있는 줄은 original로 고르지 마.
- 이모지와 'ㅎㅎ' 같은 말투는 블로그 주인의 선택이니 지우라고 하지 마.
- 같은 곳을 두 번 제안하지 마. 제안끼리 original이 겹치지 않게 해.
- 맞춤법·띄어쓰기는 빠짐없이, 표현·추천은 꼭 필요한 것만 많아야 각각 5개. 고칠 게 없으면 빈 목록을 내.
- reason은 왜 고치는지 한 줄(30자 안팎)로.
- field는 고칠 곳이 제목이면 title, 본문이면 body."""


def build_proofread_prompt(request: ProofreadRequest) -> str:
    parts = [PROOFREAD_RULES]
    samples = [sample.strip()[:1500] for sample in request.style_samples if sample.strip()]
    if samples:
        joined = "\n\n---\n\n".join(samples)
        parts.append(
            "[문체 샘플] 블로그 주인이 직접 쓴 글이야. 표현·추천 제안은 이 말투에 맞춰(내용은 가져오지 마).\n<<<\n"
            + joined + "\n>>>"
        )
    if request.place.strip():
        parts.append(f"[글의 주제] {request.place.strip()}")
    parts.append(f"[글]\ntitle: {request.title}\nbody:\n<<<\n{request.body}\n>>>")
    return "\n\n".join(parts) + "\n"


def finish_proofread(raw: list, request: ProofreadRequest) -> list[Suggestion]:
    """제공자 결과를 계약에 맞춘다: 글에서 찾을 수 있고, 실제로 바뀌고, 서로 겹치지 않는 제안만 남긴다."""
    texts = {"title": request.title, "body": request.body}
    kept: list[Suggestion] = []
    taken: dict[str, list[tuple[int, int]]] = {"title": [], "body": []}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        where = item.get("field") if item.get("field") in FIELDS else "body"
        kind = item.get("kind") if item.get("kind") in KINDS else "표현"
        original = str(item.get("original") or "")
        suggestion = str(item.get("suggestion") or "")
        reason = " ".join(str(item.get("reason") or "").split())[:120]
        if not original.strip() or original == suggestion or len(original) > MAX_ORIGINAL_CHARS:
            continue
        if not suggestion.strip() and kind != "표현":
            continue  # 지우기 제안은 표현(반복 줄이기)일 때만
        start = _free_spot(texts[where], original, taken[where])
        if start < 0 and where == "body":
            start = _free_spot(request.title, original, taken["title"])
            if start >= 0:
                where = "title"
        if start < 0:
            continue
        taken[where].append((start, start + len(original)))
        kept.append((FIELDS.index(where), start, Suggestion(where, kind, original, suggestion, reason)))
        if len(kept) >= MAX_SUGGESTIONS:
            break
    # 글 순서대로(제목 먼저) 보여 준다
    return [item for _, _, item in sorted(kept, key=lambda entry: (entry[0], entry[1]))]


def _free_spot(text: str, original: str, taken: list[tuple[int, int]]) -> int:
    """text에서 original이 나오는 자리 중 이미 잡힌 자리와 겹치지 않는 첫 자리. 없으면 -1.
    같은 틀림이 글에 여러 번 있으면 제안도 여러 개 올 수 있어서 다음 자리를 찾는다."""
    start = text.find(original)
    while start >= 0:
        end = start + len(original)
        if not any(start < e and s < end for s, e in taken):
            return start
        start = text.find(original, start + 1)
    return -1


def apply_suggestions(text: str, items: list[tuple[int, str, str]]) -> tuple[str, list[int]]:
    """(id, 원래, 제안)을 text에 넣는다. 원래 문구가 없으면(이미 고쳤거나 글이 바뀜) 건너뛴다.

    자리를 먼저 모두 찾고 뒤에서부터 바꿔서, 앞의 제안이 뒤 제안의 자리를 밀거나 새로 만든 글자가
    다른 제안에 걸리지 않게 한다. 겹치는 자리는 앞의 것만. (새 글, 넣은 id 목록)."""
    spots: list[tuple[int, int, int, str]] = []
    for item_id, original, suggestion in items:
        if not original:
            continue
        start = _free_spot(text, original, [(s, e) for s, e, _, _ in spots])
        if start < 0:
            continue
        spots.append((start, start + len(original), item_id, suggestion))
    for start, end, _, suggestion in sorted(spots, reverse=True):
        text = text[:start] + suggestion + text[end:]
    return text, [item_id for _, _, item_id, _ in sorted(spots)]
