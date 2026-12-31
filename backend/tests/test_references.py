"""참고 블로그: 주소 정규화, 구성 뼈대 추출(문장 미저장), 등록 API, 컨셉 반영."""

import io
import re
import urllib.error
import urllib.request

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import references, worker
from app.ai.base import Memo, build_prompt
from app.main import app

# 실제 글 대신 쓰는 작은 스마트에디터 HTML(문장은 시험용)
SAMPLE = """<meta property="og:title" content="시험 글 제목">
<div class="se-main-container">
<div class="se-component se-image"><img></div>
<div class="se-component se-text"><p class="se-text-paragraph se-text-paragraph-align-center"><span>비밀 문장 하나입니다</span></p>
<p class="se-text-paragraph se-text-paragraph-align-center"><span>비밀 문장 둘</span></p></div>
<div class="se-component se-horizontalLine"></div>
<div class="se-component se-text"><p class="se-text-paragraph se-text-paragraph-align-center"><span class="se-fs-fs24" style="font-weight:bold">가게이름</span></p>
<p class="se-text-paragraph se-text-paragraph-align-center"><b><span style="color:#0076c8">파란 강조</span></b></p>
<p class="se-text-paragraph se-text-paragraph-align-center"><span>맛 ⭐⭐⭐⭐⭐</span></p></div>
<div class="se-component se-sticker"></div>
<div class="se-component se-placesMap"></div>
<div class="se-component se-text"><p class="se-text-paragraph"><span>#하나 #둘 #셋</span></p></div>
</div>"""


def test_normalize_url_accepts_only_naver_blog_posts():
    assert references.normalize_url("https://m.blog.naver.com/someone_1/224475466552") == ("someone_1", "224475466552")
    assert references.normalize_url("https://blog.naver.com/PostView.naver?blogId=abc&logNo=12345678") == ("abc", "12345678")
    for bad in ["https://example.com/a/123456", "ftp://blog.naver.com/a/123456", "https://m.blog.naver.com/onlyid", "http://localhost:8000/x/123456"]:
        with pytest.raises(references.ReferenceError_):
            references.normalize_url(bad)


def test_skeleton_keeps_structure_but_not_sentences():
    skeleton = references.extract_skeleton(SAMPLE)
    assert references.extract_title(SAMPLE) == "시험 글 제목"
    assert "비밀 문장" not in skeleton and "가게이름" not in skeleton and "파란 강조" not in skeleton
    lines = skeleton.splitlines()
    assert lines[0].startswith("[사진]") and "대표 이미지" in lines[0]
    assert "[가운데] 2줄" in skeleton and "[구분선]" in skeleton
    assert "[가운데 굵게 크기24] 1줄" in skeleton and "[가운데 굵게 파랑] 1줄" in skeleton
    assert "[별점 줄]" in skeleton and "[스티커]" in skeleton and "[지도]" in skeleton and "[해시태그 줄]" in skeleton


@pytest.fixture
def client(monkeypatch):
    def fake_fetch(url: str) -> references.Reference:
        blog_id, log_no = references.normalize_url(url)
        return references.Reference(
            url=f"https://m.blog.naver.com/{blog_id}/{log_no}", title="시험 글", skeleton=references.extract_skeleton(SAMPLE)
        )

    monkeypatch.setattr(references, "fetch", fake_fetch)
    with TestClient(app) as c:
        yield c


def _photo() -> list:
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), "green").save(buf, "JPEG")
    return [("photos", ("1.jpg", buf.getvalue(), "image/jpeg"))]


def test_reference_api_and_concept(client: TestClient):
    created = client.post("/api/references", json={"url": "https://m.blog.naver.com/tester/123456789"})
    assert created.status_code == 201, created.text
    ref = created.json()
    assert ref["title"] == "시험 글" and "[구분선]" in ref["skeleton"]
    assert client.post("/api/references", json={"url": "https://blog.naver.com/tester/123456789"}).status_code == 409
    assert client.post("/api/references", json={"url": "https://example.com/tester/123456789"}).status_code == 400
    assert any(r["id"] == ref["id"] for r in client.get("/api/references").json())

    for style in (f"ref:{ref['id']}", "ref:auto"):
        post = client.post("/api/posts", files=_photo(), data={"decor_style": style})
        assert post.status_code == 201, post.text
        assert post.json()["decor_style"] == style
        while worker.process_one():
            pass
    assert client.post("/api/posts", files=_photo(), data={"decor_style": "ref:abc"}).status_code == 422

    assert client.delete(f"/api/references/{ref['id']}").status_code == 204
    assert client.delete(f"/api/references/{ref['id']}").status_code == 404


def test_reference_prompt_uses_skeleton():
    skeleton = references.extract_skeleton(SAMPLE)
    prompt = build_prompt(Memo("시험", "", "", "", decor_style="ref:1", reference_skeleton=skeleton), 1)
    assert "[꾸미기: 참고 글 구성 따라 하기]" in prompt and "[참고 구성]\n(참고 글은 사진 1장, 이번 글은 사진 1장" in prompt
    assert "[인용구] → `> 문장`" in prompt
    assert "소제목(##)은 [참고 구성]에 있을 때만" in prompt
    # 뼈대가 없으면(참고 글이 지워짐) 담백하게로(2026-12-14 사용자 결정, 전에는 네이버 감성)
    fallback = build_prompt(Memo("시험", "", "", "", decor_style="ref:1"), 1)
    assert "[꾸미기: 담백하게]" in fallback and "[참고 구성]" not in fallback


@pytest.mark.parametrize(("error", "expected"), [
    (urllib.error.HTTPError("u", 404, "Not Found", None, None), "주소와 공개 글인지 확인"),
    (urllib.error.HTTPError("u", 503, "Unavailable", None, None), "잠시 뒤 다시"),
    (TimeoutError("timed out"), "잠시 뒤 다시"),
])
def test_fetch_failure_says_what_to_do_in_korean(monkeypatch, error, expected):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(references.ReferenceError_) as caught:
        references.fetch("https://m.blog.naver.com/tester/123456789")
    assert expected in str(caught.value) and not re.search("[A-Za-z]", str(caught.value))
