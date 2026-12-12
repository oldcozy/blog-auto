"""클립 화면 지우기 정리(12-13 infra 결정, docs/tasks/clips-ux-audit.md 5절).

- 써봄 영상만 지우기: DELETE /api/clips/{id}/video (장면표·클립은 남김, 만드는 중이면 409, 업로드 폴더 밖은 안 지움)
- 클립 지우기: 그 클립의 뮤즈 요청·결과 행·파일도 같이 지운다. clip_id가 빈 예전 요청·다른 클립·다른 사람 것은 그대로
계정 두 개(alice, bob). 영상 파일은 가짜 바이트로 둔다(ffmpeg 없이).
"""

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app import models
from app.config import get_settings
from app.db import SessionLocal
from tests.test_accounts import accounts  # noqa: F401  (픽스처 재사용)
from tests.test_muse_feed import make_post, make_token, muse_env, send  # noqa: F401
from tests.test_muse_results import env  # noqa: F401
from tests.test_muse_spec import make_clip, request_row, setup_request


def _root() -> Path:
    return Path(get_settings().upload_dir)


def fake_video(clip_id: int, path: str | None = None) -> tuple[Path, Path]:
    """다 만든 영상처럼 둔다: clips/<id>/clip-1.mp4 + capcut-1.mp4, 상태 완성."""
    relative = path or f"clips/{clip_id}/clip-1.mp4"
    video = _root() / relative
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"fake-mp4")
    capcut = video.with_name(video.name.replace("clip-", "capcut-", 1))
    capcut.write_bytes(b"fake-capcut")
    with SessionLocal() as session:
        clip = session.get(models.Clip, clip_id)
        clip.video_path, clip.video_seconds, clip.video_bytes = relative, 7.5, 8
        clip.rendered_at = datetime.now(timezone.utc)
        clip.status = models.CLIP_DONE
        session.commit()
    return video, capcut


def add_result(request_id: int, variant: str = "with_subs") -> Path:
    """뮤즈가 돌려준 결과 영상 하나(행 + muse/<id>/ 파일), 요청은 done."""
    with SessionLocal() as session:
        request = session.get(models.MuseRequest, request_id)
        name = f"muse/{request_id}/{variant}-abc.mp4"
        (_root() / name).parent.mkdir(parents=True, exist_ok=True)
        (_root() / name).write_bytes(b"muse-mp4")
        session.add(models.MuseResult(request_id=request_id, owner_id=request.owner_id, variant=variant, filename=name,
                                      size_bytes=8, seconds=7.0, width=1080, height=1920))
        request.status = models.MUSE_DONE
        session.commit()
    return _root() / name


def _set_status(clip_id: int, status: str) -> None:
    with SessionLocal() as session:
        session.get(models.Clip, clip_id).status = status
        session.commit()


def result_count(request_id: int) -> int:
    with SessionLocal() as session:
        return len(list(session.scalars(select(models.MuseResult).where(models.MuseResult.request_id == request_id))))


# ---------------------------------------------------------------- 써봄 영상만 지우기

def test_delete_video_keeps_scenes_and_removes_files(env):
    a, _, _ = env
    post = make_post(a)
    clip = make_clip(a, post["id"], maker="sseobom")
    video, capcut = fake_video(clip["id"])
    before = a.get(f"/api/clips/{clip['id']}").json()
    assert before["video_url"] and before["capcut_url"] and before["status"] == models.CLIP_DONE

    response = a.delete(f"/api/clips/{clip['id']}/video")
    assert response.status_code == 200, response.text
    after = a.get(f"/api/clips/{clip['id']}").json()
    assert after["video_url"] == "" and after["capcut_url"] == "" and after["video_stale"] is False
    assert after["video_seconds"] == 0 and after["video_bytes"] == 0 and after["rendered_at"] is None
    assert after["status"] == models.CLIP_READY  # 장면표는 남아 [영상 만들기]를 다시 할 수 있다
    assert after["scenes"] == before["scenes"] and after["headline"] == before["headline"]
    assert not video.exists() and not capcut.exists()
    assert a.get(f"/api/clips/{clip['id']}/video").status_code == 404
    # 영상이 없어도 다시 지우면 그냥 된다(지울 게 없음)
    assert a.delete(f"/api/clips/{clip['id']}/video").status_code == 200


def test_delete_video_owner_only_and_missing(env):
    a, b, _ = env
    post = make_post(a)
    clip = make_clip(a, post["id"], maker="sseobom")
    video, _ = fake_video(clip["id"])
    assert b.delete(f"/api/clips/{clip['id']}/video").status_code == 403
    assert a.delete("/api/clips/999999/video").status_code == 404
    assert video.exists() and a.get(f"/api/clips/{clip['id']}").json()["video_url"]


