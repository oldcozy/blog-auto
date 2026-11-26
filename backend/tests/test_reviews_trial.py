"""무신사 체험단 후기(docs/tasks/musinsa-trial-review.md '후기 담당'): from-trial, 첨삭 규칙, 500자 자르기, manual-posted."""

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models, worker, worker_state
from app.ai.reviews import (
    COUPANG_RULES, MUSINSA_TRIAL_NOTICE, MUSINSA_TRIAL_TEXT_MAX, TRIAL_NOTICE, ReviewDraft, ReviewRequest,
    build_review_prompt, clip_sentences, finish_review, is_short, step_meaning,
)
from app.auth import current_user
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.reviews import first_option, router

if not any(getattr(route, "path", "").startswith("/api/reviews") for route in app.routes):
    app.include_router(router)

SURVEY = [
    {"key": "fit", "question": "착용감은 어땠나요?", "left": "매우 편함", "right": "매우 불편", "step": 2},
    {"key": "quality", "question": "상품의 품질이나 마감 상태는 어떤가요?", "left": "매우 좋음", "right": "매우 나쁨", "step": 4},
]


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _clear() -> None:
    with SessionLocal() as session:
        for review in session.scalars(select(models.ProductReview)):
            session.delete(review)
        for trial in session.scalars(select(models.Trial).where(models.Trial.source_key.like("rvt-%"))):
            session.delete(trial)
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / "reviews", ignore_errors=True)


