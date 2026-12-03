"""연결기 Aside 지시문(체험단 신청·고르기·결과 확인·로그인 확인, 쿠팡 후기 등록·가져오기·상품 페이지 읽기·로그인 확인)의
출력 전체를 고정한다. 지시문 문구를 바꾸면 이 테스트가 깨진다: 일부러 바꾼 것이면 고정 파일을 다시 쓴다
(`AGENT_PROMPTS_WRITE=1 python -m pytest tests/test_agent_prompts_frozen.py`) 그리고 바뀐 줄을 리뷰에서 확인한다.
"""

import importlib.util
import os
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("trial_agent_prompts_frozen",
                                              Path(__file__).resolve().parents[2] / "scripts/trial_agent.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
T = bridge.trial_prompts  # 체험단 지시문(scripts/trial_prompts.py)
R = bridge.review_jobs.review_prompts  # 쿠팡 지시문(scripts/review_prompts.py)
DATA = Path(__file__).with_name("agent_prompts")

ITEM = {"title": "[무신사] 울 블렌드 오버핏 코트 체험단 5명 모집", "option": "M, 없으면 L / 블랙",
        "url": "https://www.musinsa.com/preuser/events/50113"}
POLICY = {"option_criteria": "상의 M 또는 95, 신발 240", "apply_consent": True, "delivery_request": "문 앞에 놔주세요"}
TRIALS = [{"id": 10 + n, "applied_at": f"2026-11-{10 + n:02d}T09:00:00", "announce_at": f"2026-11-{20 + n:02d}",
           "title": f"[브랜드{n}] 아주 긴 상품 이름이 들어가는 체험단 상품 | 구분자와\n줄바꿈 {n}번 (한정)"} for n in range(6)]
KNOWN = [{"trial_id": 100 + n, "history_id": str(215000000 + n), "applied_date": f"2026-10-{10 + n:02d}",
          "option": "FREE", "title": f"이미 결과를 아는 체험단 상품 {n}번 이름도 꽤 길게 적어 둡니다"} for n in range(5)]
SYNC = {"mode": "sync", "app_counts": {"전체": 12, "신청": 5, "당첨": 1, "종료": 6},
        "app_history": {"신청": ["215000001", "215000002", "x9"], "당첨": [215000003], "종료": []},
        "unlinked": [{"trial_id": 7, "tab": "신청", "applied_date": "2026-11-16", "title": "번호를 모르는 앱 카드"},
                     {"trial_id": 8, "tab": "종료", "applied_date": "2026-11-01", "title": "번호를 모르는 다른 카드 | 이름"}]}
PICK = {"prompt": "겨울 아우터, 맨투맨, 비니. 너무 화려한 건 싫어요", "max_count": 40,
        "option_criteria": "상의 L, 신발 270", "exclude_criteria": "가죽, 크롭",
        "exclude_event_ids": ["50001", 50002, "50 003", "abc_-x!"]}
REVIEW = {"product_name": "바디인솔 1+1 아치 기능성 발편한 깔창", "option_text": "옐로우, 275-280",
          "product_url": "https://www.coupang.com/vp/products/123456789?itemId=1", "answers": {"seller": "up"},
          "delivered_at": "2026-11-15T10:00:00", "rating": 5, "title": "발이 편해요. 한줄 요약은 서른 자를 넘기면 잘립니다요",
          "final_text": "첫 줄\n둘째 줄 \"따옴표\" 그대로"}
PHOTOS = ["C:\\agent\\review-7\\photo-01.jpg", "C:\\agent\\review-7\\photo-02.png"]
TARGETS = [{"review_id": 3, "url": "https://www.coupang.com/vp/products/111", "product_name": "깔창", "option_text": "옐로우"},
           {"review_id": 4, "url": "https://www.coupang.com/vp/products/222", "product_name": "양말", "option_text": ""}]


def _budget(prompt, extra):
    """잘라 내기를 시험할 지시문 길이 한도(잘라 낸 결과도 고정하려고, 데이터가 없는 지시문 길이 + extra)."""
    return T.command_line_length([prompt]) + extra


def _many_ids():
    return [str(60000 + n) for n in range(250)]


CASES = {
    "item_consent": lambda: T.item_prompt(ITEM, POLICY),
    "item_defaults": lambda: T.item_prompt({**ITEM, "option": ""}, {}),
    "preflight": lambda: T.preflight_prompt(ITEM["url"]),
    "pick_basic": lambda: T.pick_prompt(PICK),
    "pick_defaults": lambda: T.pick_prompt({}),
    "pick_trimmed": lambda: T.pick_prompt({**PICK, "exclude_event_ids": _many_ids()},
                                          budget=_budget(T.pick_prompt({**PICK, "exclude_event_ids": []}), 600)),
    "check_legacy": lambda: T.check_prompt({"trials": TRIALS[:2]}),
    "check_full_empty": lambda: T.check_prompt({"mode": "full", "trials": []}),
    "check_full_known": lambda: T.check_prompt({"mode": "full", "trials": TRIALS, "known": KNOWN}),
    "check_incremental": lambda: T.check_prompt({"mode": "incremental", "trials": TRIALS[:3], "known": KNOWN[:2]}),
    "check_win_only": lambda: T.check_prompt({"mode": "incremental", "win_only": True, "trials": [], "known": KNOWN[:1]}),
    "check_sync": lambda: T.check_prompt(SYNC),
    "check_title_trimmed": lambda: T.check_prompt(
        {"mode": "full", "trials": TRIALS, "known": KNOWN},
        budget=T.command_line_length([T.check_prompt({"mode": "full", "trials": TRIALS, "known": KNOWN})]) - 200),
    "check_rows_dropped": lambda: T.check_prompt(
        {"mode": "full", "trials": TRIALS * 3, "known": KNOWN * 3},
        budget=_budget(T.check_prompt({"mode": "full", "trials": [], "known": []}), 900)),
    "check_sync_dropped": lambda: T.check_prompt(
        {**SYNC, "unlinked": SYNC["unlinked"] * 8}, budget=_budget(T.check_prompt({**SYNC, "unlinked": []}), 300)),
    "musinsa_login_check": lambda: T.login_check_prompt(),
    "coupang_review_url": lambda: R.review_prompt(
        {**REVIEW, "review_url": "https://my.coupang.com/productreview/register?completedOrderVendorItemId=99&productId=1"},
        PHOTOS),
    "coupang_review_sync_key": lambda: R.review_prompt({**REVIEW, "source_key": "4455667788"}, PHOTOS[:1]),
    "coupang_review_search": lambda: R.review_prompt({**REVIEW, "answers": {"seller": "down"}}, []),
    "coupang_review_empty": lambda: R.review_prompt({}, []),
    "coupang_sync": lambda: R.sync_prompt({"known_keys": ["111", 222, None, {"x": 1}]}),
    "coupang_sync_empty": lambda: R.sync_prompt({}),
    "coupang_peers": lambda: R.peers_prompt(TARGETS),
    "coupang_login_check": lambda: R.coupang_login_check_prompt(),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_agent_prompt_is_frozen(name):
    prompt = CASES[name]()
    path = DATA / f"{name}.txt"
    if os.environ.get("AGENT_PROMPTS_WRITE") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(prompt.encode("utf-8"))
    assert path.is_file(), f"고정 파일이 없어요: {path.name}"
    assert prompt == path.read_bytes().decode("utf-8").replace("\r\n", "\n")  # git이 줄 끝을 바꿔도 같게


def test_agent_prompt_files_match_cases():
    """고정 파일과 경우가 하나씩 짝이 맞는지(경우를 지우고 파일만 남기지 않게)."""
    assert sorted(p.name for p in DATA.glob("*.txt")) == sorted(f"{name}.txt" for name in CASES)


def test_trimmed_cases_really_trim():
    """잘라 내기 경우가 실제로 잘라 냈는지(한도를 넉넉히 잡아 그냥 통과하지 않게)."""
    assert CASES["pick_trimmed"]() != T.pick_prompt({**PICK, "exclude_event_ids": _many_ids()})
    assert "지시문 길이 한도 때문에" in CASES["check_rows_dropped"]()
    assert "지시문 길이 한도 때문에" in CASES["check_sync_dropped"]()
    assert CASES["check_title_trimmed"]() != CASES["check_full_known"]()
