"""쇼핑몰 상품 후기 첨삭(docs/tasks/product-reviews.md). 사용자가 쓴 초안을 다듬기만 하고 새 경험을 지어내지 않는다."""

from dataclasses import dataclass, field

REVIEW_TEXT_MAX = 2000  # 등록용 본문 최대 글자 수(쇼핑몰 입력 칸에 넉넉히 들어가는 길이)
# 본문 길이(공백 포함, 무상 제공 문구 제외). 2026-11-17 사용자 요청: 성의 있게 700자 이상, 블로그 후기 말투
REVIEW_TEXT_MIN = 700
REVIEW_TEXT_TARGET_MAX = 1200
# 말투·분량 샘플(2026-11-17 사용자 요청 '기존 리뷰 보면서 배워'): 이 상품의 다른 구매자 리뷰(peer_reviews, 본문 긴 것부터)
# → 없으면 작업 주인의 블로그 문체 샘플 → 둘 다 없으면 기본 블로그 후기 말투. 편당 앞부분만
STYLE_SAMPLE_COUNT = 5
STYLE_SAMPLE_CHARS = 800
STYLE_SOURCE_PEERS, STYLE_SOURCE_BLOG = "peers", "blog"

# 다른 구매자 리뷰에 자주 나오는 항목 찾기(짧은 초안 질문·지시문용). 항목 이름: 찾을 낱말들
PEER_TOPIC_WORDS = {
    "쿠션감": ("쿠션", "푹신", "폭신", "말랑"),
    "두께": ("두께", "두꺼", "얇"),
    "사이즈": ("사이즈", "치수", "작아", "커요", "크게", "작게", "정사이즈"),
    "냄새": ("냄새", "향기"),
    "착용감": ("착용감", "착화감", "편해", "편하", "불편"),
    "재질": ("재질", "소재", "촉감", "원단"),
    "마감": ("마감", "실밥", "바느질"),
    "색감": ("색감", "색상", "컬러"),
    "내구성": ("내구", "튼튼", "해지", "찢어", "오래"),
    "무게": ("무게", "가벼", "무거"),
    "가성비": ("가성비", "가격 대비", "저렴"),
    "세탁": ("세탁", "빨래"),
}
PEER_TOPICS_MAX = 3
# 쿠팡 '한줄 요약' 칸이 최대 30자(2026-11-17 확인). 무신사도 같은 길이로 맞춘다
REVIEW_TITLE_MAX = 30
TRIAL_NOTICE = "본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다."

# 무신사 체험단 후기(platform=musinsa, kind=trial, docs/tasks/musinsa-trial-review.md, 2026-11-27 실제 작성 화면 기준)
# '어떤 점이 좋았나요?' 칸: 200자 이상 500자까지(무상 제공 문구 포함). 한줄 요약 칸은 없다
MUSINSA_TRIAL_NOTICE = "체험단으로 제품을 제공받아 작성했어요."
MUSINSA_TRIAL_TEXT_MIN = 200
MUSINSA_TRIAL_TEXT_MAX = 500
MUSINSA_TRIAL_TARGET = (300, 450)
# 만족도 기본 질문(의류). step 1 = 왼쪽 끝 ~ 5 = 오른쪽 끝(무신사 동그라미 순서). 상품 종류마다 다를 수 있다
MUSINSA_SURVEY_DEFAULT = (
    {"key": "fit", "question": "착용감은 어땠나요?", "left": "매우 편함", "right": "매우 불편"},
    {"key": "quality", "question": "상품의 품질이나 마감 상태는 어떤가요?", "left": "매우 좋음", "right": "매우 나쁨"},
)
TIP_MAX = 500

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
    style_samples: list[str] = field(default_factory=list)  # 말투·분량 샘플(앞부분만)
    style_source: str = ""  # peers(다른 구매자 리뷰) / blog(블로그 문체 샘플) / 빈 값(기본 말투)
    peer_topics: list[str] = field(default_factory=list)  # 다른 구매자 리뷰에 자주 나오는 항목
    product_info: str = ""  # 상품 페이지에서 읽은 판매자 설명 요약(DB 0028, 연결기가 채움). 빈 값이면 넣지 않는다
    short_result: str = ""  # 직전 첨삭이 너무 짧았을 때 그 결과(워커가 한 번만 보강을 요청)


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


