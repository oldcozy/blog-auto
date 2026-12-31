import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from app.references import fit_skeleton


class AIError(RuntimeError):
    """초안 생성 실패. 메시지는 사용자 화면에 그대로 보인다."""


class AIAuthError(AIError):
    """AI 로그인이 풀렸거나 안 됨. 글 탓이 아니므로 워커는 글을 대기열로 되돌리고 잠시 쉰다."""


class AIQuotaError(AIError):
    """사용 한도 초과나 요청 제한. 워커는 글을 대기열로 되돌리고 한참 쉰다.

    retry_at(시간대 있는 datetime)을 알면 워커는 그때까지 다시 시도하지 않는다(BACKLOG B3).
    """

    def __init__(self, message: str, retry_at=None):
        super().__init__(message)
        self.retry_at = retry_at


@dataclass
class StoreInfo:
    """사용자가 적은 가게 정보. 본문의 [가게정보] 자리에 정보 상자로 들어간다."""

    name: str = ""
    address: str = ""
    phone: str = ""
    hours: str = ""
    transit: str = ""
    parking: str = ""

    def items(self) -> list[tuple[str, str]]:
        """(항목, 값) 목록. 값이 있는 것만. 영업시간처럼 여러 줄인 값은 ' / '로 잇는다."""
        pairs = [
            ("이름", self.name),
            ("위치", self.address),
            ("찾아가는 길", self.transit),
            ("영업시간", self.hours),
            ("전화번호", self.phone),
            ("주차", self.parking),
        ]
        result = []
        for label, value in pairs:
            parts = [line.strip() for line in value.splitlines() if line.strip()]
            if parts:
                result.append((label, " / ".join(parts)))
        return result

    def lines(self) -> list[str]:
        return [f"- {label}: {value}" for label, value in self.items()]


@dataclass
class Memo:
    place: str
    impression: str
    highlights: str
    direction: str
    # 사진별 한 줄 메모. 사진 순서대로, 없으면 빈 문자열
    photo_notes: list[str] = field(default_factory=list)
    # 꾸미기 스타일(컨셉): ref:...(참고 블로그) | plain(담백하게, 기본). naver·review는 예전 글에만 남아 있다(2026-12-14)
    decor_style: str = "plain"
    store: StoreInfo = field(default_factory=StoreInfo)
    # 참고 블로그 컨셉(ref:...)일 때 워커가 채우는 구성 뼈대. 비어 있으면 참고 글 없이 쓴다
    reference_skeleton: str = ""
    # 기타 칸에 적은 추가 요청(분량, 말투, 구성, 강조 등). 지시문의 [추가 요청] 칸으로 들어간다
    extra_request: str = ""
    # 직접 겪은 것(2026-12-27, 이슈 #157): 방문 시간·인원, 아쉬운 점, 주차, 결제("" | own 내돈내산 | sponsored 협찬)
    visit: str = ""
    downside: str = ""
    parking: str = ""
    payment: str = ""
    # 초안 때 AI가 웹 검색으로 찾은 메뉴·가격(출처 있는 것만, 가게 정보 칸에는 넣지 않는다). [{name, price}]
    found_menus: list[dict] = field(default_factory=list)


def post_to_memo(post) -> Memo:
    """글(models.Post)의 메모 칸으로 지시문용 Memo를 만든다. 참고 뼈대(reference_skeleton)는 워커가 따로 채운다.

    메모 칸을 늘리면 schemas.MemoFields, models.Post와 함께 여기를 고친다.
    """
    return Memo(
        place=post.place,
        impression=post.impression,
        highlights=post.highlights,
        direction=post.direction,
        photo_notes=[photo.note for photo in post.photos],
        decor_style=post.decor_style,
        store=StoreInfo(
            post.store_name, post.store_address, post.store_phone, post.store_hours,
            post.store_transit, post.store_parking,
        ),
        extra_request=post.extra_request or "",
        visit=post.visit or "",
        downside=post.downside or "",
        parking=post.parking or "",
        payment=post.payment or "",
    )


@dataclass
class Draft:
    title: str
    body: str  # 마크다운. 사진 자리는 [사진1], [사진2] ...
    tags: list[str]
    captions: list[str]  # 사진 순서대로


@dataclass
class Revision:
    """사용자의 수정 요청. target이 비어 있으면 글 전체, 아니면 본문의 그 부분(블록)만 고친다."""

    instruction: str
    current: Draft
    target: str = ""

    @property
    def whole(self) -> bool:
        return not self.target.strip()


class Provider(Protocol):
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft: ...

    def revise(self, memo: Memo, photos: list[Path], style_samples: list[str], request: Revision) -> Draft:
        """수정 요청을 반영한 결과. 부분 수정이면 body에는 target을 대신할 내용만 담는다."""
        ...

    def collect(self, request: "CollectionRequest") -> "CollectionDraft":
        """모음 카드뉴스 문구와 캡션. 사진은 보내지 않는다. 결과는 finish_collection으로 정리해 돌려준다."""
        ...

    def polish_review(self, request, photos: list[Path]):
        """상품 후기 첨삭(app.ai.reviews.ReviewRequest → ReviewDraft). 결과는 finish_review로 정리해 돌려준다."""
        ...

    def proofread(self, request) -> list:
        """블로그 초안 맞춤법·표현 검토(app.ai.proofread.ProofreadRequest → list[Suggestion]). 사진은 보내지 않는다.
        결과는 finish_proofread로 정리해 돌려준다."""
        ...

    def find_store(self, request) -> dict:
        """가게의 영업시간·주차·교통·메뉴·가격을 웹 검색으로 찾는다(app.store_lookup.FindRequest → finish_find 결과).
        출처 링크 없는 값은 finish_find가 버린다."""
        ...


# 샘플 한 편에서 지시문에 넣는 최대 글자 수. 말투를 파악하기에 충분하고 토큰을 과하게 쓰지 않는 길이.
STYLE_SAMPLE_MAX_CHARS = 2000

