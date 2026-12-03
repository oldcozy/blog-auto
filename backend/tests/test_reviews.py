"""상품 후기 API(/api/reviews): 계정 분리, 상태 전이, 첨삭 워커(fake), 사진 처리, 체형 설정."""

import io
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, worker, worker_state
from app.ai import AIError, AIQuotaError
from app.ai.reviews import REVIEW_TITLE_MAX, TRIAL_NOTICE, ReviewDraft, ReviewRequest, build_review_prompt, finish_review
from app.auth import current_user
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.reviews import router

if not any(getattr(route, "path", "").startswith("/api/reviews") for route in app.routes):
    app.include_router(router)  # main.py 연결은 메인이 합칠 때 한다

DRAFT_TEXT = "한 달 써 봤어요.\n발이 덜 아파요.\n\n275 사이즈가 조금 커요."


def _jpeg(color: str = "plum", size=(120, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()

def _clear_reviews() -> None:
    with SessionLocal() as session:
        for review in session.scalars(select(models.ProductReview)):
            session.delete(review)
        for row in session.scalars(select(models.ReviewSettings)):
            session.delete(row)
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / "reviews", ignore_errors=True)


@pytest.fixture(autouse=True)
def _cleanup():
    """첨삭 대기 후기를 남기면 다른 테스트의 워커가 집는다. 시작 전에도 지운다(다른 파일이 남긴 후기가 있으면
    process_review가 더 오래된 그 후기를 먼저 집는다). 끝나면 다시 지운다."""
    _clear_reviews()
    yield
    app.dependency_overrides.pop(current_user, None)
    _clear_reviews()


@pytest.fixture(autouse=True)
def _quiet_worker(monkeypatch):
    monkeypatch.setattr(worker_state, "beat", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_pause", lambda *a, **k: None)


def _create(client: TestClient, *, photos: int = 2, files=None, **data) -> dict:
    form = {"platform": "coupang", "product_name": "바디인솔", "rating": "4", "draft": DRAFT_TEXT, **data}
    files = files if files is not None else [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    response = client.post("/api/reviews", data=form, files=files or None)
    assert response.status_code == 201, response.text
    return response.json()


def _set(review_id: int, **fields) -> None:
    with SessionLocal() as session:
        review = session.get(models.ProductReview, review_id)
        for key, value in fields.items():
            setattr(review, key, value)
        session.commit()


def _other_user() -> models.User:
    with SessionLocal() as session:
        user = session.scalars(select(models.User).where(models.User.username == "reviewother")).first()
        if user is None:
            user = models.User(username="reviewother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        session.refresh(user)
        session.expunge(user)
        return user


def _drain() -> None:
    while worker.process_review():
        pass


# ---------------------------------------------------------------- 만들기·검증

def test_create_returns_draft_with_photos(client):
    review = _create(client, answers=json.dumps({"seller": "up", "usage_period": "한 달", "checks": ["가벼워요", " "]}),
                     product_url="https://www.coupang.com/vp/products/123")
    assert review["status"] == "draft" and review["platform"] == "coupang" and review["kind"] == "purchase"
    assert review["answers"] == {"seller": "up", "usage_period": "한 달", "checks": ["가벼워요"]}
    assert [p["position"] for p in review["photos"]] == [1, 2]
    assert "claim_token" not in review
    photo = client.get(review["photos"][0]["url"])
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    root = get_settings().upload_dir
    with SessionLocal() as session:
        names = [p.filename for p in session.get(models.ProductReview, review["id"]).photos]
    # 파일 이름의 번호는 폴더에 남은 파일에 따라 달라질 수 있다(다른 테스트가 같은 글 번호를 썼을 때). 폴더·형식·서로 다름만 본다
    assert len(names) == 2 and len(set(names)) == 2
    assert all(name.startswith(f"reviews/{review['id']}/") and name.endswith(".jpg") for name in names)
    assert all((Path(root) / name).is_file() for name in names)


@pytest.mark.parametrize("data, message", [
    ({"platform": "11st"}, "쿠팡이나 무신사"),
    ({"product_url": "https://evil.example.com/coupang.com"}, "쿠팡 상품 링크"),
    ({"rating": "6"}, "별점"),
    ({"answers": json.dumps({"seller": "great"})}, "판매자 만족도"),
    ({"answers": "{not json"}, "문항 답"),
    ({"purchased_at": "어제"}, "구매일"),
])
def test_create_validation(client, data, message):
    form = {"platform": "coupang", "draft": DRAFT_TEXT, **data}
    response = client.post("/api/reviews", data=form)
    assert response.status_code == 422
    assert message in response.text


def test_create_rejects_bad_photo_and_too_many(client):
    response = client.post("/api/reviews", data={"draft": DRAFT_TEXT},
                           files=[("photos", ("a.jpg", b"not an image", "image/jpeg"))])
    assert response.status_code == 400
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(11)]
    assert client.post("/api/reviews", data={"draft": DRAFT_TEXT}, files=files).status_code == 422
    with SessionLocal() as session:
        assert session.scalars(select(models.ProductReview)).first() is None  # 실패하면 행도 남지 않는다


def test_save_never_overwrites_server_deadline(client):
    """가져오기가 채운 answers.deadline은 사용자 저장(PATCH)이 바꾸거나 지우지 못한다(오래 열어 둔 화면 대비)."""
    rid = _create(client)["id"]
    _set(rid, answers={"usage_period": "한 달", "deadline": "2026-12-20"})
    old_screen = client.patch(f"/api/reviews/{rid}", json={"answers": {"usage_period": "두 달", "deadline": "2026-12-01"}})
    assert old_screen.status_code == 200, old_screen.text
    assert old_screen.json()["answers"] == {"usage_period": "두 달", "deadline": "2026-12-20"}
    without = client.patch(f"/api/reviews/{rid}", json={"answers": {"tip": "끈을 꽉 매요"}}).json()
    assert without["answers"] == {"tip": "끈을 꽉 매요", "deadline": "2026-12-20"}
    # 기한이 없는 후기에 사용자가 기한을 넣어도 저장되지 않는다(만들 때도 같음)
    made = _create(client, answers=json.dumps({"usage_period": "한 달", "deadline": "2026-01-01"}))
    assert made["answers"] == {"usage_period": "한 달"}
    assert client.patch(f"/api/reviews/{made['id']}", json={"answers": {"deadline": "2026-01-01"}}).json()["answers"] == {}


def test_list_filters_by_status(client):
    first = _create(client, photos=0)
    second = _create(client, photos=0)
    _set(second["id"], status="approved")
    assert [r["id"] for r in client.get("/api/reviews").json()] == [second["id"], first["id"]]
    assert [r["id"] for r in client.get("/api/reviews?status=approved,posting").json()] == [second["id"]]
    assert client.get("/api/reviews?status=nope").status_code == 422


# ---------------------------------------------------------------- 계정 분리

def test_other_account_cannot_see_or_touch(client):
    review = _create(client)
    rid, pid = review["id"], review["photos"][0]["id"]
    other = _other_user()
    app.dependency_overrides[current_user] = lambda: other
    assert client.get("/api/reviews").json() == []
    assert client.get(f"/api/reviews/{rid}").status_code == 404
    assert client.get(f"/api/reviews/{rid}/photos/{pid}").status_code == 404
    assert client.patch(f"/api/reviews/{rid}", json={"draft": "남의 글"}).status_code == 404
    assert client.post(f"/api/reviews/{rid}/polish").status_code == 404
    assert client.post(f"/api/reviews/{rid}/approve", json={"final_text": "x"}).status_code == 404
    assert client.delete(f"/api/reviews/{rid}").status_code == 404
    assert client.put("/api/reviews/settings", json={"height_cm": 180}).status_code == 200
    app.dependency_overrides.pop(current_user)
    assert client.get(f"/api/reviews/{rid}").json()["draft"] == DRAFT_TEXT.strip()
    assert client.get("/api/reviews/settings").json()["height_cm"] is None


def test_trial_link_must_be_own(client):
    other = _other_user()
    with SessionLocal() as session:
        trial = models.Trial(owner_id=other.id, source=models.TRIAL_SOURCE_MUSINSA, source_key="rv-1",
                             url="https://www.musinsa.com/x", title="니트")
        session.add(trial)
        session.commit()
        trial_id = trial.id
    response = client.post("/api/reviews", data={"draft": DRAFT_TEXT, "trial_id": str(trial_id), "kind": "trial"})
    assert response.status_code == 404
    with SessionLocal() as session:
        session.delete(session.get(models.Trial, trial_id))
        session.commit()


# ---------------------------------------------------------------- 상태 전이

def test_status_flow_and_locks(client):
    review = _create(client)
    rid = review["id"]
    assert client.post(f"/api/reviews/{rid}/cancel").status_code == 409  # 작성 중은 취소할 것이 없음
    polishing = client.post(f"/api/reviews/{rid}/polish").json()
    assert polishing["status"] == "polishing"
    assert client.patch(f"/api/reviews/{rid}", json={"draft": "바꿈"}).status_code == 409
    assert client.post(f"/api/reviews/{rid}/polish").status_code == 409
    _drain()
    polished = client.get(f"/api/reviews/{rid}").json()
    assert polished["status"] == "polished" and polished["final_text"] == polished["polished"]

    edited = client.patch(f"/api/reviews/{rid}", json={"final_text": "고친 글이에요.", "title": "발 편한 깔창"}).json()
    assert edited["final_text"] == "고친 글이에요."
    too_long = client.post(f"/api/reviews/{rid}/approve", json={"final_text": "x", "title": "가" * (REVIEW_TITLE_MAX + 1)})
    assert too_long.status_code == 422
    approved = client.post(f"/api/reviews/{rid}/approve", json={"final_text": " 등록할 글 ", "title": "발 편한 깔창"}).json()
    assert approved["status"] == "approved" and approved["final_text"] == "등록할 글"
    assert client.patch(f"/api/reviews/{rid}", json={"draft": "바꿈"}).status_code == 409
    assert client.post(f"/api/reviews/{rid}/cancel").json()["status"] == "polished"

    client.post(f"/api/reviews/{rid}/approve", json={"final_text": "등록할 글"})
    _set(rid, claim_token="tok")  # 연결기가 가져감
    assert client.post(f"/api/reviews/{rid}/cancel").status_code == 409
    assert client.delete(f"/api/reviews/{rid}").status_code == 409
    _set(rid, status="posting")
    for call in (
        lambda: client.patch(f"/api/reviews/{rid}", json={"final_text": "바꿈"}),
        lambda: client.post(f"/api/reviews/{rid}/photos", files=[("photos", ("x.jpg", _jpeg(), "image/jpeg"))]),
        lambda: client.delete(f"/api/reviews/{rid}/photos/{review['photos'][0]['id']}"),
        lambda: client.post(f"/api/reviews/{rid}/approve", json={"final_text": "x"}),
        lambda: client.delete(f"/api/reviews/{rid}"),
    ):
        response = call()
        assert response.status_code == 409, response.text
        assert "등록하는 중" in response.json()["detail"]

    _set(rid, status="needs_review")
    assert client.post(f"/api/reviews/{rid}/resolve", json={"posted": False}).json()["status"] == "polished"
    _set(rid, status="needs_review")
    done = client.post(f"/api/reviews/{rid}/resolve", json={"posted": True}).json()
    assert done["status"] == "posted" and done["posted_at"]
    assert client.patch(f"/api/reviews/{rid}", json={"final_text": "바꿈"}).status_code == 409
    assert client.delete(f"/api/reviews/{rid}").status_code == 204


def test_polish_needs_draft(client):
    review = _create(client, photos=0, draft="짧음")
    assert client.post(f"/api/reviews/{review['id']}/polish").status_code == 422


def test_cancel_polishing_drops_late_result(client, monkeypatch):
    review = _create(client, photos=0)
    rid = review["id"]
    client.post(f"/api/reviews/{rid}/polish")
    provider = worker.get_provider()
    real = provider.polish_review
    cancelled = []

    def cancel_midway(request, photos):
        cancelled.append(client.post(f"/api/reviews/{rid}/cancel").json())
        return real(request, photos)

    monkeypatch.setattr(provider, "polish_review", cancel_midway)
    monkeypatch.setattr(worker, "get_provider", lambda: provider)
    assert worker.process_review() is True
    # 취소 응답도 다른 응답처럼 말투 샘플 정보(style_ref)를 준다(화면이 이 응답으로 후기를 바꿔 끼운다)
    assert cancelled[0]["status"] == "draft" and cancelled[0]["style_ref"]["source"] == "none"
    after = client.get(f"/api/reviews/{rid}").json()
    assert after["status"] == "draft" and after["polished"] == ""


def test_repolish_after_cancel_drops_old_input_result(client, monkeypatch):
    """취소 → 초안은 그대로 두고 별점·문항 답만 바꿈 → 다시 첨삭: 앞 작업의 늦은 결과는 버리고 새 입력으로 다시 첨삭한다."""
    review = _create(client, photos=0, answers=json.dumps({"usage_period": "2주"}))
    rid = review["id"]
    client.post(f"/api/reviews/{rid}/polish")
    provider = worker.get_provider()
    real = provider.polish_review
    seen = []

    def change_midway(request, photos):
        seen.append((request.rating, request.answers.get("usage_period")))
        if len(seen) == 1:
            assert client.post(f"/api/reviews/{rid}/cancel").json()["status"] == "draft"
            changed = client.patch(f"/api/reviews/{rid}", json={"rating": 2, "answers": {"usage_period": "한 달"}})
            assert changed.status_code == 200, changed.text
            assert client.post(f"/api/reviews/{rid}/polish").json()["status"] == "polishing"
        return real(request, photos)

    monkeypatch.setattr(provider, "polish_review", change_midway)
    monkeypatch.setattr(worker, "get_provider", lambda: provider)
    assert worker.process_review() is True
    after = client.get(f"/api/reviews/{rid}").json()
    assert after["status"] == "polishing" and after["polished"] == ""  # 옛 입력 결과는 저장하지 않고 대기열에 남는다
    assert worker.process_review() is True
    done = client.get(f"/api/reviews/{rid}").json()
    # 짧으면 한 번 더 부르므로 호출 수는 고정이 아니다. 앞 작업은 옛 입력, 다시 한 첨삭은 새 입력
    assert seen[0] == (4, "2주") and seen[-1] == (2, "한 달")
    assert done["status"] == "polished" and done["polished"].startswith("한 달 써 봤어요.")
    assert worker.process_review() is False


# ---------------------------------------------------------------- 첨삭 워커

def test_worker_polishes_with_fake_and_trial_notice(client):
    review = _create(client, photos=1, kind="trial", answers=json.dumps({"usage_period": "2주", "seller": "down"}))
    client.post(f"/api/reviews/{review['id']}/polish")
    # process_one()은 대기 글(posts)을 먼저 집어서 다른 파일이 남긴 글이 있으면 후기를 건너뛴다. 후기 큐만 본다
    assert worker.process_review() is True
    done = client.get(f"/api/reviews/{review['id']}").json()
    assert done["status"] == "polished" and done["error"] == ""
    assert done["polished"].startswith("2주 써 봤어요.")
    assert "발이 덜 아파요." in done["polished"]
    assert done["polished"].endswith(TRIAL_NOTICE) and done["polished"].count(TRIAL_NOTICE) == 1
    assert 0 < len(done["title"]) <= REVIEW_TITLE_MAX
    assert done["draft"] == DRAFT_TEXT.strip()
    assert worker.process_review() is False


def test_worker_failure_keeps_draft_and_quota_keeps_queue(client, monkeypatch):
    review = _create(client, photos=0)
    rid = review["id"]
    client.post(f"/api/reviews/{rid}/polish")

    class Broken:
        def polish_review(self, request, photos):
            raise AIError("AI가 응답하지 않았어요.")

    class Quota:
        def polish_review(self, request, photos):
            raise AIQuotaError("사용 한도를 넘었어요.")

    monkeypatch.setattr(worker, "get_provider", lambda: Quota())
    assert worker.process_review() is True
    waiting = client.get(f"/api/reviews/{rid}").json()
    assert waiting["status"] == "polishing" and "한도" in waiting["error"]

    monkeypatch.setattr(worker, "get_provider", lambda: Broken())
    assert worker.process_review() is True
    failed = client.get(f"/api/reviews/{rid}").json()
    assert failed["status"] == "failed" and "첨삭하지 못했어요" in failed["error"]
    assert failed["draft"] == DRAFT_TEXT.strip()
    # 실패한 후기는 다시 첨삭할 수 있다
    assert client.post(f"/api/reviews/{rid}/polish").json()["status"] == "polishing"


def test_worker_sends_blurred_photo_and_body_info(client, monkeypatch):
    client.put("/api/reviews/settings", json={"height_cm": 170, "weight_kg": 60, "usual_size": "M"})
    review = _create(client, platform="musinsa", photos=0,
                     files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))], photo_blur=["1"],
                     product_url="https://www.musinsa.com/products/1")
    seen = {}
    provider = worker.get_provider()
    real = provider.polish_review

    def spy(request, photos):
        seen["request"], seen["photos"] = request, photos
        return real(request, photos)

    monkeypatch.setattr(provider, "polish_review", spy)
    monkeypatch.setattr(worker, "get_provider", lambda: provider)
    client.post(f"/api/reviews/{review['id']}/polish")
    _drain()
    assert seen["photos"][0].name.endswith(".blur.jpg")
    assert seen["request"].body.lines() == ["키 170cm", "몸무게 60kg", "평소 사이즈 M"]
    assert client.get(f"/api/reviews/{review['id']}").json()["polished"].startswith("키 170cm")


