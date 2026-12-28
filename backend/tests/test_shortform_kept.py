"""치워 둔 것·지금 것이 쥔 파일(kept, undo.release): 글자 카드의 배경 그림(이슈 #152). DB 없이 모델 객체로만 본다."""

from app import models
from app.shortform import kept, undo


def _card(asset_id: int, status: str = models.SF_ASSET_DONE) -> models.ShortformAsset:
    return models.ShortformAsset(id=asset_id, scene_no=1, kind=models.SF_ASSET_CARD, status=status, path="shortforms/1/card.png")


def test_live_card_background_is_in_use():
    sf = models.Shortform(options={"asset_meta": {"7": {"background": "shortforms/1/bg.png"}}})
    sf.assets = [_card(7)]
    assert "shortforms/1/bg.png" in kept.in_use(sf)
    assert kept.unused(sf, ["shortforms/1/bg.png"]) == []


def test_release_drops_old_card_background_but_not_a_drawn_picture():
    old = {"scenes": [{"n": 1}], "assets": {"7": "done", "8": "done"}, "paths": {},
           "meta": {"7": {"background": "shortforms/1/bg-old.png"}, "8": {"background": "shortforms/1/picture.png"}}}
    sf = models.Shortform(options={"asset_meta": {"7": {"background": "shortforms/1/bg-new.png"}}, kept.UNDO_KEY: old})
    picture = models.ShortformAsset(id=9, scene_no=2, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_REJECTED,
                                    path="shortforms/1/picture.png")
    sf.assets = [_card(7), picture]
    stale = undo.release(sf)
    assert "shortforms/1/bg-old.png" in stale
    assert "shortforms/1/bg-new.png" not in stale and "shortforms/1/picture.png" not in stale