FACT_RULES = """사실 규칙(가장 중요)
- 쓸 수 있는 경험·느낌은 위 '2. 사용자 입력'(문항 답과 사용자 초안)에 있는 것뿐이다. 이 사실을 풀어 쓰고 서로 연결하는 것은 좋다.
  예: 평발·발 통증이 초안에 있으면 → 산 계기로, 사용 기간 1주 → '일주일 써 보니', 빠른 체크 '설명과 같아요' → '상세 설명에 적힌 그대로였어요', 추천 대상 → 마지막 추천 문단.
- 사용자가 말하지 않은 상품 성능·느낌·수치·사건은 만들지 않는다(예: 쿠션이 폭신하다, 통증이 사라졌다, 몇 시간 걸어도 괜찮다, 배송이 빨랐다, 가격, 횟수). 안 써 본 기능, 새 장점·단점, 다른 상품과의 비교도 보태지 않는다.
- 별점과 내용의 온도가 어긋나지 않게 한다. 광고 문구처럼 과장하지 않는다(최고, 강추, 인생템은 초안에 있을 때만)."""

VOICE_RULES = """말투와 구성
- 블로그 후기처럼 1인칭 해요체(~했어요/~더라고요/~거든요)로, 친구에게 이야기하듯 쓴다. 맞춤법·띄어쓰기는 바로잡는다.
- 문단을 이 흐름으로 나눈다(사실이 없는 문단은 통째로 생략): 산 계기 → 처음 받았을 때 → 써 보면서 느낀 점 → 좋은 점 → 아쉬운 점 → 이런 분께 추천.
- 감정 표현과 짧은 맞장구 문장(예: '솔직히 반신반의했어요.', '이건 진짜 마음에 들었어요.')을 섞되, 그 감정도 초안의 사실에 기대야 한다.
- 이모지는 0~3개만, 문단 끝에 가끔. 해시태그·특수 기호 장식은 쓰지 않는다.
- 문단 사이에는 빈 줄 하나."""

COMMON_RULES = FACT_RULES + "\n\n" + VOICE_RULES

LENGTH_RULES = """길이
- 본문은 공백 포함 {min_chars}자 이상, {target_max}자 안팎(최대 {max_chars}자). 짧은 초안이면 사실 하나하나를 구체적인 문장으로 풀고, 각 문단에 그 사실을 겪은 맥락(언제, 왜, 어떤 상황에서)을 사용자가 적은 범위 안에서 붙인다.
- 그래도 사실이 모자라면 없는 내용이나 '누구에게나 좋을 것 같아요' 같은 뻔한 일반 감상으로 채우지 말고 짧게 끝낸다(앱이 사용자에게 더 적어 달라고 묻는다)."""

# 상품 정보(판매자 설명)를 쓰는 법(2026-11-17 사용자 결정: 상품 정보 → 사용자 입력 → 쓴다)
PRODUCT_INFO_MAX = 1800
PRODUCT_INFO_RULES = """상품 정보 쓰는 법
- '1. 상품 정보'의 판매자 설명은 상품을 바르게 부르고(상품명·구성·소재 이름), 사용자 입력과 이어 주는 데만 쓴다.
  예: 사용자가 평발인데 잘 맞았다고 했으면 → '설명에 아치형 깔창이라고 되어 있는데 평발인 저한테 잘 맞았어요'.
- 사용자 입력과 이어지지 않는 특징은 쓰지 않는다. 판매자가 내세운 효과·수치(예: 충격 흡수, 통증 완화, 몇 % 향상)를 사용자가 겪은 것처럼 쓰지 않는다.
- 판매자 문구를 그대로 옮기지 않고, 광고처럼 특징을 나열하지 않는다."""