# ---------------------------------------------------------------- 등록 전 검사(BACKLOG R2·R3, 2026-11-18)

def test_coupang_approve_needs_rating(client):
    review = _create(client, photos=0, rating="")
    rid = review["id"]
    assert review["rating"] is None
    _set(rid, status="polished", polished="첨삭본", final_text="첨삭본")
    response = client.post(f"/api/reviews/{rid}/approve", json={"final_text": "등록할 글"})
    assert response.status_code == 422 and "별점" in response.json()["detail"]
    assert client.get(f"/api/reviews/{rid}").json()["status"] == "polished"  # 그대로
    client.patch(f"/api/reviews/{rid}", json={"rating": 5})
    assert client.post(f"/api/reviews/{rid}/approve", json={"final_text": "등록할 글"}).json()["status"] == "approved"


def test_musinsa_is_posted_by_hand_not_approved(client):
    review = _create(client, photos=0, platform="musinsa")
    rid = review["id"]
    _set(rid, status="polished", polished="첨삭본", final_text="첨삭본")
    response = client.post(f"/api/reviews/{rid}/approve", json={"final_text": "등록할 글"})
    assert response.status_code == 409 and "직접 등록했어요" in response.json()["detail"]
    assert client.get(f"/api/reviews/{rid}").json()["status"] == "polished"
    done = client.post(f"/api/reviews/{rid}/manual-posted", json={"final_text": " 최종 글 ", "title": "편해요"}).json()
    assert done["status"] == "posted" and done["final_text"] == "최종 글" and done["title"] == "편해요"
    assert done["posted_at"] and "직접 등록" in done["post_detail"]
    assert client.post(f"/api/reviews/{rid}/manual-posted", json={"final_text": "x"}).status_code == 409  # 이미 등록됨
    other = _create(client, photos=0, platform="musinsa")
    assert client.post(f"/api/reviews/{other['id']}/manual-posted", json={"final_text": " "}).status_code == 422


