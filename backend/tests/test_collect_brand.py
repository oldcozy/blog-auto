"""모음 문구 저장 때 브랜드 고정 해시태그·캡션 끝 문구 합치기(worker.apply_brand)."""

import pytest

from app import models, users, worker
from app.db import SessionLocal, init_db
from app.insta_brand import default_brand

from tests.test_collect_ai import _collection, _get, _use


@pytest.fixture(autouse=True, scope="module")
def _db():
    init_db()


def _brand(**values) -> dict:
    brand = default_brand()
    brand.update(values)
    return brand


def test_fixed_hashtags_go_first_without_duplicates():
    caption, tags = worker.apply_brand("캡션", ["구미맛집", "호두과자", "#내계정"],
                                       _brand(fixed_hashtags=["내계정", "구미맛집"]))
    assert tags == ["내계정", "구미맛집", "호두과자"]
    assert caption == "캡션"


def test_hashtags_capped_at_30():
    fixed = [f"고정{i}" for i in range(10)]
    ai = [f"태그{i}" for i in range(25)]
    _, tags = worker.apply_brand("캡션", ai, _brand(fixed_hashtags=fixed))
    assert len(tags) == 30 and tags[:10] == fixed and tags[10:] == ai[:20]


def test_footer_appended_after_blank_line():
    caption, _ = worker.apply_brand("주말에 다녀온 곳들\n저장해 두세요", [],
                                    _brand(caption_footer="  더 많은 맛집은 프로필 링크에서  "))
    assert caption == "주말에 다녀온 곳들\n저장해 두세요\n\n더 많은 맛집은 프로필 링크에서"
    assert worker.apply_brand("캡션", [], _brand())[0] == "캡션"  # 끝 문구가 없으면 그대로
    assert worker.apply_brand("", [], _brand(caption_footer="끝"))[0] == "끝"


def test_footer_keeps_caption_within_instagram_limit():
    footer = "끝 문구" * 20
    caption, _ = worker.apply_brand("가" * 2190, [], _brand(caption_footer=footer))
    assert len(caption) <= worker.CAPTION_LIMIT and caption.endswith("\n\n" + footer)


def test_worker_saves_caption_with_brand(monkeypatch):
    collection_id, _ = _collection()
    with SessionLocal() as session:
        session.query(models.InstaBrand).delete()
        owner_id = users.local_user(session).id  # 주인 없는 모음·글을 기본 사용자 것으로 옮기고 그 브랜드를 쓴다
        session.add(models.InstaBrand(id=1, owner_id=owner_id,
                                      **_brand(fixed_hashtags=["내계정"], caption_footer="프로필 링크에서")))
        session.commit()
    try:
        _use(monkeypatch)
        assert worker.process_one()
        done = _get(collection_id)
        assert done.status == models.DRAFT
        assert done.hashtags[0] == "내계정" and done.hashtags.count("내계정") == 1
        assert done.caption.endswith("\n\n프로필 링크에서")
    finally:
        with SessionLocal() as session:
            row = session.get(models.InstaBrand, 1)
            if row is not None:
                session.delete(row)
                session.commit()