DEFAULT_TONE_RULE = (
    "- 1인칭, 편안한 존댓말. 문장 끝을 '~했어요'로만 반복하지 말고 길이와 어미를 섞어. 광고 문구나 과장된 감탄은 피해."
)
SAMPLE_TONE_RULE = (
    "- [문체 샘플]은 블로그 주인이 직접 쓴 글이야. 말투, 어미, 문장 길이, 문단 호흡, 이모티콘이나 줄임말을 쓰는 정도를 "
    "샘플과 같게 맞춰. 샘플에서 가져올 것은 문체뿐이야. 샘플에 나오는 장소, 사건, 표현을 이번 글의 내용으로 옮기지 마."
)


FORMAT_RULES = """[본문 서식] body에서 쓸 수 있는 표시. 블록 사이에는 빈 줄을 하나 둬.
- `## 소제목`
- `[사진N]`: 사진 자리. 한 줄에 단독으로.
- `[가게정보]`: 가게 정보 상자 자리. 한 줄에 단독으로. 맨 앞 요약 바로 뒤(첫 사진과 첫 소제목보다 앞)에 딱 한 번 넣어. 앱이 블로그 주인이 적은 정보로 상자를 그리고(정보가 없으면 안 보인다) 나중에 적어도 그 자리에 들어가므로, 주소, 전화번호, 영업시간을 본문에 다시 쓰지 마.
- `:::center`로 시작하고 `:::`로 끝나는 블록: 안의 줄을 줄바꿈 그대로 가운데 정렬로 보여줘. 한 줄은 25자 안팎으로 짧게.
- `> 문장`: 가운데 큰 글씨 강조 문장. 한 줄짜리.
- `---`: 구분선.
- `:::title`로 시작하고 `:::`로 끝나는 블록: 첫 줄은 큰 굵은 제목(가게 이름 등), 다음 줄들은 회색 굵은 특징 문구(한 줄 20자 안팎).
- `[지도]`: 네이버 지도 자리 표시. 한 줄에 단독으로. 주소가 주어졌을 때만 `[가게정보]` 바로 뒤에 넣어(사용자가 네이버 '장소' 기능으로 직접 넣는다).
- 문장 안에서 `**굵게**`, `==형광펜==`: 메뉴 이름이나 핵심 단어에만 써.
- 문장 안에서 색 강조 `{파랑:문구}`, `{분홍:문구}`, `{보라:문구}`, `{회색:문구}`: 굵은 색 글씨가 된다.
- 위에 없는 마크다운(표, 목록, 링크, 이미지, ### 이하 제목)은 쓰지 마."""

NAVER_STYLE_RULES = """[꾸미기: 네이버 감성]
- 감상과 분위기를 말하는 부분은 `:::center` 짧은 줄 블록으로 써(글 전체에서 2~4개). 정보나 설명이 많은 부분은 일반 문단으로.
- 이모지는 내용과 맞는 것만, 블록마다 많아야 1개, 글 전체 4~8개. 'ㅎㅎ' 같은 표현은 1~2번까지.
- 글 마지막 부분에 `> 문장` 강조 문장을 한 번 넣어. `---` 구분선은 큰 흐름이 바뀔 때만 0~1번.
- `**굵게**`와 `==형광펜==`은 합쳐서 3~5번. 색 강조, `:::title`, `[지도]`는 쓰지 마."""

PLAIN_STYLE_RULES = """[꾸미기: 담백하게]
- 소제목과 일반 문단 위주로 써. `:::center`, `:::title`, `>` 강조 문장, `---`, `==형광펜==`, 색 강조, `[지도]`, 이모지는 쓰지 마.
- `**굵게**`는 꼭 필요한 곳에만 2번 이하."""

REVIEW_STYLE_RULES = """[꾸미기: 맛집 리뷰형] 글 전체가 가운데 정렬로 보인다. 모든 문단을 한 줄 25자 안팎에서 줄바꿈해 짧은 줄로 써.
- 소제목(##)은 쓰지 마. 흐름은 `{파랑:짧은 강조 줄}`로 나눠(메뉴 이름이나 다음 이야기의 제목처럼).
- 구성 순서:
  1. 맨 앞 요약: 짧은 줄 2~3줄 문단
  2. `[가게정보]`, 바로 뒤에 `[지도]`(주소가 있을 때)
  3. `---` → `:::title`(첫 줄은 가게 이름 또는 장소, 다음 2~3줄은 특징) → `---`
  4. 사진마다 `[사진N]` 다음에 그 사진 이야기를 짧은 줄 문단 1~4줄로. 사진 순서대로. 메모에 없는 사진은 1줄이면 돼.
  5. 솔직한 총평 문단(좋았던 점, 메모에 있으면 아쉬운 점도)으로 글을 끝내
- 색 강조: `{파랑:}`은 메뉴 이름과 핵심 정보, `{분홍:}`은 감탄이나 놓치면 안 될 점(1~2번), `{보라:}`는 알게 된 사실(0~2번). 합쳐서 5~10번.
- 이모지는 0~3개만. `==형광펜==`과 `>` 강조 문장은 쓰지 마.
- 가격, 메뉴 구성처럼 메모와 사진으로 확인되는 정보는 줄을 나눠 또렷하게 적어."""

STYLE_RULES = {"naver": NAVER_STYLE_RULES, "plain": PLAIN_STYLE_RULES, "review": REVIEW_STYLE_RULES}

