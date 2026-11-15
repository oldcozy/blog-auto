"""모음 카드 문구: 지시문 내용, Codex 결과 정리(글자 수 자르기), 가짜 제공자, 워커 처리."""

import json
import subprocess

import pytest

from app import models, worker
from app.ai import AIAuthError, AIError, AIQuotaError, CollectionRequest, CollectionStore
from app.ai import base, codex
from app.ai.base import CARD_LIMITS, build_collection_prompt, clip, finish_collection, plain_body
from app.ai.fake import FakeProvider
from app.cards import short_area
from app.db import SessionLocal, init_db


@pytest.fixture(autouse=True, scope="module")
def _db():
    init_db()


def _request() -> CollectionRequest:
    return CollectionRequest(
        title="구미 디저트 맛집",
        stores=[
            CollectionStore(
                post_id=2, name="앙호두 구미송정점", area="구미시 송정동",
                impression="남편이랑 친구 가게 오픈 기념 방문",
                highlights="1. 고구마와 앙버터가 맛있었다.\n2. 앙버터는 따로 주문해야 한다!",
                photo_notes=["", "포장 상자"], body="고구마 호두과자가 생각보다 촉촉했어요.", rating_taste=5,
            ),
            CollectionStore(post_id=5, name="송정 커피", area="구미시 송정동"),
        ],
    )


# ---------- 지시문 ----------

def test_prompt_contents():
    prompt = build_collection_prompt(_request())
    # 가게 이름은 자료로 주되 카드 문구에는 쓰지 말라고 한다
    assert "앙호두 구미송정점" in prompt and "카드 문구(cover, items, outro)에는 가게 이름을 쓰지 마" in prompt
    for key, limit in CARD_LIMITS.items():
        assert f"{limit}자 이내" in prompt
    assert "사진은 첨부하지 않았어" in prompt
    assert "post_id=2" in prompt and "post_id=5" in prompt and "가게 2곳" in prompt
    assert "맛 별점: 5/5" in prompt and "포장 상자" in prompt and "고구마 호두과자가" in prompt
    assert "지어내지 마" in prompt and "광고 문구" in prompt and "되풀이하지 마" in prompt
    # 캡션 형식
    assert "훅 한 줄" in prompt and "이모지 1개 + 가게 이름" in prompt and "저장이나 공유" in prompt
    # 비어 있는 항목은 넣지 않는다
    assert prompt.count("- 한 줄 감상:") == 1


def test_plain_body_strips_markup():
    body = "## 소제목\n\n[사진1]\n\n:::center\n가운데 **굵게** ==형광== {파랑:파란 말}\n:::\n\n---\n> 강조\n\n[가게정보]"
    assert plain_body(body) == "소제목\n가운데 굵게 형광 파란 말\n강조"
    assert len(plain_body("가" * 3000)) == base.COLLECTION_BODY_CHARS


def test_clip_prefers_word_and_separator_boundaries():
    assert clip("고구마 · 앙버터 · 통팥 · 슈크림 · 밤", 20) == "고구마 · 앙버터 · 통팥 · 슈크림"
    assert clip("앙버터는 따뜻한 것과 섞이지 않게 따로 주문해야 해요", 24) == "앙버터는 따뜻한 것과 섞이지 않게 따로"
    assert len(clip("가" * 40, 24)) == 24
    assert clip("  **굵게**  쓴 말 ", 24) == "굵게 쓴 말"


def test_finish_collection_trims_and_orders():
    raw = {
        "cards": {
            "cover": {"kicker": "구미 송정동 디저트 골목", "title": "구미 디저트 맛집 세 곳을 한 번에 모아봤어요", "subtitle": ""},
            "items": [
                {"post_id": 5, "line": "창가 자리가 넓어요", "menu": ""},
                {"post_id": 99, "line": "없는 가게", "menu": ""},
                {"post_id": 2, "line": "앙호두 구미송정점은 앙버터를 따로 주문해야 하는 곳이에요 꼭요", "menu": "고구마 · 앙버터 · 통팥 · 슈크림 · 밤"},
            ],
            "outro": {"line": "", "show": True},
        },
        "caption": "훅\n\n🍡 앙호두 구미송정점 앙버터  \n\n저장해 두세요",
        "hashtags": ["#구미맛집", "구미 디저트", "구미맛집", ""],
    }
    draft = finish_collection(raw, _request())
    cards = draft.cards
    assert [item["post_id"] for item in cards["items"]] == [2, 5]
    assert all(len(cards["cover"][k]) <= CARD_LIMITS[k] for k in ("kicker", "title", "subtitle"))
    first = cards["items"][0]
    assert not first["line"].startswith("앙호두") and len(first["line"]) <= 24 and len(first["menu"]) <= 20
    assert cards["outro"] == {"line": base.DEFAULT_OUTRO_LINE, "show": True}
    assert draft.hashtags == ["구미맛집", "구미디저트"]
    assert "앙버터\n" in draft.caption  # 줄 끝 공백 제거