BLOG_SAMPLE_RULES = """3. 말투 샘플
아래는 이 사용자가 직접 쓴 블로그 글 앞부분이다. 말투·어미·문단 길이·이모지 쓰는 습관·글의 흐름만 배운다.
샘플 속 장소·상품·사람·사건·수치 같은 사실은 이번 후기와 상관없으므로 옮기지 않는다. 길이는 아래 '길이' 규칙을 따른다.
{samples}"""

PEER_SAMPLE_RULES = """3. 다른 구매자 리뷰(참고만)
아래는 같은 상품에 다른 구매자들이 쓴 리뷰다. 여기서는 세 가지만 참고한다: 말투·문단 길이·흐름, 그리고 사람들이 많이 이야기하는 항목(무엇을 다루는지).
- 문장이나 표현을 그대로 옮기지 않는다.
- 다른 사람의 경험·느낌·수치·효과(예: '통증이 줄었다', '한 달째 쓰는 중', '냄새가 없다')를 이 사용자 것처럼 쓰지 않는다. 이 사용자가 초안에서 말하지 않은 항목은 다루지 않는다.
- 별점이나 평가를 다른 구매자에 맞추지 않는다. 길이는 아래 '길이' 규칙을 따른다.
- 리뷰 머리의 '옵션'이 이 사용자의 옵션('1. 상품 정보'의 옵션)과 다르면, 기종·색·사이즈·구성처럼 옵션마다 다른 이야기는 참고하지 않는다(말투·흐름만 본다).
{topics}{samples}"""

RETRY_RULES = """보강 요청
직전 결과가 {length}자로 너무 짧았다. 위 사실 규칙을 지키면서 {min_chars}자 이상이 되게 다시 써라. 각 사실을 더 구체적인 문장과 맥락으로 풀고, 생략했던 흐름 문단(산 계기, 처음 받았을 때, 추천)을 사실이 있는 만큼 살린다.
직전 결과:
<<<
{previous}
>>>"""

COUPANG_RULES = """쿠팡 후기 형식
- 본문은 상품 품질 중심이다. 배송·포장·판매자 응대 이야기는 본문에서 빼거나 한 문장으로 줄인다(판매자 만족도는 따로 고른다).
- 한 문단 2~4문장.
{photo_line}- 한줄 요약(title)은 {title_max}자 이하 한 문장. 초안의 핵심 사실로만."""

MUSINSA_RULES = """무신사 후기 형식
- 써 보면서 느낀 점은 사이즈·착용감·색감 순서로(초안에 있는 것만).
- 체형 정보가 있으면 처음 받았을 때 문단에 자연스럽게 넣는다(예: 키 170cm, 몸무게 60kg에 M 사이즈를 샀어요). 옵션(색상·사이즈)은 상품 정보 그대로.
- 한줄 요약(title)은 {title_max}자 이하 한 문장."""


MUSINSA_TRIAL_RULES = """무신사 체험단 후기 형식(무신사 '체험단 후기 작성' 화면의 '어떤 점이 좋았나요?' 칸에 그대로 붙인다)
- 길이: 공백 포함 {min_chars}자 이상 {max_chars}자 이하(앱이 끝에 붙이는 무상 제공 문구 {notice_len}자 포함). 본문은 {target_min}~{target_max}자를 목표로 한다. {max_chars}자를 넘으면 앱이 문장 끝에서 잘라 버린다.
- 구성(사실이 없는 문단은 생략, 2~4문단, 한 문단 2~3문장):
  1) 좋았던 점: 무신사 질문이 '어떤 점이 좋았나요?'이므로 좋았던 점으로 시작한다.
  2) 써 보니: 착용감·품질·사이즈 이야기. 위 '만족도'에서 고른 칸과 어긋나지 않게 쓴다(예: 착용감을 '매우 불편' 쪽으로 골랐으면 편하다고 쓰지 않는다).
  3) 나만의 팁: {tip_line}
  4) 한 줄 추천으로 끝낸다(추천 대상이 있으면 그 사람에게).
- 한줄 요약(title)은 만들지 않는다(무신사 체험단 화면에 그 칸이 없다). title은 빈 값.
- 사진 이야기·사진 묘사는 쓰지 않는다(사진은 사용자가 무신사에 직접 붙인다).
- 후기 도용 금지: 무신사는 후기 도용을 적발하면 1년 커뮤니티 차단·적립금 중단이다. 다른 구매자 리뷰나 상품 설명의 문장·표현을 절대 옮기지 말고, 이 사용자의 말로만 쓴다."""

