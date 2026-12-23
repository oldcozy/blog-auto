"""숏폼 글자 카드 마무리(이슈 #116): 설명이 항상 나온다, 긴 설명 줄이기, [글자 카드]가 있던 AI 그림을 배경으로,
다시 그리기 실패 때 예전 그림 카드 지키기, [글자 빼고 그림만], 그리는 중 [되돌리기]에도 카드 문구 남기기.
바깥 AI는 부르지 않는다(가짜 codex).
"""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app import drawing, models
from app.config import get_settings
from app.shortform import cards, jobs
from tests.test_shortform_codex_image import (  # noqa: F401  (픽스처·도우미 재사용)
    GEN, SessionLocal, _act, _asset_path, _card_meta, _env, _get, _live, _run, _script_review, client, fake_codex,
)

LIMIT = int(cards.PHOTO_SUB_BOTTOM * cards.HEIGHT)
HARD_LIMIT = int(0.49 * cards.HEIGHT)  # 자막 띠(55~60%) 위, 글자 테두리까지


def _font_or_skip():
    try:
        drawing.find_font()
    except drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _bands(layer: Image.Image) -> list[tuple[int, int]]:
    """글자가 있는 세로 구간(위, 아래) 목록. 큰 글자와 설명 줄은 테두리 사이가 비어 따로 잡힌다."""
    rows = np.array(layer.getchannel("A")).any(axis=1)
    out, start = [], None
    for y, filled in enumerate(rows):
        if filled and start is None:
            start = y
        if not filled and start is not None:
            out.append((start, y))
            start = None
    if start is not None:
        out.append((start, len(rows)))
    return out


# ---------- 1·2: 설명이 항상 나온다 ----------

@pytest.mark.parametrize("main", ["1973년 6월", "1,200만 장", "처음 나온 해", "18년", "약 30~40%"])
def test_sub_always_drawn_even_when_main_is_two_lines(main):
    _font_or_skip()
    bare = cards.text_layer(cards.CardText(main))
    with_sub = cards.text_layer(cards.CardText(main, "LP가 다시 팔린 기간"))
    assert len(_bands(bare)) == 1
    bands = _bands(with_sub)
    assert len(bands) >= 2 and bands[-1][1] - bands[-1][0] >= 40  # 설명이 실제로 그려졌다(말없이 빠지지 않는다)
    assert bands[-1][1] <= HARD_LIMIT  # 자막 띠 쪽으로 내려가지 않는다


def test_long_sub_gets_two_lines_not_ellipsis():
    _font_or_skip()
    one = _bands(cards.text_layer(cards.CardText("1973년", "육교")))
    long = _bands(cards.text_layer(cards.CardText("1973년 6월", "서울에 육교가 처음 생긴 뒤로 오십 년 동안 도시가 바뀐 이야기")))
    assert len(one) == 2 and len(long) >= 3  # 설명이 두 줄까지(…로 잘리지 않는다)
    assert long[-1][1] <= HARD_LIMIT


def test_default_card_does_not_repeat_the_caption():
    """이슈 #137: 큰 글자만 두고 자막 문장을 설명 줄로 다시 그리지 않는다."""
    text = cards.default_text({"text": "==1973년==에 서울에 육교가 처음 생겼어요.", "claim_ids": []}, None)
    assert text.main == "1973년" and text.sub == ""
    research = {"claims": [{"id": "c1", "kind": "number", "value": "18", "unit": "년", "text": "영국 LP 판매량은 18년 연속 늘었다"}]}
    text = cards.default_text({"text": "영국에서는 LP가 18년째 더 팔려요.", "claim_ids": ["c1"]}, research)
    assert text.main == "18년" and text.sub == ""


