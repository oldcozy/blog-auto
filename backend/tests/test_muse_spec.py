"""뮤즈 3단계(docs/tasks/muse-feed.md "3단계"): 만들 곳 고르기, 장면표·디자인 굳히기(spec), 피드 칸, 견본·글꼴 주소, notes.

계정 두 개(alice, bob)로 로그인한 상태에서 시험한다. 장면은 "장면 직접 쓰기"(PATCH)로만 만든다(실제 AI 호출 없음).
"""

import io
import json
import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, muse, muse_spec
from app.clips import captions
from app.config import get_settings
from app.db import SessionLocal
from app.logging_config import JsonFormatter
from app.main import app
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)
from tests.test_muse_feed import (  # noqa: F401
    ITEM_KEYS, bearer, feed, get_media, make_post, make_token, media_path, muse_env, send,
)
from tests.test_muse_results import HAS_FFMPEG, env, needs_ffmpeg, videos  # noqa: F401

SPEC_KEYS = {"follow", "instructions", "outputs", "style", "headline", "caption", "scenes", "total_seconds", "ending", "fonts",
             "script", "samples", "reference"}
SCENES = [
    {"photo": 1, "text": "구미에서 / ==칼국수== 찾으면", "seconds": 2.5},
    {"photo": 2, "text": "바지락이 / ==가득== 들어가요", "seconds": 3.0},
    {"photo": 1, "text": "국물이 시원해요", "seconds": 2.0},
]


def _jpeg(color="tan", size=(120, 200)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "JPEG")
    return buffer.getvalue()


def make_clip(client, post_id, *, style="story", maker="muse", scenes=SCENES, headline=None) -> dict:
    response = client.post("/api/clips", json={"post_id": post_id, "make_script": False, "style": style, "maker": maker})
    assert response.status_code == 201, response.text
    clip = response.json()
    if scenes:
        body = {"base_updated_at": clip["updated_at"], "scenes": scenes}
        if headline is not None:
            body["headline"] = headline
        response = client.patch(f"/api/clips/{clip['id']}", json=body)
        assert response.status_code == 200, response.text
        clip = response.json()
    return clip


def entrust(client, clip, note=""):
    return client.post(f"/api/clips/{clip['id']}/muse", json={"base_updated_at": clip["updated_at"], "note": note})


def setup_request(client, **kwargs) -> tuple[str, dict, dict, dict]:
    """열쇠·완성 글·뮤즈 클립·맡긴 요청 → (열쇠, 글, 클립, 맡긴 뒤 클립)."""
    token = make_token(client)
    post = make_post(client)
    clip = make_clip(client, post["id"], **kwargs)
    response = entrust(client, clip)
    assert response.status_code == 200, response.text
    return token, post, clip, response.json()


def add_clip_photo(clip_id: int) -> int:
    """클립 소재 사진(처리본만 둔다)."""
    root = Path(get_settings().upload_dir)
    name = f"clips/{clip_id}/ph-{time.time_ns()}.jpg"
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(_jpeg("teal", (300, 500)))
    with SessionLocal() as session:
        item = models.ClipMedia(clip_id=clip_id, kind="photo", status=models.MEDIA_READY, filename=name,
                                source="", width=300, height=500, original_name="IMG_PHOTO.JPG")
        session.add(item)
        session.commit()
        return item.id


def request_row(request_id: int) -> models.MuseRequest:
    with SessionLocal() as session:
        return session.get(models.MuseRequest, request_id)


def only_item(token) -> dict:
    response = feed(token)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    return items[0]


# ---------------------------------------------------------------- 만들 곳·기본 자막

def test_muse_maker_defaults_caption_to_hand_and_sseobom_unchanged(env):
    a, _, _ = env
    post = make_post(a)
    muse_clip = make_clip(a, post["id"], maker="muse", scenes=None)
    assert muse_clip["maker"] == "muse" and muse_clip["effects"]["caption"] == "hand"
    plain = make_clip(a, post["id"], maker="sseobom", scenes=None)
    assert plain["maker"] == "sseobom" and plain["effects"]["caption"] == captions.DEFAULTS["story"] == "clean"
    shorts = make_clip(a, post["id"], style="shorts", maker="muse", scenes=None)
    assert shorts["effects"]["caption"] == "hand"
    basic = make_clip(a, post["id"], style="basic", maker="muse", scenes=None)
    assert basic["effects"]["caption"] == ""  # 자막 모양을 고르지 않는 스타일은 그대로
    default = a.post("/api/clips", json={"post_id": post["id"], "make_script": False, "style": "story"}).json()
    assert default["maker"] == "sseobom" and default["effects"]["caption"] == "clean"
    # 화면에서 만들 곳을 바꿀 수 있다
    changed = a.patch(f"/api/clips/{plain['id']}", json={"base_updated_at": plain["updated_at"], "maker": "muse"})
    assert changed.status_code == 200 and changed.json()["maker"] == "muse"
    assert a.post("/api/clips", json={"post_id": post["id"], "maker": "other"}).status_code == 422


# ---------------------------------------------------------------- 맡기기 규칙

def test_entrust_rules(env):
    a, b, _ = env
    post = make_post(a)
    clip = make_clip(a, post["id"])
    response = entrust(a, clip)
    assert response.status_code == 409 and response.json()["detail"] == muse.NOT_CONNECTED  # 열쇠 없음
    assert a.get(f"/api/clips/{clip['id']}").json()["muse_connected"] is False
    make_token(a)
    assert a.get(f"/api/clips/{clip['id']}").json()["muse_connected"] is True
    assert entrust(b, clip).status_code == 403  # 남의 클립
    sseobom = make_clip(a, post["id"], maker="sseobom")
    assert entrust(a, sseobom).status_code == 409  # 만들 곳이 써봄
    basic = make_clip(a, post["id"], style="basic")
    assert entrust(a, basic).status_code == 400  # 해설형·쇼츠 자막형만
    empty = make_clip(a, post["id"], scenes=None)
    assert entrust(a, empty).status_code == 409  # 장면 없음(대본 전)
    draft = make_post(a, status=models.DRAFT)
    draft_clip = make_clip(a, draft["id"])
    assert entrust(a, draft_clip).status_code == 400  # 완성 글만
    stale = entrust(a, {**clip, "updated_at": "2000-01-01T00:00:00"})
    assert stale.status_code == 409
    done = entrust(a, clip, note="30초 안으로")
    assert done.status_code == 200, done.text
    view = done.json()["muse"]
    assert view["status"] == "waiting" and view["clip_id"] == clip["id"] and view["has_spec"] is True
    assert view["note"] == "30초 안으로"
    listed = next(item for item in a.get("/api/clips").json() if item["id"] == clip["id"])
    assert listed["maker"] == "muse" and listed["muse"]["id"] == view["id"]
    # 다른 사람에게는 뮤즈 요청이 보이지 않는다
    other = next(item for item in b.get("/api/clips?scope=all").json() if item["id"] == clip["id"])
    assert other["muse"] is None and other["muse_connected"] is False


