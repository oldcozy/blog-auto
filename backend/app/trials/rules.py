"""체험단 규칙: 종류 추정, 옵션 정하기, 분류(docs/tasks/trials-2.md).

AI를 쓰지 않는 단순 규칙이다. 결과는 DB에 저장하지 않고 목록을 읽을 때마다 계산한다(annotate).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session

from app import models
from app.trials import settings as trial_settings
from app.trials.schemas import CATEGORY_VALUES, TrialOut, TrialRules, days_left

TOP, BOTTOM, SHOES, OUTER, BAG, ACC, BEAUTY, ETC = CATEGORY_VALUES
CATEGORIES = CATEGORY_VALUES

CATEGORY_LABELS = {
    TOP: "상의", BOTTOM: "하의", SHOES: "신발", OUTER: "아우터",
    BAG: "가방", ACC: "잡화", BEAUTY: "뷰티", ETC: "기타",
}

# 종류 추정 키워드(소문자로 비교). 제목에서 가장 뒤에 나온 키워드의 종류를 고른다
# (한국어 상품명은 끝에 오는 말이 종류인 경우가 많다: "니트 비니" → 잡화, "데님 자켓" → 아우터).
# 끝 위치가 같으면 긴 키워드가 이긴다("백팩"의 "팩", "반지갑"의 "반지").
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    TOP: (
        "티셔츠", "반팔티", "긴팔티", "니트", "셔츠", "맨투맨", "후드", "후디", "가디건", "카디건", "스웨터",
        "스웨트셔츠", "블라우스", "탑", "나시", "슬리브리스", "폴로", "원피스", "t-shirt", "shirt",
        "hoodie", "knit", "sweater", "cardigan",
    ),
    OUTER: (
        "자켓", "재킷", "코트", "패딩", "점퍼", "블루종", "바람막이", "아노락", "베스트", "조끼", "집업",
        "파카", "야상", "jacket", "coat", "padding", "parka",
    ),
    BOTTOM: (
        "팬츠", "바지", "데님", "청바지", "슬랙스", "스커트", "치마", "쇼츠", "반바지", "레깅스", "조거",
        "pants", "jeans", "denim", "slacks", "skirt", "shorts",
    ),
    SHOES: (
        "스니커즈", "운동화", "신발", "부츠", "로퍼", "샌들", "슬리퍼", "슈즈", "구두", "러닝화", "뮬",
        "플립플랍", "sneakers", "shoes", "boots", "loafer", "sandal", "slipper",
    ),
    BAG: (
        "가방", "백팩", "토트", "크로스백", "숄더백", "에코백", "클러치", "파우치", "더플백", "메신저백",
        "bag", "backpack",
    ),
    ACC: (
        "모자", "볼캡", "비니", "버킷햇", "양말", "삭스", "지갑", "벨트", "머플러", "목도리", "장갑", "스카프",
        "넥타이", "선글라스", "안경", "시계", "목걸이", "반지", "귀걸이", "팔찌", "키링", "헤어밴드", "우산",
        "socks", "wallet", "belt", "beanie",
    ),
    BEAUTY: (
        "화장품", "크림", "세럼", "에센스", "앰플", "토너", "스킨", "로션", "향수", "퍼퓸", "샴푸", "린스",
        "컨디셔너", "트리트먼트", "바디워시", "클렌징", "클렌저", "선크림", "선스틱", "립밤", "립스틱", "틴트",
        "쿠션", "파운데이션", "마스크팩", "시트팩", "핸드크림", "데오드란트", "perfume", "serum", "cream",
        "shampoo",
    ),
}

# 사이즈 규칙을 쓰는 종류와 그 규칙 키(아우터는 상의 사이즈)
SIZE_RULE_KEY = {TOP: "top", OUTER: "top", BOTTOM: "bottom", SHOES: "shoes"}
SIZE_RULE_LABELS = {"top": "상의", "bottom": "하의", "shoes": "신발"}

NO_COLOR_TEXT = "옵션이 하나면 그대로, 여러 개면 확인 필요"
UNKNOWN_TEXT = "옵션 확인 필요"

RECOMMEND, CHECK, EXCLUDE = "recommend", "check", "exclude"


class _TrialLike(Protocol):
    title: str
    brand: str
    options: str
    apply_end: object


def _find_category(text: str) -> str:
    text = (text or "").lower()
    best: tuple[int, int] | None = None  # (끝 위치, 키워드 길이)
    found = ETC
    for category, keywords in CATEGORY_KEYWORDS.items():
        for keyword in keywords:
            start = text.rfind(keyword)
            if start < 0:
                continue
            rank = (start + len(keyword), len(keyword))
            if best is None or rank > best:
                best, found = rank, category
    return found


def classify_category(title: str, brand: str = "") -> str:
    """제목 키워드로 종류를 추정한다. 제목으로 모르면 브랜드 이름으로, 그래도 모르면 etc."""
    category = _find_category(title)
    return category if category != ETC else _find_category(brand)


def _priority(prefix: str, items: Sequence[str]) -> str:
    return f"{prefix} " + ", 없으면 ".join(items)


@dataclass
class Plan:
    text: str
    needs_check: bool
    why: str = ""  # needs_check일 때 이유("종류를 알 수 없음" 등)


def _has_option_rules(rules: TrialRules) -> bool:
    sizes = rules.sizes
    return bool(sizes.top or sizes.bottom or sizes.shoes or rules.colors)


def make_plan(trial: _TrialLike, rules: TrialRules, default_options: str = "", category: str | None = None) -> Plan:
    """고를 옵션 문구. 직접 적은 옵션 > 규칙 > (규칙이 하나도 없을 때만) 기본 옵션.

    페이지에 처음 선택된 옵션을 그대로 고르라는 문구는 쓰지 않는다(원치 않는 사이즈로 신청될 수 있다).
    """
    own = " ".join((trial.options or "").split())
    if own:
        return Plan(own, False)
    default_options = " ".join((default_options or "").split())
    if default_options and not _has_option_rules(rules):
        return Plan(default_options, False)

    category = category or classify_category(trial.title, trial.brand)
    color = _priority("색상", rules.colors) if rules.colors else ""
    size_key = SIZE_RULE_KEY.get(category)
    if size_key:
        sizes = getattr(rules.sizes, size_key)
        if not sizes:
            text = " / ".join(part for part in ("사이즈 확인 필요", color) if part)
            return Plan(text, True, f"{SIZE_RULE_LABELS[size_key]} 사이즈 규칙이 없음")
        return Plan(" / ".join(part for part in (_priority("사이즈", sizes), color) if part), False)
    if category == ETC:
        return Plan(" / ".join(part for part in (UNKNOWN_TEXT, color) if part), True, "종류를 알 수 없음")
    return Plan(color or NO_COLOR_TEXT, False)


def plan_option(trial: _TrialLike, rules: TrialRules, default_options: str = "") -> tuple[str, bool]:
    """(고를 옵션 문구, 확인 필요인지)."""
    plan = make_plan(trial, rules, default_options)
    return plan.text, plan.needs_check


def _norm(text: str) -> str:
    return "".join((text or "").split()).casefold()


def _first_keyword(text: str, keywords: Iterable[str]) -> str | None:
    target = _norm(text)
    return next((keyword for keyword in keywords if _norm(keyword) and _norm(keyword) in target), None)


def _first_brand(trial: _TrialLike, brands: Iterable[str]) -> str | None:
    """브랜드 칸이 같거나, 브랜드를 못 읽어 제목에 섞여 들어온 경우 제목에 브랜드 이름이 있으면 맞음."""
    brand, title = _norm(trial.brand), _norm(trial.title)
    for name in brands:
        key = _norm(name)
        if key and (key == brand or key in title):
            return name
    return None


def judge(
    trial: _TrialLike, rules: TrialRules, default_options: str = "", category: str | None = None,
    plan: Plan | None = None,
) -> tuple[str, str]:
    category = category or classify_category(trial.title, trial.brand)
    text = f"{trial.title} {trial.brand}"
    if keyword := _first_keyword(text, rules.exclude_keywords):
        return EXCLUDE, f"제외 키워드: {keyword}"
    if brand := _first_brand(trial, rules.exclude_brands):
        return EXCLUDE, f"제외 브랜드: {brand}"
    if category in rules.exclude_categories:
        return EXCLUDE, f"제외 종류: {CATEGORY_LABELS[category]}"
    left = days_left(trial.apply_end)  # type: ignore[arg-type]
    if left is not None and left < 0:
        return EXCLUDE, "마감 지남"
    if rules.include_keywords or rules.like_brands:
        keyword = _first_keyword(text, rules.include_keywords)
        brand = _first_brand(trial, rules.like_brands)
        if not keyword and not brand:
            return CHECK, "관심 키워드에 없음"
    plan = plan or make_plan(trial, rules, default_options, category)
    if plan.needs_check:
        return CHECK, f"옵션 확인 필요: {plan.why}"
    return RECOMMEND, ""


def verdict(trial: _TrialLike, rules: TrialRules, default_options: str = "") -> tuple[str, str]:
    """("recommend"|"check"|"exclude", 이유). 추천이면 이유는 ""."""
    return judge(trial, rules, default_options)


@dataclass
class RuleContext:
    rules: TrialRules
    default_options: str


def load_context(session: Session) -> RuleContext:
    """설정 행을 읽기만 한다(없으면 규칙 없음)."""
    row = session.get(models.TrialSettings, trial_settings.SETTINGS_ID)
    if row is None:
        return RuleContext(TrialRules(), "")
    try:
        rules = TrialRules.model_validate(row.rules or {})
    except ValueError:
        rules = TrialRules()
    return RuleContext(rules, row.default_options or "")


def annotate(trial: models.Trial, context: RuleContext) -> TrialOut:
    """TrialOut에 계산 필드(category, planned_option, verdict, verdict_reason)를 채운다."""
    out = TrialOut.model_validate(trial)
    category = classify_category(trial.title, trial.brand)
    plan = make_plan(trial, context.rules, context.default_options, category)
    out.category = category
    out.planned_option = plan.text
    out.verdict, out.verdict_reason = judge(trial, context.rules, context.default_options, category, plan)
    return out


def annotate_all(trials: Iterable[models.Trial], context: RuleContext) -> list[TrialOut]:
    return [annotate(trial, context) for trial in trials]
