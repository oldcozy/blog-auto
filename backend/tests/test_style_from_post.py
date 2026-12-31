"""올린 글을 말투 샘플로 넣고 빼기(이슈 #239, #252)."""
import pytest
from fastapi.testclient import TestClient

from app import models
from app.ai.base import Memo, build_prompt, plain_body
from app.db import SessionLocal
from app.trials.post_link import notice_for_post
from tests.test_accounts import _post, accounts  # noqa: F401  (accounts는 fixture)

LINE = "주말에 다녀왔는데요, 진짜 좋았음. "


def _set(post_id: int, body: str, status: str = models.PUBLISHED, title: str = "청주 카페 | 후기") -> None:
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.title, post.body, post.status = title, body, status
        session.commit()


@pytest.fixture
def mine(accounts):  # noqa: F811
    a, b, _ = accounts
    post_id = _post(a)["id"]
    _set(post_id, LINE * 10)
    return a, b, post_id


def _url(post_id: int) -> str:
    return f"/api/style-samples/post/{post_id}"


def _samples(client: TestClient) -> list[dict]:
    return client.get("/api/style-samples").json()


def test_add_twice_then_remove(mine):
    a, _, post_id = mine
    assert a.get(_url(post_id)).json() == {"sample_id": None, "blocked": ""}
    sample_id = a.post(_url(post_id)).json()["sample_id"]
    assert a.post(_url(post_id)).json()["sample_id"] == sample_id
    assert a.get(_url(post_id)).json()["sample_id"] == sample_id
    assert [(s["id"], s["title"]) for s in _samples(a)] == [(sample_id, "청주 카페 | 후기")]
    assert a.delete(f"/api/style-samples/{sample_id}").status_code == 204
    assert a.get(_url(post_id)).json() == {"sample_id": None, "blocked": ""}


def test_marks_are_removed_and_long_body_is_not_cut(mine):
    a, _, post_id = mine
    body = "\n\n".join([
        "## 소제목", "[사진1]", "[가게정보]", "[지도]", "---", ":::center", "가운데 **굵게** ==형광== {파랑:파란 글}", ":::",
        "> 강조", LINE * 300, "맨 끝 문장",
    ])
    _set(post_id, body, title="가" * 300)
    assert a.post(_url(post_id)).status_code == 200
    sample = _samples(a)[0]
    assert sample["body"] == "\n\n".join(["소제목", "가운데 굵게 형광 파란 글", "강조", (LINE * 300).strip(), "맨 끝 문장"])
    assert len(sample["title"]) == 200


def test_full_keeps_old_samples(mine):
    a, _, post_id = mine
    ids = [a.post("/api/style-samples", json={"body": str(i) * 100}).json()["id"] for i in range(5)]
    assert a.get(_url(post_id)).json() == {"sample_id": None, "blocked": "full"}
    refused = a.post(_url(post_id))
    assert refused.status_code == 400 and "5편까지" in refused.json()["detail"]
    assert [s["id"] for s in _samples(a)] == ids


def test_short_post_is_refused(mine):
    a, _, post_id = mine
    _set(post_id, "[사진1]\n\n" + "가" * 99)
    assert a.get(_url(post_id)).json()["blocked"] == "short"
    refused = a.post(_url(post_id))
    assert refused.status_code == 400 and "100자" in refused.json()["detail"]
    assert _samples(a) == []


@pytest.mark.parametrize("status", [models.DRAFT, models.APPROVED])
def test_unpublished_post_is_refused(mine, status):
    a, _, post_id = mine
    _set(post_id, LINE * 10, status=status)
    assert a.post(_url(post_id)).status_code == 409
    assert _samples(a) == []


def test_others_post_is_forbidden(mine):
    a, b, post_id = mine
    assert b.get(_url(post_id)).status_code == 403
    assert b.post(_url(post_id)).status_code == 403
    assert _samples(a) == [] and _samples(b) == []
    assert a.post(_url(999999)).status_code == 404


PARAGRAPHS = "\n\n\n".join(["## 첫 소제목", LINE * 3 + "\n" + LINE, "[사진1]", "  ", LINE * 3])


def test_paragraphs_stay_and_reach_the_prompt(mine):
    a, _, post_id = mine
    _set(post_id, PARAGRAPHS.replace("\n", "\r\n"))
    a.post(_url(post_id))
    body = _samples(a)[0]["body"]
    assert body == "\n\n".join(["첫 소제목", (LINE * 3).strip() + "\n" + LINE.strip(), (LINE * 3).strip()])
    assert body in build_prompt(Memo("", "", "", ""), 1, [body])


@pytest.mark.parametrize("source", [None, models.TRIAL_SOURCE_MUSINSA, "other"])
def test_app_notice_is_left_out(mine, source):
    """post_link가 실제로 붙이는 줄이 빠지는지 본다(문구를 바꾸면 여기서 걸린다)."""
    a, _, post_id = mine
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.payment = models.PAYMENT_SPONSORED
        if source is not None:
            session.add(models.Trial(owner_id=post.owner_id, url="https://example.com/1", source=source, source_key="1", post_id=post_id))
        session.flush()
        body = notice_for_post(session, post_id, LINE * 10)
        session.commit()
    assert "무상으로 제공받아" in body
    _set(post_id, body)
    a.post(_url(post_id))
    assert _samples(a)[0]["body"] == (LINE * 10).strip()


def test_users_own_similar_sentences_stay(mine):
    a, _, post_id = mine
    own = [
        "이 글은 업체로부터 무상으로 제공받아 솔직하게 작성한 후기입니다.",  # 인용이 아닌 사용자의 문장
        "> 이 글은 업체로부터 무상으로 제공받아 원고료와 함께 작성한 후기입니다.",  # 고친 문구
    ]
    _set(post_id, "\n\n".join([LINE * 10, *own]))
    a.post(_url(post_id))
    assert _samples(a)[0]["body"] == "\n\n".join([(LINE * 10).strip(), own[0], own[1][2:]])


def test_sample_added_the_old_way_is_not_added_twice(mine):
    a, _, post_id = mine
    body = PARAGRAPHS + "\n\n---\n\n> 이 글은 업체로부터 무상으로 제공받아 솔직하게 작성한 후기입니다."
    _set(post_id, body)
    old = a.post("/api/style-samples", json={"body": plain_body(body, len(body))}).json()["id"]
    assert a.get(_url(post_id)).json() == {"sample_id": old, "blocked": ""}
    assert a.post(_url(post_id)).json()["sample_id"] == old
    assert [s["id"] for s in _samples(a)] == [old]