def test_unknown_caption_key_is_400(env):
    a, _, _ = env
    make_token(a)
    post = make_post(a)
    clip = make_clip(a, post["id"])
    with SessionLocal() as session:
        session.get(models.Clip, clip["id"]).effects = {"caption": "sparkle"}
        session.commit()
    fresh = a.get(f"/api/clips/{clip['id']}").json()
    response = entrust(a, fresh)
    assert response.status_code == 400 and "자막 모양" in response.json()["detail"]
    with pytest.raises(ValueError):
        captions.describe("sparkle", "story")


def test_reentrust_replaces_waiting_but_not_taken(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    first = after["muse"]["id"]
    again = entrust(a, after)
    assert again.status_code == 200, again.text
    second = again.json()["muse"]["id"]
    assert second != first and request_row(first).status == models.MUSE_CANCELLED
    only_item(token)  # 가져감
    taken = a.get(f"/api/clips/{clip['id']}").json()
    assert taken["muse"]["status"] == "taken"
    blocked = entrust(a, taken)
    assert blocked.status_code == 409 and "만드는 중" in blocked.json()["detail"]
    # 같은 글의 예전 방식 요청이 열려 있으면 다른 클립에서 맡길 수 없다
    other_post = make_post(a)
    send(a, other_post["id"])
    other_clip = make_clip(a, other_post["id"])
    assert entrust(a, other_clip).status_code == 409


@needs_ffmpeg
def test_reentrust_after_done_and_delete_touch_only_their_request(env, videos):
    """점검 4번(12-14): 결과가 있는 클립을 다시 맡기면 새 요청만 생기고(받은 요청·영상은 그대로),
    뮤즈 영상 지우기(결과가 있는 요청)는 진행 중인 새 요청을 건드리지 않는다. 다른 클립의 요청도 그대로."""
    from tests.test_muse_results import result_rows, upload

    a, _, _ = env
    token, post, clip, after = setup_request(a)
    other_post = make_post(a)
    other = entrust(a, make_clip(a, other_post["id"])).json()["muse"]["id"]
    items = feed(token).json()["items"]
    done_id = after["muse"]["id"]
    assert {item["id"] for item in items} == {done_id, other}
    assert upload(token, done_id, {"with_subs": videos["good"]}).status_code == 200
    current = a.get(f"/api/clips/{clip['id']}").json()
    assert current["muse"]["id"] == done_id and current["muse"]["status"] == "done"

    again = entrust(a, current)
    assert again.status_code == 200, again.text
    fresh = again.json()
    new_id = fresh["muse"]["id"]
    assert new_id != done_id and fresh["muse"]["status"] == "waiting"
    assert fresh["muse_result"]["id"] == done_id  # 보이는 영상은 받은 요청 것
    assert request_row(done_id).status == models.MUSE_DONE and len(result_rows(done_id)) == 1
    assert request_row(other).status == models.MUSE_TAKEN

    # 대기 중에 또 맡기면 이 클립의 대기 요청만 취소된다
    third = entrust(a, fresh)
    assert third.status_code == 200, third.text
    third_id = third.json()["muse"]["id"]
    assert request_row(new_id).status == models.MUSE_CANCELLED
    assert request_row(done_id).status == models.MUSE_DONE and request_row(other).status == models.MUSE_TAKEN

    # 뮤즈 영상 지우기 = 결과가 있는 요청만 지운다. 새로 맡긴 요청은 그대로 대기
    assert a.delete(f"/api/muse/requests/{done_id}").status_code == 204
    assert request_row(done_id) is None and result_rows(done_id) == []
    assert request_row(third_id).status == models.MUSE_WAITING and request_row(other).status == models.MUSE_TAKEN
    view = a.get(f"/api/clips/{clip['id']}").json()
    assert view["muse"]["id"] == third_id and view["muse_result"] is None
    assert [item["id"] for item in feed(token).json()["items"]] == [third_id]


# ---------------------------------------------------------------- 굳히기·피드

def test_spec_is_frozen_after_send(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    edited = a.patch(f"/api/clips/{clip['id']}", json={
        "base_updated_at": after["updated_at"], "scenes": [{"photo": 2, "text": "바뀐 자막", "seconds": 4}],
        "effects": {"caption": "box"}})
    assert edited.status_code == 200, edited.text
    item = only_item(token)
    assert [scene["text"] for scene in item["scenes"]] == [scene["text"] for scene in SCENES]
    assert item["caption"]["key"] == "hand"


def test_feed_fields_follow_spec(env):
    a, _, _ = env
    token = make_token(a)
    post = make_post(a)
    clip = make_clip(a, post["id"], scenes=None)
    media_id = add_clip_photo(clip["id"])
    scenes = [SCENES[0], {"media": media_id, "start": 0, "text": "직접 찍은 ==사진==", "seconds": 2.0}, SCENES[1]]
    clip = a.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "scenes": scenes}).json()
    assert entrust(a, clip).status_code == 200
    item = only_item(token)
    assert set(item) == ITEM_KEYS | SPEC_KEYS
    assert item["follow"] == "strict" and item["instructions"] == muse_spec.INSTRUCTIONS and item["style"] == "story"
    # caption은 captions.py에서 바로 뽑은 값과 같다
    assert item["caption"] == json.loads(json.dumps(captions.describe("hand", "story")))
    assert item["caption"]["font"] == "Gaegu Bold" and item["caption"]["google_fonts"] == "Gaegu"
    assert item["caption"]["color"] == "#ffffff" and item["caption"]["keyword_color"] == "#ffc800"
    # 장면: 순서·시작점·길이·글(표시 그대로)·내레이션·소재 주소
    assert [scene["index"] for scene in item["scenes"]] == [1, 2, 3]
    assert [scene["at"] for scene in item["scenes"]] == [0, 2.5, 4.5]
    assert [scene["seconds"] for scene in item["scenes"]] == [2.5, 2.0, 3.0]
    assert item["scenes"][0]["text"] == "구미에서 / ==칼국수== 찾으면"
    assert item["scenes"][0]["narration"] == "구미에서 칼국수 찾으면"
    assert item["total_seconds"] == 7.5
    photos = a.get(f"/api/posts/{post['id']}").json()["photos"]
    first = item["scenes"][0]
    assert first["kind"] == "photo" and first["media_id"] == f"p{photos[0]['id']}"
    assert f"/api/muse/media/p{photos[0]['id']}." in first["url"]
    second = item["scenes"][1]
    assert second["kind"] == "photo" and second["media_id"] == f"v{media_id}"
    assert all(scene["captions"] for scene in item["scenes"])  # 해설형 자막 덩어리 시간
    served = get_media(media_path(second["url"]), token)
    assert served.status_code == 200 and served.headers["content-type"] == "image/jpeg"
    assert get_media(media_path(first["url"]), token).status_code == 200
    # 끝 줄·참고·견본·글꼴
    # 해설형도 쇼츠처럼: 끝은 마지막 장면이 끝난 뒤(at = total) 가운데 큰 강조
    ending = item["ending"]
    assert (ending["text"], ending["seconds"], ending["at"], ending["place"]) == ("자세한 후기는 블로그에서", 2.0, 7.5, "center_outro")
    assert ending["kind"] == "end_card" and ending["draw"]["kind"] == "end_card"  # 정보형 끝 카드와 같은 모양
    assert ending["draw"]["shade"] == {"box": [0, 0, 1080, 1920], "color": "#0e0e0e", "alpha": 185}
    kinds = [line["kind"] for line in ending["draw"]["lines"]]
    assert kinds[0] == "name" and kinds[-1] == "tag" and "rule" in kinds
    assert ending["draw"]["lines"][-1]["box"]["color"] == "#ffd600"  # 노란 둥근 상자
    assert item["headline"] is None  # 위 제목은 대본이 만든 값이 있을 때만(이 클립은 비어 있다)
    assert item["reference"]["note"] == muse_spec.REFERENCE_NOTE and "effects" in item["reference"]
    assert [sample["scene"] for sample in item["samples"]] == ["title", "caption", "outro"]
    assert [sample["url"].split("/api/muse/media/")[1][0] for sample in item["samples"]] == ["s", "t", "u"]
    assert [font["family"] for font in item["fonts"]] == [_expected_family("hand"), _expected_family("display")]  # 파일은 둘까지(끝 카드의 가게 이름 글꼴이 둘째)


