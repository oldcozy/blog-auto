"""후기 첨삭 지시문 고정 테스트(docs/audit/refactor-2026-12-02.md 후기 1·5번).

쿠팡 구매 / 쿠팡 체험단 / 무신사 구매 / 무신사 체험단 네 경우의 지시문 전체를 `tests/review_prompts/`의 파일과
글자 그대로 비교한다. 지시문은 실제 Codex·Aside 결과를 보고 다듬은 것이라, 코드 정리로 한 글자도 바뀌면 안 된다.

지시문을 일부러 바꿨을 때만 고정 파일을 다시 만든다(바뀐 줄을 git diff로 꼭 읽는다):
    REVIEW_PROMPTS_WRITE=1 python -m pytest tests/test_review_prompts.py -q -p no:cacheprovider
"""

import os
from pathlib import Path

import pytest

from app.ai.reviews import BodyInfo, ReviewRequest, build_review_prompt

DATA = Path(__file__).parent / "review_prompts"
CASES = [("coupang", "purchase"), ("coupang", "trial"), ("musinsa", "purchase"), ("musinsa", "trial")]

ANSWERS = {
    "seller": "up", "usage_period": "2주", "checks": ["품질이 좋아요", "설명과 같아요"], "size_fit": "딱 맞아요",
    "recommend_for": "오래 서서 일하는 분", "deadline": "2026-12-20", "tip": "한 치수 크게 사면 겹쳐 입기 좋아요",
    "survey": [
        {"key": "fit", "question": "착용감은 어땠나요?", "left": "매우 편함", "right": "매우 불편", "step": 2},
        {"key": "quality", "question": "상품의 품질이나 마감 상태는 어떤가요?", "left": "매우 좋음", "right": "매우 나쁨"},
    ],
}
PEERS = ["(별 5 · 옵션: 블랙 270) 쿠션이 푹신해서 좋아요. 사이즈는 정사이즈로 사세요.\n\n한 달째 쓰는 중이에요.",
         "(별 4) 두께가 얇아서 신발에 잘 들어가요. 본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다.",
         "체험단으로 제품을 제공받아 작성했어요. 냄새가 없어요."]
LONG_INFO = "아치형 깔창. " + "충격을 흡수하는 3중 구조예요. " * 150  # 판매자 설명이 길면 문장 끝에서 잘린다


def _variants(platform: str, kind: str) -> dict[str, ReviewRequest]:
    body = BodyInfo(height_cm=170, weight_kg=60, usual_size="M") if platform == "musinsa" else None
    return {
        # 아무것도 없는 가장 짧은 요청
        "bare": ReviewRequest(platform=platform, kind=kind, draft="  좋아요. 잘 쓰고 있어요.  "),
        # 모든 칸 + 다른 구매자 리뷰 샘플 + 상품 정보 + 보강 요청
        "full": ReviewRequest(
            platform=platform, kind=kind, draft="평발이라 샀어요.\n2주 신었는데 발바닥이 덜 아파요.",
            product_name=" 아치 깔창 ", option_text=" 블랙 / 270 ", rating=4, answers=dict(ANSWERS), photo_count=3,
            body=body, style_samples=list(PEERS), style_source="peers", peer_topics=["쿠션감", "사이즈"],
            product_info=LONG_INFO, short_result="  짧은 결과예요.\n\n본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다.  ",
        ),
        # 블로그 문체 샘플, 팁·만족도·사진 없음
        "blog": ReviewRequest(
            platform=platform, kind=kind, draft="색이 사진이랑 같아요.", product_name="맨투맨", rating=5,
            answers={"usage_period": "며칠", "checks": []}, body=body,
            style_samples=["오늘은 동네 빵집에 다녀왔어요.\n\n소금빵이 맛있더라고요.", "두 번째 글이에요."], style_source="blog",
            product_info="면 100% 맨투맨.",
        ),
        # 샘플은 있는데 자주 나오는 항목은 없는 다른 구매자 리뷰
        "peers_plain": ReviewRequest(
            platform=platform, kind=kind, draft="무난해요.", option_text="화이트", photo_count=1,
            style_samples=PEERS[:1], style_source="peers",
        ),
    }


ALL = [(platform, kind, name) for platform, kind in CASES for name in _variants(platform, kind)]


@pytest.mark.parametrize("platform,kind,name", ALL, ids=[f"{p}-{k}-{n}" for p, k, n in ALL])
def test_review_prompt_is_frozen(platform, kind, name):
    prompt = build_review_prompt(_variants(platform, kind)[name])
    path = DATA / f"{platform}_{kind}_{name}.txt"
    if os.environ.get("REVIEW_PROMPTS_WRITE") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(prompt.encode("utf-8"))
    assert path.is_file(), f"고정 파일이 없어요: {path.name}"
    assert prompt == path.read_bytes().decode("utf-8").replace("\r\n", "\n")  # git이 줄 끝을 바꿔도 같게


def test_review_prompt_files_match_cases():
    """고정 파일과 경우가 하나씩 짝이 맞는지(경우를 지우고 파일만 남기지 않게)."""
    assert sorted(p.name for p in DATA.glob("*.txt")) == sorted(f"{p}_{k}_{n}.txt" for p, k, n in ALL)
