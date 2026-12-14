"""블로그 별점 없애기(2026-12-14, 이슈 #29, 리비전 0045): 별점 칸을 읽는 곳이 모두 빠졌는지.

[메인] infra 검토 조건 3: API 응답(글 목록·글 하나·버전 기록), 화면 타입(frontend/lib/api), 카드뉴스
(collections_api·cards 렌더), 복사·미리보기(BodyPreview의 :::rating 무시), AI 지시문(build_prompt).
상품 후기(product_reviews.rating, frontend/lib/api/reviews.ts, app/reviews)는 대상이 아니다.
"""

import dataclasses
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import models, worker
from app.ai.base import CollectionStore, Memo, StoreInfo, build_collection_prompt, build_prompt, CollectionRequest
from app.cards import CardStore

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
OLD_BODY = "## 맛\n\n[사진1]\n\n:::rating\n맛: 국물이 시원해요\n가성비: 양이 많아요\n:::\n\n끝 문단"


def _rating_keys(value) -> list[str]:
    """JSON 안 어디든 rating으로 시작하는 키."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).startswith("rating"):
                found.append(key)
            found += _rating_keys(item)
    elif isinstance(value, list):
        for item in value:
            found += _rating_keys(item)
    return found


def _photo() -> list:
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "tan").save(buf, "JPEG")
    return [("photos", ("1.jpg", buf.getvalue(), "image/jpeg"))]


def test_model_has_no_rating_columns():
    assert not [c.name for c in models.Post.__table__.columns if c.name.startswith("rating")]


def test_api_responses_have_no_rating_keys(client: TestClient):
    created = client.post("/api/posts", files=_photo(), data={"store_name": "가게", "rating_taste": "5"})
    assert created.status_code == 201, created.text
    while worker.process_one():
        pass
    post_id = created.json()["id"]
    # 직접 고치기로 버전 하나를 남긴다
    assert client.patch(f"/api/posts/{post_id}", json={"body": OLD_BODY}).status_code == 200
    versions = client.get(f"/api/posts/{post_id}/versions").json()
    assert versions
    responses = [
        created.json(),
        client.get(f"/api/posts/{post_id}").json(),
        client.get("/api/posts?scope=all").json(),
        versions,
        client.get(f"/api/posts/{post_id}/versions/{versions[0]['id']}").json(),
        client.put(f"/api/posts/{post_id}/store", json={"store_phone": "02-1"}).json(),
    ]
    collection = client.post("/api/collections", json={"title": "모음", "post_ids": [post_id]})
    assert collection.status_code == 201, collection.text
    responses += [collection.json(), client.get(f"/api/collections/{collection.json()['id']}").json()]
    for response in responses:
        assert _rating_keys(response) == [], json.dumps(response, ensure_ascii=False)[:300]
    # 이 파일이 만든 대기 모음이 다른 테스트의 워커에 잡히지 않게 실패로 돌린다
    from app.db import SessionLocal

    with SessionLocal() as session:
        row = session.get(models.Collection, collection.json()["id"])
        row.status = models.FAILED
        session.commit()


def test_cards_and_collection_prompt_have_no_rating():
    assert "rating" not in {f.name for f in dataclasses.fields(CardStore)}
    assert "rating_taste" not in {f.name for f in dataclasses.fields(CollectionStore)}
    prompt = build_collection_prompt(CollectionRequest("모음", [CollectionStore(post_id=1, name="가게")]))
    assert "별점" not in prompt
    cards_dir = ROOT / "backend" / "app" / "cards"
    for path in cards_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert ".rating" not in text and "_stars" not in text and "STAR_W" not in text, path.name
    api = (ROOT / "backend" / "app" / "collections_api.py").read_text(encoding="utf-8")
    assert "rating_taste" not in api and "pick.rating" not in api


@pytest.mark.parametrize("style", ["plain", "naver", "review", "ref:1"])
def test_prompt_has_no_rating_section(style):
    memo = Memo("가게", "", "", "", decor_style=style, store=StoreInfo(name="가게"), reference_skeleton="[사진]\n[별점 줄] 1줄")
    prompt = build_prompt(memo, 1)
    assert "[별점]" not in prompt and "`:::rating`으로 시작" not in prompt and "/5" not in prompt
    assert "별점(점수, ⭐, `:::rating`)은 쓰지 마" in prompt
    assert not hasattr(memo, "ratings")


def test_frontend_types_and_screens_do_not_read_ratings():
    """화면 코드(상품 후기 빼고)에 rating_ 칸·RATING_FIELDS가 남아 있지 않다."""
    offenders = []
    for folder in ("lib", "components", "app"):
        for path in (FRONTEND / folder).rglob("*.ts*"):
            rel = path.relative_to(FRONTEND).as_posix()
            if "node_modules" in rel or rel.startswith("app/reviews/") or rel == "lib/api/reviews.ts":
                continue
            text = path.read_text(encoding="utf-8")
            if re.search(r"rating_(taste|value|mood|access)|RATING_FIELDS|ratingRows", text):
                offenders.append(rel)
    assert offenders == []
    preview = (FRONTEND / "components" / "BodyPreview.tsx").read_text(encoding="utf-8")
    # 예전 글의 :::rating 블록은 미리보기(blockHtml)·글자 복사(bodyForPaste) 모두에서 빈 문자열
    assert len(re.findall(r'case "rating":\s*\n\s*return "";', preview)) == 2


def _node_bodypreview(script: str) -> str:
    """BodyPreview.tsx를 typescript로 옮겨 node에서 돌린다. 프런트 패키지가 없으면 건너뛴다(CI 백엔드 일)."""
    ts = FRONTEND / "node_modules" / "typescript"
    node = shutil.which("node")
    if not ts.is_dir() or not node:
        pytest.skip("frontend/node_modules(typescript) 또는 node 없음")
    runner = f"""