def test_story_spec_has_headline_and_outro_draw(env):
    from app.clips import style_shorts as shorts
    from app.clips import style_story as story

    a, _, _ = env
    token, post, clip, after = setup_request(a, headline="연말에 가기 좋은 곳\n구미 칼국수 맛집")
    item = only_item(token)
    headline = item["headline"]
    assert {k: v for k, v in headline.items() if k != "draw"} == {
        "small": "연말에 가기 좋은 곳", "big": ["구미 칼국수 맛집"], "from": 0, "until": 9.5}  # 마지막 장면 7.5 + 끝 강조 2초
    look = captions.look("hand", "story")
    assert headline["draw"]["top"] == shorts.TOP_Y and headline["draw"]["small"]["size"] == look.top_small.size
    index = headline["draw"]["small"]["font_index"]
    assert index is not None and item["fonts"][index]["family"] == _expected_family(look.top_small.font)  # 위 제목 글꼴도 받는다
    draw = item["ending"]["draw"]
    assert item["ending"]["kind"] == "end_card" and item["ending"]["at"] == item["total_seconds"]
    by_kind = {line["kind"]: line for line in draw["lines"]}
    assert by_kind["name"]["size"] <= 92 and by_kind["name"]["color"] == "#ffffff" and by_kind["area"]["color"] == "#ffd600"
    assert by_kind["rule"]["height"] == 2 and by_kind["tag"]["text"] == "자세한 후기는 블로그에서"
    assert by_kind["tag"]["color"] == "#111111" and by_kind["tag"]["box"]["radius"] == 36
    assert by_kind["name"]["font"]["key"] == "display"  # 가게 이름은 검은고딕
    assert by_kind["tag"]["font"]["key"] == "strong"
    assert draw["store"]["name"] == "바다칼국수"
    assert "ending이 있으면" in item["instructions"] and "화면을 어둡게" in item["instructions"]


def test_story_spec_without_blog_tag_has_no_ending(env):
    a, _, _ = env
    token = make_token(a)
    post = make_post(a)
    clip = make_clip(a, post["id"], headline="작은 줄\n큰 줄")
    patched = a.patch(f"/api/clips/{clip['id']}", json={"effects": {"blog_tag": False}})
    assert patched.status_code == 200, patched.text
    assert entrust(a, patched.json()).status_code == 200
    item = only_item(token)
    assert item["ending"] is None and item["headline"]["until"] == 7.5


def test_old_story_spec_still_feeds(env):
    """12-12 전 해설형 spec(작은 아래쪽 안내, draw 없음)도 피드가 그대로 나간다."""
    from sqlalchemy import select

    a, _, _ = env
    token, post, clip, after = setup_request(a)
    with SessionLocal() as session:
        row = session.scalars(select(models.MuseRequest)).first()
        spec = dict(row.spec)
        spec["ending"] = {"text": "자세한 후기는 블로그에", "at": 5.5, "seconds": 2.0, "place": "bottom_small"}
        row.spec = spec
        session.commit()
    item = only_item(token)
    assert item["ending"] == {"text": "자세한 후기는 블로그에", "at": 5.5, "seconds": 2.0, "place": "bottom_small"}
    assert item["headline"] is None and set(item) == ITEM_KEYS | SPEC_KEYS


def test_shorts_spec_has_headline_and_outro(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a, style="shorts", headline="연말에 가기 좋은 곳\n구미 칼국수 맛집")
    item = only_item(token)
    assert {k: v for k, v in item["headline"].items() if k != "draw"} == {
        "small": "연말에 가기 좋은 곳", "big": ["구미 칼국수 맛집"], "from": 0, "until": 7.5}
    assert "draw" in item["headline"]
    ending = item["ending"]
    assert ending["text"] == "자세한 후기는 블로그에서" and ending["kind"] == "end_card"  # 해설형처럼 끝 카드(12-13)
    draw = ending["draw"]
    assert draw["kind"] == "end_card" and draw["store"]["name"] and "name_top" not in draw and "dim" not in draw
    assert [line["kind"] for line in draw["lines"]][-1] == "tag" and draw["lines"][0]["kind"] == "name"
    assert draw["lines"][0]["align"] == "center" and draw["lines"][0]["stroke"]  # 쇼츠 자막 모양(가운데, 테두리)
    assert draw["lines"][0]["y"] >= 250 + 100  # 위 고정 제목 아래에서 시작
    assert item["caption"] == json.loads(json.dumps(captions.describe("hand", "shorts")))
    assert [font["family"] for font in item["fonts"]] == [_expected_family("hand"), _expected_family("pen")]