def test_delete_video_blocked_while_rendering(env):
    a, _, _ = env
    post = make_post(a)
    clip = make_clip(a, post["id"], maker="sseobom")
    video, _ = fake_video(clip["id"])
    for status in (models.CLIP_RENDER_QUEUED, models.CLIP_RENDERING):
        _set_status(clip["id"], status)
        response = a.delete(f"/api/clips/{clip['id']}/video")
        assert response.status_code == 409 and "만드는 중" in response.json()["detail"]
    assert video.exists()


def test_delete_video_never_touches_files_outside_clip_folder(env, tmp_path):
    a, _, _ = env
    post = make_post(a)
    clip = make_clip(a, post["id"], maker="sseobom")
    other = make_clip(a, post["id"], maker="sseobom")
    other_video, other_capcut = fake_video(other["id"])
    # 다른 클립 폴더를 가리키는 경로
    fake_video(clip["id"], path=f"clips/{other['id']}/clip-1.mp4")
    assert a.delete(f"/api/clips/{clip['id']}/video").status_code == 200
    assert other_video.exists() and other_capcut.exists()
    # 업로드 폴더 밖을 가리키는 경로
    outside = _root().parent / f"outside-{clip['id']}" / "clip-1.mp4"
    relative = Path("..") / outside.parent.name / "clip-1.mp4"
    fake_video(clip["id"], path=str(relative))
    assert a.delete(f"/api/clips/{clip['id']}/video").status_code == 200
    assert outside.exists() and a.get(f"/api/clips/{clip['id']}").json()["video_url"] == ""
    outside.unlink()
    outside.with_name("capcut-1.mp4").unlink()
    outside.parent.rmdir()


# ---------------------------------------------------------------- 클립 지우기 + 뮤즈 요청·결과

def test_deleting_clip_deletes_its_muse_requests_results_and_files(env):
    a, b, _ = env
    token, post, clip, after = setup_request(a)
    mine = after["muse"]["id"]
    result_file = add_result(mine)
    folder = result_file.parent
    # 같은 사람의 다른 클립 요청, clip_id 빈 예전 요청, 다른 사람 요청
    _, _, other_clip, other_after = setup_request(a)
    other_id = other_after["muse"]["id"]
    other_file = add_result(other_id)
    loose_post = make_post(a)
    loose = send(a, loose_post["id"])
    loose_file = add_result(loose["id"])
    _, _, bob_clip, bob_after = setup_request(b)
    bob_id = bob_after["muse"]["id"]
    bob_file = add_result(bob_id)

    view = a.get(f"/api/clips/{clip['id']}").json()
    assert view["muse_video_count"] == 1  # 확인 문구 "뮤즈 영상 1개도 함께 지워져요"
    assert b.get(f"/api/clips/{clip['id']}").json()["muse_video_count"] == 0  # 남의 클립에는 0
    listed = {item["id"]: item for item in a.get("/api/clips?scope=mine").json()}
    assert listed[clip["id"]]["muse_video_count"] == 1

    assert a.delete(f"/api/clips/{clip['id']}").status_code == 204
    assert request_row(mine) is None and result_count(mine) == 0
    assert not folder.exists()
    # 나머지는 그대로
    for request_id, path in ((other_id, other_file), (loose["id"], loose_file), (bob_id, bob_file)):
        assert request_row(request_id) is not None and result_count(request_id) == 1 and path.exists()
    assert request_row(other_id).clip_id == other_clip["id"]
    assert request_row(loose["id"]).clip_id is None
    assert request_row(bob_id).clip_id == bob_clip["id"]


def test_deleting_clip_with_open_request_cancels_then_deletes(env):
    a, _, _ = env
    token, post, clip, after = setup_request(a)
    request_id = after["muse"]["id"]
    assert request_row(request_id).status == models.MUSE_WAITING
    assert a.get(f"/api/clips/{clip['id']}").json()["muse_video_count"] == 0
    assert a.delete(f"/api/clips/{clip['id']}").status_code == 204
    assert request_row(request_id) is None
    # 글은 그대로, 같은 글로 다시 맡길 수 있다(열린 요청이 남지 않음)
    again = make_clip(a, post["id"])
    response = a.post(f"/api/clips/{again['id']}/muse", json={"base_updated_at": again["updated_at"], "note": ""})
    assert response.status_code == 200, response.text
