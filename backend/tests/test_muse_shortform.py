"""숏폼 목소리를 뮤즈에게 맡기기(이슈 #95, docs/tasks/muse-feed.md "12-21"): 클립 목소리 요청(kind=voice, with_voice)과
같은 요청·피드·결과 길에 숏폼(shortform_id, 글 없음)을 더했다.

계정 두 개(alice, bob)로 로그인한 상태에서 시험한다. 숏폼은 DB에 바로 '영상 확인' 상태로 만든다(실제 AI·영상 만들기 없음).
"""

import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import models, muse, muse_spec
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)
from tests.test_muse_feed import (  # noqa: F401
    ITEM_KEYS, bearer, feed, get_media, make_post, make_token, media_path, muse_env, send,
)
from tests.test_muse_results import env, needs_ffmpeg, result_rows, upload, videos  # noqa: F401

SCENES = [
    {"n": 1, "text": "바나나는 / ==베리==예요", "seconds": 2.5},
    {"n": 2, "text": "딸기는 베리가 / 아니에요", "seconds": 3.0},
    {"n": 3, "text": "1950년에 처음 / 밝혀졌어요", "seconds": 2.0},
]


@pytest.fixture
def sf_env(env):  # noqa: F811
    # 다른 테스트가 남긴 그림까지 세지 않게(파일이 남지 않았는지 보는 테스트가 있다)
    shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)
    yield env
    with SessionLocal() as session:
        session.execute(delete(models.MuseRequest))
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)


def make_shortform(owner_id: int, *, status=models.SF_FINAL_REVIEW, seconds=7.5, voice_path="", scenes=SCENES) -> int:
    """목소리 없이 만든 완성 영상이 있는 숏폼(영상 파일은 디스크에 직접 둔다)."""
    with SessionLocal() as session:
        sf = models.Shortform(owner_id=owner_id, status=status, seed="베리", topic="바나나는 베리", title="바나나가 베리라고?",
                              scenes=scenes, options={"voice": {"mode": "none"}}, voice_path=voice_path,
                              video_seconds=seconds)
        sf.topic_approved_at = sf.script_approved_at = muse._now()
        session.add(sf)
        session.flush()
        sf.video_path = video_file(sf.id)
        session.commit()
        return sf.id


def video_file(shortform_id: int) -> str:
    root = Path(get_settings().upload_dir)
    name = f"shortforms/{shortform_id}/video-{time.time_ns()}.mp4"
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(b"fake-shortform-mp4")
    return name


