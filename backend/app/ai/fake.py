"""AI를 호출하지 않는 가짜 제공자. 테스트와 화면 개발용 (AI_PROVIDER=fake)."""

from pathlib import Path

from app.ai.base import CollectionDraft, CollectionRequest, Draft, Memo, Revision, finish_collection, title_region
from app.ai.proofread import ProofreadRequest, Suggestion, finish_proofread
from app.store_lookup import FindRequest, finish_find
from app.ai.reviews import ReviewDraft, ReviewRequest, finish_review

# 가짜 검토가 찾는 흔한 틀림(원래, 제안, 종류, 이유)
_FAKE_FIXES = [
    ("됬", "됐", "맞춤법", "'되었'의 준말은 '됐'"),
    ("할께요", "할게요", "맞춤법", "'-ㄹ게요'가 맞아요"),
    ("몇일", "며칠", "맞춤법", "'며칠'이 표준어"),
    ("할수있", "할 수 있", "띄어쓰기", "'수'는 띄어 써요"),
    ("안되", "안 되", "띄어쓰기", "'안 되다'는 띄어 써요"),
    ("너무너무", "정말", "표현", "같은 말 반복 줄이기"),
]


class FakeProvider:
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft:
        subject = memo.place or "테스트 글"
        if memo.decor_style == "review":
            parts = _review_body(memo, subject, len(photos))
        else:
            parts = _basic_body(memo, subject, len(photos), naver=memo.decor_style != "plain")
        if style_samples:
            parts.append(f"문체 샘플 {len(style_samples)}편을 참고했습니다.")
        if memo.extra_request.strip():
            # 추가 요청이 제공자까지 전달되는지 확인할 수 있게 그대로 남긴다
            parts.append(f"(추가 요청: {memo.extra_request.strip()})")
        return Draft(
            title=_title(memo, subject),
            body="\n\n".join(parts),
            tags=["테스트", "초안"],
            # 사진별 메모가 있으면 그대로 설명으로 써서 메모가 제공자까지 전달되는지 확인할 수 있게 한다
            captions=[_note(memo, i) or f"사진 {i}" for i in range(1, len(photos) + 1)],
        )

    def revise(self, memo: Memo, photos: list[Path], style_samples: list[str], request: Revision) -> Draft:
        current = request.current
        if request.whole:
            body = current.body + f"\n\n(전체 수정: {request.instruction})"
            return Draft(current.title + " (수정)", body, current.tags, current.captions)
        # 부분 수정: 고칠 부분을 대신할 내용만 돌려준다. 자리 표시 줄은 그대로 둔다
        kept = [line for line in request.target.splitlines() if line.strip().startswith("[")]
        replacement = "\n\n".join([*kept, f"(부분 수정: {request.instruction})"])
        return Draft(current.title, replacement, current.tags, current.captions)

    def collect(self, request: CollectionRequest) -> CollectionDraft:
        """메모 첫 줄을 한 줄 소개로 쓴다. 지어내는 내용 없이 형식만 맞춘다."""
        areas = {store.area for store in request.stores if store.area}
        items = []
        caption = [f"{request.title.strip() or '가게 모음'} 모아봤어요", ""]
        for store in request.stores:
            lines = (store.highlights or store.impression).splitlines()
            first = next((line.strip().lstrip("0123456789. -") for line in lines if line.strip()), "")
            items.append({"post_id": store.post_id, "line": first, "menu": ""})
            caption.append(f"🍽️ {store.name} {first}".rstrip())
        caption += ["", "저장해 두고 다음에 꺼내 보세요"]
        raw = {
            "cards": {
                "cover": {"kicker": areas.pop() if len(areas) == 1 else "가짜 제공자", "title": request.title, "subtitle": ""},
                "items": items,
                "outro": {"line": "자세한 후기는 블로그에서", "show": True},
            },
            "caption": "\n".join(caption),
            "hashtags": ["맛집", "카드뉴스", *(store.name for store in request.stores), "테스트", "모음"],
        }
        return finish_collection(raw, request)

    def polish_review(self, request: ReviewRequest, photos: list[Path]) -> ReviewDraft:
        """초안의 문단을 정리하고 문항 답 중 사용 기간만 앞에 붙인다. 새 내용을 지어내지 않는다."""
        paragraphs = [" ".join(part.split()) for part in request.draft.split("\n") if part.strip()]
        period = str(request.answers.get("usage_period") or "").strip()
        if period:
            paragraphs.insert(0, f"{period} 써 봤어요.")
        if request.body and request.body.lines():
            paragraphs.insert(0, f"{', '.join(request.body.lines())} 기준이에요.")
        first = paragraphs[0] if paragraphs else ""
        raw = ReviewDraft(text="\n\n".join(paragraphs), title=f"(첨삭) {first}"[:40])
        return finish_review(raw, request)

    def proofread(self, request: ProofreadRequest) -> list[Suggestion]:
        """흔한 틀림 몇 가지만 찾는다. 글에 없는 내용은 만들지 않는다."""
        raw = []
        for field_name, text in (("title", request.title), ("body", request.body)):
            for wrong, right, kind, reason in _FAKE_FIXES:
                for _ in range(text.count(wrong)):  # 같은 틀림이 여러 번이면 하나씩
                    raw.append({"field": field_name, "kind": kind, "original": wrong, "suggestion": right, "reason": reason})
        return finish_proofread(raw, request)

    def find_store(self, request: FindRequest) -> dict:
        """가짜 검색 결과: 출처 있는 값 몇 개와 출처 없는 값 하나(finish_find가 버리는지 보려고)를 돌려준다."""
        base = "https://example.com/fake-store"
        return finish_find({
            "address": {"value": "경기 수원시 팔달구 행궁로 1(가짜)", "source": base, "date": ""},
            "phone": {"value": "031-000-0000", "source": base, "date": ""},
            "map": {"value": "https://map.naver.com/p/entry/place/1", "source": "https://map.naver.com/p/entry/place/1", "date": ""},
            "hours": {"value": f"{request.name} 매일 10:00~21:00", "source": base, "date": "2026-12-01"},
            "parking": {"value": "건물 주차장 이용(가짜)", "source": "", "date": ""},  # 출처 없음 → 버려진다
            "transit": {"value": "", "source": "", "date": ""},
            "menus": [
                {"name": "대표 메뉴", "price": "12,000원", "source": base, "date": ""},
                {"name": "출처 없는 메뉴", "price": "9,000원", "source": "", "date": ""},
            ],
        })