def test_finish_collection_handles_missing_parts():
    draft = finish_collection({}, _request())
    assert draft.cards["cover"]["title"] == "구미 디저트 맛집"
    assert [item["line"] for item in draft.cards["items"]] == ["", ""]
    assert draft.caption == "" and draft.hashtags == []


# ---------- Codex ----------

def test_codex_collect_sends_no_photos_and_parses(monkeypatch):
    seen = {}

    def run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["prompt"] = kwargs["input"]
        schema = json.loads(open(cmd[cmd.index("--output-schema") + 1], encoding="utf-8").read())
        seen["schema"] = schema
        out = cmd[cmd.index("-o") + 1]
        data = {
            "cards": {
                "cover": {"kicker": "구미", "title": "디저트 " * 10, "subtitle": ""},
                "items": [{"post_id": 2, "line": "가" * 40, "menu": "고구마"}, {"post_id": 5, "line": "조용해요", "menu": ""}],
                "outro": {"line": "자세한 후기는 블로그에서", "show": True},
            },
            "caption": "캡션",
            "hashtags": ["구미맛집"] * 3 + [f"태그{i}" for i in range(20)],
        }
        open(out, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(codex.shutil, "which", lambda name: "/usr/bin/codex")
    monkeypatch.setattr(codex.subprocess, "run", run)
    draft = codex.CodexProvider().collect(_request())
    assert "-i" not in seen["cmd"]
    assert "사진은 첨부하지 않았어" in seen["prompt"]
    assert set(seen["schema"]["required"]) == {"cards", "caption", "hashtags"}
    assert len(draft.cards["cover"]["title"]) <= 16 and len(draft.cards["items"][0]["line"]) == 24
    assert len(draft.hashtags) == 15 and draft.hashtags[0] == "구미맛집"


def test_codex_collect_bad_output(monkeypatch):
    def run(cmd, **kwargs):
        open(cmd[cmd.index("-o") + 1], "w", encoding="utf-8").write("not json")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(codex.shutil, "which", lambda name: "/usr/bin/codex")
    monkeypatch.setattr(codex.subprocess, "run", run)
    with pytest.raises(AIError, match="읽지 못했어요"):
        codex.CodexProvider().collect(_request())


def test_fake_collect():
    draft = FakeProvider().collect(_request())
    assert draft.cards["cover"]["kicker"] == "구미시 송정동"
    assert draft.cards["items"][0] == {"post_id": 2, "line": "고구마와 앙버터가 맛있었다.", "menu": ""}
    assert "앙호두 구미송정점" in draft.caption and "#" not in "".join(draft.hashtags)
    assert 5 <= len(draft.hashtags) <= 15


@pytest.mark.parametrize("address, area", [
    ("경북 구미시 송원서로 46 힐스테이트 상가 B 113호", "구미시"),
    ("경북 구미시 송원서로 46 (송정동)", "구미시 송정동"),
    ("서울특별시 강남구 역삼동 123-4 103동", "강남구 역삼동"),
    ("서울 마포구 와우산로 1", "서울 마포구"),
    ("경기도 수원시 영통구 매탄동 1", "영통구 매탄동"),
    ("", ""),
])
def test_short_area(address, area):
    assert short_area(address) == area


# ---------- 워커 ----------

def _drain() -> None:
    while worker.process_one():
        pass


def _collection(status: str = models.QUEUED, cards: dict | None = None, posts: int = 2) -> tuple[int, list[int]]:
    _drain()
    with SessionLocal() as session:
        ids = []
        for i in range(posts):
            post = models.Post(status=models.DRAFT, place=f"장소{i}", store_name=f"가게{i}",
                               store_address="경북 구미시 송원서로 46 (송정동)", highlights=f"{i}번 가게 좋았던 점",
                               body="## 제목\n\n[사진1]\n\n본문이에요")
            session.add(post)
            session.flush()
            ids.append(post.id)
        collection = models.Collection(title="구미 디저트", status=status, cards=cards or {})
        collection.items = [models.CollectionItem(post_id=pid, position=n) for n, pid in enumerate(ids, start=1)]
        session.add(collection)
        session.commit()
        return collection.id, ids


def _get(collection_id: int) -> models.Collection | None:
    with SessionLocal() as session:
        return session.get(models.Collection, collection_id)


class _Provider(FakeProvider):
    def __init__(self, action):
        self.action = action
        self.requests = []

    def collect(self, request):
        self.requests.append(request)
        action, self.action = self.action, None
        if isinstance(action, Exception):
            raise action
        if callable(action):
            action()
        return super().collect(request)


def _use(monkeypatch, action=None) -> _Provider:
    provider = _Provider(action)
    monkeypatch.setattr(worker, "get_provider", lambda: provider)
    return provider


def _set_status(collection_id: int, status: str) -> None:
    with SessionLocal() as session:
        session.get(models.Collection, collection_id).status = status
        session.commit()


def test_worker_collect_success(monkeypatch):
    collection_id, post_ids = _collection()
    provider = _use(monkeypatch)
    assert worker.process_one()
    done = _get(collection_id)
    assert done.status == models.DRAFT and done.error == ""
    assert [item["post_id"] for item in done.cards["items"]] == post_ids
    assert done.caption and done.hashtags
    request = provider.requests[0]
    assert [s.name for s in request.stores] == ["가게0", "가게1"]
    assert request.stores[0].area == "구미시 송정동" and request.stores[0].body == "제목\n본문이에요"
    assert worker.process_one() is False


def test_posts_go_first(monkeypatch):
    collection_id, post_ids = _collection()
    with SessionLocal() as session:
        session.get(models.Post, post_ids[0]).status = models.QUEUED
        session.commit()
    provider = _use(monkeypatch)
    worker.process_one()
    assert provider.requests == [] and _get(collection_id).status == models.QUEUED
    worker.process_one()
    assert _get(collection_id).status == models.DRAFT


def test_worker_collect_cancelled(monkeypatch):
    collection_id, _ = _collection()
    _use(monkeypatch, lambda: _set_status(collection_id, models.FAILED))
    worker.process_one()
    after = _get(collection_id)
    assert after.status == models.FAILED and after.cards == {}


def test_worker_collect_deleted(monkeypatch):
    collection_id, _ = _collection()

    def delete():
        with SessionLocal() as session:
            session.delete(session.get(models.Collection, collection_id))
            session.commit()

    _use(monkeypatch, delete)
    assert worker.process_one() is True
    assert _get(collection_id) is None


@pytest.mark.parametrize("error, pause_attr", [(AIAuthError("로그인"), "AUTH_PAUSE_SECONDS"), (AIQuotaError("한도"), "QUOTA_PAUSE_SECONDS")])
def test_worker_collect_pauses(monkeypatch, error, pause_attr):
    monkeypatch.setattr(worker, pause_attr, 0)
    collection_id, _ = _collection()
    _use(monkeypatch, error)
    worker.process_one()
    queued = _get(collection_id)
    assert queued.status == models.QUEUED and queued.error == str(error)
    worker.process_one()
    assert _get(collection_id).status == models.DRAFT and _get(collection_id).error == ""


def test_worker_collect_failure(monkeypatch):
    collection_id, _ = _collection()
    _use(monkeypatch, ValueError("boom"))
    worker.process_one()
    failed = _get(collection_id)
    assert failed.status == models.FAILED and failed.error.startswith("예상하지 못한 오류") and "boom" in failed.error


def test_worker_regenerate_failure_keeps_cards(monkeypatch):
    old = {"cover": {"kicker": "", "title": "예전", "subtitle": ""}, "items": [], "outro": {"line": "", "show": True}}
    collection_id, _ = _collection(cards=old)
    _use(monkeypatch, AIError("멈췄어요"))
    worker.process_one()
    after = _get(collection_id)
    assert after.status == models.DRAFT and after.cards == old and after.error.endswith("멈췄어요")


def test_recover_interrupted_collection():
    collection_id, _ = _collection(status=models.GENERATING)
    worker.recover_interrupted()
    assert _get(collection_id).status == models.QUEUED
    _drain()