def view(client, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def entrust(client, shortform_id: int, voice: str | None = None, note: str = "", base: str | None = None):
    body = {"base_updated_at": base or view(client, shortform_id)["updated_at"], "note": note}
    if voice is not None:
        body["voice"] = voice
    return client.post(f"/api/shortforms/{shortform_id}/muse-voice", json=body)


def setup(client, ids, **kwargs) -> tuple[str, int]:
    token = make_token(client)
    return token, make_shortform(ids[0], **kwargs)


def only_item(token) -> dict:
    response = feed(token)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1, items
    return items[0]


def row(request_id: int) -> models.MuseRequest:
    with SessionLocal() as session:
        return session.get(models.MuseRequest, request_id)


def set_sf(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(sf, key, value)
        session.commit()


# ---------------------------------------------------------------- 맡기기·피드


def test_entrust_feeds_voice_item_with_source_and_scene_times(sf_env):
    a, _, ids = sf_env
    token, sf_id = setup(a, ids)
    response = entrust(a, sf_id, "deep-narrator", note="차분하게")
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["status"] == models.SF_FINAL_REVIEW  # 숏폼 상태는 그대로
    muse_view = out["muse_voice"]
    assert muse_view["request"]["status"] == "waiting" and muse_view["request"]["kind"] == "voice"
    assert muse_view["request"]["shortform_id"] == sf_id and muse_view["request"]["post_id"] is None
    assert muse_view["request"]["voice"] == "deep-narrator" and muse_view["last"] == "deep-narrator"
    assert muse_view["stale"] is False and muse_view["blocked"] == "" and muse_view["result"] is None
    assert muse_view["result_stale"] is False

    item = only_item(token)
    assert ITEM_KEYS <= set(item)
    assert item["kind"] == "voice" and item["source"] == "shortform" and item["outputs"] == ["with_voice"]
    assert item["title"] == "바나나가 베리라고?" and item["media"] == [] and item["request_note"] == "차분하게"
    assert item["place"] == item["store_name"] == item["store_address"] == ""
    assert item["script"] == "바나나는 베리예요 딸기는 베리가 아니에요 1950년에 처음 밝혀졌어요"
    assert item["body_text"] == item["script"]
    assert [(s["at"], s["seconds"]) for s in item["scenes"]] == [(0.0, 2.5), (2.5, 3.0), (5.5, 2.0)]
    assert all({"script_from", "script_until", "narration", "text"} <= set(s) for s in item["scenes"])
    assert item["video"]["seconds"] == 7.5 and item["total_seconds"] == 7.5
    assert "목소리만 더한다" in item["instructions"] and "숏폼" in item["instructions"]
    media = get_media(media_path(item["video"]["url"]), token)
    assert media.status_code == 200 and media.content == b"fake-shortform-mp4"
    assert media.headers["content-type"] == "video/mp4"
    assert get_media(media_path(item["video"]["url"]), "x" * 40).status_code == 401
    assert row(muse_view["request"]["id"]).status == models.MUSE_TAKEN


def test_clip_voice_item_shape_unchanged(sf_env):
    """클립 목소리 항목에는 source 칸이 없고 지시문도 그대로다(숏폼 칸만 더했다)."""
    spec = {"kind": "voice", "voice": "warm-female", "script": "a", "scenes": [], "video_seconds": 1.0}
    fields = muse_spec.voice_feed_fields(spec, 1, lambda kind, media_id: f"/{kind}{media_id}")
    assert "source" not in fields and fields["instructions"] == muse_spec.VOICE_INSTRUCTIONS


def test_entrust_rules(sf_env):
    a, b, ids = sf_env
    token, sf_id = setup(a, ids)
    assert entrust(b, sf_id, base=view(a, sf_id)["updated_at"]).status_code == 403  # 남의 숏폼
    assert entrust(a, sf_id, "no-such-voice").status_code == 400
    assert entrust(a, sf_id, base="2001-01-01T00:00:00").status_code == 409  # 다른 곳에서 바꿈
    # 영상이 없는 단계·목소리가 들어간 영상은 막고 까닭을 보여 준다
    early = make_shortform(ids[0], status=models.SF_VOICE_WAIT)
    set_sf(early, video_path="")
    assert "영상을 먼저" in view(a, early)["muse_voice"]["blocked"]
    assert entrust(a, early).status_code == 409
    voiced = make_shortform(ids[0], voice_path="shortforms/x/voice.m4a")
    blocked = view(a, voiced)["muse_voice"]["blocked"]
    assert "목소리가 들어간" in blocked
    response = entrust(a, voiced)
    assert response.status_code == 409 and response.json()["detail"] == blocked
    # 첫 요청은 기본 목소리, 다시 맡기면 대기 중인 요청만 바꿔 낸다
    first = entrust(a, sf_id).json()["muse_voice"]["request"]
    assert first["voice"] == muse_spec.SHORTFORM_DEFAULT_VOICE == "resonant-male"
    second = entrust(a, sf_id, "rough-male").json()["muse_voice"]["request"]
    assert second["id"] != first["id"] and row(first["id"]).status == models.MUSE_CANCELLED
    only_item(token)  # 뮤즈가 가져가면
    assert entrust(a, sf_id).status_code == 409


def test_entrust_needs_key_and_approved_shortform_ok(sf_env):
    a, _, ids = sf_env
    sf_id = make_shortform(ids[0], status=models.SF_APPROVED)
    response = entrust(a, sf_id)
    assert response.status_code == 409 and "뮤즈 연결" in response.json()["detail"]
    make_token(a)
    assert entrust(a, sf_id).status_code == 200


def test_others_do_not_see_muse_fields(sf_env):
    a, b, ids = sf_env
    _, sf_id = setup(a, ids)
    entrust(a, sf_id, note="메모")
    assert view(b, sf_id)["muse_voice"] is None
    listed = a.get("/api/shortforms").json()
    assert listed and all("muse_voice" not in item for item in listed)  # 목록에는 칸이 없다(#223)


def test_rerender_makes_request_stale_and_video_404(sf_env):
    a, _, ids = sf_env
    token, sf_id = setup(a, ids)
    entrust(a, sf_id)
    url = only_item(token)["video"]["url"]
    set_sf(sf_id, video_path=video_file(sf_id))  # 영상을 다시 만들었다
    assert get_media(media_path(url), token).status_code == 404
    out = view(a, sf_id)["muse_voice"]
    assert out["stale"] is True and out["request"]["status"] == "taken"
    # 목소리를 넣은 영상으로 바뀌어도 받을 수 없다
    set_sf(sf_id, voice_path="shortforms/x/v.m4a")
    assert view(a, sf_id)["muse_voice"]["stale"] is True


def test_waiting_request_stays_waiting_while_video_not_ready(sf_env):
    a, _, ids = sf_env
    token, sf_id = setup(a, ids)
    request_id = entrust(a, sf_id).json()["muse_voice"]["request"]["id"]
    set_sf(sf_id, status=models.SF_VOICE_WAIT)  # 되돌림: 영상 확인을 벗어났다
    assert feed(token).json()["items"] == []
    assert row(request_id).status == models.MUSE_WAITING
    set_sf(sf_id, status=models.SF_FINAL_REVIEW)
    assert only_item(token)["id"] == request_id


def test_w_url_of_clip_request_cannot_open_shortform(sf_env):
    """숏폼 요청 id가 아닌 요청(글에서 보낸 요청)의 w 주소는 404."""
    a, _, ids = sf_env
    token = make_token(a)
    post = make_post(a)
    sent = send(a, post["id"])
    signed = muse.signed_media_path(muse.hash_token(token), "w", sent["id"])
    assert get_media(signed, token).status_code == 404


def test_cancel_resend_and_one_open_request_per_shortform(sf_env):
    a, _, ids = sf_env
    token, sf_id = setup(a, ids)
    other = make_shortform(ids[0])
    first = entrust(a, sf_id).json()["muse_voice"]["request"]["id"]
    # 다른 숏폼의 요청과 서로 막지 않는다(글이 없는 요청끼리 묶이지 않게)
    second = entrust(a, other).json()["muse_voice"]["request"]["id"]
    assert len(feed(token).json()["items"]) == 2
    assert a.post(f"/api/muse/requests/{first}/resend").status_code == 200
    assert row(first).status == models.MUSE_WAITING and row(second).status == models.MUSE_TAKEN
    assert a.post(f"/api/muse/requests/{first}/cancel").status_code == 200
    assert view(a, sf_id)["muse_voice"]["request"]["status"] == "cancelled"
    # 영상을 다시 만들었으면 다시 보내기는 409(새로 맡겨야 한다)
    set_sf(other, video_path=video_file(other))
    response = a.post(f"/api/muse/requests/{second}/resend")
    assert response.status_code == 409 and "새로 맡겨" in response.json()["detail"]


def test_shortform_requests_not_in_post_request_list(sf_env):
    a, _, ids = sf_env
    _, sf_id = setup(a, ids)
    entrust(a, sf_id)
    assert a.get("/api/muse/requests").json()["requests"] == []


# ---------------------------------------------------------------- 결과 받기


@needs_ffmpeg
def test_with_voice_result_rules_and_view(sf_env, videos):  # noqa: F811
    a, _, ids = sf_env
    token, sf_id = setup(a, ids, seconds=1.2)
    request_id = entrust(a, sf_id).json()["muse_voice"]["request"]["id"]
    only_item(token)
    assert upload(token, request_id, {"with_subs": videos["good"]}).status_code == 400
    set_sf(sf_id, video_seconds=9.0)  # 숏폼 칸이 아니라 굳힌 spec 길이로 잰다
    with SessionLocal() as session:
        item = session.get(models.MuseRequest, request_id)
        item.spec = {**item.spec, "video_seconds": 3.0}
        session.commit()
    too_long = upload(token, request_id, {"with_voice": videos["good"]})
    assert too_long.status_code == 422 and "길이" in too_long.json()["detail"]
    assert row(request_id).status == models.MUSE_TAKEN
    with SessionLocal() as session:
        item = session.get(models.MuseRequest, request_id)
        item.spec = {**item.spec, "video_seconds": 1.2}
        session.commit()
    with TestClient(app) as anonymous:  # notes(뮤즈가 바꾼 점)와 함께 보낸다
        response = anonymous.post("/api/muse/results", data={"request_id": str(request_id), "notes": "3번 장면 0.4초 넘침"},
                                  files=[("with_voice", ("v.mp4", videos["good"], "video/mp4"))], headers=bearer(token))
    assert response.status_code == 200, response.text
    assert [r.variant for r in result_rows(request_id)] == ["with_voice"]
    out = view(a, sf_id)
    assert out["status"] == models.SF_FINAL_REVIEW  # 결과가 와도 숏폼 상태는 그대로
    muse_view = out["muse_voice"]
    assert muse_view["request"]["status"] == "done" and muse_view["result"]["id"] == request_id
    assert muse_view["result"]["notes"] == "3번 장면 0.4초 넘침"
    result = muse_view["result"]["results"][0]
    assert result["variant"] == "with_voice"
    file = a.get(f"/api/muse/results/{result['id']}/file?download=1")
    assert file.status_code == 200 and "attachment" in file.headers["content-disposition"]
    assert muse_view["result_stale"] is False
    # 영상을 다시 만들었어도 이미 가져간 요청의 결과는 받는다(화면이 '예전 영상 기준'을 알린다)
    set_sf(sf_id, video_path=video_file(sf_id))
    again = upload(token, request_id, {"with_voice": videos["good"]})
    assert again.status_code == 200, again.text
    assert view(a, sf_id)["muse_voice"]["result_stale"] is True  # 화면이 '예전 영상 기준'을 알린다


@needs_ffmpeg
def test_result_refused_for_other_owner_or_deleted_shortform(sf_env, videos):  # noqa: F811
    a, b, ids = sf_env
    token, sf_id = setup(a, ids, seconds=1.0)
    request_id = entrust(a, sf_id).json()["muse_voice"]["request"]["id"]
    only_item(token)
    other_token = make_token(b)
    assert upload(other_token, request_id, {"with_voice": videos["good"]}).status_code == 404
    set_sf(sf_id, owner_id=ids[1])  # 숏폼 주인이 바뀌었다(있을 수 없는 일이지만 한 번 더 본다)
    assert upload(token, request_id, {"with_voice": videos["good"]}).status_code == 404


@needs_ffmpeg
def test_deleting_shortform_deletes_requests_results_and_files(sf_env, videos):  # noqa: F811
    a, _, ids = sf_env
    token, sf_id = setup(a, ids, seconds=1.0)
    request_id = entrust(a, sf_id).json()["muse_voice"]["request"]["id"]
    only_item(token)
    assert upload(token, request_id, {"with_voice": videos["good"]}).status_code == 200
    folder = Path(get_settings().upload_dir) / "muse" / str(request_id)
    assert folder.is_dir()
    assert a.delete(f"/api/shortforms/{sf_id}").status_code == 204
    assert row(request_id) is None and result_rows(request_id) == []
    assert not folder.exists()
    with SessionLocal() as session:
        assert session.scalar(select(models.MuseRequest.id).where(models.MuseRequest.shortform_id == sf_id)) is None


# ---------------------------------------------------------------- 숏폼 전용 목소리 3개(12-23 #117)


def test_shortform_voices_default_is_free_and_listed_first(sf_env):
    a, _, ids = sf_env
    _, sf_id = setup(a, ids)
    assert list(muse_spec.SHORTFORM_VOICES) == [*muse_spec.VOICES, "shortform-1", "shortform-2", "shortform-3"]  # 무료 먼저
    assert view(a, sf_id)["muse_voice"]["last"] == "resonant-male"
    for name in ("shortform-1", "shortform-2", "shortform-3"):
        assert entrust(a, sf_id, name).json()["muse_voice"]["request"]["voice"] == name


def test_shortform_voice_feed_name_is_passed_through(sf_env):
    a, _, ids = sf_env
    token, sf_id = setup(a, ids)
    assert entrust(a, sf_id, "shortform-1").status_code == 200
    assert only_item(token)["voice"] == "shortform-1"


def test_shortform_default_ignores_clip_and_other_shortform_last_voice(sf_env):
    a, _, ids = sf_env
    _, first = setup(a, ids)
    assert entrust(a, first, "shortform-1").status_code == 200
    other = make_shortform(ids[0])
    assert view(a, other)["muse_voice"]["last"] == "resonant-male"  # 다른 편에서 고른 것이 앞서지 않는다
    assert view(a, first)["muse_voice"]["last"] == "shortform-1"  # 이 편에 맡긴 요청이 있으면 그 목소리
    sent = entrust(a, other).json()["muse_voice"]["request"]  # 비우면 기본값
    assert sent["voice"] == "resonant-male"


def test_shortform_voice_screen_list_and_cost_notes():
    """화면(muse.ts)의 기본값·순서는 서버와 같고, 크레딧 안내는 무료·크레딧 두 가지다(#194). 프런트 시험 도구가 없어 글로 확인한다."""
    source = Path(__file__).resolve().parents[2] / "frontend" / "lib" / "api" / "muse.ts"
    if not source.exists():
        pytest.skip("프런트 소스가 없는 환경(백엔드 이미지)")
    text = source.read_text(encoding="utf-8")
    assert f'SHORTFORM_VOICE_DEFAULT = "{muse_spec.SHORTFORM_DEFAULT_VOICE}"' in text
    assert text.index("...MUSE_VOICES.map") < text.index('key: "shortform-1"')
    assert '"크레딧이 들지 않아요."' in text and "크레딧 사용(1편 약 300~400). ${again}" in text


def test_shortform_voice_does_not_leak_into_clip_last_voice(sf_env):
    a, _, ids = sf_env
    _, sf_id = setup(a, ids)
    assert entrust(a, sf_id, "shortform-2").status_code == 200
    with SessionLocal() as session:
        assert muse.last_voice(session, ids[0]) == muse_spec.DEFAULT_VOICE == "bright-female"
    sf2 = make_shortform(ids[0])
    assert entrust(a, sf2, "deep-narrator").status_code == 200
    with SessionLocal() as session:
        assert muse.last_voice(session, ids[0]) == "bright-female"


# ---------------------------------------------------------------- 새 영상이 나오면 예전 목소리 판 지우기(#126)


def render_saved(shortform_id: int, *, commit: bool = True) -> str:
    """워커의 영상 만들기 저장(RenderStep.save)을 실제 코드로 돌린다(영상 파일만 가짜). 새 영상 경로를 돌려준다."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, shortform_id)
        sf.status = models.SF_RENDERING
        session.commit()
        new = video_file(shortform_id)
        jobs.RenderStep().save(session, sf, None, (new, 7.5))
        session.commit() if commit else session.rollback()
    return new


def voice_result(a, ids, videos, **kwargs):  # noqa: F811
    """목소리 판을 받은 숏폼: (열쇠, 숏폼 id, 요청 id, 목소리 판 파일)."""
    token, sf_id = setup(a, ids, **kwargs)
    request_id = entrust(a, sf_id, "deep-narrator").json()["muse_voice"]["request"]["id"]
    only_item(token)
    assert upload(token, request_id, {"with_voice": videos["good"]}).status_code == 200
    stored = Path(get_settings().upload_dir) / result_rows(request_id)[0].filename
    assert stored.is_file()
    return token, sf_id, request_id, stored


@needs_ffmpeg
def test_new_video_removes_old_voice_version_only(sf_env, videos):  # noqa: F811
    a, _, ids = sf_env
    _, sf_id, request_id, stored = voice_result(a, ids, videos, seconds=1.0)
    token, _, other_request, other_stored = voice_result(a, ids, videos, seconds=1.0)
    set_sf(sf_id, voice_path="shortforms/x/now.m4a")  # 지금 쓰는 목소리는 그대로여야 한다

    render_saved(sf_id)

    assert result_rows(request_id) == [] and not stored.exists()
    assert row(request_id).status == models.MUSE_CANCELLED
    assert result_rows(other_request) and other_stored.is_file() and row(other_request).status == models.MUSE_DONE
    out = view(a, sf_id)
    assert out["has_voice"] is True
    assert out["muse_voice"]["request"] is None and out["muse_voice"]["result"] is None
    assert out["muse_voice"]["last"] == "deep-narrator"
    assert upload(token, request_id, {"with_voice": videos["good"]}).status_code == 404  # 늦은 결과
    assert result_rows(request_id) == [] and not stored.parent.exists()


@needs_ffmpeg
def test_uncommitted_render_keeps_voice_version(sf_env, videos):  # noqa: F811
    a, _, ids = sf_env
    _, sf_id, request_id, stored = voice_result(a, ids, videos, seconds=1.0)
    render_saved(sf_id, commit=False)
    assert stored.is_file() and result_rows(request_id) and row(request_id).status == models.MUSE_DONE


def test_new_video_closes_open_request_and_keeps_current_and_narration(sf_env):
    a, _, ids = sf_env
    token, sf_id = setup(a, ids)
    old_id = entrust(a, sf_id).json()["muse_voice"]["request"]["id"]
    only_item(token)
    new_stamp = video_file(sf_id)
    with SessionLocal() as session:
        owner = session.get(models.Shortform, sf_id).owner_id
        keep = models.MuseRequest(shortform_id=sf_id, owner_id=owner, status=models.MUSE_DONE,
                                  spec={"kind": "voice", "source": "shortform", "video_stamp": new_stamp})
        narration = models.MuseRequest(shortform_id=sf_id, owner_id=owner, status=models.MUSE_DONE,
                                       spec={"kind": "narration", "source": "shortform"})
        for item in (keep, narration):
            item.results.append(models.MuseResult(owner_id=owner, variant="with_voice" if item is keep else "narration",
                                                  filename="muse/keep/x"))
            session.add(item)
        session.commit()
        sf = session.get(models.Shortform, sf_id)
        sf.video_path = new_stamp
        assert muse.expire_shortform_voice(session, sf) == []
        session.commit()
        keep_id, narration_id = keep.id, narration.id
    assert row(old_id).status == models.MUSE_CANCELLED
    for request_id in (keep_id, narration_id):
        assert row(request_id).status == models.MUSE_DONE and len(result_rows(request_id)) == 1