@pytest.mark.parametrize("label,expected", [
    ("영국 LP 판매량", "영국 LP 판매량"),
    ("LP가 18년째", ""),  # 자막을 그대로 되풀이
    ("영국 LP 판매량 연속 증가세 그래프", ""),  # 너무 길다
    ("세계 최초 LP", ""),  # 장면 글·사실에 없는 말
    ("판매량 30년", ""),  # 사실에 없는 숫자
])
def test_card_label_only_when_different_short_and_grounded(label, expected):
    research = {"claims": [{"id": "c1", "kind": "number", "value": "18", "unit": "년", "text": "영국 LP 판매량은 18년 연속 늘었다"}]}
    scene = {"text": "영국에서는 LP가 18년째 더 팔려요.", "claim_ids": ["c1"], "visual": {"kind": "card", "label": label}}
    assert cards.default_text(scene, research).sub == expected


def test_card_label_is_main_when_no_number_or_keyword_and_user_text_is_kept():
    scene = {"text": "영국 LP가 다시 팔려요.", "claim_ids": [], "visual": {"kind": "card", "label": "영국 LP"}}
    text = cards.default_text(scene, None)
    assert (text.main, text.sub) == ("영국 LP", "")
    edited = cards.card_text(scene, None, "직접 쓴 큰 글\n영국 LP가 다시 팔려요.")
    assert edited.main == "직접 쓴 큰 글" and edited.sub == "영국 LP가 다시 팔려요."  # 사용자가 고친 문구는 그대로


# ---------- 3: [글자 카드]를 누르면 있던 AI 그림을 배경으로 ----------

def _approved_with_picture(client, fake_codex):
    fake = fake_codex(GEN)
    sf = _script_review(client, {1: models.SF_ASSET_GEN_IMAGE})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    return fake, _get(client, sf["id"])