def test_peer_samples_skip_photo_only_and_show_option(client):
    """2026-11-18 첫 실제 상품 페이지 읽기(sync 5): 사진형 리뷰는 글이 비고, 여러 기종 공통 상품은 옵션이 제각각."""
    from app.ai.reviews import peer_topics
    from app.reviews import peer_texts, polish_request

    review = _create(client, photos=0, option_text="아이폰 15")
    with SessionLocal() as session:
        row = session.get(models.ProductReview, review["id"])
        row.peer_reviews = [{"rating": 5, "text": "", "option": "갤럭시 S24"},
                            {"rating": 4, "text": "그립감이 좋아요", "option": "갤럭시 S24 사이즈"},
                            {"rating": 5, "text": "색이 예뻐요"}]
        assert peer_texts(row) == ["(별 4) 그립감이 좋아요", "(별 5) 색이 예뻐요"]  # 글 없는 리뷰는 뺌
        request = polish_request(session, row)
        assert request.style_samples == ["(별 4 · 옵션: 갤럭시 S24 사이즈) 그립감이 좋아요", "(별 5) 색이 예뻐요"]
        assert "사이즈" not in request.peer_topics  # 옵션 글자는 자주 나오는 항목 세기에 넣지 않는다
        assert peer_topics(peer_texts(row)) == request.peer_topics
        session.rollback()
    prompt = build_review_prompt(request)
    assert "- 옵션: 아이폰 15" in prompt and "옵션마다 다른 이야기는 참고하지 않는다" in prompt