const ts = require({json.dumps(str(ts))});
const fs = require('fs'); const Module = require('module'); const path = require('path');
const src = fs.readFileSync({json.dumps(str(FRONTEND / 'components' / 'BodyPreview.tsx'))}, 'utf8');
const out = ts.transpileModule(src, {{ compilerOptions: {{ module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020 }} }}).outputText;
const m = new Module('BodyPreview', module); m.paths = Module._nodeModulePaths({json.dumps(str(FRONTEND))});
m._compile(out, path.join({json.dumps(str(FRONTEND))}, 'components', 'BodyPreview.js'));
const B = m.exports;
{script}
"""
    result = subprocess.run([node, "-e", runner], capture_output=True, text=True, timeout=60, cwd=FRONTEND)
    assert result.returncode == 0, result.stderr
    return result.stdout


CTX = {"decor_style": "plain", "store_name": "", "store_address": "", "store_phone": "", "store_hours": "",
       "store_transit": "", "store_parking": "", "tags": []}


def test_bodypreview_ignores_old_rating_and_places_store_later():
    store = dict(CTX, store_name="도담", store_address="수원시 팔달구 효원로 1")
    script = f"""
const body = {json.dumps(OLD_BODY)};
console.log(JSON.stringify({{
  paste: B.bodyForPaste(body, {json.dumps(CTX)}),
  html: B.bodyAsHtml(body, {json.dumps(CTX)}),
  later: B.bodyForPaste(body, {json.dumps(store)}),
  emptyMarker: B.bodyForPaste("[가게정보]\\n\\n문단", {json.dumps(CTX)}),
  marker: B.bodyForPaste("문단\\n\\n[가게정보]", {json.dumps(store)}),
}}));
"""
    out = json.loads(_node_bodypreview(script))
    # 예전 :::rating 블록은 글자·서식 복사 모두에서 조용히 빠진다
    for text in (out["paste"], out["html"]):
        assert "국물이 시원해요" not in text and "⭐" not in text and "rating" not in text and "별점" not in text
    assert out["paste"] == "맛\n\n(사진 1)\n\n끝 문단"
    # 가게 정보가 비면 [가게정보]는 안 보이고, 나중에 적으면 첫 사진 바로 뒤(본문에 자리가 없어도)
    assert out["emptyMarker"] == "문단"
    assert out["later"].startswith("맛\n\n(사진 1)\n\n도담\n\n📍위치 : \n\n수원시 팔달구 효원로 1")
    assert out["marker"].startswith("문단\n\n도담")  # 자리가 있으면 그 자리에(한 번만)
    assert out["marker"].count("도담") == 1