def test_script_is_one_flow_with_scene_spans(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    assert item["script"] == "구미에서 칼국수 찾으면 바지락이 가득 들어가요 국물이 시원해요"
    assert "/" not in item["script"] and "==" not in item["script"]
    for scene in item["scenes"]:
        assert item["script"][scene["script_from"]:scene["script_until"]] == scene["narration"]
    assert item["scenes"][0]["script_from"] == 0
    assert item["scenes"][1]["script_from"] == item["scenes"][0]["script_until"] + 1
    assert "script" in item["instructions"] and "headline" in item["instructions"] and item["follow"] == "strict"
    assert "바꾼 것이 없어도 notes에 '바꾼 것 없음'이라고 적어 주세요" in item["instructions"]


def test_build_script_joins_fragments_and_skips_empty():
    script, spans = muse_spec.build_script(["구미에서   칼국수", "", "찾으면"])
    assert script == "구미에서 칼국수 찾으면" and spans == [(0, 8), (8, 8), (9, 12)]


def test_headline_draw_matches_renderer_values(env):
    from app.clips import style_shorts as shorts
    from app.clips.render import SAFE_LEFT, TEXT_WIDTH

    a, _, _ = env
    token, post, clip, after = setup_request(a, style="shorts", headline="연말에 가기 좋은 곳\n구미 칼국수 맛집")
    item = only_item(token)
    draw = item["headline"]["draw"]
    assert (draw["top"], draw["left"], draw["width"], draw["line_gap"]) == (shorts.TOP_Y, SAFE_LEFT, TEXT_WIDTH, shorts.TOP_GAP)
    assert (draw["small"]["max_lines"], draw["big"]["max_lines"]) == (shorts.TOP_SMALL_LINES, shorts.TOP_BIG_LINES)
    look = captions.look("hand", "shorts")
    for name, ink in (("small", look.top_small), ("big", look.top_big)):
        got = draw[name]
        assert got["size"] == ink.size and got["color"] == captions.color_hex(ink.fill)
        assert got["line_gap"] == ink.gap
        assert got["font"]["family"] == captions.font_info(ink.font)["family"]
        assert item["fonts"][got["font_index"]]["family"] == _expected_family(ink.font)
        assert (got["stroke"] or {}).get("width", 0) == ink.stroke


def test_old_spec_without_new_fields_still_feeds(env):
    from sqlalchemy import select

    a, _, _ = env
    token, post, clip, after = setup_request(a, style="shorts", headline="작은 줄\n큰 줄")
    with SessionLocal() as session:
        row = session.scalars(select(models.MuseRequest)).first()
        spec = dict(row.spec)
        spec["version"] = 1
        spec.pop("script")
        spec["headline"] = {key: value for key, value in spec["headline"].items() if key != "draw"}
        spec["scenes"] = [{k: v for k, v in scene.items() if not k.startswith("script_")} for scene in spec["scenes"]]
        row.spec = spec
        session.commit()
    item = only_item(token)
    assert set(item) == ITEM_KEYS | SPEC_KEYS
    assert item["script"] == " ".join(scene["narration"] for scene in item["scenes"] if scene["narration"])
    assert item["headline"]["draw"]["small"]["size"] == captions.look("hand", "shorts").top_small.size
    assert all("script_from" in scene for scene in item["scenes"])


def test_old_requests_keep_old_feed_shape(env):
    a, _, _ = env
    token = make_token(a)
    post = make_post(a)
    send(a, post["id"])
    item = only_item(token)
    assert set(item) == ITEM_KEYS


# ---------------------------------------------------------------- 견본·글꼴 주소

def _sample_urls(item) -> tuple[str, str]:
    return media_path(item["samples"][0]["url"]), media_path(item["samples"][1]["url"])


@pytest.mark.parametrize("style", ["story", "shorts"])
def test_samples_drawn_once_and_reused(env, style):
    a, _, _ = env
    token, post, clip, after = setup_request(a, style=style, headline="작은 줄\n큰 줄")
    item = only_item(token)
    title, caption = _sample_urls(item)
    first = get_media(title, token)
    assert first.status_code == 200 and first.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(first.content)).size == (1080, 1920)
    root = Path(get_settings().upload_dir)
    [path] = (root / f"muse/{item['id']}").glob("sample-title-*.png")  # 이름에 입력 지문
    stamp = path.stat().st_mtime_ns
    assert get_media(title, token).content == first.content and path.stat().st_mtime_ns == stamp  # 다시 그리지 않는다
    # 자막이 실제로 얹혔다: 같은 장면 사진만 그린 바탕과 달라야 한다(BytesIO를 되감지 않아 자막이 빠진 적이 있다)
    with SessionLocal() as session:
        row = session.get(models.MuseRequest, item["id"])
        bare = muse_spec._background(row.spec["scenes"][0], session.get(models.Post, row.post_id), {},
                                     Path(get_settings().upload_dir))
    drawn = Image.open(io.BytesIO(first.content)).convert("RGB")
    assert drawn.tobytes() != bare.tobytes()
    overlay = muse_spec._overlay(row.spec, row.spec["scenes"][0], "title")
    assert overlay.getbbox() is not None  # 투명하지 않은 글자 그림
    second = get_media(caption, token)
    assert second.status_code == 200 and second.content != first.content
    assert len(list((root / f"muse/{item['id']}").glob("sample-caption-*.png"))) == 1


def test_sample_redrawn_after_face_blur_turned_on(env, monkeypatch):
    """견본을 받은 뒤 그 사진에 얼굴 가림을 켜면 다음 s는 모자이크 파일로 새로 그리고 옛 파일은 지운다."""
    a, _, _ = env
    import app.images as images

    def fake_blur(source, dest):  # 모자이크 대신 눈에 띄게 다른 그림(내용이 달라졌는지 보려고)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (120, 200), "red").save(dest, "JPEG")
        return 1

    monkeypatch.setattr(images, "make_blurred", fake_blur)
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    title, _ = _sample_urls(item)
    first = get_media(title, token)
    assert first.status_code == 200
    folder = Path(get_settings().upload_dir) / f"muse/{item['id']}"
    [old] = folder.glob("sample-title-*.png")
    with SessionLocal() as session:
        row = session.get(models.MuseRequest, item["id"])
        photo_id = row.spec["scenes"][0]["id"]
        assert row.spec["scenes"][0]["source"] == "post"
        session.get(models.Photo, photo_id).blur_faces = True
        session.commit()
    drawn = []
    real = muse_spec._background

    def spy(scene, post_row, clip_media, root):
        drawn.append(muse_spec._scene_source(scene, post_row, clip_media, root)[0])
        return real(scene, post_row, clip_media, root)

    monkeypatch.setattr(muse_spec, "_background", spy)
    second = get_media(title, token)
    assert second.status_code == 200 and second.content != first.content
    assert drawn and drawn[0].name.endswith(".blur.jpg")  # 모자이크 파일로 그렸다
    [new] = folder.glob("sample-title-*.png")
    assert new != old and not old.exists()
    pixel = Image.open(io.BytesIO(second.content)).convert("RGB").getpixel((5, 5))
    assert pixel[0] > 200 and pixel[1] < 60  # 빨간 모자이크 그림이 바탕
    assert get_media(title, token).content == second.content and len(drawn) == 1  # 다시 쓰고 다시 안 그림


def test_sample_failure_remembered_and_logged_once(env, monkeypatch):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    title, caption = _sample_urls(only_item(token))
    calls = []

    def broken(*args):
        calls.append(args)
        raise OSError("disk")

    monkeypatch.setattr(muse_spec, "_draw", broken)
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    keep = Keep(logging.DEBUG)
    app_logger = logging.getLogger("app")
    app_logger.addHandler(keep)
    try:
        assert get_media(title, token).status_code == 503
        assert get_media(title, token).status_code == 503  # 5분 안: 그리지 않는다
    finally:
        app_logger.removeHandler(keep)
    assert len(calls) == 1
    failures = [r for r in records if r.getMessage() == "muse sample failed"]
    assert len(failures) == 1 and failures[0].levelno == logging.ERROR  # 처음 실패 때 한 번만
    assert all(r.levelno <= logging.DEBUG for r in records if getattr(r, "stage", None) == "muse_sample"
               and r.getMessage() != "muse sample failed")
    assert get_media(caption, token).status_code == 503 and len(calls) == 2  # 종류마다 따로 기억
    # 5분이 지나면 다시 그린다
    monkeypatch.setattr(muse_spec, "_draw", lambda *args: Image.new("RGB", (1080, 1920), "white"))
    now = time.monotonic()
    monkeypatch.setattr(muse_spec.time, "monotonic", lambda: now + muse_spec.SAMPLE_FAIL_SECONDS + 1)
    assert get_media(title, token).status_code == 200