# ---------------------------------------------------------------- 지시문·정리

def test_prompt_rules_for_coupang():
    request = ReviewRequest(platform="coupang", kind="purchase", draft="좋아요", product_name="깔창", rating=5,
                            answers={"seller": "up", "usage_period": "한 달", "checks": ["가벼워요", "재구매"]},
                            photo_count=3)
    prompt = build_review_prompt(request)
    assert "쿠팡" in prompt and "상품 품질 중심" in prompt and f"{REVIEW_TITLE_MAX}자 이하" in prompt
    assert "- 사용 기간: 한 달" in prompt and "- 빠른 체크: 가벼워요, 재구매" in prompt
    assert "seller" not in prompt and "up" not in prompt.split("사용자 초안")[0].replace("upload", "")
    assert "만들지 않는다" in prompt and "사진이 3장" in prompt
    assert "700자 이상" in prompt and "초안이 짧으면 결과도 짧게" not in prompt
    assert "산 계기" in prompt and "해요체" in prompt and "이모지는 0~3개" in prompt
    assert "말투 샘플" not in prompt and "다른 구매자 리뷰" not in prompt  # 샘플이 없으면 기본 말투


def test_finish_review_clips_title_and_text():
    request = ReviewRequest(platform="coupang", kind="purchase", draft="초안")
    raw = ReviewDraft(text="첫 문단\n\n\n둘째   문단", title="아주 긴 한줄 요약이 서른 자를 훌쩍 넘어가서 잘려야 하는 경우예요")
    done = finish_review(raw, request)
    assert done.text == "첫 문단\n\n둘째 문단"
    assert len(done.title) <= REVIEW_TITLE_MAX and not done.title.endswith(" ")
    assert finish_review(ReviewDraft(text="", title=""), request).text == "초안"