def _basic_body(memo: Memo, subject: str, photo_count: int, naver: bool) -> list[str]:
    # 실제 제공자처럼 가게 정보가 없어도 [가게정보] 자리를 둔다(나중에 적으면 앱이 채우고, 비면 안 보인다)
    # 맨 앞 요약 → [가게정보] → 소제목 순서도 실제 지시문과 같다(이슈 #157)
    parts = [memo.impression or "가짜 제공자가 만든 초안입니다.", "[가게정보]", f"## {subject} 이야기"]
    if naver:
        # 꾸미기 블록이 화면과 복사에서 어떻게 보이는지 확인할 수 있게 하나씩 넣는다
        parts.append(":::center\n짧은 줄로 쓴 감상이에요 😋\n가운데 정렬로 보여요\n:::")
    for i in range(1, photo_count + 1):
        parts += [f"[사진{i}]", f"사진 {i}에 대한 **설명** 문단입니다."]
    if naver:
        parts += ["---", "> 또 오고 싶은 곳이에요"]
    return parts + _summary(memo, "## 한눈에 정리")


def _review_body(memo: Memo, subject: str, photo_count: int) -> list[str]:
    parts = [f"{subject} 다녀온 이야기예요.\n가짜 제공자가 만든 리뷰형 초안이에요.", "[가게정보]"]
    if memo.store.address:
        parts.append("[지도]")
    parts += ["---", f":::title\n{memo.store.name or subject}\n특징 한 줄 요약\n:::", "---"]
    for i in range(1, photo_count + 1):
        parts += [f"[사진{i}]", f"{{파랑:사진 {i} 이야기}}\n짧은 줄로 쓴 설명이에요.\n{{분홍:놓치면 안 될 점!}}"]
    parts.append("솔직한 총평 문단이에요.")
    return parts + _summary(memo, "{파랑:한눈에 정리}")


def _summary(memo: Memo, heading: str) -> list[str]:
    """메모에 적은 것만 한 줄씩. 두 줄이 안 되면 넣지 않는다(실제 지시문과 같은 규칙)."""
    pairs = [("방문", memo.visit), ("아쉬운 점", memo.downside), ("주차", memo.parking or memo.store.parking)]
    lines = [f"{label}: {value}" for label, value in pairs if value]
    return [heading, "\n".join(lines)] if len(lines) >= 2 else []


def _title(memo: Memo, subject: str) -> str:
    """실제 제공자와 같은 `장소 | 문구` 형식. 장소는 지역 + 가게 이름(없으면 장소)."""
    name = memo.store.name.strip() or subject
    region = title_region(memo.store.address)
    place = f"{region} {name}" if region and region not in name else name
    return f"{place} | 가짜 제공자 초안 솔직후기"


def _note(memo: Memo, position: int) -> str:
    return memo.photo_notes[position - 1].strip() if position <= len(memo.photo_notes) else ""