MUSINSA_TRIAL_RETRY = """보강 요청
직전 결과가 {length}자로 너무 짧았다(무신사는 {min_chars}자 이상이어야 등록된다). 위 사실 규칙을 지키면서 본문을 {target_min}자 안팎으로 다시 써라. 사용자가 적은 사실(만족도, 빠른 체크, 팁, 초안)을 하나씩 구체적인 문장으로 푼다.
직전 결과:
<<<
{previous}
>>>"""


def is_musinsa_trial(platform: str, kind: str) -> bool:
    return platform == "musinsa" and kind == "trial"


def notice_for(platform: str, kind: str) -> str:
    """끝에 붙이는 무상 제공 문구. 체험단이 아니면 빈 값."""
    if kind != "trial":
        return ""
    return MUSINSA_TRIAL_NOTICE if platform == "musinsa" else TRIAL_NOTICE


def step_meaning(item: dict) -> str:
    """만족도 한 줄의 고른 칸을 말로. 1 = 왼쪽 끝(left) ~ 5 = 오른쪽 끝(right). 안 골랐으면 빈 값."""
    step = item.get("step")
    if not isinstance(step, int) or not 1 <= step <= 5:
        return ""
    left, right = str(item.get("left") or "").strip(), str(item.get("right") or "").strip()
    meaning = {
        1: f"'{left}'(왼쪽 끝, 아주 좋음)",
        2: f"'{left}' 쪽(좋은 편)",
        3: "가운데(보통)",
        4: f"'{right}' 쪽(아쉬운 편)",
        5: f"'{right}'(오른쪽 끝, 아주 나쁨)",
    }[step]
    return f"5칸 중 왼쪽에서 {step}번째 → {meaning}"


def survey_lines(answers: dict) -> list[str]:
    """무신사 만족도 질문과 고른 칸(지시문용). 고르지 않은 질문은 뺀다."""
    lines = []
    for item in answers.get("survey") or []:
        if not isinstance(item, dict):
            continue
        meaning = step_meaning(item)
        question = str(item.get("question") or "").strip()
        if question and meaning:
            lines.append(f"  - {question} {meaning}")
    return lines


def style_sample_texts(samples: list[str]) -> list[str]:
    """샘플을 앞 STYLE_SAMPLE_CHARS자로(무상 제공 문구는 빼고, 문단은 살려서), 최대 STYLE_SAMPLE_COUNT편."""
    out = []
    for text in samples:
        text = text.replace(TRIAL_NOTICE, "").replace(MUSINSA_TRIAL_NOTICE, "").strip()
        if text:
            out.append(text[:STYLE_SAMPLE_CHARS].strip())
    return out[:STYLE_SAMPLE_COUNT]


def peer_topics(texts: list[str], limit: int = PEER_TOPICS_MAX) -> list[str]:
    """다른 구매자 리뷰에서 많이 나온 항목(리뷰 수 기준, 2편 이상이면 1편에만 나온 것은 뺌)."""
    counts = []
    for topic, words in PEER_TOPIC_WORDS.items():
        n = sum(1 for text in texts if any(word in text for word in words))
        if n:
            counts.append((n, topic))
    floor = 2 if len(texts) >= 2 else 1
    counts.sort(key=lambda item: -item[0])  # 같은 수면 PEER_TOPIC_WORDS 순서
    return [topic for n, topic in counts if n >= floor][:limit]


def body_length(text: str) -> int:
    """본문 길이(공백 포함, 무상 제공 문구 제외)."""
    return len(text.replace(TRIAL_NOTICE, "").replace(MUSINSA_TRIAL_NOTICE, "").strip())