# ---------------------------------------------------------------- 사진

def test_photo_add_remove_reorder_blur(client):
    review = _create(client, photos=2)
    rid = review["id"]
    added = client.post(f"/api/reviews/{rid}/photos", files=[("photos", ("c.jpg", _jpeg("teal"), "image/jpeg"))]).json()
    ids = [p["id"] for p in added["photos"]]
    assert len(ids) == 3
    reordered = client.put(f"/api/reviews/{rid}/photos/order", json={"photo_ids": [ids[2], ids[0], ids[1]]}).json()
    assert [p["id"] for p in reordered["photos"]] == [ids[2], ids[0], ids[1]]
    assert client.put(f"/api/reviews/{rid}/photos/order", json={"photo_ids": ids[:2]}).status_code == 422
    removed = client.delete(f"/api/reviews/{rid}/photos/{ids[0]}").json()
    assert [(p["id"], p["position"]) for p in removed["photos"]] == [(ids[2], 1), (ids[1], 2)]
    blurred = client.patch(f"/api/reviews/{rid}/photos/{ids[1]}", json={"blur_faces": True}).json()
    photo = next(p for p in blurred["photos"] if p["id"] == ids[1])
    assert photo["blur_faces"] and photo["url"].endswith("?b=1")
    assert client.get(photo["url"]).status_code == 200
    many = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(9)]
    assert client.post(f"/api/reviews/{rid}/photos", files=many).status_code == 422