REFERENCE_STYLE_RULES = """[꾸미기: 참고 글 구성 따라 하기]
아래 [참고 구성]은 다른 블로그 글에서 문장을 모두 지우고 남긴 구성 뼈대를 이번 글 사진 수에 맞게 줄인 거야. 블록 순서, 정렬, 강조 방식(굵게, 색), 줄 길이, 사진과 글의 리듬을 이 뼈대와 비슷하게 만들어.
- 내용은 이번 메모와 사진으로만 써. 뼈대의 줄 수는 최대치야. 분량과 메모가 우선이니 할 말이 없으면 줄이나 블록을 줄여.
- 뼈대 표시를 [본문 서식]으로 옮기는 법: [가운데 …] 줄 → `:::center` 블록(색 줄은 블록 안에서 `{파랑:…}`처럼), [가운데 굵게 크기24] 다음 [가운데 굵게 회색] → `:::title`, [인용구] → `> 문장`, [구분선] → `---`, [지도] → `[지도]`, [사진] → 이번 글의 `[사진N]`, 가게 정보 묶음 → `[가게정보]`.
- [스티커], [해시태그 줄](태그는 앱이 따로 붙인다), [별점 줄](별점은 쓰지 않는다), [사진 여러 장 묶음]의 묶음 형태, 첫 사진(대표 이미지)은 이번 글에서는 따라 하지 마.
- 뼈대에 소제목(크기19 이상의 굵은 왼쪽 줄)이 없으면 `##`를 쓰지 마.
- 맨 앞 요약, 그 바로 뒤의 `[가게정보]`, 끝맺음은 뼈대에 없거나 자리가 달라도 [글 구성]을 따라.

[참고 구성]
{skeleton}"""

# 검색 미리보기·AI 요약에 잘 잡히는 구성(2026-12-27 사용자 결정, 이슈 #157). 구획 제목을 쓰는 방법만 꾸미기마다 다르다
STRUCTURE_RULES = """[글 구성]
- 맨 앞 요약: 글은 사진이나 소제목이 아니라 2~3줄짜리 짧은 요약 문단으로 시작해. 지역 + 메뉴(또는 주제) + 핵심 경험(가격, 웨이팅, 추천 메뉴 등 메모에 있는 사실)을 담아. 검색 결과에 이 부분이 먼저 보이니 인사말로 시작하지 마.
- `[가게정보]`는 그 요약 바로 뒤에 넣어(`[지도]`를 쓰는 꾸미기면 그다음 줄에 `[지도]`).
- 구획: 정보가 많은 글은 3~4개로 나누고, 짧은 글은 나누지 않아도 돼. 구획 제목은 사람들이 검색할 낱말이 들어간 말이나 질문으로 써(예: '웨이팅·주문 방법', '메뉴와 가격', '시오라멘 vs 소유라멘, 뭐가 나을까?'). 제목에도 메모와 사진에 있는 것만. {section_rule}
- 비교: 메뉴나 선택지가 둘 이상이면 비교를 한곳에 모아 짧게 써(맛, 양, 가격 등 메모와 사진으로 아는 것만, 메모에 있으면 내 선택도). 사진 설명 사이에 흩어 놓지 마.
- 끝맺음: 글은 솔직한 총평이나 마지막 감상 한두 문장으로 자연스럽게 끝내. 추천 메뉴, 가격, 웨이팅, 주차 같은 사실을 글 끝에 항목으로 다시 모아 적는 정리 구획은 만들지 마."""

SECTION_HEADING = "구획 제목은 `## 소제목`으로 써."
SECTION_REVIEW = "구획 제목은 `##` 대신 `{파랑:짧은 강조 줄}`로 한 줄에 단독으로 써."
SECTION_REFERENCE = (
    "구획 제목은 [참고 구성]에 소제목이 있으면 `## 소제목`, 없으면 그 구성의 강조 줄(색 줄이나 굵은 줄, 둘 다 없으면 `**굵게**`)로 "
    "한 줄에 단독으로 써."
)

# 분량(표시를 뺀 본문 글자 수): 메모 양과 사진 수로 정한다. 메모가 짧은데 분량만 크면 같은 말 반복과 사진 묘사로 채우게 된다.
LENGTH_BASE = 200  # 도입과 마무리
LENGTH_PER_PHOTO = 60  # 사진 한 장당 1~2줄
LENGTH_PER_MEMO_CHAR = 2.5  # 메모 한 글자가 본문에서 풀어지는 정도
LENGTH_MIN = 400
LENGTH_MAX = {"naver": 1200, "plain": 1200, "review": 1600, "ref": 1600}

SAMPLE_DECOR_NOTE = "- [문체 샘플]이 있으면 이모지와 'ㅎㅎ' 같은 표현을 쓰는 양은 꾸미기 규칙보다 샘플을 우선해."
SAMPLE_REFERENCE_NOTE = (
    "- [문체 샘플]과 [참고 구성]이 함께 있으니 줄 길이, 정렬, 색, 문단 모양은 [참고 구성]을 따르고, "
    "[문체 샘플]에서는 어미, 표현, 이모지만 가져와(문장 길이와 문단 호흡은 따르지 마)."
)


def _style_section(style_samples: list[str]) -> str:
    samples = [sample.strip()[:STYLE_SAMPLE_MAX_CHARS] for sample in style_samples if sample.strip()]
    if not samples:
        return ""
    parts = [f"<샘플{i}>\n{sample}\n</샘플{i}>" for i, sample in enumerate(samples, start=1)]
    return "[문체 샘플]\n" + "\n\n".join(parts) + "\n\n"


def _photo_notes_section(photo_notes: list[str]) -> str:
    """메모가 있는 사진만 "[사진N] 메모" 한 줄씩 넣는다."""
    lines = [f"[사진{i}] {note.strip()}" for i, note in enumerate(photo_notes, start=1) if note.strip()]
    if not lines:
        return ""
    return "[사진별 메모]\n" + "\n".join(lines) + "\n\n"


def memo_chars(memo: Memo) -> int:
    """메모에 적힌 글자 수(공백 제외). 장소, 감상, 강조할 점, 글 방향, 방문 시간·인원, 아쉬운 점, 주차, 사진별 메모."""
    texts = [
        memo.place, memo.impression, memo.highlights, memo.direction, memo.visit, memo.downside, memo.parking,
        *memo.photo_notes,
    ]
    return sum(len("".join(text.split())) for text in texts)


