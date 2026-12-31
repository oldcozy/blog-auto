"""꾸미기 스타일과 가게 정보: 저장, 검증, 다시 쓰기, 지시문 반영."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import worker
from app.ai.base import SAMPLE_REFERENCE_NOTE, Memo, StoreInfo, build_prompt
from app.main import app


def _photo() -> list:
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "skyblue").save(buf, "JPEG")
    return [("photos", ("1.jpg", buf.getvalue(), "image/jpeg"))]

def _drain() -> None:
    """대기 글을 모두 처리한다. 앞선 테스트가 남긴 대기 글이 있으면 process_one()이 그것을 먼저 집어
    이 테스트의 글이 '작성 중'으로 남던 순서 의존(test_proofread 뒤에 돌면 실패)을 없앤다."""
    while worker.process_one():
        pass


def test_default_style_is_plain_and_store_info_is_saved(client: TestClient):
    data = {"place": "대게집", "store_name": " 대게멋진날 ", "store_hours": "평일 16:00 ~ 23:00\n주말 10:00 ~ 24:00"}
    created = client.post("/api/posts", files=_photo(), data=data)
    assert created.status_code == 201, created.text
    post = created.json()
    # 2026-12-14부터 참고 블로그를 고르지 않으면 담백하게(예전 기본은 네이버 감성)
    assert post["decor_style"] == "plain"
    assert post["store_name"] == "대게멋진날"
    assert post["store_hours"] == "평일 16:00 ~ 23:00\n주말 10:00 ~ 24:00"
    assert post["store_phone"] == ""

    _drain()
    body = client.get(f"/api/posts/{post['id']}").json()["body"]
    # 담백하게: 꾸미기 블록 없이 [가게정보] 자리만
    assert "[가게정보]" in body and ":::center" not in body and "> " not in body


def test_old_naver_style_still_works(client: TestClient):
    """예전 글의 컨셉(naver)은 그대로 읽히고 그 규칙으로 다시 쓴다."""
    created = client.post("/api/posts", files=_photo(), data={"decor_style": "naver", "store_name": "가게"})
    assert created.status_code == 201 and created.json()["decor_style"] == "naver"
    _drain()
    body = client.get(f"/api/posts/{created.json()['id']}").json()["body"]
    assert "[가게정보]" in body and ":::center" in body and "> " in body


def test_plain_style_without_store_info(client: TestClient):
    """가게 정보 없이도 초안이 나오고, 나중에 적을 수 있게 [가게정보] 자리는 둔다(비어 있으면 화면이 그리지 않는다)."""
    created = client.post("/api/posts", files=_photo(), data={"decor_style": "plain"})
    assert created.status_code == 201, created.text
    _drain()
    post = client.get(f"/api/posts/{created.json()['id']}").json()
    assert post["status"] == "draft" and post["store_name"] == ""
    assert "[가게정보]" in post["body"] and ":::center" not in post["body"]


def test_unknown_style_is_rejected(client: TestClient):
    response = client.post("/api/posts", files=_photo(), data={"decor_style": "fancy"})
    assert response.status_code == 422


def test_regenerate_can_change_style_and_store_info(client: TestClient):
    created = client.post("/api/posts", files=_photo(), data={"decor_style": "plain"}).json()
    _drain()
    response = client.post(
        f"/api/posts/{created['id']}/regenerate", json={"decor_style": "naver", "store_phone": " 031-000-0000 "}
    )
    assert response.status_code == 200, response.text
    assert response.json()["decor_style"] == "naver"
    assert response.json()["store_phone"] == "031-000-0000"
    assert client.post(f"/api/posts/{created['id']}/regenerate", json={"decor_style": "fancy"}).status_code == 422
    # 다른 테스트의 워커 처리 순서에 끼어들지 않도록 대기열을 비운다
    _drain()


def test_prompt_includes_store_info_and_style_rules():
    store = StoreInfo(name="대게멋진날", phone="031-223-0110", hours="평일 16:00 ~ 23:00\n주말 10:00 ~ 24:00")
    naver = build_prompt(Memo("대게", "", "", "", decor_style="naver", store=store), 1)
    assert "- 이름: 대게멋진날" in naver
    assert "- 영업시간: 평일 16:00 ~ 23:00 / 주말 10:00 ~ 24:00" in naver
    assert "- 위치:" not in naver  # 비어 있는 항목은 넣지 않는다
    assert "[꾸미기: 네이버 감성]" in naver and "`[가게정보]`를 한 번 넣고" in naver

    plain = build_prompt(Memo("대게", "", "", "", decor_style="plain"), 1)
    assert "[꾸미기: 담백하게]" in plain and "[가게 정보]\n" not in plain
    # 가게 정보가 없어도 자리는 넣게 하고(나중에 적으면 앱이 채움), 가게 정보를 지어내지 말게 한다
    assert "`[가게정보]` 자리만 한 번 넣어 두고" in plain and "지어내지 마" in plain
    assert "`[가게정보]`는 넣지 마" not in plain


def test_missing_reference_falls_back_to_plain():
    """참고 글을 고르지 않았거나(지워짐) 뼈대가 없으면 담백하게 규칙으로 쓴다(2026-12-14 사용자 결정)."""
    for style in ("ref:999", "ref:1,2", "ref:auto"):
        prompt = build_prompt(Memo("대게", "", "", "", decor_style=style), 1)
        assert "[꾸미기: 담백하게]" in prompt and "[꾸미기: 네이버 감성]" not in prompt


def test_shape_from_reference_and_tone_from_samples_only_when_both():
    sample = ["제가 쓴 글입니다. " * 10]
    ref = Memo("대게", "", "", "", decor_style="ref:1", reference_skeleton="[가운데] 2줄 (줄당 약 15자)")
    both = build_prompt(ref, 1, sample)
    assert SAMPLE_REFERENCE_NOTE + "\n" in both
    for one in (build_prompt(ref, 1), build_prompt(ref, 1, []), build_prompt(Memo("대게", "", "", ""), 1, sample),
                build_prompt(Memo("대게", "", "", "", decor_style="ref:1"), 1, sample)):  # 참고 글이 지워짐
        assert SAMPLE_REFERENCE_NOTE not in one


def test_samples_take_priority_for_emoji_amount():
    assert "샘플을 우선해" in build_prompt(Memo("", "", "", ""), 1, ["제가 쓴 글입니다. " * 10])
    assert "샘플을 우선해" not in build_prompt(Memo("", "", "", ""), 1, [])


def test_review_concept_with_extra_store_fields_and_no_ratings(client: TestClient):
    data = {
        "decor_style": "review",
        "store_name": "예시식당",
        "store_address": "수원시 예시로 1",
        "store_transit": "수원시청역 8번 출구 도보 5분",
        "store_parking": "지하주차장 2시간 무료",
        "rating_taste": "5",
        "rating_access": "4",
    }
    created = client.post("/api/posts", files=_photo(), data=data)
    assert created.status_code == 201, created.text
    post = created.json()
    # 별점은 2026-12-14에 없앴다: 예전 화면이 보내도 무시하고 응답에도 없다
    assert post["decor_style"] == "review" and not any(key.startswith("rating") for key in post)
    assert post["store_transit"].startswith("수원시청역") and post["store_parking"].startswith("지하")

    _drain()
    body = client.get(f"/api/posts/{post['id']}").json()["body"]
    assert ":::title" in body and "[지도]" in body and "[해시태그]" not in body and "{파랑:" in body
    assert ":::rating" not in body


def test_old_rating_fields_are_ignored(client: TestClient):
    assert client.post("/api/posts", files=_photo(), data={"rating_taste": "6"}).status_code == 201
    _drain()  # 대기 글을 남기면 다른 테스트의 process_one()이 이 글을 먼저 집는다


def test_review_prompt_rules():
    store = StoreInfo(name="예시식당", transit="역에서 5분", parking="가능")
    prompt = build_prompt(Memo("예시", "", "", "", decor_style="review", store=store), 2)
    assert "[꾸미기: 맛집 리뷰형]" in prompt and "소제목(##)은 쓰지 마" in prompt and "자(메모 양과 사진 수로 정한 분량" in prompt
    assert "- 찾아가는 길: 역에서 5분" in prompt and "- 주차: 가능" in prompt
    # 별점은 없앴다(2026-12-14): 지시문에 별점 칸이나 :::rating 서식을 넣지 않고, 쓰지 말라고만 한다
    for text in (prompt, build_prompt(Memo("예시", "", "", ""), 1)):
        assert "[별점]" not in text and "`:::rating`으로 시작" not in text and "별점(점수, ⭐, `:::rating`)은 쓰지 마" in text