def musinsa_trial_length(text: str) -> int:
    """무신사 체험단 칸에 들어가는 글자 수(공백·줄바꿈·무상 제공 문구 포함, 앞뒤 공백 제외)."""
    return len(text.strip())


def is_short(text: str, request: "ReviewRequest | None" = None) -> bool:
    if request is not None and is_musinsa_trial(request.platform, request.kind):
        return musinsa_trial_length(text) < MUSINSA_TRIAL_TEXT_MIN
    return body_length(text) < REVIEW_TEXT_MIN


def review_length(text: str, request: "ReviewRequest") -> int:
    """화면·워커가 비교하는 길이. 무신사 체험단은 칸에 들어가는 글자 수, 그 밖에는 문구를 뺀 본문 길이."""
    if is_musinsa_trial(request.platform, request.kind):
        return musinsa_trial_length(text)
    return body_length(text)


def _style_block(request: ReviewRequest, peer_rules: str = "") -> str:
    samples = style_sample_texts(request.style_samples)
    joined = "\n".join(f"[샘플 {i}]\n{s}" for i, s in enumerate(samples, 1))
    if not samples:
        return ""
    if request.style_source == STYLE_SOURCE_PEERS:
        topics = (f"자주 나오는 항목: {', '.join(request.peer_topics)}\n" if request.peer_topics else "")
        return "\n\n" + PEER_SAMPLE_RULES.format(topics=topics + peer_rules, samples=joined)
    return "\n\n" + BLOG_SAMPLE_RULES.format(samples=joined)


def _product_lines(request: ReviewRequest, platform: str) -> tuple[list[str], str]:
    product = [f"- 쇼핑몰: {platform}"]
    if request.product_name.strip():
        product.append(f"- 상품: {request.product_name.strip()}")
    if request.option_text.strip():
        product.append(f"- 옵션: {request.option_text.strip()}")
    product_info = _clip(request.product_info, PRODUCT_INFO_MAX) if request.product_info.strip() else ""
    if product_info:
        product.append(f"- 상품 페이지의 판매자 설명(요약, 참고만):\n<<<\n{product_info}\n>>>")
    return product, product_info