def test_card_button_on_ai_picture_uses_it_as_background(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    picture = _live(sf)[1]
    assert picture["kind"] == models.SF_ASSET_GEN_IMAGE and picture["has_file"]
    calls = len(fake.calls())
    with SessionLocal() as session:
        picture_path = session.get(models.ShortformAsset, picture["id"]).path

    sf = _act(client, sf, "scenes/1/card", main="1973년", sub="육교가 처음 생긴 해")
    card = _live(sf)[1]
    assert card["kind"] == models.SF_ASSET_CARD and card["status"] == models.SF_ASSET_DONE and card["ai_generated"]
    assert _card_meta(sf["id"], card["id"]) == picture_path  # 있던 그림이 배경
    assert len(fake.calls()) == calls  # 새로 그리지 않는다
    assert (Path(get_settings().upload_dir) / picture_path).is_file()  # 그림 파일은 그대로
    with Image.open(_asset_path(card["id"])) as image:
        assert image.size == (1080, 1920)


def test_card_button_on_uploaded_picture_stays_black_card(client, fake_codex, tmp_path):
    fake = fake_codex(GEN)
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    upload = tmp_path / "mine.png"
    Image.new("RGB", (1080, 1920), "tomato").save(upload)
    with upload.open("rb") as handle:
        response = client.post(f"/api/shortforms/{sf['id']}/scenes/1/upload", files={"file": ("mine.png", handle, "image/png")},
                               data={"base_updated_at": sf["updated_at"]})
    assert response.status_code == 200, response.text
    sf = response.json()
    sf = _act(client, sf, "scenes/1/card", main="18년")
    card = _live(sf)[1]
    assert _card_meta(sf["id"], card["id"]) == ""  # 사용자가 올린 그림은 배경으로 쓰지 않는다


# ---------- 4: 다시 그리기가 실패하면 예전 그림 카드를 지킨다 ----------

def test_failed_redraw_keeps_old_picture_card(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    first = _live(sf)[2]  # 2번은 글자 카드 + 배경 그림
    background = _card_meta(sf["id"], first["id"])
    assert background
    sf = _act(client, sf, "scenes/2/card", main="1973년", sub="육교가 처음 생긴 해")
    fake_codex("exit 3")  # 다음 그림 호출은 모두 실패
    sf = _act(client, sf, "scenes/2/redraw")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    kept = _live(sf)[2]
    assert kept["kind"] == models.SF_ASSET_CARD and kept["status"] == models.SF_ASSET_DONE
    assert "코드 3" in kept["error"] and kept["ai_generated"]  # 까닭은 보인다
    assert _card_meta(sf["id"], kept["id"]) == background  # 검은 카드가 아니라 예전 그림 카드
    assert kept["prompt"] == "1973년\n육교가 처음 생긴 해"
    assert _asset_path(kept["id"]).is_file()


def test_failed_redraw_without_old_picture_is_black_card(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    sf = _act(client, sf, "scenes/2/card", main="1973년")  # 문구만 고침(배경 있음)
    # 검은 카드 만들기: 그림 제공자 없이 만든 카드에는 배경이 없다
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        options = dict(row.options or {})
        options.pop(jobs.ASSET_META_KEY, None)
        row.options = options
        session.commit()
    sf = _get(client, sf["id"])
    fake_codex("exit 3")
    sf = _act(client, sf, "scenes/2/redraw")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    card = _live(sf)[2]
    assert card["status"] == models.SF_ASSET_DONE and "코드 3" in card["error"] and card["has_file"]
    assert _card_meta(sf["id"], card["id"]) == "" and not card["ai_generated"]


# ---------- 5: [글자 빼고 그림만] ----------

def test_picture_only_uses_existing_background_without_drawing(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    card = _live(sf)[2]
    background = _card_meta(sf["id"], card["id"])
    calls = len(fake.calls())
    sf = _act(client, sf, "scenes/2/picture-only")
    now = _live(sf)[2]
    assert now["kind"] == models.SF_ASSET_GEN_IMAGE and now["status"] == models.SF_ASSET_DONE and now["ai_generated"]
    with SessionLocal() as session:
        assert session.get(models.ShortformAsset, now["id"]).path == background
    assert len(fake.calls()) == calls  # 새로 그리지 않는다
    assert sf["missing_pictures"] == []
    assert (Path(get_settings().upload_dir) / background).is_file()
    _act(client, sf, "scenes/2/picture-only", expect=409)  # 이제 글자 카드가 아니다


def test_picture_only_draws_when_card_has_no_background(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    sf = _act(client, sf, "scenes/2/remove")  # 카드 장면이 비면: 대본이 카드로 정한 장면
    assert 2 in sf["missing_pictures"]
    calls = len(fake.calls())
    sf = _act(client, sf, "scenes/2/picture-only")
    queued = _live(sf)[2]
    assert queued["kind"] == models.SF_ASSET_GEN_IMAGE and queued["status"] == models.SF_ASSET_QUEUED
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    done = _live(sf)[2]
    assert done["kind"] == models.SF_ASSET_GEN_IMAGE and done["status"] == models.SF_ASSET_DONE
    assert len(fake.calls()) == calls + 1


def test_picture_only_refuses_non_card_scene(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    _act(client, sf, "scenes/1/picture-only", expect=409)


# ---------- 6: 그리는 중 [되돌리기]에도 카드 문구는 남는다 ----------

def test_back_while_drawing_keeps_edited_card_text(client, fake_codex):
    fake, sf = _approved_with_picture(client, fake_codex)
    sf = _act(client, sf, "scenes/2/card", main="1973년", sub="육교가 처음 생긴 해")
    sf = _act(client, sf, "scenes/2/redraw")
    assert _live(sf)[2]["status"] == models.SF_ASSET_QUEUED  # 그리는 중(대기)
    sf = _act(client, sf, "back", to="script")
    kept = _live(sf)[2]
    assert kept["kind"] == models.SF_ASSET_CARD and kept["status"] == models.SF_ASSET_DONE
    assert kept["prompt"] == "1973년\n육교가 처음 생긴 해" and kept["has_file"]
    assert _card_meta(sf["id"], kept["id"])  # 예전 그림 카드의 배경도 이어진다
