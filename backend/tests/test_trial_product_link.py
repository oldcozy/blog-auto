"""무신사 체험단 후기의 상품 링크·상품명·옵션 기본값(docs/tasks/musinsa-trial-review.md, 2026-11-27).
결과 확인이 당첨 카드 썸네일(image_url)과 무신사가 정한 옵션을 채우고, from-trial이 세 칸을 채운다.
대상 사이트·실제 Aside에 접근하지 않는다."""

from app import models
from app.db import SessionLocal
from app.main import app
from app.reviews import first_option, router
from app.trials.schemas import musinsa_product_url
from tests.test_trial_after import add_trial, trial_row
from tests.test_trial_agent_bridge import bridge
from tests.test_trial_review_due import _submit, add_review, client, no_daily_pick  # noqa: F401 (픽스처)

if not any(getattr(route, "path", "").startswith("/api/reviews") for route in app.routes):
    app.include_router(router)

CARD_IMG = "https://image.msscdn.net/images/goods_img/20261109/7742885/7742885_17942101869957_500.png"
THUMB_IMG = "https://image.msscdn.net/thumbnails/images/goods_img/20261109/7742885/7742885_17942101869957_big.png?w=200"
PRODUCT = "https://www.musinsa.com/products/7742885"


def test_musinsa_product_url():
    assert musinsa_product_url(CARD_IMG) == PRODUCT
    assert musinsa_product_url(THUMB_IMG) == PRODUCT
    assert musinsa_product_url("https://image.msscdn.net/images/event_banner/2026/a.png") == ""
    assert musinsa_product_url("https://image.msscdn.net/images/goods_img/2026/7742885/a.png") == ""  # 날짜 8자리 아님
    assert musinsa_product_url("") == "" and musinsa_product_url(None) == ""


def test_first_option_keeps_slash_options():
    assert first_option("M/95, 없으면 L/100") == "M/95"
    assert first_option("BLACK(39) / 055") == "BLACK(39) / 055"
    assert first_option("110") == "110"
    assert first_option("1순위: M/95\n2순위: L/100") == "M/95"
    assert first_option("1) 블랙 L → 그레이 L") == "블랙 L"
    assert first_option("- 260 > 265") == "260"
    assert first_option("M/95 없으면 L/100") == "M/95"


def test_check_fills_image_and_won_option_without_blank_overwrite(client):
    plain = add_trial(41, status="selected", history_id="215000041", options="105, 110")
    banner = add_trial(42, status="selected", history_id="215000042", options="M/95",
                       image_url="https://image.msscdn.net/images/event_banner/a.png")
    kept = add_trial(43, status="selected", history_id="215000043", options="L", image_url=CARD_IMG)
    ended = add_trial(44, status="selected", history_id="215000044", options="S")
    other = THUMB_IMG.replace("7742885", "1111111")
    _submit(client, [
        {"history_id": "215000041", "tab": "당첨", "title": "상품 41", "result": "selected", "option": "110",
         "image_url": CARD_IMG},
        {"history_id": "215000042", "tab": "당첨", "title": "상품 42", "result": "selected", "option": "",
         "image_url": THUMB_IMG},
        {"history_id": "215000043", "tab": "당첨", "title": "상품 43", "result": "selected",
         "image_url": other},
        {"history_id": "215000044", "tab": "종료", "title": "상품 44", "result": "selected", "option": "XL",
         "image_url": CARD_IMG},
    ], mode="full")
    assert (trial_row(plain).image_url, trial_row(plain).options) == (CARD_IMG, "110")
    assert (trial_row(banner).image_url, trial_row(banner).options) == (THUMB_IMG, "M/95")  # 빈 옵션으로 안 덮음
    assert (trial_row(kept).image_url, trial_row(kept).options) == (CARD_IMG, "L")  # goods_img가 이미 있으면 그대로
    assert (trial_row(ended).image_url, trial_row(ended).options) == ("", "S")  # 당첨 탭 카드만


def test_check_ignores_non_goods_image(client):
    trial_id = add_trial(45, status="selected", history_id="215000045")
    _submit(client, [{"history_id": "215000045", "tab": "당첨", "title": "상품 45", "result": "selected",
                      "image_url": "https://image.msscdn.net/images/event_banner/a.png"}], mode="full")
    assert trial_row(trial_id).image_url == ""


def test_check_imports_new_win_card_with_image(client):
    _submit(client, [{"history_id": "215000046", "tab": "당첨", "title": "새로 당첨된 니트", "result": "selected",
                      "option": "BLACK(39) / 055", "image_url": CARD_IMG}], mode="full")
    with SessionLocal() as session:
        trial = session.query(models.Trial).filter_by(history_id="215000046").one()
        assert (trial.image_url, trial.options) == (CARD_IMG, "BLACK(39) / 055")


def test_agent_check_item_and_prompt_carry_image_url():
    item = bridge.check_item({"result": "selected", "title": "x", "image_url": CARD_IMG})
    assert item["image_url"] == CARD_IMG
    assert "image_url" not in bridge.check_item({"result": "selected", "title": "x", "image_url": "javascript:x"})
    assert "image_url" not in bridge.check_item({"result": "selected", "title": "x", "image_url": "https://a.b/" + "x" * 1000})
    text = bridge.check_prompt({"id": 1, "mode": "incremental", "trials": [], "known": []})
    assert '"image_url"' in text and "썸네일" in text


def test_from_trial_fills_link_name_option(client):
    trial_id = add_trial(47, status="selected", title="르포스 [액티브히트] 남성 기모 발열 내의 상하세트",
                         options="M/95, 없으면 L/100", image_url=CARD_IMG)
    response = client.post(f"/api/reviews/from-trial/{trial_id}")
    assert response.status_code == 201, response.text
    review = response.json()["review"]
    assert review["product_url"] == PRODUCT
    assert review["product_name"] == "르포스 [액티브히트] 남성 기모 발열 내의 상하세트"
    assert review["option_text"] == "M/95"


def test_from_trial_fills_only_blank_fields_of_existing_review(client):
    trial_id = add_trial(48, status="selected", title="발열 내의", options="110", image_url=CARD_IMG)
    blank = add_review(trial_id)
    with SessionLocal() as session:
        session.get(models.ProductReview, blank).option_text = "105(직접 적음)"
        session.commit()
    review = client.post(f"/api/reviews/from-trial/{trial_id}").json()["review"]
    assert review["id"] == blank
    assert (review["product_url"], review["product_name"], review["option_text"]) == (PRODUCT, "발열 내의", "105(직접 적음)")

    posted_trial = add_trial(49, status="posted", title="발열 내의 2", options="110", image_url=CARD_IMG)
    posted = add_review(posted_trial, status="posted")
    review = client.post(f"/api/reviews/from-trial/{posted_trial}").json()["review"]
    assert review["id"] == posted
    assert (review["product_url"], review["product_name"], review["option_text"]) == ("", "", "")
