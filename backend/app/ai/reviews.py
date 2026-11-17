"""쇼핑몰 상품 후기 첨삭(docs/tasks/product-reviews.md). 사용자가 쓴 초안을 다듬기만 하고 새 경험을 지어내지 않는다."""

from dataclasses import dataclass, field

REVIEW_TEXT_MAX = 2000  # 등록용 본문 최대 글자 수(쇼핑몰 입력 칸에 넉넉히 들어가는 길이)
# 쿠팡 '한줄 요약' 칸이 최대 30자(2026-11-17 확인). 무신사도 같은 길이로 맞춘다
REVIEW_TITLE_MAX = 30
TRIAL_NOTICE = "본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다."

PLATFORM_NAMES = {"coupang": "쿠팡", "musinsa": "무신사"}

# answers(쇼핑몰 문항 답·빠른 체크)의 칸. 화면(/reviews/new)과 같은 이름을 쓴다.
# seller(판매자 만족도 up/down)는 쇼핑몰 문항에만 쓰고 본문에는 넣지 않는다(쿠팡은 본문이 상품 품질 중심)
ANSWER_LABELS = {
    "usage_period": "사용 기간",
    "checks": "빠른 체크",
    "size_fit": "사이즈 체감",
    "recommend_for": "추천 대상",
}
SELLER_VALUES = ("up", "down")


@dataclass
class BodyInfo:
    height_cm: int | None = None
    weight_kg: int | None = None
    usual_size: str = ""

    def lines(self) -> list[str]:
        out = []
        if self.height_cm:
            out.append(f"키 {self.height_cm}cm")
        if self.weight_kg:
            out.append(f"몸무게 {self.weight_kg}kg")
        if self.usual_size.strip():
            out.append(f"평소 사이즈 {self.usual_size.strip()}")
        return out


@dataclass
class ReviewRequest:
    platform: str
    kind: str
    draft: str
    product_name: str = ""
    option_text: str = ""
    rating: int | None = None
    answers: dict = field(default_factory=dict)
    photo_count: int = 0
    body: BodyInfo | None = None  # 무신사일 때만


@dataclass
class ReviewDraft:
    text: str
    title: str = ""


def answer_lines(answers: dict) -> list[str]:
    """answers를 사람이 읽는 줄로. 모르는 칸과 판매자 만족도는 넣지 않는다."""
    lines = []
    for key, label in ANSWER_LABELS.items():
        value = answers.get(key)
        if isinstance(value, list):
            value = ", ".join(str(item).strip() for item in value if str(item).strip())
        value = str(value or "").strip()
        if value:
            lines.append(f"- {label}: {value}")
    return lines


COMMON_RULES = """규칙
- 사용자가 초안·별점·문항 답에 적은 사실만 쓴다. 안 써 본 기능, 새 장점·단점, 수치(기간·크기·가격·횟수)를 지어내지 않는다. 초안에 없는 비교·추천 이유를 보태지 않는다.
- 맞춤법·띄어쓰기를 바로잡고 어색한 문장을 매끄럽게 다듬는다. 말투는 초안처럼 1인칭 구어체(~했어요/~해요)로 둔다.
- 광고 문구처럼 과장하지 않는다(최고, 강추, 인생템 같은 말은 초안에 있을 때만). 이모지·해시태그·특수 기호 장식은 쓰지 않는다.
- 별점과 내용의 온도가 어긋나 보이게 바꾸지 않는다.
- 초안이 짧으면 결과도 짧게 둔다. 내용을 늘리지 않는다."""

COUPANG_RULES = """쿠팡 후기 형식
- 본문은 상품 품질 중심이다. 배송·포장·판매자 응대 이야기는 본문에서 빼거나 한 문장으로 줄인다(판매자 만족도는 따로 고른다).
- 한 문단 2~3문장. 전체 {max_chars}자 이내, 보통 초안 길이의 1~1.5배.
- 초안에 있으면 이 순서로 정리한다: 산 이유나 사용 기간 → 좋은 점 → 아쉬운 점 → 이런 분께 추천. 없는 항목은 만들지 않는다.
- 사진이 {photos}장 붙는다. 사진 순서대로 볼 수 있게 짧은 문단으로 나누되 초안의 흐름대로 둔다. 사진을 묘사하지 않는다.
- 한줄 요약(title)은 {title_max}자 이하 한 문장. 초안의 핵심 사실로만."""

