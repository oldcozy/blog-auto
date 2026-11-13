"""분량을 메모 양으로 정하기, 반복/해설 금지 규칙, 참고 뼈대 줄이기, 워커의 참고 글 제목 기록."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import models, worker
from app.ai.base import LENGTH_MAX, Memo, Ratings, body_length, build_prompt, memo_chars
from app.db import SessionLocal
from app.main import app
from app.references import fit_skeleton

# 실제 참고 글(사진 13장, 인용구+굵게 요약, 사진마다 기본 1~3줄+구분선)의 뼈대 모양
LONG_SKELETON = "\n".join(
    ["[사진] ← 첫 사진(대표 이미지일 수 있음)", "[기본] 1줄 (줄당 약 45자)", "[기본] 1줄 (줄당 약 37자)", "[구분선]",
     "[인용구]", "[굵게] 7줄 (줄당 약 17자)", "[구분선]", "[인용구]"]
    + ["[사진]", "[기본] 1줄 (줄당 약 43자)", "[기본] 1줄 (줄당 약 44자)", "[구분선]"] * 4
    + ["[사진]", "[기본] 1줄 (줄당 약 29자)", "[기본] 1줄 (줄당 약 21자)"] * 4
    + ["[구분선]", "[인용구]", "[사진]", "[기본] 1줄 (줄당 약 26자)", "[사진]", "[기본] 2줄 (줄당 약 40자)", "[구분선]"]
    + ["[사진]", "[사진]", "[기본] 3줄 (줄당 약 44자)", "[구분선]", "[인용구]", "[별점 줄] 1줄 (줄당 약 47자)", "[지도]"]
)

CASE = Memo(
    "앙호두 구미송정점",
    "남편이랑 지나가다 갔는데 호두과자 맛있었다.",
    "고구마와 앙버터가 맛있고 앙버터 꼭먹어야함 강조 앙버터는 따뜻한거랑 믹스 안되고 따로 주문해야됨",
    "",
    photo_notes=[""] * 5,
    decor_style="ref:auto",
    ratings=Ratings(5, 5, 3, 3),
)


def test_length_follows_memo_and_photos():
    assert memo_chars(Memo(" 가 나 ", "다", "", "", photo_notes=["라 마"])) == 5
    short = body_length(Memo("카페", "", "", ""), 2, "naver")
    case = body_length(CASE, 5, "ref")
    rich = body_length(Memo("카페", "좋았다 " * 80, "라떼 " * 40, "", photo_notes=["메모 하나"] * 8), 8, "ref")
    assert short[0] < short[1] <= 600
    assert short[1] < case[1] < rich[1]
    assert case[1] < 1100  # 메모가 짧은 사례는 예전 1000~1600자보다 훨씬 짧게
    assert rich[1] == LENGTH_MAX["ref"]
    assert body_length(Memo("카페", "좋았다 " * 200, "", ""), 10, "naver")[1] == LENGTH_MAX["naver"]


def test_prompt_has_length_and_no_repeat_rules():
    for style in ("naver", "plain", "review"):
        prompt = build_prompt(Memo("카페", "", "", "", decor_style=style), 2)
        low, high = body_length(Memo("카페", "", "", ""), 2, style)
        assert f"{low}~{high}자(메모 양과 사진 수로 정한 분량" in prompt
        assert "메모가 짧으면 글도 짧아도 돼" in prompt and "강조 블록에서 1번, 본문에서 1번까지만" in prompt
        assert "'~적어둡니다', '사진 속 ~'" in prompt and "사진을 묘사하지 마" in prompt


def test_fit_skeleton_shrinks_long_reference():
    fitted = fit_skeleton(LONG_SKELETON, 5)
    assert fitted.startswith("(참고 글은 사진 13장, 이번 글은 사진 5장.")
    assert "← 첫 사진" not in fitted
    assert "[굵게] 7줄" in fitted and "<도입부>" in fitted and "<마무리부>" in fitted and "[지도]" in fitted
    assert "이번 글에서는 사진 3장에 맞춰 반복" in fitted  # 마무리부 사진 2장을 뺀 나머지
    assert fitted.count("[사진]") < LONG_SKELETON.count("[사진]") / 2
    assert len(fitted.splitlines()) < len(LONG_SKELETON.splitlines()) / 2


def test_fit_skeleton_with_too_few_photos_and_without_repeats():
    assert "이 틀은 빼고" in fit_skeleton(LONG_SKELETON, 1)
    plain = "[사진] ← 첫 사진(대표 이미지일 수 있음)\n[가운데] 2줄 (줄당 약 15자)\n[가운데] 1줄 (줄당 약 15자)\n[스티커] (네이버 스티커: 사용자가 직접 넣음)\n[지도]"
    assert fit_skeleton(plain, 3) == "(참고 글은 사진 1장, 이번 글은 사진 3장)\n[가운데] 3줄 (줄당 약 15자)\n[지도]"


def test_prompt_uses_fitted_skeleton_not_stored_one():
    prompt = build_prompt(Memo(**{**CASE.__dict__, "reference_skeleton": LONG_SKELETON}), 5)
    assert "[참고 구성]\n" + fit_skeleton(LONG_SKELETON, 5) in prompt
    assert LONG_SKELETON not in prompt
    assert "[인용구] → `> 문장`" in prompt


def _photo() -> list:
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), "green").save(buf, "JPEG")
    return [("photos", ("1.jpg", buf.getvalue(), "image/jpeg"))]


@pytest.fixture
def refs():
    with TestClient(app) as client:
        with SessionLocal() as session:
            long_ref = models.ReferenceStyle(url="https://m.blog.naver.com/t/100000001", title="가" * 250, skeleton=LONG_SKELETON)
            session.add(long_ref)
            session.commit()
            ids = [long_ref.id]
        yield client, ids
        with SessionLocal() as session:
            for ref_id in ids:
                row = session.get(models.ReferenceStyle, ref_id)
                if row:
                    session.delete(row)
            session.commit()


def _drain(client: TestClient, post_id: int) -> dict:
    while worker.process_one():
        pass
    return client.get(f"/api/posts/{post_id}").json()


def test_worker_records_reference_title(refs, caplog):
    client, (ref_id,) = refs
    caplog.set_level("INFO", logger="worker")
    post = client.post("/api/posts", files=_photo(), data={"decor_style": f"ref:{ref_id}"}).json()
    assert _drain(client, post["id"])["reference_title"] == "가" * 200
    chosen = [r for r in caplog.records if r.getMessage() == f"reference {ref_id} chosen"]
    assert chosen and chosen[0].reference_id == ref_id and chosen[0].job_id == post["id"]

    # 참고 컨셉이 아니면 비운다(다시 생성)
    client.post(f"/api/posts/{post['id']}/regenerate", json={"decor_style": "naver"})
    assert _drain(client, post["id"])["reference_title"] == ""


def test_auto_revision_keeps_same_reference(refs):
    client, ids = refs
    with SessionLocal() as session:
        # 제목이 200자를 넘는 글은 잘린 제목으로 다시 찾을 수 없으므로 이 시험에서는 뺀다
        session.delete(session.get(models.ReferenceStyle, ids[0]))
        session.commit()
        for n in range(3):
            ref = models.ReferenceStyle(url=f"https://m.blog.naver.com/t/20000000{n}", title=f"자동 참고 {n}", skeleton=LONG_SKELETON)
            session.add(ref)
            session.commit()
            ids.append(ref.id)
    post = client.post("/api/posts", files=_photo(), data={"decor_style": "ref:auto"}).json()
    title = _drain(client, post["id"])["reference_title"]
    assert title
    for _ in range(3):
        client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
        assert _drain(client, post["id"])["reference_title"] == title
