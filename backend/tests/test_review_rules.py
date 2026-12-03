"""쇼핑몰·후기 종류별 규칙 표(app/reviews/rules.py, docs/audit/refactor-2026-12-02.md 후기 1번).

표의 값(화면에 그대로 보이는 숫자·문구)과, 서버·화면이 같은 표를 보는지 지킨다. 지시문 전체는 test_review_prompts.py.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models, review_agent
from app.ai import reviews as ai_reviews
from app.ai.reviews import ReviewDraft, ReviewRequest, finish_review, is_short, review_length
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.reviews import rules as review_rules
from app.reviews import router
from app.reviews.rules import RULES, rules_for

if not any(getattr(route, "path", "").startswith("/api/reviews") for route in app.routes):
    app.include_router(router)

COUPANG_NOTICE = "본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다."
MUSINSA_NOTICE = "체험단으로 제품을 제공받아 작성했어요."


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _clear() -> None:
    with SessionLocal() as session:
        for review in session.scalars(select(models.ProductReview)):
            session.delete(review)
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / "reviews", ignore_errors=True)


@pytest.fixture(autouse=True)
def _cleanup():
    _clear()
    yield
    _clear()


def test_rules_table_values():
    """네 경우의 값. 화면 숫자·문구와 지시문 숫자가 여기서 나오므로, 바꿀 때는 일부러 이 테스트도 고친다."""
    assert set(RULES) == {("coupang", "purchase"), ("coupang", "trial"), ("musinsa", "purchase"), ("musinsa", "trial")}
    long_text = dict(title_max=30, text_min=700, target_min=None, target_max=1200, text_max=2000, fixed_box=False,
                     form="standard", survey_default=(), tip_max=0, draft_help_chars=250)
    common = dict(max_photos=10, draft_min=10, final_max=3000)  # 쇼핑몰과 상관없이 같은 한도
    coupang = dict(platform="coupang", platform_name="쿠팡", agent_post=True, rating_required=True, body_info=False,
                   sync=True, peers=True, fields=("seller", "usage_period"), **long_text, **common)
    musinsa = dict(platform="musinsa", platform_name="무신사", agent_post=False, rating_required=False, body_info=True,
                   sync=False, peers=False, **common)
    expected = {
        ("coupang", "purchase"): dict(kind="purchase", notice="", **coupang),
        ("coupang", "trial"): dict(kind="trial", notice=COUPANG_NOTICE, **coupang),
        ("musinsa", "purchase"): dict(kind="purchase", notice="", fields=("size_fit", "usage_period"), **musinsa, **long_text),
        ("musinsa", "trial"): dict(
            kind="trial", notice=MUSINSA_NOTICE, title_max=0, text_min=200, target_min=300, target_max=450, text_max=500,
            fixed_box=True, form="musinsa_trial", fields=("survey", "tip"), tip_max=500, draft_help_chars=80,
            survey_default=(
                {"key": "fit", "question": "착용감은 어땠나요?", "left": "매우 편함", "right": "매우 불편"},
                {"key": "quality", "question": "상품의 품질이나 마감 상태는 어떤가요?", "left": "매우 좋음", "right": "매우 나쁨"},
            ), **musinsa),
    }
    for key, values in expected.items():
        assert vars(RULES[key]) == values, key
    assert review_rules.NOTICES == (COUPANG_NOTICE, MUSINSA_NOTICE)


def test_platform_lists_come_from_table():
    assert review_rules.AGENT_PLATFORMS == review_agent.PLATFORMS == ("coupang",)
    assert review_rules.SYNC_PLATFORMS == review_agent.SYNC_PLATFORMS == ("coupang",)
    assert review_rules.PEER_PLATFORMS == ("coupang",)
    assert set(RULES) == {(p, k) for p in models.REVIEW_PLATFORMS for k in review_rules.KINDS}
    # 예전 이름으로 가져다 쓰는 값도 표에서 나온다
    assert ai_reviews.REVIEW_TITLE_MAX == 30 and ai_reviews.REVIEW_TEXT_MIN == 700 and ai_reviews.MUSINSA_TRIAL_TEXT_MAX == 500
    assert ai_reviews.TRIAL_NOTICE == COUPANG_NOTICE and ai_reviews.MUSINSA_TRIAL_NOTICE == MUSINSA_NOTICE


def test_unknown_platform_or_kind_falls_back():
    odd_kind = rules_for("coupang", "gift")  # 모르는 종류는 구매로
    assert (odd_kind.notice, odd_kind.agent_post, odd_kind.text_min) == ("", True, 700)
    assert rules_for("musinsa", "gift").body_info is True
    other = rules_for("naver", "trial")  # 모르는 쇼핑몰: 쿠팡 글 규칙, 앱이 해 주는 일은 없음
    assert (other.platform_name, other.notice, other.text_min, other.form) == ("naver", COUPANG_NOTICE, 700, "standard")
    assert not (other.agent_post or other.rating_required or other.sync or other.peers) and other.fields == ()


@pytest.mark.parametrize("platform,kind", list(RULES))
def test_finish_and_length_follow_rules(platform, kind):
    rules = RULES[(platform, kind)]
    request = ReviewRequest(platform=platform, kind=kind, draft="초안")
    long_body = "\n\n".join("정말 잘 쓰고 있어요. " * 20 for _ in range(12))  # 2800자쯤
    done = finish_review(ReviewDraft(text=f"{long_body}\n\n{COUPANG_NOTICE}\n\n{MUSINSA_NOTICE}", title="가" * 40), request)
    assert len(done.text) <= rules.text_max
    assert len(done.title) == rules.title_max  # 칸이 없으면 0(빈 값)
    if rules.notice:
        assert done.text.endswith("\n\n" + rules.notice) and done.text.count(rules.notice) == 1
    short = "좋아요." + (f"\n\n{rules.notice}" if rules.notice else "")
    # 칸이 정해진 후기는 문구까지 세고, 아니면 문구를 뺀 본문만 센다
    assert review_length(short, request) == (len(short) if rules.fixed_box else 4)
    assert is_short(short, request)
    assert not is_short("가" * rules.text_min, request) and is_short("가" * (rules.text_min - 1), request)


def test_default_length_rules_without_request():
    assert is_short("가" * 699) and not is_short("가" * 700)
    assert review_length(f"가나다\n\n{MUSINSA_NOTICE}", None) == 3


def test_review_out_and_rules_api_carry_the_table(client):
    listed = client.get("/api/reviews/rules")
    assert listed.status_code == 200
    table = {(item["platform"], item["kind"]): item for item in listed.json()}
    assert set(table) == set(RULES)
    for key, rules in RULES.items():
        assert table[key] == rules.to_dict() | {"fields": list(rules.fields)}
    made = client.post("/api/reviews", data={"platform": "musinsa", "draft": "평소 M인데 잘 맞아요"}).json()
    assert made["rules"] == table[("musinsa", "purchase")]
    assert made["rules"]["agent_post"] is False and made["rules"]["fields"] == ["size_fit", "usage_period"]
    assert client.get("/api/reviews").json()[0]["rules"] == table[("musinsa", "purchase")]
    changed = client.patch(f"/api/reviews/{made['id']}", json={"platform": "coupang", "kind": "trial", "product_url": ""}).json()
    assert changed["rules"] == table[("coupang", "trial")] and changed["rules"]["notice"] == COUPANG_NOTICE


def test_approve_follows_rules(client):
    """대신 등록·별점 필수는 표의 값으로 정해지고, 문구는 지금 그대로."""
    musinsa = client.post("/api/reviews", data={"platform": "musinsa", "draft": "평소 M인데 잘 맞아요", "rating": "5"}).json()
    refused = client.post(f"/api/reviews/{musinsa['id']}/approve", json={"final_text": "잘 맞아요"})
    assert refused.status_code == 409 and refused.json()["detail"] == (
        "무신사 후기는 아직 앱이 대신 올리지 못해요. 등록할 글을 복사해 무신사에 직접 올린 뒤 [직접 등록했어요]를 눌러 주세요.")
    coupang = client.post("/api/reviews", data={"draft": "한 달 써 봤는데 좋아요"}).json()
    no_rating = client.post(f"/api/reviews/{coupang['id']}/approve", json={"final_text": "좋아요"})
    assert no_rating.status_code == 422
    assert no_rating.json()["detail"] == "별점을 골라 주세요. 쿠팡은 별점이 있어야 등록할 수 있어요."
    peers = client.post(f"/api/reviews/{musinsa['id']}/peers/refresh")
    assert peers.status_code == 422 and peers.json()["detail"] == "다른 구매자 리뷰는 쿠팡 후기만 읽을 수 있어요."
    assert client.post("/api/reviews/syncs", json={"platform": "musinsa"}).status_code == 422


@pytest.mark.parametrize("first", ["app.ai.reviews", "app.reviews", "app.reviews.rules", "app.worker"])
def test_modules_import_in_any_order(first):
    """app.ai.reviews와 app.reviews가 서로를 가져다 쓰므로, 어느 쪽을 먼저 불러도 되는지(새 프로세스에서)."""
    code = f"import {first}; import app.ai.reviews, app.reviews, app.ai.codex, app.ai.fake"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parents[1])
    assert done.returncode == 0, done.stderr[-600:]


def test_review_out_says_what_can_be_done(client):
    """상태별로 할 수 있는 일(can_*)을 서버가 내려준다. 화면은 상태 묶음을 따로 두지 않는다(점검 7번)."""
    from app.reviews import APPROVABLE, EDITABLE, POLISHABLE
    from app.reviews.syncs import PEER_STATUSES

    coupang = client.post("/api/reviews", data={"draft": "한 달 써 봤는데 좋아요", "rating": "5"}).json()
    musinsa = client.post("/api/reviews", data={"platform": "musinsa", "draft": "평소 M인데 잘 맞아요"}).json()
    for status in models.REVIEW_STATUSES:
        with SessionLocal() as session:
            for rid in (coupang["id"], musinsa["id"]):
                session.get(models.ProductReview, rid).status = status
            session.commit()
        got = client.get(f"/api/reviews/{coupang['id']}").json()
        flags = {name: got[name] for name in ("can_edit", "can_polish", "can_approve", "can_refresh_peers")}
        assert flags == {"can_edit": status in EDITABLE, "can_polish": status in POLISHABLE,
                         "can_approve": status in APPROVABLE, "can_refresh_peers": status in PEER_STATUSES}, status
        other = client.get(f"/api/reviews/{musinsa['id']}").json()
        assert other["can_refresh_peers"] is False and other["can_edit"] is flags["can_edit"]  # 무신사는 읽을 줄 모른다
        # 내려준 값과 실제 API가 같은 답을 낸다
        assert (client.patch(f"/api/reviews/{coupang['id']}", json={"option_text": "블랙"}).status_code == 200) is flags["can_edit"]
        assert (client.post(f"/api/reviews/{musinsa['id']}/peers/refresh").status_code == 422)
    # 화면에 그대로 보이던 묶음(예전 프런트 상수)과 같다
    assert EDITABLE == ("todo", "draft", "polished", "failed", "needs_review")
    assert POLISHABLE == ("todo", "draft", "polished", "failed") and PEER_STATUSES == ("todo", "draft", "polished")


def test_rules_carry_common_limits_the_api_enforces(client):
    """사진 수·첨삭 최소 초안·등록할 글 길이는 화면이 규칙(rules)으로 받는다. 그 값이 실제 API의 한도와 같다."""
    from app.reviews import FINAL_MAX, MAX_PHOTOS, MIN_DRAFT_TO_POLISH

    assert (MAX_PHOTOS, MIN_DRAFT_TO_POLISH, FINAL_MAX) == (10, 10, 3000)  # 예전 프런트 상수와 같은 값
    for rules in RULES.values():
        assert (rules.max_photos, rules.draft_min, rules.final_max) == (MAX_PHOTOS, MIN_DRAFT_TO_POLISH, FINAL_MAX)
    made = client.post("/api/reviews", data={"draft": "가" * (MIN_DRAFT_TO_POLISH - 1)}).json()
    limits = made["rules"]
    assert client.post(f"/api/reviews/{made['id']}/polish").status_code == 422
    client.patch(f"/api/reviews/{made['id']}", json={"draft": "가" * limits["draft_min"]})
    assert client.post(f"/api/reviews/{made['id']}/polish").status_code == 200
    client.post(f"/api/reviews/{made['id']}/cancel")
    assert client.patch(f"/api/reviews/{made['id']}", json={"final_text": "가" * limits["final_max"]}).status_code == 200
    assert client.patch(f"/api/reviews/{made['id']}", json={"final_text": "가" * (limits["final_max"] + 1)}).status_code == 422
    files = [("photos", (f"{n}.jpg", b"x", "image/jpeg")) for n in range(limits["max_photos"] + 1)]
    too_many = client.post("/api/reviews", data={"draft": "사진이 많아요"}, files=files)
    assert too_many.status_code == 422 and too_many.json()["detail"] == f"사진은 {limits['max_photos']}장까지 넣을 수 있어요."


def test_review_out_says_vanished(client):
    """'기간 지남'은 서버가 판정해 내려준다(예전 프런트: missing_since + 등록 전 상태, 또는 failed + VANISHED 문구)."""
    from datetime import datetime, timezone

    from app.reviews.syncs import MISSING_STATUSES, VANISHED

    rid = client.post("/api/reviews", data={"draft": "한 달 써 봤는데 좋아요"}).json()["id"]

    def vanished(status, missing, error=""):
        with SessionLocal() as session:
            row = session.get(models.ProductReview, rid)
            row.status, row.error = status, error
            row.missing_since = datetime.now(timezone.utc) if missing else None
            session.commit()
        one = client.get(f"/api/reviews/{rid}").json()["vanished"]
        assert client.get("/api/reviews").json()[0]["vanished"] is one  # 목록도 같은 값
        return one

    for status in models.REVIEW_STATUSES:
        assert vanished(status, True) is (status in MISSING_STATUSES), status
        assert vanished(status, False) is False, status
    assert MISSING_STATUSES == ("todo", "draft", "polishing", "polished")
    # 예전(DB 0029 전) 표시: 실패 + 그 문구(앞뒤 공백은 봐준다). 다른 실패는 아니다
    assert vanished("failed", False, VANISHED) is True and vanished("failed", False, f" {VANISHED} ") is True
    assert vanished("failed", False, "쿠팡 화면이 열리지 않았어요") is False
    assert vanished("needs_review", False, VANISHED) is False