def test_concurrent_sample_requests_draw_once(env, monkeypatch):
    import threading

    a, _, _ = env
    token, post, clip, after = setup_request(a)
    calls = []
    gate = threading.Event()

    def slow(*args):
        calls.append(1)
        gate.wait(5)
        return Image.new("RGB", (1080, 1920), "white")

    monkeypatch.setattr(muse_spec, "_draw", slow)
    item_id = only_item(token)["id"]
    results = []

    def fetch():
        with SessionLocal() as session:
            row = session.get(models.MuseRequest, item_id)
            post_row = session.get(models.Post, row.post_id)
            results.append(muse_spec.sample_file(row, post_row, {}, "s"))

    threads = [threading.Thread(target=fetch) for _ in range(2)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)
    gate.set()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 1 and len(results) == 2 and results[0] == results[1] and results[0].is_file()


def test_deleting_clip_cancels_open_requests_and_samples(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    title, caption = _sample_urls(item)
    outro = media_path(item["samples"][2]["url"])
    font = media_path(item["fonts"][0]["url"])
    assert get_media(title, token).status_code == 200
    assert get_media(outro, token).status_code == 200
    folder = Path(get_settings().upload_dir) / f"muse/{item['id']}"
    assert list(folder.glob("sample-*.png"))
    assert a.delete(f"/api/clips/{clip['id']}").status_code == 204
    assert request_row(item["id"]) is None  # 12-13: 열린 요청은 취소한 뒤 같이 지운다
    assert feed(token).json()["items"] == []
    for path in (title, caption, outro, font):
        assert get_media(path, token).status_code == 404
    assert not folder.exists()


def test_deleting_clip_deletes_done_request(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    with SessionLocal() as session:
        session.get(models.MuseRequest, item["id"]).status = models.MUSE_DONE
        session.commit()
    assert a.delete(f"/api/clips/{clip['id']}").status_code == 204
    assert request_row(item["id"]) is None  # 12-13 infra 결정: done 요청(받은 결과)도 클립과 같이 지운다


def test_sample_and_font_url_rules(env, monkeypatch, tmp_path):
    a, b, _ = env
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    (fonts / "hand.ttf").write_bytes(b"\x00\x01\x00\x00fake-font")
    (fonts / "outside.ttf").write_bytes(b"\x00\x01\x00\x00fake-font")
    monkeypatch.setattr(muse_spec, "FONT_DIRS", (fonts,))
    monkeypatch.setattr(muse_spec, "font_source", lambda name: str(fonts / f"{name}.ttf"))
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    request_id = item["id"]
    title, caption = _sample_urls(item)
    font = media_path(item["fonts"][0]["url"])
    got = get_media(font, token)
    assert got.status_code == 200 and got.headers["content-type"] == "font/ttf" and got.content.endswith(b"fake-font")
    # 위조 서명·종류 바꿔치기(s↔t, f→g, s→p)
    forged = title[:-1] + ("0" if title[-1] != "0" else "1")
    assert get_media(forged, token).status_code == 404
    assert get_media(title.replace("/media/s", "/media/t", 1), token).status_code == 404
    assert get_media(font.replace("/media/f", "/media/g", 1), token).status_code == 404
    assert get_media(title.replace("/media/s", "/media/p", 1), token).status_code == 404
    outro = media_path(item["samples"][2]["url"])
    assert get_media(outro, token).status_code == 200
    assert get_media(outro[:-1] + ("0" if outro[-1] != "0" else "1"), token).status_code == 404  # 끝 강조 견본도 위조 서명은 404
    assert get_media(outro.replace("/media/u", "/media/s", 1), token).status_code == 404
    assert get_media(outro.replace("/media/u", "/media/t", 1), token).status_code == 404
    assert get_media(title.replace("/media/s", "/media/u", 1), token).status_code == 404
    # spec의 둘째 글꼴이 없으면(해설형 손글씨는 하나) g는 서명이 맞아도 404
    g_path = muse.signed_media_path(muse.hash_token(token), "g", request_id)
    assert get_media(g_path, token).status_code == 404
    # spec의 글꼴이 정해 둔 폴더 밖이면 404
    monkeypatch.setattr(muse_spec, "font_source", lambda name: str(tmp_path / "elsewhere.ttf"))
    (tmp_path / "elsewhere.ttf").write_bytes(b"x")
    assert get_media(font, token).status_code == 404
    monkeypatch.setattr(muse_spec, "font_source", lambda name: str(fonts / f"{name}.ttf"))
    # 열쇠 없음 401, 남의 열쇠로 만든 서명 404
    assert get_media(title, None).status_code == 401
    other = make_token(b)
    other_path = muse.signed_media_path(muse.hash_token(other), "s", request_id)
    assert get_media(other_path, other).status_code == 404
    assert get_media(muse.signed_media_path(muse.hash_token(other), "u", request_id), other).status_code == 404
    assert get_media(outro, None).status_code == 401
    # spec 없는(예전) 요청의 s·f는 404
    old_post = make_post(a)
    old = send(a, old_post["id"])
    for kind in ("s", "t", "u", "f"):
        assert get_media(muse.signed_media_path(muse.hash_token(token), kind, old["id"]), token).status_code == 404
    # 취소 뒤 404
    assert get_media(caption, token).status_code == 200
    assert a.post(f"/api/muse/requests/{request_id}/cancel").status_code == 200
    for path in (title, caption, outro, font):
        assert get_media(path, token).status_code == 404


def test_spec_media_blocked_after_token_rotate(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    title, _ = _sample_urls(item)
    outro = media_path(item["samples"][2]["url"])
    new = make_token(a)
    assert get_media(title, token).status_code == 401  # 옛 열쇠
    assert get_media(title, new).status_code == 404  # 옛 주소(옛 열쇠 서명)
    assert get_media(outro, token).status_code == 401 and get_media(outro, new).status_code == 404


@pytest.mark.parametrize("style", ["story", "shorts"])
def test_outro_sample_drawn_dimmed_and_reused(env, style):
    a, _, _ = env
    token, post, clip, after = setup_request(a, style=style, headline="작은 줄\n큰 줄")
    item = only_item(token)
    outro = media_path(item["samples"][2]["url"])
    first = get_media(outro, token)
    assert first.status_code == 200 and first.headers["content-type"] == "image/png"
    image = Image.open(io.BytesIO(first.content)).convert("RGB")
    assert image.size == (1080, 1920)
    plain = Image.open(io.BytesIO(get_media(media_path(item["samples"][1]["url"]), token).content)).convert("RGB")
    assert image.getpixel((5, 1900)) != plain.getpixel((5, 1900))  # 사진을 어둡게 한 끝 장면
    root = Path(get_settings().upload_dir)
    [path] = (root / f"muse/{item['id']}").glob("sample-outro-*.png")
    stamp = path.stat().st_mtime_ns
    assert get_media(outro, token).content == first.content and path.stat().st_mtime_ns == stamp


def test_story_outro_sample_is_the_end_card_from_the_spec(env):
    """견본 u는 spec에 굳힌 가게 정보로 끝 카드(어둡게 + 노란 상자)를 그린다. 쇼츠 견본은 같은 카드를 쇼츠 모양(흰 글자, 노란 상자 없음)으로."""
    a, _, _ = env
    token, post, clip, after = setup_request(a, style="story", headline="작은 줄\n큰 줄")
    item = only_item(token)
    assert item["ending"]["draw"]["store"]["area"]
    image = Image.open(io.BytesIO(get_media(media_path(item["samples"][2]["url"]), token).content)).convert("RGB")
    yellow = sum(1 for px in image.crop((100, 700, 980, 1500)).getdata() if px == (255, 214, 0))
    assert yellow > 2000  # 노란 둥근 상자와 노란 지역 글자
    assert image.getpixel((5, 1900)) != (14, 14, 14)  # 사진 위에 어둡게(알파 185)라 바탕색 그대로는 아니다


def test_clip_photo_media_only_for_spec_scenes(env):
    a, b, _ = env
    token = make_token(a)
    post = make_post(a)
    clip = make_clip(a, post["id"], scenes=None)
    unused = add_clip_photo(clip["id"])
    path = muse.signed_media_path(muse.hash_token(token), "v", unused)
    send(a, post["id"])  # 열린 요청은 있지만 spec이 이 사진을 쓰지 않는다
    assert get_media(path, token).status_code == 404


def test_deleting_clip_cancels_and_deletes_taken_request(env):
    """클립을 지우면 뮤즈가 가져간(taken) 요청도 취소된다(12-12 [메인] 보안 검토). 12-13부터는 취소한 뒤 행도 지운다."""
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    assert only_item(token)["follow"] == "strict"
    assert request_row(after["muse"]["id"]).status == models.MUSE_TAKEN
    assert a.delete(f"/api/clips/{clip['id']}").status_code == 204
    assert request_row(after["muse"]["id"]) is None
    assert feed(token).json()["items"] == []


# ---------------------------------------------------------------- notes

def _upload_with_notes(token, request_id, video: bytes, notes: str | None):
    data = {"request_id": str(request_id)}
    if notes is not None:
        data["notes"] = notes
    with TestClient(app) as anonymous:
        return anonymous.post("/api/muse/results", data=data, files=[("with_subs", ("a.mp4", video, "video/mp4"))],
                              headers=bearer(token))


@needs_ffmpeg
def test_notes_saved_limit_and_not_logged(env, videos, caplog):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    request_id = only_item(token)["id"]
    too_long = _upload_with_notes(token, request_id, videos["good"], "가" * 501)
    assert too_long.status_code == 400 and "500자" in too_long.json()["detail"]
    assert request_row(request_id).status == models.MUSE_TAKEN
    secret = "자막SECRETNOTE" + "나" * 480
    with caplog.at_level(logging.DEBUG):
        ok = _upload_with_notes(token, request_id, videos["good"], secret)
    assert ok.status_code == 200, ok.text
    assert request_row(request_id).notes == secret
    view = a.get(f"/api/clips/{clip['id']}").json()["muse"]
    assert view["status"] == "done" and view["notes"] == secret and view["results"]
    formatter = JsonFormatter()
    assert all("SECRETNOTE" not in formatter.format(record) for record in caplog.records)
    # notes 없이 다시 올리면 지난 notes는 그대로
    assert _upload_with_notes(token, request_id, videos["good"], None).status_code == 200
    assert request_row(request_id).notes == secret
    with SessionLocal() as session:
        assert session.scalar(select(models.MuseRequest.notes).where(models.MuseRequest.id == request_id)) == secret


def _expected_family(name: str) -> str:
    """CI·클라우드에는 꾸밈 글꼴이 없을 수 있다: 실제로 내주는 파일 기준의 family."""
    return muse_spec.served_font_info(name, muse_spec.font_file(name))["family"]


def test_served_font_info_names_the_substitute_not_the_missing_font(tmp_path, monkeypatch):
    from app.clips import richtext

    # 파일이 원래 가리키는 것 그대로면 이름 쪽 family·Google Fonts 이름
    nanum = Path(richtext.NANUM_DIR) / "NanumGothic.ttf"
    monkeypatch.setitem(richtext.FONT_FILES, "hand", str(nanum))
    own = muse_spec.font_file("hand")
    assert own is not None
    assert muse_spec.served_font_info("hand", own)["google_fonts"] == "Gaegu"
    # 꾸밈 글꼴이 없어 굵은 본문 글꼴로 대체됐으면 그 파일의 family(Google Fonts 이름 없음)
    monkeypatch.setitem(richtext.FONT_FILES, "hand", str(tmp_path / "missing" / "Gaegu-Bold.ttf"))
    swapped_path = muse_spec.font_file("hand")
    assert swapped_path is not None
    swapped = muse_spec.served_font_info("hand", swapped_path)
    assert swapped["family"] != "Gaegu Bold" and swapped["google_fonts"] is None
    # 어느 이름의 파일도 아니면 파일 이름, 파일이 없으면 이름 쪽 값
    assert muse_spec.served_font_info("jua", tmp_path / "Mystery-Regular.ttf")["family"] == "Mystery-Regular"
    assert muse_spec.served_font_info("jua", None)["family"] == "Jua"


def test_feed_fonts_follow_substituted_file(env, monkeypatch):
    from app.clips import richtext

    a, _, _ = env
    monkeypatch.setitem(richtext.FONT_FILES, "hand", "/nonexistent/Gaegu-Bold.ttf")
    token, *_ = setup_request(a)
    font = only_item(token)["fonts"][0]
    # 개구가 없어 대체 글꼴로 그려지므로 피드도 Gaegu라고 하지 않는다
    assert font["family"] != "Gaegu Bold" and font["google_fonts"] is None
    assert font["file"] and "Gaegu" not in font["file"]


def test_clip_list_carries_latest_result_request_read_only(env):
    a, b, _ = env
    token, post, clip, after = setup_request(a)
    first = only_item(token)["id"]
    # 결과가 오기 전에는 비어 있다
    listed = {item["id"]: item for item in a.get("/api/clips").json()}
    assert listed[clip["id"]]["muse_result"] is None
    with SessionLocal() as session:
        session.get(models.MuseRequest, first).status = models.MUSE_DONE
        session.add(models.MuseResult(request_id=first, owner_id=session.get(models.MuseRequest, first).owner_id,
                                      variant="with_subs", filename=f"muse/{first}/x.mp4", size_bytes=10, seconds=4.0,
                                      width=1080, height=1920))
        session.commit()
    listed = {item["id"]: item for item in a.get("/api/clips").json()}
    assert listed[clip["id"]]["muse_result"]["id"] == first
    assert [r["variant"] for r in listed[clip["id"]]["muse_result"]["results"]] == ["with_subs"]
    # 다시 맡겨 새 요청(결과 없음)이 최근이어도 받은 결과는 그대로 보인다(muse는 새 요청)
    again = entrust(a, a.get(f"/api/clips/{clip['id']}").json())
    assert again.status_code == 200, again.text
    listed = {item["id"]: item for item in a.get("/api/clips").json()}
    assert listed[clip["id"]]["muse"]["id"] != first and listed[clip["id"]]["muse"]["results"] == []
    assert listed[clip["id"]]["muse_result"]["id"] == first
    # 남의 클립에는 붙지 않는다
    others = {item["id"]: item for item in b.get("/api/clips?scope=all").json()}
    assert others[clip["id"]]["muse_result"] is None and others[clip["id"]]["muse"] is None


# ---------------------------------------------------------------- 자막 있는 판 하나(12-12) · 요청 지우기

def test_new_request_feed_outputs_with_subs_only(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    assert item["outputs"] == ["with_subs"]
    assert "no_subs" not in item["instructions"] and "자막 없는" not in item["instructions"]


@needs_ffmpeg
def test_with_subs_only_makes_done_and_no_subs_still_ok(env, videos):
    from tests.test_muse_results import result_rows, status_of, upload

    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    assert upload(token, item["id"], {"with_subs": videos["good"]}).status_code == 200
    assert status_of(item["id"]) == models.MUSE_DONE
    assert upload(token, item["id"], {"no_subs": videos["good"]}).status_code == 200  # 예전 요청 호환
    assert [row.variant for row in result_rows(item["id"])] == ["no_subs", "with_subs"]


def test_delete_request_unauthorized_and_others_404(env):
    a, b, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    with TestClient(app) as anonymous:
        assert anonymous.delete(f"/api/muse/requests/{item['id']}").status_code == 401
    assert b.delete(f"/api/muse/requests/{item['id']}").status_code == 404
    assert a.delete("/api/muse/requests/999999").status_code == 404
    assert request_row(item["id"]) is not None


def test_delete_taken_request_leaves_feed_and_media_404(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)  # 피드로 가져간(taken) 상태
    title, caption = _sample_urls(item)
    font = media_path(item["fonts"][0]["url"])
    photo = media_path(item["scenes"][0]["url"])
    assert get_media(title, token).status_code == 200
    folder = Path(get_settings().upload_dir) / f"muse/{item['id']}"
    assert list(folder.glob("sample-*.png"))
    assert a.delete(f"/api/muse/requests/{item['id']}").status_code == 204
    assert request_row(item["id"]) is None
    assert feed(token).json()["items"] == []
    for path in (title, caption, font, photo):
        assert get_media(path, token).status_code == 404
    assert not folder.exists()


@needs_ffmpeg
def test_delete_done_request_removes_results_and_folder(env, videos):
    from tests.test_muse_results import result_rows, upload

    a, _, _ = env
    token, post, clip, after = setup_request(a)
    item = only_item(token)
    assert upload(token, item["id"], {"with_subs": videos["good"]}).status_code == 200
    folder = Path(get_settings().upload_dir) / f"muse/{item['id']}"
    assert any(folder.glob("with_subs-*.mp4"))
    assert a.delete(f"/api/muse/requests/{item['id']}").status_code == 204
    assert result_rows(item["id"]) == [] and not folder.exists()
    assert a.get("/api/muse/requests").json()["requests"] == []


def test_shorts_outro_sample_is_the_end_card_in_shorts_look(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a, style="shorts", headline="작은 줄\n큰 줄")
    item = only_item(token)
    store = item["ending"]["draw"]["store"]
    assert store["area"]
    image = Image.open(io.BytesIO(get_media(media_path(item["samples"][2]["url"]), token).content)).convert("RGB")
    assert image.size == (1080, 1920)
    yellow = sum(1 for px in image.crop((100, 700, 980, 1500)).getdata() if px == (255, 214, 0))
    assert yellow < 50  # 정보형·해설형의 노란 상자·노란 지역이 아니라 쇼츠 모양
    plain = Image.open(io.BytesIO(get_media(media_path(item["samples"][1]["url"]), token).content)).convert("RGB")
    assert image.crop((100, 700, 980, 1500)).tobytes() != plain.crop((100, 700, 980, 1500)).tobytes()


# ---------------------------------------------------------------- 목소리 입히기(kind=voice, 12-15 #51)


def make_done_clip(client, post_id, *, seconds=1.0, voice_status="", style="shorts") -> dict:
    """써봄 영상이 완성된 클립(영상 파일은 DB·디스크에 직접 둔다)."""
    clip = make_clip(client, post_id, style=style, maker="sseobom")
    root = Path(get_settings().upload_dir)
    name = f"clips/{clip['id']}/clip-{time.time_ns()}.mp4"
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(b"fake-mp4")
    with SessionLocal() as session:
        row = session.get(models.Clip, clip["id"])
        row.status, row.video_path, row.video_seconds = models.CLIP_DONE, name, seconds
        row.rendered_at = muse._now()
        row.voice_status = voice_status
        session.commit()
    return client.get(f"/api/clips/{clip['id']}").json()


def entrust_voice(client, clip, voice=None, note=""):
    body = {"base_updated_at": clip["updated_at"], "note": note}
    if voice is not None:
        body["voice"] = voice
    return client.post(f"/api/clips/{clip['id']}/muse-voice", json=body)


def voice_setup(client, **kwargs):
    token = make_token(client)
    post = make_post(client)
    return token, post, make_done_clip(client, post["id"], **kwargs)


def test_voice_request_feed_has_kind_voice_video_and_scene_times(env):
    a, _, _ = env
    token, _, clip = voice_setup(a, seconds=7.5)
    response = entrust_voice(a, clip, "warm-female")
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["muse"] is None  # 자막 요청 칸과 섞이지 않는다
    assert view["muse_voice"]["kind"] == "voice" and view["muse_voice"]["voice"] == "warm-female"
    item = only_item(token)
    assert item["kind"] == "voice" and item["voice"] == "warm-female" and item["follow"] == "strict"
    assert item["outputs"] == ["with_voice"] and item["media"] == []
    assert "목소리만 더한다" in item["instructions"] and "음악은 목소리가 나올 때 줄인다" in item["instructions"]
    assert item["video"]["seconds"] == 7.5 and item["total_seconds"] == 7.5
    assert item["script"] == "구미에서 칼국수 찾으면 바지락이 가득 들어가요 국물이 시원해요"
    assert [(s["at"], s["seconds"]) for s in item["scenes"]] == [(0.0, 2.5), (2.5, 3.0), (5.5, 2.0)]
    assert all({"script_from", "script_until", "narration"} <= set(s) for s in item["scenes"])
    assert "samples" not in item and "fonts" not in item
    media = get_media(media_path(item["video"]["url"]), token)
    assert media.status_code == 200 and media.content == b"fake-mp4" and media.headers["content-type"] == "video/mp4"
    assert get_media(media_path(item["video"]["url"]), "x" * 40).status_code == 401


def test_voice_video_404_after_cancel_rerender_and_for_clip_requests(env):
    a, _, _ = env
    token, _, clip = voice_setup(a)
    entrust_voice(a, clip)
    url = only_item(token)["video"]["url"]
    with SessionLocal() as session:  # 영상을 다시 만들었다 → 옛 주소는 막는다
        row = session.get(models.Clip, clip["id"])
        row.rendered_at = muse._now().replace(year=2001)
        session.commit()
    assert get_media(media_path(url), token).status_code == 404
    with SessionLocal() as session:
        row = session.get(models.Clip, clip["id"])
        row.rendered_at = None
        session.commit()
    assert get_media(media_path(url), token).status_code == 404  # 표식이 다르면(빈 값) 막힌다
    # 자막 요청의 id로 w 주소를 만들어도 열리지 않는다
    token2, _, _, after = setup_request(a)  # 새 열쇠(옛 열쇠는 바뀐다)
    signed = muse.signed_media_path(muse.hash_token(token2), "w", after["muse"]["id"])
    assert get_media(signed, token2).status_code == 404


def test_clip_request_feed_shape_unchanged_and_has_no_kind(env):
    a, _, _ = env
    token, _, _, _ = setup_request(a)
    item = only_item(token)
    assert "kind" not in item and "video" not in item and item["outputs"] == ["with_subs"]


def test_voice_request_rules(env):
    a, b, _ = env
    token, post, clip = voice_setup(a)
    assert entrust_voice(b, clip).status_code == 403  # 남의 클립
    assert entrust_voice(a, clip, "no-such-voice").status_code == 400
    # 영상이 없는 클립
    raw = make_clip(a, make_post(a)["id"], maker="sseobom")
    assert entrust_voice(a, raw).status_code == 409
    # 첫 요청은 기본값, 재요청은 대기 중인 요청만 바꿔 낸다
    first = entrust_voice(a, clip)
    assert first.status_code == 200 and first.json()["muse_voice"]["voice"] == "bright-female"
    second = entrust_voice(a, first.json(), "rough-male")
    assert second.status_code == 200
    assert second.json()["muse_voice"]["id"] != first.json()["muse_voice"]["id"]
    assert request_row(first.json()["muse_voice"]["id"]).status == models.MUSE_CANCELLED
    only_item(token)  # 가져가면
    taken = entrust_voice(a, second.json())
    assert taken.status_code == 409


def test_voice_blocked_when_recorded_voice_in_clip(env):
    a, _, _ = env
    _, _, clip = voice_setup(a, voice_status="ready")
    assert "녹음한 목소리" in clip["muse_voice_blocked"]
    response = entrust_voice(a, clip)
    assert response.status_code == 409 and "녹음한 목소리" in response.json()["detail"]
    assert a.get("/api/muse/requests").json()["requests"] == []
    # 녹음이 없으면 막히지 않는다
    _, _, free = voice_setup(a)
    assert free["muse_voice_blocked"] == ""


def test_voice_requires_connected_key(env):
    a, _, _ = env
    post = make_post(a)
    clip = make_done_clip(a, post["id"])
    assert entrust_voice(a, clip).status_code == 409


def test_last_voice_is_remembered_from_recent_voice_request(env):
    a, _, _ = env
    _, _, clip = voice_setup(a)
    assert clip["muse_voice_last"] == "bright-female"
    result = entrust_voice(a, clip, "deep-narrator").json()
    assert result["muse_voice_last"] == "deep-narrator"
    other = make_done_clip(a, make_post(a)["id"])
    assert other["muse_voice_last"] == "deep-narrator"
    # voice 칸을 비우면 지난번 목소리로 맡긴다
    sent = entrust_voice(a, other).json()
    assert sent["muse_voice"]["voice"] == "deep-narrator"


def _voice_upload(token, request_id, content, variant="with_voice"):
    from tests.test_muse_results import upload

    return upload(token, request_id, {variant: content})


@needs_ffmpeg
def test_with_voice_result_rules(env, videos):
    a, _, _ = env
    token, _, clip = voice_setup(a, seconds=1.0)
    request_id = entrust_voice(a, clip).json()["muse_voice"]["id"]
    only_item(token)
    # 자막판만 보내면 거부
    assert _voice_upload(token, request_id, videos["good"], "with_subs").status_code == 400
    assert _voice_upload(token, request_id, videos["good"], "no_subs").status_code == 400
    # 길이가 ±0.5초를 넘게 다르면 422
    with SessionLocal() as session:
        row = session.get(models.MuseRequest, request_id)
        row.spec = {**row.spec, "video_seconds": 3.0}
        session.commit()
    too_long = _voice_upload(token, request_id, videos["good"])
    assert too_long.status_code == 422 and "길이" in too_long.json()["detail"]
    assert request_row(request_id).status == models.MUSE_TAKEN
    with SessionLocal() as session:
        row = session.get(models.MuseRequest, request_id)
        row.spec = {**row.spec, "video_seconds": 1.3}
        session.commit()
    ok = _voice_upload(token, request_id, videos["good"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["files"][0]["variant"] == "with_voice"
    view = a.get(f"/api/clips/{clip['id']}").json()
    assert view["muse_voice"]["status"] == "done" and view["muse_voice_result"]["results"][0]["variant"] == "with_voice"
    assert view["muse"] is None and view["muse_result"] is None


@needs_ffmpeg
def test_clip_request_rejects_with_voice_and_variants_do_not_overwrite(env, videos):
    a, _, _ = env
    token, _, clip, after = setup_request(a)
    only_item(token)
    request_id = after["muse"]["id"]
    assert _voice_upload(token, request_id, videos["good"]).status_code == 400
    assert _voice_upload(token, request_id, videos["good"], "with_subs").status_code == 200
    # 같은 글 두 번째 요청(목소리)은 자막 결과를 덮지 않는다: 다른 요청·다른 칸
    voice_clip = make_done_clip(a, make_post(a)["id"], seconds=1.0)
    voice_id = entrust_voice(a, voice_clip).json()["muse_voice"]["id"]
    assert voice_id != request_id
    assert [r.variant for r in __import__("tests.test_muse_results", fromlist=["x"]).result_rows(request_id)] == ["with_subs"]


def test_clip_refuses_shortform_only_voices(env):
    a, _, _ = env
    _, _, clip = voice_setup(a)
    for name in ("shortform-1", "shortform-2", "shortform-3"):
        response = entrust_voice(a, clip, name)
        assert response.status_code == 400 and "모르는 목소리" in response.json()["detail"]
    assert a.get("/api/muse/requests").json()["requests"] == []
    assert clip["muse_voice_last"] == "bright-female"