def build_musinsa_trial_prompt(request: ReviewRequest) -> str:
    """무신사 체험단 후기 첨삭 지시문(docs/tasks/musinsa-trial-review.md '후기 담당' 2)."""
    product, product_info = _product_lines(request, "무신사")
    product.append("- 무신사 체험단(무상 제공) 상품이다. 무상 제공 문구는 앱이 끝에 붙이므로 본문에 쓰지 않는다.")
    answers = request.answers or {}
    user = []
    if request.rating:
        user.append(f"- 별점: {request.rating}/5")
    survey = survey_lines(answers)
    if survey:
        user.append("- 만족도(무신사 질문, 사용자가 고른 칸):")
        user += survey
    user += answer_lines(answers)
    tip = str(answers.get("tip") or "").strip()
    if tip:
        user.append(f"- 나만의 팁(체험단 필수 미션): {tip}")
    if request.body and request.body.lines():
        user.append(f"- 체형: {', '.join(request.body.lines())}")
    user_lines = "".join(line + "\n" for line in user)
    style = _style_block(request, "- 무신사는 후기 도용을 제재한다. 아래 리뷰의 문장·표현은 한 구절도 옮기지 않는다.\n")
    retry = (
        "\n\n" + MUSINSA_TRIAL_RETRY.format(
            length=musinsa_trial_length(request.short_result), min_chars=MUSINSA_TRIAL_TEXT_MIN,
            target_min=MUSINSA_TRIAL_TARGET[0], previous=request.short_result.strip())
        if request.short_result.strip() else ""
    )
    rules = MUSINSA_TRIAL_RULES.format(
        min_chars=MUSINSA_TRIAL_TEXT_MIN, max_chars=MUSINSA_TRIAL_TEXT_MAX, notice_len=len(MUSINSA_TRIAL_NOTICE),
        target_min=MUSINSA_TRIAL_TARGET[0], target_max=MUSINSA_TRIAL_TARGET[1],
        tip_line=("위 '나만의 팁'을 한 문단으로 풀어 쓴다(팁 내용을 바꾸거나 보태지 않는다)." if tip
                  else "사용자가 팁을 적지 않았으므로 팁 문단은 쓰지 않는다(팁을 지어내지 않는다)."),
    )
    body_rule = ("\n- 체형 정보가 있으면 써 보니 문단에 한 번만 짧게 넣는다(예: 키 170cm, 평소 M인데 110이 맞았어요). 옵션은 상품 정보 그대로."
                 if request.body and request.body.lines() else "")
    info_rules = f"\n\n{PRODUCT_INFO_RULES}" if product_info else ""
    return f"""너는 무신사 체험단 후기를 다듬는 첨삭자다. 아래 사용자의 초안을 무신사 '체험단 후기 작성' 화면에 그대로 붙여 넣을 수 있는 짧은 후기로 만들어라.
먼저 상품 정보로 무슨 상품인지 알고, 그다음 사용자 입력으로 사용자가 겪은 것을 읽은 뒤, 아래 규칙에 맞춰 쓴다.

1. 상품 정보
{chr(10).join(product)}

2. 사용자 입력
{user_lines}사용자 초안
<<<
{request.draft.strip()}
>>>{style}

{FACT_RULES}
- 만족도 단계 뜻: 1 아주 좋음/편함, 2 좋은 편, 3 보통, 4 아쉬운 편, 5 아주 나쁨/불편(위 '만족도'에 질문마다 풀어 두었다).

말투
- 1인칭 해요체(~했어요/~더라고요)로 담백하게. 맞춤법·띄어쓰기는 바로잡는다. 이모지·해시태그·특수 기호 장식은 쓰지 않는다.
- 문단 사이에는 빈 줄 하나.{body_rule}{info_rules}

{rules}{retry}

출력: text(후기 본문, 문단 사이 빈 줄 하나, 무상 제공 문구 없이 {MUSINSA_TRIAL_TARGET[0]}~{MUSINSA_TRIAL_TARGET[1]}자), title(빈 값)."""