MUSINSA_RULES = """무신사 후기 형식
- 사이즈·착용감·색감 순서로 정리한다(초안에 있는 것만). 전체 {max_chars}자 이내.
- 체형 정보가 있으면 첫 문장에 자연스럽게 넣는다(예: 키 170cm, 몸무게 60kg에 M 사이즈를 샀어요). 옵션(색상·사이즈)은 상품 정보 그대로.
- 한줄 요약(title)은 {title_max}자 이하 한 문장."""


def build_review_prompt(request: ReviewRequest) -> str:
    platform = PLATFORM_NAMES.get(request.platform, request.platform)
    rules = (MUSINSA_RULES if request.platform == "musinsa" else COUPANG_RULES).format(
        max_chars=REVIEW_TEXT_MAX, photos=request.photo_count, title_max=REVIEW_TITLE_MAX
    )
    info = [f"- 쇼핑몰: {platform}"]
    if request.product_name.strip():
        info.append(f"- 상품: {request.product_name.strip()}")
    if request.option_text.strip():
        info.append(f"- 옵션: {request.option_text.strip()}")
    if request.rating:
        info.append(f"- 별점: {request.rating}/5")
    info += answer_lines(request.answers)
    if request.body and request.body.lines():
        info.append(f"- 체형: {', '.join(request.body.lines())}")
    trial = (
        "\n- 체험단(무상 제공) 상품이다. 무상 제공 문구는 앱이 끝에 붙이므로 본문에 쓰지 않는다."
        if request.kind == "trial" else ""
    )
    return f"""너는 쇼핑몰 상품 후기 첨삭자다. 아래 사용자의 초안을 {platform} 후기 칸에 그대로 붙여 넣을 수 있게 다듬어라.

상품과 문항 답
{chr(10).join(info)}

{COMMON_RULES}{trial}

{rules}

사용자 초안
<<<
{request.draft.strip()}
>>>

출력: text(다듬은 후기 본문, 문단 사이 빈 줄 하나), title(한줄 요약, {REVIEW_TITLE_MAX}자 이하)."""


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # 문장 끝에서 자른다
    end = max(cut.rfind("."), cut.rfind("요"), cut.rfind("다"), cut.rfind("\n"))
    return (cut[: end + 1] if end > limit * 0.6 else cut).strip()


def clip_title(title: str, limit: int = REVIEW_TITLE_MAX) -> str:
    """한줄 요약을 limit자 이하로. 넘치면 낱말 경계에서 자른다."""
    title = " ".join(title.split())
    if len(title) <= limit:
        return title
    cut = title[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > limit * 0.5 else cut).rstrip(" ,.")


def finish_review(raw: ReviewDraft, request: ReviewRequest) -> ReviewDraft:
    """AI 결과를 정리한다: 빈 줄 정리, 길이 제한, 한줄 요약 30자, 체험단이면 무상 제공 문구를 끝에 한 번만 붙인다."""
    paragraphs = [" ".join(part.split()) for part in raw.text.replace("\r\n", "\n").split("\n\n")]
    text = "\n\n".join(part for part in paragraphs if part)
    if not text:
        text = request.draft.strip()
    limit = REVIEW_TEXT_MAX
    if request.kind == "trial":
        limit -= len(TRIAL_NOTICE) + 2
        text = text.replace(TRIAL_NOTICE, "").strip()
    text = _clip(text, limit)
    if request.kind == "trial":
        text = f"{text}\n\n{TRIAL_NOTICE}"
    return ReviewDraft(text=text, title=clip_title(raw.title))