def body_length(memo: Memo, photo_count: int, concept: str) -> tuple[int, int]:
    """본문 분량 (최소, 최대) 글자. 50자 단위."""
    target = (
        LENGTH_BASE
        + LENGTH_PER_PHOTO * photo_count
        + LENGTH_PER_MEMO_CHAR * memo_chars(memo)
    )
    cap = LENGTH_MAX.get(concept, LENGTH_MAX["plain"])
    target = min(max(target, LENGTH_MIN), cap)
    low = max(round(target * 0.8 / 50) * 50, LENGTH_MIN - 100)
    high = min(round(target * 1.2 / 50) * 50, cap)
    return low, high


_METRO = ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "제주")
TITLE_MAX = 300  # posts.title 길이
TITLE_FALLBACK_PHRASE = "방문 후기"


def title_region(address: str) -> str:
    """주소에서 제목 앞에 붙일 지역(시 이름). 예: '충북 청주시 상당구 …' → '청주', '서울특별시 강남구 …' → '서울'.

    시가 없으면 군(예: '양평군' → '양평'). 찾지 못하면 빈 문자열.
    """
    county = ""
    for token in re.sub(r"[(),]", " ", address or "").split():
        if token in _METRO:
            return token
        match = re.fullmatch(r"([가-힣]{1,4})(특별시|광역시|특별자치시)", token)
        if match:
            return match.group(1)
        match = re.fullmatch(r"([가-힣]{2,5})시", token)
        if match:
            return match.group(1)
        match = re.fullmatch(r"([가-힣]{1,4})군", token)
        if match and not county:
            county = match.group(1)
    return county


def _squash(text: str) -> str:
    return "".join(text.split())


LEADING_PLACE_WORDS = 5  # 한 줄 제목에서 장소로 볼 앞 단어 수(가게 이름이 이 안에서 끝나야 한다)


def _split_leading_place(text: str, store_name: str) -> tuple[str, str]:
    """한 줄 제목의 앞 몇 단어가 가게 이름으로 끝나면 (장소, 나머지 문구). 아니면 ("", text).

    가게 이름은 단어 경계에서 끝나야 한다('공간감 좋은…'의 '공간'은 가게 이름으로 보지 않는다). 띄어쓰기는 무시한다.
    """
    words = text.split()
    target = _squash(store_name)
    for end in range(1, min(len(words), LEADING_PLACE_WORDS) + 1):
        if _squash(" ".join(words[:end])).endswith(target):
            return " ".join(words[:end]), " ".join(words[end:]).strip(" ,·-")
    return "", text


def fix_title(title: str, memo: Memo) -> str:
    """제목을 `장소 | 문구` 형식으로 맞춘다. AI가 형식을 어겨도 저장되는 제목은 늘 이 형식이다.

    - `|`(전각 포함)는 정확히 한 번, 앞뒤 띄어쓰기 하나씩.
    - 왼쪽에 가게 이름이 없으면 붙인다. 왼쪽이 비었으면 지역 + 가게 이름(없으면 사용자가 적은 장소)으로 만든다.
    - 가게 이름도 장소도 없으면 형식을 만들 근거가 없으므로 정리만 해서 돌려준다. 이때 왼쪽이 빈 `| 문구`는
      `문구`만 남긴다(가게 정보 없이 초안을 먼저 만들 때, 2026-12-14).
    """
    text = " ".join(str(title or "").replace("｜", "|").split())
    parts = [part.strip() for part in text.split("|") if part.strip()]
    left, right = (parts[0], " ".join(parts[1:])) if len(parts) >= 2 else ("", parts[0] if parts else "")
    store_name = memo.store.name.strip()
    name = store_name or memo.place.strip()
    if not name and not left:
        return (right or text)[:TITLE_MAX]
    if not left and store_name:
        # 구분자 없이 '청주 카페 앙호두 다녀왔어요'처럼 앞 몇 단어가 이미 장소면 그 단어들을 왼쪽으로 쓴다(장소가 두 번 붙지 않게)
        left, right = _split_leading_place(right, store_name)
        if left:
            region = title_region(memo.store.address)
            if region and _squash(region) not in _squash(left):
                left = f"{region} {left}"
            return f"{left} | {right or TITLE_FALLBACK_PHRASE}"[:TITLE_MAX].rstrip()
    if name and _squash(name) not in _squash(left):
        if left:
            # 사용자가 적은 장소는 길고 자유로운 글이라 이미 쓴 왼쪽에는 붙이지 않는다. 가게 이름만 붙인다.
            left = f"{left} {store_name}" if store_name else left
        else:
            region = title_region(memo.store.address)
            left = name if not region or _squash(region) in _squash(name) else f"{region} {name}"
            # 문구가 장소로 시작하면(형식 없이 한 줄로 쓴 제목) 겹치지 않게 뗀다
            for prefix in (left, name):
                if right == prefix or right.startswith(prefix + " "):
                    right = right[len(prefix):].strip(" ,·-")
                    break
    right = right or TITLE_FALLBACK_PHRASE
    return f"{left} | {right}"[:TITLE_MAX].rstrip()


def strip_hashtag_marker(body: str) -> str:
    """본문에서 `[해시태그]`만 있는 줄을 지운다(태그는 따로 복사). 그 바로 앞에 남는 글 끝 구분선도 지운다."""
    original = body.splitlines()
    lines = [line for line in original if line.strip() != "[해시태그]"]
    if len(lines) == len(original):
        return body
    at_end = next((line.strip() for line in reversed(original) if line.strip()), "") == "[해시태그]"
    while at_end and lines and lines[-1].strip() in ("", "---"):
        lines.pop()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")