def test_failed_photo_add_leaves_no_files(client, monkeypatch):
    """사진 추가가 중간에 실패하면(둘째 사진이 깨짐, 저장 직전 오류) 먼저 써 둔 파일을 지운다. 있던 사진은 그대로."""
    from app.reviews import api as review_api

    review = _create(client, photos=1)
    rid = review["id"]
    folder = Path(get_settings().upload_dir) / "reviews" / str(rid)

    def files():
        return sorted(path.name for path in folder.iterdir())

    before = files()
    assert len(before) == 1
    bad = [("photos", ("ok.jpg", _jpeg("teal"), "image/jpeg")), ("photos", ("bad.jpg", b"not an image", "image/jpeg"))]
    refused = client.post(f"/api/reviews/{rid}/photos", files=bad, data={"photo_blur": ["1", "0"]})
    assert refused.status_code == 400 and "bad.jpg" in refused.json()["detail"]
    assert files() == before  # 첫째 사진 파일(가린 파일 포함)이 남지 않는다
    assert len(client.get(f"/api/reviews/{rid}").json()["photos"]) == 1

    real_commit = review_api.Session.commit

    def broken_commit(self):  # 새 사진 행을 저장하려는 커밋만 실패시킨다(로그인 확인 같은 다른 커밋은 그대로)
        if any(isinstance(row, models.ProductReviewPhoto) for row in self.new):
            raise RuntimeError("db down")
        return real_commit(self)

    with monkeypatch.context() as patch, pytest.raises(RuntimeError):  # 파일은 다 썼는데 저장이 실패
        patch.setattr(review_api.Session, "commit", broken_commit)
        client.post(f"/api/reviews/{rid}/photos", files=bad[:1])
    assert files() == before
    # 그 뒤 추가는 평소처럼 된다
    added = client.post(f"/api/reviews/{rid}/photos", files=bad[:1]).json()
    assert len(added["photos"]) == 2 and len(files()) == 2
    assert all(client.get(photo["url"]).status_code == 200 for photo in added["photos"])


def test_delete_removes_photo_folder(client):
    review = _create(client, photos=1)
    folder = Path(get_settings().upload_dir) / "reviews" / str(review["id"])
    assert folder.is_dir()
    assert client.delete(f"/api/reviews/{review['id']}").status_code == 204
    assert not folder.exists()
    assert client.get(f"/api/reviews/{review['id']}").status_code == 404


