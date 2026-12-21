"""글 옵션(docs/tasks/post-options.md)의 AI 쪽: 추가 요청, 참고 글 여러 개, AI에게 보내는 사진 경로,
본문 해시태그 빼기, 제목 `장소 | 문구` 형식. (백엔드 쪽은 test_post_options.py)"""

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import images, models, worker
from app.ai.base import (
    Draft,
    Memo,
    Revision,
    StoreInfo,
    build_prompt,
    build_revise_prompt,
    fix_title,
    strip_hashtag_marker,
    title_region,
)
from app.ai.fake import FakeProvider
from app.db import SessionLocal
from app.main import app
from app.references import fit_skeleton

STORE = StoreInfo(name="공간", address="충북 청주시 상당구 목련로 106-22 공간조경 1동")


def _photo(n: int = 1) -> list:
    files = []
    for i in range(n):
        buf = io.BytesIO()
        Image.new("RGB", (200, 200), "orange").save(buf, "JPEG")
        files.append(("photos", (f"{i}.jpg", buf.getvalue(), "image/jpeg")))
    return files

def _drain(client: TestClient, post_id: int) -> dict:
    while worker.process_one():
        pass
    return client.get(f"/api/posts/{post_id}").json()


# ---------- 1. 추가 요청 ----------


def test_extra_request_goes_into_prompt_only_when_given():
    memo = Memo("공간", "좋았다", "", "", extra_request="  사진 위주로 짧게 써줘  ")
    prompt = build_prompt(memo, 2)
    assert "[추가 요청]\n사진 위주로 짧게 써줘\n" in prompt
    assert "[추가 요청]은 블로그 주인이" in prompt and "없는 사실을 넣으라는 요청" in prompt
    plain = build_prompt(Memo("공간", "좋았다", "", ""), 2)
    assert "[추가 요청]" not in plain


def test_extra_request_is_kept_in_revise_prompt():
    memo = Memo("공간", "", "", "", extra_request="반말로")
    request = Revision("더 짧게", Draft("공간 | 후기", "본문", ["t"], ["c"]))
    prompt = build_revise_prompt(memo, 1, [], request, photos_attached=False)
    assert "[추가 요청]\n반말로" in prompt and "[수정 요청]\n더 짧게" in prompt


def test_worker_passes_extra_request(client: TestClient):
    created = client.post("/api/posts", files=_photo(), data={"place": "공간", "extra_request": "메뉴 위주로"})
    assert created.status_code == 201, created.text
    assert "(추가 요청: 메뉴 위주로)" in _drain(client, created.json()["id"])["body"]


# ---------- 2. 참고 글 여러 개 ----------


@pytest.fixture
def refs(client):
    ids = []
    with SessionLocal() as session:
        for n in range(3):
            ref = models.ReferenceStyle(url=f"https://m.blog.naver.com/t/30000000{n}", title=f"여러 참고 {n}", skeleton="[사진]\n[기본] 2줄 (줄당 약 30자)")
            session.add(ref)
            session.commit()
            ids.append(ref.id)
    yield ids
    with SessionLocal() as session:
        for ref_id in ids:
            row = session.get(models.ReferenceStyle, ref_id)
            if row:
                session.delete(row)
        session.commit()


def test_pick_reference_from_several(refs):
    a, b, c = refs
    with SessionLocal() as session:
        picked = {worker._pick_reference(session, f"ref:{a},{b}", "", {}).id for _ in range(30)}
        assert picked <= {a, b} and len(picked) == 2  # 고른 것 중에서만, 무작위
        # 수정 요청 때는 지금 초안이 따른 글을 다시 쓴다
        for _ in range(5):
            assert worker._pick_reference(session, f"ref:{a},{b}", "여러 참고 1", {}).id == b
        # 지금 글이 후보에 없으면(다른 참고 글 이름) 후보 중에서 고른다
        assert worker._pick_reference(session, f"ref:{a},{b}", "여러 참고 2", {}).id in {a, b}
        # 하나만 고른 예전 형식, auto도 그대로
        assert worker._pick_reference(session, f"ref:{c}", "여러 참고 0", {}).id == c
        assert worker._pick_reference(session, "ref:auto", "여러 참고 2", {}).id == c
        # 일부가 지워졌으면 남은 것에서
        session.delete(session.get(models.ReferenceStyle, a))
        session.commit()
        assert worker._pick_reference(session, f"ref:{a},{b}", "", {}).id == b
        session.delete(session.get(models.ReferenceStyle, b))
        session.commit()
        assert worker._pick_reference(session, f"ref:{a},{b}", "", {}) is None  # 기본 꾸미기


# ---------- 3. AI에게 보내는 사진 ----------