# 메모의 결제 칸(models.PAYMENT_*). 고르지 않으면 지시문에 넣지 않는다
PAYMENT_LABELS = {"own": "내돈내산", "sponsored": "협찬(제공받음)"}
PAYMENT_RULES = {
    "own": "- 직접 결제한 글이야. 맨 앞 요약이나 글 끝에 `직접 결제한 후기예요` 한 줄을 딱 한 번 넣어.\n",
    # 제공 문구는 앱이 글 끝에 붙인다(trials.post_link.notice_for_post). 체험단과 연결된 글도 같다
    "sponsored": "- 제공받아 쓴 글이야. 제공받았다는 문구는 앱이 글 끝에 붙이니 본문에 새로 쓰지 말고, 직접 샀거나 직접 결제했다는 말도 쓰지 마.\n",
}


# 제목 규칙의 '내돈내산': 고르지 않은 글은 새로 넣지만 않는다(예전 글의 제목에 이미 있는 말은 수정 요청 때 남긴다)
TITLE_OWN_MONEY_RULES = {
    "own": "",
    "sponsored": " '내돈내산'은 쓰지 마.",
    "": " '내돈내산'을 새로 넣지는 마. 지금 제목에 이미 있으면 그대로 둬.",
}

# 수정 요청은 새로 쓰기가 아니다: 예전 글이나 사용자가 일부러 뺀 구획·문구를 다시 덧붙이지 않게 한다
REVISE_KEEP_RULE = (
    "- [글 구성]은 새로 쓸 때의 규칙이야. 맨 앞 요약, 구획, 비교, `직접 결제한 후기예요` 줄이 [현재 초안]에 없으면 "
    "[수정 요청]이 바꾸라고 하지 않는 한 새로 덧붙이지 말고, `[가게정보]`도 지금 자리에 둬.\n"
    "- 글 끝에 사실을 모아 적은 정리 구획은 [수정 요청]이 따로 말하지 않는 한, [현재 초안]에 있으면 그대로 두고 없으면 덧붙이지 마.\n"
    "- [현재 초안]에 있는 제공·협찬·원고료 안내 문구는 [수정 요청]이 바꾸라고 하지 않는 한 글자 그대로 남겨.\n"
)


