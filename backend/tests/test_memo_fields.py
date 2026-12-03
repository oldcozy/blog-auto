"""메모 칸이 업로드 → 글 → 지시문으로 빠짐없이 가는지, 업로드·다시 쓰기의 검사 결과가 그대로인지 고정한다.

메모 칸 목록을 한 곳(schemas.MemoFields, ai.base.post_to_memo)으로 모을 때(2026-12-03) 지시문이 한 글자도 바뀌지 않게
지시문 전체의 해시를 적어 둔다. 지시문 문구를 일부러 고쳤으면 해시를 새로 적는다.
"""
import hashlib
import io

from PIL import Image

from app import worker
from app.ai.base import build_prompt
from app.db import SessionLocal


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), "skyblue").save(buf, "JPEG")
    return buf.getvalue()


def _photos(count: int = 2):
    return [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(count)]


FULL_MEMO = {
    "place": " 서울 성수 카페 소금 ",
    "impression": "  창가 자리가 좋았다 ",
    "highlights": "소금빵\n라떼",
    "direction": "성수역 3번 출구",
    "decor_style": "review",
    "extra_request": " 짧게 써 주세요 ",
    "store_name": "소금 ",
    "store_address": "서울 성동구 성수이로 1",
    "store_phone": "02-000-0000",
    "store_hours": "11:00~21:00\n월 휴무",
    "store_transit": "성수역 도보 5분",
    "store_parking": "주차 불가",
    "rating_taste": "5",
    "rating_value": "4",
    "rating_mood": "3",
    "rating_access": "0",
}

PROMPT_AFTER_UPLOAD = "2b0b990a08feaed17b1430921bc87e6bd6c86128d830b93eeb75fd8e41a2715d"
PROMPT_AFTER_REGENERATE = "ebcea88ff563c0c9ade78f96fed76da33fd6144fbc98ad4a5958337e01b75d8b"


def _prompt(post_id: int) -> str:
    job = worker._PostJob(post_id)
    with SessionLocal() as session:
        assert job.prepare(session)
    return build_prompt(job.memo, len(job.photo_paths), job.style_samples)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_upload_memo_reaches_prompt_unchanged(client):
    data = dict(FULL_MEMO, notes=["첫 사진 메모 ", ""])
    created = client.post("/api/posts", files=_photos(), data=data)
    assert created.status_code == 201, created.text
    post = created.json()
    # 글자는 앞뒤 공백을 떼고, 별점은 숫자로 저장한다
    assert post["place"] == "서울 성수 카페 소금" and post["store_name"] == "소금"
    assert post["extra_request"] == "짧게 써 주세요" and post["rating_taste"] == 5 and post["rating_access"] == 0
    assert [p["note"] for p in post["photos"]] == ["첫 사진 메모", ""]
    prompt = _prompt(post["id"])
    for text in ("서울 성수 카페 소금", "창가 자리가 좋았다", "소금빵", "성수역 3번 출구", "짧게 써 주세요",
                 "성수이로 1", "02-000-0000", "월 휴무", "도보 5분", "주차 불가", "첫 사진 메모"):
        assert text in prompt
    assert _sha(prompt) == PROMPT_AFTER_UPLOAD

    while worker.process_one():  # 초안이 있어야 다시 쓸 수 있다
        pass
    # 다시 쓰기: 보낸 칸만 바뀌고(앞뒤 공백 뗌), null은 그대로 둔다
    again = client.post(f"/api/posts/{post['id']}/regenerate", json={
        "place": " 성수 카페 소금 2호점 ", "store_phone": None, "rating_value": 2, "decor_style": "plain",
    })
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["place"] == "성수 카페 소금 2호점" and body["store_phone"] == "02-000-0000"
    assert body["rating_value"] == 2 and body["decor_style"] == "plain" and body["impression"] == "창가 자리가 좋았다"
    assert _sha(_prompt(post["id"])) == PROMPT_AFTER_REGENERATE

    client.post(f"/api/posts/{post['id']}/cancel")
    client.delete(f"/api/posts/{post['id']}")


def _upload_error(client, **data):
    response = client.post("/api/posts", files=_photos(1), data=data)
    return response.status_code, response.json()


def test_upload_validation_errors_are_unchanged(client):
    assert _upload_error(client, place="가" * 201) == (422, {"detail": [{
        "type": "string_too_long", "loc": ["body", "place"], "msg": "String should have at most 200 characters",
        "input": "가" * 201, "ctx": {"max_length": 200},
    }]})
    assert _upload_error(client, store_phone="1" * 51)[1]["detail"][0]["loc"] == ["body", "store_phone"]
    assert _upload_error(client, extra_request="가" * 1001)[1]["detail"][0]["ctx"] == {"max_length": 1000}
    assert _upload_error(client, rating_mood="6") == (422, {"detail": [{
        "type": "less_than_equal", "loc": ["body", "rating_mood"], "msg": "Input should be less than or equal to 5",
        "input": "6", "ctx": {"le": 5},
    }]})
    assert _upload_error(client, rating_taste="좋음")[1]["detail"][0]["type"] == "int_parsing"
    # 컨셉은 한국어 문구 하나로 알린다(길이와 상관없이)
    from app.models import DECOR_STYLE_ERROR

    assert _upload_error(client, decor_style="fancy") == (422, {"detail": DECOR_STYLE_ERROR})
    assert _upload_error(client, decor_style="x" * 80) == (422, {"detail": DECOR_STYLE_ERROR})


def test_regenerate_validation_errors_are_unchanged(client):
    created = client.post("/api/posts", files=_photos(1)).json()
    worker.process_one()
    url = f"/api/posts/{created['id']}/regenerate"
    too_long = client.post(url, json={"store_name": "가" * 201})
    assert too_long.status_code == 422 and too_long.json()["detail"][0]["loc"] == ["body", "store_name"]
    bad_rating = client.post(url, json={"rating_access": -1})
    assert bad_rating.status_code == 422 and bad_rating.json()["detail"][0]["type"] == "greater_than_equal"
    from app.models import DECOR_STYLE_ERROR

    bad_style = client.post(url, json={"decor_style": "fancy"})
    error = bad_style.json()["detail"][0]
    assert bad_style.status_code == 422 and error["type"] == "value_error" and error["loc"] == ["body", "decor_style"]
    assert error["msg"] == f"Value error, {DECOR_STYLE_ERROR}"
    long_style = client.post(url, json={"decor_style": "x" * 61})
    assert long_style.status_code == 422 and long_style.json()["detail"][0]["ctx"] == {"max_length": 60}
    client.delete(f"/api/posts/{created['id']}")