# ---------------------------------------------------------------- 체형 설정

def test_settings_roundtrip_and_validation(client):
    assert client.get("/api/reviews/settings").json() == {"height_cm": None, "weight_kg": None, "usual_size": "", "auto_sync": True, "daily_sync_hour": 10}
    saved = client.put("/api/reviews/settings", json={"height_cm": 172, "weight_kg": None, "usual_size": " L "}).json()
    assert saved == {"height_cm": 172, "weight_kg": None, "usual_size": "L", "auto_sync": True, "daily_sync_hour": 10}
    assert client.get("/api/reviews/settings").json() == saved
    assert client.put("/api/reviews/settings", json={"height_cm": 20}).status_code == 422


# ---------------------------------------------------------------- 쇼핑몰에서 가져온 '작성할 상품'(todo)

def test_todo_item_becomes_draft_when_draft_written(client):
    with SessionLocal() as session:
        user = session.scalars(select(models.User).where(models.User.username == "_local")).first()
        review = models.ProductReview(
            owner_id=user.id, platform="coupang", kind="purchase", status="todo", source_key="900111",
            product_name="바디인솔 1+1", option_text="옐로우, 275-280", image_url="https://thumbnail.coupangcdn.com/a.jpg",
            review_url="https://my.coupang.com/productreview/register?completedOrderVendorItemId=900111",
        )
        session.add(review)
        session.commit()
        rid = review.id
    listed = client.get("/api/reviews?status=todo").json()
    assert [r["id"] for r in listed] == [rid]
    item = listed[0]
    assert item["source_key"] == "900111" and item["review_url"].startswith("https://my.coupang.com/")
    assert item["image_url"] and item["delivered_at"] is None and item["draft"] == ""
    # 사진만 넣어도 todo 그대로, 초안을 적으면 draft
    with_photo = client.post(f"/api/reviews/{rid}/photos", files=[("photos", ("a.jpg", _jpeg(), "image/jpeg"))]).json()
    assert with_photo["status"] == "todo"
    assert client.patch(f"/api/reviews/{rid}", json={"rating": 5}).json()["status"] == "todo"
    assert client.post(f"/api/reviews/{rid}/polish").status_code == 422  # 초안 없음
    drafted = client.patch(f"/api/reviews/{rid}", json={"draft": DRAFT_TEXT}).json()
    assert drafted["status"] == "draft" and drafted["product_name"] == "바디인솔 1+1"
    assert client.post(f"/api/reviews/{rid}/polish").json()["status"] == "polishing"
    _drain()
    assert client.get(f"/api/reviews/{rid}").json()["status"] == "polished"


# ---------------------------------------------------------------- 길이·말투 샘플·보강(2026-11-17 '성의 없음' 개선)

def test_prompt_uses_peer_reviews_first_then_blog_samples():
    from app.ai.reviews import STYLE_SAMPLE_CHARS, peer_topics

    peers = ["(별 5) 쿠션이 푹신하고 두께도 적당해요. " + "가" * 900, "(별 4) 두꺼워서 신발이 꽉 껴요. 냄새는 없어요."]
    request = ReviewRequest(platform="coupang", kind="trial", draft="평발이라 샀어요", style_source="peers",
                            style_samples=peers, peer_topics=peer_topics(peers))
    prompt = build_review_prompt(request)
    assert "다른 구매자 리뷰(참고만)" in prompt and "자주 나오는 항목: 두께" in prompt
    assert "그대로 옮기지 않는다" in prompt and "이 사용자 것처럼 쓰지 않는다" in prompt
    assert "가" * STYLE_SAMPLE_CHARS not in prompt  # 편당 앞부분만
    blog = build_review_prompt(ReviewRequest(platform="coupang", kind="purchase", draft="좋아요", style_source="blog",
                                             style_samples=[f"블로그 글 {TRIAL_NOTICE}", "두 번째 글"]))
    assert "말투 샘플" in blog and "[샘플 2]" in blog and TRIAL_NOTICE not in blog.split("말투 샘플")[1]


