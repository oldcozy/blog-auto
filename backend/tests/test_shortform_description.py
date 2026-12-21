"""숏폼 설명란(이슈 #7): 출처가 빨강을 빼는지, 길이 상한, 권한, 사실 목록이 없어도 깨지지 않는지, AI 표시."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import models
from app.db import SessionLocal
from app.main import app
from app.shortform import description
from tests.test_shortform import _other_user_id

SOURCES = [
    {"id": "s1", "url": "https://a.example/1", "title": "공공 자료", "org": "공공", "kind": "public"},
    {"id": "s2", "url": "https://b.example/2", "title": "빨강 쪽 자료", "org": "백과", "kind": "encyclopedia"},
    {"id": "s3", "url": "https://c.example/3", "title": "확인한 자료", "org": "언론", "kind": "news"},
    {"id": "s4", "url": "https://d.example/4", "title": "안 쓴 자료", "org": "공공", "kind": "public"},
]
CLAIMS = [
    {"id": "c1", "text": "가", "color": "green", "source_ids": ["s1"], "used": True},
    {"id": "c2", "text": "나", "color": "red", "source_ids": ["s2"], "used": True},
    {"id": "c3", "text": "다", "color": "yellow", "confirmed": True, "source_ids": ["s3"], "used": True},
    {"id": "c4", "text": "라", "color": "green", "source_ids": ["s4"], "used": False},
]
SCENES = [{"n": i, "text": f"==장면== {i}번 이야기 / 계속", "claim_ids": ["c1", "c2", "c3"] if i == 1 else []} for i in range(1, 6)]


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _clean():
    _wipe()
    yield
    _wipe()


def _wipe():
    with SessionLocal() as session:
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.commit()


def _make(owner_id=None, assets=(), **fields) -> int:
    values = dict(owner_id=owner_id, status=models.SF_SCRIPT_REVIEW, topic="다리의 비밀 이야기", title="다리가 안 무너지는 이유",
                  research={"sources": SOURCES, "claims": CLAIMS}, scenes=SCENES)
    values.update(fields)
    with SessionLocal() as session:
        sf = models.Shortform(**values)
        session.add(sf)
        session.flush()
        for scene_no, kind, ai in assets:
            session.add(models.ShortformAsset(shortform_id=sf.id, scene_no=scene_no, kind=kind, status=models.SF_ASSET_DONE,
                                              ai_generated=ai))
        session.commit()
        return sf.id


def _mine(client) -> int | None:
    """현재 사용자(계정이 없는 시험 환경에서는 _local 기본 사용자)의 id: API로 만들어 보고 알아낸다."""
    sf = client.post("/api/shortforms", json={"seed": "아이디 확인"})
    assert sf.status_code == 201, sf.text
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf.json()["id"])
        owner_id = row.owner_id
        session.delete(row)
        session.commit()
    return owner_id


def test_sources_skip_red_and_unused_and_include_confirmed(client):
    sid = _make(owner_id=_mine(client))
    data = client.get(f"/api/shortforms/{sid}/description").json()
    assert set(data) == {"youtube", "instagram", "naver"}
    text = data["youtube"]
    assert "공공 자료 - https://a.example/1" in text and "확인한 자료 - https://c.example/3" in text
    assert "빨강 쪽" not in text and "b.example" not in text and "d.example" not in text
    assert text.splitlines()[0] == "다리가 안 무너지는 이유"
    assert "장면 1번 이야기" in text and "==" not in text


def test_ai_notice_rules(client):
    me = _mine(client)
    unknown = _make(owner_id=me)  # 올린 것이 없으면 모르니 넣는다
    ai = _make(owner_id=me, assets=[(1, "upload_video", True), (2, "upload", False)])
    human = _make(owner_id=me, assets=[(1, "upload", False), (2, "card", False)])
    get = lambda i: client.get(f"/api/shortforms/{i}/description").json()["youtube"]  # noqa: E731
    assert description.AI_NOTICE in get(unknown) and description.AI_NOTICE in get(ai)
    assert description.AI_NOTICE not in get(human)


def test_length_limits_and_hashtags(client):
    many = [{"id": f"s{i}", "url": f"https://e.example/{i}" + "x" * 900, "title": "긴 제목 " * 30} for i in range(20)]
    claims = [{"id": f"c{i}", "color": "green", "source_ids": [f"s{i}"]} for i in range(20)]
    scenes = [{"n": 1, "text": "가" * 5000, "claim_ids": [c["id"] for c in claims]}]
    sid = _make(owner_id=_mine(client), research={"sources": many, "claims": claims}, scenes=scenes, title="제" * 100)
    data = client.get(f"/api/shortforms/{sid}/description").json()
    for key, limit in description.LIMITS.items():
        assert 0 < len(data[key]) <= limit
    assert description.AI_NOTICE in data["naver"]  # 짧아도 AI 표시는 남는다
    tags = [w for w in data["youtube"].split() if w.startswith("#")]
    assert 3 <= len(tags) <= 5


def test_no_research_or_scenes_does_not_break(client):
    sid = _make(owner_id=_mine(client), research=None, scenes=None, topic="", title="", seed="육교")
    data = client.get(f"/api/shortforms/{sid}/description").json()
    assert all(data[k] for k in data) and "출처" not in data["youtube"]
    broken = _make(owner_id=_mine(client), research={"sources": "x", "claims": [None, {"source_ids": 3}]}, scenes=[None, {"text": None}])
    assert client.get(f"/api/shortforms/{broken}/description").status_code == 200


def test_others_can_view_and_missing_is_404(client):
    sid = _make(owner_id=_other_user_id())
    assert client.get(f"/api/shortforms/{sid}/description").status_code == 200
    assert client.get("/api/shortforms/999999/description").status_code == 404