def build_prompt(
    memo: Memo, photo_count: int, style_samples: list[str] | None = None, *, photos_attached: bool = True
) -> str:
    """글쓰기 지시문. photos_attached=False는 사진을 붙이지 않는 부분 수정용(build_revise_prompt)이다."""
    style_section = _style_section(style_samples or [])
    tone_rule = SAMPLE_TONE_RULE if style_section else DEFAULT_TONE_RULE
    lines = []
    if memo.place:
        lines.append(f"- 장소/주제: {memo.place}")
    if memo.impression:
        lines.append(f"- 한 줄 감상: {memo.impression}")
    if memo.highlights:
        lines.append(f"- 강조할 점: {memo.highlights}")
    if memo.direction:
        lines.append(f"- 글 방향: {memo.direction}")
    if memo.visit:
        lines.append(f"- 방문 시간·인원: {memo.visit}")
    if memo.downside:
        lines.append(f"- 아쉬운 점: {memo.downside}")
    if memo.parking:
        lines.append(f"- 주차: {memo.parking}")
    memo_text = "\n".join(lines) or "- (메모 없음. 사진에서 보이는 것만으로 써줘)"
    if memo.payment in PAYMENT_LABELS:
        memo_text += f"\n- 결제: {PAYMENT_LABELS[memo.payment]}"
    downside_rule = (
        "- [메모]의 아쉬운 점은 본문에 한 줄로 자연스럽게 넣어. 빼거나 부풀리지 마.\n" if memo.downside else ""
    )
    payment_rule = PAYMENT_RULES.get(memo.payment, "")
    photo_notes_section = _photo_notes_section(memo.photo_notes)
    photo_notes_rule = (
        "- [사진별 메모]는 그 사진에 대해 블로그 주인이 직접 적은 내용이야. 해당 사진 자리 앞뒤 문단과 사진 설명에 반영해.\n"
        if photo_notes_section
        else ""
    )
    store_lines = memo.store.lines()
    store_section = "[가게 정보]\n" + "\n".join(store_lines) + "\n\n" if store_lines else ""
    menu_lines = [
        f"- {item['name']}" + (f" {item['price']}" if item.get("price") else "")
        for item in memo.found_menus
        if item.get("name")
    ]
    if menu_lines:
        store_section += (
            "[웹에서 찾은 메뉴·가격(출처 확인됨)]\n" + "\n".join(menu_lines) + "\n"
            "- 사진·메모와 맞는 메뉴만 쓰고, 여기 없는 메뉴나 가격은 지어내지 마.\n\n"
        )
    store_rule = (
        "- [가게 정보]는 블로그 주인이 확인한 사실이야. 본문에 `[가게정보]`를 한 번 넣고, 가게 이름은 본문에서 자연스럽게 불러도 돼.\n"
        if store_lines
        else "- [가게 정보]는 아직 없어. `[가게정보]` 자리만 한 번 넣어 두고(블로그 주인이 나중에 적으면 앱이 채운다), "
        "가게 이름, 주소, 전화번호, 영업시간은 지어내지 마. '아래 정보'처럼 그 자리를 가리키는 말도 쓰지 마.\n"
    )
    use_reference = memo.decor_style.startswith("ref:") and bool(memo.reference_skeleton.strip())
    if use_reference:
        decor_rules = REFERENCE_STYLE_RULES.replace("{skeleton}", fit_skeleton(memo.reference_skeleton, photo_count))
    else:
        # 참고 글을 못 찾았거나(지워짐) 고르지 않았으면 담백하게(2026-12-14 사용자 결정). naver·review는 예전 글만
        decor_rules = STYLE_RULES.get(memo.decor_style, PLAIN_STYLE_RULES)
    sample_decor_note = SAMPLE_DECOR_NOTE + "\n" if style_section else ""
    if style_section and use_reference:
        sample_decor_note += SAMPLE_REFERENCE_NOTE + "\n"
    if use_reference:
        concept, heading_rule, section_rule = "ref", "소제목(##)은 [참고 구성]에 있을 때만 써.", SECTION_REFERENCE
    elif memo.decor_style == "review":
        concept, heading_rule, section_rule = "review", "소제목(##)은 쓰지 마.", SECTION_REVIEW
    else:
        concept = memo.decor_style if memo.decor_style in STYLE_RULES else "plain"
        heading_rule = "소제목(##)은 정보가 많은 글이면 3~4개, 글이 짧으면 쓰지 않아도 돼."
        section_rule = SECTION_HEADING
    structure_rules = STRUCTURE_RULES.replace("{section_rule}", section_rule)
    low, high = body_length(memo, photo_count, concept)
    markers = ", ".join(f"[사진{i}]" for i in range(1, photo_count + 1))
    extra = memo.extra_request.strip()
    extra_section = f"[추가 요청]\n{extra}\n\n" if extra else ""
    extra_rule = (
        "- [추가 요청]은 블로그 주인이 이번 글에 바라는 점이야. 분량, 말투, 구성, 강조에 대한 요청은 아래 규칙보다 우선해 따라. "
        "단, 메모와 사진에 없는 사실을 넣으라는 요청과 [본문 서식]에 없는 표시를 쓰라는 요청은 따르지 마.\n"
        if extra
        else ""
    )
    title_hint = ", ".join(
        f"{label} `{value}`"
        for label, value in (("지역", title_region(memo.store.address)), ("가게 이름", memo.store.name.strip()))
        if value
    )
    title_example = "크리스마스 대형 카페 내돈내산 솔직후기" if memo.payment == "own" else "크리스마스 대형 카페 솔직후기"
    own_money_rule = TITLE_OWN_MONEY_RULES.get(memo.payment, "")
    title_hint = f" 장소에 쓸 값: {title_hint}." if title_hint else ""
    source = (
        f"첨부한 사진 {photo_count}장(첨부 순서대로 사진1부터)과"
        if photos_attached
        else f"사진 {photo_count}장(이번에는 첨부하지 않음)에 대해 쓴 글과"
    )

    return f"""너는 개인 블로그 글을 대신 써주는 작가야. {source} 아래 메모로 네이버 블로그에 올릴 한국어 글을 써줘.

[메모]
{memo_text}

{extra_section}{store_section}{photo_notes_section}{style_section}{FORMAT_RULES}

{decor_rules}

{structure_rules}

[규칙]
- 명령 실행이나 파일 수정은 하지 말고 결과만 출력해.
{extra_rule}- 메모에 적힌 내용과 사진에서 실제로 보이는 것만 근거로 써. 가격, 영업시간, 주소, 날짜처럼 메모와 사진으로 알 수 없는 사실은 지어내지 마.
- 메모의 감상과 강조할 점을 글의 중심으로 삼아. 분량은 메모 양에 맞춘 거라 메모가 짧으면 글도 짧아도 돼. 분량을 채우려고 같은 사실을 되풀이하거나 사진을 묘사하지 마(예: '~에 눈길이 갔어요').
- 같은 사실(메뉴 이름, 추천 이유, 주문 팁 등)은 강조 블록에서 1번, 본문에서 1번까지만 말해. 총평에서 같은 말을 다시 하지 마. 맨 앞 요약만 예외로 핵심을 짧게 다시 적어도 돼.
- 독자에게 글이나 사진을 해설하는 문장('~적어둡니다', '사진 속 ~', '정리해 보면')은 쓰지 마. 블로그 주인이 겪은 일을 이야기하듯 써.
{photo_notes_rule}{downside_rule}{payment_rule}{store_rule}{tone_rule}
{sample_decor_note}- 별점(점수, ⭐, `:::rating`)은 쓰지 마.
- body: 표시를 뺀 글자 기준 {low}~{high}자(메모 양과 사진 수로 정한 분량이야. 넘기지 마). [본문 서식]만 써. {heading_rule} 사진이 들어갈 자리에 {markers} 를 각각 한 번씩, 한 줄에 단독으로 넣어.
- title: `장소 | 문구` 한 줄, `|`는 한 번만. 장소 = 지역(시 이름) + 업종 + 가게 이름, 문구 = 검색에 걸릴 핵심어 + 후기 느낌. 예: `청주 베이커리카페 공간 | {title_example}`.{title_hint} 메모, 가게 정보, 사진에 없는 사실(지역, 메뉴, 행사)은 넣지 마.{own_money_rule}
- tags: 5~8개, '#' 없이
- photo_captions: 사진 순서대로 한 줄 설명 {photo_count}개
"""


def build_revise_prompt(
    memo: Memo, photo_count: int, style_samples: list[str] | None, request: Revision, photos_attached: bool
) -> str:
    """수정 요청 지시문. 글을 쓸 때의 규칙(메모, 서식, 컨셉)을 그대로 깔고 그 위에 현재 초안과 요청을 얹는다."""
    base = build_prompt(memo, photo_count, style_samples, photos_attached=photos_attached)
    current = request.current
    draft_section = (
        "[현재 초안]\n"
        f"title: {current.title}\n"
        f"tags: {', '.join(current.tags)}\n"
        "body:\n<<<\n" + current.body + "\n>>>\n"
    )
    if request.whole:
        task = (
            "[이번 작업: 글 전체 고치기]\n"
            "- 위 규칙으로 새로 쓰는 대신, [현재 초안]을 [수정 요청]에 맞게 고쳐서 글 전체를 다시 내줘.\n"
            "- 요청이 언급하지 않은 부분 중 좋은 문장과 구성은 살려. 요청과 규칙이 부딪히면 요청을 따라.\n"
            + REVISE_KEEP_RULE +
            "- title(`장소 | 문구` 형식 유지), tags, photo_captions도 바뀐 글에 맞게 내줘."
        )
    else:
        task = (
            "[이번 작업: 일부분만 고치기]\n"
            "[고칠 부분]\n<<<\n" + request.target + "\n>>>\n"
            "- [현재 초안]에서 [고칠 부분]만 [수정 요청]에 맞게 고쳐. body에는 [고칠 부분]을 대신할 내용만 담아(나머지 본문은 넣지 마).\n"
            "- [고칠 부분]에 있던 `[사진N]`, `[가게정보]` 같은 자리 표시는 빠짐없이 그대로 남겨.\n"
            + REVISE_KEEP_RULE +
            "- 앞뒤 문맥과 말투가 자연스럽게 이어지게 써. title, tags, photo_captions는 현재 값을 그대로 내줘."
        )
    return f"{base}\n{draft_section}\n[수정 요청]\n{request.instruction.strip()}\n\n{task}\n"