def test_prompt_order_product_info_then_user_input_then_peers():
    from app.ai.reviews import PRODUCT_INFO_RULES

    request = ReviewRequest(platform="coupang", kind="purchase", draft="평발인데 잘 맞았어요", product_name="아치 깔창",
                            rating=4, answers={"usage_period": "2주", "checks": ["설명과 같아요"], "recommend_for": "평발"},
                            photo_count=2, product_info="아치형 깔창\n소재: EVA", style_source="peers",
                            style_samples=["(별 5) 두께가 적당해요"], peer_topics=["두께"])
    prompt = build_review_prompt(request)
    order = ["1. 상품 정보", "- 상품: 아치 깔창", "아치형 깔창\n소재: EVA", "2. 사용자 입력", "- 별점: 4/5", "- 사용 기간: 2주",
             "- 빠른 체크: 설명과 같아요", "- 추천 대상: 평발", "- 사진: 2장", "평발인데 잘 맞았어요", "3. 다른 구매자 리뷰(참고만)",
             "(별 5) 두께가 적당해요", "사실 규칙"]
    positions = [prompt.index(text) for text in order]
    assert positions == sorted(positions)
    assert PRODUCT_INFO_RULES in prompt and "아치형 깔창이라고 되어 있는데 평발인 저한테 잘 맞았어요" in prompt
    assert "그대로 옮기지 않고" in prompt and "700자 이상" in prompt and "해요체" in prompt
    plain = build_review_prompt(ReviewRequest(platform="coupang", kind="purchase", draft="좋아요"))
    assert "상품 정보 쓰는 법" not in plain and "판매자 설명" not in plain and "1. 상품 정보" in plain


def test_polish_request_includes_product_info(client):
    from app.reviews import polish_request

    review = _create(client, photos=0)
    with SessionLocal() as session:
        row = session.get(models.ProductReview, review["id"])
        row.product_info = "아치형 깔창"
        assert polish_request(session, row).product_info == "아치형 깔창"
        session.rollback()


def test_peer_topics_counts_reviews():
    from app.ai.reviews import peer_topics

    assert peer_topics(["쿠션이 푹신", "두께가 얇아요 쿠션 좋음", "냄새가 나요"]) == ["쿠션감"]
    assert peer_topics(["사이즈가 작아요"]) == ["사이즈"]
    assert peer_topics([]) == []


def test_style_samples_order_peer_then_blog(client):
    from app.reviews import style_samples

    review = _create(client, photos=0)
    with SessionLocal() as session:
        row = session.get(models.ProductReview, review["id"])
        assert style_samples(session, row) == ("", [])
        session.add(models.StyleSample(owner_id=row.owner_id, title="블로그", body="블로그 말투예요 " * 10))
        session.commit()
        source, texts = style_samples(session, row)
        assert source == "blog" and len(texts) == 1
        row.peer_reviews = [{"rating": 5, "text": "짧은 리뷰"}, {"rating": 4, "text": "긴 리뷰 " * 30}, {"text": ""}]
        source, texts = style_samples(session, row)
        assert source == "peers" and texts[0].startswith("(별 4) 긴 리뷰") and len(texts) == 2
        session.rollback()
        for sample in session.scalars(select(models.StyleSample)):
            session.delete(sample)
        session.commit()
    detail = client.get(f"/api/reviews/{review['id']}").json()
    assert detail["style_ref"] == {"source": "none", "count": 0, "peer_count": 0, "topics": [], "peer_read_at": None,
                                  "product_info": ""}


def test_worker_retries_short_result_once(client, monkeypatch):
    from app.ai.reviews import REVIEW_TEXT_MIN

    calls = []

    class Short:
        def polish_review(self, request, photos):
            calls.append(request.short_result)
            text = "짧아요." if not request.short_result else "조금 더 긴 글이에요. " * 10
            return ReviewDraft(text=text, title="요약")

    monkeypatch.setattr(worker, "get_provider", lambda: Short())
    review = _create(client, photos=0)
    client.post(f"/api/reviews/{review['id']}/polish")
    assert worker.process_review() is True
    assert calls == ["", "짧아요."]  # 한 번만 보강, 직전 결과를 넘긴다
    done = client.get(f"/api/reviews/{review['id']}").json()
    assert done["status"] == "polished" and done["polished"].startswith("조금 더 긴 글")
    assert len(done["polished"]) < REVIEW_TEXT_MIN  # 그래도 짧으면 그대로(화면이 안내)

    class Long:
        def polish_review(self, request, photos):
            calls.append(request.short_result)
            return ReviewDraft(text="충분히 긴 글이에요. " * 80, title="요약")

    calls.clear()
    monkeypatch.setattr(worker, "get_provider", lambda: Long())
    client.post(f"/api/reviews/{review['id']}/polish")
    worker.process_review()
    assert calls == [""]  # 700자를 넘으면 보강하지 않는다
