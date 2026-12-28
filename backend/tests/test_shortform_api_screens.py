"""숏폼 화면용 API(이슈 #85): [문장 고치기]·노랑 [직접 확인함]·[다시 확인], 장면 파일·완성 영상 보기와 내려받기 이름,
남의 것은 보기만(403), 덮어쓰기 방지(409), 장면 글 상한 하나로 맞추기(limits.TEXT_MAX = ai/shortform.SCENE_TEXT_MAX).

바깥 AI는 부르지 않는다(AI_PROVIDER=fake). 워커 걸음과 도우미는 tests/test_shortform.py의 것을 그대로 쓴다.
"""

import os
from pathlib import Path

from app import models
from app.ai import shortform as writer
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import jobs, limits
from app.timeutil import now as utc_now
from tests.test_shortform import (  # noqa: F401  (fixture: client, _shortform_env는 autouse)
    _act,
    _create,
    _get,
    _other_user_id,
    _run,
    _set,
    _shortform_env,
    _to_script_review,
    client,
)


def _post(client, sf: dict, path: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{path}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _with_yellow(client) -> dict:
    """대본 확인 단계에서 첫 사실을 노랑(확인 안 함)으로."""
    sf = _to_script_review(client)
    research = dict(sf["research"])
    research["claims"] = [{**research["claims"][0], "color": "yellow", "confirmed": False}] + research["claims"][1:]
    _set(sf["id"], research=research)
    return _get(client, sf["id"])


def test_text_max_is_one_value():
    assert limits.TEXT_MAX == writer.SCENE_TEXT_MAX == 48


# ---------- [문장 고치기] ----------

def test_edit_scene_text_rechecks_and_limits(client):
    sf = _to_script_review(client)
    n = sf["scenes"][0]["n"]
    sf = _post(client, sf, f"scenes/{n}/text", text="고친 첫 장면 문장이에요")
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["scenes"][0]["text"] == "고친 첫 장면 문장이에요"

    too_long = "가" * (limits.TEXT_MAX + 1)
    assert "까지" in _post(client, sf, f"scenes/{n}/text", 422, text=too_long)["detail"]
    _post(client, sf, f"scenes/{n}/text", 422, text="   ")
    _post(client, sf, "scenes/999/text", 422, text="없는 장면")
    # 강조 표시는 글자 수에 세지 않는다
    marked = "==" + "가" * (limits.TEXT_MAX - 2) + "==" + "나다"
    assert _post(client, sf, f"scenes/{n}/text", text=marked)["scenes"][0]["text"] == marked


def test_edit_scene_text_with_new_number_turns_red(client):
    sf = _to_script_review(client)
    n = sf["scenes"][0]["n"]
    sf = _post(client, sf, f"scenes/{n}/text", text="이 다리는 무려 98765미터예요")
    assert sf["script_blockers"], "사실 목록에 없는 숫자는 승인을 막는다"
    _act(client, sf, "approve-script", 409)


def test_edit_after_script_approval_goes_back(client):
    sf = _to_script_review(client)
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert sf["script_approved_at"]
    n = sf["scenes"][0]["n"]
    sf = _post(client, sf, f"scenes/{n}/text", text="승인 뒤에 고친 문장")
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["script_approved_at"] is None and sf["final_approved_at"] is None


def test_edit_refused_while_working(client):
    sf = _create(client)  # research_queued(대기)
    _set(sf["id"], status=models.SF_RESEARCHING)
    _post(client, _get(client, sf["id"]), "scenes/1/text", 409, text="하는 중")


# ---------- [직접 확인함]·[다시 확인] ----------

def test_confirm_yellow_unlocks_approval(client):
    sf = _with_yellow(client)
    claim_id = sf["research"]["claims"][0]["id"]
    assert any("노랑" in b for b in sf["script_blockers"])
    _post(client, sf, "confirm", 422, item_id=claim_id, url="ftp://x")
    _post(client, sf, "confirm", 422, item_id="c999")
    sf = _post(client, sf, "confirm", item_id=claim_id, url="https://example.org/a")
    claim = sf["research"]["claims"][0]
    assert claim["confirmed"] is True and claim["confirmed_url"] == "https://example.org/a"
    assert not any("노랑" in b for b in sf["script_blockers"])
    sf = _post(client, sf, "confirm", item_id=claim_id, checked=False)  # 끄기
    assert sf["research"]["claims"][0]["confirmed"] is False
    sf = _post(client, sf, "confirm", item_id=claim_id)
    assert _act(client, sf, "approve-script")["status"] == models.SF_ASSETS_QUEUED


def test_confirm_refuses_red_and_wrong_stage(client):
    sf = _to_script_review(client)
    research = dict(sf["research"])
    research["claims"] = [{**research["claims"][0], "color": "red"}] + research["claims"][1:]
    _set(sf["id"], research=research)
    sf = _get(client, sf["id"])
    claim_id = sf["research"]["claims"][0]["id"]
    assert "빨강" in _post(client, sf, "confirm", 409, item_id=claim_id)["detail"]
    _set(sf["id"], status=models.SF_VOICE_WAIT, script_approved_at=utc_now())
    _post(client, _get(client, sf["id"]), "confirm", 409, item_id=claim_id)


def test_remove_red_claim_needs_sentence_fix(client):
    """이슈 #152: 빨강 사실을 빼는 길. 빼도 그 사실에 기댄 문장은 고치기 전까지 빨강이다."""
    sf = _to_script_review(client)
    claim_id = next(c for s in sf["scenes"] for c in s.get("claim_ids") or [])
    research = dict(sf["research"])
    research["claims"] = [{**c, "color": "red"} if c["id"] == claim_id else c for c in research["claims"]]
    _set(sf["id"], research=research)
    sf = _get(client, sf["id"])
    used = [s["n"] for s in sf["scenes"] if claim_id in (s.get("claim_ids") or [])]
    _post(client, sf, "claims/c999/remove", 422)
    sf = _post(client, sf, f"claims/{claim_id}/remove")
    assert claim_id not in [c["id"] for c in sf["research"]["claims"]]
    assert not any(claim_id in (s.get("claim_ids") or []) for s in sf["scenes"])
    issues = [i for i in sf["research"]["script_issues"] if i["kind"] == "removed"]
    assert sorted(i["scene"] for i in issues) == used and all(i["color"] == "red" for i in issues)
    _act(client, sf, "approve-script", 409)
    sf = _post(client, sf, "recheck")  # 다시 확인해도 남는다
    assert [i for i in sf["research"]["script_issues"] if i["kind"] == "removed"]
    for n in used:
        sf = _post(client, sf, f"scenes/{n}/text", text="근거 없는 말을 뺀 문장이에요")
    assert not [i for i in sf["research"]["script_issues"] if i["kind"] == "removed"]


def test_remove_claim_refuses_not_red(client):
    sf = _with_yellow(client)
    _post(client, sf, f"claims/{sf['research']['claims'][0]['id']}/remove", 409)


def test_recheck_only_in_script_review(client):
    sf = _to_script_review(client)
    before = [c.get("color") for c in sf["research"]["claims"]]
    sf = _post(client, sf, "recheck")
    assert [c.get("color") for c in sf["research"]["claims"]] == before
    cancelled = _act(client, sf, "cancel")
    _post(client, cancelled, "recheck", 409)


# ---------- 남의 것·덮어쓰기 방지 ----------

def test_others_cannot_edit_or_confirm(client):
    sf = _with_yellow(client)
    _set(sf["id"], owner_id=_other_user_id())
    seen = _get(client, sf["id"])
    assert seen["can_edit"] is False
    n = seen["scenes"][0]["n"]
    _post(client, seen, f"scenes/{n}/text", 403, text="남의 것")
    _post(client, seen, "confirm", 403, item_id=seen["research"]["claims"][0]["id"])
    _post(client, seen, "recheck", 403)
    _post(client, seen, f"claims/{seen['research']['claims'][0]['id']}/remove", 403)


def test_stale_base_updated_at_is_409(client):
    sf = _with_yellow(client)
    old = dict(sf)
    n = sf["scenes"][0]["n"]
    sf = _post(client, sf, f"scenes/{n}/text", text="먼저 고친 문장")
    _post(client, old, f"scenes/{n}/text", 409, text="늦게 고친 문장")
    _post(client, old, "confirm", 409, item_id=old["research"]["claims"][0]["id"])
    _post(client, old, "recheck", 409)
    assert _get(client, sf["id"])["scenes"][0]["text"] == "먼저 고친 문장"


# ---------- 파일 보기 ----------

def _write(shortform_id: int, name: str, data: bytes) -> str:
    folder = jobs.shortform_dir(shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    return jobs._relative(folder / name)


def _add_asset(shortform_id: int, n: int, path: str, *, status: str = models.SF_ASSET_DONE,
               kind: str = models.SF_ASSET_UPLOAD) -> None:
    with SessionLocal() as session:
        session.add(models.ShortformAsset(shortform_id=shortform_id, scene_no=n, kind=kind, status=status, path=path))
        session.commit()


def test_scene_file_serves_live_asset_only(client):
    sf = _create(client)
    assert client.get(f"/api/shortforms/{sf['id']}/scenes/1/file").status_code == 404
    old = _write(sf["id"], "scene-1-old.png", b"\x89PNG old")
    new = _write(sf["id"], "scene-1-new.jpg", b"\xff\xd8 new")
    _add_asset(sf["id"], 1, old, status=models.SF_ASSET_REJECTED)
    _add_asset(sf["id"], 1, new)
    response = client.get(f"/api/shortforms/{sf['id']}/scenes/1/file")
    assert response.status_code == 200 and response.content == b"\xff\xd8 new"
    assert response.headers["content-type"] == "image/jpeg"
    clip = _write(sf["id"], "scene-2-cut.mp4", b"video")
    _add_asset(sf["id"], 2, clip, kind=models.SF_ASSET_UPLOAD_VIDEO)
    assert client.get(f"/api/shortforms/{sf['id']}/scenes/2/file").headers["content-type"] == "video/mp4"


def test_scene_file_small_preview_and_cache(client):
    """이슈 #152: 목록은 작은 미리보기를 받고, 지금 파일의 주소(v)면 브라우저가 오래 기억한다."""
    import io

    from PIL import Image

    from app.shortform import thumbs

    sf = _create(client)
    buf = io.BytesIO()
    Image.new("RGB", (1080, 1920), (1, 2, 3)).save(buf, "PNG")
    path = _write(sf["id"], "scene-1.png", buf.getvalue())
    _add_asset(sf["id"], 1, path)
    with SessionLocal() as session:
        v = thumbs.version(session.get(models.Shortform, sf["id"]).assets[0].id, path)
    url = f"/api/shortforms/{sf['id']}/scenes/1/file"
    small = client.get(f"{url}?v={v}&small=1")
    assert small.headers["content-type"] == "image/jpeg" and "immutable" in small.headers["cache-control"]
    with Image.open(io.BytesIO(small.content)) as image:
        assert image.width == thumbs.WIDTH
    full = client.get(f"{url}?v={v}")
    assert full.content == buf.getvalue() and "immutable" in full.headers["cache-control"]
    assert "no-cache" in client.get(f"{url}?v=1-old").headers["cache-control"]
    assert len(small.content) < 100_000
    # 같은 이름으로 다시 그려도 옛 미리보기는 나오지 않는다
    again = io.BytesIO()
    Image.new("RGB", (1080, 1920), (250, 0, 0)).save(again, "PNG")
    _write(sf["id"], "scene-1.png", again.getvalue())
    later = (Path(get_settings().upload_dir) / f"{path}.small.jpg").stat().st_mtime + 5
    os.utime(Path(get_settings().upload_dir) / path, (later, later))
    with Image.open(io.BytesIO(client.get(f"{url}?v={v}&small=1").content)) as image:
        assert image.getpixel((10, 10))[0] > 200
    # 보기 권한은 원본과 같다: 남의 것도 보기만, 로그인이 없으면 둘 다 같은 답
    _set(sf["id"], owner_id=_other_user_id())
    assert client.get(f"{url}?small=1").status_code == client.get(url).status_code == 200
    jobs.unlink_files([path])
    assert not (Path(get_settings().upload_dir) / f"{path}.small.jpg").exists()


def test_scene_file_refuses_path_outside_folder(client):
    sf = _create(client)
    outside = Path(get_settings().upload_dir) / "secret.png"
    outside.write_bytes(b"secret")
    _add_asset(sf["id"], 1, "secret.png")
    _add_asset(sf["id"], 2, f"shortforms/{sf['id']}/../../secret.png")
    assert client.get(f"/api/shortforms/{sf['id']}/scenes/1/file").status_code == 404
    assert client.get(f"/api/shortforms/{sf['id']}/scenes/2/file").status_code == 404


def test_video_view_and_download_name(client):
    sf = _create(client)
    assert client.get(f"/api/shortforms/{sf['id']}/video").status_code == 404
    _set(sf["id"], video_path=_write(sf["id"], "video.mp4", b"mp4 data"), video_seconds=58.0)
    view = client.get(f"/api/shortforms/{sf['id']}/video")
    assert view.status_code == 200 and view.content == b"mp4 data" and view.headers["content-type"] == "video/mp4"
    assert "attachment" not in view.headers.get("content-disposition", "")
    down = client.get(f"/api/shortforms/{sf['id']}/video?download=1")
    assert down.status_code == 200
    assert down.headers["content-disposition"].startswith("attachment") and f'shortform-{sf["id"]}.mp4' in down.headers["content-disposition"]


def test_others_can_view_and_download_files(client):
    sf = _create(client)
    _add_asset(sf["id"], 1, _write(sf["id"], "scene-1.png", b"\x89PNG"))
    _set(sf["id"], owner_id=_other_user_id(), video_path=_write(sf["id"], "video.mp4", b"mp4"))
    assert client.get(f"/api/shortforms/{sf['id']}/scenes/1/file").status_code == 200
    assert client.get(f"/api/shortforms/{sf['id']}/video?download=1").status_code == 200
    assert _get(client, sf["id"])["can_edit"] is False


# ---------- 관심 분야(AI 후보, 이슈 #85 [메인] 1안) ----------

def test_create_with_interests_feeds_topic_step(client, monkeypatch):
    seen = {}

    def fake_suggest(seed, avoid, count, interests):
        seen["interests"] = interests
        return [{"title": f"후보 {i}", "angle": "why", "summary": "줄거리", "facts": []} for i in range(count)]

    monkeypatch.setattr(writer, "suggest_topics", fake_suggest)
    sf = _create(client, suggest=True, seed="", interests=[" 건축의  \"왜\" ", "건축의 \"왜\"", "", "여행"])
    assert sf["options"]["interests"] == ["건축의 \"왜\"", "여행"]
    assert _run(sf["id"]) == models.SF_TOPIC_WAIT
    assert seen["interests"] == ["건축의 \"왜\"", "여행"]

    plain = _create(client, suggest=True, seed="")  # 비우면 처음 목록
    assert "interests" not in plain["options"]
    assert writer.interests_of(plain["options"]) == list(writer.DEFAULT_INTERESTS)
    direct = _create(client, interests=["무시됨"])  # 직접 쓴 주제로 시작하면 넣지 않는다
    assert "interests" not in direct["options"]

    for bad in (["가" * 61], [f"분야{i}" for i in range(11)]):
        assert client.post("/api/shortforms", json={"suggest": True, "interests": bad}).status_code == 422


def test_edit_while_assets_queued_drops_pending_images(client):
    """승인 ② 뒤 그림 대기 중에 문장을 고치면 대본 확인으로 돌아가고, 아직 만들지 않은 AI 그림은 버린다(다시 승인해도 옛 줄을 그리지 않게)."""
    sf = _to_script_review(client)
    sf = _act(client, sf, "approve-script")
    assert sf["status"] == models.SF_ASSETS_QUEUED
    _add_asset(sf["id"], 1, "", status=models.SF_ASSET_QUEUED, kind=models.SF_ASSET_GEN_IMAGE)
    sf = _get(client, sf["id"])
    n = sf["scenes"][0]["n"]
    sf = _post(client, sf, f"scenes/{n}/text", text="그림 대기 중에 고친 문장")
    assert sf["status"] == models.SF_SCRIPT_REVIEW
    assert all(a["status"] != models.SF_ASSET_QUEUED for a in sf["assets"])


def test_closed_shortform_refuses_edit_confirm_recheck(client):
    """완성·그만둔 편은 문장 고치기·직접 확인·다시 확인으로 다시 열지 않는다(409, #88 되돌리기와 같은 까닭)."""
    for status, word in ((models.SF_APPROVED, "완성된"), (models.SF_CANCELLED, "그만둔")):
        sf = _with_yellow(client)
        claim = next(c for c in sf["research"]["claims"] if c.get("color") == "yellow")
        _set(sf["id"], status=status, final_approved_at=utc_now() if status == models.SF_APPROVED else None)
        sf = _get(client, sf["id"])
        n = sf["scenes"][0]["n"]
        for path, data in ((f"scenes/{n}/text", {"text": "완성 뒤에 고친 문장"}),
                           ("confirm", {"item_id": claim["id"]}), ("recheck", {})):
            body = _post(client, sf, path, 409, **data)
            assert word in body["detail"], (path, body)
        after = _get(client, sf["id"])
        assert after["status"] == status and after["scenes"] == sf["scenes"]


def test_edit_in_final_review_keeps_the_old_video(client):
    """영상 확인에서 문장을 고쳐 대본 확인으로 돌아가면 예전 영상은 새것이 나올 때까지 둔다(#145)."""
    sf = _to_script_review(client)
    sf = _act(client, sf, "approve-script")
    video = _write(sf["id"], "video.mp4", b"old mp4")
    _set(sf["id"], status=models.SF_FINAL_REVIEW, video_path=video, video_seconds=42.0)
    sf = _get(client, sf["id"])
    assert sf["has_video"]
    n = sf["scenes"][0]["n"]
    sf = _post(client, sf, f"scenes/{n}/text", text="영상 확인에서 고친 문장")
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["has_video"] and sf["old_video"]
    assert client.get(f"/api/shortforms/{sf['id']}/video").content == b"old mp4"
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        assert row.video_path == video and row.video_seconds == 42.0