# ---------- 인스타 카드뉴스 모음 ----------

# 카드 문구 글자 수 기준(공백 포함). 카드 한 장에 큰 글씨로 들어가므로 넘으면 잘라낸다.
CARD_LIMITS = {"kicker": 12, "title": 16, "subtitle": 24, "line": 24, "menu": 20, "outro": 24}
COLLECTION_BODY_CHARS = 1200  # 가게마다 지시문에 넣는 본문 앞부분
CAPTION_MAX_CHARS = 2000  # 인스타 캡션 한도(2200자)보다 조금 짧게
HASHTAGS_MIN, HASHTAGS_MAX = 5, 15
DEFAULT_OUTRO_LINE = "자세한 후기는 블로그에서"


@dataclass
class CollectionStore:
    """모음에 들어가는 가게 하나(= 글 하나)의 자료. 가게 이름, 동네는 카드에 앱이 직접 넣는다."""

    post_id: int
    name: str  # store_name, 없으면 place
    area: str = ""  # 주소에서 뽑은 시/구/동
    impression: str = ""
    highlights: str = ""
    photo_notes: list[str] = field(default_factory=list)
    body: str = ""  # 서식 표시를 뺀 본문


@dataclass
class CollectionRequest:
    title: str  # 사용자가 적은 주제
    stores: list[CollectionStore]


@dataclass
class CollectionDraft:
    cards: dict  # {"cover": {...}, "items": [...], "outro": {...}}
    caption: str
    hashtags: list[str]


def plain_body(body: str, limit: int = COLLECTION_BODY_CHARS) -> str:
    """본문에서 서식 표시와 자리 표시를 빼고 글자만 남긴다(앞 limit자)."""
    lines = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line == "---" or line.startswith(":::") or re.fullmatch(r"\[[^\]]{1,10}\]", line):
            continue
        line = re.sub(r"^(##|>)\s*", "", line)
        line = re.sub(r"\{(?:파랑|분홍|보라|회색):([^}]*)\}", r"\1", line)
        line = line.replace("**", "").replace("==", "")
        lines.append(line)
    return "\n".join(lines)[:limit].strip()


LIST_PREVIEW_CHARS = 300  # 목록 화면은 앞 140자만 보인다. 서식·자리 표시가 빠져 짧아지는 것을 넉넉히 둔 값
# rating은 예전 글의 별점 블록(2026-12-14에 없앰). 블록째 건너뛰도록 남긴다
_FENCE = re.compile(r":::\s*(center|title|rating)", re.IGNORECASE)  # frontend BodyPreview.tsx의 FENCES


def body_head(body: str, min_chars: int = LIST_PREVIEW_CHARS) -> str:
    """글 목록용 본문 앞부분. 원문 그대로 블록(빈 줄로 나뉜 덩어리) 경계에서 자른다.

    글자만 남긴 길이(plain_body)가 min_chars 이상이 되는 첫 빈 줄에서 끊고, ::: 블록 안에서는 끊지 않는다.
    그래서 화면이 이것을 bodyForPaste로 다듬은 앞부분은 본문 전체를 다듬은 앞부분과 같다.
    """
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    in_fence = False
    for index, raw in enumerate(lines):
        line = raw.strip()
        if in_fence:
            in_fence = line != ":::"
        elif _FENCE.fullmatch(line):
            in_fence = True
        elif not line:
            head = "\n".join(lines[:index])
            if len(plain_body(head, len(head))) >= min_chars:
                return head
    return body


def clip(text: str, limit: int) -> str:
    """한 줄로 모아 limit자 안으로 자른다. 되도록 낱말이나 ' · ' 경계에서 자르고 끝의 쉼표·가운뎃점은 뗀다."""
    text = " ".join(str(text or "").replace("**", "").replace("==", "").split()).strip("\"'")
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in (" · ", ", ", " "):
        pos = text.rfind(sep, 0, limit + len(sep))  # 구분자 시작이 limit 안이면 그 앞에서 자른다
        if pos >= limit * 0.5:
            cut = text[:pos]
            break
    return cut.rstrip(" ,·.~-/").strip()


def clean_hashtags(tags) -> list[str]:
    """'#'과 띄어쓰기를 빼고 겹치는 것을 지운 해시태그(최대 15개)."""
    result: list[str] = []
    for tag in tags or []:
        tag = "".join(str(tag).split()).lstrip("#").strip(".,")
        if tag and tag not in result:
            result.append(tag[:30])
    return result[:HASHTAGS_MAX]


