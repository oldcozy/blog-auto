"""쇼핑몰·후기 종류별 규칙 표(docs/audit/refactor-2026-12-02.md 후기 1번).

쿠팡 구매 / 쿠팡 체험단 / 무신사 구매 / 무신사 체험단의 차이를 여기 한 곳에만 적는다. 서버(첨삭 지시문·정리, 승인,
가져오기, 다른 구매자 리뷰)는 이 표만 보고, 화면은 ReviewOut.rules와 GET /api/reviews/rules로 같은 값을 받는다.
쇼핑몰 규칙이 바뀌면(예: 무신사도 앱이 대신 등록, 글자 수 변경) 이 파일의 표만 고친다.

지시문의 문장(app/ai/reviews.py의 COUPANG_RULES·MUSINSA_TRIAL_RULES 등)은 여기 두지 않는다. 숫자·문구만 여기서 가져간다.
이 모듈은 다른 앱 모듈을 가져오지 않는다(app.ai.reviews가 가져다 쓰므로 서로 물리지 않게).
"""

from dataclasses import asdict, dataclass, replace

KINDS = ("purchase", "trial")
PLATFORM_NAMES = {"coupang": "쿠팡", "musinsa": "무신사"}

# 한줄 요약: 쿠팡 '한줄 요약' 칸이 최대 30자(2026-11-17 확인). 무신사 구매 후기도 같은 길이로 맞춘다
TITLE_MAX = 30
# 끝에 붙는 무상 제공 문구
TRIAL_NOTICE = "본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다."
MUSINSA_TRIAL_NOTICE = "체험단으로 제품을 제공받아 작성했어요."
# 무신사 체험단 만족도 기본 질문(의류). step 1 = 왼쪽 끝 ~ 5 = 오른쪽 끝(무신사 동그라미 순서). 상품 종류마다 다를 수 있다
MUSINSA_SURVEY_DEFAULT = (
    {"key": "fit", "question": "착용감은 어땠나요?", "left": "매우 편함", "right": "매우 불편"},
    {"key": "quality", "question": "상품의 품질이나 마감 상태는 어떤가요?", "left": "매우 좋음", "right": "매우 나쁨"},
)
TIP_MAX = 500  # 나만의 팁(무신사 체험단 필수 미션)
SELLER_VALUES = ("up", "down")  # 쿠팡 판매자 만족도
# 쇼핑몰과 상관없이 같은 한도. 서버(api.py)가 검사하고, 화면은 규칙(rules)에 실린 값으로 안내한다
MAX_PHOTOS = 10  # 후기 하나의 사진 수
MIN_DRAFT_TO_POLISH = 10  # 첨삭을 받을 수 있는 초안 글자 수
FINAL_MAX = 3000  # 등록할 글 입력 칸의 최대 글자 수(쇼핑몰 칸의 한도 text_max와는 별개)

# 후기 틀(form): 첨삭 지시문 틀(app/ai/reviews.py)과 화면 흐름
FORM_STANDARD = "standard"  # 블로그 후기처럼 길게 쓰는 기본 틀
FORM_MUSINSA_TRIAL = "musinsa_trial"  # 무신사 '체험단 후기 작성' 화면의 칸에 맞춘 짧은 틀

# 입력 화면의 칸(fields)
FIELD_SELLER, FIELD_SIZE_FIT, FIELD_USAGE_PERIOD = "seller", "size_fit", "usage_period"
FIELD_SURVEY, FIELD_TIP = "survey", "tip"


@dataclass(frozen=True)
class ReviewRules:
    platform: str
    kind: str
    platform_name: str
    # 등록
    agent_post: bool  # 앱(PC 연결기의 Aside)이 대신 등록한다. False면 사용자가 복사해 직접 올리고 [직접 등록했어요]
    rating_required: bool  # [이대로 등록]에 별점이 꼭 있어야 한다(없으면 Aside가 작성 화면에서 멈춰 헛돈다)
    # 한줄 요약
    title_max: int  # 0이면 한줄 요약 칸이 없다
    # 본문
    notice: str  # 끝에 붙는 무상 제공 문구(체험단이 아니면 빈 값)
    text_min: int  # 이보다 짧으면 첨삭을 한 번 보강한다
    target_min: int | None  # 목표 글자 수(아래쪽). 없으면 text_min부터
    target_max: int  # 목표 글자 수(위쪽)
    text_max: int  # 최대 글자 수(문구 포함)
    # 쇼핑몰 칸의 글자 수가 text_min~text_max로 정해져 있다(무신사 체험단): 길이는 문구까지 넣어 세고, 넘치면 문장 끝에서
    # 자르고, 화면이 등록 전에 범위를 검사한다. False면 길이는 문구를 뺀 본문으로 세고 text_min은 목표일 뿐이다
    fixed_box: bool
    form: str  # 후기 틀: 첨삭 지시문 틀과 화면 흐름(무신사 체험단은 작성 화면 순서대로 안내)
    body_info: bool  # 첨삭에 체형 정보(후기 설정의 키·몸무게·평소 사이즈)를 넣는다
    # 쇼핑몰에서 읽어 오기
    sync: bool  # '리뷰 쓸 상품' 가져오기
    peers: bool  # 다른 구매자 리뷰·상품 정보 읽기
    # 입력 화면
    fields: tuple[str, ...]  # 이 경우에만 보이는 칸
    survey_default: tuple[dict, ...] = ()  # 만족도 기본 질문(fields에 survey가 있을 때)
    tip_max: int = 0  # 나만의 팁 최대 글자 수(fields에 tip이 있을 때)
    draft_help_chars: int = 250  # 초안이 이보다 짧으면 화면이 '조금만 더 적어 주세요' 질문을 보여 준다
    # 쇼핑몰과 상관없이 같은 한도(화면 안내용. 서버는 위 상수로 검사한다)
    max_photos: int = MAX_PHOTOS
    draft_min: int = MIN_DRAFT_TO_POLISH
    final_max: int = FINAL_MAX

    def to_dict(self) -> dict:
        data = asdict(self)
        data["fields"] = list(self.fields)
        data["survey_default"] = [dict(item) for item in self.survey_default]
        return data