def test_worker_sends_display_paths(client: TestClient, monkeypatch):
    # _drain은 시험 DB에 남은 다른 대기 글(다른 시험 파일이 만든 것)도 처리하므로
    # 이 글의 호출만 골라 본다(xdist에서 파일 순서에 따라 깨지던 것, 2026-12-21)
    place = "사진경로시험"
    sent: list[tuple[str, list[Path]]] = []

    class Provider(FakeProvider):
        def generate(self, memo, photos, style_samples):
            sent.append((memo.place, list(photos)))
            return super().generate(memo, photos, style_samples)

    monkeypatch.setattr(worker, "get_provider", lambda: Provider())
    monkeypatch.setattr(images, "display_path", lambda photo: Path(f"/shown/{photo.id}.jpg"), raising=False)
    post = client.post("/api/posts", files=_photo(2), data={"place": place}).json()
    _drain(client, post["id"])
    mine = [photos for memo_place, photos in sent if memo_place == place]
    assert mine == [[Path(f"/shown/{p['id']}.jpg") for p in post["photos"]]]


# ---------- 4. 본문 해시태그 빼기 ----------


def test_prompts_do_not_ask_for_hashtag_marker():
    for style in ("naver", "plain", "review"):
        assert "[해시태그]" not in build_prompt(Memo("공간", "", "", "", decor_style=style, store=STORE), 2)
    skeleton = "[사진]\n[기본] 2줄 (줄당 약 30자)\n[별점 줄] 1줄 (줄당 약 40자)\n[해시태그 줄] 1줄 (줄당 약 60자)"
    prompt = build_prompt(Memo("공간", "", "", "", decor_style="ref:1", reference_skeleton=skeleton), 1)
    assert "[해시태그]" not in prompt and "[해시태그 줄] 1줄" not in prompt
    assert "[해시태그 줄]" not in fit_skeleton(skeleton, 1)


def test_strip_hashtag_marker():
    assert strip_hashtag_marker("본문\n\n:::rating\n맛: 좋음\n:::\n\n---\n\n[해시태그]\n") == "본문\n\n:::rating\n맛: 좋음\n:::"
    # 중간에 있으면 그 줄만 지우고 구분선은 남긴다
    assert strip_hashtag_marker("가\n\n[해시태그]\n\n---\n\n나") == "가\n\n---\n\n나"
    assert strip_hashtag_marker("해시태그 이야기 [해시태그]는 글자 그대로") == "해시태그 이야기 [해시태그]는 글자 그대로"


class _MessyProvider(FakeProvider):
    """형식을 어긴 제목과 [해시태그] 줄을 내는 제공자."""

    def generate(self, memo, photos, style_samples):
        draft = super().generate(memo, photos, style_samples)
        return Draft("크리스마스 대형 카페 후기", draft.body + "\n\n---\n\n[해시태그]", draft.tags, draft.captions)

    def revise(self, memo, photos, style_samples, request):
        draft = super().revise(memo, photos, style_samples, request)
        if request.whole:
            return Draft("청주 베이커리카페 | 다시 쓴 | 후기", draft.body + "\n\n[해시태그]", draft.tags, draft.captions)
        return Draft(draft.title, draft.body + "\n\n[해시태그]", draft.tags, draft.captions)


def test_worker_fixes_title_and_drops_hashtag_marker(client: TestClient, monkeypatch):
    monkeypatch.setattr(worker, "get_provider", lambda: _MessyProvider())
    data = {"place": "청주 카페", "store_name": "공간", "store_address": STORE.address}
    post = client.post("/api/posts", files=_photo(), data=data).json()
    done = _drain(client, post["id"])
    assert done["title"] == "청주 공간 | 크리스마스 대형 카페 후기"
    assert "[해시태그]" not in done["body"] and not done["body"].rstrip().endswith("---")

    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    revised = _drain(client, post["id"])
    assert revised["title"] == "청주 베이커리카페 공간 | 다시 쓴 후기"
    assert "[해시태그]" not in revised["body"]

    target = revised["body"].split("\n\n")[0]
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "고쳐 줘", "target": target})
    partial = _drain(client, post["id"])
    assert partial["title"] == revised["title"] and "[해시태그]" not in partial["body"]
    assert "(부분 수정: 고쳐 줘)" in partial["body"]


def test_fake_provider_title_has_place_format(client: TestClient):
    data = {"place": "청주 카페", "store_name": "공간", "store_address": STORE.address}
    post = client.post("/api/posts", files=_photo(), data=data).json()
    assert _drain(client, post["id"])["title"].startswith("청주 공간 | ")


# ---------- 6. 제목 형식 ----------


@pytest.mark.parametrize(
    "address, region",
    [
        ("충북 청주시 상당구 목련로 106-22", "청주"),
        ("서울특별시 강남구 역삼동 1", "서울"),
        ("서울 마포구 연남동", "서울"),
        ("부산광역시 해운대구 우동", "부산"),
        ("경기도 양평군 양서면", "양평"),
        ("제주특별자치도 제주시 애월읍", "제주"),
        ("경북 구미시 송정동", "구미"),
        ("", ""),
        ("목련로 106-22", ""),
    ],
)
def test_title_region(address, region):
    assert title_region(address) == region