@pytest.fixture(autouse=True)
def _cleanup(monkeypatch):
    monkeypatch.setattr(worker_state, "beat", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_pause", lambda *a, **k: None)
    _clear()
    yield
    app.dependency_overrides.pop(current_user, None)
    _clear()


def _me_id(client: TestClient) -> int:
    review = client.post("/api/reviews", data={"draft": "아무 초안이에요"}).json()
    with SessionLocal() as session:
        owner = session.get(models.ProductReview, review["id"]).owner_id
    client.delete(f"/api/reviews/{review['id']}")
    return owner


def _trial(owner_id: int | None, key: str, **fields) -> int:
    data = dict(owner_id=owner_id, source=models.TRIAL_SOURCE_MUSINSA, source_key=f"rvt-{key}",
                url="https://www.musinsa.com/preuser/events/1", title="[액티브히트] 남성 기모 발열 내의 상하세트",
                options="110, 105", status=models.TRIAL_SELECTED)
    data.update(fields)
    with SessionLocal() as session:
        trial = models.Trial(**data)
        session.add(trial)
        session.commit()
        return trial.id


def _other_user_id() -> int:
    with SessionLocal() as session:
        user = session.scalars(select(models.User).where(models.User.username == "reviewother")).first()
        if user is None:
            user = models.User(username="reviewother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        return user.id


def _request(**fields) -> ReviewRequest:
    data = dict(platform="musinsa", kind="trial", draft="따뜻하고 부드러워요. 출근할 때 입었어요.", rating=5,
                product_name="발열 내의", option_text="110", answers={"survey": SURVEY, "tip": "한 치수 크게 사면 겹쳐 입기 좋아요"})
    data.update(fields)
    return ReviewRequest(**data)


# ---------------------------------------------------------------- from-trial

def test_from_trial_creates_once_then_returns_existing(client):
    trial_id = _trial(_me_id(client), "1", review_due_at=datetime(2026, 12, 7, 3, tzinfo=timezone.utc))
    first = client.post(f"/api/reviews/from-trial/{trial_id}")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["created"] is True
    review = body["review"]
    assert (review["platform"], review["kind"], review["trial_id"], review["status"]) == ("musinsa", "trial", trial_id, "todo")
    assert review["product_name"] == "[액티브히트] 남성 기모 발열 내의 상하세트"
    assert review["option_text"] == "110"
    assert [item["key"] for item in review["answers"]["survey"]] == ["fit", "quality"]
    assert all("step" not in item for item in review["answers"]["survey"])
    assert review["trial"]["review_due"] == "2026-12-07"

    again = client.post(f"/api/reviews/from-trial/{trial_id}")
    assert again.status_code == 200
    assert again.json() == {"review": again.json()["review"], "created": False}
    assert again.json()["review"]["id"] == review["id"]
    with SessionLocal() as session:
        count = len(session.scalars(select(models.ProductReview).where(models.ProductReview.trial_id == trial_id)).all())
    assert count == 1


def test_from_trial_other_owner_404_and_not_musinsa_409(client):
    other = _trial(_other_user_id(), "2")
    assert client.post(f"/api/reviews/from-trial/{other}").status_code == 404
    assert client.post("/api/reviews/from-trial/999999").status_code == 404
    manual = _trial(_me_id(client), "3", source=models.TRIAL_SOURCE_MANUAL)
    response = client.post(f"/api/reviews/from-trial/{manual}")
    assert response.status_code == 409 and "무신사" in response.json()["detail"]


def test_trial_due_falls_back_to_received_plus_10(client):
    received = datetime.now(timezone.utc) - timedelta(days=3)
    trial_id = _trial(_me_id(client), "4", status=models.TRIAL_RECEIVED, received_at=received)
    review = client.post(f"/api/reviews/from-trial/{trial_id}").json()["review"]
    assert review["trial"]["review_days_left"] == 7


def test_first_option():
    assert first_option("110, 105") == "110"
    assert first_option("1. 블랙 L\n2. 그레이 L") == "블랙 L"
    assert first_option("") == ""


def test_survey_answers_saved_and_validated(client):
    trial_id = _trial(_me_id(client), "5")
    review = client.post(f"/api/reviews/from-trial/{trial_id}").json()["review"]
    ok = client.patch(f"/api/reviews/{review['id']}", json={"answers": {"survey": SURVEY, "tip": "팁"}, "draft": "따뜻해요 좋아요"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["answers"]["survey"][1]["step"] == 4 and ok.json()["status"] == "draft"
    bad = [{**SURVEY[0], "step": 6}]
    assert client.patch(f"/api/reviews/{review['id']}", json={"answers": {"survey": bad}}).status_code == 422
    assert client.patch(f"/api/reviews/{review['id']}", json={"answers": {"survey": [{"key": "x"}]}}).status_code == 422
    assert client.patch(f"/api/reviews/{review['id']}", json={"answers": {"tip": "가" * 501}}).status_code == 422


# ---------------------------------------------------------------- 첨삭 규칙

def test_musinsa_trial_prompt_rules():
    prompt = build_review_prompt(_request())
    assert "200자 이상 500자 이하" in prompt
    assert "한줄 요약(title)은 만들지 않는다" in prompt and "title(빈 값)" in prompt
    assert "한 치수 크게 사면 겹쳐 입기 좋아요" in prompt and "'나만의 팁'을 한 문단으로" in prompt
    assert "착용감은 어땠나요? 5칸 중 왼쪽에서 2번째 → '매우 편함' 쪽(좋은 편)" in prompt
    assert "왼쪽에서 4번째 → '매우 나쁨' 쪽(아쉬운 편)" in prompt
    assert "도용" in prompt
    assert "700자" not in prompt and "30자" not in prompt  # 쿠팡 규칙이 섞이지 않는다
    no_tip = build_review_prompt(_request(answers={"survey": SURVEY}))
    assert "팁 문단은 쓰지 않는다" in no_tip


def test_other_reviews_keep_their_rules():
    coupang = build_review_prompt(_request(platform="coupang"))
    assert "쿠팡 후기 형식" in coupang and "700자 이상" in coupang
    purchase = build_review_prompt(_request(kind="purchase"))
    assert "무신사 후기 형식" in purchase and "한줄 요약(title)은 30자 이하" in purchase
    assert "체험단 후기 작성" not in purchase
    assert COUPANG_RULES  # 상수는 그대로


def test_step_meaning_both_ends():
    assert step_meaning({**SURVEY[0], "step": 1}).endswith("'매우 편함'(왼쪽 끝, 아주 좋음)")
    assert step_meaning({**SURVEY[0], "step": 3}).endswith("가운데(보통)")
    assert step_meaning({**SURVEY[0], "step": 5}).endswith("'매우 불편'(오른쪽 끝, 아주 나쁨)")
    assert step_meaning(SURVEY[0] | {"step": None}) == ""


def test_finish_review_musinsa_trial_clips_to_500_with_short_notice():
    long_text = "\n\n".join(["따뜻하고 부드러워서 출근할 때 자주 입었어요. 세탁해도 늘어나지 않았어요."] * 20)
    result = finish_review(ReviewDraft(text=f"{long_text}\n\n{TRIAL_NOTICE}", title="요약"), _request())
    assert len(result.text) <= MUSINSA_TRIAL_TEXT_MAX
    assert result.text.endswith(f"요.\n\n{MUSINSA_TRIAL_NOTICE}")  # 문장 끝에서 자름
    assert result.text.count(MUSINSA_TRIAL_NOTICE) == 1 and TRIAL_NOTICE not in result.text
    assert result.title == ""
    short = finish_review(ReviewDraft(text="좋아요.", title="x"), _request())
    assert short.text == f"좋아요.\n\n{MUSINSA_TRIAL_NOTICE}" and is_short(short.text, _request())
    # 쿠팡 체험단은 예전 긴 문구 그대로
    coupang = finish_review(ReviewDraft(text="좋아요.", title="요약"), _request(platform="coupang"))
    assert coupang.text.endswith(TRIAL_NOTICE) and coupang.title == "요약"


def test_clip_sentences_keeps_short_and_cuts_at_sentence():
    assert clip_sentences("짧아요.", 10) == "짧아요."
    assert clip_sentences("첫 문장이에요. 둘째 문장이 아주 길어요", 13) == "첫 문장이에요."


def test_worker_polishes_musinsa_trial_with_retry(client, monkeypatch):
    calls = []

    class Short:
        def polish_review(self, request, photos):
            calls.append(request.short_result)
            return ReviewDraft(text="짧아요." if not request.short_result else "충분히 따뜻해서 좋았어요. " * 12, title="요약")

    monkeypatch.setattr(worker, "get_provider", lambda: Short())
    trial_id = _trial(_me_id(client), "6")
    review = client.post(f"/api/reviews/from-trial/{trial_id}").json()["review"]
    client.patch(f"/api/reviews/{review['id']}", json={"draft": "따뜻하고 부드러워요 출근할 때 입었어요", "rating": 5})
    assert client.post(f"/api/reviews/{review['id']}/polish").status_code == 200
    assert worker.process_review() is True
    assert calls == ["", f"짧아요.\n\n{MUSINSA_TRIAL_NOTICE}"]
    done = client.get(f"/api/reviews/{review['id']}").json()
    assert done["status"] == "polished" and done["title"] == ""
    assert 200 <= len(done["polished"]) <= MUSINSA_TRIAL_TEXT_MAX and done["polished"].endswith(MUSINSA_TRIAL_NOTICE)


# ---------------------------------------------------------------- 직접 등록했어요

@pytest.mark.parametrize("before, after", [
    (models.TRIAL_SELECTED, models.TRIAL_POSTED),
    (models.TRIAL_RECEIVED, models.TRIAL_POSTED),
    (models.TRIAL_POSTED, models.TRIAL_POSTED),
    (models.TRIAL_APPLIED, models.TRIAL_APPLIED),
])
def test_manual_posted_marks_trial_posted(client, before, after):
    trial_id = _trial(_me_id(client), f"7-{before}", status=before)
    review = client.post(f"/api/reviews/from-trial/{trial_id}").json()["review"]
    client.patch(f"/api/reviews/{review['id']}", json={"draft": "따뜻하고 부드러워요"})
    response = client.post(f"/api/reviews/{review['id']}/manual-posted", json={"final_text": "따뜻해요.", "title": ""})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "posted"
    with SessionLocal() as session:
        assert session.get(models.Trial, trial_id).status == after