# 길게 쓰는 후기 공통: 성의 있게 700자 이상, 1200자 안팎, 쇼핑몰 입력 칸에 넉넉히 들어가는 2000자까지(2026-11-17 사용자 요청)
_LONG = dict(title_max=TITLE_MAX, text_min=700, target_min=None, target_max=1200, text_max=2000, fixed_box=False,
             form=FORM_STANDARD)
_COUPANG = dict(platform="coupang", platform_name="쿠팡", agent_post=True, rating_required=True, body_info=False,
                sync=True, peers=True, fields=(FIELD_SELLER, FIELD_USAGE_PERIOD), **_LONG)
# 무신사는 앱이 대신 올리지 못한다(BACKLOG R2). 가져오기·다른 구매자 리뷰도 없다
_MUSINSA = dict(platform="musinsa", platform_name="무신사", agent_post=False, rating_required=False, body_info=True,
                sync=False, peers=False)

RULES: dict[tuple[str, str], ReviewRules] = {
    ("coupang", "purchase"): ReviewRules(kind="purchase", notice="", **_COUPANG),
    # 쿠팡 체험단: 화면에서 만드는 길은 아직 없다(새 후기는 항상 purchase). 규칙은 구매와 같고 문구만 붙는다
    ("coupang", "trial"): ReviewRules(kind="trial", notice=TRIAL_NOTICE, **_COUPANG),
    ("musinsa", "purchase"): ReviewRules(kind="purchase", notice="", fields=(FIELD_SIZE_FIT, FIELD_USAGE_PERIOD),
                                         **_MUSINSA, **_LONG),
    # 무신사 체험단(docs/tasks/musinsa-trial-review.md, 2026-11-27 실제 작성 화면 기준): '어떤 점이 좋았나요?' 칸이
    # 200자 이상 500자까지(무상 제공 문구 포함), 한줄 요약 칸 없음, 만족도·나만의 팁
    ("musinsa", "trial"): ReviewRules(
        kind="trial", notice=MUSINSA_TRIAL_NOTICE, title_max=0, text_min=200, target_min=300, target_max=450,
        text_max=500, fixed_box=True, form=FORM_MUSINSA_TRIAL, fields=(FIELD_SURVEY, FIELD_TIP),
        survey_default=MUSINSA_SURVEY_DEFAULT, tip_max=TIP_MAX, draft_help_chars=80, **_MUSINSA),
}
DEFAULT_RULES = RULES[("coupang", "purchase")]
# 지금까지 쓴 모든 무상 제공 문구(말투 샘플·길이 계산에서 뺀다)
NOTICES = tuple(dict.fromkeys(rules.notice for rules in RULES.values() if rules.notice))


def rules_for(platform: str, kind: str) -> ReviewRules:
    """(쇼핑몰, 종류)의 규칙. 모르는 종류는 구매로 본다. 모르는 쇼핑몰은 쿠팡과 같은 글 규칙에 앱이 해 주는 일은 없음."""
    found = RULES.get((platform, kind))
    if found is not None:
        return found
    if kind not in KINDS:
        return replace(rules_for(platform, "purchase"), kind=kind)
    return replace(RULES[("coupang", kind)], platform=platform, platform_name=PLATFORM_NAMES.get(platform, platform),
                   agent_post=False, rating_required=False, sync=False, peers=False, fields=())


def _platforms(flag: str) -> tuple[str, ...]:
    """flag가 켜진 쇼핑몰. DB 조회는 쇼핑몰로만 거르므로, 같은 쇼핑몰 안에서 종류마다 값이 다르면 여기서 막는다."""
    out = []
    for platform in PLATFORM_NAMES:
        values = {getattr(rules, flag) for (name, _), rules in RULES.items() if name == platform}
        if len(values) != 1:
            raise RuntimeError(f"후기 규칙 {flag}는 쇼핑몰 안에서 종류마다 같아야 해요: {platform}")
        if values.pop():
            out.append(platform)
    return tuple(out)


AGENT_PLATFORMS = _platforms("agent_post")  # 연결기가 등록할 줄 아는 쇼핑몰
SYNC_PLATFORMS = _platforms("sync")  # 가져오기를 할 줄 아는 쇼핑몰
PEER_PLATFORMS = _platforms("peers")  # 다른 구매자 리뷰를 읽을 줄 아는 쇼핑몰


def names(platforms: tuple[str, ...]) -> str:
    return "·".join(PLATFORM_NAMES[platform] for platform in platforms)