@pytest.mark.parametrize(
    "title, expected",
    [
        # 형식이 맞으면 그대로(띄어쓰기만 정리)
        ("청주 베이커리카페 공간 | 크리스마스 대형 카페 내돈내산 솔직후기", "청주 베이커리카페 공간 | 크리스마스 대형 카페 내돈내산 솔직후기"),
        ("청주 베이커리카페 공간|크리스마스  후기", "청주 베이커리카페 공간 | 크리스마스 후기"),
        ("청주 베이커리카페 공간 ｜ 크리스마스 후기", "청주 베이커리카페 공간 | 크리스마스 후기"),
        # 왼쪽에 가게 이름이 없으면 붙인다
        ("청주 베이커리카페 | 크리스마스 후기", "청주 베이커리카페 공간 | 크리스마스 후기"),
        # 구분자가 없으면 지역 + 가게 이름을 왼쪽으로
        ("크리스마스 대형 카페 후기", "청주 공간 | 크리스마스 대형 카페 후기"),
        ("공간 크리스마스 대형 카페 후기", "청주 공간 | 크리스마스 대형 카페 후기"),
        ("공간감 좋은 카페 후기", "청주 공간 | 공간감 좋은 카페 후기"),
        # 여러 번이면 첫 칸만 장소, 나머지는 문구로
        ("청주 공간 | 크리스마스 | 후기", "청주 공간 | 크리스마스 후기"),
        # 문구가 비면 기본 문구
        ("청주 공간 |", "청주 공간 | 방문 후기"),
        ("", "청주 공간 | 방문 후기"),
    ],
)
def test_fix_title(title, expected):
    assert fix_title(title, Memo("청주 카페", "", "", "", store=STORE)) == expected


def test_fix_title_without_store_name_uses_place():
    memo = Memo("성수동 카페 투어", "", "", "")
    assert fix_title("주말 나들이 기록", memo) == "성수동 카페 투어 | 주말 나들이 기록"
    assert fix_title("서울 성수 카페 | 주말 기록", memo) == "서울 성수 카페 | 주말 기록"
    # 근거가 하나도 없으면 정리만 한다
    assert fix_title("  그냥   제목 ", Memo("", "", "", "")) == "그냥 제목"


@pytest.mark.parametrize(
    "title, expected",
    [("| 솔직후기", "솔직후기"), (" ｜ 주말 기록 ", "주말 기록"), ("", ""), ("카페 | 후기", "카페 | 후기")],
)
def test_fix_title_without_store_or_place_does_not_break(title, expected):
    """가게 정보 없이 초안을 먼저 만들 때(2026-12-14): 가게 이름·장소가 다 비어도 왼쪽이 빈 `| 문구`를 남기지 않는다."""
    assert fix_title(title, Memo("", "", "", "")) == expected


@pytest.mark.parametrize(
    "title, address, expected",
    [
        # BACKLOG B4: 한 줄 제목이 이미 '지역 + 업종 + 가게 이름'으로 시작하면 장소를 다시 붙이지 않는다
        ("청주 카페 앙호두 다녀왔어요", "충북 청주시 상당구 1", "청주 카페 앙호두 | 다녀왔어요"),
        # 지역이 없으면 앞에 붙인다
        ("카페 앙호두 다녀왔어요", "충북 청주시 상당구 1", "청주 카페 앙호두 | 다녀왔어요"),
        # 가게 이름 띄어쓰기가 달라도 같은 가게로 본다
        ("청주 앙 호두 호두과자 맛집", "충북 청주시 상당구 1", "청주 앙 호두 | 호두과자 맛집"),
        # 장소만 있으면 기본 문구
        ("청주 카페 앙호두", "충북 청주시 상당구 1", "청주 카페 앙호두 | 방문 후기"),
        # 가게 이름이 앞쪽에 없으면 예전처럼 지역 + 가게 이름을 왼쪽에
        ("호두과자가 맛있는 집", "충북 청주시 상당구 1", "청주 앙호두 | 호두과자가 맛있는 집"),
    ],
)
def test_fix_title_keeps_leading_place(title, address, expected):
    memo = Memo("", "", "", "", store=StoreInfo(name="앙호두", address=address))
    assert fix_title(title, memo) == expected


def test_fix_title_ignores_spacing_in_store_name():
    memo = Memo("", "", "", "", store=StoreInfo(name="카페 공간"))
    assert fix_title("청주 카페공간 | 후기", memo) == "청주 카페공간 | 후기"


def test_prompt_fixes_title_format_with_hints():
    prompt = build_prompt(Memo("청주 카페", "", "", "", store=STORE), 1)
    assert "- title: `장소 | 문구` 한 줄" in prompt and "청주 베이커리카페 공간 | 크리스마스" in prompt
    assert "장소에 쓸 값: 지역 `청주`, 가게 이름 `공간`." in prompt
    assert "장소에 쓸 값" not in build_prompt(Memo("어딘가", "", "", ""), 1)
    revise = build_revise_prompt(Memo("x", "", "", ""), 1, [], Revision("짧게", Draft("t", "b", [], [])), True)
    assert "title(`장소 | 문구` 형식 유지)" in revise