def build_review_prompt(request: ReviewRequest) -> str:
    if is_musinsa_trial(request.platform, request.kind):
        return build_musinsa_trial_prompt(request)
    platform = PLATFORM_NAMES.get(request.platform, request.platform)
    rules = (MUSINSA_RULES if request.platform == "musinsa" else COUPANG_RULES).format(
        photo_line=f"- 사진이 {request.photo_count}장 붙는다. 사진을 묘사하지 않는다.\n" if request.photo_count else "",
        title_max=REVIEW_TITLE_MAX,
    )
    length = LENGTH_RULES.format(min_chars=REVIEW_TEXT_MIN, target_max=REVIEW_TEXT_TARGET_MAX, max_chars=REVIEW_TEXT_MAX)
    samples = style_sample_texts(request.style_samples)
    joined = "\n".join(f"[샘플 {i}]\n{s}" for i, s in enumerate(samples, 1))
    if not samples:
        style = ""
    elif request.style_source == STYLE_SOURCE_PEERS:
        topics = (f"자주 나오는 항목: {', '.join(request.peer_topics)}\n" if request.peer_topics else "")
        style = "\n\n" + PEER_SAMPLE_RULES.format(topics=topics, samples=joined)
    else:
        style = "\n\n" + BLOG_SAMPLE_RULES.format(samples=joined)
    retry = (
        "\n\n" + RETRY_RULES.format(length=body_length(request.short_result), min_chars=REVIEW_TEXT_MIN,
                                     previous=request.short_result.strip())
        if request.short_result.strip() else ""
    )
    # 읽는 순서(2026-11-17 사용자 결정): 1. 상품 정보 → 2. 사용자 입력 → 3. 다른 구매자 리뷰(말투 참고)
    product = [f"- 쇼핑몰: {platform}"]
    if request.product_name.strip():
        product.append(f"- 상품: {request.product_name.strip()}")
    if request.option_text.strip():
        product.append(f"- 옵션: {request.option_text.strip()}")
    product_info = _clip(request.product_info, PRODUCT_INFO_MAX) if request.product_info.strip() else ""
    if product_info:
        product.append(f"- 상품 페이지의 판매자 설명(요약, 참고만):\n<<<\n{product_info}\n>>>")
    user = []
    if request.rating:
        user.append(f"- 별점: {request.rating}/5")
    user += answer_lines(request.answers)
    if request.body and request.body.lines():
        user.append(f"- 체형: {', '.join(request.body.lines())}")
    if request.photo_count:
        user.append(f"- 사진: {request.photo_count}장")
    user_lines = "".join(line + "\n" for line in user)
    trial = (
        "\n- 체험단(무상 제공) 상품이다. 무상 제공 문구는 앱이 끝에 붙이므로 본문에 쓰지 않는다."
        if request.kind == "trial" else ""
    )
    info_rules = f"\n\n{PRODUCT_INFO_RULES}" if product_info else ""
    return f"""너는 쇼핑몰 상품 후기를 블로그 후기처럼 정성껏 다시 써 주는 첨삭자다. 아래 사용자의 초안을 {platform} 후기 칸에 그대로 붙여 넣을 수 있는 글로 만들어라.
먼저 상품 정보로 무슨 상품인지 알고, 그다음 사용자 입력으로 사용자가 겪은 것을 읽은 뒤, 아래 규칙에 맞춰 쓴다.

1. 상품 정보
{chr(10).join(product)}

2. 사용자 입력
{user_lines}사용자 초안
<<<
{request.draft.strip()}
>>>{style}

{COMMON_RULES}{trial}{info_rules}

{length}

{rules}{retry}

출력: text(후기 본문, 문단 사이 빈 줄 하나, {REVIEW_TEXT_MIN}자 이상), title(한줄 요약, {REVIEW_TITLE_MAX}자 이하)."""


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # 문장 끝에서 자른다
    end = max(cut.rfind("."), cut.rfind("요"), cut.rfind("다"), cut.rfind("\n"))
    return (cut[: end + 1] if end > limit * 0.6 else cut).strip()


SENTENCE_ENDS = ".!?…~"


def clip_sentences(text: str, limit: int) -> str:
    """limit자 이하로 문장 끝에서 자른다(마침표·물음표·느낌표 뒤, 또는 '요'·'다' 뒤 공백/줄바꿈). 문단(빈 줄)은 살린다.
    끊을 곳이 너무 앞(절반 미만)이면 글자 수로 자른다."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    best = -1
    for i, ch in enumerate(cut):
        nxt = text[i + 1] if i + 1 < len(text) else " "
        if ch in SENTENCE_ENDS and (nxt.isspace() or nxt in SENTENCE_ENDS or nxt in "\"')"):
            best = i
        elif ch in "요다" and nxt.isspace():
            best = i
    if best >= limit * 0.5:
        return cut[: best + 1].rstrip()
    return cut.rstrip()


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
    if is_musinsa_trial(request.platform, request.kind):
        # 무신사 체험단: 500자 칸(문구 포함), 한줄 요약 없음, 짧은 문구. 예전 긴 문구가 섞여 있으면 바꿔 끼운다
        text = text.replace(TRIAL_NOTICE, "").replace(MUSINSA_TRIAL_NOTICE, "").strip()
        text = clip_sentences(text, MUSINSA_TRIAL_TEXT_MAX - len(MUSINSA_TRIAL_NOTICE) - 2)
        return ReviewDraft(text=f"{text}\n\n{MUSINSA_TRIAL_NOTICE}" if text else MUSINSA_TRIAL_NOTICE, title="")
    limit = REVIEW_TEXT_MAX
    if request.kind == "trial":
        limit -= len(TRIAL_NOTICE) + 2
        text = text.replace(TRIAL_NOTICE, "").strip()
    text = _clip(text, limit)
    if request.kind == "trial":
        text = f"{text}\n\n{TRIAL_NOTICE}"
    return ReviewDraft(text=text, title=clip_title(raw.title))