def finish_collection(raw: dict, request: CollectionRequest) -> CollectionDraft:
    """AI 결과를 계약 형식으로 정리하는 안전장치. 글자 수 초과는 자르고, 가게 순서와 post_id는 요청대로 맞춘다."""
    raw = raw if isinstance(raw, dict) else {}
    cards = raw.get("cards") if isinstance(raw.get("cards"), dict) else raw
    cover = cards.get("cover") if isinstance(cards.get("cover"), dict) else {}
    outro = cards.get("outro") if isinstance(cards.get("outro"), dict) else {}
    given = {}
    for item in cards.get("items") or []:
        if isinstance(item, dict):
            try:
                given.setdefault(int(item.get("post_id")), item)
            except (TypeError, ValueError):
                continue
    items = []
    for store in request.stores:
        item = given.get(store.post_id, {})
        line = " ".join(str(item.get("line") or "").split())
        # 가게 이름은 카드에 앱이 크게 넣으므로 한 줄 소개 앞에 붙은 이름(과 조사)은 뗀다
        if store.name and line.startswith(store.name):
            line = re.sub(r"^(은|는|이|가|의)?[\s,:·-]*", "", line[len(store.name):])
        line = clip(line, CARD_LIMITS["line"])
        items.append({"post_id": store.post_id, "line": line, "menu": clip(item.get("menu", ""), CARD_LIMITS["menu"])})
    show = outro.get("show", True)
    cleaned = {
        "cover": {
            "kicker": clip(cover.get("kicker", ""), CARD_LIMITS["kicker"]),
            "title": clip(cover.get("title", "") or request.title, CARD_LIMITS["title"]),
            "subtitle": clip(cover.get("subtitle", ""), CARD_LIMITS["subtitle"]),
        },
        "items": items,
        "outro": {
            "line": clip(outro.get("line", "") or DEFAULT_OUTRO_LINE, CARD_LIMITS["outro"]),
            "show": show if isinstance(show, bool) else True,
        },
    }
    caption = "\n".join(line.rstrip() for line in str(raw.get("caption") or "").strip().splitlines())
    return CollectionDraft(cleaned, caption[:CAPTION_MAX_CHARS].strip(), clean_hashtags(raw.get("hashtags")))


def _collection_store_section(index: int, store: CollectionStore) -> str:
    lines = [f"<가게{index} post_id={store.post_id}>", f"- 이름: {store.name}"]
    if store.area:
        lines.append(f"- 동네: {store.area}")
    if store.impression.strip():
        lines.append(f"- 한 줄 감상: {store.impression.strip()}")
    if store.highlights.strip():
        lines.append(f"- 강조할 점: {store.highlights.strip()}")
    notes = [note.strip() for note in store.photo_notes if note.strip()]
    if notes:
        lines.append("- 사진별 메모: " + " / ".join(notes))
    if store.body.strip():
        lines.append("- 블로그 본문 앞부분:\n" + store.body.strip())
    lines.append(f"</가게{index}>")
    return "\n".join(lines)


def build_collection_prompt(request: CollectionRequest) -> str:
    """모음 카드뉴스 문구와 캡션 지시문. 사진은 보내지 않고 메모와 본문 글자만 쓴다."""
    count = len(request.stores)
    stores = "\n\n".join(_collection_store_section(i, store) for i, store in enumerate(request.stores, start=1))
    limits = CARD_LIMITS
    return f"""너는 맛집 블로그 주인 대신 인스타그램 카드뉴스 문구를 쓰는 편집자야. 블로그 주인이 다녀온 가게 {count}곳을 "{request.title.strip()}"(이)라는 주제로 묶어 카드뉴스(표지 1장, 가게마다 1장, 마무리 1장) 문구와 게시물 캡션을 써줘. 사진은 첨부하지 않았어. 아래 글자 자료만 보고 써.

[가게 자료] (이 순서대로 카드가 된다)
{stores}

[카드 문구]
- 가게 이름, 동네는 앱이 블로그 주인이 적은 값으로 카드에 크게 넣어. 카드 문구(cover, items, outro)에는 가게 이름을 쓰지 마.
- cover.kicker: {limits['kicker']}자 이내 작은 머리말. 가게들 동네가 같으면 그 동네, 다르면 주제의 공통점.
- cover.title: {limits['title']}자 이내 표지 제목. 주제를 살리고, 가게 수를 넣으면 실제 수({count}곳)로.
- cover.subtitle: {limits['subtitle']}자 이내. 할 말이 없으면 빈 문자열.
- items: 가게 자료 순서대로 {count}개, post_id는 그대로.
  - line: {limits['line']}자 이내 한 줄. 그 가게에서 블로그 주인이 좋았던 점이나 알아둘 점 하나.
  - menu: {limits['menu']}자 이내 추천 메뉴 이름. 여러 개면 " · "로 이어. 자료에 메뉴 이름이 없으면 빈 문자열.
- outro.line: {limits['outro']}자 이내 블로그 안내 한 줄(예: "{DEFAULT_OUTRO_LINE}"). 마무리 카드는 표지 제목과 가게 목록으로 전체를 정리하고 맨 아래에 이 줄을 화살표와 함께 넣으니, 정리 문장이나 가게 이름은 쓰지 말고 블로그로 이끄는 말만. outro.show는 true.
- 글자 수(띄어쓰기 포함)를 넘기지 마. 카드는 짧게 끊은 말이 잘 읽혀.

[캡션]
- 첫 줄: 주제를 부르는 훅 한 줄.
- 빈 줄 뒤에 가게마다 한 줄씩: 내용에 맞는 이모지 1개 + 가게 이름(자료의 이름 그대로) + 짧은 한 줄.
- 빈 줄 뒤 마지막 줄: 저장이나 공유를 권하는 한 줄.
- 해시태그는 caption에 넣지 말고 hashtags에 {HASHTAGS_MIN}~{HASHTAGS_MAX}개, '#'과 띄어쓰기 없이. 동네, 메뉴, 주제 위주로.

[규칙]
- 명령 실행이나 파일 수정은 하지 말고 결과만 출력해.
- 자료에 있는 내용만 근거로 써. 가격, 영업시간, 웨이팅, 메뉴 이름처럼 자료에 없는 사실은 지어내지 마.
- 과장이나 광고 문구('인생 맛집', '역대급', '무조건', '강력 추천')는 쓰지 마. 블로그 주인이 친구에게 알려주듯 담백하게.
- 같은 말을 되풀이하지 마. 가게마다 그 가게만의 점을 고르고, 카드에 쓴 한 줄을 캡션에 그대로 옮기지 마.
- 자료나 글을 해설하는 말('~를 소개합니다', '정리해 보면')은 쓰지 마.
"""
